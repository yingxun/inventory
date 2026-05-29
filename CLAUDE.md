# HomeDex Bot

## What This Is
Household inventory tracking Telegram bot.
Built on Hermes Agent + FastAPI + SQLite + Claude API.

## Stack
- Hermes Agent (agent shell, Telegram interface via `hermes gateway`)
- FastAPI (tool server — Hermes calls it via MCP at `/mcp`)
- SQLite (inventory storage at `data/inventory.db`)
- claude-sonnet-4-20250514 (vision classification + recipes)
- pyzbar (barcode decoding)
- NTUC FairPrice + Open Food Facts (product lookup)
- fastapi-mcp (exposes REST endpoints as MCP tools)

## File Structure
```
inventory/
├── api_server.py       FastAPI + MCP server (uvicorn entry point)
├── database.py         SQLite CRUD — inventory_items + shopping_list tables
├── barcode.py          pyzbar decode → FairPrice → OpenFoodFacts pipeline
├── claude_service.py   Claude API calls (classify, recipes, shopping list)
├── skills/
│   └── homedex.md    Hermes skill — install to ~/.hermes/skills/homedex/SKILL.md
├── hermes.config.json  Reference config — merge into ~/.hermes/config.yaml
├── requirements.txt
└── data/
    └── inventory.db    Created automatically on first run
```

## Status
- [x] database.py
- [x] barcode.py
- [x] claude_service.py
- [x] api_server.py
- [x] skills/homedex.md
- [x] hermes.config.json

## Key Decisions
- Hermes connects to the FastAPI server via MCP (HTTP transport at `/mcp`) — tools are auto-discovered, no custom plugin code needed
- fastapi-mcp wraps all FastAPI endpoints as MCP tools; if not installed, server falls back to REST-only
- Barcode pipeline: pyzbar (local) → NTUC FairPrice → Open Food Facts → Claude Vision fallback
- Food items track expiry; non-food don't (except Medicine — 365-day default)
- Location tracked per item; default location inferred from category
- min_quantity per item drives low-stock alerts and shopping list auto-generation
- Claude prompts use `cache_control: ephemeral` on system prompts for 1-hour prompt caching

## Setup
```bash
# 1. Dependencies
pip install -r requirements.txt
brew install zbar            # macOS — OR — sudo apt-get install libzbar0  (Linux)

# 2. Secrets
cat >> ~/.hermes/.env << 'EOF'
ANTHROPIC_API_KEY=sk-ant-...
TELEGRAM_BOT_TOKEN=...
TELEGRAM_ALLOWED_USERS=123456789
EOF

# 3. Merge into ~/.hermes/config.yaml  (see hermes.config.json for the YAML sections)
#    Add: mcp_servers.homedex + skills.config.homedex

# 4. Install skill
mkdir -p ~/.hermes/skills/homedex
cp skills/homedex.md ~/.hermes/skills/homedex/SKILL.md

# 5. Start tool server
uvicorn api_server:app --reload --port 8000

# 6. Start Hermes Telegram gateway (separate terminal)
hermes gateway
```

## API Endpoints
| Method | Path | Description |
|--------|------|-------------|
| POST | /scan | Image → product identification |
| POST | /add_item | Add inventory item |
| GET | /inventory | Query items (filter by category/location/search) |
| PUT | /item/{id} | Update item fields |
| DELETE | /item/{id} | Remove item |
| GET | /expiring | Items expiring within N days |
| GET | /low_stock | Items at or below min_quantity |
| GET | /shopping_list | Get shopping list |
| POST | /shopping_list | Add item to shopping list |
| PUT | /shopping_list/{id}/purchased | Mark item purchased |
| POST | /shopping_list/generate | Auto-generate from low-stock items |
| POST | /recipes | Generate recipes from food inventory |
| GET | /mcp | MCP endpoint (auto-exposes all above as MCP tools) |

## Environment Variables
```
ANTHROPIC_API_KEY=       # Required — Claude API
TELEGRAM_BOT_TOKEN=      # Required — Telegram bot
TELEGRAM_ALLOWED_USERS=  # Required — your Telegram user ID
```

## Categories
**Food:** Poultry, Meat, Seafood, Vegetables, Fruits, Dairy, Eggs, Grains, Condiments, Beverages, Snacks, Frozen, Canned
**Household:** Cleaning Supplies, Laundry, Toiletries, Personal Care, Medicine, Baby Products, Pet Supplies
**Other:** Electronics, Stationery, Tools, Miscellaneous

## Default Expiry (food only)
Poultry/Meat/Seafood: 3d · Dairy/Eggs: 7d · Vegetables/Fruits: 5d · Frozen: 90d · Canned: 365d · Grains/Condiments: 180d · Beverages: 30d · Snacks: 60d · Medicine: 365d
