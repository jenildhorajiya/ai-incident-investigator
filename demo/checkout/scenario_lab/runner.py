"""Run reproducible, local checkout scenarios and publish complete captures."""

import argparse
import asyncio
import json
import random
import shlex
import sys
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, time_ns
from uuid import uuid4

import httpx

from checkout_demo.faults import HEADER, Fault
from scenario_lab.capture import (
    GATEWAY,
    capture_metrics,
    capture_traces_and_logs,
    check_ready,
)
from scenario_lab.dataset import (
    Manifest,
    RequestRecord,
    Window,
    WindowName,
    resource_spans,
    validate_replay,
    write_json,
)

WINDOW_SECONDS = 8
BASELINE_COUNT = 4


@dataclass(frozen=True)
class Scenario:
    fault: Fault | None
    cause: str
    affected_services: tuple[str, ...]
    observable: str
    incident_count: int = BASELINE_COUNT


SCENARIOS = {
    "dependency-latency": Scenario(
        Fault.PAYMENT_DELAY,
        "Payment dependency latency",
        ("payment-service",),
        "Payment authorization spans last at least 300 ms",
    ),
    "database-saturation": Scenario(
        Fault.POOL_CONTENTION,
        "Synthetic inventory database pool saturation",
        ("inventory-service",),
        "Pool acquisition failures and a mix of successful and failed checkouts",
    ),
    "service-failure": Scenario(
        Fault.INVENTORY_UNAVAILABLE,
        "Inventory endpoint unavailable",
        ("inventory-service",),
        "Inventory returns HTTP 503",
    ),
    "cache-failure": Scenario(
        Fault.CACHE_UNAVAILABLE,
        "Inventory cache read failure",
        ("inventory-service",),
        "Cache errors with successful database fallback",
    ),
    "increased-load": Scenario(
        None,
        "Increased checkout request volume",
        ("api-gateway", "order-service", "inventory-service", "payment-service"),
        "12 successful requests compared with four baseline requests",
        incident_count=12,
    ),
    "configuration-regression": Scenario(
        Fault.PAYMENT_LIMIT,
        "Payment authorization limit reduced below order totals",
        ("payment-service",),
        "Payment returns HTTP 422 for otherwise valid orders",
    ),
}


async def checkout(
    client: httpx.AsyncClient, payload: dict, fault: Fault | None = None
) -> RequestRecord:
    started = time_ns()
    timer = monotonic()
    response = await client.post(
        f"{GATEWAY}/checkout", json=payload, headers={HEADER: fault} if fault else {}
    )
    return RequestRecord(
        trace_id=response.headers["x-trace-id"],
        status=response.status_code,
        duration_ms=(monotonic() - timer) * 1_000,
        started_ns=started,
    )


def workload(seed: int, count: int) -> list[dict]:
    rng = random.Random(seed)
    return [
        {"sku": f"demo-{rng.randrange(100):02d}", "quantity": rng.randint(1, 4)}
        for _ in range(count)
    ]


async def run_window(
    client: httpx.AsyncClient,
    directory: Path,
    name: WindowName,
    seed: int,
    count: int,
    fault: Fault | None = None,
) -> Window:
    directory.mkdir()
    start = time_ns()
    timer = monotonic()
    async with asyncio.TaskGroup() as group:
        tasks = [
            group.create_task(checkout(client, payload, fault))
            for payload in workload(seed, count)
        ]
    records = [task.result() for task in tasks]
    # Include delayed SDK exports and Prometheus scrapes in each snapshot.
    await asyncio.sleep(max(0, WINDOW_SECONDS - (monotonic() - timer)))
    end = time_ns()
    traces, logs = await capture_traces_and_logs(
        client, [row.trace_id for row in records], start, end
    )
    metrics = await capture_metrics(client, start, end)
    snapshots = {
        "requests": [row.model_dump() for row in records],
        "traces": traces,
        "logs": logs,
        "metrics": metrics,
    }
    return Window(
        name=name,
        start_ns=start,
        end_ns=end,
        request_count=len(records),
        sha256={
            kind: write_json(directory / f"{kind}.json", rows)
            for kind, rows in snapshots.items()
        },
    )


def verify_incident(root: Path, name: str) -> None:
    """Reject captures that lack the expected observable symptom."""
    baseline = json.loads((root / "baseline/requests.json").read_bytes())
    incident = json.loads((root / "incident/requests.json").read_bytes())
    traces = json.loads((root / "incident/traces.json").read_bytes())
    spans = [
        span
        for trace in traces.values()
        for batch in resource_spans(trace["response"])
        for scope in batch["scopeSpans"]
        for span in scope["spans"]
    ]
    expected = SCENARIOS[name]
    if len(baseline) != BASELINE_COUNT or {item["status"] for item in baseline} != {
        200
    }:
        raise ValueError("Baseline did not complete successfully")

    def has_span(
        operation: str, *, error: bool = False, status: int | None = None
    ) -> bool:
        for span in spans:
            if span["name"] != operation:
                continue
            if error and span.get("status", {}).get("code") not in (
                2,
                "STATUS_CODE_ERROR",
            ):
                continue
            if status is None:
                return True
            if any(
                attr["key"] == "http.response.status_code"
                and int(attr["value"]["intValue"]) == status
                for attr in span.get("attributes", [])
            ):
                return True
        return False

    statuses = {item["status"] for item in incident}
    if name == "dependency-latency":
        observed = statuses == {200} and any(
            span["name"] == "POST /authorizations"
            and int(span["endTimeUnixNano"]) - int(span["startTimeUnixNano"])
            >= 300_000_000
            for span in spans
        )
    elif name == "database-saturation":
        observed = statuses == {200, 502} and has_span(
            "inventory.database.read", error=True
        )
    elif name == "service-failure":
        observed = statuses == {502} and has_span("POST /availability", status=503)
    elif name == "cache-failure":
        observed = (
            statuses == {200}
            and has_span("inventory.cache.read", error=True)
            and has_span("inventory.database.read")
        )
    elif name == "configuration-regression":
        observed = (
            statuses == {502}
            and has_span("POST /authorizations", status=422)
            and any(
                event["name"] == "payment.authorization.rejected"
                for span in spans
                for event in span.get("events", [])
            )
        )
    else:
        observed = statuses == {200} and len(incident) == expected.incident_count
    if not observed:
        raise ValueError(f"{name}: expected signal was absent: {expected.observable}")


async def run_scenario(
    client: httpx.AsyncClient, name: str, seed: int, output: Path
) -> Path:
    scenario = SCENARIOS[name]
    run_id = uuid4().hex
    target = output / run_id
    with TemporaryDirectory(prefix=".capture-", dir=output) as temp:
        stage = Path(temp) / "run"
        replay = stage / "replay"
        evaluator = stage / "evaluator"
        replay.mkdir(parents=True)
        evaluator.mkdir()
        windows = (
            await run_window(
                client, replay / "baseline", "baseline", seed, BASELINE_COUNT
            ),
            await run_window(
                client,
                replay / "incident",
                "incident",
                seed,
                scenario.incident_count,
                scenario.fault,
            ),
        )
        # A healthy follow-up verifies the fault did not survive the incident request.
        recovery = await checkout(client, workload(seed, 1)[0])
        if recovery.status != 200:
            raise ValueError(
                f"{name}: checkout did not recover after removing the fault header"
            )
        manifest = Manifest(run_id=run_id, windows=windows)
        digest = write_json(replay / "manifest.json", manifest.model_dump())
        validate_replay(replay)
        verify_incident(replay, name)
        command = shlex.join(
            [
                "uv",
                "run",
                "--locked",
                "python",
                "-m",
                "scenario_lab",
                "capture",
                name,
                "--seed",
                str(seed),
                "--output",
                str(output),
            ]
        )
        write_json(
            evaluator / "labels.json",
            {
                "schema_version": 1,
                "run_id": run_id,
                "manifest_sha256": digest,
                "scenario": name,
                "seed": seed,
                "command": command,
                "expected_cause": scenario.cause,
                "affected_services": scenario.affected_services,
                "expected_observable": scenario.observable,
                "recovery_status": recovery.status,
            },
        )
        stage.rename(target)
    return target


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True, dest="command")
    capture = commands.add_parser("capture")
    capture.add_argument("scenario", choices=[*SCENARIOS, "all"])
    capture.add_argument("--seed", type=int, default=42)
    capture.add_argument("--output", type=Path, default=Path("../../captures"))
    verify = commands.add_parser("validate")
    verify.add_argument("replay", type=Path)
    args = parser.parse_args()
    if args.command == "validate":
        manifest = validate_replay(args.replay)
        print(f"Replay validated: {manifest.run_id}")
        return

    async def capture_selected() -> None:
        args.output.mkdir(parents=True, exist_ok=True)
        async with httpx.AsyncClient(timeout=4, trust_env=False) as client:
            await check_ready(client)
            names = SCENARIOS if args.scenario == "all" else (args.scenario,)
            for name in names:
                print(f"Capturing {name}", file=sys.stderr, flush=True)
                result = await run_scenario(client, name, args.seed, args.output)
                print(result, flush=True)

    asyncio.run(capture_selected())
