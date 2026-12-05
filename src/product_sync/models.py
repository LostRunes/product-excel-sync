"""Shared data structures."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from .normalize import Size


class Status(str, Enum):
    MATCHED = "MATCHED"        # updated automatically
    REVIEW = "REVIEW"          # plausible match, a person must confirm; catalogue NOT changed
    UNMATCHED = "UNMATCHED"    # not in the catalogue: additional / new product
    SKIPPED = "SKIPPED"        # farmer row unusable (e.g. no product name)


@dataclass
class DataIssue:
    severity: str          # info | warning | error
    source: str            # products | farmer | file | update
    message: str
    row: int | None = None         # sheet row number (1-based, as Excel shows it)
    column: str | None = None
    value: object = None


@dataclass
class FarmerRecord:
    index: int                     # position in the farmer table
    row: int                       # sheet row number
    raw: dict                      # original cell values by header
    name: str
    category: str
    unit_raw: str
    size: Size | None              # one pack, e.g. 250 gm
    pack_count: float | None
    delivered_qty: float | None
    sale_price: float | None
    mrp: float | None
    notes: list[str] = field(default_factory=list)
    usable: bool = True


@dataclass
class Candidate:
    product_key: str
    product_name: str
    score: float
    alias: str                     # catalogue alias that gave the score
    row_indices: list[int]         # catalogue rows (variants) of this product
    active: bool

    def label(self) -> str:
        return f"{self.product_name} ({self.score:.0f})"


@dataclass
class MatchResult:
    farmer: FarmerRecord
    status: Status
    candidates: list[Candidate] = field(default_factory=list)
    product_index: int | None = None       # chosen catalogue row (variant)
    reasons: list[str] = field(default_factory=list)   # why REVIEW / UNMATCHED
    notes: list[str] = field(default_factory=list)     # extra information for MATCHED rows
    ai: object = None                                  # optional AiSuggestion (advisory only)

    @property
    def best(self) -> Candidate | None:
        return self.candidates[0] if self.candidates else None

    @property
    def score(self) -> float:
        return self.best.score if self.best else 0.0


@dataclass
class CellChange:
    product_index: int
    sheet_row: int
    column: str
    old: object
    new: object
