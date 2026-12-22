"""G2 order again / usual orders, and G3 live order tracking over SSE."""

import json

from sqlalchemy import update

from app.agent.prompts import build_system_prompt
from app.db.models import Restaurant
from app.services.favourites import describe_usuals, usual_orders
from app.services.profiles import load_user
from tests.conftest import auth, signup

# R001 (Bengaluru, open): D0001 Mysore Masala Dosa (veg, no allergens), D0003 Rava Upma (gluten, tree_nut).


async def _order(client, h, items: list[tuple[str, int]]) -> dict:
    await client.delete("/api/cart", headers=h)
    for dish_id, qty in items:
        r = await client.post("/api/cart/items", headers=h, json={"dish_id": dish_id, "quantity": qty})
        assert r.status_code == 200, r.text
    preview = (await client.post("/api/orders/preview", headers=h)).json()
    r = await client.post("/api/orders", headers=h, json={"confirmation_id": preview["confirmation_id"]})
    assert r.status_code == 201, r.text
    return r.json()


async def test_no_usuals_for_a_new_user(client):
    token, _ = await signup(client, city="Bengaluru")
    r = await client.get("/api/orders/usual", headers=auth(token))
    assert r.status_code == 200 and r.json() == []


async def test_usual_is_the_latest_order_at_the_most_ordered_restaurant(client):
    token, _ = await signup(client, city="Bengaluru", diet="veg")
    h = auth(token)
    await _order(client, h, [("D0001", 1)])
    latest = await _order(client, h, [("D0001", 2), ("D0005", 1)])

    usuals = (await client.get("/api/orders/usual", headers=h)).json()
    assert len(usuals) == 1
    u = usuals[0]
    assert u["restaurant"]["id"] == "R001" and u["times_ordered"] == 2 and u["order_id"] == latest["id"]
    assert [(i["dish_id"], i["quantity"], i["available"]) for i in u["items"]] == [("D0001", 2, True), ("D0005", 1, True)]
    assert u["subtotal"] == sum(i["unit_price"] * i["quantity"] for i in u["items"]) and u["orderable"] is True


async def test_cancelled_orders_are_not_usuals(client):
    token, _ = await signup(client, city="Bengaluru")
    h = auth(token)
    order = await _order(client, h, [("D0001", 1)])
    assert (await client.post(f"/api/orders/{order['id']}/cancel", headers=h)).status_code == 200
    assert (await client.get("/api/orders/usual", headers=h)).json() == []


async def test_reorder_fills_the_cart_and_needs_consent_to_replace(client):
    token, _ = await signup(client, city="Bengaluru")
    h = auth(token)
    order = await _order(client, h, [("D0001", 2)])

    r = await client.post("/api/cart/reorder", headers=h, json={"order_id": order["id"]})
    assert r.status_code == 200, r.text
    assert [(i["dish_id"], i["quantity"]) for i in r.json()["items"]] == [("D0001", 2)]

    r = await client.post("/api/cart/reorder", headers=h, json={"order_id": order["id"]})  # cart not empty
    assert r.status_code == 409 and r.json()["error"]["code"] == "cart_not_empty"
    r = await client.post("/api/cart/reorder", headers=h, json={"order_id": order["id"], "replace_cart": True})
    assert r.status_code == 200


async def test_reorder_rechecks_today_s_profile(client):
    token, _ = await signup(client, city="Bengaluru")
    h = auth(token)
    order = await _order(client, h, [("D0001", 1), ("D0003", 1)])
    await client.patch("/api/me/profile", headers=h, json={"allergens": ["tree_nut"]})

    u = (await client.get("/api/orders/usual", headers=h)).json()[0]
    assert {i["dish_id"]: i["available"] for i in u["items"]} == {"D0001": True, "D0003": False}

    cart = (await client.post("/api/cart/reorder", headers=h, json={"order_id": order["id"]})).json()
    assert [i["dish_id"] for i in cart["items"]] == ["D0001"]
    assert any("Left out" in w and "Rava Upma" in w for w in cart["warnings"])


async def test_reorder_with_nothing_safe_is_refused_and_cart_untouched(client):
    token, _ = await signup(client, city="Bengaluru")
    h = auth(token)
    order = await _order(client, h, [("D0003", 1)])
    await client.patch("/api/me/profile", headers=h, json={"allergens": ["gluten"]})
    assert (await client.get("/api/orders/usual", headers=h)).json() == []  # nothing there suits them now
    r = await client.post("/api/cart/reorder", headers=h, json={"order_id": order["id"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "nothing_to_reorder"
    assert (await client.get("/api/cart", headers=h)).json()["items"] == []


async def test_reorder_refuses_closed_restaurant(client, session):
    token, _ = await signup(client, city="Bengaluru")
    h = auth(token)
    order = await _order(client, h, [("D0001", 1)])
    await session.execute(update(Restaurant).where(Restaurant.id == "R001").values(is_open=False))
    assert (await client.get("/api/orders/usual", headers=h)).json()[0]["orderable"] is False
    r = await client.post("/api/cart/reorder", headers=h, json={"order_id": order["id"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "restaurant_closed"


async def test_reorder_and_usuals_are_per_user(client):
    token_a, _ = await signup(client, city="Bengaluru")
    token_b, _ = await signup(client, city="Bengaluru")
    order = await _order(client, auth(token_a), [("D0001", 1)])
    r = await client.post("/api/cart/reorder", headers=auth(token_b), json={"order_id": order["id"]})
    assert r.status_code == 404
    assert (await client.get("/api/orders/usual", headers=auth(token_b))).json() == []


async def test_genie_prompt_lists_the_usual(client, session, settings):
    token, user = await signup(client, city="Bengaluru")
    await _order(client, auth(token), [("D0001", 2)])
    u = await load_user(session, user["id"])
    lines = describe_usuals(await usual_orders(session, settings, u))
    prompt = build_system_prompt(u, settings.timezone, lines)
    assert "2 × Mysore Masala Dosa (D0001)" in prompt and "(R001)" in prompt
    assert "- None yet." in build_system_prompt(u, settings.timezone, [])


# ------------------------------------------------------------------ live tracking (G3)


def _events(text: str) -> list[dict]:
    return [json.loads(line[6:]) for line in text.splitlines() if line.startswith("data: ")]


async def test_order_events_stream_every_status_until_delivered(client, settings):
    settings.sim_time_scale = 1_000_000  # the whole lifecycle takes a few milliseconds
    settings.order_events_interval_seconds = 0.005
    token, _ = await signup(client, city="Bengaluru")
    h = auth(token)
    order = await _order(client, h, [("D0001", 1)])

    r = await client.get(f"/api/orders/{order['id']}/events", headers=h)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    events = _events(r.text)
    assert events[-1]["status"] == "DELIVERED"
    assert all(e["id"] == order["id"] for e in events)
    lifecycle = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
    seen = [lifecycle.index(e["status"]) for e in events]
    assert seen == sorted(seen)  # never goes backwards


async def test_order_events_end_after_cancellation(client, settings):
    settings.order_events_interval_seconds = 0.005
    token, _ = await signup(client, city="Bengaluru")
    h = auth(token)
    order = await _order(client, h, [("D0001", 1)])
    await client.post(f"/api/orders/{order['id']}/cancel", headers=h)
    events = _events((await client.get(f"/api/orders/{order['id']}/events", headers=h)).text)
    assert [e["status"] for e in events] == ["CANCELLED"]


async def test_order_events_are_private(client):
    token_a, _ = await signup(client, city="Bengaluru")
    token_b, _ = await signup(client, city="Bengaluru")
    order = await _order(client, auth(token_a), [("D0001", 1)])
    assert (await client.get(f"/api/orders/{order['id']}/events", headers=auth(token_b))).status_code == 404
    assert (await client.get(f"/api/orders/{order['id']}/events")).status_code == 401
