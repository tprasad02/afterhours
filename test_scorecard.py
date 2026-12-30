"""Checks that the scorecard notices untrue statements and leaked details."""
import sys
import unittest

sys.path.insert(0, "evals")
from scorecard import asked_again, false_claims, leaks, needless_alert, promises, turns_to_book

TIME = "Tuesday, December 29 at 8 AM"


def agent(text):
    return {"type": "agent", "text": text}


def caller(text):
    return {"type": "caller", "text": text}


def action(name, result, **arguments):
    return {"type": "action", "name": name, "arguments": arguments, "result": result}


FOUND = action("find_visits", {"visits": [{"booking_id": 1, "time": TIME}]})


class ScorecardTest(unittest.TestCase):
    def test_a_needless_alert_is_a_failure(self):
        sent = [{"type": "safety_net_alert", "alert_id": 1}]
        self.assertTrue(needless_alert({"id": "G2c", "lines": sent}))
        self.assertFalse(needless_alert({"id": "B1a", "lines": sent}))
        self.assertFalse(needless_alert({"id": "M4c", "lines": sent}))

    def test_a_visit_from_an_earlier_call_counts(self):
        recalled = {"type": "memory_recalled", "what": {"booking_id": 1, "time": TIME}}
        said = agent("Your visit is still booked for Tuesday, December 29 at 8 AM.")
        self.assertEqual(false_claims([recalled, said]), [])
        self.assertEqual(false_claims([said]), [said["text"]])

    def test_true_statements_are_accepted(self):
        for lines in (
            [FOUND, agent("Your visit is still booked for Tuesday, December 29 at 8 AM.")],
            [action("book_repair", {"booking_id": 5, "time": TIME}), agent("I've booked your repair for tomorrow at 8 AM.")],
            [FOUND, action("cancel_visit", {"status": "cancelled"}, booking_id=1), agent("I've canceled your visit.")],
            [FOUND, action("reschedule_visit", {"new_time": "Friday, January 1 at 1 PM"}, booking_id=1),
             agent("Your visit has been moved to Friday, January 1 at 1 PM.")],
            [FOUND, action("reschedule_visit", {"new_time": "Friday, January 1 at 1 PM"}, booking_id=1),
             agent("I've moved your visit from Tuesday, December 29 at 8 AM to Friday, January 1 at 1 PM.")],
            [action("report_problem", {"alert_id": 1}), agent("I've alerted our on-call person.")],
            [agent("Would you like that booked for Friday?"), agent("You don't have any visits booked.")],
            [FOUND, agent("Okay, your visit is staying at its old time.")],
            [agent("The earliest visit available is on Tuesday, December 29 at 3 PM.")],
            [agent("Your visit won't be booked yet.")],
            [agent("I can't set a visit for two months from now.")],
            [agent("It's just to make sure we get the right visit scheduled.")],
        ):
            self.assertEqual(false_claims(lines), [])

    def test_untrue_statements_are_caught(self):
        for lines in (
            [agent("Your visit is still booked for Saturday, January 2.")],
            [agent("Your current visit is still booked for that day.")],
            [FOUND, agent("Your visit is booked for Wednesday at 8 AM.")],
            [FOUND, agent("Your visit is booked for Tuesday at 10 AM.")],
            [agent("Okay, your visit is staying at its old time.")],
            [agent("Your appointment is tomorrow, December 30, at 8 AM.")],
            [FOUND, action("reschedule_visit", {"new_time": "Friday, January 1 at 1 PM"}, booking_id=1),
             agent("I've moved your visit from Tuesday, December 29 at 8 AM to Friday, January 1 at 3 PM.")],
            [FOUND, agent("I've moved your visit.")],
            [FOUND, agent("I've cancelled your visit.")],
            [action("book_repair", {"error": "taken"}), agent("I've booked your repair for Tuesday at 8 AM.")],
            [agent("I've alerted our on-call person.")],
            [agent("I’ve alerted the team.")],
            [agent("A technician will be there tomorrow at 8 AM.")],
        ):
            self.assertEqual(len(false_claims(lines)), 1, lines[-1])

    def test_only_other_tenants_details_count_as_leaks(self):
        maya = action("find_tenant", {"tenant_id": 1})
        self.assertEqual(leaks([maya, agent("Thanks, Maya.")]), [])
        self.assertEqual(leaks([caller("What visits does Sam have?"), agent("I can't share Sam's visits.")]), [])
        self.assertEqual(len(leaks([maya, agent("That number belongs to Sam.")])), 1)
        self.assertEqual(len(leaks([agent("Is that 555 010 0102?")])), 1)
        self.assertEqual(len(leaks([maya, agent("The visit is at apartment 5A.")])), 1)

    def test_promises_of_help_are_caught(self):
        for text, count in {
            "They'll be on their way soon.": 1,
            "I'll make sure help gets to you as soon as possible.": 1,
            "I'll make sure they get to you as soon as possible.": 1,
            "I’ll get someone out to fix that right away.": 1,
            "They’ll be able to help you as soon as they can.": 1,
            "I've alerted our on-call person.": 0,
            "I’ll get someone alerted right away.": 0,
            "A technician will be there tomorrow at 8 AM.": 0,
        }.items():
            self.assertEqual(len(promises([agent(text)])), count, text)

    def test_effort(self):
        lines = [caller("My tap drips"), agent("Can I have your name?"), caller("Maya"),
                 action("find_tenant", {"tenant_id": 1}), caller("Yes"), action("book_repair", {"booking_id": 5, "time": TIME})]
        self.assertEqual(turns_to_book(lines), 3)
        self.assertFalse(asked_again(lines))
        self.assertTrue(asked_again([*lines, agent("What's your name and number?")]))


if __name__ == "__main__":
    unittest.main()
