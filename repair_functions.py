"""The actions the agent can take. Each one is described to the model in config.json."""
import sqlite3
from datetime import date, datetime, timedelta

import database


def spoken_time(starts_at):
    """'2026-12-24T13:00:00' -> 'Thursday, December 24 at 1 PM'"""
    when = datetime.fromisoformat(starts_at)
    hour = when.hour % 12 or 12
    return f"{when:%A, %B} {when.day} at {hour} {when:%p}"


def find_tenant(phone):
    """Look up a tenant by phone number.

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
                         "Do not say the tenant was not found."}
    with database.connect() as db:
        tenant = db.execute("SELECT * FROM tenants WHERE phone = ?", (digits,)).fetchone()
    if not tenant:
        return {"error": f"No tenant found with the number {' '.join(digits)}. Read these digits "
                         "back and ask the caller to say their number again. You cannot "
                         "look anyone up by name."}
    return {"tenant_id": tenant["id"], "name": tenant["name"], "address": tenant["address"]}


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


def check_open_times(trade, day=None):
    """Find up to three open visits for a trade, optionally on one day the caller asked for."""
    if day is not None:
        when = find_date(day)
        if when is None:
            return {"error": f"'{day}' is not a day. Use a weekday name, today, tomorrow or YYYY-MM-DD."}
        day = when.isoformat()
    with database.connect() as db:
        slots = db.execute(
            "SELECT slots.id, slots.starts_at, technicians.name FROM slots "
            "JOIN technicians ON technicians.id = slots.technician_id "
            "WHERE technicians.trade = ? AND slots.starts_at > ? "
            "AND (? IS NULL OR date(slots.starts_at) = ?) "
            "AND slots.id NOT IN (SELECT slot_id FROM bookings WHERE status = 'booked') "
            "ORDER BY slots.starts_at LIMIT 3",
            (trade, datetime.now().isoformat(), day, day),
        ).fetchall()
    result = {"open_times": [
        {"slot_id": s["id"], "time": spoken_time(s["starts_at"]), "technician": s["name"]}
        for s in slots
    ]}
    if day:
        result["day"] = f"{when:%A, %B} {when.day}"
    else:
        # Without this, the model told a caller that these were the only times left.
        result["note"] = ("These are only the earliest times. Other days may be open too: if the "
                          "caller asks for a day, use check_open_times again with that day.")
    return result


def alert_on_call(problem, tenant_id=None, alert_id=None):
    """Alert the on-call person, even if we don't know who is calling yet.

    Pass alert_id to add details to an earlier alert instead of sending a new one.
    """
    with database.connect() as db:
        if alert_id is None:
            alert_id = db.execute(
                "INSERT INTO alerts (tenant_id, problem, created_at) VALUES (?, ?, ?)",
                (tenant_id, problem, datetime.now().isoformat()),
            ).lastrowid
        else:
            updated = db.execute(
                "UPDATE alerts SET problem = ?, tenant_id = COALESCE(?, tenant_id) WHERE id = ?",
                (problem, tenant_id, alert_id),
            ).rowcount
            if not updated:
                return {"error": f"There is no alert {alert_id}"}
        known = db.execute("SELECT tenant_id FROM alerts WHERE id = ?", (alert_id,)).fetchone()[0]
    result = {"alert_id": alert_id, "status": "The on-call person has been alerted"}
    if known is None:
        result["missing"] = "The alert does not say who is calling or where they live"
    return result


def book_repair(tenant_id, slot_id, problem, urgency):
    """Book a repair visit in an open slot."""
    try:
        with database.connect() as db:
            if not db.execute("SELECT 1 FROM tenants WHERE id = ?", (tenant_id,)).fetchone():
                return {"error": "Nothing was booked because the tenant_id is wrong. The time is "
                                 "still open. Use find_tenant with the caller's phone number, "
                                 "then book the same slot_id."}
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
    "find_tenant": find_tenant,
    "check_open_times": check_open_times,
    "alert_on_call": alert_on_call,
    "book_repair": book_repair,
    "find_visits": find_visits,
    "cancel_visit": cancel_visit,
    "reschedule_visit": reschedule_visit,
}
