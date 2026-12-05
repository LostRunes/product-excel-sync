"""Tests for product_sync.matcher: scoring properties, real end-to-end run, synthetic catalogues."""
from __future__ import annotations

import copy

import pytest

from conftest import farmer, make_catalogue, product_row
from product_sync.matcher import Matcher, pair_score
from product_sync.models import Status
from product_sync.records import build_farmer_records

GENERIC = frozenset({"leaf", "green", "red", "yellow", "white", "black", "small", "big", "bunch"})


# --------------------------------------------------------------------------------------
# pair_score
# --------------------------------------------------------------------------------------

def score(a, b):
    return pair_score(a, b, 12, GENERIC, 60)


@pytest.mark.parametrize("a", ["tomato", "yellow capsicum", "raw banana", "x"])
def test_identical_is_100(a):
    assert score(a, a) == 100


def test_blank_is_zero():
    assert score("", "tomato") == 0
    assert score("tomato", "") == 0


def test_word_order_ignored():
    assert score("capsicum yellow", "yellow capsicum") == 100


@pytest.mark.parametrize("a, b", [("yelow capsicum", "yellow capsicum"), ("tomatto", "tomato"),
                                  ("papya", "papaya")])
def test_spelling_slips_score_high(a, b):
    assert score(a, b) >= 90


@pytest.mark.xfail(reason="one-letter substitution in an 8-letter word: fuzz.ratio('capsicun','capsicum')=87.5 "
                          "< TOKEN_MATCH 88, so the words are 'different' and the no-shared-word cap forces 60",
                   strict=True)
@pytest.mark.parametrize("a, b", [("yellow capsicun", "yellow capsicum"), ("capsicun", "capsicum")])
def test_single_letter_substitution_scores_high(a, b):
    assert score(a, b) >= 90


def test_symmetric():
    for a, b in [("beetroot ooty", "beetroot"), ("mint leaf", "mango leaf"), ("yelow capsicum", "yellow capsicum")]:
        assert score(a, b) == score(b, a)


def test_extra_word_penalty():
    assert score("beetroot ooty", "beetroot") == 88
    assert score("beetroot ooty hill", "beetroot") == 76
    assert pair_score("beetroot ooty", "beetroot", extra_word_penalty=5) == 95


@pytest.mark.parametrize("a, b", [("mint leaf", "mango leaf"), ("lettuce green", "green grape"),
                                  ("red chilli", "red cabbage")])
def test_generic_only_overlap_capped(a, b):
    assert score(a, b) <= 60


def test_generic_cap_configurable():
    assert pair_score("mint leaf", "mango leaf", 12, GENERIC, 40) <= 40
    # without generic words 'leaf' counts as shared distinctive word: no cap
    assert pair_score("mint leaf", "mint leaves x", 12, frozenset(), 60) > 60


def test_unrelated_names_score_low():
    assert score("cauliflower", "banana flower") < 70
    assert score("papaya", "potato") < 70


# --------------------------------------------------------------------------------------
# End-to-end on the real input files
# --------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def real_results(settings, real_products, real_farmer):
    records, _ = build_farmer_records(real_farmer, settings)
    matcher = Matcher(real_products, settings)
    return matcher, {r.farmer.name: r for r in matcher.match_all(records)}


def test_real_all_rows_matched_or_classified(real_results):
    _, res = real_results
    assert len(res) == 9


@pytest.mark.parametrize("name, sheet_row", [
    ("Palak", 89), ("Yellow Capsicum", 517), ("Raw Banana", 527), ("Papaya", 522)])
def test_real_matched(real_results, name, sheet_row):
    matcher, res = real_results
    r = res[name]
    assert r.status is Status.MATCHED, r.reasons
    assert r.product_index is not None
    assert matcher.variant(r.product_index).sheet_row == sheet_row
    assert r.reasons == []


def test_real_palak_bundle_variant(real_results):
    matcher, res = real_results
    assert "Bundle" in matcher.variant(res["Palak"].product_index).label


def test_real_yellow_capsicum_250gm(real_results):
    matcher, res = real_results
    v = matcher.variant(res["Yellow Capsicum"].product_index)
    assert v.label.startswith("250 gm")


def test_real_papaya_approximate_note(real_results):
    _, res = real_results
    assert any("approximately" in n for n in res["Papaya"].notes)
    assert not any("approximately" in n for n in res["Palak"].notes)


def test_real_rose_apple_review_no_250gm(real_results):
    _, res = real_results
    r = res["Rose Apple"]
    assert r.status is Status.REVIEW
    assert r.product_index is None
    assert r.best.score >= 90
    assert any("no 250 gm variant" in why for why in r.reasons)


@pytest.mark.parametrize("name", ["Cauliflower, 1 pc", "Lettuce Green", "Mint Leaves", "Beetroot Ooty"])
def test_real_unmatched(real_results, name):
    _, res = real_results
    r = res[name]
    assert r.status is Status.UNMATCHED
    assert r.product_index is None
    assert r.score < 70
    assert r.reasons


def test_real_beetroot_mentions_kanji_drink(real_results):
    _, res = real_results
    text = " ".join(res["Beetroot Ooty"].reasons)
    assert "descriptor" in text and "Kanji" in text


def test_real_status_counts(real_results):
    _, res = real_results
    counts = {s: sum(r.status is s for r in res.values()) for s in Status}
    assert counts == {Status.MATCHED: 4, Status.REVIEW: 1, Status.UNMATCHED: 4, Status.SKIPPED: 0}


# --------------------------------------------------------------------------------------
# Synthetic catalogues
# --------------------------------------------------------------------------------------

BASE_ROWS = [
    product_row("Yellow Capsicum - Natural", 250, "gm"),
    product_row("Yellow Capsicum - Natural", 500, "gm"),
    product_row("Red Capsicum", 250, "gm"),
    product_row("Potato", 1, "kg"),
    product_row("Onion", 1, "kg"),
]


def matcher_for(tmp_path, settings, rows):
    return Matcher(make_catalogue(tmp_path, settings, rows), settings)


def chosen_row(m, result):
    return m.variant(result.product_index).sheet_row if result.product_index is not None else None


def test_synthetic_exact_name(tmp_path, settings):
    m = matcher_for(tmp_path, settings, BASE_ROWS)
    r = m.match(farmer("Yellow Capsicum", 0.25, "kg"))
    assert r.status is Status.MATCHED, r.reasons
    assert chosen_row(m, r) == 2          # 250 gm variant, sheet row 2


def test_synthetic_misspelled_name(tmp_path, settings):
    m = matcher_for(tmp_path, settings, BASE_ROWS)
    r = m.match(farmer("Yelow Capsicum", 500, "gm"))
    assert r.status is Status.MATCHED, r.reasons
    assert r.best.product_name == "Yellow Capsicum - Natural"
    assert chosen_row(m, r) == 3


def test_synthetic_reordered_name(tmp_path, settings):
    m = matcher_for(tmp_path, settings, BASE_ROWS)
    r = m.match(farmer("Capsicum Yellow", 250, "gm"))
    assert r.status is Status.MATCHED, r.reasons
    assert r.best.score == 100
    assert chosen_row(m, r) == 2


def test_synthetic_synonym_name(tmp_path, settings):
    m = matcher_for(tmp_path, settings, BASE_ROWS)
    r = m.match(farmer("Aloo", 1, "kg"))
    assert r.status is Status.MATCHED, r.reasons
    assert r.best.product_name == "Potato"


def test_synthetic_pack_size_matches_two_variants(tmp_path, settings):
    rows = [product_row("Tomato", 500, "gm"), product_row("Tomato", 0.5, "kg"), product_row("Onion")]
    m = matcher_for(tmp_path, settings, rows)
    r = m.match(farmer("Tomato", 500, "gm"))
    assert r.status is Status.REVIEW
    assert r.product_index is None
    assert any("2 catalogue variants" in why for why in r.reasons)


def test_synthetic_no_matching_variant(tmp_path, settings):
    m = matcher_for(tmp_path, settings, BASE_ROWS)
    r = m.match(farmer("Potato", 5, "kg"))
    assert r.status is Status.REVIEW
    assert any("no 5 kg variant" in why for why in r.reasons)


def test_synthetic_approx_size_from_variant_name(tmp_path, settings):
    rows = [product_row("Melon", 1, "Piece", variant="950 - 1050 gm"), product_row("Onion")]
    m = matcher_for(tmp_path, settings, rows)
    r = m.match(farmer("Melon", 1, "kg"))
    assert r.status is Status.MATCHED, r.reasons
    assert any("approximately" in n for n in r.notes)


def test_synthetic_approx_size_disabled(tmp_path, settings):
    s = copy.deepcopy(settings)
    s.raw["matching"]["allow_approx_size"] = False
    rows = [product_row("Melon", 1, "Piece", variant="950 - 1050 gm"), product_row("Onion")]
    m = Matcher(make_catalogue(tmp_path, s, rows), s)
    r = m.match(farmer("Melon", 1, "kg"))
    assert r.status is Status.REVIEW


def test_synthetic_inactive_product(tmp_path, settings):
    rows = [product_row("Okra", 250, "gm", category="Not Used", brand="Not Used Brand"), product_row("Onion")]
    m = matcher_for(tmp_path, settings, rows)
    r = m.match(farmer("Okra", 250, "gm"))
    assert r.status is Status.REVIEW
    assert not r.best.active
    assert any("inactive" in why for why in r.reasons)


def test_synthetic_inactive_variant_of_active_product(tmp_path, settings):
    rows = [product_row("Carrot", 1, "kg"), product_row("Carrot", 500, "gm", brand="Not Used Brand"),
            product_row("Onion")]
    m = matcher_for(tmp_path, settings, rows)
    r = m.match(farmer("Carrot", 500, "gm"))
    assert r.status is Status.REVIEW
    assert any("variant" in why and "inactive" in why for why in r.reasons)
    assert m.match(farmer("Carrot", 1, "kg")).status is Status.MATCHED


def test_synthetic_active_preferred_over_inactive_duplicate(tmp_path, settings):
    rows = [product_row("Tomato (Old)", 1, "kg", category="Not Used"), product_row("Tomato - Natural", 1, "kg")]
    m = matcher_for(tmp_path, settings, rows)
    r = m.match(farmer("Tomato", 1, "kg"))
    assert r.best.product_name == "Tomato - Natural"
    assert r.status is Status.MATCHED, r.reasons    # inactive runner-up does not count for the gap


def test_category_guard_blocks_other_category(tmp_path, settings):
    rows = [product_row("Beetroot", 1, "kg", category="Groceries"), product_row("Onion")]
    m = matcher_for(tmp_path, settings, rows)
    r = m.match(farmer("Beetroot", 1, "kg", category="Vegetables"))
    assert r.status is Status.UNMATCHED
    assert r.candidates == []
    assert any("excluded" in why and "Groceries" in why for why in r.reasons)


@pytest.mark.parametrize("product", ["Beetroot Soap", "Beetroot Drink", "Beetroot Juice - Natural",
                                     "Beetroot Powder"])
def test_category_guard_blocks_non_produce_words(tmp_path, settings, product):
    rows = [product_row(product, 1, "kg"), product_row("Onion")]
    m = matcher_for(tmp_path, settings, rows)
    r = m.match(farmer("Beetroot", 1, "kg", category="Vegetables"))
    assert r.status is Status.UNMATCHED
    assert all(c.product_name != product for c in r.candidates)


def test_category_guard_not_applied_to_other_farmer_categories(tmp_path, settings):
    rows = [product_row("Beetroot Juice", 1, "ltr", category="Beverages"), product_row("Onion")]
    m = matcher_for(tmp_path, settings, rows)
    r = m.match(farmer("Beetroot Juice", 1, "ltr", category="Beverages"))
    assert r.status is Status.MATCHED, r.reasons


def test_category_guard_allows_word_in_farmer_name(tmp_path, settings):
    rows = [product_row("Beetroot Juice", 1, "ltr"), product_row("Onion")]
    m = matcher_for(tmp_path, settings, rows)
    r = m.match(farmer("Beetroot Juice", 1, "ltr", category="Vegetables"))
    assert r.status is Status.MATCHED, r.reasons


def test_category_guard_disabled(tmp_path, settings):
    s = copy.deepcopy(settings)
    s.raw["matching"]["category_guard"]["enabled"] = False
    rows = [product_row("Beetroot", 1, "kg", category="Groceries"), product_row("Onion")]
    m = Matcher(make_catalogue(tmp_path, s, rows), s)
    assert m.match(farmer("Beetroot", 1, "kg")).status is Status.MATCHED


def test_two_near_identical_products_review(tmp_path, settings):
    rows = [product_row("Tomato - Natural", 1, "kg"), product_row("Tomato (Desi)", 1, "kg"), product_row("Onion")]
    m = matcher_for(tmp_path, settings, rows)
    r = m.match(farmer("Tomato", 1, "kg"))
    assert r.status is Status.REVIEW
    assert any("too close" in why for why in r.reasons)
    assert {c.product_name for c in r.candidates[:2]} == {"Tomato - Natural", "Tomato (Desi)"}


def test_unknown_farmer_unit_review(tmp_path, settings):
    m = matcher_for(tmp_path, settings, BASE_ROWS)
    rec = farmer("Potato", 1, "sack")
    assert rec.size is None
    r = m.match(rec)
    assert r.status is Status.REVIEW
    assert r.product_index is None
    assert any("unknown" in why for why in r.reasons)


def test_extra_word_goes_to_review_not_auto(tmp_path, settings):
    m = matcher_for(tmp_path, settings, BASE_ROWS)
    r = m.match(farmer("Potato Ooty", 1, "kg"))
    assert r.status is Status.REVIEW
    assert r.best.score == 88
    assert any("below the auto-update threshold" in why for why in r.reasons)


def test_unrelated_name_unmatched(tmp_path, settings):
    m = matcher_for(tmp_path, settings, BASE_ROWS)
    r = m.match(farmer("Dragon Fruit", 1, "kg", category="Fruits"))
    assert r.status is Status.UNMATCHED
    assert r.product_index is None


def test_unusable_record_skipped(tmp_path, settings):
    m = matcher_for(tmp_path, settings, BASE_ROWS)
    rec = farmer("", 1, "kg")
    rec.usable = False
    assert m.match(rec).status is Status.SKIPPED


def test_variants_grouped_by_parent_name(tmp_path, settings):
    m = matcher_for(tmp_path, settings, BASE_ROWS + [product_row("  yellow capsicum - natural ", 1, "kg")])
    product = m.products["yellow capsicum - natural"]
    assert [v.sheet_row for v in product.rows] == [2, 3, 7]


def test_candidates_limited_to_top_n(tmp_path, settings):
    rows = [product_row(n) for n in ("Tomato", "Tomato Desi", "Tomato Cherry", "Tomato Green", "Tomato Hybrid")]
    m = matcher_for(tmp_path, settings, rows)
    r = m.match(farmer("Tomato", 1, "kg"))
    assert len(r.candidates) == settings.matching["top_candidates"]
    assert r.candidates[0].score >= r.candidates[1].score >= r.candidates[2].score


# --------------------------------------------------------------------------------------
# Behaviour added after code review
# --------------------------------------------------------------------------------------

COLOURS = frozenset({"red", "green", "yellow"})


def test_containment_is_exact_penalty():
    # token_sort_ratio would give ~92 here; containment now fixes the score at 100 - 12 * extra
    assert score("tomato", "tomato x") == 88
    assert score("tomato", "tomato x y") == 76


def test_conflicting_colours_capped():
    assert pair_score("green apple", "red apple", 12, frozenset(), 60, COLOURS, 80) <= 80
    assert pair_score("green apple", "red apple", 12, frozenset(), 60, COLOURS, 70) <= 70
    assert pair_score("red apple", "red apple", 12, frozenset(), 60, COLOURS, 80) == 100
    assert pair_score("apple", "red apple", 12, frozenset(), 60, COLOURS, 80) == 88   # one side has no colour


def test_conflicting_colour_products_not_auto(tmp_path, settings):
    m = matcher_for(tmp_path, settings, [product_row("Red Capsicum", 250, "gm"), product_row("Onion")])
    r = m.match(farmer("Yellow Capsicum", 250, "gm"))
    assert r.status is not Status.MATCHED
    assert r.score <= settings.matching["conflict_cap"]


def test_blocked_words_apply_to_every_farmer_category(tmp_path, settings):
    m = matcher_for(tmp_path, settings, [product_row("Beetroot Soap", 1, "Piece", category="Beverages"),
                                         product_row("Onion")])
    r = m.match(farmer("Beetroot", 1, "Piece", category="Beverages"))
    assert r.status is Status.UNMATCHED
    assert all(c.product_name != "Beetroot Soap" for c in r.candidates)
