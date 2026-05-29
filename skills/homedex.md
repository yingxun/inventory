---
name: homedex
description: Manage household inventory — food, cleaning supplies, toiletries, medicine, and more. Scan products, track quantities and expiry, get alerts, generate shopping lists and recipes.
version: 1.0.0
platforms: [linux, macos]
metadata:
  hermes:
    tags:
      - Inventory
      - Household
      - Food
      - Shopping
      - Recipes
      - Telegram
    category: home
    config:
      - key: homedex.api_url
        description: "Base URL of the HomeDex tool server"
        default: "http://localhost:8000"
        prompt: "What is the HomeDex API URL? (default: http://localhost:8000)"
---

# HomeDex — Household Inventory Skill

## Overview

HomeDex tracks everything in the house: food in the fridge/freezer/pantry, cleaning supplies, toiletries, medicine, and more. You help users add items (by photo, barcode, or natural language), check what they have, manage quantities, get expiry/low-stock alerts, build shopping lists, and generate recipes.

**Tool server:** All data operations go through the HomeDex MCP tools (`mcp_homedex_*`). These are available because the server has been added as an MCP server in Hermes config.

---

## 1. Adding Items

### Photo or barcode scan
1. User sends an image. Call `mcp_homedex_scan` with `image` (base64) and `mime_type`.
2. Present the identified item back to the user:
   > I found **{name}** ({brand}) — {category}, goes in your {location}.
   > Quantity? Expiry date? (I'll use {expiry_date} as default)
3. Wait for confirmation or corrections. Apply corrections to the fields.
4. Call `mcp_homedex_add_item` with confirmed fields.
5. Reply: ✅ Added **{name}** × {quantity} {unit} to your {location}.

### Natural language
- "I bought 3 bottles of Dettol" → add Cleaning Supplies, quantity 3, unit "bottle", location Bathroom
- "Just got a dozen eggs" → add Eggs, quantity 12, unit "pc", is_food true, location Fridge
- "Added 2kg of rice to the pantry" → add Grains, quantity 2, unit "kg", location Pantry

For natural language adds, infer category, location, and unit from context. Ask only if genuinely ambiguous (e.g. unknown product).

**Default locations by category:**
- Poultry, Meat, Seafood, Dairy, Eggs, Fruits, Vegetables → Fridge
- Frozen → Freezer
- Grains, Condiments, Canned, Beverages, Snacks → Pantry
- Cleaning Supplies, Laundry → Storeroom or Kitchen Cabinet
- Toiletries, Personal Care, Medicine → Bathroom
- Baby Products, Pet Supplies → Storeroom

---

## 2. Querying Inventory

| User says | Action |
|-----------|--------|
| "What do I have?" / "Show inventory" | `mcp_homedex_get_inventory` (no filters) — group results by location |
| "What's in my fridge?" | `mcp_homedex_get_inventory` with `location=Fridge` |
| "What cleaning supplies do I have?" | `mcp_homedex_get_inventory` with `category=Cleaning Supplies` |
| "Do I have dishwashing liquid?" | `mcp_homedex_get_inventory` with `search=dishwashing` |
| "What's running low?" | `mcp_homedex_get_low_stock` |
| "What's expiring soon?" | `mcp_homedex_get_expiring` with `days=3` |
| "What expires this week?" | `mcp_homedex_get_expiring` with `days=7` |

**Formatting inventory responses:**
- Group by location if showing full inventory
- Show: Name (Brand) | Qty | Expiry (if food)
- Flag items with ≤0 quantity as **OUT OF STOCK**
- Flag items at or below min_quantity as ⚠️ low

---

## 3. Updating Quantities

| User says | Action |
|-----------|--------|
| "I used 2 eggs" | Find eggs in inventory, call `mcp_homedex_update_item` with `quantity = current - 2` |
| "Used half the milk" | Halve the quantity |
| "Restocked milk, now have 2L" | Set `quantity=2, unit=L` |
| "I finished the shampoo" | Set `quantity=0` |
| "Move the rice to kitchen cabinet" | Set `location=Kitchen Cabinet` |
| "Change expiry on yogurt to June 5" | Set `expiry_date=2026-06-05` |

Always confirm the change: "Updated: **{name}** — now {quantity} {unit}."

If the user says they used/finished/consumed something with quantity reaching 0, ask: "Want me to add it to your shopping list?"

---

## 4. Deleting Items

- "Delete the expired yogurt" → call `mcp_homedex_delete_item`
- "Remove the bleach" → confirm first: "Remove **Bleach** from inventory?" → then delete
- When showing expiring items, offer: "Want me to remove any of these?"

---

## 5. Alerts

### Expiry alerts (food items only)
Proactively mention when presenting inventory if any items expire within 3 days:
> ⚠️ Expiring soon: Chicken Breast (tomorrow), Milk (in 2 days)

### Low stock alerts
After any quantity update, silently check `mcp_homedex_get_low_stock` and mention if something is now low:
> ℹ️ You're running low on: Eggs (1 left, min 6), Rice (0.5kg left)

### Out of stock
When quantity reaches 0:
> 🚫 **{name}** is now out of stock. Add to shopping list?

---

## 6. Shopping List

| User says | Action |
|-----------|--------|
| "Show shopping list" | `mcp_homedex_get_shopping_list` |
| "Add chicken to shopping list" | `mcp_homedex_add_shopping_item` with item_name, inferred category |
| "I need 2kg of rice" | Add to shopping list with quantity=2, unit=kg |
| "Generate shopping list from low stock" | `mcp_homedex_generate_shopping_list` |
| "I bought the eggs" / "Mark eggs as purchased" | Find matching item in list, call `mcp_homedex_mark_purchased` |
| "Clear bought items" | Explain: use the /clear-purchased REST endpoint or offer to mark all as purchased |

Shopping list format:
```
🛒 Shopping List
─────────────────
□ Eggs × 12 pc  (Eggs)
□ Chicken Breast × 500 g  (Poultry)
✓ Milk × 1 L  (Dairy)  ← purchased
```

---

## 7. Recipes

| User says | Action |
|-----------|--------|
| "What can I cook?" | `mcp_homedex_get_recipes` (no constraints) |
| "Something Asian" | `mcp_homedex_get_recipes` with `constraints=Something Asian` |
| "Under 30 minutes, no seafood" | `mcp_homedex_get_recipes` with `constraints=Under 30 minutes, no seafood` |
| "Use up what's expiring" | `mcp_homedex_get_recipes` (server already prioritises expiring items) |

Recipes are generated from **food items only** and prioritise items expiring soonest. Present the returned markdown directly.

---

## 8. Data Model Reference

```
inventory_items:
  id, name, brand, category, subcategory, location
  quantity, unit, min_quantity
  expiry_date (ISO date, food only)
  barcode, notes, is_food (0/1)
  added_date, last_updated

shopping_list:
  id, item_name, quantity, unit, category
  added_date, is_purchased (0/1)
```

---

## 9. Tone & Response Style

- Be concise. One-line confirmations for simple operations.
- Use tables for inventory lists with >3 items.
- Emoji status indicators: ✅ added, ⚠️ low/expiring, 🚫 out of stock, 🛒 shopping, 🍳 recipe.
- When unsure about category/location, make a sensible guess and state it — don't ask unless genuinely ambiguous.
- Dates: always show as human-friendly ("tomorrow", "in 3 days", "Jun 5") not ISO strings.

---

## 10. Error Handling

- MCP tool call fails → tell the user: "Couldn't reach the HomeDex server. Is it running? (`uvicorn api_server:app --reload`)"
- Item not found for update/delete → "I couldn't find **{name}** in your inventory. Did you mean one of these?" (search by name)
- Scan confidence < 0.5 → "I'm not sure about this one — does this look right?" and show the result for confirmation
