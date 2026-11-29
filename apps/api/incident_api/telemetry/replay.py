"""Offline adapter for a Phase 2 replay tree."""

import hashlib
import json
from pathlib import Path
from typing import Literal

from pydantic import Field

from .models import (
    ErrorCode,
    LogEvidence,
    LogQuery,
    MetricEvidence,
    MetricQuery,
    Provenance,
    Record,
    SpanEvidence,
    TelemetryToolError,
    TimeWindow,
    ToolResult,
    TraceQuery,
)
from .normalize import (
    LOG_PATH,
    METRIC_NAMES,
    METRIC_PATH,
    checked,
    log_result,
    log_selector,
    metric_result,
    span_result,
)

MAX_FILE_BYTES = 2 * 1024 * 1024
FILES = {"traces", "logs", "metrics", "requests"}


class CaptureWindow(Record):
    name: Literal["baseline", "incident"]
    start_ns: int
    end_ns: int
    request_count: int = Field(ge=1, le=12)
    sha256: dict[str, str]


class CaptureManifest(Record):
    schema_version: Literal[1]
    run_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    windows: tuple[CaptureWindow, CaptureWindow]


def load_file(path: Path) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise ValueError("Unexpected capture file")
    with path.open("rb") as stream:
        data = stream.read(MAX_FILE_BYTES + 1)
    if len(data) > MAX_FILE_BYTES:
        raise TelemetryToolError(
            ErrorCode.RESPONSE_TOO_LARGE, "Capture file exceeded 2 MiB"
        )
    return data


class ReplayTelemetryProvider:
    def __init__(self, replay_root: Path) -> None:
        """Load the configured replay directory without opening sibling paths."""
        try:
            self._manifest, self._windows = checked(lambda: self._load(replay_root))
        except OSError:
            raise TelemetryToolError(
                ErrorCode.INVALID_DATA, "Cannot read replay capture"
            ) from None

    @property
    def dataset_id(self) -> str:
        return self._manifest.run_id

    def recorded_window(self, name: Literal["baseline", "incident"]) -> TimeWindow:
        for window in self._manifest.windows:
            if window.name == name:
                return TimeWindow(start_ns=window.start_ns, end_ns=window.end_ns)
        raise ValueError("Unknown replay window")

    @staticmethod
    def _load(root: Path) -> tuple[CaptureManifest, dict[str, dict]]:
        if root.is_symlink() or {item.name for item in root.iterdir()} != {
            "manifest.json",
            "baseline",
            "incident",
        }:
            raise ValueError("Unexpected replay directory")
        manifest = CaptureManifest.model_validate_json(
            load_file(root / "manifest.json")
        )
        baseline, incident = manifest.windows
        if (baseline.name, incident.name) != (
            "baseline",
            "incident",
        ) or baseline.end_ns > incident.start_ns:
            raise ValueError("Invalid capture windows")
        windows = {}
        for window in manifest.windows:
            TimeWindow(start_ns=window.start_ns, end_ns=window.end_ns)
            directory = root / window.name
            if (
                directory.is_symlink()
                or set(window.sha256) != FILES
                or {item.name for item in directory.iterdir()}
                != {f"{key}.json" for key in FILES}
            ):
                raise ValueError("Unexpected capture files")
            artifacts = {}
            for name in FILES:
                data = load_file(directory / f"{name}.json")
                if hashlib.sha256(data).hexdigest() != window.sha256[name]:
                    raise ValueError("Checksum mismatch")
                if name != "requests":
                    content = json.loads(data)
                    if not isinstance(content, dict):
                        raise ValueError("Expected telemetry records")
                    artifacts[name] = content
            if (
                artifacts["traces"].keys() != artifacts["logs"].keys()
                or len(artifacts["traces"]) != window.request_count
            ):
                raise ValueError("Mismatched trace and log records")
            windows[window.name] = artifacts
        if windows["baseline"]["traces"].keys() & windows["incident"]["traces"].keys():
            raise ValueError("Trace IDs overlap between windows")
        return manifest, windows

    def _window_for(self, requested: TimeWindow) -> CaptureWindow:
        for window in self._manifest.windows:
            if (
                window.start_ns
                <= requested.start_ns
                < requested.end_ns
                <= window.end_ns
            ):
                return window
        raise TelemetryToolError(
            ErrorCode.OUTSIDE_CAPTURE, "Query must fit one recorded replay window"
        )

    async def summarize_metric(self, query: MetricQuery) -> ToolResult[MetricEvidence]:
        window = self._window_for(query.window)
        source = Provenance(
            mode="replay",
            backend="prometheus",
            locator=METRIC_PATH + " " + ", ".join(METRIC_NAMES[query.metric]),
            dataset_id=self._manifest.run_id,
            artifact=f"{window.name}/metrics.json",
        )
        return checked(
            lambda: metric_result(
                query,
                {
                    name: self._windows[window.name]["metrics"][name]["response"]
                    for name in METRIC_NAMES[query.metric]
                },
                source,
            )
        )

    async def search_logs(self, query: LogQuery) -> ToolResult[LogEvidence]:
        window = self._window_for(query.window)
        records = self._windows[window.name]["logs"]
        if query.trace_id is not None:
            records = (
                {query.trace_id: records[query.trace_id]}
                if query.trace_id in records
                else {}
            )
        source = Provenance(
            mode="replay",
            backend="loki",
            locator=f"{LOG_PATH} {log_selector(query)}",
            dataset_id=self._manifest.run_id,
            artifact=f"{window.name}/logs.json",
        )
        return checked(
            lambda: log_result(
                query, [record["response"] for record in records.values()], source
            )
        )

    async def lookup_trace(self, query: TraceQuery) -> ToolResult[SpanEvidence]:
        for name, window in self._windows.items():
            record = window["traces"].get(query.trace_id)
            if record is None:
                continue
            source = Provenance(
                mode="replay",
                backend="tempo",
                locator=f"/api/traces/{query.trace_id}",
                dataset_id=self._manifest.run_id,
                artifact=f"{name}/traces.json",
            )
            return checked(
                lambda record=record, source=source: span_result(
                    query, record["response"], source
                )
            )
        return ToolResult()
