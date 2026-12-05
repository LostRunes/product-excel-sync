"""Tests for product_sync.updater (plan/write/verify), product_sync.pipeline.run and the CLI."""
from __future__ import annotations

import copy
import logging
import shutil

import openpyxl
import pytest

from conftest import (FARMER_HEADERS, REAL_FARMER, REAL_PRODUCTS, farmer, make_catalogue, product_row,
                      write_xlsx)
from product_sync import cli
from product_sync.io_excel import InputError
from product_sync.matcher import Matcher
from product_sync.models import Status
from product_sync.pipeline import AlreadyAppliedError, run
from product_sync.updater import PreserveCheckError, plan_updates, verify_preserved, write_updated_workbook

UPDATED_NAME = "Product Details - Updated.xlsx"


# --------------------------------------------------------------------------------------
# plan_updates on a synthetic catalogue (price 50, MRP 60, stock 10 unless given)
# --------------------------------------------------------------------------------------

ROWS = [product_row("Tomato", 1, "kg"),                         # sheet row 2
        product_row("Onion", 1, "kg"),                          # 3
        product_row("Milk", 1, "ltr", stock=9_999_553),         # 4
        product_row("Okra", 500, "gm")]                         # 5


def plan_for(tmp_path, settings, records, rows=ROWS):
    table = make_catalogue(tmp_path, settings, rows)
    m = Matcher(table, settings)
    results = [m.match(r) for r in records]
    assert all(r.status is Status.MATCHED for r in results), [r.reasons for r in results]
    plan = plan_updates(results, table, settings, lambda i: "label")
    return results, plan, table


def changes(plan):
    return {(c.sheet_row, c.column): (c.old, c.new) for c in plan.changes}


def test_plan_basic(tmp_path, settings):
    results, plan, _ = plan_for(tmp_path, settings, [farmer("Tomato", 1, "kg", count=3, sale=45, mrp=55)])
    assert changes(plan) == {(2, "price"): (50, 45), (2, "mrp_price"): (60, 55), (2, "stock"): (10, 13)}
    assert results[0].status is Status.MATCHED
    (row,) = plan.rows
    assert (row.old_stock, row.added_stock, row.new_stock) == (10, 3, 13)


def test_plan_sale_above_mrp_demoted(tmp_path, settings):
    results, plan, _ = plan_for(tmp_path, settings, [farmer("Tomato", 1, "kg", sale=70, mrp=60)])
    assert results[0].status is Status.REVIEW
    assert any("higher than MRP" in why for why in results[0].reasons)
    assert plan.changes == [] and plan.rows == []


def test_plan_only_sale_above_existing_mrp_demoted(tmp_path, settings):
    results, plan, _ = plan_for(tmp_path, settings, [farmer("Tomato", 1, "kg", sale=65, mrp=None)])
    assert results[0].status is Status.REVIEW
    assert any("higher than MRP 60" in why and "existing" in why for why in results[0].reasons)
    assert plan.changes == []


def test_plan_only_mrp_below_existing_price_demoted(tmp_path, settings):
    results, plan, _ = plan_for(tmp_path, settings, [farmer("Tomato", 1, "kg", sale=None, mrp=40)])
    assert results[0].status is Status.REVIEW
    assert plan.changes == []


def test_plan_conflicting_prices_demoted(tmp_path, settings):
    recs = [farmer("Tomato", 1, "kg", sale=45, mrp=55, index=0, row=2),
            farmer("Tomato", 1, "kg", sale=48, mrp=55, index=1, row=3)]
    results, plan, _ = plan_for(tmp_path, settings, recs)
    assert [r.status for r in results] == [Status.REVIEW, Status.REVIEW]
    assert all(any("conflicting prices" in why for why in r.reasons) for r in results)
    assert plan.changes == []


def test_plan_same_prices_stock_added_up(tmp_path, settings):
    recs = [farmer("Tomato", 1, "kg", count=2, sale=45, mrp=55, index=0, row=2),
            farmer("Tomato", 1, "kg", count=3, sale=45, mrp=55, index=1, row=3)]
    results, plan, _ = plan_for(tmp_path, settings, recs)
    assert all(r.status is Status.MATCHED for r in results)
    assert changes(plan)[(2, "stock")] == (10, 15)
    assert len(plan.rows) == 1
    assert any("2 farmer rows combined" in n for n in plan.rows[0].notes)


def test_plan_missing_sale_price_keeps_price(tmp_path, settings):
    _, plan, _ = plan_for(tmp_path, settings, [farmer("Tomato", 1, "kg", count=1, sale=None, mrp=65)])
    ch = changes(plan)
    assert (2, "price") not in ch
    assert ch[(2, "mrp_price")] == (60, 65)
    assert plan.rows[0].new_price == 50
    assert any("price kept" in n for n in plan.rows[0].notes)


def test_plan_sale_price_zero_ignored(tmp_path, settings):
    _, plan, _ = plan_for(tmp_path, settings, [farmer("Tomato", 1, "kg", count=1, sale=0, mrp=60)])
    assert (2, "price") not in changes(plan)
    assert changes(plan)[(2, "stock")] == (10, 11)
    assert any("Sale Price 0" in i.message for i in plan.issues)


def test_plan_placeholder_stock_not_increased(tmp_path, settings):
    _, plan, _ = plan_for(tmp_path, settings, [farmer("Milk", 1, "ltr", count=5, sale=50, mrp=60)])
    assert (4, "stock") not in changes(plan)
    assert plan.rows[0].added_stock == 0
    assert any("Placeholder stock" in i.message for i in plan.issues)


def test_plan_fractional_pack_count_demoted(tmp_path, settings):
    results, plan, _ = plan_for(tmp_path, settings, [farmer("Tomato", 1, "kg", count=2.5)])
    assert results[0].status is Status.REVIEW
    assert any("not a whole number" in why for why in results[0].reasons)
    assert plan.changes == []


def test_plan_stock_mode_delivered_qty(tmp_path, settings):
    s = copy.deepcopy(settings)
    s.raw["update"]["stock_mode"] = "delivered_qty"
    rec = farmer("Okra", 500, "gm", count=4)          # 4 packs of 500 gm
    rec.delivered_qty = 2                             # farmer file states 2 (kg)
    _, plan, _ = plan_for(tmp_path, s, [rec])
    assert changes(plan)[(5, "stock")] == (10, 12)
    _, plan2, _ = plan_for(tmp_path, settings, [farmer("Okra", 500, "gm", count=4)])
    assert changes(plan2)[(5, "stock")] == (10, 14)   # default 'packs' mode


def test_plan_ignores_non_matched(tmp_path, settings):
    table = make_catalogue(tmp_path, settings, ROWS)
    m = Matcher(table, settings)
    results = [m.match(farmer("Dragon Fruit", 1, "kg"))]
    assert plan_updates(results, table, settings, lambda i: "").changes == []


# --------------------------------------------------------------------------------------
# Real run: pipeline, write + preserve check
# --------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def real_run(settings, tmp_path_factory):
    out = tmp_path_factory.mktemp("out")
    return run(settings, REAL_PRODUCTS, REAL_FARMER, out), out


EXPECTED_CHANGES = {
    (89, "stock"): (990, 1035),
    (517, "price"): (69, 55), (517, "mrp_price"): (70, 55), (517, "stock"): (0, 8),
    (522, "stock"): (3, 8),
    (527, "price"): (25, 21), (527, "stock"): (1, 5),
}


def test_real_run_counts(real_run):
    result, _ = real_run
    assert result.counts == {"MATCHED": 4, "REVIEW": 1, "UNMATCHED": 4, "SKIPPED": 0}


def test_real_run_planned_changes(real_run):
    result, _ = real_run
    assert changes(result.plan) == EXPECTED_CHANGES


def test_real_run_output_cells(real_run, settings):
    result, _ = real_run
    ws = openpyxl.load_workbook(result.updated_path).worksheets[0]
    header = [c.value for c in ws[1]]
    for (row, col), (_, new) in EXPECTED_CHANGES.items():
        assert ws.cell(row, header.index(col) + 1).value == new


def test_real_run_preserve_check_passed(real_run):
    result, _ = real_run
    assert result.cells_checked > 814 * 10


def test_real_run_report_sheets(real_run):
    result, _ = real_run
    wb = openpyxl.load_workbook(result.report_path)
    assert wb.sheetnames == ["Summary", "Updated", "Needs Review", "Unmatched (New Products)", "Data Issues",
                             "Match Log"]
    assert wb["Updated"].max_row - 1 == 4
    assert wb["Match Log"].max_row - 1 == 9


def test_real_run_original_untouched(real_run):
    ws = openpyxl.load_workbook(REAL_PRODUCTS.open("rb")).worksheets[0]
    header = [c.value for c in ws[1]]
    assert ws.cell(89, header.index("stock") + 1).value == 990


def tampered_copy(result, tmp_path, row, col_name, value):
    path = tmp_path / "tampered.xlsx"
    shutil.copy(result.updated_path, path)
    wb = openpyxl.load_workbook(path)
    ws = wb.worksheets[0]
    header = [c.value for c in ws[1]]
    ws.cell(row, header.index(col_name) + 1).value = value
    wb.save(path)
    return path


def test_verify_preserved_detects_unplanned_change(real_run, settings, tmp_path):
    from product_sync.config import REQUIRED_PRODUCT_COLUMNS
    from product_sync.io_excel import read_table
    result, _ = real_run
    table = read_table(REAL_PRODUCTS, settings.product_cols, REQUIRED_PRODUCT_COLUMNS)
    assert verify_preserved(REAL_PRODUCTS, result.updated_path, table, result.plan) > 0
    bad = tampered_copy(result, tmp_path, 100, "parent_product_name", "Tampered")
    with pytest.raises(PreserveCheckError, match="no update was planned"):
        verify_preserved(REAL_PRODUCTS, bad, table, result.plan)


def test_verify_preserved_detects_missing_planned_change(real_run, settings, tmp_path):
    from product_sync.config import REQUIRED_PRODUCT_COLUMNS
    from product_sync.io_excel import read_table
    result, _ = real_run
    table = read_table(REAL_PRODUCTS, settings.product_cols, REQUIRED_PRODUCT_COLUMNS)
    bad = tampered_copy(result, tmp_path, 89, "stock", 990)
    with pytest.raises(PreserveCheckError, match="expected new value"):
        verify_preserved(REAL_PRODUCTS, bad, table, result.plan)


def test_write_without_highlight(real_run, settings, tmp_path):
    from product_sync.config import REQUIRED_PRODUCT_COLUMNS
    from product_sync.io_excel import read_table
    result, _ = real_run
    table = read_table(REAL_PRODUCTS, settings.product_cols, REQUIRED_PRODUCT_COLUMNS)
    out = write_updated_workbook(table, result.plan, tmp_path / "plain.xlsx", highlight=False)
    ws = openpyxl.load_workbook(out).worksheets[0]
    header = [c.value for c in ws[1]]
    cell = ws.cell(89, header.index("stock") + 1)
    assert cell.value == 1035 and cell.comment is None
    verify_preserved(REAL_PRODUCTS, out, table, result.plan)


# --------------------------------------------------------------------------------------
# Double-apply guard and dry run
# --------------------------------------------------------------------------------------

def test_double_apply_guard_and_force(settings, tmp_path):
    out = tmp_path / "out"
    first = run(settings, REAL_PRODUCTS, REAL_FARMER, out)
    again = tmp_path / "again.xlsx"                  # same bytes as the first run's output
    shutil.copy(first.updated_path, again)
    with pytest.raises(AlreadyAppliedError):
        run(settings, again, REAL_FARMER, out)
    second = run(settings, again, REAL_FARMER, out, force=True)
    assert changes(second.plan)[(89, "stock")] == (1035, 1080)


def test_original_input_can_be_rerun(settings, tmp_path):
    out = tmp_path / "out"
    run(settings, REAL_PRODUCTS, REAL_FARMER, out)
    run(settings, REAL_PRODUCTS, REAL_FARMER, out)      # original file again: not a double apply


def test_dry_run_writes_no_catalogue(settings, tmp_path):
    result = run(settings, REAL_PRODUCTS, REAL_FARMER, tmp_path, dry_run=True)
    assert result.updated_path is None
    assert not (tmp_path / UPDATED_NAME).exists()
    assert not (tmp_path / ".ledger.json").exists()
    assert result.report_path.is_file()
    assert result.counts["MATCHED"] == 4
    assert len(result.plan.changes) == 7


def test_run_missing_file_raises(settings, tmp_path):
    with pytest.raises(InputError):
        run(settings, tmp_path / "missing.xlsx", REAL_FARMER, tmp_path / "out")


# --------------------------------------------------------------------------------------
# CLI exit codes
# --------------------------------------------------------------------------------------

@pytest.fixture
def close_log_handlers():
    yield
    root = logging.getLogger("product_sync")
    for h in list(root.handlers):
        h.close()
        root.removeHandler(h)


def cli_args(products, farmer_path, out, *extra):
    return ["--products", str(products), "--farmer", str(farmer_path), "--out", str(out), "-q", *extra]


def test_cli_ok(tmp_path, close_log_handlers):
    out = tmp_path / "out"
    assert cli.main(cli_args(REAL_PRODUCTS, REAL_FARMER, out)) == cli.EXIT_OK
    assert (out / UPDATED_NAME).is_file()
    assert (out / "run.log").is_file()


def test_cli_dry_run(tmp_path, close_log_handlers):
    out = tmp_path / "out"
    assert cli.main(cli_args(REAL_PRODUCTS, REAL_FARMER, out, "--dry-run")) == cli.EXIT_OK
    assert not (out / UPDATED_NAME).exists()


def test_cli_missing_file(tmp_path, close_log_handlers):
    assert cli.main(cli_args(tmp_path / "missing.xlsx", REAL_FARMER, tmp_path / "out")) == cli.EXIT_INPUT == 1


def test_cli_missing_column(tmp_path, close_log_handlers):
    headers = [h for h in FARMER_HEADERS if h != "Sale Price"]
    bad = write_xlsx(tmp_path / "farmer.xlsx", [headers, ["Palak", "Leafy Vegetables", 1, 1, "Bundle", 1, 1, 1, 30]])
    assert cli.main(cli_args(REAL_PRODUCTS, bad, tmp_path / "out")) == 1


def test_cli_already_applied(tmp_path, close_log_handlers):
    out = tmp_path / "out"
    assert cli.main(cli_args(REAL_PRODUCTS, REAL_FARMER, out)) == 0
    again = tmp_path / "again.xlsx"
    shutil.copy(out / UPDATED_NAME, again)
    assert cli.main(cli_args(again, REAL_FARMER, out)) == cli.EXIT_ALREADY_APPLIED == 2
    assert cli.main(cli_args(again, REAL_FARMER, out, "--force")) == 0


def test_cli_bad_config(tmp_path, close_log_handlers):
    cfg = tmp_path / "settings.yaml"
    cfg.write_text("paths: [", encoding="utf-8")
    assert cli.main(["--config", str(cfg)]) == 1


@pytest.mark.xfail(reason="pipeline.run writes the updated workbook over its own input when --products is the "
                          "previous output in the same --out folder (with --force); the input is lost and "
                          "verify_preserved then compares the file with itself", strict=True)
def test_force_on_own_output_in_place_does_not_overwrite_input(settings, tmp_path):
    from product_sync.io_excel import sha256
    out = tmp_path / "out"
    first = run(settings, REAL_PRODUCTS, REAL_FARMER, out)
    before = sha256(first.updated_path)
    try:
        run(settings, first.updated_path, REAL_FARMER, out, force=True)
    except (InputError, ValueError, RuntimeError):
        return                                        # refusing is an acceptable fix
    assert sha256(first.updated_path) == before
