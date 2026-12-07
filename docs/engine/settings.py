"""Default settings for the scheduler.

Everything that used to be hard-coded (year names, party targets, break
length, scoring weights) lives here, and the website lets the user change
any of it. The website stores the user's copy of these settings in its
save file; `merged()` fills in anything missing with these defaults so old
save files keep working when new settings are added.
"""

import copy

DEFAULTS = {
    # Class years. `weight` is how much each year works RELATIVE to the
    # others (1.0 vs 0.55 means a senior is given about 55% as many
    # parties as a sophomore). `round_max` is an optional hard cap on how
    # many parties someone in that year works in any ONE round
    # (None / blank = no cap).
    "years": [
        {"name": "Sophomore", "weight": 1.0, "round_max": None},
        {"name": "Junior", "weight": 0.8, "round_max": None},
        {"name": "Senior", "weight": 0.55, "round_max": None},
    ],

    # If someone takes a break in the middle of a round, it must be at
    # least this many parties long (0 or 1 = no rule).
    "min_break": 3,

    # Most parties anyone works back-to-back (0 = no limit).
    "max_in_a_row": 0,

    # Make each shift worth getting ready for: prefer one solid block of
    # parties per day over scattered or very short shifts. A preference,
    # not a rule: "off", "gentle" or "strong".
    "shift_quality": "gentle",

    # Shortest shift (parties in a row, floating counts) that feels worth
    # getting ready for. Shorter shifts still happen when needed.
    "min_shift": 3,

    # Floaters per party for a newly added round (can be changed per round).
    "default_floaters": 5,

    # Let people who worked less in earlier rounds (e.g. they were
    # unavailable) catch up in later rounds.
    "catch_up": True,

    # How hard the scheduler tries to keep everyone at their target
    # workload: "low", "normal" or "high". Staffing every bump group
    # always comes first regardless.
    "fairness": "normal",

    # As a last resort, allow breaking a break rule to complete a bump
    # group so no PNM gets a short group. Always reported if it happens.
    "relax_breaks_for_groups": True,

    # Bump group scoring (higher = matters more).
    "keep_partners": 3.0,      # reuse previous bump group partners
    "honor_requests": 3.0,     # recruiter asked to be with this person
    "same_year": 0.5,          # same class year

    # Bump group positions (A, B, C...): switch someone's position after
    # they've held it for this many parties, so nobody is always "A".
    # 0 = keep people in the same position (easier to read across).
    "rotate_positions": 2,
}

FAIRNESS_STRENGTH = {"low": 0.3, "normal": 1.0, "high": 3.0}


def merged(user_settings):
    out = copy.deepcopy(DEFAULTS)
    for key, value in (user_settings or {}).items():
        if key in out and value is not None:
            out[key] = value
    return out


def year_lookup(settings):
    """Map lower-cased year name -> year dict."""
    return {str(y["name"]).strip().lower(): y for y in settings["years"]}
