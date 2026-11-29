"""Read the six Phase 2 capture fixtures through the offline provider."""

import asyncio
import json
import os
import socket
from pathlib import Path

import pytest

from incident_api.telemetry import ReplayTelemetryProvider
from incident_api.telemetry.models import (
    LogQuery,
    Metric,
    MetricQuery,
    Service,
    TimeWindow,
    TraceQuery,
)

pytestmark = pytest.mark.skipif(
    not os.getenv("REPLAY_CAPTURE_DIR"), reason="Requires Phase 2 replay captures"
)


def test_generated_replay_captures(monkeypatch: pytest.MonkeyPatch) -> None:
    def no_network(*args, **kwargs):
        pytest.fail("Replay tried to connect to a socket")

    monkeypatch.setattr(socket.socket, "connect", no_network)
    captures = Path(os.environ["REPLAY_CAPTURE_DIR"])
    fixtures = sorted(captures.glob("*/replay"))
    assert len(fixtures) == 6

    async def verify() -> None:
        checked_traces = 0
        for replay in fixtures:
            provider = ReplayTelemetryProvider(replay)
            manifest = json.loads((replay / "manifest.json").read_bytes())
            for entry in manifest["windows"]:
                window = TimeWindow(start_ns=entry["start_ns"], end_ns=entry["end_ns"])
                for metric in Metric:
                    data = await provider.summarize_metric(
                        MetricQuery(
                            service=Service.GATEWAY, window=window, metric=metric
                        )
                    )
                    # An initial burst can precede the first scrape. In that case
                    # there is no observed increment from which to compute a mean.
                    if metric != Metric.LATENCY:
                        assert data.items
                    for row in data.items:
                        assert (
                            row.provenance.artifact == f"{entry['name']}/metrics.json"
                        )
                requests = json.loads(
                    (replay / entry["name"] / "requests.json").read_bytes()
                )
                for row in requests:
                    trace = await provider.lookup_trace(
                        TraceQuery(trace_id=row["trace_id"])
                    )
                    logs = await provider.search_logs(
                        LogQuery(
                            service=Service.GATEWAY,
                            window=window,
                            trace_id=row["trace_id"],
                        )
                    )
                    assert trace.items and logs.items
                    assert logs.items[0].http_status == row["status"]
                    checked_traces += 1
        assert checked_traces == 56

    asyncio.run(verify())
