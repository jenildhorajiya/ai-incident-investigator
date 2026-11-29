import asyncio
import json
from pathlib import Path

import httpx
import pytest

from checkout_demo.app import create_app
from checkout_demo.faults import HEADER, Fault
from scenario_lab.dataset import METRICS, Manifest, Window, validate_replay, write_json
from scenario_lab.runner import workload


@pytest.mark.parametrize("enabled", [False, True])
def test_fault_is_opt_in_and_request_scoped(
    enabled: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DEMO_ENABLE_FAULTS", "1" if enabled else "0")
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)

    async def verify() -> None:
        app = create_app("inventory-service")
        payload = {"sku": "demo", "quantity": 1}
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://inventory"
            ) as client,
        ):
            fault = await client.post(
                "/availability",
                json=payload,
                headers={HEADER: Fault.INVENTORY_UNAVAILABLE},
            )
            assert fault.status_code == (503 if enabled else 200)
            assert (await client.post("/availability", json=payload)).status_code == 200

    asyncio.run(verify())


def test_workload_reuses_baseline_inputs() -> None:
    assert workload(42, 4) == workload(42, 12)[:4]
    assert workload(42, 4) != workload(43, 4)


def fixture_replay(root: Path) -> Path:
    replay = root / "replay"
    windows = []
    for index, name in enumerate(("baseline", "incident"), start=1):
        directory = replay / name
        directory.mkdir(parents=True)
        trace_id = str(index) * 32
        rows = {
            "requests": [
                {
                    "trace_id": trace_id,
                    "status": 200,
                    "duration_ms": 10,
                    "started_ns": index * 100 + 1,
                }
            ],
            "traces": {
                trace_id: {
                    "path": f"/api/traces/{trace_id}",
                    "response": {
                        "batches": [
                            {
                                "resource": {
                                    "attributes": [
                                        {
                                            "key": "service.name",
                                            "value": {"stringValue": "api-gateway"},
                                        }
                                    ]
                                },
                                "scopeSpans": [{"spans": [{"traceId": trace_id}]}],
                            }
                        ]
                    },
                }
            },
            "logs": {
                trace_id: {
                    "query": f'{{service_name="api-gateway"}} | trace_id="{trace_id}"',
                    "response": [{"stream": {"service_name": "api-gateway"}}],
                }
            },
            "metrics": {
                metric: {"query": metric, "response": [{"values": [[index, "1"]]}]}
                for metric in METRICS
            },
        }
        windows.append(
            Window(
                name=name,
                start_ns=index * 100,
                end_ns=index * 100 + 50,
                request_count=1,
                sha256={
                    kind: write_json(directory / f"{kind}.json", value)
                    for kind, value in rows.items()
                },
            )
        )
    write_json(
        replay / "manifest.json",
        Manifest(run_id="a" * 32, windows=windows).model_dump(),
    )
    return replay


def test_fixture_validates_without_evaluator_labels(tmp_path: Path) -> None:
    replay = fixture_replay(tmp_path)
    assert validate_replay(replay).run_id == "a" * 32
    assert not (tmp_path / "evaluator").exists()


def test_fixture_rejects_labels_in_replay(tmp_path: Path) -> None:
    replay = fixture_replay(tmp_path)
    (replay / "labels.json").write_text("{}")
    with pytest.raises(ValueError, match="unexpected or missing files"):
        validate_replay(replay)


def test_fixture_detects_checksum_error(tmp_path: Path) -> None:
    replay = fixture_replay(tmp_path)
    (replay / "incident" / "logs.json").write_text("{}")
    with pytest.raises(ValueError, match="checksum mismatch"):
        validate_replay(replay)


def test_fixture_detects_missing_trace_even_with_matching_checksum(
    tmp_path: Path,
) -> None:
    replay = fixture_replay(tmp_path)
    manifest_path = replay / "manifest.json"
    manifest = json.loads(manifest_path.read_bytes())
    manifest["windows"][1]["sha256"]["traces"] = write_json(
        replay / "incident" / "traces.json", {}
    )
    write_json(manifest_path, manifest)
    with pytest.raises(ValueError, match="trace/log references"):
        validate_replay(replay)
