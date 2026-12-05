"""Shared fixtures and helpers for the product_sync tests."""
from __future__ import annotations

from pathlib import Path

import openpyxl
import pytest

from product_sync.config import (REQUIRED_FARMER_COLUMNS, REQUIRED_PRODUCT_COLUMNS, PROJECT_ROOT,
                                 load_settings)
from product_sync.io_excel import read_table
from product_sync.models import FarmerRecord
from product_sync.normalize import make_size

INPUT_DIR = PROJECT_ROOT / "input_original"
REAL_PRODUCTS = INPUT_DIR / "Product Details XL.xls"
REAL_FARMER = INPUT_DIR / "Farmer Extract XL.xls"

PRODUCT_HEADERS = ["product_id", "item_code", "parent_product_name", "child_product_name", "price",
                   "mrp_price", "stock", "quantity", "unit", "Category", "Sub-category", "Brand"]
FARMER_HEADERS = ["Product name", "Product Category", "Ordered Quantity", "Delivered Qnty", "Unit",
                  "Cost Price", "Pack Size", "Count of Pack", "Sale Price", "MRP"]


@pytest.fixture(scope="session")
def settings():
    return load_settings()


@pytest.fixture(scope="session")
def real_products(settings):
    return read_table(REAL_PRODUCTS, settings.product_cols, REQUIRED_PRODUCT_COLUMNS, source="products")


@pytest.fixture(scope="session")
def real_farmer(settings):
    return read_table(REAL_FARMER, settings.farmer_cols, REQUIRED_FARMER_COLUMNS, source="farmer")


def write_xlsx(path: Path, rows: list[list], title: str = "Sheet1") -> Path:
    """Write rows (first row usually the header) to a real .xlsx file."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = title
    for r in rows:
        ws.append(r)
    wb.save(path)
    return path


def product_row(name, qty=1, unit="kg", price=50, mrp=60, stock=10, category="Veggies & Fruits",
                brand="Sudh Desi", variant="", pid=None, code=None):
    """One catalogue row in PRODUCT_HEADERS order."""
    return [pid, code, name, variant, price, mrp, stock, qty, unit, category, "Vegetables", brand]


def make_catalogue(tmp_path: Path, settings, rows: list[list], name="catalogue.xlsx"):
    path = write_xlsx(tmp_path / name, [PRODUCT_HEADERS] + rows)
    return read_table(path, settings.product_cols, REQUIRED_PRODUCT_COLUMNS, source="products")


def farmer(name, qty=1, unit="kg", category="Vegetables", count=1, sale=50, mrp=60, index=0, row=2):
    """A FarmerRecord built directly, with its pack size computed like records.py does."""
    return FarmerRecord(index=index, row=row, raw={}, name=name, category=category, unit_raw=unit,
                        size=make_size(qty, unit), pack_count=count, delivered_qty=count * qty,
                        sale_price=sale, mrp=mrp)
