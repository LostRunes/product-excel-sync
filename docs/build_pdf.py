"""Build DOCUMENTATION.pdf from DOCUMENTATION.md (Markdown -> styled HTML -> headless Edge/Chrome).

    pip install markdown
    python docs/build_pdf.py
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import markdown

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "DOCUMENTATION.md"
TARGET = ROOT / "DOCUMENTATION.pdf"
REPO = "https://github.com/LostRunes/product-excel-sync/tree/main/"   # relative links point here
BROWSERS = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    "msedge", "google-chrome", "chromium", "chromium-browser",
]

CSS = """
@page { size: A4; margin: 16mm 15mm 16mm 15mm; }
body { font-family: "Segoe UI", Calibri, Arial, sans-serif; font-size: 10pt; line-height: 1.45;
       color: #1f2328; }
h1 { font-size: 20pt; color: #1F4E78; border-bottom: 3px solid #1F4E78; padding-bottom: 4px;
     margin: 0 0 10px; }
h2 { font-size: 13.5pt; color: #1F4E78; border-bottom: 1px solid #c9d6e3; padding-bottom: 2px;
     margin: 18px 0 8px; page-break-after: avoid; }
h3 { font-size: 11pt; margin: 12px 0 6px; }
p, li { margin: 4px 0; }
ul { padding-left: 20px; margin: 4px 0; }
table { border-collapse: collapse; width: 100%; margin: 8px 0 10px; font-size: 8.8pt;
        page-break-inside: auto; }
tr { page-break-inside: avoid; }
th { background: #1F4E78; color: #fff; text-align: left; padding: 5px 6px; }
td { border: 1px solid #d0d7de; padding: 4px 6px; vertical-align: top; }
tr:nth-child(even) td { background: #f6f8fa; }
code { font-family: Consolas, "Courier New", monospace; font-size: 8.8pt; background: #f0f3f6;
       padding: 1px 4px; border-radius: 3px; }
pre { background: #f6f8fa; border: 1px solid #d0d7de; border-radius: 4px; padding: 8px 10px;
      font-size: 8.6pt; line-height: 1.35; overflow-wrap: anywhere; white-space: pre-wrap;
      page-break-inside: avoid; }
pre code { background: none; padding: 0; }
a { color: #0969da; text-decoration: none; }
strong { color: #111; }
"""


def find_browser() -> str:
    for b in BROWSERS:
        path = b if os.path.isabs(b) else shutil.which(b)
        if path and Path(path).is_file():
            return path
    sys.exit("No Edge or Chrome found to print the PDF.")


_LIST_ITEM = re.compile(r"^\s*(?:[-*+]|\d+\.)\s")


def _blank_line_before_lists(text: str) -> str:
    """GitHub renders a list right after a paragraph line; Python-Markdown needs a blank line."""
    out: list[str] = []
    in_code = False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            in_code = not in_code
        if not in_code and line.startswith(" "):
            # GitHub nests lists at 2 spaces, Python-Markdown at 4: double leading indentation
            stripped = line.lstrip(" ")
            line = " " * (2 * (len(line) - len(stripped))) + stripped
        prev = out[-1] if out else ""
        if (not in_code and _LIST_ITEM.match(line) and prev.strip() and not _LIST_ITEM.match(prev)
                and not prev.startswith((" ", "\t", "|"))):
            out.append("")
        out.append(line)
    return "\n".join(out)


def main() -> None:
    text = SOURCE.read_text(encoding="utf-8")
    text = re.sub(r"\]\((?!https?://|#|mailto:)([^)]+)\)", lambda m: f"]({REPO}{m.group(1)})", text)
    text = _blank_line_before_lists(text)
    body = markdown.markdown(text, extensions=["tables", "fenced_code", "sane_lists"])
    html = f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>Product Excel Sync</title>" \
           f"<style>{CSS}</style></head><body>{body}</body></html>"
    with tempfile.TemporaryDirectory() as tmp:
        page = Path(tmp) / "doc.html"
        page.write_text(html, encoding="utf-8")
        subprocess.run([find_browser(), "--headless=new", "--disable-gpu", "--no-pdf-header-footer",
                        f"--user-data-dir={Path(tmp) / 'profile'}",
                        f"--print-to-pdf={TARGET}", page.as_uri()],
                       check=True, capture_output=True, timeout=120)
    print(f"Wrote {TARGET} ({TARGET.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
