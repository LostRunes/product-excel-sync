"""Write the Update Report workbook.

Sheets: Summary, Updated, Needs Review, Unmatched (New Products), Data Issues, Match Log.
"""
from __future__ import annotations

from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .models import DataIssue, MatchResult, Status

HEADER_FILL = PatternFill(start_color="1F4E78", end_color="1F4E78", fill_type="solid")
HEADER_FONT = Font(bold=True, color="FFFFFF")
STATUS_FILL = {
    "MATCHED": PatternFill(start_color="E2EFDA", end_color="E2EFDA", fill_type="solid"),
    "REVIEW": PatternFill(start_color="FFF2CC", end_color="FFF2CC", fill_type="solid"),
    "UNMATCHED": PatternFill(start_color="FCE4D6", end_color="FCE4D6", fill_type="solid"),
    "SKIPPED": PatternFill(start_color="EDEDED", end_color="EDEDED", fill_type="solid"),
}
MAX_WIDTH = 70


def _num(v):
    if v is None:
        return None
    return int(v) if float(v).is_integer() else round(float(v), 4)


def _sheet(wb: Workbook, title: str, headers: list[str], rows: list[list], status_col: int | None = None,
           empty_note: str = "None"):
    ws = wb.create_sheet(title)
    ws.append(headers)
    for cell in ws[1]:
        cell.fill, cell.font = HEADER_FILL, HEADER_FONT
        cell.alignment = Alignment(vertical="center", wrap_text=True)
    if not rows:
        ws.append([empty_note])
    for r in rows:
        ws.append(r)
        if status_col is not None:
            fill = STATUS_FILL.get(str(r[status_col]))
            if fill:
                for cell in ws[ws.max_row]:
                    cell.fill = fill
    for j, h in enumerate(headers, start=1):
        values = [str(h)] + [str(ws.cell(i, j).value or "") for i in range(2, ws.max_row + 1)]
        width = min(MAX_WIDTH, max(len(line) for v in values for line in v.split("\n")) + 2)
        ws.column_dimensions[get_column_letter(j)].width = max(width, 8)
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(vertical="top", wrap_text=True)
    ws.freeze_panes = "A2"
    if rows:
        ws.auto_filter.ref = ws.dimensions
    return ws


def _ai(result: MatchResult) -> str:
    return result.ai.text() if getattr(result, "ai", None) else ""


def _candidates(result: MatchResult, n: int = 3) -> list[str]:
    out = [f"{c.product_name} [{c.score:.0f}]" + ("" if c.active else " (inactive)") for c in result.candidates[:n]]
    return out + [""] * (n - len(out))


def write_report(path: Path, *, summary: list[tuple[str, object]], results: list[MatchResult], plan,
                 issues: list[DataIssue], farmer_headers: list[str], variant_label) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    wb.remove(wb.active)

    # Summary ------------------------------------------------------------------------------
    ws = _sheet(wb, "Summary", ["Item", "Value"], [[k, v] for k, v in summary])
    for row in ws.iter_rows(min_row=2):
        if row[0].value and str(row[0].value).isupper():
            row[0].font = Font(bold=True)

    # Updated ------------------------------------------------------------------------------
    rows = []
    for u in plan.rows:
        farmer = "; ".join(f"{r.farmer.name} (row {r.farmer.row})" for r in u.results)
        score = max(r.score for r in u.results)
        rows.append([farmer, u.product_name, u.variant, u.sheet_row, u.item_code, round(score),
                     _num(u.old_price), _num(u.new_price), _num(u.old_mrp), _num(u.new_mrp),
                     _num(u.old_stock), _num(u.added_stock), _num(u.new_stock), "\n".join(u.notes)])
    _sheet(wb, "Updated", ["Farmer product", "Matched catalogue product", "Variant", "Catalogue row",
                           "item_code", "Match score", "Old price", "New price", "Old MRP", "New MRP",
                           "Old stock", "Added", "New stock", "Notes"], rows,
           empty_note="No catalogue rows were updated")

    # Needs Review -------------------------------------------------------------------------
    rows = []
    for r in results:
        if r.status is not Status.REVIEW:
            continue
        f = r.farmer
        suggestion = variant_label(r.product_index) if r.product_index is not None else ""
        rows.append([f.row, f.name, f.category, f.unit_raw, str(f.size or ""), _num(f.pack_count),
                     _num(f.delivered_qty), _num(f.sale_price), _num(f.mrp), *_candidates(r), suggestion,
                     "\n".join(r.reasons), "\n".join(r.notes), _ai(r)])
    _sheet(wb, "Needs Review", ["Farmer row", "Farmer product", "Category", "Unit", "Pack size", "Count of Pack",
                                "Delivered", "Sale Price", "MRP", "Candidate 1 [score]", "Candidate 2 [score]",
                                "Candidate 3 [score]", "Suggested variant", "Why it needs review", "Notes",
                                "AI suggestion (advisory)"],
           rows, empty_note="Nothing needs review")

    # Unmatched ----------------------------------------------------------------------------
    rows = []
    for r in results:
        if r.status is not Status.UNMATCHED:
            continue
        raw = [r.farmer.raw.get(h) for h in farmer_headers]
        closest = _candidates(r, 1)[0]
        rows.append([r.farmer.row, *raw, closest, "\n".join(r.reasons), _ai(r)])
    _sheet(wb, "Unmatched (New Products)", ["Farmer row", *farmer_headers, "Closest catalogue name [score]",
                                            "Reason", "AI suggestion (advisory)"], rows,
           empty_note="All farmer products were found")

    # Data Issues --------------------------------------------------------------------------
    order = {"error": 0, "warning": 1, "info": 2}
    rows = [[i.severity.upper(), i.source, i.row, i.column, None if i.value is None else str(i.value), i.message]
            for i in sorted(issues, key=lambda i: (order.get(i.severity, 3), i.source, i.row or 0))]
    _sheet(wb, "Data Issues", ["Severity", "File", "Sheet row", "Column", "Value", "Issue"], rows,
           empty_note="No data issues found")

    # Match Log ----------------------------------------------------------------------------
    rows = []
    for r in results:
        chosen = variant_label(r.product_index) if r.product_index is not None else ""
        rows.append([r.farmer.row, r.farmer.name, r.status.value, round(r.score), *_candidates(r), chosen,
                     "\n".join(r.reasons + r.notes), _ai(r)])
    _sheet(wb, "Match Log", ["Farmer row", "Farmer product", "Result", "Best score", "Candidate 1 [score]",
                             "Candidate 2 [score]", "Candidate 3 [score]", "Chosen variant", "Reasons / notes",
                             "AI suggestion (advisory)"],
           rows, status_col=2)

    wb.save(path)
    return path
