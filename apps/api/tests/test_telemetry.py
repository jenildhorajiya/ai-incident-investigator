import asyncio
import hashlib
import json
import socket
from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError

from incident_api.telemetry import (
    LiveEndpoints,
    LiveTelemetryProvider,
    ReplayTelemetryProvider,
)
from incident_api.telemetry.models import (
    SECOND_NS,
    ErrorCode,
    LogQuery,
    Metric,
    MetricQuery,
    Service,
    TelemetryProvider,
    TelemetryToolError,
    TimeWindow,
    TraceQuery,
)
from incident_api.telemetry.normalize import METRIC_NAMES

TRACE_ID = "a" * 32
OTHER_ID = "b" * 32
SPAN_ID = "1" * 16
START = 100 * SECOND_NS
WINDOW = TimeWindow(start_ns=START, end_ns=START + 8 * SECOND_NS)


def signals(start: int, trace_id: str) -> dict:
    seconds = start // SECOND_NS
    spans = [
        {
            "traceId": trace_id,
            "spanId": SPAN_ID,
            "name": "POST /checkout",
            "startTimeUnixNano": str(start),
            "endTimeUnixNano": str(start + SECOND_NS),
            "kind": "SPAN_KIND_SERVER",
        },
        {
            "traceId": trace_id,
            "spanId": "2" * 16,
            "parentSpanId": SPAN_ID,
            "name": "POST",
            "startTimeUnixNano": str(start + 1),
            "endTimeUnixNano": str(start + SECOND_NS),
            "kind": 3,
        },
    ]
    traces = {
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
                "scopeSpans": [{"spans": spans}],
            }
        ]
    }
    logs = [
        {
            "stream": {
                "service_name": "api-gateway",
                "trace_id": trace_id,
                "span_id": SPAN_ID,
            },
            "values": [
                [str(start + 2), "newer"],
                [str(start + 1), "older"],
            ],
        }
    ]
    points = {
        "checkout_http_requests_total": ["10", "1", "4"],
        "checkout_http_errors_total": ["1", "2", "2"],
        "checkout_http_duration_seconds_sum": ["2", "3", "4"],
        "checkout_http_duration_seconds_count": ["10", "12", "14"],
    }
    metrics = {
        name: [
            {
                "metric": {"service_name": "api-gateway"},
                "values": list(
                    zip((seconds, seconds + 1, seconds + 2), values, strict=True)
                ),
            }
        ]
        for name, values in points.items()
    }
    return {"traces": traces, "logs": logs, "metrics": metrics}


@pytest.fixture
def replay_root(tmp_path: Path) -> Path:
    root = tmp_path / "replay"
    windows = []
    for name, start, trace_id in (
        ("baseline", START, TRACE_ID),
        ("incident", START + 10 * SECOND_NS, OTHER_ID),
    ):
        data = signals(start, trace_id)
        directory = root / name
        directory.mkdir(parents=True)
        payloads = {
            "requests": [{"trace_id": trace_id}],
            "traces": {trace_id: {"response": data["traces"]}},
            "logs": {trace_id: {"response": data["logs"]}},
            "metrics": {
                key: {"response": value} for key, value in data["metrics"].items()
            },
        }
        checksums = {}
        for file, value in payloads.items():
            raw = json.dumps(value).encode()
            (directory / f"{file}.json").write_bytes(raw)
            checksums[file] = hashlib.sha256(raw).hexdigest()
        windows.append(
            {
                "name": name,
                "start_ns": start,
                "end_ns": start + 8 * SECOND_NS,
                "request_count": 1,
                "sha256": checksums,
            }
        )
    (root / "manifest.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "run_id": "c" * 32,
                "windows": windows,
            }
        )
    )
    labels = tmp_path / "evaluator"
    labels.mkdir()
    (labels / "labels.json").write_text('{"expected_cause": "private"}')
    return root


@pytest.mark.parametrize("mode", ["live", "replay"])
def test_provider_contract(
    mode: str, replay_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = signals(START, TRACE_ID)

    def mock(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        match request.url.path:
            case "/api/v1/query_range":
                assert request.url.port == 9090
                assert request.url.params["start"] == "100.000000000"
                name = request.url.params["query"].split("{")[0]
                assert (
                    request.url.params["query"]
                    == f'{name}{{service_name="api-gateway"}}'
                )
                return httpx.Response(
                    200,
                    json={
                        "status": "success",
                        "data": {
                            "resultType": "matrix",
                            "result": data["metrics"][name],
                        },
                    },
                )
            case "/loki/api/v1/query_range":
                assert request.url.port == 3101
                assert request.url.params["limit"] == "2"
                assert request.url.params["direction"] == "backward"
                assert request.url.params["query"] == (
                    f'{{service_name="api-gateway"}} | trace_id="{TRACE_ID}"'
                )
                return httpx.Response(
                    200,
                    json={
                        "status": "success",
                        "data": {"resultType": "streams", "result": data["logs"]},
                    },
                )
            case path if path == f"/api/traces/{TRACE_ID}":
                assert request.url.port == 3200
                return httpx.Response(200, json=data["traces"])
            case path if path == "/api/traces/" + "d" * 32:
                return httpx.Response(404)
        pytest.fail(f"Unexpected request {request.url}")

    original_open = Path.open

    def scoped_open(path: Path, *args, **kwargs):
        assert path.is_relative_to(replay_root)
        return original_open(path, *args, **kwargs)

    def no_network(*args, **kwargs):
        pytest.fail("Replay tried to connect to a socket")

    async def verify(provider: TelemetryProvider) -> None:
        for metric, expected in (
            (Metric.REQUESTS, 4),
            (Metric.ERRORS, 1),
            (Metric.LATENCY, 0.5),
        ):
            result = await provider.summarize_metric(
                MetricQuery(service=Service.GATEWAY, window=WINDOW, metric=metric)
            )
            (row,) = result.items
            assert row.value == expected
            assert row.provenance.mode == mode
            assert all(name in row.provenance.locator for name in METRIC_NAMES[metric])
            assert result.model_dump()["items"][0]["value"] == expected

        logs = await provider.search_logs(
            LogQuery(service=Service.GATEWAY, window=WINDOW, trace_id=TRACE_ID, limit=1)
        )
        assert logs.truncated
        assert [(row.message, row.trace_id, row.span_id) for row in logs.items] == [
            ("newer", TRACE_ID, SPAN_ID)
        ]
        assert logs.items[0].provenance.mode == mode
        trace = await provider.lookup_trace(TraceQuery(trace_id=TRACE_ID, limit=1))
        assert trace.truncated
        assert trace.items[0].span_id == SPAN_ID
        assert trace.items[0].trace_id == TRACE_ID
        assert trace.items[0].span_kind == "server"
        assert trace.items[0].span_status == "unset"
        assert trace.items[0].provenance.mode == mode
        assert not (await provider.lookup_trace(TraceQuery(trace_id="d" * 32))).items

    async def run() -> None:
        if mode == "replay":
            monkeypatch.setattr(Path, "open", scoped_open)
            monkeypatch.setattr(socket.socket, "connect", no_network)
            await verify(ReplayTelemetryProvider(replay_root))
        else:
            provider = LiveTelemetryProvider(transport=httpx.MockTransport(mock))
            try:
                await verify(provider)
            finally:
                await provider.aclose()

    asyncio.run(run())


def test_rejects_unauthorized_selectors_and_large_windows() -> None:
    def unexpected(_request: httpx.Request) -> httpx.Response:
        pytest.fail("Invalid query reached the backend")

    async def verify() -> None:
        provider = LiveTelemetryProvider(transport=httpx.MockTransport(unexpected))
        try:
            for payload in (
                {"service": "*"},
                {"selector": '{service_name=~".+"}'},
                {"window": {"start_ns": 0, "end_ns": 8 * 60 * 60 * SECOND_NS + 1}},
                {"limit": 101},
                {"trace_id": "../evaluator/labels.json"},
            ):
                with pytest.raises(ValidationError):
                    await provider.search_logs(
                        LogQuery.model_validate(
                            {"service": "api-gateway", "window": WINDOW, **payload}
                        )
                    )
        finally:
            await provider.aclose()

    asyncio.run(verify())
    with pytest.raises(ValidationError):
        MetricQuery.model_validate(
            {"service": "api-gateway", "window": WINDOW, "metric": "up"}
        )
    for origin in (
        "file:///tmp/metrics",
        "http://user:secret@localhost:9090",
        "http://localhost/path",
    ):
        with pytest.raises(ValidationError):
            LiveEndpoints(prometheus=origin)


def test_live_eight_hour_queries_keep_sampling_and_result_limits() -> None:
    window = TimeWindow(start_ns=START, end_ns=START + 8 * 60 * 60 * SECOND_NS)
    requests = []

    def mock(request: httpx.Request) -> httpx.Response:
        requests.append(request.url.path)
        params = request.url.params
        if request.url.path == "/api/v1/query_range":
            assert (params["start"], params["end"]) == (
                "100.000000000",
                "28900.000000000",
            )
            assert params["step"] == "240"
            kind = "matrix"
        else:
            assert request.url.path == "/loki/api/v1/query_range"
            assert (params["start"], params["end"]) == (
                str(window.start_ns),
                str(window.end_ns),
            )
            assert params["limit"] == "9"
            assert params["direction"] == "backward"
            kind = "streams"
        return httpx.Response(
            200, json={"status": "success", "data": {"resultType": kind, "result": []}}
        )

    async def run() -> None:
        provider = LiveTelemetryProvider(transport=httpx.MockTransport(mock))
        try:
            await provider.summarize_metric(
                MetricQuery(
                    service=Service.GATEWAY, window=window, metric=Metric.REQUESTS
                )
            )
            await provider.search_logs(
                LogQuery(service=Service.GATEWAY, window=window, limit=8)
            )
        finally:
            await provider.aclose()

    asyncio.run(run())
    assert requests == ["/api/v1/query_range", "/loki/api/v1/query_range"]


@pytest.mark.parametrize(
    ("response", "code"),
    [
        (
            httpx.Response(302, headers={"location": "http://other/"}),
            ErrorCode.UNAVAILABLE,
        ),
        (httpx.Response(200, json={"unexpected": []}), ErrorCode.INVALID_DATA),
        (
            httpx.Response(200, content=b" " * (2 * 1024 * 1024 + 1)),
            ErrorCode.RESPONSE_TOO_LARGE,
        ),
    ],
)
def test_live_errors_are_bounded_and_structured(
    response: httpx.Response, code: ErrorCode
) -> None:
    calls = 0

    def mock(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return response

    async def run() -> None:
        provider = LiveTelemetryProvider(transport=httpx.MockTransport(mock))
        try:
            with pytest.raises(TelemetryToolError) as failure:
                await provider.lookup_trace(TraceQuery(trace_id=TRACE_ID))
            assert failure.value.detail.code == code
            assert calls == 1
        finally:
            await provider.aclose()

    asyncio.run(run())


def test_live_absolute_deadline() -> None:
    async def slow(_request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(10)
        pytest.fail("Backend call was not cancelled")

    async def run() -> None:
        provider = LiveTelemetryProvider(
            timeout_seconds=0.01, transport=httpx.MockTransport(slow)
        )
        try:
            with pytest.raises(TelemetryToolError) as failure:
                await provider.lookup_trace(TraceQuery(trace_id=TRACE_ID))
            assert failure.value.detail.code == ErrorCode.TIMEOUT
            assert failure.value.detail.retryable
        finally:
            await provider.aclose()

    asyncio.run(run())


def test_replay_enforces_capture_scope_and_integrity(replay_root: Path) -> None:
    provider = ReplayTelemetryProvider(replay_root)
    with pytest.raises(TelemetryToolError) as outside:
        asyncio.run(
            provider.search_logs(
                LogQuery(
                    service=Service.GATEWAY,
                    window=TimeWindow(start_ns=0, end_ns=SECOND_NS),
                )
            )
        )
    assert outside.value.detail.code == ErrorCode.OUTSIDE_CAPTURE
    (replay_root / "incident" / "traces.json").write_text("{}")
    with pytest.raises(TelemetryToolError) as corrupted:
        ReplayTelemetryProvider(replay_root)
    assert corrupted.value.detail.code == ErrorCode.INVALID_DATA


def test_replay_rejects_symlinks_to_labels(replay_root: Path) -> None:
    path = replay_root / "baseline" / "logs.json"
    path.unlink()
    path.symlink_to(replay_root.parent / "evaluator" / "labels.json")
    with pytest.raises(TelemetryToolError) as leaked:
        ReplayTelemetryProvider(replay_root)
    assert leaked.value.detail.code == ErrorCode.INVALID_DATA


def test_hosted_access_is_per_backend_and_read_only() -> None:
    from incident_api.telemetry.live import BackendAccess

    calls = []

    def respond(request: httpx.Request) -> httpx.Response:
        calls.append(
            (
                request.method,
                request.url.host,
                request.url.path,
                request.headers.get("authorization"),
            )
        )
        result_type = "matrix" if request.url.host == "metrics.example" else "streams"
        return httpx.Response(
            200,
            json={
                "status": "success",
                "data": {"resultType": result_type, "result": []},
            },
        )

    async def verify() -> None:
        provider = LiveTelemetryProvider(
            LiveEndpoints(
                prometheus="https://metrics.example",
                loki="https://logs.example",
            ),
            access={
                "prometheus": BackendAccess(
                    "/api/prom",
                    httpx.BasicAuth("123", "fixture-token"),
                )
            },
            transport=httpx.MockTransport(respond),
        )
        try:
            await provider.summarize_metric(
                MetricQuery(
                    service=Service.GATEWAY, metric=Metric.REQUESTS, window=WINDOW
                )
            )
            await provider.search_logs(LogQuery(service=Service.GATEWAY, window=WINDOW))
        finally:
            await provider.aclose()

    asyncio.run(verify())
    assert calls[0][:3] == ("GET", "metrics.example", "/api/prom/api/v1/query_range")
    assert calls[0][3] and calls[0][3].startswith("Basic ")
    assert calls[1] == ("GET", "logs.example", "/loki/api/v1/query_range", None)
    with pytest.raises(ValueError):
        BackendAccess("/../redirect")


def test_hosted_preflight_checks_all_three_read_apis() -> None:
    calls: set[str] = set()

    def respond(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        calls.add(request.url.path)
        if request.url.path == "/api/v1/query_range":
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "data": {"resultType": "matrix", "result": []},
                },
            )
        if request.url.path == "/loki/api/v1/query_range":
            return httpx.Response(403, text="do not expose a provider error")
        if request.url.path == "/api/search":
            assert request.url.params["limit"] == "1"
            assert request.url.params["tags"] == "service.name=api-gateway"
            return httpx.Response(200, json={"metrics": {}})
        raise AssertionError("Unexpected telemetry query")

    async def verify() -> None:
        provider = LiveTelemetryProvider(transport=httpx.MockTransport(respond))
        try:
            assert await provider.check_access(WINDOW) == {
                "loki": "Telemetry backend returned HTTP 403",
            }
        finally:
            await provider.aclose()

    asyncio.run(verify())
    assert calls == {"/api/v1/query_range", "/loki/api/v1/query_range", "/api/search"}
