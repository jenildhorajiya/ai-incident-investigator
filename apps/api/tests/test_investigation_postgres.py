"""Exercise durable recovery using a real replay and a killed model process."""

import asyncio
import os
import subprocess
import sys
from pathlib import Path
from uuid import UUID

import pytest
from investigation_support import ScriptedModel, new_state

from incident_api.investigation.graph import Investigator
from incident_api.investigation.models import Usage
from incident_api.investigation.store import (
    InvestigationBusy,
    PostgresInvestigationStore,
)
from incident_api.telemetry import ReplayTelemetryProvider

pytestmark = [
    pytest.mark.investigation_postgres,
    pytest.mark.skipif(
        not os.environ.get("DATABASE_URL")
        or not os.environ.get("INVESTIGATION_REPLAY_DIR"),
        reason="Requires a PostgreSQL database and a dependency-latency replay capture",
    ),
]


class InterruptedModel(ScriptedModel):
    async def generate(self, _prompt, _schema, _output_tokens):
        os._exit(75)


async def interrupt(run_id: UUID, replay_root: Path) -> None:
    provider = ReplayTelemetryProvider(replay_root)
    database = PostgresInvestigationStore(os.environ["DATABASE_URL"])
    async with database.session(run_id) as session:
        state = await session.load()
        await Investigator(
            provider, InterruptedModel(), session, provider.dataset_id
        ).run(state)


def test_postgres_resume_after_worker_exit() -> None:
    replay_root = Path(os.environ["INVESTIGATION_REPLAY_DIR"])
    provider = ReplayTelemetryProvider(replay_root)
    state = new_state(
        dataset_id=provider.dataset_id, window=provider.recorded_window("incident")
    )
    database = PostgresInvestigationStore(os.environ["DATABASE_URL"])

    async def create() -> None:
        await database.migrate()
        await database.migrate()
        async with database.session(state.id) as session:
            await session.create(state)
            with pytest.raises(InvestigationBusy):
                async with database.session(state.id):
                    pytest.fail("Two sessions acquired the same investigation")

    asyncio.run(create())
    child = subprocess.run(
        [sys.executable, __file__, str(state.id), str(replay_root)],
        env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1])},
        check=False,
        timeout=20,
        capture_output=True,
        text=True,
    )
    assert child.returncode == 75, child.stderr

    async def verify() -> None:
        async with database.session(state.id) as session:
            initial = await session.load()
            assert initial.interpretation is None
            assert initial.pending is not None
            assert initial.pending.reserved == Usage(
                input_tokens=100, output_tokens=900
            )
            assert (await session.progress())[-1].kind == "model_reserved"
            result = await Investigator(
                provider, ScriptedModel(), session, provider.dataset_id
            ).run(initial)
        async with database.session(state.id) as session:
            persisted = await session.load()
            events = await session.progress()
            assert persisted == result
            assert persisted.report.status == "complete"
            assert persisted.pending is None
            assert persisted.model_calls == 7
            assert persisted.tool_calls == 3
            assert persisted.charged == Usage(input_tokens=640, output_tokens=960)
            assert {row.kind for row in persisted.evidence} == {"metric", "log", "span"}
            assert len(events) == persisted.revision + 1
            assert any(event.kind == "call_interrupted" for event in events)
            assert any(
                event.trace_ids and event.duration_ms is not None for event in events
            )
            assert events[-1].kind == "finished"

    asyncio.run(verify())


if __name__ == "__main__":
    asyncio.run(interrupt(UUID(sys.argv[1]), Path(sys.argv[2])))
