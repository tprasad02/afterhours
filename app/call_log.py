"""Save every call to evals/calls, so that nothing said or done is lost.

Each call is one file with one JSON object per line. Lines are written as things
happen, so a crash or a closed browser still leaves everything up to that moment.
"""
import hashlib
import json
import re
import time
from datetime import datetime
from pathlib import Path

CALLS = Path(__file__).resolve().parent.parent / "evals" / "calls"
CONFIG = Path(__file__).with_name("config.json")


class CallLog:
    def __init__(self, source):
        source = re.sub(r"\W", "", str(source))[:20] or "unknown"
        now = datetime.now()
        self.started = time.monotonic()
        self.stages = {}  # where the time went in the reply being prepared
        CALLS.mkdir(parents=True, exist_ok=True)
        self.path = CALLS / f"{now:%Y-%m-%d_%H-%M-%S-%f}_{source}.jsonl"
        config = CONFIG.read_bytes()
        self.write("call_started", at=now.isoformat(timespec="seconds"), source=source,
                   model=json.loads(config)["agent"]["think"]["provider"]["model"],
                   # Changes whenever config.json does, to compare versions of the prompt.
                   config=hashlib.sha256(config).hexdigest()[:8])

    def write(self, type, **details):
        line = {"seconds": round(time.monotonic() - self.started, 2), "type": type, **details}
        with self.path.open("a") as file:
            file.write(json.dumps(line, ensure_ascii=False) + "\n")

    def record(self, event, results):
        """Save one Deepgram event. results holds what each action returned, by id."""
        kind = event["type"]
        if kind == "ConversationText":
            self.write("caller" if event["role"] == "user" else "agent", text=event["content"])
        elif kind == "FunctionCallRequest":
            for call in event["functions"]:
                self.write("action", name=call["name"], arguments=json.loads(call["arguments"] or "{}"),
                           result=results.get(call["id"]))
        elif kind == "FunctionCallCancelled":
            self.write("result_dropped", names=[f["name"] for f in event["functions"]])
        elif kind == "UserStartedSpeaking":
            self.write("caller_started_speaking")
        elif kind == "AgentAudioDone":
            self.write("agent_audio_sent")
        elif kind == "LatencyReport":
            for field, stage in (("ttt_text_latency", "model"), ("tts_latency", "voice")):
                if field in event:
                    self.stages[stage] = round(event[field], 2)
            if "total_latency" in event:
                self.write("reply_delay", delay=round(event["total_latency"], 2), **self.stages)
                self.stages = {}
        elif kind in ("Error", "Warning"):
            self.write(kind.lower(), text=event.get("description"), code=event.get("code"))
