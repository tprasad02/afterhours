"""The actions the agent can take. Each one is described to the model in config.json."""
import sqlite3
from datetime import date, datetime, timedelta
from difflib import SequenceMatcher

import database
import urgency


def spoken_time(starts_at):
    """'2026-12-24T13:00:00' -> 'Thursday, December 24 at 1 PM'"""
    when = datetime.fromisoformat(starts_at)
    hour = when.hour % 12 or 12
    return f"{when:%A, %B} {when.day} at {hour} {when:%p}"


def names_match(said, name):
    """Allow for a name being misheard, like "Pria" for "Priya". A first name is enough."""
    said, name = said.lower().strip(), name.lower()
    return any(SequenceMatcher(None, a, b).ratio() >= 0.7
               for a in (said, said.split(" ")[0]) for b in (name, name.split()[0]))


def find_tenant(phone, name):
    """Identify a tenant by phone number and name. Both must match.

    phone is a list of the groups of digits the caller said, like ["555", "010", "0101"].
    They are joined here because the model sometimes scrambles digits when it joins them.
    """
    digits = "".join(c for c in "".join(phone) if c.isdigit())
    if len(digits) == 11 and digits[0] == "1":
        digits = digits[1:]  # the +1 country code
    if len(digits) > 10:
        return {"error": "The number was not entered correctly. Ask the caller to say it again, "
                         "then call find_tenant with only the new groups. Do not count the "
                         "digits yourself: find_tenant checks them."}
    if len(digits) < 10:
        # People pause between groups of digits, so this is often only part of the number.
        return {"error": f"Incomplete number: only {len(digits)} of 10 digits. Wait for the "
                         "caller to say the rest, then look up all the groups together. "
                         "Do not say the tenant was not found.",
                "say_exactly": "Go on." if digits else "What's your phone number?"}
    if not name.strip():
        return {"error": "Ask the caller for their name, then use find_tenant again."}
    with database.connect() as db:
        tenant = db.execute("SELECT * FROM tenants WHERE phone = ?", (digits,)).fetchone()
    if not tenant or not names_match(name, tenant["name"]):
        # The same answer either way, so nobody can find out whose number it is.
        return {"error": f"No tenant matches the name {name} with the number {' '.join(digits)}. "
                         "Read both back and ask the caller to correct them. You cannot look "
                         "anyone up with only one of the two."}
    return {"tenant_id": tenant["id"], "name": tenant["name"]}


TRADES = ["plumbing", "heating", "electrical", "general"]
WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


def find_date(day):
    """Turn 'Friday', 'tomorrow' or '2026-12-31' into a date, or None if it isn't one.

    This is code's job because the model got it wrong: it booked a Wednesday as "Friday".
    """
    day, today = day.strip().lower(), date.today()
    if day in ("today", "tomorrow"):
        return today + timedelta(days=day == "tomorrow")
    if day in WEEKDAYS:
        return today + timedelta(days=(WEEKDAYS.index(day) - today.weekday()) % 7)
    try:
        return date.fromisoformat(day)
    except ValueError:
        return None


def open_slots(trade, day=None, hour=None, between=(0, 24)):
    """The next three open visits for a trade, or every open one on a given date.

    hour asks for one hour of the day, and between for part of it, such as (0, 12) for mornings.
    """
    with database.connect() as db:
        return db.execute(
            "SELECT slots.id, slots.starts_at, technicians.name FROM slots "
            "JOIN technicians ON technicians.id = slots.technician_id "
            "WHERE technicians.trade = ? AND slots.starts_at > ? "
            "AND (? IS NULL OR date(slots.starts_at) = ?) "
            "AND (? IS NULL OR CAST(strftime('%H', slots.starts_at) AS INTEGER) = ?) "
            "AND CAST(strftime('%H', slots.starts_at) AS INTEGER) >= ? "
            "AND CAST(strftime('%H', slots.starts_at) AS INTEGER) < ? "
            "AND slots.id NOT IN (SELECT slot_id FROM bookings WHERE status = 'booked') "
            "ORDER BY slots.starts_at LIMIT ?",
            (trade, datetime.now().isoformat(), day, day, hour, hour, *between, 3 if day is None else 10),
        ).fetchall()


def as_times(slots):
    return [{"slot_id": s["id"], "time": spoken_time(s["starts_at"]), "technician": s["name"]} for s in slots]


def check_open_times(trade, day=None):
    """Find open visits for a trade, optionally on one day the caller asked for."""
    result = {}
    if day is None or day.strip().lower() == "any":
        slots = open_slots(trade)
        # Without this, the model told a caller that these were the only times left.
        result["note"] = ("These are only the earliest times. Other days may be open too: if the "
                          "caller asks for a day, use check_open_times again with that day.")
    else:
        when = find_date(day)
        if when is None:
            return {"error": f"'{day}' is not a day. Use a weekday name, today, tomorrow or YYYY-MM-DD."}
        slots = open_slots(trade, when.isoformat())
        if not slots and when == date.today() and day.strip().lower() in WEEKDAYS:
            when += timedelta(days=7)  # "Monday", said late on a Monday, means the next one
            slots = open_slots(trade, when.isoformat())
        result["day"] = f"{when:%A, %B} {when.day}"
    return {"open_times": as_times(slots), **result}


def open_within_a_day(trade):
    now = datetime.now()
    with database.connect() as db:
        return db.execute(
            "SELECT 1 FROM slots JOIN technicians ON technicians.id = slots.technician_id "
            "WHERE technicians.trade = ? AND slots.starts_at > ? AND slots.starts_at <= ? "
            "AND slots.id NOT IN (SELECT slot_id FROM bookings WHERE status = 'booked')",
            (trade, now.isoformat(), (now + timedelta(days=1)).isoformat()),
        ).fetchone() is not None


def report_problem(problem=None, trade="general", kind=None, day="any", tenant_id=None, alert_id=None):
    """Record what is wrong. Code decides how urgent it is and whether to alert someone.

    The model used to say "I'll alert someone now" and then ask for a phone number first.
    Alerting here means it happens as soon as the problem is known. The words are chosen here
    too, because the model kept promising that help was coming even when told not to.
    """
    if trade not in TRADES:
        return {"error": f"Nothing was recorded. trade must be one of {TRADES}."}
    if kind not in (*urgency.KINDS, urgency.UNCLEAR):
        what = "You left out kind." if kind is None else f"{kind} is not a kind."
        return {"error": f"Nothing was recorded. {what} Use report_problem again and set kind to "
                         f"the closest of: {', '.join(urgency.KINDS)}."}
    level = urgency.level(kind)
    result = {"urgency": level}
    if level == "immediate_emergency" or (level == "emergency" and not open_within_a_day(trade)):
        result.update(alert_on_call(problem, tenant_id, alert_id))
    if level == "immediate_emergency":
        result["say_exactly"] = urgency.SAY_FIRST.get(kind, "") + "I've alerted our on-call person."
        # Even with instructions not to, it told two callers that someone was "on their way".
        result["remember"] = ("Nobody has said if or when they will come. In this call, never say that "
                              "someone is coming, on their way or will be there soon.")
        if tenant_id is None:
            result["say_exactly"] += " What's your name and phone number, so they know where to go?"
        return result
    if level == "emergency" and tenant_id is None:
        # Left to itself, the model says "I'll get someone out right away" here.
        result["say_exactly"] = ("I've alerted our on-call person. " if "alert_id" in result else
                                 "That's urgent, so let's find you the earliest visit. ")
        result["say_exactly"] += "Can I get your name and phone number?"
    times = check_open_times(trade, None if day.strip().lower() in ("", "any") else day)
    # If the day makes no sense, still offer something.
    return {**result, **(check_open_times(trade) if "error" in times else times)}


def alert_on_call(problem=None, tenant_id=None, alert_id=None):
    """Alert the on-call person, or add details to an alert already sent in this call."""
    with database.connect() as db:
        if alert_id is None:
            alert_id = db.execute(
                "INSERT INTO alerts (tenant_id, problem, created_at) VALUES (?, ?, ?)",
                (tenant_id, problem, datetime.now().isoformat()),
            ).lastrowid
        else:
            updated = db.execute(
                "UPDATE alerts SET problem = COALESCE(?, problem), "
                "tenant_id = COALESCE(?, tenant_id) WHERE id = ?",
                (problem, tenant_id, alert_id),
            ).rowcount
            if not updated:
                return {"error": f"There is no alert {alert_id}"}
    return {"alert_id": alert_id, "status": "The on-call person has been alerted"}


def book_repair(tenant_id, slot_id, problem, urgency):
    """Book a repair visit in an open slot."""
    try:
        with database.connect() as db:
            slot = db.execute("SELECT starts_at FROM slots WHERE id = ?", (slot_id,)).fetchone()
            if not slot or slot["starts_at"] <= datetime.now().isoformat():
                return {"error": "Nothing was booked. That slot_id is in the past or doesn't exist. "
                                 "Use check_open_times and offer one of the times it returns."}
            booking_id = db.execute(
                "INSERT INTO bookings (slot_id, tenant_id, problem, urgency) VALUES (?, ?, ?, ?)",
                (slot_id, tenant_id, problem, urgency),
            ).lastrowid
    except sqlite3.IntegrityError:
        # The database refused because someone else has this slot.
        return {"error": "Nothing was booked. That time was just taken. "
                         "Use check_open_times and offer another time."}
    return {"booking_id": booking_id, "time": spoken_time(slot["starts_at"])}


UPCOMING_VISITS = (
    "SELECT bookings.id, bookings.problem, slots.starts_at, technicians.name, technicians.trade "
    "FROM bookings JOIN slots ON slots.id = bookings.slot_id "
    "JOIN technicians ON technicians.id = slots.technician_id "
    "WHERE bookings.status = 'booked' AND bookings.tenant_id = ? AND slots.starts_at > ? "
)
NOT_THEIRS = {"error": "Nothing was changed. This tenant has no upcoming visit with that "
                       "booking_id. Use find_visits to get the right one."}


def find_visits(tenant_id):
    """List a tenant's upcoming visits."""
    with database.connect() as db:
        visits = db.execute(UPCOMING_VISITS + "ORDER BY slots.starts_at",
                            (tenant_id, datetime.now().isoformat())).fetchall()
    return {"visits": [
        {"booking_id": v["id"], "time": spoken_time(v["starts_at"]), "problem": v["problem"],
         "trade": v["trade"], "technician": v["name"]}
        for v in visits
    ]}


def find_visit(db, tenant_id, booking_id):
    """One upcoming visit, or None if it isn't this tenant's to change."""
    return db.execute(UPCOMING_VISITS + "AND bookings.id = ?",
                      (tenant_id, datetime.now().isoformat(), booking_id)).fetchone()


def cancel_visit(tenant_id, booking_id):
    """Cancel a visit, which frees its slot for someone else."""
    with database.connect() as db:
        visit = find_visit(db, tenant_id, booking_id)
        if not visit:
            return NOT_THEIRS
        db.execute("UPDATE bookings SET status = 'cancelled' WHERE id = ?", (booking_id,))
    return {"cancelled": visit["problem"], "time": spoken_time(visit["starts_at"])}


def reschedule_visit(tenant_id, booking_id, slot_id):
    """Move a visit to another open slot. If that fails, the old time is kept."""
    try:
        with database.connect() as db:
            visit = find_visit(db, tenant_id, booking_id)
            if not visit:
                return NOT_THEIRS
            slot = db.execute(
                "SELECT slots.starts_at FROM slots "
                "JOIN technicians ON technicians.id = slots.technician_id "
                "WHERE slots.id = ? AND technicians.trade = ? AND slots.starts_at > ?",
                (slot_id, visit["trade"], datetime.now().isoformat()),
            ).fetchone()
            if not slot:
                return {"error": "The visit was not moved and the old time still stands. That "
                                 f"slot_id is not a future {visit['trade']} visit. Use "
                                 "check_open_times with that trade."}
            db.execute("UPDATE bookings SET slot_id = ? WHERE id = ?", (slot_id, booking_id))
    except sqlite3.IntegrityError:
        return {"error": "The visit was not moved and the old time still stands. The new time "
                         "was just taken. Use check_open_times and offer another time."}
    return {"booking_id": booking_id, "old_time": spoken_time(visit["starts_at"]),
            "new_time": spoken_time(slot["starts_at"])}


FUNCTION_MAP = {
    "report_problem": report_problem,
    "find_tenant": find_tenant,
    "check_open_times": check_open_times,
    "book_repair": book_repair,
    "find_visits": find_visits,
    "cancel_visit": cancel_visit,
    "reschedule_visit": reschedule_visit,
}
