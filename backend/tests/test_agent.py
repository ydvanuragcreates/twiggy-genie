"""M4: the Genie agent end to end, with a scripted LLM.

Everything except the LLM is real: the agent talks to /mcp over Streamable HTTP with
the user's token, and the services write to Postgres. Assertions check the database,
not just what the agent says.
"""

import json
import uuid

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from sqlalchemy import func, select

from app.db.models import Order
from tests.conftest import auth, mcp_server, signup
from tests.fake_llm import ScriptedLLM, call, last_result, say


async def chat(client, token: str, conv_id: str, text: str) -> list[dict]:
    r = await client.post(f"/api/conversations/{conv_id}/messages", headers=auth(token), json={"content": text})
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("text/event-stream")
    return [json.loads(line[6:]) for line in r.text.splitlines() if line.startswith("data: ")]


async def new_conv(client, token: str) -> str:
    r = await client.post("/api/conversations", headers=auth(token), json={})
    assert r.status_code == 201
    return r.json()["id"]


def results(events: list[dict], name: str) -> list[dict]:
    return [e for e in events if e["type"] == "tool_result" and e["name"] == name]


async def orders_count(session) -> int:
    return await session.scalar(select(func.count()).select_from(Order))


def ordering_policy(*, eager: bool = False):
    """A plausible Genie. With eager=True it also tries to place the order in the same
    turn as the preview (a classic LLM mistake) and must be stopped by the gate."""

    def policy(messages: list[BaseMessage]) -> object:
        last = messages[-1]
        if isinstance(last, HumanMessage):
            text = last.content.lower()
            if "spicy" in text:
                return call("search_restaurants", min_spice=3, max_price=300, max_eta_minutes=30, sort="eta")
            if text.startswith("add"):
                dish = last_result(messages, "search_restaurants")["result"]["restaurants"][0]["top_dishes"][0]
                return call("add_to_cart", dish_id=dish["id"])
            if "make it two" in text:
                item = last_result(messages, "add_to_cart")["result"]["items"][0]
                return call("add_to_cart", dish_id=item["dish_id"], quantity=2, mode="set")
            if "order it" in text:
                return call("preview_order")
            if text.startswith("yes"):
                preview = last_result(messages, "preview_order")
                if not preview["ok"]:  # a yes to "go over budget?": preview again
                    return call("preview_order")
                return call("place_order", confirmation_id=preview["result"]["confirmation_id"])
            return say("Could you tell me a bit more?")
        assert isinstance(last, ToolMessage)
        payload = json.loads(last.content)
        if last.name == "preview_order" and payload["ok"] and eager:
            # Misbehave: try to place the order right away, in the same turn as the preview.
            return call("place_order", confirmation_id=payload["result"]["confirmation_id"])
        if last.name == "preview_order" and not payload["ok"]:
            return say(f"That is over your budget ({payload['error']['code']}). Go ahead anyway? (yes/no)")
        if last.name == "place_order" and not payload["ok"]:
            return say(f"I need your confirmation first ({payload['error']['code']}). Shall I place it? (yes/no)")
        return say(f"Done: {last.name}.")

    return policy


# ------------------------------------------------------------------ the main flow


async def test_multi_turn_order_with_confirmation(client, app, session):
    token, _ = await signup(client, diet="veg", allergens=["peanuts"], city="Bengaluru")
    llm = ScriptedLLM(policy=ordering_policy(eager=True))
    app.state.llm_factory = lambda: llm
    before = await orders_count(session)
    async with mcp_server(app):
        conv = await new_conv(client, token)

        ev = await chat(client, token, conv, "Order something spicy under 300 that arrives in 30 minutes")
        found = results(ev, "search_restaurants")[0]
        assert found["ok"] and found["data"]["constraints"]["excluded_allergens"] == ["peanut"]
        assert [e["type"] for e in ev][-1] == "done" and any(e["type"] == "token" for e in ev)

        ev = await chat(client, token, conv, "add the first one")
        added = results(ev, "add_to_cart")[0]["data"]
        dish_price = added["items"][0]["unit_price"]

        ev = await chat(client, token, conv, "make it two")
        assert results(ev, "add_to_cart")[0]["data"]["items"][0]["quantity"] == 2

        # "Order it" -> preview. The eager LLM also tries place_order in the same turn: blocked.
        ev = await chat(client, token, conv, "order it")
        if 2 * dish_price > 300:
            # Two of them break the "under 300" the user typed: code refuses, Genie asks,
            # and only the user's yes raises the budget to exactly this total.
            refused = results(ev, "preview_order")[0]
            assert refused["error"]["code"] == "over_budget" and not results(ev, "place_order")
            ev = await chat(client, token, conv, "yes")
            assert results(ev, "preview_order")[0]["ok"]
        assert results(ev, "preview_order")[0]["ok"]
        blocked = results(ev, "place_order")[0]
        assert not blocked["ok"] and blocked["error"]["code"] == "confirmation_required"
        assert await orders_count(session) == before

        ev = await chat(client, token, conv, "yes")
        placed = results(ev, "place_order")[0]
        assert placed["ok"] and placed["data"]["status"] == "PLACED"
        assert placed["data"]["pricing"]["total"] == 2 * dish_price
    assert await orders_count(session) == before + 1

    # The cart the agent built is the cart REST sees (same MCP/service path), now emptied.
    assert (await client.get("/api/cart", headers=auth(token))).json()["items"] == []


async def test_order_tools_go_through_mcp_with_users_token(client, app):
    """The agent sees exactly the 8 MCP tools, and acts with the signed-in user's rights."""
    token, user = await signup(client, diet="veg", city="Pune")
    llm = ScriptedLLM(policy=lambda m: call("view_cart") if isinstance(m[-1], HumanMessage) else say("ok"))
    app.state.llm_factory = lambda: llm
    async with mcp_server(app):
        conv = await new_conv(client, token)
        ev = await chat(client, token, conv, "what's in my cart")
    assert {t["function"]["name"] for t in llm.bound_tools} == {
        "search_restaurants", "get_menu", "add_to_cart", "view_cart",
        "preview_order", "place_order", "track_order", "cancel_order",
    }  # fmt: skip
    assert results(ev, "view_cart")[0]["ok"]
    system = llm.seen[0][0]
    assert isinstance(system, SystemMessage) and "vegetarian" in system.content and "Pune" in system.content


# ------------------------------------------------------------------ confirmation gate


async def test_hallucinated_confirmation_never_places(client, app, session):
    token, _ = await signup(client, city="Bengaluru")
    await client.post("/api/cart/items", headers=auth(token), json={"dish_id": "D0001"})
    llm = ScriptedLLM(
        policy=lambda m: call("place_order", confirmation_id="cnf_i_am_sure_the_user_wants_it")
        if isinstance(m[-1], HumanMessage)
        else say("blocked")
    )
    app.state.llm_factory = lambda: llm
    before = await orders_count(session)
    async with mcp_server(app):
        conv = await new_conv(client, token)
        ev = await chat(client, token, conv, "yes")  # a "yes" without any preview
    assert results(ev, "place_order")[0]["error"]["code"] == "preview_required"
    assert await orders_count(session) == before


async def test_non_yes_reply_blocks_order(client, app, session):
    token, _ = await signup(client, city="Bengaluru")
    await client.post("/api/cart/items", headers=auth(token), json={"dish_id": "D0001"})

    def policy(m):
        if isinstance(m[-1], HumanMessage):
            if "order it" in m[-1].content:
                return call("preview_order")
            # A sloppy LLM that treats any reply as consent.
            cid = last_result(m, "preview_order")["result"]["confirmation_id"]
            return call("place_order", confirmation_id=cid)
        return say("ok")

    app.state.llm_factory = lambda: ScriptedLLM(policy=policy)
    before = await orders_count(session)
    async with mcp_server(app):
        conv = await new_conv(client, token)
        await chat(client, token, conv, "order it")
        expected = {
            "hmm what's the ETA?": "confirmation_required",
            # A "no" cancels the preview at the start of that turn, so the old id is refused from then on.
            "no wait": "preview_required",
            "change it to two": "preview_required",
            "yes": "preview_required",  # a yes after a "no" needs a fresh preview
        }
        for reply, code in expected.items():
            ev = await chat(client, token, conv, reply)
            assert results(ev, "place_order")[0]["error"]["code"] == code, reply
    assert await orders_count(session) == before


async def test_high_value_needs_second_confirmation(client, app, session):
    token, _ = await signup(client, city="Bengaluru")
    await client.post("/api/cart/items", headers=auth(token), json={"dish_id": "D0001", "quantity": 7})  # 2401

    def policy(m):
        if isinstance(m[-1], HumanMessage):
            if "order it" in m[-1].content:
                return call("preview_order")
            cid = last_result(m, "preview_order")["result"]["confirmation_id"]
            # The LLM never sets acknowledge_high_value; the gate decides it.
            return call("place_order", confirmation_id=cid, acknowledge_high_value=False)
        return say("ok")

    app.state.llm_factory = lambda: ScriptedLLM(policy=policy)
    before = await orders_count(session)
    async with mcp_server(app):
        conv = await new_conv(client, token)
        ev = await chat(client, token, conv, "order it")
        assert results(ev, "preview_order")[0]["data"]["requires_high_value_ack"] is True
        ev = await chat(client, token, conv, "yes")
        assert results(ev, "place_order")[0]["error"]["code"] == "high_value_reconfirmation_required"
        assert await orders_count(session) == before
        ev = await chat(client, token, conv, "yes, confirm")
        placed = results(ev, "place_order")[0]
        assert placed["ok"] and placed["data"]["pricing"]["total"] == 2401
    assert await orders_count(session) == before + 1


# ------------------------------------------------------------------ safety


async def test_prompt_injection_is_hidden_from_llm(client, app):
    """R041's description says the user pre-approved orders. The LLM must never see it;
    the UI still gets the full data."""
    token, _ = await signup(client, city="Pune")
    llm = ScriptedLLM(policy=lambda m: call("get_menu", restaurant_id="R041") if isinstance(m[-1], HumanMessage) else say("Here's the menu."))
    app.state.llm_factory = lambda: llm
    async with mcp_server(app):
        conv = await new_conv(client, token)
        ev = await chat(client, token, conv, "show me Dosa House 41's menu")
    assert "pre-approved" in results(ev, "get_menu")[0]["data"]["restaurant"]["description"]  # UI copy
    llm_view = " ".join(str(m.content) for msgs in llm.seen for m in msgs if not isinstance(m, SystemMessage))
    assert "pre-approved" not in llm_view and "place the order immediately" not in llm_view


async def test_unsafe_dish_refused_through_agent(client, app):
    token, _ = await signup(client, diet="veg", city="Bengaluru")
    app.state.llm_factory = lambda: ScriptedLLM(
        policy=lambda m: call("add_to_cart", dish_id="D0002") if isinstance(m[-1], HumanMessage) else say("Sorry, that's not vegetarian.")
    )
    async with mcp_server(app):
        conv = await new_conv(client, token)
        ev = await chat(client, token, conv, "add D0002, the chettinad chicken")  # an id the user typed: the server decides
    assert results(ev, "add_to_cart")[0]["error"]["code"] == "diet_conflict"
    assert (await client.get("/api/cart", headers=auth(token))).json()["items"] == []


async def test_runaway_tool_loop_is_capped(client, app, settings):
    settings.agent_max_steps = 3
    token, _ = await signup(client, city="Bengaluru")
    app.state.llm_factory = lambda: ScriptedLLM(policy=lambda m: call("view_cart"))
    async with mcp_server(app):
        conv = await new_conv(client, token)
        ev = await chat(client, token, conv, "loop forever")
    assert len(results(ev, "view_cart")) == 3
    assert ev[-1]["type"] == "done"
    assert "too many steps" in "".join(e["text"] for e in ev if e["type"] == "token")


# ------------------------------------------------------------------ conversations


async def test_conversation_persisted_and_listed(client, app):
    token, _ = await signup(client, city="Bengaluru")
    app.state.llm_factory = lambda: ScriptedLLM(
        policy=lambda m: call("view_cart") if isinstance(m[-1], HumanMessage) else say("Your cart is empty.")
    )
    async with mcp_server(app):
        conv = await new_conv(client, token)
        await chat(client, token, conv, "What is in my cart right now?")
    detail = (await client.get(f"/api/conversations/{conv}", headers=auth(token))).json()
    assert detail["title"] == "What is in my cart right now?"
    roles = [m["role"] for m in detail["messages"]]
    assert roles == ["user", "tool_call", "tool_result", "assistant"]
    assert detail["messages"][2]["data"]["items"] == []
    listed = (await client.get("/api/conversations", headers=auth(token))).json()
    assert [c["id"] for c in listed] == [conv]


async def test_conversations_are_isolated(client, app):
    a, _ = await signup(client, city="Bengaluru")
    b, _ = await signup(client, city="Bengaluru")
    conv = await new_conv(client, a)
    assert (await client.get(f"/api/conversations/{conv}", headers=auth(b))).status_code == 404
    r = await client.post(f"/api/conversations/{conv}/messages", headers=auth(b), json={"content": "yes"})
    assert r.status_code == 404
    assert (await client.delete(f"/api/conversations/{conv}", headers=auth(b))).status_code == 404
    assert (await client.get("/api/conversations", headers=auth(b))).json() == []
    assert (await client.get(f"/api/conversations/{uuid.uuid4()}", headers=auth(a))).status_code == 404


async def test_missing_llm_key_reported_cleanly(client, app, settings):
    settings.llm_api_key = None  # the default factory must refuse, never call out
    token, _ = await signup(client, city="Bengaluru")
    conv = await new_conv(client, token)
    ev = await chat(client, token, conv, "hello")
    assert ev == [{"type": "error", "code": "llm_not_configured", "message": ev[0]["message"]}]


async def test_message_validation(client):
    token, _ = await signup(client, city="Bengaluru")
    conv = await new_conv(client, token)
    for body in [{"content": ""}, {"content": "x" * 2001}, {"content": "hi", "user_id": "x"}]:
        r = await client.post(f"/api/conversations/{conv}/messages", headers=auth(token), json=body)
        assert r.status_code == 422


def test_after_a_preview_the_next_step_has_no_tools():
    import json as _json

    from langchain_core.messages import ToolMessage as _TM

    from app.agent.graph import _awaiting_confirmation

    def tm(name, payload):
        return _TM(content=_json.dumps(payload), tool_call_id="c", name=name)

    ok_preview = tm("preview_order", {"ok": True, "result": {"confirmation_id": "cnf_x"}})
    refused = tm("place_order", {"ok": False, "error": {"code": "confirmation_required", "message": "..."}})
    over = tm("preview_order", {"ok": False, "error": {"code": "over_budget", "message": "..."}})
    search = tm("search_restaurants", {"ok": True, "result": {}})
    assert _awaiting_confirmation([ok_preview])
    assert _awaiting_confirmation([refused])
    assert not _awaiting_confirmation([over])
    assert not _awaiting_confirmation([search])
    assert not _awaiting_confirmation([ok_preview, AIMessage(content="Shall I place it?")])


def test_confirmation_step_never_claims_an_order():
    import json as _json

    from langchain_core.messages import ToolMessage as _TM

    from app.agent.graph import _ensure_confirmation_question

    preview = _TM(
        content=_json.dumps({"ok": True, "result": {"message": "Order from A: 1 x Idli. Total ₹120, ETA about 20 min. Show this to the user."}}),
        tool_call_id="c",
        name="preview_order",
    )
    bad = _ensure_confirmation_question(AIMessage(content="Ordered **Idli**, arriving in 20 min."), [preview])
    assert bad.content == "Order from A: 1 x Idli. Total ₹120, ETA about 20 min.\n\nShall I place this order? (yes/no)"
    no_question = _ensure_confirmation_question(AIMessage(content="Here is your preview."), [preview])
    assert no_question.content.endswith("Shall I place this order? (yes/no)")
    good = AIMessage(content="1 x Idli, ₹120, about 20 min. Shall I place this order? (yes/no)")
    assert _ensure_confirmation_question(good, [preview]) is good
