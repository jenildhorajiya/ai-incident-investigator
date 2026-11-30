"""Adjudicate saved predictions against labels after execution."""

from collections import Counter
from statistics import fmean
from uuid import UUID

from .dataset import Case
from .evidence import signature
from .models import Strategy, TrialRow
from .strategies import Attempt


def score_trial(
    case: Case,
    strategy: Strategy,
    benchmark_id: UUID,
    run_id: UUID,
    repetition: int,
    *,
    trial: Attempt | None = None,
    unavailable: str | None = None,
    model: str | None = None,
) -> TrialRow:
    labels = case.labels
    metadata = {
        "benchmark_id": benchmark_id,
        "run_id": run_id,
        "scenario_id": labels.scenario,
        "dataset_id": case.task.dataset_id,
        "manifest_sha256": labels.manifest_sha256,
        "seed": labels.seed,
        "repetition": repetition,
        "strategy": strategy,
        "expected_services": tuple(sorted(labels.affected_services)),
        "model_requested": model,
    }
    if trial is None:
        return TrialRow(**metadata, status="unavailable", failure_reason=unavailable)
    draft = trial.draft
    diagnosis = draft.diagnosis if draft else None
    claims = draft.findings if draft else ()
    if draft and draft.conclusion:
        claims = (draft.conclusion, *claims)
    available = trial.bundle.evidence
    references = [key for claim in claims for key in dict.fromkeys(claim.evidence_ids)]
    predicted = tuple(sorted(set(diagnosis.affected_services))) if diagnosis else ()
    supported = None
    if draft is not None and draft.conclusion is not None:
        keys = draft.conclusion.evidence_ids
        supported = (
            diagnosis is not None
            and diagnosis.cause is not None
            and all(key in available for key in keys)
            and bool(
                signature(
                    diagnosis.cause, tuple(available[key] for key in keys), case.task
                )
            )
        )
    return TrialRow(
        **metadata,
        status=trial.status,
        failure_reason=trial.reason,
        predicted_cause=diagnosis.cause if diagnosis else None,
        predicted_services=predicted,
        root_cause_correct=bool(
            trial.status == "complete"
            and diagnosis
            and diagnosis.cause == labels.scenario
        ),
        affected_services_correct=(
            trial.status == "complete"
            and set(predicted) == set(labels.affected_services)
        ),
        evidence_supported=supported,
        valid_citations=sum(key in available for key in references),
        total_citations=len(references),
        evidence_count=len(available),
        model_calls=trial.model_calls,
        tool_calls=trial.bundle.calls,
        productive_tool_calls=trial.bundle.productive,
        latency_ms=trial.latency_ms,
        usage=trial.usage,
        reported_usage=trial.reported_usage,
        estimated_cost_nanos=trial.estimated_cost_nanos,
        models_reported=tuple(sorted(trial.models_reported)),
    )


def aggregate(rows: list[TrialRow]) -> dict:
    summaries = {}
    for strategy in Strategy:
        planned = [row for row in rows if row.strategy == strategy]
        tried = [row for row in planned if row.status != "unavailable"]
        supported = [
            row.evidence_supported
            for row in tried
            if row.evidence_supported is not None
        ]
        citations = sum(row.total_citations for row in tried)
        valid = sum(row.valid_citations for row in tried)
        tool_calls = sum(row.tool_calls or 0 for row in tried)
        productive = sum(row.productive_tool_calls or 0 for row in tried)
        summaries[strategy.value] = {
            "planned_runs": len(planned),
            "attempted_runs": len(tried),
            "statuses": dict(Counter(row.status for row in planned)),
            "completion_rate": fmean(row.status == "complete" for row in tried)
            if tried
            else None,
            "root_cause_accuracy": fmean(bool(row.root_cause_correct) for row in tried)
            if tried
            else None,
            "affected_service_accuracy": (
                fmean(bool(row.affected_services_correct) for row in tried)
                if tried
                else None
            ),
            "evidence_support": fmean(supported) if supported else None,
            "evidence_support_denominator": len(supported),
            "citation_validity": valid / citations if citations else None,
            "citation_denominator": citations,
            "tool_efficiency": productive / tool_calls if tool_calls else None,
            "tool_call_denominator": tool_calls,
            "mean_latency_ms": fmean(row.latency_ms or 0 for row in tried)
            if tried
            else None,
            "accounted_input_tokens": (
                sum(row.usage.input_tokens for row in tried if row.usage)
                if tried
                else None
            ),
            "accounted_output_tokens": (
                sum(row.usage.output_tokens for row in tried if row.usage)
                if tried
                else None
            ),
            "reported_input_tokens": (
                sum(
                    row.reported_usage.input_tokens
                    for row in tried
                    if row.reported_usage
                )
                if tried
                else None
            ),
            "reported_output_tokens": (
                sum(
                    row.reported_usage.output_tokens
                    for row in tried
                    if row.reported_usage
                )
                if tried
                else None
            ),
            "estimated_cost_nanos": (
                sum(row.estimated_cost_nanos or 0 for row in tried) if tried else None
            ),
        }
    return summaries
