"""Contracts for the benchmark and its versioned result rows."""

from enum import StrEnum
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field

from incident_api.investigation.models import DraftReport, Usage
from incident_api.telemetry.models import Record, Service, TimeWindow


class Cause(StrEnum):
    LATENCY = "dependency-latency"
    DATABASE = "database-saturation"
    FAILURE = "service-failure"
    CACHE = "cache-failure"
    LOAD = "increased-load"
    CONFIGURATION = "configuration-regression"


class Strategy(StrEnum):
    RULES = "rules"
    SINGLE_PASS = "single-pass"
    AGENT = "agent"


class Diagnosis(Record):
    cause: Cause | None
    affected_services: Annotated[tuple[Service, ...], Field(max_length=4)]


class EvaluationDraft(DraftReport):
    diagnosis: Diagnosis


class Task(Record):
    dataset_id: str
    baseline: TimeWindow
    incident: TimeWindow
    question: str = (
        "Investigate the recorded checkout incident. Identify the most likely cause "
        "and directly affected services, and cite the observed evidence."
    )


class TrialRow(Record):
    schema_version: Literal[1] = 1
    benchmark_id: UUID
    run_id: UUID
    scenario_id: Cause
    dataset_id: str
    manifest_sha256: str
    seed: int
    repetition: int
    strategy: Strategy
    status: Literal["complete", "incomplete", "failed", "unavailable"]
    failure_reason: str | None = None
    expected_services: tuple[Service, ...]
    predicted_cause: Cause | None = None
    predicted_services: tuple[Service, ...] = ()
    root_cause_correct: bool | None = None
    affected_services_correct: bool | None = None
    evidence_supported: bool | None = None
    valid_citations: int = 0
    total_citations: int = 0
    evidence_count: int | None = None
    model_calls: int | None = None
    tool_calls: int | None = None
    productive_tool_calls: int | None = None
    latency_ms: float | None = None
    usage: Usage | None = None
    reported_usage: Usage | None = None
    estimated_cost_nanos: int | None = None
    model_requested: str | None = None
    models_reported: tuple[str, ...] = ()
