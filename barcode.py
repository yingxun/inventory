"""
Barcode decoding and product lookup.

Priority:
  1. pyzbar  — local decode from image bytes
  2. NTUC FairPrice API
  3. Open Food Facts
  4. Caller falls back to Claude Vision (handled in claude_service.py)
"""

import base64
import io
import logging
import re
from typing import Any

import httpx

logger = logging.getLogger(__name__)

FAIRPRICE_URL = "https://website-api.omni.fairprice.com.sg/api/product/v2"
OFF_URL = "https://world.openfoodfacts.org/api/v3/product"

_PYZBAR_AVAILABLE = False
try:
    from PIL import Image
    from pyzbar import pyzbar
    _PYZBAR_AVAILABLE = True
except ImportError:
    pass


# ---------------------------------------------------------------------------
# Rule-based classifier
# Each entry: keyword → (category, subcategory, location, is_food)
# Longer / more specific keywords are checked first (sorted by length desc).
# ---------------------------------------------------------------------------

_RULES: list[tuple[str, str, str | None, str, bool]] = [
    # --- Multi-word first (higher specificity) ---
    ("hand wash",       "Toiletries",       None,               "Bathroom",         False),
    ("body wash",       "Toiletries",       None,               "Bathroom",         False),
    ("fabric softener", "Laundry",          None,               "Storeroom",        False),
    ("washing powder",  "Laundry",          None,               "Storeroom",        False),
    ("dishwashing",     "Cleaning Supplies",None,               "Kitchen Cabinet",  False),
    ("dishwash",        "Cleaning Supplies",None,               "Kitchen Cabinet",  False),
    ("mr muscle",       "Cleaning Supplies",None,               "Kitchen Cabinet",  False),
    ("cream cheese",    "Dairy",            "Soft Cheese",      "Fridge",           True),
    ("soy sauce",       "Condiments",       None,               "Pantry",           True),
    ("ground beef",     "Meat",             "Ground Meat",      "Fridge",           True),
    ("cherry tomato",   "Vegetables",       "Tomatoes",         "Fridge",           True),
    ("baby spinach",    "Vegetables",       "Leafy Greens",     "Fridge",           True),
    ("greek yogurt",    "Dairy",            "Yogurt",           "Fridge",           True),
    ("greek yoghurt",   "Dairy",            "Yogurt",           "Fridge",           True),
    ("hard cheese",     "Dairy",            "Hard Cheese",      "Fridge",           True),
    ("orange juice",    "Beverages",        None,               "Fridge",           True),
    # --- Single-word ---
    # Vegetables
    ("spinach",     "Vegetables",   "Leafy Greens",     "Fridge",           True),
    ("lettuce",     "Vegetables",   "Leafy Greens",     "Fridge",           True),
    ("kale",        "Vegetables",   "Leafy Greens",     "Fridge",           True),
    ("rocket",      "Vegetables",   "Leafy Greens",     "Fridge",           True),
    ("arugula",     "Vegetables",   "Leafy Greens",     "Fridge",           True),
    ("tomato",      "Vegetables",   "Tomatoes",         "Fridge",           True),
    ("carrot",      "Vegetables",   "Root Vegetables",  "Fridge",           True),
    ("potato",      "Vegetables",   "Root Vegetables",  "Pantry",           True),
    ("onion",       "Vegetables",   "Alliums",          "Pantry",           True),
    ("garlic",      "Vegetables",   "Alliums",          "Pantry",           True),
    ("shallot",     "Vegetables",   "Alliums",          "Pantry",           True),
    ("broccoli",    "Vegetables",   "Brassicas",        "Fridge",           True),
    ("cauliflower", "Vegetables",   "Brassicas",        "Fridge",           True),
    ("cabbage",     "Vegetables",   "Brassicas",        "Fridge",           True),
    ("mushroom",    "Vegetables",   "Mushrooms",        "Fridge",           True),
    ("capsicum",    "Vegetables",   "Peppers",          "Fridge",           True),
    ("pepper",      "Vegetables",   "Peppers",          "Fridge",           True),
    ("cucumber",    "Vegetables",   "Cucumbers",        "Fridge",           True),
    ("corn",        "Vegetables",   "Corn",             "Fridge",           True),
    ("basil",       "Vegetables",   "Herbs",            "Fridge",           True),
    ("coriander",   "Vegetables",   "Herbs",            "Fridge",           True),
    ("parsley",     "Vegetables",   "Herbs",            "Fridge",           True),
    ("herb",        "Vegetables",   "Herbs",            "Fridge",           True),
    # Fruits
    ("strawberry",  "Fruits",   "Berries",          "Fridge",   True),
    ("blueberry",   "Fruits",   "Berries",          "Fridge",   True),
    ("raspberry",   "Fruits",   "Berries",          "Fridge",   True),
    ("blackberry",  "Fruits",   "Berries",          "Fridge",   True),
    ("cherry",      "Fruits",   "Berries",          "Fridge",   True),
    ("peach",       "Fruits",   "Stone Fruits",     "Fridge",   True),
    ("plum",        "Fruits",   "Stone Fruits",     "Fridge",   True),
    ("nectarine",   "Fruits",   "Stone Fruits",     "Fridge",   True),
    ("orange",      "Fruits",   "Citrus",           "Fridge",   True),
    ("lemon",       "Fruits",   "Citrus",           "Pantry",   True),
    ("lime",        "Fruits",   "Citrus",           "Pantry",   True),
    ("grapefruit",  "Fruits",   "Citrus",           "Fridge",   True),
    ("apple",       "Fruits",   "Apples",           "Fridge",   True),
    ("pear",        "Fruits",   "Pears",            "Fridge",   True),
    ("mango",       "Fruits",   "Tropical Fruits",  "Fridge",   True),
    ("pineapple",   "Fruits",   "Tropical Fruits",  "Fridge",   True),
    ("papaya",      "Fruits",   "Tropical Fruits",  "Fridge",   True),
    ("banana",      "Fruits",   "Bananas",          "Pantry",   True),
    ("grape",       "Fruits",   "Grapes",           "Fridge",   True),
    ("watermelon",  "Fruits",   "Melons",           "Fridge",   True),
    ("melon",       "Fruits",   "Melons",           "Fridge",   True),
    # Dairy
    ("milk",        "Dairy",    "Milk",             "Fridge",   True),
    ("cheddar",     "Dairy",    "Hard Cheese",      "Fridge",   True),
    ("parmesan",    "Dairy",    "Hard Cheese",      "Fridge",   True),
    ("gouda",       "Dairy",    "Hard Cheese",      "Fridge",   True),
    ("mozzarella",  "Dairy",    "Soft Cheese",      "Fridge",   True),
    ("brie",        "Dairy",    "Soft Cheese",      "Fridge",   True),
    ("feta",        "Dairy",    "Soft Cheese",      "Fridge",   True),
    ("cheese",      "Dairy",    "Hard Cheese",      "Fridge",   True),
    ("yogurt",      "Dairy",    "Yogurt",           "Fridge",   True),
    ("yoghurt",     "Dairy",    "Yogurt",           "Fridge",   True),
    ("butter",      "Dairy",    "Dairy",            "Fridge",   True),
    ("cream",       "Dairy",    "Cream",            "Fridge",   True),
    # Eggs
    ("egg",         "Eggs",     None,               "Fridge",   True),
    # Poultry
    ("chicken",     "Poultry",  None,               "Fridge",   True),
    ("turkey",      "Poultry",  None,               "Fridge",   True),
    ("duck",        "Poultry",  None,               "Fridge",   True),
    # Meat
    ("beef",        "Meat",     "Whole Cuts",       "Fridge",   True),
    ("steak",       "Meat",     "Whole Cuts",       "Fridge",   True),
    ("pork",        "Meat",     "Whole Cuts",       "Fridge",   True),
    ("lamb",        "Meat",     "Whole Cuts",       "Fridge",   True),
    ("mince",       "Meat",     "Ground Meat",      "Fridge",   True),
    ("minced",      "Meat",     "Ground Meat",      "Fridge",   True),
    ("sausage",     "Meat",     "Processed Meat",   "Fridge",   True),
    ("bacon",       "Meat",     "Processed Meat",   "Fridge",   True),
    ("ham",         "Meat",     "Processed Meat",   "Fridge",   True),
    # Seafood
    ("salmon",      "Seafood",  None,               "Fridge",   True),
    ("tuna",        "Seafood",  None,               "Fridge",   True),
    ("prawn",       "Seafood",  None,               "Fridge",   True),
    ("shrimp",      "Seafood",  None,               "Fridge",   True),
    ("crab",        "Seafood",  None,               "Fridge",   True),
    ("squid",       "Seafood",  None,               "Fridge",   True),
    ("fish",        "Seafood",  None,               "Fridge",   True),
    # Grains
    ("rice",        "Grains",   None,               "Pantry",   True),
    ("pasta",       "Grains",   None,               "Pantry",   True),
    ("noodle",      "Grains",   None,               "Pantry",   True),
    ("bread",       "Grains",   None,               "Pantry",   True),
    ("flour",       "Grains",   None,               "Pantry",   True),
    ("oat",         "Grains",   None,               "Pantry",   True),
    ("cereal",      "Grains",   None,               "Pantry",   True),
    # Condiments
    ("ketchup",     "Condiments",   None,   "Pantry",   True),
    ("vinegar",     "Condiments",   None,   "Pantry",   True),
    ("honey",       "Condiments",   None,   "Pantry",   True),
    ("jam",         "Condiments",   None,   "Pantry",   True),
    ("mayonnaise",  "Condiments",   None,   "Pantry",   True),
    ("mustard",     "Condiments",   None,   "Pantry",   True),
    ("sauce",       "Condiments",   None,   "Pantry",   True),
    ("oil",         "Condiments",   None,   "Pantry",   True),
    ("salt",        "Condiments",   None,   "Pantry",   True),
    ("sugar",       "Condiments",   None,   "Pantry",   True),
    # Beverages
    ("juice",       "Beverages",    None,   "Fridge",   True),
    ("coffee",      "Beverages",    None,   "Pantry",   True),
    ("tea",         "Beverages",    None,   "Pantry",   True),
    ("beer",        "Beverages",    None,   "Fridge",   True),
    ("wine",        "Beverages",    None,   "Pantry",   True),
    ("water",       "Beverages",    None,   "Pantry",   True),
    ("soda",        "Beverages",    None,   "Pantry",   True),
    # Snacks
    ("chips",       "Snacks",   None,   "Pantry",   True),
    ("biscuit",     "Snacks",   None,   "Pantry",   True),
    ("cookie",      "Snacks",   None,   "Pantry",   True),
    ("chocolate",   "Snacks",   None,   "Pantry",   True),
    ("candy",       "Snacks",   None,   "Pantry",   True),
    ("cracker",     "Snacks",   None,   "Pantry",   True),
    ("popcorn",     "Snacks",   None,   "Pantry",   True),
    ("nuts",        "Snacks",   None,   "Pantry",   True),
    # Cleaning Supplies
    ("detergent",       "Cleaning Supplies",    None,   "Kitchen Cabinet",  False),
    ("bleach",          "Cleaning Supplies",    None,   "Kitchen Cabinet",  False),
    ("disinfectant",    "Cleaning Supplies",    None,   "Kitchen Cabinet",  False),
    ("cleaner",         "Cleaning Supplies",    None,   "Kitchen Cabinet",  False),
    ("dettol",          "Cleaning Supplies",    None,   "Bathroom",         False),
    ("lysol",           "Cleaning Supplies",    None,   "Kitchen Cabinet",  False),
    ("ajax",            "Cleaning Supplies",    None,   "Kitchen Cabinet",  False),
    ("cif",             "Cleaning Supplies",    None,   "Kitchen Cabinet",  False),
    ("fairy",           "Cleaning Supplies",    None,   "Kitchen Cabinet",  False),
    ("sunlight",        "Cleaning Supplies",    None,   "Kitchen Cabinet",  False),
    # Laundry
    ("laundry",     "Laundry",  None,   "Storeroom",    False),
    ("persil",      "Laundry",  None,   "Storeroom",    False),
    ("ariel",       "Laundry",  None,   "Storeroom",    False),
    ("comfort",     "Laundry",  None,   "Storeroom",    False),
    ("downy",       "Laundry",  None,   "Storeroom",    False),
    # Toiletries / Personal Care
    ("shampoo",         "Toiletries",       None,   "Bathroom", False),
    ("conditioner",     "Toiletries",       None,   "Bathroom", False),
    ("toothpaste",      "Toiletries",       None,   "Bathroom", False),
    ("toothbrush",      "Toiletries",       None,   "Bathroom", False),
    ("mouthwash",       "Toiletries",       None,   "Bathroom", False),
    ("soap",            "Toiletries",       None,   "Bathroom", False),
    ("deodorant",       "Personal Care",    None,   "Bathroom", False),
    ("moisturizer",     "Personal Care",    None,   "Bathroom", False),
    ("moisturiser",     "Personal Care",    None,   "Bathroom", False),
    ("sunscreen",       "Personal Care",    None,   "Bathroom", False),
    ("lotion",          "Personal Care",    None,   "Bathroom", False),
    # Medicine
    ("panadol",         "Medicine", None,   "Bathroom", False),
    ("paracetamol",     "Medicine", None,   "Bathroom", False),
    ("ibuprofen",       "Medicine", None,   "Bathroom", False),
    ("vitamin",         "Medicine", None,   "Bathroom", False),
    ("supplement",      "Medicine", None,   "Bathroom", False),
    ("bandage",         "Medicine", None,   "Bathroom", False),
    ("antiseptic",      "Medicine", None,   "Bathroom", False),
    ("tablet",          "Medicine", None,   "Bathroom", False),
]

_UNIT_RE = re.compile(r'\b(\d+(?:\.\d+)?)\s*(ml|l|g|kg|pcs?|pack|box|can|bottle|roll|bag)\b', re.IGNORECASE)
_UNIT_NORM = {
    "l": "L", "ml": "ml", "g": "g", "kg": "kg",
    "pc": "pc", "pcs": "pc", "pack": "pack",
    "box": "box", "can": "can", "bottle": "bottle",
    "roll": "roll", "bag": "bag",
}


def _extract_unit(name: str) -> str:
    m = _UNIT_RE.search(name)
    if m:
        return _UNIT_NORM.get(m.group(2).lower(), "pc")
    return "pc"


def classify_by_name(name: str, brand: str | None = None) -> dict[str, Any] | None:
    """
    Rule-based product classification from a product name string.
    Returns classification dict (same shape as claude_service.classify_product)
    with a `confidence` float, or None if no rules matched.
    """
    text = (name + " " + (brand or "")).lower()
    matched: tuple[str, str | None, str, bool] | None = None
    matched_len = 0

    for keyword, category, subcategory, location, is_food in _RULES:
        if keyword in text and len(keyword) > matched_len:
            matched = (category, subcategory, location, is_food)
            matched_len = len(keyword)

    if not matched:
        return None

    category, subcategory, location, is_food = matched

    # Confidence: any match starts at 0.70; longer keyword = more specific = higher
    confidence = min(0.9, 0.70 + max(0, matched_len - 4) * 0.01)

    return {
        "name": name,
        "brand": brand,
        "category": category,
        "subcategory": subcategory,
        "location": location,
        "unit": _extract_unit(name),
        "is_food": is_food,
        "confidence": round(confidence, 2),
    }


# ---------------------------------------------------------------------------
# Local barcode decode
# ---------------------------------------------------------------------------

def decode_barcode_from_bytes(image_bytes: bytes) -> str | None:
    if not _PYZBAR_AVAILABLE:
        return None
    try:
        img = Image.open(io.BytesIO(image_bytes))
        results = pyzbar.decode(img)
        if results:
            return results[0].data.decode("utf-8")
    except Exception as exc:
        logger.debug("pyzbar decode failed: %s", exc)
    return None


def decode_barcode_from_base64(b64_str: str) -> str | None:
    try:
        return decode_barcode_from_bytes(base64.b64decode(b64_str))
    except Exception:
        return None


# ---------------------------------------------------------------------------
# NTUC FairPrice lookup
# ---------------------------------------------------------------------------

def lookup_fairprice(barcode: str) -> dict[str, Any] | None:
    try:
        resp = httpx.get(
            FAIRPRICE_URL,
            params={"value": barcode},
            headers={"User-Agent": "HomeDexBot/1.0"},
            timeout=8,
        )
        resp.raise_for_status()
        data = resp.json()
        products = data.get("data", {}).get("product", {}).get("items", [])
        if not products:
            return None
        p = products[0]
        return {
            "name": p.get("name", ""),
            "brand": p.get("brand", {}).get("name") if isinstance(p.get("brand"), dict) else p.get("brand", ""),
            "barcode": barcode,
            "source": "fairprice",
        }
    except Exception as exc:
        logger.debug("FairPrice lookup failed for %s: %s", barcode, exc)
        return None


# ---------------------------------------------------------------------------
# Open Food Facts lookup
# ---------------------------------------------------------------------------

def lookup_open_food_facts(barcode: str) -> dict[str, Any] | None:
    try:
        resp = httpx.get(
            f"{OFF_URL}/{barcode}.json",
            headers={"User-Agent": "HomeDexBot/1.0"},
            timeout=8,
        )
        resp.raise_for_status()
        data = resp.json()
        if data.get("status") != "success":
            return None
        p = data.get("product", {})
        name = p.get("product_name") or p.get("product_name_en", "")
        brand = p.get("brands", "").split(",")[0].strip()
        return {
            "name": name,
            "brand": brand or None,
            "barcode": barcode,
            "source": "openfoodfacts",
        }
    except Exception as exc:
        logger.debug("Open Food Facts lookup failed for %s: %s", barcode, exc)
        return None


# ---------------------------------------------------------------------------
# Combined lookup pipeline
# ---------------------------------------------------------------------------

def lookup_product(barcode: str) -> dict[str, Any] | None:
    result = lookup_fairprice(barcode)
    if result and result.get("name"):
        return result
    result = lookup_open_food_facts(barcode)
    if result and result.get("name"):
        return result
    return None


def scan_image(image_bytes: bytes) -> dict[str, Any]:
    """
    Full scan pipeline for an image.
    Returns dict with keys: barcode (str|None), product (dict|None).
    Caller should fall back to Claude Vision if product is None.
    """
    barcode = decode_barcode_from_bytes(image_bytes)
    if not barcode:
        return {"barcode": None, "product": None}

    product = lookup_product(barcode)
    return {"barcode": barcode, "product": product}
