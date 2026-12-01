"""Read-only HTTP adapter for the local Prometheus, Loki, and Tempo stack."""

import asyncio
import json
import math
import re
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import urlencode

import httpx
from pydantic import AnyHttpUrl, ConfigDict, field_validator

from .models import (
    SECOND_NS,
    ErrorCode,
    LogEvidence,
    LogQuery,
    Metric,
    MetricEvidence,
    MetricQuery,
    Provenance,
    Record,
    Service,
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
    metric_selector,
    seconds,
    span_result,
)

MAX_RESPONSE_BYTES = 2 * 1024 * 1024


class LiveEndpoints(Record):
    """Trusted backend origins supplied by the application, never by a query."""

    model_config = ConfigDict(validate_default=True)

    prometheus: AnyHttpUrl = "http://127.0.0.1:9090"
    loki: AnyHttpUrl = "http://127.0.0.1:3101"
    tempo: AnyHttpUrl = "http://127.0.0.1:3200"

    @field_validator("prometheus", "loki", "tempo")
    @classmethod
    def origin_only(cls, value: AnyHttpUrl) -> AnyHttpUrl:
        if (
            value.username is not None
            or value.password is not None
            or value.path not in (None, "/")
            or value.query is not None
            or value.fragment is not None
        ):
            raise ValueError("Backend URL must be a plain HTTP(S) origin")
        return value


Backend = Literal["prometheus", "loki", "tempo"]


@dataclass(frozen=True, repr=False)
class BackendAccess:
    """Trusted deployment settings for one read-only backend."""

    prefix: str = ""
    auth: httpx.BasicAuth | None = None

    def __post_init__(self) -> None:
        if self.prefix and not re.fullmatch(r"(?:/[A-Za-z0-9_-]+)+", self.prefix):
            raise ValueError("Invalid telemetry query prefix")


class LiveTelemetryProvider:
    def __init__(
        self,
        endpoints: LiveEndpoints | None = None,
        *,
        timeout_seconds: float = 3.0,
        access: dict[Backend, BackendAccess] | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if not 0 < timeout_seconds <= 10:
            raise ValueError(
                "Telemetry request timeout must be between 0 and 10 seconds"
            )
        self.endpoints = endpoints or LiveEndpoints()
        self.timeout_seconds = timeout_seconds
        self.access = access or {}
        self._client = httpx.AsyncClient(
            timeout=timeout_seconds,
            follow_redirects=False,
            trust_env=False,
            headers={"Accept": "application/json", "Accept-Encoding": "identity"},
            transport=transport,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _get(
        self,
        backend: Backend,
        path: str,
        params: dict[str, str] | None = None,
        *,
        allow_missing: bool = False,
    ) -> dict | None:
        origin = getattr(self.endpoints, backend)
        access = self.access.get(backend, BackendAccess())
        if access.auth is not None and origin.scheme != "https":
            raise ValueError("Telemetry credentials require HTTPS")
        url = str(origin).rstrip("/") + access.prefix + path
        data = bytearray()
        try:
            async with (
                asyncio.timeout(self.timeout_seconds),
                self._client.stream(
                    "GET", url, params=params, auth=access.auth
                ) as response,
            ):
                if allow_missing and response.status_code == 404:
                    return None
                response.raise_for_status()
                if response.headers.get("content-encoding", "identity") != "identity":
                    raise TelemetryToolError(
                        ErrorCode.INVALID_DATA, "Unexpected telemetry response encoding"
                    )
                async for chunk in response.aiter_bytes(chunk_size=64 * 1024):
                    if len(data) + len(chunk) > MAX_RESPONSE_BYTES:
                        raise TelemetryToolError(
                            ErrorCode.RESPONSE_TOO_LARGE,
                            "Telemetry response exceeded 2 MiB",
                        )
                    data.extend(chunk)
        except (TimeoutError, httpx.TimeoutException):
            raise TelemetryToolError(
                ErrorCode.TIMEOUT, "Telemetry backend timed out"
            ) from None
        except httpx.HTTPStatusError as error:
            raise TelemetryToolError(
                ErrorCode.UNAVAILABLE,
                f"Telemetry backend returned HTTP {error.response.status_code}",
            ) from None
        except httpx.HTTPError:
            raise TelemetryToolError(
                ErrorCode.UNAVAILABLE, "Telemetry backend request failed"
            ) from None
        document = checked(lambda: json.loads(data))
        if not isinstance(document, dict):
            raise TelemetryToolError(ErrorCode.INVALID_DATA, "Expected a JSON object")
        return document

    async def check_access(self, window: TimeWindow) -> dict[Backend, str]:
        """Check bounded hands-off queries for host readiness. Return no telemetry."""

        async def tempo() -> None:
            doc = await self._get(
                "tempo",
                "/api/search",
                {
                    "tags": f"service.name={Service.GATEWAY}",
                    "start": str(window.start_ns // SECOND_NS),
                    "end": str(window.end_ns // SECOND_NS),
                    "limit": "1",
                },
            )
            if doc is None or (
                not isinstance(doc.get("traces"), list)
                and not ("traces" not in doc and isinstance(doc.get("metrics"), dict))
            ):
                raise TelemetryToolError(
                    ErrorCode.INVALID_DATA, "Unexpected search result"
                )

        results = await asyncio.gather(
            self.summarize_metric(
                MetricQuery(
                    service=Service.GATEWAY, window=window, metric=Metric.REQUESTS
                )
            ),
            self.search_logs(LogQuery(service=Service.GATEWAY, window=window, limit=1)),
            tempo(),
            return_exceptions=True,
        )
        failures: dict[Backend, str] = {}
        backends: tuple[Backend, ...] = ("prometheus", "loki", "tempo")
        for backend, result in zip(backends, results, strict=True):
            if isinstance(result, TelemetryToolError):
                failures[backend] = result.detail.message
            elif isinstance(result, BaseException):
                raise result
        return failures

    async def summarize_metric(self, query: MetricQuery) -> ToolResult[MetricEvidence]:
        window = query.window
        start, end = seconds(window.start_ns), seconds(window.end_ns)
        step = str(
            max(1, math.ceil((window.end_ns - window.start_ns) / (120 * SECOND_NS)))
        )
        series = {}
        request_selectors = []
        for name in METRIC_NAMES[query.metric]:
            selector = metric_selector(name, query.service)
            params = {"query": selector, "start": start, "end": end, "step": step}
            document = await self._get("prometheus", METRIC_PATH, params)
            series[name] = checked(
                lambda document=document: result_rows(document, "matrix")
            )
            request_selectors.append(selector)
        locator = (
            METRIC_PATH
            + "?"
            + urlencode(
                {"query": request_selectors, "start": start, "end": end, "step": step},
                doseq=True,
            )
        )
        source = Provenance(mode="live", backend="prometheus", locator=locator)
        return checked(lambda: metric_result(query, series, source))

    async def search_logs(self, query: LogQuery) -> ToolResult[LogEvidence]:
        params = {
            "query": log_selector(query),
            "start": str(query.window.start_ns),
            "end": str(query.window.end_ns),
            "limit": str(query.limit + 1),
            "direction": "backward",
        }
        document = await self._get("loki", LOG_PATH, params)
        source = Provenance(
            mode="live", backend="loki", locator=LOG_PATH + "?" + urlencode(params)
        )
        return checked(
            lambda: log_result(query, [result_rows(document, "streams")], source)
        )

    async def lookup_trace(self, query: TraceQuery) -> ToolResult[SpanEvidence]:
        path = f"/api/traces/{query.trace_id}"
        document = await self._get("tempo", path, allow_missing=True)
        if document is None:
            return ToolResult()
        source = Provenance(mode="live", backend="tempo", locator=path)
        return checked(lambda: span_result(query, document, source))


def result_rows(document: dict | None, kind: str) -> list[dict[str, Any]]:
    if document is None or document.get("status") != "success":
        raise ValueError("Query was unsuccessful")
    data = document["data"]
    if data["resultType"] != kind or not isinstance(data["result"], list):
        raise ValueError("Unexpected query result type")
    return data["result"]
