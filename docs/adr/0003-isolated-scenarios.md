# ADR 0003 · Isolated checkout scenarios and replay captures

**Status** Accepted

Use a separate Compose project and alternate loopback ports for the scenario lab. Enable the fixed fault controls only in that project and forward them per request. The runner does not update a persistent fault setting. Every run checks a clean baseline and an unfaulted checkout after the incident. The lab can run alongside the Phase 1 services with independent telemetry stores.

Model inventory database contention with a one-slot semaphore and a bounded acquisition deadline. Model a failed cache read with a process-local fixed-price cache and a simulated database fallback. These choices exercise observable request paths and cleanup behavior with no additional infrastructure. Timing and saturation measurements describe the demo workload.

Export raw Tempo traces, Loki logs, and Prometheus time series under versioned, checksummed replay fixtures. Store evaluator truth separately beside each replay tree and use opaque run IDs. Only the replay tree is intended for downstream replay access. An atomic directory rename publishes the pair after the evidence and symptom checks pass.
