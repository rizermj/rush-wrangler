"""Deciding WHO works each party in a round (bump groups come later).

How it works, in plain terms:

1. Targets. Add up every recruiter spot the round needs (bump group spots
   plus floaters). Split that total between recruiters in proportion to
   their year's workload weight, never giving anyone more than they're
   available for (or more than their season cap). With "catch up" on, the
   split is done over the whole season so far, so someone who worked
   little earlier is given more now. Each person ends up with a target
   like "3.4 parties this round".

2. Rules that are never broken here: availability, season caps, the
   minimum break length and the max-in-a-row limit. If a round spans
   several days, each day is checked separately (overnight = a full
   break, and the in-a-row count resets).

3. Search. Start from a quick first draft, then keep making small
   changes (add someone, remove someone, move someone to another party,
   swap one person for another at a party, or have two people trade
   parties) whenever the change lowers the penalty:

     penalty = 1000 x (missing bump-group spots)^2      <- staffing first
             + 100  x (missing floater spots)^2
             + F    x (each person's parties - their target)^2
             + S    x (shift cost, see below)

   where F comes from the "fairness" setting and S from "make shifts
   worth getting ready for". Squaring means the worst problems get fixed
   first instead of spreading small fixes thin.

   Shift cost: a "shift" is a run of back-to-back parties someone works
   on one day (floating counts -- floaters get ready too). Every shift
   costs 1 (it's another time getting ready), plus (parties short of the
   shortest worthwhile shift)^2. With a 3-party minimum, a lone party
   costs 1 + 4 = 5, a 2-party shift 1 + 1 = 2, and 3+ parties just 1. So
   the scheduler prefers one solid block per day, and would rather give
   someone the day off than a single party -- unless that's the only way
   to staff a party or keep workloads fair.

4. If a party is still short and its count doesn't split into full bump
   groups, top it up -- first by letting someone go over their season
   cap, then (if allowed in Settings) by bending a break rule. Every time
   that happens it's reported as a warning.
"""

EPS = 1e-9
W_REG = 1000.0
W_FLO = 100.0
W_BAL = 10.0
SHIFT_STRENGTH = {"off": 0.0, "gentle": 2.0, "strong": 6.0}


def pattern_ok(on, min_break, max_run, day_of=None):
    """`on` = set of party indexes someone works. A mid-round break must be
    >= min_break parties; no more than max_run parties back-to-back
    (0 = no limit). Time before the first party / after the last doesn't
    count as a break.

    `day_of[p]` is the day party p is on. Each day is checked on its own:
    the overnight gap always counts as a full break, and the in-a-row
    count starts over each morning."""
    if len(on) <= 1:
        return True
    s = sorted(on)
    run = 1
    for a, b in zip(s, s[1:]):
        if day_of is not None and day_of[a] != day_of[b]:
            run = 1  # new day: fresh start
            continue
        gap = b - a - 1
        if gap == 0:
            run += 1
            if max_run and run > max_run:
                return False
        else:
            if gap < min_break:
                return False
            run = 1
    return True


def max_feasible(avail, min_break, max_run, day_of=None):
    """Most parties someone could possibly work this round given their
    availability and the break rules (so targets are never impossible).
    Days are independent, so add up the best for each day."""
    if day_of is not None:
        total = 0
        for d in sorted(set(day_of)):
            idx = [p for p in range(len(avail)) if day_of[p] == d]
            total += max_feasible([avail[p] for p in idx], min_break, max_run)
        return total
    P = len(avail)
    best = {}  # (last party worked, current run length) -> parties worked
    top = 0
    for i in range(P):
        if not avail[i]:
            continue
        here = {(i, 1): 1}
        for (j, r), c in best.items():
            if j == i - 1:
                if not max_run or r + 1 <= max_run:
                    key = (i, r + 1)
                    here[key] = max(here.get(key, 0), c + 1)
            elif i - j - 1 >= min_break:
                here[(i, 1)] = max(here[(i, 1)], c + 1)
        for k, v in here.items():
            best[k] = max(best.get(k, 0), v)
            top = max(top, v)
    return top


def compute_targets(users, weight, lo, hi, total):
    """Find a multiplier L so that sum(clamp(L * weight, lo, hi)) == total,
    i.e. split `total` in proportion to weight, respecting each person's
    floor (lo) and ceiling (hi). Returns {user: value}."""
    cap_sum = sum(hi[u] for u in users)
    if cap_sum <= total:
        return {u: float(hi[u]) for u in users}

    def filled(L):
        return sum(min(hi[u], max(lo[u], L * weight[u])) for u in users)

    a, b = 0.0, 1.0
    while filled(b) < total and b < 1e9:
        b *= 2
    for _ in range(80):
        m = (a + b) / 2
        if filled(m) < total:
            a = m
        else:
            b = m
    return {u: min(hi[u], max(lo[u], b * weight[u])) for u in users}


class AttendancePlanner:
    def __init__(self, users, num_parties, needed, floaters, avail, caps,
                 targets, min_break, max_run, fairness, rng, day_of=None,
                 shift_weight=0.0, min_shift=3):
        self.users = list(users)
        self.P = num_parties
        self.needed = needed                    # bump group spots per party
        self.demand = [needed[p] + floaters[p] for p in range(num_parties)]
        self.floaters = floaters
        self.avail = avail                      # u -> list of bool
        self.caps = caps                        # u -> max parties this round
        self.t = targets                        # u -> float target
        self.min_break = min_break
        self.max_run = max_run
        self.day_of = day_of or [1] * num_parties
        self.w_bal = W_BAL * fairness
        self.w_shift = shift_weight
        self.rng = rng

        # a shift can't be longer than its day, so the "worthwhile" length
        # is capped per day (a 2-party day can't have a 3-party shift)
        day_len = {}
        for d in self.day_of:
            day_len[d] = day_len.get(d, 0) + 1
        self.min_len = {d: min(max(1, int(min_shift)), n) for d, n in day_len.items()}

        self.on = {u: set() for u in self.users}
        self.k = {u: 0 for u in self.users}     # parties per person
        self.n = [0] * num_parties              # people per party
        self.cost = {u: self.person_cost(u, set()) for u in self.users}
        self.warnings = []

    # ----- penalties -----
    def party_pen(self, p, n):
        need, f = self.needed[p], self.floaters[p]
        reg = max(0, need - n)
        flo = max(0, min(f, need + f - n))
        return W_REG * reg * reg + W_FLO * flo * flo

    def shift_cost(self, on):
        """1 per shift + (parties short of a worthwhile shift)^2."""
        if not on or not self.w_shift:
            return 0.0
        s = sorted(on)
        total, length = 0.0, 1
        for i in range(1, len(s) + 1):
            same = (i < len(s) and s[i] == s[i - 1] + 1
                    and self.day_of[s[i]] == self.day_of[s[i - 1]])
            if same:
                length += 1
                continue
            short = max(0, self.min_len[self.day_of[s[i - 1]]] - length)
            total += 1 + short * short
            length = 1
        return self.w_shift * total

    def person_cost(self, u, on):
        d = len(on) - self.t[u]
        return self.w_bal * d * d + self.shift_cost(on)

    def d_party(self, p, step):
        n = self.n[p]
        return self.party_pen(p, n + step) - self.party_pen(p, n)

    def d_person(self, u, new_on):
        return self.person_cost(u, new_on) - self.cost[u]

    def ok(self, on):
        return pattern_ok(on, self.min_break, self.max_run, self.day_of)

    def total_penalty(self):
        return (sum(self.party_pen(p, self.n[p]) for p in range(self.P))
                + sum(self.cost.values()))

    # ----- edits -----
    def _set(self, u, new_on):
        for p in self.on[u] - new_on:
            self.n[p] -= 1
        for p in new_on - self.on[u]:
            self.n[p] += 1
        self.on[u] = set(new_on)
        self.k[u] = len(new_on)
        self.cost[u] = self.person_cost(u, self.on[u])

    def _add(self, u, p):
        self._set(u, self.on[u] | {p})

    def _remove(self, u, p):
        self._set(u, self.on[u] - {p})

    def can_add(self, u, p, ignore_cap=False, ignore_breaks=False):
        if p in self.on[u] or not self.avail[u][p]:
            return False
        if not ignore_cap and self.k[u] >= self.caps[u]:
            return False
        if not ignore_breaks and not self.ok(self.on[u] | {p}):
            return False
        return True

    def can_add_fast(self, u, p):
        return (p not in self.on[u] and self.avail[u][p] and self.k[u] < self.caps[u])

    # ----- algorithm -----
    def run(self, max_passes=60):
        self._greedy()
        self._local_search(max_passes)
        return self.on

    def _greedy(self):
        tie = {u: self.rng.random() for u in self.users}
        for p in range(self.P):
            cands = [u for u in self.users if self.can_add(u, p)]

            def key(u):
                # whoever is furthest below their target goes first; with
                # shift preferences on, people already working the party
                # before (same day) get a nudge so shifts stay in one block
                cont = (self.w_shift and p > 0 and (p - 1) in self.on[u]
                        and self.day_of[p - 1] == self.day_of[p])
                return (self.k[u] - self.t[u] - (0.75 if cont else 0), tie[u])
            cands.sort(key=key)
            for u in cands[: self.demand[p]]:
                self._add(u, p)

    def _local_search(self, max_passes):
        parties = list(range(self.P))
        for _ in range(max_passes):
            improved = False
            users = list(self.users)
            self.rng.shuffle(users)

            # add / remove / move, one person at a time
            for u in users:
                self.rng.shuffle(parties)
                for p in parties:
                    if p in self.on[u]:
                        new = self.on[u] - {p}
                        d = self.d_party(p, -1) + self.d_person(u, new)
                        if d < -EPS and self.ok(new):
                            self._set(u, new); improved = True
                            continue
                        dp_out = self.d_party(p, -1)
                        for q in parties:
                            if (q in self.on[u] or not self.avail[u][q]
                                    or self.n[q] >= self.demand[q]):
                                continue
                            new = (self.on[u] - {p}) | {q}
                            d = dp_out + self.d_party(q, +1) + self.d_person(u, new)
                            if d < -EPS and self.ok(new):
                                self._set(u, new); improved = True
                                break
                    elif self.n[p] < self.demand[p] and self.can_add_fast(u, p):
                        new = self.on[u] | {p}
                        d = self.d_party(p, +1) + self.d_person(u, new)
                        if d < -EPS and self.ok(new):
                            self._set(u, new); improved = True

            # swap: one person out of a party, another in (fairness fixes)
            for p in parties:
                inside = [u for u in self.users if p in self.on[u]]
                outside = [v for v in self.users if self.can_add_fast(v, p)]
                gain_out = {u: self.d_person(u, self.on[u] - {p}) for u in inside}
                gain_in = {v: self.d_person(v, self.on[v] | {p}) for v in outside}
                inside.sort(key=lambda u: gain_out[u])
                outside.sort(key=lambda v: gain_in[v])
                for u in inside:
                    if p not in self.on[u] or gain_out[u] >= 0:
                        continue
                    for v in outside:
                        if p in self.on[v] or self.k[v] >= self.caps[v]:
                            continue
                        if gain_out[u] + gain_in[v] >= -EPS:
                            break  # sorted, nobody later helps more
                        # recheck with current sets (earlier swaps may have changed them)
                        new_u, new_v = self.on[u] - {p}, self.on[v] | {p}
                        d = self.d_person(u, new_u) + self.d_person(v, new_v)
                        if d < -EPS and self.ok(new_u) and self.ok(new_v):
                            self._set(u, new_u); self._set(v, new_v); improved = True
                            break

            # trade: two people exchange parties (party counts unchanged).
            # This is what tidies up shifts -- e.g. A gives her lone
            # morning party to B, and takes B's party next to her block.
            if self.w_shift and self._trades():
                improved = True

            if not improved:
                break

    def _trades(self):
        improved = False
        # only bother with people whose shifts could be better
        unhappy = [u for u in self.users
                   if self.on[u] and self.shift_cost(self.on[u]) > self.w_shift * self._ideal_shifts(u)]
        self.rng.shuffle(unhappy)
        for u in unhappy:
            for p in sorted(self.on[u]):
                if p not in self.on[u]:
                    continue
                for q in range(self.P):
                    if q in self.on[u] or not self.avail[u][q]:
                        continue
                    new_u = (self.on[u] - {p}) | {q}
                    du = self.d_person(u, new_u)
                    if du >= 0:
                        continue
                    for v in self.users:
                        if v == u or q not in self.on[v] or p in self.on[v] or not self.avail[v][p]:
                            continue
                        new_v = (self.on[v] - {q}) | {p}
                        d = du + self.d_person(v, new_v)
                        if d < -EPS and self.ok(new_u) and self.ok(new_v):
                            self._set(u, new_u); self._set(v, new_v)
                            improved = True
                            break
                    if p not in self.on[u]:
                        break
        return improved

    def _ideal_shifts(self, u):
        """Shift cost of the best case: one full-length shift per day worked."""
        return len({self.day_of[p] for p in self.on[u]})

    def top_up(self, group_size, relax_breaks, names, party_label):
        """For a party that's short AND doesn't split into full bump groups,
        add people to reach the next full group if at all possible."""
        for p in range(self.P):
            n = self.n[p]
            if n == 0 or n >= self.needed[p] or n % group_size == 0:
                continue
            extra = group_size - n % group_size
            for _ in range(extra):
                chosen = None
                tiers = [(True, False)] + ([(True, True)] if relax_breaks else [])
                for ignore_cap, ignore_breaks in tiers:
                    cands = [u for u in self.users
                             if self.can_add(u, p, ignore_cap=ignore_cap, ignore_breaks=ignore_breaks)]
                    if cands:
                        cands.sort(key=lambda u: (self.k[u] - self.t[u]))
                        chosen = cands[0]
                        break
                if chosen is None:
                    break
                over_cap = self.k[chosen] >= self.caps[chosen]
                breaks_bad = not self.ok(self.on[chosen] | {p})
                self._add(chosen, p)
                reasons = []
                if over_cap:
                    reasons.append("goes over their limit for this round")
                if breaks_bad:
                    reasons.append("breaks a break rule")
                if reasons:
                    self.warnings.append(
                        f"{party_label(p)}: added {names[chosen]} to complete a bump group "
                        f"({' and '.join(reasons)})."
                    )
