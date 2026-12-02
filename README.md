# AI Incident Investigator

Browse captured checkout incidents, inspect cited evidence and execution progress, and review held-out evaluation results in the Next.js dashboard. FastAPI supports private live investigations and provides the original liveness endpoint.

## Local development

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) and Node.js 22. Run the API in one terminal from the repository root.

```sh
cd apps/api
uv sync --locked
uv run --locked uvicorn incident_api.main:app --reload
```

Run the web app in a second terminal from the repository root.

```sh
cd apps/web
npm ci
npm run dev
```

Open [localhost:3000](http://localhost:3000) and select **Check backend health**. To call FastAPI directly, run `curl -fsS http://127.0.0.1:8000/healthz`. The response is `{"status":"ok"}`.

For a different backend origin, copy [the web environment example](apps/web/.env.example) to `apps/web/.env.local` and set `API_BASE_URL`. FastAPI needs no environment variables for the liveness check.

## Instrumented checkout demo

Phase 1 adds four local services and an observability stack. See the [checkout demo guide](docs/phase-1.md) for startup, trace and log queries, tests, and shutdown.

## Incident scenario lab

Phase 2 adds six reproducible checkout scenarios and an offline fixture validator. See the [scenario lab guide](docs/phase-2.md) for capture commands and the replay and evaluator layouts.

## Telemetry tools

Phase 3 adds bounded live and replay telemetry providers. See the [telemetry tools guide](docs/phase-3.md) for operation limits and integration checks.

## Private replay investigations

Phase 4 adds a bounded LangGraph investigator, PostgreSQL state, and a private CLI. See the [investigation guide](docs/phase-4.md) for migration, configuration, and recovery checks.

## Runbook retrieval

Phase 5 adds versioned runbooks, hybrid PostgreSQL search, and resolvable citations. See the [runbook guide](docs/phase-5.md) for setup, search, and measured retrieval results.

## Incident evaluation

Phase 6 compares rules, a single-pass model, and the LangGraph investigator on held-out captures. See the [evaluation guide](docs/phase-6.md) for the protocol, commands, and measured results.

## Investigation dashboard

Phase 7 adds public replay and benchmark pages, and a private development workflow for live investigations with progress streaming. See the [dashboard guide](docs/phase-7.md) for setup and verification.

## Hosting

See the [Phase 8 deployment guide](docs/phase-8.md) for public replay, protected live mode, free-tier limits, and rollback.

## Engineering case study

Phase 9 adds an engineering article at `/engineering` and benchmark figures generated from the versioned evaluation artifacts at `/benchmarks`. See the [publication and reproduction notes](docs/phase-9.md).

## Checks

Run the backend checks from `apps/api`.

```sh
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked pytest
```

Run the frontend checks from `apps/web`. Playwright starts the production Next.js build and FastAPI on ports 3100 and 8100. On Linux, use `npx playwright install --with-deps chromium` to also install system dependencies.

```sh
npm run lint
npm run typecheck
npm run build
npx playwright install chromium
npm test
```

[Architecture](docs/architecture.md) · [Health route decision](docs/adr/0001-same-origin-health-check.md) · [Phase 0 results](docs/phase-0.md)
