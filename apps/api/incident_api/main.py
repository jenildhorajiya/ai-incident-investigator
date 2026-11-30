"""HTTP entry point for the investigation API."""

import asyncio
import os
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from typing import Literal

import psycopg
from fastapi import FastAPI, HTTPException, Request, Response
from pydantic import BaseModel

from .dashboard.hosted import HostedSessions, hosted_mode
from .dashboard.routes import router
from .dashboard.worker import LiveRuntime


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    app.state.hosted_ready = True
    recovery = None
    if hosted_mode() and os.getenv("DASHBOARD_LIVE_ENABLED") == "1":
        live = LiveRuntime.from_env()
        if live is None or HostedSessions.from_env() is None:
            app.state.hosted_ready = False
        else:
            # No idle database polling. A startup or new request wakes the service.
            await live.store.migrate()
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


@app.get("/readyz", response_model=HealthResponse)
async def readyz(request: Request) -> HealthResponse:
    """Report whether the configured service completed its startup checks."""
    if not getattr(request.app.state, "hosted_ready", True):
        raise HTTPException(503, "Hosted live mode is not ready.")
    return HealthResponse()
