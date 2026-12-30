"""One call in progress: who the caller is, and what has been done for them so far.

The model never tells the tools who the caller is. This file remembers who find_tenant
identified, so one tenant's call can't see or change another tenant's visits.
"""
import re

import database
import memory
import urgency
from repair_functions import FUNCTION_MAP, TRADES, alert_on_call, as_times, find_visits, open_slots

# Claire saying one of these means the problem is urgent, whether or not she has acted on it.
URGENT_WORDS = re.compile(r"\b911\b|\balert(ed|ing)?\b|immediate emergency", re.I)
NOTHING_NEW = re.compile(r"\W*((okay|ok|no|yes|yeah|great|alright|good|thanks|thank you|bye|that's all|that's it|please|sure|perfect|sounds good|"
                         r"(that|it|the (first|second) one|that one) (works|is (fine|good|great|perfect)))\b\W*)+", re.I)
# Questions where "Yes" can't mean something is dangerous. "Is water coming in fast?" isn't one.
EVERYDAY_QUESTION = re.compile(r"\b(works?|suits?|times?|days?|visit|book|anything else|still need|still there|[ap]m)\b", re.I)
CANCEL = re.compile(r"\bcancel|\bcall (it|that|the visit) off\b|\b(don't|do not|no longer) need (it|the|that|my|this|you|anyone|someone)\b", re.I)
KEEP = re.compile(r"\b(don't|do not|not) (want to )?cancel|"
                  # Not any "keep": "the tap keeps dripping" was once heard as "the tap keep stripping".
                  r"\bkeep (it|that|this|them|my|the|both|everything)\b|\b(to|rather|please|just|let's) keep\b|"
                  r"^\W*keep\b|\bnot sure\b", re.I)
# The model once sent the handyman to a bathroom faucet.
PLUMBING = re.compile(r"^(?!.*\b(cabinet|cupboard|door|tiles?|paint|mold|ants?|mouse|mice|roach\w*|holder)\b)"
                      r".*\b(faucets?|taps?|toilets?|pipes?|drains?|draining|plumbing)\b", re.I)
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
    def __init__(self, call_id=None):
        self.call_id = call_id
        self.notes = []       # what memory and the rules did, for the developer's trace page
        self.report_ids = []  # the problems from this call, as kept in memory
        self.report_id = None  # the one being discussed, until it is booked
        self.problem = ""
        self.pending = {}     # preferences heard before the caller was identified
        self.recalled = None  # the problem that memory has already been used for
        self.brought_up = None  # an earlier problem Claire has already asked about in this call
        self.offered_best_time = False
        self.same_visit = None  # a visit they already have that may be for this problem
        self.tenant_id = None
        self.name = None
        self.alert_id = None
        self.trade = None    # the kind of repair being discussed
        self.offered = []    # slot_ids of the times most recently found
        self.last_heard = ""
        self.heard = []      # everything the caller has said
        self.last_said = ""  # everything Claire has said since then
        self.asked_to_cancel = False
        self.said_nothing_new = False  # their latest words were only something like "Okay, thanks"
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
            self.listen_for_preferences(text)
            # "It's fixed now", "Would you like to cancel the visit?", "Yes" counts as well.
            agreed = CANCEL.search(self.last_said) and YES.search(text)
            if (CANCEL.search(text) or agreed) and not KEEP.search(text):
                self.asked_to_cancel = True
            question = self.last_said if "?" in self.last_said else ""
            said_yes = re.search(r"\b(yes|yeah|sure)\b", text, re.I)
            self.said_nothing_new = bool(NOTHING_NEW.fullmatch(text) and not (
                said_yes and question and not EVERYDAY_QUESTION.search(question)))
            self.last_said = ""
            return
        self.last_said += " " + text
        if self.last_heard and self.alert_id is None and URGENT_WORDS.search(text):
            if self.report_ids and self.urgency == "non_emergency" and self.said_nothing_new:
                # "They've been alerted", said after a routine booking, once woke someone for "Okay."
                self.note("rule", text="Sent no alert: the problem is routine, and the caller said nothing new")
                return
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

    def note(self, type, **details):
        self.notes.append({"type": type, **details})

    def take_notes(self):
        notes, self.notes = self.notes, []
        return notes

    def run(self, name, arguments):
        """Run one action the model asked for."""
        if name == "remember_preference":
            return self.remember_preference(**{k: arguments.get(k) for k in ("best_time", "note")})
        if name == "forget_preferences":
            return self.forget_preferences()
        if name not in FUNCTION_MAP:
            return {"error": f"Unknown function: {name}"}
        arguments = {k: v for k, v in arguments.items() if k not in ("tenant_id", "alert_id")}
        if name in NEEDS_TENANT:
            if self.tenant_id is None:
                self.note("rule", text="Refused: nobody has been identified yet")
                return {"error": "Nothing was done because you don't know who is calling. Ask for "
                                 "their name and phone number, use find_tenant, then try again."}
            arguments["tenant_id"] = self.tenant_id
        if name == "find_tenant":
            # The model once turned a number it had heard correctly into the wrong digits.
            so_far = "".join(digit_answers(self.heard))
            passed = "".join(arguments.get("phone") or [])
            numbers = phones_heard(self.heard) or [so_far if 0 < len(so_far) < 10 else passed]
            if numbers[0] != passed:
                self.note("rule", text="Used the digits the caller said, not the ones the model passed on")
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
            if arguments.get("trade") == "general" and PLUMBING.search(arguments["problem"]):
                arguments["trade"] = "plumbing"
                self.note("rule", text="Sent to a plumber: the model had picked general repairs")
        if name == "book_repair":
            arguments["urgency"] = self.urgency
        asked_to_move = any(MOVE.search(words) and VISIT.search(words) for words in self.heard)
        if (name == "reschedule_visit" and self.new_problem and not asked_to_move
                and arguments.get("booking_id") != self.same_visit):
            # A caller choosing a time for a new problem said "can I change it to Thursday?", and
            # it moved the visit they already had for something else.
            self.note("rule", text="Refused: the time is for a new problem, not an existing visit")
            return {"error": "Nothing was changed. This time is for the new problem they called about, "
                             "not for a visit they already have. Use book_repair now, with slot_id "
                             f"{arguments.get('slot_id')}."}
        if name == "cancel_visit" and not self.wants_to_cancel():
            self.note("rule", text="Refused: the caller hasn't clearly asked to cancel")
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
                                      "still not booked: offer another time, or use check_open_times "
                                      "for another day. Only once they say no other day works, "
                                      "say \"Okay, nothing is booked for this yet.\"")
                    if name == "report_problem":  # it once asked a caller for their name twice
                        result["next"] += (f" You already know this is {self.name}, so don't ask for "
                                           "their name or phone number again.")
                elif name == "check_open_times":
                    result["next"] = ("If they already have a visit and no new time suits them, do not cancel "
                                      "it: tell them it is staying at its old time, and offer another day.")
            try:
                self.keep_in_memory(name, arguments, result)
                if self.tenant_id:
                    self.use_memory(name, result)
            except Exception as error:  # what was just done still worked, so the call carries on
                self.note("memory_failed", why=f"{type(error).__name__}: {error}")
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
            self.problem = arguments["problem"]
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
        if name == "book_repair" or name == "reschedule_visit" and arguments["booking_id"] == self.same_visit:
            self.new_problem = False

    # Memory between calls. Code chooses what is recalled and the words, because the model is
    # better at saying a sentence it is given than at deciding what is safe or true to bring up.

    def keep_in_memory(self, name, arguments, result):
        """Save what happened, as it happens, so a dropped call is remembered too."""
        if name == "find_tenant":
            memory.identify(self.report_ids, self.tenant_id)
            if self.pending:
                memory.save_preferences(self.tenant_id, **self.pending)
                self.note("memory_saved", what=self.pending)
                self.pending = {}
        if name == "report_problem":
            if re.search(r"\b(also|another|as well|too|one more|second)\b", self.last_heard, re.I):
                self.report_id = None  # a second problem, not a correction of the first
            self.keep_report(arguments, "alerted" if "alert_id" in result else "not booked")
        if name == "book_repair" and self.report_id is None:  # booked without being reported first
            self.problem = arguments.get("problem") or "Repair"
            self.keep_report({"trade": self.trade, **arguments}, "not booked")
        if self.report_id and (name == "book_repair" or name == "reschedule_visit"
                               and arguments["booking_id"] == self.same_visit):
            memory.set_booking(self.report_id, result["booking_id"])
            self.note("memory_saved", what={"problem": self.problem, "outcome": "visit booked"})
            self.report_id = None

    def keep_report(self, arguments, outcome):
        self.report_id = memory.save_report(self.call_id, self.tenant_id, self.problem, arguments.get("kind"),
                                            arguments.get("trade"), outcome, self.report_id)
        if self.report_id not in self.report_ids:
            self.report_ids.append(self.report_id)
        self.note("memory_saved", what={"problem": self.problem, "outcome": outcome})

    def listen_for_preferences(self, words):
        found = memory.preferences_in(words)
        if not found:
            return
        self.pending.update(found)
        if self.tenant_id:
            try:
                memory.save_preferences(self.tenant_id, **found)
                self.note("memory_saved", what=found)
                self.pending = {}
            except Exception as error:
                self.note("memory_failed", why=f"{type(error).__name__}: {error}")

    def remember_preference(self, best_time=None, note=None):
        wrong = memory.check_preference(best_time, note, self.heard)
        if wrong:
            self.note("rule", text=f"Preference not kept: {wrong}")
            return {"error": f"Nothing was kept. {wrong}"}
        kept = {k: v for k, v in (("best_time", best_time), ("note", note)) if v}
        if self.tenant_id is None:
            self.pending.update(kept)
            return {"status": "This will be kept once you know who is calling.",
                    "next": "Carry on: ask for their name and phone number."}
        memory.save_preferences(self.tenant_id, **kept)
        self.note("memory_saved", what=kept)
        result = {"kept": kept, "next": "Tell them you'll remember that, in a few words, then carry on."}
        if best_time and self.new_problem and self.urgency == "non_emergency":
            result["open_times"] = as_times(open_slots(self.trade, between=memory.BEST_TIMES[best_time]))
            result["next"] = "Tell them you'll remember that, then offer the first of these times."
            self.offered = [t["slot_id"] for t in result["open_times"]]
        return result

    def forget_preferences(self):
        self.pending = {}
        if self.tenant_id is None:
            return {"error": "You don't know who is calling, so ask for their name and phone number first."}
        count = memory.forget_preferences(self.tenant_id)
        self.note("memory_forgotten", count=count)
        return {"forgotten": count, "next": "Tell them their preferences are gone. Their repair history is kept."}

    def use_memory(self, name, result):
        """Add what this caller's earlier calls have to say about this one."""
        if name == "book_repair":
            return self.follow_up(result)
        if name not in ("find_tenant", "report_problem"):
            return
        past = memory.past_reports(self.tenant_id, self.report_ids)
        likes = memory.preferences(self.tenant_id)
        if name == "find_tenant" and (past or likes):
            result["if_they_ask_what_you_remember"] = {
                "preferences": likes,
                "problems": [f"{p['problem']}: {p['outcome']}, {p['day']}" for p in past[:5]]}
        if not self.new_problem:
            return self.ask_what_it_is_about(past, result)
        same = [p for p in past if memory.same_thing(p["problem"], self.problem)]
        done = {p["booking_id"] for p in same if p["outcome"] == "visit done"}
        if len(done) >= memory.VISITS_BEFORE_FLAG:
            memory.flag(self.tenant_id, self.problem, len(done) + 1)
            self.note("staff_flagged", problem=self.problem, times=len(done) + 1)
        if self.urgency != "non_emergency" or self.alert_id:
            if past or likes:
                self.note("memory_held_back", why="This is urgent, so nothing from earlier calls was brought up")
            return
        if self.recalled and memory.same_thing(self.recalled, self.problem):
            if self.same_visit:
                result["next"] = f"They already have visit {self.same_visit} for this. Offer to keep it or move it."
            return  # once is enough
        self.recalled = self.problem
        thing, hello = memory.short_name(self.problem), f"Thanks, {self.name.split()[0]}. " * (name == "find_tenant")
        mine = next((v for v in find_visits(self.tenant_id)["visits"]
                     if memory.same_thing(v["problem"], self.problem)), None)
        if mine:
            self.same_visit = mine["booking_id"]
            memory.set_booking(self.report_id, self.same_visit)
            self.note("memory_recalled", what=mine, used_for="Checking before booking a second visit")
            result["say_exactly"] = (f"{hello}You already have a visit for your {memory.short_name(mine['problem'])} "
                                     f"on {mine['time']}. Is this the same problem?")
            result["next"] = (f"If it is the same problem, don't book another visit: booking_id {self.same_visit} "
                              "covers it, so offer to keep it or move it with reschedule_visit. If it is a "
                              "different problem, offer the earliest open time and use book_repair.")
            return
        remembered = ""
        if len(done) >= memory.VISITS_BEFORE_FLAG:
            remembered = (f"You've had {len(done)} visits for your {thing} already, so I've told the staff "
                          "that it keeps coming back. ")
        elif same:
            last = same[0]
            remembered = {
                "visit done": f"I see you had a visit for your {thing} {last['day']}. ",
                "cancelled": f"I remember you cancelled a visit for your {thing}. ",
                "not booked": f"I remember you called about your {thing} {last['day']}, and we didn't book a visit. ",
            }.get(last["outcome"], f"I remember you called about your {thing} {last['day']}. ")
        if self.brought_up and memory.same_thing(self.brought_up, self.problem):
            remembered = ""  # she has just said this, when she asked about it
        if remembered:
            self.note("memory_recalled", what=[f"{p['problem']}: {p['outcome']}, {p['day']}" for p in same],
                      used_for="Recognising the problem")
        self.offer_with_memory(result, hello, remembered, likes.get("best_time"))

    def offer_with_memory(self, result, hello, remembered, best_time):
        if hour_wanted(self.heard) or any(DAY.search(w) or "today" in w.lower() for w in self.heard):
            if remembered:  # what they ask for in this call beats what they said before
                result["next"] = f'First say exactly: "{hello}{remembered.strip()}" Then answer about the time they asked for.'
            return
        preferred = open_slots(self.trade, between=memory.BEST_TIMES[best_time]) if best_time else []
        times = as_times(preferred or open_slots(self.trade))
        if not times or not (remembered or preferred):
            return
        if preferred:
            reason = "" if self.offered_best_time else f"You told me {best_time}s are best, so "
            self.offered_best_time = True
            offer = f"{reason}how about {times[0]['time']}?"
            offer = offer[0].upper() + offer[1:]
            self.note("memory_recalled", what={"best_time": best_time}, used_for="Choosing which time to offer")
        else:
            offer = f"The earliest visit is {times[0]['time']}. Does that work for you?"
        result["say_exactly"] = hello + remembered + offer
        result["open_times"] = times
        self.offered = [t["slot_id"] for t in times]

    def ask_what_it_is_about(self, past, result):
        """They said who they are, but not what they want."""
        if any(MOVE.search(w) or CANCEL.search(w) or VISIT.search(w) for w in self.heard):
            return
        open_problem = memory.unfinished(past, [v["problem"] for v in find_visits(self.tenant_id)["visits"]])
        if open_problem:
            self.brought_up = open_problem["problem"]
            self.note("memory_recalled", what=open_problem["problem"], used_for="Asking about unfinished business")
            result["next"] = (f'If they haven\'t said what is wrong, ask exactly: "Are you calling about your '
                              f'{memory.short_name(open_problem["problem"])} from {open_problem["day"].removeprefix("on ")}?" '
                              f"If yes, use report_problem with: {open_problem['problem']}")

    def follow_up(self, result):
        """After booking one thing, ask once about another that was left unbooked."""
        past = memory.past_reports(self.tenant_id, self.report_ids)
        left = memory.unfinished(past, [v["problem"] for v in find_visits(self.tenant_id)["visits"]])
        if left:
            memory.asked_about(left["id"])
            self.brought_up = left["problem"]
            self.note("memory_recalled", what=left["problem"], used_for="Asking about unfinished business")
            result["next"] = (f'Say it is booked, then ask exactly: "You also told us about your '
                              f'{memory.short_name(left["problem"])} {left["day"]}, and nothing was booked. Does that '
                              f'still need fixing?" If yes, use report_problem with: {left["problem"]}')

    def view(self):
        """What the tenant's page may show: nothing personal until they are identified."""
        view = {"trade": self.trade, "offered": self.offered, "tenant": None, "visits": []}
        if self.tenant_id is not None:
            view.update(database.tenant_view(self.tenant_id))
        return view
