"""Intelligent product matching.

For every farmer row:
1. Normalise its name into aliases (see normalize.py).
2. Score every catalogue *product* (rows grouped by parent name) with a fuzzy score that tolerates
   spelling mistakes and word order, plus a containment rule for extra words.
3. Drop candidates that fail the guards (category / non-produce words).
4. Pick the variant (pack size) of the best product that matches the farmer's pack size.
5. Decide MATCHED / REVIEW / UNMATCHED from the score, the gap to the runner-up, activity and
   the variant check. Every decision carries human-readable reasons.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from rapidfuzz import fuzz

from .config import Settings
from .io_excel import Table
from .models import Candidate, FarmerRecord, MatchResult, Status
from .normalize import Normalizer, Size, clean_text, is_blank, make_size, size_from_text

TOKEN_MATCH = 85         # two words count as "the same word" at this similarity (spelling slips)
CANDIDATE_FLOOR = 50      # products below this score are not listed at all
EXACT = 1e-9


@dataclass
class VariantRow:
    index: int                # DataFrame index of the catalogue row
    sheet_row: int
    size: Size | None         # from quantity + unit
    alt_size: Size | None     # weight written in the variant name, e.g. "950 - 1050 gm"
    label: str                # "250 gm (ढाई सौ ग्राम)" for reports
    active: bool
    category: str


@dataclass
class Product:
    key: str
    name: str
    aliases: list[str]
    full_words: set[str]
    rows: list[VariantRow] = field(default_factory=list)

    @property
    def active(self) -> bool:
        return any(r.active for r in self.rows)


def _same_word(a: str, b: str) -> bool:
    if a == b:
        return True
    if len(a) >= 4 and len(b) >= 4 and fuzz.ratio(a, b) >= TOKEN_MATCH:
        return True
    # one substituted letter in a longer word ("chilly" ~ "chilli" is only 83% by ratio)
    return _one_letter_slip(a, b)


def _one_letter_slip(a: str, b: str) -> bool:
    """Same length (6+), exactly one different letter, and not the first letter.

    Typing slips rarely change the first letter, while different words often differ only
    there: tomato / potato, carrot / parrot.
    """
    if len(a) != len(b) or len(a) < 6 or a[0] != b[0]:
        return False
    return sum(x != y for x, y in zip(a, b)) == 1


def _spelling_slip(a: str, b: str) -> bool:
    """Same word up to a typing slip: >= 90% similar, or one substituted letter in a 6+ letter word."""
    if a == b or fuzz.ratio(a, b) >= 90:
        return True
    return _one_letter_slip(a, b)


def pair_score(a: str, b: str, extra_word_penalty: float = 12,
               generic_words: frozenset[str] | set[str] = frozenset(), no_shared_word_cap: float = 60,
               conflict_words: frozenset[str] | set[str] = frozenset(), conflict_cap: float = 80) -> float:
    """Similarity of two normalised aliases, 0-100.

    * token_sort_ratio handles word order and small spelling differences.
    * Containment: if every word of the shorter name is in the longer one ("beetroot" in
      "beetroot ooty"), the score is 100 - penalty per extra word, so one extra word lands in
      REVIEW, never auto-update.
    * Distinctive-word rule: names that share no distinctive word ("mint leaf" vs "mango leaf"
      share only the generic "leaf") are capped at no_shared_word_cap.
    """
    if not a or not b:
        return 0.0
    if a == b:
        return 100.0
    score = float(fuzz.token_sort_ratio(a, b))
    ta, tb = a.split(), b.split()
    small, big = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    if all(any(_same_word(x, y) for y in big) for x in small):
        extra = len(big) - len(small)
        if extra > 0:
            # exactly 100 - penalty per extra word: long names differing by one word would
            # otherwise reach ~92 with token_sort alone and be auto-updated
            score = 100.0 - extra_word_penalty * extra
        elif all(any(_spelling_slip(x, y) for y in big) for x in small):
            # same words, only typing slips ("capsicun" ~ "capsicum"): treat as the same name.
            # Words that merely look alike ("avarekai" ~ "avarai") keep their lower score.
            score = max(score, 90.0)

    distinct_a = [w for w in ta if w not in generic_words]
    distinct_b = [w for w in tb if w not in generic_words]
    if distinct_a and distinct_b and not any(_same_word(x, y) for x in distinct_a for y in distinct_b):
        score = min(score, float(no_shared_word_cap))

    # "green apple" vs "red apple": both name a colour and the colours differ
    ca, cb = set(ta) & conflict_words, set(tb) & conflict_words
    if ca and cb and not ca & cb:
        score = min(score, float(conflict_cap))
    return score


class Matcher:
    def __init__(self, table: Table, settings: Settings):
        self.settings = settings
        self.cfg = settings.matching
        self.normalizer = Normalizer(self.cfg.get("noise_words", []), settings.synonyms)
        self.generic_words = frozenset(self.normalizer.full(w) for w in self.cfg.get("generic_words", []))
        self.products: dict[str, Product] = {}
        self._build(table)
        guard = self.cfg.get("category_guard") or {}
        self.guard_enabled = bool(guard.get("enabled"))
        # categories compared normalised ("Vegetable" == "vegetables", case-insensitive)
        self.guard_farmer_cats = {self.normalizer.full(c) for c in guard.get("farmer_categories", [])}
        self.guard_allowed = {self.normalizer.full(c) for c in guard.get("allowed_product_categories", [])}
        self.guard_blocked_words = {self.normalizer.full(w) for w in guard.get("blocked_name_words", [])}
        self.conflict_words = frozenset(self.normalizer.full(w) for w in self.cfg.get("conflicting_words", []))

    # -- catalogue index ---------------------------------------------------------------
    def _build(self, table: Table) -> None:
        cols = table.columns
        # inactive_values names columns by header text: match headers case/space-insensitively
        by_norm = {clean_text(h).lower(): h for h in table.headers}
        inactive = {}
        for col, values in (self.settings.raw["products"].get("inactive_values") or {}).items():
            actual = by_norm.get(clean_text(col).lower())
            if actual:
                inactive[actual] = {clean_text(v).lower() for v in (values or [])}
        for idx, row in table.df.iterrows():
            name = clean_text(row[cols["name"]])
            if not name:
                continue
            key = name.lower()
            product = self.products.get(key)
            if product is None:
                product = Product(key=key, name=name, aliases=self.normalizer.aliases(name),
                                  full_words=set(self.normalizer.full(name).split()))
                self.products[key] = product
            variant_name = clean_text(row[cols["variant_name"]]) if "variant_name" in cols else ""
            size = make_size(row[cols["quantity"]], row[cols["unit"]])
            alt = size_from_text(variant_name)
            qty, unit = row[cols["quantity"]], clean_text(row[cols["unit"]])
            label = f"{_num(qty)} {unit}".strip()
            if variant_name and variant_name not in ("-",) and variant_name != label:
                label += f" ({variant_name})"
            is_active = not any(col in row.index and clean_text(row[col]).lower() in values
                                for col, values in inactive.items())
            category = clean_text(row[cols["category"]]) if "category" in cols else ""
            product.rows.append(VariantRow(int(idx), int(row["_row"]), size, alt, label, is_active, category))

    # -- guards ------------------------------------------------------------------------
    def _guard_rows(self, rec: FarmerRecord, product: Product) -> tuple[list[VariantRow], str | None]:
        """Rows of the product allowed for this farmer row, or ([], reason)."""
        if not self.guard_enabled:
            return product.rows, None
        # blocked words apply to every farmer row, whatever (or however blank) its category
        farmer_words = set(self.normalizer.full(rec.name).split())
        blocked = sorted(w for w in self.guard_blocked_words
                         if w and set(w.split()) <= product.full_words and not set(w.split()) <= farmer_words)
        if blocked:
            return [], f"not fresh produce (name contains '{blocked[0]}')"
        if self.normalizer.full(rec.category) not in self.guard_farmer_cats:
            return product.rows, None
        rows = [r for r in product.rows
                if not self.guard_allowed or self.normalizer.full(r.category) in self.guard_allowed]
        if not rows:
            cats = ", ".join(sorted({r.category for r in product.rows}))
            return [], f"category '{cats}' is not allowed for farmer category '{rec.category}'"
        return rows, None

    # -- matching ------------------------------------------------------------------------
    def score_product(self, farmer_aliases: list[str], product: Product) -> tuple[float, str]:
        penalty = self.cfg.get("extra_word_penalty", 12)
        cap = self.cfg.get("no_shared_word_cap", 60)
        best, best_alias = 0.0, ""
        for fa in farmer_aliases:
            for pa in product.aliases:
                s = pair_score(fa, pa, penalty, self.generic_words, cap, self.conflict_words,
                               self.cfg.get("conflict_cap", 80))
                if s > best:
                    best, best_alias = s, pa
        return best, best_alias

    def candidates(self, rec: FarmerRecord) -> tuple[list[Candidate], list[str]]:
        """Ranked candidates that pass the guards, and notes about guarded-out products."""
        aliases = self.normalizer.aliases(rec.name)
        found: list[Candidate] = []
        guarded: list[str] = []
        for product in self.products.values():
            score, alias = self.score_product(aliases, product)
            if score < CANDIDATE_FLOOR:
                continue
            rows, why_not = self._guard_rows(rec, product)
            if why_not:
                if score >= self.cfg["review_score"]:
                    guarded.append(f"'{product.name}' excluded: {why_not}")
                continue
            found.append(Candidate(product.key, product.name, round(score, 1), alias,
                                   [r.index for r in rows], any(r.active for r in rows)))
        # best score first; on a tie prefer active products, then the shorter (more specific) name
        found.sort(key=lambda c: (-c.score, not c.active, len(c.product_name)))
        return found, guarded

    def _mentions(self, rec: FarmerRecord) -> list[str]:
        """Products that mention the farmer's word only as a descriptor, e.g. 'Kanji Drink (Beetroot)'."""
        words = {w for a in self.normalizer.aliases(rec.name) for w in a.split()
                 if len(w) >= 4 and w not in self.generic_words}
        hits = []
        for p in self.products.values():
            alias_words = {w for a in p.aliases for w in a.split()}
            if words & p.full_words and not words & alias_words:
                hits.append(p.name)
        return hits[:3]

    def choose_variant(self, rec: FarmerRecord, rows: list[VariantRow]) -> tuple[VariantRow | None, str | None, str | None]:
        """Return (row, review_reason, note)."""
        if rec.size is None:
            return None, f"farmer pack size/unit unknown (unit {rec.unit_raw!r})", None
        exact = [r for r in rows if rec.size.close_to(r.size, EXACT)]
        if len(exact) == 1:
            return exact[0], None, None
        if len(exact) > 1:
            return None, f"{len(exact)} catalogue variants have pack size {rec.size}; cannot tell which", None
        tol = float(self.cfg.get("size_tolerance", 0.1))
        approx = [r for r in rows if rec.size.close_to(r.size, tol) or rec.size.close_to(r.alt_size, tol)]
        available = "; ".join(r.label for r in rows) or "none"
        if len(approx) == 1 and self.cfg.get("allow_approx_size", True):
            r = approx[0]
            return r, None, f"pack size matched approximately: farmer {rec.size} ~ catalogue {r.label}"
        if len(approx) > 1:
            return None, f"several variants are close to {rec.size}: {available}", None
        return None, f"no {rec.size} variant in the catalogue (available: {available})", None

    def match(self, rec: FarmerRecord) -> MatchResult:
        if not rec.usable:
            return MatchResult(rec, Status.SKIPPED, reasons=["farmer row is unusable (see Data Issues)"])

        found, guarded = self.candidates(rec)
        top_n = int(self.cfg.get("top_candidates", 3))
        result = MatchResult(rec, Status.UNMATCHED, candidates=found[:max(top_n, 2)])
        review_score, auto_score = self.cfg["review_score"], self.cfg["auto_match_score"]

        if not found or found[0].score < review_score:
            best = f"best was '{found[0].product_name}' at {found[0].score:.0f}" if found else "no similar name"
            result.reasons.append(f"not in the catalogue: no product scored {review_score}+ ({best})")
            mentions = self._mentions(rec)
            if mentions:
                result.reasons.append("the name only appears as a descriptor in: " + "; ".join(mentions))
            result.reasons.extend(guarded)
            return result

        best = found[0]
        result.status = Status.REVIEW
        reasons = result.reasons
        if best.score < auto_score:
            reasons.append(f"best score {best.score:.0f} is below the auto-update threshold {auto_score}")
        competitors = [c for c in found[1:] if c.active or not best.active]
        runner_up = competitors[0] if competitors else None
        if runner_up and best.score - runner_up.score < self.cfg["min_gap"]:
            reasons.append(f"too close to another product: '{runner_up.product_name}' scored "
                           f"{runner_up.score:.0f} (gap < {self.cfg['min_gap']})")
        if not best.active:
            reasons.append("best product is inactive (Category/Brand 'Not Used')")

        product = self.products[best.product_key]
        rows = [r for r in product.rows if r.index in set(best.row_indices)]
        variant, why_not, note = self.choose_variant(rec, rows)
        if variant is None:
            reasons.append(why_not)
        else:
            result.product_index = variant.index
            if note:
                result.notes.append(note)
            if not variant.active and best.active:
                reasons.append(f"matched variant {variant.label} is inactive")
        result.notes.extend(guarded)

        if not reasons:
            result.status = Status.MATCHED
        return result

    def match_all(self, records: list[FarmerRecord]) -> list[MatchResult]:
        return [self.match(r) for r in records]

    def variant(self, index: int) -> VariantRow | None:
        for product in self.products.values():
            for r in product.rows:
                if r.index == index:
                    return r
        return None


def _num(value) -> str:
    if is_blank(value):
        return ""
    try:
        f = float(value)
    except (TypeError, ValueError):
        return str(value)
    return str(int(f)) if f.is_integer() else f"{f:g}"
