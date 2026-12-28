"""Checks that an action's result survives the caller talking over it."""
import asyncio
import json
import unittest
from unittest.mock import patch

import main


class FakeSocket:
    def __init__(self):
        self.sent = []

    async def send(self, message):
        self.sent.append(json.loads(message))


class CancelledResultTest(unittest.TestCase):
    def run_events(self, *later):
        deepgram = FakeSocket()
        request = {"type": "FunctionCallRequest",
                   "functions": [{"id": "a", "name": "book_repair", "arguments": "{}"}]}

        async def go():
            for event in (request, *later):
                await main.handle_text_message(event, FakeSocket(), deepgram, "test")

        with patch.dict(main.FUNCTION_MAP, book_repair=lambda: {"booking_id": 7}), \
                patch("builtins.print"):
            asyncio.run(go())
        return [m for m in deepgram.sent if m["type"] == "UpdatePrompt"]

    cancelled = {"type": "FunctionCallCancelled", "functions": [{"id": "a", "name": "book_repair"}]}
    confirmed = {"type": "FunctionCallResponse", "id": "a"}

    def test_cancelled_result_is_given_back(self):
        updates = self.run_events(self.cancelled)
        self.assertEqual(len(updates), 1)
        self.assertIn('{"booking_id": 7}', updates[0]["prompt"])

    def test_confirmed_result_is_not_repeated(self):
        self.assertEqual(self.run_events(self.confirmed), [])
        self.assertEqual(main.unconfirmed_results, {})


if __name__ == "__main__":
    unittest.main()
