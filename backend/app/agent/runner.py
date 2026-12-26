"""Runs one user turn of a Genie conversation and yields UI events.

Event types (each is a dict with "type"):
  token        {"text"}                        streamed assistant text
  tool_call    {"id", "name", "args"}          the agent is calling an MCP tool
  tool_result  {"id", "name", "ok", "error", "data"}  full structured result (for cards/cart)
  done         {"usage": {...}, "tool_calls": n}
  error        {"code", "message"}
"""

import asyncio
import logging
import uuid
from collections import defaultdict
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager
from typing import Any

from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.graph import GUARD_STATE_KEYS, NO_STREAM_TAG, build_graph, repair_history
from app.agent.llm import LlmFactory
from app.agent.prompts import build_system_prompt
from app.services.favourites import describe_usuals, usual_orders
from app.agent.toolbox import connect_toolbox
from app.core.config import Settings
from app.core.errors import AppError
from app.services import conversations
from app.services.profiles import load_user

log = logging.getLogger("twiggy.agent")

# One turn at a time per conversation (per process). Concurrent sends get an error event.
_locks: defaultdict[uuid.UUID, asyncio.Lock] = defaultdict(asyncio.Lock)


def _text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):  # some providers stream content parts
        return "".join(p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text")
    return ""


def _has(exc: BaseException, kinds: tuple[type[BaseException], ...]) -> bool:
    """Is exc one of kinds, or an exception group (e.g. from the MCP client's task group) holding one?"""
    if isinstance(exc, kinds):
        return True
    return isinstance(exc, BaseExceptionGroup) and any(_has(e, kinds) for e in exc.exceptions)


def _usage(messages: list) -> dict[str, int]:
    totals = {"input_tokens": 0, "cached_input_tokens": 0, "output_tokens": 0, "llm_calls": 0}
    for m in messages:
        if isinstance(m, AIMessage):
            totals["llm_calls"] += 1
            if m.usage_metadata:
                totals["input_tokens"] += m.usage_metadata.get("input_tokens", 0)
                totals["output_tokens"] += m.usage_metadata.get("output_tokens", 0)
                details = m.usage_metadata.get("input_token_details") or {}
                totals["cached_input_tokens"] += details.get("cache_read", 0) or 0  # part of input_tokens
    return totals


async def run_turn(
    *,
    app: Any,
    settings: Settings,
    session_factory: Callable[[], AbstractAsyncContextManager[AsyncSession]],
    llm_factory: LlmFactory,
    user_id: uuid.UUID,
    token: str,
    conversation_id: uuid.UUID,
    text: str,
) -> AsyncIterator[dict]:
    lock = _locks[conversation_id]
    if lock.locked():
        yield {"type": "error", "code": "turn_in_progress", "message": "Genie is still answering the previous message."}
        return

    async with lock, session_factory() as session:
        user = await load_user(session, user_id)
        conv = await conversations.get(session, user, conversation_id)
        history = repair_history(conversations.load_messages(conv))  # valid even after an interrupted turn
        saved = conv.state or {}
        guard = {key: saved.get(key, default()) for key, default in GUARD_STATE_KEYS.items()}
        human = HumanMessage(content=text)

        try:
            llm = llm_factory()
        except AppError as e:
            yield {"type": "error", "code": e.code, "message": e.message}
            return

        final: dict | None = None
        latest: dict | None = None  # the last complete state seen, saved if the turn is interrupted
        try:
            async with connect_toolbox(token=token, app=app, url=settings.agent_mcp_url) as toolbox:
                usual = await usual_orders(session, settings, user)
                prompt = build_system_prompt(user, settings.timezone, describe_usuals(usual))
                graph = build_graph(
                    llm,
                    toolbox,
                    prompt,
                    settings.agent_max_steps,
                    diet_known=user.profile.diet is not None,
                    known_dish_ids={i.dish_id for u in usual for i in u.items},
                    profile_budget=user.profile.default_budget,
                )
                state_in = {"messages": [*history, human], **guard, "steps": 0}
                async for mode, chunk in graph.astream(
                    state_in,
                    stream_mode=["messages", "custom", "values"],
                    config={"recursion_limit": settings.agent_max_steps * 2 + 5},
                ):
                    if mode == "messages":
                        msg, meta = chunk
                        if (
                            meta.get("langgraph_node") == "agent"
                            and NO_STREAM_TAG not in (meta.get("tags") or [])
                            and isinstance(msg, AIMessageChunk | AIMessage)
                        ):
                            piece = _text(msg.content)
                            if piece:
                                yield {"type": "token", "text": piece}
                    elif mode == "custom":
                        yield chunk
                    elif mode == "values":
                        final = latest = chunk
        except BaseException as exc:  # noqa: BLE001 - sorted out below
            if _has(exc, (asyncio.CancelledError, GeneratorExit)):
                # The user stopped the reply (or the connection dropped). Keep what already happened
                # (tool calls may have changed the cart) and mark it, so the next turn re-checks.
                partial = latest["messages"] if latest else [*history, human]
                state = {key: (latest or {}).get(key, guard[key]) for key in GUARD_STATE_KEYS}
                state["dialogue"] = {**(state.get("dialogue") or {}), "interrupted": True}
                try:
                    await asyncio.shield(conversations.save_turn(session, conv, repair_history(partial), state))
                except Exception:  # noqa: BLE001 - nothing more can be done for a dropped connection
                    log.warning("could not save interrupted turn (conversation %s)", conversation_id, exc_info=True)
                if _has(exc, (asyncio.CancelledError,)):
                    raise asyncio.CancelledError from exc
                return  # closed by the consumer (GeneratorExit): just finish
            if not isinstance(exc, Exception):
                raise
            log.exception("Genie turn failed (conversation %s)", conversation_id)
            apology = AIMessage(content="Sorry, something went wrong on my side. Please try again.")
            await conversations.save_turn(session, conv, [*history, human, apology], guard)
            yield {"type": "error", "code": "agent_failed", "message": apology.content}
            return

        assert final is not None
        new_messages = final["messages"][len(history) :]
        usage = _usage(new_messages)
        tool_calls = sum(len(m.tool_calls) for m in new_messages if isinstance(m, AIMessage))
        guard_out = {key: final.get(key, guard[key]) for key in GUARD_STATE_KEYS}
        guard_out["dialogue"] = {**(guard_out.get("dialogue") or {}), "interrupted": False}
        await conversations.save_turn(session, conv, final["messages"], guard_out, usage | {"tool_calls": tool_calls})
        yield {"type": "done", "usage": usage, "tool_calls": tool_calls, "conversation_id": str(conversation_id)}
