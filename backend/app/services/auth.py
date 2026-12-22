"""Signup, login, token-to-user resolution and evaluation users."""

import uuid
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import AuthenticationFailed, Conflict
from app.core.security import (
    IssuedToken,
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)
from app.db.models import User, UserProfile
from app.schemas.users import EvalTokenRequest, ProfileUpdate
from app.services.profiles import apply_profile_update, load_user, resolve_city

_BAD_CREDENTIALS = "Incorrect email or password"


async def signup(
    session: AsyncSession,
    settings: Settings,
    *,
    email: str,
    password: str,
    profile: ProfileUpdate | None = None,
) -> tuple[User, IssuedToken]:
    email = email.lower()
    if await session.scalar(select(User.id).where(User.email == email)):
        raise Conflict("An account with this email already exists", code="email_taken")

    user = User(email=email, password_hash=hash_password(password))
    user.profile = UserProfile()
    if profile is not None:
        await apply_profile_update(session, user.profile, profile)
    session.add(user)
    try:
        await session.commit()
    except IntegrityError as e:  # concurrent signup with the same email
        await session.rollback()
        raise Conflict("An account with this email already exists", code="email_taken") from e

    user = await load_user(session, user.id)
    assert user is not None
    return user, create_access_token(user.id, settings)


async def login(
    session: AsyncSession, settings: Settings, *, email: str, password: str
) -> tuple[User, IssuedToken]:
    user = await session.scalar(select(User).where(User.email == email.lower()))
    # verify_password does the same work for unknown users, and the error is identical,
    # so responses do not reveal which emails are registered.
    if not verify_password(password, user.password_hash if user else None) or user is None:
        raise AuthenticationFailed(_BAD_CREDENTIALS, code="invalid_credentials")
    user = await load_user(session, user.id)
    assert user is not None
    return user, create_access_token(user.id, settings)


async def user_from_token(session: AsyncSession, settings: Settings, token: str) -> User:
    """The single place where a bearer token becomes a user. Used by REST and MCP."""
    claims = decode_access_token(token, settings)
    user = await load_user(session, claims.user_id)
    if user is None:  # deleted, or purged eval user
        raise AuthenticationFailed("Invalid or expired token")
    return user


async def create_eval_user(
    session: AsyncSession, settings: Settings, req: EvalTokenRequest
) -> IssuedToken:
    """Create a fresh, password-less user with the requested profile (graders only)."""
    city = await resolve_city(session, req.city)
    user_id = uuid.uuid4()
    user = User(
        id=user_id,
        # ".invalid" is a reserved TLD: this can never collide with a real address.
        email=f"eval-{user_id.hex}@eval.invalid",
        password_hash=None,  # cannot log in with a password
        is_eval=True,
    )
    user.profile = UserProfile(
        city=city,
        diet=req.diet.value,
        allergens=[a.value for a in req.allergens],
        default_budget=req.budget,
    )
    session.add(user)
    await session.commit()
    return create_access_token(
        user_id, settings, ttl=timedelta(minutes=settings.eval_token_ttl_minutes)
    )
