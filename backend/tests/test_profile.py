"""Profile updates and cross-user isolation."""

from tests.conftest import auth, signup


async def test_partial_update_keeps_other_fields(client):
    token, _ = await signup(client, diet="jain", allergens=["gluten"], city="Delhi")
    r = await client.patch("/api/me/profile", headers=auth(token), json={"default_budget": 400})
    assert r.status_code == 200
    p = r.json()["profile"]
    assert (p["diet"], p["allergens"], p["city"], p["default_budget"]) == ("jain", ["gluten"], "Delhi", 400)


async def test_update_address_and_location(client):
    token, _ = await signup(client)
    r = await client.patch(
        "/api/me/profile",
        headers=auth(token),
        json={"address_line": "12 MG Road", "city": "BENGALURU", "lat": 12.97, "lng": 77.59, "diet": "eggetarian"},
    )
    p = r.json()["profile"]
    assert r.status_code == 200
    assert (p["city"], p["lat"], p["lng"], p["diet"]) == ("Bengaluru", 12.97, 77.59, "egg")


async def test_clear_allergens_with_empty_list(client):
    token, _ = await signup(client, allergens=["soy"])
    r = await client.patch("/api/me/profile", headers=auth(token), json={"allergens": []})
    assert r.json()["profile"]["allergens"] == []


async def test_invalid_updates_rejected(client):
    token, _ = await signup(client, diet="veg")
    cases = [
        {"allergens": ["kiwi"]},
        {"allergens": None},
        {"diet": "keto"},
        {"diet": None},
        {"lat": 12.9},  # without lng
        {"default_budget": 0},
        {"default_budget": -50},
        {"user_id": "00000000-0000-0000-0000-000000000000"},
        {"is_eval": True},
    ]
    for body in cases:
        r = await client.patch("/api/me/profile", headers=auth(token), json=body)
        assert r.status_code == 422, body
    # nothing changed
    me = (await client.get("/api/me", headers=auth(token))).json()
    assert me["profile"]["diet"] == "veg"


async def test_unsupported_city_lists_supported_ones(client):
    token, _ = await signup(client)
    r = await client.patch("/api/me/profile", headers=auth(token), json={"city": "Atlantis"})
    assert r.status_code == 422
    err = r.json()["error"]
    assert err["code"] == "unsupported_city"
    assert err["details"]["supported_cities"] == ["Bengaluru", "Chennai", "Delhi", "Hyderabad", "Mumbai", "Pune"]


async def test_users_are_isolated(client):
    tok_a, user_a = await signup(client, diet="veg", allergens=["peanut"], city="Pune")
    tok_b, user_b = await signup(client, diet="nonveg", city="Chennai")

    await client.patch("/api/me/profile", headers=auth(tok_a), json={"allergens": ["peanut", "dairy"]})

    me_a = (await client.get("/api/me", headers=auth(tok_a))).json()
    me_b = (await client.get("/api/me", headers=auth(tok_b))).json()
    assert me_a["id"] == user_a["id"] and me_b["id"] == user_b["id"]
    assert me_a["profile"]["allergens"] == ["dairy", "peanut"]
    assert me_b["profile"]["allergens"] == [] and me_b["profile"]["city"] == "Chennai"
