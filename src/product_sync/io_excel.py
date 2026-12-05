"""Reading spreadsheets robustly.

* Detects the real format from the file's bytes, not its extension: both input ".xls" files are
  really .xlsx (zip) files, which xlrd cannot open and openpyxl refuses by name.
* Finds the header row and maps configured column names to actual headers, ignoring case and
  extra spaces ("Delivered Qnty " == "delivered qnty").
* Keeps the real sheet row number of every record, so updates go to the right cell even when the
  sheet has blank rows.
"""
from __future__ import annotations

import csv
import hashlib
import io
import warnings
from dataclasses import dataclass, field
from pathlib import Path

import openpyxl
import pandas as pd

from .models import DataIssue
from .normalize import clean_text, is_blank

ZIP_MAGIC = b"PK\x03\x04"
OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"   # genuine legacy .xls
HEADER_SEARCH_ROWS = 15


class InputError(ValueError):
    """A problem with an input file that stops the run (missing file, missing columns...)."""


@dataclass
class Table:
    path: Path
    sheet: str
    fmt: str                         # xlsx | xls | csv
    header_row: int                  # sheet row of the header (1-based)
    headers: list[str]               # actual header texts, in column order
    columns: dict[str, str]          # config key -> actual header text
    col_index: dict[str, int]        # actual header text -> 1-based column number
    df: pd.DataFrame                 # one row per data row; column "_row" = sheet row number
    issues: list[DataIssue] = field(default_factory=list)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def detect_format(path: Path) -> str:
    with open(path, "rb") as fh:
        head = fh.read(8)
    if head.startswith(ZIP_MAGIC):
        return "xlsx"
    if head.startswith(OLE_MAGIC):
        return "xls"
    if path.suffix.lower() in (".csv", ".txt"):
        return "csv"
    raise InputError(f"{path.name}: not an Excel (.xlsx/.xls) or CSV file")


def open_workbook(path: Path, **kwargs) -> openpyxl.Workbook:
    """openpyxl.load_workbook that ignores a wrong file extension (passes a file object)."""
    with warnings.catch_warnings():
        # the catalogue uses an Excel extension openpyxl does not model; cell data is unaffected
        warnings.filterwarnings("ignore", message="Unknown extension is not supported")
        warnings.filterwarnings("ignore", message="Data Validation extension is not supported")
        with open(path, "rb") as fh:
            data = io.BytesIO(fh.read())
        return openpyxl.load_workbook(data, **kwargs)


def _norm_header(text) -> str:
    return clean_text(text).lower()


def _grid_from_file(path: Path, fmt: str, sheet: str | None) -> tuple[str, list[list]]:
    """Return (sheet name, rows as lists of values) for any supported format."""
    if fmt == "xlsx":
        wb = open_workbook(path, data_only=True, read_only=True)
        try:
            if sheet is None:
                ws = wb.worksheets[0]
            elif sheet in wb.sheetnames:
                ws = wb[sheet]
            else:
                raise InputError(f"{path.name}: sheet '{sheet}' not found (sheets: {', '.join(wb.sheetnames)})")
            with warnings.catch_warnings():   # read-only sheets are parsed lazily, here
                warnings.filterwarnings("ignore", message="Unknown extension is not supported")
                # read-only mode trusts the file's stored <dimension>; some tools write a stale one
                # and the rows beyond it would be silently lost
                ws.reset_dimensions()
                return ws.title, [list(r) for r in ws.iter_rows(values_only=True)]
        finally:
            wb.close()
    if fmt == "xls":
        try:
            frames = pd.read_excel(path, sheet_name=sheet if sheet is not None else 0, header=None, engine="xlrd")
        except ImportError as exc:
            raise InputError(f"{path.name} is a legacy .xls file: install 'xlrd' to read it, "
                             f"or save it as .xlsx") from exc
        return str(sheet or "Sheet1"), frames.where(frames.notna(), None).values.tolist()
    # csv
    with open(path, newline="", encoding="utf-8-sig") as fh:
        return path.stem, [row for row in csv.reader(fh)]


def read_table(path: str | Path, columns: dict[str, str], required: tuple[str, ...],
               sheet: str | None = None, source: str = "") -> Table:
    """Read a sheet into a DataFrame, locating the header row and the configured columns."""
    path = Path(path)
    if not path.is_file():
        raise InputError(f"Input file not found: {path}")
    fmt = detect_format(path)
    issues: list[DataIssue] = []
    ext = path.suffix.lower()
    if fmt == "xlsx" and ext != ".xlsx":
        issues.append(DataIssue("warning", "file", f"'{path.name}' has extension '{ext}' but is really an "
                                f".xlsx workbook; read it by content, not by extension", column=None))

    sheet_name, grid = _grid_from_file(path, fmt, sheet)
    if not grid:
        raise InputError(f"{path.name}: sheet '{sheet_name}' is empty")

    wanted = {key: _norm_header(name) for key, name in columns.items() if name}
    required_norm = {wanted[k] for k in required if k in wanted}

    header_idx = None
    for i, row in enumerate(grid[:HEADER_SEARCH_ROWS]):
        present = {_norm_header(v) for v in row if not is_blank(v)}
        if required_norm <= present:
            header_idx = i
            break
    if header_idx is None:
        # report against the row that looks most like a header (a title row may sit above it)
        candidates = [r for r in grid[:HEADER_SEARCH_ROWS] if any(not is_blank(v) for v in r)] or [[]]
        first = max(candidates, key=lambda r: len({_norm_header(v) for v in r if not is_blank(v)} & required_norm))
        found = {_norm_header(v) for v in first if not is_blank(v)}
        missing = [columns[k] for k in required if k in wanted and wanted[k] not in found]
        raise InputError(f"{path.name}: required column(s) not found: {', '.join(missing)}. "
                         f"Columns present: {', '.join(clean_text(v) for v in first if not is_blank(v))}. "
                         f"Fix the column names in config/settings.yaml.")

    header_cells = grid[header_idx]
    headers: list[str] = []
    seen: dict[str, int] = {}
    for j, h in enumerate(header_cells):
        name = clean_text(h) if not is_blank(h) else f"_col{j + 1}"
        key = _norm_header(name)
        if key in seen and not name.startswith("_col"):
            seen[key] += 1
            renamed = f"{name} ({seen[key]})"
            severity = "warning" if key in wanted.values() else "info"
            issues.append(DataIssue(severity, source, f"Duplicate column header '{name}' (column {j + 1}): "
                                    f"the first one is used, this one is read as '{renamed}'"))
            name = renamed
        else:
            seen[key] = 1
        headers.append(name)
    norm_to_actual: dict[str, str] = {}
    col_index: dict[str, int] = {}
    for j, h in enumerate(headers):
        if not h.startswith("_col"):
            col_index.setdefault(h, j + 1)
            norm_to_actual.setdefault(_norm_header(h), h)
    mapped = {key: norm_to_actual[n] for key, n in wanted.items() if n in norm_to_actual}
    for key, name in columns.items():
        if name and key not in mapped and key not in required:
            issues.append(DataIssue("info", source, f"optional column '{name}' not found; it is ignored"))

    records = []
    for i, row in enumerate(grid[header_idx + 1:], start=header_idx + 2):
        if all(is_blank(v) for v in row):
            continue
        rec = {h: (row[j] if j < len(row) else None) for j, h in enumerate(headers)}
        rec["_row"] = i
        records.append(rec)
    df = pd.DataFrame.from_records(records, columns=headers + ["_row"])
    if df.empty:
        issues.append(DataIssue("warning", source, f"{path.name}: no data rows under the header"))

    return Table(path=path, sheet=sheet_name, fmt=fmt, header_row=header_idx + 1, headers=headers,
                 columns=mapped, col_index=col_index, df=df, issues=issues)
