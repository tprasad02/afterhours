"""Checks for the finished actions. Run: .venv/bin/python -m unittest test_repairs"""
import json
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import database
import repair_functions as repairs
import urgency


class RepairsTest(unittest.TestCase):
    def setUp(self):
        # Use a throwaway database so tests never touch your real one.
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addCleanup(setattr, database, "DB_PATH", database.DB_PATH)
        database.DB_PATH = Path(folder.name) / "test.db"
        database.setup()

    def test_finds_tenant_however_the_number_is_written(self):
        self.assertEqual(repairs.find_tenant("+1 (555) 010-0101", "Maya")["name"], "Maya Torres")

    def test_groups_of_digits_are_joined_in_order(self):
        self.assertEqual(repairs.find_tenant(["555", "010", "0101"], "Maya")["name"], "Maya Torres")

    def test_instructions_do_not_contain_a_tenants_number(self):
        # The model once used the example number in config.json as the caller's own.
        config = "".join(c for c in Path("config.json").read_text() if c.isdigit() or c.isalpha())
        for tenant in database.TENANTS:
            self.assertNotIn(tenant[2], config)

    def test_unknown_number_is_an_error(self):
        self.assertIn("error", repairs.find_tenant("5559999999", "Maya"))

    def test_part_of_a_number_is_reported_as_incomplete(self):
        for part in ("555", "010", "555010"):
            self.assertIn("Incomplete", repairs.find_tenant(part, "Maya")["error"])

    def test_too_many_digits_are_not_cut_down_to_ten(self):
        self.assertIn("not entered correctly", repairs.find_tenant(["555", "010", "0101", "02"], "Maya")["error"])

    def test_open_times_leave_out_booked_slots(self):
        with database.connect() as db:
            taken = {row["slot_id"] for row in db.execute("SELECT slot_id FROM bookings")}
        for trade in ("plumbing", "heating", "electrical", "general"):
            times = repairs.check_open_times(trade)["open_times"]
            self.assertEqual(len(times), 3)
            self.assertFalse(taken & {t["slot_id"] for t in times})

    def test_days_are_worked_out_in_code(self):
        today = date.today()
        self.assertEqual(repairs.find_date("Tomorrow"), today + timedelta(days=1))
        for name in repairs.WEEKDAYS:
            found = repairs.find_date(name)
            self.assertEqual(f"{found:%A}".lower(), name)
            self.assertTrue(0 <= (found - today).days < 7)
        self.assertIn("error", repairs.check_open_times("plumbing", "soonish"))

    def test_day_filter(self):
        self.assertEqual(repairs.check_open_times("plumbing", "2000-01-01")["open_times"], [])

    def test_name_and_number_must_both_match(self):
        maya = ["555", "010", "0101"]
        for name in ("Maya", "Maia Torres", "maya torres"):  # misheard is fine
            self.assertEqual(repairs.find_tenant(maya, name)["name"], "Maya Torres")
        for name in ("Sam Okafor", "Priya", ""):
            result = repairs.find_tenant(maya, name)
            self.assertIn("error", result)
            self.assertNotIn("Maya", result["error"])  # never reveal whose number it is

    def report(self, kind):
        result = repairs.report_problem("Water everywhere", "plumbing", kind)
        return result, database.calendar()["alerts"]

    def test_immediate_emergency_alerts_without_knowing_the_caller(self):
        result, alerts = self.report("flooding")
        self.assertEqual([a["problem"] for a in alerts], ["Water everywhere"])
        self.assertIn("name and phone", result["say_exactly"])
        self.assertNotIn("911", result["say_exactly"])

    def test_gas_says_to_leave_and_call_911(self):
        self.assertIn("call 911", self.report("gas_leak")[0]["say_exactly"])

    def test_routine_problem_never_alerts(self):
        result, alerts = self.report("general_repair")
        self.assertEqual(alerts, [])
        self.assertEqual(len(result["open_times"]), 3)

    def test_unknown_kind_is_an_error(self):
        self.assertIn("error", self.report("haunted")[0])

    def test_urgency_follows_hud(self):
        winter, summer = date(2027, 1, 15), date(2027, 7, 15)
        for kind, expected in {"smoke_alarm_not_working": "immediate_emergency",
                               "no_hot_water": "emergency",
                               "general_repair": "non_emergency"}.items():
            self.assertEqual(urgency.level(kind), expected)
        self.assertEqual(urgency.level("no_heat", winter), "immediate_emergency")
        self.assertEqual(urgency.level("no_heat", summer), "non_emergency")

    def test_kinds_in_the_instructions_match_the_code(self):
        tools = {f["name"]: f["parameters"]["properties"] for f in
                 json.loads(Path("config.json").read_text())["agent"]["think"]["functions"]}
        self.assertEqual(tools["report_problem"]["kind"]["enum"], urgency.KINDS)

    def test_dangers_are_heard_in_the_callers_own_words(self):
        for words, kind in {
            "The water from my taps is so hot it burns": "burning_hot_water",
            "I got burned in the shower this morning": "burning_hot_water",
            "Steam is hissing out of a pipe": "steam_leak",
            "There's a crack in the steam pipe": "steam_leak",
            "A little piece of my ceiling fell down, it's no big deal": "falling_ceiling",
            "The ceiling is sagging": "falling_ceiling",
            "My radiators have been stone cold since yesterday.": "no_heat",
            "My heat stopped working": "no_heat",
            "The heating's been off all day": "no_heat",
            "There's no heat in my apartment": "no_heat",
            "My front door came off.": "apartment_door_missing",
            "Someone broke in and my front door is gone": "apartment_door_missing",
            "The handle on my front door came off": None,
            "My closet door came off": None,
            "My front door squeaks": None,
            "One of my radiators is stone cold": None,
            "The radiators in my bedroom are cold but the others are fine": None,
            "My radiators are lukewarm": None,
            "There's no heat coming from my oven": None,
            "My radiators won't turn off": None,
            "There's a hole in my ceiling": None,
            "There's a slow leak coming from my ceiling": None,
            "My shower never gets hot": None,
            "The light over my sink burned out": None,
            "The fan is broken so the bathroom fills with steam": None,
        }.items():
            self.assertEqual(urgency.kind_in(words), kind, words)

    def test_emergency_alerts_only_if_nothing_is_open_within_a_day(self):
        for free, expected in ((True, 0), (False, 1)):
            with patch.object(repairs, "open_within_a_day", return_value=free):
                self.assertEqual(len(self.report("no_hot_water")[1]), expected)

    def test_urgent_words_are_chosen_in_code(self):
        for free, words in ((True, "earliest visit"), (False, "alerted our on-call person")):
            with patch.object(repairs, "open_within_a_day", return_value=free):
                self.assertIn(words, self.report("no_hot_water")[0]["say_exactly"])
        self.assertNotIn("say_exactly", self.report("general_repair")[0])

    def test_open_within_a_day(self):
        with database.connect() as db:
            db.execute("DELETE FROM reports")
            db.execute("DELETE FROM bookings")
            db.execute("UPDATE slots SET starts_at = datetime(starts_at, '+3 days')")
        self.assertFalse(repairs.open_within_a_day("plumbing"))
        soon = (datetime.now() + timedelta(hours=5)).isoformat()
        with database.connect() as db:
            db.execute("UPDATE slots SET starts_at = ? WHERE id = "
                       "(SELECT MIN(id) FROM slots WHERE technician_id = 1)", (soon,))
        self.assertTrue(repairs.open_within_a_day("plumbing"))
        self.assertFalse(repairs.open_within_a_day("heating"))

    def test_updating_a_missing_alert_is_an_error(self):
        self.assertIn("error", repairs.alert_on_call("Leak", alert_id=99))

    def test_todays_weekday_means_next_week_once_today_is_over(self):
        with database.connect() as db:
            db.execute("DELETE FROM slots WHERE date(starts_at) = date('now', 'localtime') "
                       "AND id NOT IN (SELECT slot_id FROM bookings)")
            next_week = datetime.combine(date.today() + timedelta(days=7), datetime.min.time())
            db.execute("INSERT OR IGNORE INTO slots (technician_id, starts_at) VALUES (1, ?)",
                       (next_week.replace(hour=11).isoformat(),))
        self.assertTrue(repairs.check_open_times("plumbing", f"{date.today():%A}")["open_times"])

    def test_the_day_asked_for_is_respected(self):
        for day, expected in (("Monday", True), ("any", False), ("whenever", False)):
            times = repairs.report_problem("Drip", "plumbing", "general_repair", day)["open_times"]
            self.assertTrue(times)
            self.assertEqual(all(t["time"].startswith("Monday") for t in times), expected)

    def test_setup_twice_does_not_duplicate_anything(self):
        before = database.calendar()
        database.setup()
        self.assertEqual(database.calendar(), before)

    def test_spoken_time(self):
        self.assertEqual(repairs.spoken_time("2026-12-24T13:00:00"),
                         "Thursday, December 24 at 1 PM")


if __name__ == "__main__":
    unittest.main()
