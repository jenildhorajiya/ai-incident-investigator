"""Fixed-bundle extraction and a telemetry-only support rubric."""

from dataclasses import dataclass, field

from incident_api.investigation.models import Claim, Evidence
from incident_api.telemetry.models import (
    LogEvidence,
    LogQuery,
    Metric,
    MetricEvidence,
    MetricQuery,
    Provenance,
    Service,
    SpanEvidence,
    TelemetryProvider,
    ToolResult,
    TraceQuery,
)
from incident_api.telemetry.normalize import evidence_id

from .models import Cause, Diagnosis, EvaluationDraft, Task

TRACE_LIMIT = 3
TRACE_SPANS = 20
LOG_LIMIT = 20
PAYMENT_DELAY_NS = 300_000_000


@dataclass
class Bundle:
    """Track extraction through successful, empty and failed telemetry calls."""

    evidence: dict[str, Evidence] = field(default_factory=dict)
    calls: int = 0
    productive: int = 0

    def add(self, result: ToolResult) -> None:
        new = {item.evidence_id for item in result.items} - self.evidence.keys()
        self.productive += bool(new)
        self.evidence.update((item.evidence_id, item) for item in result.items)


async def fixed_bundle(provider: TelemetryProvider, task: Task, bundle: Bundle) -> None:
    traces: dict[str, int | None] = {}
    for window in (task.baseline, task.incident):
        bundle.calls += 1
        logs = await provider.search_logs(
            LogQuery(
                service=Service.GATEWAY,
                window=window,
                limit=LOG_LIMIT,
            )
        )
        bundle.add(logs)
        ids = {row.trace_id for row in logs.items if row.trace_id}
        if not logs.truncated:
            count = MetricEvidence(
                evidence_id=evidence_id(
                    "recorded_gateway_traces", task.dataset_id, window.start_ns
                ),
                service=Service.GATEWAY,
                metric=Metric.REQUESTS,
                window=window,
                value=len(ids),
                unit="count",
                provenance=Provenance(
                    mode="replay",
                    backend="loki",
                    locator="Distinct recorded Gateway trace IDs in this log window",
                    dataset_id=task.dataset_id,
                    artifact=("baseline" if window == task.baseline else "incident")
                    + "/logs.json",
                ),
            )
            bundle.evidence[count.evidence_id] = count
        if window == task.incident:
            for row in logs.items:
                if row.trace_id is not None:
                    traces.setdefault(row.trace_id, row.http_status)

    for service in Service:
        bundle.calls += 1
        bundle.add(
            await provider.summarize_metric(
                MetricQuery(
                    service=service,
                    metric=Metric.LATENCY,
                    window=task.incident,
                )
            )
        )

    # Pick one trace of each observed Gateway status, then fill newest first.
    by_status = {}
    for trace_id, status in traces.items():
        by_status.setdefault(status, trace_id)
    selected = tuple(dict.fromkeys((*by_status.values(), *traces)))[:TRACE_LIMIT]
    for trace_id in selected:
        bundle.calls += 1
        bundle.add(
            await provider.lookup_trace(
                TraceQuery(trace_id=trace_id, limit=TRACE_SPANS)
            )
        )


def signature(
    cause: Cause, rows: tuple[Evidence, ...], task: Task
) -> tuple[Evidence, ...]:
    """Locate a predeclared evidence signature without consulting evaluator labels."""
    spans = [item for item in rows if isinstance(item, SpanEvidence)]
    if cause == Cause.LOAD:
        counts = {
            item.window: item
            for item in rows
            if isinstance(item, MetricEvidence)
            and item.service == Service.GATEWAY
            and item.metric == Metric.REQUESTS
        }
        baseline, incident = counts.get(task.baseline), counts.get(task.incident)
        if (
            baseline
            and incident
            and baseline.value > 0
            and incident.value >= 2 * baseline.value
        ):
            return baseline, incident
        return ()

    for span in spans:
        if cause == Cause.LATENCY and (
            span.service == Service.PAYMENT
            and span.name == "POST /authorizations"
            and span.end_ns - span.start_ns >= PAYMENT_DELAY_NS
        ):
            return (span,)
        if cause == Cause.DATABASE and (
            span.service == Service.INVENTORY
            and span.name == "inventory.database.read"
            and span.span_status == "error"
            and "pool acquisition timed out" in (span.status_message or "").lower()
        ):
            return (span,)
        if cause == Cause.FAILURE and (
            span.service == Service.INVENTORY
            and span.name == "POST /availability"
            and span.http_status == 503
        ):
            return (span,)
        if cause == Cause.CACHE and (
            span.service == Service.INVENTORY
            and span.name == "inventory.cache.read"
            and span.span_status == "error"
        ):
            fallback = next(
                (
                    candidate
                    for candidate in spans
                    if candidate.trace_id == span.trace_id
                    and candidate.service == Service.INVENTORY
                    and candidate.name == "inventory.database.read"
                    and candidate.span_status != "error"
                ),
                None,
            )
            if fallback:
                return span, fallback
        if cause == Cause.CONFIGURATION and (
            span.service == Service.PAYMENT
            and span.name == "POST /authorizations"
            and span.http_status == 422
            and span.payment_limit_cents is not None
            and span.payment_amount_cents is not None
            and span.payment_amount_cents > span.payment_limit_cents
        ):
            return (span,)
    return ()


RULES = (
    (
        Cause.DATABASE,
        (Service.INVENTORY,),
        "Inventory database pool acquisition timed out.",
    ),
    (
        Cause.CACHE,
        (Service.INVENTORY,),
        "Inventory cache reads failed and fell back to the database.",
    ),
    (
        Cause.CONFIGURATION,
        (Service.PAYMENT,),
        "Payment requests exceeded the configured limit.",
    ),
    (
        Cause.FAILURE,
        (Service.INVENTORY,),
        "Inventory returned a service unavailable response.",
    ),
    (
        Cause.LATENCY,
        (Service.PAYMENT,),
        "A Payment authorization span took at least 300 ms.",
    ),
    (Cause.LOAD, tuple(Service), "Recorded checkout traffic at least doubled."),
)


def rules_draft(task: Task, bundle: Bundle) -> EvaluationDraft:
    rows = tuple(bundle.evidence.values())
    for cause, services, statement in RULES:
        matches = signature(cause, rows, task)
        if not matches:
            continue
        trace_id = getattr(matches[0], "trace_id", None)
        log = next(
            (
                row
                for row in rows
                if isinstance(row, LogEvidence)
                and (
                    row.trace_id == trace_id
                    if trace_id
                    else task.incident.start_ns
                    <= row.timestamp_ns
                    < task.incident.end_ns
                )
            ),
            None,
        )
        if log is not None:
            return EvaluationDraft(
                diagnosis=Diagnosis(cause=cause, affected_services=services),
                conclusion=Claim(
                    statement=statement,
                    evidence_ids=tuple(row.evidence_id for row in (*matches, log)),
                ),
                findings=(),
                uncertainties=(),
            )
    return EvaluationDraft(
        diagnosis=Diagnosis(cause=None, affected_services=()),
        conclusion=None,
        findings=(),
        uncertainties=("No rule identified sufficient evidence.",),
    )
