"""M2 orders: confirmation protocol, guardrails at placement, lifecycle, isolation."""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, update

from app.db.models import ConfirmationToken, Dish, Order, OrderStatusHistory, Restaurant
from tests.conftest import auth, signup


async def _cart_and_preview(client, h, dish_id="D0001", quantity=1) -> dict:
    await client.post("/api/cart/items", headers=h, json={"dish_id": dish_id, "quantity": quantity})
    r = await client.post("/api/orders/preview", headers=h)
    assert r.status_code == 200, r.text
    return r.json()


async def _order_count(session) -> int:
    return await session.scalar(select(func.count()).select_from(Order))


async def test_full_flow(client):
    token, _ = await signup(client, diet="veg", city="Bengaluru")
    h = auth(token)
    preview = await _cart_and_preview(client, h, quantity=2)
    assert preview["confirmation_id"].startswith("cnf_")
    assert preview["requires_high_value_ack"] is False
    assert preview["cart"]["pricing"]["total"] == 686
    assert "explicitly confirm" in preview["message"]
    assert preview["delivery_to"].startswith("Bengaluru")

    r = await client.post("/api/orders", headers=h, json={"confirmation_id": preview["confirmation_id"]})
    assert r.status_code == 201, r.text
    order = r.json()
    assert order["status"] == "PLACED" and order["restaurant_id"] == "R001"
    assert order["pricing"]["total"] == 686 == sum(i["line_total"] for i in order["items"])
    assert [e["status"] for e in order["history"]] == ["PLACED"]
    assert order["cancellable"] is True and order["next_status"] == "ACCEPTED"
    assert order["eta_minutes"] == preview["cart"]["eta_minutes"]

    assert (await client.get("/api/cart", headers=h)).json()["items"] == []  # cart emptied
    again = await client.post("/api/orders", headers=h, json={"confirmation_id": preview["confirmation_id"]})
    assert again.status_code == 409 and again.json()["error"]["code"] == "confirmation_used"

    listed = (await client.get("/api/orders", headers=h)).json()
    assert [o["id"] for o in listed] == [order["id"]]


async def test_no_order_without_valid_confirmation(client, session):
    token, _ = await signup(client, city="Bengaluru")
    h = auth(token)
    await client.post("/api/cart/items", headers=h, json={"dish_id": "D0001"})
    before = await _order_count(session)
    for cid in ["cnf_made-up-by-the-llm-0000", "x" * 30]:
        r = await client.post("/api/orders", headers=h, json={"confirmation_id": cid})
        assert r.status_code == 409 and r.json()["error"]["code"] == "invalid_confirmation"
    assert (await client.post("/api/orders", headers=h, json={})).status_code == 422
    assert await _order_count(session) == before


async def test_tokens_stored_hashed(client, session):
    token, _ = await signup(client, city="Bengaluru")
    preview = await _cart_and_preview(client, auth(token))
    stored = (await session.scalars(select(ConfirmationToken.token_hash))).all()
    assert preview["confirmation_id"] not in stored and all(len(t) == 64 for t in stored)


async def test_cart_change_invalidates_preview(client):
    token, _ = await signup(client, city="Bengaluru")
    h = auth(token)
    preview = await _cart_and_preview(client, h)
    await client.patch("/api/cart/items/D0001", headers=h, json={"quantity": 2})
    r = await client.post("/api/orders", headers=h, json={"confirmation_id": preview["confirmation_id"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "confirmation_invalidated"


async def test_new_preview_revokes_old_one(client):
    token, _ = await signup(client, city="Bengaluru")
    h = auth(token)
    first = await _cart_and_preview(client, h)
    second = (await client.post("/api/orders/preview", headers=h)).json()
    r = await client.post("/api/orders", headers=h, json={"confirmation_id": first["confirmation_id"]})
    assert r.json()["error"]["code"] == "confirmation_invalidated"
    ok = await client.post("/api/orders", headers=h, json={"confirmation_id": second["confirmation_id"]})
    assert ok.status_code == 201


async def test_expired_confirmation(client, session):
    token, _ = await signup(client, city="Bengaluru")
    h = auth(token)
    preview = await _cart_and_preview(client, h)
    await session.execute(update(ConfirmationToken).values(expires_at=datetime.now(UTC) - timedelta(seconds=1)))
    r = await client.post("/api/orders", headers=h, json={"confirmation_id": preview["confirmation_id"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "confirmation_expired"


async def test_other_users_confirmation_is_invalid(client):
    a, _ = await signup(client, city="Bengaluru")
    b, _ = await signup(client, city="Bengaluru")
    preview = await _cart_and_preview(client, auth(a))
    await client.post("/api/cart/items", headers=auth(b), json={"dish_id": "D0001"})
    r = await client.post("/api/orders", headers=auth(b), json={"confirmation_id": preview["confirmation_id"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "invalid_confirmation"
    # the owner's confirmation is unaffected
    assert (await client.post("/api/orders", headers=auth(a), json={"confirmation_id": preview["confirmation_id"]})).status_code == 201


async def test_high_value_needs_second_acknowledgement(client):
    token, _ = await signup(client, city="Bengaluru")
    h = auth(token)
    preview = await _cart_and_preview(client, h, quantity=7)  # 7 x 343 = 2401
    assert preview["requires_high_value_ack"] is True
    assert "second time" in preview["message"]
    body = {"confirmation_id": preview["confirmation_id"]}
    r = await client.post("/api/orders", headers=h, json=body)
    assert r.status_code == 409 and r.json()["error"]["code"] == "high_value_ack_required"
    # the refusal does not consume the confirmation
    ok = await client.post("/api/orders", headers=h, json=body | {"acknowledge_high_value": True})
    assert ok.status_code == 201 and ok.json()["pricing"]["total"] == 2401


async def test_empty_cart_cannot_be_previewed(client):
    token, _ = await signup(client, city="Bengaluru")
    r = await client.post("/api/orders/preview", headers=auth(token))
    assert r.status_code == 409 and r.json()["error"]["code"] == "cart_empty"


async def test_restaurant_closing_after_preview_blocks_order(client, session):
    token, _ = await signup(client, city="Bengaluru")
    h = auth(token)
    preview = await _cart_and_preview(client, h)
    await session.execute(update(Restaurant).where(Restaurant.id == "R001").values(is_open=False))
    r = await client.post("/api/orders", headers=h, json={"confirmation_id": preview["confirmation_id"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "restaurant_closed"


async def test_price_change_after_preview_invalidates(client, session):
    token, _ = await signup(client, city="Bengaluru")
    h = auth(token)
    preview = await _cart_and_preview(client, h)
    await session.execute(update(Dish).where(Dish.id == "D0001").values(price=999))
    r = await client.post("/api/orders", headers=h, json={"confirmation_id": preview["confirmation_id"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "confirmation_invalidated"


async def test_allergen_added_after_preview_blocks_order(client, session):
    token, _ = await signup(client, city="Bengaluru")
    h = auth(token)
    dairy = await session.scalar(
        select(Dish.id).join(Restaurant).where(Restaurant.is_open.is_(True), Dish.allergens.contains(["dairy"])).limit(1)
    )
    preview = await _cart_and_preview(client, h, dish_id=dairy)
    await client.patch("/api/me/profile", headers=h, json={"allergens": ["dairy"]})
    r = await client.post("/api/orders", headers=h, json={"confirmation_id": preview["confirmation_id"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "allergen_conflict"


# ------------------------------------------------------------------ lifecycle


async def _place(client, h) -> dict:
    preview = await _cart_and_preview(client, h)
    return (await client.post("/api/orders", headers=h, json={"confirmation_id": preview["confirmation_id"]})).json()


async def _age(session, order_id: str, minutes: float) -> None:
    """Move the whole order back in time, as if it had been placed `minutes` earlier."""
    oid, delta = uuid.UUID(order_id), timedelta(minutes=minutes)
    await session.execute(update(Order).where(Order.id == oid).values(placed_at=Order.placed_at - delta))
    await session.execute(
        update(OrderStatusHistory).where(OrderStatusHistory.order_id == oid).values(at=OrderStatusHistory.at - delta)
    )


async def test_lifecycle_progresses_with_time(client, session):
    token, _ = await signup(client, city="Bengaluru")
    h = auth(token)
    order = await _place(client, h)

    await _age(session, order["id"], 2.5)  # past ACCEPTED (1) and PREPARING (2)
    o = (await client.get(f"/api/orders/{order['id']}", headers=h)).json()
    assert o["status"] == "PREPARING" and [e["status"] for e in o["history"]] == ["PLACED", "ACCEPTED", "PREPARING"]
    assert o["cancellable"] is False

    await _age(session, order["id"], 24 * 60)
    o = (await client.get(f"/api/orders/{order['id']}", headers=h)).json()
    assert o["status"] == "DELIVERED" and o["next_status"] is None
    assert [e["status"] for e in o["history"]] == ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
    times = [e["at"] for e in o["history"]]
    assert times == sorted(times)

    o2 = (await client.get(f"/api/orders/{order['id']}", headers=h)).json()  # idempotent
    assert o2["history"] == o["history"]


async def test_sim_time_scale_speeds_up_lifecycle(client, session, settings):
    settings.sim_time_scale = 60  # one simulated minute per real second
    token, _ = await signup(client, city="Bengaluru")
    h = auth(token)
    order = await _place(client, h)
    await _age(session, order["id"], 2)  # 120 real seconds = 120 simulated minutes
    assert (await client.get(f"/api/orders/{order['id']}", headers=h)).json()["status"] == "DELIVERED"


async def test_cancel_rules(client, session):
    token, _ = await signup(client, city="Bengaluru")
    h = auth(token)
    order = await _place(client, h)
    r = await client.post(f"/api/orders/{order['id']}/cancel", headers=h)
    assert r.status_code == 200 and r.json()["status"] == "CANCELLED" and r.json()["cancellable"] is False
    again = await client.post(f"/api/orders/{order['id']}/cancel", headers=h)
    assert again.json()["error"]["code"] == "already_cancelled"
    # a cancelled order never progresses
    await _age(session, order["id"], 24 * 60)
    assert (await client.get(f"/api/orders/{order['id']}", headers=h)).json()["status"] == "CANCELLED"

    late = await _place(client, h)
    await _age(session, late["id"], 5)
    r = await client.post(f"/api/orders/{late['id']}/cancel", headers=h)
    assert r.status_code == 409 and r.json()["error"]["code"] == "not_cancellable"


async def test_orders_are_isolated(client):
    a, _ = await signup(client, city="Bengaluru")
    b, _ = await signup(client, city="Bengaluru")
    order = await _place(client, auth(a))
    assert (await client.get(f"/api/orders/{order['id']}", headers=auth(b))).status_code == 404
    assert (await client.post(f"/api/orders/{order['id']}/cancel", headers=auth(b))).status_code == 404
    assert (await client.get("/api/orders", headers=auth(b))).json() == []
    assert (await client.get(f"/api/orders/{order['id']}", headers=auth(a))).json()["status"] == "PLACED"


async def test_unknown_order(client):
    token, _ = await signup(client, city="Bengaluru")
    assert (await client.get(f"/api/orders/{uuid.uuid4()}", headers=auth(token))).status_code == 404
    assert (await client.get("/api/orders/not-a-uuid", headers=auth(token))).status_code == 422
