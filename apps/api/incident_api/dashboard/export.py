"""Export a reviewed local replay and its stored investigation for the dashboard."""

import argparse
import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path

from incident_api.investigation.models import InvestigationState, ProgressEvent
from incident_api.telemetry.models import SECOND_NS, Metric, MetricQuery
from incident_api.telemetry.replay import ReplayTelemetryProvider

from .views import event_view, evidence_view, run_view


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
    baseline = provider.recorded_window("baseline")
    comparison = []
    for service in state.request.services:
        for name, scope in (("baseline", baseline), ("incident", window)):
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
            window.start_ns / SECOND_NS, UTC
        ).isoformat(timespec="seconds"),
        "question": state.request.question,
        "model": state.model,
        "investigation_id": str(state.id),
        "run": run_view(state).model_dump(mode="json"),
        "comparison": comparison,
        "events": [
            event_view(
                sequence, ProgressEvent.model_validate(event), public_replay=True
            ).model_dump(mode="json")
            for sequence, event in enumerate(saved["progress"])
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument("stored_run", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    bundle = asyncio.run(export(args.capture, args.stored_run))
    args.output.write_text(json.dumps(bundle, indent=2) + "\n")


if __name__ == "__main__":
    main()
