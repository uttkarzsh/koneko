# Stage 1: install dependencies and the app into /app/.venv with uv.
FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim AS build
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=0
WORKDIR /app
COPY pyproject.toml uv.lock ./
# Dependencies first: this layer is cached until uv.lock changes.
RUN uv sync --frozen --no-dev --no-install-project
COPY README.md ./
COPY src ./src
RUN uv sync --frozen --no-dev --no-editable

# Stage 2: only the virtualenv and migrations; no uv, no compilers, no source tree.
FROM python:3.12-slim-bookworm
RUN useradd --create-home --uid 10001 app
WORKDIR /app
COPY --from=build /app/.venv /app/.venv
COPY alembic.ini ./
COPY migrations ./migrations
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1 LOG_JSON=true
USER app
EXPOSE 8000
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn konekogate.main:create_app --factory --host 0.0.0.0 --port 8000 --no-access-log"]
