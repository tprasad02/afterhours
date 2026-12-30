"""Checks what is remembered between calls, and that the guardrails hold. Uses a temporary database."""
import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

import database
import memory
import urgency
from call import Call

NUMBERS = {"Maya Torres": "0101", "Sam Okafor": "0102", "Priya Nair": "0103", "Leo Martin": "0104", "Grace Kim": "0105"}
SINK = "Kitchen sink is leaking"


class MemoryTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addCleanup(setattr, database, "DB_PATH", database.DB_PATH)
        database.DB_PATH = Path(folder.name) / "test.db"
        database.setup()

    def identify(self, call, name="Maya Torres"):
        return call.run("find_tenant", {"name": name, "phone": ["555", "010", NUMBERS[name]]})

    def report(self, call, problem=SINK, kind="ordinary_leak_or_damp", trade="plumbing"):
        call.hear("user", problem)
        return call.run("report_problem", {"problem": problem, "kind": kind, "trade": trade})

    def call(self, problem=SINK, name="Maya Torres", book=False, **details):
        """One whole call: say what is wrong, say who is calling, and maybe book."""
        call = Call("test")
        first = self.report(call, problem, **details)
        found = self.identify(call, name)
        if book:
            slot = found.get("open_times", first["open_times"])[0]["slot_id"]
            return call, call.run("book_repair", {"slot_id": slot, "problem": problem})
        return call, found

    def test_a_first_call_brings_nothing_up(self):
        _, found = self.call()
        self.assertEqual(set(found), {"tenant_id", "name", "next"})

    def test_an_unbooked_problem_is_remembered(self):
        self.call()
        _, found = self.call("My kitchen sink is dripping again")
        self.assertIn("called about your kitchen sink earlier today, and we didn't book", found["say_exactly"])
        self.assertIn(found["open_times"][0]["time"], found["say_exactly"])

    def test_nothing_is_recalled_before_the_caller_is_identified(self):
        self.call()
        call = Call()
        said = json.dumps(self.report(call))
        for name, number in (("Maya Torres", "9999"), ("Sam", "0101")):
            said += json.dumps(call.run("find_tenant", {"name": name, "phone": ["555", "010", number]}))
        self.assertNotIn("remember", said)
        self.assertFalse(any(n["type"].startswith("memory_recalled") for n in call.notes))
        self.assertIn("error", call.run("forget_preferences", {}))

    def test_nobody_gets_another_tenants_memories(self):
        call = Call()
        call.hear("user", "I have a dog, and mornings are best for me")
        self.identify(call)
        call.run("remember_preference", {"best_time": "morning", "note": "has a dog"})
        self.call()
        _, found = self.call(name="Sam Okafor", problem="My bathroom sink is leaking")
        self.assertNotIn("dog", json.dumps(found))
        self.assertNotIn("say_exactly", found)

    def test_a_second_visit_for_the_same_thing_is_checked_first(self):
        _, booked = self.call(book=True)
        call, found = self.call("The kitchen sink is still leaking")
        self.assertIn("already have a visit for your kitchen sink", found["say_exactly"])
        self.assertIn(booked["time"], found["say_exactly"])
        again = self.report(call, "Kitchen sink is leaking, same as before")
        self.assertNotIn("say_exactly", again)
        moved = call.run("reschedule_visit", {"booking_id": booked["booking_id"],
                                              "slot_id": again["open_times"][-1]["slot_id"]})
        self.assertIn("new_time", moved)

    def test_a_different_sink_is_a_different_problem(self):
        self.assertTrue(memory.same_thing("Kitchen sink leaking", "the sink is dripping"))
        self.assertTrue(memory.same_thing("bathroom faucet drips", "Bathroom tap leaking"))
        self.assertFalse(memory.same_thing("Kitchen sink leaking", "Bathroom sink leaking"))
        self.assertFalse(memory.same_thing("Closet door came off", "Front door is stuck"))
        self.assertFalse(memory.same_thing("It is broken", "Something is broken"))

    def test_the_third_report_of_the_same_thing_goes_to_staff(self):
        _, found = self.call("My bathroom sink is leaking", "Grace Kim")
        self.assertIn("2 visits for your bathroom sink already, so I've told the staff", found["say_exactly"])
        self.call("My bathroom sink is leaking", "Grace Kim")
        flags = memory.for_staff()["flags"]
        self.assertEqual([(f["tenant"], f["times"]) for f in flags], [("Grace Kim", 3)])

    def test_preferences_choose_the_time_offered(self):
        call = Call()
        self.identify(call)
        call.hear("user", "Afternoons are best for me")
        call.run("remember_preference", {"best_time": "afternoon"})
        _, found = self.call()
        self.assertIn("You told me afternoons are best", found["say_exactly"])
        self.assertIn("PM", found["open_times"][0]["time"])
        self.assertIn("forgotten", call.run("forget_preferences", {}))
        self.assertEqual(memory.preferences(1), {})

    def test_what_they_ask_for_now_beats_what_they_said_before(self):
        memory.save_preferences(1, best_time="afternoon")
        for words in ("My kitchen sink is leaking, can you come at eight o'clock?", "My kitchen sink leaks. Is Friday free?"):
            self.assertNotIn("afternoon", self.call(words)[1].get("say_exactly", ""))

    def test_a_preference_said_before_the_name_is_kept(self):
        call = Call()
        call.hear("user", "My sink leaks, and I can only do mornings")
        self.assertIn("status", call.run("remember_preference", {"best_time": "morning"}))
        self.assertEqual(memory.preferences(1), {})
        self.identify(call)
        self.assertEqual(memory.preferences(1), {"best_time": "morning"})

    def test_code_hears_preferences_the_model_misses(self):
        for words, kept in (
            ("My sink leaks. Please note that I have a dog.", {"note": "has a dog"}),
            ("We've got two big dogs, and afternoons are always best for me", {"note": "has two big dogs", "best_time": "afternoon"}),
            ("I can only do mornings.", {"best_time": "morning"}),
            ("Mornings are not good for me", {}), ("Can you come in the morning?", {}),
            ("Please forget what I said about mornings being best", {}), ("I have a leak", {}),
        ):
            self.assertEqual(memory.preferences_in(words), kept, words)
        call = Call()
        call.hear("user", "I have a dog")
        self.identify(call)
        self.assertEqual(memory.preferences(1), {"note": "has a dog"})

    def test_only_the_callers_own_safe_words_are_kept(self):
        call = Call()
        self.identify(call)
        call.hear("user", "The door code is 4821 and I have a dog called Biscuit")
        for bad in ({"note": "door code is 4821"}, {"note": "allergic to penicillin"}, {"best_time": "morning"}, {}):
            self.assertIn("error", call.run("remember_preference", bad), bad)
        self.assertIn("kept", call.run("remember_preference", {"note": "has a dog"}))

    def test_memory_never_changes_how_urgent_a_problem_is(self):
        self.call()
        memory.save_preferences(1, best_time="afternoon", note="has a dog")
        for kind in urgency.KINDS:
            for name in ("Maya Torres", "Sam Okafor"):  # one with memories, and one without
                call = Call()
                before = self.report(call, "Kitchen sink trouble", kind)["urgency"]
                found = self.identify(call, name)
                self.assertEqual(before, urgency.level(kind))
                self.assertEqual(self.report(call, "Kitchen sink trouble", kind)["urgency"], before)
                if before != "non_emergency":
                    self.assertNotIn("afternoon", found.get("say_exactly", ""))
                    self.assertNotIn("remember you", found.get("say_exactly", ""))

    def test_unfinished_business_is_raised_once_after_booking(self):
        self.call("My closet door came off", kind="general_repair", trade="general")
        _, booked = self.call(book=True)
        self.assertIn("told us about your closet door earlier today, and nothing was booked", booked["next"])
        _, booked = self.call("The bedroom window is stuck", kind="general_repair", trade="general", book=True)
        self.assertNotIn("next", booked)

    def test_an_earlier_problem_is_not_explained_twice(self):
        self.call("The knob fell off my door. Mornings are always best", kind="general_repair", trade="general")
        call, booked = self.call(book=True)
        self.assertIn("told us about your door earlier today", booked["next"])
        again = self.report(call, "The knob fell off my door", "general_repair", "general")
        self.assertNotIn("I remember", again["say_exactly"])
        self.assertNotIn("You told me", again["say_exactly"])
        self.assertTrue(again["say_exactly"].startswith("How about "), again["say_exactly"])

    def test_a_caller_who_only_gives_a_name_is_asked_about_unfinished_business(self):
        self.call()
        self.assertIn("Are you calling about your kitchen sink from earlier today?", self.identify(Call())["next"])
        moving = Call()
        moving.hear("user", "I need to move my visit")
        self.assertNotIn("next", self.identify(moving))

    def test_a_second_problem_does_not_replace_the_first(self):
        call, _ = self.call()
        self.report(call, "Also, my closet door came off", "general_repair", "general")
        self.report(call, "Sorry, I meant the bedroom door", "general_repair", "general")
        self.assertEqual([r["problem"] for r in memory.past_reports(1)], ["Sorry, I meant the bedroom door", SINK])

    def test_a_cancelled_visit_is_not_unfinished_business(self):
        call, booked = self.call(book=True)
        call.hear("user", "Please cancel it")
        call.run("cancel_visit", {"booking_id": booked["booking_id"]})
        self.assertNotIn("next", self.identify(Call()))
        self.assertIn("you cancelled a visit for your kitchen sink", self.call()[1]["say_exactly"])

    def test_a_memory_failure_never_hides_a_booking(self):
        call = Call()
        first = self.report(call)
        self.identify(call)
        with database.connect() as db:
            db.execute("DROP TABLE reports")
        booked = call.run("book_repair", {"slot_id": first["open_times"][0]["slot_id"], "problem": SINK})
        self.assertIn("booking_id", booked)
        self.assertEqual(call.notes[-1]["type"], "memory_failed")

    def test_old_calls_fade(self):
        self.call()
        with database.connect() as db:
            db.execute("UPDATE reports SET created_at = ? WHERE tenant_id = 1",
                       ((datetime.now() - timedelta(days=200)).isoformat(),))
        self.assertNotIn("say_exactly", self.call()[1])

    def test_only_staff_see_a_pattern_in_a_building(self):
        for name in ("Priya Nair", "Leo Martin", "Grace Kim"):
            _, found = self.call("The heating is off", name, kind="no_heat", trade="heating")
            self.assertNotRegex(json.dumps(found), "Birch|other home|neighbor|pattern")
        self.assertEqual(memory.for_staff()["patterns"],
                         [{"building": "48 Birch Lane", "kind": "no_heat", "homes": ["apartment 2C", "apartment 7D"]}])
        self.assertNotIn("reports", database.tenant_view(3))


if __name__ == "__main__":
    unittest.main()
