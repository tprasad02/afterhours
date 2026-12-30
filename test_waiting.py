"""Checks that Claire waits for callers who haven't finished, and for nobody else."""
import asyncio
import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import waiting
from waiting import ReplyHolder, sounds_unfinished


class UnfinishedTest(unittest.TestCase):
    def test_unfinished_words(self):
        for heard in (["My phone number is"], ["Hi. So, like,"], ["Actually,"], ["My bathroom sink is"], ["I can do Tuesday or"],
                      ["Five five five"], ["Five five five", "zero one zero"]):
            self.assertTrue(sounds_unfinished(heard), heard)

    def test_finished_words(self):
        for heard in (["Yes please."], ["No."], ["The light in my closet doesn't come on."], ["1 PM works."], ["Three."], [],
                      ["Five five five", "zero one zero", "zero one zero one."], ["It's Maya Torres, 555 010 0101."],
                      ["Let me check my calendar."]):  # she says "Take your time" to that one
            self.assertFalse(sounds_unfinished(heard), heard)

    def test_real_calls_are_hardly_ever_slowed_down(self):
        slowed = answered = 0
        # The 12 voice tests. Later calls paused on purpose, to test the waiting.
        for path in sorted(Path("evals/calls").glob("2026-12-29*.jsonl"))[:12]:
            lines, heard = [json.loads(l) for l in path.read_text().splitlines()], []
            for i, line in enumerate(lines):
                if line["type"] == "caller":
                    heard.append(line["text"])
                    after = next((l["type"] for l in lines[i + 1:] if l["type"] in ("agent", "caller_started_speaking")), "")
                    answered += after == "agent"
                    slowed += after == "agent" and sounds_unfinished(heard)
        self.assertLessEqual(slowed, answered * .05)


class ReplyHolderTest(unittest.TestCase):
    def play(self, heard, then, alert_id=None):
        """What the caller hears if Claire replies at once, and then(replies) happens."""
        said, dropped = [], []

        async def deliver(words):
            said.append(words)

        async def go():
            replies = ReplyHolder(dropped=lambda: dropped.append(True))
            replies.caller_said(SimpleNamespace(heard=heard, alert_id=alert_id))
            await replies.send(deliver, "one")
            await replies.send(deliver, "two")
            await then(replies, said)
            await asyncio.sleep(.1)

        with patch.object(waiting, "WAIT", .05):
            asyncio.run(go())
        return said, dropped

    async def nothing(self, replies, said):
        pass

    async def carry_on(self, replies, said):
        replies.caller_carried_on()

    async def nothing_yet(self, replies, said):
        self.assertEqual(said, [])

    def test_a_finished_caller_is_answered_at_once(self):
        async def already(replies, said):
            self.assertEqual(said, ["one", "two"])
        self.play(["Yes please."], already)

    def test_an_unfinished_caller_gets_a_moment_then_the_whole_reply(self):
        self.assertEqual(self.play(["My number is"], self.nothing_yet), (["one", "two"], []))

    def test_a_caller_who_carries_on_never_hears_the_reply(self):
        self.assertEqual(self.play(["My number is"], self.carry_on), ([], [True]))

    def test_emergencies_never_wait(self):
        self.assertEqual(self.play(["It's coming through the"], self.carry_on, alert_id=1), (["one", "two"], []))


if __name__ == "__main__":
    unittest.main()
