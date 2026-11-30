"""HTTP entry point for the investigation API."""

from collections.abc import Awaitable, Callable
from typing import Literal

from fastapi import FastAPI, Request, Response
from pydantic import BaseModel

from .dashboard.routes import router


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"


app = FastAPI(title="AI Incident Investigator")
app.include_router(router)


@app.middleware("http")
async def private_cache(
    request: Request,
    call_next: Callable[[Request], Awaitable[Response]],
) -> Response:
    response = await call_next(request)
    if request.url.path.startswith("/api/live/"):
        response.headers["Cache-Control"] = "no-store, no-transform"
    return response


@app.get("/healthz", response_model=HealthResponse)
async def healthz() -> HealthResponse:
    """Report process liveness."""
    return HealthResponse()
