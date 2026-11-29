# Phase 4 · Bounded replay investigation

Phase 4 adds a private CLI backed by one LangGraph investigator and PostgreSQL. It interprets a question within one recorded time window, proposes hypotheses, selects Phase 3 telemetry tools, and checks the evidence before drafting a report. The [Phase 2 dependency-latency scenario](phase-2.md) is the initial test case. The CLI accepts its `replay/` directory.

## How it works

| Component | Responsibility |
| --- | --- |
| `models.py` | Defines the investigation scope, hypotheses, evidence, budgets, tool decisions, and report. |
| `graph.py` | Routes interpretation, tool selection, collection, and reporting. It checks service and time scope and accepts trace lookups only for IDs already observed in this investigation. |
| `responses.py` | Sends structured requests to the OpenAI Responses API. It counts input using the same prompt and schema as generation, and sends each generation with an output limit. |
| `store.py` and `migrations/` | Write each snapshot and progress event in one PostgreSQL transaction. An advisory lock prevents two sessions from running the same investigation concurrently. |
| `__main__.py` | Exposes the private migration, start, resume, and inspection commands. |

The graph records an attempt before contacting a provider and reserves input and output tokens before generating text. It reconciles successful Responses calls with provider-reported usage. If a worker exits before usage is known, the reservation remains charged against the budget. A resume uses the persisted scope, model, prices, counters, and deadline. The previous attempt is recorded as interrupted, and the graph can retry within the remaining limits.

A report can cite only evidence already accepted for that run. A complete conclusion requires citations from at least two signal types. A missing or unsupported conclusion produces an incomplete report. This verifies citation membership and coverage. Semantic evaluation of whether a finding follows from the cited evidence belongs to Phase 6.

## Run a private investigation

Use a captured dependency-latency run from [Phase 2](phase-2.md). The investigator receives the replay directory with the telemetry. Scenario selection and labels stay with the test harness.

From the repository root, start local PostgreSQL with a generated development password. Keep this shell for the migration and CLI commands.

```sh
export POSTGRES_PASSWORD="$(openssl rand -hex 24)"
export DATABASE_URL="postgresql://incident:$POSTGRES_PASSWORD@127.0.0.1:15432/incident"
docker compose -f compose.investigation.yaml up -d --wait
cd apps/api
uv sync --locked
uv run --locked python -m incident_api.investigation migrate
```

For a real model run, set `OPENAI_API_KEY`, `OPENAI_MODEL`, `OPENAI_INPUT_NANOS_PER_TOKEN`, and `OPENAI_OUTPUT_NANOS_PER_TOKEN` in your shell. Choose a model that supports Responses Structured Outputs and input token counting. Convert its uncached input and output prices from dollars per million tokens to integer nanodollars per token by multiplying by 1,000 and rounding up. Cost accounting is an estimate based on those configured rates.

Set `REPLAY_DIR` to the captured run's `replay/` path. Then run:

```sh
uv run --locked python -m incident_api.investigation start \
  --replay "$REPLAY_DIR" --window incident \
  --question 'Which part of checkout accounts for the higher latency?'
```

The CLI prints a run ID and a structured report. Use the run ID with `show` to inspect the stored report, remaining budget, and progress. If a worker exits early, use `resume` while the original deadline is still active.

```sh
uv run --locked python -m incident_api.investigation show --id "$RUN_ID"
uv run --locked python -m incident_api.investigation resume --id "$RUN_ID" --replay "$REPLAY_DIR"
```

The budget settings below apply to new runs.

| Environment variable | Default |
| --- | --- |
| `INVESTIGATION_STEPS` | 18 graph steps |
| `INVESTIGATION_MODEL_CALLS` | 8 model attempts, each with up to one token preflight and one generation |
| `INVESTIGATION_TOOL_CALLS` | 6 telemetry attempts |
| `INVESTIGATION_RETRIES` | 1 retry per stage |
| `INVESTIGATION_SECONDS` | 90 seconds from initial start, including time between processes |
| `INVESTIGATION_TOTAL_TOKENS` | 32,000 tokens per investigation |
| `INVESTIGATION_INPUT_TOKENS` | 6,000 input tokens per attempt |
| `INVESTIGATION_OUTPUT_TOKENS` | 900 output tokens per attempt |
| `INVESTIGATION_COST_NANOS` | 100,000,000 nanodollars, or $0.10 in estimated model usage |

From the repository root, stop PostgreSQL with `docker compose -f compose.investigation.yaml stop`. Its named volume preserves existing runs. Restart it with the same development password to reuse that database.

## Verify

From `apps/api`, run the default lint and test checks.

```sh
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked pytest -q
```

With PostgreSQL running and `DATABASE_URL` set, run the recovery test using the dependency-latency capture. It needs no OpenAI credential.

```sh
INVESTIGATION_REPLAY_DIR="$REPLAY_DIR" uv run --locked pytest -q -m investigation_postgres
```

The test runs the actual graph against the recorded telemetry. It interrupts a separate worker after its budget reservation is saved, then resumes from PostgreSQL with a deterministic model. A separate HTTP mock verifies the OpenAI adapter's structured schema, matching token-count request, and output limit.

### Local verification results

- All 29 API tests passed with the PostgreSQL, live telemetry, and replay integration checks enabled. Ruff lint and formatting passed.
- The PostgreSQL test resumed an interrupted worker against the real dependency-latency capture. It retained the interrupted reservation, saved a complete report with cited metrics, logs, and spans, and verified the report and progress through a fresh database session.
- All 11 checkout demo tests passed. The frontend lint, type check, production build, and both browser tests passed.
- The automated OpenAI wire-contract test uses an HTTP mock. The updated hosted workflow awaits its first run.

### Live OpenAI smoke test

Run `42e3bb53-3946-4af0-9894-d8a44f2fa269` completed on the dependency-latency replay with `gpt-6-luna`. PostgreSQL confirmed that the conclusion cited a Payment mean latency of 352.93 ms and a Payment authorization span of 352.87 ms within a 365.60 ms Order span. The report localized the delay in the incident window and left the underlying cause and baseline comparison open.

The stored usage was 8,105 input tokens and 1,639 output tokens across eight model attempts and six telemetry attempts. At the configured rates, the estimated token cost was $0.00163 against a $0.01 cap. This was one smoke test on a known demo capture.

See [ADR 0005](adr/0005-durable-investigation-reservations.md), the [Responses API](https://developers.openai.com/api/reference/resources/responses/methods/create), and the [OpenAI token-counting guide](https://developers.openai.com/api/docs/guides/token-counting).
