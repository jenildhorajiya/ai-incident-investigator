"""Public input, evidence, and error contracts for read-only telemetry."""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, model_validator

SECOND_NS = 1_000_000_000
MAX_WINDOW_MINUTES = 8 * 60
MAX_WINDOW_NS = MAX_WINDOW_MINUTES * 60 * SECOND_NS
Timestamp = Annotated[int, Field(strict=True, ge=0, le=2**63 - 1)]
TraceID = Annotated[str, Field(strict=True, pattern=r"^[0-9a-f]{32}$")]
SpanID = Annotated[str, Field(strict=True, pattern=r"^[0-9a-f]{16}$")]
ProviderMode = Literal["live", "replay"]


class Service(StrEnum):
    GATEWAY = "api-gateway"
    ORDER = "order-service"
    INVENTORY = "inventory-service"
    PAYMENT = "payment-service"


class Metric(StrEnum):
    REQUESTS = "requests"
    ERRORS = "errors"
    LATENCY = "latency"


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


class TimeWindow(Record):
    start_ns: Timestamp
    end_ns: Timestamp

    @model_validator(mode="after")
    def check_range(self) -> TimeWindow:
        if not 0 < self.end_ns - self.start_ns <= MAX_WINDOW_NS:
            raise ValueError(
                f"Window must be positive and at most {MAX_WINDOW_MINUTES} minutes"
            )
        return self


class MetricQuery(Record):
    service: Service
    window: TimeWindow
    metric: Metric


class LogQuery(Record):
    service: Service
    window: TimeWindow
    trace_id: TraceID | None = None
    limit: Annotated[int, Field(strict=True, ge=1, le=100)] = 20


class TraceQuery(Record):
    trace_id: TraceID
    limit: Annotated[int, Field(strict=True, ge=1, le=200)] = 80


class Provenance(Record):
    mode: ProviderMode
    backend: Literal["prometheus", "loki", "tempo"]
    locator: str
    dataset_id: str | None = None
    artifact: str | None = None


class Evidence(Record):
    evidence_id: str
    service: Service
    provenance: Provenance


class MetricEvidence(Evidence):
    kind: Literal["metric"] = "metric"
    metric: Metric
    window: TimeWindow
    value: Annotated[float, Field(ge=0)]
    unit: Literal["count", "seconds"]


class LogEvidence(Evidence):
    kind: Literal["log"] = "log"
    timestamp_ns: Timestamp
    message: str
    trace_id: TraceID | None = None
    span_id: SpanID | None = None
    level: str | None = None
    http_status: Annotated[int, Field(ge=100, le=599)] | None = None


class SpanEvidence(Evidence):
    kind: Literal["span"] = "span"
    trace_id: TraceID
    span_id: SpanID
    parent_span_id: SpanID | None = None
    name: str
    start_ns: Timestamp
    end_ns: Timestamp
    span_kind: str
    span_status: str
    status_message: str | None = None
    http_status: Annotated[int, Field(ge=100, le=599)] | None = None
    payment_limit_cents: int | None = None
    payment_amount_cents: int | None = None


class ToolResult[T: Evidence](Record):
    items: tuple[T, ...] = ()
    truncated: bool = False


class ErrorCode(StrEnum):
    TIMEOUT = "timeout"
    UNAVAILABLE = "unavailable"
    INVALID_DATA = "invalid_data"
    RESPONSE_TOO_LARGE = "response_too_large"
    OUTSIDE_CAPTURE = "outside_capture"


class ToolErrorDetail(Record):
    code: ErrorCode
    message: str
    retryable: bool


class TelemetryToolError(Exception):
    def __init__(self, code: ErrorCode, message: str) -> None:
        super().__init__(message)
        self.detail = ToolErrorDetail(
            code=code,
            message=message,
            retryable=code in {ErrorCode.TIMEOUT, ErrorCode.UNAVAILABLE},
        )


class TelemetryProvider(Protocol):
    async def summarize_metric(
        self, query: MetricQuery
    ) -> ToolResult[MetricEvidence]: ...

    async def search_logs(self, query: LogQuery) -> ToolResult[LogEvidence]: ...

    async def lookup_trace(self, query: TraceQuery) -> ToolResult[SpanEvidence]: ...
