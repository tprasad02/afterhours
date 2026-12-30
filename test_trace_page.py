"""Checks that the developer's trace page works, and only on this computer."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import trace_page
import web

HERE = f"localhost:{trace_page.PORT}"
LINES = [{"seconds": 0.0, "type": "call_started", "at": "2026-12-29T12:00:00"},
         {"seconds": 2.0, "type": "caller", "text": "My sink leaks"},
         {"seconds": 3.0, "type": "memory_recalled", "what": "sink", "used_for": "test"},
         {"seconds": 4.0, "type": "reply_delay", "delay": 1.5}]


class TracePageTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.calls = Path(folder.name) / "calls"
        self.calls.mkdir()
        (self.calls.parent / "secret.jsonl").write_text('{"type": "secret"}\n')
        # The last line is only half written, as it can be during a call.
        (self.calls / "one.jsonl").write_text("".join(json.dumps(l) + "\n" for l in LINES) + '{"seconds": 5')
        patched = patch.object(trace_page, "CALLS", self.calls)
        patched.start()
        self.addCleanup(patched.stop)

    def get(self, target, host=HERE):
        status, body, _ = trace_page.answer(host, target)
        return int(status), body

    def test_a_call_and_its_summary(self):
        self.assertEqual(json.loads(self.get("/call?id=one")[1]), LINES)
        call, = json.loads(self.get("/calls")[1])
        self.assertEqual((call["first"], call["recalled"], call["typical_delay"]), ("My sink leaks", 1, 1.5))

    def test_only_saved_calls_can_be_read(self):
        for id in ("../secret", "..%2Fsecret", "/etc/passwd", ""):
            self.assertEqual(self.get(f"/call?id={id}")[0], 404)

    def test_other_names_for_this_computer_are_refused(self):
        for host in ("example.com", "my-tunnel.ngrok.app", ""):
            self.assertEqual(self.get("/calls", host)[0], 403)

    def test_the_tenant_and_staff_server_knows_nothing_about_it(self):
        source = Path(web.__file__).read_text() + web.FOLDER.joinpath("index.html").read_text()
        self.assertNotIn("trace", source.lower())
        self.assertNotEqual(web.PORT, trace_page.PORT)


if __name__ == "__main__":
    unittest.main()
