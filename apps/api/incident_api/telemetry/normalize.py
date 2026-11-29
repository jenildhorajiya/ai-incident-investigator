"""Shared interpretation of Prometheus, Loki, and Tempo response records."""

import base64
import hashlib
import json
import math
import re
from collections.abc import Callable
from decimal import Decimal, DecimalException
from typing import Any

from .models import (
    SECOND_NS,
    ErrorCode,
    LogEvidence,
    LogQuery,
    Metric,
    MetricEvidence,
    MetricQuery,
    Provenance,
    Service,
    SpanEvidence,
    TelemetryToolError,
    ToolResult,
    TraceQuery,
)

METRIC_NAMES = {
    Metric.REQUESTS: ("checkout_http_requests_total",),
    Metric.ERRORS: ("checkout_http_errors_total",),
    Metric.LATENCY: (
        "checkout_http_duration_seconds_sum",
        "checkout_http_duration_seconds_count",
    ),
}
LOG_PATH = "/loki/api/v1/query_range"
METRIC_PATH = "/api/v1/query_range"
TEXT_CAP = 2048
ALLOWED_SERVICES = frozenset(Service)
SPAN_KINDS = ("unspecified", "internal", "server", "client", "producer", "consumer")
SPAN_STATUSES = ("unset", "ok", "error")


def checked[T](parse: Callable[[], T]) -> T:
    try:
        return parse()
    except (
        AttributeError,
        KeyError,
        TypeError,
        ValueError,
        OverflowError,
        DecimalException,
    ):
        raise TelemetryToolError(
            ErrorCode.INVALID_DATA, "Malformed telemetry data"
        ) from None


def evidence_id(*parts: object) -> str:
    value = json.dumps(parts, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(value).hexdigest()[:32]


def seconds(ns: int) -> str:
    secs, fraction = divmod(ns, SECOND_NS)
    return f"{secs}.{fraction:09d}"


def metric_selector(name: str, service: Service) -> str:
    return f'{name}{{service_name="{service}"}}'


def log_selector(query: LogQuery) -> str:
    selector = f'{{service_name="{query.service}"}}'
    if query.trace_id is not None:
        selector += f' | trace_id="{query.trace_id}"'
    return selector


def metric_result(
    query: MetricQuery, series_by_name: dict[str, list[dict]], source: Provenance
) -> ToolResult[MetricEvidence]:
    def deltas(name: str) -> dict[str, float]:
        changes = {}
        for row in series_by_name[name]:
            if row["metric"].get("service_name") != query.service:
                continue
            samples = {}
            for timestamp, raw in row["values"]:
                time_ns = int(Decimal(str(timestamp)) * SECOND_NS)
                value = float(raw)
                if (
                    query.window.start_ns <= time_ns <= query.window.end_ns
                    and math.isfinite(value)
                    and value >= 0
                ):
                    samples[time_ns] = value
            if len(samples) < 2:
                continue
            counts = [value for _, value in sorted(samples.items())]
            delta = sum(
                current - previous if current >= previous else current
                for previous, current in zip(counts, counts[1:], strict=False)
            )
            labels = {
                key: val for key, val in row["metric"].items() if key != "__name__"
            }
            identity = json.dumps(labels, sort_keys=True)
            if identity in changes:
                raise ValueError("Duplicate metric series")
            changes[identity] = delta
        return changes

    names = METRIC_NAMES[query.metric]
    totals = deltas(names[0])
    if not totals:
        return ToolResult()
    if query.metric == Metric.LATENCY:
        counts = deltas(names[1])
        matches = totals.keys() & counts.keys()
        count = sum(counts[key] for key in matches)
        if not count:
            return ToolResult()
        value = sum(totals[key] for key in matches) / count
        unit = "seconds"
    else:
        value = sum(totals.values())
        unit = "count"
    return ToolResult(
        items=(
            MetricEvidence(
                evidence_id=evidence_id(
                    "metric", query.service, query.metric, query.window.model_dump()
                ),
                service=query.service,
                metric=query.metric,
                window=query.window,
                value=value,
                unit=unit,
                provenance=source,
            ),
        )
    )


def optional_id(value: str | None, length: int) -> str | None:
    if not value:
        return None
    if re.fullmatch(rf"[0-9a-f]{{{length}}}", value):
        return value
    decoded = base64.b64decode(value, validate=True).hex()
    if len(decoded) != length:
        raise ValueError("Invalid identifier length")
    return decoded


def log_result(
    query: LogQuery, response_groups: list[list[dict]], source: Provenance
) -> ToolResult[LogEvidence]:
    rows = []
    for group in response_groups:
        for stream in group:
            labels = stream["stream"]
            if labels.get("service_name") != query.service:
                continue
            for entry in stream["values"]:
                timestamp, message = int(entry[0]), entry[1]
                if not query.window.start_ns <= timestamp < query.window.end_ns:
                    continue
                metadata = dict(labels)
                if len(entry) > 2:
                    metadata.update(entry[2].get("structuredMetadata", entry[2]))
                trace_id = optional_id(metadata.get("trace_id"), 32)
                if query.trace_id is not None and trace_id != query.trace_id:
                    continue
                span_id = optional_id(metadata.get("span_id"), 16)
                raw_status = metadata.get("http_response_status_code")
                rows.append(
                    (
                        LogEvidence(
                            evidence_id=evidence_id(
                                "log",
                                query.service,
                                timestamp,
                                trace_id,
                                span_id,
                                message,
                            ),
                            service=query.service,
                            provenance=source,
                            timestamp_ns=timestamp,
                            trace_id=trace_id,
                            span_id=span_id,
                            message=message[:TEXT_CAP],
                            level=metadata.get("detected_level", "")[:64] or None,
                            http_status=int(raw_status)
                            if raw_status is not None
                            else None,
                        ),
                        len(message) > TEXT_CAP,
                    )
                )
    rows.sort(key=lambda row: (-row[0].timestamp_ns, row[0].evidence_id))
    selected = rows[: query.limit]
    return ToolResult(
        items=tuple(row for row, _ in selected),
        truncated=len(rows) > query.limit or any(clipped for _, clipped in selected),
    )


def attributes(record: dict) -> dict[str, Any]:
    return {item["key"]: item["value"] for item in record.get("attributes", [])}


def otlp_enum(value: int | str, values: tuple[str, ...], prefix: str) -> str:
    if isinstance(value, int) and 0 <= value < len(values):
        return values[value]
    name = str(value).removeprefix(prefix).lower()
    if name in values:
        return name
    raise ValueError("Unknown OpenTelemetry enum")


def span_result(
    query: TraceQuery, document: dict, source: Provenance
) -> ToolResult[SpanEvidence]:
    rows = []
    batches = document.get("batches", document.get("resourceSpans"))
    if not isinstance(batches, list):
        raise ValueError("Missing resource spans")
    for batch in batches:
        service = (
            attributes(batch["resource"]).get("service.name", {}).get("stringValue")
        )
        if service not in ALLOWED_SERVICES:
            continue
        for scope in batch["scopeSpans"]:
            for span in scope["spans"]:
                trace_id = optional_id(span["traceId"], 32)
                if trace_id != query.trace_id:
                    raise ValueError("Tempo span belongs to a different trace")
                span_id = optional_id(span["spanId"], 16)
                attrs = attributes(span)
                status = span.get("status", {})
                raw_code = attrs.get("http.response.status_code", {}).get("intValue")
                payment = next(
                    (
                        attributes(event)
                        for event in span.get("events", [])
                        if event.get("name") == "payment.authorization.rejected"
                    ),
                    {},
                )
                raw_limit = payment.get("payment.limit_cents", {}).get("intValue")
                raw_amount = payment.get("payment.amount_cents", {}).get("intValue")
                name = span["name"]
                detail = status.get("message", "")
                start = int(span["startTimeUnixNano"])
                end = int(span["endTimeUnixNano"])
                if end < start:
                    raise ValueError("Span end precedes span start")
                rows.append(
                    (
                        SpanEvidence(
                            evidence_id=evidence_id("span", trace_id, span_id),
                            service=service,
                            provenance=source,
                            trace_id=trace_id,
                            span_id=span_id,
                            parent_span_id=optional_id(span.get("parentSpanId"), 16),
                            name=name[:TEXT_CAP],
                            start_ns=start,
                            end_ns=end,
                            span_kind=otlp_enum(
                                span.get("kind", 0), SPAN_KINDS, "SPAN_KIND_"
                            ),
                            span_status=otlp_enum(
                                status.get("code", 0), SPAN_STATUSES, "STATUS_CODE_"
                            ),
                            status_message=detail[:TEXT_CAP] or None,
                            http_status=int(raw_code) if raw_code is not None else None,
                            payment_limit_cents=int(raw_limit)
                            if raw_limit is not None
                            else None,
                            payment_amount_cents=int(raw_amount)
                            if raw_amount is not None
                            else None,
                        ),
                        len(name) > TEXT_CAP or len(detail) > TEXT_CAP,
                    )
                )
    rows.sort(key=lambda row: (row[0].start_ns, row[0].span_id))
    selected = rows[: query.limit]
    return ToolResult(
        items=tuple(row for row, _ in selected),
        truncated=len(rows) > query.limit or any(clipped for _, clipped in selected),
    )
