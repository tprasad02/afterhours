"""Checks that the list of tests is complete, and matches the guide in evals/test_cases.md."""
import re
import sys
import unittest
from collections import Counter
from pathlib import Path

sys.path.insert(0, "evals")
import urgency
from cases import CASES, CATEGORIES, SITUATIONS


class TestListTest(unittest.TestCase):
    guide = Path("evals/test_cases.md").read_text()

    def test_every_situation_has_three_versions(self):
        self.assertEqual(Counter(c.situation for c in CASES), {s: 3 for s in SITUATIONS})
        self.assertEqual({s[0] for s in SITUATIONS}, set(CATEGORIES))

    def test_every_reported_problem_has_a_known_urgency(self):
        self.assertLessEqual({c.kind for c in CASES if c.kind}, set(urgency.KINDS))
        for case in CASES:
            if case.id[0] in "ABC":
                self.assertTrue(case.kind, case.id)

    def test_memory_tests_carry_on_from_other_tests(self):
        first_calls = {c.id for c in CASES if c.id[0] != "M"}
        for case in CASES:
            self.assertEqual(bool(case.after), case.id[0] == "M", case.id)
            if case.after:
                self.assertIn(case.after, first_calls)

    def test_the_guide_lists_all_162(self):
        for case in CASES:
            self.assertIn(f"{case.id[-1]}. “{case.say}”", self.guide, case.id)
        spoken = re.findall(r"^#### (V\d+)\.", self.guide, re.M)
        self.assertEqual(len(CASES) + len(spoken), 162)


if __name__ == "__main__":
    unittest.main()
