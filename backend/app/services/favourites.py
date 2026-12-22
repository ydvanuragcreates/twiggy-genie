"""Preference memory (G2): what the user usually orders, from their own past orders.

Only the user's own orders are read, and every dish is re-checked against the profile
as it is *now*, so a favourite can never bring back a dish that has since become unsafe
(for example after the user adds an allergy).
"""

from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.domain.untrusted import display_name
from app.core.config import Settings
from app.db.models import Dish, Order, Restaurant, User
from app.domain.safety import check_dish
from app.domain.vocab import OrderStatus
from app.schemas.commerce import UsualItem, UsualOrder
from app.services.catalogue import is_orderable, restaurant_out, restrictions_for, user_location

_HISTORY = 50  # most recent orders considered


async def usual_orders(session: AsyncSession, settings: Settings, user: User, limit: int = 3) -> list[UsualOrder]:
    """The user's most-ordered restaurants (ties: most recent first), each with their latest order there."""
    orders = (
        await session.scalars(
            select(Order)
            .where(Order.user_id == user.id, Order.status != OrderStatus.CANCELLED.value)
            .order_by(Order.placed_at.desc())
            .limit(_HISTORY)
            .options(selectinload(Order.items))
        )
    ).all()
    by_restaurant: dict[str, list[Order]] = defaultdict(list)
    for o in orders:  # newest first, so [0] is the latest order at each restaurant
        by_restaurant[o.restaurant_id].append(o)
    ranked = sorted(by_restaurant.values(), key=lambda os: (len(os), os[0].placed_at), reverse=True)[:limit]
    if not ranked:
        return []

    restrictions = restrictions_for(user)
    city = user.profile.city or (await session.get(Restaurant, ranked[0][0].restaurant_id)).city
    loc = await user_location(session, user, city)
    out: list[UsualOrder] = []
    for history in ranked:
        latest = history[0]
        restaurant = await session.get(Restaurant, latest.restaurant_id)
        items: list[UsualItem] = []
        for oi in latest.items:
            dish = await session.get(Dish, oi.dish_id)
            safe = dish is not None and not check_dish(
                name=dish.name,
                veg_type=dish.veg_type, jain_friendly=dish.jain_friendly, allergens=dish.allergens, restrictions=restrictions
            )
            items.append(
                UsualItem(
                    dish_id=oi.dish_id,
                    name=dish.name if dish else oi.dish_name,
                    quantity=oi.quantity,
                    unit_price=dish.price if dish else oi.unit_price,
                    veg_type=dish.veg_type if dish else "veg",
                    available=safe,
                )
            )
        if not any(i.available for i in items):
            continue  # nothing there suits the user any more
        out.append(
            UsualOrder(
                restaurant=restaurant_out(restaurant, loc, settings),
                order_id=latest.id,
                times_ordered=len(history),
                last_ordered_at=latest.placed_at,
                items=items,
                subtotal=sum(i.unit_price * i.quantity for i in items if i.available),
                orderable=is_orderable(restaurant, settings),
            )
        )
    return out


def describe_usuals(usuals: list[UsualOrder]) -> list[str]:
    """One line per favourite, for Genie's system prompt (ids included so it can add them)."""
    lines = []
    for u in usuals:
        dishes = ", ".join(f"{i.quantity} × {display_name(i.name, i.dish_id, 'dish')} ({i.dish_id})" for i in u.items if i.available)
        status = "" if u.orderable else " [closed now]"
        times = "once" if u.times_ordered == 1 else f"{u.times_ordered} times"
        lines.append(f"{display_name(u.restaurant.name, u.restaurant.id, 'restaurant')} ({u.restaurant.id}){status}: {dishes}. Ordered {times}.")
    return lines
