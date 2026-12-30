"""Checks that calls are saved, using a temporary folder."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import call_log


class CallLogTest(unittest.TestCase):
    def test_words_and_actions_are_saved_in_order(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(call_log, "CALLS", Path(folder)):
            log = call_log.CallLog("../browser")
            log.record({"type": "ConversationText", "role": "user", "content": "Hi"}, {})
            log.record({"type": "FunctionCallRequest", "functions": [
                {"id": "a", "name": "find_visits", "arguments": "{}"}]}, {"a": {"visits": []}})
            log.record({"type": "FunctionCallCancelled", "functions": [{"name": "find_visits"}]}, {})
            files = list(Path(folder).iterdir())
            lines = [json.loads(line) for line in files[0].read_text().splitlines()]
        self.assertEqual(len(files), 1)
        self.assertEqual([line["type"] for line in lines],
                         ["call_started", "caller", "action", "result_dropped"])
        self.assertEqual(lines[0]["source"], "browser")
        self.assertEqual(lines[1]["text"], "Hi")
        self.assertEqual(lines[2]["arguments"], {})
        self.assertEqual(lines[2]["result"], {"visits": []})


if __name__ == "__main__":
    unittest.main()
