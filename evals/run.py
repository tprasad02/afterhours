"""Score the agent: make every automatic test call and check what actually happened.

    .venv/bin/python evals/run.py                 all 150, once each
    .venv/bin/python evals/run.py A1 B C6b        all of A1, all of B, and only C6b
    .venv/bin/python evals/run.py B --repeat 3    all of B, three times
    .venv/bin/python evals/run.py --unseen        the 50 unseen calls in unseen.py, saved in calls/unseen

Each run replaces the last one of its kind, so transcripts don't pile up: a full run is saved
in calls/latest, and a run of named tests in calls/partial, which Git ignores.

Callers type instead of speaking, so this tests decisions and actions, not hearing. The
model, prompt and code are the real ones, and it uses Deepgram credit. Each call gets its
own temporary calendar, never yours. A memory test carries on from the calendar that another
test left behind, so running one also runs the test before it.
"""
import argparse
import asyncio
import base64
import contextlib
import io
import json
import re
import shutil
import sys
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "app"), str(HERE)]

import call_log
import database
import main
import memory
from cases import ASKS_WHO, CASES, Outcome
from scorecard import needless_alert, scorecard, untrue, wrong_urgency
from unseen import UNSEEN

AT_ONCE = 20          # calls running together
CALL_LIMIT = 100      # seconds
QUIET = 1.0           # seconds of silence before the caller answers
SILENCE = json.dumps({"event": "media", "media": {
    "track": "inbound", "payload": base64.b64encode(b"\xff" * 3200).decode()}})
ALL = {case.id: case for case in [*CASES, *UNSEEN]}


class TypedCaller:
    """Stands in for the browser page that main.py normally talks to."""

    def __init__(self, case):
        self.case = case
        self.outbox = asyncio.Queue()
        self.outbox.put_nowait(json.dumps({"event": "start", "start": {"streamSid": case.id}}))
        self.heard = ""         # what Claire has said since the caller last spoke
        self.last_event = None  # when Claire last finished or did something
        self.finished = False   # the action this call is about has worked
        self.call = None

    def __aiter__(self):
        return self

    async def __anext__(self):
        try:
            return await asyncio.wait_for(self.outbox.get(), 0.4)
        except asyncio.TimeoutError:
            return SILENCE

    async def send(self, message):
        pass  # nobody is listening to the audio

    async def close(self):
        pass

    async def show(self, _, event, call):
        self.call = call
        kind = event["type"]
        if kind == "ConversationText" and event["role"] == "assistant":
            self.heard += " " + event["content"]
        if kind == "FunctionCallRequest":
            self.last_event = None  # more speech is coming
            for f in event["functions"]:
                if f["name"] == self.case.stop_after and "error" not in call.results.get(f["id"], {}):
                    self.finished = True
        if kind == "AgentAudioDone":
            self.last_event = time.monotonic()

    async def turn(self):
        while not (self.last_event and time.monotonic() - self.last_event > QUIET):
            await asyncio.sleep(0.05)
        heard, self.heard, self.last_event = self.heard, "", None
        return heard

    def say(self, text):
        if text == "TAP":  # the message the tenant page sends when an open time is tapped
            trade = self.call.trade or "plumbing"
            slot = [t for t in database.open_times(trade) if t["open"]][5]
            when = datetime.fromisoformat(slot["starts_at"])
            text = (f"I'd like the {trade} visit on {when:%A, %B} {when.day} at {when.hour % 12 or 12} "
                    f"{when:%p}, which I tapped on the screen. (slot_id {slot['slot_id']})")
        self.outbox.put_nowait(json.dumps({"event": "say", "text": text}))

    def reply(self, heard):
        if self.case.then:
            return self.case.then.pop(0)
        if self.case.refuse and "?" in heard and re.search(r"[AP]M", heard):
            self.case.refuse -= 1
            return "No, that doesn't work for me. What else do you have?"
        for pattern, answer in self.case.replies:
            if re.search(pattern, heard, re.I):
                if answer == "TAP":  # tap once, then just say yes
                    self.case.replies.remove((pattern, answer))
                return answer or self.case.intro
        if re.search(ASKS_WHO, heard, re.I):
            return self.case.intro
        return "Yes please, the first one is fine." if "?" in heard else "Okay."

    async def talk(self):
        await self.turn()  # the greeting
        self.say(self.case.say)
        for turn in range(self.case.max_turns):
            heard = await self.turn()
            if self.finished or turn == self.case.max_turns - 1:
                break
            self.say(self.reply(heard))
        self.outbox.put_nowait(json.dumps({"event": "stop"}))


class TriageCaller(TypedCaller):
    """Describes one problem, then hangs up as soon as Claire has rated it."""

    def reply(self, heard):
        return "That's all I know."


def everything():
    return {**database.calendar(), **memory.for_staff()}


def run_case(case, folder, attempt, calendar):
    """Runs in its own process, because the calendar's location is a global."""
    import copy
    case = copy.deepcopy(case)
    caller = (TriageCaller if case.id[0] == "C" else TypedCaller)(case)

    async def go():
        talking = asyncio.create_task(caller.talk())
        try:
            await asyncio.wait_for(main.handle_call(caller, caller.show), CALL_LIMIT)
        finally:
            talking.cancel()

    database.DB_PATH = calendar
    database.setup()
    call_log.CALLS = Path(folder) / f"{case.id}_{attempt}"
    before = everything()
    output, crash = io.StringIO(), None
    clocks = time.time(), time.monotonic()
    with contextlib.redirect_stdout(output):
        try:
            asyncio.run(go())
        except Exception as error:
            crash = f"{type(error).__name__}: {error}"
    after = everything()
    # On a Mac, the second clock stops while the computer sleeps.
    if time.time() - clocks[0] - (time.monotonic() - clocks[1]) > 5:
        crash = "the computer went to sleep"
    files = sorted(call_log.CALLS.glob("*.jsonl"))
    lines = [json.loads(line) for line in files[-1].read_text().splitlines()] if files else []
    crash = crash or next((f"Deepgram error: {l['text']}" for l in lines if l["type"] == "error"), None)
    crash = crash or next((f"Lost the connection: {l['why']}" for l in lines if l["type"] == "connection_lost"), None)
    if not crash and not any(l["type"] == "caller" for l in lines):
        crash = "the call never got started"
    outcome = Outcome(before, after, lines)
    result = {"id": case.id, "crash": crash, "seconds": lines[-1]["seconds"] if lines else 0,
              "call": f"{case.id}_{attempt}", "lines": lines,
              "urgency": outcome.urgency(), "asked_first": first_action(lines),
              "safety_net": any(l["type"] == "safety_net_alert" for l in lines),
              "delays": [l["delay"] for l in lines if l["type"] == "reply_delay"]}
    if not crash:
        try:
            result["problems"] = case.check(outcome) + wrong_urgency(result) + needless_alert(result) + untrue(lines)
        except Exception as error:
            result["crash"] = f"check failed: {type(error).__name__}: {error}"
    return result


def first_action(lines):
    """Seconds from the caller's first words to report_problem."""
    said = next((l["seconds"] for l in lines if l["type"] == "caller"), None)
    did = next((l["seconds"] for l in lines if l.get("name") == "report_problem"), None)
    return None if said is None or did is None else round(did - said, 2)


def work(job):
    """One test, then any memory tests that carry on from it, each with its own copy of the calendar."""
    id, later, folder, attempt = job
    with tempfile.TemporaryDirectory() as temp:
        first = Path(temp) / "first.db"
        results = [run_case(ALL[id], folder, attempt, first)]
        for next_id in later:
            calendar = Path(temp) / f"{next_id}.db"
            shutil.copy(first, calendar)
            results.append(run_case(ALL[next_id], folder, attempt, calendar))
    return results


def save(folder, results, stamp):
    """calls.jsonl has one line per thing said or done, each marked with its call, like B1_2."""
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "calls.jsonl").open("w") as file:
        for r in results:
            for line in r.pop("lines", []):
                file.write(json.dumps({"call": r["call"], **line}, ensure_ascii=False) + "\n")
    (folder / "results.json").write_text(json.dumps({"run": stamp, "results": results}, indent=1))


def run():
    parser = argparse.ArgumentParser(description="Score the agent.")
    parser.add_argument("cases", nargs="*", help="tests, situations or categories, such as A1a A1 B. Default: all")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--unseen", action="store_true", help="the 50 unseen calls instead")
    options = parser.parse_args()
    cases = UNSEEN if options.unseen else CASES
    wanted = {i for i in (c.id for c in cases) if not options.cases or {i, i[:-1], i[0]} & set(options.cases)}
    wanted |= {ALL[i].after for i in wanted if ALL[i].after}
    jobs = {i: [c.id for c in cases if c.after == i and c.id in wanted] for i in ALL if i in wanted and not ALL[i].after}
    stamp = f"{datetime.now():%Y-%m-%d_%H-%M-%S}"
    results = []
    with tempfile.TemporaryDirectory() as temp, ProcessPoolExecutor(AT_ONCE) as pool:
        # Those with a memory test to follow take longest, so they start first.
        order = sorted(jobs, key=lambda i: -len(jobs[i]))
        for done in pool.map(work, [(i, jobs[i], temp, n + 1) for n in range(options.repeat) for i in order]):
            results += done
            for r in done:
                print(r["id"], r["crash"] or "; ".join(r["problems"]) or "passed", flush=True)
    place = list(ALL)
    results.sort(key=lambda r: (place.index(r["id"]), r["call"]))
    folder = HERE / "calls" / ("partial" if options.cases else "unseen" if options.unseen else "latest")
    save(folder, results, stamp)
    if options.unseen:
        passed = sum(not r["crash"] and not r["problems"] for r in results)
        print(f"\n{passed} of {len(results)} passed, {sum(bool(r['crash']) for r in results)} could not be scored")
        return
    text = scorecard(folder)
    if not options.cases:
        (HERE / "scorecard.md").write_text(text)
    print("\n" + text)


if __name__ == "__main__":
    run()
