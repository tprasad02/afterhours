"""Checks what one call may do and see, using a temporary database."""
import json
import tempfile
import unittest
from pathlib import Path

import database
from call import Call, day_wanted, hour_wanted, phones_heard

MAYA = {"phone": ["555", "010", "0101"], "name": "Maya Torres"}
SAM = {"phone": ["555", "010", "0102"], "name": "Sam"}


class CallTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addCleanup(setattr, database, "DB_PATH", database.DB_PATH)
        database.DB_PATH = Path(folder.name) / "test.db"
        database.setup()
        self.call = Call()

    def report(self, kind="general_repair"):
        return self.call.run("report_problem",
                             {"problem": "Leaking sink", "trade": "plumbing", "kind": kind})

    def book(self, **extra):
        slot = self.report()["open_times"][0]["slot_id"]
        return self.call.run("book_repair", {"slot_id": slot, "problem": "Leaking sink", **extra})

    def test_nothing_personal_happens_before_the_caller_is_identified(self):
        before = database.calendar()
        self.assertIn("error", self.book())
        for name, arguments in (("find_visits", {}), ("cancel_visit", {"booking_id": 1})):
            self.assertIn("error", self.call.run(name, arguments))
        self.call.run("find_tenant", {**MAYA, "name": "Sam"})
        self.assertIsNone(self.call.view()["tenant"])
        self.assertEqual(database.calendar(), before)

    def test_model_cannot_choose_another_tenant(self):
        self.call.run("find_tenant", MAYA)
        self.assertIn("booking_id", self.book(tenant_id=2))
        self.assertEqual([v["problem"] for v in self.call.view()["visits"]], ["Leaking sink"])
        self.assertEqual(self.call.run("find_visits", {"tenant_id": 2})["visits"][0]["problem"],
                         "Leaking sink")

    def test_a_known_caller_is_not_asked_their_name_again(self):
        self.assertNotIn("already know", self.report()["next"])
        self.call.run("find_tenant", MAYA)
        self.assertIn("already know this is Maya Torres", self.report()["next"])

    def test_keep_only_stops_a_cancellation_when_it_means_keep_the_visit(self):
        for words, cancels in (
            ("I would also like to cancel the bathroom tap keep stripping appointment.", True),
            ("Please cancel it, the tap doesn't keep dripping now.", True),
            ("Don't cancel it.", False),
            ("Actually, keep it.", False),
            ("I asked to cancel, but I'd like to keep my appointment.", False),
            ("Keep the visit.", False),
        ):
            call = Call()
            call.hear("user", "I want to cancel my visit.")
            call.hear("user", words)
            self.assertEqual(call.wants_to_cancel(), cancels, words)

    def test_other_days_are_found_for_a_caller_who_needs_one_hour(self):
        self.assertEqual(hour_wanted(["Could someone come at one o'clock?"]), 13)
        self.assertEqual(hour_wanted(["1 PM", "Ten AM."]), 10)
        self.assertIsNone(hour_wanted(["Five five five zero one zero.", "The first one is fine."]))
        self.call.run("find_tenant", MAYA)
        self.assertNotIn("other_days_at_the_hour_they_asked_for", self.report())
        self.call.hear("user", "I can only do one o'clock.")
        with database.connect() as db:  # take away one o'clock on one day
            day = db.execute("SELECT date(starts_at) AS day FROM slots WHERE starts_at > datetime('now', '+1 day') "
                             "ORDER BY starts_at LIMIT 1").fetchone()["day"]
            db.execute("DELETE FROM slots WHERE date(starts_at) = ? AND strftime('%H', starts_at) = '13' "
                       "AND id NOT IN (SELECT slot_id FROM bookings)", (day,))
        found = self.call.run("check_open_times", {"trade": "plumbing", "day": day})
        times = found["other_days_at_the_hour_they_asked_for"]
        self.assertTrue(times and all("1 PM" in t["time"] for t in times))
        self.assertIn("booking_id", self.call.run("book_repair", {"slot_id": times[0]["slot_id"], "problem": "Tap"}))

    def test_a_routine_call_ending_in_okay_alerts_nobody(self):
        self.report()
        self.call.hear("user", "Okay. Thanks, bye.")
        self.assertIsNone(self.call.hear("assistant", "Okay. They've been alerted."))
        self.assertEqual(database.calendar()["alerts"], [])
        self.call.hear("user", "Wait, there is smoke coming out of the wall")
        self.assertIsNotNone(self.call.hear("assistant", "I've alerted our on-call person."))

    def test_yes_to_a_worrying_question_still_alerts(self):
        self.report()
        self.call.hear("assistant", "Is water coming in fast?")
        self.call.hear("user", "Yes.")
        self.assertIsNotNone(self.call.hear("assistant", "I've alerted our on-call person."))

    def test_accepting_a_time_alerts_nobody(self):
        self.report()
        self.call.hear("assistant", "The earliest time is 3 PM. Does that work for you?")
        self.call.hear("user", "Yes please, the first one is fine.")
        self.assertIsNone(self.call.hear("assistant", "They've been alerted."))

    def test_a_faucet_goes_to_the_plumber(self):
        for problem, trade in (("bathroom faucet needs help", "plumbing"), ("The toilet keeps running", "plumbing"),
                               ("cabinet under the tap is broken", "general"), ("closet door came off", "general")):
            call = Call()
            call.run("report_problem", {"problem": problem, "trade": "general", "kind": "general_repair", "day": "any"})
            self.assertEqual(call.trade, trade, problem)

    def test_any_day_is_accepted(self):
        self.assertEqual(len(self.call.run("check_open_times", {"trade": "plumbing", "day": "any"})["open_times"]), 3)

    def test_view_only_has_the_callers_own_details(self):
        self.report()
        self.assertEqual(len(self.call.view()["offered"]), 3)
        self.call.run("find_tenant", SAM)
        view = json.dumps(self.call.view())
        self.assertIn("Kitchen tap dripping", view)
        for tenant in database.TENANTS:
            self.assertEqual(tenant[1] in view, tenant[1] == "Sam Okafor")
            self.assertNotIn(tenant[3], view)

    def test_open_times_never_say_who_has_them(self):
        times = database.open_times("plumbing")
        self.assertTrue(any(not t["open"] for t in times))
        self.assertEqual({key for t in times for key in t}, {"slot_id", "starts_at", "open"})

    def test_caller_is_added_to_the_same_alert(self):
        self.report("flooding")
        self.assertIsNone(database.calendar()["alerts"][0]["tenant"])
        self.call.run("find_tenant", MAYA)
        self.report("flooding")
        self.assertEqual([a["tenant"] for a in database.calendar()["alerts"]], ["Maya Torres"])

    def test_promised_alert_is_sent_even_if_the_model_forgets(self):
        self.call.hear("assistant", "Hi, this is Claire. How can I help?")
        self.call.hear("user", "I smell gas")
        self.call.hear("assistant", "Please leave now and call 911 from outside.")
        self.call.hear("assistant", "I'll alert the on-call person.")
        self.call.run("find_tenant", MAYA)
        alerts = [(a["problem"], a["tenant"]) for a in database.calendar()["alerts"]]
        self.assertEqual(alerts, [("I smell gas", "Maya Torres")])

    def test_burn_risk_the_model_missed_still_alerts(self):
        self.call.hear("user", "The shower is scalding")
        self.assertIn("alert_id", self.report())

    def test_a_report_that_keeps_failing_alerts_a_person(self):
        broken = {"problem": "No heat", "trade": "heating"}
        self.assertIn("left out kind", self.call.run("report_problem", dict(broken))["error"])
        self.assertEqual(database.calendar()["alerts"], [])
        self.assertIn("say_exactly", self.call.run("report_problem", dict(broken)))
        self.assertEqual(len(database.calendar()["alerts"]), 1)

    def test_the_day_asked_for_is_heard_in_the_callers_own_words(self):
        for words, day in {
            "My sink drips and Tuesday works for me.": "tuesday",
            "I'm free any time tomorrow. The tap drips.": "tomorrow",
            "It's been dripping since Tuesday.": None,
            "It broke last Friday. Can someone come?": None,
            "I can't do Monday.": None,
            "Monday or Tuesday would be great.": None,
            "My sink drips.": None,
        }.items():
            self.assertEqual(day_wanted(words), day, words)

    def test_open_times_come_with_a_reminder_until_the_caller_is_known(self):
        self.assertIn("Nothing is booked yet", self.report()["next"])
        self.call.run("find_tenant", SAM)
        self.assertIn("Nothing is booked for this problem", self.report()["next"])

    def test_only_callers_with_a_visit_are_told_it_is_staying(self):
        self.call.run("find_tenant", SAM)
        self.assertIn("staying", self.call.run("check_open_times", {"trade": "plumbing"})["next"])
        self.report()
        self.assertNotIn("staying", self.call.run("check_open_times", {"trade": "plumbing"})["next"])

    def test_the_phone_number_comes_from_the_callers_own_words(self):
        for said, number in {
            ("Five five five zero one zero zero one zero one.",): "5550100101",
            ("It's Maya Torres, 555 010 0101.",): "5550100101",
            ("(555) 010-0101",): "5550100101",
            ("Maya Torres. Five five five.", "Oh one oh.", "Oh one oh one."): "5550100101",
            ("Triple five, um, zero one zero, zero one zero", "one"): "5550100101",
            ("Oh, five five five zero one zero zero one zero one.",): "5550100101",
            ("Plus one 555 010 0101",): "5550100101",
            ("555 010 0102", "Sorry, it's 555 010 0101"): "5550100101",
            ("555 010",): None,
            ("One of my sinks leaks.", "555 010 010"): None,
            ("555 010", "0101", "555", "0101"): "5550100101",
            ("555 010", "0101", "555", "0101", "01", "555", "010", "0101"): "5550100101",
            ("555 01", "555 010 0101"): "5550100101",
        }.items():
            self.assertEqual((phones_heard(said) or [None])[0], number, said)

    def test_a_scrambled_phone_number_is_put_right(self):
        self.call.hear("user", "Maya Torres.")
        self.call.hear("user", "Five five five zero one zero zero one zero one.")
        found = self.call.run("find_tenant", {"name": "Maya Torres", "phone": ["555", "001", "001", "01"]})
        self.assertEqual(found["name"], "Maya Torres")

    def test_a_caller_who_starts_their_number_again_is_left_to_finish(self):
        wrong = {"name": "Maya Torres", "phone": ["555", "010", "0109"]}
        self.call.hear("user", "555 010 0109")
        self.assertIn("No tenant", self.call.run("find_tenant", wrong)["error"])
        self.call.hear("user", "Sorry, 555")
        self.assertEqual(self.call.run("find_tenant", wrong)["say_exactly"], "Go on.")
        self.call.hear("user", "010 0101")
        self.assertEqual(self.call.run("find_tenant", wrong)["name"], "Maya Torres")

    def test_part_of_a_number_is_counted_even_if_the_model_passes_words(self):
        self.call.hear("user", "Five five five")
        part = self.call.run("find_tenant", {"name": "Leo Martin", "phone": ["five", "five", "five"]})
        self.assertIn("only 3 of 10", part["error"])

    def test_a_corrected_name_is_used(self):
        for words in ("Brianna.", "No, Priya.", "555 010 0103"):
            self.call.hear("user", words)
        self.assertEqual(self.call.run("find_tenant", {"name": "Brianna", "phone": ["5550100103"]})["name"], "Priya Nair")

    def test_a_wrong_name_still_finds_nobody(self):
        for words in ("Brianna.", "No, Leo.", "555 010 0103"):
            self.call.hear("user", words)
        self.assertIn("error", self.call.run("find_tenant", {"name": "Brianna", "phone": ["5550100103"]}))

    def test_a_tapped_time_books_the_new_problem_and_leaves_the_old_visit_alone(self):
        self.call.run("find_tenant", SAM)
        slot = self.report()["open_times"][0]["slot_id"]
        self.call.hear("user", "I'd like the plumbing visit on Thursday, which I tapped on the screen.")
        move = {"booking_id": 1, "slot_id": slot}
        self.assertIn("book_repair", self.call.run("reschedule_visit", move)["error"])
        self.call.hear("user", "Actually, can I change it to next Thursday?")
        self.assertIn("book_repair", self.call.run("reschedule_visit", move)["error"])
        self.call.hear("user", "Actually, can you move my other visit?")
        self.assertIn("new_time", self.call.run("reschedule_visit", move))

    def cancel(self, *heard):
        """What happens if the model tries to cancel Sam's visit after hearing these words."""
        call = Call()
        call.run("find_tenant", SAM)
        for words in heard:
            call.hear("user", words)
        booking = call.run("find_visits", {})["visits"][0]["booking_id"]
        return call.run("cancel_visit", {"booking_id": booking})

    def test_turning_down_times_never_cancels(self):
        before = database.calendar()
        for heard in (["I need to move my visit", "None of the move times work for me"],
                      ["I need to move my visit", "No, none of those work", "No"],
                      ["I want to cancel", "Actually no, please keep it"],
                      ["I want to cancel", "No"],
                      ["Please don't cancel my visit", "Yes"]):
            self.assertIn("still booked", self.cancel(*heard)["error"], heard)
        self.assertEqual(database.calendar(), before)

    def test_a_clear_request_cancels(self):
        self.assertIn("cancelled", self.cancel("I need to cancel my visit", "Yes, I'm sure"))

    def test_agreeing_when_claire_asks_about_cancelling_works(self):
        call = Call()
        call.run("find_tenant", SAM)
        call.hear("user", "The tap has stopped dripping by itself")
        call.hear("assistant", "Great! Would you like to cancel the visit?")
        call.hear("user", "Yes please")
        booking = call.run("find_visits", {})["visits"][0]["booking_id"]
        self.assertIn("cancelled", call.run("cancel_visit", {"booking_id": booking}))

    def test_changing_from_moving_to_cancelling_works(self):
        self.assertIn("cancelled", self.cancel("Can I move my visit?", "None of those work, just cancel it"))

    def test_ordinary_talk_sends_no_alert(self):
        self.call.hear("user", "My tap drips")
        self.call.hear("assistant", "I can book that. What's your name and phone number?")
        self.assertEqual(database.calendar()["alerts"], [])

    def test_unknown_action_is_an_error(self):
        self.assertIn("error", self.call.run("open_the_door", {}))


if __name__ == "__main__":
    unittest.main()
