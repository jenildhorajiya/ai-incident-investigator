# ADR 0004 · Bounded telemetry provider contract

**Status** Accepted

Provide one typed Python interface for metrics summaries, log search, and trace lookup. The live adapter translates validated input into fixed backend requests. The replay adapter reads a checksummed Phase 2 replay tree into memory and applies the same evidence normalization. Tool callers can switch providers without changing how they consume evidence, handle truncation, or interpret failure codes.

Constrain service and metric selectors to the demo's known values. Requests are small enough for fixed deadlines, result caps, and bounded payload reads. Keep backend origins and replay paths outside tool inputs. Exact trace lookup can return allowed spans across services, while log and metric queries are scoped to a single service and a time window.

Replay does not interpolate gaps between recorded baseline and incident windows. Counter deltas are estimates from observed samples in both modes. This preserves the difference between sampled telemetry and the Phase 2 request ledger. The public API and agent integration remain later-phase concerns.
