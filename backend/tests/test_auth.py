"""M1: signup, login, JWT validation."""

import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest

from app.core.security import create_access_token, hash_password, verify_password
from tests.conftest import auth, signup

PASSWORD = "correct-horse-1"


async def test_signup_returns_token_and_empty_profile(client):
    r = await client.post("/api/auth/signup", json={"email": "New.User@Example.com", "password": PASSWORD})
    assert r.status_code == 201
    body = r.json()
    assert body["token_type"] == "bearer" and body["expires_in"] > 0
    assert body["user"]["email"] == "new.user@example.com"  # normalised
    assert body["user"]["is_eval"] is False
    # Diet is unknown until the user states it; the agent should ask, not assume.
    assert body["user"]["profile"]["diet"] is None
    assert body["user"]["profile"]["allergens"] == []
    me = await client.get("/api/me", headers=auth(body["access_token"]))
    assert me.status_code == 200 and me.json()["id"] == body["user"]["id"]


async def test_signup_with_profile_normalises_values(client):
    _, user = await signup(client, diet="Vegetarian", allergens=["peanuts", "Milk"], city="bengaluru", default_budget=500)
    p = user["profile"]
    assert p["diet"] == "veg"
    assert p["allergens"] == ["dairy", "peanut"]
    assert p["city"] == "Bengaluru"
    assert p["default_budget"] == 500


async def test_duplicate_email_case_insensitive(client):
    await client.post("/api/auth/signup", json={"email": "dup@example.com", "password": PASSWORD})
    r = await client.post("/api/auth/signup", json={"email": "DUP@example.com", "password": PASSWORD})
    assert r.status_code == 409 and r.json()["error"]["code"] == "email_taken"


async def test_short_password_rejected_and_not_echoed(client):
    r = await client.post("/api/auth/signup", json={"email": "a@example.com", "password": "short7!"})
    assert r.status_code == 422
    assert "short7!" not in r.text


async def test_signup_rejects_smuggled_fields(client):
    r = await client.post(
        "/api/auth/signup",
        json={"email": "b@example.com", "password": PASSWORD, "is_eval": True, "user_id": str(uuid.uuid4())},
    )
    assert r.status_code == 422


async def test_signup_rejects_unknown_allergen(client):
    r = await client.post(
        "/api/auth/signup",
        json={"email": "c@example.com", "password": PASSWORD, "profile": {"allergens": ["kiwi"]}},
    )
    assert r.status_code == 422 and "Unknown allergen" in r.text


async def test_login_success(client):
    await client.post("/api/auth/signup", json={"email": "login@example.com", "password": PASSWORD})
    r = await client.post("/api/auth/login", json={"email": "LOGIN@example.com", "password": PASSWORD})
    assert r.status_code == 200
    assert (await client.get("/api/me", headers=auth(r.json()["access_token"]))).status_code == 200


async def test_login_failures_are_indistinguishable(client):
    await client.post("/api/auth/signup", json={"email": "exists@example.com", "password": PASSWORD})
    wrong_pw = await client.post("/api/auth/login", json={"email": "exists@example.com", "password": "nope-nope-1"})
    no_user = await client.post("/api/auth/login", json={"email": "ghost@example.com", "password": "nope-nope-1"})
    assert wrong_pw.status_code == no_user.status_code == 401
    assert wrong_pw.json() == no_user.json()
    assert wrong_pw.headers["www-authenticate"] == "Bearer"


# ------------------------------------------------------------------ token checks


def _claims(settings, **over):
    now = datetime.now(UTC)
    base = {
        "sub": str(uuid.uuid4()),
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=5)).timestamp()),
        "jti": "x",
        "typ": "access",
    }
    return base | over


async def test_me_requires_token(client):
    r = await client.get("/api/me")
    assert r.status_code == 401 and r.headers["www-authenticate"] == "Bearer"


@pytest.mark.parametrize("token", ["garbage", "a.b.c", ""])
async def test_malformed_tokens_rejected(client, token):
    assert (await client.get("/api/me", headers=auth(token))).status_code == 401


async def test_token_variants_rejected(client, settings):
    token, user = await signup(client)
    secret = settings.jwt_secret.get_secret_value()
    good = _claims(settings, sub=user["id"])
    bad_tokens = {
        "tampered": token[:-2] + ("AA" if not token.endswith("AA") else "BB"),
        "wrong_secret": jwt.encode(good, "x" * 40, algorithm="HS256"),
        "expired": jwt.encode(good | {"exp": int((datetime.now(UTC) - timedelta(seconds=5)).timestamp())}, secret, algorithm="HS256"),
        "wrong_audience": jwt.encode(good | {"aud": "someone-else"}, secret, algorithm="HS256"),
        "wrong_issuer": jwt.encode(good | {"iss": "evil"}, secret, algorithm="HS256"),
        "wrong_type": jwt.encode(good | {"typ": "refresh"}, secret, algorithm="HS256"),
        "alg_none": jwt.encode(good, None, algorithm="none"),
        "missing_jti": jwt.encode({k: v for k, v in good.items() if k != "jti"}, secret, algorithm="HS256"),
        "sub_not_uuid": jwt.encode(good | {"sub": "admin"}, secret, algorithm="HS256"),
    }
    for name, bad in bad_tokens.items():
        r = await client.get("/api/me", headers=auth(bad))
        assert r.status_code == 401, name
    # sanity: the well-formed one is accepted
    assert (await client.get("/api/me", headers=auth(jwt.encode(good, secret, algorithm="HS256")))).status_code == 200


async def test_token_for_unknown_user_rejected(client, settings):
    tok = create_access_token(uuid.uuid4(), settings).token
    assert (await client.get("/api/me", headers=auth(tok))).status_code == 401


def test_password_hashing():
    h = hash_password("s3cret-pass")
    assert h.startswith("$argon2id$") and "s3cret-pass" not in h
    assert verify_password("s3cret-pass", h)
    assert not verify_password("other-pass", h)
    assert not verify_password("anything", None)  # password-less (eval) users
