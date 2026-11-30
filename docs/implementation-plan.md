# AI Incident Investigator implementation plan

## Goal and starting point

Build a production-oriented platform that investigates distributed-system incidents using metrics, logs, traces, and operational runbooks. An investigation should identify likely causes and affected services, link each material finding to verifiable evidence, and state where evidence is insufficient. Reproducible, labeled scenarios will measure diagnostic quality and operating cost.

Phase 0 is complete locally. [The README](../README.md) documents the two-app workflow. `apps/api/incident_api/` implements FastAPI `GET /healthz`, with pytest tests in `apps/api/tests/` and locked Python dependencies managed by uv. `apps/web/app/` contains the Next.js homepage and same-origin `GET /api/healthz` route, with npm-managed dependencies and Playwright tests in `apps/web/tests/`. The existing [CI workflow](../.github/workflows/ci.yml) runs both sets of checks. The [Phase 0 verification record](phase-0.md) distinguishes locally verified results from the pending hosted CI run. Keep the [architecture summary](architecture.md) and [health-route ADR](adr/0001-same-origin-health-check.md) as the starting points.

## Target architecture

| Boundary | Responsibility and stack |
| --- | --- |
| Web | Next.js App Router, React, TypeScript, Tailwind CSS, and shadcn/ui. Keep credentials server-side. Stream investigation progress with SSE and render persisted reports and benchmark artifacts. |
| Investigation API | Python 3.12+, uv, FastAPI, and Pydantic. Own request validation, live authorization and quotas, investigation ownership, persisted progress, and report delivery. |
| Orchestration | A single LangGraph investigator using the OpenAI Responses API. It selects typed, read-only tools and assembles evidence. Providers own query translation and execution. |
| Telemetry | OpenTelemetry-instrumented services with Prometheus, Grafana Loki, Grafana Tempo, and Grafana via Docker Compose. Live reads query configured backends. Replay reads use versioned captures and the same evidence contracts. |
| State and retrieval | PostgreSQL locally and Neon for deployment. Store investigations, accepted evidence, tool calls, and progress durably. Use OpenAI embeddings, pgvector, and PostgreSQL full-text search with reciprocal rank fusion (RRF) for runbooks. |
| Scenarios and evaluation | Keep versioned scenario definitions and telemetry captures separate from evaluator-only labels. Use pytest, integration tests, and a custom evaluation runner that produces JSON and CSV. |
| Delivery | GitHub Actions for checks, Vercel for Next.js, Render for FastAPI, and Neon for PostgreSQL. Prefer free-tier infrastructure and track OpenAI usage as a separate cost. |

### Evidence, access, and execution

- Define a normalized evidence record with a stable ID, source and provider mode, service, UTC time or window, source locator or dataset version, and trace/span IDs when present. Preserve the originating tool-call ID and the metadata needed to resolve the citation. A report may cite only evidence associated with its investigation.
- Accept queries through allowlisted operations with validated service names, time windows, selectors, and result caps. Fix upstream destinations in trusted configuration. Apply deadlines and explicit limits on retries and response sizes. Return structured timeouts, partial results, and empty results. Treat telemetry and runbook content as untrusted data.
- Keep fault controls in the local scenario harness. Keep evaluator labels in a separate store or path with no access from public replay, provider tools, agent prompts, or runtime service credentials. Preserve naturally occurring telemetry evidence and screen public captures for secrets and injected answer metadata.
- Persist checkpoints, report records and ordered progress events in PostgreSQL. Enforce ownership at the API boundary for private reads, streams, and mutations. Reserve and enforce quotas before provider/model work, including on retries. Record model and embedding usage against configured budgets, with tool-call counts, durations, tokens and cost estimates tied to an investigation.
- Use two user-facing modes. Public replay browses captured telemetry, precomputed reports and benchmarks using zero OpenAI requests, including embeddings. Authenticated live mode uses bounded model and telemetry calls. Offline benchmark runs may use captured telemetry with the model under a separate evaluation budget.

## Phase sequence

Implement one explicitly requested phase at a time. Start with the smallest end-to-end slice, then complete that phase's deliverables and gates. Keep early agent and dashboard work local or private until the deployment access checks pass.

### Phase 0 — Project foundation · complete

- **Dependencies** None.
- **Deliverables** Monorepo, two runnable apps, health endpoints, lockfiles, environment example, lint and test tooling, GitHub Actions, README, architecture summary, and ADR.
- **Acceptance** The browser reaches FastAPI through Next.js, the proxy returns a clear failure when the API is unreachable, and the recorded local tests and build pass. The hosted CI run is tracked separately.

### Phase 1 — Instrumented microservices · complete locally

- **Dependencies** Phase 0.
- **Deliverables** Add isolated demo services for API Gateway, Order Service, Payment Service, and Inventory Service. Start with one checkout flow that crosses all four boundaries. Add Docker Compose and OpenTelemetry context propagation, structured logs, request metrics, and spans. Wire Prometheus, Loki, Tempo, and Grafana into the local demo.
- **Acceptance** A clean Compose start can run a successful checkout. Its trace shows all four services, related logs can be located by trace ID, and Prometheus shows request counts, errors, and latency. Integration checks make the request and verify telemetry with bounded polling. Document startup, shutdown, and the role of each service.
- **Verification** The [Phase 1 guide](phase-1.md) records the local Compose integration results and startup and shutdown commands.

### Phase 2 — Fault injection and incident datasets · complete locally

- **Dependencies** Phase 1.
- **Deliverables** Add a local scenario runner with bounded, seeded workloads, baseline and incident windows, and reliable reset between runs. Capture dependency latency, database saturation, service failure, cache failure, increased load, and configuration regression scenarios using controlled demo-service behavior. Separate the replay manifest and telemetry from evaluator labels such as expected cause and affected services. Version captures and record commands, seeds, time windows, and checksums.
- **Acceptance** Each scenario can be rerun from documented inputs and reproduces its expected observable symptoms. Captures preserve trace IDs and provenance across signals, with enough baseline context for comparison. Fixture validation catches missing references, and tests cover reset and label isolation. Model the cache dependency in the local demo and document the implementation choice.
- **Verification** The [Phase 2 guide](phase-2.md) records the observed signals, capture format, and reproduction commands.

### Phase 3 — Telemetry tools · complete locally

- **Dependencies** Phases 1 and 2.
- **Deliverables** Define a typed telemetry provider interface inside `apps/api/incident_api/`, with implementations named `LiveTelemetryProvider` and `ReplayTelemetryProvider`. Introduce narrow operations for metrics summaries, bounded log searches, and trace lookup. Normalize evidence, caps, timeouts, truncation and errors across providers.
- **Acceptance** A shared contract suite runs against both implementations for equivalent fixture queries. Integration tests cover live reads against the Compose stack, and replay tests run without network or model calls. Verify unauthorized selectors and oversized windows are rejected before an upstream call and replay cannot access labels.
- **Verification** The [Phase 3 guide](phase-3.md) records the shared contract, live integration, and offline replay results.

### Phase 4 — LangGraph investigation agent · complete locally

- **Dependencies** Phase 3 and a local PostgreSQL migration path.
- **Deliverables** Add explicit state for request scope, evidence, hypotheses, remaining budget, and report. Use the Responses API for structured interpretation and tool selection. Start with one labeled replay scenario in a private development workflow. Persist investigation state and progress, and validate report and evidence references using Pydantic and server-side checks. Limit graph steps, tool and model calls, wall time, retries, and token/cost budgets. Expose model and budget configuration through the environment.
- **Acceptance** The workflow can parse a request, query and correlate evidence, perform bounded hypothesis checks, and return a validated report or an explicit incomplete status. PostgreSQL preserves state and progress across a process restart. Deterministic tests cover exhaustion, tool errors, retry accounting, invalid citations, insufficient evidence, and durable recovery. Log model usage and tool latency without storing secrets.
- **Verification** The [Phase 4 guide](phase-4.md) records local recovery, the mocked OpenAI protocol checks, and a completed GPT-6 Luna run on the dependency-latency replay.

### Phase 5 — Runbook RAG · complete locally

- **Dependencies** Phase 4 and PostgreSQL with pgvector available.
- **Deliverables** Ingest versioned runbooks with metadata-aware chunking, stable source anchors, content hashes, and idempotent OpenAI embedding generation. Add pgvector indexing and PostgreSQL full-text indexing, apply metadata filters, combine ranks with RRF, and expose retrieval as a bounded tool. Build a small judged query set for retrieval quality.
- **Acceptance** A runbook can be ingested again without duplicate active chunks, and changed content can be updated with citations that identify a version and section. Test metadata filtering, RRF ordering, and source resolution. Produce measured Recall@K for the judged set and record the indexing and model configuration. Keep public replay independent of the embedding API.
- **Verification** The [Phase 5 guide](phase-5.md) records PostgreSQL integration results and measured Recall@K for keyword search, offline fixture-vector search, and live OpenAI hybrid search.

### Phase 6 — AI evaluation framework · complete locally

- **Dependencies** Phases 2 through 5.
- **Deliverables** Implement reproducible runs against held-out, labeled incident captures. Compare a rules-based baseline, a single-pass LLM fed a documented fixed evidence bundle, and the agentic system. Define input and retrieval access per baseline, and record exact model identifiers, configuration, dataset and revision IDs, repetition counts, and any protocol differences.
- **Acceptance** A documented command emits versioned JSON and CSV with run and scenario IDs, measured results and failure reasons. Report root-cause accuracy, affected-service accuracy, evidence support, citation validity, retrieval Recall@K, completion rate, tool efficiency, latency, token usage, and cost. Define scoring denominators, adjudication and aggregation in advance. Report unmeasured metrics as unavailable and include failed runs in completion and cost accounting. Include a deterministic evaluation smoke check in CI. Run paid evaluations explicitly and keep labels outside all system inputs.
- **Verification** The [Phase 6 guide](phase-6.md) records held-out rules results, deterministic checks, and a completed paid comparison with GPT-6 Luna.

### Phase 7 — Frontend dashboard

- **Dependencies** Phase 4 report and progress contracts, Phase 5 citations, and Phase 6 benchmark artifacts.
- **Deliverables** Extend `apps/web/app/` with a landing page, incident list and details, telemetry and citation views, investigation controls, SSE progress, reports, execution traces, and benchmark dashboard. Wire public replay to recorded artifacts. Wire live controls to authenticated API contracts with server-side quotas, using private development sessions until Phase 8 hardening.
- **Acceptance** Browser tests cover browsing a recording with no OpenAI credentials, opening a citation, reviewing a stored report and execution trace, and viewing figures from published artifacts. In a private test, a signed-in user can start an investigation, reconnect to SSE without duplicating events, and receive a report or clear terminal failure. Verify unauthorized access, exhausted quotas, and restricted trace data are handled by the API as well as the UI.

### Phase 8 — Deployment

- **Dependencies** Phase 7 and deployable artifacts from earlier phases.
- **Deliverables** Deploy Next.js on Vercel, FastAPI on Render, and PostgreSQL on Neon. Keep Compose-based telemetry for local work and evaluate optional Grafana Cloud Free for hosted live telemetry. Configure authentication, secure session ownership, database migrations, persistent state, server-side secrets, health checks, API limits and quota enforcement, and usage and cost monitoring. Record deployment and rollback steps.
- **Acceptance** Verify anonymous replay with model access disabled and authenticated live investigation with telemetry connected. Verify cross-user reads and streams are denied, concurrency cannot bypass quotas, and state survives a restart. Check SSE under hosting timeouts and reconnect behavior. Confirm actual provider limits and costs before release and document cold starts, storage constraints, and any features gated by provider availability. Target hosting costs close to zero excluding OpenAI usage.

### Phase 9 — Engineering article and portfolio publication

- **Dependencies** Phase 6 measured artifacts, Phase 7 dashboard, and Phase 8 deployment observations.
- **Deliverables** Publish version-controlled MDX at `/engineering`. Cover the problem, system architecture, OpenTelemetry instrumentation, LangGraph design, RAG, tool security and execution, evaluation protocol and actual results, agent observability, latency and cost, hosting decisions, failure analysis, limitations, and lessons learned. Publish `/benchmarks` with figures generated from evaluation artifacts.
- **Acceptance** Validate both routes in the production build. The article and charts identify the run, dataset version, method, and sample size. Figures can be regenerated from the referenced JSON and CSV. Link the reproduction instructions, disclose missing measurements and limitations, and verify published evidence is safe for public access.

## Development and verification

Before a phase, inspect existing code and docs, confirm prerequisite contracts, and describe the files and components that will change. Follow the existing service and app conventions. Use pytest for backend tests and Playwright for the web flow. Keep normal CI deterministic and credential-free. Use opt-in integration or evaluation jobs for external dependencies and paid API calls.

Before completing a phase, run the relevant checks from the README, update the architecture summary or add an ADR for a major decision, and document actual commands, outcomes, and unverified items. Keep PostgreSQL as the shared persistence and retrieval layer. Add infrastructure only when a measured requirement justifies it. Preserve prior acceptance checks as the application grows.
