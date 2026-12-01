"""Export a reviewed local replay and its stored investigation for the dashboard."""

import argparse
import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from incident_api.evaluation.models import Strategy, Task
from incident_api.evaluation.strategies import execute_trial
from incident_api.investigation.models import (
    InvestigationState,
    Limits,
    ProgressEvent,
    Report,
)
from incident_api.telemetry.models import SECOND_NS, Metric, MetricQuery, Service
from incident_api.telemetry.replay import ReplayTelemetryProvider

from .views import RunView, event_view, evidence_view, run_view


async def recording_telemetry(
    provider: ReplayTelemetryProvider, services: tuple[Service, ...]
) -> dict:
    baseline = provider.recorded_window("baseline")
    incident = provider.recorded_window("incident")
    comparison = []
    for service in services:
        for name, scope in (("baseline", baseline), ("incident", incident)):
            result = await provider.summarize_metric(
                MetricQuery(service=service, metric=Metric.LATENCY, window=scope)
            )
            comparison.extend(
                {"window": name, **evidence_view(item).model_dump(mode="json")}
                for item in result.items
            )
    return {
        "id": provider.dataset_id,
        "recorded_at": datetime.fromtimestamp(
            incident.start_ns / SECOND_NS, UTC
        ).isoformat(timespec="seconds"),
        "comparison": comparison,
    }


async def export(capture: Path, stored_run: Path) -> dict:
    provider = ReplayTelemetryProvider(capture)
    saved = json.loads(stored_run.read_bytes())
    state = InvestigationState.model_validate(saved["state"])
    window = provider.recorded_window("incident")
    if (
        state.request.mode != "replay"
        or state.request.dataset_id != provider.dataset_id
        or state.request.window != window
        or state.report is None
        or state.report.status != "complete"
    ):
        raise ValueError("A complete stored report from this recording is required")
    evidence_ids = {item.evidence_id for item in state.evidence}
    claims = (*state.report.findings, state.report.conclusion)
    if any(claim and set(claim.evidence_ids) - evidence_ids for claim in claims):
        raise ValueError("Report references missing evidence")
    for item in state.evidence:
        if item.kind == "runbook" or item.provenance.dataset_id != provider.dataset_id:
            raise ValueError("Evidence is outside the approved recording")
    return {
        **await recording_telemetry(provider, state.request.services),
        "question": state.request.question,
        "model": state.model,
        "investigation_id": str(state.id),
        "run": run_view(state).model_dump(mode="json"),
        "events": [
            event_view(
                sequence, ProgressEvent.model_validate(event), public_replay=True
            ).model_dump(mode="json")
            for sequence, event in enumerate(saved["progress"])
        ],
    }


async def export_rules(capture: Path) -> dict:
    """Export a complete rules report with its cited evidence from a replay capture."""
    provider = ReplayTelemetryProvider(capture)
    task = Task(
        dataset_id=provider.dataset_id,
        baseline=provider.recorded_window("baseline"),
        incident=provider.recorded_window("incident"),
    )
    trial = await execute_trial(
        Strategy.RULES,
        provider,
        task,
        uuid4(),
        model=None,
        pricing=None,
        limits=Limits(),
    )
    if (
        trial.status != "complete"
        or trial.draft is None
        or trial.draft.conclusion is None
    ):
        raise ValueError("A complete rules report from this recording is required")
    draft = trial.draft
    cited = dict.fromkeys(
        key
        for claim in (draft.conclusion, *draft.findings)
        for key in claim.evidence_ids
    )
    run = RunView(
        status="finished",
        report=Report(
            status="complete",
            conclusion=draft.conclusion,
            findings=draft.findings,
            uncertainties=draft.uncertainties,
        ),
        evidence=tuple(evidence_view(trial.bundle.evidence[key]) for key in cited),
    )
    return {
        **await recording_telemetry(provider, tuple(Service)),
        "question": task.question,
        "model": None,
        "investigation_id": None,
        "run": run.model_dump(mode="json"),
        "events": [],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument("stored_run", type=Path, nargs="?")
    parser.add_argument("output", type=Path)
    parser.add_argument("--rules", action="store_true")
    args = parser.parse_args()
    if args.rules:
        if args.stored_run is not None:
            parser.error("Remove the stored run path when using --rules")
        bundle = asyncio.run(export_rules(args.capture))
    else:
        if args.stored_run is None:
            parser.error("A stored run path is required")
        bundle = asyncio.run(export(args.capture, args.stored_run))
    args.output.write_text(json.dumps(bundle, indent=2) + "\n")


if __name__ == "__main__":
    main()
