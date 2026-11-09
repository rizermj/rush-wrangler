class Recruiter:
    def __init__(self, username, name, year, unavailable_parties):
        self.username = username
        self.name = name
        self.year = year

        # Set of Party objects the recruiter cannot attend
        self.unavailable_parties = unavailable_parties

        # Set of Party objects this recruiter has been assigned to.
        # Must be a set (not a list) because compatibility_score does
        # set intersection/union on it.
        self.assignments = set()

        # Recruiters this person requested
        self.preferences = set()
        # Recruiters this person requested to avoid
        self.separate_from = set()

        if self.year == "Sophomore":
            self.target_parties = 16
        elif self.year == "Junior":
            self.target_parties = 13
        elif self.year == "Senior":
            self.target_parties = 9
        else:
            # Unknown/unexpected year value (typo in CSV, "Freshman", etc.)
            # Fail loudly here instead of crashing deep inside scheduling.
            raise ValueError(
                f"Recruiter {username!r} has unrecognized year "
                f"{year!r}; expected Sophomore/Junior/Senior."
            )

    @property
    def num_parties(self):
        return len(self.assignments)

    def is_available(self, party):
        """party must be the same Party object used elsewhere (not an id/int),
        since unavailable_parties stores Party objects."""
        return party not in self.unavailable_parties

    def __repr__(self):
        return f"Recruiter({self.username})"


class Party:
    def __init__(self, party_num, round_name, recruiters_needed,
                 group_size, pnm_count=None):

        self.party_num = party_num
        self.round_name = round_name

        # Number of PNMs expected to attend (informational; recruiters_needed
        # is already derived from this, rounded up to a full number of groups)
        self.pnm_count = pnm_count

        self.recruiters_needed = recruiters_needed

        # 2 or 3 depending on the round
        self.group_size = group_size

        self.assigned_recruiters = []
        self.groups = []

    @property
    def is_full(self):
        return len(self.assigned_recruiters) >= self.recruiters_needed

    def __repr__(self):
        return f"Party({self.round_name} #{self.party_num})"


class Round:
    def __init__(self, name, bump_group_size, num):
        self.name = name
        self.bump_group_size = bump_group_size
        self.num_parties = num
        self.parties = []


class Group:
    def __init__(self, recruiters):
        self.recruiters = recruiters

    def __len__(self):
        return len(self.recruiters)

    def __iter__(self):
        return iter(self.recruiters)

    def __repr__(self):
        names = ", ".join(r.name for r in self.recruiters)
        return f"Group({names})"


class PairHistory:
    """Tracks how many times each pair of recruiters has been placed in
    the same bump group together, across the whole recruitment process.
    This is what lets compatibility scoring reward keeping the same
    partners together while still tolerating forced reshuffles.
    """

    def __init__(self):
        self._counts = {}

    @staticmethod
    def _key(r1, r2):
        return frozenset((r1, r2))

    def update(self, groups):
        """Call this after a party's groups are finalized."""
        for group in groups:
            members = group.recruiters
            for i in range(len(members)):
                for j in range(i + 1, len(members)):
                    key = self._key(members[i], members[j])
                    self._counts[key] = self._counts.get(key, 0) + 1

    def total_pairings(self, r1, r2):
        return self._counts.get(self._key(r1, r2), 0)

    def score(self, r1, r2):
        return self.total_pairings(r1, r2)