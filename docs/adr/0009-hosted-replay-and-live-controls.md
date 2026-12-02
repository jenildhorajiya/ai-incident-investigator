# ADR 0009 · Hosted replay and live controls

**Status** Accepted

## Context

The demo needs public replay during backend outages. Live mode needs authenticated access and bounded cost on free infrastructure that may restart.

## Decision

Prerender replay and benchmarks on Vercel. Run a stateless FastAPI container on Render and persist sessions, quotas, and investigation state on Neon. Use a direct TLS connection for session advisory locks. Authenticate approved numeric GitHub account IDs through the authorization-code flow with PKCE. Issue secure opaque cookies whose hashes are stored in PostgreSQL and checked when reading an owned run. Protect the Render API with a server-to-server proxy secret.

Serialize live admission in PostgreSQL to enforce account quotas, active-run capacity and a project cost reserve atomically. At startup, recover unfinished owned runs within their original deadline. Read telemetry over verified HTTPS from configured endpoints with scoped query credentials. Compose remains the local default.

## Consequences

Public replay can serve during API or database cold starts. An investigation interrupted beyond its deadline appears incomplete. Application spend estimates depend on the configured prices. A separate queue and a permanent worker are unnecessary for this deployment.
