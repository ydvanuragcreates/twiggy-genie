from fastapi import APIRouter, status

from app.api.deps import SessionDep, SettingsDep
from app.schemas.users import LoginRequest, SignupRequest, TokenResponse, UserOut
from app.services import auth

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/signup", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
async def signup(body: SignupRequest, session: SessionDep, settings: SettingsDep) -> TokenResponse:
    user, tok = await auth.signup(
        session, settings, email=body.email, password=body.password, profile=body.profile
    )
    return TokenResponse(access_token=tok.token, expires_in=tok.expires_in, user=UserOut.model_validate(user))


@router.post("/login", response_model=TokenResponse)
async def login(body: LoginRequest, session: SessionDep, settings: SettingsDep) -> TokenResponse:
    user, tok = await auth.login(session, settings, email=body.email, password=body.password)
    return TokenResponse(access_token=tok.token, expires_in=tok.expires_in, user=UserOut.model_validate(user))
