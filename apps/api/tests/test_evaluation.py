"""Credential-free comparison smoke tests."""

import asyncio
import csv
import json
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import BaseModel

from incident_api.evaluation.dataset import Case, Labels, load_holdout
from incident_api.evaluation.models import Cause, EvaluationDraft, Strategy, Task
from incident_api.evaluation.output_limit import compare_limits
from incident_api.evaluation.runner import benchmark, write_artifacts
from incident_api.evaluation.scoring import aggregate, score_trial
from incident_api.evaluation.strategies import execute_trial
from incident_api.investigation.models import (
    Action,
    Interpretation,
    Limits,
    Pricing,
    Usage,
)
from incident_api.investigation.responses import ModelFailure, ModelReply
from incident_api.telemetry.models import (
    SECOND_NS,
    LogEvidence,
    LogQuery,
    MetricEvidence,
    MetricQuery,
    Provenance,
    Service,
    SpanEvidence,
    TimeWindow,
    ToolResult,
    TraceQuery,
)

TRACE_ID = "a" * 32
DATASET_ID = "b" * 32
SECRET_LABEL = "private evaluator annotation marker"
BASELINE = TimeWindow(start_ns=SECOND_NS, end_ns=10 * SECOND_NS)
INCIDENT = TimeWindow(start_ns=11 * SECOND_NS, end_ns=20 * SECOND_NS)
PRICING = Pricing(input_nanos=1, output_nanos=1)


class FixtureProvider:
    async def summarize_metric(self, query: MetricQuery) -> ToolResult[MetricEvidence]:
        return ToolResult(
            items=(
                MetricEvidence(
                    evidence_id="1" * 32,
                    service=query.service,
                    provenance=Provenance(
                        mode="replay",
                        backend="prometheus",
                        locator="fixture",
                        dataset_id=DATASET_ID,
                    ),
                    metric=query.metric,
                    window=query.window,
                    value=0.35,
                    unit="seconds",
                ),
            )
        )

    async def search_logs(self, query: LogQuery) -> ToolResult[LogEvidence]:
        return ToolResult(
            items=(
                LogEvidence(
                    evidence_id="2" * 32 if query.window == INCIDENT else "3" * 32,
                    service=query.service,
                    provenance=Provenance(
                        mode="replay",
                        backend="loki",
                        locator="fixture",
                        dataset_id=DATASET_ID,
                    ),
                    timestamp_ns=query.window.start_ns + 1,
                    message="checkout complete",
                    trace_id=TRACE_ID,
                    http_status=200,
                ),
            )
        )

    async def lookup_trace(self, query: TraceQuery) -> ToolResult[SpanEvidence]:
        return ToolResult(
            items=(
                SpanEvidence(
                    evidence_id="4" * 32,
                    service=Service.PAYMENT,
                    provenance=Provenance(
                        mode="replay",
                        backend="tempo",
                        locator="fixture",
                        dataset_id=DATASET_ID,
                    ),
                    trace_id=query.trace_id,
                    span_id="5" * 16,
                    name="POST /authorizations",
                    start_ns=INCIDENT.start_ns + 1,
                    end_ns=INCIDENT.start_ns + SECOND_NS,
                    span_kind="server",
                    span_status="ok",
                ),
            )
        )


class FixtureModel:
    name = "fixture-model"

    def __init__(self, *, broken_citation: bool = False, fail: bool = False) -> None:
        self.actions = iter(("metrics", "logs", "trace", "report"))
        self.broken_citation = broken_citation
        self.fail = fail
        self.counts = 0
        self.calls = 0

    async def count(self, prompt: str, _schema: type[BaseModel]) -> int:
        assert SECRET_LABEL not in prompt
        assert '"seed"' not in prompt and '"scenario_id"' not in prompt
        self.counts += 1
        return 100

    async def generate(
        self, prompt: str, schema: type[BaseModel], output_tokens: int
    ) -> ModelReply:
        assert SECRET_LABEL not in prompt and output_tokens >= 16
        self.calls += 1
        if self.fail:
            raise ModelFailure("model_unavailable", retryable=True)
        if schema is Interpretation:
            content = {
                "objective": "Check Payment timings",
                "hypotheses": ["Slow authorization"],
            }
        elif schema is Action:
            tool = next(self.actions)
            content = {
                "tool": tool,
                "service": "payment-service" if tool in {"logs", "metrics"} else None,
                "metric": "latency" if tool == "metrics" else None,
                "trace_id": TRACE_ID if tool == "trace" else None,
            }
        else:
            assert issubclass(schema, EvaluationDraft)
            items = json.loads(prompt.split("\nOutput diagnosis.cause")[0])["evidence"]
            if schema is not EvaluationDraft:
                claim = schema.model_json_schema()["$defs"]["Claim"]["properties"]
                assert claim["evidence_ids"]["items"]["enum"] == [
                    row["evidence_id"] for row in items
                ]
                assert {
                    row["window_role"] for row in items if "window_role" in row
                } == {"baseline", "incident"}
            span = next(item for item in items if item["kind"] == "span")
            log = next(item for item in items if item["kind"] == "log")
            content = {
                "conclusion": {
                    "statement": "The sampled authorization span was slow.",
                    "evidence_ids": [
                        "f" * 32 if self.broken_citation else span["evidence_id"],
                        log["evidence_id"],
                    ],
                },
                "diagnosis": {
                    "cause": Cause.LATENCY,
                    "affected_services": [Service.PAYMENT],
                },
                "findings": [],
                "uncertainties": [],
            }
        return ModelReply(
            json.dumps(content),
            Usage(input_tokens=100, output_tokens=16),
            model_version="fixture-snapshot",
        )


@pytest.fixture
def case() -> Case:
    return Case(
        labels=Labels(
            schema_version=1,
            run_id=DATASET_ID,
            manifest_sha256="c" * 64,
            scenario=Cause.LATENCY,
            seed=73,
            affected_services=(Service.PAYMENT,),
            expected_cause=SECRET_LABEL,
            expected_observable=SECRET_LABEL,
            command=SECRET_LABEL,
            recovery_status=200,
        ),
        provider=FixtureProvider(),
        task=Task(dataset_id=DATASET_ID, baseline=BASELINE, incident=INCIDENT),
    )


@pytest.mark.parametrize("strategy", list(Strategy))
def test_strategy_executes_and_scores_without_label_access(
    case: Case, strategy: Strategy
) -> None:
    model = FixtureModel()
    run_id = uuid4()
    trial = asyncio.run(
        execute_trial(
            strategy,
            case.provider,
            case.task,
            run_id,
            model=model if strategy != Strategy.RULES else None,
            pricing=PRICING,
            limits=Limits(),
        )
    )
    row = score_trial(case, strategy, uuid4(), run_id, 1, trial=trial)
    assert row.status == "complete", row.failure_reason
    assert (
        row.root_cause_correct
        and row.affected_services_correct
        and row.evidence_supported
    )
    assert row.valid_citations == row.total_citations == 2
    assert row.productive_tool_calls > 0
    assert (
        row.estimated_cost_nanos
        == {Strategy.RULES: 0, Strategy.SINGLE_PASS: 116, Strategy.AGENT: 464}[strategy]
    )
    assert row.models_reported == (
        () if strategy == Strategy.RULES else ("fixture-snapshot",)
    )


def test_failed_attempts_keep_reserved_cost_and_count_in_denominators(
    case: Case,
) -> None:
    model = FixtureModel(fail=True)
    run_id = uuid4()
    trial = asyncio.run(
        execute_trial(
            Strategy.SINGLE_PASS,
            case.provider,
            case.task,
            run_id,
            model=model,
            pricing=PRICING,
            limits=Limits(),
        )
    )
    row = score_trial(case, Strategy.SINGLE_PASS, uuid4(), run_id, 1, trial=trial)
    assert row.status == "failed" and row.failure_reason == "model_unavailable"
    assert row.usage == Usage(input_tokens=100, output_tokens=900)
    assert row.reported_usage == Usage()
    summary = aggregate([row])["single-pass"]
    assert summary["completion_rate"] == summary["root_cause_accuracy"] == 0
    assert summary["evidence_support"] is None
    assert summary["attempted_runs"] == 1 and summary["estimated_cost_nanos"] == 1000


def test_unknown_citation_and_unmeasured_model_modes(
    case: Case, tmp_path: Path
) -> None:
    bad = asyncio.run(
        execute_trial(
            Strategy.AGENT,
            case.provider,
            case.task,
            uuid4(),
            model=FixtureModel(broken_citation=True),
            pricing=PRICING,
            limits=Limits(),
        )
    )
    row = score_trial(case, Strategy.AGENT, uuid4(), uuid4(), 1, trial=bad)
    assert (
        row.status == "incomplete" and row.failure_reason == "invalid_evidence_citation"
    )
    assert row.valid_citations == 1 and row.total_citations == 2
    assert row.evidence_supported is False

    report, rows = asyncio.run(
        benchmark(
            [case],
            2,
            Limits(),
            model=None,
            pricing=None,
            campaign_cost_nanos=0,
        )
    )
    assert report["aggregates"]["agent"]["root_cause_accuracy"] is None
    assert report["aggregates"]["single-pass"]["estimated_cost_nanos"] is None
    assert report["retrieval_recall"]["query_count"] == 8
    output = tmp_path / "measured"
    write_artifacts(output, report, rows)
    assert "private evaluator annotation" not in (output / "results.json").read_text()
    with (output / "results.csv").open() as stream:
        csv_rows = list(csv.DictReader(stream))
    json_rows = json.loads((output / "results.json").read_bytes())["runs"]
    assert len(csv_rows) == len(json_rows) == 6
    assert {row["run_id"] for row in csv_rows} == {row["run_id"] for row in json_rows}
    assert len({row["run_id"] for row in json_rows}) == len(json_rows)
    assert {row["repetition"] for row in json_rows} == {1, 2}
    with pytest.raises(ValueError, match="new benchmark"):
        write_artifacts(output, report, rows)


@pytest.mark.parametrize("strategy", [Strategy.SINGLE_PASS, Strategy.AGENT])
@pytest.mark.parametrize(
    "reason", ["no_conclusion", "missing_diagnosis", "insufficient_signal_diversity"]
)
def test_evaluation_records_why_a_draft_is_incomplete(
    case: Case, strategy: Strategy, reason: str
) -> None:
    class IncompleteModel(FixtureModel):
        async def generate(
            self, prompt: str, schema: type[BaseModel], output_tokens: int
        ) -> ModelReply:
            reply = await super().generate(prompt, schema, output_tokens)
            if not issubclass(schema, EvaluationDraft):
                return reply
            assert reply.text is not None
            assert "at least two different telemetry signals" in prompt
            draft = json.loads(reply.text)
            if reason == "no_conclusion":
                draft["conclusion"] = None
            elif reason == "missing_diagnosis":
                draft["diagnosis"]["cause"] = None
            else:
                draft["conclusion"]["evidence_ids"] = draft["conclusion"][
                    "evidence_ids"
                ][:1]
            return replace(reply, text=json.dumps(draft))

    trial = asyncio.run(
        execute_trial(
            strategy,
            case.provider,
            case.task,
            uuid4(),
            model=IncompleteModel(),
            pricing=PRICING,
            limits=Limits(output_tokens=1800),
        )
    )
    assert trial.status == "incomplete"
    assert trial.reason == reason


def test_campaign_cap_stops_later_model_calls(case: Case) -> None:
    model = FixtureModel()
    _, rows = asyncio.run(
        benchmark(
            [case],
            1,
            Limits(),
            model=model,
            pricing=PRICING,
            campaign_cost_nanos=116,
        )
    )
    assert model.counts == model.calls == 1
    assert [row.status for row in rows] == ["complete", "complete", "unavailable"]
    assert rows[-1].failure_reason == "campaign_budget"
    assert (rows[1].estimated_cost_nanos or 0) == 116


def test_scoring_distinguishes_existence_support_and_correctness(case: Case) -> None:
    trial = asyncio.run(
        execute_trial(
            Strategy.RULES,
            case.provider,
            case.task,
            uuid4(),
            model=None,
            pricing=None,
            limits=Limits(),
        )
    )
    assert trial.draft is not None
    draft = trial.draft.model_copy(
        update={
            "diagnosis": trial.draft.diagnosis.model_copy(update={"cause": Cause.LOAD}),
        }
    )
    trial = replace(trial, draft=draft)
    row = score_trial(case, Strategy.RULES, uuid4(), uuid4(), 1, trial=trial)
    assert not row.root_cause_correct and not row.evidence_supported
    assert row.valid_citations == row.total_citations == 2


def test_development_seed_cannot_be_scored_as_holdout(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="reserved for development"):
        load_holdout(tmp_path, 42)


def test_output_limit_canary_changes_only_the_cap(case: Case) -> None:
    class LimitModel(FixtureModel):
        requests: list[tuple[str, type[BaseModel], int]] = []

        async def generate(self, prompt, schema, output_tokens):
            self.requests.append((prompt, schema, output_tokens))
            if output_tokens == 900:
                return ModelReply(
                    None,
                    Usage(input_tokens=100, output_tokens=900),
                    issue="model_output_limit",
                    model_version="fixture-snapshot",
                )
            return await super().generate(prompt, schema, output_tokens)

    model = LimitModel()
    rows = asyncio.run(compare_limits(case.provider, case.task, model, PRICING))
    assert [request[2] for request in model.requests] == [900, 1800]
    assert model.requests[0][:2] == model.requests[1][:2]
    assert rows[0]["status"] == "incomplete"
    assert rows[0]["failure_reason"] == "model_output_limit"
    assert rows[0]["reported_usage"]["output_tokens"] == 900
    assert rows[1]["status"] == "complete"
    assert rows[1]["failure_reason"] is None


def test_output_limit_canary_checks_affordability_before_requests(case: Case) -> None:
    model = FixtureModel()
    with pytest.raises(ValueError, match="cannot fit both output limits"):
        asyncio.run(
            compare_limits(
                case.provider,
                case.task,
                model,
                Pricing(input_nanos=1000, output_nanos=3000),
            )
        )
    assert model.counts == model.calls == 0
