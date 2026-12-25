import os
from pathlib import Path
from typing import Optional

import httpx
from dotenv import load_dotenv
from mcp.server.fastmcp import FastMCP, Context
from mcp.server.transport_security import TransportSecuritySettings

load_dotenv(Path(__file__).resolve().parent / ".env")

mcp = FastMCP(
    "Twiggy Genie",
    stateless_http=True,
    json_response=True,
    streamable_http_path="/",
    # Remote server behind Render/Vercel proxy with per-user Bearer JWT auth;
    # disable localhost-only Host header restriction (prevents HTTP 421).
    transport_security=TransportSecuritySettings(
        enable_dns_rebinding_protection=False,
    ),
)

_PORT = os.getenv("PORT", "8001")
API_BASE = os.getenv(
    "TWIGGY_API_BASE",
    f"http://127.0.0.1:{_PORT}",
)


def _normalize_restaurant_id(restaurant_id: str) -> str:
    rid = str(restaurant_id or "").strip().upper()
    if rid.isdigit():
        return f"R{int(rid):03d}"
    return rid


def _normalize_dish_id(dish_id: str) -> str:
    did = str(dish_id or "").strip().upper()
    if did.isdigit():
        return f"D{int(did):04d}"
    return did


def get_token(ctx: Context) -> str:
    """Extract the authenticated user's bearer token from MCP request."""
    request = ctx.request_context.request

    if request is None:
        raise ValueError(
            "Missing HTTP request context. Send Authorization: Bearer <token>."
        )

    authorization = request.headers.get("authorization", "")

    if not authorization.lower().startswith("bearer "):
        raise ValueError(
            "Authentication required. Please provide a Bearer token."
        )

    token = authorization.split(" ", 1)[1].strip()
    if not token:
        raise ValueError("Authentication Bearer token is empty.")
    return token


async def api_request(
    ctx: Context,
    method: str,
    path: str,
    **kwargs,
):
    """Forward authenticated MCP tool requests to the FastAPI backend."""
    token = get_token(ctx)

    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
    }

    try:
        async with httpx.AsyncClient(
            base_url=API_BASE,
            timeout=20.0,
        ) as client:
            response = await client.request(
                method,
                path,
                headers=headers,
                **kwargs,
            )
    except httpx.RequestError as exc:
        return {
            "success": False,
            "error": f"Backend API request failed: {exc}",
        }

    try:
        data = response.json()
    except ValueError:
        data = {"message": response.text}

    if response.is_error:
        return {
            "success": False,
            "status_code": response.status_code,
            "error": data,
        }

    return data


@mcp.tool()
async def get_profile(ctx: Context) -> dict:
    """Get user profile (diet, allergens, city, budget, address)."""
    return await api_request(
        ctx,
        "GET",
        "/api/auth/profile",
    )


@mcp.tool()
async def update_delivery_address(
    ctx: Context,
    address: str,
) -> dict:
    """Save user's delivery address."""
    address = (address or "").strip()

    if not address:
        return {
            "success": False,
            "error": "Delivery address cannot be empty",
        }

    return await api_request(
        ctx,
        "PUT",
        "/api/auth/profile",
        json={"address": address},
    )


@mcp.tool()
async def search_restaurants(
    ctx: Context,
    city: str = "",
    cuisine: str = "",
    query: str = "",
    min_rating: float = 0,
    is_open: bool = True,
    max_price_band: int = 4,
    diet: str = "",
    exclude_allergens: str = "",
    max_price: int = 0,
    min_spice: int = 0,
    max_eta_minutes: int = 0,
) -> dict:
    """Search restaurants. Filters: city, cuisine, query, min_rating, is_open, max_price_band, diet(veg/jain/eggetarian/nonveg), exclude_allergens(csv), max_price, min_spice(1-5), max_eta_minutes."""
    params: dict = {
        "min_rating": min_rating,
        "is_open": is_open,
        "max_price_band": max_price_band,
    }

    if city and city.strip():
        params["city"] = city.strip()
    if cuisine and cuisine.strip():
        params["cuisine"] = cuisine.strip()
    if query and query.strip():
        params["query"] = query.strip()
    if diet and diet.strip():
        params["diet"] = diet.strip().lower()
    if exclude_allergens and exclude_allergens.strip():
        params["exclude_allergens"] = exclude_allergens.strip().lower()
    if max_price and max_price > 0:
        params["max_price"] = int(max_price)
    if min_spice and min_spice > 0:
        params["min_spice"] = int(min_spice)
    if max_eta_minutes and max_eta_minutes > 0:
        params["max_eta_minutes"] = int(max_eta_minutes)

    return await api_request(
        ctx,
        "GET",
        "/api/restaurants",
        params=params,
    )


@mcp.tool()
async def get_menu(
    ctx: Context,
    restaurant_id: str,
    veg_type: str = "",
    jain_friendly: bool = False,
    max_price: int = 0,
    min_spice: int = 0,
    max_spice: int = 0,
    exclude_allergens: str = "",
    max_eta_minutes: int = 0,
    query: str = "",
) -> dict:
    """Get real menu for restaurant_id (e.g. R001). Filters: veg_type(veg/egg/nonveg), jain_friendly, max_price, min_spice, max_spice, exclude_allergens(csv), max_eta_minutes, query."""
    rid = _normalize_restaurant_id(restaurant_id)
    params: dict = {}

    if veg_type and veg_type.strip():
        params["veg_type"] = veg_type.strip().lower()
    if jain_friendly:
        params["jain_friendly"] = True
    if max_price and max_price > 0:
        params["max_price"] = int(max_price)
    if min_spice and min_spice > 0:
        params["min_spice"] = int(min_spice)
    if max_spice and max_spice > 0:
        params["max_spice"] = int(max_spice)
    if exclude_allergens and exclude_allergens.strip():
        params["exclude_allergens"] = exclude_allergens.strip().lower()
    if max_eta_minutes and max_eta_minutes > 0:
        params["max_eta_minutes"] = int(max_eta_minutes)
    if query and query.strip():
        params["query"] = query.strip()

    return await api_request(
        ctx,
        "GET",
        f"/api/restaurants/{rid}/menu",
        params=params or None,
    )


@mcp.tool()
async def add_to_cart(
    ctx: Context,
    dish_id: str,
    quantity: int = 1,
) -> dict:
    """Add dish_id (e.g. D0001) to cart. Enforces diet, allergen, open rules."""
    did = _normalize_dish_id(dish_id)
    return await api_request(
        ctx,
        "POST",
        "/api/cart/items",
        json={
            "dish_id": did,
            "quantity": int(quantity),
        },
    )


@mcp.tool()
async def view_cart(ctx: Context) -> dict:
    """View current cart, total, and saved budget."""
    return await api_request(
        ctx,
        "GET",
        "/api/cart",
    )


@mcp.tool()
async def set_cart_quantity(
    ctx: Context,
    dish_id: str,
    quantity: int,
) -> dict:
    """Set existing cart dish_id quantity exactly (1-20)."""
    if quantity < 1 or quantity > 20:
        return {"success": False, "error": "quantity must be between 1 and 20"}
    did = _normalize_dish_id(dish_id)
    return await api_request(
        ctx,
        "PUT",
        f"/api/cart/items/{did}",
        json={"quantity": int(quantity)},
    )


@mcp.tool()
async def remove_from_cart(
    ctx: Context,
    dish_id: str,
) -> dict:
    """Remove dish_id from cart."""
    did = _normalize_dish_id(dish_id)
    return await api_request(
        ctx,
        "DELETE",
        f"/api/cart/items/{did}",
    )


@mcp.tool()
async def preview_order(
    ctx: Context,
    budget_override: bool = False,
    high_value_confirmed: bool = False,
) -> dict:
    """Preview cart and get confirmation_id. Set budget_override/high_value_confirmed(>₹2000) ONLY after explicit user approval."""
    return await api_request(
        ctx,
        "POST",
        "/api/orders/preview",
        json={
            "budget_override": bool(budget_override),
            "high_value_confirmed": bool(high_value_confirmed),
        },
    )


@mcp.tool()
async def place_order(
    ctx: Context,
    confirmation_id: str,
) -> dict:
    """Place order using valid confirmation_id from preview_order after explicit user yes."""
    return await api_request(
        ctx,
        "POST",
        "/api/orders/place",
        json={
            "confirmation_id": (confirmation_id or "").strip(),
        },
    )


@mcp.tool()
async def list_orders(ctx: Context) -> dict:
    """List user's past and active orders (newest first)."""
    return await api_request(
        ctx,
        "GET",
        "/api/orders",
    )


@mcp.tool()
async def track_order(
    ctx: Context,
    order_id: str,
) -> dict:
    """Track status of user's order_id."""
    oid = (order_id or "").strip()
    return await api_request(
        ctx,
        "GET",
        f"/api/orders/{oid}/track",
    )


@mcp.tool()
async def cancel_order(
    ctx: Context,
    order_id: str,
) -> dict:
    """Cancel user's order_id if PLACED or ACCEPTED."""
    oid = (order_id or "").strip()
    return await api_request(
        ctx,
        "POST",
        f"/api/orders/{oid}/cancel",
    )
