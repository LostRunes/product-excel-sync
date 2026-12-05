"""Turn raw tables into validated records, and audit the catalogue for data problems.

Nothing here changes data: problems are recorded as DataIssue entries for the report.
"""
from __future__ import annotations

from collections import Counter

from .config import Settings
from .io_excel import Table
from .models import DataIssue, FarmerRecord
from .normalize import clean_text, is_blank, make_size, parse_unit, to_number

CONSISTENCY_TOLERANCE = 0.02


def _cell(row, table: Table, key: str):
    col = table.columns.get(key)
    return row[col] if col is not None else None


def build_farmer_records(table: Table, settings: Settings) -> tuple[list[FarmerRecord], list[DataIssue]]:
    issues: list[DataIssue] = []
    records: list[FarmerRecord] = []
    names = Counter()

    for idx, row in table.df.iterrows():
        sheet_row = int(row["_row"])
        raw = {h: row[h] for h in table.headers if h in row and not h.startswith("_col")}

        def issue(severity, message, key=None, value=None):
            col = table.columns.get(key) if key else None
            issues.append(DataIssue(severity, "farmer", message, sheet_row, col, value))

        name = clean_text(_cell(row, table, "name"))
        category = clean_text(_cell(row, table, "category"))
        unit_raw = clean_text(_cell(row, table, "unit"))
        rec = FarmerRecord(index=int(idx), row=sheet_row, raw=raw, name=name, category=category,
                           unit_raw=unit_raw, size=None, pack_count=None, delivered_qty=None,
                           sale_price=None, mrp=None)
        records.append(rec)

        if not name:
            rec.usable = False
            issue("error", "Product name is blank: row skipped", "name")
            continue
        names[name.lower()] += 1

        # numbers ---------------------------------------------------------------
        def number(key, label):
            value = _cell(row, table, key)
            num = to_number(value)
            if num is None and not is_blank(value):
                issue("warning", f"{label} is not a number: {value!r} (treated as missing)", key, value)
            elif num is not None and num < 0:
                issue("warning", f"{label} is negative ({num:g}) (treated as missing)", key, value)
                num = None
            return num

        rec.sale_price = number("sale_price", "Sale Price")
        rec.mrp = number("mrp", "MRP")
        rec.delivered_qty = number("delivered_qty", "Delivered quantity")
        rec.pack_count = number("pack_count", "Count of Pack")
        pack_size = number("pack_size", "Pack Size")
        ordered = number("ordered_qty", "Ordered quantity") if "ordered_qty" in table.columns else None

        if rec.sale_price is None:
            issue("warning", "Sale Price missing: existing price will be kept", "sale_price")
        if rec.mrp is None:
            issue("warning", "MRP missing: existing MRP will be kept", "mrp")

        # fill gaps between delivered = pack size x count ------------------------
        if pack_size in (None, 0) and rec.delivered_qty and rec.pack_count:
            pack_size = rec.delivered_qty / rec.pack_count
            rec.notes.append(f"Pack Size derived as Delivered / Count = {pack_size:g}")
            issue("info", f"Pack Size missing: derived {pack_size:g} from Delivered / Count of Pack", "pack_size")
        if rec.pack_count is None and rec.delivered_qty is not None and pack_size:
            rec.pack_count = rec.delivered_qty / pack_size
            rec.notes.append(f"Count of Pack derived as Delivered / Pack Size = {rec.pack_count:g}")
            issue("info", f"Count of Pack missing: derived {rec.pack_count:g} from Delivered / Pack Size",
                  "pack_count")
        if rec.pack_count is not None and not float(rec.pack_count).is_integer():
            issue("warning", f"Count of Pack {rec.pack_count:g} is not a whole number of packs "
                  f"(the row will need review)", "pack_count")
        if rec.pack_count is None and rec.delivered_qty is None:
            issue("warning", "No usable Delivered quantity or Count of Pack: stock will not be updated",
                  "delivered_qty")
        if rec.delivered_qty is None and rec.pack_count is not None and pack_size:
            rec.delivered_qty = rec.pack_count * pack_size
            issue("info", f"Delivered quantity missing: derived {rec.delivered_qty:g} from Pack Size x Count",
                  "delivered_qty")
        if (pack_size and rec.pack_count is not None and rec.delivered_qty is not None
                and abs(pack_size * rec.pack_count - rec.delivered_qty) > CONSISTENCY_TOLERANCE * max(rec.delivered_qty, 1)):
            issue("warning", f"Pack Size x Count of Pack = {pack_size * rec.pack_count:g} but Delivered = "
                  f"{rec.delivered_qty:g}", "delivered_qty")
        if ordered is not None and rec.delivered_qty is not None and rec.delivered_qty > ordered:
            issue("info", f"Delivered ({rec.delivered_qty:g}) is more than ordered ({ordered:g})", "delivered_qty")
        if rec.sale_price is not None and rec.mrp is not None and rec.sale_price > rec.mrp:
            issue("warning", f"Sale Price {rec.sale_price:g} is higher than MRP {rec.mrp:g}", "sale_price")

        # size of one pack --------------------------------------------------------
        unit = parse_unit(unit_raw)
        if not unit_raw:
            issue("warning", "Unit is blank: pack size cannot be compared", "unit")
        elif not unit.known:
            issue("warning", f"Unknown unit {unit_raw!r}: pack size cannot be compared", "unit", unit_raw)
        rec.size = make_size(pack_size if pack_size else 1, unit_raw) if unit.known else None
        if pack_size is None and unit.known:
            rec.notes.append("Pack Size missing: assumed 1 " + unit_raw)

    for name, count in names.items():
        if count > 1:
            issues.append(DataIssue("info", "farmer", f"Product '{name}' appears {count} times in the farmer "
                                    f"extract; deliveries are added up, prices must agree"))
    return records, issues


def audit_catalogue(table: Table, settings: Settings) -> list[DataIssue]:
    """Report (never fix) data problems in the catalogue."""
    df, cols = table.df, table.columns
    issues: list[DataIssue] = []
    threshold = settings.update["placeholder_stock_threshold"]

    def add(severity, message, row=None, key=None, value=None):
        issues.append(DataIssue(severity, "products", message, row, cols.get(key) if key else None, value))

    for key in ("product_id", "item_code"):
        if key not in cols:
            continue
        values = df[cols[key]].map(lambda v: clean_text(v))
        dupes = values[(values != "") & values.duplicated(keep=False)]
        for value, group in dupes.groupby(dupes):
            rows = ", ".join(str(int(r)) for r in df.loc[group.index, "_row"])
            add("warning", f"Duplicate {cols[key]} '{value}' on rows {rows}: not used as a unique key",
                None, key, value)

    grouped: dict[tuple[str, str | None], list[int]] = {}   # (message, key) -> rows

    for _, row in df.iterrows():
        r = int(row["_row"])
        name_raw = row[cols["name"]]
        if is_blank(name_raw):
            add("warning", "Product name is blank (row can never be matched)", r, "name")
        elif isinstance(name_raw, str) and name_raw != clean_text(name_raw):
            grouped.setdefault(("Product name has extra/trailing spaces (ignored when matching)", "name"), []).append(r)
        for key in ("brand", "category"):
            if key in cols and is_blank(row[cols[key]]):
                add("info", f"{cols[key]} is blank", r, key)
        unit_raw = row[cols["unit"]]
        unit = parse_unit(unit_raw)
        if not unit.known:
            add("warning", f"Unknown unit {unit_raw!r}: this row's pack size cannot be compared", r, "unit", unit_raw)
        elif unit.embedded_number is not None:
            add("info", f"Unit {unit_raw!r} contains a number; read as quantity {unit.embedded_number:g} "
                f"{unit.canonical}", r, "unit", unit_raw)
        price, mrp, stock = (to_number(row[cols[k]]) for k in ("price", "mrp", "stock"))
        for key, val in (("price", price), ("mrp", mrp), ("stock", stock)):
            if val is None:
                add("warning", f"{cols[key]} is blank or not a number", r, key, row[cols[key]])
        if price is not None and mrp is not None and price > mrp:
            add("warning", f"Existing price {price:g} is higher than MRP {mrp:g}", r, "price", price)
        if stock is not None and stock >= threshold:
            grouped.setdefault((f"Stock is an 'unlimited' placeholder (>= {threshold:,}); never added to",
                                "stock"), []).append(r)
        elif stock is not None and stock < 0:
            add("warning", f"Negative stock {stock:g}", r, "stock", stock)

    for (message, key), rows in grouped.items():
        shown = ", ".join(map(str, rows[:30])) + (" ..." if len(rows) > 30 else "")
        add("info", f"{message}: {len(rows)} row(s): {shown}", None, key)
    return issues
