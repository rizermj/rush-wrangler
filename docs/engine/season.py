"""Round-at-a-time season logic.

The website keeps one `state` dict (also the save file):

    {
      "settings":    {...},                       # see settings.py
      "recruiters":  [{"username", "name", "year"}],
      "preferences": {"r1": ["r2", ...]},
      "separations": [["r7", "r8"], ...],
      "rounds": [{
          "name": "Philanthropy", "group_size": 2, "floaters": 1,
          "pnm_counts": [14, 13, ...],
          "availability": {"r1": [1, 1, 0, ...]},  # missing = available
          "status": "draft" | "generated" | "final",
          "result": {"parties": [{"num", "pnm", "needed", "groups": [[u, ...]],
                                  "floaters": [u], "noshows": [u]}],
                     "targets": {u: float}, "warnings": [...]},
      }]
    }

Nothing about past rounds is stored separately: before generating round
N, the finalized rounds 1..N-1 are replayed (minus no-shows) to work out
how many parties each person has worked and who has been grouped with
whom. So marking a no-show and finalizing automatically feeds the next
round.
"""

import itertools
import math
import random
import time

from settings import merged, year_lookup, FAIRNESS_STRENGTH
from attendance import AttendancePlanner, compute_targets, max_feasible, SHIFT_STRENGTH
from grouping import GroupBuilder


class PairHistory:
    def __init__(self):
        self.counts = {}

    @staticmethod
    def key(a, b):
        return (a, b) if a < b else (b, a)

    def add_groups(self, groups):
        for g in groups:
            for i in range(len(g)):
                for j in range(i + 1, len(g)):
                    k = self.key(g[i], g[j])
                    self.counts[k] = self.counts.get(k, 0) + 1

    def get(self, a, b):
        return self.counts.get(self.key(a, b), 0)


def _cap(value):
    if value is None or value == "":
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def _shifts(code, days):
    """Runs of back-to-back parties someone worked on the same day, as
    (day, length) pairs. 'GGF.G' all on day 1 -> [(1, 3), (1, 1)]."""
    shifts, length = [], 0
    for p, x in enumerate(code):
        working = x in "GF"
        new_day = p > 0 and days[p] != days[p - 1]
        if length and (not working or new_day):
            shifts.append((days[p - 1], length))
            length = 0
        if working:
            length += 1
    if length:
        shifts.append((days[-1], length))
    return shifts


class PositionTracker:
    """Remembers each person's bump group positions (0 = A, 1 = B, ...):
    how often they've had each one, their current one, and how many
    parties in a row they've held it."""

    def __init__(self):
        self.counts, self.last, self.streak = {}, {}, {}

    def record(self, groups, skip=()):
        for grp in groups:
            for k, u in enumerate(grp):
                if u in skip:  # no-show: didn't actually hold the position
                    continue
                c = self.counts.setdefault(u, {})
                c[k] = c.get(k, 0) + 1
                self.streak[u] = self.streak.get(u, 0) + 1 if self.last.get(u) == k else 1
                self.last[u] = k

    def cost(self, u, k, every):
        """Lower = better fit for putting u in position k."""
        cost = 0.5 * self.counts.get(u, {}).get(k, 0)   # spread positions out over time
        if self.last.get(u) == k:
            # hold a position for `every` parties, then it's time to move
            cost += -2.0 if self.streak.get(u, 0) < every else 20.0
        return cost

    def arrange(self, grp, every):
        """Order one group's members so that order = positions A, B, C..."""
        if len(grp) <= 1:
            return list(grp)
        if len(grp) <= 6:  # small groups: try every order (6! = 720)
            return list(min(itertools.permutations(grp),
                            key=lambda order: sum(self.cost(u, k, every) for k, u in enumerate(order))))
        # big groups: fill positions one at a time with the best remaining person
        left, out = list(grp), []
        for k in range(len(grp)):
            u = min(left, key=lambda v: self.cost(v, k, every))
            out.append(u)
            left.remove(u)
        return out


class Season:
    def __init__(self, state):
        self.state = state
        self.settings = merged(state.get("settings"))
        years = year_lookup(self.settings)
        self.recruiters = [r for r in state.get("recruiters", [])]
        self.names = {r["username"]: r["name"] for r in self.recruiters}
        self.year = {r["username"]: r["year"] for r in self.recruiters}
        self.weight, self.round_max = {}, {}
        for r in self.recruiters:
            y = years.get(str(r["year"]).lower(), {"weight": 1.0, "round_max": None})
            self.weight[r["username"]] = max(0.0, float(y.get("weight") or 0))
            # (older save files had a per-season "max"; it's deliberately ignored)
            self.round_max[r["username"]] = _cap(y.get("round_max"))
        self.prefs = {u: set(v) for u, v in (state.get("preferences") or {}).items()}
        self.seps = set()
        for pair in state.get("separations") or []:
            if len(pair) >= 2:
                self.seps.add(PairHistory.key(pair[0], pair[1]))

    @property
    def users(self):
        return [r["username"] for r in self.recruiters]

    def forbidden(self, a, b):
        return PairHistory.key(a, b) in self.seps

    # ---------- history from earlier rounds ----------
    def replay(self, upto):
        """Season totals from finalized rounds before index `upto`."""
        worked = {u: 0 for u in self.users}
        floated = {u: 0 for u in self.users}
        history = PairHistory()
        for rnd in self.state["rounds"][:upto]:
            if rnd.get("status") != "final" or not rnd.get("result"):
                continue
            for party in rnd["result"]["parties"]:
                gone = set(party.get("noshows") or [])
                for g in party["groups"]:
                    for u in g:
                        if u in worked and u not in gone:
                            worked[u] += 1
                for u in party.get("floaters") or []:
                    if u in worked and u not in gone:
                        worked[u] += 1
                        floated[u] += 1
                history.add_groups([[u for u in g if u not in gone] for g in party["groups"]])
        return worked, floated, history

    # ---------- one round ----------
    def round_setup(self, idx):
        rnd = self.state["rounds"][idx]
        g = max(1, int(rnd.get("group_size") or 2))
        pnms = [max(0, int(c or 0)) for c in rnd.get("pnm_counts") or []]
        P = len(pnms)
        f = max(0, int(rnd.get("floaters") or 0))
        needed = [int(math.ceil(c / g) * g) for c in pnms]
        floaters = [f if needed[p] > 0 else 0 for p in range(P)]
        raw = rnd.get("availability") or {}
        avail = {}
        for u in self.users:
            flags = list(raw.get(u) or [])
            flags = (flags + [1] * P)[:P]
            avail[u] = [bool(int(x)) for x in flags]
        return rnd, g, pnms, needed, floaters, avail

    @staticmethod
    def party_days(rnd, P):
        """Day number for each party (1, 1, 1, 2, 2, ...). Missing = all
        Day 1. Days can't go backwards, so any slip is evened out."""
        raw = list(rnd.get("party_days") or [])
        days, last = [], 1
        for p in range(P):
            try:
                d = int(raw[p]) if p < len(raw) else last
            except (TypeError, ValueError):
                d = last
            last = max(last, d, 1)
            days.append(last)
        return days

    def generate(self, idx, seed=0):
        rounds = self.state["rounds"]
        for i in range(idx):
            if rounds[i].get("status") != "final":
                raise ValueError(f"Finalize '{rounds[i].get('name')}' before generating this round.")

        rng = random.Random(seed)
        s = self.settings
        rnd, g, pnms, needed, floaters, avail = self.round_setup(idx)
        P = len(pnms)
        days = self.party_days(rnd, P)
        users = self.users
        worked, floated, history = self.replay(idx)

        # ---- targets ----
        demand_total = sum(needed) + sum(floaters)
        round_cap = {}
        min_break = int(s.get("min_break") or 0)
        max_run = int(s.get("max_in_a_row") or 0)
        free_cap = {}  # most each person could work, from availability + break rules only
        for u in users:
            cap = free_cap[u] = max_feasible(avail[u], min_break, max_run, days)
            m = self.round_max[u]
            if m is not None:
                cap = min(cap, max(0, m))
            round_cap[u] = cap
        if s.get("catch_up", True):
            lo = {u: worked[u] for u in users}
            hi = {u: worked[u] + round_cap[u] for u in users}
            cum = compute_targets(users, self.weight, lo, hi, sum(worked.values()) + demand_total)
            targets = {u: max(0.0, cum[u] - worked[u]) for u in users}
        else:
            targets = compute_targets(users, self.weight, {u: 0 for u in users}, round_cap, demand_total)

        # ---- attendance ----
        # The search can get stuck (break rules make some fixes need
        # several changes at once), so make a few independent drafts and
        # keep the best one. Small chapters get many tries; big ones stop
        # after a time budget so the page stays responsive.
        planner, best_pen = None, None
        started = time.time()
        for attempt in range(12):
            cand = AttendancePlanner(
                users, P, needed, floaters, avail, round_cap, targets,
                min_break=min_break,
                max_run=max_run,
                fairness=FAIRNESS_STRENGTH.get(s.get("fairness"), 1.0),
                rng=random.Random(rng.random()),
                day_of=days,
                shift_weight=SHIFT_STRENGTH.get(s.get("shift_quality"), 0.0),
                min_shift=int(s.get("min_shift") or 1),
            )
            cand.run()
            pen = cand.total_penalty()
            if best_pen is None or pen < best_pen - 1e-9:
                planner, best_pen = cand, pen
            if attempt >= 2 and time.time() - started > 2.0:
                break
        multi_day = len(set(days)) > 1
        label = lambda p: (f"{rnd.get('name', 'Round')} party {p + 1}"
                           + (f" (Day {days[p]})" if multi_day else ""))
        planner.top_up(g, bool(s.get("relax_breaks_for_groups", True)), self.names, label)
        warnings = self._capacity_warnings(rnd, needed, floaters, free_cap, round_cap)
        warnings += planner.warnings

        # ---- floaters + bump groups, party by party ----
        builder = GroupBuilder(lambda a, b: self.pair_score(a, b, history, avail), self.forbidden)
        round_floats = {u: 0 for u in users}
        rotate_every = max(0, int(s.get("rotate_positions") or 0))
        positions = self.replay_positions(idx)
        parties = []
        prev_order = {}
        for p in range(P):
            attending = [u for u in users if p in planner.on[u]]
            n_float = max(0, len(attending) - needed[p])
            chosen_floaters = []
            if n_float:
                tie = {u: rng.random() for u in attending}

                def best_partner(u):
                    return max((self.pair_score(u, v, history, avail) for v in attending if v != u),
                               default=0)
                order = sorted(attending, key=lambda u: (
                    floated[u] + round_floats[u],   # spread floater duty around
                    best_partner(u),                # whose usual partner isn't here
                    tie[u]))
                chosen_floaters = order[:n_float]
                for u in chosen_floaters:
                    round_floats[u] += 1
            grouped = [u for u in attending if u not in chosen_floaters]
            groups = builder.build(grouped, g, rng)
            groups = self._order_like_previous(groups, prev_order)
            if rotate_every:
                groups = [positions.arrange(grp, rotate_every) for grp in groups]
            positions.record(groups)
            prev_order = {u: (gi, mi) for gi, grp in enumerate(groups) for mi, u in enumerate(grp)}
            history.add_groups(groups)

            short = needed[p] - len(grouped)
            if short > 0:
                warnings.append(
                    f"{label(p)}: short {short} recruiter(s) for {pnms[p]} PNMs "
                    f"(see the first note above for why)."
                )
            if needed[p] and len(grouped) % g:
                warnings.append(f"{label(p)}: some bump groups have {g + 1} people because the count "
                                f"didn't divide evenly.")
            if len(chosen_floaters) < floaters[p] and short <= 0:
                warnings.append(f"{label(p)}: only {len(chosen_floaters)} of {floaters[p]} floater(s) "
                                f"could be scheduled.")
            parties.append({
                "num": p + 1, "day": days[p], "pnm": pnms[p], "needed": needed[p],
                "groups": groups, "floaters": chosen_floaters, "noshows": [],
            })

        for w in builder.warnings:
            warnings.append(w)
        return {"parties": parties, "targets": {u: round(targets[u], 2) for u in users},
                "warnings": warnings, "seed": seed}

    def _capacity_warnings(self, rnd, needed, floaters, free_cap, round_cap):
        """If the round can't be fully staffed, say which limit is to blame,
        in numbers, before any per-party warnings."""
        need_groups = sum(needed)
        need_all = need_groups + sum(floaters)
        can_free = sum(free_cap.values())
        can_now = sum(round_cap.values())
        if can_now >= need_all:
            return []
        name = rnd.get("name", "This round")
        msgs = []
        if can_now < need_groups and can_free >= need_groups:
            capped = [u for u in self.users if round_cap[u] < free_cap[u]]
            msgs.append(
                f"{name} needs {need_groups} bump group spots ({need_all} with floaters), but the Round max "
                f"limits in Settings leave room for only {can_now}. {len(capped)} people are held back by "
                f"their round max. Without the caps, availability and break rules would allow {can_free}. "
                f"Raise or clear the Round max values in Settings and regenerate."
            )
        elif can_now < need_groups:
            msgs.append(
                f"{name} needs {need_groups} bump group spots ({need_all} with floaters), but even if everyone "
                f"worked every party they're available for (within the break rules), there's room for only "
                f"{can_free}. Check the PNM counts and bump group size, collect more availability, or relax "
                f"the break rules in Settings."
                + (f" The Round max limits cut that to {can_now}." if can_now < can_free else "")
            )
        else:
            msgs.append(
                f"{name}: every bump group can be staffed, but there's only room for {can_now - need_groups} of "
                f"the {sum(floaters)} floater spots"
                + (" because of the Round max limits in Settings." if can_now < can_free else
                   " given availability and break rules.")
            )
        return msgs

    def pair_score(self, a, b, history, avail):
        if self.forbidden(a, b):
            return -1_000_000
        s = self.settings
        score = 0.0
        # free on the same parties -> easier to keep together later
        A, B = avail.get(a), avail.get(b)
        if A and B:
            both = sum(1 for x, y in zip(A, B) if x and y)
            either = sum(1 for x, y in zip(A, B) if x or y)
            score += both / either if either else 0
        score += float(s.get("keep_partners", 3.0)) * math.log1p(history.get(a, b))
        if self.year.get(a) == self.year.get(b):
            score += float(s.get("same_year", 0.5))
        req = float(s.get("honor_requests", 3.0))
        if b in self.prefs.get(a, ()):
            score += req
        if a in self.prefs.get(b, ()):
            score += req
        return score

    def replay_positions(self, upto):
        """Bump group positions people held in finalized rounds before `upto`."""
        tracker = PositionTracker()
        for rnd in self.state["rounds"][:upto]:
            if rnd.get("status") != "final" or not rnd.get("result"):
                continue
            for party in rnd["result"]["parties"]:
                tracker.record(party["groups"], skip=set(party.get("noshows") or []))
        return tracker

    @staticmethod
    def _order_like_previous(groups, prev):
        """Keep groups in roughly the same rows as the previous party so the
        schedule is easy to read across."""
        def gkey(item):
            i, grp = item
            spots = [prev[u][0] for u in grp if u in prev]
            return (min(spots) if spots else 10_000 + i, i)
        ordered = [grp for _, grp in sorted(enumerate(groups), key=gkey)]
        return [sorted(grp, key=lambda u: prev.get(u, (0, 99))[1]) for grp in ordered]

    # ---------- reporting ----------
    def summarize(self, idx):
        rnd = self.state["rounds"][idx]
        result = rnd.get("result")
        if not result:
            return None
        rnd_, g, pnms, needed, floaters, avail = self.round_setup(idx)
        days = self.party_days(rnd_, len(result["parties"]))
        worked_before, _, history_before = self.replay(idx)
        P = len(result["parties"])
        targets = result.get("targets", {})
        min_shift = max(1, int(self.settings.get("min_shift") or 1))

        code = {u: ["." if avail[u][p] else "x" for p in range(P)] for u in self.users}
        pos_counts = {}  # u -> {"A": 2, "B": 1}
        partners = {u: set() for u in self.users}
        party_rows = []
        prev_pairs = set()
        for p, party in enumerate(result["parties"]):
            gone = set(party.get("noshows") or [])
            pairs_here = set()
            for grp in party["groups"]:
                for k, u in enumerate(grp):
                    if u in code:
                        code[u][p] = "N" if u in gone else "G"
                        if u not in gone:
                            pos = pos_counts.setdefault(u, {})
                            letter = chr(65 + k) if k < 26 else str(k)
                            pos[letter] = pos.get(letter, 0) + 1
                for i in range(len(grp)):
                    for j in range(i + 1, len(grp)):
                        pairs_here.add(PairHistory.key(grp[i], grp[j]))
                        partners.setdefault(grp[i], set()).add(grp[j])
                        partners.setdefault(grp[j], set()).add(grp[i])
            for u in party.get("floaters") or []:
                if u in code:
                    code[u][p] = "N" if u in gone else "F"
            kept = sum(1 for grp in party["groups"]
                       if any(PairHistory.key(grp[i], grp[j]) in prev_pairs
                              for i in range(len(grp)) for j in range(i + 1, len(grp))))
            grouped = sum(len(grp) for grp in party["groups"])
            party_rows.append({
                "num": party["num"], "day": days[p], "pnm": party["pnm"], "needed": party["needed"],
                "grouped": grouped, "groups": len(party["groups"]),
                "floaters": len(party.get("floaters") or []),
                "floaters_wanted": floaters[p] if p < len(floaters) else 0,
                "noshows": len(gone),
                "short": max(0, party["needed"] - grouped),
                "kept_groups": kept if p > 0 else None,
            })
            prev_pairs = pairs_here

        people = []
        for r in self.recruiters:
            u = r["username"]
            c = code[u]
            worked = sum(1 for x in c if x in "GF")
            run = best = 0
            for p, x in enumerate(c):
                if p and days[p] != days[p - 1]:
                    run = 0  # in-a-row count starts over each day
                run = run + 1 if x in "GF" else 0
                best = max(best, run)
            t = targets.get(u, 0.0)
            diff = worked - t
            shifts = _shifts(c, days)
            short = sum(1 for day, length in shifts if length < min(min_shift, days.count(day)))
            people.append({
                "username": u, "name": r["name"], "year": r["year"],
                "available": sum(avail[u]),
                "target": round(t, 1),
                "worked": worked,
                "floated": c.count("F"),
                "noshows": c.count("N"),
                "pattern": "".join(c),
                "longest_run": best,
                "shifts": len(shifts),
                "short_shifts": short,
                "shift_days": len({days[p] for p, x in enumerate(c) if x in "GF"}),
                "season_before": worked_before.get(u, 0),
                "season_total": worked_before.get(u, 0) + worked,
                "round_max": self.round_max.get(u),
                "flag": "over" if diff >= 1 else ("under" if diff <= -1 else ""),
                "partners": sorted(self.names.get(v, v) for v in partners.get(u, ())),
                "positions": dict(sorted(pos_counts.get(u, {}).items())),
                "new_partners": sum(1 for v in partners.get(u, ()) if history_before.get(u, v) == 0),
            })
        return {"parties": party_rows, "people": people, "days": days,
                "warnings": result.get("warnings", [])}
