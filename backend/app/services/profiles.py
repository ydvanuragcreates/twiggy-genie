"""User profile reads and updates. All access is scoped by the authenticated user id."""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.errors import NotFound, ValidationFailed
from app.db.models import Restaurant, User, UserProfile
from app.schemas.users import ProfileUpdate


async def supported_cities(session: AsyncSession) -> list[str]:
    rows = await session.scalars(select(Restaurant.city).distinct().order_by(Restaurant.city))
    return list(rows)


async def resolve_city(session: AsyncSession, city: str) -> str:
    """Case-insensitive match against the cities the catalogue serves.

    Returns the canonical spelling. An unsupported city is rejected, so a user is
    never left with a profile that can never find a restaurant.
    """
    cities = await supported_cities(session)
    for c in cities:
        if c.lower() == city.strip().lower():
            return c
    raise ValidationFailed(
        f"We don't deliver in {city!r} yet. Supported cities: {', '.join(cities)}",
        code="unsupported_city",
        details={"supported_cities": cities},
    )


async def load_user(session: AsyncSession, user_id: uuid.UUID) -> User | None:
    return await session.scalar(
        select(User)
        .where(User.id == user_id)
        .options(selectinload(User.profile))
        .execution_options(populate_existing=True)  # always reflect committed DB state
    )


async def apply_profile_update(
    session: AsyncSession, profile: UserProfile, update: ProfileUpdate
) -> None:
    """Copy only the fields the caller actually sent. Does not commit."""
    data = update.model_dump(exclude_unset=True)
    if data.get("city") is not None:
        data["city"] = await resolve_city(session, data["city"])
    if "diet" in data:
        data["diet"] = data["diet"].value
    if "allergens" in data:
        data["allergens"] = [a.value for a in data["allergens"]]
    for field, value in data.items():
        setattr(profile, field, value)


async def update_profile(session: AsyncSession, user_id: uuid.UUID, update: ProfileUpdate) -> User:
    user = await load_user(session, user_id)
    if user is None:
        raise NotFound("User not found")
    await apply_profile_update(session, user.profile, update)
    await session.commit()
    await session.refresh(user.profile)
    return user
