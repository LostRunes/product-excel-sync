"""Tests for product_sync.io_excel (reading tables) and product_sync.records (validation, audit)."""
from __future__ import annotations

import openpyxl
import pytest

from conftest import (FARMER_HEADERS, PRODUCT_HEADERS, REAL_FARMER, REAL_PRODUCTS, make_catalogue, product_row,
                      write_xlsx)
from product_sync.config import REQUIRED_FARMER_COLUMNS, REQUIRED_PRODUCT_COLUMNS
from product_sync.io_excel import InputError, detect_format, read_table
from product_sync.records import audit_catalogue, build_farmer_records


# --------------------------------------------------------------------------------------
# read_table on the real files
# --------------------------------------------------------------------------------------

def test_real_products_table(real_products, settings):
    t = real_products
    assert t.fmt == "xlsx"
    assert t.header_row == 1
    assert len(t.df) == 814
    assert t.df["_row"].min() == 2 and t.df["_row"].max() == 815
    assert list(t.df["_row"]) == list(range(2, 816))
    assert set(settings.product_cols) <= set(t.columns)       # every configured column found


def test_real_files_xls_is_really_xlsx(real_products, real_farmer):
    for t, path in ((real_products, REAL_PRODUCTS), (real_farmer, REAL_FARMER)):
        assert detect_format(path) == "xlsx"
        msgs = [i.message for i in t.issues if i.source == "file"]
        assert any("really an .xlsx" in m and ".xls" in m for m in msgs)


def test_real_farmer_table(real_farmer):
    t = real_farmer
    assert len(t.df) == 9
    assert list(t.df["_row"]) == list(range(2, 11))
    assert t.columns["delivered_qty"] == "Delivered Qnty"
    assert t.df.iloc[0][t.columns["name"]] == "Cauliflower, 1 pc"


def test_col_index_is_1_based(real_products):
    first = real_products.headers[0]
    assert real_products.col_index[first] == 1


# --------------------------------------------------------------------------------------
# read_table on synthetic files
# --------------------------------------------------------------------------------------

def read_products(path, settings):
    return read_table(path, settings.product_cols, REQUIRED_PRODUCT_COLUMNS, source="products")


def test_header_not_on_row_1(tmp_path, settings):
    path = write_xlsx(tmp_path / "p.xlsx", [["Catalogue export 2026"], [], PRODUCT_HEADERS,
                                            product_row("Tomato"), product_row("Onion")])
    t = read_products(path, settings)
    assert t.header_row == 3
    assert list(t.df["_row"]) == [4, 5]
    assert list(t.df[t.columns["name"]]) == ["Tomato", "Onion"]


def test_header_matching_ignores_case_and_spaces(tmp_path, settings):
    headers = ["  PRODUCT   name ", "product category", "ORDERED QUANTITY", "Delivered Qnty ", " unit",
               "cost price", "PACK SIZE", "count  of  pack", "sale price", "mrp"]
    path = write_xlsx(tmp_path / "f.xlsx", [headers, ["Palak", "Leafy Vegetables", 1, 1, "Bundle", 1, 1, 1, 29, 30]])
    t = read_table(path, settings.farmer_cols, REQUIRED_FARMER_COLUMNS, source="farmer")
    assert t.columns["name"] == "PRODUCT name"           # actual (cleaned) header text is kept
    assert t.columns["pack_count"] == "count of pack"
    assert t.df.iloc[0][t.columns["name"]] == "Palak"


def test_missing_required_column(tmp_path, settings):
    headers = [h for h in PRODUCT_HEADERS if h != "mrp_price"]
    path = write_xlsx(tmp_path / "p.xlsx", [headers, ["x"] * len(headers)])
    with pytest.raises(InputError) as exc:
        read_products(path, settings)
    msg = str(exc.value)
    assert "mrp_price" in msg
    assert "parent_product_name" in msg          # lists the columns that are present
    assert "settings.yaml" in msg                # tells the user where to fix it
    assert "required column(s) not found: mrp_price." in msg


@pytest.mark.xfail(reason="io_excel.read_table builds the 'missing column' message from the first non-blank "
                          "row; with a title row above the header it reports every required column as missing "
                          "and lists the title as the columns present", strict=True)
def test_missing_required_column_message_with_title_row(tmp_path, settings):
    headers = [h for h in PRODUCT_HEADERS if h != "mrp_price"]
    path = write_xlsx(tmp_path / "p.xlsx", [["Catalogue export 2026"], headers, ["x"] * len(headers)])
    with pytest.raises(InputError) as exc:
        read_products(path, settings)
    assert "required column(s) not found: mrp_price." in str(exc.value)


def test_missing_optional_column_is_info(tmp_path, settings):
    headers = [h for h in PRODUCT_HEADERS if h != "Brand"]
    path = write_xlsx(tmp_path / "p.xlsx", [headers, product_row("Tomato")[:-1]])
    t = read_products(path, settings)
    assert "brand" not in t.columns
    assert any(i.severity == "info" and "Brand" in i.message for i in t.issues)


def test_missing_file(tmp_path, settings):
    with pytest.raises(InputError, match="not found"):
        read_products(tmp_path / "nope.xlsx", settings)


def test_not_an_excel_file(tmp_path, settings):
    path = tmp_path / "p.xlsx"
    path.write_bytes(b"hello world")
    with pytest.raises(InputError, match="not an Excel"):
        read_products(path, settings)


def test_empty_sheet(tmp_path, settings):
    path = tmp_path / "empty.xlsx"
    openpyxl.Workbook().save(path)
    with pytest.raises(InputError):
        read_products(path, settings)


def test_header_only_warns_no_data(tmp_path, settings):
    t = read_products(write_xlsx(tmp_path / "p.xlsx", [PRODUCT_HEADERS]), settings)
    assert t.df.empty
    assert any("no data rows" in i.message for i in t.issues)


def test_blank_rows_skipped_keep_sheet_rows(tmp_path, settings):
    rows = [PRODUCT_HEADERS, product_row("Tomato"), [], [None, "  "], product_row("Onion"), [], product_row("Okra")]
    t = read_products(write_xlsx(tmp_path / "p.xlsx", rows), settings)
    assert list(t.df["_row"]) == [2, 5, 7]
    assert list(t.df[t.columns["name"]]) == ["Tomato", "Onion", "Okra"]


def test_unknown_sheet(tmp_path, settings):
    path = write_xlsx(tmp_path / "p.xlsx", [PRODUCT_HEADERS, product_row("Tomato")])
    with pytest.raises(InputError, match="sheet 'Other' not found"):
        read_table(path, settings.product_cols, REQUIRED_PRODUCT_COLUMNS, sheet="Other")


def test_csv_input(tmp_path, settings):
    path = tmp_path / "p.csv"
    path.write_text(",".join(PRODUCT_HEADERS) + "\n" + ",".join(str(v or "") for v in product_row("Tomato")) + "\n",
                    encoding="utf-8")
    t = read_products(path, settings)
    assert t.fmt == "csv"
    assert list(t.df["_row"]) == [2]


# --------------------------------------------------------------------------------------
# build_farmer_records
# --------------------------------------------------------------------------------------

def farmer_table(tmp_path, settings, rows):
    path = write_xlsx(tmp_path / "farmer.xlsx", [FARMER_HEADERS] + rows)
    return read_table(path, settings.farmer_cols, REQUIRED_FARMER_COLUMNS, source="farmer")


def frow(name="Palak", cat="Leafy Vegetables", ordered=2, delivered=2, unit="Bundle", cost=20, pack=1, count=2,
         sale=29, mrp=30):
    return [name, cat, ordered, delivered, unit, cost, pack, count, sale, mrp]


def test_real_farmer_records(real_farmer, settings):
    records, _ = build_farmer_records(real_farmer, settings)
    by = {r.name: r for r in records}
    assert len(records) == 9 and all(r.usable for r in records)
    cap = by["Yellow Capsicum"]
    assert str(cap.size) == "250 gm" and cap.pack_count == 8 and cap.sale_price == 55 and cap.mrp == 55
    assert str(by["Palak"].size) == "1 Bundle" and by["Palak"].pack_count == 45
    assert str(by["Papaya"].size) == "1 kg"


def test_farmer_blank_name_unusable(tmp_path, settings):
    t = farmer_table(tmp_path, settings, [frow(), frow(name="  ")])
    records, issues = build_farmer_records(t, settings)
    assert [r.usable for r in records] == [True, False]
    assert any(i.severity == "error" and i.row == 3 and "blank" in i.message for i in issues)


def test_farmer_non_numeric_price(tmp_path, settings):
    t = farmer_table(tmp_path, settings, [frow(sale="abc", mrp="₹30")])
    (rec,), issues = build_farmer_records(t, settings)
    assert rec.sale_price is None
    assert rec.mrp == 30
    assert any("Sale Price is not a number" in i.message and i.value == "abc" for i in issues)


def test_farmer_negative_value_treated_missing(tmp_path, settings):
    t = farmer_table(tmp_path, settings, [frow(sale=-5)])
    (rec,), issues = build_farmer_records(t, settings)
    assert rec.sale_price is None
    assert any("negative" in i.message for i in issues)


def test_farmer_count_derived_from_delivered_and_pack_size(tmp_path, settings):
    t = farmer_table(tmp_path, settings, [frow(name="Yellow Capsicum", unit="kg", delivered=2, pack=0.25, count=None)])
    (rec,), issues = build_farmer_records(t, settings)
    assert rec.pack_count == 8
    assert str(rec.size) == "250 gm"
    assert any("Count of Pack missing" in i.message for i in issues)


def test_farmer_pack_size_derived(tmp_path, settings):
    t = farmer_table(tmp_path, settings, [frow(name="Yellow Capsicum", unit="kg", delivered=2, pack=None, count=8)])
    (rec,), issues = build_farmer_records(t, settings)
    assert str(rec.size) == "250 gm"
    assert any("Pack Size missing" in i.message for i in issues)


def test_farmer_delivered_derived(tmp_path, settings):
    t = farmer_table(tmp_path, settings, [frow(unit="kg", delivered=None, pack=0.5, count=4)])
    (rec,), _ = build_farmer_records(t, settings)
    assert rec.delivered_qty == 2


def test_farmer_inconsistent_quantities_warned(tmp_path, settings):
    t = farmer_table(tmp_path, settings, [frow(delivered=10, pack=1, count=2)])
    _, issues = build_farmer_records(t, settings)
    assert any("but Delivered" in i.message for i in issues)


def test_farmer_sale_above_mrp_flagged(tmp_path, settings):
    t = farmer_table(tmp_path, settings, [frow(sale=40, mrp=30)])
    _, issues = build_farmer_records(t, settings)
    assert any(i.severity == "warning" and "higher than MRP" in i.message and i.row == 2 for i in issues)


def test_farmer_unknown_and_blank_unit(tmp_path, settings):
    t = farmer_table(tmp_path, settings, [frow(unit="sack"), frow(unit=None)])
    records, issues = build_farmer_records(t, settings)
    assert all(r.size is None for r in records)
    assert any("Unknown unit 'sack'" in i.message for i in issues)
    assert any("Unit is blank" in i.message for i in issues)


def test_farmer_duplicate_names_info(tmp_path, settings):
    t = farmer_table(tmp_path, settings, [frow(), frow(name="palak ")])
    _, issues = build_farmer_records(t, settings)
    assert any("appears 2 times" in i.message for i in issues)


# --------------------------------------------------------------------------------------
# audit_catalogue
# --------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def real_audit(real_products, settings):
    return audit_catalogue(real_products, settings)


def test_audit_duplicate_product_ids(real_audit):
    dupes = [i for i in real_audit if i.message.startswith("Duplicate product_id")]
    assert len(dupes) == 10
    assert any("'MTg='" in i.message and "rows 25, 35" in i.message for i in dupes)


def test_audit_duplicate_item_code(real_audit):
    dupes = [i for i in real_audit if i.message.startswith("Duplicate item_code")]
    assert len(dupes) == 1
    assert "SUDH1750253007448" in dupes[0].message and "rows 616, 617" in dupes[0].message


def test_audit_blank_brand(real_audit):
    assert [i.row for i in real_audit if i.message == "Brand is blank"] == [307]


def test_audit_unit_with_number(real_audit):
    hits = [i for i in real_audit if "contains a number" in i.message]
    assert [(i.row, i.value) for i in hits] == [(795, "250gm")]


def test_audit_price_above_mrp(real_audit):
    assert sorted(i.row for i in real_audit if "higher than MRP" in i.message) == [520, 776]


def test_audit_placeholder_and_spaces_grouped(real_audit):
    assert any("placeholder" in i.message and "24 row(s)" in i.message for i in real_audit)
    assert any("trailing spaces" in i.message for i in real_audit)


def test_audit_does_not_modify_table(real_products, settings):
    before = real_products.df.copy()
    audit_catalogue(real_products, settings)
    assert real_products.df.equals(before)


def test_audit_synthetic(tmp_path, settings):
    rows = [product_row("Tomato", unit="sack", stock=-1), product_row(None, price="abc"),
            product_row("Onion", pid="X1"), product_row("Okra", pid="X1")]
    issues = audit_catalogue(make_catalogue(tmp_path, settings, rows), settings)
    msgs = [(i.row, i.message) for i in issues]
    assert any(r == 2 and "Unknown unit 'sack'" in m for r, m in msgs)
    assert any(r == 2 and "Negative stock" in m for r, m in msgs)
    assert any(r == 3 and "name is blank" in m for r, m in msgs)
    assert any(r == 3 and "price is blank or not a number" in m for r, m in msgs)
    assert any("Duplicate product_id 'X1' on rows 4, 5" in m for _, m in msgs)


def test_duplicate_headers_renamed_and_reported(tmp_path, settings):
    headers = PRODUCT_HEADERS + ["unit", "Notes", "notes"]
    row = product_row("Tomato", 1, "kg") + ["gm", "a", "b"]
    t = read_products(write_xlsx(tmp_path / "p.xlsx", [headers, row]), settings)
    assert "unit (2)" in t.headers and "notes (2)" in t.headers
    assert t.columns["unit"] == "unit"                       # the first one is used
    assert t.df.iloc[0]["unit"] == "kg" and t.df.iloc[0]["unit (2)"] == "gm"
    dup = [i for i in t.issues if "Duplicate column header" in i.message]
    assert {i.severity for i in dup} == {"warning", "info"}  # required column -> warning
