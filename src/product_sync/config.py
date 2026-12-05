"""Load and validate settings.yaml and synonyms.yaml."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SETTINGS = PROJECT_ROOT / "config" / "settings.yaml"
DEFAULT_SYNONYMS = PROJECT_ROOT / "config" / "synonyms.yaml"

REQUIRED_PRODUCT_COLUMNS = ("name", "price", "mrp", "stock", "quantity", "unit")
REQUIRED_FARMER_COLUMNS = ("name", "sale_price", "mrp", "delivered_qty", "unit", "pack_size", "pack_count")
STOCK_MODES = ("packs", "delivered_qty")


class ConfigError(ValueError):
    """Raised when settings.yaml or synonyms.yaml is invalid."""


@dataclass
class Settings:
    raw: dict[str, Any]
    base_dir: Path
    synonyms: dict[str, list[str]] = field(default_factory=dict)

    # --- convenience accessors -------------------------------------------------
    @property
    def product_cols(self) -> dict[str, str]:
        return self.raw["products"]["columns"]

    @property
    def farmer_cols(self) -> dict[str, str]:
        return self.raw["farmer"]["columns"]

    @property
    def matching(self) -> dict[str, Any]:
        return self.raw["matching"]

    @property
    def update(self) -> dict[str, Any]:
        return self.raw["update"]

    def path(self, key: str) -> Path:
        p = Path(self.raw["paths"][key])
        return p if p.is_absolute() else self.base_dir / p


def _require(d: dict, keys, where: str) -> None:
    missing = [k for k in keys if not d.get(k)]
    if missing:
        raise ConfigError(f"{where}: missing required setting(s): {', '.join(missing)}")


# Mappings a custom settings file replaces as a whole (a new layout must not inherit old column names)
REPLACED_WHOLE = {("products", "columns"), ("farmer", "columns"), ("products", "inactive_values")}


def _merge(base: dict, override: dict, path: tuple = ()) -> dict:
    """Recursive merge: override wins; nested dicts merge, except the REPLACED_WHOLE ones."""
    out = dict(base)
    for key, value in override.items():
        here = path + (key,)
        if isinstance(value, dict) and isinstance(out.get(key), dict) and here not in REPLACED_WHOLE:
            out[key] = _merge(out[key], value, here)
        else:
            out[key] = value
    return out


def _read_yaml(path: Path) -> dict:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise ConfigError(f"Settings file is not valid YAML ({path}): {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"Settings file must be a mapping of sections ({path})")
    return data


def load_settings(settings_path: str | Path | None = None,
                  synonyms_path: str | Path | None = None) -> Settings:
    settings_path = Path(settings_path) if settings_path else DEFAULT_SETTINGS
    if not settings_path.is_file():
        raise ConfigError(f"Settings file not found: {settings_path}")
    raw = _read_yaml(settings_path)
    is_default = settings_path.resolve() == DEFAULT_SETTINGS.resolve()
    if not is_default and DEFAULT_SETTINGS.is_file():
        # a custom file only states what differs; everything else (noise words, guards,
        # thresholds...) comes from the built-in config/settings.yaml
        raw = _merge(_read_yaml(DEFAULT_SETTINGS), raw)

    for section in ("paths", "products", "farmer", "update", "matching"):
        if not isinstance(raw.get(section), dict):
            raise ConfigError(f"settings.yaml: section '{section}' is missing")
    _require(raw["products"].get("columns", {}), REQUIRED_PRODUCT_COLUMNS, "products.columns")
    _require(raw["farmer"].get("columns", {}), REQUIRED_FARMER_COLUMNS, "farmer.columns")

    upd = raw["update"]
    upd.setdefault("stock_mode", "packs")
    upd.setdefault("placeholder_stock_threshold", 9_000_000)
    upd.setdefault("highlight_changes", True)
    upd.setdefault("guard_double_apply", True)
    if upd["stock_mode"] not in STOCK_MODES:
        raise ConfigError(f"update.stock_mode must be one of {STOCK_MODES}, got {upd['stock_mode']!r}")

    m = raw["matching"]
    m.setdefault("auto_match_score", 90)
    m.setdefault("review_score", 70)
    m.setdefault("min_gap", 8)
    m.setdefault("top_candidates", 3)
    m.setdefault("size_tolerance", 0.10)
    m.setdefault("extra_word_penalty", 12)
    m.setdefault("noise_words", [])
    m.setdefault("category_guard", {"enabled": False})
    if not 0 <= m["review_score"] <= m["auto_match_score"] <= 100:
        raise ConfigError("matching: need 0 <= review_score <= auto_match_score <= 100")
    raw["products"].setdefault("inactive_values", {})

    # synonyms.yaml next to the settings file, else the built-in one, unless given explicitly
    if synonyms_path is None:
        for candidate in (settings_path.parent / "synonyms.yaml", DEFAULT_SYNONYMS):
            if candidate.is_file():
                synonyms_path = candidate
                break
    synonyms = load_synonyms(synonyms_path) if synonyms_path else {}

    # relative paths in settings are relative to the project folder: the parent of config/,
    # or the settings file's own folder when it is kept somewhere else
    folder = settings_path.resolve().parent
    base_dir = folder.parent if folder.name.lower() == "config" else folder
    return Settings(raw=raw, base_dir=base_dir, synonyms=synonyms)


def load_synonyms(path: str | Path) -> dict[str, list[str]]:
    path = Path(path)
    if not path.is_file():
        raise ConfigError(f"Synonyms file not found: {path}")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise ConfigError(f"Synonyms file is not valid YAML ({path}): {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError("synonyms.yaml must be a mapping of canonical name -> list of synonyms")
    out: dict[str, list[str]] = {}
    for key, values in data.items():
        if values is None:
            values = []
        if isinstance(values, str):
            values = [values]
        out[str(key).strip().lower()] = [str(v).strip().lower() for v in values if str(v).strip()]
    return out
