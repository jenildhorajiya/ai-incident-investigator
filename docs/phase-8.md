# Phase 8 deployment

Vercel serves public replay and benchmarks independently of the API. The live application uses a Render web service and direct Neon PostgreSQL. Hosted live mode starts disabled.

## Deploy public replay

Select Next.js, Node.js 22, and `apps/web` as the Vercel Root Directory. Enable **Include source files outside of the Root Directory** so the build can load the versioned benchmarks from `evals/incidents`. Use the default npm install and Next.js build. Leave the live frontend environment variables unset for a replay-only release. Open the production URL signed out and verify the recording, its citations, and the benchmark figures.

## Configure hosted live mode

1. Create a Neon Free database and an application role in a region near Render. Copy the **direct** PostgreSQL connection URL into the Render secret `DATABASE_URL`. The API uses `sslmode=verify-full` with the platform CA bundle. The transaction pool does not support the session advisory locks used by the investigator. [Neon connection pooling](https://neon.com/docs/connect/connection-pooling)
2. On Render, select the GitHub repository and the Phase 8 deployment branch in the [Blueprint](../render.yaml). The Free Docker service builds from `apps/api`, binds to `PORT`, and uses `/readyz` as its health check. Auto-deploy is off. Deploy once with `DASHBOARD_LIVE_ENABLED=0` and check both `/healthz` and `/readyz`.
3. Save `DATABASE_URL` in Render and manually deploy with live mode still disabled. Check that `/readyz` returns `"database":"ready"`. The API verifies the connection and applies the additive schema migrations at startup without contacting OpenAI.
4. Register a dedicated GitHub OAuth app. Use the Vercel production origin as the homepage and `https://<frontend-host>/api/live/oauth/callback` as the callback. Enter the client settings directly in Render. The app verifies the GitHub user identity and uses the immutable numeric ID as the run owner. [GitHub OAuth web flow](https://docs.github.com/en/apps/oauth-apps/building-oauth-apps/authorizing-oauth-apps#web-application-flow)
5. Set the matching proxy secret, API origin, and frontend origin in Vercel, and redeploy both services with `DASHBOARD_LIVE_ENABLED=0`. Verify sign-in and sign-out first. The application authenticates approved users in this mode, and the API blocks investigation starts.
6. Set the telemetry variables in Render, redeploy with live mode disabled, and require `"telemetry":"ready"` from `/readyz`. This checks the three read APIs without model calls. Set the model variables and enable live mode after that check passes. The API applies additive schema migrations on startup. The database role must be allowed to create and update its schema. A successful `/readyz` confirms valid settings and startup migrations. For pgvector and runbook ingestion, follow the separate [Phase 5 instructions](phase-5.md).
Use the exact same canonical HTTPS origin in both providers, with no trailing slash.

| Render variable | Value |
| --- | --- |
| `DASHBOARD_HOSTED`, `DASHBOARD_LIVE_ENABLED` | `1` for hosted deployment, with live `0` until the settings are complete |
| `DATABASE_URL` | Neon direct TLS DSN |
| `DASHBOARD_PUBLIC_ORIGIN` | Canonical frontend HTTPS origin |
| `DASHBOARD_PROXY_SECRET` | Generated secret of at least 32 characters, shared only with Vercel's server runtime |
| `GITHUB_OAUTH_CLIENT_ID`, `GITHUB_OAUTH_CLIENT_SECRET` | GitHub OAuth app settings |
| `DASHBOARD_GITHUB_USER_IDS` | Comma-separated numeric IDs of approved users |
| `OPENAI_API_KEY`, `OPENAI_MODEL`, `OPENAI_INPUT_NANOS_PER_TOKEN`, `OPENAI_OUTPUT_NANOS_PER_TOKEN` | Server-side model and price settings |
| `INVESTIGATION_COST_NANOS` | Set `10000000` for a $0.01 estimated per-run cap |
| `DASHBOARD_DAILY_COST_NANOS` | Default `50000000`, or $0.05 maximum reserved estimated usage per UTC day |
| `DASHBOARD_DAILY_QUOTA`, `DASHBOARD_MAX_ACTIVE` | Defaults are two starts per account per UTC day and two active runs per project |
| `DASHBOARD_PROMETHEUS_URL`, `DASHBOARD_LOKI_URL`, `DASHBOARD_TEMPO_URL` | Trusted HTTPS query origins for the demo telemetry |

| Vercel server variable | Value |
| --- | --- |
| `API_BASE_URL` | Render HTTPS service origin |
| `DASHBOARD_PUBLIC_ORIGIN` | Canonical frontend HTTPS origin |
| `DASHBOARD_PROXY_SECRET` | Same secret as Render, saved as sensitive |

Generate the proxy secret locally and enter it in the two dashboards. Render stores a hash of the expiring browser session in PostgreSQL and revokes it on logout. The proxy secret keeps the live API unavailable to direct browser requests. Keep credentials out of chat, source control, and the browser bundle.

## Telemetry, limits, and cost

The optional [Grafana Compose overlay](../compose.grafana.yaml) sends synthetic checkout metrics, logs, and traces to a Grafana Cloud stack while retaining the local exporters. Copy the [OTLP environment example](../infra/observability/.env.example) to `.env.grafana.local` and fill in the stack's HTTPS OTLP endpoint ending in `/otlp`, its OTLP instance ID, and a token with `metrics:write`, `logs:write`, and `traces:write` for that stack. The ingest token stays on the machine running the checkout demo. The OTLP endpoint, its instance ID, and its write token are distinct from the query settings on Render. Enable the overlay only when you intend to send demo signals to your stack. [Grafana Cloud OTLP ingestion](https://grafana.com/docs/grafana-cloud/send-data/otlp/send-data-otlp/)

```sh
docker compose --env-file .env.grafana.local -f compose.yaml -f compose.grafana.yaml up -d --build --wait
```

Return to local-only exports with `docker compose -f compose.yaml up -d --force-recreate otel-collector`.

Compose remains the default local telemetry stack. For hosted telemetry, Grafana Cloud Free can receive synthetic checkout signals using the OpenTelemetry exporter and a separate write policy. Use read policies restricted to the three query services on Render. For each backend, set `DASHBOARD_<BACKEND>_USER` to the Grafana instance ID and `DASHBOARD_<BACKEND>_TOKEN` to its read token. Set a query prefix if the provider uses one. For example, use `DASHBOARD_PROMETHEUS_PREFIX=/api/prom` when the query path is `/api/prom/api/v1/query_range`. Verify checkout service labels, request counters, logs, and trace IDs in Grafana before spending on a live model run. [Grafana Cloud data source credentials](https://grafana.com/docs/grafana-cloud/platform/security-and-account-management/security-and-access/authentication-and-permissions/access-policies/manage-cloud-data-source-credentials/)

| Service | Published limits checked during Phase 8 |
| --- | --- |
| Vercel Hobby | Intended for personal use. The project declares a 60-second live proxy limit and streams rotate every 20 seconds. [Hobby plan](https://vercel.com/docs/plans/hobby) · [Function duration](https://vercel.com/docs/functions/configuring-functions/duration) |
| Render Free | 750 workspace hours per month. The service idles after 15 minutes, takes roughly a minute to wake, and has an ephemeral filesystem. [Render Free](https://render.com/docs/free) |
| Neon Free | 100 CU-hours and 5 GB network transfer per project, 1 GB per project within the account storage allowance, and scale-to-zero after five minutes. [Neon plans](https://neon.com/docs/introduction/plans) |
| Optional Grafana Cloud Free | 10k metrics, 50 GB logs, and 50 GB traces in the published free allowance. Verify retention for the selected stack. [Grafana Cloud](https://grafana.com/docs/grafana/latest/introduction/grafana-cloud/) |

Read Render logs for terminal status, model calls, accounted tokens, and estimated cost. PostgreSQL holds the full configured per-run allowance against the project cap until the next UTC day. Check billed usage in the OpenAI dashboard. A cold backend can return a retry state while public replay continues serving.

When the daily project budget is exhausted, the API returns a 429 with the next reset timestamp from PostgreSQL. The live dashboard shows the reset date and time in the viewer’s time zone.

## Release checks and rollback

- Open the replay signed out and follow a report citation. Confirm direct Render requests to the live API are rejected.
- Use two approved GitHub identities to verify a live run against controlled checkout traffic. Reconnect SSE and check that it resumes by sequence. Confirm a different user receives 404 for that run's report and stream. Test quota exhaustion and check the stored report after a Render restart.
- To stop paid work, set `DASHBOARD_LIVE_ENABLED=0` and redeploy Render. Roll back application builds with provider deployment history. Keep Neon data and its additive tables in place. Recheck public replay and the health endpoints after rollback.

## Release record

- Public replay deployed to [Vercel production](https://ai-incident-investigator-blond.vercel.app) with hosted live settings absent.
- The [Render Free API](https://ai-incident-investigator-api.onrender.com/healthz) deployed from Phase 8 commit `3d571ce`. Hosted health and readiness returned 200. A direct request to the live session endpoint returned 404 with hosted live mode disabled.
- The local API suite passed 69 tests with PostgreSQL, pgvector, and the saved replay captures. The running Compose telemetry test was skipped in that run. Frontend lint, type checks, build, and four public browser tests passed. PostgreSQL integration tests exercised GitHub OAuth responses with a fixture, verified that a second account could not read or stream an owned run, checked token revocation, and exercised atomic cost limits and run recovery.
- After deploying Render commit `a42af45`, hosted readiness returned `{"status":"ok","database":"ready"}`. Render connected to Neon using verified TLS and applied the startup migrations while live mode was disabled. Liveness returned 200 and direct live session access returned 404.
- Hosted GitHub OAuth passed in the browser with Render commit `a3808a3`. The signed-out Vercel session request returned 401 and the OAuth start returned 303 with the expected callback and PKCE. A direct Render request returned 404. After GitHub authorization, the application displayed the approved account and hid investigation starts while live mode was disabled.
- Grafana Cloud accepted an isolated batch of 12 synthetic checkout requests. Ten returned 200 and two returned the expected validation errors. The collector acknowledged 54 metric points, 38 log records, and 61 spans. In Explore, the gateway counter showed 12 requests, Tempo retrieved a checkout trace, and Loki returned its matching request log. The demo stack was stopped after the ingest check. No OpenAI requests were made.
- With Render commit `69bae61` and live mode disabled, hosted readiness reported both `"database":"ready"` and `"telemetry":"ready"`. The hosted API successfully queried the configured metrics, logs, and trace search endpoints using the read credentials. No OpenAI request was made.
- One authorized hosted GPT-6 Luna investigation ran against a fresh synthetic Grafana batch with a $0.01 estimated per-run and daily cap. Four baseline checkouts averaged 22.0 ms at the client. Eight controlled latency-scenario checkouts averaged 382.3 ms. The collector reported acknowledgments for 66 metric points, 48 log records, and 84 spans.
- The hosted run used eight model calls and 10,069 accounted tokens. Render logged an estimated $0.0017013. It queried live telemetry and returned an incomplete report because a model citation failed evidence validation. The report published no diagnosis.
- The SSE client resumed after event 19 and displayed all 65 events in order without duplicates. After restarting Render, the same signed-in browser retrieved the same run ID and report from Neon. The hosted access checks covered anonymous requests and the direct Render proxy guard. Cross-account and concurrent quota enforcement were verified against local PostgreSQL fixtures. No second hosted investigation was started. Paid starts were disabled after the test and the signed-in dashboard confirmed the switch.

## Release follow-up

- The public dashboard adds [Inventory cache failure](../apps/web/data/inventory-cache-failure.json) from the seed-42 Phase 2 replay. A rules baseline generated the report without a model. Its two Inventory spans and correlated gateway log are available as citations. The export shows only summaries and preserves source references. All four services have Prometheus estimates in both windows. The original Slow checkout capture has incident estimates and insufficient baseline samples.
- The benchmark page preserves the measured six attempts per strategy in the paid evaluation and explains the incomplete results. The repeated evaluation shows the rules baseline, the sole strategy measured in that run. The separate one-scenario output-limit check in the [Phase 6 results](phase-6.md#development-output-limit-check) remains a development result.
- Live report generation supplies OpenAI a schema that limits citations to the evidence IDs in that run. The server validates the returned claims and requires evidence from two telemetry signals for a conclusion. The configured token cap is unchanged. The hosted retest below exercised the updated schema.
- Render deployed `3fb158c` with paid starts enabled after authorization. The readiness endpoint confirmed Neon and Grafana access, and the production dashboard showed the start form after GitHub sign-in. The earlier hosted test had already used the daily allowance. The per-user quota and estimated cost caps remain in effect.
- Local verification reproduced the cache export byte for byte. The API suite passed 76 tests with PostgreSQL, pgvector, and replay captures, with two opt-in tests skipped. Ruff, web lint, TypeScript, and the webpack production build passed. Both browser configurations passed five tests and skipped the test for the other configuration. The default Turbopack build could not bind its worker port in this environment.
- The eight-hour lookback passed local API, telemetry adapter, and authenticated browser checks. The API suite passed 84 tests with PostgreSQL and replay captures. One test for the running checkout stack was skipped. The browser submitted a 480-minute value and completed a fixture investigation without making an OpenAI request.
- A hosted release retest on `418fc38` used a fresh synthetic checkout batch. Five baseline requests averaged 21.0 ms at the client and 15 requests with a controlled payment delay averaged 375.8 ms. All returned HTTP 200. The collector acknowledged 156 metric points, 80 logs, and 158 spans.
- The signed-in five-minute investigation finished with a complete report. All 14 displayed citation links resolved to evidence from metrics, logs, or spans. All 65 progress events were contiguous after reconnection, and the report was unchanged after reloading. Render recorded eight model calls, 11,287 accounted tokens, and an estimated $0.0019583 against the $0.01 cap.
- The report ranked inclusive spans and gave the gateway the highest observed duration. It did not isolate the injected payment delay as the root cause. This test verifies live reporting and citation integrity. Diagnostic quality is measured separately in the [incident benchmark](phase-6.md).

Regenerate the reviewed cache recording from `apps/api` with the Phase 2 replay directory on disk.

```sh
uv run --locked python -m incident_api.dashboard.export --rules ../../captures/verified/279213a31a1d48febf75f53a45c27604/replay ../web/data/inventory-cache-failure.json
```
