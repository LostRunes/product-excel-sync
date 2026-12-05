"""End-to-end run: read -> validate -> match -> plan -> write -> verify -> report."""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import __version__
from .ai_assist import AiAdvisor, AiError
from .config import REQUIRED_FARMER_COLUMNS, REQUIRED_PRODUCT_COLUMNS, Settings
from .io_excel import InputError, read_table, sha256
from .matcher import Matcher
from .models import DataIssue, MatchResult, Status
from .records import audit_catalogue, build_farmer_records
from .report import write_report
from .updater import UpdatePlan, plan_updates, verify_preserved, write_updated_workbook

log = logging.getLogger("product_sync")
LEDGER = ".ledger.json"


class AlreadyAppliedError(RuntimeError):
    """The farmer extract was already applied to this catalogue (stock would be added twice)."""


@dataclass
class RunResult:
    results: list[MatchResult]
    plan: UpdatePlan
    issues: list[DataIssue]
    updated_path: Path | None
    report_path: Path | None
    cells_checked: int = 0
    counts: dict[str, int] = field(default_factory=dict)


def _show(path: Path) -> str:
    """Path relative to the working folder when possible (reports should not expose home folders)."""
    try:
        return str(Path(path).resolve().relative_to(Path.cwd().resolve()))
    except ValueError:
        return Path(path).name if Path(path).is_absolute() else str(path)


def _ledger_path(out_dir: Path) -> Path:
    return out_dir / LEDGER


def _read_ledger(out_dir: Path) -> list[dict]:
    path = _ledger_path(out_dir)
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        log.warning("Ignoring unreadable ledger %s", path)
        return []


def _check_double_apply(out_dir: Path, products_hash: str, farmer_hash: str) -> None:
    for entry in _read_ledger(out_dir):
        if entry.get("output_sha256") == products_hash and entry.get("farmer_sha256") == farmer_hash:
            raise AlreadyAppliedError(
                "This product file is the output of an earlier run with the same farmer extract "
                f"({entry.get('time')}). Running again would add the delivered stock twice. "
                "Use the original product file, or pass --force if this is intended.")


def _record_run(out_dir: Path, entry: dict) -> None:
    entries = _read_ledger(out_dir)
    entries.append(entry)
    _ledger_path(out_dir).write_text(json.dumps(entries[-200:], indent=2), encoding="utf-8")


def run(settings: Settings, products: Path, farmer: Path, out_dir: Path, *,
        dry_run: bool = False, force: bool = False) -> RunResult:
    started = datetime.now()
    products, farmer, out_dir = Path(products), Path(farmer), Path(out_dir)
    log.info("product-sync %s", __version__)
    log.info("Catalogue : %s", _show(products))
    log.info("Farmer    : %s", _show(farmer))

    products_hash, farmer_hash = sha256(products) if products.is_file() else "", sha256(farmer) if farmer.is_file() else ""
    target = out_dir / settings.raw["paths"].get("updated_products_name", "Product Details - Updated.xlsx")
    if not dry_run and target.resolve() == products.resolve():
        raise InputError(f"The updated catalogue would overwrite the input file ({products}). "
                         f"Choose a different --out folder.")
    if settings.update.get("guard_double_apply", True) and not force and not dry_run:
        _check_double_apply(out_dir, products_hash, farmer_hash)

    p_cfg, f_cfg = settings.raw["products"], settings.raw["farmer"]
    ptable = read_table(products, settings.product_cols, REQUIRED_PRODUCT_COLUMNS, p_cfg.get("sheet"), "products")
    ftable = read_table(farmer, settings.farmer_cols, REQUIRED_FARMER_COLUMNS, f_cfg.get("sheet"), "farmer")
    log.info("Read %d catalogue rows (sheet '%s') and %d farmer rows (sheet '%s')",
             len(ptable.df), ptable.sheet, len(ftable.df), ftable.sheet)

    issues: list[DataIssue] = [*ptable.issues, *ftable.issues]
    issues += audit_catalogue(ptable, settings)
    records, farmer_issues = build_farmer_records(ftable, settings)
    issues += farmer_issues

    matcher = Matcher(ptable, settings)
    results = matcher.match_all(records)

    def variant_label(index):
        v = matcher.variant(index) if index is not None else None
        return f"{v.label} [row {v.sheet_row}]" if v else ""

    plan = plan_updates(results, ptable, settings, variant_label)
    issues += plan.issues

    for r in results:
        target = variant_label(r.product_index)
        why = "; ".join(r.reasons) if r.reasons else "; ".join(r.notes)
        log.info("  %-24s %-9s %5.0f  %s%s", r.farmer.name[:24] or "(blank)", r.status.value, r.score,
                 target or (r.best.product_name if r.best else "-"), f"  | {why}" if why else "")

    ai_cfg = settings.raw.get("ai") or {}
    ai_note = "off (enable with --ai)"
    if ai_cfg.get("enabled"):
        try:
            advisor = AiAdvisor(ai_cfg, settings.base_dir, matcher)
            log.info("AI second opinion (%s) for rows needing a person, advisory only:", advisor.model)
            made = advisor.advise(results)
            ai_note = f"on ({advisor.model}): {made} suggestion(s); advisory only, nothing applied"
        except AiError as exc:
            log.warning("AI suggestions skipped: %s", exc)
            issues.append(DataIssue("warning", "ai", f"AI suggestions skipped: {exc}"))
            ai_note = f"skipped: {exc}"

    counts = {s.value: sum(1 for r in results if r.status is s) for s in Status}
    result = RunResult(results, plan, issues, None, None, counts=counts)

    upd_cfg = settings.update
    out_dir.mkdir(parents=True, exist_ok=True)
    if not dry_run:
        updated_path = out_dir / settings.raw["paths"].get("updated_products_name", "Product Details - Updated.xlsx")
        write_updated_workbook(ptable, plan, updated_path, highlight=upd_cfg.get("highlight_changes", True))
        result.updated_path = updated_path
        result.cells_checked = verify_preserved(products, updated_path, ptable, plan)
        log.info("Wrote %s (%d cells changed; preserve check passed on %d cells)",
                 updated_path, len(plan.changes), result.cells_checked)

    summary = [
        ("RUN", ""),
        ("Run time", started.strftime("%Y-%m-%d %H:%M:%S")),
        ("Tool version", __version__),
        ("Mode", "DRY RUN (catalogue not written)" if dry_run else "update"),
        ("INPUTS", ""),
        ("Catalogue file", _show(products)),
        ("Catalogue SHA-256", products_hash),
        ("Catalogue rows", len(ptable.df)),
        ("Farmer file", _show(farmer)),
        ("Farmer SHA-256", farmer_hash),
        ("Farmer rows", len(ftable.df)),
        ("RESULTS", ""),
        ("Updated automatically (MATCHED)", counts["MATCHED"]),
        ("Needs manual review (REVIEW)", counts["REVIEW"]),
        ("Not in catalogue (UNMATCHED / new products)", counts["UNMATCHED"]),
        ("Skipped (unusable farmer rows)", counts["SKIPPED"]),
        ("Catalogue rows updated", len(plan.rows)),
        ("Cells changed", len(plan.changes)),
        ("Preserve check", (f"PASSED: {result.cells_checked} cells compared, only planned cells differ"
                            if result.updated_path else "not run (dry run)")),
        ("Data issues", ", ".join(f"{sum(1 for i in issues if i.severity == s)} {s}"
                                  for s in ("error", "warning", "info"))),
        ("SETTINGS", ""),
        ("Stock mode", f"{upd_cfg['stock_mode']} (add "
                       f"{'Count of Pack' if upd_cfg['stock_mode'] == 'packs' else 'Delivered Qnty'} to stock)"),
        ("Auto-update score", settings.matching["auto_match_score"]),
        ("Review score", settings.matching["review_score"]),
        ("Minimum gap to runner-up", settings.matching["min_gap"]),
        ("Placeholder stock threshold", upd_cfg["placeholder_stock_threshold"]),
        ("AI suggestions", ai_note),
        ("OUTPUT", ""),
        ("Updated catalogue", _show(result.updated_path) if result.updated_path else "-"),
    ]
    report_path = out_dir / settings.raw["paths"].get("report_name", "Update Report.xlsx")
    write_report(report_path, summary=summary, results=results, plan=plan, issues=issues,
                 farmer_headers=[h for h in ftable.headers if not h.startswith("_col")],
                 variant_label=variant_label)
    result.report_path = report_path
    log.info("Wrote %s", report_path)
    log.info("Done in %.1fs: %d updated, %d for review, %d unmatched, %d skipped",
             (datetime.now() - started).total_seconds(), counts["MATCHED"], counts["REVIEW"],
             counts["UNMATCHED"], counts["SKIPPED"])

    if result.updated_path:
        _record_run(out_dir, {"time": started.isoformat(timespec="seconds"), "products_sha256": products_hash,
                              "farmer_sha256": farmer_hash, "output": str(result.updated_path),
                              "output_sha256": sha256(result.updated_path)})
    return result
