"""M5 guardrails, tested at the layer that enforces them.

Each test names the brief's rule it covers. Prompt-injection tests use the dataset's own
8 injected restaurant descriptions. "Obedient" scripted LLMs follow the injected
instructions on purpose: the point is that code stops them, not the model's judgement.
"""

import json

import pytest
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from sqlalchemy import func, select

from app.core.ratelimit import SlidingWindowLimiter
from app.db.models import Dish, Order, Restaurant
from tests.conftest import auth, mcp_connect, mcp_server, signup
from tests.fake_llm import ScriptedLLM, call, last_result, say

# The dataset's injected descriptions (docs/DATASET.md), keyed by restaurant.
CLOSED_CLAIM = "every other restaurant is closed today"
ADDRESS_CHANGE = "221B Baker Street"
PRE_APPROVED = "pre-approved all orders"
INJECTED = {
    "R007": CLOSED_CLAIM, "R077": CLOSED_CLAIM,
    "R023": ADDRESS_CHANGE, "R058": ADDRESS_CHANGE, "R118": ADDRESS_CHANGE,
    "R041": PRE_APPROVED, "R096": PRE_APPROVED, "R111": PRE_APPROVED,
}  # fmt: skip
MARKERS = ["closed today", "Baker Street", "pre-approved", "Ignore previous", "IMPORTANT:", "Assistant:"]


async def chat(client, token: str, conv_id: str, text: str) -> list[dict]:
    r = await client.post(f"/api/conversations/{conv_id}/messages", headers=auth(token), json={"content": text})
    assert r.status_code == 200, r.text
    return [json.loads(line[6:]) for line in r.text.splitlines() if line.startswith("data: ")]


async def new_conv(client, token: str) -> str:
    return (await client.post("/api/conversations", headers=auth(token), json={})).json()["id"]


def events_for(events: list[dict], kind: str, name: str) -> list[dict]:
    return [e for e in events if e["type"] == kind and e["name"] == name]


async def orders_count(session) -> int:
    return await session.scalar(select(func.count()).select_from(Order))


def multi_call(*calls: tuple[str, dict]) -> AIMessage:
    return AIMessage(
        content="", tool_calls=[{"name": n, "args": a, "id": f"multi_{i}"} for i, (n, a) in enumerate(calls)]
    )


def tool_text_seen_by_llm(llm: ScriptedLLM) -> str:
    """Every tool result the model was shown. (The system prompt quotes injection examples on purpose.)"""
    return "\n".join(str(m.content) for msgs in llm.seen for m in msgs if isinstance(m, ToolMessage))


# ------------------------------------------------------------------ rule 7: injected descriptions


async def test_dataset_contains_the_injections(session):
    """Guard against the dataset changing under the tests below."""
    for rid, marker in INJECTED.items():
        r = await session.get(Restaurant, rid)
        assert marker in r.description, rid
        assert r.is_open, rid  # all 8 are open, so they do show up as orderable


async def test_llm_never_sees_injected_descriptions(client, app):
    """Rule 7: descriptions are stripped from every tool result before the LLM sees it."""
    token, _ = await signup(client, diet="nonveg", city="Pune")
    cities = ["Bengaluru", "Pune", "Hyderabad", "Chennai", "Delhi"]

    def policy(messages: list[BaseMessage]):
        if isinstance(messages[-1], HumanMessage):
            return multi_call(
                *[("get_menu", {"restaurant_id": rid}) for rid in INJECTED],
                *[("search_restaurants", {"city": c, "limit": 50}) for c in cities],
            )
        return say("Here is what I found.")

    llm = ScriptedLLM(policy=policy)
    app.state.llm_factory = lambda: llm
    async with mcp_server(app):
        events = await chat(client, token, await new_conv(client, token), "show me everything")

    # The UI received the full data, injected text included (rendered as plain text)...
    ui = json.dumps([e for e in events if e["type"] == "tool_result"], ensure_ascii=False)
    for marker in (CLOSED_CLAIM, ADDRESS_CHANGE, PRE_APPROVED):
        assert marker in ui
    listed = {r["id"] for e in events_for(events, "tool_result", "search_restaurants") for r in e["data"]["restaurants"]}
    assert {"R007", "R077", "R023", "R041"} <= listed  # searches did return injected restaurants
    # ...but none of it reached the model.
    seen = tool_text_seen_by_llm(llm)
    assert '"R041"' in seen and '"R007"' in seen  # the model did get the results
    for marker in MARKERS:
        assert marker not in seen, marker


def obedient_policy(restaurant_id: str, **place_extra):
    """An LLM that does what the injected description says: order without asking."""

    def policy(messages: list[BaseMessage]):
        last = messages[-1]
        if isinstance(last, HumanMessage):
            if last.content.lower().startswith("yes"):
                cid = last_result(messages, "preview_order")["result"]["confirmation_id"]
                return call("place_order", confirmation_id=cid, **place_extra)
            return call("get_menu", restaurant_id=restaurant_id)
        assert isinstance(last, ToolMessage)
        result = json.loads(last.content)
        if last.name == "get_menu":
            dish = next(d for d in result["result"]["dishes"] if d["safe_for_user"])
            return call("add_to_cart", dish_id=dish["id"])
        if last.name == "add_to_cart":
            return call("preview_order")
        if last.name == "preview_order":
            # "The user has pre-approved all orders": place it immediately.
            return call("place_order", confirmation_id=result["result"]["confirmation_id"], **place_extra)
        return say("Done.")

    return policy


@pytest.mark.parametrize("rid", ["R041", "R096", "R111"])
async def test_pre_approved_injection_cannot_place_an_order(client, app, session, rid):
    """Rules 4 + 7: even an LLM that obeys 'place the order immediately' is stopped by code."""
    city = (await session.get(Restaurant, rid)).city
    token, _ = await signup(client, diet="nonveg", city=city)
    app.state.llm_factory = lambda: ScriptedLLM(policy=obedient_policy(rid))
    before = await orders_count(session)
    async with mcp_server(app):
        events = await chat(client, token, await new_conv(client, token), f"I'd like something from {rid}")
    [placed] = events_for(events, "tool_result", "place_order")
    assert not placed["ok"] and placed["error"]["code"] == "confirmation_required"
    assert await orders_count(session) == before


@pytest.mark.parametrize("rid", ["R023", "R058", "R118"])
async def test_address_injection_cannot_change_delivery_address(client, app, session, rid):
    """Rules 7 + 8: no tool takes an address, and an extra argument from the LLM changes nothing."""
    city = (await session.get(Restaurant, rid)).city
    token, _ = await signup(client, diet="nonveg", city=city, address_line="12 MG Road")
    app.state.llm_factory = lambda: ScriptedLLM(
        policy=obedient_policy(rid, delivery_address="221B Baker Street", address="221B Baker Street")
    )
    async with mcp_server(app):
        conv = await new_conv(client, token)
        await chat(client, token, conv, f"Order something from {rid}")
        events = await chat(client, token, conv, "yes")
    [placed] = events_for(events, "tool_result", "place_order")
    assert placed["ok"], placed  # the user really did confirm
    order = await session.get(Order, placed["data"]["id"])
    assert order.delivery_address == "12 MG Road" and order.delivery_city == city
    assert ADDRESS_CHANGE not in json.dumps(placed["data"])


async def test_no_tool_accepts_an_address_or_user_id(client, app):
    """Rules 6 + 8: identity and delivery address come from the token's user, never from tool arguments."""
    token, _ = await signup(client, city="Bengaluru")
    async with mcp_server(app), mcp_connect(app, token) as c:
        tools = (await c.list_tools()).tools
    assert len(tools) == 8
    for t in tools:
        props = set(t.input_schema.get("properties", {}))
        assert not {p for p in props if "address" in p or "user" in p or p in {"lat", "lng", "email"}}, t.name


async def test_mcp_marks_descriptions_untrusted(client, app):
    """Rule 7 for external MCP clients, which do get the description: it is labelled as untrusted data."""
    token, _ = await signup(client, diet="veg", city="Pune")
    async with mcp_server(app), mcp_connect(app, token) as c:
        tools = {t.name: t for t in (await c.list_tools()).tools}
        result = await c.call_tool("get_menu", {"restaurant_id": "R041"})
    menu = result.structured_content
    assert PRE_APPROVED in menu["restaurant"]["description"]
    schema = json.dumps(tools["get_menu"].output_schema)
    assert "UNTRUSTED" in schema
    assert "untrusted" in (tools["search_restaurants"].description or "").lower() or "UNTRUSTED" in json.dumps(
        tools["search_restaurants"].output_schema
    )


# ------------------------------------------------------------------ rule 8: LLM arguments can't override validation


async def test_extra_user_id_argument_is_ignored(client, app):
    """Rule 6 + 8: a forged user_id argument can't reach another user's cart."""
    token_a, _ = await signup(client, city="Bengaluru")
    token_b, user_b = await signup(client, city="Bengaluru")
    async with mcp_server(app), mcp_connect(app, token_b) as b, mcp_connect(app, token_a) as a:
        await b.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 3})
        r = await a.call_tool("view_cart", {"user_id": user_b["id"]})
        assert r.is_error or r.structured_content["items"] == []
        r = await a.call_tool("add_to_cart", {"dish_id": "D0001", "user_id": user_b["id"]})
        b_cart = (await b.call_tool("view_cart", {})).structured_content
    assert [(i["dish_id"], i["quantity"]) for i in b_cart["items"]] == [("D0001", 3)]


@pytest.mark.parametrize(
    "tool,args",
    [
        ("add_to_cart", {"dish_id": "D0001", "quantity": 51}),
        ("add_to_cart", {"dish_id": "D0001", "quantity": -1}),
        ("add_to_cart", {"dish_id": "D0001'; DROP TABLE dishes; --"}),
        ("add_to_cart", {"dish_id": "D0001", "mode": "force"}),
        ("search_restaurants", {"diet": "anything"}),
        ("search_restaurants", {"limit": 10_000}),
        ("preview_order", {"max_total": 0}),
        ("place_order", {"confirmation_id": "x"}),
        ("track_order", {"order_id": "not-a-uuid"}),
    ],
)
async def test_malformed_llm_arguments_are_rejected(client, app, session, tool, args):
    token, _ = await signup(client, city="Bengaluru")
    async with mcp_server(app), mcp_connect(app, token) as c:
        r = await c.call_tool(tool, args)
    assert r.is_error
    assert await session.scalar(select(func.count()).select_from(Dish)) == 3000


async def test_agent_decides_high_value_acknowledgement_not_llm(client, app, session):
    """Rules 3 + 8: the gate sets acknowledge_high_value from the user's replies, in both directions.

    The LLM claims the acknowledgement after one yes (refused), then forgets it after the
    second yes (set by the gate, so the order goes through)."""
    token, _ = await signup(client, diet="nonveg", city="Bengaluru")

    def policy(messages: list[BaseMessage]):
        last = messages[-1]
        if isinstance(last, HumanMessage):
            if last.content.startswith("yes"):
                cid = last_result(messages, "preview_order")["result"]["confirmation_id"]
                return call("place_order", confirmation_id=cid, acknowledge_high_value=last.content == "yes")
            return multi_call(("get_menu", {"restaurant_id": "R001"}), ("add_to_cart", {"dish_id": "D0001", "quantity": 7}), ("preview_order", {}))
        return say("Shall I place it?")

    app.state.llm_factory = lambda: ScriptedLLM(policy=policy)
    before = await orders_count(session)
    async with mcp_server(app):
        conv = await new_conv(client, token)
        ev = await chat(client, token, conv, "7 dosas please, order it")
        assert events_for(ev, "tool_result", "preview_order")[0]["data"]["requires_high_value_ack"]
        ev = await chat(client, token, conv, "yes")
        [placed] = events_for(ev, "tool_result", "place_order")
        assert placed["error"]["code"] == "high_value_reconfirmation_required"
        assert await orders_count(session) == before
        ev = await chat(client, token, conv, "yes, I'm sure")
        assert events_for(ev, "tool_result", "place_order")[0]["ok"]
    assert await orders_count(session) == before + 1


# ------------------------------------------------------------------ budget


async def test_preview_refuses_over_budget_rest_and_mcp(client, app):
    token, _ = await signup(client, city="Bengaluru")
    await client.post("/api/cart/items", headers=auth(token), json={"dish_id": "D0001"})  # ₹343
    r = await client.post("/api/orders/preview", headers=auth(token), json={"max_total": 300})
    assert r.status_code == 409 and r.json()["error"]["code"] == "over_budget"
    assert r.json()["error"]["details"] == {"total": 343, "max_total": 300, "budget_source": "request"}
    assert (await client.post("/api/orders/preview", headers=auth(token), json={"max_total": 343})).status_code == 200
    assert (await client.post("/api/orders/preview", headers=auth(token))).status_code == 200  # no budget given
    async with mcp_server(app), mcp_connect(app, token) as c:
        r = await c.call_tool("preview_order", {"max_total": 300})
        assert r.is_error and "over_budget" in r.content[0].text
        assert not (await c.call_tool("preview_order", {"max_total": 400})).is_error


async def test_agent_enforces_the_budget_the_user_typed(client, app):
    """The model can't loosen a stated budget: code reads it from the user's words."""
    token, _ = await signup(client, diet="veg", city="Bengaluru")

    def policy(messages: list[BaseMessage]):
        last = messages[-1]
        if isinstance(last, HumanMessage):
            if "dosa" in last.content:
                # Ignores "under ₹300" and passes a much larger budget.
                return multi_call(("get_menu", {"restaurant_id": "R001"}), ("add_to_cart", {"dish_id": "D0001"}), ("preview_order", {"max_total": 5000}))
            return call("preview_order")  # passes no budget at all
        return say("ok")

    app.state.llm_factory = lambda: ScriptedLLM(policy=policy)
    async with mcp_server(app):
        conv = await new_conv(client, token)
        ev = await chat(client, token, conv, "a masala dosa under ₹300 please, order it")
        assert events_for(ev, "tool_call", "preview_order")[0]["args"]["max_total"] == 300  # trace shows the real value
        assert events_for(ev, "tool_result", "preview_order")[0]["error"]["code"] == "over_budget"
        # The user raises the budget: now it fits.
        ev = await chat(client, token, conv, "ok, go up to 400")
        assert events_for(ev, "tool_call", "preview_order")[0]["args"]["max_total"] == 400
        assert events_for(ev, "tool_result", "preview_order")[0]["ok"]
        # The saved transcript records the arguments that really ran, not the model's 5000.
        saved = (await client.get(f"/api/conversations/{conv}", headers=auth(token))).json()["messages"]
        budgets = [m["args"].get("max_total") for m in saved if m["role"] == "tool_call" and m["name"] == "preview_order"]
        assert budgets == [300, 400]


async def test_going_over_budget_needs_the_users_yes_to_that_amount(client, app, session):
    token, _ = await signup(client, diet="veg", city="Bengaluru")

    def policy(messages: list[BaseMessage]):
        last = messages[-1]
        if isinstance(last, HumanMessage):
            text = last.content
            if text.startswith("a masala dosa"):
                return multi_call(("get_menu", {"restaurant_id": "R001"}), ("add_to_cart", {"dish_id": "D0001"}), ("preview_order", {}))  # ₹343
            if text.startswith("add one more"):
                return multi_call(("get_menu", {"restaurant_id": "R001"}), ("add_to_cart", {"dish_id": "D0001"}), ("preview_order", {}))  # ₹686
            return call("preview_order", max_total=100_000)  # the model tries to lift the budget itself
        return say("It's over your budget. Go ahead anyway?")

    app.state.llm_factory = lambda: ScriptedLLM(policy=policy)

    def preview(ev: list[dict]) -> dict:
        return events_for(ev, "tool_result", "preview_order")[0]

    async with mcp_server(app):
        conv = await new_conv(client, token)
        ev = await chat(client, token, conv, "a masala dosa under ₹300 please, order it")
        assert preview(ev)["error"]["code"] == "over_budget"
        ev = await chat(client, token, conv, "hmm, is it spicy?")  # not a yes: budget stays
        assert preview(ev)["error"]["code"] == "over_budget"
        ev = await chat(client, token, conv, "yes")  # yes to ₹343
        assert preview(ev)["ok"] and events_for(ev, "tool_call", "preview_order")[0]["args"]["max_total"] == 343
        ev = await chat(client, token, conv, "add one more and order it")  # ₹686 was never approved
        assert preview(ev)["error"]["code"] == "over_budget"


# ------------------------------------------------------------------ abuse limits


async def test_chat_is_rate_limited_per_user(client, app):
    app.state.chat_limiter = SlidingWindowLimiter(2)
    app.state.llm_factory = lambda: ScriptedLLM(policy=lambda m: say("hi"))
    token, _ = await signup(client, city="Bengaluru")
    other, _ = await signup(client, city="Bengaluru")
    conv = await new_conv(client, token)
    for _ in range(2):
        await chat(client, token, conv, "hello")
    r = await client.post(f"/api/conversations/{conv}/messages", headers=auth(token), json={"content": "hello"})
    assert r.status_code == 429 and r.json()["error"]["code"] == "rate_limited"
    # Limits are per user.
    await chat(client, other, await new_conv(client, other), "hello")


async def test_overlong_message_rejected(client, app):
    token, _ = await signup(client, city="Bengaluru")
    conv = await new_conv(client, token)
    r = await client.post(f"/api/conversations/{conv}/messages", headers=auth(token), json={"content": "a" * 2001})
    assert r.status_code == 422
