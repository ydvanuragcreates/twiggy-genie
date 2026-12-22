"""POST /api/eval/token: exact contract plus its protections."""

import pytest
from pydantic import SecretStr

from app.core.errors import AuthenticationFailed
from app.services import auth as auth_service
from tests.conftest import auth

BODY = {"diet": "veg", "allergens": ["peanuts"], "city": "Bengaluru", "budget": 500}


async def test_contract_and_profile(client):
    r = await client.post("/api/eval/token", json=BODY)
    assert r.status_code == 200
    assert list(r.json()) == ["token"]  # exactly {"token": "..."}

    me = await client.get("/api/me", headers=auth(r.json()["token"]))
    assert me.status_code == 200
    user = me.json()
    assert user["is_eval"] is True
    assert user["profile"] | {} == {
        "full_name": None,
        "address_line": None,
        "city": "Bengaluru",
        "lat": None,
        "lng": None,
        "diet": "veg",
        "allergens": ["peanut"],
        "default_budget": 500,
    }


async def test_each_call_creates_a_fresh_user(client):
    t1 = (await client.post("/api/eval/token", json=BODY)).json()["token"]
    t2 = (await client.post("/api/eval/token", json=BODY)).json()["token"]
    id1 = (await client.get("/api/me", headers=auth(t1))).json()["id"]
    id2 = (await client.get("/api/me", headers=auth(t2))).json()["id"]
    assert id1 != id2


async def test_optional_fields_and_extra_keys(client):
    r = await client.post("/api/eval/token", json={"diet": "jain", "city": "mumbai", "note": "ignored"})
    assert r.status_code == 200
    p = (await client.get("/api/me", headers=auth(r.json()["token"]))).json()["profile"]
    assert (p["diet"], p["allergens"], p["city"], p["default_budget"]) == ("jain", [], "Mumbai", None)


async def test_invalid_profiles_rejected(client):
    for body in [
        BODY | {"diet": "keto"},
        BODY | {"allergens": ["kiwi"]},
        BODY | {"city": "Atlantis"},
        BODY | {"budget": 0},
        {k: v for k, v in BODY.items() if k != "city"},
    ]:
        assert (await client.post("/api/eval/token", json=body)).status_code == 422, body


async def test_disabled_by_default_returns_404(client, settings):
    settings.eval_mode = False
    r = await client.post("/api/eval/token", json=BODY)
    assert r.status_code == 404


async def test_api_key_enforced_when_configured(client, settings):
    settings.eval_api_key = SecretStr("grader-key-123")
    assert (await client.post("/api/eval/token", json=BODY)).status_code == 401
    assert (await client.post("/api/eval/token", json=BODY, headers={"X-Eval-Key": "wrong"})).status_code == 401
    ok = await client.post("/api/eval/token", json=BODY, headers={"X-Eval-Key": "grader-key-123"})
    assert ok.status_code == 200


async def test_rate_limited(client, app):
    app.state.eval_limiter.limit = 3
    codes = [(await client.post("/api/eval/token", json=BODY)).status_code for _ in range(4)]
    assert codes == [200, 200, 200, 429]
    r = await client.post("/api/eval/token", json=BODY)
    assert r.json()["error"]["code"] == "rate_limited" and int(r.headers["retry-after"]) >= 1


async def test_rate_limit_also_guards_key_guessing(client, app, settings):
    settings.eval_api_key = SecretStr("grader-key-123")
    app.state.eval_limiter.limit = 2
    codes = [
        (await client.post("/api/eval/token", json=BODY, headers={"X-Eval-Key": f"guess{i}"})).status_code
        for i in range(3)
    ]
    assert codes == [401, 401, 429]


async def test_eval_user_cannot_log_in_with_password(client, session, settings):
    token = (await client.post("/api/eval/token", json=BODY)).json()["token"]
    email = (await client.get("/api/me", headers=auth(token))).json()["email"]
    assert email.endswith("@eval.invalid")
    # HTTP layer: the reserved .invalid domain fails email validation outright.
    r = await client.post("/api/auth/login", json={"email": email, "password": "anything-at-all"})
    assert r.status_code in (401, 422)
    # Service layer: even if validation were bypassed, a password-less user can't log in.
    with pytest.raises(AuthenticationFailed):
        await auth_service.login(session, settings, email=email, password="anything-at-all")
