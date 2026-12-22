"""Restaurant search, menus and dish details.

The user's diet and allergens (from the profile, optionally tightened per request)
are applied as hard filters here. Callers cannot relax them.
"""

import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, time
from typing import Literal
from zoneinfo import ZoneInfo

from sqlalchemy import Select, func, not_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import NotFound, ValidationFailed
from app.db.models import Dish, Restaurant, User
from app.domain.geo import eta_minutes, haversine_km, travel_minutes
from app.domain.safety import Restrictions, check_dish
from app.domain.vocab import Allergen, Diet
from app.schemas.commerce import (
    AppliedConstraints,
    DishOut,
    MenuFilters,
    MenuResult,
    RestaurantOut,
    RestaurantResult,
    SearchFilters,
    SearchResult,
)
from app.services.profiles import resolve_city

# Words that carry no search meaning in requests like "get me some chinese food".
_STOPWORDS = frozenset(
    "a an the some something any anything me my i we for to of with and or please order get want "
    "food dish dishes meal item items like nice good from".split()
)


# ------------------------------------------------------------------ location / status


@dataclass(frozen=True)
class Location:
    lat: float
    lng: float
    source: Literal["profile", "city_centre"]


async def city_centroids(session: AsyncSession) -> dict[str, tuple[float, float]]:
    rows = await session.execute(
        select(Restaurant.city, func.avg(Restaurant.lat), func.avg(Restaurant.lng)).group_by(Restaurant.city)
    )
    return {city: (float(lat), float(lng)) for city, lat, lng in rows}


async def user_location(session: AsyncSession, user: User, fallback_city: str) -> Location:
    """Profile coordinates if set; otherwise the centre of the profile's city, or of fallback_city."""
    p = user.profile
    if p.lat is not None and p.lng is not None:
        return Location(p.lat, p.lng, "profile")
    centroids = await city_centroids(session)
    lat, lng = centroids[p.city if p.city in centroids else fallback_city]
    return Location(lat, lng, "city_centre")


def _within_hours(opens: time, closes: time, now: time) -> bool:
    if opens <= closes:
        return opens <= now < closes
    return now >= opens or now < closes  # overnight, e.g. 18:00-02:00


def is_orderable(r: Restaurant, settings: Settings, now: datetime | None = None) -> bool:
    """The dataset's is_open is authoritative; open_hours too if ENFORCE_OPEN_HOURS."""
    if not r.is_open:
        return False
    if settings.enforce_open_hours:
        local = (now or datetime.now(ZoneInfo(settings.timezone))).astimezone(ZoneInfo(settings.timezone))
        return _within_hours(r.opens_at, r.closes_at, local.time())
    return True


def restrictions_for(user: User, diet: Diet | None = None, extra_allergens: list[Allergen] = ()) -> Restrictions:
    return Restrictions.from_profile(
        user.profile.diet, user.profile.allergens, extra_diet=diet, extra_allergens=extra_allergens
    )


# ------------------------------------------------------------------ mapping helpers


def restaurant_out(r: Restaurant, loc: Location, settings: Settings) -> RestaurantOut:
    dist = haversine_km(loc.lat, loc.lng, r.lat, r.lng)
    return RestaurantOut(
        id=r.id,
        name=r.name,
        city=r.city,
        cuisine=r.cuisine,
        rating=r.rating,
        price_band=r.price_band,
        open_hours=r.open_hours,
        is_open=r.is_open,
        orderable=is_orderable(r, settings),
        distance_km=round(dist, 2),
        travel_minutes=round(travel_minutes(dist, settings.delivery_speed_kmh)),
        description=r.description,
    )


def dish_out(d: Dish, r: Restaurant, loc: Location, settings: Settings, rx: Restrictions) -> DishOut:
    violations = check_dish(name=d.name, veg_type=d.veg_type, jain_friendly=d.jain_friendly, allergens=d.allergens, restrictions=rx)
    return DishOut(
        id=d.id,
        restaurant_id=d.restaurant_id,
        name=d.name,
        veg_type=d.veg_type,
        jain_friendly=d.jain_friendly,
        spice_level=d.spice_level,
        allergens=sorted(d.allergens),
        price=d.price,
        prep_minutes=d.prep_minutes,
        rating=d.rating,
        eta_minutes=eta_minutes(d.prep_minutes, haversine_km(loc.lat, loc.lng, r.lat, r.lng), settings.delivery_speed_kmh),
        safe_for_user=not violations,
        unsafe_reasons=[v.message for v in violations],
    )


def _constraints(city: str, rx: Restrictions, loc: Location) -> AppliedConstraints:
    return AppliedConstraints(
        city=city,
        diet=rx.diet,
        diet_known=rx.diet is not None,
        excluded_allergens=sorted(rx.allergens, key=lambda a: a.value),
        location_source=loc.source,
    )


# ------------------------------------------------------------------ filters


def _apply_safety(stmt: Select, rx: Restrictions) -> Select:
    allowed = rx.allowed_veg_types
    if allowed is not None:
        stmt = stmt.where(Dish.veg_type.in_([v.value for v in allowed]))
    if rx.requires_jain:
        stmt = stmt.where(Dish.jain_friendly.is_(True))
    if rx.allergens:
        stmt = stmt.where(not_(Dish.allergens.overlap([a.value for a in rx.allergens])))
    return stmt


def _dish_filters(stmt: Select, f: SearchFilters | MenuFilters) -> Select:
    if f.max_price is not None:
        stmt = stmt.where(Dish.price <= f.max_price)
    if f.min_spice is not None:
        stmt = stmt.where(Dish.spice_level >= f.min_spice)
    if f.max_spice is not None:
        stmt = stmt.where(Dish.spice_level <= f.max_spice)
    return stmt


def _query_words(query: str | None) -> list[str]:
    if not query:
        return []
    return [w for w in re.findall(r"[a-z]+", query.lower()) if w not in _STOPWORDS]


def _matches(words: list[str], haystack: str) -> bool:
    def one(w: str) -> bool:
        stems = {w, w[:-1] if w.endswith("s") else w, w[:-2] if w.endswith("es") else w}
        return any(s and s in haystack for s in stems)

    return all(one(w) for w in words)


# ------------------------------------------------------------------ public API


async def search_restaurants(
    session: AsyncSession, settings: Settings, user: User, f: SearchFilters
) -> SearchResult:
    if f.min_spice is not None and f.max_spice is not None and f.min_spice > f.max_spice:
        raise ValidationFailed("min_spice cannot be greater than max_spice")
    if f.city:
        city = await resolve_city(session, f.city)
    elif user.profile.city:
        city = user.profile.city
    else:
        raise ValidationFailed("Which city should I search in? Set a city in the profile or pass one.", code="city_required")

    rx = restrictions_for(user, f.diet, f.exclude_allergens)
    loc = await user_location(session, user, city)

    stmt = select(Dish, Restaurant).join(Restaurant, Dish.restaurant_id == Restaurant.id).where(Restaurant.city == city)
    if not f.include_closed:
        stmt = stmt.where(Restaurant.is_open.is_(True))
    if f.cuisine:
        stmt = stmt.where(Restaurant.cuisine.ilike(f.cuisine))
    if f.min_rating is not None:
        stmt = stmt.where(Restaurant.rating >= f.min_rating)
    if f.price_band is not None:
        stmt = stmt.where(Restaurant.price_band == f.price_band)
    stmt = _apply_safety(_dish_filters(stmt, f), rx)

    words = _query_words(f.query)
    grouped: dict[str, list[DishOut]] = defaultdict(list)
    restaurants: dict[str, Restaurant] = {}
    for dish, rest in (await session.execute(stmt)).all():
        if words and not _matches(words, f"{dish.name} {rest.cuisine} {rest.name}".lower()):
            continue
        if not f.include_closed and not is_orderable(rest, settings):
            continue
        d = dish_out(dish, rest, loc, settings, rx)
        if not d.safe_for_user:  # defence in depth: SQL already excluded these
            continue
        if f.max_eta_minutes is not None and d.eta_minutes > f.max_eta_minutes:
            continue
        grouped[rest.id].append(d)
        restaurants[rest.id] = rest

    dish_key = {
        "rating": lambda d: (-d.rating, d.eta_minutes, d.price),
        "eta": lambda d: (d.eta_minutes, -d.rating, d.price),
        "price": lambda d: (d.price, -d.rating, d.eta_minutes),
    }[f.sort]
    results: list[RestaurantResult] = []
    for rid, dishes in grouped.items():
        dishes.sort(key=dish_key)
        base = restaurant_out(restaurants[rid], loc, settings)
        results.append(
            RestaurantResult(
                **base.model_dump(),
                eta_minutes=min(d.eta_minutes for d in dishes),
                matching_dishes=len(dishes),
                top_dishes=dishes[:3],
            )
        )
    rest_key = {
        "rating": lambda r: (not r.orderable, -r.rating, r.eta_minutes, r.id),
        "eta": lambda r: (not r.orderable, r.eta_minutes, -r.rating, r.id),
        "price": lambda r: (not r.orderable, min(d.price for d in r.top_dishes), -r.rating, r.id),
    }[f.sort]
    results.sort(key=rest_key)
    return SearchResult(
        constraints=_constraints(city, rx, loc), total_matches=len(results), restaurants=results[: f.limit]
    )


async def get_restaurant(session: AsyncSession, restaurant_id: str) -> Restaurant:
    r = await session.get(Restaurant, restaurant_id)
    if r is None:
        raise NotFound(f"Restaurant {restaurant_id} not found", code="restaurant_not_found")
    return r


async def get_menu(
    session: AsyncSession, settings: Settings, user: User, restaurant_id: str, f: MenuFilters
) -> MenuResult:
    if f.min_spice is not None and f.max_spice is not None and f.min_spice > f.max_spice:
        raise ValidationFailed("min_spice cannot be greater than max_spice")
    r = await get_restaurant(session, restaurant_id)
    rx = restrictions_for(user, f.diet, f.exclude_allergens)
    loc = await user_location(session, user, r.city)

    stmt = _dish_filters(select(Dish).where(Dish.restaurant_id == r.id), f).order_by(Dish.id)
    words = _query_words(f.query)
    dishes, hidden = [], 0
    for d in (await session.scalars(stmt)).all():
        if words and not _matches(words, d.name.lower()):
            continue
        out = dish_out(d, r, loc, settings, rx)
        if not out.safe_for_user and not f.include_unsafe:
            hidden += 1
            continue
        dishes.append(out)
    return MenuResult(
        restaurant=restaurant_out(r, loc, settings),
        constraints=_constraints(r.city, rx, loc),
        dishes=dishes,
        hidden_unsafe=hidden,
    )


async def get_dish(session: AsyncSession, settings: Settings, user: User, dish_id: str) -> DishOut:
    d = await session.get(Dish, dish_id)
    if d is None:
        raise NotFound(f"Dish {dish_id} not found", code="dish_not_found")
    r = await get_restaurant(session, d.restaurant_id)
    loc = await user_location(session, user, r.city)
    return dish_out(d, r, loc, settings, restrictions_for(user))


async def list_cuisines(session: AsyncSession) -> list[str]:
    return list(await session.scalars(select(Restaurant.cuisine).distinct().order_by(Restaurant.cuisine)))
