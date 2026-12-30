"""How urgent each kind of problem is, following HUD's housing inspection checklist.

The model only says which kind of problem it heard. The rating is looked up here, so the
same problem is always treated the same way.

HUD is the US Department of Housing and Urban Development. Its NSPIRE checklist rates each
defect Life-Threatening, Severe, Moderate or Low:
https://www.hud.gov/sites/dfiles/PIH/documents/NSPIRE-HCV-Checklist.pdf
"""
import re
from datetime import date

LEVELS = {"Life-Threatening": "immediate_emergency", "Severe": "emergency",
          "Moderate": "non_emergency", "Low": "non_emergency"}

# kind: (HUD's rating, HUD's wording)
HUD = {
    "gas_leak": ("Life-Threatening", "Natural gas, propane, or oil leak."),
    "water_near_electricity": ("Life-Threatening", "Water is currently in contact with an electrical conductor."),
    "exposed_wires": ("Life-Threatening", "Exposed electrical conductor."),
    "damaged_outlet_or_switch": ("Life-Threatening", "Outlet or switch is damaged."),
    "damaged_breaker": ("Life-Threatening", "The overcurrent protection device is damaged."),
    "smoke_alarm_not_working": ("Life-Threatening", "Smoke alarm does not produce an audio or visual alarm when tested."),
    "carbon_monoxide_alarm_not_working": ("Life-Threatening", "Carbon monoxide alarm does not produce an audio or visual alarm when tested."),
    "no_heat": ("Life-Threatening", "The inspection date is on or between October 1 and March 31 and the permanently installed heating source is not working."),
    "apartment_door_missing": ("Life-Threatening", "Entry door is missing."),
    "only_toilet_missing": ("Life-Threatening", "Only 1 toilet was installed, and it is missing."),
    "mold_bigger_than_a_door_panel": ("Life-Threatening", "Presence of mold-like substance at extremely high levels is observed visually."),
    "building_structure_failing": ("Life-Threatening", "Structural system exhibits signs of serious failure."),
    "exit_blocked": ("Life-Threatening", "Obstructed means of egress."),
    "no_hot_water": ("Severe", "No hot water."),
    "apartment_door_wont_close_or_lock": ("Severe", "Entry door cannot be secured."),
    "only_toilet_not_working": ("Severe", "Only 1 toilet was installed, and it is damaged or inoperable."),
    "only_shower_not_working": ("Severe", "Only 1 bathtub or shower is present and it is inoperable or does not drain."),
    "stove_not_heating": ("Severe", "Cooking range, cooktop, or oven does not ignite or produce heat."),
    "outlet_has_no_power": ("Severe", "Outlet does not have visible damage and testing indicates it is not energized."),
    "sewage_backup_or_leak": ("Severe", "Blocked sewage system."),
    "window_wont_close": ("Severe", "Window will not close."),
    "mold_patch_over_one_square_foot": ("Severe", "Presence of mold-like substance at high levels is observed visually."),
    "sharp_edge": ("Severe", "A sharp edge that can result in a cut or puncture hazard is present."),
    "severe_pest_infestation": ("Severe", "Extensive cockroach infestation."),
    "hole_or_crack_in_ceiling_or_wall": ("Moderate", "Ceiling has a hole."),
    "ordinary_leak_or_damp": ("Moderate", "Plumbing leak."),
    "a_few_pests": ("Moderate", "Evidence of mice."),
    "small_spot_of_mold": ("Moderate", "Presence of mold-like substance at moderate levels is observed visually."),
    "one_burner_not_working": ("Moderate", "A burner does not produce heat, but at least 1 other burner does."),
    "light_not_working": ("Moderate", "A permanently installed light fixture is inoperable."),
    "toilet_keeps_running": ("Moderate", "Toilet component is damaged, inoperable, or missing."),
    # Our own catch-all. HUD rates the usual ones Moderate or Low, but doesn't list everything.
    "general_repair": ("Moderate", "Everything else, such as a blocked drain, a damaged floor or a broken refrigerator."),
}

# Not on HUD's checklist, or rated lower there: Harbor Homes' own rules.
OWN_RULES = {
    "fire_smoke_or_sparks": "immediate_emergency",
    "person_in_danger": "immediate_emergency",
    "falling_ceiling": "immediate_emergency",
    "burning_hot_water": "immediate_emergency",
    "steam_leak": "immediate_emergency",
    "flooding": "immediate_emergency",
    "no_power_in_apartment": "emergency",
    "no_water_at_all": "emergency",
    "one_radiator_weak_or_cold": "non_emergency",
}
KINDS = [*OWN_RULES, *HUD]
UNCLEAR = "unclear"  # the model could not pick one, so a person should look at it

LEAVE = "Please leave the apartment now and call 911 from outside. "
KEEP_AWAY = "Please keep well away from it and don't touch any switches near it. "
BURNS = "Please keep everyone away from it so nobody gets burned. "
SAY_FIRST = {
    "gas_leak": LEAVE, "fire_smoke_or_sparks": LEAVE, "person_in_danger": LEAVE,
    "building_structure_failing": LEAVE, "water_near_electricity": KEEP_AWAY,
    "exposed_wires": KEEP_AWAY, "damaged_outlet_or_switch": KEEP_AWAY,
    "damaged_breaker": KEEP_AWAY, "burning_hot_water": BURNS, "steam_leak": BURNS,
    "falling_ceiling": "Please stay out of that room and keep everyone else out. ",
}


def level(kind, today=None):
    """non_emergency, emergency or immediate_emergency."""
    if kind == UNCLEAR:
        return "immediate_emergency"
    if kind in OWN_RULES:
        return OWN_RULES[kind]
    if kind == "no_heat" and 4 <= (today or date.today()).month <= 9:
        return "non_emergency"  # HUD rates it Moderate from April to September
    return LEVELS[HUD[kind][0]]


# The model sometimes misses these, so the caller's own words are checked as well.
WATER = r"(water|shower|tap|faucet|sink|bath(tub)?)"
TOO_HOT = r"(scald\w*|burn(s|ed|t|ing)?\b(?! out)|boiling|(way|far|much|dangerously) too hot)"
BROKEN = r"(leak\w*|crack\w*|burst\w*|hiss\w*|spray\w*|escap\w*|shoot\w*|pour\w*|broke\w*)"
STEAM_PIPE = r"steam (pipe|riser|line|radiator)"
FALLING = r"(fall\w*|fell|drop\w*|sag\w*|collaps\w*|cav(ed|ing)|com(e|es|ing) down|came down)"
OFF = r"((stone|ice|freezing|completely|totally|all|gone|went) cold|(are|is|been|feel) cold|off|out|dead|broken|" \
      r"not working|(isn't|aren't|won't|doesn't|don't) (work\w*|come on|turn on)|stopped|quit)"
# One radiator, one room or an oven isn't the whole apartment's heat. The model judges those.
NOT_ALL_HEAT = r"(one|single|other|others|another|rest|some|sometimes|\w*room|oven|stove|burner|dryer|water|turn\w* (it |them )?off|shut off)"
CALLER_WORDS = {
    "falling_ceiling": re.compile(rf"\bceiling\b.*\b{FALLING}|\b{FALLING}.*\bceiling\b", re.I),
    "apartment_door_missing": re.compile(
        r"^(?!.*\b(handle|knob|lock|hinge|paint|number)\b).*\b(front|entry|entrance|apartment) door( has|'s| just| completely)* (came off|come off|fell off|fallen off|"
        r"fell down|is off|is gone|gone|is missing|missing|(was |got |been )?kicked in)\b", re.I),
    "burning_hot_water": re.compile(rf"\b{WATER}\b.*\b{TOO_HOT}|\b{TOO_HOT}.*\b{WATER}\b", re.I),
    "no_heat": re.compile(rf"^(?!.*\b{NOT_ALL_HEAT}\b).*(\bno heat\b|\b(radiators|heat|heating|heater)('s)?\b[^.]*\b{OFF}\b)", re.I),
    "steam_leak": re.compile(rf"\bsteam\b.*\b{BROKEN}|\b{BROKEN}.*\b{STEAM_PIPE}", re.I),
}


def kind_in(words):
    """A danger described in the caller's own words, or None."""
    return next((k for k, pattern in CALLER_WORDS.items() if pattern.search(words)), None)
