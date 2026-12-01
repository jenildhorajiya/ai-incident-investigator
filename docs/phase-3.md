# Phase 3 · Read-only telemetry tools

The [telemetry package](../apps/api/incident_api/telemetry/) exposes an asynchronous Python interface. The live adapter reads Prometheus, Loki, and Tempo. The replay adapter reads a Phase 2 capture's `replay/` directory. Both return normalized Pydantic evidence records with stable IDs, service names, and source provenance. Log and span records retain trace and span IDs when available. Replay provenance adds the dataset ID and artifact path.

| Operation | Inputs | Output |
| --- | --- | --- |
| `summarize_metric` | One demo service, a UTC nanosecond window, and one of `requests`, `errors`, or `latency` | Observed counter increase or mean latency in seconds |
| `search_logs` | One demo service, a UTC nanosecond window, and an optional exact trace ID | Up to 100 matching entries, newest first |
| `lookup_trace` | An exact 32-character lowercase hexadecimal trace ID | Up to 200 spans from the allowed demo services, ordered by start time |

Time windows must be positive and at most eight hours. The live provider increases the Prometheus query step with the window to keep about 120 intervals. An eight-hour window uses a four-minute step, so short spikes can be missed. Log windows include the start timestamp and exclude the end, and live searches return the newest matching entries up to the result limit. Metrics use samples within the requested bounds and account for counter resets. Mean latency divides the observed increase in the duration sum by the observed increase in its matching request count. A new series may first be scraped after a burst, so the sampled delta can be zero despite checkout records. The tool returns an empty latency result when it has no observed count increase. Use Phase 2 request records for exact counts.

## Limits and Access

Live backend origins come from trusted application configuration through `LiveEndpoints`. The defaults match the Phase 1 Compose ports. The adapter builds PromQL and LogQL from enum values and exact trace IDs. It uses fixed read-only HTTP routes, a three-second deadline per upstream request, no redirects or retries, and a 2 MiB response cap. A latency summary performs at most two upstream requests. Close the live provider with `await provider.aclose()` at the end of its lifecycle.

Replay accepts a configured capture directory and checks the schema version, file names, and checksums on load. Each file has a 2 MiB cap. Replay queries never open a caller-selected path and can run with network access disabled. Log and metric queries must fit within one recorded window. Give the runtime access only to the `replay/` directory. Evaluator files are siblings of that directory and the provider never reads them.

Results report truncation when records or selected text exceed the output caps. Missing evidence returns an empty result. Invalid inputs raise Pydantic validation errors, and operational failures raise `TelemetryToolError` with a code, message, and retryability flag. These are internal Python tools. Phase 3 adds no HTTP routes for invoking them.

## Run the checks

From `apps/api`, sync and run the default checks. The shared contract suite drives both providers from equivalent responses. It also checks that invalid selectors and oversized windows fail before making a backend request.

```sh
uv sync --locked
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked pytest -q
```

Start the Phase 1 Compose stack from the repository root, then run the live provider check from `apps/api`.

```sh
RUN_TELEMETRY_COMPOSE=1 uv run --locked pytest -q -m telemetry_compose
```

For the replay integration check, use a directory containing one set of six captures produced by the [Phase 2 runner](phase-2.md). Set `REPLAY_CAPTURE_DIR` to that directory. The example below uses the local verified captures.

```sh
REPLAY_CAPTURE_DIR="$PWD/../../captures/verified" \
  uv run --locked pytest -q tests/test_telemetry_replay_captures.py
```

## Local verification results

- API Ruff lint and formatting passed. All 13 API pytest cases passed with both integration checks enabled.
- The live check read request and error counters, mean latency, a trace spanning all four checkout services, and a Loki log correlated by trace ID.
- The offline check read all 56 checkout traces and their matching Gateway logs across six Phase 2 captures. One baseline had no observed duration-count increase, so it returned an empty mean-latency result.
- The Phase 0 frontend lint, type check, production build, and both browser tests passed. The updated hosted workflow awaits its first run.

The adapter uses the upstream [Prometheus HTTP API](https://prometheus.io/docs/prometheus/latest/querying/api/), [Loki HTTP API](https://grafana.com/docs/loki/latest/reference/loki-http-api/), and [Tempo HTTP API](https://grafana.com/docs/tempo/latest/api_docs/).
