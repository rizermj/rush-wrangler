class AttendanceOptimizer:
    """Decides which recruiters attend which parties across an ENTIRE
    round at once, instead of one party at a time. Old approach picked
    attendees per-party with a single tiebreaker and no lookahead, which
    let ties resolve arbitrarily and let some parties starve while others
    got over-served early in the round.

    This uses hill climbing: start from a reasonable greedy solution,
    then repeatedly apply whichever single ADD or MOVE improves a scoring
    function the most, until no improving move remains. The scoring
    function is:

        score = -(capacity_weight * sum(shortfall_p^2 for each party p)
                  + balance_weight * sum(year_weight_r * underuse_r^2
                                          for each recruiter r))

    where shortfall_p = max(0, needed_p - actual_p), and underuse_r is
    the FRACTION of a recruiter's remaining season target they're not
    using this round. year_weight_r makes a sophomore's underuse count
    for more than a junior's or senior's, so the search works harder to
    keep sophomores near their (higher) target first -- this is the
    #2 priority, right under making sure every PNM gets a full bump
    group (handled separately, see _round_up_remainders). Squaring both
    penalties means the search goes after the worst shortfall / worst
    imbalance first, rather than spreading small improvements thin.

    Hard constraints (availability, never exceeding a recruiter's
    remaining season target, never violating the minimum-break rule) are
    never scored -- they're enforced by only ever generating moves that
    keep them true, the same way GroupBuilder never generates a move
    that violates a separation. (The minimum-break rule is the one
    exception that CAN be relaxed, as a last resort, purely to complete
    a bump group -- see _round_up_remainders.)
    """

    def __init__(self, min_break=3, capacity_weight=10.0, balance_weight=1.0,
                 year_weight=None):
        self.min_break = min_break
        self.capacity_weight = capacity_weight
        self.balance_weight = balance_weight
        # How strongly each year's own underuse counts toward the balance
        # penalty -- higher means the search works harder to keep that
        # year's actual attendance close to their target before bothering
        # with a lower-weighted year. Defaults reflect the usual priority:
        # sophomores carry the most recruiting load, then juniors, then
        # seniors (already true of their target_parties values, but this
        # makes it the deciding tiebreak whenever there's a real choice).
        self.year_weight = year_weight or {"Sophomore": 3.0, "Junior": 2.0, "Senior": 1.0}

    def _recruiter_weight(self, recruiter):
        return self.year_weight.get(recruiter.year, 1.0)

    def build(self, r_round, recruiters, max_iterations=2000):
        parties = r_round.parties
        n = len(parties)
        needed = [p.recruiters_needed for p in parties]

        # How many more parties each recruiter can work THIS round, given
        # what they've already been assigned in earlier rounds this season.
        remaining_target = {
            r.username: max(0, r.target_parties - r.num_parties) for r in recruiters
        }

        state = self._greedy_initial(recruiters, parties, remaining_target)
        actual_count_by_party = self._count_by_party(state, recruiters, n)

        iterations_used = 0
        for _ in range(max_iterations):
            move, delta = self._best_move(
                state, recruiters, parties, needed, remaining_target, actual_count_by_party
            )
            if move is None or delta <= 0:
                break
            self._apply_move(state, actual_count_by_party, move)
            iterations_used += 1

        # If a party's count isn't a clean multiple of the round's
        # bump-group size, try to top it up to the next multiple by
        # finding more eligible people -- even letting someone go
        # slightly over their remaining season target for this one
        # party, since that's a smaller cost than a PNM getting fewer
        # recruiters in her bump group than every other PNM that day.
        # Only if literally nobody else is available (regardless of
        # target) does GroupBuilder fall back to an oversized group.
        group_size = r_round.bump_group_size
        self._round_up_remainders(state, recruiters, parties, group_size, remaining_target, actual_count_by_party)

        # commit the final state onto the real Party/Recruiter objects
        for p_idx, party in enumerate(parties):
            attendees = [r for r in recruiters if p_idx in state[r.username]]
            party.assigned_recruiters = attendees
            for r in attendees:
                r.assignments.add(party)

            if len(attendees) < party.recruiters_needed:
                print(
                    f"WARNING: {party} needed {party.recruiters_needed} recruiters "
                    f"(for {party.pnm_count} PNMs) but only {len(attendees)} could be "
                    f"placed there without violating availability or minimum-break "
                    f"constraints (target caps were relaxed where possible to round "
                    f"up to a full bump group)."
                )

        return state

    def _round_up_remainders(self, state, recruiters, parties, group_size, remaining_target, actual_count_by_party):
        """For any party whose attendee count isn't a clean multiple of
        group_size, try to add more people to reach the NEXT multiple up.
        Two tiers of relaxation, in order:
          1. Anyone available and break-rule-safe, regardless of target.
          2. If that finds nobody: anyone merely available, even if it
             means violating the minimum-break rule just this once.
        Availability itself is never relaxed -- that's a real fact about
        the person's schedule, not a policy we can bend. Only if BOTH
        tiers turn up empty is the remainder left for GroupBuilder to
        fold into a slightly larger group.
        """
        n = len(parties)

        for p_idx, party in enumerate(parties):
            count = actual_count_by_party[p_idx]
            if count == 0:
                continue
            remainder = count % group_size
            if remainder == 0:
                continue

            needed_extra = group_size - remainder

            for _ in range(needed_extra):
                chosen = self._pick_topup_candidate(
                    state, recruiters, party, p_idx, n, remaining_target, require_break_safe=True
                )
                if chosen is None:
                    chosen = self._pick_topup_candidate(
                        state, recruiters, party, p_idx, n, remaining_target, require_break_safe=False
                    )
                if chosen is None:
                    break  # nobody left at all; GroupBuilder will round up itself

                state[chosen.username].add(p_idx)
                actual_count_by_party[p_idx] += 1

    def _pick_topup_candidate(self, state, recruiters, party, p_idx, n, remaining_target, require_break_safe):
        candidates = []
        for r in recruiters:
            uname = r.username
            if p_idx in state[uname]:
                continue
            if not r.is_available(party):
                continue
            if require_break_safe and not self._add_keeps_valid(state[uname], p_idx, n):
                continue
            candidates.append(r)

        if not candidates:
            return None

        # prefer sophomores over juniors over seniors first; within the same
        # year, prefer whoever is least far over their remaining target so
        # the "extra" party doesn't repeatedly land on the same person
        candidates.sort(
            key=lambda r: (-self._recruiter_weight(r), len(state[r.username]) - remaining_target[r.username])
        )
        return candidates[0]

    # ---------- construction ----------

    def _greedy_initial(self, recruiters, parties, remaining_target):
        n = len(parties)
        state = {r.username: set() for r in recruiters}

        for p_idx, party in enumerate(parties):
            candidates = []
            for r in recruiters:
                uname = r.username
                if not r.is_available(party):
                    continue
                if len(state[uname]) >= remaining_target[uname]:
                    continue
                if not self._add_keeps_valid(state[uname], p_idx, n):
                    continue
                candidates.append(r)

            candidates.sort(
                key=lambda r: (self._recruiter_weight(r), remaining_target[r.username] - len(state[r.username])),
                reverse=True
            )

            for r in candidates[:party.recruiters_needed]:
                state[r.username].add(p_idx)

        return state

    # ---------- scoring ----------

    def _capacity_penalty(self, needed_p, actual_p):
        return max(0, needed_p - actual_p) ** 2

    def _balance_penalty(self, remaining_target_r, actual_r, weight=1.0):
        if remaining_target_r <= 0:
            return 0.0
        return weight * ((remaining_target_r - actual_r) / remaining_target_r) ** 2

    def _count_by_party(self, state, recruiters, n):
        counts = [0] * n
        for r in recruiters:
            for p_idx in state[r.username]:
                counts[p_idx] += 1
        return counts

    # ---------- move search ----------

    def _best_move(self, state, recruiters, parties, needed, remaining_target, actual_count_by_party):
        n = len(parties)
        understaffed = [i for i in range(n) if actual_count_by_party[i] < needed[i]]
        if not understaffed:
            return None, 0

        best_delta = 0
        best_move = None

        for p_new in understaffed:
            cap_new_before = self._capacity_penalty(needed[p_new], actual_count_by_party[p_new])
            cap_new_after = self._capacity_penalty(needed[p_new], actual_count_by_party[p_new] + 1)
            cap_delta_new_side = cap_new_before - cap_new_after  # always > 0

            for r in recruiters:
                uname = r.username
                if p_new in state[uname]:
                    continue
                if not r.is_available(parties[p_new]):
                    continue

                rt = remaining_target[uname]
                current_count = len(state[uname])

                # Option A: plain ADD (only if still under their remaining budget)
                if current_count < rt and self._add_keeps_valid(state[uname], p_new, n):
                    w = self._recruiter_weight(r)
                    old_bal = self._balance_penalty(rt, current_count, w)
                    new_bal = self._balance_penalty(rt, current_count + 1, w)
                    bal_delta = old_bal - new_bal
                    delta = self.capacity_weight * cap_delta_new_side + self.balance_weight * bal_delta
                    if delta > best_delta:
                        best_delta = delta
                        best_move = ("add", uname, p_new)

                # Option B: MOVE from a party they already attend into p_new.
                # Balance doesn't change (their total count stays the same),
                # only which two parties get the +1/-1 in capacity.
                for p_old in list(state[uname]):
                    if not self._move_keeps_valid(state[uname], p_old, p_new, n):
                        continue

                    cap_old_before = self._capacity_penalty(needed[p_old], actual_count_by_party[p_old])
                    cap_old_after = self._capacity_penalty(needed[p_old], actual_count_by_party[p_old] - 1)
                    cap_delta_old_side = cap_old_before - cap_old_after  # typically <= 0

                    delta = self.capacity_weight * (cap_delta_new_side + cap_delta_old_side)
                    if delta > best_delta:
                        best_delta = delta
                        best_move = ("move", uname, p_old, p_new)

        return best_move, best_delta

    def _apply_move(self, state, actual_count_by_party, move):
        if move[0] == "add":
            _, uname, p_new = move
            state[uname].add(p_new)
            actual_count_by_party[p_new] += 1
        else:
            _, uname, p_old, p_new = move
            state[uname].discard(p_old)
            state[uname].add(p_new)
            actual_count_by_party[p_old] -= 1
            actual_count_by_party[p_new] += 1

    # ---------- min-break validity ----------

    def _add_keeps_valid(self, on_set, p_idx, n):
        """True if adding p_idx to on_set keeps the pattern valid."""
        candidate = set(on_set)
        candidate.add(p_idx)
        return self._is_valid_pattern(candidate, n)

    def _move_keeps_valid(self, on_set, p_old, p_new, n):
        """True if moving from p_old to p_new keeps the pattern valid.
        Removing is always safe on its own (shrinking a valid on-set can
        never shorten a gap), so this only really needs to check the
        add side -- but we compute it against the post-removal set for
        correctness in case p_old == p_new edge cases slip through."""
        candidate = set(on_set)
        candidate.discard(p_old)
        candidate.add(p_new)
        return self._is_valid_pattern(candidate, n)

    def _is_valid_pattern(self, on_set, n):
        """A pattern is valid if every INTERIOR gap between the first and
        last "on" party is at least min_break parties long. Gaps before
        the first on-party or after the last one don't count -- not
        having started yet, or being done for the round, isn't a break.
        """
        if len(on_set) <= 1:
            return True

        on_sorted = sorted(on_set)
        first_on, last_on = on_sorted[0], on_sorted[-1]

        i = first_on
        while i <= last_on:
            if i in on_set:
                i += 1
                continue
            j = i
            while j <= last_on and j not in on_set:
                j += 1
            if (j - i) < self.min_break:
                return False
            i = j

        return True