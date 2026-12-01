"""Allowlisted dashboard views shared by the live API and recording export."""

import re
from typing import Literal

from incident_api.investigation.models import (
    Evidence,
    InvestigationState,
    ProgressEvent,
    Report,
    RunbookEvidence,
)
from incident_api.telemetry.models import LogEvidence, MetricEvidence, Record

Backend = Literal["prometheus", "loki", "tempo", "runbooks"]


class EvidenceView(Record):
    id: str
    kind: Literal["metric", "log", "span", "runbook"]
    service: str
    source: Backend
    label: str
    value: float | None = None
    unit: str | None = None
    trace_id: str | None = None
    span_id: str | None = None
    parent_span_id: str | None = None
    artifact: str | None = None


class EventView(Record):
    sequence: int
    kind: str
    stage: str
    tool: str | None
    issue: str | None
    duration_ms: int | None
    tokens: int | None
    estimated_cost_nanos: int | None
    evidence_ids: tuple[str, ...]
    trace_ids: tuple[str, ...]


class RunView(Record):
    status: Literal["running", "finished", "failed"]
    report: Report | None
    evidence: tuple[EvidenceView, ...]


def evidence_view(item: Evidence) -> EvidenceView:
    if isinstance(item, RunbookEvidence):
        citation = item.citation
        return EvidenceView(
            id=item.evidence_id,
            kind=item.kind,
            service=item.service,
            source="runbooks",
            label=f"{citation.slug} v{citation.version} · {citation.section}",
        )
    replay = item.provenance.mode == "replay"
    fields = {
        "id": item.evidence_id,
        "kind": item.kind,
        "service": item.service,
        "source": item.provenance.backend,
        "artifact": item.provenance.artifact if replay else None,
    }
    if isinstance(item, MetricEvidence):
        return EvidenceView(
            **fields,
            label=item.metric,
            value=item.value,
            unit=item.unit,
        )
    if isinstance(item, LogEvidence):
        return EvidenceView(
            **fields,
            label="HTTP " + str(item.http_status) if item.http_status else "Log entry",
            trace_id=item.trace_id if replay else None,
            span_id=item.span_id if replay else None,
        )
    label = item.name if replay else "Service span"
    if replay and item.span_status == "error":
        label += " · Error"
    return EvidenceView(
        **fields,
        label=label,
        value=(item.end_ns - item.start_ns) / 1_000_000,
        unit="ms",
        trace_id=item.trace_id if replay else None,
        span_id=item.span_id if replay else None,
        parent_span_id=item.parent_span_id if replay else None,
    )


def event_view(
    sequence: int,
    event: ProgressEvent,
    *,
    public_replay: bool = False,
) -> EventView:
    return EventView(
        sequence=sequence,
        kind=event.kind,
        stage=event.stage,
        tool=event.action.tool if event.action else None,
        issue=event.issue,
        duration_ms=event.duration_ms,
        tokens=event.usage.total if event.usage else None,
        estimated_cost_nanos=event.estimated_cost_nanos,
        evidence_ids=event.evidence_ids,
        trace_ids=event.trace_ids if public_replay else (),
    )


def redact(text: str) -> str:
    return re.sub(r"\b[a-f0-9]{32}\b", "[redacted ID]", text, flags=re.I)


def run_view(state: InvestigationState, *, expired: bool = False) -> RunView:
    report = state.report
    if report and state.request.mode == "live":
        # Model prose can echo an internal trace ID used for tool selection.
        conclusion = report.conclusion
        report = report.model_copy(
            update={
                "conclusion": conclusion.model_copy(
                    update={"statement": redact(conclusion.statement)}
                )
                if conclusion
                else None,
                "findings": tuple(
                    claim.model_copy(update={"statement": redact(claim.statement)})
                    for claim in report.findings
                ),
                "uncertainties": tuple(map(redact, report.uncertainties)),
            }
        )
    if report is None and expired:
        report = Report(status="incomplete", reason="worker_deadline")
    return RunView(
        status="finished" if state.report else "failed" if expired else "running",
        report=report,
        evidence=tuple(evidence_view(item) for item in state.evidence),
    )
