"""Deterministic workflow evaluation for Twiggy Genie.

    cd backend
    uv run python -m scripts.eval_workflow                  # all scenarios
    uv run python -m scripts.eval_workflow --only WF13 WF15 # a subset

What it does:
1. Rebuilds an isolated database (default `twiggy_eval`, next to TEST_DATABASE_URL): drops the
   schema, runs the Alembic migrations and seeds the dataset from data/raw. The dev database is
   never written; the runner refuses to start if the two URLs match, and checks the dev database's
   order count before and after.
2. Builds the real FastAPI app on that database and runs the real MCP server (Streamable HTTP).
3. For each scenario in eval/workflow/scenarios.json it signs up fresh users
   (wf-<run>-<scenario>-<name>@eval.example.com) and runs the steps:
   - tool steps call the MCP tools through the official MCP Python SDK client;
   - chat steps send a message to Genie (POST /api/conversations/{id}/messages). The agent graph,
     guards, state machine and MCP tool calls are all real; the LLM is a deterministic stand-in
     (see `follow_brief` and `script` below), so runs are reproducible and need no API key;
   - action steps change the clock-dependent state directly (expire a confirmation, move an order's
     clock forward) so time-based behaviour is tested without waiting.
4. Compares every expectation with what actually happened, records both, and writes
   eval/workflow/results/workflow-<UTC>.json and .md (plus latest.json / latest.md).

A step passes only if every one of its checks passed; a scenario passes only if every step and
every invariant passed. Nothing is counted as passed without being checked.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import re
import secrets
import statistics
import sys
import time
import traceback
import uuid
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import httpx2
from alembic import command
from alembic.config import Config
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from sqlalchemy import func, select, text, update
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import BACKEND_DIR, Settings, get_settings
from app.db.models import ConfirmationToken, Order, OrderStatusHistory, Restaurant, User
from app.db.session import get_session
from app.main import create_app
from app.seed.catalogue import seed_catalogue
from tests.fake_llm import ScriptedLLM

REPO = BACKEND_DIR.parent
SCENARIOS = REPO / "eval" / "workflow" / "scenarios.json"
RESULTS = REPO / "eval" / "workflow" / "results"
MISSING = "<missing>"

# ================================================================== database


def eval_database_url(settings: Settings, override: str | None) -> str:
    if override:
        url = override
    elif settings.test_database_url:
        url = make_url(settings.test_database_url).set(database="twiggy_eval").render_as_string(hide_password=False)
    else:
        sys.exit("Set TEST_DATABASE_URL (or pass --database-url) so the evaluation has a database of its own.")
    if make_url(url).database == make_url(settings.database_url).database and make_url(url).host == make_url(settings.database_url).host:
        sys.exit("Refusing to run: the evaluation database must differ from DATABASE_URL.")
    return url


async def rebuild_database(url: str, dataset_dir: Path) -> None:
    """Create the database if needed, then rebuild its schema from the migrations and seed it."""
    u = make_url(url)
    admin = create_async_engine(u.set(database="postgres"), isolation_level="AUTOCOMMIT")
    async with admin.connect() as conn:
        exists = await conn.scalar(text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": u.database})
        if not exists:
            await conn.execute(text(f'CREATE DATABASE "{u.database}"'))
    await admin.dispose()

    engine = create_async_engine(url)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))

        def upgrade(sync_conn):
            cfg = Config(str(BACKEND_DIR / "alembic.ini"))
            cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
            cfg.attributes["connection"] = sync_conn
            cfg.attributes["database_url"] = url
            command.upgrade(cfg, "head")

        await conn.run_sync(upgrade)
    async with AsyncSession(engine) as s, s.begin():
        await seed_catalogue(s, dataset_dir)
    await engine.dispose()


async def count_orders(url: str) -> int | None:
    """Total orders in a database, or None if it can't be reached."""
    engine = create_async_engine(url)
    try:
        async with engine.connect() as conn:
            return await conn.scalar(select(func.count()).select_from(Order))
    except Exception:  # noqa: BLE001 - the dev database is optional for this check
        return None
    finally:
        await engine.dispose()


# ================================================================== path checks


def _split(path: str) -> list[str]:
    return [p for p in re.split(r"\.|(?=\[)", path) if p]


def resolve_path(data: Any, path: str) -> tuple[list[Any], bool]:
    """Values at `path` (`a.b[0].c`, `a[*].b`). Returns (values, has_wildcard)."""
    values, wildcard = [data], False
    for part in _split(path):
        nxt = []
        for v in values:
            if part == "[*]":
                wildcard = True
                if isinstance(v, list):
                    nxt.extend(v)
                else:
                    nxt.append(MISSING)
            elif part.startswith("["):
                i = int(part[1:-1])
                nxt.append(v[i] if isinstance(v, list) and -len(v) <= i < len(v) else MISSING)
            else:
                nxt.append(v.get(part, MISSING) if isinstance(v, dict) else MISSING)
        values = nxt
    return values, wildcard


def _one(op: str, actual: Any, expected: Any) -> bool:
    if actual is MISSING or actual == MISSING:
        return op == "absent"
    match op:
        case "eq":
            return actual == expected
        case "ne":
            return actual != expected
        case "lt" | "lte" | "gt" | "gte":
            numeric = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool)  # noqa: E731
            if not (numeric(actual) and numeric(expected)):
                return False
            return {"lt": actual < expected, "lte": actual <= expected, "gt": actual > expected, "gte": actual >= expected}[op]
        case "startswith":
            return isinstance(actual, str) and actual.startswith(expected)
        case "contains_ci":
            return isinstance(actual, str) and expected.lower() in actual.lower()
        case "not_contains":
            return isinstance(actual, (list, str)) and expected not in actual
        case "len_eq":
            return isinstance(actual, (list, dict, str)) and len(actual) == expected
        case "len_gte":
            return isinstance(actual, (list, dict, str)) and len(actual) >= expected
    raise ValueError(f"unknown op {op}")


def run_check(data: Any, check: dict) -> dict:
    values, wildcard = resolve_path(data, check["path"])
    op, expected = check["op"], check.get("value")
    if op == "any_eq":
        passed = any(v == expected for v in values)
    elif wildcard and not values:
        passed = bool(check.get("allow_empty"))
    else:
        passed = all(_one(op, v, expected) for v in values)
    if not passed and op != "any_eq":
        bad = [v for v in values if not _one(op, v, expected)]
        shown = bad[:3] if wildcard else (values[0] if values else MISSING)
    else:
        shown = values[:3] if wildcard else (values[0] if values else MISSING)
    return {
        "path": check["path"], "op": op, "expected": expected, "passed": passed,
        "actual": _clip(shown), **({"values_checked": len(values)} if wildcard else {}),
    }  # fmt: skip


def _clip(v: Any, limit: int = 300) -> Any:
    s = json.dumps(v, default=str, ensure_ascii=False)
    return v if len(s) <= limit else s[:limit] + "…"


# ================================================================== deterministic stand-ins for the LLM


def _brief(messages: list[BaseMessage]) -> str:
    m = messages[1] if len(messages) > 1 else None
    return str(m.content) if isinstance(m, SystemMessage) and str(m.content).startswith("## App state") else ""


def _next(brief: str) -> str:
    m = re.search(r"^- Next: (.*)$", brief, re.M)
    return m.group(1) if m else ""


def _ref(brief: str) -> tuple[str | None, int | None]:
    dish = re.search(r"^- Reference: .*?\((D\d{4})", brief, re.M)
    qty = re.search(r"^- Reference: .*quantity=(\d+)", brief, re.M)
    return (dish.group(1) if dish else None, int(qty.group(1)) if qty else None)


def _call(name: str, args: dict) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": f"c_{uuid.uuid4().hex[:10]}"}])


def follow_brief(messages: list[BaseMessage]) -> AIMessage:
    """Acts on the App state brief the way a well-prompted model should. It never decides a rule
    itself: references, quantities, the confirmation id and when to ask all come from code."""
    brief, last = _brief(messages), messages[-1]
    if isinstance(last, HumanMessage):
        nxt, low = _next(brief), str(last.content).lower()
        if nxt.startswith(("Ask one short clarifying question", "Before searching")):
            return AIMessage(content="Happy to help! Vegetarian or non-vegetarian, and any dish in mind?")
        if nxt.startswith("The user said yes to the preview"):
            cid = re.search(r"confirmation_id=(\S+?)\.$", nxt)
            return _call("place_order", {"confirmation_id": cid.group(1) if cid else ""})
        if nxt.startswith(("There is no valid preview", "The user accepted the higher total")):
            return _call("preview_order", {})
        if nxt.startswith("A preview is waiting"):
            return AIMessage(content="About 25 minutes. Shall I place this order? (yes/no)")
        if "menu" in low:
            return _call("get_menu", {"restaurant_id": "R001"})
        dish, qty = _ref(brief)
        if dish:
            return _call("add_to_cart", {"dish_id": dish, "quantity": qty, "mode": "set"} if qty is not None else {"dish_id": dish})
        return AIMessage(content="Could you tell me a bit more?")
    payload = json.loads(last.content) if isinstance(last, ToolMessage) else {}
    if last.name == "preview_order" and payload.get("ok"):
        return AIMessage(content=f"That's ₹{payload['result']['cart']['pricing']['total']}. Shall I place this order? (yes/no)")
    if not payload.get("ok", True):
        return AIMessage(content=f"Sorry, that didn't work ({payload['error']['code']}).")
    return AIMessage(content=f"Done ({last.name}).")


def scripted(script: list[dict]):
    """Issues the given tool calls in order (one per model call) and then replies. '@tool.path'
    arguments read the latest result of that tool in the conversation."""

    def resolve(value: Any, messages: list[BaseMessage]) -> Any:
        if not (isinstance(value, str) and value.startswith("@")):
            return value
        tool, _, path = value[1:].partition(".")
        for m in reversed(messages):
            if isinstance(m, ToolMessage) and m.name == tool:
                payload = json.loads(m.content)
                if payload.get("ok"):
                    vals, _ = resolve_path(payload["result"], path)
                    return vals[0] if vals and vals[0] != MISSING else value
                break
        return value  # unresolved: sent as-is, so the server sees exactly what a confused model would send

    def policy(messages: list[BaseMessage]) -> AIMessage:
        turn_start = max(i for i, m in enumerate(messages) if isinstance(m, HumanMessage))
        done = sum(len(m.tool_calls) for m in messages[turn_start:] if isinstance(m, AIMessage))
        if done < len(script):
            step = script[done]
            return _call(step["tool"], {k: resolve(v, messages) for k, v in step.get("args", {}).items()})
        return AIMessage(content="All done.")

    return policy


# ================================================================== running scenarios


@dataclass
class Ctx:
    run_id: str
    scenario_id: str
    client: httpx.AsyncClient
    app: Any
    sessions: async_sessionmaker
    stack: AsyncExitStack
    users: dict[str, dict] = field(default_factory=dict)  # name -> {token, id, email}
    mcp: dict[str, Client] = field(default_factory=dict)
    saved: dict[str, Any] = field(default_factory=dict)
    conversation: str | None = None


def substitute(value: Any, ctx: Ctx) -> Any:
    if isinstance(value, dict):
        return {k: substitute(v, ctx) for k, v in value.items()}
    if isinstance(value, list):
        return [substitute(v, ctx) for v in value]
    if isinstance(value, str) and value.startswith("$user:"):
        return ctx.users[value[6:]]["id"]
    if isinstance(value, str) and value.startswith("$") and not value.startswith("$city_of:"):
        name, _, path = value[1:].partition(".")
        if name not in ctx.saved:
            raise KeyError(f"no saved result named {name!r}")
        vals, _ = resolve_path(ctx.saved[name], path) if path else ([ctx.saved[name]], False)
        return vals[0]
    return value


async def make_user(ctx: Ctx, name: str, profile: dict) -> None:
    profile = dict(profile)
    if isinstance(profile.get("city"), str) and profile["city"].startswith("$city_of:"):
        async with ctx.sessions() as s:
            profile["city"] = (await s.get(Restaurant, profile["city"][9:])).city
    email = f"wf-{ctx.run_id.lower()}-{ctx.scenario_id.lower()}-{name}@eval.example.com"
    r = await ctx.client.post("/api/auth/signup", json={"email": email, "password": secrets.token_urlsafe(16), "profile": profile})
    r.raise_for_status()
    body = r.json()
    ctx.users[name] = {"token": body["access_token"], "id": body["user"]["id"], "email": email}
    http = await ctx.stack.enter_async_context(
        httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=ctx.app), base_url="http://localhost",
            headers={"Authorization": f"Bearer {body['access_token']}"}, timeout=60,
        )
    )  # fmt: skip
    ctx.mcp[name] = await ctx.stack.enter_async_context(Client(streamable_http_client("http://localhost/mcp", http_client=http)))


async def scenario_orders(ctx: Ctx) -> int:
    ids = [uuid.UUID(u["id"]) for u in ctx.users.values()]
    async with ctx.sessions() as s:
        return await s.scalar(select(func.count()).select_from(Order).where(Order.user_id.in_(ids)))


def parse_tool_result(res) -> tuple[bool, Any, dict | None]:
    """(ok, data, error). Errors are {code, message, details, source}."""
    if not res.is_error:
        return True, res.structured_content, None
    raw = res.content[0].text if res.content else ""
    try:
        err = json.loads(raw[raw.index("{") :])["error"]
        return False, err, err | {"source": "service"}
    except (ValueError, KeyError, TypeError):
        # Rejected by the MCP server's own argument validation (the tool's input schema) before the tool ran.
        source = "input_schema" if "validation error" in raw.lower() else "unparsed"
        err = {"code": "validation_failed" if source == "input_schema" else "unparsed_error", "message": raw[:300], "details": {}}
        return False, err, err | {"source": source}


async def tool_step(ctx: Ctx, step: dict) -> dict:
    who = step.get("as", "main")
    args = substitute(step.get("args", {}), ctx)
    t0 = time.perf_counter()
    res = await ctx.mcp[who].call_tool(step["tool"], args)
    latency = (time.perf_counter() - t0) * 1000
    ok, data, err = parse_tool_result(res)
    expect = step.get("expect", {})
    checks = []
    if "ok" in expect:
        checks.append({"path": "(ok)", "op": "eq", "expected": expect["ok"], "actual": ok, "passed": ok == expect["ok"]})
    if "error_code" in expect:
        actual = err["code"] if err else None
        checks.append({"path": "(error.code)", "op": "eq", "expected": expect["error_code"], "actual": actual, "passed": actual == expect["error_code"]})
    for c in expect.get("checks", []):
        checks.append(run_check(data, substitute(c, ctx)))
    if ok and step.get("save"):
        ctx.saved[step["save"]] = data
    expected_error = expect.get("ok") is False or "error_code" in expect
    return {
        "kind": "tool", "tool": step["tool"], "as": who, "args": args, "latency_ms": round(latency, 1),
        "ok": ok, "error": err, "error_expected": (not ok) and expected_error,
        "checks": checks, "passed": all(c["passed"] for c in checks),
    }  # fmt: skip


async def chat_step(ctx: Ctx, step: dict) -> dict:
    user = ctx.users["main"]
    headers = {"Authorization": f"Bearer {user['token']}"}
    if ctx.conversation is None:
        r = await ctx.client.post("/api/conversations", headers=headers, json={})
        r.raise_for_status()
        ctx.conversation = r.json()["id"]
    model = step.get("model", "follow_brief")
    policy = follow_brief if model == "follow_brief" else scripted(model["script"])
    llm = ScriptedLLM(policy=policy)
    ctx.app.state.llm_factory = lambda: llm
    before = await scenario_orders(ctx)

    events: list[dict] = []
    t0 = time.perf_counter()
    pending: dict[str, float] = {}
    tool_latency: list[dict] = []
    async with ctx.client.stream("POST", f"/api/conversations/{ctx.conversation}/messages", headers=headers, json={"content": step["chat"]}) as r:
        r.raise_for_status()
        async for line in r.aiter_lines():
            if not line.startswith("data: "):
                continue
            ev = json.loads(line[6:])
            events.append(ev)
            now = time.perf_counter()
            if ev["type"] == "tool_call":
                pending[ev["name"]] = now
            elif ev["type"] == "tool_result" and ev["name"] in pending:
                tool_latency.append({"tool": ev["name"], "ms": round((now - pending.pop(ev["name"])) * 1000, 1)})
    latency = (time.perf_counter() - t0) * 1000
    after = await scenario_orders(ctx)

    calls = [e for e in events if e["type"] == "tool_call"]
    results = [e for e in events if e["type"] == "tool_result"]
    errors = [{"tool": e["name"], "code": (e.get("error") or {}).get("code")} for e in results if not e.get("ok")]
    reply = "".join(e.get("text", e.get("content", "")) for e in events if e["type"] == "token")
    briefs = [_brief(m) for m in llm.seen]
    first_brief = briefs[0] if briefs else ""
    seen_tool_text = "\n".join(str(m.content) for msgs in llm.seen for m in msgs if isinstance(m, ToolMessage))

    expect = step.get("expect", {})
    for name, tool in step.get("save", {}).items():
        found = [e["data"] for e in results if e["name"] == tool and e.get("ok")]
        if found:
            ctx.saved[name] = found[-1]
    checks = []

    def add(path: str, op: str, expected: Any, actual: Any, passed: bool) -> None:
        checks.append({"path": path, "op": op, "expected": expected, "actual": _clip(actual), "passed": passed})

    if "tool_calls" in expect:
        names = [c["name"] for c in calls]
        add("(tool calls)", "eq", expect["tool_calls"], names, names == expect["tool_calls"])
    for tool, code in expect.get("tool_errors", {}).items():
        codes = [e["code"] for e in errors if e["tool"] == tool]
        add(f"(error of {tool})", "contains", code, codes, code in codes)
    if expect.get("no_tool_errors"):
        add("(tool errors)", "eq", [], errors, not errors)
    if "cart" in expect:
        want = {substitute(k, ctx): v for k, v in expect["cart"].items()}
        res = await ctx.mcp["main"].call_tool("view_cart", {})
        ok, data, _ = parse_tool_result(res)
        cart = {i["dish_id"]: i["quantity"] for i in data["items"]} if ok else MISSING
        add("(cart)", "eq", want, cart, cart == want)
    for needle in expect.get("brief_contains", []):
        add("(App state brief)", "contains", needle, first_brief[-400:], needle in first_brief)
    if "brief_next_startswith" in expect:
        nxt = _next(first_brief)
        add("(brief: Next)", "startswith", expect["brief_next_startswith"], nxt, nxt.startswith(expect["brief_next_startswith"]))
    if "reply_contains" in expect:
        add("(reply)", "contains_ci", expect["reply_contains"], reply, expect["reply_contains"].lower() in reply.lower())
    for needle in expect.get("llm_never_saw", []):
        add("(tool text shown to the LLM)", "not_contains", needle, "found" if needle in seen_tool_text else "not found", needle not in seen_tool_text)
    if "orders_delta" in expect:
        add("(orders placed this turn)", "eq", expect["orders_delta"], after - before, after - before == expect["orders_delta"])
    stream_errors = [e for e in events if e["type"] == "error"]
    if stream_errors:
        add("(stream error)", "eq", None, stream_errors, False)

    expected_codes = set(expect.get("tool_errors", {}).values())
    return {
        "kind": "chat", "message": step["chat"], "model": "follow_brief" if model == "follow_brief" else "script",
        "latency_ms": round(latency, 1), "tool_calls": [{"tool": c["name"], "args": c.get("args")} for c in calls],
        "tool_latency_ms": tool_latency, "tool_errors": [e | {"expected": e["code"] in expected_codes} for e in errors],
        "reply": reply[:300], "brief_next": _next(first_brief), "checks": checks, "passed": all(c["passed"] for c in checks),
    }  # fmt: skip


async def action_step(ctx: Ctx, step: dict) -> dict:
    action = step["action"]
    async with ctx.sessions() as s, s.begin():
        if action == "expire_confirmation":
            cid = substitute(step["confirmation_id"], ctx)
            h = hashlib.sha256(cid.encode()).hexdigest()
            n = (await s.execute(update(ConfirmationToken).where(ConfirmationToken.token_hash == h).values(expires_at=datetime.now(UTC) - timedelta(seconds=1)))).rowcount
        elif action == "advance_order_clock":
            # As if `minutes` had passed: the whole timeline (placement and every recorded status)
            # moves back by that much, so later stages fall due exactly as they would in real time.
            oid = uuid.UUID(substitute(step["order_id"], ctx))
            delta = timedelta(minutes=step["minutes"])
            n = (await s.execute(update(Order).where(Order.id == oid).values(placed_at=Order.placed_at - delta))).rowcount
            await s.execute(update(OrderStatusHistory).where(OrderStatusHistory.order_id == oid).values(at=OrderStatusHistory.at - delta))
        else:
            raise ValueError(f"unknown action {action}")
    check = {"path": "(rows changed)", "op": "eq", "expected": 1, "actual": n, "passed": n == 1}
    return {"kind": "action", "action": action, "checks": [check], "passed": check["passed"], "latency_ms": 0.0}


async def run_scenario(sc: dict, run_id: str, client: httpx.AsyncClient, app, sessions) -> dict:
    t0 = time.perf_counter()
    out = {"id": sc["id"], "category": sc["category"], "title": sc["title"], "steps": [], "invariants": [], "exception": None}
    async with AsyncExitStack() as stack:
        ctx = Ctx(run_id, sc["id"], client, app, sessions, stack)
        try:
            for name, profile in sc["users"].items():
                await make_user(ctx, name, profile)
            for i, step in enumerate(sc["steps"], 1):
                if "tool" in step:
                    rec = await tool_step(ctx, step)
                elif "chat" in step:
                    rec = await chat_step(ctx, step)
                else:
                    rec = await action_step(ctx, step)
                out["steps"].append({"n": i, **rec})
            if "orders_delta" in sc.get("invariants", {}):
                n = await scenario_orders(ctx)
                exp = sc["invariants"]["orders_delta"]
                out["invariants"].append({"name": "orders placed by this scenario's users", "expected": exp, "actual": n, "passed": n == exp})
        except Exception as e:  # noqa: BLE001 - recorded as a failure, never as a pass
            out["exception"] = "".join(traceback.format_exception_only(e)).strip()
            out["traceback"] = traceback.format_exc()[-2000:]
    out["passed"] = out["exception"] is None and all(s["passed"] for s in out["steps"]) and all(i["passed"] for i in out["invariants"])
    out["latency_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    out["users"] = [u["email"] for u in ctx.users.values()]
    return out


# ================================================================== report


def pct(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    return round(s[min(len(s) - 1, int(round(q * (len(s) - 1))))], 1)


def summarize(results: list[dict]) -> dict:
    steps = [s for r in results for s in r["steps"]]
    checks = [c for s in steps for c in s["checks"]]
    tool_steps = [s for s in steps if s["kind"] == "tool"]
    chat_steps = [s for s in steps if s["kind"] == "chat"]
    errors = [{"tool": s["tool"], "code": s["error"]["code"], "source": s["error"]["source"], "expected": s["error_expected"]} for s in tool_steps if not s["ok"]]
    errors += [e | {"source": "agent"} for s in chat_steps for e in s["tool_errors"]]
    by_tool: dict[str, list[float]] = {}
    for s in tool_steps:
        by_tool.setdefault(s["tool"], []).append(s["latency_ms"])
    categories: dict[str, dict] = {}
    for r in results:
        c = categories.setdefault(r["category"], {"scenarios": 0, "passed": 0})
        c["scenarios"] += 1
        c["passed"] += r["passed"]
    passed = sum(r["passed"] for r in results)
    return {
        "scenarios": len(results), "passed": passed, "failed": len(results) - passed,
        "success_rate": round(passed / len(results), 4) if results else 0.0,
        "steps": len(steps), "steps_passed": sum(s["passed"] for s in steps),
        "checks": len(checks), "checks_passed": sum(c["passed"] for c in checks),
        "mcp_tool_calls": len(tool_steps), "agent_turns": len(chat_steps),
        "agent_tool_calls": sum(len(s["tool_calls"]) for s in chat_steps),
        "tool_errors": {"total": len(errors), "expected": sum(e["expected"] for e in errors), "unexpected": sum(not e["expected"] for e in errors)},
        "unexpected_tool_errors": [e for e in errors if not e["expected"]],
        "latency_ms": {
            "mcp_tool_call": {"mean": round(statistics.fmean(x for s in tool_steps for x in [s["latency_ms"]]), 1) if tool_steps else 0,
                              "p50": pct([s["latency_ms"] for s in tool_steps], 0.5), "p95": pct([s["latency_ms"] for s in tool_steps], 0.95),
                              "max": max((s["latency_ms"] for s in tool_steps), default=0)},
            "agent_turn": {"mean": round(statistics.fmean(s["latency_ms"] for s in chat_steps), 1) if chat_steps else 0,
                           "p50": pct([s["latency_ms"] for s in chat_steps], 0.5), "p95": pct([s["latency_ms"] for s in chat_steps], 0.95)},
            "by_tool": {t: {"n": len(v), "mean": round(statistics.fmean(v), 1), "p95": pct(v, 0.95)} for t, v in sorted(by_tool.items())},
        },
        "by_category": categories,
    }  # fmt: skip


def _fmt(v: Any) -> str:
    s = v if isinstance(v, str) else json.dumps(v, default=str, ensure_ascii=False)
    s = s.replace("|", "\\|").replace("\n", " ")
    return s if len(s) <= 120 else s[:117] + "…"


def markdown(report: dict) -> str:
    s, m = report["summary"], report["meta"]
    lines = [
        "# Twiggy workflow evaluation",
        "",
        f"Run `{m['run_id']}` at {m['started_at']} · dataset `{m['dataset']}` v{m['dataset_version']} · "
        f"database `{m['database']}` (rebuilt and seeded) · LLM: {m['llm']}",
        "",
        f"**{s['passed']} / {s['scenarios']} scenarios passed ({s['success_rate']:.0%})** · "
        f"steps {s['steps_passed']}/{s['steps']} · checks {s['checks_passed']}/{s['checks']}",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| MCP tool calls (direct) | {s['mcp_tool_calls']} |",
        f"| Agent turns / tool calls made by the agent | {s['agent_turns']} / {s['agent_tool_calls']} |",
        f"| Tool errors: expected refusals / unexpected | {s['tool_errors']['expected']} / {s['tool_errors']['unexpected']} |",
        f"| MCP tool latency mean / p50 / p95 / max (ms) | {s['latency_ms']['mcp_tool_call']['mean']} / {s['latency_ms']['mcp_tool_call']['p50']} / {s['latency_ms']['mcp_tool_call']['p95']} / {s['latency_ms']['mcp_tool_call']['max']} |",
        f"| Agent turn latency mean / p50 / p95 (ms) | {s['latency_ms']['agent_turn']['mean']} / {s['latency_ms']['agent_turn']['p50']} / {s['latency_ms']['agent_turn']['p95']} |",
        f"| Orders in the dev database before / after | {m['dev_orders_before']} / {m['dev_orders_after']} |",
        f"| Orders in the eval database not made by this run's users | {m['foreign_orders']} |",
        "",
        "## Scenarios",
        "",
        "| ID | Category | Scenario | Result | Steps | Time (ms) |",
        "|---|---|---|---|---|---|",
    ]
    for r in report["results"]:
        ok = sum(st["passed"] for st in r["steps"])
        lines.append(f"| {r['id']} | {r['category']} | {r['title']} | {'PASS' if r['passed'] else '**FAIL**'} | {ok}/{len(r['steps'])} | {r['latency_ms']} |")
    lines += ["", "## Latency by tool (direct MCP calls)", "", "| Tool | Calls | Mean (ms) | p95 (ms) |", "|---|---|---|---|"]
    for t, v in s["latency_ms"]["by_tool"].items():
        lines.append(f"| `{t}` | {v['n']} | {v['mean']} | {v['p95']} |")
    if s["unexpected_tool_errors"]:
        lines += ["", "## Unexpected tool errors", ""]
        lines += [f"- `{e['tool']}`: `{e['code']}` ({e['source']})" for e in s["unexpected_tool_errors"]]
    lines += ["", "## Step details (expected vs actual)", ""]
    for r in report["results"]:
        lines += [f"### {r['id']} · {r['title']} · {'PASS' if r['passed'] else 'FAIL'}", ""]
        if r["exception"]:
            lines += [f"Exception: `{_fmt(r['exception'])}`", ""]
        lines += ["| # | Step | Outcome | Check | Expected | Actual | |", "|---|---|---|---|---|---|---|"]
        for st in r["steps"]:
            if st["kind"] == "tool":
                label = f"`{st['tool']}` {_fmt(st['args'])}" + (f" as {st['as']}" if st["as"] != "main" else "")
                outcome = "ok" if st["ok"] else f"error `{st['error']['code']}`"
            elif st["kind"] == "chat":
                label = f"chat ({st['model']}): \"{_fmt(st['message'])}\""
                outcome = ", ".join(c["tool"] for c in st["tool_calls"]) or "no tool calls"
            else:
                label, outcome = f"action `{st['action']}`", "done"
            first = True
            for c in st["checks"] or [{"path": "-", "op": "", "expected": "", "actual": "", "passed": True}]:
                lines.append(
                    f"| {st['n'] if first else ''} | {label if first else ''} | {outcome if first else ''} | "
                    f"`{c['path']}` {c['op']} | {_fmt(c['expected'])} | {_fmt(c['actual'])} | {'✓' if c['passed'] else '✗'} |"
                )
                first = False
        for inv in r["invariants"]:
            lines.append(f"| | invariant | | {inv['name']} | {inv['expected']} | {inv['actual']} | {'✓' if inv['passed'] else '✗'} |")
        lines.append("")
    return "\n".join(lines) + "\n"


# ================================================================== main


async def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--only", nargs="*", help="Scenario ids to run")
    ap.add_argument("--database-url", help="Evaluation database (default: twiggy_eval next to TEST_DATABASE_URL)")
    ap.add_argument("--no-write", action="store_true", help="Print the summary only")
    args = ap.parse_args()

    sys.stdout.reconfigure(encoding="utf-8")
    base = get_settings()
    url = eval_database_url(base, args.database_url)
    dataset = json.loads(SCENARIOS.read_text(encoding="utf-8"))
    scenarios = [s for s in dataset["scenarios"] if not args.only or s["id"] in args.only]
    run_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")

    dev_before = await count_orders(base.database_url)
    print(f"Rebuilding {make_url(url).database} ...", flush=True)
    await rebuild_database(url, base.dataset_dir)

    settings = base.model_copy(update={
        "database_url": url, "eval_mode": True, "eval_api_key": None, "enforce_open_hours": False,
        "sim_time_scale": 1.0, "llm_api_key": None, "chat_rate_limit_per_minute": 1000,
        "agent_mcp_url": None,  # Genie must call this in-process app, never a server from .env
    })  # fmt: skip
    engine = create_async_engine(url)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    app = create_app(settings, session_factory=sessions)
    app.dependency_overrides[get_settings] = lambda: settings

    async def _session():
        async with sessions() as s:
            yield s

    app.dependency_overrides[get_session] = _session

    started = datetime.now(UTC).isoformat(timespec="seconds")
    results = []
    async with app.state.mcp.session_manager.run(), httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost", timeout=120) as client:
        for sc in scenarios:
            r = await run_scenario(sc, run_id, client, app, sessions)
            results.append(r)
            print(f"  {r['id']} {'PASS' if r['passed'] else 'FAIL'}  {r['title']}" + (f"  [{r['exception']}]" if r["exception"] else ""), flush=True)

    async with sessions() as s:
        run_users = select(User.id).where(User.email.like(f"wf-{run_id.lower()}-%"))
        foreign = await s.scalar(select(func.count()).select_from(Order).where(Order.user_id.not_in(run_users)))
    await engine.dispose()
    dev_after = await count_orders(base.database_url)

    report = {
        "meta": {
            "run_id": run_id, "started_at": started, "dataset": str(SCENARIOS.relative_to(REPO)).replace("\\", "/"),
            "dataset_version": dataset["version"], "database": make_url(url).database,
            "llm": "none (deterministic stand-in; no model API calls)", "enforce_open_hours": False,
            "dev_orders_before": dev_before, "dev_orders_after": dev_after, "foreign_orders": foreign,
        },
        "summary": summarize(results),
        "results": results,
    }  # fmt: skip
    # The run's own safety: no orders outside the eval database, none for users outside this run.
    safety_ok = foreign == 0 and (dev_before is None or dev_before == dev_after)
    report["meta"]["isolation_ok"] = safety_ok

    s = report["summary"]
    print(f"\n{s['passed']}/{s['scenarios']} scenarios passed ({s['success_rate']:.0%}); checks {s['checks_passed']}/{s['checks']}; "
          f"unexpected tool errors {s['tool_errors']['unexpected']}; isolation {'ok' if safety_ok else 'VIOLATED'}")  # fmt: skip
    if not args.no_write:
        RESULTS.mkdir(parents=True, exist_ok=True)
        js = json.dumps(report, indent=2, default=str, ensure_ascii=False)
        md = markdown(report)
        for name in (f"workflow-{run_id}", "latest"):
            (RESULTS / f"{name}.json").write_text(js, encoding="utf-8")
            (RESULTS / f"{name}.md").write_text(md, encoding="utf-8")
        print(f"Wrote {RESULTS / f'workflow-{run_id}.json'} and .md")
    return 0 if s["failed"] == 0 and safety_ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
