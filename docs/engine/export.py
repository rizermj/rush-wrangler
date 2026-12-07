"""Excel download: one sheet per generated round + a season summary."""

from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from season import Season

HEADER_FILL = PatternFill("solid", start_color="D9E1F2")
BANDS = [PatternFill("solid", start_color="FFFFFF"), PatternFill("solid", start_color="E9EEF7")]
FLOAT_FILL = PatternFill("solid", start_color="FFF2CC")
SHORT_FILL = PatternFill("solid", start_color="FFC7CE")
BOLD = Font(name="Arial", bold=True)
BODY = Font(name="Arial")
STRUCK = Font(name="Arial", strike=True, color="999999")
CENTER = Alignment(horizontal="center")


def _sheet_name(name, used):
    base = "".join(c for c in str(name) if c not in '[]:*?/\\')[:28] or "Round"
    out, i = base, 2
    while out in used:
        out, i = f"{base} {i}", i + 1
    used.add(out)
    return out


def build_workbook(state):
    season = Season(state)
    names = season.names
    wb = Workbook()
    wb.remove(wb.active)
    used = set()

    for idx, rnd in enumerate(state.get("rounds", [])):
        result = rnd.get("result")
        if not result:
            continue
        title = rnd.get("name", f"Round {idx + 1}")
        if rnd.get("status") != "final":
            title += " (draft)"
        ws = wb.create_sheet(_sheet_name(title, used))
        max_name = max([len(n) for n in names.values()] + [10])
        multi_day = len({party.get("day", 1) for party in result["parties"]}) > 1

        for p, party in enumerate(result["parties"]):
            lc, nc = 1 + 2 * p, 2 + 2 * p
            ws.merge_cells(start_row=1, start_column=lc, end_row=1, end_column=nc)
            day = f"Day {party.get('day', 1)} · " if multi_day else ""
            h = ws.cell(row=1, column=lc, value=f"{day}Party {party['num']} ({party['pnm']} PNMs)")
            h.font, h.fill, h.alignment = BOLD, HEADER_FILL, CENTER
            ws.cell(row=1, column=nc).fill = HEADER_FILL
            gone = set(party.get("noshows") or [])

            row = 2
            for gi, grp in enumerate(party["groups"]):
                band = BANDS[gi % 2]
                for mi, u in enumerate(grp):
                    a = ws.cell(row=row, column=lc, value=chr(65 + mi) if mi < 26 else str(mi))
                    b = ws.cell(row=row, column=nc, value=names.get(u, u) + (" (no-show)" if u in gone else ""))
                    for c in (a, b):
                        c.fill, c.alignment = band, CENTER
                        c.font = STRUCK if u in gone else BODY
                    row += 1
            grouped = row - 2
            for _ in range(max(0, party["needed"] - grouped)):
                ws.cell(row=row, column=lc).fill = SHORT_FILL
                ws.cell(row=row, column=nc).fill = SHORT_FILL
                row += 1
            for u in party.get("floaters") or []:
                a = ws.cell(row=row, column=lc, value="FL")
                b = ws.cell(row=row, column=nc, value=names.get(u, u) + (" (no-show)" if u in gone else ""))
                for c in (a, b):
                    c.fill, c.alignment = FLOAT_FILL, CENTER
                    c.font = STRUCK if u in gone else BODY
                row += 1
            ws.column_dimensions[get_column_letter(lc)].width = 5
            ws.column_dimensions[get_column_letter(nc)].width = max_name + 4
        ws.freeze_panes = "A2"

    _summary(wb, state, season)
    out = BytesIO()
    wb.save(out)
    return out.getvalue()


def _split_days(pattern, days):
    """'GG.GFG' -> 'GG. GFG' so each day reads separately."""
    if not days:
        return pattern
    out = ""
    for p, ch in enumerate(pattern):
        if p and days[p] != days[p - 1]:
            out += " "
        out += ch
    return out


def _summary(wb, state, season):
    ws = wb.create_sheet("Recruiter Summary")
    rounds = [(i, r) for i, r in enumerate(state.get("rounds", [])) if r.get("result")]
    headers = ["Name", "Year"]
    for _, r in rounds:
        headers += [f"{r.get('name')} worked", f"{r.get('name')} target", f"{r.get('name')} pattern"]
    headers += ["Season total", "Times floated", "No-shows", "Short shifts", "Positions", "Bump group partners"]
    for c, text in enumerate(headers, start=1):
        cell = ws.cell(row=1, column=c, value=text)
        cell.font, cell.fill, cell.alignment = BOLD, HEADER_FILL, CENTER

    summaries = [season.summarize(i) for i, _ in rounds]
    order = [y["name"] for y in season.settings["years"]]
    recs = sorted(season.recruiters,
                  key=lambda r: (order.index(r["year"]) if r["year"] in order else 99, r["name"]))
    for row, r in enumerate(recs, start=2):
        u = r["username"]
        vals = [r["name"], r["year"]]
        total = floats = noshows = short = 0
        positions = {}
        partners = set()
        for sm in summaries:
            p = next(x for x in sm["people"] if x["username"] == u)
            vals += [p["worked"], p["target"], _split_days(p["pattern"], sm.get("days"))]
            total += p["worked"]
            floats += p["floated"]
            noshows += p["noshows"]
            short += p.get("short_shifts", 0)
            for letter, n in (p.get("positions") or {}).items():
                positions[letter] = positions.get(letter, 0) + n
            partners.update(p["partners"])
        pos_text = " ".join(f"{k}{v}" for k, v in sorted(positions.items()))
        vals += [total, floats, noshows, short, pos_text, ", ".join(sorted(partners))]
        for c, v in enumerate(vals, start=1):
            cell = ws.cell(row=row, column=c, value=v)
            cell.font = BODY
            if c < len(vals):
                cell.alignment = CENTER

    ws.cell(row=len(recs) + 3, column=1,
            value="Pattern key: G = in a bump group, F = floater, N = no-show, . = off, x = unavailable. "
                  "A space separates days.").font = BODY
    ws.freeze_panes = "C2"
    ws.column_dimensions["A"].width = 22
    ws.column_dimensions["B"].width = 12
    for c in range(3, len(headers)):
        ws.column_dimensions[get_column_letter(c)].width = 14
    ws.column_dimensions[get_column_letter(len(headers))].width = 60
