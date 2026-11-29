"""Read raw telemetry for a bounded, known set of checkout requests."""

import asyncio
from collections.abc import Awaitable, Callable
from time import monotonic
from typing import Any

import httpx

from scenario_lab.dataset import METRICS, trace_services

GATEWAY = "http://127.0.0.1:18080"
PROMETHEUS = "http://127.0.0.1:19090"
LOKI = "http://127.0.0.1:13101"
TEMPO = "http://127.0.0.1:13200"


async def poll[T](read: Callable[[], Awaitable[T]], timeout: float = 35) -> T:
    deadline = monotonic() + timeout
    while True:
        try:
            return await read()
        except (httpx.TransportError, AssertionError):
            if monotonic() >= deadline:
                raise
        except httpx.HTTPStatusError as error:
            if error.response.status_code not in {404, 429, 502, 503, 504}:
                raise
            if monotonic() >= deadline:
                raise
        await asyncio.sleep(0.5)


async def get(client: httpx.AsyncClient, url: str, **params: str) -> Any:
    response = await client.get(url, params=params)
    response.raise_for_status()
    return response.json()


async def check_ready(client: httpx.AsyncClient) -> None:
    async def ready() -> None:
        for url in (
            f"{GATEWAY}/healthz",
            f"{PROMETHEUS}/-/ready",
            f"{TEMPO}/ready",
            f"{LOKI}/ready",
        ):
            (await client.get(url)).raise_for_status()

    await poll(ready)


async def capture_traces_and_logs(
    client: httpx.AsyncClient, trace_ids: list[str], start_ns: int, end_ns: int
) -> tuple[dict, dict]:
    async def signal(trace_id: str) -> tuple[str, dict, dict]:
        path = f"/api/traces/{trace_id}"
        query = f'{{service_name=~".+"}} | trace_id="{trace_id}"'
        bounds = {"start": str(start_ns), "end": str(end_ns), "limit": "32"}

        async def read() -> tuple[str, dict, dict]:
            trace = await get(client, TEMPO + path)
            logs = await get(
                client, f"{LOKI}/loki/api/v1/query_range", query=query, **bounds
            )
            rows = logs["data"]["result"]
            services = trace_services(trace)
            assert "api-gateway" in services, f"Missing gateway span for {trace_id}"
            assert {row["stream"]["service_name"] for row in rows} == services, trace_id
            return (
                trace_id,
                {"source": TEMPO, "path": path, "response": trace},
                {
                    "source": LOKI,
                    "path": "/loki/api/v1/query_range",
                    "query": query,
                    **bounds,
                    "response": rows,
                },
            )

        return await poll(read)

    # The runner caps the workload at 12 requests per window.
    async with asyncio.TaskGroup() as group:
        tasks = [group.create_task(signal(trace_id)) for trace_id in trace_ids]
    results = [task.result() for task in tasks]
    return (
        {trace_id: trace for trace_id, trace, _ in results},
        {trace_id: logs for trace_id, _, logs in results},
    )


async def capture_metrics(
    client: httpx.AsyncClient, start_ns: int, end_ns: int
) -> dict:
    path = "/api/v1/query_range"
    bounds = {
        "start": f"{start_ns / 1e9:.6f}",
        "end": f"{end_ns / 1e9:.6f}",
        "step": "1",
    }

    async def metric(name: str) -> tuple[str, dict]:
        response = await get(client, PROMETHEUS + path, query=name, **bounds)
        rows = response["data"]["result"]
        assert rows, f"Missing Prometheus samples for {name}"
        return name, {
            "source": PROMETHEUS,
            "path": path,
            "query": name,
            **bounds,
            "response": rows,
        }

    async with asyncio.TaskGroup() as group:
        tasks = [
            group.create_task(poll(lambda name=name: metric(name))) for name in METRICS
        ]
    return dict(task.result() for task in tasks)
