"""Request-scoped controls for the isolated local scenario stack."""

import asyncio
from enum import StrEnum

from fastapi import HTTPException
from opentelemetry.trace import StatusCode, Tracer

HEADER = "X-Demo-Fault"


class Fault(StrEnum):
    PAYMENT_DELAY = "payment-delay"
    INVENTORY_UNAVAILABLE = "inventory-unavailable"
    POOL_CONTENTION = "pool-contention"
    CACHE_UNAVAILABLE = "cache-unavailable"
    PAYMENT_LIMIT = "payment-limit"


class InventoryStore:
    """Local cache and synthetic database pool for demo inventory reads."""

    def __init__(self, tracer: Tracer) -> None:
        self.tracer = tracer
        self.cache = {"unit_price_cents": 1_250}
        self.pool = asyncio.Semaphore(1)

    async def read(self, fault: str | None) -> int:
        with self.tracer.start_as_current_span("inventory.cache.read") as cache_span:
            if fault == Fault.CACHE_UNAVAILABLE:
                cache_span.set_status(StatusCode.ERROR, "cache unavailable")
                cached = None
            elif fault == Fault.POOL_CONTENTION:
                cached = None
            else:
                cached = self.cache.get("unit_price_cents")

        if cached is not None:
            return cached
        with self.tracer.start_as_current_span(
            "inventory.database.read", record_exception=False
        ) as db_span:
            try:
                await asyncio.wait_for(
                    self.pool.acquire(),
                    timeout=0.06 if fault == Fault.POOL_CONTENTION else 0.16,
                )
            except TimeoutError:
                db_span.set_status(StatusCode.ERROR, "pool acquisition timed out")
                raise HTTPException(503, "inventory temporarily unavailable") from None

            try:
                # Simulate a connection held by a slow query in the local demo.
                await asyncio.sleep(0.24 if fault == Fault.POOL_CONTENTION else 0.02)
                return 1_250
            finally:
                self.pool.release()
