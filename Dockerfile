# ---- build stage: resolve dependencies with Poetry -------------------------
FROM python:3.12-slim AS builder

ENV POETRY_VERSION=2.4.1 \
    POETRY_VIRTUALENVS_IN_PROJECT=true \
    POETRY_NO_INTERACTION=1 \
    PIP_NO_CACHE_DIR=1

RUN pip install "poetry==${POETRY_VERSION}"

# Build in /app, the same path as the runtime stage: the venv's scripts (uvicorn...) have an
# absolute shebang (#!/app/.venv/bin/python) that must still exist once copied.
WORKDIR /app
COPY pyproject.toml poetry.lock ./
# Runtime dependencies only (no pytest), into /app/.venv
RUN poetry install --only main --no-root

# ---- runtime stage: slim image, non-root user ------------------------------
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH" \
    PYTHONPATH=/app/src \
    APP_ENV=dev

RUN useradd --create-home --uid 1000 appuser
WORKDIR /app

COPY --from=builder /app/.venv ./.venv
COPY src/app ./src/app
# Per-environment settings (config/<APP_ENV>.env) and pipeline definitions (one YAML per pipeline)
COPY config ./config
COPY pipelines ./pipelines

USER appuser
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=3s --start-period=10s \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health')" || exit 1

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
