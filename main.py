"""Connects a caller's audio to Deepgram and runs the actions the agent asks for."""
import asyncio
import base64
import json
import os
import time
from datetime import datetime

import websockets
from dotenv import load_dotenv

import database
from call import Call
from call_log import CallLog
from waiting import ReplyHolder

load_dotenv()
BUFFER_SIZE = 4 * 160  # send 0.08 seconds of sound at a time. It was 0.4, which delayed every reply
KEEP_ALIVE = 5  # seconds without sound before telling Deepgram we're still here. It asks for every 8
STALL = 4       # seconds to wait for Deepgram to confirm a result before starting a new connection
RECONNECTS = 3  # new connections to try in one call
CARRY_ON = "Sorry, the line cut out for a second. Are you still there?"


def sts_connect():
    api_key = os.getenv("DEEPGRAM_API_KEY")
    if not api_key:
        raise Exception("DEEPGRAM_API_KEY not found")

    sts_ws = websockets.connect(
        "wss://agent.deepgram.com/v1/agent/converse",
        subprotocols=["token", api_key],
        open_timeout=5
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


class Line:
    """One caller's conversation, kept here so that it can outlive a lost connection to Deepgram."""

    def __init__(self):
        self.streamsid = self.log = self.call = self.replies = None
        self.history = []  # what was said and done, in the form Deepgram takes it back
        self.actions = {}  # every action so far, by id

    def begin(self, streamsid):
        self.streamsid = streamsid
        self.log = CallLog(streamsid)
        self.call = Call(self.log.path.stem)
        self.replies = ReplyHolder(dropped=lambda: self.log.write("reply_dropped"))

    def remember(self, event):
        if event["type"] == "History" and (event.get("content") or event.get("function_calls")):
            self.history.append(event)
        elif event["type"] == "FunctionCallRequest":
            for f in event["functions"]:
                self.actions[f["id"]] = {
                    "id": f["id"], "name": f["name"], "client_side": True, "arguments": f["arguments"],
                    "response": json.dumps(self.call.results.get(f["id"]))}

    def carry_on(self, settings):
        """Change the settings so that a new connection picks up where the last one stopped."""
        self.replies.close()
        self.call.results.clear()
        self.call.last_said = ""
        # An action may have run without Deepgram hearing about it. Without this it could run twice.
        known = {f["id"] for event in self.history for f in event.get("function_calls", [])}
        self.history += [{"type": "History", "function_calls": [action]}
                         for id, action in self.actions.items() if id not in known]
        settings["agent"]["context"] = {"messages": list(self.history)}
        settings["agent"]["greeting"] = CARRY_ON


async def sts_sender(sts_ws, audio_queue):
    print("sts_sender started")
    while True:
        try:
            chunk = await asyncio.wait_for(audio_queue.get(), KEEP_ALIVE)
        except asyncio.TimeoutError:  # no sound from the caller's side, so say we're still here
            chunk = json.dumps({"type": "KeepAlive"})
        await sts_ws.send(chunk)


async def notice_stall(line):
    """Finish if Deepgram stops confirming results. It normally does so at once.

    A connection once stalled like this, and Deepgram took 13 seconds to report it.
    """
    since = {}
    while True:
        now = time.monotonic()
        since = {id: since.get(id, now) for id in (line.call.results if line.call else ())}
        if any(now - start > STALL for start in since.values()):
            return "Deepgram stopped confirming results"
        await asyncio.sleep(0.25)


async def sts_receiver(sts_ws, caller_ws, streamsid_queue, show, line):
    print("sts_receiver started")
    if line.call is None:
        line.begin(await streamsid_queue.get())
    log, call, replies = line.log, line.call, line.replies

    async for message in sts_ws:
        if type(message) is str:
            print(message)
            decoded = json.loads(message)
            if decoded["type"] == "UserStartedSpeaking":
                replies.caller_carried_on()
            await handle_text_message(decoded, caller_ws, sts_ws, line.streamsid, call)
            line.remember(decoded)
            if decoded["type"] == "ConversationText":
                alert = call.hear(decoded["role"], decoded["content"])
                if alert:
                    log.write("safety_net_alert", **alert)
                if decoded["role"] == "user":
                    replies.caller_said(call)
            log.record(decoded, call.results)
            for note in call.take_notes():
                log.write(**note)
            if decoded["type"] == "Error":  # Deepgram ends the session after any error
                return decoded.get("description")
            if show and decoded["type"] == "ConversationText" and decoded["role"] == "assistant":
                await replies.send(show, caller_ws, decoded, call)  # her words appear as she says them
            elif show:
                await show(caller_ws, decoded, call)
            continue

        raw_mulaw = message

        media_message = {
            "event": "media",
            "streamSid": line.streamsid,
            "media": {"payload": base64.b64encode(raw_mulaw).decode("ascii")}
        }

        await replies.send(caller_ws.send, json.dumps(media_message))
    return "The connection closed"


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


async def hang_up(sts_ws):
    try:
        await asyncio.wait_for(sts_ws.close(), 1)
    except asyncio.TimeoutError:  # a stalled connection can't say goodbye
        sts_ws.transport.abort()


async def talk(caller_ws, listening, audio_queue, streamsid_queue, show, line):
    """Use one connection to Deepgram until it or the caller goes. Returns why it ended."""
    sts_ws = await sts_connect()
    tasks = []
    try:
        settings = load_config()
        if line.history:
            line.carry_on(settings)
        await sts_ws.send(json.dumps(settings))
        tasks = [
            asyncio.ensure_future(sts_receiver(sts_ws, caller_ws, streamsid_queue, show, line)),
            asyncio.ensure_future(sts_sender(sts_ws, audio_queue)),
            asyncio.ensure_future(notice_stall(line)),
        ]
        # Stop when either side hangs up. Waiting for all of them
        # never returns, because the sender loops forever.
        await asyncio.wait([listening, *tasks], return_when=asyncio.FIRST_COMPLETED)
        ended = next((task for task in tasks if task.done()), None)
        return ended and (str(ended.exception() or "") or ended.result())
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await hang_up(sts_ws)


async def handle_call(caller_ws, show=None):
    """Run one call. show(caller_ws, event, call) lets a page follow along."""
    audio_queue = asyncio.Queue()
    streamsid_queue = asyncio.Queue()
    line = Line()
    listening = asyncio.ensure_future(caller_receiver(caller_ws, audio_queue, streamsid_queue))
    try:
        for attempt in range(RECONNECTS + 1):
            if attempt:
                while not audio_queue.empty():  # old sound, from while the line was down
                    audio_queue.get_nowait()
            try:
                why = await talk(caller_ws, listening, audio_queue, streamsid_queue, show, line)
            except (OSError, asyncio.TimeoutError, websockets.WebSocketException) as error:
                if not line.history:
                    raise
                why = str(error) or "Could not connect"
            await asyncio.wait([listening], timeout=0.2)  # the caller may be the one who left
            if listening.done():
                return
            print(f"Lost the connection to Deepgram: {why}")
            if not line.history:  # it never worked, so trying again won't help
                break
            line.log.write("connection_lost", why=why)
        if show:
            await show(caller_ws, {"type": "Error", "description": "The line dropped. Please call again."},
                       line.call)
    finally:
        listening.cancel()
        if line.replies:
            line.replies.close()
        await caller_ws.close()
