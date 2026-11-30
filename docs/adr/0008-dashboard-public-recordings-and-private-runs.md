# ADR 0008 · Public recordings and private runs

**Status** Accepted

## Context

The web app needs a credential-free public replay and a private way to start and monitor paid investigations. Capture directories and investigation snapshots contain more information than the browser needs, and progress writes may continue while the browser reconnects.

## Decision

Serve one version-controlled, allowlisted export of recorded telemetry and a stored report as static pages. Render benchmark summaries directly from versioned evaluation results at build time. Render report citations as links to evidence rows.

Route private requests through a fixed same-origin Next.js proxy. Generate short-lived signed sessions for explicitly configured local accounts. Reserve the daily quota, create the snapshot, and attach ownership in one PostgreSQL transaction. Workers retain the existing advisory lock. Progress reads use sequence cursors on independent short-lived connections, so clients can reconnect while a worker holds its lock. The backend only returns approved live evidence summaries. Live trace IDs remain available to the graph and PostgreSQL for scoped tool selection and provenance.

## Consequences

Public replay remains available without API, database, telemetry, or OpenAI access. Every public capture export needs review before it is committed. Live work can use the same bounded investigator with no additional infrastructure. An API process interruption can end an in-flight run; the stored deadline bounds what clients wait for. Production identity and durable job scheduling are separate from these private development sessions.
