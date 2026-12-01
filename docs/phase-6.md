# Phase 6 · Incident evaluation

The benchmark runs three strategies against the same six checkout incident scenarios. Use fresh captures generated with a held-out workload seed. Seed 42 remains reserved for development. The initial benchmark uses seed 73, so the requests and captures are held out while the fault templates are shared with development. These results measure performance on the checkout demo.

## Comparison protocol

| Strategy | Input and tool access | Model calls |
| --- | --- | --- |
| Rules | Fixed bundle of Gateway logs from both windows, derived distinct checkout counts, per-service incident latency metrics, and up to three incident traces. One trace per observed Gateway status is selected first. | None |
| Single-pass LLM | Same fixed bundle and common investigation question. No follow-up tools. | One structured Responses generation after token preflight. |
| LangGraph agent | Common question, incident window, and the four allowed services. It chooses telemetry calls within the existing investigation limits. | Existing bounded graph calls. Its final report call also emits a structured diagnosis. |

The rules and single-pass baseline receive baseline telemetry. The current agent is pinned to the incident window. All three use the same cause categories and service names. Runbook search is disabled for the incident comparison to isolate the telemetry workflow. The artifact carries the separately measured Phase 5 runbook [Recall@K results](../evals/runbooks/recall-openai.json). Replay providers receive only a `replay/` tree. The evaluator checks the label file's capture ID and manifest hash and supplies only the label-free task and provider to each strategy.

The benchmark uses an in-memory snapshot sink for the same LangGraph investigator. This keeps the trials independent and leaves production PostgreSQL state out of the measurement. Latency includes the strategy's evidence collection and model work, after corpus loading and before scoring.

## Scoring

| Metric | Adjudication and denominator |
| --- | --- |
| Root-cause accuracy | Exact match between the structured diagnosis and the evaluator's cause label, divided by attempted trials. An incomplete or failed attempt counts as incorrect. |
| Affected-service accuracy | Exact set match against the evaluator's directly affected services, divided by attempted trials. An incomplete or failed attempt counts as incorrect. |
| Completion rate | Completed reports divided by attempted trials. A complete report needs a diagnosis and a conclusion that cites at least two telemetry signal types. |
| Evidence support | Among trials that proposed a conclusion, the fraction whose cited telemetry contains the predefined signature for the predicted cause. For example, cache failure requires a cache error and a database fallback on the same trace. This automated check evaluates the structured diagnosis rather than semantically judging all report prose. |
| Citation validity | Valid evidence references divided by supplied references, deduplicated within each claim. An ID must resolve against that trial's evidence. |
| Tool efficiency | Telemetry calls that added at least one new evidence item divided by attempted telemetry calls. Failed and duplicate fetches remain in the denominator. |
| Latency, tokens and cost | Mean elapsed milliseconds and summed token usage and estimated cost across attempted trials. Provider-reported tokens are tracked separately from accounted tokens, which can include reserved usage after an ambiguous failure. Cost uses the configured token rates. |

Unavailable strategies have zero attempted trials and null quality, latency, and cost metrics. The JSON includes denominator counts and planned status counts. The CSV has one row per planned trial, with a run ID, scenario ID, dataset ID, status, and failure reason. Each output directory is published with both files and includes a schema version. The JSON also records the backend source digest, Git revision and dirty state, seed, capture manifest hashes, repetition count, model IDs, and limits.

## Generate the held-out captures

From the repository root:

```sh
docker compose -p checkout-scenarios -f compose.yaml -f compose.scenarios.yaml up -d --build --wait
cd demo/checkout
uv run --locked python -m scenario_lab capture all --seed 73 --output ../../captures/phase6-heldout
```

Use an empty capture output directory or retain one capture per scenario for the chosen seed. Regenerating the captures reproduces the seeded workload and fault controls. Timestamps and trace IDs vary. Retain the original captures to re-score the exact recorded evidence.

## Run the benchmark

From `apps/api`, use a new output directory. This run uses rules alone and requires no API key.

```sh
uv sync --locked
uv run --locked python -m incident_api.evaluation --captures ../../captures/phase6-heldout --repetitions 2 --output ../../captures/phase6-results/offline
```

For a paid comparison, use the same terminal where you configured `OPENAI_API_KEY`, `OPENAI_MODEL`, `OPENAI_INPUT_NANOS_PER_TOKEN`, and `OPENAI_OUTPUT_NANOS_PER_TOKEN`. Add `--paid` and an explicit campaign cap in nanodollars. This example allows up to $0.01 per model trial and $0.12 overall for one repetition across six scenarios.

```sh
uv run --locked python -m incident_api.evaluation --captures ../../captures/phase6-heldout --output ../../captures/phase6-results/paid-v2 --paid --output-tokens 1800 --per-run-cost-nanos 10000000 --campaign-cost-nanos 120000000
```

The runner reserves tokens before generation and can leave later trials unavailable if the campaign budget is exhausted. The benchmark writes estimated usage costs from the configured prices. The provider account remains the source for billed charges.

To stop the capture stack, run `docker compose -p checkout-scenarios -f compose.yaml -f compose.scenarios.yaml down --volumes` from the repository root. Captures and benchmark files on disk remain available.

## Measured results

The [JSON](../evals/incidents/heldout-73-v1/results.json) and [CSV](../evals/incidents/heldout-73-v1/results.csv) contain two repetitions on the same six held-out captures. The rules completed all 12 trials, correctly classified 10 of 12 causes, and matched the affected-service set in 12 of 12. All 28 citation references resolved. Evidence support was 12 of 12 under the declared signature check. Tool efficiency was 106 of 108 calls, with zero model tokens or cost.

The rules misclassified database saturation as an Inventory service failure in both repetitions. The failing Inventory trace exposed a generic 503 error in the database span, so the rule missed the more specific pool-acquisition signature. The visible 503 satisfied the service-failure evidence check even though the root-cause label was wrong.

The separate live runbook evaluation reported 93.75% Recall@1 and 100% Recall@3 and Recall@5 over eight queries. The offline artifact marks both model strategies unavailable. The credential-free test suite exercises all three strategies using deterministic model fixtures and checks budget reservations, labels, scoring, and artifact format.

### Paid comparison

The [paid JSON](../evals/incidents/heldout-73-paid-v1/results.json) and [paid CSV](../evals/incidents/heldout-73-paid-v1/results.csv) compare all three strategies in one repetition on the same six seed-73 captures. Both model strategies used `gpt-6-luna` with 900 output tokens per call, a $0.01 per-trial cap, and a $0.12 campaign cap.

| Strategy | Complete | Correct cause | Correct affected services | Valid citations | Mean latency | Estimated cost |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Rules | 6/6 | 5/6 | 6/6 | 14/14 | 1.83 ms | $0 |
| Single-pass | 0/6 | 0/6 | 0/6 | 42/42 | 6.47 s | $0.0051636 |
| LangGraph | 0/6 | 0/6 | 0/6 | 16/16 | 20.73 s | $0.0092796 |

Each model strategy returned three `model_incomplete` results and three `insufficient_evidence` results. All three single-pass `model_incomplete` attempts used the full 900 output tokens, consistent with hitting the output limit. The old artifact stored aggregate output tokens for the agent and a generic provider failure reason. It cannot identify the stop condition for those three agent attempts.

Four of the six `insufficient_evidence` attempts produced findings without a conclusion. Two single-pass drafts proposed a cause and cited valid evidence, but the conclusion cited only one telemetry signal type. One of those drafts labeled the database-saturation case as service failure. The agent's three abstentions each followed collection of six evidence items and the benchmark restricted the agent to the incident window. Citation validity measures whether a reference resolves. An incomplete report counts as incorrect even when its draft contains a matching diagnosis. Total estimated model cost was $0.0144432.

New paid comparisons default to 1,800 output tokens per call, within the trial and campaign cost limits. Both model strategies now receive explicit guidance on citing complementary telemetry, and the graph prompts the agent to gather a second signal when a useful lookup remains. New rows separately identify no conclusion, a missing diagnosis label, and insufficient signal diversity. These changes leave the original JSON and CSV intact. An updated completion rate requires a new paid comparison.

The follow-up passed 76 API tests with recorded captures and eight opt-in tests skipped. A credential-free run over the six original captures produced 18 benchmark rows. The model rows were marked unavailable. Frontend lint, TypeScript, the webpack production build, and five public browser tests passed.

### Paid rerun with 1,800 output tokens

The [JSON](../evals/incidents/heldout-73-paid-v2/results.json) and [CSV](../evals/incidents/heldout-73-paid-v2/results.csv) record one repetition with the same six capture manifest hashes, GPT-6 Luna, and the updated evidence instructions. The backend was a clean checkout of `3fb158c`. The total estimated model cost was $0.0209052.

| Strategy | Complete | Correct cause | Estimated cost |
| --- | ---: | ---: | ---: |
| Rules | 6/6 | 5/6 | $0 |
| Single-pass | 5/6 | 4/6 | $0.0061178 |
| LangGraph | 1/6 | 1/6 | $0.0147874 |

Single-pass recorded one model unavailability. LangGraph recorded one model unavailability, one model call budget stop, two drafts without a conclusion, and one invalid citation. Neither strategy reported an output-limit stop in this run. The agent benchmark uses the replay path. The production live path has a separate citation allowlist.

### Development output-limit check

From `apps/api`, pass a development replay to compare 900 and 1,800 output tokens on the same single-pass prompt. Use the same OpenAI environment variables as the paid comparison. Each attempt has a $0.01 estimated cap. The result is saved separately from the held-out benchmark.

```sh
uv run --locked python -m incident_api.evaluation.output_limit --replay ../../captures/verified/a22310c4a00f45718d1774c3a7d9cf39/replay --output ../../captures/phase6-results/output-limit-canary.json
```

The check records completion, effective output allowance, reported usage, and the provider's output-limit stop reason when available. The normal report and citation checks apply at both limits. Treat the two trials as a development check before comparing against a new holdout.

The [recorded development check](../evals/incidents/output-limit-canary-v1.json) used GPT-6 Luna and the seed-42 dependency-latency replay. Both trials used the same 38 evidence records and 4,309 input tokens.

| Output limit | Output tokens used | Result | Estimated cost |
| ---: | ---: | --- | ---: |
| 900 | 900 | Incomplete. OpenAI reported the output-token limit. | $0.0008809 |
| 1,800 | 1,166 | Complete. The report passed the citation and completion checks. | $0.0010139 |

The total estimated cost was $0.0018948. This result covers one development capture. The seed-73 held-out results use their original settings.

Local verification passed all 58 API tests with integrations enabled, all 11 checkout tests, both browser tests, and the relevant lint, formatting, type, and production build checks. Hosted CI awaits its first Phase 6 run.

[ADR 0007](adr/0007-heldout-incident-evaluation.md) records the protocol decisions.
