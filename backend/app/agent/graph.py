"""The Genie LangGraph agent.

    START -> sync -> agent --(tool calls?)--> tools -> agent -> ... -> END

- `sync`: re-reads the cart from the server (view_cart, not shown to the user) so the
  conversation state starts every turn from the truth, even if the user edited the cart in the
  app or the previous turn was interrupted. Previews made for an older cart are dropped.
- `agent`: the LLM with the MCP tools bound. It gets the system prompt, the history, and last a
  short brief built by code from the conversation state (dialogue.py): phase, cart, what "it" / "the first one"
  refers to, the user's constraints, and the next allowed step.
- `tools`: runs each tool call through the MCP toolbox, with rules enforced in code first:
  * place_order only through the confirmation gate (guards.check_place_order), which also checks
    the preview is for the current cart and sets acknowledge_high_value itself;
  * no cart change or order when the user's reference has nothing to refer to;
  * no restaurant search before a diet is known (if the profile has none);
  * no dish ids that never appeared in this conversation (no invented ids);
  * the user's budget and delivery time tighten search and preview arguments;
  * a call that already failed this turn is not repeated unchanged;
  * a tool that crashes becomes a clean error the LLM can explain.
  After each result the conversation state is updated (a cart change revokes previews).
  Results are redacted before the LLM sees them; full results go to the UI through the
  custom stream.

Intent understanding, recommendation and wording happen in the LLM, steered by the prompt and
the brief. Everything safety-relevant happens in code (here and in the services behind MCP).
"""

import json
import logging
import re
import uuid
from collections.abc import Iterable
from typing import Annotated, Any, TypedDict

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages

from app.agent import dialogue as dl
from app.agent.guards import NO_BUDGET_LIMIT, BudgetOffer, PreviewRecord, check_place_order, effective_budget, redact_for_llm
from app.agent.toolbox import McpToolbox, ToolOutcome

log = logging.getLogger("twiggy.agent")


class GenieState(TypedDict):
    messages: Annotated[list[AnyMessage], add_messages]
    # confirmation_id -> PreviewRecord as dict; survives across turns (persisted).
    # No reducer: each write replaces the whole dict, so superseded previews disappear.
    previews: dict[str, dict]
    # Over-budget previews the user was asked about (BudgetOffer as dict); survives across turns.
    budget_offers: list[dict]
    # The conversation state machine (dialogue.Dialogue as dict); survives across turns.
    dialogue: dict
    steps: int


# State persisted with the conversation, and its empty value.
GUARD_STATE_KEYS = {"previews": dict, "budget_offers": list, "dialogue": dict}

# Tools that change the cart or an order.
MUTATING = {"add_to_cart", "preview_order", "place_order", "cancel_order"}
# Recommending needs the user's diet first (when the profile has none). Opening a menu the user
# named, or adding a dish they picked, doesn't.
NEEDS_DIET = {"search_restaurants"}
_DISH_ID = re.compile(r"\bD\d{4}\b")


def _human_texts(messages: list[AnyMessage]) -> list[str]:
    return [m.content if isinstance(m.content, str) else str(m.content) for m in messages if isinstance(m, HumanMessage)]


def _seen_dish_ids(messages: Iterable[AnyMessage]) -> set[str]:
    """Dish ids that appeared in any tool result of this conversation."""
    found: set[str] = set()
    for m in messages:
        if isinstance(m, ToolMessage):
            found.update(_DISH_ID.findall(m.content if isinstance(m.content, str) else str(m.content)))
    return found


def _offer_pending(offers: list[BudgetOffer], n_human: int) -> bool:
    """An over-budget question is open: asked in this turn, or in the previous one (this message is the reply)."""
    return bool(offers) and offers[-1].human_turn >= n_human - 1


def _dialogue_dict(d: dl.Dialogue) -> dict:
    out = d.to_dict()  # includes cart_verified and failures, which only live for the current turn
    return out


class _Context:
    """Everything code knows about the turn, recomputed from the state at each step."""

    def __init__(self, state: GenieState, diet_known: bool, profile_budget: int | None = None):
        raw = state.get("dialogue") or {}
        self.dialogue = dl.Dialogue.from_dict(raw)
        self.dialogue.cart_verified = bool(raw.get("cart_verified"))
        self.dialogue.failures = list(raw.get("failures", []))
        self.previews = dict(state.get("previews") or {})
        self.offers = [BudgetOffer(**o) for o in state.get("budget_offers") or []]
        self.human = _human_texts(state["messages"])
        self.it = dl.interpret(self.human[-1] if self.human else "")
        self.constraints = dl.constraints_from(self.human, effective_budget(self.human, self.offers, profile_budget))
        self.diet_known = diet_known
        self.refresh()

    def refresh(self) -> None:
        self.resolution = dl.resolve(self.dialogue, self.it)
        self.phase = dl.derive_phase(self.dialogue, self.previews, _offer_pending(self.offers, len(self.human)))

    def brief(self) -> str:
        return dl.brief(self.dialogue, self.phase, self.it, self.resolution, self.constraints, self.previews, self.diet_known)


def build_graph(
    llm: BaseChatModel,
    toolbox: McpToolbox,
    system_prompt: str,
    max_steps: int = 12,
    *,
    diet_known: bool = True,
    known_dish_ids: Iterable[str] = (),
    profile_budget: int | None = None,
):
    model = llm.bind_tools(toolbox.openai_specs())
    prompt_ids = set(known_dish_ids)  # e.g. the user's usual orders, listed in the system prompt

    async def sync(state: GenieState) -> dict:
        d = dl.Dialogue.from_dict(state.get("dialogue"))
        try:
            outcome = await toolbox.call("view_cart", {})
            if outcome.ok:
                dl.observe(d, "view_cart", {}, True, outcome.data, None)
        except Exception:  # noqa: BLE001 - the turn can go on with the last known cart
            log.warning("cart sync failed", exc_info=True)
        update: dict[str, Any] = {"dialogue": _dialogue_dict(d)}
        previews = dict(state.get("previews") or {})
        fresh = dict(previews)
        if d.cart_verified and d.cart is not None:
            fresh = {k: v for k, v in fresh.items() if v.get("cart_version") in (None, d.cart.version)}
            if not d.cart.items:
                fresh = {}  # nothing left to order (placed, cleared or emptied in the app)
        human = _human_texts(state["messages"])
        if fresh and human and dl.interpret(human[-1]).confirmation is dl.Confirmation.NO:
            fresh = {}  # the user declined the preview: any order from here needs a new preview and a new yes
        if fresh != previews:
            update["previews"] = fresh
        return update

    async def agent(state: GenieState) -> dict:
        if state.get("steps", 0) >= max_steps:
            return {
                "messages": [AIMessage(content="Sorry, that took too many steps. Could you rephrase or narrow it down?")]
            }
        ctx = _Context(state, diet_known, profile_budget)
        # The brief goes last: the system prompt and the history stay a stable prefix for prompt caching,
        # and the current facts sit closest to the reply.
        # Right after a preview (or a refused place_order) the next step is always the user's yes/no:
        # without tools the model can only ask, instead of retrying place_order in the same turn.
        awaiting = _awaiting_confirmation(state["messages"])
        llm_now = llm if awaiting else model
        brief = ctx.brief() + ("\n\n" + AWAITING_CONFIRMATION_NOTE if awaiting else "")
        prompt_msgs = [SystemMessage(content=system_prompt), *state["messages"], SystemMessage(content=brief)]
        if awaiting:
            # Not streamed: the reply is checked first, so a premature "order placed" never reaches the user.
            response = await llm_now.ainvoke(prompt_msgs, config={"tags": [NO_STREAM_TAG]})
            if isinstance(response, AIMessage) and not response.tool_calls:
                response = _ensure_confirmation_question(response, state["messages"])
                get_stream_writer()({"type": "token", "text": _text_of(response.content)})
        else:
            response = await llm_now.ainvoke(prompt_msgs)
        update: dict[str, Any] = {"messages": [response], "steps": state.get("steps", 0) + 1}
        if isinstance(response, AIMessage) and not response.tool_calls:
            d = ctx.dialogue
            if dl.align_list_to_reply(d, _text_of(response.content)):
                update["dialogue"] = _dialogue_dict(d)
        return update

    async def tools(state: GenieState) -> dict:
        write = get_stream_writer()
        last = state["messages"][-1]
        assert isinstance(last, AIMessage)
        ctx = _Context(state, diet_known, profile_budget)
        d = ctx.dialogue
        previews_changed = False
        offers_changed = False
        out: list[ToolMessage] = []
        effective_calls: list[dict] = []  # the calls as actually executed, after the code's overrides
        typed_ids = {i for t in ctx.human for i in _DISH_ID.findall(t.upper())}  # ids the user typed themselves
        known_ids = prompt_ids | typed_ids | _seen_dish_ids(state["messages"]) | {x.dish_id for x in d.shown} | {i.dish_id for i in d.cart_items()}
        failed: set[str] = {f["key"] for f in d.failures if "key" in f}

        for call in last.tool_calls:
            name, args, call_id = call["name"], dict(call.get("args") or {}), call.get("id") or uuid.uuid4().hex
            blocked: ToolOutcome | None = None
            cons = ctx.constraints

            # ---- arguments the code decides: the user's budget and delivery time, which the model can only tighten
            remaining = None
            if cons.budget is not None and cons.budget < NO_BUDGET_LIMIT:
                remaining = cons.budget - (d.cart.total if d.cart and d.cart.items else 0)
            if name == "search_restaurants" and remaining is not None and remaining > 0:
                # Budget-aware recommendations: no dish above what is left of the user's budget. (A menu the
                # user opens stays complete; the order total is still checked at preview.)
                given = args.get("max_price")
                args["max_price"] = min(remaining, given) if isinstance(given, int) and given > 0 else remaining
            if name == "search_restaurants" and cons.max_eta:
                given = args.get("max_eta_minutes")
                args["max_eta_minutes"] = min(cons.max_eta, given) if isinstance(given, int) and given > 0 else cons.max_eta
            if name == "preview_order" and cons.budget is not None:
                given = args.get("max_total")
                args["max_total"] = min(cons.budget, given) if isinstance(given, int) and given > 0 else cons.budget

            # ---- rules enforced before the call
            dish_id = args.get("dish_id")
            if name in MUTATING and ctx.resolution.needs_clarification:
                blocked = ToolOutcome(False, None, "clarification_required", ctx.resolution.note or "Ask the user what they mean first.")
            elif name in NEEDS_DIET and not diet_known and not cons.diet_stated:
                blocked = ToolOutcome(
                    False, None, "diet_unknown",
                    "The user's diet isn't on file and they haven't said it. Ask only: 'Vegetarian or non-vegetarian?' "
                    "and wait for the answer before searching.",
                )  # fmt: skip
            elif name == "add_to_cart" and isinstance(dish_id, str) and dish_id not in known_ids and not d.dish(dish_id):
                blocked = ToolOutcome(
                    False, None, "unknown_dish",
                    f"Dish {dish_id} hasn't appeared in this conversation. Never guess ids: find the dish with "
                    "search_restaurants or get_menu, then use the id from that result.",
                )  # fmt: skip
            elif name == "place_order":
                decision = check_place_order(
                    args.get("confirmation_id"),
                    {k: PreviewRecord(**v) for k, v in ctx.previews.items()},
                    ctx.human,
                    current_cart_version=d.cart.version if d.cart else None,
                )
                if decision.allowed:
                    # The gate, not the model, decides the high-value acknowledgement.
                    args["acknowledge_high_value"] = decision.acknowledge_high_value
                else:
                    blocked = ToolOutcome(False, None, decision.code, decision.message)

            key = f"{name}:{json.dumps(args, sort_keys=True, default=str)}"
            if blocked is None and key in failed:
                blocked = ToolOutcome(
                    False, None, "repeated_failure",
                    "This exact call already failed in this turn. Change the arguments, try another step, or explain "
                    "the problem to the user.",
                )  # fmt: skip

            # The trace shows the arguments actually used, after the code's overrides.
            write({"type": "tool_call", "id": call_id, "name": name, "args": args})
            effective_calls.append({**call, "id": call_id, "args": args})
            if blocked is not None:
                outcome = blocked
            else:
                try:
                    outcome = await toolbox.call(name, args)
                except Exception:  # noqa: BLE001 - a broken tool must not end the conversation
                    log.exception("tool %s crashed", name)
                    if name == "place_order":
                        outcome = ToolOutcome(
                            False, None, "order_status_unknown",
                            "The order service didn't answer, so it's unknown whether the order went through. Don't "
                            "call place_order again: tell the user to check My orders in a moment.",
                        )  # fmt: skip
                    else:
                        outcome = ToolOutcome(
                            False, None, "tool_unavailable", f"{name} is temporarily unavailable. Tell the user, or try another step."
                        )

            if name == "preview_order" and outcome.error_code == "over_budget" and outcome.error_details:
                # Code, not the model, records what the user is being asked to approve.
                total, limit = outcome.error_details.get("total"), outcome.error_details.get("max_total")
                if isinstance(total, int):
                    ctx.offers.append(BudgetOffer(amount=total, human_turn=len(ctx.human)))
                    offers_changed = True
                    outcome = ToolOutcome(
                        False, None, "over_budget",
                        f"The total ₹{total} is above the user's budget of ₹{limit}. Ask exactly one yes/no question: "
                        f"'That comes to ₹{total}, over your ₹{limit} budget. Go ahead at ₹{total}? (yes/no)' and "
                        "offer to adjust the cart if they say no. Only an explicit yes in their next message raises "
                        "the budget to that amount; then call preview_order again.",
                        outcome.error_details,
                    )  # fmt: skip

            # ---- update the conversation state
            cart_changed = dl.observe(d, name, args, outcome.ok, outcome.data, outcome.error_code)
            if not outcome.ok:
                d.failures[-1]["key"] = key
                failed.add(key)
            if cart_changed and ctx.previews:
                ctx.previews = {}  # a preview of another cart can never be confirmed (the server revokes it too)
                previews_changed = True
            if name == "preview_order" and outcome.ok and outcome.data:
                # A new preview supersedes earlier ones (the server revokes them too).
                record = PreviewRecord(
                    confirmation_id=outcome.data["confirmation_id"],
                    human_turn=len(ctx.human),
                    total=outcome.data["cart"]["pricing"]["total"],
                    high_value=bool(outcome.data["requires_high_value_ack"]),
                    cart_version=outcome.data["cart"].get("cart_version"),
                )
                ctx.previews = {record.confirmation_id: record.__dict__}
                previews_changed = True
            ctx.refresh()

            for_llm = redact_for_llm(outcome.for_llm())
            if name == "search_restaurants" and outcome.ok and args.get("query") and not (outcome.data or {}).get("total_matches"):
                for_llm["app_note"] = (
                    f"No matches for query '{args['query']}'. `query` only matches dish and restaurant names: search again "
                    "without it, using the filters (min_spice, max_price, max_eta_minutes, cuisine) for the rest."
                )
            budget = ctx.constraints.budget
            if name == "add_to_cart" and outcome.ok and budget is not None and d.cart and d.cart.total > budget:
                for_llm["app_note"] = (
                    f"The cart total is now ₹{d.cart.total}, over the user's ₹{budget} budget. Tell them and suggest "
                    "a fix (a cheaper dish or a smaller quantity) before previewing."
                )

            write(
                {
                    "type": "tool_result",
                    "id": call_id,
                    "name": name,
                    "ok": outcome.ok,
                    "error": None if outcome.ok else {"code": outcome.error_code, "message": outcome.error_message},
                    "data": outcome.data,
                }
            )
            out.append(
                ToolMessage(
                    content=json.dumps(for_llm, ensure_ascii=False),
                    tool_call_id=call_id,
                    name=name,
                    status="success" if outcome.ok else "error",
                )
            )

        messages: list[Any] = list(out)
        if last.id and effective_calls != list(last.tool_calls):
            # Record what really ran (same message id, so add_messages replaces it). The saved
            # transcript and the model's own history then match the trace the user saw.
            messages.insert(0, last.model_copy(update={"tool_calls": effective_calls}))
        update: dict[str, Any] = {"messages": messages, "dialogue": _dialogue_dict(d)}
        if previews_changed:
            # Replace (not merge) so superseded previews can never be confirmed.
            update["previews"] = ctx.previews
        if offers_changed:
            update["budget_offers"] = [o.__dict__ for o in ctx.offers]
        return update

    def route(state: GenieState) -> str:
        last = state["messages"][-1]
        return "tools" if isinstance(last, AIMessage) and last.tool_calls else END

    g = StateGraph(GenieState)
    g.add_node("sync", sync)
    g.add_node("agent", agent)
    g.add_node("tools", tools)
    g.add_edge(START, "sync")
    g.add_edge("sync", "agent")
    g.add_conditional_edges("agent", route, {"tools": "tools", END: END})
    g.add_edge("tools", "agent")
    return g.compile()


AWAITING_CONFIRMATION_NOTE = (
    "The order has NOT been placed. Nothing is ordered until the user says yes in their next message. "
    "Show the preview (dishes, total, ETA, delivery address) and end with exactly one question: "
    "'Shall I place this order? (yes/no)'. Never say the order is placed, confirmed or on its way."
)


NO_STREAM_TAG = "genie_nostream"
_CLAIMS_PLACED = re.compile(
    r"\b(ordered|order (is |has been )?(placed|confirmed)|has been placed|is placed|on (its|the) way|is coming)\b", re.I
)


def _ensure_confirmation_question(response: AIMessage, messages: list[AnyMessage]) -> AIMessage:
    """Code-level backstop for the confirmation step: the reply must ask, and must not claim an order."""
    text = _text_of(response.content).strip()
    if text and "?" in text and not _CLAIMS_PLACED.search(text):
        return response
    summary = ""
    for m in reversed(messages):
        if isinstance(m, ToolMessage) and m.name == "preview_order":
            try:
                payload = json.loads(_text_of(m.content))
            except (ValueError, TypeError):
                break
            if isinstance(payload, dict) and payload.get("ok"):
                summary = str((payload.get("result") or {}).get("message", "")).split(" Show this")[0].strip()
            break
    fixed = (summary + "\n\n" if summary else "") + "Shall I place this order? (yes/no)"
    return AIMessage(content=fixed, id=response.id, response_metadata=response.response_metadata, usage_metadata=response.usage_metadata)


def _text_of(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(p.get("text", "") if isinstance(p, dict) else str(p) for p in content)
    return ""


def _awaiting_confirmation(messages: list[AnyMessage]) -> bool:
    """The latest tool results include a successful preview or a place_order refused for lack of a yes."""
    for m in reversed(messages):
        if not isinstance(m, ToolMessage):
            break
        try:
            payload = json.loads(_text_of(m.content))
        except (ValueError, TypeError):
            continue
        if not isinstance(payload, dict):
            continue
        if m.name == "preview_order" and payload.get("ok") is True:
            return True
        if m.name == "place_order" and (payload.get("error") or {}).get("code") == "confirmation_required":
            return True
    return False


def repair_history(messages: list[AnyMessage]) -> list[AnyMessage]:
    """Make a saved history valid again after an interrupted turn.

    A turn stopped mid-way can leave an assistant message whose tool calls never got results;
    LLM APIs reject such a history. Each missing result is filled in as an "interrupted" error, so
    the model knows the step may not have happened (the cart sync tells it what did).
    """
    answered = {m.tool_call_id for m in messages if isinstance(m, ToolMessage)}
    out: list[AnyMessage] = []
    for m in messages:
        out.append(m)
        if isinstance(m, AIMessage) and m.tool_calls:
            for call in m.tool_calls:
                if call.get("id") and call["id"] not in answered:
                    payload = {"ok": False, "error": {"code": "interrupted", "message": "The turn was stopped before this step finished."}}
                    out.append(ToolMessage(content=json.dumps(payload), tool_call_id=call["id"], name=call["name"], status="error"))
                    answered.add(call["id"])
    return out
