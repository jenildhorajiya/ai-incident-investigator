# Phase 2 · Reproducible incident captures

The scenario lab uses the same checkout image and telemetry pipeline as Phase 1. It runs under a separate Compose project named `checkout-scenarios`, with different loopback ports and fresh telemetry stores. Run one capture command at a time and keep other traffic off the scenario stack while it is collecting.

## Run the lab

Use Docker Compose v2.24.4 or newer for the override file. Start the lab from the repository root.

```sh
docker compose -p checkout-scenarios -f compose.yaml -f compose.scenarios.yaml \
  up -d --build --wait --wait-timeout 90
```

From the repository root, change into the checkout demo and capture all six scenarios.

```sh
cd demo/checkout
uv sync --locked
uv run --locked python -m scenario_lab capture all --seed 42
```

To rerun one scenario, substitute its name for `all`. Each successful run prints a new directory under `captures/` at the repository root. Use `--output` to select a different directory. To verify a replay fixture without any services, supply the `replay/` path printed for that capture.

```sh
uv run --locked python -m scenario_lab validate "../../captures/<run-id>/replay"
```

During a run, [the lab's Grafana Explore](http://127.0.0.1:13001/explore) can query the live data sources. The scenario Gateway uses port 18080. Prometheus, Loki and Tempo use ports 19090, 13101 and 13200.

Stop the lab from the repository root. This removes its telemetry containers and volumes. Exported captures stay on disk.

```sh
docker compose -p checkout-scenarios -f compose.yaml -f compose.scenarios.yaml down --volumes
```

## Scenarios and acceptance signals

| Scenario | Controlled change | Signal required for publication |
| --- | --- | --- |
| `dependency-latency` | Payment adds a 350 ms delay. | Successful checkouts and a Payment server span at least 300 ms long. |
| `database-saturation` | Four inventory reads bypass the cache and contend for a one-slot simulated database pool. | Pool-acquisition errors in Inventory spans and a mix of successful checkouts and Gateway 502s. |
| `service-failure` | Inventory's availability endpoint returns 503. | Inventory 503 spans and Gateway 502s. |
| `cache-failure` | Inventory's process-local cache read fails and falls back to its simulated database. | Cache-error and database-read spans with successful checkouts. |
| `increased-load` | A seeded burst sends 12 requests instead of four. | All 12 checkouts succeed and each has correlated telemetry. |
| `configuration-regression` | Payment applies a regressed authorization limit of 100 cents. | Payment 422 spans and Gateway 502s. Payment spans record the effective limit and attempted amount when the policy rejects a payment. |

Each run sends the same first four seeded inputs in the baseline and incident. The increased-load incident sends eight additional inputs. A window lasts approximately eight seconds to accommodate asynchronous exports and scrapes. Every run checks that a normal checkout succeeds again after the incident. Fault controls are disabled in the Phase 1 stack. The scenario override enables them only on the lab's application processes, and the fault setting travels with individual requests.

The database pool and cache model application behavior in a local process. They can demonstrate differences in the telemetry and do not measure a database server, external cache, or production capacity. The same seed reproduces input and symptom expectations. Request timings, IDs and raw captures vary across runs. Prometheus series are cumulative process counters sampled over the windows. Use the request records for exact workload counts.

## Dataset layout and label isolation

Each capture is published atomically under an opaque run ID, after checksum, reference, symptom and recovery checks.

- `replay/manifest.json` records schema version, run ID, baseline and incident boundaries in UTC nanoseconds, request counts and per-file SHA-256 hashes.
- Each replay window contains `requests.json`, `traces.json`, `logs.json` and `metrics.json`. Request records link to Tempo responses and Loki results using trace IDs. Signal files store backend sources and the queries or paths used to retrieve them.
- `evaluator/labels.json` contains the seed, reproduction command, expected cause, affected services, expected observable, recovery status and a hash of the matching replay manifest. Give replay consumers access only to `replay/`. Docker does not mount either output directory into the service containers.

The offline validator detects an altered artifact, missing trace or log references, mismatched span trace IDs, and unexpected files in the replay tree. Local captures are ignored by Git.

## Local verification results

A clean Compose run with seed 42 produced six final captures in `captures/verified/`. All 24 baseline requests returned HTTP 200. Each scenario's unfaulted recovery request returned HTTP 200. All six replay trees validated independently after being copied without their evaluator directories.

| Incident | Observed Gateway responses | Corroborating evidence |
| --- | --- | --- |
| Dependency latency | 4 × 200 | Slow Payment authorization spans |
| Database saturation | 1 × 200, 3 × 502 | Inventory pool-acquisition failures |
| Service failure | 4 × 502 | Inventory HTTP 503 |
| Cache failure | 4 × 200 | Cache error and database fallback spans |
| Increased load | 12 × 200 | Correlated traces and logs for all 12 requests |
| Configuration regression | 4 × 502 | Payment HTTP 422 and rejection events |

Ruff lint and formatting, 10 demo unit tests, and the Phase 1 Compose integration test passed. The Phase 0 backend checks and both browser tests also passed. GitHub Actions is configured to capture all six scenarios, and the updated workflow awaits its first hosted run.

See [ADR 0003](adr/0003-isolated-scenarios.md) for the design trade-offs.
