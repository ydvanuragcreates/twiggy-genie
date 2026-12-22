"""Test fixtures.

Tests run against TEST_DATABASE_URL (never the dev database). Once per session the
schema is rebuilt from the Alembic migrations (so migrations themselves are tested)
and the real dataset is seeded. Each test then runs inside a transaction that is
rolled back, so tests cannot affect one another.
"""

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
import httpx2
import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession, create_async_engine

from app.core.config import BACKEND_DIR, Settings, get_settings
from app.db.session import get_session
from app.main import create_app
from app.seed.catalogue import seed_catalogue


def _test_db_url() -> str:
    url = get_settings().test_database_url
    if not url:
        pytest.exit("TEST_DATABASE_URL is not set (see backend/.env.example)", returncode=2)
    if url == get_settings().database_url:
        pytest.exit("TEST_DATABASE_URL must differ from DATABASE_URL", returncode=2)
    return url


def _alembic_config(connection) -> Config:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    cfg.attributes["connection"] = connection
    cfg.attributes["database_url"] = _test_db_url()
    return cfg


@pytest_asyncio.fixture(scope="session")
async def engine() -> AsyncIterator[AsyncEngine]:
    eng = create_async_engine(_test_db_url())
    async with eng.begin() as conn:
        await conn.execute(text("DROP SCHEMA public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(lambda c: command.upgrade(_alembic_config(c), "head"))
    async with AsyncSession(eng) as s, s.begin():
        await seed_catalogue(s, get_settings().dataset_dir)
    yield eng
    await eng.dispose()


@pytest_asyncio.fixture
async def connection(engine: AsyncEngine) -> AsyncIterator[AsyncConnection]:
    async with engine.connect() as conn:
        trans = await conn.begin()
        yield conn
        await trans.rollback()


@pytest_asyncio.fixture
async def session(connection: AsyncConnection) -> AsyncIterator[AsyncSession]:
    """Session bound to the per-test transaction; commits become savepoints."""
    async with AsyncSession(
        bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False
    ) as s:
        yield s


@pytest.fixture
def settings() -> Settings:
    """Real settings with test-friendly overrides. Tests may mutate their own copy."""
    return get_settings().model_copy(
        update={"eval_mode": True, "eval_api_key": None, "eval_rate_limit_per_minute": 1000}
    )


@pytest.fixture
def app(settings: Settings, session: AsyncSession):
    @asynccontextmanager
    async def shared_session():
        # MCP tools open sessions through a factory; in tests they share the
        # per-test transaction (and are rolled back with it).
        yield session

    application = create_app(settings, session_factory=shared_session)
    application.dependency_overrides[get_settings] = lambda: settings

    async def _session():
        yield session

    application.dependency_overrides[get_session] = _session
    return application


@pytest_asyncio.fixture
async def client(app) -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        yield c


async def signup(client: httpx.AsyncClient, **profile) -> tuple[str, dict]:
    """Helper: create a user, return (token, user json)."""
    body = {"email": f"{uuid.uuid4().hex[:12]}@example.com", "password": "correct-horse-1"}
    if profile:
        body["profile"] = profile
    r = await client.post("/api/auth/signup", json=body)
    assert r.status_code == 201, r.text
    return r.json()["access_token"], r.json()["user"]


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@asynccontextmanager
async def mcp_server(app):
    """Run the MCP session manager, as FastAPI's lifespan does in production.

    Used inside the test body (not as a fixture): its task group must be entered and
    exited in the same task, and pytest-asyncio runs fixture teardown in another task.
    It can run once per app, so open every client a test needs inside one block.
    """
    async with app.state.mcp.session_manager.run():
        yield


@asynccontextmanager
async def mcp_connect(app, token: str | None, mode: str = "auto") -> AsyncIterator[Client]:
    """A real MCP client speaking Streamable HTTP to /mcp over an in-process ASGI transport."""
    headers = auth(token) if token else {}
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), base_url="http://localhost", headers=headers, timeout=30
    ) as http:
        async with Client(streamable_http_client("http://localhost/mcp", http_client=http), mode=mode) as client:
            yield client
