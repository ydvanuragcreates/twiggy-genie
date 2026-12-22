"""M2 cart: diet/allergen/closed-restaurant guardrails, single restaurant, versions."""

from sqlalchemy import select

from app.db.models import Dish, Restaurant
from tests.conftest import auth, signup


async def _dish(session, *where) -> Dish:
    d = await session.scalar(select(Dish).join(Restaurant).where(*where).order_by(Dish.id).limit(1))
    assert d is not None
    return d


async def test_add_update_remove(client):
    token, _ = await signup(client, city="Bengaluru")
    h = auth(token)
    empty = (await client.get("/api/cart", headers=h)).json()
    assert empty["items"] == [] and empty["pricing"]["total"] == 0 and empty["restaurant"] is None

    c = (await client.post("/api/cart/items", headers=h, json={"dish_id": "D0001"})).json()
    assert [(i["dish_id"], i["quantity"]) for i in c["items"]] == [("D0001", 1)]
    assert c["pricing"] == {"subtotal": 343, "delivery_fee": 0, "taxes": 0, "total": 343}
    assert c["restaurant"]["id"] == "R001" and c["eta_minutes"] > 0
    v1 = c["cart_version"]

    c = (await client.post("/api/cart/items", headers=h, json={"dish_id": "D0001", "quantity": 2})).json()
    assert c["items"][0]["quantity"] == 3 and c["pricing"]["total"] == 3 * 343 and c["cart_version"] > v1

    c = (await client.patch("/api/cart/items/D0001", headers=h, json={"quantity": 1})).json()
    assert c["items"][0]["quantity"] == 1

    c = (await client.delete("/api/cart/items/D0001", headers=h)).json()
    assert c["items"] == [] and c["restaurant"] is None


async def test_allergen_conflict_blocked(client, session):
    token, _ = await signup(client, diet="nonveg", allergens=["peanuts"], city="Bengaluru")
    peanut = await _dish(session, Dish.allergens.contains(["peanut"]), Restaurant.is_open.is_(True))
    r = await client.post("/api/cart/items", headers=auth(token), json={"dish_id": peanut.id})
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "allergen_conflict" and "peanut" in r.json()["error"]["message"]
    assert (await client.get("/api/cart", headers=auth(token))).json()["items"] == []


async def test_diet_conflicts_blocked(client, session):
    veg, _ = await signup(client, diet="veg", city="Bengaluru")
    r = await client.post("/api/cart/items", headers=auth(veg), json={"dish_id": "D0002"})  # Chettinad Chicken
    assert r.status_code == 409 and r.json()["error"]["code"] == "diet_conflict"

    egg_dish = await _dish(session, Dish.veg_type == "egg", Restaurant.is_open.is_(True))
    assert (await client.post("/api/cart/items", headers=auth(veg), json={"dish_id": egg_dish.id})).status_code == 409

    jain, _ = await signup(client, diet="jain", city="Bengaluru")
    not_jain = await _dish(session, Dish.veg_type == "veg", Dish.jain_friendly.is_(False), Restaurant.is_open.is_(True))
    r = await client.post("/api/cart/items", headers=auth(jain), json={"dish_id": not_jain.id})
    assert r.status_code == 409 and "Jain" in r.json()["error"]["message"]


async def test_closed_restaurant_blocked(client, session):
    token, _ = await signup(client, city="Bengaluru")
    closed = await _dish(session, Restaurant.id == "R013")
    r = await client.post("/api/cart/items", headers=auth(token), json={"dish_id": closed.id})
    assert r.status_code == 409 and r.json()["error"]["code"] == "restaurant_closed"


async def test_single_restaurant_per_cart(client, session):
    token, _ = await signup(client, city="Bengaluru")
    h = auth(token)
    await client.post("/api/cart/items", headers=h, json={"dish_id": "D0001"})
    other = await _dish(session, Restaurant.id == "R007")
    r = await client.post("/api/cart/items", headers=h, json={"dish_id": other.id})
    assert r.status_code == 409 and r.json()["error"]["code"] == "different_restaurant"

    r = await client.post("/api/cart/items", headers=h, json={"dish_id": other.id, "replace_cart": True})
    c = r.json()
    assert [i["dish_id"] for i in c["items"]] == [other.id] and c["restaurant"]["id"] == "R007"


async def test_quantity_limits(client):
    token, _ = await signup(client, city="Bengaluru")
    h = auth(token)
    assert (await client.post("/api/cart/items", headers=h, json={"dish_id": "D0001", "quantity": 51})).status_code == 422
    assert (await client.post("/api/cart/items", headers=h, json={"dish_id": "D0001", "quantity": 0})).status_code == 422
    await client.post("/api/cart/items", headers=h, json={"dish_id": "D0001", "quantity": 40})
    r = await client.post("/api/cart/items", headers=h, json={"dish_id": "D0001", "quantity": 11})
    assert r.status_code == 409 and r.json()["error"]["code"] == "quantity_limit"


async def test_unknown_items(client):
    token, _ = await signup(client, city="Bengaluru")
    h = auth(token)
    assert (await client.post("/api/cart/items", headers=h, json={"dish_id": "D9999"})).status_code == 404
    assert (await client.patch("/api/cart/items/D0001", headers=h, json={"quantity": 2})).status_code == 404
    assert (await client.post("/api/cart/items", headers=h, json={"dish_id": "R001"})).status_code == 422


async def test_carts_are_isolated(client):
    a, _ = await signup(client, city="Bengaluru")
    b, _ = await signup(client, city="Bengaluru")
    await client.post("/api/cart/items", headers=auth(a), json={"dish_id": "D0001", "quantity": 2})
    assert (await client.get("/api/cart", headers=auth(b))).json()["items"] == []
    # B cannot touch A's item: B's own cart simply doesn't have it.
    assert (await client.delete("/api/cart/items/D0001", headers=auth(b))).status_code == 404
    assert (await client.get("/api/cart", headers=auth(a))).json()["items"][0]["quantity"] == 2


async def test_budget_and_high_value_warnings(client):
    token, _ = await signup(client, city="Bengaluru", default_budget=500)
    h = auth(token)
    c = (await client.post("/api/cart/items", headers=h, json={"dish_id": "D0001", "quantity": 2})).json()
    assert any("budget" in w for w in c["warnings"])
    c = (await client.patch("/api/cart/items/D0001", headers=h, json={"quantity": 7})).json()  # 7 x 343 = 2401
    assert any("second confirmation" in w for w in c["warnings"])


async def test_profile_change_flags_existing_cart_item(client, session):
    token, _ = await signup(client, city="Bengaluru")
    h = auth(token)
    dairy = await _dish(session, Restaurant.is_open.is_(True), Dish.allergens.contains(["dairy"]))
    await client.post("/api/cart/items", headers=h, json={"dish_id": dairy.id})
    await client.patch("/api/me/profile", headers=h, json={"allergens": ["dairy"]})
    c = (await client.get("/api/cart", headers=h)).json()
    assert any("no longer fits" in w for w in c["warnings"])
    # increasing the quantity of a now-unsafe item is refused too
    r = await client.patch(f"/api/cart/items/{dairy.id}", headers=h, json={"quantity": 2})
    assert r.status_code == 409 and r.json()["error"]["code"] == "allergen_conflict"
