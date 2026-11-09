import math

# Used instead of literal float("-inf") for separated pairs. A finite but
# enormous penalty still guarantees a separated pair will never be chosen
# over any legal alternative, while avoiding inf - inf = nan showing up in
# GroupBuilder's delta-scoring (which subtracts scores from each other).
SEPARATION_PENALTY = -1_000_000


def is_forbidden(r1, r2):
    """True if these two recruiters must never share a bump group."""
    return r1 in r2.separate_from or r2 in r1.separate_from


def compatibility_score(r1, r2, all_parties, history):
    """Higher = better pair for a bump group.

    `history` is a PairHistory instance tracking how many times r1/r2
    have actually been bump-grouped together before (not just attended
    the same party). Rewarding that with diminishing returns (log) is
    what makes group-building tend to keep the same partners together
    round after round, while still letting the local search break a
    pair apart when one of them isn't at a given party.
    """
    if is_forbidden(r1, r2):
        return SEPARATION_PENALTY

    score = 0

    availabile1 = all_parties - r1.unavailable_parties
    availabile2 = all_parties - r2.unavailable_parties

    # Availability overlap: recruiters who tend to be free on the same
    # days are more likely to be re-groupable in future parties, so this
    # is still a useful long-term-partnership signal even though both
    # recruiters are already confirmed for *this* party by the time
    # grouping runs.
    if not r1.unavailable_parties and not r2.unavailable_parties:
        availability = 1
    else:
        intersection = availabile1 & availabile2
        union = availabile1 | availabile2
        availability = len(intersection) / len(union) if union else 0

    times_grouped = history.total_pairings(r1, r2)
    continuity = math.log1p(times_grouped)  # diminishing returns

    score += availability
    score += 3 * continuity

    # Same year?
    if r1.year == r2.year:
        score += 0.5

    # Requested each other?
    if r2 in r1.preferences:
        score += 3
    if r1 in r2.preferences:
        score += 3

    return score


def build_compatibility_matrix(recruiters, all_parties, history):
    """Optional helper: precompute all pairwise scores for a group of
    recruiters. Handy for a one-off report/debugging, but the live
    scheduler scores pairs on demand (see Scheduler / GroupBuilder)
    since history changes after every party.
    """
    compatibility = {}

    for recruiter1 in recruiters:
        for recruiter2 in recruiters:
            if recruiter1 == recruiter2:
                continue

            compatibility[(recruiter1, recruiter2)] = compatibility_score(
                recruiter1, recruiter2, all_parties, history
            )

    return compatibility