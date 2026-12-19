# ==============================================================================
# Stage 1: Build Angular 22 production SPA
# ==============================================================================
FROM node:22-slim AS frontend-builder

WORKDIR /app/frontend

COPY frontend/package*.json ./
RUN npm install --no-audit --no-fund

COPY frontend/ ./
RUN npm run build:prod


# ==============================================================================
# Stage 2: Python 3.11 runtime + Starlette/Uvicorn API & built SPA
# ==============================================================================
FROM python:3.11-slim AS runtime

ENV DASHBOARD_HOST=0.0.0.0 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH"

WORKDIR /app

# Minimal runtime deps for LightGBM (libgomp1) and container healthchecks (curl)
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgomp1 curl \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

RUN groupadd -r stox \
    && useradd -r -g stox stox \
    && mkdir -p /app/storage /app/logs /app/db \
    && chown -R stox:stox /app/storage /app/logs /app/db

COPY --chown=stox:stox . ./
COPY --chown=stox:stox --from=frontend-builder /app/frontend/dist/stox/browser /app/frontend/dist/stox/browser

USER stox

EXPOSE 8765

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8765/healthz || exit 1

CMD ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8765"]
