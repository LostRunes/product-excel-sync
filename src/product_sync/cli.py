"""Command line entry point.

    python -m product_sync                                   # paths from config/settings.yaml
    python -m product_sync --products P.xlsx --farmer F.xlsx --out output/
    python -m product_sync --dry-run                         # match + report only
"""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from .config import ConfigError, load_settings
from .io_excel import InputError
from .pipeline import AlreadyAppliedError, run
from .updater import PreserveCheckError

EXIT_OK, EXIT_INPUT, EXIT_ALREADY_APPLIED, EXIT_PRESERVE, EXIT_UNEXPECTED = 0, 1, 2, 3, 4


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="product-sync",
                                description="Update the product catalogue Excel from a farmer delivery extract.")
    p.add_argument("--products", type=Path, help="catalogue workbook (default: paths.products in settings)")
    p.add_argument("--farmer", type=Path, help="farmer extract workbook (default: paths.farmer in settings)")
    p.add_argument("--out", type=Path, help="output folder (default: paths.output_dir in settings)")
    p.add_argument("--config", type=Path, help="settings.yaml (default: config/settings.yaml)")
    p.add_argument("--synonyms", type=Path, help="synonyms.yaml (default: next to settings.yaml)")
    p.add_argument("--stock-mode", choices=["packs", "delivered_qty"], help="override update.stock_mode")
    p.add_argument("--dry-run", action="store_true", help="match and write the report, but not the catalogue")
    p.add_argument("--force", action="store_true", help="allow applying the same farmer file to its own output")
    p.add_argument("--no-highlight", action="store_true", help="do not colour/comment changed cells")
    p.add_argument("--ai", action="store_true",
                   help="add an AI second opinion for review/unmatched rows (needs GROQ_API_KEY; advisory only)")
    p.add_argument("-q", "--quiet", action="store_true", help="only warnings and errors on the console")
    return p


def _setup_logging(out_dir: Path, quiet: bool) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", "%H:%M:%S")
    root = logging.getLogger("product_sync")
    root.handlers.clear()
    root.setLevel(logging.INFO)
    console = logging.StreamHandler(sys.stdout)
    console.setLevel(logging.WARNING if quiet else logging.INFO)
    console.setFormatter(fmt)
    logfile = logging.FileHandler(out_dir / "run.log", mode="w", encoding="utf-8")
    logfile.setFormatter(fmt)
    root.addHandler(console)
    root.addHandler(logfile)


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")   # names contain Hindi text
        except (OSError, ValueError):
            pass
    args = build_parser().parse_args(argv)
    try:
        settings = load_settings(args.config, args.synonyms)
    except ConfigError as exc:
        print(f"CONFIG ERROR: {exc}", file=sys.stderr)
        return EXIT_INPUT

    if args.stock_mode:
        settings.update["stock_mode"] = args.stock_mode
    if args.ai:
        settings.raw.setdefault("ai", {})["enabled"] = True
    if args.no_highlight:
        settings.update["highlight_changes"] = False
    products = args.products or settings.path("products")
    farmer = args.farmer or settings.path("farmer")
    out_dir = args.out or settings.path("output_dir")
    _setup_logging(out_dir, args.quiet)
    log = logging.getLogger("product_sync")

    try:
        result = run(settings, products, farmer, out_dir, dry_run=args.dry_run, force=args.force)
    except (InputError, ConfigError) as exc:
        log.error("INPUT ERROR: %s", exc)
        return EXIT_INPUT
    except AlreadyAppliedError as exc:
        log.error("STOPPED: %s", exc)
        return EXIT_ALREADY_APPLIED
    except PreserveCheckError as exc:
        log.error("%s", exc)
        return EXIT_PRESERVE
    except PermissionError as exc:
        log.error("Cannot write %s: is the file open in Excel? Close it and run again.", exc.filename)
        return EXIT_INPUT
    except Exception:   # noqa: BLE001 - last-resort guard so the user gets a log, not a crash dump
        log.exception("Unexpected error")
        return EXIT_UNEXPECTED

    print()
    print(f"Updated catalogue : {result.updated_path or '(dry run: not written)'}")
    print(f"Report            : {result.report_path}")
    print(f"Matched {result.counts['MATCHED']}, review {result.counts['REVIEW']}, "
          f"unmatched {result.counts['UNMATCHED']}, skipped {result.counts['SKIPPED']}")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
