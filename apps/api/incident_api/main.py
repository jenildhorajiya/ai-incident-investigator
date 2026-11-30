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
from .dashboard.store import DashboardStore, HostedDatabaseConfigError, hosted_dsn
from .dashboard.worker import LiveRuntime


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"


class ReadinessResponse(HealthResponse):
    database: Literal["ready", "not_configured", "unavailable"]


logger = logging.getLogger(__name__)


async def verify_database(dsn: str) -> None:
    database = DashboardStore(hosted_dsn(dsn))
    try:
        await database.migrate()
    except psycopg.OperationalError:
        await asyncio.sleep(1)
        await database.migrate()


def database_failure(error: Exception) -> str:
    if isinstance(error, HostedDatabaseConfigError):
        return str(error)
    if isinstance(error, psycopg.errors.InsufficientPrivilege):
        return "database role cannot apply schema"
    if isinstance(error, psycopg.ProgrammingError):
        return "invalid connection or schema configuration"
    # Provider errors may contain usernames and connection details. Log only
    # fixed descriptions derived from their diagnostic category.
    detail = str(error).lower()
    for keywords, reason in (
        (("does not match host name", "hostname mismatch"), "TLS hostname mismatch"),
        (("root certificate file", "sslrootcert"), "TLS trust store could not load"),
        (("unable to get", "self-signed certificate"), "TLS issuer is not trusted"),
        (("certificate", "tls"), "TLS verification failed"),
        (("channel binding",), "database channel binding failed"),
        (("authentication", "password", "role"), "database authentication failed"),
        (("endpoint", "hostname", "timeout", "refused"), "database unreachable"),
        (("does not exist",), "configured database does not exist"),
    ):
        if any(word in detail for word in keywords):
            return reason
    return "database connection or schema migration failed"


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    app.state.hosted_ready = True
    app.state.database = "not_configured"
    recovery = None
    if hosted_mode():
        dsn = os.getenv("DATABASE_URL", "").strip()
        if dsn:
            try:
                await verify_database(dsn)
                app.state.database = "ready"
            except (ValueError, psycopg.Error) as error:
                logger.warning(
                    "Hosted database startup check: %s", database_failure(error)
                )
                app.state.database = "unavailable"
        if os.getenv("DASHBOARD_LIVE_ENABLED") == "1":
            live = LiveRuntime.from_env()
            if (
                live is None
                or HostedSessions.from_env() is None
                or app.state.database != "ready"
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
        database=getattr(request.app.state, "database", "not_configured")
    )
