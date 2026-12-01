# Phase 7 dashboard

## Public replay

Start the web app with the [README workflow](../README.md#local-development) and open **Recorded incidents**. Public replay and benchmarks also work with just the web app running. Open **Slow checkout** to review the stored report, open its citations, review recorded mean service latency and baseline availability, and inspect the execution timeline. Details show the signal source, capture artifact path, and recorded trace and span IDs where available.

The checked-in [checkout recording](../apps/web/data/checkout-latency.json) comes from a Phase 2 dependency-latency capture and the stored Phase 4 report `42e3bb53-3946-4af0-9894-d8a44f2fa269`. The dashboard renders that report and its original uncertainty statements. The telemetry table is derived separately using the replay provider. The recording contains incident-window latency estimates and insufficient Prometheus samples for baseline estimates. The recording includes bounded, reviewed telemetry summaries and progress events. Raw log bodies, evaluator labels, full captures, and complete database snapshots are excluded.

To refresh a reviewed recording, export a complete stored run to a private temporary file and run the projector from `apps/api`. Review the generated file before committing it.

```sh
uv run --locked python -m incident_api.investigation show --id "$RUN_ID" > "$PRIVATE_RUN_EXPORT"
uv run --locked python -m incident_api.dashboard.export "$REPLAY_DIR" "$PRIVATE_RUN_EXPORT" ../web/data/checkout-latency.json
```

**Benchmarks** reads the versioned Phase 6 [rules-only](../evals/incidents/heldout-73-v1/results.json) and [paid comparison](../evals/incidents/heldout-73-paid-v1/results.json) files at build time. The paid comparison measured six attempts per strategy. The rules completed six and each model strategy completed zero at the configured 900-token output limit. Citation validity is calculated over evaluated citations, including citations in incomplete outputs. The tables use values from the committed artifacts.

## Private local mode

1. Start PostgreSQL and set `DATABASE_URL` using the [Phase 4 instructions](phase-4.md). Start the [Phase 1 checkout stack](phase-1.md) and generate a little checkout traffic within the lookback window.
2. In your API terminal, set the OpenAI key, model, token prices, and budget described in [Phase 4](phase-4.md). [The dashboard environment example](../apps/api/.env.example) lists optional settings. Set loopback-only development credentials as follows.

   ```sh
   export DASHBOARD_LIVE_ENABLED=1
   export DASHBOARD_SESSION_SECRET="$(openssl rand -hex 32)"
   DASHBOARD_ACCESS_TOKEN="$(openssl rand -hex 24)"
   export DASHBOARD_DEV_ACCOUNTS="{\"analyst\":\"$DASHBOARD_ACCESS_TOKEN\"}"
   export DASHBOARD_DAILY_QUOTA=2
   ```

   Sign in as `analyst` using the value of `DASHBOARD_ACCESS_TOKEN` from this terminal. Keep both values private. To reuse the account across terminal sessions, store the server-side settings in your ignored local environment file.

3. From `apps/api`, migrate and start FastAPI on loopback.

   ```sh
   uv run --locked python -m incident_api.dashboard migrate
   uv run --locked uvicorn incident_api.main:app --host 127.0.0.1 --port 8000
   ```

4. Start Next.js from `apps/web` and open **Live investigation** at [localhost:3000](http://localhost:3000). Sign in, select a service and a window from one minute to eight hours, and start an investigation. The default is five minutes. The browser displays ordered progress and a terminal report or failure. **Reconnect progress** resumes from the last sequence received.

Accounts receive an hour-long signed HTTP-only session. Run ownership is verified for every report or stream read. Starts consume an atomic daily allowance per account, resetting at midnight UTC. They can incur model usage, including when the result is incomplete. The private dashboard exposes evidence summaries and recorded call statistics. Raw payloads, backend locators, and live trace and span IDs stay server-side.

## Verification and limits

The full backend suite passed all 65 tests with the checkout stack, recorded captures, and PostgreSQL with pgvector. Ruff lint and formatting passed. Frontend lint, TypeScript checks, and the production build passed. Both Playwright configurations passed four tests and skipped the test for the other configuration. They verified public replay with API access blocked, citation navigation, benchmark figures, authenticated run creation, SSE reconnection without duplicate events, terminal failure, and quota exhaustion.

- Run the backend and frontend [standard checks](../README.md#checks). To enable PostgreSQL dashboard tests, run `uv run --locked pytest tests/test_dashboard.py` from `apps/api` with `DATABASE_URL` set.
- To run the private browser test using a local PostgreSQL database and deterministic model and telemetry fixtures, set `DATABASE_URL`, build the web app, and run `DASHBOARD_TEST_PRIVATE=1 npm test` from `apps/web`. The normal browser suite tests replay with all API requests blocked. Both modes run without OpenAI credentials.
- The public library contains one reviewed recording. The live browser tests use the real Next.js, FastAPI, PostgreSQL, and LangGraph paths with controlled telemetry responses. Live model spending and hosted authentication were outside this verification.
- The local API process runs jobs in the background. If the process stops mid-run, the progress and snapshot already written remain available. Then the browser shows a terminal deadline failure when the original deadline passes. Automatic rescheduling, hosted deployment, and production identity are later work.
