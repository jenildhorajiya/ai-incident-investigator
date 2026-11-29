import asyncio

import httpx
import pytest

from checkout_demo.app import create_app


@pytest.mark.parametrize(
    ("upstream_status", "expected_status"),
    [(200, 200), (500, 502), (None, 504)],
)
def test_gateway_upstream_contract(
    upstream_status: int | None, expected_status: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)

    def order_service(request: httpx.Request) -> httpx.Response:
        assert request.url == "http://order-service:8000/orders"
        assert request.method == "POST"
        assert request.headers["traceparent"].startswith("00-")
        if upstream_status is None:
            raise httpx.ReadTimeout("test timeout")
        return httpx.Response(
            upstream_status, json={"status": "confirmed", "total_cents": 2500}
        )

    async def checkout() -> None:
        app = create_app("api-gateway", transport=httpx.MockTransport(order_service))
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://gateway"
            ) as client,
        ):
            response = await client.post(
                "/checkout", json={"sku": "demo", "quantity": 2}
            )
            assert response.status_code == expected_status
            if expected_status == 200:
                assert response.json() == {"status": "confirmed", "total_cents": 2500}
                assert len(response.headers["x-trace-id"]) == 32

    asyncio.run(checkout())
