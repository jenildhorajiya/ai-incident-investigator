"""FastAPI factory for the four independently running demo services."""

import asyncio
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import TypeVar

import httpx
from fastapi import FastAPI, HTTPException, Request
from opentelemetry.trace import SpanKind, StatusCode, get_current_span
from pydantic import BaseModel, ValidationError

from checkout_demo.contracts import (
    CheckoutRequest,
    CheckoutResponse,
    InventoryResponse,
    PaymentRequest,
    PaymentResponse,
)
from checkout_demo.faults import HEADER, Fault, InventoryStore
from checkout_demo.telemetry import PROPAGATOR, Telemetry

VALID_FAULTS = frozenset(Fault)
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
    faults_enabled = os.getenv("DEMO_ENABLE_FAULTS") == "1"
    inventory_store = InventoryStore(telemetry.tracer)

    def fault_for(request: Request) -> str | None:
        fault = request.headers.get(HEADER)
        return fault if faults_enabled and fault in VALID_FAULTS else None

    async def call(
        host: str,
        path: str,
        payload: BaseModel,
        model: type[ResponseModel],
        fault: str | None,
    ) -> ResponseModel:
        with telemetry.tracer.start_as_current_span(
            "POST",
            kind=SpanKind.CLIENT,
            attributes={"http.request.method": "POST", "server.address": host},
            record_exception=False,
        ) as span:
            headers: dict[str, str] = {}
            PROPAGATOR.inject(headers)
            if fault is not None:
                headers[HEADER] = fault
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
        async def checkout(
            payload: CheckoutRequest, request: Request
        ) -> CheckoutResponse:
            return await call(
                "order-service",
                "/orders",
                payload,
                CheckoutResponse,
                fault_for(request),
            )

    elif service == "order-service":

        @app.post("/orders")
        async def order(payload: CheckoutRequest, request: Request) -> CheckoutResponse:
            fault = fault_for(request)
            inventory = await call(
                "inventory-service", "/availability", payload, InventoryResponse, fault
            )
            total = inventory.unit_price_cents * payload.quantity
            await call(
                "payment-service",
                "/authorizations",
                PaymentRequest(amount_cents=total),
                PaymentResponse,
                fault,
            )
            return CheckoutResponse(status="confirmed", total_cents=total)

    elif service == "inventory-service":

        @app.post("/availability")
        async def availability(
            _payload: CheckoutRequest, request: Request
        ) -> InventoryResponse:
            fault = fault_for(request)
            if fault == Fault.INVENTORY_UNAVAILABLE:
                raise HTTPException(503, "inventory temporarily unavailable")
            price = await inventory_store.read(fault)
            return InventoryResponse(available=True, unit_price_cents=price)

    else:

        @app.post("/authorizations")
        async def authorize(
            payload: PaymentRequest, request: Request
        ) -> PaymentResponse:
            fault = fault_for(request)
            if fault == Fault.PAYMENT_DELAY:
                await asyncio.sleep(0.35)
            limit = 100
            if fault == Fault.PAYMENT_LIMIT and payload.amount_cents > limit:
                get_current_span().add_event(
                    "payment.authorization.rejected",
                    {
                        "payment.limit_cents": limit,
                        "payment.amount_cents": payload.amount_cents,
                    },
                )
                raise HTTPException(422, "amount exceeds configured limit")
            return PaymentResponse(status="authorized")

    return app
