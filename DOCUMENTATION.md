# Product Excel Sync: documentation

Automated update of the product catalogue (`Product Details XL`) from a farmer delivery extract
(`Farmer Extract XL`), with intelligent product matching, manual-review flags and reports.

## 1. Problem and inputs

| File | Sheet | Rows | Used columns |
|---|---|---|---|
| Product Excel (catalogue) | `Products` | 814 | `parent_product_name`, `child_product_name`, `price`, `mrp_price`, `stock`, `quantity`, `unit`, `Category`, `Brand` |
| Farmer Extract | `Product Orders` | 9 | `Product name`, `Product Category`, `Delivered Qnty`, `Unit`, `Pack Size`, `Count of Pack`, `Sale Price`, `MRP` |

Rules: **Sale Price** overwrites `price`, **MRP** overwrites `mrp_price`, the **delivered quantity** is
added to `stock`. Every other field must stay unchanged.

**Data problems found and handled** (all listed in the report's *Data Issues* sheet):
- Both `.xls` files are really `.xlsx` files with the wrong extension (`xlrd` fails, and openpyxl
  refuses them by name). The tool detects the format from the file's bytes.
- One product has several rows: one per pack size (*Yellow Capsicum* has 250 gm and 500 gm rows).
  Sizes in `child_product_name` are mostly Hindi words ("ढाई सौ ग्राम") or ranges ("450-550 gm"), so
  the size is read from `quantity` + `unit`.
- `product_id` is not unique (10 duplicated values) and `item_code` has a duplicate, so neither is
  used as a key. Rows are addressed by their real sheet row number (the sheet also has trailing
  blank rows, so DataFrame positions would be off).
- A `unit` value `250gm` (number inside the unit), a blank `Brand`, 2 rows where the existing price
  is already higher than the MRP, 71 names with stray spaces, and 24 "unlimited" placeholder stocks
  (e.g. 9,999,553 for milk).
- 374 rows are in Category `Not Used` (inactive). They can still be matched, but are never updated
  automatically.

## 2. Approach

```
read both files -> validate & audit -> normalise names -> score candidates -> guards
   -> pick the pack-size variant -> decide (MATCHED / REVIEW / UNMATCHED)
   -> validate values -> write a copy of the workbook -> verify every cell -> report
```

**Normalising names.** Lower-case; drop bracket text (`(For Curry)`, `(Beetroot)`), the
"- Natural / - Organic" suffix, pack text (`1 pc`), punctuation and noise words (natural, desi,
fresh...); singularise (bananas → banana, leaves → leaf); split on `/` into aliases
(*Palak / Spinach* → `palak`, `spinach`); map local names through `config/synonyms.yaml`
(gobhi → cauliflower, pudina → mint, chukandar → beetroot...).

**Scoring** (0–100, per alias pair, best pair wins):
- `token_sort_ratio` (rapidfuzz): tolerant of word order and spelling slips.
- *Containment*: if every word of one name is in the other ("beetroot" in "beetroot ooty"), the
  score is 100 − 12 per extra word. One extra word gives 88: close, but **review, not auto-update**,
  because the extra word may change the product (raw banana ≠ banana).
- *Distinctive-word rule*: names that share only generic words (`leaf`, `green`, colours...) are
  capped at 60. This stops *Mint Leaves* matching *Mango Leaves*.

**Guards against false positives.** A fresh-produce farmer row (Vegetables, Fruits, Leafy
Vegetables, Salads) may only match catalogue rows in produce categories, and never a product
whose name contains words like *drink, kanji, soap, oil, pickle, papad*. Brackets are treated as
descriptors, so *Kanji Traditional Drink (Beetroot)* is a drink, not beetroot. Active products win
ties against inactive (`Not Used`) duplicates.

**Choosing the variant.** The farmer's pack (`Pack Size` + `Unit`, e.g. 0.25 kg) is converted to
a base unit (gm, ml, piece, bundle) and compared with each variant of the best product. An
approximate match is allowed for items sold per piece with a weight range: *Papaya* is sold as
"1 Piece (950–1050 gm)", which equals the farmer's 1 kg pack within 10%.

**Decision.**

| Condition | Result |
|---|---|
| score ≥ 90, at least 8 points ahead of the next active product, active product, exactly one matching variant | **MATCHED**: updated |
| score 70–89, or a close runner-up, or inactive product, or no / several matching variants, or an unknown unit | **REVIEW**: not changed; top 3 candidates and the reason are reported |
| no product scores 70+ after the guards | **UNMATCHED**: reported as a new / additional product |

**Validation before writing** (a failing match is moved to REVIEW, never written):
Sale Price > MRP (also checked against the existing MRP when only one price is given), two farmer
rows with different prices for the same product, a fractional number of packs, a blank or
non-numeric existing stock. A missing or zero price keeps the existing value. Placeholder stocks
(≥ 9,000,000) are never increased.

**Preserving all other fields.** The original file is never modified. The tool copies the
workbook, changes only the planned cells, then re-opens the original and the output and compares
**every cell of every sheet** (11,452 cells here). Any unplanned difference stops the run with an
error.

## 3. Key decisions

1. **Stock is added in packs** (`Count of Pack`), not in raw delivered kilograms. Catalogue stock
   counts sellable units of one variant: 2 kg of yellow capsicum in 0.25 kg packs is **8** packs of
   the 250 gm variant, not "2". Where pack size is 1 piece/bundle both readings agree. The other
   reading is one setting away: `update.stock_mode: delivered_qty` (or `--stock-mode delivered_qty`).
2. **Uncertain matches are never auto-updated.** A wrong price on a live store is worse than a
   short review list.
3. **Rows are addressed by sheet row, not `product_id`** (duplicates).
4. **Output is a new file**, and a run ledger (input hashes) refuses to apply the same farmer file
   to its own output twice, which would add the stock twice (`--force` overrides).

## 4. Results on the provided files

| Farmer row | Result | Catalogue row (variant) | Change | Reason |
|---|---|---|---|---|
| Palak | ✅ MATCHED | 89: Palak / Spinach – Natural (1 Bundle) | price 29, MRP 30 (unchanged); stock 990 + 45 = 1035 | exact alias `palak`; not Baby/Malbar Spinach |
| Yellow Capsicum | ✅ MATCHED | 517: Yellow Capsicum – Natural (**250 gm**) | price 69 → 55, MRP 70 → 55, stock 0 + 8 = 8 | pack size 0.25 kg picks the 250 gm row, not 500 gm; Red Capsicum scores only 74 |
| Raw Banana | ✅ MATCHED | 527: Raw Banana (For Curry) – Natural (1 Piece) | price 25 → 21, MRP 25, stock 1 + 4 = 5 | not Nendran / Rajapuri banana or Banana Flower |
| Papaya | ✅ MATCHED | 522: Papaya (1 Piece, 950–1050 gm) | price 55, MRP 55 (unchanged); stock 3 + 5 = 8 | 1 kg pack ≈ one 950–1050 gm piece (noted in the report) |
| Rose Apple | ⚠️ REVIEW | Rose Apple/Panneer – Natural | none | product found, but the catalogue has only 500 gm and 1 kg variants, no 250 gm |
| Beetroot Ooty | ❌ UNMATCHED | none | none | the only "beetroot" is *Kanji Drink (Beetroot)*, a drink; a naive fuzzy match would pick it |
| Cauliflower, 1 pc | ❌ UNMATCHED | none | none | not in the catalogue |
| Lettuce Green | ❌ UNMATCHED | none | none | not in the catalogue (shares only "green") |
| Mint Leaves | ❌ UNMATCHED | none | none | not in the catalogue (Mango Leaves shares only "leaf") |

**4 updated (7 cells), 1 for review, 4 new products.**

## 5. Outputs (`output/`)

- **`Product Details - Updated.xlsx`**: the catalogue with the same layout; changed cells are
  highlighted in light yellow with a comment "was X → now Y".
- **`Update Report.xlsx`**:
  - *Summary*: counts, input file hashes, settings used, preserve-check result
  - *Updated*: old/new price, MRP and stock per catalogue row
  - *Needs Review*: top 3 candidates with scores and the reason
  - *Unmatched (New Products)*: all farmer fields, ready to add as new products
  - *Data Issues*: every inconsistency found
  - *Match Log*: the decision for every farmer row
- **`run.log`**: console log of the run.

A sample of these outputs is in [`output/sample/`](output/sample/).

## 6. Tools

Python 3.10+, **pandas** (tables), **openpyxl** (read and write Excel while keeping formatting),
**rapidfuzz** (fuzzy string matching), **PyYAML** (configuration), **pytest** (tests).
Built with the help of an AI coding assistant (Claude Code), which was used for writing code,
reviewing it and generating tests; the matching rules and results were checked against the data
by hand.

## 7. How to run

**Windows, one click:** double-click `run.bat` (first run creates a virtual environment and installs
the requirements). It uses the file paths in `config/settings.yaml`.

**Any OS:**
```bash
python -m venv .venv
.venv/bin/pip install -r requirements.txt          # Windows: .venv\Scripts\pip ...
PYTHONPATH=src python -m product_sync                                # paths from settings.yaml
PYTHONPATH=src python -m product_sync --products "new catalogue.xlsx" --farmer "today.xlsx" --out output
PYTHONPATH=src python -m product_sync --dry-run      # match and report only
```
(`pip install -e .` installs a `product-sync` command instead of setting `PYTHONPATH`.)

Options: `--config`, `--synonyms`, `--stock-mode packs|delivered_qty`, `--dry-run`, `--force`,
`--no-highlight`, `-q`. Exit codes: 0 ok, 1 input/config error, 2 already applied, 3 preserve check
failed, 4 unexpected error (details in `output/run.log`).

**Tests:** `python -m pytest`

**Reusing it next week (no code changes):**
- a new farmer file → pass it with `--farmer` (or change `paths.farmer`)
- different column names → edit `products.columns` / `farmer.columns` in `config/settings.yaml`
- a new local name or spelling → add it to `config/synonyms.yaml`
- stricter or looser matching → `matching.auto_match_score`, `review_score`, `min_gap`

## 8. Error handling

| Situation | Behaviour |
|---|---|
| Missing file, wrong sheet, required column missing | stops with a clear message listing the columns found |
| Wrong extension / legacy `.xls` / CSV | detected from content; `.xls` needs `xlrd`, CSV supported |
| Header not on the first row, different case/spaces in headers | header row is searched for; names compared case- and space-insensitively |
| Blank product name | row skipped and reported |
| Non-numeric, negative or blank numbers (`"abc"`, `-5`, `₹55`, `1,200`) | parsed where possible, otherwise treated as missing and reported |
| Missing Pack Size / Count of Pack / Delivered | derived from the other two when possible |
| Pack Size × Count ≠ Delivered, delivered > ordered | reported as a warning |
| Sale Price > MRP, conflicting duplicate rows, fractional packs | moved to review, not written |
| Unknown unit | the size cannot be compared, so the row goes to review |
| Output file open in Excel | clear "close the file" message |
| Same farmer file applied twice | refused unless `--force` |

## 9. Limitations and next steps

- Matching quality depends on the synonym list for local names; reviewer decisions could be fed
  back automatically (an "approved matches" file that is checked before fuzzy matching).
- An optional LLM step could rank candidates for REVIEW rows only, keeping the default run
  deterministic and free of API keys.
- New products from the *Unmatched* sheet could be appended to the catalogue in the same format
  once a person fills in category, brand and item code.
- Scheduling (Task Scheduler / cron) or a Google Sheets / n8n integration would remove the manual
  run entirely.
