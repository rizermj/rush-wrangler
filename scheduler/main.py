from importer import load_recruiters
from importer import load_availability
from importer import load_rounds
from importer import build_party_lookup
from importer import load_preferences
from importer import load_separations
from models import PairHistory
from scheduler import Scheduler
from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Font, Alignment, PatternFill
from openpyxl.utils import get_column_letter


def build_canonical_groups(r_round, group_builder):
   
    
    participants = {}
    for party in r_round.parties:
        for group in party.groups:
            for recruiter in group.recruiters:
                participants[recruiter.username] = recruiter

    if not participants:
        return {}

    canonical_groups = group_builder.build(
        list(participants.values()), r_round.bump_group_size
    )

    home = {}
    for group_num, group in enumerate(canonical_groups, start=1):
        members_sorted = sorted(group.recruiters, key=lambda r: r.name)
        for slot_idx, recruiter in enumerate(members_sorted):
            letter = chr(ord("A") + slot_idx) if slot_idx < 26 else str(slot_idx)
            home[recruiter.username] = (group_num, letter)

    return home


def export_schedule(rounds, scheduler):
    """One sheet per round. Each party gets two columns: a narrow one with
    a letter (A, B, C...) identifying each person's slot within their
    bump group, and a wider one with their name. Rows within a group
    share an alternating background band so it's obvious at a glance
    where one group ends and the next begins -- no group numbers needed.
    Attendees are listed top-down with no gaps (later parties naturally
    need fewer rows as PNM counts shrink). Groups are ordered using the
    round's overall pairing history so the same people tend to land near
    the same spot from party to party. If a party couldn't be fully
    staffed, the missing slots are shown as red cells right after the
    real names, so the shortfall is visible at a glance.
    """
    wb = Workbook()
    wb.remove(wb.active)
 
    header_font = Font(name="Arial", bold=True)
    body_font = Font(name="Arial")
    header_fill = PatternFill(start_color="D9E1F2", end_color="D9E1F2", fill_type="solid")
    shortfall_fill = PatternFill(start_color="FFC7CE", end_color="FFC7CE", fill_type="solid")
    band_fills = [
        PatternFill(start_color="FFFFFF", end_color="FFFFFF", fill_type="solid"),
        PatternFill(start_color="E9EEF7", end_color="E9EEF7", fill_type="solid"),
    ]
    center = Alignment(horizontal="center")
 
    for r_round in rounds:
        ws = wb.create_sheet(title=r_round.name[:31])  # Excel sheet-name limit
 
        parties = sorted(r_round.parties, key=lambda p: p.party_num)
 
        # Canonical grouping is used only to order/cluster names sensibly
        # across columns -- it does not force any particular row position.
        home_group = build_canonical_groups(r_round, scheduler.group_builder)
 
        def canonical_key(recruiter):
            return home_group.get(recruiter.username, (999, "Z"))
 
        max_row_used = 1
        name_width = max(
            (len(r.name) for party in parties for r in party.assigned_recruiters),
            default=10
        )
 
        for party_idx, party in enumerate(parties):
            letter_col = 1 + party_idx * 2
            name_col = letter_col + 1
 
            header_text = f"Party {party.party_num}"
            if party.pnm_count is not None:
                header_text += f" ({party.pnm_count} PNMs)"
            ws.merge_cells(start_row=1, start_column=letter_col, end_row=1, end_column=name_col)
            header_cell = ws.cell(row=1, column=letter_col, value=header_text)
            header_cell.font = header_font
            header_cell.fill = header_fill
            header_cell.alignment = center
            ws.cell(row=1, column=name_col).fill = header_fill
 
            ordered_groups = sorted(
                party.groups,
                key=lambda g: min(canonical_key(r) for r in g.recruiters)
            )
 
            row_idx = 2
            for group_num, group in enumerate(ordered_groups, start=1):
                fill = band_fills[group_num % 2]
                members = sorted(group.recruiters, key=canonical_key)
                for letter_idx, recruiter in enumerate(members):
                    letter = chr(ord("A") + letter_idx) if letter_idx < 26 else str(letter_idx)
 
                    letter_cell = ws.cell(row=row_idx, column=letter_col, value=letter)
                    letter_cell.font = body_font
                    letter_cell.alignment = center
                    letter_cell.fill = fill
 
                    name_cell = ws.cell(row=row_idx, column=name_col, value=recruiter.name)
                    name_cell.font = body_font
                    name_cell.alignment = center
                    name_cell.fill = fill
 
                    row_idx += 1
 
            filled = row_idx - 2
            shortfall = party.recruiters_needed - filled
            for _ in range(shortfall):
                ws.cell(row=row_idx, column=letter_col).fill = shortfall_fill
                ws.cell(row=row_idx, column=name_col).fill = shortfall_fill
                row_idx += 1
 
            max_row_used = max(max_row_used, row_idx - 1)
 
            ws.column_dimensions[get_column_letter(letter_col)].width = 5
            header_len = len(header_text)
            ws.column_dimensions[get_column_letter(name_col)].width = max(name_width + 2, header_len - 5)
 
        ws.freeze_panes = "A2"
 
    return wb
 
 
def longest_streak(recruiter, ordered_parties):
    """Longest run of consecutive parties (within this one round's
    ordered party list) the recruiter actually attended."""
    longest = 0
    current = 0
    for p in ordered_parties:
        if p in recruiter.assignments:
            current += 1
            longest = max(longest, current)
        else:
            current = 0
    return longest
 
 
def add_recruiter_summary_sheet(wb, rounds, recruiters):
    """Adds a 'Recruiter Summary' sheet: one row per recruiter, showing
    their year, how many parties they worked in each round, their total,
    their longest consecutive-party streak (the best single run in any
    one round), and everyone they were ever bump-grouped with across the
    whole season.
    """
    ws = wb.create_sheet(title="Recruiter Summary")
 
    header_font = Font(name="Arial", bold=True)
    body_font = Font(name="Arial")
    header_fill = PatternFill(start_color="D9E1F2", end_color="D9E1F2", fill_type="solid")
    center = Alignment(horizontal="center")
    wrap_left = Alignment(horizontal="left", vertical="top", wrap_text=True)
 
    year_order = {"Sophomore": 0, "Junior": 1, "Senior": 2}
 
    headers = (
        ["Name", "Year"]
        + [r_round.name for r_round in rounds]
        + ["Parties available", "Total parties", "Longest streak", "Bump group partners"]
    )
    for col_idx, text in enumerate(headers, start=1):
        cell = ws.cell(row=1, column=col_idx, value=text)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = center
 
    # Everyone each recruiter was ever bump-grouped with, across every
    # round and party -- deduplicated, since the whole point of pairing
    # history is that the same people show up together many times.
    partners = {r.username: set() for r in recruiters}
    for r_round in rounds:
        for party in r_round.parties:
            for group in party.groups:
                members = group.recruiters
                for i in range(len(members)):
                    for j in range(len(members)):
                        if i != j:
                            partners[members[i].username].add(members[j].name)
 
    sorted_recruiters = sorted(recruiters, key=lambda r: (year_order.get(r.year, 99), r.name))
    total_parties_in_season = sum(len(r_round.parties) for r_round in rounds)
 
    row_idx = 2
    for r in sorted_recruiters:
        col_idx = 1
        ws.cell(row=row_idx, column=col_idx, value=r.name).font = body_font
        col_idx += 1
        ws.cell(row=row_idx, column=col_idx, value=r.year).font = body_font
        col_idx += 1
 
        for r_round in rounds:
            count = sum(1 for p in r.assignments if p.round_name == r_round.name)
            cell = ws.cell(row=row_idx, column=col_idx, value=count)
            cell.font = body_font
            cell.alignment = center
            col_idx += 1
 
        available = total_parties_in_season - len(r.unavailable_parties)
        available_cell = ws.cell(row=row_idx, column=col_idx, value=available)
        available_cell.font = body_font
        available_cell.alignment = center
        col_idx += 1
 
        total_cell = ws.cell(row=row_idx, column=col_idx, value=r.num_parties)
        total_cell.font = body_font
        total_cell.alignment = center
        col_idx += 1
 
        streak = max(
            (
                longest_streak(r, sorted(r_round.parties, key=lambda p: p.party_num))
                for r_round in rounds
            ),
            default=0
        )
        streak_cell = ws.cell(row=row_idx, column=col_idx, value=streak)
        streak_cell.font = body_font
        streak_cell.alignment = center
        col_idx += 1
 
        partner_names = ", ".join(sorted(partners[r.username]))
        partner_cell = ws.cell(row=row_idx, column=col_idx, value=partner_names)
        partner_cell.font = body_font
        partner_cell.alignment = wrap_left
 
        row_idx += 1
 
    ws.freeze_panes = "A2"
 
    ws.column_dimensions["A"].width = 20
    ws.column_dimensions["B"].width = 12
    col = 3
    for r_round in rounds:
        ws.column_dimensions[get_column_letter(col)].width = max(14, len(r_round.name) + 2)
        col += 1
    ws.column_dimensions[get_column_letter(col)].width = 14  # parties available
    col += 1
    ws.column_dimensions[get_column_letter(col)].width = 14  # total parties
    col += 1
    ws.column_dimensions[get_column_letter(col)].width = 14  # longest streak
    col += 1
    ws.column_dimensions[get_column_letter(col)].width = 60  # bump group partners
 
    return ws


def main(round_info_file, recruiter_file, preference_file, separation_file,openHouse_availabilty_files, phil_availibility_file, sis_availibility_file):
    # Step 1: Read input files
    recruiters, recruiter_lookup = load_recruiters(recruiter_file)

    load_preferences(preference_file, recruiter_lookup)
    load_separations(separation_file, recruiter_lookup)

    rounds = load_rounds(round_info_file)
    party_lookup = build_party_lookup(rounds)

    load_availability(openHouse_availabilty_files, "Open House", recruiter_lookup, party_lookup)
    load_availability(phil_availibility_file, "Philanthropy", recruiter_lookup, party_lookup)
    load_availability(sis_availibility_file, "Sisterhood", recruiter_lookup, party_lookup)

    all_parties = set()
    for recruitment_round in rounds:
        for party in recruitment_round.parties:
            all_parties.add(party)

    # Step 2-4: Build a shared history so bump-group continuity carries
    # across every round, then assign + group recruiters party by party
    history = PairHistory()
    scheduler = Scheduler(all_parties, history)

    for recruitment_round in rounds:
        scheduler.schedule(recruitment_round, recruiters)

    # Step 5: Export results
    wb = export_schedule(rounds, scheduler)

    add_recruiter_summary_sheet(wb, rounds, recruiters)

    output = BytesIO()
    wb.save(output)
    output.seek(0)

    return output


if __name__ == "__main__":
    main()