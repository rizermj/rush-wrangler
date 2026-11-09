from grouping import GroupBuilder
from compatibility import compatibility_score, is_forbidden
from models import PairHistory
from attendance import AttendanceOptimizer


class Scheduler:
    def __init__(self, all_parties, history=None, min_break=3):
        self.all_parties = all_parties
        self.history = history or PairHistory()
        self.min_break = min_break

        # Decides WHO attends each party across the whole round at once
        # (hill climbing over a capacity + fairness scoring function).
        self.attendance_optimizer = AttendanceOptimizer(min_break=min_break)

        # Decides bump groups WITHIN a party once attendance is settled.
        self.group_builder = GroupBuilder(
            score_pair=lambda r1, r2: compatibility_score(r1, r2, self.all_parties, self.history),
            is_forbidden=is_forbidden,
        )

    def schedule(self, r_round, recruiters):
        # Step 1: attendance for every party in the round, decided jointly
        self.attendance_optimizer.build(r_round, recruiters)

        # Step 2: bump groups for each party, now that attendance is fixed
        for party in r_round.parties:
            party.group_size = r_round.bump_group_size
            party.groups = self.group_builder.build(party.assigned_recruiters, party.group_size)

            # record these pairings so future parties' compatibility
            # scores reward keeping them together
            self.history.update(party.groups)

        return r_round