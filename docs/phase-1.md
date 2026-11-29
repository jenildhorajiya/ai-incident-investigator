# Phase 1 · Instrumented checkout demo

The Compose project runs independently of the investigation API and Next.js app. It uses one locked Python image for four FastAPI containers.

| Service | Role |
| --- | --- |
| API Gateway | Validates checkout input, forwards it to Order Service, and returns the result and an `X-Trace-ID` header. |
| Order Service | Checks inventory, computes the order total, and requests payment authorization. |
| Inventory Service | Returns demo availability and a fixed unit price. |
| Payment Service | Authorizes positive amounts in the demo. |
| OpenTelemetry Collector | Receives OTLP over HTTP and routes spans to Tempo, logs to Loki, and scrapeable metrics to Prometheus. |
| Grafana | Provides Explore access to the three provisioned data sources. |

## Run locally

From the repository root, with Docker running and Docker Compose v2 installed:

```sh
docker compose --progress plain up -d --build --wait --wait-timeout 75
curl --include --fail-with-body http://127.0.0.1:8080/checkout \
  -H 'Content-Type: application/json' \
  -d '{"sku":"demo","quantity":2}'
```

The response is HTTP 200 with `{"status":"confirmed","total_cents":2500}`. Save the `X-Trace-ID` header value. Signals can take a few seconds to arrive.

- [Grafana Explore](http://127.0.0.1:3001/explore) has Tempo, Loki, and Prometheus preconfigured. In Tempo, look up the trace by ID. It should connect the Gateway to Order Service and Order Service to Inventory and Payment.
- In Loki, run `{service_name=~".+"} | trace_id="<trace-id>"` with the returned ID. Each service emits a structured `http.request.completed` log with its route, status, duration, and trace correlation metadata.
- In Prometheus, query `checkout_http_requests_total`, `checkout_http_errors_total`, and `checkout_http_duration_seconds_bucket`. The counters and latency histogram are labeled by service. Errors include HTTP 4xx and 5xx. A checkout with quantity zero exercises ordinary validation and produces a 422 on the Gateway.

Host bindings use loopback. The pinned Grafana release uses its `viewers_can_edit` setting to give anonymous Viewers access to Explore and temporary panel edits without permission to save dashboard changes. Inventory and Payment are demo implementations that perform no real reservations or charges. Telemetry is intended for the lifetime of the local Compose stack.

Stop the demo and remove its containers and attached volumes:

```sh
docker compose down --volumes
```

## Verify

From `demo/checkout`, run:

```sh
uv sync --locked
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked pytest -m 'not compose'
uv run --locked pytest -m compose
```

The Compose test requires the stack above. It waits for readiness, verifies Grafana's data sources, performs a checkout, and uses bounded polling to verify trace parentage, trace-correlated Loki logs, and Prometheus counters and latency. The GitHub Actions demo job runs the same checks against a fresh stack.

### Local verification results

Verified on macOS arm64 with Docker Engine 27.5.1 and Docker Compose v2.32.4. The stack started with a fresh project and all four application containers became healthy.

| Check | Result |
| --- | --- |
| Compose configuration and startup | Passed. Compose built the shared image once and started all nine containers. |
| Demo Ruff lint and formatting | Passed. |
| Demo pytest suite | Four tests passed, including the live Compose integration test. |
| Checkout signals | Checkout returned HTTP 200 and a trace ID. Tempo showed all three cross-service parent links. Loki returned logs for all four services by trace ID. Prometheus reported requests and latency for all four services and counted a Gateway validation error. |
| Grafana provisioning | Prometheus, Loki, and Tempo data sources were present. |
| Phase 0 regression checks | Backend lint and formatting passed with two pytest tests. Frontend lint, type checking, and production build passed with two Chromium tests. |

The new hosted CI job is pending its first run.

Implementation decisions are recorded in [ADR 0002](adr/0002-local-checkout-telemetry.md). Protocol and storage mappings follow the [OpenTelemetry Collector configuration](https://opentelemetry.io/docs/collector/configuration/) and [Loki OTLP ingestion](https://grafana.com/docs/loki/latest/send-data/otel/) documentation.
