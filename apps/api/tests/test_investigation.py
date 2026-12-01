import asyncio
import json
from time import time_ns

import pytest
from investigation_support import (
    CAPTURE_ID,
    WINDOW,
    MemoryStore,
    ScriptedModel,
    new_state,
)

from incident_api.investigation.graph import Investigator
from incident_api.investigation.models import DraftReport, Limits, Usage
from incident_api.investigation.responses import ModelFailure
from incident_api.telemetry.models import (
    SECOND_NS,
    ErrorCode,
    LogEvidence,
    Metric,
    MetricEvidence,
    Provenance,
    ProviderMode,
    Service,
    SpanEvidence,
    TelemetryToolError,
    ToolResult,
)

TRACE = "b" * 32


class FixtureTelemetry:
    def __init__(
        self, *, failures: int = 0, empty: bool = False, mode: ProviderMode = "replay"
    ) -> None:
        self.failures = failures
        self.empty = empty
        self.mode = mode
        self.calls: list[str] = []

    async def summarize_metric(self, query):
        self.calls.append("metrics")
        assert query.service == Service.PAYMENT
        assert query.window == WINDOW
        if self.failures:
            self.failures -= 1
            raise TelemetryToolError(ErrorCode.UNAVAILABLE, "fixture failure")
        if self.empty:
            return ToolResult()
        return ToolResult(
            items=(
                MetricEvidence(
                    evidence_id="1" * 32,
                    service=Service.PAYMENT,
                    metric=Metric.LATENCY,
                    window=WINDOW,
                    value=0.35,
                    unit="seconds",
                    provenance=Provenance(
                        mode=self.mode,
                        backend="prometheus",
                        locator="/metrics",
                        dataset_id=CAPTURE_ID,
                    ),
                ),
            )
        )

    async def search_logs(self, query):
        self.calls.append("logs")
        assert query.limit == 8
        if self.empty:
            return ToolResult()
        return ToolResult(
            items=(
                LogEvidence(
                    evidence_id="2" * 32,
                    service=Service.PAYMENT,
                    timestamp_ns=2 * SECOND_NS,
                    message="fixture completion",
                    trace_id=TRACE,
                    provenance=Provenance(
                        mode=self.mode,
                        backend="loki",
                        locator="/logs",
                        dataset_id=CAPTURE_ID,
                    ),
                ),
            )
        )

    async def lookup_trace(self, query):
        self.calls.append("trace")
        assert query.trace_id == TRACE
        assert query.limit == 20
        return ToolResult(
            items=(
                SpanEvidence(
                    evidence_id="3" * 32,
                    service=Service.PAYMENT,
                    trace_id=TRACE,
                    span_id="1" * 16,
                    name="fixture authorization",
                    start_ns=2 * SECOND_NS,
                    end_ns=3 * SECOND_NS,
                    span_kind="server",
                    span_status="unset",
                    provenance=Provenance(
                        mode=self.mode,
                        backend="tempo",
                        locator="/trace",
                        dataset_id=CAPTURE_ID,
                    ),
                ),
            )
        )


def run(provider=None, model=None, state=None):
    provider = provider or FixtureTelemetry()
    model = model or ScriptedModel()
    state = state or new_state()
    store = MemoryStore(state)
    driver = Investigator(provider, model, store, CAPTURE_ID)
    result = asyncio.run(driver.run(state))
    assert result == store.snapshot
    assert result.stage == "done"
    assert result.report is not None
    assert result.pending is None
    return result, store.events


def test_investigator_correlates_and_cites_three_signals() -> None:
    provider = FixtureTelemetry()
    result, events = run(provider)
    assert provider.calls == ["metrics", "logs", "trace"]
    assert result.report.status == "complete"
    assert result.report.conclusion.evidence_ids == ("1" * 32, "2" * 32, "3" * 32)
    assert result.interpretation.hypotheses
    assert result.model_calls == 6
    assert result.charged == Usage(input_tokens=540, output_tokens=60)
    assert result.tool_calls == 3
    assert any(
        event.trace_ids == (TRACE,) and event.duration_ms is not None
        for event in events
    )
    assert any(event.estimated_cost_nanos == 2800 for event in events)


@pytest.mark.parametrize(
    ("limits", "reason"),
    [
        (Limits(steps=1), "step_budget"),
        (Limits(model_calls=1), "model_call_budget"),
        (Limits(total_tokens=32), "total_token_budget"),
        (Limits(input_tokens=50), "input_token_budget"),
        (Limits(cost_nanos=3000), "cost_budget"),
    ],
)
def test_budget_exhaustion_produces_an_incomplete_report(limits, reason) -> None:
    model = ScriptedModel()
    result, _ = run(model=model, state=new_state(limits))
    assert result.report.reason == reason
    assert result.report.status == "incomplete"
    assert not result.evidence
    if reason.endswith("token_budget") or reason == "cost_budget":
        assert model.counts == 1
        assert model.generations == 0
        assert result.charged.total == 0


def test_expired_deadline_starts_no_actions() -> None:
    state = new_state().model_copy(update={"deadline_ns": time_ns() - 1})
    result, _ = run(state=state)
    assert result.report.reason == "wall_time_budget"
    assert result.steps == result.model_calls == result.tool_calls == 0


def test_inflight_wall_timeout_ends_model_attempt() -> None:
    class SlowModel(ScriptedModel):
        async def generate(self, _prompt, _schema, _output_tokens):
            await asyncio.sleep(10)
            pytest.fail("Deadline did not cancel the model call")

    result, _ = run(model=SlowModel(), state=new_state(Limits(seconds=1)))
    assert result.report.reason == "wall_time_budget"
    assert result.model_calls == 1
    assert result.charged == Usage(input_tokens=100, output_tokens=900)


def test_tool_retry_counts_toward_budget() -> None:
    provider = FixtureTelemetry(failures=1)
    result, events = run(provider)
    assert provider.calls == ["metrics", "metrics", "logs", "trace"]
    assert result.tool_calls == 4
    assert result.report.status == "complete"
    assert any(
        event.issue == "unavailable" and event.action.tool == "metrics"
        for event in events
    )


def test_model_retry_conservatively_keeps_uncertain_reservation() -> None:
    class FailingOnce(ScriptedModel):
        failed = False

        async def generate(self, prompt, schema, output_tokens):
            if not self.failed:
                self.failed = True
                raise ModelFailure("model_unavailable", retryable=True)
            return await super().generate(prompt, schema, output_tokens)

    result, events = run(model=FailingOnce())
    assert result.report.status == "complete"
    assert result.model_calls == 7
    assert result.charged == Usage(input_tokens=640, output_tokens=960)
    assert any(
        event.issue == "model_unavailable" and event.usage.output_tokens == 900
        for event in events
    )


def test_tool_budget_stops_followups_and_yields_incomplete() -> None:
    result, _ = run(state=new_state(Limits(tool_calls=1)))
    assert result.tool_calls == 1
    assert result.report.status == "incomplete"
    assert result.report.reason == "insufficient_evidence"


def test_report_rejects_ids_absent_from_evidence() -> None:
    result, _ = run(model=ScriptedModel(invalid_citation=True))
    assert result.report.status == "incomplete"
    assert result.report.reason == "invalid_evidence_citation"
    assert result.report.conclusion is None
    assert len(result.evidence) == 3


@pytest.mark.parametrize("invalid_citation", [False, True])
def test_live_report_constrains_citations_and_checks_returned_ids(invalid_citation):
    class ScopedModel(ScriptedModel):
        def check_scope(self, prompt, schema):
            if issubclass(schema, DraftReport):
                ids = [row["evidence_id"] for row in json.loads(prompt)["evidence"]]
                assert len(ids) == 3
                claim = schema.model_json_schema()["$defs"]["Claim"]["properties"]
                assert claim["evidence_ids"]["items"] == {"type": "string", "enum": ids}

        async def count(self, prompt, schema):
            self.check_scope(prompt, schema)
            return await super().count(prompt, schema)

        async def generate(self, prompt, schema, output_tokens):
            self.check_scope(prompt, schema)
            return await super().generate(prompt, schema, output_tokens)

    state = new_state()
    state = state.model_copy(
        update={"request": state.request.model_copy(update={"mode": "live"})}
    )
    model = ScopedModel(invalid_citation=invalid_citation)
    result, _ = run(FixtureTelemetry(mode="live"), state=state, model=model)
    if invalid_citation:
        assert result.report.reason == "invalid_evidence_citation"
        assert result.report.conclusion is None
    else:
        assert result.report.status == "complete"
        assert result.report.conclusion.evidence_ids == ("1" * 32, "2" * 32, "3" * 32)


def test_empty_tools_cannot_produce_a_diagnosis() -> None:
    provider = FixtureTelemetry(empty=True)
    result, _ = run(provider, ScriptedModel(actions=["metrics", "logs", "report"]))
    assert result.report.reason == "insufficient_evidence"
    assert result.report.conclusion is None
    assert provider.calls == ["metrics", "logs"]


def test_unobserved_trace_id_is_rejected_before_tool_call() -> None:
    provider = FixtureTelemetry()
    result, _ = run(provider, ScriptedModel(actions=["trace"]))
    assert result.report.reason == "invalid_tool_scope"
    assert not provider.calls
