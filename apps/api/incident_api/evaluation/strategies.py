"""Execute the three benchmark strategies over label-free replay input."""

import asyncio
import json
from dataclasses import dataclass, field, replace
from time import perf_counter, time_ns
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ValidationError

from incident_api.investigation.graph import Investigator
from incident_api.investigation.models import (
    DraftReport,
    Evidence,
    InvestigationRequest,
    InvestigationState,
    Limits,
    Pricing,
    ProgressEvent,
    Usage,
)
from incident_api.investigation.responses import (
    InvestigationModel,
    ModelFailure,
    ModelReply,
    output_allowance,
    scoped_report_schema,
)
from incident_api.telemetry.models import (
    SECOND_NS,
    Service,
    SpanEvidence,
    TelemetryProvider,
    TelemetryToolError,
)

from .evidence import Bundle, fixed_bundle, rules_draft
from .models import EvaluationDraft, Strategy, Task

DIAGNOSIS = (
    "Output diagnosis.cause using the schema taxonomy, or null if unsupported. "
    "diagnosis.affected_services lists services directly affected by the cause. "
    "Cite observed evidence IDs in the conclusion and findings. "
    "A conclusion needs citations from at least two different telemetry signals "
    "(metrics, logs, or spans). Correlate them by request, service, or time window. "
    "Keep the report concise. If the evidence only shows a symptom and cannot "
    "distinguish a cause, explain the missing evidence in uncertainties."
)
AGENT_DIAGNOSIS = (
    " Compare request counts between windows and examine sampled_operation_changes. "
    "A marked count increase with a healthy request path supports increased load. "
    "A downstream operation that takes much longer than its own baseline means a "
    "dependency can dominate latency even when all HTTP responses are successful. "
    "For errors, prefer the specific operation and failure detail over the enclosing "
    "HTTP status. Compare configuration values with observed request attributes. "
    "Give the best-supported category when it is substantially stronger than the "
    "alternatives, and put any remaining uncertainty in uncertainties. "
    "Return at most two findings. Cite a representative trace for a traffic claim."
)


@dataclass
class Attempt:
    status: Literal["complete", "incomplete", "failed"] = "incomplete"
    reason: str | None = None
    draft: EvaluationDraft | None = None
    bundle: Bundle = field(default_factory=Bundle)
    usage: Usage = Usage()
    reported_usage: Usage = Usage()
    model_calls: int = 0
    effective_output_tokens: int | None = None
    models_reported: set[str] = field(default_factory=set)
    latency_ms: float = 0
    estimated_cost_nanos: int = 0


class EvaluationSnapshots:
    """Use in-memory snapshots for isolated, non-resumable trials."""

    def __init__(self, state: InvestigationState) -> None:
        self.state = state
        self.events: list[ProgressEvent] = []

    async def save(
        self, state: InvestigationState, event: ProgressEvent
    ) -> InvestigationState:
        self.state = state.model_copy(update={"revision": state.revision + 1})
        self.events.append(event)
        return self.state


class ReportModel:
    """Request a taxonomy label during the agent's existing report call."""

    def __init__(self, model: InvestigationModel, trial: Attempt) -> None:
        self.model = model
        self.name = model.name
        self.trial = trial

    @staticmethod
    def report_request(prompt: str) -> tuple[str, type[DraftReport]]:
        ids = tuple(item["evidence_id"] for item in json.loads(prompt)["evidence"])
        return (
            prompt + "\n" + DIAGNOSIS + AGENT_DIAGNOSIS,
            scoped_report_schema(ids, EvaluationDraft),
        )

    async def count(self, prompt: str, schema: type[BaseModel]) -> int:
        if schema is DraftReport:
            prompt, scoped = self.report_request(prompt)
            return await self.model.count(prompt, scoped)
        return await self.model.count(prompt, schema)

    async def generate(
        self, prompt: str, schema: type[BaseModel], output_tokens: int
    ) -> ModelReply:
        if schema is DraftReport:
            prompt, scoped = self.report_request(prompt)
            reply = await self.model.generate(prompt, scoped, output_tokens)
        else:
            reply = await self.model.generate(prompt, schema, output_tokens)
        if reply.model_version:
            self.trial.models_reported.add(reply.model_version)
        self.trial.reported_usage = Usage(
            input_tokens=self.trial.reported_usage.input_tokens
            + reply.usage.input_tokens,
            output_tokens=self.trial.reported_usage.output_tokens
            + reply.usage.output_tokens,
        )
        if schema is DraftReport and reply.text is not None and reply.issue is None:
            try:
                draft = EvaluationDraft.model_validate_json(reply.text)
            except ValidationError:
                return replace(reply, text=None, issue="invalid_model_output")
            self.trial.draft = draft
            return replace(reply, text=draft.model_dump_json(exclude={"diagnosis"}))
        return reply


def compact(item: Evidence) -> dict:
    row = item.model_dump(mode="json", exclude={"provenance"}, exclude_none=True)
    if isinstance(item, SpanEvidence):
        row["duration_ms"] = (row.pop("end_ns") - row.pop("start_ns")) / 1e6
    for key in ("message", "status_message", "text", "name"):
        if key in row:
            row[key] = row[key][:200]
    return row


def validate_draft(trial: Attempt) -> None:
    draft = trial.draft
    rows = trial.bundle.evidence
    if draft is None:
        trial.reason = "missing_report"
        return
    claims = (draft.conclusion, *draft.findings) if draft.conclusion else draft.findings
    if any(set(claim.evidence_ids) - rows.keys() for claim in claims):
        trial.reason = "invalid_evidence_citation"
        return
    if draft.conclusion is None:
        trial.reason = "no_conclusion"
        return
    if draft.diagnosis.cause is None:
        trial.reason = "missing_diagnosis"
        return
    kinds = {rows[key].kind for key in draft.conclusion.evidence_ids}
    if len(kinds) < 2 or "runbook" in kinds:
        trial.reason = "insufficient_signal_diversity"
        return
    trial.status = "complete"


async def single_pass(
    task: Task,
    trial: Attempt,
    model: InvestigationModel,
    limits: Limits,
    pricing: Pricing,
) -> None:
    prompt = (
        json.dumps(
            {
                "task": task.model_dump(mode="json"),
                "evidence": [compact(row) for row in trial.bundle.evidence.values()],
            },
            separators=(",", ":"),
        )
        + "\n"
        + DIAGNOSIS
    )
    trial.model_calls = 1
    input_tokens = await model.count(prompt, EvaluationDraft)
    output_tokens = output_allowance(limits, pricing, Usage(), input_tokens)
    trial.effective_output_tokens = output_tokens
    trial.usage = Usage(input_tokens=input_tokens, output_tokens=output_tokens)
    reply = await model.generate(prompt, EvaluationDraft, output_tokens)
    trial.usage = reply.usage
    trial.reported_usage = reply.usage
    if reply.model_version:
        trial.models_reported.add(reply.model_version)
    if (
        reply.usage.input_tokens > input_tokens
        or reply.usage.output_tokens > output_tokens
    ):
        raise ModelFailure("model_usage_exceeded_reservation")
    if reply.issue is not None or reply.text is None:
        trial.reason = reply.issue or "model_incomplete"
        return
    trial.draft = EvaluationDraft.model_validate_json(reply.text)
    validate_draft(trial)


async def agent(
    provider: TelemetryProvider,
    task: Task,
    trial: Attempt,
    model: InvestigationModel,
    pricing: Pricing,
    limits: Limits,
    run_id: UUID,
) -> None:
    state = InvestigationState(
        id=run_id,
        request=InvestigationRequest(
            question=task.question,
            dataset_id=task.dataset_id,
            window=task.incident,
            baseline=task.baseline,
            services=tuple(Service),
        ),
        model=model.name,
        limits=limits,
        pricing=pricing,
        deadline_ns=time_ns() + limits.seconds * SECOND_NS,
        survey_step=0,
    )
    store = EvaluationSnapshots(state)
    try:
        final = await Investigator(
            provider, ReportModel(model, trial), store, task.dataset_id
        ).run(state)
    finally:
        snapshot = store.state
        trial.usage = snapshot.charged
        trial.model_calls = snapshot.model_calls
        trial.bundle.calls = snapshot.tool_calls
        trial.bundle.evidence = {row.evidence_id: row for row in snapshot.evidence}
        trial.bundle.productive = sum(
            event.kind == "call_finished"
            and event.action is not None
            and bool(event.evidence_ids)
            for event in store.events
        )
    if final.report is None:
        trial.reason = "missing_report"
    elif final.report.status == "complete" or (
        final.report.reason == "insufficient_evidence" and trial.draft is not None
    ):
        validate_draft(trial)
    else:
        trial.reason = final.report.reason


async def execute_trial(
    strategy: Strategy,
    provider: TelemetryProvider,
    task: Task,
    run_id: UUID,
    *,
    model: InvestigationModel | None,
    pricing: Pricing | None,
    limits: Limits,
) -> Attempt:
    trial = Attempt()
    started = perf_counter()
    try:
        if strategy == Strategy.AGENT:
            assert model is not None and pricing is not None
            await agent(provider, task, trial, model, pricing, limits, run_id)
        else:
            async with asyncio.timeout(limits.seconds):
                await fixed_bundle(provider, task, trial.bundle)
                if strategy == Strategy.RULES:
                    trial.draft = rules_draft(task, trial.bundle)
                    validate_draft(trial)
                else:
                    assert model is not None and pricing is not None
                    await single_pass(task, trial, model, limits, pricing)
    except TelemetryToolError as error:
        trial.status, trial.reason = "failed", f"telemetry_{error.detail.code}"
    except ModelFailure as error:
        trial.status, trial.reason = "failed", error.code
    except TimeoutError:
        trial.status, trial.reason = "failed", "wall_time_budget"
    except ValidationError:
        trial.status, trial.reason = "failed", "invalid_model_output"
    except Exception:
        # Record every attempted run without exporting provider messages or credentials.
        trial.status, trial.reason = "failed", "execution_error"
    trial.latency_ms = round((perf_counter() - started) * 1000, 3)
    trial.estimated_cost_nanos = pricing.cost(trial.usage) if pricing is not None else 0
    return trial
