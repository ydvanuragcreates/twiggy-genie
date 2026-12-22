import asyncio
import json
import time
import uuid

from fastapi import APIRouter, Request, status
from fastapi.responses import StreamingResponse

from app.api.deps import CurrentUser, SessionDep, SettingsDep
from app.domain.vocab import OrderStatus
from app.schemas.commerce import OrderOut, OrderPreview, PlaceOrder, PreviewRequest, UsualOrder
from app.services import favourites, orders
from app.services.profiles import load_user

router = APIRouter(prefix="/api/orders", tags=["orders"])


@router.post("/preview", response_model=OrderPreview)
async def preview_order(
    user: CurrentUser, session: SessionDep, settings: SettingsDep, body: PreviewRequest | None = None
) -> OrderPreview:
    """Validate the cart and issue a single-use confirmation id (expires in minutes).

    Optional body `{"max_total": N}`: refuse (409 over_budget) if the total is above the user's stated budget.
    """
    return await orders.preview_order(session, settings, user, body.max_total if body else None)


@router.post("", response_model=OrderOut, status_code=status.HTTP_201_CREATED)
async def place_order(body: PlaceOrder, user: CurrentUser, session: SessionDep, settings: SettingsDep) -> OrderOut:
    """Place the previewed order. Requires a valid confirmation id from /preview."""
    return await orders.place_order(session, settings, user, body)


@router.get("", response_model=list[OrderOut])
async def list_orders(user: CurrentUser, session: SessionDep, settings: SettingsDep) -> list[OrderOut]:
    return await orders.list_orders(session, settings, user)


@router.get("/usual", response_model=list[UsualOrder])
async def usual_orders(user: CurrentUser, session: SessionDep, settings: SettingsDep) -> list[UsualOrder]:
    """The user's favourite restaurants and what they last ordered there, re-checked against today's profile."""
    return await favourites.usual_orders(session, settings, user)


@router.get("/{order_id}/events")
async def order_events(order_id: uuid.UUID, request: Request, user: CurrentUser, session: SessionDep, settings: SettingsDep):
    """Live tracking (G3): Server-Sent Events. An `order` event (the full order) is sent now and on
    every status change; the stream ends once the order is delivered or cancelled."""
    first = await orders.track_order(session, settings, user, order_id)  # ownership check before streaming
    user_id = user.id
    factory = request.app.state.session_factory
    terminal = {OrderStatus.DELIVERED, OrderStatus.CANCELLED}

    def event(o: OrderOut) -> str:
        return f"event: order\ndata: {json.dumps(o.model_dump(mode='json'), ensure_ascii=False)}\n\n"

    async def stream():
        last = first
        yield event(first)
        started = last_sent = time.monotonic()
        while last.status not in terminal and time.monotonic() - started < settings.order_events_max_seconds:
            await asyncio.sleep(settings.order_events_interval_seconds)
            if await request.is_disconnected():
                return
            async with factory() as s:
                owner = await load_user(s, user_id)
                if owner is None:
                    return
                current = await orders.track_order(s, settings, owner, order_id)
            if current.status != last.status or len(current.history) != len(last.history):
                last = current
                last_sent = time.monotonic()
                yield event(current)
            elif time.monotonic() - last_sent > 15:
                last_sent = time.monotonic()
                yield ": keep-alive\n\n"

    return StreamingResponse(
        stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    )


@router.get("/{order_id}", response_model=OrderOut)
async def track_order(order_id: uuid.UUID, user: CurrentUser, session: SessionDep, settings: SettingsDep) -> OrderOut:
    return await orders.track_order(session, settings, user, order_id)


@router.post("/{order_id}/cancel", response_model=OrderOut)
async def cancel_order(order_id: uuid.UUID, user: CurrentUser, session: SessionDep, settings: SettingsDep) -> OrderOut:
    return await orders.cancel_order(session, settings, user, order_id)
