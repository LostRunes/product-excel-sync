"""Plan, apply and verify catalogue updates.

Only MATCHED rows are touched, and only three columns: price, MRP and stock. The original file
is never modified: a copy of the workbook is written, so formatting, column order, other sheets
and every untouched cell stay exactly as they were. After writing, both workbooks are re-read
and compared cell by cell (the "preserve all other fields" check).
"""
from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from openpyxl.comments import Comment
from openpyxl.styles import PatternFill
from openpyxl import Workbook

from .config import Settings
from .io_excel import Table, open_workbook
from .models import CellChange, DataIssue, MatchResult, Status
from .normalize import clean_text, is_blank, to_number

HIGHLIGHT = PatternFill(start_color="FFF2CC", end_color="FFF2CC", fill_type="solid")


class PreserveCheckError(RuntimeError):
    """The written workbook differs from the original outside the planned changes."""


@dataclass
class RowUpdate:
    """One catalogue row that receives updates (from one or more farmer rows)."""
    product_index: int
    sheet_row: int
    results: list[MatchResult]
    product_name: str
    variant: str
    item_code: object
    old_price: float | None
    new_price: float | None
    old_mrp: float | None
    new_mrp: float | None
    old_stock: float | None
    added_stock: float
    new_stock: float | None
    notes: list[str] = field(default_factory=list)


@dataclass
class UpdatePlan:
    rows: list[RowUpdate] = field(default_factory=list)
    changes: list[CellChange] = field(default_factory=list)
    issues: list[DataIssue] = field(default_factory=list)


def _demote(results: list[MatchResult], reason: str) -> None:
    for r in results:
        r.status = Status.REVIEW
        if reason not in r.reasons:
            r.reasons.append(reason)


def _excel_number(value: float, like=None):
    """Write integers as int (55, not 55.0) unless the existing cell holds a float with decimals."""
    if value is None:
        return None
    if float(value).is_integer() and not (isinstance(like, float) and not float(like).is_integer()):
        return int(value)
    return round(float(value), 4)


def plan_updates(results: list[MatchResult], table: Table, settings: Settings, variant_label) -> UpdatePlan:
    """Validate the MATCHED results and turn them into cell changes.

    A result that fails validation is demoted to REVIEW with the reason, so the catalogue row is
    left untouched and a person can decide.
    """
    cols = table.columns
    upd = settings.update
    threshold = upd["placeholder_stock_threshold"]
    stock_mode = upd["stock_mode"]
    plan = UpdatePlan()

    by_row: dict[int, list[MatchResult]] = defaultdict(list)
    for r in results:
        if r.status is Status.MATCHED and r.product_index is not None:
            by_row[r.product_index].append(r)

    for index, group in sorted(by_row.items(), key=lambda kv: kv[0]):
        row = table.df.loc[index]
        sheet_row = int(row["_row"])
        names = ", ".join(f"'{r.farmer.name}' (row {r.farmer.row})" for r in group)

        def issue(severity, message, key=None, value=None):
            plan.issues.append(DataIssue(severity, "update", message, sheet_row, cols.get(key) if key else None, value))

        # --- prices: every farmer row for this product must agree ----------------------------
        sale_values = {r.farmer.sale_price for r in group if r.farmer.sale_price is not None}
        mrp_values = {r.farmer.mrp for r in group if r.farmer.mrp is not None}
        if len(sale_values) > 1 or len(mrp_values) > 1:
            _demote(group, f"conflicting prices for the same catalogue row from farmer rows {names}")
            continue
        new_price = next(iter(sale_values), None)
        new_mrp = next(iter(mrp_values), None)
        notes: list[str] = []
        if new_price == 0:
            issue("warning", f"Sale Price 0 for {names} ignored (existing price kept)", "price", 0)
            notes.append("Sale Price 0 ignored")
            new_price = None
        if new_mrp == 0:
            issue("warning", f"MRP 0 for {names} ignored (existing MRP kept)", "mrp", 0)
            notes.append("MRP 0 ignored")
            new_mrp = None

        old_price_cell, old_mrp_cell, old_stock_cell = row[cols["price"]], row[cols["mrp"]], row[cols["stock"]]
        old_price, old_mrp, old_stock = map(to_number, (old_price_cell, old_mrp_cell, old_stock_cell))
        final_price = new_price if new_price is not None else old_price
        final_mrp = new_mrp if new_mrp is not None else old_mrp
        if final_price is not None and final_mrp is not None and final_price > final_mrp:
            which = "" if (new_price is not None and new_mrp is not None) else " (one value is the existing one)"
            _demote(group, f"Sale Price {final_price:g} would be higher than MRP {final_mrp:g}{which}")
            continue
        if new_price is None:
            notes.append("no Sale Price in farmer file: price kept")
        if new_mrp is None:
            notes.append("no MRP in farmer file: MRP kept")

        # --- stock -----------------------------------------------------------------------
        increments = []
        for r in group:
            inc = r.farmer.pack_count if stock_mode == "packs" else r.farmer.delivered_qty
            if inc is None:
                issue("warning", f"No delivered quantity for '{r.farmer.name}' (row {r.farmer.row}): stock unchanged")
                r.notes.append("no delivered quantity: stock unchanged")
                continue
            increments.append(inc)
        added = float(sum(increments))
        if not math.isclose(added, round(added), abs_tol=1e-9):
            _demote(group, f"stock increase {added:g} is not a whole number of "
                           f"{'packs' if stock_mode == 'packs' else 'units'}")
            continue
        added = float(round(added))
        new_stock = old_stock
        if added:
            if old_stock is None:
                shown = "blank" if is_blank(old_stock_cell) else f"{old_stock_cell!r} (not a number)"
                _demote(group, f"existing stock is {shown}: cannot add the delivery")
                continue
            if old_stock >= threshold:
                notes.append(f"stock {old_stock:,.0f} is an 'unlimited' placeholder: delivery not added")
                issue("info", f"Placeholder stock {old_stock:,.0f} not increased for {names}", "stock", old_stock)
                added = 0.0
            else:
                new_stock = old_stock + added
        for r in group:
            notes.extend(r.notes)
        if len(group) > 1:
            notes.append(f"{len(group)} farmer rows combined: {names}")

        update = RowUpdate(
            product_index=index, sheet_row=sheet_row, results=group,
            product_name=clean_text(row[cols["name"]]), variant=variant_label(index),
            item_code=row[cols["item_code"]] if "item_code" in cols else None,
            old_price=old_price, new_price=final_price, old_mrp=old_mrp, new_mrp=final_mrp,
            old_stock=old_stock, added_stock=added, new_stock=new_stock, notes=notes)
        plan.rows.append(update)

        for key, old_cell, old, new in (("price", old_price_cell, old_price, new_price),
                                        ("mrp", old_mrp_cell, old_mrp, new_mrp),
                                        ("stock", old_stock_cell, old_stock, new_stock if added else None)):
            if new is not None and new != old:
                plan.changes.append(CellChange(index, sheet_row, cols[key], old_cell,
                                               _excel_number(new, old_cell)))
    return plan


def write_updated_workbook(table: Table, plan: UpdatePlan, out_path: Path, highlight: bool = True) -> Path:
    """Copy the catalogue workbook and apply the planned cell changes."""
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if table.fmt == "xlsx":
        wb = open_workbook(table.path)
        ws = wb[table.sheet]
    else:   # legacy .xls or CSV input: rebuild a plain workbook with the same layout
        wb = Workbook()
        ws = wb.active
        ws.title = table.sheet[:31]
        ws.append(table.headers)
        for _, r in table.df.iterrows():
            for j, h in enumerate(table.headers, start=1):
                ws.cell(int(r["_row"]) - table.header_row + 1, j, r[h])

    row_offset = 0 if table.fmt == "xlsx" else table.header_row - 1
    for ch in plan.changes:
        cell = ws.cell(row=ch.sheet_row - row_offset, column=table.col_index[ch.column])
        cell.value = ch.new
        if highlight:
            cell.fill = HIGHLIGHT
            cell.comment = Comment(f"Updated by product-sync: was {ch.old} -> now {ch.new}", "product-sync")
    wb.save(out_path)
    return out_path


def _same(a, b) -> bool:
    if a == b:
        return True
    na, nb = to_number(a), to_number(b)
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and na is not None and nb is not None:
        return math.isclose(na, nb, rel_tol=0, abs_tol=1e-9)
    return False


def verify_preserved(original: Path, updated: Path, table: Table, plan: UpdatePlan) -> int:
    """Compare every cell of every sheet. Returns the number of cells checked.

    Raises PreserveCheckError if any cell outside the planned changes differs, or a planned
    change did not land.
    """
    if table.fmt != "xlsx":
        return 0
    expected = {(table.sheet, ch.sheet_row, table.col_index[ch.column]): ch.new for ch in plan.changes}
    a = open_workbook(original, data_only=False)
    b = open_workbook(updated, data_only=False)
    problems: list[str] = []
    if a.sheetnames != b.sheetnames:
        problems.append(f"sheet list changed: {a.sheetnames} -> {b.sheetnames}")
    checked = 0
    for name in a.sheetnames:
        if name not in b.sheetnames:
            continue
        wa, wb_ = a[name], b[name]
        max_row = max(wa.max_row, wb_.max_row)
        max_col = max(wa.max_column, wb_.max_column)
        for r in range(1, max_row + 1):
            for c in range(1, max_col + 1):
                va = wa.cell(r, c).value
                vb = wb_.cell(r, c).value
                checked += 1
                key = (name, r, c)
                if key in expected:
                    if not _same(vb, expected[key]):
                        problems.append(f"{name}!R{r}C{c}: expected new value {expected[key]!r}, found {vb!r}")
                elif not _same(va, vb):
                    problems.append(f"{name}!R{r}C{c}: changed from {va!r} to {vb!r} but no update was planned")
                if len(problems) > 20:
                    break
    if problems:
        raise PreserveCheckError("Preserve check failed:\n  " + "\n  ".join(problems[:20]))
    return checked
