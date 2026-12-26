"""FastAPI application factory.

Run locally (from backend/):  uv run uvicorn app.main:app --reload
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.agent.llm import LlmFactory, openrouter_factory
from app.api.routes import auth, cart, catalogue, chat, eval, me, orders
from app.core.config import Settings, get_settings
from app.core.errors import AppError, AuthenticationFailed, RateLimited
from app.core.ratelimit import SlidingWindowLimiter
from app.db.session import get_sessionmaker
from app.mcp.server import SessionFactory, build_mcp_server, transport_security


def _error(status: int, code: str, message: str, details: dict | None = None, headers=None):
    body = {"error": {"code": code, "message": message, "details": details or {}}}
    return JSONResponse(status_code=status, content=body, headers=headers)


def create_app(
    settings: Settings | None = None,
    session_factory: SessionFactory | None = None,
    llm_factory: LlmFactory | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    session_factory = session_factory or get_sessionmaker()
    mcp = build_mcp_server(settings, session_factory)
    mcp_app = mcp.streamable_http_app(
        streamable_http_path="/mcp",
        # Stateless: every request stands alone, so any backend instance can serve it
        # and restarts lose nothing. None of our tools needs a server-side session.
        stateless_http=True,
        transport_security=transport_security(settings),
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        # A mounted sub-app's lifespan does not run on its own; start the MCP session manager here.
        async with mcp.session_manager.run():
            yield

    app = FastAPI(
        title="Twiggy Genie API",
        version="0.1.0",
        description="Commerce backend for Twiggy Genie. The MCP server is mounted at /mcp.",
        lifespan=lifespan,
    )
    app.state.mcp = mcp
    app.state.session_factory = session_factory
    app.state.llm_factory = llm_factory or openrouter_factory(settings)
    app.state.eval_limiter = SlidingWindowLimiter(settings.eval_rate_limit_per_minute)
    app.state.chat_limiter = SlidingWindowLimiter(settings.chat_rate_limit_per_minute)

    # Origins are public; logging them makes a CORS misconfiguration visible in the platform's logs.
    print(f"CORS allowed origins: {settings.cors_origins}", flush=True)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,  # bearer tokens, not cookies
        allow_methods=["*"],
        allow_headers=["Authorization", "Content-Type", "X-Eval-Key", "Mcp-Session-Id", "Mcp-Protocol-Version", "Last-Event-ID"],
        expose_headers=["Mcp-Session-Id", "WWW-Authenticate"],
    )

    @app.exception_handler(AppError)
    async def _app_error(_: Request, exc: AppError):
        headers = None
        if isinstance(exc, AuthenticationFailed):
            headers = {"WWW-Authenticate": "Bearer"}
        elif isinstance(exc, RateLimited):
            headers = {"Retry-After": str(exc.details.get("retry_after_seconds", 60))}
        return _error(exc.http_status, exc.code, exc.message, exc.details, headers)

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_: Request, exc: RequestValidationError):
        # Report field paths and messages only, never echo the input values back (passwords).
        errors = [
            {"loc": [str(p) for p in e["loc"]], "msg": e["msg"], "type": e["type"]}
            for e in exc.errors()
        ]
        return _error(422, "validation_failed", "Request validation failed", {"errors": errors})

    @app.get("/health", tags=["meta"])
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    app.include_router(auth.router)
    app.include_router(me.router)
    app.include_router(catalogue.router)
    app.include_router(cart.router)
    app.include_router(orders.router)
    app.include_router(chat.router)
    app.include_router(eval.router)
    # Mounted last at the root so its single route is exactly /mcp (no /mcp/ redirect);
    # every FastAPI route above takes precedence.
    app.mount("/", mcp_app)
    return app


app = create_app()
