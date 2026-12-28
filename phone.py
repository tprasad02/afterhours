"""Answer real phone calls, using a free LiveKit phone number.

LiveKit puts each caller in their own room and asks this program to join it.
The call is passed to main.py in the same messages the browser page sends,
so the agent code runs unchanged.

Run: .venv/bin/python phone.py start
"""
import asyncio
import audioop  # Python 3.12 only: removed in 3.13
import base64
import json

from livekit import rtc
from livekit.agents import AgentServer, AutoSubscribe, JobContext, cli

import database
import main

RATE = 8000  # phone-quality audio, matching config.json


class PhoneCall:
    """Makes a LiveKit call look like the WebSocket that main.py expects."""

    def __init__(self):
        self.messages = asyncio.Queue()
        self.messages.put_nowait({"event": "start", "start": {"streamSid": "phone"}})
        # Room for a minute of speech, so a long reply never blocks an interruption.
        self.speaker = rtc.AudioSource(RATE, 1, queue_size_ms=60_000)

    def hear(self, pcm):
        """Pass on what the caller said."""
        payload = base64.b64encode(audioop.lin2ulaw(pcm, 2)).decode()
        self.messages.put_nowait(
            {"event": "media", "media": {"track": "inbound", "payload": payload}})

    async def listen(self, track):
        async for event in rtc.AudioStream(track, sample_rate=RATE, num_channels=1):
            self.hear(bytes(event.frame.data))

    def hang_up(self):
        self.messages.put_nowait({"event": "stop"})

    # The parts of a WebSocket that main.py uses:

    def __aiter__(self):
        return self

    async def __anext__(self):
        return json.dumps(await self.messages.get())

    async def send(self, message):
        message = json.loads(message)
        if message["event"] == "media":
            pcm = audioop.ulaw2lin(base64.b64decode(message["media"]["payload"]), 2)
            if pcm:
                await self.speaker.capture_frame(rtc.AudioFrame(pcm, RATE, 1, len(pcm) // 2))
        elif message["event"] == "clear":
            self.speaker.clear_queue()

    async def close(self):
        await self.speaker.aclose()


server = AgentServer()


@server.rtc_session(agent_name="harbor-homes")
async def answer(ctx: JobContext):
    database.setup()
    call = PhoneCall()
    listening = []  # keeps the tasks alive for the length of the call

    @ctx.room.on("track_subscribed")
    def on_track(track, publication, participant):
        listening.append(asyncio.create_task(call.listen(track)))

    @ctx.room.on("participant_disconnected")
    def on_leave(participant):
        call.hang_up()

    await ctx.connect(auto_subscribe=AutoSubscribe.AUDIO_ONLY)
    try:
        await asyncio.wait_for(ctx.wait_for_participant(), 10)
    except asyncio.TimeoutError:  # they hung up before we answered
        await ctx.delete_room()
        return
    voice = rtc.LocalAudioTrack.create_audio_track("agent", call.speaker)
    await ctx.room.local_participant.publish_track(voice)
    await main.twilio_handler(call)
    for task in listening:
        task.cancel()
    await ctx.delete_room()  # hangs up if the caller hasn't already


if __name__ == "__main__":
    cli.run_app(server)
