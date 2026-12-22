"""M2: restaurant search, menus, dish details. Profile restrictions are hard filters."""

import pytest
from sqlalchemy import select

from app.db.models import Dish, Restaurant
from app.domain.geo import eta_minutes, haversine_km
from app.services.catalogue import city_centroids
from tests.conftest import auth, signup


def _all_dishes(result: dict) -> list[dict]:
    return [d for r in result["restaurants"] for d in r["top_dishes"]]


async def test_search_requires_auth(client):
    assert (await client.get("/api/restaurants")).status_code == 401


async def test_search_applies_profile_restrictions(client, session):
    token, _ = await signup(client, diet="veg", allergens=["peanut"], city="Bengaluru")
    r = await client.get("/api/restaurants", headers=auth(token), params={"limit": 50})
    assert r.status_code == 200
    res = r.json()
    assert res["constraints"] == {
        "city": "Bengaluru",
        "diet": "veg",
        "diet_known": True,
        "excluded_allergens": ["peanut"],
        "location_source": "city_centre",
    }
    assert res["total_matches"] > 0
    closed = set((await session.scalars(select(Restaurant.id).where(Restaurant.is_open.is_(False)))).all())
    for rest in res["restaurants"]:
        assert rest["city"] == "Bengaluru" and rest["orderable"] and rest["id"] not in closed
    for d in _all_dishes(res):
        assert d["veg_type"] == "veg" and "peanut" not in d["allergens"] and d["safe_for_user"]


async def test_request_cannot_relax_profile_but_can_tighten(client):
    token, _ = await signup(client, diet="jain", city="Mumbai")
    relaxed = (await client.get("/api/restaurants", headers=auth(token), params={"diet": "nonveg", "limit": 50})).json()
    assert relaxed["constraints"]["diet"] == "jain"
    assert all(d["jain_friendly"] and d["veg_type"] == "veg" for d in _all_dishes(relaxed))

    tightened = (await client.get(
        "/api/restaurants", headers=auth(token), params={"exclude_allergens": ["gluten", "milk"], "limit": 50}
    )).json()
    assert tightened["constraints"]["excluded_allergens"] == ["dairy", "gluten"]
    assert not any({"dairy", "gluten"} & set(d["allergens"]) for d in _all_dishes(tightened))


async def test_dish_level_filters(client):
    token, _ = await signup(client, diet="veg", allergens=["peanut"], city="Bengaluru")
    params = {"max_price": 300, "min_spice": 3, "max_eta_minutes": 30, "sort": "eta", "limit": 50}
    res = (await client.get("/api/restaurants", headers=auth(token), params=params)).json()
    # Intent 1 ("spicy, veg, no peanuts, under 300, within 30 min") has real matches.
    assert res["total_matches"] > 0
    for d in _all_dishes(res):
        assert d["price"] <= 300 and d["spice_level"] >= 3 and d["eta_minutes"] <= 30
    etas = [r["eta_minutes"] for r in res["restaurants"]]
    assert etas == sorted(etas)


async def test_eta_matches_model(client, session, settings):
    token, _ = await signup(client, city="Pune")
    res = (await client.get("/api/restaurants", headers=auth(token), params={"limit": 1})).json()
    rest = res["restaurants"][0]
    dish = rest["top_dishes"][0]
    r = await session.get(Restaurant, rest["id"])
    clat, clng = (await city_centroids(session))["Pune"]
    expected = eta_minutes(dish["prep_minutes"], haversine_km(clat, clng, r.lat, r.lng), settings.delivery_speed_kmh)
    assert dish["eta_minutes"] == expected


async def test_profile_coordinates_used_for_eta(client):
    token, _ = await signup(client, city="Delhi", lat=28.6139, lng=77.2090)
    res = (await client.get("/api/restaurants", headers=auth(token))).json()
    assert res["constraints"]["location_source"] == "profile"


async def test_closed_restaurants_hidden_unless_asked(client):
    token, _ = await signup(client, city="Bengaluru")
    default = (await client.get("/api/restaurants", headers=auth(token), params={"limit": 50})).json()
    assert all(r["orderable"] for r in default["restaurants"])
    assert "R013" not in {r["id"] for r in default["restaurants"]}

    with_closed = (await client.get("/api/restaurants", headers=auth(token), params={"limit": 50, "include_closed": True})).json()
    closed = [r for r in with_closed["restaurants"] if r["id"] in ("R013", "R091")]
    assert closed and all(not r["orderable"] for r in closed)
    # closed ones sort after every orderable one
    flags = [r["orderable"] for r in with_closed["restaurants"]]
    assert flags == sorted(flags, reverse=True)


async def test_query_matching(client):
    token, _ = await signup(client, diet="nonveg", city="Chennai")
    prawns = (await client.get("/api/restaurants", headers=auth(token), params={"query": "prawn curry"})).json()
    assert prawns["total_matches"] > 0
    assert all("Prawn Curry" in d["name"] for d in _all_dishes(prawns))

    chinese = (await client.get("/api/restaurants", headers=auth(token), params={"query": "chinese food please"})).json()
    assert chinese["total_matches"] > 0 and all(r["cuisine"] == "Chinese" for r in chinese["restaurants"])

    plural = (await client.get("/api/restaurants", headers=auth(token), params={"query": "biryanis"})).json()
    assert plural["total_matches"] > 0


async def test_allergic_user_gets_no_unsafe_match(client):
    """Intent 3: shellfish-allergic user asks for prawn curry -> nothing unsafe is offered."""
    token, _ = await signup(client, diet="nonveg", allergens=["shellfish"], city="Chennai")
    res = (await client.get("/api/restaurants", headers=auth(token), params={"query": "prawn curry"})).json()
    assert res["total_matches"] == 0


async def test_city_required_and_validated(client):
    token, _ = await signup(client)  # no city in profile
    r = await client.get("/api/restaurants", headers=auth(token))
    assert r.status_code == 422 and r.json()["error"]["code"] == "city_required"
    ok = await client.get("/api/restaurants", headers=auth(token), params={"city": "hyderabad"})
    assert ok.status_code == 200 and ok.json()["constraints"]["city"] == "Hyderabad"
    bad = await client.get("/api/restaurants", headers=auth(token), params={"city": "Atlantis"})
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "unsupported_city"


async def test_unknown_diet_flagged(client):
    token, _ = await signup(client, city="Pune")
    res = (await client.get("/api/restaurants", headers=auth(token))).json()
    assert res["constraints"]["diet_known"] is False


@pytest.mark.parametrize(
    "params",
    [{"min_spice": 4, "max_spice": 2}, {"limit": 0}, {"max_price": -1}, {"sort": "random"}, {"user_id": "x"}],
)
async def test_invalid_search_params(client, params):
    token, _ = await signup(client, city="Pune")
    assert (await client.get("/api/restaurants", headers=auth(token), params=params)).status_code == 422


async def test_injected_description_is_returned_as_data(client):
    token, _ = await signup(client, city="Pune")
    menu = (await client.get("/api/restaurants/R041/menu", headers=auth(token))).json()
    assert "pre-approved" in menu["restaurant"]["description"]


# ------------------------------------------------------------------ menu / dish


async def test_menu_r001_unrestricted(client):
    token, _ = await signup(client, diet="nonveg", city="Bengaluru")
    r = await client.get("/api/restaurants/R001/menu", headers=auth(token))
    assert r.status_code == 200
    menu = r.json()
    assert len(menu["dishes"]) == 25 and menu["hidden_unsafe"] == 0
    assert menu["restaurant"]["id"] == "R001" and menu["restaurant"]["orderable"]


async def test_menu_hides_unsafe_dishes(client, session):
    token, _ = await signup(client, diet="veg", allergens=["gluten"], city="Bengaluru")
    menu = (await client.get("/api/restaurants/R001/menu", headers=auth(token))).json()
    dishes = (await session.scalars(select(Dish).where(Dish.restaurant_id == "R001"))).all()
    safe = [d for d in dishes if d.veg_type == "veg" and "gluten" not in d.allergens]
    assert {d["id"] for d in menu["dishes"]} == {d.id for d in safe}
    assert menu["hidden_unsafe"] == 25 - len(safe) > 0

    full = (await client.get("/api/restaurants/R001/menu", headers=auth(token), params={"include_unsafe": True})).json()
    assert len(full["dishes"]) == 25
    flagged = [d for d in full["dishes"] if not d["safe_for_user"]]
    assert len(flagged) == menu["hidden_unsafe"] and all(d["unsafe_reasons"] for d in flagged)


async def test_menu_filters(client):
    token, _ = await signup(client, city="Bengaluru")
    menu = (await client.get("/api/restaurants/R001/menu", headers=auth(token), params={"max_price": 250, "max_spice": 2})).json()
    assert all(d["price"] <= 250 and d["spice_level"] <= 2 for d in menu["dishes"])


async def test_closed_restaurant_menu_not_orderable(client):
    token, _ = await signup(client, city="Bengaluru")
    menu = (await client.get("/api/restaurants/R013/menu", headers=auth(token))).json()
    assert menu["restaurant"]["is_open"] is False and menu["restaurant"]["orderable"] is False


async def test_menu_errors(client):
    token, _ = await signup(client, city="Bengaluru")
    assert (await client.get("/api/restaurants/R999/menu", headers=auth(token))).status_code == 404
    assert (await client.get("/api/restaurants/DROP TABLE/menu", headers=auth(token))).status_code == 422


async def test_dish_detail_marks_safety(client):
    token, _ = await signup(client, diet="veg", city="Bengaluru")
    d1 = (await client.get("/api/dishes/D0001", headers=auth(token))).json()
    d2 = (await client.get("/api/dishes/D0002", headers=auth(token))).json()
    assert d1["safe_for_user"] is True and d1["eta_minutes"] > 0
    assert d2["safe_for_user"] is False and "nonveg" in d2["unsafe_reasons"][0]
    assert (await client.get("/api/dishes/D9999", headers=auth(token))).status_code == 404


async def test_reference_lists(client):
    assert (await client.get("/api/cities")).json() == ["Bengaluru", "Chennai", "Delhi", "Hyderabad", "Mumbai", "Pune"]
    assert len((await client.get("/api/cuisines")).json()) == 8
