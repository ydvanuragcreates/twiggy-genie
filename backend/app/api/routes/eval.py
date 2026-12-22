"""POST /api/eval/token: mint a fresh user + MCP bearer token for automated grading.

Protections (this must not become an open signup bypass in production):
1. Disabled unless EVAL_MODE=true. When disabled it returns 404, as if it did not exist.
2. If EVAL_API_KEY is configured, the X-Eval-Key header must match (constant-time compare).
3. Rate-limited per client IP.
4. Users created here are flagged is_eval, have no password (cannot log in) and get
   tokens with a shorter lifetime (EVAL_TOKEN_TTL_MINUTES).
They are ordinary users in every other respect, so every guardrail applies to them.
"""

import hmac
from typing import Annotated

from fastapi import APIRouter, Header, Request, status

from app.api.deps import SessionDep, SettingsDep, client_ip
from app.core.errors import AuthenticationFailed, NotFound
from app.schemas.users import EvalTokenRequest, EvalTokenResponse
from app.services import auth

router = APIRouter(prefix="/api/eval", tags=["evaluation"])


@router.post("/token", response_model=EvalTokenResponse, status_code=status.HTTP_200_OK)
async def eval_token(
    body: EvalTokenRequest,
    request: Request,
    session: SessionDep,
    settings: SettingsDep,
    x_eval_key: Annotated[str | None, Header()] = None,
) -> EvalTokenResponse:
    if not settings.eval_mode:
        raise NotFound("Not Found")
    # Limit before checking the key, so the key cannot be brute-forced.
    request.app.state.eval_limiter.hit(client_ip(request))
    if settings.eval_api_key is not None:
        expected = settings.eval_api_key.get_secret_value().encode()
        if not x_eval_key or not hmac.compare_digest(x_eval_key.encode(), expected):
            raise AuthenticationFailed("Invalid or missing X-Eval-Key", code="invalid_eval_key")
    tok = await auth.create_eval_user(session, settings, body)
    return EvalTokenResponse(token=tok.token)
