"""Bind the existing bounded graph to the private live telemetry provider."""

import asyncio
import logging
import os
from dataclasses import dataclass
from typing import Protocol, get_args
from uuid import UUID

import httpx
import psycopg
from openai import AsyncOpenAI
from psycopg.conninfo import conninfo_to_dict

from incident_api.investigation.graph import Investigator
from incident_api.investigation.models import (
    InvestigationState,
    Limits,
    Pricing,
    ProgressEvent,
    Report,
)
from incident_api.investigation.responses import ResponsesModel
from incident_api.investigation.store import InvestigationBusy, PostgresSession
from incident_api.telemetry.live import (
    Backend,
    BackendAccess,
    LiveEndpoints,
    LiveTelemetryProvider,
)

from .hosted import hosted_mode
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
    access: dict[Backend, BackendAccess]

    async def __call__(
        self,
        state: InvestigationState,
        session: PostgresSession,
    ) -> InvestigationState:
        telemetry = LiveTelemetryProvider(self.endpoints, access=self.access)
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
    daily_cost_nanos: int | None = None
    active_limit: int = 2

    @classmethod
    def from_env(cls) -> "LiveRuntime | None":
        try:
            dsn, key, model = (
                os.environ[name].strip()
                for name in ("DATABASE_URL", "OPENAI_API_KEY", "OPENAI_MODEL")
            )
            hosted = hosted_mode()
            quota = int(os.getenv("DASHBOARD_DAILY_QUOTA", "2"))
            budget = int(os.getenv("DASHBOARD_DAILY_COST_NANOS", "50000000"))
            active_limit = int(os.getenv("DASHBOARD_MAX_ACTIVE", "2"))
            if hosted and not (1 <= budget <= 1_000_000_000 and 1 <= active_limit <= 4):
                return None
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
            if hosted:
                db = conninfo_to_dict(dsn)
                if "-pooler" in db.get("host", "") or db.get("sslmode") not in {
                    "verify-full",
                    "verify-ca",
                }:
                    return None
                if limits.cost_nanos > budget:
                    return None
            endpoints = LiveEndpoints.model_validate(
                {
                    name: value
                    for name in LiveEndpoints.model_fields
                    if (value := os.getenv(f"DASHBOARD_{name.upper()}_URL")) is not None
                }
            )
            access = {}
            for name in get_args(Backend):
                prefix = os.getenv(f"DASHBOARD_{name.upper()}_PREFIX", "")
                username = os.getenv(f"DASHBOARD_{name.upper()}_USER", "")
                token = os.getenv(f"DASHBOARD_{name.upper()}_TOKEN", "")
                https = getattr(endpoints, name).scheme == "https"
                if (hosted and not https) or bool(username) != bool(token):
                    return None
                if token and not https:
                    return None
                auth = httpx.BasicAuth(username, token) if token else None
                access[name] = BackendAccess(prefix, auth)
        except (ValueError, KeyError, psycopg.Error):
            return None
        return cls(
            DashboardStore(dsn),
            LiveRunner(key, endpoints, access),
            model,
            pricing,
            limits,
            quota,
            budget if hosted else None,
            active_limit,
        )

    async def recover(self) -> None:
        ids = await self.store.recoverable(self.active_limit)
        await asyncio.gather(*(self.execute(run_id) for run_id in ids))

    async def execute(self, run_id: UUID) -> None:
        try:
            async with self.store.session(run_id) as session:
                state = await session.load()
                if state.stage == "done":
                    return
                try:
                    state = await self.runner(state, session)
                    if state.report is not None:
                        logger.info(
                            "Dashboard run %s report=%s calls=%d tokens=%d "
                            "estimated_nanos=%d",
                            run_id,
                            state.report.status,
                            state.model_calls,
                            state.charged.total,
                            state.pricing.cost(state.charged),
                        )
                        return
                except Exception as error:
                    logger.warning(
                        "Dashboard run %s failed (%s)", run_id, type(error).__name__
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
        except InvestigationBusy:
            return
        except Exception as error:
            logger.warning(
                "Dashboard run %s could not persist a result (%s)",
                run_id,
                type(error).__name__,
            )
