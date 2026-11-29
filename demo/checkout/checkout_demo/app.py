"""FastAPI factory for the four independently running demo services."""

import asyncio
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import TypeVar

import httpx
from fastapi import FastAPI, HTTPException
from opentelemetry.trace import SpanKind, StatusCode
from pydantic import BaseModel, ValidationError

from checkout_demo.contracts import (
    CheckoutRequest,
    CheckoutResponse,
    InventoryResponse,
    PaymentRequest,
    PaymentResponse,
)
from checkout_demo.telemetry import PROPAGATOR, Telemetry

ResponseModel = TypeVar("ResponseModel", bound=BaseModel)


def create_app(
    service: str | None = None, *, transport: httpx.AsyncBaseTransport | None = None
) -> FastAPI:
    service = service or os.environ["DEMO_SERVICE"]
    if service not in {
        "api-gateway",
        "order-service",
        "inventory-service",
        "payment-service",
    }:
        raise ValueError(f"Unsupported demo service: {service}")

    telemetry = Telemetry(service, os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT"))
    client = httpx.AsyncClient(timeout=2.0, transport=transport, trust_env=False)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        try:
            async with client:
                yield
        finally:
            await asyncio.to_thread(telemetry.shutdown)

    app = FastAPI(title=service, lifespan=lifespan)
    telemetry.instrument(app)

    async def call(
        host: str, path: str, payload: BaseModel, model: type[ResponseModel]
    ) -> ResponseModel:
        with telemetry.tracer.start_as_current_span(
            "POST",
            kind=SpanKind.CLIENT,
            attributes={"http.request.method": "POST", "server.address": host},
            record_exception=False,
        ) as span:
            headers: dict[str, str] = {}
            PROPAGATOR.inject(headers)
            try:
                async with asyncio.timeout(2):
                    response = await client.post(
                        f"http://{host}:8000{path}",
                        json=payload.model_dump(),
                        headers=headers,
                    )
                span.set_attribute("http.response.status_code", response.status_code)
                response.raise_for_status()
                return model.model_validate_json(response.content)
            except (TimeoutError, httpx.TimeoutException):
                span.set_status(StatusCode.ERROR, "timeout")
                raise HTTPException(504, f"{host} timed out") from None
            except (httpx.HTTPError, ValidationError):
                span.set_status(StatusCode.ERROR, "upstream failure")
                raise HTTPException(
                    502, f"{host} returned an unusable response"
                ) from None

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    if service == "api-gateway":

        @app.post("/checkout")
        async def checkout(payload: CheckoutRequest) -> CheckoutResponse:
            return await call("order-service", "/orders", payload, CheckoutResponse)

    elif service == "order-service":

        @app.post("/orders")
        async def order(payload: CheckoutRequest) -> CheckoutResponse:
            inventory = await call(
                "inventory-service", "/availability", payload, InventoryResponse
            )
            total = inventory.unit_price_cents * payload.quantity
            await call(
                "payment-service",
                "/authorizations",
                PaymentRequest(amount_cents=total),
                PaymentResponse,
            )
            return CheckoutResponse(status="confirmed", total_cents=total)

    elif service == "inventory-service":

        @app.post("/availability")
        async def availability(_payload: CheckoutRequest) -> InventoryResponse:
            return InventoryResponse(available=True, unit_price_cents=1_250)

    else:

        @app.post("/authorizations")
        async def authorize(_payload: PaymentRequest) -> PaymentResponse:
            return PaymentResponse(status="authorized")

    return app
