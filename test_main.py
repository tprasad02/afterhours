"""Checks that an action's result survives the caller talking over it."""
import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import database
import main
from call import Call, FUNCTION_MAP


class FakeSocket:
    def __init__(self):
        self.sent = []

    async def send(self, message):
        self.sent.append(json.loads(message))


class CancelledResultTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addCleanup(setattr, database, "DB_PATH", database.DB_PATH)
        database.DB_PATH = Path(folder.name) / "test.db"

    def run_events(self, *later):
        deepgram = FakeSocket()
        self.call = Call()
        self.call.tenant_id = 1
        request = {"type": "FunctionCallRequest",
                   "functions": [{"id": "a", "name": "book_repair", "arguments": "{}"}]}

        async def go():
            for event in (request, *later):
                await main.handle_text_message(event, FakeSocket(), deepgram, "test", self.call)

        with patch.dict(FUNCTION_MAP, book_repair=lambda tenant_id, urgency: {"booking_id": 7}), \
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
        self.assertEqual(self.call.results, {})


class FakeDeepgram(FakeSocket):
    """Plays its events, then goes quiet, as a stalled connection does."""
    def __init__(self, *events):
        super().__init__()
        self.events = list(events)

    async def send(self, message):
        self.sent.append(json.loads(message) if isinstance(message, str) else message)

    async def close(self):
        pass

    def __aiter__(self):
        return self

    async def __anext__(self):
        await asyncio.sleep(0)
        if not self.events:
            await asyncio.Future()
        return json.dumps(self.events.pop(0))


class FakeCaller(FakeSocket):
    """Starts a call and hangs up after a second, or when the call is closed."""
    def __init__(self):
        super().__init__()
        self.messages = [{"event": "start", "start": {"streamSid": "test"}}]

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self.messages:
            return json.dumps(self.messages.pop())
        await asyncio.sleep(1)
        raise StopAsyncIteration

    async def close(self):
        pass


class LostConnectionTest(unittest.TestCase):
    said = {"type": "History", "role": "user", "content": "8 AM works"}
    request = {"type": "FunctionCallRequest",
               "functions": [{"id": "a", "name": "book_repair", "arguments": "{}"}]}
    error = {"type": "Error", "description": "We waited too long", "code": "CLIENT_MESSAGE_TIMEOUT"}

    def call(self, *connections):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.bookings, self.shown = 0, []
        self.unused = list(connections)

        async def connect():
            return self.unused.pop(0)

        async def show(caller, event, call):
            self.shown.append(event)

        def book(self_, name, arguments):
            self.bookings += 1
            return {"booking_id": 7}

        with patch.object(main, "sts_connect", connect), patch.object(main, "STALL", 0.1), \
                patch.object(main, "load_config", lambda: {"agent": {"greeting": "Hi"}}), \
                patch.object(main.Call, "run", book), \
                patch("call_log.CALLS", Path(folder.name)), patch("builtins.print"):
            asyncio.run(main.handle_call(FakeCaller(), show))

    def carried_on(self, first):
        second = FakeDeepgram()
        self.call(first, second)
        agent = second.sent[0]["agent"]
        self.assertEqual(agent["greeting"], main.CARRY_ON)
        self.assertEqual(self.bookings, 1)
        self.assertNotIn("Error", [event["type"] for event in self.shown])
        messages = agent["context"]["messages"]
        self.assertEqual(messages[0], self.said)
        self.assertEqual(json.loads(messages[1]["function_calls"][0]["response"]), {"booking_id": 7})
        self.assertEqual(len(messages), 2)

    def test_an_error_leads_to_a_new_connection_that_knows_what_happened(self):
        self.carried_on(FakeDeepgram(self.said, self.request, self.error))

    def test_a_silent_stall_is_noticed(self):
        self.carried_on(FakeDeepgram(self.said, self.request))

    def test_it_gives_up_politely(self):
        self.call(*[FakeDeepgram(self.said, self.error) for _ in range(6)])
        self.assertEqual(len(self.unused), 6 - 1 - main.RECONNECTS)
        self.assertEqual(self.shown[-1]["description"], "The line dropped. Please call again.")

    def test_a_first_connection_that_never_worked_is_not_tried_again(self):
        self.call(FakeDeepgram(self.error), FakeDeepgram())
        self.assertEqual(len(self.unused), 1)

    def test_silence_from_the_caller_keeps_the_line_open(self):
        deepgram = FakeDeepgram()
        with patch.object(main, "KEEP_ALIVE", 0.1):
            self.call(deepgram)
        self.assertIn({"type": "KeepAlive"}, deepgram.sent)


if __name__ == "__main__":
    unittest.main()
