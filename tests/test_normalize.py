"""Tests for product_sync.normalize: names -> aliases, units -> sizes, robust numbers."""
from __future__ import annotations

import math

import numpy as np
import pytest

from product_sync.normalize import (Normalizer, Size, clean_text, is_blank, make_size, parse_unit,
                                    singularize, size_from_text, to_number)


@pytest.fixture(scope="module")
def norm(settings):
    return Normalizer(settings.matching["noise_words"], settings.synonyms)


# --------------------------------------------------------------------------------------
# Normalizer.aliases
# --------------------------------------------------------------------------------------

@pytest.mark.parametrize("name, expected", [
    ("Palak / Spinach - Natural", ["palak", "spinach", "palak spinach"]),   # halves + joined form
    ("Onion - Red", ["onion red"]),                                        # non-noise suffix kept
    ("Kanji Traditional Drink (Beetroot) - Natural (25 rs refund on glass jar return)", ["kanji drink"]),
    ("Cauliflower, 1 pc", ["cauliflower"]),
    ("Yellow Capsicum - Natural", ["yellow capsicum"]),
    ("  YELLOW   capsicum  ", ["yellow capsicum"]),
    ("Capsicum Yellow", ["capsicum yellow"]),
    ("Raw Banana (For Curry) - Natural", ["raw banana"]),
    ("Mint Leaves", ["mint leaf"]),
    ("Tomato 500 gm", ["tomato"]),
    ("Buffalo Milk Paneer -Traditional", ["buffalo milk paneer"]),
    ("Semi-Skimmed Milk", ["semi skimmed milk"]),           # in-word hyphen is not a suffix dash
    ("Papaya | Fresh", ["papaya"]),                          # text after '|' dropped
    ("Tomato – Natural", ["tomato"]),                        # en dash treated like '-'
])
def test_aliases(norm, name, expected):
    assert norm.aliases(name) == expected


@pytest.mark.parametrize("name, expected", [
    ("Phool Gobhi", ["cauliflower"]),
    ("Gobhi", ["cauliflower"]),
    ("Patta Gobhi", ["cabbage"]),             # longest synonym phrase wins over 'gobhi'
    ("Pudina", ["mint"]),
    ("Beet Root", ["beetroot"]),
    ("Kacha Kela", ["raw banana"]),
    ("Shimla Mirch", ["capsicum"]),
    ("Papita - Natural", ["papaya"]),
])
def test_aliases_synonyms(norm, name, expected):
    assert norm.aliases(name) == expected


def test_synonym_is_whole_word_only(norm):
    # 'beet' is a synonym of beetroot, but must not rewrite the word 'beetroot' itself
    assert norm.aliases("Beetroot") == ["beetroot"]
    assert norm.aliases("Beet") == ["beetroot"]


@pytest.mark.parametrize("name", ["", "   ", None, float("nan")])
def test_aliases_blank(norm, name):
    assert norm.aliases(name) == []


def test_aliases_only_noise_keeps_words(norm):
    assert norm.aliases("Natural") == ["natural"]
    assert norm.aliases("Fresh Organic") == ["fresh organic"]


def test_normalizer_without_config():
    n = Normalizer()
    assert n.aliases("Fresh Tomatoes - Natural") == ["fresh tomato natural"]   # nothing is noise


@pytest.mark.xfail(reason="when both '/' halves map to the same canonical, the joined alias becomes "
                          "'lady finger lady finger'", strict=True)
def test_aliases_slash_halves_same_synonym(norm):
    assert norm.aliases("Bhindi / Okra") == ["lady finger"]


def test_full_keeps_bracket_text(norm):
    assert set(norm.full("Kanji Traditional Drink (Beetroot)").split()) == {"kanji", "traditional", "drink", "beetroot"}


def test_clean_text_and_is_blank():
    assert clean_text("  a\t b  ") == "a b"
    assert clean_text(None) == ""
    assert is_blank(None) and is_blank(" ") and is_blank(float("nan"))
    assert not is_blank(0) and not is_blank("x")


# --------------------------------------------------------------------------------------
# singularize
# --------------------------------------------------------------------------------------

@pytest.mark.parametrize("word, expected", [
    ("apples", "apple"), ("leaves", "leaf"), ("tomatoes", "tomato"), ("potatoes", "potato"),
    ("chillies", "chilli"), ("berries", "berry"), ("peas", "peas"), ("citrus", "citrus"),
    ("glass", "glass"), ("bus", "bus"), ("gm", "gm"), ("tomato", "tomato"), ("oats", "oats"),
    ("पालक", "पालक"),
])
def test_singularize(word, expected):
    assert singularize(word) == expected


@pytest.mark.xfail(reason="singularize only strips a trailing 's': '-es' plurals become 'radishe', 'peache'",
                   strict=True)
@pytest.mark.parametrize("word, expected", [("radishes", "radish"), ("peaches", "peach")])
def test_singularize_es_plurals(word, expected):
    assert singularize(word) == expected


# --------------------------------------------------------------------------------------
# parse_unit
# --------------------------------------------------------------------------------------

@pytest.mark.parametrize("raw, canonical, embedded", [
    ("Kg", "kg", None), (" gms ", "gm", None), ("g", "gm", None), ("Grams", "gm", None),
    ("ML", "ml", None), ("Litre", "ltr", None), ("l", "ltr", None),
    ("Piece", "piece", None), ("pcs.", "piece", None), ("Nos", "piece", None),
    ("Bundle", "bundle", None), ("bunch", "bundle", None), ("Dozen", "dozen", None),
    ("Punnet", "punnet", None),
    ("250gm", "gm", 250.0), ("250 gm", "gm", 250.0), ("1.5kg", "kg", 1.5),
])
def test_parse_unit_known(raw, canonical, embedded):
    p = parse_unit(raw)
    assert p.known
    assert p.canonical == canonical
    assert p.embedded_number == embedded


@pytest.mark.parametrize("raw", ["xyz", "packet", "250", "", "   ", None, float("nan")])
def test_parse_unit_unknown_or_blank(raw):
    p = parse_unit(raw)
    assert not p.known
    assert p.canonical is None


# --------------------------------------------------------------------------------------
# make_size
# --------------------------------------------------------------------------------------

@pytest.mark.parametrize("qty, unit, family, value", [
    (250, "gm", "mass", 250), (1, "kg", "mass", 1000), ("0.5", "Kg", "mass", 500),
    (0.25, "kg", "mass", 250), (500, "ml", "volume", 500), (1, "ltr", "volume", 1000),
    (3, "Piece", "piece", 3), (1, "dozen", "piece", 12), (2, "bundle", "bundle", 2),
    (1, "Punnet", "punnet", 1),
    (250, "250gm", "mass", 250),    # quantity repeats the number in the unit
    (1, "250gm", "mass", 250),
    (None, "250gm", "mass", 250),
    (2, "250gm", "mass", 500),      # 2 x 250 gm
])
def test_make_size(qty, unit, family, value):
    assert make_size(qty, unit) == Size(family, value)


def test_make_size_cross_unit_equality():
    assert make_size(1, "kg") == make_size(1000, "gm")
    assert make_size(1, "ltr") == make_size(1000, "ml")
    assert make_size(1, "kg") != make_size(1000, "ml")       # different families


@pytest.mark.parametrize("qty, unit", [
    (0, "kg"), (-1, "kg"), ("-5", "gm"), ("abc", "kg"), (None, "kg"), (float("nan"), "kg"),
    (True, "kg"), (1, "xyz"), (1, ""), (1, None), (0, "250gm"),
])
def test_make_size_invalid(qty, unit):
    assert make_size(qty, unit) is None


def test_size_str():
    assert str(Size("mass", 1000)) == "1 kg"
    assert str(Size("mass", 250)) == "250 gm"
    assert str(Size("volume", 1500)) == "1.5 ltr"
    assert str(Size("piece", 3)) == "3 Piece"
    assert str(Size("bundle", 1)) == "1 Bundle"


# --------------------------------------------------------------------------------------
# size_from_text
# --------------------------------------------------------------------------------------

@pytest.mark.parametrize("text, expected", [
    ("950 - 1050 gm", Size("mass", 1000)),
    ("1 Piece (950 - 1050 gm)", Size("mass", 1000)),
    ("950–1050 gm", Size("mass", 1000)),
    ("2 to 3 kg", Size("mass", 2500)),
    ("1 kg", Size("mass", 1000)),
    ("1kg", Size("mass", 1000)),
    ("250 gm (ढाई सौ ग्राम)", Size("mass", 250)),
    ("500ml", Size("volume", 500)),
    ("1.5 l", Size("volume", 1500)),
])
def test_size_from_text(text, expected):
    assert size_from_text(text) == expected


@pytest.mark.parametrize("text", ["", None, "abc", "1 Piece", "एक", "-"])
def test_size_from_text_none(text):
    assert size_from_text(text) is None


@pytest.mark.xfail(reason="size_from_text regex knows 'l'/'ltr' but not 'litre'/'liter'", strict=True)
def test_size_from_text_litre_word():
    assert size_from_text("1 litre") == Size("volume", 1000)


# --------------------------------------------------------------------------------------
# to_number
# --------------------------------------------------------------------------------------

@pytest.mark.parametrize("value, expected", [
    (55, 55.0), (55.5, 55.5), ("55", 55.0), (" 55.0 ", 55.0), ("₹55", 55.0), ("₹ 55", 55.0),
    ("Rs. 55", 55.0), ("INR 55", 55.0), ("55 rs", 55.0), ("55/-", 55.0), ("1,200", 1200.0), ("-3", -3.0), (0, 0.0),
    (np.int64(5), 5.0), (np.float64(2.5), 2.5),
])
def test_to_number(value, expected):
    assert to_number(value) == expected


@pytest.mark.parametrize("value", [None, "", "  ", float("nan"), np.nan, math.inf, "inf", "nan",
                                   True, False, "abc", "-"])
def test_to_number_none(value):
    assert to_number(value) is None


# --------------------------------------------------------------------------------------
# Size.close_to
# --------------------------------------------------------------------------------------

def test_close_to():
    kg = Size("mass", 1000)
    assert kg.close_to(Size("mass", 1000))
    assert not kg.close_to(Size("mass", 999))                  # default tolerance 0
    assert kg.close_to(Size("mass", 950), 0.10)
    assert kg.close_to(Size("mass", 1100), 0.10)              # 10% of the larger value
    assert not kg.close_to(Size("mass", 800), 0.10)
    assert not kg.close_to(Size("volume", 1000), 0.5)         # family must agree
    assert not kg.close_to(None, 1.0)
    assert Size("piece", 1).close_to(Size("piece", 1), 1e-9)


# --------------------------------------------------------------------------------------
# Behaviour added after code review
# --------------------------------------------------------------------------------------

@pytest.mark.parametrize("name, expected", [
    ("Onion - Red (1 kg)", ["onion red"]),           # non-noise suffix kept, pack text dropped
    ("Yellow Capsicum - Natural", ["yellow capsicum"]),
    ("मेथी", ["मेथी"]),                                # Devanagari vowel signs survive
    ("Lady's Finger", ["lady finger"]),               # apostrophe dropped, synonym canonical
    ("Ladies Finger", ["lady finger"]),
])
def test_aliases_review_changes(norm, name, expected):
    assert norm.aliases(name) == expected


def test_aliases_slash_joined_form_contains_halves(norm):
    out = norm.aliases("Bhindi / Okra")
    assert out[0] == "lady finger"


@pytest.mark.parametrize("value, expected", [("Rs 55", 55.0), ("55 Rs.", 55.0), ("₹55/-", 55.0),
                                             ("55/=", 55.0), ("1.200,50", None)])
def test_to_number_trailing_currency(value, expected):
    assert to_number(value) == expected
