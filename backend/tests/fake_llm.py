"""A scripted chat model for agent tests: a policy function decides each response from
the message history, so tests can model both a well-behaved and a misbehaving LLM."""

import itertools
import json
from collections.abc import Callable
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult

Policy = Callable[[list[BaseMessage]], AIMessage]
_ids = itertools.count()


class ScriptedLLM(BaseChatModel):
    policy: Any
    bound_tools: list = []
    seen: list = []  # every message list the model was called with

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools, **kwargs):  # noqa: ANN001
        self.bound_tools = list(tools)
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:  # noqa: ANN001
        messages = list(messages)
        if len(messages) > 1 and isinstance(messages[-1], SystemMessage) and str(messages[-1].content).startswith("## App state"):
            # The agent sends the App state brief last. Policies see it right after the system prompt
            # (messages[1]), so messages[-1] stays the latest user message or tool result.
            messages.insert(1, messages.pop())
        self.seen.append(messages)
        msg = self.policy(list(messages))
        msg.usage_metadata = {"input_tokens": 100, "output_tokens": 20, "total_tokens": 120}
        return ChatResult(generations=[ChatGeneration(message=msg)])


def call(name: str, **args) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": f"call_{next(_ids)}"}])


def say(text: str) -> AIMessage:
    return AIMessage(content=text)


def last_human(messages: list[BaseMessage]) -> str:
    return next(str(m.content) for m in reversed(messages) if isinstance(m, HumanMessage))


def tool_results(messages: list[BaseMessage], name: str) -> list[dict]:
    return [json.loads(m.content) for m in messages if isinstance(m, ToolMessage) and m.name == name]


def last_result(messages: list[BaseMessage], name: str) -> dict | None:
    found = tool_results(messages, name)
    return found[-1] if found else None
