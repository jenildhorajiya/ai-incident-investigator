"""Verify checkout and exported telemetry against a running Compose project."""

import re
from collections.abc import Callable
from time import monotonic, sleep, time_ns

import httpx
import pytest

pytestmark = pytest.mark.compose

SERVICES = {"api-gateway", "order-service", "payment-service", "inventory-service"}


def eventually(check: Callable[[], None], timeout: float = 45) -> None:
    deadline = monotonic() + timeout
    while True:
        try:
            check()
            return
        except (AssertionError, httpx.HTTPError):
            if monotonic() >= deadline:
                raise
            sleep(1)


def test_checkout_signals() -> None:
    with httpx.Client(timeout=3, trust_env=False) as client:

        def get(url: str, **params: str) -> dict:
            response = client.get(url, params=params)
            response.raise_for_status()
            return response.json()

        def metric(name: str) -> dict[str, float]:
            results = get("http://127.0.0.1:9090/api/v1/query", query=name)["data"][
                "result"
            ]
            return {
                row["metric"]["service_name"]: float(row["value"][1]) for row in results
            }

        def ready() -> None:
            for url in (
                "http://127.0.0.1:8080/healthz",
                "http://127.0.0.1:3200/ready",
                "http://127.0.0.1:3101/ready",
                "http://127.0.0.1:9090/-/ready",
                "http://127.0.0.1:3001/explore",
            ):
                client.get(url).raise_for_status()
            sources = client.get("http://127.0.0.1:3001/api/datasources")
            sources.raise_for_status()
            assert {item["uid"] for item in sources.json()} >= {
                "demo-prometheus",
                "demo-loki",
                "demo-tempo",
            }

        eventually(ready)
        baseline_errors = metric("checkout_http_errors_total").get("api-gateway", 0)
        start_ns = time_ns() - 1_000_000_000
        response = client.post(
            "http://127.0.0.1:8080/checkout", json={"sku": "demo", "quantity": 2}
        )
        assert response.status_code == 200, response.text
        assert response.json() == {"status": "confirmed", "total_cents": 2500}
        trace_id = response.headers["x-trace-id"]
        assert re.fullmatch(r"[0-9a-f]{32}", trace_id)

        invalid = client.post(
            "http://127.0.0.1:8080/checkout", json={"sku": "demo", "quantity": 0}
        )
        assert invalid.status_code == 422

        def trace_contains_checkout() -> None:
            trace = get(f"http://127.0.0.1:3200/api/traces/{trace_id}")
            batches = trace.get("batches", trace.get("resourceSpans", []))
            spans = {}
            for batch in batches:
                attributes = {
                    attribute["key"]: attribute["value"]
                    for attribute in batch["resource"]["attributes"]
                }
                service = attributes["service.name"]["stringValue"]
                for scope in batch["scopeSpans"]:
                    for span in scope["spans"]:
                        spans[span["spanId"]] = (service, span)
            servers = {
                service: span
                for service, span in spans.values()
                if span["kind"] in (2, "SPAN_KIND_SERVER")
            }
            assert set(servers) == SERVICES, trace
            for source, target in (
                ("api-gateway", "order-service"),
                ("order-service", "inventory-service"),
                ("order-service", "payment-service"),
            ):
                parent_id = servers[target].get("parentSpanId")
                assert parent_id in spans, f"Missing client span for {target}"
                caller, client_span = spans[parent_id]
                assert caller == source
                assert client_span["kind"] in (3, "SPAN_KIND_CLIENT")
                assert client_span["parentSpanId"] == servers[source]["spanId"]

        def logs_contain_checkout() -> None:
            data = get(
                "http://127.0.0.1:3101/loki/api/v1/query_range",
                query=f'{{service_name=~".+"}} | trace_id="{trace_id}"',
                start=str(start_ns),
            )["data"]
            services = {
                result["stream"]["service_name"]
                for result in data["result"]
                if any(
                    entry[1] == "http.request.completed" for entry in result["values"]
                )
            }
            assert services == SERVICES, data

        def metrics_contain_checkout() -> None:
            requests = metric("checkout_http_requests_total")
            errors = metric("checkout_http_errors_total")
            duration = metric("checkout_http_duration_seconds_sum")
            assert all(requests.get(service, 0) >= 1 for service in SERVICES), requests
            assert errors.get("api-gateway", 0) >= baseline_errors + 1, errors
            assert all(duration.get(service, 0) > 0 for service in SERVICES), duration

        eventually(trace_contains_checkout)
        eventually(logs_contain_checkout)
        eventually(metrics_contain_checkout)
