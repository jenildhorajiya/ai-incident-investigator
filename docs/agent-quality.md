# Investigator quality follow-up

The published 1,800-token comparison recorded one complete and correct LangGraph report in six trials. The agent had access to the incident window. The fixed-bundle strategies also received baseline evidence. The follow-up addresses missing baseline context, scarce model calls for reporting, and invalid citation IDs. The [original results](../evals/incidents/heldout-73-paid-v2/results.json) are preserved.

## Revised workflow

The graph starts with a deterministic, bounded telemetry survey. Replay evaluation samples gateway logs from the baseline and incident windows and fetches representative traces whose IDs appear in those logs. It prefers failed requests and diversifies by observed HTTP status. Live mode runs the survey inside the caller’s selected window. The model can use remaining tool calls to follow up, and the selector leaves one model call available for a report.

The report prompt compares matched operations across sampled baseline and incident traces. Sampled self-time subtracts the union of measured child spans. Incomplete traces can overstate self-time, so it remains a diagnostic clue. Log-derived request counts are emitted only for untruncated results and describe distinct observed trace IDs. The scoped report schema and server validation require citations to resolve against the run’s own evidence.

Capture labels remain evaluator-only. The surveys use time windows, service and operation names, recorded statuses, and trace IDs. Existing stored investigations remain readable. The revised survey applies to new live runs and to the selected benchmark agent.

## Measured results

All runs used GPT-6 Luna and six cases with one attempt per case. The seed-73 follow-ups reused the original capture manifests and are regression measurements. Seed 107 used six newly generated capture manifests. The paired-window runs used 2,600 output tokens per call. The graph and output allowance both changed, so these results measure their combined effect.

| Run | Complete | Correct cause | Evidence support among conclusions | Estimated cost |
| --- | ---: | ---: | ---: | ---: |
| Original agent, seed 73 | 1/6 | 1/6 | 1/1 | $0.0147874 |
| [Initial survey, seed 73](../evals/incidents/heldout-73-agent-survey-v1/results.json) | 2/6 | 2/6 | 2/2 | $0.0125899 |
| [Paired-window agent, seed 73](../evals/incidents/heldout-73-agent-paired-v2/results.json) | 6/6 | 6/6 | 5/6 | $0.0106152 |
| [Paired-window agent, seed 107](../evals/incidents/heldout-107-agent-paired-v2/results.json) | 5/6 | 4/6 | 4/5 | $0.0109280 |

Every citation in the two paired-window runs resolved. The database-saturation conclusion on seed 73 matched the label, and its citations missed the evaluator’s specific pool-acquisition signature. On seed 107, the agent classified database saturation as dependency latency and hit the output limit on the increased-load case. The four correct conclusions on seed 107 passed the evidence-support check.

The seed-107 result meets the four-correct target for the same six fault templates on newly generated traffic. These were replay runs from a local checkout. Existing production quotas and token configuration are outside these measurements.

## Temporary output-limit check

An agent-only rerun used the same six seed-107 capture manifests and backend source as the 2,600-token run. It raised the output allowance to 5,200 tokens for this campaign. The configured $0.0075 per-trial limit and $0.045 campaign cap stayed the same. The [JSON](../evals/incidents/heldout-107-agent-output-5200-v1/results.json) and [CSV](../evals/incidents/heldout-107-agent-output-5200-v1/results.csv) record an estimated total of $0.0107625.

The rerun completed **6/6** reports and matched **5/6** root-cause labels. Increased load completed with a supported diagnosis after hitting the output limit in the 2,600-token run. The cache-failure diagnosis was wrong. The database-saturation diagnosis matched the label while failing the specific evidence-support check. All citations resolved, and **4/6** conclusions passed the evidence-support check. This rerun produced one more correct label and the same number of supported conclusions. One attempt per case leaves run-to-run variability unmeasured.

To reproduce this experiment, use the command below with `--output-tokens 5200` and a fresh output directory. The override applies only to that command.

## Reproduce

From the checkout demo directory, the scenario lab can generate six captures with a fresh workload seed. A capture run needs the local checkout scenario stack. [Capture and scoring protocol](phase-6.md)

```sh
uv run --locked python -m scenario_lab capture all --seed 107 --output ../../captures/agent-validation-107
```

From `apps/api`, the following command runs just LangGraph. It spends model credits subject to the configured estimated cap. The output path must be new. Use the credentials and model settings described in the [evaluation guide](phase-6.md).

```sh
uv run --locked python -m incident_api.evaluation --strategy agent --heldout-seed 107 \
  --captures ../../captures/agent-validation-107 \
  --output ../../captures/phase6-results/agent-paired-107 \
  --paid --output-tokens 2600 --per-run-cost-nanos 7500000 \
  --campaign-cost-nanos 45000000
```

The agent-only artifact lists the other strategies as unavailable. The fresh workload seed changes the generated requests and captures. The six fault templates remain the same, so results on this set do not measure generalization to unfamiliar fault types.

Run `python3 evals/incidents/verify_figures.py` from the repository root to cross-check the JSON totals against each bundle’s CSV rows. Local validation passed 86 API tests with PostgreSQL, pgvector, and replay fixtures, plus seven authenticated-browser tests. One optional live checkout integration test was skipped in the API run.
