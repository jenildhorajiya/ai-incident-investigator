"""HTTP entry point for the investigation API."""

from typing import Literal

from fastapi import FastAPI
from pydantic import BaseModel


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"


app = FastAPI(title="AI Incident Investigator")


@app.get("/healthz", response_model=HealthResponse)
async def healthz() -> HealthResponse:
    """Report process liveness."""
    return HealthResponse()
