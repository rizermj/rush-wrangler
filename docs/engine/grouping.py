"""Splitting one party's recruiters into bump groups.

Goal: maximize how well each group's members fit together (see
`pair_score` in season.py: previous partners, requests, same year), and
NEVER put two separated people together.

Steps: decide group sizes (all `group_size`, with any leftover spread as
one extra person in a few groups -- never a tiny group), build groups
greedily from the best-fitting pairs, fix any separation that slipped in,
then keep swapping single people between groups while it helps.
"""


def balanced_sizes(n, group_size):
    if n == 0:
        return []
    if n < group_size:
        return [n]
    full, rem = divmod(n, group_size)
    sizes = [group_size] * full
    for i in range(rem):
        sizes[i % full] += 1
    return sizes


class GroupBuilder:
    def __init__(self, score_pair, forbidden):
        self._score_pair = score_pair
        self.forbidden = forbidden
        self.warnings = []

    def build(self, members, group_size, rng, max_passes=40):
        if not members:
            return []
        self.cache = {}
        members = list(members)
        rng.shuffle(members)  # so ties don't always resolve the same way
        if group_size <= 1:
            return [[m] for m in members]
        groups = self._greedy(members, group_size)
        groups = self._repair(groups)
        self._improve(groups, max_passes)
        return groups

    def s(self, a, b):
        key = (a, b) if a < b else (b, a)
        v = self.cache.get(key)
        if v is None:
            v = self._score_pair(a, b)
            self.cache[key] = v
        return v

    def _greedy(self, members, group_size):
        sizes = balanced_sizes(len(members), group_size)
        pairs = []
        for i in range(len(members)):
            for j in range(i + 1, len(members)):
                a, b = members[i], members[j]
                if not self.forbidden(a, b):
                    pairs.append((self.s(a, b), a, b))
        pairs.sort(key=lambda t: -t[0])

        remaining = set(members)
        groups = []
        ptr = 0
        for size in sizes:
            if len(remaining) <= size:
                groups.append(list(remaining))
                remaining = set()
                break
            seed = None
            while ptr < len(pairs):
                _, a, b = pairs[ptr]
                ptr += 1
                if a in remaining and b in remaining:
                    seed = [a, b]
                    break
            if seed is None:  # everyone left is separated from each other
                seed = sorted(remaining)[:2]
            group = seed
            for m in seed:
                remaining.discard(m)
            while len(group) < size and remaining:
                safe = [r for r in remaining if not any(self.forbidden(r, m) for m in group)]
                pool = safe or list(remaining)
                best = max(pool, key=lambda r: sum(self.s(r, m) for m in group))
                group.append(best)
                remaining.discard(best)
            groups.append(group)
        if remaining:
            groups[-1].extend(remaining)
        return groups

    def _has_forbidden(self, g):
        return any(self.forbidden(g[i], g[j]) for i in range(len(g)) for j in range(i + 1, len(g)))

    def _repair(self, groups):
        for i, g in enumerate(groups):
            bad = next((g[b] for a in range(len(g)) for b in range(a + 1, len(g))
                        if self.forbidden(g[a], g[b])), None)
            if bad is None:
                continue
            fixed = False
            for j, other in enumerate(groups):
                if j == i:
                    continue
                for c in other:
                    new_g = [m for m in g if m != bad] + [c]
                    new_o = [m for m in other if m != c] + [bad]
                    if not self._has_forbidden(new_g) and not self._has_forbidden(new_o):
                        groups[i], groups[j] = new_g, new_o
                        fixed = True
                        break
                if fixed:
                    break
            if not fixed:
                self.warnings.append(f"Couldn't keep {bad} away from someone they're separated from.")
        return groups

    def _improve(self, groups, max_passes):
        """Swap one member of group A with one of group B whenever the total
        fit goes up and no separated pair ends up together."""
        G = len(groups)
        for _ in range(max_passes):
            improved = False
            for i in range(G):
                for j in range(i + 1, G):
                    A, B = groups[i], groups[j]
                    for ai in range(len(A)):
                        for bi in range(len(B)):
                            a, b = A[ai], B[bi]
                            restA = [x for x in A if x != a]
                            restB = [y for y in B if y != b]
                            if any(self.forbidden(b, x) for x in restA) or \
                               any(self.forbidden(a, y) for y in restB):
                                continue
                            delta = (sum(self.s(b, x) - self.s(a, x) for x in restA)
                                     + sum(self.s(a, y) - self.s(b, y) for y in restB))
                            if delta > 1e-9:
                                A[ai], B[bi] = b, a
                                a = A[ai]
                                improved = True
            if not improved:
                break
        return groups
