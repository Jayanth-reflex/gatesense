# GateSense API image. Build context is the REPO ROOT (see docker-compose.yml)
# so the committed sample dataset can be baked in for seeding.
#   docker build -f apps/api/Dockerfile -t gatesense-api .
FROM ghcr.io/astral-sh/uv:python3.13-bookworm-slim AS base

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    PYTHONUNBUFFERED=1 \
    GATESENSE_SAMPLES_DIR=/app/data/samples

WORKDIR /app

# Install dependencies first (cached unless the lockfile changes).
COPY apps/api/pyproject.toml apps/api/uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project

# Application code + migrations + committed sample dataset.
COPY apps/api/src ./src
COPY apps/api/migrations ./migrations
COPY apps/api/alembic.ini ./alembic.ini
COPY data/samples ./data/samples
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev

ENV PATH="/app/.venv/bin:$PATH"

# Non-root runtime user.
RUN groupadd -r gatesense && useradd -r -g gatesense gatesense \
    && chown -R gatesense:gatesense /app
USER gatesense

EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=5s --retries=10 \
    CMD python -c "import urllib.request,sys; sys.exit(0) if urllib.request.urlopen('http://localhost:8000/healthz').status==200 else sys.exit(1)"

CMD ["uvicorn", "gatesense.main:app", "--host", "0.0.0.0", "--port", "8000"]
