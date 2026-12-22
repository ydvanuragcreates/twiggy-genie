from typing import Annotated

from fastapi import APIRouter, Path

from app.api.deps import CurrentUser, SessionDep, SettingsDep
from app.schemas.commerce import AddToCart, CartOut, ReorderRequest, UpdateCartItem
from app.services import cart

router = APIRouter(prefix="/api/cart", tags=["cart"])

DishId = Annotated[str, Path(pattern=r"^D\d{4}$")]


@router.get("", response_model=CartOut)
async def view_cart(user: CurrentUser, session: SessionDep, settings: SettingsDep) -> CartOut:
    return await cart.view_cart(session, settings, user)


@router.post("/items", response_model=CartOut)
async def add_item(body: AddToCart, user: CurrentUser, session: SessionDep, settings: SettingsDep) -> CartOut:
    return await cart.add_to_cart(session, settings, user, body)


@router.post("/reorder", response_model=CartOut)
async def reorder(body: ReorderRequest, user: CurrentUser, session: SessionDep, settings: SettingsDep) -> CartOut:
    """Fill the cart with a past order ("order again"). Unsafe dishes are left out and listed in warnings."""
    return await cart.reorder(session, settings, user, body)


@router.patch("/items/{dish_id}", response_model=CartOut)
async def update_item(
    dish_id: DishId, body: UpdateCartItem, user: CurrentUser, session: SessionDep, settings: SettingsDep
) -> CartOut:
    return await cart.update_item(session, settings, user, dish_id, body.quantity)


@router.delete("/items/{dish_id}", response_model=CartOut)
async def remove_item(dish_id: DishId, user: CurrentUser, session: SessionDep, settings: SettingsDep) -> CartOut:
    return await cart.remove_item(session, settings, user, dish_id)


@router.delete("", response_model=CartOut)
async def clear_cart(user: CurrentUser, session: SessionDep, settings: SettingsDep) -> CartOut:
    return await cart.clear_cart(session, settings, user)
