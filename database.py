import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

DB_PATH = Path(__file__).parent / "data" / "inventory.db"

CATEGORIES = {
    "food": [
        "Poultry", "Meat", "Seafood", "Vegetables", "Fruits",
        "Dairy", "Eggs", "Grains", "Condiments", "Beverages",
        "Snacks", "Frozen", "Canned",
    ],
    "household": [
        "Cleaning Supplies", "Laundry", "Toiletries", "Personal Care",
        "Medicine", "Baby Products", "Pet Supplies",
    ],
    "other": ["Electronics", "Stationery", "Tools", "Miscellaneous"],
}

LOCATIONS = ["Fridge", "Freezer", "Pantry", "Bathroom", "Bedroom", "Storeroom", "Living Room", "Kitchen Cabinet"]

DEFAULT_EXPIRY_DAYS: dict[str, int] = {
    "Poultry": 3, "Meat": 3, "Seafood": 3,
    "Dairy": 7, "Eggs": 7,
    "Vegetables": 5, "Fruits": 5,
    "Frozen": 90,
    "Canned": 365,
    "Grains": 180, "Condiments": 180,
    "Beverages": 30,
    "Snacks": 60,
    "Medicine": 365,
}

# Subcategory overrides — more accurate than category-level defaults
SUBCATEGORY_EXPIRY_DAYS: dict[str, int] = {
    # Vegetables
    "Leafy Greens": 3,       # spinach, lettuce, kale, rocket
    "Tomatoes": 7,
    "Root Vegetables": 14,   # carrots, potatoes, beets
    "Alliums": 21,           # onions, garlic, shallots
    "Brassicas": 5,          # broccoli, cauliflower, cabbage
    "Herbs": 5,
    "Mushrooms": 5,
    "Peppers": 7,
    "Cucumbers": 5,
    "Corn": 3,
    # Fruits
    "Berries": 3,            # strawberries, blueberries, raspberries
    "Stone Fruits": 5,       # peaches, plums, cherries, nectarines
    "Citrus": 14,            # oranges, lemons, limes, grapefruit
    "Apples": 14,
    "Pears": 7,
    "Tropical Fruits": 5,    # mango, pineapple, papaya
    "Bananas": 3,
    "Grapes": 7,
    "Melons": 5,
    # Meat subcategories
    "Ground Meat": 2,        # more perishable than whole cuts
    "Whole Cuts": 4,
    "Processed Meat": 5,     # deli meats, sausages
    # Dairy subcategories
    "Hard Cheese": 21,
    "Soft Cheese": 7,
    "Yogurt": 10,
    "Milk": 7,
    "Cream": 5,
}


def get_expiry_days(category: str, subcategory: str | None = None) -> int | None:
    if subcategory and subcategory in SUBCATEGORY_EXPIRY_DAYS:
        return SUBCATEGORY_EXPIRY_DAYS[subcategory]
    return DEFAULT_EXPIRY_DAYS.get(category)

SCHEMA = """
CREATE TABLE IF NOT EXISTS inventory_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    brand TEXT,
    category TEXT NOT NULL,
    subcategory TEXT,
    location TEXT DEFAULT 'Pantry',
    quantity REAL DEFAULT 1,
    unit TEXT DEFAULT 'pc',
    min_quantity REAL DEFAULT 1,
    expiry_date TEXT,
    added_date TEXT NOT NULL,
    last_updated TEXT NOT NULL,
    barcode TEXT,
    notes TEXT,
    is_food INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS shopping_list (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item_name TEXT NOT NULL,
    quantity REAL DEFAULT 1,
    unit TEXT DEFAULT 'pc',
    category TEXT,
    added_date TEXT NOT NULL,
    is_purchased INTEGER DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_inventory_category ON inventory_items(category);
CREATE INDEX IF NOT EXISTS idx_inventory_location ON inventory_items(location);
CREATE INDEX IF NOT EXISTS idx_inventory_expiry  ON inventory_items(expiry_date);
CREATE INDEX IF NOT EXISTS idx_inventory_barcode ON inventory_items(barcode);
"""


def init_db() -> None:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with get_conn() as conn:
        conn.executescript(SCHEMA)


@contextmanager
def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _now() -> str:
    return datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")


def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    return dict(row)


# ---------------------------------------------------------------------------
# Inventory
# ---------------------------------------------------------------------------

def add_item(
    name: str,
    category: str,
    location: str = "Pantry",
    brand: str | None = None,
    subcategory: str | None = None,
    quantity: float = 1,
    unit: str = "pc",
    min_quantity: float = 1,
    expiry_date: str | None = None,
    barcode: str | None = None,
    notes: str | None = None,
    is_food: bool = False,
) -> int:
    now = _now()
    with get_conn() as conn:
        cur = conn.execute(
            """INSERT INTO inventory_items
               (name, brand, category, subcategory, location, quantity, unit,
                min_quantity, expiry_date, added_date, last_updated, barcode, notes, is_food)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (name, brand, category, subcategory, location, quantity, unit,
             min_quantity, expiry_date, now, now, barcode, notes, int(is_food)),
        )
        return cur.lastrowid


def get_inventory(
    category: str | None = None,
    location: str | None = None,
    search: str | None = None,
    low_stock_only: bool = False,
) -> list[dict]:
    clauses, params = [], []
    if category:
        clauses.append("category = ?")
        params.append(category)
    if location:
        clauses.append("location = ?")
        params.append(location)
    if search:
        clauses.append("(name LIKE ? OR brand LIKE ?)")
        params += [f"%{search}%", f"%{search}%"]
    if low_stock_only:
        clauses.append("quantity <= min_quantity")

    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    with get_conn() as conn:
        rows = conn.execute(
            f"SELECT * FROM inventory_items {where} ORDER BY category, name",
            params,
        ).fetchall()
    return [_row_to_dict(r) for r in rows]


def get_item(item_id: int) -> dict | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM inventory_items WHERE id = ?", (item_id,)).fetchone()
    return _row_to_dict(row) if row else None


def update_item(item_id: int, **fields) -> bool:
    allowed = {
        "name", "brand", "category", "subcategory", "location",
        "quantity", "unit", "min_quantity", "expiry_date", "barcode", "notes",
    }
    updates = {k: v for k, v in fields.items() if k in allowed}
    if not updates:
        return False
    updates["last_updated"] = _now()
    set_clause = ", ".join(f"{k} = ?" for k in updates)
    with get_conn() as conn:
        rowcount = conn.execute(
            f"UPDATE inventory_items SET {set_clause} WHERE id = ?",
            list(updates.values()) + [item_id],
        ).rowcount
    return rowcount > 0


def delete_item(item_id: int) -> bool:
    with get_conn() as conn:
        rowcount = conn.execute("DELETE FROM inventory_items WHERE id = ?", (item_id,)).rowcount
    return rowcount > 0


def get_expiring(days: int = 3) -> list[dict]:
    with get_conn() as conn:
        rows = conn.execute(
            """SELECT * FROM inventory_items
               WHERE expiry_date IS NOT NULL
                 AND expiry_date != ''
                 AND date(expiry_date) <= date('now', ? || ' days')
                 AND date(expiry_date) >= date('now')
               ORDER BY expiry_date""",
            (str(days),),
        ).fetchall()
    return [_row_to_dict(r) for r in rows]


def get_low_stock() -> list[dict]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM inventory_items WHERE quantity <= min_quantity ORDER BY category, name"
        ).fetchall()
    return [_row_to_dict(r) for r in rows]


def find_by_barcode(barcode: str) -> dict | None:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM inventory_items WHERE barcode = ? LIMIT 1", (barcode,)
        ).fetchone()
    return _row_to_dict(row) if row else None


# ---------------------------------------------------------------------------
# Shopping list
# ---------------------------------------------------------------------------

def get_shopping_list(include_purchased: bool = False) -> list[dict]:
    where = "" if include_purchased else "WHERE is_purchased = 0"
    with get_conn() as conn:
        rows = conn.execute(
            f"SELECT * FROM shopping_list {where} ORDER BY category, item_name"
        ).fetchall()
    return [_row_to_dict(r) for r in rows]


def add_shopping_item(
    item_name: str,
    quantity: float = 1,
    unit: str = "pc",
    category: str | None = None,
) -> int:
    with get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO shopping_list (item_name, quantity, unit, category, added_date) VALUES (?,?,?,?,?)",
            (item_name, quantity, unit, category, _now()),
        )
        return cur.lastrowid


def mark_purchased(shopping_id: int) -> bool:
    with get_conn() as conn:
        rowcount = conn.execute(
            "UPDATE shopping_list SET is_purchased = 1 WHERE id = ?", (shopping_id,)
        ).rowcount
    return rowcount > 0


def clear_purchased() -> int:
    with get_conn() as conn:
        rowcount = conn.execute("DELETE FROM shopping_list WHERE is_purchased = 1").rowcount
    return rowcount


def generate_shopping_list_from_low_stock() -> list[dict]:
    low = get_low_stock()
    added = []
    for item in low:
        shortage = max(0, item["min_quantity"] - item["quantity"])
        restock_qty = max(1, shortage)
        sid = add_shopping_item(
            item_name=item["name"],
            quantity=restock_qty,
            unit=item["unit"],
            category=item["category"],
        )
        added.append({"id": sid, "item_name": item["name"], "quantity": restock_qty, "unit": item["unit"]})
    return added


init_db()
