"""Bind the existing bounded graph to the private live telemetry provider."""

import logging
import os
from dataclasses import dataclass
from typing import Protocol

from openai import AsyncOpenAI

from incident_api.investigation.graph import Investigator
from incident_api.investigation.models import (
    InvestigationState,
    Limits,
    Pricing,
    ProgressEvent,
    Report,
)
from incident_api.investigation.responses import ResponsesModel
from incident_api.investigation.store import PostgresSession
from incident_api.telemetry.live import LiveEndpoints, LiveTelemetryProvider

from .store import DashboardStore

logger = logging.getLogger(__name__)


class Runner(Protocol):
    async def __call__(
        self,
        state: InvestigationState,
        session: PostgresSession,
    ) -> InvestigationState: ...


@dataclass(frozen=True, repr=False)
class LiveRunner:
    api_key: str
    endpoints: LiveEndpoints

    async def __call__(
        self,
        state: InvestigationState,
        session: PostgresSession,
    ) -> InvestigationState:
        telemetry = LiveTelemetryProvider(self.endpoints)
        try:
            async with AsyncOpenAI(
                api_key=self.api_key,
                base_url="https://api.openai.com/v1",
                max_retries=0,
                timeout=12,
            ) as client:
                return await Investigator(
                    telemetry,
                    ResponsesModel(client, state.model),
                    session,
                    state.request.dataset_id,
                ).run(state)
        finally:
            await telemetry.aclose()


@dataclass(frozen=True)
class LiveRuntime:
    store: DashboardStore
    runner: Runner
    model: str
    pricing: Pricing
    limits: Limits
    quota: int

    @classmethod
    def from_env(cls) -> "LiveRuntime | None":
        try:
            dsn, key, model = (
                os.environ[name].strip()
                for name in ("DATABASE_URL", "OPENAI_API_KEY", "OPENAI_MODEL")
            )
            quota = int(os.getenv("DASHBOARD_DAILY_QUOTA", "2"))
            if not (dsn and key and 0 < len(model) <= 100 and 1 <= quota <= 20):
                return None
            pricing = Pricing.model_validate(
                {
                    "input_nanos": os.environ["OPENAI_INPUT_NANOS_PER_TOKEN"],
                    "output_nanos": os.environ["OPENAI_OUTPUT_NANOS_PER_TOKEN"],
                }
            )
            limits = Limits.model_validate(
                {
                    field: value
                    for field in Limits.model_fields
                    if (value := os.getenv(f"INVESTIGATION_{field.upper()}"))
                    is not None
                }
            )
            endpoints = LiveEndpoints.model_validate(
                {
                    name: value
                    for name in LiveEndpoints.model_fields
                    if (value := os.getenv(f"DASHBOARD_{name.upper()}_URL")) is not None
                }
            )
        except (ValueError, KeyError):
            return None
        return cls(
            DashboardStore(dsn),
            LiveRunner(key, endpoints),
            model,
            pricing,
            limits,
            quota,
        )

    async def execute(self, queued: InvestigationState) -> None:
        try:
            async with self.store.session(queued.id) as session:
                state = await session.load()
                if state.stage == "done":
                    return
                try:
                    state = await self.runner(state, session)
                    if state.report is not None:
                        return
                except Exception as error:
                    logger.warning(
                        "Dashboard run %s failed (%s)", queued.id, type(error).__name__
                    )
                current = await session.load()
                if current.report is not None:
                    return
                failed = current.model_copy(
                    update={
                        "stage": "done",
                        "pending": None,
                        "report": Report(status="incomplete", reason="worker_failure"),
                    }
                )
                await session.save(
                    failed,
                    ProgressEvent(
                        kind="finished", stage="done", issue="worker_failure"
                    ),
                )
        except Exception as error:
            logger.warning(
                "Dashboard run %s could not persist a result (%s)",
                queued.id,
                type(error).__name__,
            )
