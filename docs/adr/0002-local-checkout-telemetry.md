# ADR 0002 · Local checkout telemetry

**Status** Accepted

Run the API Gateway, Order Service, Payment Service, and Inventory Service as separate FastAPI processes from one image. Shared contracts and instrumentation keep the demo small while requests cross real container boundaries. Each process owns its own pools and OpenTelemetry providers. The checkout uses deterministic inventory and payment responses with no external accounts or persistent data.

Use a local OpenTelemetry Collector to route OTLP signals. Prometheus scrapes the Collector's metrics endpoint, Loki ingests logs through native OTLP, and Tempo accepts OTLP spans. Grafana provisions the three read sources at startup. The Collector keeps each application's exporters independent of the storage backend and adds an extra process and a short delay before signals are queryable.

Track request, error and latency metrics by service. Use trace IDs on spans and Loki log records for correlation. Keep request bodies and high-cardinality identifiers out of metrics and request logs. The demo uses loopback host bindings and development-only storage and access settings.
