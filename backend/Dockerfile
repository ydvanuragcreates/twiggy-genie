# Twiggy backend: FastAPI REST API + remote MCP server (/mcp) + Genie agent.
# Build from the repository root (the image needs data/raw for seeding):
#   docker build -f backend/Dockerfile -t twiggy-backend .
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.9.7 /uv /bin/uv

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_CACHE_DIR=/tmp/uv-cache

# An unprivileged user owns everything from the start (no slow recursive chown later).
RUN useradd --create-home --uid 10001 twiggy \
    && mkdir -p /app/backend /app/data \
    && chown twiggy:twiggy /app /app/backend /app/data
USER twiggy
WORKDIR /app/backend

# Dependencies first, so code changes don't reinstall them.
COPY --chown=twiggy:twiggy backend/pyproject.toml backend/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project && rm -rf /tmp/uv-cache

COPY --chown=twiggy:twiggy backend/alembic.ini ./
COPY --chown=twiggy:twiggy backend/migrations ./migrations
COPY --chown=twiggy:twiggy backend/app ./app
COPY --chown=twiggy:twiggy backend/scripts ./scripts
COPY --chown=twiggy:twiggy data/raw /app/data/raw

ENV PATH="/app/backend/.venv/bin:$PATH" \
    DATASET_DIR=/app/data/raw \
    PORT=8000

EXPOSE 8000

# On every start: apply migrations, then upsert the catalogue (idempotent), then serve.
# --proxy-headers: the platform terminates TLS in front of the container.
CMD ["sh", "-c", "alembic upgrade head && python -m scripts.seed && exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT} --proxy-headers --forwarded-allow-ips='*'"]
