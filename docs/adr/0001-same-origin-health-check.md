# ADR 0001 · Same-origin browser health check

**Status** Accepted

The API and web app need separate process boundaries for local development and eventual independent hosting. The browser calls a Next.js route on its own origin. The route performs a single uncached request to FastAPI using a server-side base URL and a three-second deadline. It maps upstream failure to HTTP 503 and a stable response shape.

This keeps the upstream address in server-side configuration and avoids a browser CORS dependency. The extra HTTP hop requires the Next.js runtime to reach the API and adds latency. The upstream endpoint reports process liveness only.
