"""The developer's trace page: every step of every call, as it happens.

    .venv/bin/python app/trace_page.py

It runs separately from web.py and on its own port, so nothing on the tenant or staff pages
leads to it, and sharing those pages never shares this one. It only reads saved transcripts.
"""
import asyncio
import json
from http import HTTPStatus
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import websockets

from call_log import CALLS

PORT = 8011
PAGE = Path(__file__).with_name("pages") / "trace.html"
TESTS = "latest/calls.jsonl"  # the last full run of the automatic tests, all in one file


def read(path):
    """Whole lines only: the last one may still be being written."""
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text().splitlines(True) if line.endswith("\n")]


def all_calls():
    """Every saved call by id: real ones newest first, then the automatic tests."""
    # New calls, then the ones filed in evals/calls/voice and evals/calls/practice.
    files = [p for pattern in ("*.jsonl", "voice/*.jsonl", "practice/*.jsonl") for p in CALLS.glob(pattern)]
    calls = {p.stem: read(p) for p in sorted(files, key=lambda p: p.stem, reverse=True)}
    for line in read(CALLS / TESTS):
        calls.setdefault(f"test {line['call']}", []).append(line)
    return calls


def summary(id, lines):
    delays = sorted(l["delay"] for l in lines if l["type"] == "reply_delay")
    types = [l["type"] for l in lines]
    return {"id": id, "test": id.startswith("test "),
            "at": next((l["at"] for l in lines if l["type"] == "call_started"), ""),
            "first": next((l["text"] for l in lines if l["type"] == "caller" and l["text"].strip()), "(nobody spoke)"),
            "seconds": lines[-1]["seconds"] if lines else 0,
            "actions": types.count("action"), "recalled": types.count("memory_recalled"),
            "alert": any(l["type"] == "safety_net_alert" or (l.get("result") or {}).get("alert_id") for l in lines),
            "typical_delay": delays[len(delays) // 2] if delays else None}


def answer(host, target):
    """(status, body, content type) for one request."""
    url = urlsplit(target)
    if host not in (f"localhost:{PORT}", f"127.0.0.1:{PORT}"):  # reached through some other name
        return HTTPStatus.FORBIDDEN, "This page only opens on this computer.\n", "text/plain"
    if url.path == "/":
        return HTTPStatus.OK, PAGE.read_text(), "text/html; charset=utf-8"
    if url.path == "/calls":
        return HTTPStatus.OK, json.dumps([summary(*c) for c in all_calls().items()]), "application/json"
    if url.path == "/call":
        # Looked up in the list, so an id can't point at any other file.
        lines = all_calls().get(parse_qs(url.query).get("id", [""])[0])
        if lines is not None:
            return HTTPStatus.OK, json.dumps(lines), "application/json"
    return HTTPStatus.NOT_FOUND, "Not found\n", "text/plain"


def serve(connection, request):
    status, body, content_type = answer(request.headers.get("Host", ""), request.path)
    response = connection.respond(status, body)
    del response.headers["Content-Type"]
    response.headers["Content-Type"] = content_type
    return response


async def run():
    async with websockets.serve(lambda ws: None, "localhost", PORT, process_request=serve):
        print(f"Trace page: http://localhost:{PORT}\nPress Control+C to stop.")
        await asyncio.Future()


if __name__ == "__main__":
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass
