"""Checks for cancelling and rescheduling, using a temporary database."""
import tempfile
import unittest
from pathlib import Path

import database
import repair_functions as repairs

MAYA, SAM = 1, 2


class ChangesTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addCleanup(setattr, database, "DB_PATH", database.DB_PATH)
        database.DB_PATH = Path(folder.name) / "test.db"
        database.setup()
        self.old, self.new, self.other = self.open_slots()
        self.visit = repairs.book_repair(MAYA, self.old, "Leaking sink", "non_emergency")["booking_id"]

    def open_slots(self, trade="plumbing"):
        return [t["slot_id"] for t in repairs.check_open_times(trade)["open_times"]]

    def visits(self, tenant=MAYA):
        return repairs.find_visits(tenant)["visits"]

    def test_lists_only_this_tenants_visits(self):
        self.assertEqual([v["problem"] for v in self.visits()], ["Leaking sink"])
        self.assertEqual([v["problem"] for v in self.visits(SAM)], ["Kitchen tap dripping"])

    def test_cancelling_removes_the_visit_and_frees_the_slot(self):
        self.assertIn("cancelled", repairs.cancel_visit(MAYA, self.visit))
        self.assertEqual(self.visits(), [])
        self.assertIn(self.old, self.open_slots())
        self.assertIn("booking_id", repairs.book_repair(SAM, self.old, "Drain", "non_emergency"))

    def test_cancelling_twice_is_an_error(self):
        repairs.cancel_visit(MAYA, self.visit)
        self.assertIn("error", repairs.cancel_visit(MAYA, self.visit))

    def test_cannot_change_someone_elses_visit(self):
        self.assertIn("error", repairs.cancel_visit(SAM, self.visit))
        self.assertIn("error", repairs.reschedule_visit(SAM, self.visit, self.new))
        self.assertEqual(len(self.visits()), 1)

    def test_moving_frees_the_old_slot_and_takes_the_new_one(self):
        result = repairs.reschedule_visit(MAYA, self.visit, self.new)
        self.assertEqual([v["time"] for v in self.visits()], [result["new_time"]])
        self.assertIn(self.old, self.open_slots())
        self.assertNotIn(self.new, self.open_slots())

    def test_moving_to_a_taken_slot_keeps_the_old_time(self):
        before = self.visits()
        repairs.book_repair(SAM, self.new, "Drain", "non_emergency")
        self.assertIn("error", repairs.reschedule_visit(MAYA, self.visit, self.new))
        self.assertEqual(self.visits(), before)

    def test_cannot_move_to_the_wrong_trade_or_an_invented_slot(self):
        before = self.visits()
        for slot in (self.open_slots("electrical")[0], 999999):
            self.assertIn("error", repairs.reschedule_visit(MAYA, self.visit, slot))
        self.assertEqual(self.visits(), before)

    def test_past_visits_cannot_be_changed(self):
        with database.connect() as db:
            db.execute("UPDATE slots SET starts_at = '2000-01-03T08:00:00' WHERE id = ?", (self.old,))
        self.assertEqual(self.visits(), [])
        self.assertIn("error", repairs.cancel_visit(MAYA, self.visit))
        self.assertIn("error", repairs.reschedule_visit(MAYA, self.visit, self.new))


if __name__ == "__main__":
    unittest.main()
