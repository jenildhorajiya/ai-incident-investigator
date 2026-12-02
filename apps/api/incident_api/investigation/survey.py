"""Bounded initial evidence collection for checkout investigations."""

from dataclasses import dataclass

from incident_api.telemetry.models import (
    LogEvidence,
    Metric,
    MetricEvidence,
    Service,
    SpanEvidence,
    TimeWindow,
)
from incident_api.telemetry.normalize import evidence_id

from .models import Action, Evidence, InvestigationState

SURVEY_LOG_LIMIT = 20
SURVEY_LOG_SAMPLE = 3


@dataclass(frozen=True)
class SurveyAction:
    slot: int
    action: Action
    window: TimeWindow


def survey_action(state: InvestigationState) -> SurveyAction | None:
    step = state.survey_step
    if step is None:
        return None
    request = state.request
    service = (
        Service.GATEWAY if Service.GATEWAY in request.services else request.services[0]
    )
    plan: list[tuple[TimeWindow, int | None]] = [
        (request.window, None),
        (request.window, 0),
        (request.window, 1),
    ]
    if request.baseline is not None:
        plan[0:1] = [
            (request.baseline, None),
            (request.window, None),
            (request.baseline, 0),
        ]
    for slot in range(step, len(plan)):
        window, index = plan[slot]
        if index is None:
            action = Action(tool="logs", service=service, metric=None, trace_id=None)
            return SurveyAction(slot, action, window)
        traces = observed_traces(state.evidence, window)
        if index < len(traces):
            action = Action(
                tool="trace", service=None, metric=None, trace_id=traces[index]
            )
            return SurveyAction(slot, action, window)
    return None


def observed_traces(
    evidence: tuple[Evidence, ...], window: TimeWindow
) -> tuple[str, ...]:
    logs = sorted(
        (
            row
            for row in evidence
            if isinstance(row, LogEvidence)
            and row.trace_id
            and window.start_ns <= row.timestamp_ns < window.end_ns
        ),
        key=lambda row: (
            bool(row.http_status is not None and row.http_status >= 400),
            row.timestamp_ns,
        ),
        reverse=True,
    )
    by_status = {}
    for row in logs:
        by_status.setdefault(row.http_status, row.trace_id)
    return tuple(
        trace
        for trace in dict.fromkeys(
            (*by_status.values(), *(row.trace_id for row in logs))
        )
        if trace
    )


def sample_logs(
    rows: tuple[LogEvidence, ...], window: TimeWindow, *, truncated: bool
) -> tuple[Evidence, ...]:
    """Keep representative logs and count observed trace IDs from a full result."""
    recent = sorted(rows, key=lambda row: row.timestamp_ns, reverse=True)
    by_status = {}
    for row in recent:
        by_status.setdefault(row.http_status, row)
    selected = dict.fromkeys(row.evidence_id for row in (*by_status.values(), *recent))
    by_id = {row.evidence_id: row for row in recent}
    sample = tuple(by_id[key] for key in tuple(selected)[:SURVEY_LOG_SAMPLE])
    if not rows or truncated:
        return sample
    source = rows[0].provenance
    observed = MetricEvidence(
        evidence_id=evidence_id(
            "survey_trace_count",
            rows[0].service,
            window.start_ns,
            window.end_ns,
            source.dataset_id,
        ),
        service=rows[0].service,
        metric=Metric.REQUESTS,
        window=window,
        value=len({row.trace_id for row in rows if row.trace_id}),
        unit="count",
        provenance=source.model_copy(
            update={"locator": "Distinct trace IDs in " + source.locator}
        ),
    )
    return (observed, *sample)


def span_self_ms(span: SpanEvidence, spans: tuple[SpanEvidence, ...]) -> float:
    """Estimate self-time by subtracting the union of sampled direct children."""
    intervals = sorted(
        (max(span.start_ns, child.start_ns), min(span.end_ns, child.end_ns))
        for child in spans
        if child.trace_id == span.trace_id and child.parent_span_id == span.span_id
    )
    covered, last = 0, span.start_ns
    for start, end in intervals:
        if end > max(start, last):
            covered += end - max(start, last)
            last = end
    return (span.end_ns - span.start_ns - covered) / 1e6


def span_comparison(
    spans: tuple[SpanEvidence, ...],
    baseline: TimeWindow,
) -> list[dict[str, float | str]]:
    """Compare maximum sampled self time for matching operations in both windows."""
    before: dict[tuple[Service, str, str], tuple[float, str]] = {}
    during: dict[tuple[Service, str, str], tuple[float, str]] = {}
    for span in spans:
        group = (
            before if baseline.start_ns <= span.start_ns < baseline.end_ns else during
        )
        key = (span.service, span.name, span.span_kind)
        sample = (span_self_ms(span, spans), span.evidence_id)
        if key not in group or group[key] < sample:
            group[key] = sample
    pairs = [(before[key], during[key]) for key in before.keys() & during.keys()]
    pairs.sort(
        key=lambda pair: (abs(pair[1][0] - pair[0][0]), pair[1][1]), reverse=True
    )
    return [
        {
            "baseline_id": prior_id,
            "incident_id": current_id,
            "baseline_self_ms": round(previous, 3),
            "incident_self_ms": round(current, 3),
        }
        for (previous, prior_id), (current, current_id) in pairs[:5]
    ]
