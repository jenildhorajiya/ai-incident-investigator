"""OpenTelemetry request instrumentation for the checkout demo."""

from time import perf_counter

from fastapi import FastAPI
from opentelemetry._logs import SeverityNumber
from opentelemetry.exporter.otlp.proto.http._log_exporter import OTLPLogExporter
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk._logs import LoggerProvider
from opentelemetry.sdk._logs.export import BatchLogRecordProcessor
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import SpanKind, StatusCode, format_trace_id
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
from starlette.middleware.base import RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response

PROPAGATOR = TraceContextTextMapPropagator()


class Telemetry:
    def __init__(self, service: str, endpoint: str | None) -> None:
        resource = Resource.create({"service.name": service})
        endpoint = endpoint.rstrip("/") if endpoint else None
        readers = []
        if endpoint:
            readers.append(
                PeriodicExportingMetricReader(
                    OTLPMetricExporter(endpoint=f"{endpoint}/v1/metrics", timeout=2),
                    export_interval_millis=2_000,
                    export_timeout_millis=2_000,
                )
            )
        self.meters = MeterProvider(resource=resource, metric_readers=readers)
        self.traces = TracerProvider(resource=resource)
        self.logs = LoggerProvider(resource=resource)
        if endpoint:
            self.traces.add_span_processor(
                BatchSpanProcessor(
                    OTLPSpanExporter(endpoint=f"{endpoint}/v1/traces", timeout=2)
                )
            )
            self.logs.add_log_record_processor(
                BatchLogRecordProcessor(
                    OTLPLogExporter(endpoint=f"{endpoint}/v1/logs", timeout=2)
                )
            )
        self.tracer = self.traces.get_tracer(__name__)
        self.logger = self.logs.get_logger(__name__)
        self.service = service

    def shutdown(self) -> None:
        self.meters.shutdown()
        self.traces.shutdown()
        self.logs.shutdown()

    def instrument(self, app: FastAPI) -> None:
        meter = self.meters.get_meter(__name__)
        requests = meter.create_counter("checkout_http_requests")
        errors = meter.create_counter("checkout_http_errors")
        latency_buckets = (0.001, 0.005, 0.01, 0.05, 0.1, 0.5, 1, 2, 5)
        duration = meter.create_histogram(
            "checkout_http_duration",
            unit="s",
            explicit_bucket_boundaries_advisory=latency_buckets,
        )

        @app.middleware("http")
        async def observe(
            request: Request, call_next: RequestResponseEndpoint
        ) -> Response:
            if request.url.path == "/healthz":
                return await call_next(request)

            started = perf_counter()
            status = 500
            with self.tracer.start_as_current_span(
                request.method,
                context=PROPAGATOR.extract(request.headers),
                kind=SpanKind.SERVER,
                attributes={"http.request.method": request.method},
                record_exception=False,
            ) as span:
                try:
                    response = await call_next(request)
                    status = response.status_code
                    response.headers["X-Trace-ID"] = format_trace_id(
                        span.get_span_context().trace_id
                    )
                    return response
                finally:
                    elapsed = perf_counter() - started
                    route = getattr(request.scope.get("route"), "path", None)
                    if route:
                        span.update_name(f"{request.method} {route}")
                        span.set_attribute("http.route", route)
                    span.set_attribute("http.response.status_code", status)
                    if status >= 500:
                        span.set_status(StatusCode.ERROR)

                    labels = {"service_name": self.service}
                    requests.add(1, labels)
                    errors.add(int(status >= 400), labels)
                    duration.record(elapsed, labels)
                    self.logger.emit(
                        body="http.request.completed",
                        severity_number=(
                            SeverityNumber.ERROR
                            if status >= 500
                            else SeverityNumber.INFO
                        ),
                        attributes={
                            "http.request.method": request.method,
                            "http.route": route or "unmatched",
                            "http.response.status_code": status,
                            "duration_ms": elapsed * 1_000,
                        },
                    )
