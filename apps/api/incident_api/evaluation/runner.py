"""Run bounded comparison trials and write immutable JSON/CSV bundles."""

import csv
import hashlib
import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from incident_api.investigation.models import Limits, Pricing
from incident_api.investigation.responses import InvestigationModel

from .dataset import Case
from .evidence import LOG_LIMIT, PAYMENT_DELAY_NS, TRACE_LIMIT, TRACE_SPANS
from .models import Strategy, TrialRow
from .scoring import aggregate, score_trial
from .strategies import execute_trial

ROOT = Path(__file__).resolve().parents[4]
RETRIEVAL_REPORT = ROOT / "evals" / "runbooks" / "recall-openai.json"


def implementation_revision() -> dict:
    base = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
    ).strip()
    status = subprocess.check_output(
        ["git", "status", "--porcelain"], cwd=ROOT, text=True
    )
    files = sorted((ROOT / "apps/api/incident_api").rglob("*.py"))
    files.append(ROOT / "apps/api/uv.lock")
    h = hashlib.sha256()
    for path in files:
        h.update(str(path.relative_to(ROOT)).encode() + b"\0")
        h.update(hashlib.sha256(path.read_bytes()).digest())
    return {
        "git_revision": base,
        "working_tree_dirty": bool(status),
        "backend_sha256": h.hexdigest(),
    }


def retrieval_record() -> dict:
    raw = RETRIEVAL_REPORT.read_bytes()
    report = json.loads(raw)
    # Keep the independently measured retrieval scores separate from incident outcomes.
    return {
        "artifact": str(RETRIEVAL_REPORT.relative_to(ROOT)),
        "artifact_sha256": hashlib.sha256(raw).hexdigest(),
        "embedding_model": report["embedding_model"],
        "dimensions": report["dimensions"],
        "query_count": report["query_count"],
        "recall_at_k": report["recall_at_k"],
        "candidate_limit_per_lane": report["candidate_limit_per_lane"],
        "rrf_k": report["rrf_k"],
        "keyword_index": report["keyword_index"],
        "vector_index": report["vector_index"],
    }


async def benchmark(
    cases: list[Case],
    repetitions: int,
    limits: Limits,
    *,
    model: InvestigationModel | None,
    pricing: Pricing | None,
    campaign_cost_nanos: int,
    strategy_filter: Strategy | None = None,
) -> tuple[dict, list[TrialRow]]:
    benchmark_id = uuid4()
    spent = 0
    rows = []
    for repetition in range(1, repetitions + 1):
        for case in cases:
            for strategy in Strategy:
                run_id = uuid4()
                paid = strategy != Strategy.RULES
                if strategy_filter is not None and strategy != strategy_filter:
                    rows.append(
                        score_trial(
                            case,
                            strategy,
                            benchmark_id,
                            run_id,
                            repetition,
                            unavailable="strategy_not_selected",
                        )
                    )
                    continue
                if paid and model is None:
                    rows.append(
                        score_trial(
                            case,
                            strategy,
                            benchmark_id,
                            run_id,
                            repetition,
                            unavailable="paid_run_not_requested",
                        )
                    )
                    continue
                allowance = min(limits.cost_nanos, campaign_cost_nanos - spent)
                if paid and allowance < 1:
                    rows.append(
                        score_trial(
                            case,
                            strategy,
                            benchmark_id,
                            run_id,
                            repetition,
                            unavailable="campaign_budget",
                            model=model.name if model else None,
                        )
                    )
                    continue
                trial_limits = (
                    limits.model_copy(update={"cost_nanos": allowance})
                    if paid
                    else limits
                )
                trial = await execute_trial(
                    strategy,
                    case.provider,
                    case.task,
                    run_id,
                    model=model if paid else None,
                    pricing=pricing if paid else None,
                    limits=trial_limits,
                )
                spent += trial.estimated_cost_nanos
                rows.append(
                    score_trial(
                        case,
                        strategy,
                        benchmark_id,
                        run_id,
                        repetition,
                        trial=trial,
                        model=model.name if model and paid else None,
                    )
                )
    report = {
        "schema_version": 1,
        "benchmark_id": str(benchmark_id),
        "created_at": datetime.now(UTC).isoformat(),
        "revision": implementation_revision(),
        "repetitions": repetitions,
        "heldout_seed": cases[0].labels.seed,
        "scenario_count": len(cases),
        "config": {
            "limits": limits.model_dump(mode="json"),
            "campaign_cost_cap_nanos": campaign_cost_nanos,
            "model_requested": model.name if model else None,
            "pricing": pricing.model_dump(mode="json") if pricing else None,
            "runbook_access": "disabled for all incident strategies",
            "selected_strategy": strategy_filter,
            "fixed_bundle": {
                "gateway_log_limit_per_window": LOG_LIMIT,
                "incident_trace_limit": TRACE_LIMIT,
                "spans_per_trace": TRACE_SPANS,
                "payment_delay_threshold_ns": PAYMENT_DELAY_NS,
            },
            "strategies": {
                "rules": "fixed evidence from baseline and incident; no model",
                "single-pass": (
                    "same fixed evidence, one Responses generation, no retries"
                ),
                "agent": (
                    "baseline and incident log survey, sampled incident traces, "
                    "adaptive incident tools, scoped citations, in-memory snapshots"
                ),
            },
        },
        "aggregates": aggregate(rows),
        "retrieval_recall": retrieval_record(),
        "runs": [row.model_dump(mode="json") for row in rows],
    }
    return report, rows


def write_artifacts(output: Path, report: dict, rows: list[TrialRow]) -> None:
    if output.exists():
        raise ValueError("Choose a new benchmark output directory")
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent, prefix=".evaluation-") as temporary:
        staged = Path(temporary) / "report"
        staged.mkdir()
        (staged / "results.json").write_text(
            json.dumps(report, indent=2, sort_keys=True, allow_nan=False) + "\n"
        )
        with (staged / "results.csv").open("w", newline="") as stream:
            usage_fields = {
                "usage": ("input_tokens", "output_tokens"),
                "reported_usage": ("reported_input_tokens", "reported_output_tokens"),
            }
            columns = [key for key in TrialRow.model_fields if key not in usage_fields]
            writer = csv.DictWriter(
                stream,
                lineterminator="\n",
                fieldnames=[
                    *columns,
                    *usage_fields["usage"],
                    *usage_fields["reported_usage"],
                ],
            )
            writer.writeheader()
            for row in rows:
                data = row.model_dump(mode="json", exclude=set(usage_fields))
                for key in (
                    "expected_services",
                    "predicted_services",
                    "models_reported",
                ):
                    data[key] = json.dumps(data[key], separators=(",", ":"))
                for field, (input_key, output_key) in usage_fields.items():
                    usage = getattr(row, field)
                    data[input_key] = usage.input_tokens if usage is not None else None
                    data[output_key] = (
                        usage.output_tokens if usage is not None else None
                    )
                writer.writerow(data)
        staged.rename(output)
