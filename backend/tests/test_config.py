"""Deployment-facing configuration: managed Postgres URLs and platform hostnames."""

from app.core.config import Settings, normalize_database_url

BASE = {"database_url": "postgresql+asyncpg://u:p@localhost/db", "jwt_secret": "x" * 40}


def test_managed_postgres_urls_become_asyncpg_urls():
    neon = "postgresql://user:pw@ep-cool-1.ap-southeast-1.aws.neon.tech/neondb?sslmode=require&channel_binding=require"
    assert normalize_database_url(neon) == "postgresql+asyncpg://user:pw@ep-cool-1.ap-southeast-1.aws.neon.tech/neondb?ssl=require"
    assert normalize_database_url("postgres://u:p@h:5432/d") == "postgresql+asyncpg://u:p@h:5432/d"
    already = "postgresql+asyncpg://twiggy:twiggy@localhost:5434/twiggy"
    assert normalize_database_url(already) == already
    assert normalize_database_url("sqlite:///x.db") == "sqlite:///x.db"  # left alone
    assert Settings(**{**BASE, "database_url": neon}).database_url.startswith("postgresql+asyncpg://")


def test_render_hostname_is_allowed_for_mcp(monkeypatch):
    monkeypatch.setenv("RENDER_EXTERNAL_HOSTNAME", "twiggy-genie-api.onrender.com")
    monkeypatch.setenv("RENDER_EXTERNAL_URL", "https://twiggy-genie-api.onrender.com")
    s = Settings(**BASE, mcp_allowed_hosts="localhost,localhost:*")
    assert s.mcp_allowed_hosts == ["localhost", "localhost:*", "twiggy-genie-api.onrender.com", "twiggy-genie-api.onrender.com:*"]
    assert s.public_base_url == "https://twiggy-genie-api.onrender.com"
    # An explicit public URL wins, and "*" (check disabled) is left alone.
    assert Settings(**BASE, public_base_url="https://api.example.com").public_base_url == "https://api.example.com"
    assert Settings(**BASE, mcp_allowed_hosts="*").mcp_allowed_hosts == ["*"]


def test_without_render_nothing_is_added(monkeypatch):
    monkeypatch.delenv("RENDER_EXTERNAL_HOSTNAME", raising=False)
    monkeypatch.delenv("RENDER_EXTERNAL_URL", raising=False)
    s = Settings(**BASE, mcp_allowed_hosts="localhost")
    assert s.mcp_allowed_hosts == ["localhost"] and s.public_base_url == "http://localhost:8000"
