# Phase 0 verification

Verified locally on macOS arm64 with Python 3.12.9 and Node.js 22.16.0.

| Check | Result |
| --- | --- |
| uv dependency lock and Ruff | Locked environment resolved. Ruff lint and format checks passed. |
| pytest | 2 passed. The tests cover the liveness response and rejection of POST. |
| Clean npm install | `npm ci` succeeded from the lockfile in an empty directory. |
| Next.js | ESLint, TypeScript, and the production build passed. |
| Playwright Chromium | 2 passed. The homepage reached FastAPI through the real Next.js route. A simulated browser-facing 503 exercised the failure message and successful retry. |
| Unreachable upstream | A separate production-server check confirmed HTTP 503, `Cache-Control: no-store`, and `{"status":"unavailable"}`. |

The liveness slice has no database or external service dependencies. The frontend uses Tailwind and a native button. shadcn/ui can be introduced when a later phase needs shared components. ESLint 9 remains in use for compatibility with the current Next.js lint plugins. npm reports a deprecation notice for that version.

GitHub Actions is configured. Its hosted run remains unverified. Future phases cover telemetry, investigation orchestration, runbook retrieval, persistence, authentication and quotas, evaluations, deployment, and the MDX case study.
