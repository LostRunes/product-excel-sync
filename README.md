# Product Excel Sync

Updates a product catalogue Excel from a farmer delivery extract:

- **Sale Price** → overwrites `price`
- **MRP** → overwrites `mrp_price`
- **Delivered quantity** → added to `stock` (as sellable packs of the matching pack-size variant)

Products are matched intelligently even when names differ in spelling, wording or word order.
Uncertain matches are flagged for manual review, unknown products are reported separately, and a
cell-by-cell check proves that nothing else in the workbook changed.

**Result on the provided files:** 4 products updated (7 cells), 1 flagged for review
(Rose Apple: no 250 gm variant), 4 reported as new products (Cauliflower, Lettuce, Mint, Beetroot).

## Quick start (Windows)

Double-click **`run.bat`**, or from a terminal:

```bat
run.bat
run.bat --products "Product Details.xlsx" --farmer "Farmer Extract.xlsx" --out output
run.bat --dry-run
```

The outputs go to `output/`:
- `Product Details - Updated.xlsx`: the updated catalogue, with changed cells highlighted
- `Update Report.xlsx`: Summary, Updated, Needs Review, Unmatched (New Products), Data Issues, Match Log
- `run.log`

A sample run is committed in [`output/sample/`](output/sample/).

## Other systems

```bash
python -m venv .venv && .venv/bin/pip install -r requirements.txt
PYTHONPATH=src .venv/bin/python -m product_sync --help
.venv/bin/python -m pytest
```

## Project layout

```
config/settings.yaml     column names, thresholds, stock mode, guards (edit here, not in code)
config/synonyms.yaml     local names and spellings (gobhi -> cauliflower, pudina -> mint, ...)
src/product_sync/
  io_excel.py            read any .xlsx/.xls/.csv by content; find header row; keep sheet row numbers
  records.py             validate farmer rows, audit catalogue data problems
  normalize.py           name aliases, synonyms, units and pack sizes
  matcher.py             fuzzy scoring, guards, pack-size variant, MATCHED/REVIEW/UNMATCHED
  updater.py             validate and apply updates, preserve check
  report.py              Update Report.xlsx
  pipeline.py, cli.py    the run and the command line
tests/                   pytest suite
input_original/          the files as received
```

See **[DOCUMENTATION.md](DOCUMENTATION.md)** for the approach, decisions, the per-row results and
error handling.
