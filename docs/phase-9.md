# Phase 9 · Engineering case study

The version-controlled article is [the engineering route’s MDX source](../apps/web/app/engineering/page.mdx). The public routes `/engineering` and `/benchmarks` share charts rendered at build time from the [1,800-token held-out run](../evals/incidents/heldout-73-paid-v2/results.json). The benchmark dashboard preserves both earlier runs and exposes the actual denominators and artifact links.

## Reproduce the figures

From the repository root, recompute the table and chart metrics directly from the versioned CSV files and compare them with the JSON consumed by the web build.

```sh
python3 evals/incidents/verify_figures.py
cd apps/web
npm ci
npm run build
npm run start
```

Open `/engineering` and `/benchmarks` on the local production server. These commands use existing measurements and require no model calls. The [evaluation guide](phase-6.md) describes regenerating the capture set and running a new comparison, including the paid options and their campaign caps. A new run has a new ID and can yield different outcomes.

## Published data

The article describes synthetic checkout scenarios and includes only measured aggregates and reviewed details of the hosted retest. It uses the existing reviewed replay links. The routes render aggregate results at build time. The linked JSON and CSV contain trial metadata and adjudicated outcomes. Live session credentials, raw telemetry, and evaluator label files stay outside the published bundle.

The headline comparison uses six held-out workload captures and one repetition, with previously developed fault templates. The hosted retest verified citations and persistence under the spending cap. Its model missed the injected root cause. The results give no estimate of production accuracy, sustained hosted load, or run-to-run variance.

## Verification

- The CSV recalculation matched all three committed benchmark bundles, including unavailable strategies and the six-trial denominators in the paid comparison.
- The standard Next.js production build prerendered both publication routes. The browser checked the article, chart values, source links, and benchmark history with JavaScript disabled and API requests blocked.
- Web lint, TypeScript checks, and both browser configurations passed. Each browser configuration ran seven tests and skipped the scenario for the other test configuration.
- The API suite passed 84 tests with temporary PostgreSQL, pgvector, and replay fixtures. The optional check against the running local checkout stack was skipped. The publication checks made no paid API calls.
