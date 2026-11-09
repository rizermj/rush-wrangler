from models import Group


class GroupBuilder:
    """Splits a list of recruiters attending one party into bump groups,
    trying to maximize total pairwise compatibility (which itself rewards
    reusing previous bump-group partners -- see compatibility.py) while
    NEVER placing two separated recruiters in the same group.

    Strategy: greedy construction (skipping forbidden pairs) for a decent
    starting point, a repair pass to mop up any forbidden pairing that
    slipped through (e.g. an awkward leftover group), then hill-climbing
    local search that swaps single members between two groups whenever
    it improves total score -- and never proposes a swap that would
    create a new forbidden pairing.
    """

    def __init__(self, score_pair, is_forbidden):
        """score_pair: callable(r1, r2) -> float compatibility score.
        is_forbidden: callable(r1, r2) -> bool, True if r1/r2 must never
            share a group (separations)."""
        self.score_pair = score_pair
        self.is_forbidden = is_forbidden

    def build(self, recruiters, group_size, max_iterations=200):
        solution = self.initial_solution(recruiters, group_size)
        current_score = self.score(solution)

        for _ in range(max_iterations):
            neighbor, neighbor_score = self.best_neighbor(solution, current_score)
            if neighbor is None or neighbor_score <= current_score:
                break
            solution = neighbor
            current_score = neighbor_score

        return solution

    def _has_forbidden(self, members):
        for a in range(len(members)):
            for b in range(a + 1, len(members)):
                if self.is_forbidden(members[a], members[b]):
                    return True
        return False

    def initial_solution(self, recruiters, group_size):
        """Greedy construction: split into balanced group sizes upfront
        (every group is size group_size or group_size+1 -- never smaller,
        so remainders get spread across groups instead of forming a tiny
        leftover group), then for each target size seed with the
        best-scoring remaining pair (never a forbidden one) and grow to
        that size by adding whoever fits best. Finishes with a repair pass
        in case a forbidden pairing was unavoidable during construction
        (e.g. only two separated recruiters were left).
        """
        remaining = list(recruiters)
        sizes = self._balanced_sizes(len(remaining), group_size)
        groups = []

        for size in sizes:
            if len(remaining) <= size:
                groups.append(Group(list(remaining)))
                remaining = []
                break

            best_pair = None
            best_score = float("-inf")
            for i in range(len(remaining)):
                for j in range(i + 1, len(remaining)):
                    r1, r2 = remaining[i], remaining[j]
                    if self.is_forbidden(r1, r2):
                        continue
                    s = self.score_pair(r1, r2)
                    if s > best_score:
                        best_score = s
                        best_pair = (r1, r2)

            if best_pair is None:
                # Everyone left is mutually separated from everyone else.
                # Extremely unlikely at real party sizes, but don't crash --
                # fall back to an arbitrary pair and flag it so a human
                # can check this party's groups.
                best_pair = (remaining[0], remaining[1])
                print(
                    "WARNING: ran out of non-separated options while "
                    f"grouping; forced to consider pairing {best_pair[0]} "
                    f"and {best_pair[1]}. Will attempt to repair below."
                )

            members = list(best_pair)
            for m in members:
                remaining.remove(m)

            while len(members) < size and remaining:
                safe_candidates = [
                    r for r in remaining
                    if not any(self.is_forbidden(r, m) for m in members)
                ]
                pool = safe_candidates or remaining

                best_candidate = max(
                    pool,
                    key=lambda r: sum(self.score_pair(r, m) for m in members),
                )
                members.append(best_candidate)
                remaining.remove(best_candidate)

            groups.append(Group(members))

        return self._repair_forbidden(groups)

    @staticmethod
    def _balanced_sizes(n, group_size):
        """Split n people into groups sized group_size or group_size + 1
        -- never smaller than group_size, so a division remainder gets
        spread across a few groups instead of forming its own undersized
        group. Only exception: if n itself is less than group_size (not
        enough people showed up for even one full group), everyone forms
        a single group as the best available option.
        """
        if n == 0:
            return []
        if n < group_size:
            return [n]

        full_groups, remainder = divmod(n, group_size)
        sizes = [group_size] * full_groups
        for i in range(remainder):
            sizes[i] += 1
        return sizes

    def _repair_forbidden(self, groups):
        """Scan for any group that still contains a forbidden pair and try
        to fix it by swapping one of the pair with a member of another
        group. If no swap clears the violation, print a warning so it can
        be checked by hand rather than silently shipping a bad grouping.
        """
        for i, group in enumerate(groups):
            members = group.recruiters
            violator = None
            for a in range(len(members)):
                for b in range(a + 1, len(members)):
                    if self.is_forbidden(members[a], members[b]):
                        violator = members[b]
                        break
                if violator:
                    break

            if violator is None:
                continue

            fixed = False
            for j, other in enumerate(groups):
                if j == i:
                    continue
                for candidate in other.recruiters:
                    new_members = [m for m in members if m != violator] + [candidate]
                    new_other = [m for m in other.recruiters if m != candidate] + [violator]

                    if not self._has_forbidden(new_members) and not self._has_forbidden(new_other):
                        groups[i] = Group(new_members)
                        groups[j] = Group(new_other)
                        fixed = True
                        break
                if fixed:
                    break

            if not fixed:
                print(
                    f"WARNING: could not resolve a separation conflict "
                    f"involving {violator} -- please review this party's "
                    f"groups by hand."
                )

        return groups

    def score_group(self, group):
        members = group.recruiters
        total = 0.0
        for i in range(len(members)):
            for j in range(i + 1, len(members)):
                total += self.score_pair(members[i], members[j])
        return total

    def score(self, solution):
        return sum(self.score_group(g) for g in solution)

    def generate_neighbors(self, solution):
        """Yield (i, j, a_idx, b_idx, delta) for every single-member swap
        between two different groups that does NOT create a new forbidden
        pairing, where delta is the total-score change if that swap were
        applied. Only rescoring the two affected groups keeps this cheap
        enough to run every party.
        """
        for i in range(len(solution)):
            for j in range(i + 1, len(solution)):
                group_a = solution[i].recruiters
                group_b = solution[j].recruiters
                base = self.score_group(solution[i]) + self.score_group(solution[j])

                for a_idx in range(len(group_a)):
                    for b_idx in range(len(group_b)):
                        new_a = list(group_a)
                        new_b = list(group_b)
                        new_a[a_idx], new_b[b_idx] = new_b[b_idx], new_a[a_idx]

                        if self._has_forbidden(new_a) or self._has_forbidden(new_b):
                            continue

                        new_score = (
                            self.score_group(Group(new_a))
                            + self.score_group(Group(new_b))
                        )
                        yield (i, j, a_idx, b_idx, new_score - base)

    def best_neighbor(self, solution, current_score):
        best_delta = 0
        best_move = None

        for i, j, a_idx, b_idx, delta in self.generate_neighbors(solution):
            if delta > best_delta:
                best_delta = delta
                best_move = (i, j, a_idx, b_idx)

        if best_move is None:
            return None, current_score

        i, j, a_idx, b_idx = best_move
        group_a = list(solution[i].recruiters)
        group_b = list(solution[j].recruiters)
        group_a[a_idx], group_b[b_idx] = group_b[b_idx], group_a[a_idx]

        new_solution = list(solution)
        new_solution[i] = Group(group_a)
        new_solution[j] = Group(group_b)

        return new_solution, current_score + best_delta