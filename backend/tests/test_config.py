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


def test_direct_url_is_used_for_migrations_only():
    pooled = "postgresql://u:p@ep-x-pooler.ap-southeast-1.aws.neon.tech/neondb?sslmode=require"
    direct = "postgresql://u:p@ep-x.ap-southeast-1.aws.neon.tech/neondb?sslmode=require&channel_binding=require"
    s = Settings(**{**BASE, "database_url": pooled, "database_url_unpooled": direct})
    assert "-pooler" in s.database_url and s.database_url.startswith("postgresql+asyncpg://")
    assert s.migration_database_url == "postgresql+asyncpg://u:p@ep-x.ap-southeast-1.aws.neon.tech/neondb?ssl=require"
    # Not set (or empty, as in .env.example): migrations use DATABASE_URL.
    assert Settings(**BASE, database_url_unpooled="").migration_database_url == BASE["database_url"]


def test_cors_origins_tolerate_dashboard_formatting():
    for raw in [
        "https://a.vercel.app,http://localhost:3000",
        ' https://a.vercel.app/ , http://localhost:3000 ',
        '["https://a.vercel.app", "http://localhost:3000"]',
        "'https://a.vercel.app','http://localhost:3000/'",
    ]:
        assert Settings(**BASE, cors_origins=raw).cors_origins == ["https://a.vercel.app", "http://localhost:3000"], raw
    # Host patterns for MCP keep their form ("localhost:*" is not a URL).
    assert Settings(**BASE, mcp_allowed_hosts="localhost:*, api.example.com").mcp_allowed_hosts == ["localhost:*", "api.example.com"]


def test_pasted_llm_settings_are_cleaned(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "  sk-test-123\n")
    monkeypatch.setenv("LLM_BASE_URL", "'https://api.openai.com/v1' ")
    monkeypatch.setenv("LLM_MODEL", '"gpt-5.4-mini"')
    s = Settings(database_url="postgresql://u:p@h/db")
    assert s.llm_api_key.get_secret_value() == "sk-test-123"
    assert s.llm_base_url == "https://api.openai.com/v1"
    assert s.llm_model == "gpt-5.4-mini"


def test_blank_llm_settings_fall_back_to_defaults(monkeypatch):
    monkeypatch.setenv("LLM_BASE_URL", " ")
    monkeypatch.setenv("LLM_API_KEY", "")
    s = Settings(database_url="postgresql://u:p@h/db")
    assert s.llm_base_url == Settings.model_fields["llm_base_url"].default
    assert s.llm_api_key is None
