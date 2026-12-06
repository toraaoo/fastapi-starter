FROM python:3.13-slim AS builder

COPY --from=ghcr.io/astral-sh/uv:0.13.13 /uv /bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/app/.venv

WORKDIR /app

COPY pyproject.toml uv.lock ./

RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project

# src layout: the packages are importable only once the project is installed.
# Editable, so the .pth points at /app/src, which the runner stage copies in.
COPY src ./src

RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev


FROM python:3.13-slim AS runner

WORKDIR /app

ENV VIRTUAL_ENV=/app/.venv \
    PATH="/app/.venv/bin:$PATH"

COPY --from=builder ${VIRTUAL_ENV} ${VIRTUAL_ENV}

COPY . .

EXPOSE 8000

# Two worker processes. `fastapi run` passes no worker count, so uvicorn reads
# this. Each worker has its own database pool
# (DATABASE_POOL_SIZE + DATABASE_MAX_OVERFLOW, 10 + 20 by default), so two
# workers can hold 60 of Postgres' 100 connections; the API warns at startup if
# the settings stop fitting (src/app/core/database/pool_budget.py). Set
# WEB_CONCURRENCY=1 on an environment to go back to a single worker.
ENV WEB_CONCURRENCY=2

# Assumes the API is only reachable through a reverse proxy that replaces
# client-sent X-Forwarded-For. Trusting it gives rate limiting (and logs) the
# real client IP instead of the proxy's, which every user would otherwise share.
CMD ["fastapi", "run", "-e", "main:app", "--forwarded-allow-ips", "*"]
