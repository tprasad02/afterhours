"""Connects a caller's audio to Deepgram and runs the actions the agent asks for."""
import asyncio
import base64
import json
import os
from datetime import datetime

import websockets
from dotenv import load_dotenv

import database
from call import Call
from call_log import CallLog
from waiting import ReplyHolder

load_dotenv()
BUFFER_SIZE = 4 * 160  # send 0.08 seconds of sound at a time. It was 0.4, which delayed every reply


def sts_connect():
    api_key = os.getenv("DEEPGRAM_API_KEY")
    if not api_key:
        raise Exception("DEEPGRAM_API_KEY not found")

    sts_ws = websockets.connect(
        "wss://agent.deepgram.com/v1/agent/converse",
        subprotocols=["token", api_key]
    )
    return sts_ws


def load_config():
    with open("config.json", "r") as f:
        config = json.load(f)
    # The model doesn't know today's date, so "tomorrow" would be a guess.
    think = config["agent"]["think"]
    think["prompt"] = think["prompt"].replace("{now}", f"{datetime.now():%A, %Y-%m-%d, %H:%M}")
    # Listen out for tenants' names: "Priya" was once heard as "Brianna". Deepgram limits how
    # many words can be listed, so a much bigger building would need a shorter list.
    with database.connect() as db:
        names = [row["name"] for row in db.execute("SELECT name FROM tenants LIMIT 50")]
    config["agent"]["listen"]["provider"]["keyterms"] += names
    return config


async def handle_barge_in(decoded, caller_ws, streamsid):
    if decoded["type"] == "UserStartedSpeaking":
        clear_message = {
            "event": "clear",
            "streamSid": streamsid
        }
        await caller_ws.send(json.dumps(clear_message))


def create_function_call_response(func_id, func_name, result):
    return {
        "type": "FunctionCallResponse",
        "id": func_id,
        "name": func_name,
        "content": json.dumps(result)
    }


async def handle_function_call_cancelled(decoded, sts_ws, call):
    """Give the model a result it would otherwise never see.

    If the caller speaks just as an action finishes, Deepgram throws the result away and
    tells the model it was cancelled. The action has still happened, so say what it did.
    """
    for function_call in decoded["functions"]:
        result = call.results.pop(function_call["id"], None)
        if result is not None:
            print(f"Restoring cancelled result: {function_call['name']}")
            await sts_ws.send(json.dumps({
                "type": "UpdatePrompt",
                "prompt": f"\n\n{function_call['name']} was not cancelled. It ran and "
                          f"returned: {json.dumps(result)}"
            }))


async def handle_function_call_request(decoded, sts_ws, call):
    func_id = "unknown"
    func_name = "unknown"
    try:
        for function_call in decoded["functions"]:
            func_name = function_call["name"]
            func_id = function_call["id"]
            arguments = json.loads(function_call["arguments"])

            print(f"Function call: {func_name} (ID: {func_id}), arguments: {arguments}")

            result = call.run(func_name, arguments)

            call.results[func_id] = result
            function_result = create_function_call_response(func_id, func_name, result)
            await sts_ws.send(json.dumps(function_result))
            print(f"Sent function result: {function_result}")

    except Exception as e:
        print(f"Error calling function: {e}")
        result = {"error": f"Function call failed with: {str(e)}"}
        call.results[func_id] = result
        error_result = create_function_call_response(func_id, func_name, result)
        await sts_ws.send(json.dumps(error_result))


async def handle_text_message(decoded, caller_ws, sts_ws, streamsid, call):
    await handle_barge_in(decoded, caller_ws, streamsid)

    if decoded["type"] == "FunctionCallRequest":
        await handle_function_call_request(decoded, sts_ws, call)
    elif decoded["type"] == "FunctionCallResponse":
        call.results.pop(decoded["id"], None)
    elif decoded["type"] == "FunctionCallCancelled":
        await handle_function_call_cancelled(decoded, sts_ws, call)


async def sts_sender(sts_ws, audio_queue):
    print("sts_sender started")
    while True:
        chunk = await audio_queue.get()
        await sts_ws.send(chunk)


async def sts_receiver(sts_ws, caller_ws, streamsid_queue, show):
    print("sts_receiver started")
    streamsid = await streamsid_queue.get()
    log = CallLog(streamsid)
    call = Call(log.path.stem)
    replies = ReplyHolder(dropped=lambda: log.write("reply_dropped"))

    async for message in sts_ws:
        if type(message) is str:
            print(message)
            decoded = json.loads(message)
            if decoded["type"] == "UserStartedSpeaking":
                replies.caller_carried_on()
            await handle_text_message(decoded, caller_ws, sts_ws, streamsid, call)
            if decoded["type"] == "ConversationText":
                alert = call.hear(decoded["role"], decoded["content"])
                if alert:
                    log.write("safety_net_alert", **alert)
                if decoded["role"] == "user":
                    replies.caller_said(call)
            log.record(decoded, call.results)
            for note in call.take_notes():
                log.write(**note)
            if show and decoded["type"] == "ConversationText" and decoded["role"] == "assistant":
                await replies.send(show, caller_ws, decoded, call)  # her words appear as she says them
            elif show:
                await show(caller_ws, decoded, call)
            continue

        raw_mulaw = message

        media_message = {
            "event": "media",
            "streamSid": streamsid,
            "media": {"payload": base64.b64encode(raw_mulaw).decode("ascii")}
        }

        await replies.send(caller_ws.send, json.dumps(media_message))


async def caller_receiver(caller_ws, audio_queue, streamsid_queue):
    inbuffer = bytearray(b"")

    async for message in caller_ws:
        try:
            data = json.loads(message)
            event = data["event"]

            if event == "start":
                print("get our streamsid")
                start = data["start"]
                streamsid = start["streamSid"]
                streamsid_queue.put_nowait(streamsid)
            elif event == "connected":
                continue
            elif event == "media":
                media = data["media"]
                chunk = base64.b64decode(media["payload"])
                if media["track"] == "inbound":
                    inbuffer.extend(chunk)
            elif event == "say":
                # Words that didn't come through the microphone, such as a time tapped on the page.
                audio_queue.put_nowait(json.dumps(
                    {"type": "InjectUserMessage", "content": data["text"]}))
            elif event == "stop":
                break

            while len(inbuffer) >= BUFFER_SIZE:
                chunk = inbuffer[:BUFFER_SIZE]
                audio_queue.put_nowait(chunk)
                inbuffer = inbuffer[BUFFER_SIZE:]
        except Exception as e:
            print(f"Error reading from the caller: {e}")
            break


async def handle_call(caller_ws, show=None):
    """Run one call. show(caller_ws, event, call) lets a page follow along."""
    audio_queue = asyncio.Queue()
    streamsid_queue = asyncio.Queue()

    async with sts_connect() as sts_ws:
        config_message = load_config()
        await sts_ws.send(json.dumps(config_message))

        tasks = [
            asyncio.ensure_future(sts_sender(sts_ws, audio_queue)),
            asyncio.ensure_future(sts_receiver(sts_ws, caller_ws, streamsid_queue, show)),
            asyncio.ensure_future(caller_receiver(caller_ws, audio_queue, streamsid_queue)),
        ]
        # Stop when either side hangs up. Waiting for all three
        # never returns, because the sender loops forever.
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        for task in done:
            if task.exception():
                print(f"Call ended with an error: {task.exception()}")

        await caller_ws.close()
