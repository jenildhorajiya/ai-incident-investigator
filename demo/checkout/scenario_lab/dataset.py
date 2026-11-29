"""Versioned replay format and offline integrity checks."""

import base64
import hashlib
import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

FILES = ("requests", "traces", "logs", "metrics")
METRICS = (
    "checkout_http_requests_total",
    "checkout_http_errors_total",
    "checkout_http_duration_seconds_sum",
    "checkout_http_duration_seconds_count",
)
WindowName = Literal["baseline", "incident"]


class StrictRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Window(StrictRecord):
    name: WindowName
    start_ns: int = Field(gt=0)
    end_ns: int = Field(gt=0)
    request_count: int = Field(ge=1, le=12)
    sha256: dict[str, str]


class Manifest(StrictRecord):
    schema_version: Literal[1] = 1
    run_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    windows: tuple[Window, Window]


class RequestRecord(StrictRecord):
    trace_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    status: int = Field(ge=100, le=599)
    duration_ms: float = Field(ge=0)
    started_ns: int = Field(gt=0)


def write_json(path: Path, value: object) -> str:
    data = (
        json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n"
    ).encode()
    path.write_bytes(data)
    return hashlib.sha256(data).hexdigest()


def resource_spans(trace: dict) -> list[dict]:
    return trace.get("batches", trace.get("resourceSpans", []))


def trace_services(trace: dict) -> set[str]:
    return {
        attribute["value"]["stringValue"]
        for batch in resource_spans(trace)
        for attribute in batch["resource"]["attributes"]
        if attribute["key"] == "service.name"
    }


def validate_replay(root: Path) -> Manifest:
    """Verify the replay tree using only its manifest and captured signals."""
    if {entry.name for entry in root.iterdir()} != {
        "manifest.json",
        "baseline",
        "incident",
    }:
        raise ValueError("Replay contains unexpected or missing files")
    if any(entry.is_symlink() for entry in root.iterdir()):
        raise ValueError("Replay contains a symlink")
    manifest = Manifest.model_validate_json((root / "manifest.json").read_bytes())
    baseline, incident = manifest.windows
    if baseline.name != "baseline" or incident.name != "incident":
        raise ValueError("Expected baseline followed by incident")
    if not baseline.start_ns < baseline.end_ns <= incident.start_ns < incident.end_ns:
        raise ValueError("Window timestamps are invalid or overlap")

    seen: set[str] = set()
    for window in manifest.windows:
        if set(window.sha256) != set(FILES):
            raise ValueError(f"{window.name}: unexpected artifact names")
        entries = list((root / window.name).iterdir())
        if {entry.name for entry in entries} != {f"{kind}.json" for kind in FILES}:
            raise ValueError(f"{window.name}: unexpected or missing files")
        if any(entry.is_symlink() for entry in entries):
            raise ValueError(f"{window.name}: unexpected symlink")
        artifacts = {}
        for kind in FILES:
            data = (root / window.name / f"{kind}.json").read_bytes()
            if hashlib.sha256(data).hexdigest() != window.sha256[kind]:
                raise ValueError(f"{window.name}/{kind}: checksum mismatch")
            artifacts[kind] = json.loads(data)
        requests = [RequestRecord.model_validate(row) for row in artifacts["requests"]]
        ids = {row.trace_id for row in requests}
        if (
            len(requests) != window.request_count
            or len(ids) != len(requests)
            or seen & ids
        ):
            raise ValueError(
                f"{window.name}: invalid request count or duplicate trace IDs"
            )
        if any(
            not window.start_ns <= row.started_ns < window.end_ns for row in requests
        ):
            raise ValueError(f"{window.name}: request outside capture window")
        seen.update(ids)
        if ids != set(artifacts["traces"]) or ids != set(artifacts["logs"]):
            raise ValueError(
                f"{window.name}: missing or unexpected trace/log references"
            )
        for trace_id in ids:
            trace = artifacts["traces"][trace_id]
            logs = artifacts["logs"][trace_id]
            if (
                trace["path"] != f"/api/traces/{trace_id}"
                or trace_id not in logs["query"]
            ):
                raise ValueError(f"{window.name}: invalid provenance for {trace_id}")
            services = trace_services(trace["response"])
            span_ids = {
                span["traceId"]
                for batch in resource_spans(trace["response"])
                for scope in batch["scopeSpans"]
                for span in scope["spans"]
            }
            encoded_id = base64.b64encode(bytes.fromhex(trace_id)).decode()
            if not span_ids or span_ids - {trace_id, encoded_id}:
                raise ValueError(
                    f"{window.name}: mismatched span trace ID for {trace_id}"
                )
            log_services = {row["stream"]["service_name"] for row in logs["response"]}
            if "api-gateway" not in services or services != log_services:
                raise ValueError(f"{window.name}: incomplete telemetry for {trace_id}")
        if set(artifacts["metrics"]) != set(METRICS):
            raise ValueError(f"{window.name}: missing metric series")
        for name, metric in artifacts["metrics"].items():
            if metric["query"] != name or not metric["response"]:
                raise ValueError(f"{window.name}: incomplete metric {name}")
    return manifest
