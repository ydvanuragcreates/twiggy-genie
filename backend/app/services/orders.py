"""Order preview, placement, tracking and cancellation.

Confirmation protocol (the only way an order can be created):
1. preview_order validates the cart and issues a confirmation id: 128 random bits,
   stored only as a SHA-256 hash and bound to the user, the cart, the cart version
   and a hash of the exact contents, prices and delivery address. It expires after
   CONFIRMATION_TTL_MINUTES and is revoked by any later cart change or preview.
2. place_order locks the cart, then re-checks the confirmation (owner, unused,
   unrevoked, unexpired, same cart version, same snapshot), re-validates every item
   against the user's current diet/allergens and the restaurant's status, and
   requires acknowledge_high_value for totals above the threshold. Only then does it
   create the order, mark the confirmation used and empty the cart, in one transaction.

Order status is simulated from placed_at (see `_schedule`), so tracking is
deterministic and needs no background worker.
"""

import hashlib
import json
import secrets
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.domain.untrusted import display_name
from app.core.config import Settings
from app.core.errors import NotFound, RuleViolation
from app.db.models import (
    Cart,
    ConfirmationToken,
    Dish,
    Order,
    OrderItem,
    OrderStatusHistory,
    Restaurant,
    User,
)
from app.domain.vocab import OrderStatus
from app.schemas.commerce import (
    CartOut,
    OrderItemOut,
    OrderOut,
    OrderPreview,
    PlaceOrder,
    PriceBreakdown,
    StatusEvent,
)
from app.services.cart import assert_orderable, assert_safe, cart_view, load_cart, revoke_previews, touch
from app.services.catalogue import user_location

_TOKEN_PREFIX = "cnf_"
_LIFECYCLE = [
    OrderStatus.PLACED,
    OrderStatus.ACCEPTED,
    OrderStatus.PREPARING,
    OrderStatus.OUT_FOR_DELIVERY,
    OrderStatus.DELIVERED,
]
_CANCELLABLE = {OrderStatus.PLACED, OrderStatus.ACCEPTED}


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _delivery_to(user: User) -> str:
    p = user.profile
    if p.address_line:
        return f"{p.address_line}, {p.city}" if p.city else p.address_line
    return f"{p.city} (city centre; no street address on file)" if p.city else "no address on file"


def _snapshot_hash(cart: Cart, view: CartOut, user: User) -> str:
    p = user.profile
    payload = {
        "cart_id": str(cart.id),
        "version": cart.version,
        "restaurant_id": cart.restaurant_id,
        "items": [[i.dish_id, i.quantity, i.unit_price] for i in view.items],
        "pricing": view.pricing.model_dump(),
        "delivery": [p.address_line, p.city, p.lat, p.lng],
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


async def _validate_cart(session: AsyncSession, settings: Settings, user: User, cart: Cart) -> None:
    if not cart.items:
        raise RuleViolation("Your cart is empty.", code="cart_empty")
    assert_orderable(await session.get(Restaurant, cart.restaurant_id), settings)
    for item in cart.items:
        assert_safe(item.dish, user)


# ------------------------------------------------------------------ preview / place


async def preview_order(
    session: AsyncSession, settings: Settings, user: User, max_total: int | None = None
) -> OrderPreview:
    cart = await load_cart(session, user.id, lock=True)
    await _validate_cart(session, settings, user, cart)
    view = await cart_view(session, settings, user, cart)
    # Budget: the limit the user stated for this order (max_total) or, if none was given, the budget in
    # their profile. Totals are always the server's own (catalogue prices, fees, taxes).
    source = "request" if max_total is not None else "profile"
    limit = max_total if max_total is not None else user.profile.default_budget
    if limit is not None and view.pricing.total > limit:
        whose = "the user's budget" if source == "request" else "the budget in the user's profile"
        raise RuleViolation(
            f"The total ₹{view.pricing.total} is above {whose} of ₹{limit}. Change the cart to fit "
            "(fewer or cheaper items), or ask the user whether to go ahead at this amount; only their explicit yes "
            "allows a higher max_total.",
            code="over_budget",
            details={"total": view.pricing.total, "max_total": limit, "budget_source": source},
        )

    await revoke_previews(session, cart)  # only the newest preview is valid
    token = _TOKEN_PREFIX + secrets.token_urlsafe(16)  # 128 bits of entropy
    expires_at = datetime.now(UTC) + timedelta(minutes=settings.confirmation_ttl_minutes)
    high_value = view.pricing.total > settings.high_value_threshold
    session.add(
        ConfirmationToken(
            token_hash=_hash_token(token),
            user_id=user.id,
            cart_id=cart.id,
            cart_version=cart.version,
            snapshot_hash=_snapshot_hash(cart, view, user),
            total=view.pricing.total,
            requires_high_value_ack=high_value,
            expires_at=expires_at,
        )
    )
    await session.commit()

    lines = ", ".join(f"{i.quantity} x {display_name(i.name, i.dish_id, 'dish')}" for i in view.items)
    message = (
        f"Order from {display_name(view.restaurant.name, view.restaurant.id, 'restaurant')}: {lines}. Total ₹{view.pricing.total}, "
        f"ETA about {view.eta_minutes} min, delivering to {_delivery_to(user)}. "
        "Show this to the user and place the order only after they explicitly confirm."
    )
    if high_value:
        message += (
            f" The total is above ₹{settings.high_value_threshold}: ask the user to confirm this amount "
            "a second time, then call place_order with acknowledge_high_value=true."
        )
    return OrderPreview(
        confirmation_id=token,
        expires_at=expires_at,
        cart=view,
        delivery_to=_delivery_to(user),
        requires_high_value_ack=high_value,
        message=message,
    )


async def place_order(session: AsyncSession, settings: Settings, user: User, req: PlaceOrder) -> OrderOut:
    cart = await load_cart(session, user.id, lock=True)
    tok = await session.scalar(
        select(ConfirmationToken)
        .where(
            ConfirmationToken.token_hash == _hash_token(req.confirmation_id),
            ConfirmationToken.user_id == user.id,  # another user's id is simply "invalid"
        )
        .with_for_update()
    )
    now = datetime.now(UTC)
    if tok is None or tok.cart_id != cart.id:
        raise RuleViolation(
            "That confirmation id is not valid. Call preview_order to get a new one.", code="invalid_confirmation"
        )
    if tok.used_at is not None:
        raise RuleViolation("That confirmation was already used to place an order.", code="confirmation_used")
    if tok.revoked_at is not None or tok.cart_version != cart.version:
        raise RuleViolation(
            "The cart changed after this preview. Preview again and get the user's confirmation.",
            code="confirmation_invalidated",
        )
    if tok.expires_at <= now:
        raise RuleViolation("This confirmation has expired. Preview the order again.", code="confirmation_expired")

    await _validate_cart(session, settings, user, cart)
    view = await cart_view(session, settings, user, cart)
    if _snapshot_hash(cart, view, user) != tok.snapshot_hash:
        raise RuleViolation(
            "Prices or delivery details changed since the preview. Preview again.", code="confirmation_invalidated"
        )
    if tok.requires_high_value_ack and not req.acknowledge_high_value:
        raise RuleViolation(
            f"The total ₹{view.pricing.total} is above ₹{settings.high_value_threshold}. Ask the user to confirm "
            "this amount again, then retry with acknowledge_high_value=true.",
            code="high_value_ack_required",
            details={"total": view.pricing.total},
        )

    p = user.profile
    loc = await user_location(session, user, view.restaurant.city)
    order = Order(
        user_id=user.id,
        restaurant_id=cart.restaurant_id,
        confirmation_token_id=tok.id,
        status=OrderStatus.PLACED.value,
        subtotal=view.pricing.subtotal,
        delivery_fee=view.pricing.delivery_fee,
        taxes=view.pricing.taxes,
        total=view.pricing.total,
        eta_minutes=view.eta_minutes,
        delivery_address=p.address_line,
        delivery_city=p.city or view.restaurant.city,
        delivery_lat=loc.lat,
        delivery_lng=loc.lng,
        placed_at=now,
        items=[
            OrderItem(
                dish_id=i.dish_id,
                dish_name=i.name,
                unit_price=i.unit_price,
                quantity=i.quantity,
                line_total=i.line_total,
            )
            for i in view.items
        ],
        history=[OrderStatusHistory(status=OrderStatus.PLACED.value, at=now)],
    )
    session.add(order)
    tok.used_at = now
    if tok.requires_high_value_ack:
        tok.high_value_acked_at = now
    for item in list(cart.items):
        cart.items.remove(item)
    await touch(session, cart)
    await session.commit()
    return await _order_view(session, settings, user, await _load_order(session, user, order.id))


# ------------------------------------------------------------------ tracking


async def _load_order(session: AsyncSession, user: User, order_id: uuid.UUID, *, lock: bool = False) -> Order:
    stmt = (
        select(Order)
        .where(Order.id == order_id, Order.user_id == user.id)  # never another user's order
        .options(selectinload(Order.items), selectinload(Order.history))
        .execution_options(populate_existing=True)
    )
    if lock:
        stmt = stmt.with_for_update(of=Order)
    order = await session.scalar(stmt)
    if order is None:
        raise NotFound("Order not found", code="order_not_found")
    return order


async def _schedule(session: AsyncSession, settings: Settings, order: Order) -> dict[OrderStatus, datetime]:
    """When each lifecycle stage is reached. Times are in simulated minutes after placement:
    accepted at 1, preparing at 2, out for delivery when the slowest dish is ready,
    delivered at the ETA. SIM_TIME_SCALE speeds this up for demos."""
    prep = await session.scalar(
        select(Dish.prep_minutes)
        .join(OrderItem, OrderItem.dish_id == Dish.id)
        .where(OrderItem.order_id == order.id)
        .order_by(Dish.prep_minutes.desc())
        .limit(1)
    )
    offsets = {
        OrderStatus.PLACED: 0,
        OrderStatus.ACCEPTED: 1,
        OrderStatus.PREPARING: 2,
        OrderStatus.OUT_FOR_DELIVERY: max(3, prep or 3),
        OrderStatus.DELIVERED: max(4, order.eta_minutes),
    }
    return {s: order.placed_at + timedelta(minutes=m / settings.sim_time_scale) for s, m in offsets.items()}


async def _advance(session: AsyncSession, settings: Settings, order: Order, now: datetime | None = None) -> bool:
    """Record every stage whose time has come. Idempotent. Returns True if anything changed."""
    current = OrderStatus(order.status)
    if current in (OrderStatus.CANCELLED, OrderStatus.DELIVERED):
        return False
    now = now or datetime.now(UTC)
    schedule = await _schedule(session, settings, order)
    changed = False
    for status in _LIFECYCLE[_LIFECYCLE.index(current) + 1 :]:
        if schedule[status] > now:
            break
        await session.execute(
            insert(OrderStatusHistory)
            .values(order_id=order.id, status=status.value, at=schedule[status])
            .on_conflict_do_nothing(constraint="uq_order_status_history_order_status")
        )
        order.status = status.value
        changed = True
    return changed


async def _order_view(session: AsyncSession, settings: Settings, user: User, order: Order) -> OrderOut:
    restaurant = await session.get(Restaurant, order.restaurant_id)
    schedule = await _schedule(session, settings, order)
    status = OrderStatus(order.status)
    nxt = None
    if status in _LIFECYCLE and status is not OrderStatus.DELIVERED:
        nxt = _LIFECYCLE[_LIFECYCLE.index(status) + 1]
    if order.delivery_address:
        delivery_to = f"{order.delivery_address}, {order.delivery_city}"
    else:
        delivery_to = f"{order.delivery_city} (city centre)"
    return OrderOut(
        id=order.id,
        status=status,
        restaurant_id=order.restaurant_id,
        restaurant_name=restaurant.name,
        items=[OrderItemOut.model_validate(i) for i in order.items],
        pricing=PriceBreakdown(
            subtotal=order.subtotal, delivery_fee=order.delivery_fee, taxes=order.taxes, total=order.total
        ),
        eta_minutes=order.eta_minutes,
        placed_at=order.placed_at,
        estimated_delivery_at=schedule[OrderStatus.DELIVERED],
        delivery_to=delivery_to,
        history=[StatusEvent.model_validate(h) for h in sorted(order.history, key=lambda h: h.at)],
        next_status=nxt,
        cancellable=status in _CANCELLABLE,
    )


async def track_order(session: AsyncSession, settings: Settings, user: User, order_id: uuid.UUID) -> OrderOut:
    order = await _load_order(session, user, order_id, lock=True)
    if await _advance(session, settings, order):
        await session.commit()
        order = await _load_order(session, user, order_id)
    else:
        await session.commit()  # release the lock
    return await _order_view(session, settings, user, order)


async def list_orders(session: AsyncSession, settings: Settings, user: User, limit: int = 20) -> list[OrderOut]:
    ids = (
        await session.scalars(
            select(Order.id).where(Order.user_id == user.id).order_by(Order.placed_at.desc()).limit(limit)
        )
    ).all()
    return [await track_order(session, settings, user, oid) for oid in ids]


async def cancel_order(session: AsyncSession, settings: Settings, user: User, order_id: uuid.UUID) -> OrderOut:
    order = await _load_order(session, user, order_id, lock=True)
    await _advance(session, settings, order)
    status = OrderStatus(order.status)
    if status is OrderStatus.CANCELLED:
        raise RuleViolation("This order is already cancelled.", code="already_cancelled")
    if status not in _CANCELLABLE:
        await session.commit()  # keep the status advance
        raise RuleViolation(
            f"The order is already {status.value.replace('_', ' ').lower()} and can no longer be cancelled.",
            code="not_cancellable",
            details={"status": status.value},
        )
    now = datetime.now(UTC)
    order.status = OrderStatus.CANCELLED.value
    session.add(OrderStatusHistory(order_id=order.id, status=OrderStatus.CANCELLED.value, at=now, note="Cancelled by user"))
    await session.commit()
    return await _order_view(session, settings, user, await _load_order(session, user, order_id))
