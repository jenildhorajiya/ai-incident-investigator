"""Deterministic model for run and recovery tests."""

import json
from time import time_ns
from uuid import uuid4

from pydantic import BaseModel

from incident_api.investigation.models import (
    Action,
    DraftReport,
    Interpretation,
    InvestigationRequest,
    InvestigationState,
    Limits,
    Pricing,
    ProgressEvent,
    RunbookAction,
    Usage,
)
from incident_api.investigation.responses import ModelReply
from incident_api.telemetry.models import SECOND_NS, Service, TimeWindow

CAPTURE_ID = "a" * 32
WINDOW = TimeWindow(start_ns=SECOND_NS, end_ns=20 * SECOND_NS)


def new_state(
    limits: Limits | None = None,
    *,
    dataset_id: str = CAPTURE_ID,
    window: TimeWindow = WINDOW,
) -> InvestigationState:
    limits = limits or Limits()
    return InvestigationState(
        id=uuid4(),
        request=InvestigationRequest(
            question="Why was checkout slow?",
            dataset_id=dataset_id,
            services=tuple(Service),
            window=window,
        ),
        model="test-model",
        pricing=Pricing(input_nanos=20, output_nanos=100),
        limits=limits,
        deadline_ns=time_ns() + limits.seconds * SECOND_NS,
    )


class MemoryStore:
    def __init__(self, state: InvestigationState) -> None:
        self.snapshot = state
        self.events: list[ProgressEvent] = []

    async def save(
        self, state: InvestigationState, event: ProgressEvent
    ) -> InvestigationState:
        assert self.snapshot.revision == state.revision
        state = state.model_copy(update={"revision": state.revision + 1})
        self.snapshot = InvestigationState.model_validate_json(state.model_dump_json())
        self.events.append(event)
        return self.snapshot


class ScriptedModel:
    name = "test-model"

    def __init__(
        self,
        *,
        actions: list[str] | None = None,
        invalid_citation: bool = False,
    ) -> None:
        self.actions = iter(
            actions if actions is not None else ["metrics", "logs", "trace", "report"]
        )
        self.invalid_citation = invalid_citation
        self.counts = 0
        self.generations = 0

    async def count(self, _prompt: str, _schema: type[BaseModel]) -> int:
        self.counts += 1
        return 100

    async def generate(
        self, prompt: str, schema: type[BaseModel], output_tokens: int
    ) -> ModelReply:
        self.generations += 1
        assert output_tokens >= 16
        evidence = json.loads(prompt)["evidence"]
        if schema is Interpretation:
            output = {
                "objective": "Check for increased duration on the checkout path",
                "hypotheses": ["Payment calls may account for the duration"],
            }
        elif schema in (Action, RunbookAction):
            tool = next(self.actions)
            output = {"tool": tool, "service": None, "metric": None, "trace_id": None}
            if tool in {"logs", "metrics", "runbooks"}:
                output["service"] = "payment-service"
            if schema is RunbookAction:
                output["runbook_query"] = (
                    "slow authorization" if tool == "runbooks" else None
                )
            if tool == "metrics":
                output["metric"] = "latency"
            elif tool == "trace":
                output["trace_id"] = next(
                    (row["trace_id"] for row in evidence if row.get("trace_id")),
                    "1" * 32,
                )
        else:
            assert issubclass(schema, DraftReport)
            ids = list(
                {item["kind"]: item["evidence_id"] for item in evidence}.values()
            )
            if self.invalid_citation:
                ids.append("f" * 32)
            output = {
                "conclusion": {
                    "statement": "Payment telemetry was observed.",
                    "evidence_ids": ids,
                },
                "findings": [],
                "uncertainties": ["The test model does not establish a root cause."],
            }
        return ModelReply(json.dumps(output), Usage(input_tokens=90, output_tokens=10))
