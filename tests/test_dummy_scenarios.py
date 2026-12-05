"""End-to-end checks on the messy dummy data from examples/make_dummy_data.py.

Every farmer row there is a trap (misspelling, Hindi name, ambiguous name, bad price, odd unit,
duplicate delivery...) with the outcome a careful person would choose. The tool must agree on
every row, and a catalogue with completely different column names must work with only a
settings file.
"""
from __future__ import annotations

import sys
from pathlib import Path

import openpyxl
import pytest

from product_sync import cli
from product_sync.config import load_settings
from product_sync.matcher import _same_word, pair_score
from product_sync.pipeline import run

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "examples"))
import make_dummy_data as dummy  # noqa: E402


@pytest.fixture(scope="module")
def dummy_run(tmp_path_factory):
    folder = dummy.main(tmp_path_factory.mktemp("dummy"))
    result = run(load_settings(), folder / "catalogue.xlsx", folder / "farmer_extract.xlsx", folder / "out")
    return folder, result


def _item_code(result, match):
    for u in result.plan.rows:
        if match in u.results:
            return u.item_code
    return None


@pytest.mark.parametrize("name", list(dummy.EXPECTED))
def test_every_dummy_row_gets_the_expected_outcome(dummy_run, name):
    _, result = dummy_run
    match = next(r for r in result.results if r.farmer.name == name)
    status, code = dummy.EXPECTED[name]
    assert match.status.value == status, f"{name}: {match.reasons}"
    if code:
        assert _item_code(result, match) == code


def test_dummy_counts(dummy_run):
    _, result = dummy_run
    assert result.counts == dummy.EXPECTED_COUNTS


def test_dummy_values(dummy_run):
    folder, result = dummy_run
    ws = openpyxl.load_workbook(result.updated_path)["Catalogue"]
    rows = {ws.cell(r, 4).value: [ws.cell(r, c).value for c in (5, 6, 7)] for r in range(4, ws.max_row + 1)}
    assert rows["T-1000"] == [72, 80, 10]          # 5 + 3 (Tomatos) + 2 (Tomato): two deliveries added up
    assert rows["T-500"] == [38, 45, 14]           # 10 + 4 packs of 500 gm
    assert rows["GC-100"] == [10, 12, 13]          # chilly ~ chilli, 5 packs of 100 gm
    assert rows["EGG-12"] == [140, 150, 6]         # 2 dozen = 2 packs of 12
    assert rows["CUC-1"] == [50, 60, 8]            # blank Sale Price: old price kept
    assert rows["MILK-1000"] == [88, 90, 9999100]  # placeholder stock not increased
    assert rows["BG-1"] == [40, 45, 4]             # conflicting Lauki / Bottle Gourd prices: untouched
    assert rows["POM-1000"] == [170, 180, 2]       # Sale Price > MRP: untouched


def test_dummy_other_sheets_and_layout_survive(dummy_run):
    _, result = dummy_run
    wb = openpyxl.load_workbook(result.updated_path)
    assert wb.sheetnames == ["Catalogue", "Notes"]
    assert wb["Notes"]["A1"].value == "This sheet must survive untouched"
    assert wb["Catalogue"]["A1"].value == "Sudh Desi product export (dummy data)"
    assert result.cells_checked > 0


def test_custom_layout_needs_only_a_settings_file(tmp_path):
    folder = dummy.main(tmp_path)
    assert cli.main(["--config", str(folder / "settings_custom.yaml"), "-q"]) == 0
    ws = openpyxl.load_workbook(folder / "output" / "Catalogue - Updated.xlsx").active
    values = {ws.cell(r, 1).value: [ws.cell(r, c).value for c in (4, 5, 6)] for r in range(2, ws.max_row + 1)}
    assert values["SKU-1"] == [70, 80, 8]     # Tamatar: synonyms still apply with a custom settings file
    assert values["SKU-2"] == [33, 40, 25]    # Aloo
    assert values["SKU-3"] == [14, 20, 60]    # Dhania


def test_custom_settings_inherit_defaults(tmp_path):
    folder = dummy.main(tmp_path)
    s = load_settings(folder / "settings_custom.yaml")
    assert s.product_cols["name"] == "Item Name"
    assert "variant_name" in s.product_cols and "product_id" not in s.product_cols   # replaced, not merged
    assert "natural" in s.matching["noise_words"]                                     # inherited
    assert s.matching["category_guard"]["enabled"] is False                           # overridden
    assert s.synonyms.get("potato") == ["aloo", "alu"]                                # default synonyms
    assert s.base_dir == folder.resolve()


@pytest.mark.parametrize("a, b, same", [("chilly", "chilli", True), ("capsicum", "capsicun", True),
                                        ("mango", "manga", False), ("tomato", "potato", False),
                                        ("carrot", "parrot", False)])
def test_same_word_spelling_slips(a, b, same):
    assert _same_word(a, b) is same


@pytest.mark.parametrize("farmer, catalogue", [("tomato", "potato"), ("avarekai", "red flat bean avarai"),
                                               ("avarekai", "avarai")])
def test_look_alike_words_never_auto_match(farmer, catalogue):
    assert pair_score(farmer, catalogue) < 90
