"""Text and unit normalisation.

Product names in the two files differ in case, spacing, punctuation, word order, suffixes
("- Natural", "(Desi)") and local names. This module turns a raw name into one or more
comparable *aliases*, and turns (quantity, unit) pairs into comparable sizes.
"""
from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass
from typing import Iterable

# --------------------------------------------------------------------------------------
# Text
# --------------------------------------------------------------------------------------

_DASHES = dict.fromkeys(map(ord, "‐‑‒–—―−"), "-")
_BRACKETS = re.compile(r"\([^)]*\)|\[[^\]]*\]|\{[^}]*\}")
# a dash with a space on at least one side separates the name from a descriptive suffix:
# "Yellow Capsicum - Natural", "Buffalo Milk Paneer -Traditional", "Soap- For a ..."
_SUFFIX_DASH = re.compile(r"\s+-|-\s+")
_PACK_TEXT = re.compile(
    r"\b\d+(?:\.\d+)?\s*(?:pc|pcs|piece|pieces|nos|no|kg|kgs|g|gm|gms|gram|grams|ml|l|ltr|litre|liter|"
    r"bundle|bundles|bunch|punnet|dozen)\b\.?",
    re.IGNORECASE,
)
_APOSTROPHES = dict.fromkeys(map(ord, "'‘’`"), None)   # "Lady's" -> "Ladys"
_SPACES = re.compile(r"\s+")

_IRREGULAR_PLURALS = {"leaves": "leaf", "tomatoes": "tomato", "potatoes": "potato",
                      "mangoes": "mango", "chillies": "chilli", "chilies": "chilli"}
_NO_SINGULAR = {"peas", "asparagus", "hibiscus", "citrus", "molasses", "oats"}


def is_blank(value) -> bool:
    """True for None, NaN, empty or whitespace-only strings."""
    if value is None:
        return True
    if isinstance(value, float) and math.isnan(value):
        return True
    return isinstance(value, str) and not value.strip()


def clean_text(value) -> str:
    """Unicode-normalise, unify dashes, trim and squeeze spaces. Blank -> ''."""
    if is_blank(value):
        return ""
    text = unicodedata.normalize("NFKC", str(value)).translate(_DASHES)
    return _SPACES.sub(" ", text).strip()


def strip_punctuation(text: str) -> str:
    r"""Replace punctuation and symbols with spaces, keeping letters of every script.

    A regex like [^\w\s] would also delete Devanagari vowel signs (category Mc/Mn), turning
    "मेथी" into "म थ"; checking Unicode categories keeps them.
    """
    text = text.translate(_APOSTROPHES)
    return "".join(" " if unicodedata.category(ch)[0] in "PS" else ch for ch in text)


def singularize(word: str) -> str:
    if word in _IRREGULAR_PLURALS:
        return _IRREGULAR_PLURALS[word]
    if len(word) <= 3 or word in _NO_SINGULAR or not word.isascii():
        return word
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    if word.endswith(("ss", "us", "is")):
        return word
    if word.endswith(("shes", "ches", "xes", "zes", "sses")):
        return word[:-2]                      # radishes -> radish, peaches -> peach
    if word.endswith("s"):
        return word[:-1]
    return word


class Normalizer:
    """Builds comparable aliases for product names using noise words and synonyms from config."""

    def __init__(self, noise_words: Iterable[str] = (), synonyms: dict[str, list[str]] | None = None):
        self.noise = {str(w).lower() for w in noise_words if w is not None and w is not False}
        # synonym phrase -> canonical; longest phrases first so "phool gobhi" wins over "gobhi"
        pairs: list[tuple[str, str]] = []
        for canonical, words in (synonyms or {}).items():
            canonical_norm = self._basic(canonical)
            for w in words:
                w_norm = self._basic(w)
                if w_norm and w_norm != canonical_norm:
                    pairs.append((w_norm, canonical_norm))
        pairs.sort(key=lambda p: len(p[0]), reverse=True)
        self._synonyms = [(re.compile(rf"(?<!\w){re.escape(src)}(?!\w)"), dst) for src, dst in pairs]

    @staticmethod
    def _basic(text: str) -> str:
        text = strip_punctuation(clean_text(text).lower())
        words = [singularize(w) for w in text.split()]
        return " ".join(words)

    def _finish(self, text: str) -> str:
        text = self._basic(text)
        for pattern, canonical in self._synonyms:
            text = pattern.sub(canonical, text)
        words = [w for w in text.split() if w not in self.noise]
        return " ".join(words)

    def _parts(self, name) -> tuple[str, str]:
        """(head, suffix): brackets, pack text and anything after '|' removed; split at ' - '."""
        text = clean_text(name)
        text = text.split("|")[0]
        text = _BRACKETS.sub(" ", text)
        text = _PACK_TEXT.sub(" ", text)
        head, *rest = _SUFFIX_DASH.split(text)
        clean = lambda t: _SPACES.sub(" ", t).strip(" ,.;:")  # noqa: E731
        return clean(head), clean(" ".join(rest))

    def head(self, name) -> str:
        """The identifying part of a name: no brackets, no '- suffix', no pack text."""
        return self._parts(name)[0]

    def aliases(self, name) -> list[str]:
        """Normalised aliases of a name.

        'Palak / Spinach - Natural' -> ['palak', 'spinach', 'palak spinach']
        'Onion - Red'               -> ['onion red']   (a suffix that is not just noise is kept)
        """
        head, suffix = self._parts(name)
        extra = self._finish(suffix.replace("/", " ")) if suffix else ""
        out: list[str] = []
        parts = [p for p in head.split("/") if p.strip()]
        finished = [self._finish(p) for p in parts]
        if len({f for f in finished if f}) > 1:
            finished.append(" ".join(f for f in finished if f))     # the joined form: "palak spinach"
        for alias in finished:
            if alias and extra:
                alias = f"{alias} {extra}"
            if alias and alias not in out:
                out.append(alias)
        # a name that is *only* noise (e.g. "Natural") keeps its words rather than vanishing
        if not out:
            fallback = self._basic(head)
            if fallback:
                out.append(fallback)
        return out

    def full(self, name) -> str:
        """Normalised full name, including bracket text (used for guard checks)."""
        return self._basic(name)


# --------------------------------------------------------------------------------------
# Units and sizes
# --------------------------------------------------------------------------------------

# canonical unit -> (family, factor to the family's base unit)
_UNITS = {
    "gm": ("mass", 1.0), "kg": ("mass", 1000.0),
    "ml": ("volume", 1.0), "ltr": ("volume", 1000.0),
    "piece": ("piece", 1.0), "dozen": ("piece", 12.0),
    "bundle": ("bundle", 1.0), "punnet": ("punnet", 1.0),
}
_UNIT_ALIASES = {
    "g": "gm", "gm": "gm", "gms": "gm", "gram": "gm", "grams": "gm", "gr": "gm", "ग्राम": "gm",
    "kg": "kg", "kgs": "kg", "kilo": "kg", "kilos": "kg", "kilogram": "kg", "kilograms": "kg", "किलो": "kg",
    "ml": "ml", "mls": "ml", "millilitre": "ml", "milliliter": "ml",
    "l": "ltr", "lt": "ltr", "ltr": "ltr", "ltrs": "ltr", "litre": "ltr", "liter": "ltr", "litres": "ltr",
    "liters": "ltr",
    "piece": "piece", "pieces": "piece", "pc": "piece", "pcs": "piece", "nos": "piece", "no": "piece",
    "unit": "piece", "units": "piece", "each": "piece",
    "dozen": "dozen", "dz": "dozen",
    "bundle": "bundle", "bundles": "bundle", "bunch": "bundle", "bunches": "bundle", "gaddi": "bundle",
    "punnet": "punnet", "punnets": "punnet", "box": "punnet",
}
_BASE_LABEL = {"mass": "gm", "volume": "ml", "piece": "Piece", "bundle": "Bundle", "punnet": "Punnet"}
_UNIT_WITH_NUMBER = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([^\d\s].*?)\s*$")
_SIZE_UNITS = r"(kgs?|kilos?|kilograms?|g|gms?|grams?|ml|l|ltrs?|litres?|liters?)"
_RANGE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:-|to)\s*(\d+(?:\.\d+)?)\s*" + _SIZE_UNITS + r"\b", re.IGNORECASE)
_SINGLE = re.compile(r"(\d+(?:\.\d+)?)\s*" + _SIZE_UNITS + r"\b", re.IGNORECASE)


@dataclass(frozen=True)
class Size:
    family: str      # mass | volume | piece | bundle | punnet
    value: float     # in the family's base unit (gm, ml, count)

    def __str__(self) -> str:
        if self.family == "mass" and self.value >= 1000:
            return f"{_fmt(self.value / 1000)} kg"
        if self.family == "volume" and self.value >= 1000:
            return f"{_fmt(self.value / 1000)} ltr"
        return f"{_fmt(self.value)} {_BASE_LABEL[self.family]}"

    def close_to(self, other: "Size | None", tolerance: float = 0.0) -> bool:
        if other is None or other.family != self.family:
            return False
        if self.value == other.value:
            return True
        return abs(self.value - other.value) <= tolerance * max(self.value, other.value)


def _fmt(x: float) -> str:
    return str(int(x)) if float(x).is_integer() else f"{x:g}"


@dataclass(frozen=True)
class ParsedUnit:
    canonical: str | None     # gm, kg, ml, ltr, piece, dozen, bundle, punnet, or None if unknown
    embedded_number: float | None = None   # "250gm" -> 250
    raw: str = ""

    @property
    def known(self) -> bool:
        return self.canonical is not None


def parse_unit(unit) -> ParsedUnit:
    """'Kg' -> kg, ' gms ' -> gm, '250gm' -> gm (with embedded 250), 'xyz' -> unknown."""
    raw = clean_text(unit)
    text = raw.lower().rstrip(".")
    if not text:
        return ParsedUnit(None, None, raw)
    embedded = None
    m = _UNIT_WITH_NUMBER.match(text)
    if m:
        embedded, text = float(m.group(1)), m.group(2).strip().rstrip(".")
    return ParsedUnit(_UNIT_ALIASES.get(text), embedded, raw)


def to_number(value) -> float | None:
    """Robust numeric parse: 55, '55', ' 55.0 ', '₹55', '1,200' -> float; blank/garbage -> None."""
    if is_blank(value) or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return None if (isinstance(value, float) and (math.isnan(value) or math.isinf(value))) else float(value)
    text = clean_text(value)
    if "," in text and "." in text and text.rfind(",") > text.rfind("."):
        return None   # "1.200,50": European decimal comma is ambiguous here, so refuse to guess
    text = text.replace(",", "")
    text = re.sub(r"^(?:rs\.?|inr|₹)\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*(?:/-|/=|rs\.?|inr|₹)$", "", text, flags=re.IGNORECASE).strip()   # "55/-", "55 Rs"
    try:
        number = float(text)
    except ValueError:
        return None
    return None if math.isnan(number) or math.isinf(number) else number


def make_size(quantity, unit) -> Size | None:
    """(250, 'gm') -> 250 gm; (1, 'kg') -> 1000 gm; (250, '250gm') -> 250 gm; unknown -> None."""
    parsed = parse_unit(unit)
    if not parsed.known:
        return None
    qty = to_number(quantity)
    if parsed.embedded_number is not None:
        # "250gm" in the unit column: if quantity repeats the number (or is blank/1) the size is that number
        if qty is None or qty in (1.0, parsed.embedded_number):
            qty = parsed.embedded_number
        else:
            qty = qty * parsed.embedded_number
    if qty is None or qty <= 0:
        return None
    family, factor = _UNITS[parsed.canonical]
    return Size(family, qty * factor)


def size_from_text(text) -> Size | None:
    """Approximate weight/volume written in a variant name: '950 - 1050 gm' -> 1000 gm, '1 kg' -> 1000 gm."""
    text = clean_text(text)
    if not text:
        return None
    m = _RANGE.search(text)
    if m:
        lo, hi, unit = float(m.group(1)), float(m.group(2)), m.group(3)
        return make_size((lo + hi) / 2, unit)
    m = _SINGLE.search(text)
    if m:
        return make_size(float(m.group(1)), m.group(2))
    return None
