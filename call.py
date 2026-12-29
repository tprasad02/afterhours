"""One call in progress: who the caller is, and what has been done for them so far.

The model never tells the tools who the caller is. This file remembers who find_tenant
identified, so one tenant's call can't see or change another tenant's visits.
"""
import re

import database
import urgency
from repair_functions import FUNCTION_MAP, TRADES, alert_on_call

# Claire saying one of these means the problem is urgent, whether or not she has acted on it.
URGENT_WORDS = re.compile(r"\b911\b|\balert(ed|ing)?\b|immediate emergency", re.I)
CANCEL = re.compile(r"\bcancel|\bcall (it|that|the visit) off\b|\b(don't|do not|no longer) need (it|the|that|my|this|you|anyone|someone)\b", re.I)
KEEP = re.compile(r"\b(don't|do not|not) (want to )?cancel|\bkeep\b|\bnot sure\b", re.I)
NO = re.compile(r"^\W*(actually,? |um,? |uh,? )*(no|nope|nah|wait)\b(?! problem)|\bnone of\b", re.I)
YES = re.compile(r"^\W*(yes|yeah|yep|yup|sure|correct|right|please do|go ahead)\b", re.I)
DAY = re.compile(r"\b(monday|tuesday|wednesday|thursday|friday|saturday|sunday|tomorrow)\b", re.I)
WANTS_DAY = re.compile(r"\b(any ?time|free|works?|available|come|visit|possible|fine|great|good|suits?|prefer|how about)\b", re.I)
NOT_WANTED = re.compile(r"\b(since|last|until|except|not|can't|cannot|don't|started|every|yesterday)\b", re.I)
NEEDS_TENANT = {"book_repair", "find_visits", "cancel_visit", "reschedule_visit"}


def day_wanted(words):
    """The one day a caller asked for. The model sometimes misses it when they say a lot at once."""
    asked = [s for s in re.split(r"[.?!]", words) if DAY.search(s) and WANTS_DAY.search(s)
             and not NOT_WANTED.search(s)]
    days = {d.lower() for s in asked for d in DAY.findall(s)}
    return days.pop() if len(days) == 1 else None


class Call:
    def __init__(self):
        self.tenant_id = None
        self.alert_id = None
        self.trade = None    # the kind of repair being discussed
        self.offered = []    # slot_ids of the times most recently found
        self.last_heard = ""
        self.last_said = ""  # everything Claire has said since then
        self.asked_to_cancel = False
        self.urgency = "non_emergency"
        self.failed_reports = 0
        self.results = {}    # results Deepgram hasn't confirmed yet, by function call id

    def hear(self, role, text):
        """Send the alert ourselves if Claire talks about one that she never sent.

        The model sometimes says "I'll report this as an emergency" and then does nothing.
        """
        if role == "user":
            self.last_heard = text
            # "It's fixed now", "Would you like to cancel the visit?", "Yes" counts as well.
            agreed = CANCEL.search(self.last_said) and YES.search(text)
            if (CANCEL.search(text) or agreed) and not KEEP.search(text):
                self.asked_to_cancel = True
            self.last_said = ""
            return
        self.last_said += " " + text
        if self.last_heard and self.alert_id is None and URGENT_WORDS.search(text):
            self.alert_id = alert_on_call(self.last_heard, self.tenant_id)["alert_id"]
            return {"alert_id": self.alert_id, "problem": self.last_heard}

    def wants_to_cancel(self):
        """They asked to cancel at some point, and their latest answer wasn't a no.

        The model once cancelled a visit because the caller said "none of those times work".
        """
        last = self.last_heard
        if KEEP.search(last):
            return False
        return self.asked_to_cancel and (bool(CANCEL.search(last)) or not NO.search(last))

    def run(self, name, arguments):
        """Run one action the model asked for."""
        if name not in FUNCTION_MAP:
            return {"error": f"Unknown function: {name}"}
        arguments = {k: v for k, v in arguments.items() if k not in ("tenant_id", "alert_id")}
        if name in NEEDS_TENANT:
            if self.tenant_id is None:
                return {"error": "Nothing was done because you don't know who is calling. Ask for "
                                 "their name and phone number, use find_tenant, then try again."}
            arguments["tenant_id"] = self.tenant_id
        if name == "report_problem":
            arguments.update(tenant_id=self.tenant_id, alert_id=self.alert_id)
            if arguments.get("kind") not in urgency.SAY_FIRST:
                arguments["kind"] = urgency.kind_in(self.last_heard) or arguments.get("kind")
            if self.failed_reports:  # it once repeated the same mistake until the call dropped
                if arguments["kind"] not in urgency.KINDS:
                    arguments["kind"] = urgency.UNCLEAR
                if arguments.get("trade") not in TRADES:
                    arguments["trade"] = "general"
            if str(arguments.get("day") or "any").strip().lower() == "any":
                arguments["day"] = day_wanted(self.last_heard) or "any"
            arguments["problem"] = arguments.get("problem") or self.last_heard
        if name == "book_repair":
            arguments["urgency"] = self.urgency
        if name == "cancel_visit" and not self.wants_to_cancel():
            return {"error": "Nothing was cancelled, and the visit is still booked. The caller has "
                             "not clearly asked to cancel. Tell them the visit is staying as it is, "
                             "and offer to look at another day."}

        result = FUNCTION_MAP[name](**arguments)
        if "error" not in result:
            self.remember(name, arguments, result)
            if result.get("open_times") and self.tenant_id is None:
                # It once said "I've scheduled a visit" before it knew who was calling.
                result["next"] = ("Nothing is booked yet. You can say whether the day they asked for is open, "
                                  "but ask for their name and phone number now, before they choose a time.")
        elif name == "report_problem":
            self.failed_reports += 1
        return result

    def remember(self, name, arguments, result):
        if name == "find_tenant":
            self.tenant_id = result["tenant_id"]
            if self.alert_id:
                alert_on_call(tenant_id=self.tenant_id, alert_id=self.alert_id)
                result["say_exactly"] = ("Thank you. Our on-call person has your name and address now. "
                                         "Is there anything else they should know?")
        if name == "report_problem":
            self.failed_reports = 0
            self.trade = arguments["trade"]
            self.urgency = result["urgency"]
            self.alert_id = result.get("alert_id", self.alert_id)
        if name == "find_visits":
            # Asked about a neighbour, it once looked up the caller and said the neighbour had no visits.
            result["note"] = ("These are only the caller's own visits. You can't look up anyone else's, "
                              "so never say whether another person has a visit.")
        if name == "check_open_times":
            self.trade = arguments["trade"]
        if "open_times" in result:
            self.offered = [t["slot_id"] for t in result["open_times"]]
        if name in ("book_repair", "reschedule_visit"):
            self.offered = []

    def view(self):
        """What the tenant's page may show: nothing personal until they are identified."""
        view = {"trade": self.trade, "offered": self.offered, "tenant": None, "visits": []}
        if self.tenant_id is not None:
            view.update(database.tenant_view(self.tenant_id))
        return view
