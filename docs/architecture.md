# Architecture

## Phase 0

The monorepo has two independently runnable applications. `apps/api` serves the typed FastAPI liveness contract. `apps/web` renders the Next.js homepage and calls FastAPI through a route handler. The route handler reads `API_BASE_URL` from the server environment, contacts the fixed `/healthz` path, and returns a small health result. [ADR 0001](adr/0001-same-origin-health-check.md) records the decision.

## Phase 1

The local checkout demo lives under `demo/checkout/`. The Gateway forwards checkout to Order Service, which calls Inventory and Payment. Their OpenTelemetry spans, request metrics, and structured logs pass through a Collector into Tempo, Prometheus, and Loki. Grafana provisions those data sources. The Phase 0 apps run independently of the demo. [ADR 0002](adr/0002-local-checkout-telemetry.md) documents the runtime and signal routing.

## Phase 2

The scenario lab reuses the checkout services in a separate Compose project. Request-scoped controls and seeded workloads generate baseline and incident telemetry. The capture runner writes a checksummed replay tree and a separate evaluator label file. [ADR 0003](adr/0003-isolated-scenarios.md) records the isolation and storage decisions.

## Phase 3

The typed telemetry interface lives under `apps/api/incident_api/telemetry/`. Live and replay adapters share evidence normalization and operate independently of investigation orchestration. Live reads target configured backend origins. Replay loads only a checked Phase 2 replay tree. [ADR 0004](adr/0004-telemetry-provider-contract.md) describes the scope and trade-offs.

## Phase 4

The private replay CLI drives one LangGraph investigation. PostgreSQL stores snapshots, ordered progress, and model call reservations. The graph uses the Phase 3 provider to collect scoped telemetry and verifies every report citation against that investigation's evidence. [ADR 0005](adr/0005-durable-investigation-reservations.md) records the restart and budget accounting design.

## Phase 5

Runbook editions and embeddings live in PostgreSQL. The private retrieval tool fuses pgvector and full-text rankings and returns citations that resolve against immutable editions. Replay investigations can opt into keyword guidance without embedding requests. [ADR 0006](adr/0006-versioned-runbook-retrieval.md) records the storage and retrieval choices.

## Phase 6

The evaluation CLI runs three strategies over held-out replay captures. The evaluator scores results using separately stored labels and writes versioned JSON and CSV, including unavailable runs and cost accounting. [ADR 0007](adr/0007-heldout-incident-evaluation.md) records the comparison protocol.

## Phase 7

Public pages render a reviewed recording projection and aggregate figures from committed benchmarks. Private development accounts can start time- and service-scoped live investigations through a same-origin API proxy. PostgreSQL atomically tracks owner, quota, snapshots, and progress. The browser streams events by sequence and receives evidence and report projections with restricted live fields removed. [ADR 0008](adr/0008-dashboard-public-recordings-and-private-runs.md) covers the data boundary, authentication, and job lifecycle.

## Phase 8

Vercel prerenders public replay while Render hosts the live API. Direct TLS PostgreSQL supports run recovery and worker locks. The browser uses GitHub sign-in and revocable sessions through the same-origin proxy. PostgreSQL enforces account, project budget, and concurrency limits at admission. [ADR 0009](adr/0009-hosted-replay-and-live-controls.md) describes the hosting and security decisions.

## Phase 9

Next.js compiles the repository’s MDX case study at build time. It shares server-rendered figures with the benchmark dashboard. Both routes read versioned benchmark summaries and carry direct links to the source artifacts and protocol. A small standard-library script checks every displayed metric against the original CSV rows. [Publication and reproduction notes](phase-9.md) document the commands and public data boundary.

## Investigator quality follow-up

New live runs begin with a bounded log and trace survey inside the requested time window. The replay benchmark also supplies a baseline window so the graph can compare sampled self-time for matching operations. Tool selection stays adaptive after the survey, and report generation limits citation IDs to collected evidence. [Measured outcomes and reproduction](agent-quality.md)
