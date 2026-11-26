# Multi-stage production Dockerfile for MaaS Gateway (Python 3.10 + uv)
FROM ghcr.io/astral-sh/uv:python3.10-bookworm-slim AS builder

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

WORKDIR /app

COPY pyproject.toml uv.lock README.md* ./
RUN uv sync --frozen --no-dev --extra postgres --extra redis --no-install-project

COPY src ./src
COPY migrations ./migrations
COPY alembic.ini ./alembic.ini
COPY config ./config
RUN uv sync --frozen --no-dev --extra postgres --extra redis

FROM python:3.10-slim-bookworm AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH"

RUN groupadd --system maas && useradd --system --gid maas --create-home maas

WORKDIR /app

COPY --from=builder --chown=maas:maas /app/.venv /app/.venv
COPY --from=builder --chown=maas:maas /app/src /app/src
COPY --from=builder --chown=maas:maas /app/migrations /app/migrations
COPY --from=builder --chown=maas:maas /app/alembic.ini /app/alembic.ini
COPY --from=builder --chown=maas:maas /app/config /app/config

USER maas

EXPOSE 8080

HEALTHCHECK --interval=15s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=3)" || exit 1

CMD ["sh", "-c", "alembic upgrade head && exec uvicorn maas_gateway.main:create_app --factory --host 0.0.0.0 --port 8080"]
