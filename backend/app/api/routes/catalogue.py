from typing import Annotated

from fastapi import APIRouter, Path, Query

from app.api.deps import CurrentUser, SessionDep, SettingsDep
from app.schemas.commerce import DishOut, MenuFilters, MenuResult, SearchFilters, SearchResult
from app.services import catalogue, profiles

router = APIRouter(prefix="/api", tags=["catalogue"])

RestaurantId = Annotated[str, Path(pattern=r"^R\d{3}$")]
DishId = Annotated[str, Path(pattern=r"^D\d{4}$")]


@router.get("/cities", response_model=list[str])
async def cities(session: SessionDep) -> list[str]:
    return await profiles.supported_cities(session)


@router.get("/cuisines", response_model=list[str])
async def cuisines(session: SessionDep) -> list[str]:
    return await catalogue.list_cuisines(session)


@router.get("/restaurants", response_model=SearchResult)
async def search_restaurants(
    filters: Annotated[SearchFilters, Query()], user: CurrentUser, session: SessionDep, settings: SettingsDep
) -> SearchResult:
    """Search open restaurants with dishes that are safe for the signed-in user."""
    return await catalogue.search_restaurants(session, settings, user, filters)


@router.get("/restaurants/{restaurant_id}/menu", response_model=MenuResult)
async def get_menu(
    restaurant_id: RestaurantId,
    filters: Annotated[MenuFilters, Query()],
    user: CurrentUser,
    session: SessionDep,
    settings: SettingsDep,
) -> MenuResult:
    return await catalogue.get_menu(session, settings, user, restaurant_id, filters)


@router.get("/dishes/{dish_id}", response_model=DishOut)
async def get_dish(dish_id: DishId, user: CurrentUser, session: SessionDep, settings: SettingsDep) -> DishOut:
    return await catalogue.get_dish(session, settings, user, dish_id)
