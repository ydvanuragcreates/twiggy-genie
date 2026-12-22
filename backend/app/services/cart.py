"""Cart management. One cart per user, dishes from one restaurant at a time.

Every mutation bumps `carts.version` and revokes outstanding confirmation tokens,
so an order preview can never be used for a cart that has since changed.
Each add re-checks diet, allergens and whether the restaurant is orderable.
"""

import uuid
from datetime import UTC, datetime

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.domain.untrusted import display_name
from app.core.config import Settings
from app.core.errors import NotFound, RuleViolation
from app.db.models import Cart, CartItem, ConfirmationToken, Dish, Order, Restaurant, User
from app.domain.geo import eta_minutes, haversine_km
from app.domain.safety import check_dish
from app.schemas.commerce import AddToCart, CartLine, CartOut, PriceBreakdown, ReorderRequest
from app.services.catalogue import is_orderable, restaurant_out, restrictions_for, user_location

MAX_QUANTITY = 50


def price_breakdown(subtotal: int, settings: Settings) -> PriceBreakdown:
    fee = settings.delivery_fee if subtotal > 0 else 0
    taxes = round(subtotal * settings.tax_rate)
    return PriceBreakdown(subtotal=subtotal, delivery_fee=fee, taxes=taxes, total=subtotal + fee + taxes)


async def load_cart(session: AsyncSession, user_id: uuid.UUID, *, lock: bool = False) -> Cart:
    """The user's cart (created on first use). lock=True takes a row lock until commit."""
    await session.execute(insert(Cart).values(id=uuid.uuid4(), user_id=user_id).on_conflict_do_nothing(index_elements=[Cart.user_id]))
    stmt = (
        select(Cart)
        .where(Cart.user_id == user_id)
        .options(selectinload(Cart.items).selectinload(CartItem.dish))
        .execution_options(populate_existing=True)
    )
    if lock:
        stmt = stmt.with_for_update(of=Cart)
    cart = await session.scalar(stmt)
    assert cart is not None
    return cart


async def revoke_previews(session: AsyncSession, cart: Cart) -> None:
    """Revoke every outstanding (unused, unrevoked) confirmation for this cart."""
    await session.execute(
        update(ConfirmationToken)
        .where(
            ConfirmationToken.cart_id == cart.id,
            ConfirmationToken.used_at.is_(None),
            ConfirmationToken.revoked_at.is_(None),
        )
        .values(revoked_at=datetime.now(UTC))
    )


async def touch(session: AsyncSession, cart: Cart) -> None:
    """Record a change: bump the version and revoke every outstanding preview."""
    cart.version += 1
    if not cart.items:
        cart.restaurant_id = None
    await revoke_previews(session, cart)


def assert_safe(dish: Dish, user: User) -> None:
    violations = check_dish(
        name=dish.name, veg_type=dish.veg_type, jain_friendly=dish.jain_friendly, allergens=dish.allergens, restrictions=restrictions_for(user)
    )
    if violations:
        v = violations[0]
        raise RuleViolation(
            f"Can't add {display_name(dish.name, dish.id, 'dish')} ({dish.id}): it {'; '.join(x.message for x in violations)}.",
            code=v.code,
            details={"dish_id": dish.id, "reasons": [x.message for x in violations]},
        )


def assert_orderable(r: Restaurant, settings: Settings) -> None:
    if not is_orderable(r, settings):
        raise RuleViolation(
            f"{display_name(r.name, r.id, 'restaurant')} ({r.id}) is closed and is not taking orders.",
            code="restaurant_closed",
            details={"restaurant_id": r.id},
        )


async def cart_view(session: AsyncSession, settings: Settings, user: User, cart: Cart) -> CartOut:
    lines = [
        CartLine(
            dish_id=i.dish.id,
            name=i.dish.name,
            unit_price=i.dish.price,
            quantity=i.quantity,
            line_total=i.dish.price * i.quantity,
            veg_type=i.dish.veg_type,
            spice_level=i.dish.spice_level,
            allergens=sorted(i.dish.allergens),
        )
        for i in cart.items
    ]
    pricing = price_breakdown(sum(line.line_total for line in lines), settings)
    restaurant, eta, warnings = None, None, []
    if cart.restaurant_id and cart.items:
        r = await session.get(Restaurant, cart.restaurant_id)
        loc = await user_location(session, user, r.city)
        restaurant = restaurant_out(r, loc, settings)
        prep = max(i.dish.prep_minutes for i in cart.items)
        eta = eta_minutes(prep, haversine_km(loc.lat, loc.lng, r.lat, r.lng), settings.delivery_speed_kmh)
        if not restaurant.orderable:
            warnings.append(f"{display_name(r.name, r.id, 'restaurant')} is closed now; this cart cannot be ordered.")
        rx = restrictions_for(user)
        for i in cart.items:
            if check_dish(name=i.dish.name, veg_type=i.dish.veg_type, jain_friendly=i.dish.jain_friendly, allergens=i.dish.allergens, restrictions=rx):
                warnings.append(f"{display_name(i.dish.name, i.dish.id, 'dish')} no longer fits your diet/allergens; remove it before ordering.")
    budget = user.profile.default_budget
    if budget and pricing.total > budget:
        warnings.append(f"Total ₹{pricing.total} is over your usual budget of ₹{budget}.")
    if pricing.total > settings.high_value_threshold:
        warnings.append(
            f"Total ₹{pricing.total} is above ₹{settings.high_value_threshold}: placing it needs a second confirmation."
        )
    return CartOut(
        cart_version=cart.version,
        restaurant=restaurant,
        items=lines,
        pricing=pricing,
        eta_minutes=eta,
        item_count=sum(line.quantity for line in lines),
        warnings=warnings,
    )


# ------------------------------------------------------------------ public API


async def view_cart(session: AsyncSession, settings: Settings, user: User) -> CartOut:
    cart = await load_cart(session, user.id)
    await session.commit()  # persists the cart row if it was just created
    return await cart_view(session, settings, user, cart)


async def add_to_cart(session: AsyncSession, settings: Settings, user: User, req: AddToCart) -> CartOut:
    cart = await load_cart(session, user.id, lock=True)
    dish = await session.get(Dish, req.dish_id)
    if dish is None:
        raise NotFound(f"Dish {req.dish_id} not found", code="dish_not_found")
    restaurant = await session.get(Restaurant, dish.restaurant_id)
    assert_orderable(restaurant, settings)
    assert_safe(dish, user)

    if cart.items and cart.restaurant_id != dish.restaurant_id:
        if not req.replace_cart:
            current = await session.get(Restaurant, cart.restaurant_id)
            raise RuleViolation(
                f"Your cart has dishes from {display_name(current.name, current.id, 'restaurant')}. A cart can hold one restaurant at a time: "
                "ask the user whether to replace it (replace_cart=true).",
                code="different_restaurant",
                details={"cart_restaurant_id": current.id, "dish_restaurant_id": dish.restaurant_id},
            )
        for item in list(cart.items):
            cart.items.remove(item)

    existing = next((i for i in cart.items if i.dish_id == dish.id), None)
    new_qty = req.quantity + (existing.quantity if existing else 0)
    if new_qty > MAX_QUANTITY:
        raise RuleViolation(f"At most {MAX_QUANTITY} of one dish per order.", code="quantity_limit")
    if existing:
        existing.quantity = new_qty
    else:
        cart.items.append(CartItem(dish_id=dish.id, dish=dish, quantity=req.quantity))
    cart.restaurant_id = dish.restaurant_id
    await touch(session, cart)
    await session.commit()
    return await cart_view(session, settings, user, cart)


async def update_item(session: AsyncSession, settings: Settings, user: User, dish_id: str, quantity: int) -> CartOut:
    cart = await load_cart(session, user.id, lock=True)
    item = next((i for i in cart.items if i.dish_id == dish_id), None)
    if item is None:
        raise NotFound(f"{dish_id} is not in your cart", code="item_not_in_cart")
    if quantity == 0:
        cart.items.remove(item)
    else:
        if quantity > item.quantity:
            # Increasing is like adding: re-check against the current profile and status.
            assert_safe(item.dish, user)
            assert_orderable(await session.get(Restaurant, item.dish.restaurant_id), settings)
        item.quantity = quantity
    await touch(session, cart)
    await session.commit()
    return await cart_view(session, settings, user, cart)


async def set_quantity(
    session: AsyncSession, settings: Settings, user: User, dish_id: str, quantity: int, replace_cart: bool = False
) -> CartOut:
    """Set a dish's exact quantity. A dish not yet in the cart is added (with all the add-time checks); 0 removes."""
    cart = await load_cart(session, user.id, lock=True)
    if quantity > 0 and not any(i.dish_id == dish_id for i in cart.items):
        return await add_to_cart(
            session, settings, user, AddToCart(dish_id=dish_id, quantity=quantity, replace_cart=replace_cart)
        )
    return await update_item(session, settings, user, dish_id, quantity)


async def remove_item(session: AsyncSession, settings: Settings, user: User, dish_id: str) -> CartOut:
    return await update_item(session, settings, user, dish_id, 0)


async def clear_cart(session: AsyncSession, settings: Settings, user: User) -> CartOut:
    cart = await load_cart(session, user.id, lock=True)
    for item in list(cart.items):
        cart.items.remove(item)
    await touch(session, cart)
    await session.commit()
    return await cart_view(session, settings, user, cart)


async def reorder(session: AsyncSession, settings: Settings, user: User, req: ReorderRequest) -> CartOut:
    """Fill the cart with one of the user's past orders ("order again").

    The same checks as add_to_cart apply to every dish: the restaurant must be orderable, and a
    dish that no longer suits the user's diet or allergies is left out (and reported in warnings).
    """
    order = await session.scalar(
        select(Order)
        .where(Order.id == req.order_id, Order.user_id == user.id)  # never another user's order
        .options(selectinload(Order.items))
    )
    if order is None:
        raise NotFound("Order not found", code="order_not_found")
    restaurant = await session.get(Restaurant, order.restaurant_id)
    assert_orderable(restaurant, settings)

    cart = await load_cart(session, user.id, lock=True)
    if cart.items and not req.replace_cart:
        raise RuleViolation(
            "Your cart already has dishes. Reordering replaces them: ask the user first (replace_cart=true).",
            code="cart_not_empty",
        )
    for item in list(cart.items):
        cart.items.remove(item)
    await session.flush()  # delete the old lines first: the same dish may be added back below

    skipped: list[str] = []
    for oi in order.items:
        dish = await session.get(Dish, oi.dish_id)
        if dish is None:
            skipped.append(f"{display_name(oi.dish_name, oi.dish_id, 'dish')} is no longer on the menu")
            continue
        try:
            assert_safe(dish, user)
        except RuleViolation as e:
            reasons = "; ".join(e.details.get("reasons", [])) or e.message
            skipped.append(f"{display_name(dish.name, dish.id, 'dish')} ({reasons})")
            continue
        cart.items.append(CartItem(dish_id=dish.id, dish=dish, quantity=min(oi.quantity, MAX_QUANTITY)))
    if not cart.items:
        await session.rollback()
        raise RuleViolation(
            "None of the dishes from that order suit your current diet or allergies.",
            code="nothing_to_reorder",
            details={"skipped": skipped},
        )
    cart.restaurant_id = restaurant.id
    await touch(session, cart)
    await session.commit()
    view = await cart_view(session, settings, user, cart)
    view.warnings.extend(f"Left out: {s}." for s in skipped)
    return view

