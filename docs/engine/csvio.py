"""Reading the CSV files people upload.

Every function takes the file's TEXT and returns a dict:
    {"data": ..., "errors": [...], "warnings": [...]}
Errors are problems that stop the file from being used; warnings are
things worth knowing that we could work around. Messages name the row so
the person can find it in their spreadsheet (row 1 is the header, so the
first recruiter is row 2, same as Excel/Google Sheets shows it).
"""

import csv
import io

from settings import year_lookup


def _read(text):
    text = (text or "").lstrip("﻿")  # Excel adds this to UTF-8 CSVs
    rows = list(csv.reader(io.StringIO(text)))
    # drop completely empty rows (common at the end of exported sheets)
    rows = [r for r in rows if any(c.strip() for c in r)]
    if not rows:
        return [], []
    header = [h.strip() for h in rows[0]]
    body = []
    for line_no, r in enumerate(rows[1:], start=2):
        r = [c.strip() for c in r] + [""] * (len(header) - len(r))
        body.append((line_no, r))
    return header, body


def _norm(h):
    return h.strip().lower().replace(" ", "").replace("_", "")


def _find(header, *names):
    wanted = {_norm(n) for n in names}
    for i, h in enumerate(header):
        if _norm(h) in wanted:
            return i
    return None


def _result(data, errors, warnings):
    return {"data": data, "errors": errors, "warnings": warnings}


def parse_recruiters(text, settings):
    header, body = _read(text)
    errors, warnings = [], []
    if not header:
        return _result([], ["The recruiters file is empty."], [])

    iu = _find(header, "username", "user", "id")
    iname = _find(header, "name", "fullname")
    iyear = _find(header, "year", "class", "classyear")
    missing = [n for n, i in (("username", iu), ("name", iname), ("year", iyear)) if i is None]
    if missing:
        return _result([], [f"Recruiters file is missing column(s): {', '.join(missing)}. "
                            f"Found: {', '.join(header)}"], [])

    years = year_lookup(settings)
    seen = {}
    out = []
    for line_no, r in body:
        username, name, year = r[iu], r[iname], r[iyear]
        if not username:
            errors.append(f"Row {line_no}: username is blank.")
            continue
        if username in seen:
            errors.append(f"Row {line_no}: username '{username}' is already used on row {seen[username]}.")
            continue
        seen[username] = line_no
        y = years.get(year.lower())
        if y is None:
            errors.append(
                f"Row {line_no} ({username}): year '{year}' isn't one of the years in Settings "
                f"({', '.join(str(y['name']) for y in settings['years'])})."
            )
            continue
        out.append({"username": username, "name": name or username, "year": y["name"]})
    return _result(out, errors, warnings)


def parse_preferences(text, usernames):
    """username, then ANY number of preference columns."""
    header, body = _read(text)
    errors, warnings = [], []
    if not header:
        return _result({}, [], ["Preferences file is empty, so no partner requests were loaded."])
    iu = _find(header, "username", "user", "id")
    if iu is None:
        return _result({}, ["Preferences file needs a 'username' column."], [])

    known = set(usernames)
    prefs = {}
    for line_no, r in body:
        u = r[iu]
        if not u:
            continue
        if u not in known:
            errors.append(f"Row {line_no}: '{u}' isn't in the recruiters list.")
            continue
        for i, cell in enumerate(r):
            if i == iu or not cell:
                continue
            if cell not in known:
                errors.append(f"Row {line_no} ({u}): requested '{cell}', who isn't in the recruiters list.")
            elif cell == u:
                warnings.append(f"Row {line_no}: {u} requested themself; ignored.")
            else:
                prefs.setdefault(u, [])
                if cell not in prefs[u]:
                    prefs[u].append(cell)
    return _result(prefs, errors, warnings)


def parse_separations(text, usernames):
    """Each row is a pair (or more) of people who must never share a group."""
    header, body = _read(text)
    errors, warnings = [], []
    if not header:
        return _result([], [], [])
    known = set(usernames)
    pairs = []
    for line_no, r in body:
        people = [c for c in r if c]
        bad = [p for p in people if p not in known]
        if bad:
            errors.append(f"Row {line_no}: {', '.join(bad)} not in the recruiters list.")
            continue
        if len(people) < 2:
            if people:
                warnings.append(f"Row {line_no}: only one name, skipped.")
            continue
        for a in range(len(people)):
            for b in range(a + 1, len(people)):
                pair = sorted((people[a], people[b]))
                if pair not in pairs:
                    pairs.append(pair)
    return _result(pairs, errors, warnings)


AVAILABLE_WORDS = {"1", "yes", "y", "true", "available", "a", ""}
UNAVAILABLE_WORDS = {"0", "no", "n", "false", "unavailable", "x", "u"}


def parse_availability(text, usernames, num_parties):
    """username column, then one column per party IN ORDER (any header
    names). 1/yes = available, 0/no/x = not available, blank = available.
    Recruiters missing from the file are treated as available for
    everything (with a warning)."""
    header, body = _read(text)
    errors, warnings = [], []
    if not header:
        return _result({}, ["Availability file is empty."], [])
    iu = _find(header, "username", "user", "id")
    if iu is None:
        return _result({}, ["Availability file needs a 'username' column."], [])
    # every other column is a party, except name/year columns people
    # often keep in the sheet for their own reference
    skip = {"name", "fullname", "year", "class"}
    party_cols = [i for i in range(len(header))
                  if i != iu and header[i] and _norm(header[i]) not in skip]
    if len(party_cols) != num_parties:
        return _result({}, [
            f"Availability file has {len(party_cols)} party column(s) but this round has "
            f"{num_parties} parties. Use one column per party, in order."
        ], [])

    known = set(usernames)
    avail = {}
    for line_no, r in body:
        u = r[iu]
        if not u:
            continue
        if u not in known:
            warnings.append(f"Row {line_no}: '{u}' isn't in the recruiters list; skipped.")
            continue
        flags = []
        for i in party_cols:
            v = r[i].strip().lower()
            if v in AVAILABLE_WORDS:
                flags.append(1)
            elif v in UNAVAILABLE_WORDS:
                flags.append(0)
            else:
                errors.append(f"Row {line_no} ({u}), column '{header[i]}': don't understand '{r[i]}' "
                              f"(use 1 for available, 0 for not).")
                flags.append(1)
        avail[u] = flags

    missing = [u for u in usernames if u not in avail]
    if missing:
        warnings.append(f"{len(missing)} recruiter(s) not in the file, assumed available for every party: "
                        + ", ".join(missing[:15]) + (" ..." if len(missing) > 15 else ""))
    return _result(avail, errors, warnings)
