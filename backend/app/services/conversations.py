"""Genie conversations. Every query is scoped to the authenticated user."""

import json
import uuid

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, ToolMessage, messages_from_dict, messages_to_dict
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFound
from app.db.models import Conversation, User


async def create(session: AsyncSession, user: User, title: str | None = None) -> Conversation:
    conv = Conversation(user_id=user.id, title=(title or "New conversation")[:120])
    session.add(conv)
    await session.commit()
    await session.refresh(conv)
    return conv


async def list_for(session: AsyncSession, user: User, limit: int = 50) -> list[Conversation]:
    rows = await session.scalars(
        select(Conversation)
        .where(Conversation.user_id == user.id)
        .order_by(Conversation.updated_at.desc())
        .limit(limit)
    )
    return list(rows)


async def get(session: AsyncSession, user: User, conversation_id: uuid.UUID, *, lock: bool = False) -> Conversation:
    stmt = (
        select(Conversation)
        .where(Conversation.id == conversation_id, Conversation.user_id == user.id)
        .execution_options(populate_existing=True)
    )
    if lock:
        stmt = stmt.with_for_update()
    conv = await session.scalar(stmt)
    if conv is None:
        raise NotFound("Conversation not found", code="conversation_not_found")
    return conv


async def delete(session: AsyncSession, user: User, conversation_id: uuid.UUID) -> None:
    conv = await get(session, user, conversation_id)
    await session.delete(conv)
    await session.commit()


def load_messages(conv: Conversation) -> list[AnyMessage]:
    return messages_from_dict(conv.messages or [])


async def save_turn(
    session: AsyncSession, conv: Conversation, messages: list[AnyMessage], guard_state: dict, usage: dict | None = None
) -> None:
    """Persist the messages and the agent's guard state (shown previews, accepted budget offers)."""
    conv.messages = messages_to_dict(messages)
    state = dict(conv.state or {})
    state.update(guard_state)
    if usage:
        totals = state.get("usage", {})
        state["usage"] = {k: totals.get(k, 0) + v for k, v in usage.items()}
    conv.state = state
    if conv.title == "New conversation":
        first = next((m for m in messages if isinstance(m, HumanMessage)), None)
        if first is not None:
            text = str(first.content).strip().replace("\n", " ")
            conv.title = (text[:57] + "...") if len(text) > 60 else text or conv.title
    await session.commit()


def transcript(conv: Conversation) -> list[dict]:
    """The conversation as the UI shows it: user/assistant text, plus tool activity."""
    out: list[dict] = []
    for m in load_messages(conv):
        if isinstance(m, HumanMessage):
            out.append({"role": "user", "content": str(m.content)})
        elif isinstance(m, AIMessage):
            if m.content:
                out.append({"role": "assistant", "content": m.content if isinstance(m.content, str) else str(m.content)})
            for tc in m.tool_calls:
                out.append({"role": "tool_call", "id": tc.get("id"), "name": tc["name"], "args": tc.get("args", {})})
        elif isinstance(m, ToolMessage):
            try:
                payload = json.loads(m.content) if isinstance(m.content, str) else {}
            except ValueError:
                payload = {}
            out.append(
                {
                    "role": "tool_result",
                    "id": m.tool_call_id,
                    "name": m.name,
                    "ok": m.status != "error",
                    "data": payload.get("result"),  # redacted copy (no untrusted descriptions)
                    "error": payload.get("error"),
                }
            )
    return out
