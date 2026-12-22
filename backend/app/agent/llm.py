"""LLM construction. The provider is any OpenAI-compatible API, OpenRouter by default."""

from collections.abc import Callable

from langchain_core.language_models import BaseChatModel
from langchain_openai import ChatOpenAI

from app.core.config import Settings
from app.core.errors import AppError

LlmFactory = Callable[[], BaseChatModel]


class LlmNotConfigured(AppError):
    code = "llm_not_configured"
    http_status = 503


def openrouter_factory(settings: Settings) -> LlmFactory:
    def make() -> BaseChatModel:
        if settings.llm_api_key is None:
            raise LlmNotConfigured("The assistant is not configured (LLM_API_KEY is missing).")
        return ChatOpenAI(
            model=settings.llm_model,
            base_url=settings.llm_base_url,
            api_key=settings.llm_api_key.get_secret_value(),
            temperature=settings.llm_temperature,
            max_completion_tokens=settings.llm_max_tokens,
            timeout=settings.llm_timeout_seconds,
            max_retries=2,
            streaming=True,
            stream_usage=True,  # token usage on the final chunk, for cost reporting
            default_headers={"X-Title": "Twiggy Genie", "HTTP-Referer": settings.public_base_url},
        )

    return make
