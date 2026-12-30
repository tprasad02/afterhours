"""What Claire remembers from one call to the next.

Code writes and picks the memories, not the model. A report's outcome comes from what
happened to the booking, so she can't remember a visit that was never made. Nothing here
is given to the model until call.py knows who is calling, and then only that caller's own.
"""
import re
from datetime import datetime, timedelta

import database

REMEMBER_FOR = timedelta(days=180)
FOLLOW_UP_FOR = timedelta(days=60)   # how long an unbooked problem is worth asking about
PATTERN_WITHIN = timedelta(days=7)
VISITS_BEFORE_FLAG = 2               # so the third report of the same thing goes to staff

THINGS = {
    "tap": r"taps?|faucets?", "sink": r"sinks?|basins?", "toilet": "toilets?", "shower": "showers?",
    "bathtub": r"bath|bathtub|tub", "drain": "drains?", "pipe": "pipes?", "radiator": "radiators?",
    "boiler": "boilers?", "heating": r"heat|heating|heaters?", "hot water": "hot water",
    "outlet": r"outlets?|sockets?", "light": r"lights?|lamps?", "switch": "switch(es)?", "stove": r"stoves?|burners?",
    "oven": "ovens?", "fridge": r"fridge|refrigerator|freezer", "dishwasher": "dishwashers?",
    "washer": r"washer|washing machine", "door": "doors?", "window": "windows?", "lock": "locks?",
    "cabinet": r"cabinets?|cupboards?", "drawer": "drawers?", "ceiling": "ceilings?", "wall": "walls?",
    "floor": r"floors?|tiles?|carpets?", "mold": r"mold|mould", "mice": r"mice|mouse", "roaches": r"roach(es)?|cockroach(es)?",
}
PLACES = {
    "kitchen": "kitchen", "bathroom": "bathroom", "bedroom": "bedroom", "living room": "living room",
    "hallway": r"hall|hallway", "closet": "closet", "balcony": "balcony", "front": r"front|entry|entrance",
}
BEST_TIMES = {"morning": (0, 12), "afternoon": (12, 24)}
# Not things to keep on file about someone's home.
PRIVATE = re.compile(r"\d{3,}|\b(codes?|passwords?|pin|cards?|social security|ssn|bank)\b", re.I)
SMALL_WORDS = {"the", "and", "has", "have", "for", "are", "with", "they", "their", "there", "caller", "tenant", "please"}
# Problems that can have one cause for a whole building.
SHARED = ("no_heat", "no_hot_water", "no_water_at_all", "no_power_in_apartment", "gas_leak", "flooding",
          "sewage_backup_or_leak", "severe_pest_infestation", "a_few_pests")


def mentioned(words, names):
    found = [(m.start(), name) for name, pattern in names.items()
             if (m := re.search(rf"\b({pattern})\b", words or "", re.I))]
    return [name for _, name in sorted(found)]


def same_thing(one, other):
    """Whether two descriptions are about the same thing: a kitchen sink isn't a bathroom sink."""
    places = set(mentioned(one, PLACES)), set(mentioned(other, PLACES))
    return (bool(set(mentioned(one, THINGS)) & set(mentioned(other, THINGS)))
            and not (all(places) and not places[0] & places[1]))


def short_name(problem):
    """"Kitchen sink is leaking a little" becomes "kitchen sink"."""
    return " ".join(mentioned(problem, PLACES)[:1] + mentioned(problem, THINGS)[:1]) or "repair"


def spoken_day(moment):
    days = (datetime.now().date() - moment.date()).days
    return {0: "earlier today", 1: "yesterday"}.get(days, f"on {moment:%A, %B} {moment.day}")


# Past calls

def save_report(call_id, tenant_id, problem, kind, trade, outcome, report_id=None):
    """Keep one problem from one call, or correct what was kept if the caller corrects it."""
    with database.connect() as db:
        if report_id:
            db.execute("UPDATE reports SET problem = ?, kind = ?, trade = ?, outcome = ? WHERE id = ?",
                       (problem, kind, trade, outcome, report_id))
            return report_id
        return db.execute(
            "INSERT INTO reports (call_id, tenant_id, problem, kind, trade, outcome, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (call_id, tenant_id, problem, kind, trade, outcome, datetime.now().isoformat())).lastrowid


def identify(report_ids, tenant_id):
    """The caller said who they are after saying what is wrong."""
    with database.connect() as db:
        db.executemany("UPDATE reports SET tenant_id = ? WHERE id = ? AND tenant_id IS NULL",
                       [(tenant_id, r) for r in report_ids])


def set_booking(report_id, booking_id):
    with database.connect() as db:
        db.execute("UPDATE reports SET outcome = 'booked', booking_id = ? WHERE id = ?", (booking_id, report_id))


def past_reports(tenant_id, leave_out=()):
    """One caller's earlier problems, newest first, and what became of each."""
    now = datetime.now()
    with database.connect() as db:
        rows = db.execute(
            "SELECT reports.*, bookings.status, slots.starts_at FROM reports "
            "LEFT JOIN bookings ON bookings.id = reports.booking_id "
            "LEFT JOIN slots ON slots.id = bookings.slot_id "
            "WHERE reports.tenant_id = ? AND reports.created_at > ? ORDER BY reports.created_at DESC",
            (tenant_id, (now - REMEMBER_FOR).isoformat())).fetchall()
    past = []
    for row in map(dict, rows):
        if row["id"] in leave_out:
            continue
        if row["booking_id"]:
            row["outcome"] = ("cancelled" if row["status"] == "cancelled" else
                              "visit done" if row["starts_at"] <= now.isoformat() else "visit booked")
        row["day"] = spoken_day(datetime.fromisoformat(row["starts_at"] if row["outcome"] == "visit done"
                                                       else row["created_at"]))
        past.append(row)
    return past


def unfinished(past, upcoming):
    """The newest problem that was never booked, unless it was dealt with or already asked about."""
    since = (datetime.now() - FOLLOW_UP_FOR).isoformat()
    for report in past:
        later = [p["problem"] for p in past if p["created_at"] > report["created_at"] and p["booking_id"]]
        if (report["outcome"] == "not booked" and not report["asked_again"] and report["created_at"] > since
                and not any(same_thing(report["problem"], p) for p in later + upcoming)):
            return report


def asked_about(report_id):
    """Ask about something unfinished once, not in every call."""
    with database.connect() as db:
        db.execute("UPDATE reports SET asked_again = 1 WHERE id = ?", (report_id,))


# Preferences

PART = r"(?P<part>morning|afternoon)s?"
PREFERS = re.compile(rf"\b{PART}( \w+)? (are|is|work)( \w+)? (best|better|easiest|good)\b|"
                     rf"\b(prefer|only do|always want) (the |after \w+ in the )?{PART.replace('part', 'other')}\b", re.I)
AT_HOME = re.compile(r"\b(?:i have|i've got|we have|we've got|there's|there is) ((?:a|an|two|three) (?:\w+ )?"
                     r"(?:dogs?|cats?|puppy|baby|newborn))\b", re.I)


def preferences_in(words):
    """What code can tell from the caller's words, because the model misses it when they say a lot at once."""
    words, found = words.replace("’", "'"), {}
    if (m := PREFERS.search(words)) and not re.search(r"\b(not|don't|can't|aren't|no longer|forget)\b", words, re.I):
        found["best_time"] = (m["part"] or m["other"]).lower()
    if m := AT_HOME.search(words):
        found["note"] = f"has {m[1].lower()}"
    return found


def check_preference(best_time, note, heard):
    """What is wrong with keeping this, or None. Only the caller's own words may be kept."""
    said = " ".join(heard).lower()
    if not best_time and not note:
        return "Give best_time or note."
    if best_time and best_time not in BEST_TIMES:
        return f"best_time must be one of {list(BEST_TIMES)}."
    if best_time and not re.search(r"morning|afternoon|evening|noon|lunch|early|late|work|[ap]\.?m\b", said):
        return "The caller hasn't said which time of day suits them."
    if note and PRIVATE.search(note):
        return "Codes, card details and long numbers are never kept. Tell the caller that."
    words = [w for w in re.findall(r"[a-z]{3,}", (note or "").lower()) if w not in SMALL_WORDS]
    if note and (not words or sum(bool(re.search(rf"\b{w[:4]}", said)) for w in words) * 2 < len(words)):
        return "The caller didn't say that. Only keep what they said, in their words."


def save_preferences(tenant_id, best_time=None, note=None):
    rows = [(tenant_id, "best_time", best_time)] * bool(best_time) + [(tenant_id, "note", (note or "")[:120])] * bool(note)
    with database.connect() as db:
        db.executemany("INSERT OR REPLACE INTO preferences (tenant_id, about, value, saved_at) VALUES (?, ?, ?, ?)",
                       [(*row, datetime.now().isoformat()) for row in rows])


def preferences(tenant_id):
    with database.connect() as db:
        return {row["about"]: row["value"] for row in db.execute(
            "SELECT about, value FROM preferences WHERE tenant_id = ? ORDER BY about", (tenant_id,))}


def forget_preferences(tenant_id):
    with database.connect() as db:
        return db.execute("DELETE FROM preferences WHERE tenant_id = ?", (tenant_id,)).rowcount


# What staff see

def flag(tenant_id, problem, times):
    """Tell staff that the same thing keeps breaking. One open flag per thing is enough."""
    with database.connect() as db:
        for old in db.execute("SELECT id, problem FROM flags WHERE tenant_id = ?", (tenant_id,)).fetchall():
            if same_thing(old["problem"], problem):
                db.execute("UPDATE flags SET times = MAX(times, ?) WHERE id = ?", (times, old["id"]))
                return
        db.execute("INSERT INTO flags (tenant_id, problem, times, created_at) VALUES (?, ?, ?, ?)",
                   (tenant_id, problem, times, datetime.now().isoformat()))


def for_staff():
    """Repeat problems, visit notes, and problems shared by a building. Never given to the model."""
    with database.connect() as db:
        flags = db.execute(
            "SELECT flags.id, flags.problem, flags.times, flags.created_at, tenants.name AS tenant, tenants.phone, "
            "tenants.address FROM flags JOIN tenants ON tenants.id = flags.tenant_id ORDER BY flags.id DESC").fetchall()
        notes = db.execute("SELECT tenants.name, preferences.about, preferences.value FROM preferences "
                           "JOIN tenants ON tenants.id = preferences.tenant_id ORDER BY about").fetchall()
        recent = db.execute(
            "SELECT DISTINCT reports.kind, tenants.address FROM reports JOIN tenants ON tenants.id = reports.tenant_id "
            f"WHERE reports.created_at > ? AND reports.kind IN ({','.join('?' * len(SHARED))})",
            ((datetime.now() - PATTERN_WITHIN).isoformat(), *SHARED)).fetchall()
    homes = {}
    for row in recent:
        building, _, home = row["address"].partition(", ")
        homes.setdefault((building, row["kind"]), []).append(home)
    by_tenant = {}
    for row in notes:
        by_tenant.setdefault(row["name"], []).append(
            f"prefers {row['value']}s" if row["about"] == "best_time" else row["value"])
    return {"flags": [dict(f) for f in flags], "notes": by_tenant,
            "patterns": [{"building": b, "kind": k, "homes": sorted(h)} for (b, k), h in homes.items() if len(h) > 1]}
