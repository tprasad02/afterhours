"""How long should Claire wait before she answers? Tests callers who pause, and callers who don't.

    .venv/bin/python evals/pauses.py            use the saved results, which costs nothing
    .venv/bin/python evals/pauses.py --listen   try Flux on every clip again, for about 5 cents
    .venv/bin/python evals/pauses.py --calls    call Claire before and after the changes, about 40 cents

Answer too soon, and she talks over someone checking their calendar. Answer too late, and
the call feels broken. Deepgram's Flux model reports how sure it is that the caller has
finished, several times a second. eot_threshold is how sure it must be before she answers.

No threshold worked for everyone, so waiting.py looks at the caller's words instead. --calls
measures that, with the real prompt, tools and code.

The clips are made by the Mac's own voices, so this needs a Mac. Each is heard once, and every
threshold is then tried on the same scores. The pauses are as long as those in our real calls.
"""
import asyncio
import audioop
import base64
import contextlib
import functools
import io
import json
import os
import statistics
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path
from unittest import mock

import websockets
from dotenv import load_dotenv

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "app"))

import call_log
import database
import main
import waiting

SAVED = HERE / "pauses.json"  # Flux's scores
CALLS = HERE / "pauses_calls.json"
URL = "wss://api.deepgram.com/v2/listen?model=flux-general-en&encoding=linear16&sample_rate=16000" \
      "&eot_threshold=0.9&eot_timeout_ms=10000"
THRESHOLDS = [.5, .6, .7, .8, .9]
CHUNK = 2560          # 80 ms, which Deepgram recommends
VOICES = ["Samantha", "Daniel"]

FINISHED = ["Yes please.", "Thursday works for me.", "My kitchen sink is leaking.", "No, that doesn't work for me.",
            "Can I move my visit to Friday?", "It's Maya Torres.", "Zero one zero one.", "No thanks, that's all."]
PAUSED = {  # what the caller is doing: words, with | where they pause
    "Reading out a number": "My number is, | five five five, zero one zero, zero one zero one.",
    "Number in parts": "Five five five, | zero one zero, zero one zero one.",
    "Thinking of a day": "I could do, um, | Thursday afternoon.",
    "Finding the words": "So, my bathroom sink is, | it's leaking.",
    "Changing their mind": "I can do Tuesday, or, | actually Wednesday is better.",
    "Checking a calendar": "Let me check my calendar. | Thursday works.",
}
PAUSES = [1.0, 2.0, 3.0]


def clips():
    for voice in VOICES:
        for text in FINISHED:
            yield {"kind": "finished", "voice": voice, "text": text, "pause": 0, "rate": 175}
        yield {"kind": "slow", "voice": voice, "text": "My kitchen sink is leaking, and there is water under the cabinet.",
               "pause": 0, "rate": 95}
        for kind, text in PAUSED.items():
            for pause in PAUSES:
                yield {"kind": kind, "voice": voice, "text": text, "pause": pause, "rate": 175}


@functools.cache  # many clips share a phrase
def speak(text, voice, rate, folder):
    path = Path(folder) / f"{abs(hash((text, voice, rate)))}.wav"
    subprocess.run(["say", "-v", voice, "-r", str(rate), "-o", path, "--data-format=LEI16@16000", text], check=True)
    with wave.open(str(path)) as file:
        sound = file.readframes(file.getnframes())
    # Trim the silence the voice adds, so that pauses are exactly as long as we say.
    loud = [i for i in range(0, len(sound) - 320, 320)
            if max(abs(int.from_bytes(sound[j:j + 2], "little", signed=True)) for j in range(i, i + 320, 8)) > 300]
    return sound[loud[0]:loud[-1] + 320]


def sound_of(clip, folder):
    """The clip's sound, and when each stretch of speech starts and ends, in seconds."""
    silence = lambda seconds: bytes(int(seconds * 16000) * 2)
    sound, spans = silence(.5), []
    for i, part in enumerate(clip["text"].split(" | ")):
        sound += silence(clip["pause"]) if i else b""
        start = len(sound) / 32000
        sound += speak(part, clip["voice"], clip["rate"], folder)
        spans.append((round(start, 2), round(len(sound) / 32000, 2)))
    return sound + silence(4), spans


async def listen(clip, sound, room):
    async with room:
        headers = {"Authorization": f"Token {os.environ['DEEPGRAM_API_KEY']}"}
        clip["scores"] = []
        async with websockets.connect(URL, additional_headers=headers) as ws:
            async def send():
                for i in range(0, len(sound), CHUNK):
                    await ws.send(sound[i:i + CHUNK])
                    await asyncio.sleep(CHUNK / 32000)
                await ws.send(json.dumps({"type": "CloseStream"}))
            sending = asyncio.create_task(send())
            async for message in ws:
                event = json.loads(message)
                if event["type"] == "TurnInfo":
                    clip["scores"].append([round(event["audio_window_end"], 2), event["event"],
                                           round(event["end_of_turn_confidence"], 3), event["transcript"]])
                elif event["type"] == "Error":
                    raise RuntimeError(event)
            await sending
        return clip


async def listen_to_all():
    load_dotenv()
    room, made = asyncio.Semaphore(10), []
    with tempfile.TemporaryDirectory() as folder:
        for clip in clips():
            sound, clip["speech"] = sound_of(clip, folder)
            made.append((clip, sound))
    return await asyncio.gather(*(listen(clip, sound, room) for clip, sound in made))


def answer_time(clip, threshold, after=0):
    """When Claire would start to answer, or None if the caller speaks again first."""
    return next((at for at, _, sure, words in clip["scores"] if at > after and words and sure >= threshold), None)


def interrupted(clip, threshold):
    (_, stopped), (again, _) = clip["speech"]
    at = answer_time(clip, threshold)
    return at is not None and at < again


class SpokenCaller:
    """Plays one clip to Claire as if it came from a microphone, and notes when she speaks."""

    def __init__(self, clip, sound):
        self.clip, self.spoke = clip, []
        self.sound = audioop.lin2ulaw(audioop.ratecv(sound, 2, 1, 16000, 8000, None)[0], 2)
        self.at, self.began = -1, None

    def __aiter__(self):
        return self

    async def __anext__(self):
        self.at += 1
        if self.at == 0:
            return json.dumps({"event": "start", "start": {"streamSid": "pauses"}})
        if self.began is None:
            await asyncio.sleep(1.5)  # let Deepgram take the settings
            self.began = time.monotonic()
        start = (self.at - 1) * 640
        if start >= len(self.sound):
            return json.dumps({"event": "stop"})
        await asyncio.sleep(max(0, self.began + (start + 640) / 8000 - time.monotonic()))
        piece = base64.b64encode(self.sound[start:start + 640]).decode()
        return json.dumps({"event": "media", "media": {"track": "inbound", "payload": piece}})

    async def send(self, message):
        if json.loads(message)["event"] == "media" and self.began:
            self.spoke.append(round(time.monotonic() - self.began, 2))

    async def close(self):
        pass


async def call_claire(name, chunk, wait):
    """Every clip as its own call. The greeting is left out, to save credit."""
    main.BUFFER_SIZE, waiting.WAIT = chunk, wait
    room, results = asyncio.Semaphore(8), []
    async def one(clip, sound):
        caller = SpokenCaller(clip, sound)
        async with room:
            await main.handle_call(caller)
        speech = clip["speech"]
        gap = next((s for s in caller.spoke if len(speech) > 1 and speech[0][1] < s < speech[1][1]), None)
        answer = next((round(s - speech[-1][1], 2) for s in caller.spoke if s > speech[-1][1]), None)
        results.append({"setup": name, **clip, "spoke_over_at": gap, "answered_after": answer})

    with tempfile.TemporaryDirectory() as folder:
        database.DB_PATH, call_log.CALLS = Path(folder) / "calls.db", Path(folder) / "calls"
        database.setup()
        settings = main.load_config()
        settings["agent"].pop("greeting")
        chosen = [c for c in clips() if c["pause"] == 2.0 or c["kind"] == "finished" and c["voice"] == VOICES[0]
                  and c["text"] in FINISHED[:4]]
        made = []
        for clip in chosen:
            sound, clip["speech"] = sound_of(clip, folder)
            made.append((clip, sound))
        quiet = contextlib.redirect_stdout(io.StringIO())
        with quiet, mock.patch.object(main, "load_config", lambda: settings):
            await asyncio.gather(*(one(*m) for m in made))
    return results


async def before_and_after():
    wait = waiting.WAIT
    results = await call_claire("before", 3200, 0)
    save(CALLS, results)
    return results + await call_claire("after", 640, wait)


def report_calls(calls):
    lines = ["| | Replies after | Spoke over a 2 s pause |", "| --- | --- | --- |"]
    for setup in ("before", "after"):
        rows = [c for c in calls if c["setup"] == setup]
        waits = [c["answered_after"] for c in rows if c["answered_after"] is not None]
        paused = [c for c in rows if c["pause"]]
        lines.append(f"| {setup} | {statistics.median(waits):.2f} s | {sum(c['spoke_over_at'] is not None for c in paused)} of {len(paused)} |")
    return "\n".join(lines)


def report(saved):
    done = [c for c in saved if c["kind"] in ("finished", "slow")]
    paused = [c for c in saved if c["pause"]]
    lines = ["| Sure enough at | Extra wait after they finish: typical | Slowest | Interrupted a pause of 1 s | 2 s | 3 s |",
             "| --- | --- | --- | --- | --- | --- |"]
    for t in THRESHOLDS:
        waits = [at - c["speech"][-1][1] for c in done if (at := answer_time(c, t)) is not None]
        cut = [f"{sum(interrupted(c, t) for c in paused if c['pause'] == p)} of {sum(c['pause'] == p for c in paused)}"
               for p in PAUSES]
        lines.append(f"| {t} | {statistics.median(waits):.2f} s | {max(waits):.2f} s | {' | '.join(cut)} |"
                     + (f" ({len(done) - len(waits)} never)" if len(waits) < len(done) else ""))
    lines += ["", "| What the caller is doing | " + " | ".join(f"{t}" for t in THRESHOLDS) + " |",
              "| --- |" + " --- |" * len(THRESHOLDS)]
    for kind in PAUSED:
        rows = [c for c in paused if c["kind"] == kind]
        lines.append(f"| {kind} | " + " | ".join(f"{sum(interrupted(c, t) for c in rows)} of {len(rows)}" for t in THRESHOLDS) + " |")
    return "\n".join(lines)


def save(path, rows):
    path.write_text("[\n" + ",\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n]\n")


if __name__ == "__main__":
    if "--listen" in sys.argv:
        save(SAVED, asyncio.run(listen_to_all()))
    if "--calls" in sys.argv:
        save(CALLS, asyncio.run(before_and_after()))
    print(report(json.loads(SAVED.read_text())), end="\n\n")
    print(report_calls(json.loads(CALLS.read_text())))
