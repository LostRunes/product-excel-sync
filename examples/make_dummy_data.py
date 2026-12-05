"""Generate messy dummy data to stress-test the tool.

Writes to examples/dummy/:
  catalogue.xlsx         same column names as the real catalogue, but a title row above the
                         header, different header case, blank rows, odd units and bad values
  farmer_extract.xlsx    deliveries with misspellings, Hindi/local names, reordered words,
                         duplicates, bad prices, unknown units, a blank name...
  custom_catalogue.xlsx  + custom_farmer.xlsx + settings_custom.yaml: completely different
                         column names, to show a new layout needs only a settings file

EXPECTED (below) is the outcome a careful person would choose for every farmer row; the test
suite (tests/test_dummy_scenarios.py) checks the tool against it.

    python examples/make_dummy_data.py [output folder]
"""
from __future__ import annotations

import sys
from pathlib import Path

from openpyxl import Workbook

HERE = Path(__file__).resolve().parent

CAT_HEADERS = ["Product_ID", "PARENT_PRODUCT_NAME", "child_product_name", "item_code", "Price", "mrp_price",
               "stock", "quantity", "unit", "type", "category", "Sub-category", "Brand", "Status"]

# (parent name, child name, item_code, price, mrp, stock, quantity, unit, category, sub-category, brand)
CATALOGUE = [
    ("Tomato - Natural", "आधा किलो", "T-500", 40, 45, 10, 500, "gm", "Veggies & Fruits", "Vegetables", "Sudh Desi"),
    ("Tomato - Natural", "एक किलो", "T-1000", 75, 80, 5, 1, "Kg ", "Veggies & Fruits", "Vegetables", "Sudh Desi"),
    ("Potato (Desi) - Natural", "एक किलो", "P-1000", 35, 40, 20, 1, "kg", "Veggies & Fruits", "Vegetables", "Sudh Desi"),
    ("Onion - Red", "1 kg", "ON-R", 40, 45, 30, 1, "kg", "Veggies & Fruits", "Vegetables", "Sudh Desi"),
    ("Onion - White", "1 kg", "ON-W", 50, 55, 3, 1, "kg", "Veggies & Fruits", "Vegetables", "Sudh Desi"),
    ("Lady Finger / Bhindi - Natural", "ढाई सौ ग्राम", "LF-250", 30, 35, 0, 250, "gms", "Veggies & Fruits", "Vegetables", "Sudh Desi"),
    ("Lady Finger / Bhindi - Natural", "आधा किलो", "LF-500", 55, 60, 2, 500, "gm", "Veggies & Fruits", "Vegetables", "Sudh Desi"),
    ("Coriander Leaves (Dhania)", "-", "COR-1", 15, 20, 50, 1, "Bundle", "Veggies & Fruits", "Leafy Vegetables", "Sudh Desi"),
    ("Bottle Gourd (Lauki)", "एक", "BG-1", 40, 45, 4, 1, "Piece", "Veggies & Fruits", "Vegetables", "Sudh Desi"),
    ("Green Chilli", "सौ ग्राम", "GC-100", 10, 12, 8, 100, "gm", "Veggies & Fruits", "Vegetables", "Sudh Desi"),
    ("Banana - Robusta", "1 dozen", "BAN-12", 60, 65, 6, 1, "Dozen", "Veggies & Fruits", "Fruits", "Sudh Desi"),
    ("Mango Pickle - Homemade", "250 gm", "MP-250", 120, 130, 15, 250, "gm", "Groceries", "Pickles", "Sudh Desi"),
    ("Tomato Ketchup", "500 gm", "TK-500", 99, 110, 12, 500, "gm", "Groceries", "Sauces", "Sudh Desi"),
    ("A2 Cow Milk", "आधा लीटर", "MILK-500", 45, 45, 9999500, 500, "ml", "A2 Milk", "Fresh A2 Milk", "Sudh Desi"),
    ("A2 Cow Milk", "एक लीटर", "MILK-1000", 88, 90, 9999100, 1, "ltr", "A2 Milk", "Fresh A2 Milk", "Sudh Desi"),
    ("Carrot - Ooty", "आधा किलो", "CAR-500", 30, 35, 7, 500, "gm", "Veggies & Fruits", "Vegetables", "Sudh Desi"),
    ("Carrot", "1 kg", "OLD-CAR", 50, 50, 10, 1, "kg", "Not Used", "Not Used", "Not Used Brand"),
    ("Cucumber", "1 kg", "CUC-1", 50, 60, 4, 1, "KG", "Veggies & Fruits", "Salads", "Sudh Desi"),
    ("Baby Spinach (Tue-Fri)", "", "OLD-BSP", 48, 50, 100, 1, "Bundle", "Not Used", "Not Used", "Not Used Brand"),
    ("Sweet Potato - Natural", "एक किलो", "SP-1000", 55, 60, 9, 1, "kg", "Veggies & Fruits", "Vegetables", "Sudh Desi"),
    ("Garlic - Peeled", "200 gm", "GAR-200", 70, 80, 5, 200, "gm", "Veggies & Fruits", "Vegetables", "Sudh Desi"),
    ("Ginger", "ढाई सौ ग्राम", "GIN-250", "₹45", 50, None, 250, "gm", "Veggies & Fruits", "Vegetables", "Sudh Desi"),
    ("Pomegranate (Anar)", "आधा किलो", "POM-500", 90, 85, 3, 500, "gm", "Veggies & Fruits", "Fruits", "Sudh Desi"),
    ("Pomegranate (Anar)", "एक किलो", "POM-1000", 170, 180, 2, 1, "kg", "Veggies & Fruits", "Fruits", "Sudh Desi"),
    ("Methi / Fenugreek Leaves", "-", "METHI-1", 20, 25, 30, 1, "Bundle", "Veggies & Fruits", "Leafy Vegetables", "Sudh Desi"),
    ("Eggs - Desi", "6 pieces", "EGG-6", 72, 80, 10, 6, "Piece", "Dairy Products", "All Products", "Sudh Desi"),
    ("Eggs - Desi", "12 pieces", "EGG-12", 140, 150, 4, 12, "Piece", "Dairy Products", "All Products", None),
    ("Kanji Drink (Carrot) - Natural", "250 ml", "KANJI-C", 99, 130, 5, 250, "ml", "Ready to Eat", "Drinks", "Sudh Desi"),
]

FARMER_HEADERS = ["product name ", "Product Category", "Ordered Quantity", "DELIVERED QNTY", "Unit", "Cost Price",
                  "Pack Size", "Count of Pack", "Sale Price", "MRP"]

# (name, category, ordered, delivered, unit, cost, pack size, count, sale price, mrp, expected status,
#  expected catalogue item_code or None, why)
FARMER = [
    ("Tomatos", "Vegetables", 3, 3, "kg", 50, 1, 3, 72, 80, "MATCHED", "T-1000", "plural spelling slip, 1 kg pack"),
    ("Tamatar", "Vegetables", 2, 2, "Kg", 50, 0.5, 4, 38, 45, "MATCHED", "T-500", "Hindi synonym, 500 gm pack"),
    ("Aloo", "Vegetables", 10, 10, "kg", 25, 1, 10, 34, 40, "MATCHED", "P-1000", "Hindi synonym for potato"),
    ("Red Onion", "Vegetables", 5, 5, "kg", 30, 1, 5, 42, 45, "MATCHED", "ON-R", "word order + meaningful suffix"),
    ("Onion", "Vegetables", 5, 5, "kg", 30, 1, 5, 42, 45, "REVIEW", None, "red or white? ambiguous"),
    ("Bhindi", "Vegetables", 2, 2, "kg", 40, 0.25, 8, 30, 35, "MATCHED", "LF-250", "local name, 250 gm pack"),
    ("Dhaniya Patta", "Leafy Vegetables", 20, 20, "Bundle", 10, 1, 20, 15, 20, "MATCHED", "COR-1",
     "Hindi for coriander leaves"),
    ("Lauki", "Vegetables", 4, 4, "Piece", 30, 1, 4, 40, 45, "REVIEW", None, "two Lauki rows with different prices"),
    ("Bottle Gourd", "Vegetables", 2, 2, "Piece", 30, 1, 2, 42, 45, "REVIEW", None, "conflicts with the Lauki row"),
    ("Green Chilly", "Vegetables", 0.5, 0.5, "gm", 60, 100, 5, 10, 12, "MATCHED", "GC-100",
     "chilly/chilli spelling; Pack Size given in gm"),
    ("Banana", "Fruits", 2, 2, "Dozen", 50, 1, 2, 60, 65, "REVIEW", None, "catalogue only has Robusta: confirm"),
    ("Mango", "Fruits", 10, 10, "kg", 80, 1, 10, 120, 130, "UNMATCHED", None, "only Mango Pickle exists"),
    ("Carrot", "Vegetables", 1, 1, "kg", 30, 0.5, 2, 30, 35, "REVIEW", None, "active row is Carrot - Ooty"),
    ("Desi Eggs", "Eggs", 2, 2, "Dozen", 120, 1, 2, 140, 150, "MATCHED", "EGG-12", "1 dozen = 12 pieces"),
    ("Ginger", "Vegetables", 1, 1, "kg", 120, 0.25, 4, 45, 50, "REVIEW", None, "existing stock blank"),
    ("Pomegranate", "Fruits", 2, 2, "kg", 120, 1, 2, "₹190", "180/-", "REVIEW", None, "Sale Price > MRP"),
    ("Cucumber", "Salads", 4, 4, "kg", 30, 1, 4, None, 60, "MATCHED", "CUC-1", "Sale Price blank: price kept"),
    ("Methi", "Leafy Vegetables", 10, 10, "Bundle", 12, 1, 10, 20, 25, "MATCHED", "METHI-1", "synonym fenugreek"),
    ("Tomato", "Vegetables", 2, 2, "kg", 50, 1, 2, 72, 80, "MATCHED", "T-1000", "second delivery, same price"),
    (None, "Vegetables", 1, 1, "kg", 10, 1, 1, 10, 10, "SKIPPED", None, "blank product name"),
    ("Dragon Fruit", "Fruits", 3, 3, "kg", 150, 0.5, 6, 199, 220, "UNMATCHED", None, "new product"),
    ("Spinach", "Leafy Vegetables", 5, 5, "Bundle", 20, 1, 5, 30, 35, "REVIEW", None, "only inactive Baby Spinach"),
    ("Sweet Potato", "Vegetables", 3, 3, "Pkt", 40, 1, 3, 55, 60, "REVIEW", None, "unknown unit 'Pkt'"),
    ("A2 Cow Milk", "Dairy", 10, 10, "ltr", 70, 1, 10, 88, 90, "MATCHED", "MILK-1000", "placeholder stock not added"),
    ("Garlic Peeled", "Vegetables", 1, 1, "kg", 200, 0.4, 2.5, 70, 80, "REVIEW", None, "2.5 packs is not whole"),
    ("Kanji Drink", "Drinks", 1000, 1000, "ml", 50, 250, 4, 99, 130, "MATCHED", "KANJI-C",
     "farmer explicitly delivers the drink; Pack Size given in ml"),
    ("Coconut", "Fruits", 10, 10, "Piece", 25, 1, 10, "abc", 40, "UNMATCHED", None, "new product; bad price"),
]

EXPECTED = {(r[0] or ""): (r[10], r[11]) for r in FARMER}
EXPECTED_COUNTS = {s: sum(1 for r in FARMER if r[10] == s) for s in ("MATCHED", "REVIEW", "UNMATCHED", "SKIPPED")}


def write_catalogue(path: Path) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "Catalogue"
    ws.append(["Sudh Desi product export (dummy data)"])
    ws.append([])
    ws.append(CAT_HEADERS)
    for i, (parent, child, code, price, mrp, stock, qty, unit, cat, sub, brand) in enumerate(CATALOGUE, start=1):
        ws.append([1000 + i, parent, child, code, price, mrp, stock, qty, unit, "child_product", cat, sub, brand,
                   "Enabled"])
        if i == 10:
            ws.append([])     # a blank row in the middle
    notes = wb.create_sheet("Notes")
    notes.append(["This sheet must survive untouched"])
    wb.save(path)


def write_farmer(path: Path) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "Deliveries"
    ws.append(FARMER_HEADERS)
    for row in FARMER:
        ws.append(list(row[:10]))
    wb.save(path)


# ---- second layout: completely different column names --------------------------------
CUSTOM_CAT_HEADERS = ["SKU", "Item Name", "Pack", "Selling Price", "List Price", "On Hand", "Size", "UOM",
                      "Department", "Active Brand"]
CUSTOM_CATALOGUE = [
    ("SKU-1", "Tomato", "1 kg", 75, 80, 5, 1, "kg", "Veggies & Fruits", "Sudh Desi"),
    ("SKU-2", "Potato", "1 kg", 35, 40, 20, 1, "kg", "Veggies & Fruits", "Sudh Desi"),
    ("SKU-3", "Coriander", "bunch", 15, 20, 50, 1, "Bundle", "Veggies & Fruits", "Sudh Desi"),
]
CUSTOM_FARMER_HEADERS = ["Item", "Type", "Qty Received", "UOM", "Pack Weight", "Packs", "Our Price", "Max Retail Price"]
CUSTOM_FARMER = [
    ("Tamatar", "Vegetables", 3, "kg", 1, 3, 70, 80),
    ("Aloo", "Vegetables", 5, "kg", 1, 5, 33, 40),
    ("Dhania", "Leafy Vegetables", 10, "Bundle", 1, 10, 14, 20),
    ("Brinjal", "Vegetables", 2, "kg", 0.5, 4, 30, 35),
]
CUSTOM_SETTINGS = """# Settings for a catalogue with different column names: only this file changes, no code.
paths:
  products: custom_catalogue.xlsx
  farmer: custom_farmer.xlsx
  output_dir: output
  updated_products_name: Catalogue - Updated.xlsx
  report_name: Update Report.xlsx
products:
  sheet: null
  columns: {name: Item Name, variant_name: Pack, item_code: SKU, price: Selling Price, mrp: List Price,
            stock: On Hand, quantity: Size, unit: UOM, category: Department, brand: Active Brand}
  inactive_values: {Department: ["Not Used"]}
farmer:
  sheet: null
  columns: {name: Item, category: Type, delivered_qty: Qty Received, unit: UOM, pack_size: Pack Weight,
            pack_count: Packs, sale_price: Our Price, mrp: Max Retail Price}
update: {stock_mode: packs}
matching:
  category_guard: {enabled: false}
"""


def write_custom(folder: Path) -> None:
    wb = Workbook()
    ws = wb.active
    ws.append(CUSTOM_CAT_HEADERS)
    for r in CUSTOM_CATALOGUE:
        ws.append(list(r))
    wb.save(folder / "custom_catalogue.xlsx")
    wb = Workbook()
    ws = wb.active
    ws.append(CUSTOM_FARMER_HEADERS)
    for r in CUSTOM_FARMER:
        ws.append(list(r))
    wb.save(folder / "custom_farmer.xlsx")
    (folder / "settings_custom.yaml").write_text(CUSTOM_SETTINGS, encoding="utf-8")


def main(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    write_catalogue(folder / "catalogue.xlsx")
    write_farmer(folder / "farmer_extract.xlsx")
    write_custom(folder)
    return folder


if __name__ == "__main__":
    out = main(Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "dummy")
    print(f"Dummy data written to {out}")
