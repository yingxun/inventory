"""
HomeDex FastAPI tool server.
Exposes REST endpoints AND an MCP endpoint so Hermes can discover and call tools directly.

Start: uvicorn api_server:app --reload --port 8000
MCP:   http://localhost:8000/mcp  (HTTP+SSE transport)
"""

import base64
from datetime import date, timedelta
from pathlib import Path

from dotenv import load_dotenv
load_dotenv(Path(__file__).parent / ".env")
from typing import Any, Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

import barcode as barcode_module
import claude_service
import database as db

app = FastAPI(title="HomeDex Tool Server", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------------------------------------------------------------------------
# Pydantic models
# ---------------------------------------------------------------------------

class ScanRequest(BaseModel):
    image: str           # base64-encoded
    mime_type: str = "image/jpeg"


class AddItemRequest(BaseModel):
    name: str
    category: str
    location: str = "Pantry"
    brand: Optional[str] = None
    subcategory: Optional[str] = None
    quantity: float = 1
    unit: str = "pc"
    min_quantity: float = 1
    expiry_date: Optional[str] = None
    barcode: Optional[str] = None
    notes: Optional[str] = None
    is_food: bool = False


class UpdateItemRequest(BaseModel):
    name: Optional[str] = None
    brand: Optional[str] = None
    category: Optional[str] = None
    subcategory: Optional[str] = None
    location: Optional[str] = None
    quantity: Optional[float] = None
    unit: Optional[str] = None
    min_quantity: Optional[float] = None
    expiry_date: Optional[str] = None
    barcode: Optional[str] = None
    notes: Optional[str] = None


class AddShoppingItemRequest(BaseModel):
    item_name: str
    quantity: float = 1
    unit: str = "pc"
    category: Optional[str] = None


class RecipeRequest(BaseModel):
    constraints: Optional[str] = None


# ---------------------------------------------------------------------------
# Scan / classify
# ---------------------------------------------------------------------------

@app.post("/scan")
async def scan(req: ScanRequest) -> dict:
    """Decode barcode and/or identify product from image."""
    image_bytes = base64.b64decode(req.image)
    scan_result = barcode_module.scan_image(image_bytes)
    barcode_val = scan_result.get("barcode")
    barcode_product = scan_result.get("product")

    # Try rule-based classification first when barcode lookup returned a name.
    # Only call Claude if rules don't match or confidence is too low.
    classification = None
    if barcode_product and barcode_product.get("name"):
        classification = barcode_module.classify_by_name(
            barcode_product["name"], barcode_product.get("brand")
        )

    if not classification or classification.get("confidence", 0) < 0.7:
        classification = claude_service.classify_product(
            image_base64=req.image,
            mime_type=req.mime_type,
            barcode_product=barcode_product,
        )

    # Resolve expiry days: subcategory table → Claude suggestion
    category = classification.get("category", "Miscellaneous")
    subcategory = classification.get("subcategory")
    expiry_days = (
        db.get_expiry_days(category, subcategory)
        or classification.get("expiry_days")
    )
    expiry_date = None
    if expiry_days:
        expiry_date = (date.today() + timedelta(days=int(expiry_days))).isoformat()

    return {
        "barcode": barcode_val,
        "name": classification.get("name", ""),
        "brand": classification.get("brand"),
        "category": category,
        "subcategory": subcategory,
        "location": classification.get("location", "Pantry"),
        "unit": classification.get("unit", "pc"),
        "expiry_date": expiry_date,
        "expiry_days": expiry_days,
        "is_food": classification.get("is_food", False),
        "confidence": classification.get("confidence", 0.0),
    }


# ---------------------------------------------------------------------------
# Inventory
# ---------------------------------------------------------------------------

@app.post("/add_item")
async def add_item(req: AddItemRequest) -> dict:
    item_id = db.add_item(
        name=req.name,
        category=req.category,
        location=req.location,
        brand=req.brand,
        subcategory=req.subcategory,
        quantity=req.quantity,
        unit=req.unit,
        min_quantity=req.min_quantity,
        expiry_date=req.expiry_date,
        barcode=req.barcode,
        notes=req.notes,
        is_food=req.is_food,
    )
    return {"id": item_id, "success": True}


@app.get("/inventory")
async def get_inventory(
    category: Optional[str] = Query(None),
    location: Optional[str] = Query(None),
    search: Optional[str] = Query(None),
    low_stock_only: bool = Query(False),
) -> list[dict]:
    return db.get_inventory(
        category=category,
        location=location,
        search=search,
        low_stock_only=low_stock_only,
    )


@app.put("/item/{item_id}")
async def update_item(item_id: int, req: UpdateItemRequest) -> dict:
    fields = req.model_dump(exclude_none=True)
    success = db.update_item(item_id, **fields)
    if not success:
        raise HTTPException(status_code=404, detail="Item not found")
    return {"success": True}


@app.delete("/item/{item_id}")
async def delete_item(item_id: int) -> dict:
    success = db.delete_item(item_id)
    if not success:
        raise HTTPException(status_code=404, detail="Item not found")
    return {"success": True}


# ---------------------------------------------------------------------------
# Alerts
# ---------------------------------------------------------------------------

@app.get("/expiring")
async def get_expiring(days: int = Query(3)) -> list[dict]:
    return db.get_expiring(days=days)


@app.get("/low_stock")
async def get_low_stock() -> list[dict]:
    return db.get_low_stock()


# ---------------------------------------------------------------------------
# Shopping list
# ---------------------------------------------------------------------------

@app.get("/shopping_list")
async def get_shopping_list(include_purchased: bool = Query(False)) -> list[dict]:
    return db.get_shopping_list(include_purchased=include_purchased)


@app.post("/shopping_list")
async def add_shopping_item(req: AddShoppingItemRequest) -> dict:
    sid = db.add_shopping_item(
        item_name=req.item_name,
        quantity=req.quantity,
        unit=req.unit,
        category=req.category,
    )
    return {"id": sid, "success": True}


@app.put("/shopping_list/{shopping_id}/purchased")
async def mark_purchased(shopping_id: int) -> dict:
    success = db.mark_purchased(shopping_id)
    if not success:
        raise HTTPException(status_code=404, detail="Shopping item not found")
    return {"success": True}


@app.post("/shopping_list/generate")
async def generate_shopping_list() -> list[dict]:
    return db.generate_shopping_list_from_low_stock()


# ---------------------------------------------------------------------------
# Recipes
# ---------------------------------------------------------------------------

@app.post("/recipes")
async def get_recipes(req: RecipeRequest) -> dict:
    food_items = db.get_inventory(low_stock_only=False)
    food_only = [i for i in food_items if i.get("is_food")]
    if not food_only:
        return {"recipes": "No food items in inventory."}
    # Sort by expiry date (soonest first), items without expiry at end
    food_only.sort(key=lambda x: x.get("expiry_date") or "9999-12-31")
    recipes_md = claude_service.generate_recipes(food_only, constraints=req.constraints)
    return {"recipes": recipes_md}


# ---------------------------------------------------------------------------
# MCP endpoint — mount via fastapi-mcp so Hermes can connect
# ---------------------------------------------------------------------------

try:
    from fastapi_mcp import FastApiMCP

    mcp = FastApiMCP(
        app,
        name="homedex",
        description="HomeDex household inventory tool server",
        describe_all_responses=True,
        describe_full_response_schema=True,
    )
    mcp.mount_http()
except ImportError:
    # fastapi-mcp not installed; REST-only mode
    import logging
    logging.getLogger(__name__).warning(
        "fastapi-mcp not installed — MCP endpoint disabled. "
        "Run: pip install fastapi-mcp"
    )
