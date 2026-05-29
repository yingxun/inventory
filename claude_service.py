"""
Claude API calls: product classification, recipe generation, shopping list generation.
Uses claude-sonnet-4-20250514 with prompt caching on the system prompt.
"""

import json
import os
from datetime import date, timedelta
from typing import Any

import anthropic

MODEL = "claude-sonnet-4-20250514"

_client: anthropic.Anthropic | None = None


def _get_client() -> anthropic.Anthropic:
    global _client
    if _client is None:
        _client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
    return _client


# ---------------------------------------------------------------------------
# System prompts (cached — 1-hour TTL via cache_control)
# ---------------------------------------------------------------------------

_CLASSIFY_SYSTEM = """\
You are a household inventory classification assistant. Given a product image or text description, \
identify the item and return structured JSON.

Categories (food): Poultry, Meat, Seafood, Vegetables, Fruits, Dairy, Eggs, Grains, \
Condiments, Beverages, Snacks, Frozen, Canned.
Categories (household): Cleaning Supplies, Laundry, Toiletries, Personal Care, Medicine, \
Baby Products, Pet Supplies.
Categories (other): Electronics, Stationery, Tools, Miscellaneous.

Storage locations: Fridge, Freezer, Pantry, Bathroom, Bedroom, Storeroom, Living Room, Kitchen Cabinet.

For subcategory, use these specific values when applicable:
Vegetables: Leafy Greens, Tomatoes, Root Vegetables, Alliums, Brassicas, Herbs, Mushrooms, Peppers, Cucumbers, Corn.
Fruits: Berries, Stone Fruits, Citrus, Apples, Pears, Tropical Fruits, Bananas, Grapes, Melons.
Meat: Ground Meat, Whole Cuts, Processed Meat.
Dairy: Hard Cheese, Soft Cheese, Yogurt, Milk, Cream.
Other categories: use a concise descriptive subcategory or null.

Default expiry days by category (food only — null for non-food except Medicine=365):
Poultry/Meat/Seafood: 3, Dairy/Eggs: 7, Vegetables/Fruits: 5, Frozen: 90, Canned: 365,
Grains/Condiments: 180, Beverages: 30, Snacks: 60, Medicine: 365.

Return ONLY valid JSON — no markdown, no explanation. Schema:
{
  "name": "string",
  "brand": "string or null",
  "category": "string",
  "subcategory": "string or null",
  "location": "string",
  "unit": "string (pc/g/kg/ml/L/bottle/box/pack/roll/bag/can)",
  "expiry_days": "integer or null",
  "is_food": "boolean",
  "confidence": "float 0-1"
}"""

_RECIPE_SYSTEM = """\
You are a creative home cook assistant. Given a list of food items (with quantities and expiry dates), \
generate 3 practical recipes that prioritise ingredients expiring soonest. \
Format output as clean markdown with: recipe name, prep+cook time, servings, ingredients list, \
and numbered steps. Be concise."""

_SHOPPING_SYSTEM = """\
You are a shopping list assistant. Given low-stock items and an optional user request, \
generate a structured shopping list as JSON array. Each object: \
{"item_name": str, "quantity": number, "unit": str, "category": str}. \
Return ONLY the JSON array."""


# ---------------------------------------------------------------------------
# Product classification
# ---------------------------------------------------------------------------

def classify_product(
    image_base64: str | None = None,
    mime_type: str = "image/jpeg",
    text_description: str | None = None,
    barcode_product: dict | None = None,
) -> dict[str, Any]:
    """
    Identify and classify a product. At least one of image_base64 or text_description required.
    barcode_product may provide a name/brand hint from barcode lookup.
    """
    client = _get_client()

    content: list[dict] = []

    if image_base64:
        content.append({
            "type": "image",
            "source": {"type": "base64", "media_type": mime_type, "data": image_base64},
        })

    hint = ""
    if barcode_product:
        hint = f"\nBarcode lookup result (use as hint): name={barcode_product.get('name')}, brand={barcode_product.get('brand')}"

    user_text = (text_description or "Identify this product from the image.") + hint
    content.append({"type": "text", "text": user_text})

    response = client.messages.create(
        model=MODEL,
        max_tokens=512,
        temperature=0.1,
        system=[{
            "type": "text",
            "text": _CLASSIFY_SYSTEM,
            "cache_control": {"type": "ephemeral"},
        }],
        messages=[{"role": "user", "content": content}],
    )

    raw = response.content[0].text.strip()
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        # try to extract JSON from partial response
        start, end = raw.find("{"), raw.rfind("}")
        if start != -1 and end != -1:
            return json.loads(raw[start:end + 1])
        raise ValueError(f"Claude returned non-JSON: {raw[:200]}")


# ---------------------------------------------------------------------------
# Recipe generation
# ---------------------------------------------------------------------------

def generate_recipes(
    food_items: list[dict],
    constraints: str | None = None,
) -> str:
    """
    food_items: list of inventory dicts (name, quantity, unit, expiry_date)
    Returns markdown string with 3 recipes.
    """
    client = _get_client()

    today = date.today()
    items_text = []
    for item in food_items:
        expiry_str = ""
        if item.get("expiry_date"):
            try:
                exp = date.fromisoformat(item["expiry_date"][:10])
                days_left = (exp - today).days
                expiry_str = f" [expires in {days_left}d]"
            except ValueError:
                pass
        items_text.append(
            f"- {item['name']}"
            f"{' (' + item['brand'] + ')' if item.get('brand') else ''}"
            f": {item['quantity']} {item['unit']}{expiry_str}"
        )

    prompt = "Available food items:\n" + "\n".join(items_text)
    if constraints:
        prompt += f"\n\nConstraints: {constraints}"

    response = client.messages.create(
        model=MODEL,
        max_tokens=1500,
        temperature=0.7,
        system=[{
            "type": "text",
            "text": _RECIPE_SYSTEM,
            "cache_control": {"type": "ephemeral"},
        }],
        messages=[{"role": "user", "content": prompt}],
    )
    return response.content[0].text


# ---------------------------------------------------------------------------
# Shopping list generation
# ---------------------------------------------------------------------------

def generate_shopping_list(
    low_stock_items: list[dict],
    user_request: str | None = None,
) -> list[dict[str, Any]]:
    """
    Returns list of dicts: {item_name, quantity, unit, category}
    """
    client = _get_client()

    items_text = "\n".join(
        f"- {i['name']} ({i['category']}): have {i['quantity']} {i['unit']}, need {i['min_quantity']}"
        for i in low_stock_items
    )
    prompt = f"Low-stock items:\n{items_text}"
    if user_request:
        prompt += f"\n\nAdditional request: {user_request}"

    response = client.messages.create(
        model=MODEL,
        max_tokens=800,
        temperature=0.3,
        system=[{
            "type": "text",
            "text": _SHOPPING_SYSTEM,
            "cache_control": {"type": "ephemeral"},
        }],
        messages=[{"role": "user", "content": prompt}],
    )

    raw = response.content[0].text.strip()
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        start, end = raw.find("["), raw.rfind("]")
        if start != -1 and end != -1:
            return json.loads(raw[start:end + 1])
        return []
