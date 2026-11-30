"""Runbook retrieval supplies cited guidance without replacing telemetry evidence."""

import asyncio
import json

from investigation_support import CAPTURE_ID, MemoryStore, ScriptedModel, new_state
from test_investigation import FixtureTelemetry

from incident_api.investigation.graph import Investigator
from incident_api.investigation.models import (
    DraftReport,
    RunbookAction,
    RunbookEvidence,
)
from incident_api.investigation.responses import ModelReply
from incident_api.runbooks.models import Citation, SearchHit, SearchQuery


class LocalRunbooks:
    def __init__(self) -> None:
        self.calls: list[SearchQuery] = []

    async def search(self, query: SearchQuery) -> tuple[SearchHit, ...]:
        self.calls.append(query)
        return (
            SearchHit(
                citation=Citation(
                    slug="payment-authorization",
                    version=2,
                    section="slow-authorization",
                    chunk=1,
                    sha256="a" * 64,
                ),
                service="payment-service",
                title="Payment",
                section_title="Slow authorization",
                tags=("latency",),
                text="Compare the payment span with its caller.",
                score=1 / 61,
                keyword_rank=1,
                vector_rank=None,
            ),
        )


class GuidanceModel(ScriptedModel):
    async def generate(self, prompt, schema, output_tokens):
        reply = await super().generate(prompt, schema, output_tokens)
        if schema is not DraftReport:
            return reply
        report = json.loads(reply.text)
        evidence = json.loads(prompt)["evidence"]
        runbook = next(row for row in evidence if row["kind"] == "runbook")
        assert runbook["citation"]["version"] == 2
        report["conclusion"]["evidence_ids"].remove(runbook["evidence_id"])
        report["findings"] = [
            {
                "statement": "Compare the payment span with its caller.",
                "evidence_ids": [runbook["evidence_id"]],
            }
        ]
        return ModelReply(json.dumps(report), reply.usage)


def test_cites_versioned_runbook_guidance() -> None:
    assert "runbook_query" in RunbookAction.model_json_schema()["required"]
    runbooks = LocalRunbooks()
    state = new_state()
    state = state.model_copy(
        update={"request": state.request.model_copy(update={"runbooks": True})}
    )
    model = GuidanceModel(actions=["metrics", "runbooks", "logs", "report"])
    store = MemoryStore(state)
    result = asyncio.run(
        Investigator(
            FixtureTelemetry(), model, store, CAPTURE_ID, runbooks=runbooks
        ).run(state)
    )
    assert runbooks.calls == [
        SearchQuery(text="slow authorization", service="payment-service", limit=4)
    ]
    assert result.report.status == "complete"
    runbook = next(
        row for row in store.snapshot.evidence if isinstance(row, RunbookEvidence)
    )
    assert runbook.citation.section == "slow-authorization"
    assert result.report.findings[0].evidence_ids == (runbook.evidence_id,)
    assert runbook.evidence_id not in result.report.conclusion.evidence_ids
    assert result.tool_calls == 3


def test_runbook_and_one_signal_cannot_establish_incident_cause() -> None:
    runbooks = LocalRunbooks()
    state = new_state()
    state = state.model_copy(
        update={"request": state.request.model_copy(update={"runbooks": True})}
    )
    model = ScriptedModel(actions=["metrics", "runbooks", "report"])
    result = asyncio.run(
        Investigator(
            FixtureTelemetry(),
            model,
            MemoryStore(state),
            CAPTURE_ID,
            runbooks=runbooks,
        ).run(state)
    )
    assert result.report.status == "incomplete"
    assert result.report.conclusion is None


def test_existing_replay_does_not_search_runbooks_without_opt_in() -> None:
    state = new_state()
    runbooks = LocalRunbooks()
    result = asyncio.run(
        Investigator(
            FixtureTelemetry(),
            ScriptedModel(),
            MemoryStore(state),
            CAPTURE_ID,
            runbooks=runbooks,
        ).run(state)
    )
    assert result.report.status == "complete"
    assert not runbooks.calls
