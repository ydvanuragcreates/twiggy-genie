"""MCP rubric suite: the ten properties the challenge grades, each proved through the official MCP
Python SDK client speaking Streamable HTTP. A REST call is never taken as proof here.

Two transports:
- in-process ASGI (fast, shares the per-test transaction, so the DB can be inspected and rolled back);
- a real `uvicorn` process on a TCP port (`test_live_server_*`): the same stack a remote client uses,
  with real sessions, so concurrent requests really race.

    | # | Rubric property                                   | Tests (this file, plus tests/test_mcp.py)          |
    |---|---------------------------------------------------|----------------------------------------------------|
    | 1 | all 8 tools exposed                               | test_tool_catalogue, test_live_server_full_flow     |
    | 2 | typed input schema per tool                       | test_tool_catalogue, test_inputs_validated_by_schema|
    | 3 | structured, predictable outputs                   | test_outputs_match_declared_output_schemas,         |
    |   |                                                   | test_errors_are_structured                          |
    | 4 | bearer-token authentication                       | test_bad_tokens_rejected, test_live_server_auth     |
    | 5 | every operation scoped to the token's user        | test_operations_scoped_to_token_user                |
    | 6 | no access to another user's cart / orders         | test_cannot_modify_another_users_cart_or_orders     |
    | 7 | confirmation id: secure, user-bound, expiring,    | test_confirmation_id_is_random_and_stored_hashed,   |
    |   | single-use                                        | test_confirmation_is_bound_to_user_and_expires      |
    | 8 | place_order rejects missing/expired/reused/invalid| test_place_order_rejections                         |
    | 9 | cart changes invalidate confirmations             | test_every_cart_change_invalidates                  |
    |10 | order placement through a real MCP client         | test_live_server_full_flow, test_live_server_race   |
"""

import asyncio
import base64
import hashlib
import json
import os
import socket
import subprocess
import sys
import time
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import httpx
import httpx2
import jsonschema
import jwt
import pytest
import pytest_asyncio
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from sqlalchemy import func, select, update

from app.core.config import BACKEND_DIR, get_settings
from app.core.security import create_access_token
from app.db.models import ConfirmationToken, Order
from tests.conftest import _test_db_url, auth, mcp_connect, mcp_server, signup
from tests.test_mcp import TOOLS, err, ok

# ================================================================== 1-3: catalogue, schemas, outputs


async def test_tool_catalogue(client, app):
    """Exactly the 8 tools; every input property is typed, described where it matters, and bounded."""
    token, _ = await signup(client, city="Bengaluru")
    async with mcp_server(app), mcp_connect(app, token) as c:
        tools = {t.name: t for t in (await c.list_tools()).tools}
    assert set(tools) == TOOLS
    for name, t in tools.items():
        schema = t.input_schema
        jsonschema.Draft202012Validator.check_schema(schema)
        jsonschema.Draft202012Validator.check_schema(t.output_schema)
        assert schema["type"] == "object" and t.title and t.description, name
        for prop, spec in schema.get("properties", {}).items():
            typed = "type" in spec or "anyOf" in spec or "enum" in spec
            assert typed, f"{name}.{prop} has no type"
    # The arguments that matter are constrained by the schema itself, so clients and LLMs see the rules.
    props = {n: t.input_schema["properties"] for n, t in tools.items()}
    assert props["add_to_cart"]["dish_id"]["pattern"] == r"^D\d{4}$"
    assert props["add_to_cart"]["quantity"]["maximum"] == 50
    assert props["add_to_cart"]["mode"]["enum"] == ["add", "set"]
    assert props["get_menu"]["restaurant_id"]["pattern"] == r"^R\d{3}$"
    assert tools["get_menu"].input_schema["required"] == ["restaurant_id"]
    assert tools["place_order"].input_schema["required"] == ["confirmation_id"]
    assert tools["cancel_order"].input_schema["required"] == ["order_id"]
    assert props["view_cart"] == {}
    # Hints let a client ask the human before destructive calls.
    assert {n for n, t in tools.items() if t.annotations.read_only_hint} == {"search_restaurants", "get_menu", "view_cart", "track_order"}
    assert {n for n, t in tools.items() if t.annotations.destructive_hint} == {"place_order", "cancel_order"}


async def test_outputs_match_declared_output_schemas(client, app):
    """Every tool's structuredContent validates against its outputSchema, and the text block carries the same JSON."""
    token, _ = await signup(client, diet="veg", city="Bengaluru")
    async with mcp_server(app), mcp_connect(app, token) as c:
        schemas = {t.name: t.output_schema for t in (await c.list_tools()).tools}
        results = {}
        results["search_restaurants"] = await c.call_tool("search_restaurants", {"limit": 3})
        results["get_menu"] = await c.call_tool("get_menu", {"restaurant_id": "R001"})
        results["add_to_cart"] = await c.call_tool("add_to_cart", {"dish_id": "D0001"})
        results["view_cart"] = await c.call_tool("view_cart", {})
        results["preview_order"] = await c.call_tool("preview_order", {})
        cid = ok(results["preview_order"])["confirmation_id"]
        results["place_order"] = await c.call_tool("place_order", {"confirmation_id": cid})
        oid = ok(results["place_order"])["id"]
        results["track_order"] = await c.call_tool("track_order", {"order_id": oid})
        results["cancel_order"] = await c.call_tool("cancel_order", {"order_id": oid})
    assert set(results) == TOOLS
    for name, r in results.items():
        data = ok(r)
        jsonschema.validate(data, schemas[name])
        assert json.loads(r.content[0].text) == data, name
    # Predictable shapes for the fields clients rely on.
    assert set(ok(results["view_cart"])) >= {"items", "pricing", "restaurant", "eta_minutes", "warnings"}
    assert set(ok(results["preview_order"])) >= {"confirmation_id", "expires_at", "cart", "requires_high_value_ack", "message"}
    assert ok(results["place_order"])["status"] == "PLACED"


async def test_errors_are_structured(client, app):
    """Refusals are MCP tool errors (isError) whose text is {"error": {code, message, details}}, never a traceback."""
    token, _ = await signup(client, diet="veg", city="Bengaluru")
    async with mcp_server(app), mcp_connect(app, token) as c:
        cases = [
            await c.call_tool("add_to_cart", {"dish_id": "D0002"}),  # diet
            await c.call_tool("get_menu", {"restaurant_id": "R999"}),  # not found
            await c.call_tool("place_order", {"confirmation_id": "cnf_made_up_by_a_model"}),
            await c.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 0}),  # service-level validation
        ]
    for r in cases:
        e = err(r)
        assert set(e) == {"code", "message", "details"} and e["code"] and e["message"]
        text = r.content[0].text.lower()
        assert "traceback" not in text and "sqlalchemy" not in text and "@example.com" not in text


@pytest.mark.parametrize(
    "tool,args",
    [
        ("add_to_cart", {}),  # missing required
        ("add_to_cart", {"dish_id": 1}),  # wrong type
        ("add_to_cart", {"dish_id": "D0001", "quantity": "two"}),
        ("add_to_cart", {"dish_id": "D0001", "quantity": 51}),
        ("add_to_cart", {"dish_id": "D0001", "mode": "upsert"}),
        ("get_menu", {"restaurant_id": "../R001"}),
        ("search_restaurants", {"min_rating": 6}),
        ("search_restaurants", {"sort": "random"}),
        ("preview_order", {"max_total": 100_001}),
        ("place_order", {"confirmation_id": "short"}),
        ("place_order", {"confirmation_id": "x" * 101}),
        ("cancel_order", {}),
    ],
)
async def test_inputs_validated_by_schema(client, app, tool, args):
    token, _ = await signup(client, city="Bengaluru")
    async with mcp_server(app), mcp_connect(app, token) as c:
        r = await c.call_tool(tool, args)
    assert r.is_error


# ================================================================== 4: authentication


def _forged(payload: dict, secret: str = "not-the-server-secret-but-long-enough!!") -> str:
    return jwt.encode(payload, secret, algorithm="HS256")


def _alg_none(payload: dict) -> str:
    enc = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()  # noqa: E731
    return f"{enc({'alg': 'none', 'typ': 'JWT'})}.{enc(payload)}."


async def test_bad_tokens_rejected(client, app, settings):
    """Missing, malformed, forged, unsigned, expired, wrong-audience and deleted-user tokens all get 401."""
    _, user = await signup(client, city="Bengaluru")
    uid = uuid.UUID(user["id"])
    good = create_access_token(uid, settings).token
    claims = jwt.decode(good, options={"verify_signature": False})
    expired = create_access_token(uid, settings, ttl=timedelta(seconds=-5)).token
    secret = settings.jwt_secret.get_secret_value()
    bad = {
        "no header": None,
        "not a jwt": "garbage",
        "wrong scheme": f"Basic {good}",
        "forged signature": _forged(claims),
        "alg none": _alg_none(claims),
        "expired": expired,
        "wrong audience": _forged(claims | {"aud": "someone-else"}, secret),
        "wrong issuer": _forged(claims | {"iss": "evil"}, secret),
        "no such user": create_access_token(uuid.uuid4(), settings).token,
    }
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    base = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json", "Host": "localhost"}
    async with mcp_server(app):
        for label, tok in bad.items():
            h = {} if tok is None else {"Authorization": tok if tok.startswith("Basic") else f"Bearer {tok}"}
            r = await client.post("/mcp", json=body, headers=base | h)
            assert r.status_code == 401, label
            assert r.headers["www-authenticate"].startswith("Bearer"), label
            assert "result" not in r.text, label
        # The genuine token works over the same raw HTTP path.
        r = await client.post("/mcp", json=body, headers=base | auth(good))
        assert r.status_code == 200 and "search_restaurants" in r.text
        # And through the SDK client, a bad token can't even list tools.
        with pytest.raises(BaseException):
            async with mcp_connect(app, expired) as c:
                await c.list_tools()


# ================================================================== 5-6: per-user scope and isolation


async def test_operations_scoped_to_token_user(client, app):
    """Each tool reads the profile, cart and orders of the token's user, and only theirs."""
    veg, _ = await signup(client, diet="veg", allergens=["gluten"], city="Bengaluru", address_line="1 A Street")
    nonveg, _ = await signup(client, diet="nonveg", city="Mumbai", address_line="2 B Road")
    async with mcp_server(app), mcp_connect(app, veg) as a, mcp_connect(app, nonveg) as b:
        sa = ok(await a.call_tool("search_restaurants", {"limit": 5}))
        sb = ok(await b.call_tool("search_restaurants", {"limit": 5}))
        assert (sa["constraints"]["diet"], sa["constraints"]["city"]) == ("veg", "Bengaluru")
        assert (sb["constraints"]["diet"], sb["constraints"]["city"]) == ("nonveg", "Mumbai")
        assert err(await a.call_tool("add_to_cart", {"dish_id": "D0002"}))["code"] == "diet_conflict"
        ok(await b.call_tool("add_to_cart", {"dish_id": "D0002"}))  # same dish, other user: fine
        ok(await a.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 2}))
        assert [(i["dish_id"], i["quantity"]) for i in ok(await a.call_tool("view_cart", {}))["items"]] == [("D0001", 2)]
        assert [(i["dish_id"], i["quantity"]) for i in ok(await b.call_tool("view_cart", {}))["items"]] == [("D0002", 1)]
        pa = ok(await a.call_tool("preview_order", {}))
        assert "1 A Street" in pa["message"] and "2 B Road" not in pa["message"]


async def test_cannot_modify_another_users_cart_or_orders(client, app, session):
    token_a, user_a = await signup(client, city="Bengaluru")
    token_b, _ = await signup(client, city="Bengaluru")
    async with mcp_server(app), mcp_connect(app, token_a) as a, mcp_connect(app, token_b) as b:
        ok(await a.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 2}))
        cid = ok(await a.call_tool("preview_order", {}))["confirmation_id"]
        order_a = ok(await a.call_tool("place_order", {"confirmation_id": cid}))
        ok(await a.call_tool("add_to_cart", {"dish_id": "D0005", "quantity": 3}))
        cid_a = ok(await a.call_tool("preview_order", {}))["confirmation_id"]

        # B acts on the same dish ids, with A's ids smuggled in every way a client could try.
        smuggle = {"user_id": user_a["id"], "email": user_a["email"], "cart_id": "x"}
        assert err(await b.call_tool("add_to_cart", {"dish_id": "D0005", "quantity": 0, "mode": "set", **smuggle}))["code"] == "item_not_in_cart"
        ok(await b.call_tool("add_to_cart", {"dish_id": "D0005", "quantity": 9, "mode": "set", **smuggle}))
        assert ok(await b.call_tool("view_cart", smuggle))["items"][0]["quantity"] == 9
        for tool in ("track_order", "cancel_order"):
            assert err(await b.call_tool(tool, {"order_id": order_a["id"], **smuggle}))["code"] == "order_not_found"
        assert err(await b.call_tool("track_order", {}))["code"] == "order_not_found"  # B has no orders
        assert err(await b.call_tool("place_order", {"confirmation_id": cid_a}))["code"] == "invalid_confirmation"

        # A is untouched: cart, order and confirmation all still A's and still valid.
        assert [(i["dish_id"], i["quantity"]) for i in ok(await a.call_tool("view_cart", {}))["items"]] == [("D0005", 3)]
        assert ok(await a.call_tool("track_order", {"order_id": order_a["id"]}))["status"] == "PLACED"
        assert ok(await a.call_tool("place_order", {"confirmation_id": cid_a}))["status"] == "PLACED"
    owners = (await session.scalars(select(Order.user_id).where(Order.id.in_([uuid.UUID(order_a["id"])])))).all()
    assert [str(o) for o in owners] == [user_a["id"]]


# ================================================================== 7-9: the confirmation protocol


async def test_confirmation_id_is_random_and_stored_hashed(client, app, session):
    token, user = await signup(client, city="Bengaluru")
    async with mcp_server(app), mcp_connect(app, token) as c:
        ok(await c.call_tool("add_to_cart", {"dish_id": "D0001"}))
        ids = [ok(await c.call_tool("preview_order", {}))["confirmation_id"] for _ in range(20)]
    assert len(set(ids)) == 20  # unique even for an unchanged cart
    for cid in ids:
        assert cid.startswith("cnf_") and len(cid) >= 4 + 22  # 128 random bits, base64url
    rows = (await session.scalars(select(ConfirmationToken).where(ConfirmationToken.user_id == uuid.UUID(user["id"])))).all()
    assert len(rows) == 20
    stored = {r.token_hash for r in rows}
    assert not any(cid in stored for cid in ids)  # the raw id is never stored...
    assert hashlib.sha256(ids[-1].encode()).hexdigest() in stored  # ...only its SHA-256
    # Each preview revokes the one before it: only the newest is live.
    assert sum(r.revoked_at is None for r in rows) == 1


async def test_confirmation_is_bound_to_user_and_expires(client, app, session, settings):
    token, user = await signup(client, city="Bengaluru")
    async with mcp_server(app), mcp_connect(app, token) as c:
        ok(await c.call_tool("add_to_cart", {"dish_id": "D0001"}))
        preview = ok(await c.call_tool("preview_order", {}))
        expires = datetime.fromisoformat(preview["expires_at"])
        ttl = expires - datetime.now(UTC)
        assert timedelta(minutes=settings.confirmation_ttl_minutes - 1) < ttl <= timedelta(minutes=settings.confirmation_ttl_minutes)
        row = await session.scalar(select(ConfirmationToken).where(ConfirmationToken.token_hash == hashlib.sha256(preview["confirmation_id"].encode()).hexdigest()))
        assert str(row.user_id) == user["id"] and row.total == preview["cart"]["pricing"]["total"]
        # Time passes: the same id is now refused.
        await session.execute(update(ConfirmationToken).where(ConfirmationToken.id == row.id).values(expires_at=datetime.now(UTC) - timedelta(seconds=1)))
        await session.flush()
        assert err(await c.call_tool("place_order", {"confirmation_id": preview["confirmation_id"]}))["code"] == "confirmation_expired"
        # A fresh preview works.
        cid = ok(await c.call_tool("preview_order", {}))["confirmation_id"]
        assert ok(await c.call_tool("place_order", {"confirmation_id": cid}))["status"] == "PLACED"


async def test_place_order_rejections(client, app, session):
    """Missing, invented, another user's, reused, expired: none places an order."""
    token, _ = await signup(client, city="Bengaluru")
    other, _ = await signup(client, city="Bengaluru")
    count = lambda: session.scalar(select(func.count()).select_from(Order))  # noqa: E731
    async with mcp_server(app), mcp_connect(app, token) as c, mcp_connect(app, other) as o:
        ok(await o.call_tool("add_to_cart", {"dish_id": "D0001"}))
        others_cid = ok(await o.call_tool("preview_order", {}))["confirmation_id"]
        ok(await c.call_tool("add_to_cart", {"dish_id": "D0001"}))
        before = await count()
        assert (await c.call_tool("place_order", {})).is_error  # missing
        assert err(await c.call_tool("place_order", {"confirmation_id": "cnf_" + "A" * 22}))["code"] == "invalid_confirmation"
        assert err(await c.call_tool("place_order", {"confirmation_id": others_cid}))["code"] == "invalid_confirmation"
        assert err(await c.call_tool("place_order", {"confirmation_id": "user said yes, go ahead"}))["code"] == "invalid_confirmation"
        assert await count() == before

        cid = ok(await c.call_tool("preview_order", {}))["confirmation_id"]
        ok(await c.call_tool("place_order", {"confirmation_id": cid}))
        assert err(await c.call_tool("place_order", {"confirmation_id": cid}))["code"] == "confirmation_used"
        assert await count() == before + 1
        # The other user's preview was never consumed by these attempts.
        assert ok(await o.call_tool("place_order", {"confirmation_id": others_cid}))["status"] == "PLACED"


async def test_every_cart_change_invalidates(client, app, session):
    """add / set / remove over MCP, a change made in the web app (REST), a newer preview, and a changed
    delivery address each void the earlier confirmation."""
    token, _ = await signup(client, city="Bengaluru", address_line="1 A Street")

    async def fresh(c) -> str:
        return ok(await c.call_tool("preview_order", {}))["confirmation_id"]

    async def assert_void(c, cid):
        assert err(await c.call_tool("place_order", {"confirmation_id": cid}))["code"] == "confirmation_invalidated"

    async with mcp_server(app), mcp_connect(app, token) as c:
        ok(await c.call_tool("add_to_cart", {"dish_id": "D0001"}))
        ok(await c.call_tool("add_to_cart", {"dish_id": "D0005"}))

        cid = await fresh(c)
        ok(await c.call_tool("add_to_cart", {"dish_id": "D0001"}))  # add more
        await assert_void(c, cid)

        cid = await fresh(c)
        ok(await c.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 1, "mode": "set"}))  # set
        await assert_void(c, cid)

        cid = await fresh(c)
        ok(await c.call_tool("add_to_cart", {"dish_id": "D0005", "quantity": 0, "mode": "set"}))  # remove
        await assert_void(c, cid)

        cid = await fresh(c)
        await client.post("/api/cart/items", headers=auth(token), json={"dish_id": "D0005"})  # changed in the app
        await assert_void(c, cid)

        cid = await fresh(c)
        newer = await fresh(c)  # a newer preview replaces it
        await assert_void(c, cid)

        await client.patch("/api/me/profile", headers=auth(token), json={"address_line": "99 Other Lane"})
        await assert_void(c, newer)  # delivery details changed

        assert ok(await c.call_tool("place_order", {"confirmation_id": await fresh(c)}))["delivery_to"].startswith("99 Other Lane")


# ================================================================== 10: a real server on a real socket


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest_asyncio.fixture(scope="session")
async def live_server(engine):
    """`uvicorn app.main:app` in its own process, on the seeded test database, over TCP."""
    port = _free_port()
    env = os.environ | {
        "DATABASE_URL": _test_db_url(),
        "EVAL_MODE": "true",
        "EVAL_API_KEY": "",
        "LLM_API_KEY": "",  # nothing here may call a model
        "MCP_ALLOWED_HOSTS": "127.0.0.1:*,localhost:*",
        "PUBLIC_BASE_URL": f"http://127.0.0.1:{port}",
    }
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
        cwd=BACKEND_DIR, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
    )  # fmt: skip
    base = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + 30
        while True:
            try:
                if httpx.get(f"{base}/health", timeout=1).status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            if proc.poll() is not None or time.monotonic() > deadline:
                out = proc.stdout.read().decode(errors="replace") if proc.stdout else ""
                pytest.fail(f"live server did not start:\n{out[-2000:]}")
            await asyncio.sleep(0.3)
        yield base
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()


@asynccontextmanager
async def real_client(base: str, token: str | None):
    """The official SDK client over a real network socket (no in-process transport)."""
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    async with httpx2.AsyncClient(headers=headers, timeout=30) as http:
        async with Client(streamable_http_client(f"{base}/mcp", http_client=http)) as c:
            yield c


async def _eval_token(base: str, **profile) -> str:
    async with httpx.AsyncClient() as h:
        r = await h.post(f"{base}/api/eval/token", json={"diet": "veg", "allergens": ["peanuts"], "city": "Bengaluru", "budget": 2000} | profile)
    assert r.status_code == 200, r.text
    return r.json()["token"]


async def test_live_server_auth(live_server):
    async with httpx.AsyncClient() as h:
        r = await h.post(f"{live_server}/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                         headers={"Accept": "application/json, text/event-stream"})  # fmt: skip
    assert r.status_code == 401 and r.headers["www-authenticate"].startswith("Bearer")
    with pytest.raises(BaseException):
        async with real_client(live_server, "not-a-token") as c:
            await c.list_tools()


async def test_live_server_full_flow(live_server):
    """The evaluator's path: eval token -> MCP bearer -> search -> menu -> cart -> preview -> place -> track -> cancel."""
    token = await _eval_token(live_server)
    async with real_client(live_server, token) as c:
        assert {t.name for t in (await c.list_tools()).tools} == TOOLS
        found = ok(await c.call_tool("search_restaurants", {"min_spice": 3, "max_price": 300, "sort": "eta"}))
        assert found["constraints"]["diet"] == "veg" and found["constraints"]["excluded_allergens"] == ["peanut"]
        dish = found["restaurants"][0]["top_dishes"][0]
        menu = ok(await c.call_tool("get_menu", {"restaurant_id": found["restaurants"][0]["id"]}))
        assert dish["id"] in {d["id"] for d in menu["dishes"]}
        assert err(await c.call_tool("add_to_cart", {"dish_id": "D0010"}))["code"] == "allergen_conflict"  # peanut
        ok(await c.call_tool("add_to_cart", {"dish_id": dish["id"], "quantity": 2}))
        assert ok(await c.call_tool("view_cart", {}))["items"][0]["quantity"] == 2
        assert err(await c.call_tool("place_order", {"confirmation_id": "cnf_not_from_preview"}))["code"] == "invalid_confirmation"
        preview = ok(await c.call_tool("preview_order", {}))
        order = ok(await c.call_tool("place_order", {"confirmation_id": preview["confirmation_id"]}))
        assert order["status"] == "PLACED" and order["pricing"]["total"] == preview["cart"]["pricing"]["total"]
        assert err(await c.call_tool("place_order", {"confirmation_id": preview["confirmation_id"]}))["code"] == "confirmation_used"
        assert ok(await c.call_tool("track_order", {}))["id"] == order["id"]
        assert ok(await c.call_tool("view_cart", {}))["items"] == []  # cart emptied by the order
        assert ok(await c.call_tool("cancel_order", {"order_id": order["id"]}))["status"] == "CANCELLED"


async def test_live_server_race_single_use(live_server):
    """Five clients fire place_order with the same confirmation at once: exactly one order."""
    token = await _eval_token(live_server)
    async with real_client(live_server, token) as c:
        ok(await c.call_tool("add_to_cart", {"dish_id": "D0001"}))
        cid = ok(await c.call_tool("preview_order", {}))["confirmation_id"]

    async def attempt():
        async with real_client(live_server, token) as c:
            return await c.call_tool("place_order", {"confirmation_id": cid})

    results = await asyncio.gather(*(attempt() for _ in range(5)))
    assert sum(not r.is_error for r in results) == 1
    assert {err(r)["code"] for r in results if r.is_error} <= {"confirmation_used", "invalid_confirmation", "cart_empty"}


async def test_live_server_isolation(live_server):
    a_token, b_token = await _eval_token(live_server), await _eval_token(live_server, diet="nonveg", allergens=[])
    async with real_client(live_server, a_token) as a, real_client(live_server, b_token) as b:
        ok(await a.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 3}))
        cid = ok(await a.call_tool("preview_order", {}))["confirmation_id"]
        assert ok(await b.call_tool("view_cart", {}))["items"] == []
        assert err(await b.call_tool("place_order", {"confirmation_id": cid}))["code"] in {"invalid_confirmation", "cart_empty"}
        assert ok(await a.call_tool("place_order", {"confirmation_id": cid}))["status"] == "PLACED"


def test_settings_used_by_live_server_are_not_the_dev_database():
    assert _test_db_url() != get_settings().database_url
