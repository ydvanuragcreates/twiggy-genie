"""Genie chat: conversations and a streaming (SSE) message endpoint."""

import json
import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, ConfigDict, Field

from app.agent.runner import run_turn
from app.api.deps import CurrentUser, SessionDep, SettingsDep, bearer_scheme
from app.services import conversations

router = APIRouter(prefix="/api/conversations", tags=["genie"])


class ConversationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    created_at: datetime
    updated_at: datetime


class ConversationDetail(ConversationOut):
    messages: list[dict]


class NewConversation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str | None = Field(default=None, max_length=120)


class SendMessage(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    content: str = Field(min_length=1, max_length=2000)


@router.get("", response_model=list[ConversationOut])
async def list_conversations(user: CurrentUser, session: SessionDep) -> list[ConversationOut]:
    return [ConversationOut.model_validate(c) for c in await conversations.list_for(session, user)]


@router.post("", response_model=ConversationOut, status_code=status.HTTP_201_CREATED)
async def create_conversation(body: NewConversation, user: CurrentUser, session: SessionDep) -> ConversationOut:
    return ConversationOut.model_validate(await conversations.create(session, user, body.title))


@router.get("/{conversation_id}", response_model=ConversationDetail)
async def get_conversation(conversation_id: uuid.UUID, user: CurrentUser, session: SessionDep) -> ConversationDetail:
    conv = await conversations.get(session, user, conversation_id)
    return ConversationDetail(**ConversationOut.model_validate(conv).model_dump(), messages=conversations.transcript(conv))


@router.delete("/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_conversation(conversation_id: uuid.UUID, user: CurrentUser, session: SessionDep) -> None:
    await conversations.delete(session, user, conversation_id)


def _sse(event: dict) -> str:
    return f"event: {event['type']}\ndata: {json.dumps(event, ensure_ascii=False, default=str)}\n\n"


@router.post("/{conversation_id}/messages")
async def send_message(
    conversation_id: uuid.UUID,
    body: SendMessage,
    request: Request,
    user: CurrentUser,
    session: SessionDep,
    settings: SettingsDep,
    creds: Annotated[HTTPAuthorizationCredentials, Depends(bearer_scheme)],
) -> StreamingResponse:
    """Send a message to Genie. The reply streams back as Server-Sent Events."""
    await conversations.get(session, user, conversation_id)  # ownership check before streaming starts
    request.app.state.chat_limiter.hit(str(user.id))

    async def stream():
        async for event in run_turn(
            app=request.app,
            settings=settings,
            session_factory=request.app.state.session_factory,
            llm_factory=request.app.state.llm_factory,
            user_id=user.id,
            token=creds.credentials,  # same bearer token: the agent acts with the user's own rights
            conversation_id=conversation_id,
            text=body.content,
        ):
            yield _sse(event)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
