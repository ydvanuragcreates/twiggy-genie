"""FastAPI dependencies. The authenticated user always comes from the bearer token."""

from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.errors import AuthenticationFailed
from app.db.models import User
from app.db.session import get_session
from app.services.auth import user_from_token

bearer_scheme = HTTPBearer(auto_error=False, description="JWT from /api/auth/login, /api/auth/signup or /api/eval/token")

SettingsDep = Annotated[Settings, Depends(get_settings)]
SessionDep = Annotated[AsyncSession, Depends(get_session)]


async def current_user(
    session: SessionDep,
    settings: SettingsDep,
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
) -> User:
    if creds is None or creds.scheme.lower() != "bearer":
        raise AuthenticationFailed("Missing bearer token")
    return await user_from_token(session, settings, creds.credentials)


CurrentUser = Annotated[User, Depends(current_user)]


def client_ip(request: Request) -> str:
    # Direct peer address. If deployed behind a proxy, configure uvicorn's
    # --proxy-headers/--forwarded-allow-ips so this reflects the real client.
    return request.client.host if request.client else "unknown"
