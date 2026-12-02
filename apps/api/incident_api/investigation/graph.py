"""Bounded LangGraph workflow with persisted reservations and progress."""

from __future__ import annotations

import asyncio
import json
import logging
from time import perf_counter, time_ns
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, ValidationError

from incident_api.runbooks.documents import digest
from incident_api.runbooks.models import RunbookSearch, RunbookToolError, SearchQuery
from incident_api.telemetry.models import (
    LogEvidence,
    LogQuery,
    MetricEvidence,
    MetricQuery,
    SpanEvidence,
    TelemetryProvider,
    TelemetryToolError,
    TraceQuery,
)

from .models import (
    Action,
    DraftReport,
    EventKind,
    Evidence,
    Interpretation,
    InvestigationState,
    PendingCall,
    ProgressEvent,
    Report,
    RunbookAction,
    RunbookEvidence,
    Stage,
    Usage,
)
from .responses import (
    InvestigationModel,
    ModelFailure,
    output_allowance,
    scoped_report_schema,
)
from .store import SnapshotStore
from .survey import (
    SURVEY_LOG_LIMIT,
    sample_logs,
    span_comparison,
    span_self_ms,
    survey_action,
)

logger = logging.getLogger(__name__)
EVIDENCE_CAP = 40

TASK = {
    "interpret": (
        "Summarize the investigation objective and propose up to three hypotheses."
    ),
    "select": (
        "Choose metrics, logs, trace, or report. For metrics set service and metric. "
        "For logs set service and optionally a previously observed trace ID. "
        "For trace set only a previously observed trace ID. "
        "Use null for unused fields. "
        "If you have only one telemetry signal kind and a useful lookup remains, "
        "query a complementary signal for the same service or request. "
        "Choose report when evidence has been correlated or no useful lookup remains."
    ),
    "report": (
        "Describe likely cause only if its conclusion cites at least two different "
        "telemetry signal kinds. Use runbooks for suggestions and cite their IDs. "
        "Enclosing request spans include downstream work. Use child spans, sampled "
        "self-time and specific failure details to distinguish causes from symptoms. "
        "Cite each finding separately. If cause is uncertain, set conclusion to null "
        "and describe evidence gaps."
    ),
}


class GraphState(TypedDict):
    run: InvestigationState


class Investigator:
    def __init__(
        self,
        provider: TelemetryProvider,
        model: InvestigationModel,
        store: SnapshotStore,
        dataset_id: str,
        *,
        runbooks: RunbookSearch | None = None,
    ) -> None:
        self.provider = provider
        self.model = model
        self.store = store
        self.dataset_id = dataset_id
        self.runbooks = runbooks
        graph = StateGraph(GraphState)
        graph.add_node("interpret", self._interpret)
        graph.add_node("select", self._select)
        graph.add_node("collect", self._collect)
        graph.add_node("report", self._report)
        routes = {stage: stage for stage in TASK} | {"collect": "collect", "done": END}
        graph.add_conditional_edges(START, self._route, routes)
        for name in ("interpret", "select", "collect", "report"):
            graph.add_conditional_edges(name, self._route, routes)
        self.graph = graph.compile()

    @staticmethod
    def _route(state: GraphState) -> Stage:
        return state["run"].stage

    async def run(self, state: InvestigationState) -> InvestigationState:
        if (
            state.request.dataset_id != self.dataset_id
            or state.model != self.model.name
        ):
            raise ValueError("Resume requires the original scope ID and model")
        if state.stage == "done":
            return state
        if state.request.runbooks and self.runbooks is None:
            raise ValueError("This run requires a configured runbook search tool")
        if state.pending is not None:
            reserved = state.pending.reserved
            state = await self._persist(
                state.model_copy(
                    update={"pending": None, "last_issue": "interrupted_call"}
                ),
                "call_interrupted",
                issue="interrupted_call",
                usage=reserved if state.pending.kind == "model" else None,
                estimated_cost_nanos=(
                    state.pricing.cost(reserved)
                    if state.pending.kind == "model"
                    else None
                ),
            )
        result = await self.graph.ainvoke(
            {"run": state}, config={"recursion_limit": state.limits.steps + 5}
        )
        return result["run"]

    async def _persist(
        self, state: InvestigationState, kind: EventKind, **details
    ) -> InvestigationState:
        event = ProgressEvent(kind=kind, stage=state.stage, **details)
        return await self.store.save(state, event)

    async def _step(self, state: InvestigationState) -> InvestigationState:
        if time_ns() >= state.deadline_ns:
            return await self._finish(state, reason="wall_time_budget")
        if state.steps >= state.limits.steps:
            return await self._finish(state, reason="step_budget")
        return await self._persist(
            state.model_copy(update={"steps": state.steps + 1}), "step_started"
        )

    async def _finish(
        self,
        state: InvestigationState,
        *,
        reason: str | None = None,
        report: Report | None = None,
    ) -> InvestigationState:
        report = report or Report(status="incomplete", reason=reason)
        return await self._persist(
            state.model_copy(update={"stage": "done", "report": report}),
            "finished",
            issue=report.reason,
        )

    async def _advance(
        self, state: InvestigationState, stage: Stage, **updates
    ) -> InvestigationState:
        return await self._persist(
            state.model_copy(update={"stage": stage, "attempts": 0, **updates}),
            "stage_changed",
        )

    def _remaining(self, state: InvestigationState) -> float:
        remaining = (state.deadline_ns - time_ns()) / 1e9
        if remaining <= 0:
            raise TimeoutError
        return remaining

    @staticmethod
    def _prompt(state: InvestigationState) -> str:
        rows = []
        spans = tuple(item for item in state.evidence if isinstance(item, SpanEvidence))
        for item in state.evidence:
            excluded = {"provenance"}
            if state.request.mode == "live":
                excluded.update(
                    {
                        "message",
                        "name",
                        "status_message",
                        "payment_limit_cents",
                        "payment_amount_cents",
                        "span_id",
                        "parent_span_id",
                    }
                )
            row = item.model_dump(mode="json", exclude=excluded, exclude_none=True)
            if state.survey_step is not None and isinstance(item, SpanEvidence):
                row["duration_ms"] = (row.pop("end_ns") - row.pop("start_ns")) / 1e6
                row["sampled_self_ms"] = round(span_self_ms(item, spans), 3)
                row.pop("span_id", None)
                row.pop("parent_span_id", None)
                if state.request.baseline:
                    row["window_role"] = (
                        "baseline"
                        if item.start_ns < state.request.baseline.end_ns
                        else "incident"
                    )
            if state.request.baseline and isinstance(item, MetricEvidence):
                row["window_role"] = (
                    "baseline" if item.window == state.request.baseline else "incident"
                )
            if isinstance(item, MetricEvidence) and item.provenance.backend == "loki":
                row["count_basis"] = "Distinct trace IDs in the matching log result"
            for field in ("message", "name", "status_message", "text"):
                if row.get(field):
                    row[field] = row[field][: 480 if field == "text" else 240]
            rows.append(row)
        task = TASK[state.stage]
        if state.stage == "select" and state.request.runbooks:
            task += (
                " You may also choose runbooks. Set the service and a short keyword "
                "query in runbook_query. For other tools set runbook_query to null."
            )
        comparison = {}
        if state.stage == "report" and state.request.baseline:
            comparison["sampled_operation_changes"] = span_comparison(
                spans, state.request.baseline
            )
        return json.dumps(
            {
                "task": task,
                "request": state.request.model_dump(
                    mode="json",
                    exclude={"mode"} if state.request.mode == "replay" else None,
                    exclude_none=True,
                ),
                "interpretation": (
                    state.interpretation.model_dump(mode="json")
                    if state.interpretation
                    else None
                ),
                "last_issue": state.last_issue,
                "remaining": state.remaining,
                "evidence": rows,
                **comparison,
            },
            separators=(",", ":"),
        )

    async def _model[T: BaseModel](
        self, state: InvestigationState, schema: type[T]
    ) -> tuple[InvestigationState, T | None]:
        prompt = self._prompt(state)
        while state.attempts <= state.limits.retries:
            remaining = state.remaining
            minimum_cost = state.pricing.input_nanos + 16 * state.pricing.output_nanos
            report_reserve = int(
                state.survey_step is not None and state.stage == "select"
            )
            if remaining["model_calls"] <= report_reserve:
                return state.model_copy(
                    update={"last_issue": "model_call_budget"}
                ), None
            if remaining["tokens"] < 17:
                return state.model_copy(
                    update={"last_issue": "total_token_budget"}
                ), None
            if remaining["cost_nanos"] < minimum_cost:
                return state.model_copy(update={"last_issue": "cost_budget"}), None
            state = await self._persist(
                state.model_copy(
                    update={
                        "model_calls": state.model_calls + 1,
                        "attempts": state.attempts + 1,
                        "pending": PendingCall(kind="model"),
                    }
                ),
                "call_started",
            )
            started = perf_counter()
            reply = None
            retryable = False
            value = None
            try:
                async with asyncio.timeout(self._remaining(state)):
                    input_tokens = await self.model.count(prompt, schema)
                    output_tokens = output_allowance(
                        state.limits, state.pricing, state.charged, input_tokens
                    )
                    reserved = Usage(
                        input_tokens=input_tokens, output_tokens=output_tokens
                    )
                    state = await self._persist(
                        state.model_copy(
                            update={
                                "pending": PendingCall(kind="model", reserved=reserved),
                                "charged": add_usage(state.charged, reserved),
                            }
                        ),
                        "model_reserved",
                        usage=reserved,
                        estimated_cost_nanos=state.pricing.cost(reserved),
                    )
                    reply = await self.model.generate(prompt, schema, output_tokens)
                issue = reply.issue
                if reply.text is not None and issue is None:
                    value = schema.model_validate_json(reply.text)
                elif issue is None:
                    issue = "model_incomplete"
            except ModelFailure as error:
                issue, retryable = error.code, error.retryable
            except TimeoutError:
                issue = "wall_time_budget"
            except ValidationError:
                issue = "invalid_model_output"

            if state.pending is None:
                raise RuntimeError("Missing model reservation")
            reserved = state.pending.reserved
            usage = reply.usage if reply is not None else reserved
            charged = add_usage(subtract_usage(state.charged, reserved), usage)
            if (
                usage.input_tokens > reserved.input_tokens
                or usage.output_tokens > reserved.output_tokens
            ):
                issue, retryable = "model_usage_exceeded_reservation", False
            state = await self._persist(
                state.model_copy(
                    update={"pending": None, "charged": charged, "last_issue": issue}
                ),
                "call_finished",
                issue=issue,
                duration_ms=elapsed_ms(started),
                usage=usage,
                estimated_cost_nanos=state.pricing.cost(usage),
            )
            logger.info(
                "investigation=%s stage=%s model_attempt=%d input_tokens=%d "
                "output_tokens=%d estimated_cost_nanos=%d issue=%s",
                state.id,
                state.stage,
                state.model_calls,
                usage.input_tokens,
                usage.output_tokens,
                state.pricing.cost(usage),
                issue,
            )
            if issue is None:
                return state, value
            if not retryable or time_ns() >= state.deadline_ns:
                return state, None
        return state, None

    async def _interpret(self, node: GraphState) -> GraphState:
        state = await self._step(node["run"])
        if state.stage != "done":
            if state.survey_step is not None:
                return {"run": await self._advance(state, "select")}
            state, value = await self._model(state, Interpretation)
            state = (
                await self._advance(state, "select", interpretation=value)
                if value
                else await self._finish(state, reason=state.last_issue)
            )
        return {"run": state}

    async def _select(self, node: GraphState) -> GraphState:
        state = await self._step(node["run"])
        if state.stage == "done":
            return {"run": state}
        if state.tool_calls >= state.limits.tool_calls:
            return {"run": await self._advance(state, "report")}
        scheduled = survey_action(state)
        if scheduled is not None:
            return {
                "run": await self._advance(state, "collect", action=scheduled.action)
            }
        schema = RunbookAction if state.request.runbooks else Action
        state, action = await self._model(state, schema)
        if action is None:
            if (
                state.survey_step is not None
                and state.evidence
                and state.remaining["model_calls"]
            ):
                return {"run": await self._advance(state, "report")}
            return {"run": await self._finish(state, reason=state.last_issue)}
        if not self._allowed(state, action):
            if state.survey_step is not None and state.evidence:
                return {
                    "run": await self._advance(
                        state, "report", last_issue="invalid_tool_scope"
                    )
                }
            return {"run": await self._finish(state, reason="invalid_tool_scope")}
        stage = "report" if action.tool == "report" else "collect"
        return {"run": await self._advance(state, stage, action=action)}

    @staticmethod
    def _allowed(state: InvestigationState, action: Action | RunbookAction) -> bool:
        if isinstance(action, RunbookAction) and action.tool != "runbooks":
            if action.runbook_query is not None:
                return False
        if action.trace_id is not None and not any(
            getattr(item, "trace_id", None) == action.trace_id
            for item in state.evidence
        ):
            return False
        match action.tool:
            case "metrics":
                return (
                    action.service in state.request.services
                    and action.metric is not None
                    and action.trace_id is None
                )
            case "logs":
                return (
                    action.service in state.request.services and action.metric is None
                )
            case "runbooks":
                return (
                    isinstance(action, RunbookAction)
                    and state.request.runbooks
                    and action.service in state.request.services
                    and action.runbook_query is not None
                    and action.metric is None
                    and action.trace_id is None
                )
            case "trace":
                return (
                    action.service is None
                    and action.metric is None
                    and action.trace_id is not None
                )
            case "report":
                return (
                    action.service is None
                    and action.metric is None
                    and action.trace_id is None
                )

    async def _tool(
        self, state: InvestigationState, action: Action | RunbookAction
    ) -> tuple[tuple[Evidence, ...], bool]:
        scheduled = survey_action(state)
        survey = scheduled is not None and scheduled.action == action
        window = (
            scheduled.window
            if survey and scheduled is not None
            else state.request.window
        )
        if action.tool == "runbooks":
            if self.runbooks is None or not isinstance(action, RunbookAction):
                raise ValueError("Runbook search is not configured")
            hits = await self.runbooks.search(
                SearchQuery(text=action.runbook_query, service=action.service, limit=4)
            )
            return tuple(
                RunbookEvidence(
                    **hit.model_dump(exclude={"score", "keyword_rank", "vector_rank"}),
                    evidence_id=digest(hit.citation.model_dump_json())[:32],
                )
                for hit in hits[:4]
                if hit.service == action.service
            ), len(hits) > 4
        if action.tool == "metrics":
            result = await self.provider.summarize_metric(
                MetricQuery(service=action.service, metric=action.metric, window=window)
            )
        elif action.tool == "logs":
            result = await self.provider.search_logs(
                LogQuery(
                    service=action.service,
                    trace_id=action.trace_id,
                    window=window,
                    limit=SURVEY_LOG_LIMIT if survey else 8,
                )
            )
        else:
            result = await self.provider.lookup_trace(
                TraceQuery(trace_id=action.trace_id, limit=16 if survey else 20)
            )
        rows = tuple(
            item
            for item in result.items
            if item.service in state.request.services
            and item.provenance.mode == state.request.mode
            and (
                state.request.mode == "live"
                or item.provenance.dataset_id == state.request.dataset_id
            )
            and (
                not isinstance(item, SpanEvidence)
                or window.start_ns <= item.start_ns < window.end_ns
            )
        )
        if survey and action.tool == "logs":
            logs = tuple(
                item
                for item in rows
                if isinstance(item, LogEvidence)
                and item.service == action.service
                and window.start_ns <= item.timestamp_ns < window.end_ns
            )
            return sample_logs(
                logs, window, truncated=result.truncated
            ), result.truncated
        return rows, result.truncated

    async def _collect(self, node: GraphState) -> GraphState:
        state = await self._step(node["run"])
        if state.stage == "done":
            return {"run": state}
        action = state.action
        if (
            action is None
            or not self._allowed(state, action)
            or action.tool == "report"
        ):
            return {"run": await self._finish(state, reason="invalid_tool_scope")}
        scheduled = survey_action(state)
        while (
            state.attempts <= state.limits.retries
            and state.tool_calls < state.limits.tool_calls
        ):
            state = await self._persist(
                state.model_copy(
                    update={
                        "attempts": state.attempts + 1,
                        "tool_calls": state.tool_calls + 1,
                        "pending": PendingCall(kind="tool"),
                    }
                ),
                "call_started",
                action=action,
            )
            started = perf_counter()
            retryable = False
            items: tuple[Evidence, ...] = ()
            truncated = False
            try:
                async with asyncio.timeout(self._remaining(state)):
                    items, truncated = await self._tool(state, action)
                issue = None if items else "no_tool_evidence"
            except TelemetryToolError as error:
                issue, retryable = error.detail.code, error.detail.retryable
            except RunbookToolError as error:
                issue = f"runbook_{error.code}"
                retryable = error.code in {"timeout", "unavailable"}
            except TimeoutError:
                issue = "wall_time_budget"
            evidence = {item.evidence_id: item for item in state.evidence}
            new_ids = []
            for item in items:
                if item.evidence_id in evidence:
                    continue
                if len(evidence) >= EVIDENCE_CAP:
                    truncated = True
                    break
                evidence[item.evidence_id] = item
                new_ids.append(item.evidence_id)
            trace_ids = {getattr(item, "trace_id", None) for item in items}
            if action.trace_id:
                trace_ids.add(action.trace_id)
            duration = elapsed_ms(started)
            state = await self._persist(
                state.model_copy(
                    update={
                        "evidence": tuple(evidence.values()),
                        "pending": None,
                        "last_issue": issue,
                    }
                ),
                "call_finished",
                action=action,
                issue=issue,
                duration_ms=duration,
                evidence_ids=tuple(new_ids),
                trace_ids=tuple(sorted(trace_ids - {None})),
                truncated=truncated,
            )
            logger.info(
                "investigation=%s tool=%s attempt=%d duration_ms=%d issue=%s",
                state.id,
                action.tool,
                state.tool_calls,
                duration,
                issue,
            )
            if not retryable or time_ns() >= state.deadline_ns:
                break
        next_stage = (
            "report"
            if state.tool_calls >= state.limits.tool_calls
            or state.model_calls + 1 >= state.limits.model_calls
            else "select"
        )
        step = state.survey_step
        if scheduled is not None and scheduled.action == action:
            step = scheduled.slot + 1
        return {
            "run": await self._advance(state, next_stage, action=None, survey_step=step)
        }

    async def _report(self, node: GraphState) -> GraphState:
        state = await self._step(node["run"])
        if state.stage == "done":
            return {"run": state}
        if not state.evidence:
            return {"run": await self._finish(state, reason="insufficient_evidence")}
        evidence_ids = tuple(item.evidence_id for item in state.evidence)
        schema = (
            scoped_report_schema(evidence_ids)
            if state.request.mode == "live"
            else DraftReport
        )
        state, draft = await self._model(state, schema)
        if draft is None:
            return {"run": await self._finish(state, reason=state.last_issue)}
        evidence = {item.evidence_id: item for item in state.evidence}
        claims = (
            (*draft.findings, draft.conclusion) if draft.conclusion else draft.findings
        )
        if any(set(claim.evidence_ids) - evidence.keys() for claim in claims):
            return {
                "run": await self._finish(state, reason="invalid_evidence_citation")
            }
        conclusion_kinds = (
            {evidence[key].kind for key in draft.conclusion.evidence_ids}
            if draft.conclusion
            else set()
        )
        sufficient = len(conclusion_kinds) >= 2 and "runbook" not in conclusion_kinds
        report = Report(
            status="complete" if sufficient else "incomplete",
            reason=None if sufficient else "insufficient_evidence",
            conclusion=draft.conclusion if sufficient else None,
            findings=draft.findings,
            uncertainties=draft.uncertainties,
        )
        return {"run": await self._finish(state, report=report)}


def elapsed_ms(start: float) -> int:
    return round((perf_counter() - start) * 1000)


def add_usage(left: Usage, right: Usage) -> Usage:
    return Usage(
        input_tokens=left.input_tokens + right.input_tokens,
        output_tokens=left.output_tokens + right.output_tokens,
    )


def subtract_usage(left: Usage, right: Usage) -> Usage:
    return Usage(
        input_tokens=left.input_tokens - right.input_tokens,
        output_tokens=left.output_tokens - right.output_tokens,
    )
