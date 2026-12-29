"""One call in progress: who the caller is, and what has been done for them so far.

The model never tells the tools who the caller is. This file remembers who find_tenant
identified, so one tenant's call can't see or change another tenant's visits.
"""
import re

import database
import urgency
from repair_functions import FUNCTION_MAP, TRADES, alert_on_call, as_times, open_slots

# Claire saying one of these means the problem is urgent, whether or not she has acted on it.
URGENT_WORDS = re.compile(r"\b911\b|\balert(ed|ing)?\b|immediate emergency", re.I)
CANCEL = re.compile(r"\bcancel|\bcall (it|that|the visit) off\b|\b(don't|do not|no longer) need (it|the|that|my|this|you|anyone|someone)\b", re.I)
KEEP = re.compile(r"\b(don't|do not|not) (want to )?cancel|"
                  # Not any "keep": "the tap keeps dripping" was once heard as "the tap keep stripping".
                  r"\bkeep (it|that|this|them|my|the|both|everything)\b|\b(to|rather|please|just|let's) keep\b|"
                  r"^\W*keep\b|\bnot sure\b", re.I)
HOUR = re.compile(r"\b(one|three|eight|ten|1|3|8|10)(?::00)? ?(?:o'?clock|[ap]\.?m\b)", re.I)
HOURS = {"one": 13, "1": 13, "three": 15, "3": 15, "eight": 8, "8": 8, "ten": 10, "10": 10}
NO = re.compile(r"^\W*(actually,? |um,? |uh,? )*(no|nope|nah|wait)\b(?! problem)|\bnone of\b", re.I)
YES = re.compile(r"^\W*(yes|yeah|yep|yup|sure|correct|right|please do|go ahead)\b", re.I)
DAY = re.compile(r"\b(monday|tuesday|wednesday|thursday|friday|saturday|sunday|tomorrow)\b", re.I)
WANTS_DAY = re.compile(r"\b(any ?time|free|works?|available|come|visit|possible|fine|great|good|suits?|prefer|how about)\b", re.I)
NOT_WANTED = re.compile(r"\b(since|last|until|except|not|can't|cannot|don't|started|every|yesterday)\b", re.I)
MOVE = re.compile(r"\b(re-?schedul\w*|mov(e|ing)|chang(e|ing)|switch|push|different (time|day)|another (time|day)|new time)\b", re.I)
VISIT = re.compile(r"\b(visit|appointment|booking)\b", re.I)
DIGITS = {word: str(n) for n, word in enumerate(
    "zero one two three four five six seven eight nine".split())} | {"oh": "0", "o": "0"}
REPEATS = {"double": 2, "triple": 3}
FILLERS = {"um", "uh", "and", "then", "dash"}
NEEDS_TENANT = {"book_repair", "find_visits", "cancel_visit", "reschedule_visit"}


def day_wanted(words):
    """The one day a caller asked for. The model sometimes misses it when they say a lot at once."""
    asked = [s for s in re.split(r"[.?!]", words) if DAY.search(s) and WANTS_DAY.search(s)
             and not NOT_WANTED.search(s)]
    days = {d.lower() for s in asked for d in DAY.findall(s)}
    return days.pop() if len(days) == 1 else None


def digits_in(words):
    """The digits someone read out, such as "five five five, oh one oh", or "" if there are none."""
    runs, times = [""], 1
    tokens = [t for t in re.findall(r"[a-z]+|\d", words.lower()) if t not in FILLERS]
    for token in tokens:
        if token in REPEATS:
            times = REPEATS[token]
            continue
        digit = DIGITS.get(token, token if token.isdigit() else None)
        if digit:
            runs[-1] += digit * times
        elif runs[-1]:
            runs.append("")
        times = 1
    longest = max(runs, key=len)
    # "One of my sinks" isn't a phone number, but "one" on its own can be the end of one.
    only_digits = all(t in DIGITS or t in REPEATS or t.isdigit() for t in tokens)
    return longest if len(longest) >= 3 or only_digits else ""


def digit_answers(said):
    """The digits in each answer that had any, without a leading "+1" or "Oh, five..."."""
    pieces = [digits for digits in map(digits_in, said) if digits]
    return [p[1:] if len(p) == 11 and p[0] in "01" else p for p in pieces]


def number_at_the_end(pieces):
    """The phone number that the last few answers add up to, or None."""
    number = ""
    for piece in reversed(pieces):
        number = piece + number
        if len(number) >= 10:
            return number if len(number) == 10 else None


def phones_heard(said):
    """Every full phone number the caller read out, newest first, even if they paused partway.

    Only whole answers are joined, so "555 010", "0101", "555", "0101" gives the first number
    and never a mixture of the two attempts.
    """
    pieces = digit_answers(said)
    numbers = [number_at_the_end(pieces[:end]) for end in range(len(pieces), 0, -1)]
    return [n for n in dict.fromkeys(numbers) if n]


def unfinished_number(said):
    """The digits said since the last full number, if they have started again. Otherwise ""."""
    pieces, rest = digit_answers(said), ""
    while pieces and not number_at_the_end(pieces):
        rest = pieces.pop() + rest
    return rest if pieces and len(rest) < 10 else ""


def names_said(heard):
    """Short answers that could be a name, newest first, without words like "No, it's"."""
    names = [re.sub(r"\b(no|sorry|it's|it is|i'm|my name is|actually|not)\b|[^\w\s'-]", " ", words, flags=re.I).split()
             for words in reversed(heard) if not re.search(r"\d", words) and not digits_in(words)]
    return [" ".join(name) for name in names if 1 <= len(name) <= 3]


def hour_wanted(heard):
    """The visit hour the caller asked for most recently, such as 13 for "one o'clock"."""
    hours = [h for words in heard for h in HOUR.findall(words.replace("’", "'"))]
    return HOURS[hours[-1].lower()] if hours else None


class Call:
    def __init__(self):
        self.tenant_id = None
        self.name = None
        self.alert_id = None
        self.trade = None    # the kind of repair being discussed
        self.offered = []    # slot_ids of the times most recently found
        self.last_heard = ""
        self.heard = []      # everything the caller has said
        self.last_said = ""  # everything Claire has said since then
        self.asked_to_cancel = False
        self.urgency = "non_emergency"
        self.failed_reports = 0
        self.new_problem = False  # reported in this call and not booked yet
        self.results = {}    # results Deepgram hasn't confirmed yet, by function call id

    def hear(self, role, text):
        """Send the alert ourselves if Claire talks about one that she never sent.

        The model sometimes says "I'll report this as an emergency" and then does nothing.
        """
        if not text.strip():
            return  # a noise with no words in it
        if role == "user":
            self.last_heard = text
            self.heard.append(text)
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
        if name == "find_tenant":
            # The model once turned a number it had heard correctly into the wrong digits.
            so_far = "".join(digit_answers(self.heard))
            passed = "".join(arguments.get("phone") or [])
            numbers = phones_heard(self.heard) or [so_far if 0 < len(so_far) < 10 else passed]
            arguments["phone"] = [numbers[0]]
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
        asked_to_move = any(MOVE.search(words) and VISIT.search(words) for words in self.heard)
        if name == "reschedule_visit" and self.new_problem and not asked_to_move:
            # A caller choosing a time for a new problem said "can I change it to Thursday?", and
            # it moved the visit they already had for something else.
            return {"error": "Nothing was changed. This time is for the new problem they called about, "
                             "not for a visit they already have. Use book_repair now, with slot_id "
                             f"{arguments.get('slot_id')}."}
        if name == "cancel_visit" and not self.wants_to_cancel():
            return {"error": "Nothing was cancelled, and the visit is still booked. The caller has "
                             "not clearly asked to cancel. Tell them the visit is staying as it is, "
                             "and offer to look at another day."}

        result = FUNCTION_MAP[name](**arguments)
        if name == "find_tenant" and "error" in result:
            # "Brianna." "No, Priya." The model once kept using the name it had misheard.
            names = [arguments.get("name", ""), *names_said(self.heard)]
            tries = (FUNCTION_MAP[name](phone=[n], name=who) for n in numbers for who in names)
            result = next((t for t in tries if "error" not in t), result)
            rest = unfinished_number(self.heard)
            if "error" in result and rest:  # they are saying it again, so let them finish
                result = FUNCTION_MAP[name](phone=[rest], name=arguments.get("name", ""))
        if "error" not in result:
            self.remember(name, arguments, result)
            if "open_times" in result:
                self.add_times_at_their_hour(result)
            if result.get("open_times") and self.tenant_id is None:
                # It once said "I've scheduled a visit" before it knew who was calling.
                result["next"] = ("Nothing is booked yet. You can say whether the day they asked for is open, "
                                  "but ask for their name and phone number now, before they choose a time.")
            elif self.tenant_id and name in ("find_tenant", "report_problem", "check_open_times"):
                # Code says which case this is. Given both rules at once, it told a caller with a new
                # problem that their visit was "staying at its old time". They had no visit.
                if self.new_problem:
                    result["next"] = ("Nothing is booked for this problem. If they turn a time down, it is "
                                      "still not booked: offer another time or day. If none suits them, "
                                      "say \"Okay, nothing is booked for this yet.\"")
                    if name == "report_problem":  # it once asked a caller for their name twice
                        result["next"] += (f" You already know this is {self.name}, so don't ask for "
                                           "their name or phone number again.")
                elif name == "check_open_times":
                    result["next"] = ("If they already have a visit and no new time suits them, do not cancel "
                                      "it: tell them it is staying at its old time, and offer another day.")
        elif name == "report_problem":
            self.failed_reports += 1
        return result

    def add_times_at_their_hour(self, result):
        """Find other days for a caller who can only do one o'clock, say.

        It once kept offering such a caller 8 AM and 10 AM until they gave up.
        """
        hour = hour_wanted(self.heard)
        if hour is None or not self.trade:
            return
        times = as_times(open_slots(self.trade, hour=hour))
        found = {t["slot_id"] for t in result["open_times"]}
        if times and not found & {t["slot_id"] for t in times}:
            result["other_days_at_the_hour_they_asked_for"] = times

    def remember(self, name, arguments, result):
        if name == "find_tenant":
            self.tenant_id, self.name = result["tenant_id"], result["name"]
            if self.alert_id:
                alert_on_call(tenant_id=self.tenant_id, alert_id=self.alert_id)
                result["say_exactly"] = (f"Thank you, {result['name'].split()[0]}. Our on-call person has your name and address now. "
                                         "Is there anything else they should know?")
        if name == "report_problem":
            self.failed_reports = 0
            self.new_problem = True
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
        if name == "book_repair":
            self.new_problem = False

    def view(self):
        """What the tenant's page may show: nothing personal until they are identified."""
        view = {"trade": self.trade, "offered": self.offered, "tenant": None, "visits": []}
        if self.tenant_id is not None:
            view.update(database.tenant_view(self.tenant_id))
        return view
