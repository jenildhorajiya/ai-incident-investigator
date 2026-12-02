"""Bounded initial evidence collection for checkout investigations."""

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
SURVEY_LOG_SAMPLE = 4


def survey_action(state: InvestigationState) -> tuple[Action, TimeWindow] | None:
    step = state.survey_step
    if step is None:
        return None
    request = state.request
    service = (
        Service.GATEWAY if Service.GATEWAY in request.services else request.services[0]
    )
    if request.baseline and step == 0:
        return (
            Action(tool="logs", service=service, metric=None, trace_id=None),
            request.baseline,
        )
    step -= int(request.baseline is not None)
    if step == 0:
        return (
            Action(tool="logs", service=service, metric=None, trace_id=None),
            request.window,
        )
    if step > 2:
        return None
    logs = sorted(
        (
            row
            for row in state.evidence
            if isinstance(row, LogEvidence)
            and row.trace_id
            and request.window.start_ns <= row.timestamp_ns < request.window.end_ns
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
    traces = tuple(
        dict.fromkeys((*by_status.values(), *(row.trace_id for row in logs)))
    )
    if step > len(traces):
        return None
    return (
        Action(tool="trace", service=None, metric=None, trace_id=traces[step - 1]),
        request.window,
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
