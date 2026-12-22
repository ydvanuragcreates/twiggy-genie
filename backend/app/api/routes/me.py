from fastapi import APIRouter

from app.api.deps import CurrentUser, SessionDep
from app.schemas.users import ProfileUpdate, UserOut
from app.services import profiles

router = APIRouter(prefix="/api/me", tags=["profile"])


@router.get("", response_model=UserOut)
async def get_me(user: CurrentUser) -> UserOut:
    return UserOut.model_validate(user)


@router.patch("/profile", response_model=UserOut)
async def update_my_profile(body: ProfileUpdate, user: CurrentUser, session: SessionDep) -> UserOut:
    updated = await profiles.update_profile(session, user.id, body)
    return UserOut.model_validate(updated)

