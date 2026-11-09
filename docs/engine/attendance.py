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
   minimum break length and the max-in-a-row limit.

3. Search. Start from a quick first draft, then keep making single
   changes (add someone, remove someone, move someone to another party,
   swap one person for another at a party) whenever the change lowers
   the penalty:

     penalty = 1000 x (missing bump-group spots)^2      <- staffing first
             + 100  x (missing floater spots)^2
             + F    x (each person's parties - their target)^2

   where F comes from the "fairness" setting. Squaring means the worst
   problems get fixed first instead of spreading small fixes thin.

4. If a party is still short and its count doesn't split into full bump
   groups, top it up -- first by letting someone go over their season
   cap, then (if allowed in Settings) by bending a break rule. Every time
   that happens it's reported as a warning.
"""

EPS = 1e-9
W_REG = 1000.0
W_FLO = 100.0
W_BAL = 10.0


def pattern_ok(on, min_break, max_run):
    """`on` = set of party indexes someone works. A mid-round break must be
    >= min_break parties; no more than max_run parties back-to-back
    (0 = no limit). Time before the first party / after the last doesn't
    count as a break."""
    if len(on) <= 1:
        return True
    s = sorted(on)
    run = 1
    for a, b in zip(s, s[1:]):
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


def max_feasible(avail, min_break, max_run):
    """Most parties someone could possibly work this round given their
    availability and the break rules (so targets are never impossible)."""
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
                 targets, min_break, max_run, fairness, rng):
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
        self.w_bal = W_BAL * fairness
        self.rng = rng

        self.on = {u: set() for u in self.users}
        self.k = {u: 0 for u in self.users}     # parties per person
        self.n = [0] * num_parties              # people per party
        self.warnings = []

    # ----- penalties -----
    def party_pen(self, p, n):
        need, f = self.needed[p], self.floaters[p]
        reg = max(0, need - n)
        flo = max(0, min(f, need + f - n))
        return W_REG * reg * reg + W_FLO * flo * flo

    def person_pen(self, u, k):
        d = k - self.t[u]
        return self.w_bal * d * d

    def d_party(self, p, step):
        n = self.n[p]
        return self.party_pen(p, n + step) - self.party_pen(p, n)

    def d_person(self, u, step):
        k = self.k[u]
        return self.person_pen(u, k + step) - self.person_pen(u, k)

    def ok(self, on):
        return pattern_ok(on, self.min_break, self.max_run)

    def total_penalty(self):
        return (sum(self.party_pen(p, self.n[p]) for p in range(self.P))
                + sum(self.person_pen(u, self.k[u]) for u in self.users))

    # ----- edits -----
    def _add(self, u, p):
        self.on[u].add(p); self.k[u] += 1; self.n[p] += 1

    def _remove(self, u, p):
        self.on[u].discard(p); self.k[u] -= 1; self.n[p] -= 1

    def can_add(self, u, p, ignore_cap=False, ignore_breaks=False):
        if p in self.on[u] or not self.avail[u][p]:
            return False
        if not ignore_cap and self.k[u] >= self.caps[u]:
            return False
        if not ignore_breaks and not self.ok(self.on[u] | {p}):
            return False
        return True

    # ----- algorithm -----
    def run(self, max_passes=60):
        self._greedy()
        self._local_search(max_passes)
        return self.on

    def _greedy(self):
        tie = {u: self.rng.random() for u in self.users}
        for p in range(self.P):
            cands = [u for u in self.users if self.can_add(u, p)]
            # whoever is furthest below their target goes first
            cands.sort(key=lambda u: (self.k[u] - self.t[u], tie[u]))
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
                        d = self.d_party(p, -1) + self.d_person(u, -1)
                        if d < -EPS and self.ok(self.on[u] - {p}):
                            self._remove(u, p); improved = True
                            continue
                        dp_out = self.d_party(p, -1)
                        for q in parties:
                            if (q in self.on[u] or not self.avail[u][q]
                                    or self.n[q] >= self.demand[q]):
                                continue
                            d = dp_out + self.d_party(q, +1)
                            if d < -EPS and self.ok((self.on[u] - {p}) | {q}):
                                self._remove(u, p); self._add(u, q); improved = True
                                break
                    elif self.n[p] < self.demand[p] and self.can_add_fast(u, p):
                        d = self.d_party(p, +1) + self.d_person(u, +1)
                        if d < -EPS and self.ok(self.on[u] | {p}):
                            self._add(u, p); improved = True

            # swap: one person out of a party, another in (fairness fixes)
            for p in parties:
                inside = [u for u in self.users if p in self.on[u]]
                outside = [v for v in self.users if self.can_add_fast(v, p)]
                inside.sort(key=lambda u: self.t[u] - self.k[u])        # most over target first
                outside.sort(key=lambda v: self.k[v] - self.t[v])       # most under target first
                for u in inside:
                    if p not in self.on[u]:
                        continue
                    du = self.d_person(u, -1)
                    if du >= 0:
                        continue
                    for v in outside:
                        if p in self.on[v] or self.k[v] >= self.caps[v]:
                            continue
                        d = du + self.d_person(v, +1)
                        if d >= -EPS:
                            break  # list is sorted, nobody later helps more
                        if self.ok(self.on[u] - {p}) and self.ok(self.on[v] | {p}):
                            self._remove(u, p); self._add(v, p); improved = True
                            break

            if not improved:
                break

    def can_add_fast(self, u, p):
        return (p not in self.on[u] and self.avail[u][p] and self.k[u] < self.caps[u])

    def top_up(self, group_size, relax_breaks, names, party_label):
        """For a party that's short AND doesn't split into full bump groups,
        add people to reach the next full group if at all possible."""
        for p in range(self.P):
            n = self.n[p]
            if n == 0 or n >= self.needed[p] or n % group_size == 0:
                continue
            extra = group_size - n % group_size
            for _ in range(extra):
                chosen, how = None, None
                for ignore_cap, ignore_breaks, label in (
                    (True, False, "over their season cap"),
                    (True, True, "breaking a break rule") if relax_breaks else (None, None, None),
                ):
                    if label is None:
                        continue
                    cands = [u for u in self.users
                             if self.can_add(u, p, ignore_cap=ignore_cap, ignore_breaks=ignore_breaks)]
                    if cands:
                        cands.sort(key=lambda u: (self.k[u] - self.t[u]))
                        chosen, how = cands[0], label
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
