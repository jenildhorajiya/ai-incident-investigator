FROM ghcr.io/astral-sh/uv:0.13.10 AS uv
FROM python:3.12-slim-bookworm AS build
COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock ./
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
RUN uv sync --locked --no-dev

FROM python:3.12-slim-bookworm
WORKDIR /app
ENV PYTHONUNBUFFERED=1
RUN useradd --system --uid 10001 incident
COPY --from=build /app/.venv ./.venv
COPY incident_api ./incident_api
USER 10001
CMD ["sh", "-c", "exec .venv/bin/python -m uvicorn incident_api.main:app --host 0.0.0.0 --port ${PORT:-10000} --no-access-log --limit-concurrency 80 --timeout-graceful-shutdown 15 --log-config incident_api/logging.json"]
