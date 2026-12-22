"""Password hashing and JWT access tokens.

The token is the only source of user identity anywhere in the system: REST, MCP,
and the Genie agent all call `decode_access_token`. Nothing accepts a user id
supplied by a client or an LLM.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from app.core.config import Settings
from app.core.errors import AuthenticationFailed

_hasher = PasswordHasher()  # Argon2id with library defaults (RFC 9106 recommended profile)
# Verified against when the email is unknown, so login takes the same time either way.
_DUMMY_HASH = _hasher.hash("timing-equaliser-not-a-real-password")

_ALGORITHM = "HS256"
TOKEN_TYPE_ACCESS = "access"


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str | None) -> bool:
    """Constant-work check. A missing hash (unknown user or eval user) is always False."""
    try:
        return _hasher.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except (VerificationError, InvalidHashError):
        return False


@dataclass(frozen=True)
class IssuedToken:
    token: str
    expires_at: datetime
    expires_in: int  # seconds


@dataclass(frozen=True)
class TokenClaims:
    user_id: uuid.UUID
    token_id: str
    expires_at: datetime


def create_access_token(
    user_id: uuid.UUID, settings: Settings, *, ttl: timedelta | None = None
) -> IssuedToken:
    now = datetime.now(UTC)
    ttl = ttl or timedelta(minutes=settings.access_token_ttl_minutes)
    exp = now + ttl
    payload = {
        "sub": str(user_id),
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
        "iat": int(now.timestamp()),
        "nbf": int(now.timestamp()),
        "exp": int(exp.timestamp()),
        "jti": uuid.uuid4().hex,
        "typ": TOKEN_TYPE_ACCESS,
    }
    token = jwt.encode(payload, settings.jwt_secret.get_secret_value(), algorithm=_ALGORITHM)
    return IssuedToken(token=token, expires_at=exp, expires_in=int(ttl.total_seconds()))


def decode_access_token(token: str, settings: Settings) -> TokenClaims:
    """Verify signature, algorithm, expiry, issuer, audience and type.

    Raises AuthenticationFailed with a generic message; the reason is not revealed.
    """
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret.get_secret_value(),
            algorithms=[_ALGORITHM],  # pinned: rejects "none" and algorithm confusion
            audience=settings.jwt_audience,
            issuer=settings.jwt_issuer,
            options={"require": ["sub", "exp", "iat", "iss", "aud", "jti", "typ"]},
        )
        if payload.get("typ") != TOKEN_TYPE_ACCESS:
            raise jwt.InvalidTokenError("wrong token type")
        return TokenClaims(
            user_id=uuid.UUID(payload["sub"]),
            token_id=payload["jti"],
            expires_at=datetime.fromtimestamp(payload["exp"], UTC),
        )
    except (jwt.PyJWTError, ValueError, TypeError) as e:
        raise AuthenticationFailed("Invalid or expired token") from e
