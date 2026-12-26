"""Environment-based configuration. No credentials are hardcoded here."""

import os
from functools import lru_cache
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from pathlib import Path
from typing import Annotated

from pydantic import Field, SecretStr, field_validator, ValidationInfo
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=BACKEND_DIR / ".env", extra="ignore")

    database_url: str
    # Neon (and similar) hand out a pooled URL (DATABASE_URL) and a direct one. The direct URL,
    # when set, is used for migrations and the catalogue seed; the app itself uses DATABASE_URL.
    database_url_unpooled: str | None = None
    test_database_url: str | None = None

    dataset_dir: Path = BACKEND_DIR.parent / "data" / "raw"

    # ETA = prep_minutes + travel time. Travel time uses haversine distance at this speed.
    delivery_speed_kmh: float = Field(default=25.0, gt=0)

    # --- commerce -----------------------------------------------------------------
    # The dataset's is_open flag is authoritative. When true, open_hours (Asia/Kolkata)
    # is enforced as well. Off by default so results don't depend on the time of day.
    enforce_open_hours: bool = False
    timezone: str = "Asia/Kolkata"
    # Fees are not part of the dataset; both default to 0 so totals equal dish prices.
    delivery_fee: int = Field(default=0, ge=0)
    tax_rate: float = Field(default=0.0, ge=0, le=1)
    # Orders above this total need a second, explicit acknowledgement.
    high_value_threshold: int = Field(default=2000, gt=0)
    confirmation_ttl_minutes: int = Field(default=10, gt=0)
    # Order-status simulator: 1.0 = real time; 60 = one simulated minute per second.
    sim_time_scale: float = Field(default=1.0, gt=0)
    # Live order tracking (GET /api/orders/{id}/events): how often the stream re-checks the
    # order, and the longest a stream stays open.
    order_events_interval_seconds: float = Field(default=2.0, gt=0)
    order_events_max_seconds: int = Field(default=3 * 60 * 60, gt=0)

    # --- auth -------------------------------------------------------------------
    # Required; at least 32 characters. Generate with:
    #   python -c "import secrets; print(secrets.token_urlsafe(48))"
    jwt_secret: SecretStr = Field(min_length=32)
    jwt_issuer: str = "twiggy-genie"
    jwt_audience: str = "twiggy-api"
    # Users paste this token into MCP clients, so it lasts longer than a typical web session.
    access_token_ttl_minutes: int = Field(default=24 * 60, gt=0)

    # --- evaluation token endpoint (POST /api/eval/token) -----------------------
    # Off by default: the endpoint returns 404 unless this is true.
    eval_mode: bool = False
    # When set, callers must send it as the X-Eval-Key header.
    eval_api_key: SecretStr | None = None
    eval_token_ttl_minutes: int = Field(default=6 * 60, gt=0)
    # Per client IP, per minute.
    eval_rate_limit_per_minute: int = Field(default=60, gt=0)
    # Genie messages per user per minute: caps LLM spend if a token leaks or a client loops.
    chat_rate_limit_per_minute: int = Field(default=20, gt=0)

    # --- LLM / Genie agent -----------------------------------------------------------
    # Any OpenAI-compatible endpoint; OpenRouter by default.
    llm_base_url: str = "https://openrouter.ai/api/v1"
    llm_api_key: SecretStr | None = None
    llm_model: str = "anthropic/claude-sonnet-5.5"
    llm_temperature: float = Field(default=0.2, ge=0, le=2)
    llm_max_tokens: int = Field(default=1500, gt=0)
    llm_timeout_seconds: float = Field(default=60, gt=0)
    # Max LLM<->tool round trips in one user turn (stops runaway loops).
    agent_max_steps: int = Field(default=12, gt=0, le=50)
    # MCP endpoint the agent uses. Empty = this same app, in-process over the real
    # Streamable HTTP protocol (no network hop). Set a URL to go over the network instead.
    agent_mcp_url: str | None = None

    # --- HTTP -------------------------------------------------------------------
    cors_origins: Annotated[list[str], NoDecode] = ["http://localhost:3000"]
    # Public URL of this backend (used as the token issuer in MCP auth metadata).
    public_base_url: str = "http://localhost:8000"

    # --- MCP (/mcp) ---------------------------------------------------------------
    # DNS-rebinding protection: Host headers the MCP endpoint accepts. "host:*" allows any port
    # but does NOT match a bare "host", so list both forms. In production add the public
    # hostname (e.g. "api.example.com"). "*" disables the check (bearer auth still applies).
    mcp_allowed_hosts: Annotated[list[str], NoDecode] = [
        "localhost", "localhost:*", "127.0.0.1", "127.0.0.1:*", "[::1]:*",
    ]
    # Browser Origins allowed to call /mcp. Desktop clients (Claude Desktop, Cursor) send none.
    mcp_allowed_origins: Annotated[list[str], NoDecode] = ["http://localhost:*", "http://127.0.0.1:*"]

    @field_validator("database_url", "database_url_unpooled", "test_database_url", mode="before")
    @classmethod
    def _asyncpg_url(cls, v: object) -> object:
        if v == "":
            return None
        return normalize_database_url(v) if isinstance(v, str) else v

    @property
    def migration_database_url(self) -> str:
        """Direct connection for schema changes and bulk seeding (falls back to DATABASE_URL)."""
        return self.database_url_unpooled or self.database_url

    @field_validator("mcp_allowed_hosts", mode="after")
    @classmethod
    def _add_platform_host(cls, v: list[str]) -> list[str]:
        # Render sets RENDER_EXTERNAL_HOSTNAME (e.g. twiggy-genie-api.onrender.com) on every service.
        host = os.environ.get("RENDER_EXTERNAL_HOSTNAME")
        if host and "*" not in v:
            v = [*v, *(h for h in (host, f"{host}:*") if h not in v)]
        return v

    @field_validator("public_base_url", mode="after")
    @classmethod
    def _platform_base_url(cls, v: str) -> str:
        # Render sets RENDER_EXTERNAL_URL (https://<service>.onrender.com) on every service.
        return os.environ.get("RENDER_EXTERNAL_URL") or v if v == "http://localhost:8000" else v

    @field_validator("dataset_dir")
    @classmethod
    def _resolve_dataset_dir(cls, v: Path) -> Path:
        # Relative paths are relative to backend/, not to the current working directory.
        return v if v.is_absolute() else (BACKEND_DIR / v).resolve()

    @field_validator("cors_origins", "mcp_allowed_hosts", "mcp_allowed_origins", mode="before")
    @classmethod
    def _split_origins(cls, v: object) -> object:
        # Accept a comma-separated env value: CORS_ORIGINS=https://a.app,https://b.app
        # Forgiving about what people paste into dashboards: a JSON-style list, quotes, spaces
        # and a trailing slash are removed (a browser's Origin header never has one).
        if isinstance(v, str):
            v = v.strip().removeprefix("[").removesuffix("]").split(",")
        if isinstance(v, list):
            cleaned = [str(o).strip().strip("'\"").strip() for o in v]
            return [o.rstrip("/") if o.startswith("http") else o for o in cleaned if o]
        return v

    @field_validator("eval_api_key", "llm_api_key", "agent_mcp_url", "llm_base_url", "llm_model", mode="before")
    @classmethod
    def _empty_key_is_none(cls, v: object, info: ValidationInfo) -> object:
        # Values pasted into a dashboard often carry a trailing newline, spaces or quotes. In an
        # API key that makes an illegal HTTP header, which surfaces only as "Connection error".
        if isinstance(v, str):
            v = v.strip().strip("'\"").strip()
        if v == "":
            return cls.model_fields[info.field_name].default  # blank: the default (None for keys)
        return v


def normalize_database_url(url: str) -> str:
    """Accept the URLs managed providers hand out (Neon, Render, Heroku-style):
    postgres:// or postgresql:// -> postgresql+asyncpg://, and libpq's sslmode -> asyncpg's ssl.
    channel_binding (libpq only) is dropped; TLS is still required when sslmode asked for it."""
    parts = urlsplit(url)
    scheme = parts.scheme
    if scheme in ("postgres", "postgresql"):
        scheme = "postgresql+asyncpg"
    if scheme != "postgresql+asyncpg":
        return url
    query = []
    for k, val in parse_qsl(parts.query, keep_blank_values=True):
        if k == "sslmode":
            query.append(("ssl", val))
        elif k != "channel_binding":
            query.append((k, val))
    return urlunsplit((scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
