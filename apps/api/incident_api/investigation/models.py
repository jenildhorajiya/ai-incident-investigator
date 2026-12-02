"""Typed run state, model outputs, and evidence-grounded reports."""

from __future__ import annotations

from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, field_validator, model_validator

from incident_api.runbooks.models import Passage, QueryText
from incident_api.telemetry.models import (
    LogEvidence,
    Metric,
    MetricEvidence,
    ProviderMode,
    Record,
    Service,
    SpanEvidence,
    TimeWindow,
    TraceID,
)

Stage = Literal["interpret", "select", "collect", "report", "done"]
EventKind = Literal[
    "created",
    "step_started",
    "call_started",
    "model_reserved",
    "call_finished",
    "call_interrupted",
    "stage_changed",
    "finished",
]
EvidenceID = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
ShortText = Annotated[str, Field(min_length=1, max_length=450)]


class RunbookEvidence(Passage):
    kind: Literal["runbook"] = "runbook"
    evidence_id: EvidenceID


Evidence = Annotated[
    MetricEvidence | LogEvidence | SpanEvidence | RunbookEvidence,
    Field(discriminator="kind"),
]


class InvestigationRequest(Record):
    question: Annotated[str, Field(min_length=1, max_length=1000)]
    dataset_id: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
    services: Annotated[tuple[Service, ...], Field(min_length=1, max_length=4)]
    window: TimeWindow
    baseline: TimeWindow | None = None
    runbooks: bool = False
    mode: ProviderMode = "replay"

    @field_validator("services")
    @classmethod
    def unique_services(cls, services: tuple[Service, ...]) -> tuple[Service, ...]:
        if len(set(services)) != len(services):
            raise ValueError("Services must be unique")
        return services

    @model_validator(mode="after")
    def baseline_precedes_incident(self) -> InvestigationRequest:
        if self.baseline and self.baseline.end_ns > self.window.start_ns:
            raise ValueError("Baseline must end before or at the incident start")
        return self


class Limits(Record):
    steps: Annotated[int, Field(ge=1, le=64)] = 18
    model_calls: Annotated[int, Field(ge=1, le=24)] = 8
    tool_calls: Annotated[int, Field(ge=1, le=24)] = 6
    retries: Annotated[int, Field(ge=0, le=2)] = 1
    seconds: Annotated[int, Field(ge=1, le=600)] = 90
    total_tokens: Annotated[int, Field(ge=32, le=500_000)] = 32_000
    input_tokens: Annotated[int, Field(ge=1, le=100_000)] = 6_000
    output_tokens: Annotated[int, Field(ge=16, le=8_192)] = 900
    cost_nanos: Annotated[int, Field(ge=1, le=10_000_000_000)] = 100_000_000


class Pricing(Record):
    """Uncached input and output prices in billionths of a dollar per token."""

    input_nanos: Annotated[int, Field(gt=0, le=1_000_000)]
    output_nanos: Annotated[int, Field(gt=0, le=1_000_000)]

    def cost(self, usage: Usage) -> int:
        return (
            usage.input_tokens * self.input_nanos
            + usage.output_tokens * self.output_nanos
        )


class Usage(Record):
    input_tokens: Annotated[int, Field(ge=0)] = 0
    output_tokens: Annotated[int, Field(ge=0)] = 0

    @property
    def total(self) -> int:
        return self.input_tokens + self.output_tokens


class Interpretation(Record):
    objective: ShortText
    hypotheses: Annotated[tuple[ShortText, ...], Field(min_length=1, max_length=3)]


class ActionScope(Record):
    service: Service | None
    metric: Metric | None
    trace_id: TraceID | None


class Action(ActionScope):
    tool: Literal["metrics", "logs", "trace", "report"]


class RunbookAction(ActionScope):
    tool: Literal["metrics", "logs", "trace", "runbooks", "report"]
    runbook_query: QueryText | None


class Claim(Record):
    statement: ShortText
    evidence_ids: Annotated[tuple[EvidenceID, ...], Field(min_length=1, max_length=8)]


class DraftReport(Record):
    conclusion: Claim | None
    findings: Annotated[tuple[Claim, ...], Field(max_length=5)]
    uncertainties: Annotated[tuple[ShortText, ...], Field(max_length=5)]


class Report(Record):
    status: Literal["complete", "incomplete"]
    reason: str | None = None
    conclusion: Claim | None = None
    findings: tuple[Claim, ...] = ()
    uncertainties: tuple[str, ...] = ()


class PendingCall(Record):
    kind: Literal["model", "tool"]
    reserved: Usage = Usage()


class InvestigationState(Record):
    id: UUID
    request: InvestigationRequest
    model: str
    pricing: Pricing
    limits: Limits
    deadline_ns: int
    revision: int = 0
    stage: Stage = "interpret"
    steps: int = 0
    attempts: int = 0
    model_calls: int = 0
    tool_calls: int = 0
    survey_step: int | None = None
    charged: Usage = Usage()
    interpretation: Interpretation | None = None
    action: RunbookAction | Action | None = None
    evidence: tuple[Evidence, ...] = ()
    pending: PendingCall | None = None
    last_issue: str | None = None
    report: Report | None = None

    @property
    def remaining(self) -> dict[str, int]:
        cost_left = self.limits.cost_nanos - self.pricing.cost(self.charged)
        return {
            "steps": max(0, self.limits.steps - self.steps),
            "model_calls": max(0, self.limits.model_calls - self.model_calls),
            "tool_calls": max(0, self.limits.tool_calls - self.tool_calls),
            "tokens": max(0, self.limits.total_tokens - self.charged.total),
            "cost_nanos": max(0, cost_left),
        }


class ProgressEvent(Record):
    kind: EventKind
    stage: Stage
    action: RunbookAction | Action | None = None
    issue: str | None = None
    duration_ms: int | None = None
    usage: Usage | None = None
    estimated_cost_nanos: int | None = None
    evidence_ids: tuple[EvidenceID, ...] = ()
    trace_ids: tuple[TraceID, ...] = ()
    truncated: bool = False
