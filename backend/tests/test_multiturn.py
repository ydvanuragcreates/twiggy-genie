"""Multi-turn conversational ordering, end to end.

Each test is a realistic conversation of several turns. Everything except the LLM is real: the
agent talks to /mcp with the user's token, the services write to Postgres, and the cart is
also changed over REST where a user would use the app's cart panel.

The scripted "Genie" below behaves like a well-prompted model: it reads the App state brief that
code puts in front of every LLM call (phase, cart, references, next step) and acts on it. Some
tests swap in a misbehaving model to show that code, not the model, keeps the rules.

Scenarios: references ("the first one", "that one", "make it two", "one more", "remove it",
swaps), clarifying questions, context kept across turns, cart edits in the app, previews going
stale, unclear / negative / positive replies, budgets, invented ids, unknown diet, tool crashes,
interrupted turns, and tracking after ordering.
"""

import json
import re
import uuid

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from sqlalchemy import func, select

from app.agent.runner import run_turn
from app.agent.toolbox import McpToolbox
from app.db.models import Order
from app.services import conversations
from app.services.profiles import load_user
from tests.conftest import auth, mcp_server, signup
from tests.fake_llm import ScriptedLLM, call, say
from tests.test_agent import chat, new_conv, results

# ------------------------------------------------------------------ reading the brief


def brief_of(messages: list[BaseMessage]) -> str:
    assert isinstance(messages[1], SystemMessage) and messages[1].content.startswith("## App state")
    return messages[1].content


def next_step(brief: str) -> str:
    return re.search(r"^- Next: (.*)$", brief, re.M).group(1)


def ref_dish(brief: str) -> str | None:
    m = re.search(r"^- Reference: .*?\((D\d{4})", brief, re.M)
    return m.group(1) if m else None


def ref_quantity(brief: str) -> int | None:
    m = re.search(r"^- Reference: .*quantity=(\d+)", brief, re.M)
    return int(m.group(1)) if m else None


def options(brief: str) -> list[str]:
    m = re.search(r"^- Latest options shown, in order: (.*)$", brief, re.M)
    return re.findall(r"\((D\d{4}),", m.group(1)) if m else []


def cart_lines(brief: str) -> dict[str, int]:
    line = re.search(r"^- Cart.*?: (.*)$", brief, re.M).group(1)
    return {d: int(q) for q, d in re.findall(r"(\d+) × [^;]*?\((D\d{4})\)", line)}


def focus(brief: str) -> str | None:
    m = re.search(r"^- Dish in focus \('it'\): .*\((D\d{4})\)$", brief, re.M)
    return m.group(1) if m else None


def confirmation_id(brief: str) -> str:
    return re.search(r"confirmation_id=(\S+?)\.$", next_step(brief)).group(1)


def phase(brief: str) -> str:
    return re.search(r"^- Phase: (\w+)", brief, re.M).group(1)


def multi(*calls: tuple[str, dict]) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"name": n, "args": a, "id": f"c_{uuid.uuid4().hex[:8]}"} for n, a in calls])


# ------------------------------------------------------------------ a well-behaved scripted Genie


def genie(*, on_human=None, on_tool=None):
    """Follows the brief. `on_human(text, brief, messages)` / `on_tool(name, payload, brief)` can
    handle a step first (return None to fall through)."""

    def policy(messages: list[BaseMessage]):
        b = brief_of(messages)
        last = messages[-1]
        if isinstance(last, HumanMessage):
            text = str(last.content).lower()
            if on_human and (m := on_human(text, b, messages)):
                return m
            nxt = next_step(b)
            if nxt.startswith(("Ask one short clarifying question", "Before searching")):
                return say("What would you like: vegetarian or non-vegetarian, and any dish in mind?")
            if nxt.startswith("The user said yes to the preview"):
                return call("place_order", confirmation_id=confirmation_id(b))
            if nxt.startswith(("There is no valid preview", "The user accepted the higher total")):
                return call("preview_order")
            if nxt.startswith("A preview is waiting"):
                return say("About 25 minutes. Shall I place this order? (yes/no)")
            if "menu" in text:
                return call("get_menu", restaurant_id="R001")
            if (dish := ref_dish(b)) is not None:
                qty = ref_quantity(b)
                return call("add_to_cart", dish_id=dish, quantity=qty, mode="set") if qty is not None else call("add_to_cart", dish_id=dish)
            return say("Could you tell me a bit more?")
        assert isinstance(last, ToolMessage)
        payload = json.loads(last.content)
        if on_tool and (m := on_tool(last.name, payload, b)):
            return m
        if last.name == "preview_order" and payload["ok"]:
            return say(f"That's ₹{payload['result']['cart']['pricing']['total']} total. Shall I place this order? (yes/no)")
        if not payload["ok"]:
            return say(f"Sorry, that didn't work ({payload['error']['code']}). What would you like instead?")
        return say(f"Done: {last.name}.")

    return policy


# ------------------------------------------------------------------ helpers


async def orders_count(session) -> int:
    return await session.scalar(select(func.count()).select_from(Order))


async def cart_of(client, token) -> dict[str, int]:
    return {i["dish_id"]: i["quantity"] for i in (await client.get("/api/cart", headers=auth(token))).json()["items"]}


async def app_add(client, token, dish_id: str, quantity: int = 1) -> None:
    """The user adds a dish with the app's cart (REST), not through Genie."""
    r = await client.post("/api/cart/items", headers=auth(token), json={"dish_id": dish_id, "quantity": quantity})
    assert r.status_code == 200, r.text


async def app_set(client, token, dish_id: str, quantity: int) -> None:
    r = await client.patch(f"/api/cart/items/{dish_id}", headers=auth(token), json={"quantity": quantity})
    assert r.status_code == 200, r.text


def install(app, policy) -> ScriptedLLM:
    llm = ScriptedLLM(policy=policy)
    app.state.llm_factory = lambda: llm
    return llm


def calls(events: list[dict], name: str) -> list[dict]:
    return [e for e in events if e["type"] == "tool_call" and e["name"] == name]


def reply(events: list[dict]) -> str:
    return "".join(e["text"] for e in events if e["type"] == "token")


async def veg_user(client) -> str:
    token, _ = await signup(client, diet="veg", city="Bengaluru")
    return token


# ================================================================== 1-5: references and cart edits


async def test_1_full_order_built_from_references(client, app, session):
    """'show me the menu' -> 'add the first one' -> 'make it two' -> 'order it' -> 'yes'."""
    token = await veg_user(client)
    llm = install(app, genie())
    before = await orders_count(session)
    async with mcp_server(app):
        conv = await new_conv(client, token)
        ev = await chat(client, token, conv, "show me Chaat Hub's menu")
        first = results(ev, "get_menu")[0]["data"]["dishes"][0]["id"]

        ev = await chat(client, token, conv, "add the first one")
        assert calls(ev, "add_to_cart")[0]["args"]["dish_id"] == first

        await chat(client, token, conv, "make it two")
        assert await cart_of(client, token) == {first: 2}

        ev = await chat(client, token, conv, "order it")
        assert results(ev, "preview_order")[0]["ok"] and not calls(ev, "place_order")

        ev = await chat(client, token, conv, "yes")
        placed = results(ev, "place_order")[0]
        assert placed["ok"] and placed["data"]["items"][0]["quantity"] == 2
    assert await orders_count(session) == before + 1
    assert phase(brief_of(llm.seen[-1])) == "order_placed"


async def test_2_make_it_two_with_nothing_to_refer_to_asks_and_changes_nothing(client, app):
    """A first message 'make it two': code refuses any cart change, even if the model tries one."""
    token = await veg_user(client)
    pushy = genie(on_human=lambda t, b, m: call("add_to_cart", dish_id="D0001", quantity=2, mode="set") if "two" in t else None)
    llm = install(app, pushy)
    async with mcp_server(app):
        conv = await new_conv(client, token)
        ev = await chat(client, token, conv, "make it two")
    assert results(ev, "add_to_cart")[0]["error"]["code"] == "clarification_required"
    assert "?" in reply(ev) and await cart_of(client, token) == {}
    assert next_step(brief_of(llm.seen[0])).startswith("Ask one short clarifying question")


async def test_3_that_one_after_a_single_option(client, app):
    token = await veg_user(client)

    def on_human(text, b, m):
        if "not spicy" in text:
            return call("get_menu", restaurant_id="R001", query="idli", max_spice=0)
        return None

    install(app, genie(on_human=on_human))
    async with mcp_server(app):
        conv = await new_conv(client, token)
        ev = await chat(client, token, conv, "something not spicy from Chaat Hub")
        shown = [d["id"] for d in results(ev, "get_menu")[0]["data"]["dishes"]]
        assert shown == ["D0013"]
        await chat(client, token, conv, "that one please")
    assert await cart_of(client, token) == {"D0013": 1}


async def test_4_swap_for_something_less_spicy_keeps_the_quantity(client, app):
    token = await veg_user(client)

    def on_human(text, b, m):
        if "less spicy" in text:
            return call("get_menu", restaurant_id="R001", max_spice=0)
        if text.startswith("swap"):
            old, qty = next(iter(cart_lines(b).items()))
            new = options(b)[0]
            return multi(("add_to_cart", {"dish_id": new, "quantity": qty, "mode": "set"}), ("add_to_cart", {"dish_id": old, "quantity": 0, "mode": "set"}))
        return None

    llm = install(app, genie(on_human=on_human))
    async with mcp_server(app):
        await app_add(client, token, "D0001", 2)  # Mysore Masala Dosa, spice 4, added in the app
        conv = await new_conv(client, token)
        await chat(client, token, conv, "show me something less spicy")
        await chat(client, token, conv, "swap the dosa for the first one")
        assert await cart_of(client, token) == {"D0013": 2}
        await chat(client, token, conv, "thanks")
    assert focus(brief_of(llm.seen[-1])) == "D0013"


async def test_5_one_more_then_remove_it(client, app):
    token = await veg_user(client)
    llm = install(app, genie())
    async with mcp_server(app):
        await app_add(client, token, "D0005")
        conv = await new_conv(client, token)
        await chat(client, token, conv, "one more")
        assert await cart_of(client, token) == {"D0005": 2}
        await chat(client, token, conv, "remove it")
        assert await cart_of(client, token) == {}
        await chat(client, token, conv, "ok")
    assert phase(brief_of(llm.seen[-1])) == "browsing"


# ================================================================== 6-9: confirmation and stale previews


async def test_6_cart_changed_in_the_app_after_preview_needs_a_fresh_preview(client, app, session):
    token = await veg_user(client)
    llm = install(app, genie())
    before = await orders_count(session)
    async with mcp_server(app):
        await app_add(client, token, "D0005")
        conv = await new_conv(client, token)
        ev = await chat(client, token, conv, "order it")
        old_total = results(ev, "preview_order")[0]["data"]["cart"]["pricing"]["total"]

        await app_set(client, token, "D0005", 3)  # changed in the cart panel, Genie not told
        ev = await chat(client, token, conv, "yes")
        # The sync noticed: no order on the old preview, a new preview of the real cart instead.
        assert not calls(ev, "place_order")
        assert results(ev, "preview_order")[0]["data"]["cart"]["pricing"]["total"] == 3 * old_total
        assert await orders_count(session) == before

        ev = await chat(client, token, conv, "yes")
        assert results(ev, "place_order")[0]["data"]["items"][0]["quantity"] == 3
    assert await orders_count(session) == before + 1


async def test_7_misbehaving_model_cannot_confirm_a_preview_of_another_cart(client, app, session):
    """'yes but make it three' style flow: the model changes the cart, then tries the old confirmation id."""
    token = await veg_user(client)
    first_cid: list[str] = []

    def on_tool(name, payload, b):
        if name == "preview_order" and payload["ok"] and not first_cid:
            first_cid.append(payload["result"]["confirmation_id"])
        return None

    def on_human(text, b, m):
        if text == "yes" and first_cid:
            return call("place_order", confirmation_id=first_cid[0])  # stale on purpose
        return None

    install(app, genie(on_human=on_human, on_tool=on_tool))
    before = await orders_count(session)
    async with mcp_server(app):
        await app_add(client, token, "D0005")
        conv = await new_conv(client, token)
        await chat(client, token, conv, "order it")
        await chat(client, token, conv, "make it three")
        assert await cart_of(client, token) == {"D0005": 3}
        ev = await chat(client, token, conv, "yes")
    assert results(ev, "place_order")[0]["error"]["code"] in {"preview_required", "fresh_preview_required"}
    assert await orders_count(session) == before


async def test_8_unclear_reply_keeps_waiting_then_yes_places(client, app, session):
    token = await veg_user(client)
    llm = install(app, genie())
    before = await orders_count(session)
    async with mcp_server(app):
        await app_add(client, token, "D0013")
        conv = await new_conv(client, token)
        await chat(client, token, conv, "checkout")
        ev = await chat(client, token, conv, "how long will it take?")
        assert not calls(ev, "place_order") and "yes/no" in reply(ev)
        assert phase(brief_of(llm.seen[-1])) == "awaiting_confirmation"
        ev = await chat(client, token, conv, "yes, place it")
        assert results(ev, "place_order")[0]["ok"]
    assert await orders_count(session) == before + 1


async def test_9_no_cancels_the_preview_and_a_later_yes_gets_a_new_one(client, app, session):
    token = await veg_user(client)
    llm = install(app, genie())
    before = await orders_count(session)
    async with mcp_server(app):
        await app_add(client, token, "D0013")
        conv = await new_conv(client, token)
        await chat(client, token, conv, "order it")
        ev = await chat(client, token, conv, "no, not yet")
        assert not calls(ev, "place_order")
        assert phase(brief_of(llm.seen[-1])) == "building_cart"
        ev = await chat(client, token, conv, "yes")  # a yes to nothing: preview again, don't order
        assert results(ev, "preview_order")[0]["ok"] and not calls(ev, "place_order")
        ev = await chat(client, token, conv, "yes")
        assert results(ev, "place_order")[0]["ok"]
    assert await orders_count(session) == before + 1


# ================================================================== 10-11: budgets and context


async def test_10_constraints_are_kept_across_turns_and_tighten_searches(client, app):
    """The model forgets the budget and delivery time in a follow-up; code still applies them."""
    token = await veg_user(client)

    def on_human(text, b, m):
        if "spicy" in text:
            return call("search_restaurants", min_spice=3)
        if "more options" in text:
            return call("search_restaurants", min_spice=3, max_price=1000)
        return None

    install(app, genie(on_human=on_human))
    async with mcp_server(app):
        conv = await new_conv(client, token)
        ev = await chat(client, token, conv, "something spicy under ₹300 that arrives in 30 minutes")
        assert {"max_price": 300, "max_eta_minutes": 30}.items() <= calls(ev, "search_restaurants")[0]["args"].items()
        ev = await chat(client, token, conv, "show me more options")
        args = calls(ev, "search_restaurants")[0]["args"]
        assert args["max_price"] == 300 and args["max_eta_minutes"] == 30
        for r in results(ev, "search_restaurants")[0]["data"]["restaurants"]:
            assert all(d["price"] <= 300 for d in r["top_dishes"])


async def test_11_going_over_budget_is_flagged_then_fixed_by_the_user(client, app, session):
    token = await veg_user(client)
    llm = install(app, genie())
    before = await orders_count(session)
    async with mcp_server(app):
        await app_add(client, token, "D0013")  # ₹286
        conv = await new_conv(client, token)
        await chat(client, token, conv, "my budget is ₹400. one more")
        assert await cart_of(client, token) == {"D0013": 2}
        note = [json.loads(m.content) for m in llm.seen[-1] if isinstance(m, ToolMessage) and m.name == "add_to_cart"][-1]
        assert "over the user's ₹400 budget" in note["app_note"]

        ev = await chat(client, token, conv, "order it")
        assert results(ev, "preview_order")[0]["error"]["code"] == "over_budget"
        assert phase(brief_of(llm.seen[-1])) == "awaiting_budget_decision"

        await chat(client, token, conv, "no, make it one")
        assert await cart_of(client, token) == {"D0013": 1}
        ev = await chat(client, token, conv, "order it")
        assert results(ev, "preview_order")[0]["ok"]
        ev = await chat(client, token, conv, "yes")
        assert results(ev, "place_order")[0]["data"]["pricing"]["total"] <= 400
    assert await orders_count(session) == before + 1


# ================================================================== 12-13: invented ids, unknown diet


async def test_12_invented_dish_ids_are_refused(client, app):
    token = await veg_user(client)
    install(app, genie(on_human=lambda t, b, m: call("add_to_cart", dish_id="D0012") if "dosa" in t else None))
    async with mcp_server(app):
        conv = await new_conv(client, token)
        ev = await chat(client, token, conv, "add a special mysore dosa")
    assert results(ev, "add_to_cart")[0]["error"]["code"] == "unknown_dish"
    assert await cart_of(client, token) == {}


async def test_13_unknown_diet_is_asked_before_searching(client, app):
    token, _ = await signup(client, city="Bengaluru")  # no diet on file
    install(app, genie(on_human=lambda t, b, m: call("search_restaurants", min_spice=3)))  # always searches
    async with mcp_server(app):
        conv = await new_conv(client, token)
        ev = await chat(client, token, conv, "something spicy")
        assert results(ev, "search_restaurants")[0]["error"]["code"] == "diet_unknown"
        assert "?" in reply(ev)
        ev = await chat(client, token, conv, "vegetarian please")
        assert results(ev, "search_restaurants")[0]["ok"]


# ================================================================== 14-16: failures and interruptions


async def test_14_a_crashing_tool_is_reported_and_the_conversation_goes_on(client, app, monkeypatch):
    token = await veg_user(client)
    real = McpToolbox.call
    crashes = {"get_menu": 1}

    async def flaky(self, name, args):
        if crashes.get(name):
            crashes[name] -= 1
            raise ConnectionError("upstream down")
        return await real(self, name, args)

    monkeypatch.setattr(McpToolbox, "call", flaky)
    install(app, genie())
    async with mcp_server(app):
        conv = await new_conv(client, token)
        ev = await chat(client, token, conv, "show me the menu")
        assert results(ev, "get_menu")[0]["error"]["code"] == "tool_unavailable"
        assert ev[-1]["type"] == "done" and reply(ev)
        ev = await chat(client, token, conv, "try the menu again")
        assert results(ev, "get_menu")[0]["ok"]


async def test_15_place_order_crash_is_not_retried(client, app, session, monkeypatch):
    token = await veg_user(client)
    real = McpToolbox.call

    async def broken_orders(self, name, args):
        if name == "place_order":
            raise TimeoutError("order service timeout")
        return await real(self, name, args)

    def on_tool(name, payload, b):
        if name == "place_order" and not payload["ok"] and payload["error"]["code"] == "order_status_unknown":
            return call("place_order", confirmation_id=confirmation_id_from_history[0])  # the model retries anyway
        if name == "preview_order" and payload["ok"]:
            confirmation_id_from_history[:] = [payload["result"]["confirmation_id"]]
        return None

    confirmation_id_from_history: list[str] = []
    monkeypatch.setattr(McpToolbox, "call", broken_orders)
    install(app, genie(on_tool=on_tool))
    before = await orders_count(session)
    async with mcp_server(app):
        await app_add(client, token, "D0013")
        conv = await new_conv(client, token)
        await chat(client, token, conv, "order it")
        ev = await chat(client, token, conv, "yes")
    codes = [r["error"]["code"] for r in results(ev, "place_order")]
    assert codes == ["order_status_unknown", "repeated_failure"]
    assert await orders_count(session) == before


async def test_16_an_interrupted_turn_is_repaired_and_resynced(client, app, session):
    """A turn stopped after the model asked for a tool: the saved history is repaired (the dangling
    call gets an 'interrupted' result) and the next turn starts from the real cart."""
    token, user_json = await signup(client, diet="veg", city="Bengaluru")
    llm = install(app, genie())
    async with mcp_server(app):
        await app_add(client, token, "D0013")
        conv_id = await new_conv(client, token)
        user = await load_user(session, uuid.UUID(user_json["id"]))
        conv = await conversations.get(session, user, uuid.UUID(conv_id))
        dangling = AIMessage(content="", tool_calls=[{"name": "add_to_cart", "args": {"dish_id": "D0013", "quantity": 2, "mode": "set"}, "id": "call_cut"}])
        await conversations.save_turn(session, conv, [HumanMessage(content="make it two"), dangling], {"dialogue": {"interrupted": True}})

        await chat(client, token, conv_id, "what's in my cart?")
    seen = llm.seen[0]
    repaired = [m for m in seen if isinstance(m, ToolMessage) and m.tool_call_id == "call_cut"]
    assert repaired and json.loads(repaired[0].content)["error"]["code"] == "interrupted"
    b = brief_of(seen)
    assert "previous turn was interrupted" in b and cart_lines(b) == {"D0013": 1}  # the truth, not the lost step
    assert (await client.get(f"/api/conversations/{conv_id}", headers=auth(token))).status_code == 200


async def test_16b_stopping_a_reply_mid_turn_saves_what_happened(client, app, session, settings):
    """The user presses Stop right after a tool ran: the partial turn is saved, marked interrupted,
    and the next turn starts from the real cart (the step did happen)."""
    token, user_json = await signup(client, diet="veg", city="Bengaluru")
    llm = install(app, genie())
    async with mcp_server(app):
        await app_add(client, token, "D0013")
        conv_id = await new_conv(client, token)
        gen = run_turn(
            app=app, settings=settings, session_factory=app.state.session_factory, llm_factory=app.state.llm_factory,
            user_id=uuid.UUID(user_json["id"]), token=token, conversation_id=uuid.UUID(conv_id), text="one more",
        )  # fmt: skip
        async for event in gen:
            if event["type"] == "tool_result":
                break  # Stop pressed before Genie's reply
        await gen.aclose()
        user = await load_user(session, uuid.UUID(user_json["id"]))
        conv = await conversations.get(session, user, uuid.UUID(conv_id))
        assert conv.state["dialogue"]["interrupted"] is True
        assert [m["type"] for m in conv.messages][0] == "human"

        await chat(client, token, conv_id, "what's in my cart now?")
    b = brief_of(llm.seen[-1])
    assert "previous turn was interrupted" in b and cart_lines(b) == {"D0013": 2}


# ================================================================== 17-18: after ordering, and never assuming approval


async def test_17_tracking_after_the_order_uses_the_placed_order(client, app):
    token = await veg_user(client)

    def on_human(text, b, m):
        if "where" in text:
            order_id = re.search(r"Order (\S+) was placed", next_step(b)).group(1)
            return call("track_order", order_id=order_id)
        return None

    llm = install(app, genie(on_human=on_human))
    async with mcp_server(app):
        await app_add(client, token, "D0013")
        conv = await new_conv(client, token)
        await chat(client, token, conv, "order it")
        await chat(client, token, conv, "yes")
        ev = await chat(client, token, conv, "where is my order?")
    assert results(ev, "track_order")[0]["ok"]
    assert phase(brief_of(llm.seen[-1])) == "order_placed"


async def test_18_an_instruction_to_order_is_not_a_confirmation(client, app, session):
    """'Order something spicy under 300' in one go: the model searches, adds, previews and then
    tries to place the order in the same turn. Code stops it; the user hasn't said yes."""
    token = await veg_user(client)

    def on_human(text, b, m):
        return call("search_restaurants", min_spice=3, sort="price") if "order something" in text else None

    def on_tool(name, payload, b):
        if name == "search_restaurants" and payload["ok"]:
            dish = payload["result"]["restaurants"][0]["top_dishes"][0]["id"]
            return call("add_to_cart", dish_id=dish)
        if name == "add_to_cart" and payload["ok"]:
            return call("preview_order")
        if name == "preview_order" and payload["ok"]:
            return call("place_order", confirmation_id=payload["result"]["confirmation_id"])
        return None

    install(app, genie(on_human=on_human, on_tool=on_tool))
    before = await orders_count(session)
    async with mcp_server(app):
        conv = await new_conv(client, token)
        ev = await chat(client, token, conv, "order something spicy under 300")
    assert calls(ev, "preview_order")[0]["args"]["max_total"] == 300
    assert results(ev, "place_order")[0]["error"]["code"] == "confirmation_required"
    assert await orders_count(session) == before


async def test_19_an_empty_search_by_adjective_gets_a_recovery_hint(client, app):
    """The model puts 'spicy' in the name query and finds nothing: code tells it how to search instead."""
    token = await veg_user(client)
    llm = install(app, genie(on_human=lambda t, b, m: call("search_restaurants", query="spicy")))
    async with mcp_server(app):
        conv = await new_conv(client, token)
        ev = await chat(client, token, conv, "something spicy")
    assert results(ev, "search_restaurants")[0]["data"]["total_matches"] == 0
    seen = [json.loads(m.content) for m in llm.seen[-1] if isinstance(m, ToolMessage) and m.name == "search_restaurants"]
    assert "without it" in seen[-1]["app_note"]
