# Architecture

## Phase 0

The monorepo has two independently runnable applications. `apps/api` serves the typed FastAPI liveness contract. `apps/web` renders the Next.js homepage and calls FastAPI through a route handler. The route handler reads `API_BASE_URL` from the server environment, contacts the fixed `/healthz` path, and returns a small health result. [ADR 0001](adr/0001-same-origin-health-check.md) records the decision.

## Phase 1

The local checkout demo lives under `demo/checkout/`. The Gateway forwards checkout to Order Service, which calls Inventory and Payment. Their OpenTelemetry spans, request metrics, and structured logs pass through a Collector into Tempo, Prometheus, and Loki. Grafana provisions those data sources. The Phase 0 apps run independently of the demo. [ADR 0002](adr/0002-local-checkout-telemetry.md) documents the runtime and signal routing.

## Planned boundaries

The API will own investigation requests and authorization. A bounded LangGraph workflow will coordinate tools through separate live and replay provider interfaces. Tool results will carry provenance and trace IDs. PostgreSQL will store investigation state and support runbook retrieval via full-text search and pgvector. Labeled scenario ground truth will be accessible to evaluation separately from agent-visible evidence. Public replay will run without model API requests, and live investigations will require authentication and quotas.
