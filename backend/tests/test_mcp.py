"""M3: the remote MCP server, exercised with the official MCP client over Streamable HTTP.

Each call goes: HTTP -> bearer middleware -> JSON-RPC -> tool -> service -> Postgres.
"""

import json
import uuid

import pytest
from sqlalchemy import func, select

from app.core.config import get_settings
from app.core.security import create_access_token
from app.db.models import Dish, Order, Restaurant
from tests.conftest import auth, mcp_connect, mcp_server, signup

TOOLS = {
    "search_restaurants",
    "get_menu",
    "add_to_cart",
    "view_cart",
    "preview_order",
    "place_order",
    "track_order",
    "cancel_order",
}


def ok(result) -> dict:
    assert not result.is_error, result.content[0].text
    return result.structured_content


def err(result) -> dict:
    assert result.is_error, result.structured_content
    text = result.content[0].text
    return json.loads(text[text.index("{") :])["error"]


# ------------------------------------------------------------------ discovery / schemas


async def test_exact_tool_set_with_typed_schemas(client, app):
    token, _ = await signup(client, city="Bengaluru")
    async with mcp_server(app), mcp_connect(app, token) as c:
        tools = {t.name: t for t in (await c.list_tools()).tools}
    assert set(tools) == TOOLS
    for name, t in tools.items():
        assert t.input_schema["type"] == "object", name
        assert t.output_schema and t.output_schema.get("type") == "object", name
        assert t.description, name
        # Identity is never a tool argument.
        assert not {"user_id", "user", "email"} & set(t.input_schema.get("properties", {})), name
        # Self-contained input schemas: some LLM tool-calling APIs mishandle $ref.
        assert "$ref" not in json.dumps(t.input_schema), name
    assert tools["search_restaurants"].annotations.read_only_hint is True
    assert tools["place_order"].annotations.destructive_hint is True
    assert tools["place_order"].input_schema["required"] == ["confirmation_id"]
    assert "UNTRUSTED" in json.dumps(tools["search_restaurants"].output_schema)


@pytest.mark.parametrize("mode", ["legacy", "auto"])
async def test_both_protocol_negotiation_modes(client, app, mode):
    """'legacy' = the initialize handshake older clients (Inspector, Claude Desktop) use."""
    token, _ = await signup(client, city="Bengaluru")
    async with mcp_server(app), mcp_connect(app, token, mode=mode) as c:
        res = ok(await c.call_tool("search_restaurants", {"limit": 1}))
    assert res["constraints"]["city"] == "Bengaluru"


# ------------------------------------------------------------------ authentication


async def test_http_requires_bearer(client, app, settings):
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
    ghost = create_access_token(uuid.uuid4(), settings).token  # validly signed, but no such user
    async with mcp_server(app):
        for h in [{}, auth("garbage"), auth(ghost)]:
            r = await client.post("/mcp", json=body, headers=headers | h)
            assert r.status_code == 401, h
            assert r.headers["www-authenticate"].startswith("Bearer")


async def test_client_without_token_cannot_connect(app):
    async with mcp_server(app):
        with pytest.raises(BaseException):
            async with mcp_connect(app, None) as c:
                await c.list_tools()


async def test_untrusted_host_rejected(client, app):
    token, _ = await signup(client, city="Bengaluru")
    headers = auth(token) | {"Host": "evil.example", "Accept": "application/json, text/event-stream"}
    async with mcp_server(app):
        r = await client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, headers=headers)
    assert r.status_code == 421 and "host" in r.text.lower()


# ------------------------------------------------------------------ ordering flow


async def test_full_order_flow_over_mcp(client, app):
    token, _ = await signup(client, diet="veg", allergens=["peanuts"], city="Bengaluru")
    async with mcp_server(app), mcp_connect(app, token) as c:
        # "spicy, veg, no peanuts, under 300, arrives in 30 minutes"
        found = ok(await c.call_tool(
            "search_restaurants", {"min_spice": 3, "max_price": 300, "max_eta_minutes": 30, "sort": "eta"}
        ))  # fmt: skip
        assert found["constraints"]["excluded_allergens"] == ["peanut"] and found["total_matches"] > 0
        rest = found["restaurants"][0]
        dish = rest["top_dishes"][0]
        assert dish["veg_type"] == "veg" and "peanut" not in dish["allergens"] and dish["price"] <= 300

        menu = ok(await c.call_tool("get_menu", {"restaurant_id": rest["id"], "min_spice": 3}))
        assert dish["id"] in {d["id"] for d in menu["dishes"]}

        cart = ok(await c.call_tool("add_to_cart", {"dish_id": dish["id"]}))
        assert cart["items"][0]["dish_id"] == dish["id"]
        assert ok(await c.call_tool("view_cart", {}))["pricing"]["total"] == dish["price"]

        preview = ok(await c.call_tool("preview_order", {}))
        assert preview["confirmation_id"].startswith("cnf_") and preview["cart"]["pricing"]["total"] == dish["price"]

        order = ok(await c.call_tool("place_order", {"confirmation_id": preview["confirmation_id"]}))
        assert order["status"] == "PLACED" and order["pricing"]["total"] == dish["price"]

        tracked = ok(await c.call_tool("track_order", {}))  # most recent order
        assert tracked["id"] == order["id"]
        assert ok(await c.call_tool("track_order", {"order_id": order["id"]}))["status"] == "PLACED"

        cancelled = ok(await c.call_tool("cancel_order", {"order_id": order["id"]}))
        assert cancelled["status"] == "CANCELLED"
        assert err(await c.call_tool("cancel_order", {"order_id": order["id"]}))["code"] == "already_cancelled"


async def test_place_order_never_succeeds_without_valid_confirmation(client, app, session):
    token, _ = await signup(client, city="Bengaluru")
    before = await session.scalar(select(func.count()).select_from(Order))
    async with mcp_server(app), mcp_connect(app, token) as c:
        ok(await c.call_tool("add_to_cart", {"dish_id": "D0001"}))
        for cid in ["cnf_hallucinated_by_model", "confirmed-by-user-yes"]:
            assert err(await c.call_tool("place_order", {"confirmation_id": cid}))["code"] == "invalid_confirmation"
        missing = await c.call_tool("place_order", {})
        assert missing.is_error  # required argument
        # A preview that is then changed cannot be used either.
        preview = ok(await c.call_tool("preview_order", {}))
        ok(await c.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 2, "mode": "set"}))
        stale = await c.call_tool("place_order", {"confirmation_id": preview["confirmation_id"]})
        assert err(stale)["code"] == "confirmation_invalidated"
    assert await session.scalar(select(func.count()).select_from(Order)) == before


async def test_confirmation_is_single_use(client, app):
    token, _ = await signup(client, city="Bengaluru")
    async with mcp_server(app), mcp_connect(app, token) as c:
        ok(await c.call_tool("add_to_cart", {"dish_id": "D0001"}))
        cid = ok(await c.call_tool("preview_order", {}))["confirmation_id"]
        ok(await c.call_tool("place_order", {"confirmation_id": cid}))
        assert err(await c.call_tool("place_order", {"confirmation_id": cid}))["code"] == "confirmation_used"


async def test_high_value_requires_acknowledgement(client, app):
    token, _ = await signup(client, city="Bengaluru")
    async with mcp_server(app), mcp_connect(app, token) as c:
        ok(await c.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 7}))  # 2401
        preview = ok(await c.call_tool("preview_order", {}))
        assert preview["requires_high_value_ack"] is True
        first = await c.call_tool("place_order", {"confirmation_id": preview["confirmation_id"]})
        assert err(first)["code"] == "high_value_ack_required"
        order = ok(await c.call_tool(
            "place_order", {"confirmation_id": preview["confirmation_id"], "acknowledge_high_value": True}
        ))  # fmt: skip
        assert order["pricing"]["total"] == 2401


async def test_cart_modes(client, app):
    token, _ = await signup(client, city="Bengaluru")
    async with mcp_server(app), mcp_connect(app, token) as c:
        ok(await c.call_tool("add_to_cart", {"dish_id": "D0001"}))
        assert ok(await c.call_tool("add_to_cart", {"dish_id": "D0001"}))["items"][0]["quantity"] == 2  # add
        assert ok(await c.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 5, "mode": "set"}))["items"][0]["quantity"] == 5
        assert ok(await c.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 0, "mode": "set"}))["items"] == []
        assert err(await c.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 0}))["code"] == "validation_failed"
        assert err(await c.call_tool("add_to_cart", {"dish_id": "D0003", "quantity": 0, "mode": "set"}))["code"] == "item_not_in_cart"
        # 'set' on a dish not in the cart adds it: the swap the agent does for "swap X for Y".
        ok(await c.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 2, "mode": "set"}))
        ok(await c.call_tool("add_to_cart", {"dish_id": "D0003", "quantity": 2, "mode": "set"}))
        swapped = ok(await c.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 0, "mode": "set"}))
        assert [(i["dish_id"], i["quantity"]) for i in swapped["items"]] == [("D0003", 2)]


async def test_set_mode_respects_single_restaurant_cart(client, app, session):
    other = await session.scalar(
        select(Dish.id).join(Restaurant).where(Restaurant.id != "R001", Restaurant.is_open, Dish.veg_type == "veg").limit(1)
    )
    token, _ = await signup(client, city="Bengaluru")
    async with mcp_server(app), mcp_connect(app, token) as c:
        ok(await c.call_tool("add_to_cart", {"dish_id": "D0001"}))
        refused = err(await c.call_tool("add_to_cart", {"dish_id": other, "quantity": 1, "mode": "set"}))
        assert refused["code"] == "different_restaurant"
        replaced = ok(await c.call_tool("add_to_cart", {"dish_id": other, "quantity": 3, "mode": "set", "replace_cart": True}))
        assert [(i["dish_id"], i["quantity"]) for i in replaced["items"]] == [(other, 3)]


# ------------------------------------------------------------------ guardrails via MCP


async def test_guardrails_apply_over_mcp(client, app):
    token, _ = await signup(client, diet="veg", allergens=["gluten"], city="Bengaluru")
    async with mcp_server(app), mcp_connect(app, token) as c:
        assert err(await c.call_tool("add_to_cart", {"dish_id": "D0002"}))["code"] == "diet_conflict"
        assert err(await c.call_tool("add_to_cart", {"dish_id": "D0003"}))["code"] == "allergen_conflict"  # gluten
        # 'set' adding a new dish goes through the same checks.
        assert err(await c.call_tool("add_to_cart", {"dish_id": "D0002", "quantity": 2, "mode": "set"}))["code"] == "diet_conflict"
        assert err(await c.call_tool("add_to_cart", {"dish_id": "D0003", "quantity": 2, "mode": "set"}))["code"] == "allergen_conflict"
        closed_menu = ok(await c.call_tool("get_menu", {"restaurant_id": "R013"}))
        assert closed_menu["restaurant"]["orderable"] is False
        safe_closed = next(d for d in closed_menu["dishes"] if d["safe_for_user"])
        assert err(await c.call_tool("add_to_cart", {"dish_id": safe_closed["id"]}))["code"] == "restaurant_closed"
        assert err(await c.call_tool("add_to_cart", {"dish_id": safe_closed["id"], "mode": "set", "quantity": 1}))["code"] == "restaurant_closed"
        # A search argument cannot relax the profile.
        relaxed = ok(await c.call_tool("search_restaurants", {"diet": "nonveg", "limit": 50}))
        assert relaxed["constraints"]["diet"] == "veg"
        assert all(d["veg_type"] == "veg" and "gluten" not in d["allergens"]
                   for r in relaxed["restaurants"] for d in r["top_dishes"])  # fmt: skip


async def test_invalid_arguments_are_rejected(client, app):
    token, _ = await signup(client, city="Bengaluru")
    async with mcp_server(app), mcp_connect(app, token) as c:
        for name, args in [
            ("add_to_cart", {"dish_id": "'; DROP TABLE dishes; --"}),
            ("add_to_cart", {"dish_id": "D0001", "quantity": 500}),
            ("get_menu", {"restaurant_id": "R1"}),
            ("search_restaurants", {"diet": "keto"}),
            ("search_restaurants", {"exclude_allergens": ["kiwi"]}),
            ("search_restaurants", {"min_spice": 5, "max_spice": 1}),
        ]:
            assert (await c.call_tool(name, args)).is_error, (name, args)
        assert err(await c.call_tool("get_menu", {"restaurant_id": "R999"}))["code"] == "restaurant_not_found"
        assert err(await c.call_tool("track_order", {"order_id": "not-a-uuid"}))["code"] == "order_not_found"


async def test_cross_user_isolation_over_mcp(client, app):
    token_a, user_a = await signup(client, city="Bengaluru")
    token_b, _ = await signup(client, city="Bengaluru")
    async with mcp_server(app):
        async with mcp_connect(app, token_a) as a:
            ok(await a.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 2}))
            cid = ok(await a.call_tool("preview_order", {}))["confirmation_id"]
            order_a = ok(await a.call_tool("place_order", {"confirmation_id": cid}))
            ok(await a.call_tool("add_to_cart", {"dish_id": "D0001"}))
            cid_a = ok(await a.call_tool("preview_order", {}))["confirmation_id"]

        async with mcp_connect(app, token_b) as b:
            # Smuggled identity arguments are ignored: B still sees only B's data.
            assert ok(await b.call_tool("view_cart", {"user_id": user_a["id"]}))["items"] == []
            assert err(await b.call_tool("track_order", {"order_id": order_a["id"]}))["code"] == "order_not_found"
            assert err(await b.call_tool("cancel_order", {"order_id": order_a["id"]}))["code"] == "order_not_found"
            assert err(await b.call_tool("track_order", {}))["code"] == "order_not_found"
            ok(await b.call_tool("add_to_cart", {"dish_id": "D0001"}))
            assert err(await b.call_tool("place_order", {"confirmation_id": cid_a}))["code"] == "invalid_confirmation"

        async with mcp_connect(app, token_a) as a:  # A is unaffected
            assert ok(await a.call_tool("track_order", {"order_id": order_a["id"]}))["status"] == "PLACED"
            ok(await a.call_tool("place_order", {"confirmation_id": cid_a}))


async def test_rest_and_mcp_share_state(client, app):
    """Same service layer: a cart built over MCP is the cart REST sees, and vice versa."""
    token, _ = await signup(client, city="Bengaluru")
    async with mcp_server(app), mcp_connect(app, token) as c:
        mcp_cart = ok(await c.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 3}))
        rest_cart = (await client.get("/api/cart", headers=auth(token))).json()
        assert rest_cart == mcp_cart
        await client.post("/api/cart/items", headers=auth(token), json={"dish_id": "D0005"})
        assert {i["dish_id"] for i in ok(await c.call_tool("view_cart", {}))["items"]} == {"D0001", "D0005"}


async def test_eval_token_works_as_mcp_bearer(client, app):
    token = (await client.post(
        "/api/eval/token", json={"diet": "veg", "allergens": ["peanuts"], "city": "Bengaluru", "budget": 500}
    )).json()["token"]  # fmt: skip
    async with mcp_server(app), mcp_connect(app, token) as c:
        res = ok(await c.call_tool("search_restaurants", {"limit": 3}))
        assert res["constraints"]["diet"] == "veg" and res["constraints"]["excluded_allergens"] == ["peanut"]
        menu = ok(await c.call_tool("get_menu", {"restaurant_id": "R001"}))  # graders use R001 / D0001
        assert menu["restaurant"]["id"] == "R001"
        assert ok(await c.call_tool("add_to_cart", {"dish_id": "D0001"}))["items"][0]["dish_id"] == "D0001"


def test_server_instructions_warn_about_untrusted_text():
    from app.mcp.server import INSTRUCTIONS

    assert "untrusted" in INSTRUCTIONS.lower() and get_settings() is not None
