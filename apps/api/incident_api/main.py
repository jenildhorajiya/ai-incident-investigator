"""HTTP entry point for the investigation API."""

import asyncio
import logging
import os
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from typing import Literal

import psycopg
from fastapi import FastAPI, HTTPException, Request, Response
from pydantic import BaseModel

from .dashboard.hosted import HostedSessions, hosted_mode
from .dashboard.routes import router
from .dashboard.store import DashboardStore, valid_hosted_dsn
from .dashboard.worker import LiveRuntime


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"


class ReadinessResponse(HealthResponse):
    database: Literal["ready", "not_configured"]


logger = logging.getLogger(__name__)


async def verify_database(dsn: str) -> None:
    if not valid_hosted_dsn(dsn):
        raise ValueError("Hosted database requires a direct TLS connection")
    database = DashboardStore(dsn)
    try:
        await database.migrate()
    except psycopg.OperationalError:
        await asyncio.sleep(1)
        await database.migrate()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    app.state.hosted_ready = True
    app.state.database_ready = False
    recovery = None
    if hosted_mode():
        dsn = os.getenv("DATABASE_URL", "").strip()
        if dsn:
            try:
                await verify_database(dsn)
                app.state.database_ready = True
            except (ValueError, psycopg.Error):
                logger.warning(
                    "Hosted database configuration or migration check failed."
                )
                app.state.hosted_ready = False
        if os.getenv("DASHBOARD_LIVE_ENABLED") == "1":
            live = LiveRuntime.from_env()
            if (
                live is None
                or HostedSessions.from_env() is None
                or not app.state.database_ready
            ):
                app.state.hosted_ready = False
            else:
                # No idle database polling. A startup or new request wakes the service.
                recovery = asyncio.create_task(live.recover())
    try:
        yield
    finally:
        if recovery:
            recovery.cancel()
            with suppress(asyncio.CancelledError, psycopg.Error):
                await recovery


app = FastAPI(title="AI Incident Investigator", lifespan=lifespan)
app.include_router(router)


@app.middleware("http")
async def private_cache(
    request: Request,
    call_next: Callable[[Request], Awaitable[Response]],
) -> Response:
    response = await call_next(request)
    if request.url.path.startswith("/api/live/"):
        response.headers["Cache-Control"] = "no-store, no-transform"
        response.headers["Referrer-Policy"] = "no-referrer"
    return response


@app.get("/healthz", response_model=HealthResponse)
async def healthz() -> HealthResponse:
    """Report process liveness."""
    return HealthResponse()


@app.get("/readyz", response_model=ReadinessResponse)
async def readyz(request: Request) -> ReadinessResponse:
    """Report whether the configured service completed its startup checks."""
    if not getattr(request.app.state, "hosted_ready", True):
        raise HTTPException(503, "Hosted service is not ready.")
    return ReadinessResponse(
        database="ready"
        if getattr(request.app.state, "database_ready", False)
        else "not_configured",
    )
