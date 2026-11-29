# ADR 0005 · Persist investigation progress and call reservations

**Status** Accepted

Use LangGraph for explicit investigation transitions and PostgreSQL for typed snapshots and ordered progress events. Each state update and its event commit together. A session advisory lock serializes work on one investigation without holding a database transaction open during model or telemetry calls. On restart, the stored stage determines where the graph resumes.

Before model generation, count the full Responses request and durably reserve input and output tokens. Count retries against attempt limits and retain a reservation when the provider's usage is unknown. A new attempt after an interrupted call uses the remaining budget. This trades some available budget for protection against repeated unaccounted model calls. External calls can have happened even if their results were never saved, so the design does not promise exactly-once execution.

Keep the workflow accessible through the private CLI, with only a configured replay capture and its bounded telemetry operations. Validate all citations against the stored evidence before accepting a report. Authentication, public endpoints, and runbook retrieval remain later-phase work.
