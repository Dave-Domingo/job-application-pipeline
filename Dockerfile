# Multi-stage build.
#
# Stage 1 builds the React frontend; only its static output (frontend/dist)
# is copied into the final image — the Node toolchain itself never ships.
# Stage 2 is the actual running image: FastAPI + WeasyPrint + the built
# frontend, all served from one process/port (see api/main.py's SPA
# fallback route and the /api prefix on every router).
#
# This image is never built ON the server. Build locally, ship the built
# image via `docker save`/SSH/`docker load`.

# ---- Stage 1: frontend build ----
FROM node:20-slim AS frontend-build
WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# ---- Stage 2: application image ----
FROM python:3.14-slim AS app

# System libraries WeasyPrint needs at runtime (installing from a prebuilt
# wheel, not building from source — this is the minimal set per WeasyPrint's
# own install docs, not the larger from-source list).
RUN apt-get update && apt-get install -y --no-install-recommends \
    libpango-1.0-0 \
    libpangoft2-1.0-0 \
    libharfbuzz-subset0 \
    && rm -rf /var/lib/apt/lists/*

# uv manages dependencies the same way local dev does — same lockfile,
# same resolved versions, not a separate pip-managed dependency set that
# could drift from what's actually been tested locally.
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

WORKDIR /app

# Copy dependency files first so this layer caches independently of
# application code changes — most iterations only change code, not deps.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# Application code, fonts, and the built frontend from Stage 1.
COPY api/ ./api/
COPY pipeline/ ./pipeline/
COPY config/ ./config/
COPY prompts/ ./prompts/
COPY scripts/ ./scripts/
COPY assets/ ./assets/
COPY --from=frontend-build /frontend/dist ./frontend/dist

# Persistent data lives in mounted volumes (see docker-compose.yml) —
# these paths just need to exist so the app can write to them on first run.
RUN mkdir -p data users outputs logs

ENV PATH="/app/.venv/bin:$PATH"
EXPOSE 8000

CMD ["uv", "run", "--no-dev", "uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000"]
