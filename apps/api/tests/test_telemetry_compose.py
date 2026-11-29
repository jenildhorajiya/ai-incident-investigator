"""Exercise the live provider with real telemetry from a checkout."""

import asyncio
import os
from time import time_ns

import httpx
import pytest

from incident_api.telemetry import LiveTelemetryProvider
from incident_api.telemetry.models import (
    SECOND_NS,
    ErrorCode,
    LogQuery,
    Metric,
    MetricQuery,
    Service,
    TelemetryToolError,
    TimeWindow,
    TraceQuery,
)

pytestmark = [
    pytest.mark.telemetry_compose,
    pytest.mark.skipif(
        os.getenv("RUN_TELEMETRY_COMPOSE") != "1",
        reason="Requires the Phase 1 Compose stack",
    ),
]


def test_live_checkout_telemetry() -> None:
    async def run() -> None:
        provider = LiveTelemetryProvider()
        gateway = "http://127.0.0.1:8080"
        try:
            async with httpx.AsyncClient(timeout=3, trust_env=False) as client:
                warmup = await client.post(
                    f"{gateway}/checkout", json={"sku": "demo", "quantity": 1}
                )
                warmup.raise_for_status()
                start = time_ns() - SECOND_NS

                async def metrics() -> tuple[float | None, float | None, float | None]:
                    window = TimeWindow(start_ns=start, end_ns=time_ns())
                    values = []
                    for name in (Metric.REQUESTS, Metric.ERRORS, Metric.LATENCY):
                        result = await provider.summarize_metric(
                            MetricQuery(
                                service=Service.GATEWAY, window=window, metric=name
                            )
                        )
                        values.append(result.items[0].value if result.items else None)
                    return values[0], values[1], values[2]

                async with asyncio.timeout(35):
                    while True:
                        requests, errors, _ = await metrics()
                        if requests is not None and errors is not None:
                            break
                        await asyncio.sleep(0.5)

                receipt = await client.post(
                    f"{gateway}/checkout", json={"sku": "demo", "quantity": 2}
                )
                receipt.raise_for_status()
                invalid = await client.post(
                    f"{gateway}/checkout", json={"sku": "demo", "quantity": 0}
                )
                assert invalid.status_code == 422
                trace_id = receipt.headers["x-trace-id"]

                async with asyncio.timeout(35):
                    while True:
                        window = TimeWindow(start_ns=start, end_ns=time_ns())
                        try:
                            trace = await provider.lookup_trace(
                                TraceQuery(trace_id=trace_id)
                            )
                            logs = await provider.search_logs(
                                LogQuery(
                                    service=Service.GATEWAY,
                                    window=window,
                                    trace_id=trace_id,
                                    limit=1,
                                )
                            )
                            requests, errors, latency = await metrics()
                        except TelemetryToolError as failure:
                            if failure.detail.code not in {
                                ErrorCode.TIMEOUT,
                                ErrorCode.UNAVAILABLE,
                            }:
                                raise
                            await asyncio.sleep(0.5)
                            continue
                        if (
                            {span.service for span in trace.items} == set(Service)
                            and logs.items
                            and requests is not None
                            and requests >= 2
                            and errors is not None
                            and errors >= 1
                            and latency is not None
                            and latency > 0
                        ):
                            assert logs.items[0].trace_id == trace_id
                            assert logs.items[0].http_status == 200
                            assert trace.items[0].provenance.backend == "tempo"
                            break
                        await asyncio.sleep(0.5)
        finally:
            await provider.aclose()

    asyncio.run(run())
