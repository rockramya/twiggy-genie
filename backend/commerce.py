import asyncio
import hashlib
import json
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from database import get_db, SessionLocal
from models import User, CartItem, Order, OrderItem, OrderConfirmation
from auth import get_current_user
from data_loader import (
    get_restaurant,
    get_dish,
    normalize_dish_id,
    estimate_eta_minutes,
)

router = APIRouter(prefix="/api", tags=["Commerce"])

ORDER_STATES = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]


class AddCartItemRequest(BaseModel):
    dish_id: str
    quantity: int = Field(default=1, ge=1, le=20)


class SetCartQuantityRequest(BaseModel):
    quantity: int = Field(ge=1, le=20)


class PreviewRequest(BaseModel):
    # This means the user explicitly accepts a total above their profile budget.
    budget_override: bool = False
    # This means the user explicitly reconfirms an order above ₹2,000.
    high_value_confirmed: bool = False


class PlaceOrderRequest(BaseModel):
    confirmation_id: str


def _norm_set(values):
    return {str(v).strip().lower() for v in (values or []) if str(v).strip()}


def validate_dish(user: User, dish: dict):
    diet = (user.diet or "veg").strip().lower()
    veg_type = str(dish.get("veg_type", "")).strip().lower()

    if diet == "veg" and veg_type != "veg":
        raise HTTPException(
            status_code=400,
            detail=f"'{dish.get('name', dish.get('id'))}' is {veg_type} and violates your vegetarian diet",
        )
    if diet == "jain" and (veg_type != "veg" or not dish.get("jain_friendly", False)):
        raise HTTPException(
            status_code=400,
            detail=f"'{dish.get('name', dish.get('id'))}' violates your Jain dietary requirements",
        )
    if diet == "eggetarian" and veg_type not in {"veg", "egg"}:
        raise HTTPException(
            status_code=400,
            detail=f"'{dish.get('name', dish.get('id'))}' is {veg_type} and violates your eggetarian diet",
        )
    if diet == "nonveg" and veg_type not in {"veg", "egg", "nonveg"}:
        raise HTTPException(
            status_code=400,
            detail=f"'{dish.get('name', dish.get('id'))}' violates your dietary profile",
        )

    user_allergens = _norm_set(user.allergens)
    if user_allergens:
        raw_allergens = dish.get("allergens")
        if raw_allergens is None:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Allergen information is unavailable for '{dish.get('name', dish.get('id'))}'. "
                    "Cannot verify safety against your declared allergens."
                ),
            )
        dish_allergens = _norm_set(raw_allergens)
        overlap = user_allergens.intersection(dish_allergens)
        if overlap:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"'{dish.get('name', dish.get('id'))}' contains a declared allergen: "
                    f"{', '.join(sorted(overlap))}"
                ),
            )


def validate_restaurant(restaurant_id: str):
    restaurant = get_restaurant(restaurant_id)
    if not restaurant:
        raise HTTPException(status_code=404, detail="Restaurant not found")
    if not restaurant.get("is_open", False):
        raise HTTPException(
            status_code=400,
            detail=f"Restaurant '{restaurant.get('name', restaurant_id)}' is currently closed",
        )
    return restaurant


def get_user_cart(db: Session, user: User):
    return db.query(CartItem).filter(CartItem.user_id == user.id).all()


def calculate_cart(db: Session, user: User):
    items = get_user_cart(db, user)
    result = []
    total = 0

    for item in items:
        dish = get_dish(item.dish_id)
        if not dish:
            raise HTTPException(status_code=400, detail=f"Invalid dish in cart: {item.dish_id}")

        # Revalidate every cart item at view/preview/place time, not only add time.
        validate_dish(user, dish)
        restaurant = validate_restaurant(item.restaurant_id)

        unit_price = int(dish["price"])
        subtotal = unit_price * int(item.quantity)
        total += subtotal
        prep_minutes = dish.get("prep_minutes")
        eta_minutes = estimate_eta_minutes(restaurant, prep_minutes)

        result.append({
            "dish_id": dish["id"],
            "restaurant_id": restaurant["id"],
            "restaurant_name": restaurant.get("name"),
            "restaurant_cuisine": restaurant.get("cuisine"),
            "name": dish["name"],
            "quantity": int(item.quantity),
            "unit_price": unit_price,
            "subtotal": subtotal,
            "veg_type": dish.get("veg_type"),
            "jain_friendly": bool(dish.get("jain_friendly", False)),
            "spice_level": dish.get("spice_level"),
            "allergens": dish.get("allergens", []),
            "prep_minutes": prep_minutes,
            "eta_minutes": eta_minutes,
        })

    return result, total


def make_cart_hash(items, total):
    payload = {
        "items": [
            {
                "dish_id": item["dish_id"],
                "restaurant_id": item["restaurant_id"],
                "quantity": item["quantity"],
                "unit_price": item["unit_price"],
            }
            for item in sorted(items, key=lambda x: (x["restaurant_id"], x["dish_id"]))
        ],
        "total": total,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


@router.post("/cart/items")
def add_to_cart(
    request: AddCartItemRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    dish_id = normalize_dish_id(request.dish_id)
    dish = get_dish(dish_id)
    if not dish:
        raise HTTPException(status_code=404, detail=f"Dish not found: {request.dish_id}")

    restaurant_id = dish["restaurant_id"]
    validate_dish(user, dish)
    restaurant = validate_restaurant(restaurant_id)

    existing = db.query(CartItem).filter(
        CartItem.user_id == user.id,
        CartItem.dish_id == dish["id"],
    ).first()

    new_quantity = (existing.quantity if existing else 0) + request.quantity
    if new_quantity > 20:
        raise HTTPException(status_code=400, detail="Maximum quantity per dish is 20")

    try:
        if existing:
            existing.quantity = new_quantity
        else:
            db.add(CartItem(
                user_id=user.id,
                dish_id=dish["id"],
                restaurant_id=restaurant["id"],
                quantity=request.quantity,
            ))
        db.commit()
    except Exception:
        db.rollback()
        raise

    _, total = calculate_cart(db, user)

    return {
        "success": True,
        "message": f"Added {request.quantity}x {dish['name']} from {restaurant['name']} to cart",
        "dish_id": dish["id"],
        "dish_name": dish["name"],
        "restaurant_id": restaurant["id"],
        "restaurant_name": restaurant["name"],
        "unit_price": int(dish["price"]),
        "quantity_added": request.quantity,
        "quantity_in_cart": new_quantity,
        "cart_total": total,
        "currency": "INR",
    }


@router.get("/cart")
def view_cart(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    items, total = calculate_cart(db, user)
    budget = int(user.budget or 0)
    return {
        "items": items,
        "item_count": sum(i["quantity"] for i in items),
        "subtotal": total,
        "total": total,
        "budget": budget,
        "over_profile_budget": total > budget if budget > 0 else False,
        "over_budget_by": max(0, total - budget) if budget > 0 else 0,
        "currency": "INR",
    }


@router.put("/cart/items/{dish_id}")
def set_cart_quantity(
    dish_id: str,
    request: SetCartQuantityRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    norm_id = normalize_dish_id(dish_id)
    item = db.query(CartItem).filter(
        CartItem.user_id == user.id,
        CartItem.dish_id == norm_id,
    ).first()
    if not item:
        raise HTTPException(status_code=404, detail="Cart item not found")

    dish = get_dish(norm_id)
    if not dish:
        raise HTTPException(status_code=400, detail="Invalid dish in cart")
    validate_dish(user, dish)
    validate_restaurant(item.restaurant_id)

    item.quantity = request.quantity
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise

    _, total = calculate_cart(db, user)
    return {
        "success": True,
        "dish_id": norm_id,
        "quantity": item.quantity,
        "cart_total": total,
        "currency": "INR",
    }


@router.delete("/cart/items/{dish_id}")
def remove_cart_item(
    dish_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    norm_id = normalize_dish_id(dish_id)
    item = db.query(CartItem).filter(
        CartItem.user_id == user.id,
        CartItem.dish_id == norm_id,
    ).first()
    if not item:
        raise HTTPException(status_code=404, detail="Cart item not found")

    try:
        db.delete(item)
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {"success": True, "message": "Item removed", "dish_id": norm_id}


@router.post("/orders/preview")
def preview_order(
    request: PreviewRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    items, total = calculate_cart(db, user)
    if not items:
        raise HTTPException(status_code=400, detail="Cart is empty")
    if not (user.address or "").strip():
        raise HTTPException(status_code=400, detail="Please add a delivery address before previewing an order")

    profile_budget = int(user.budget or 0)
    over_profile_budget = profile_budget > 0 and total > profile_budget
    over_budget_by = max(0, total - profile_budget) if profile_budget > 0 else 0
    is_high_value = total > 2000

    needs_budget_confirm = over_profile_budget and not request.budget_override
    needs_high_value_confirm = is_high_value and not request.high_value_confirmed

    if needs_budget_confirm or needs_high_value_confirm:
        reasons = []
        if needs_budget_confirm:
            reasons.append(
                f"Order total ₹{total} exceeds your saved budget ₹{profile_budget} by ₹{over_budget_by}."
            )
        if needs_high_value_confirm:
            reasons.append(
                f"Order total ₹{total} exceeds ₹2,000 (high-value order requires explicit reconfirmation)."
            )
        return {
            "success": False,
            "requires_budget_confirmation": needs_budget_confirm,
            "requires_extra_confirmation": needs_high_value_confirm,
            "items": items,
            "delivery_address": user.address,
            "subtotal": total,
            "delivery_fee": 0,
            "taxes": 0,
            "total": total,
            "profile_budget": profile_budget,
            "over_profile_budget": over_profile_budget,
            "over_budget_by": over_budget_by,
            "high_value_order": is_high_value,
            "currency": "INR",
            "message": " ".join(reasons) + " Ask the user to explicitly confirm before proceeding.",
        }

    estimated_eta = max((int(i.get("eta_minutes") or 20) for i in items), default=20)
    confirmation = OrderConfirmation(
        id=str(uuid.uuid4()),
        user_id=user.id,
        cart_hash=make_cart_hash(items, total),
        total=total,
        expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
        used=False,
        budget_override=bool(request.budget_override or request.high_value_confirmed),
    )
    try:
        db.add(confirmation)
        db.commit()
    except Exception:
        db.rollback()
        raise

    return {
        "success": True,
        "confirmation_id": confirmation.id,
        "expires_in_seconds": 300,
        "items": items,
        "delivery_address": user.address,
        "subtotal": total,
        "delivery_fee": 0,
        "taxes": 0,
        "total": total,
        "estimated_eta_minutes": estimated_eta,
        "profile_budget": profile_budget,
        "over_profile_budget": over_profile_budget,
        "over_budget_by": over_budget_by,
        "high_value_order": is_high_value,
        "currency": "INR",
        "message": "Show this complete preview (items, quantities, address, charges, and total) to the user and wait for an explicit yes before calling place_order.",
    }


@router.post("/orders/place")
def place_order(
    request: PlaceOrderRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    confirmation_id = (request.confirmation_id or "").strip()
    if not confirmation_id:
        raise HTTPException(status_code=400, detail="Confirmation ID is required")

    confirmation = db.query(OrderConfirmation).filter(
        OrderConfirmation.id == confirmation_id,
        OrderConfirmation.user_id == user.id,
    ).with_for_update().first()

    if not confirmation:
        raise HTTPException(status_code=400, detail="Invalid confirmation ID")
    if confirmation.used:
        raise HTTPException(status_code=400, detail="Confirmation ID has already been used")

    expiry = confirmation.expires_at
    if expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=timezone.utc)
    if expiry < datetime.now(timezone.utc):
        raise HTTPException(status_code=400, detail="Confirmation expired. Please preview the order again.")

    if not (user.address or "").strip():
        raise HTTPException(status_code=400, detail="Delivery address is missing. Please add an address and preview again.")

    items, total = calculate_cart(db, user)
    if not items:
        raise HTTPException(status_code=400, detail="Cart is empty")
    if make_cart_hash(items, total) != confirmation.cart_hash:
        raise HTTPException(status_code=400, detail="Cart changed since preview. Please preview the order again.")
    if total != int(confirmation.total):
        raise HTTPException(status_code=400, detail="Order total changed since preview. Please preview again.")

    order = Order(
        id=str(uuid.uuid4()),
        user_id=user.id,
        total=total,
        status="PLACED",
        delivery_address=user.address,
    )
    try:
        # Atomic guard against concurrent double-submission on SQLite/Postgres
        updated_rows = db.query(OrderConfirmation).filter(
            OrderConfirmation.id == confirmation_id,
            OrderConfirmation.user_id == user.id,
            OrderConfirmation.used.is_(False),
        ).update({"used": True}, synchronize_session=False)

        if updated_rows != 1:
            db.rollback()
            raise HTTPException(status_code=400, detail="Confirmation ID has already been used")

        db.add(order)
        for item in items:
            db.add(OrderItem(
                order_id=order.id,
                dish_id=item["dish_id"],
                restaurant_id=item["restaurant_id"],
                dish_name=item["name"],
                quantity=item["quantity"],
                unit_price=item["unit_price"],
            ))

        db.query(CartItem).filter(CartItem.user_id == user.id).delete()
        db.commit()
    except HTTPException:
        raise
    except Exception:
        db.rollback()
        raise

    return {
        "success": True,
        "order_id": order.id,
        "status": order.status,
        "total": int(order.total),
        "delivery_address": order.delivery_address,
        "items": items,
        "currency": "INR",
        "message": "Order placed successfully",
    }


def _serialize_order(db: Session, order: Order) -> dict:
    order_items = db.query(OrderItem).filter(OrderItem.order_id == order.id).all()
    return {
        "order_id": order.id,
        "status": order.status,
        "total": int(order.total),
        "delivery_address": order.delivery_address,
        "created_at": order.created_at.isoformat() if order.created_at else None,
        "items": [
            {
                "dish_id": oi.dish_id,
                "restaurant_id": oi.restaurant_id,
                "name": oi.dish_name,
                "quantity": oi.quantity,
                "unit_price": int(oi.unit_price),
                "subtotal": int(oi.unit_price) * oi.quantity,
            }
            for oi in order_items
        ],
        "currency": "INR",
    }


@router.get("/orders")
def list_orders(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    orders = (
        db.query(Order)
        .filter(Order.user_id == user.id)
        .order_by(Order.created_at.desc())
        .all()
    )
    return {
        "count": len(orders),
        "orders": [_serialize_order(db, order) for order in orders],
    }


@router.get("/orders/{order_id}/track")
def track_order(
    order_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    order = db.query(Order).filter(
        Order.id == order_id,
        Order.user_id == user.id,
    ).first()
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")

    return _serialize_order(db, order)


@router.get("/orders/{order_id}/events")
async def order_events(
    order_id: str,
    user: User = Depends(get_current_user),
):
    """SSE stream pushing live order status changes."""
    async def event_stream():
        last_status = None
        for _ in range(60):
            db = SessionLocal()
            try:
                order = db.query(Order).filter(
                    Order.id == order_id,
                    Order.user_id == user.id,
                ).first()
                if not order:
                    payload = json.dumps({"error": "Order not found"})
                    yield f"event: error\ndata: {payload}\n\n"
                    return
                if order.status != last_status:
                    last_status = order.status
                    payload = json.dumps(_serialize_order(db, order))
                    yield f"data: {payload}\n\n"
                if order.status in {"DELIVERED", "CANCELLED"}:
                    return
            finally:
                db.close()
            await asyncio.sleep(5)

    return StreamingResponse(event_stream(), media_type="text/event-stream")


@router.post("/orders/{order_id}/cancel")
def cancel_order(
    order_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    order = db.query(Order).filter(
        Order.id == order_id,
        Order.user_id == user.id,
    ).first()
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    if order.status not in {"PLACED", "ACCEPTED"}:
        raise HTTPException(
            status_code=400,
            detail=f"Order cannot be cancelled at stage '{order.status}'",
        )

    order.status = "CANCELLED"
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {
        "success": True,
        "order_id": order.id,
        "status": order.status,
        "message": "Order cancelled",
    }
