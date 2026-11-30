"""Durable dashboard ownership, atomic daily quota, and cursor-based reads."""

from pathlib import Path
from uuid import UUID

from incident_api.investigation.models import InvestigationState, ProgressEvent
from incident_api.investigation.store import (
    PostgresInvestigationStore,
    PostgresSession,
)


class QuotaExhausted(Exception):
    """The owner has used their allowed number of starts for this UTC day."""


class DashboardStore(PostgresInvestigationStore):
    async def migrate(self) -> None:
        await super().migrate()
        migration = Path(__file__).with_name("schema.sql")
        async with await self._connect() as connection, connection.transaction():
            await connection.execute(migration.read_text())

    async def create_owned(
        self, owner: str, limit: int, state: InvestigationState
    ) -> None:
        async with await self._connect() as connection, connection.transaction():
            result = await connection.execute(
                """
                INSERT INTO dashboard_quota (owner, day, started)
                VALUES (%s, (now() AT TIME ZONE 'UTC')::date, 1)
                ON CONFLICT (owner, day) DO UPDATE
                SET started = dashboard_quota.started + 1
                WHERE dashboard_quota.started < %s
                RETURNING started
                """,
                (owner, limit),
            )
            if await result.fetchone() is None:
                raise QuotaExhausted
            await PostgresSession(connection, state.id).create(state)
            await connection.execute(
                "INSERT INTO dashboard_runs (id, owner) VALUES (%s, %s)",
                (state.id, owner),
            )

    async def read_owned(
        self,
        owner: str,
        run_id: UUID,
        after: int | None = None,
    ) -> tuple[InvestigationState, tuple[tuple[int, ProgressEvent], ...]]:
        async with await self._connect() as connection:
            cursor = await connection.execute(
                """
                SELECT snapshot FROM investigations JOIN dashboard_runs USING (id)
                WHERE id = %s AND owner = %s
                """,
                (run_id, owner),
            )
            row = await cursor.fetchone()
            if row is None:
                raise LookupError
            state = InvestigationState.model_validate(row[0])
            if after is None:
                return state, ()
            cursor = await connection.execute(
                """
                SELECT sequence, event FROM investigation_progress
                WHERE investigation_id = %s AND sequence > %s AND sequence <= %s
                ORDER BY sequence LIMIT 100
                """,
                (run_id, after, state.revision),
            )
            return state, tuple(
                (sequence, ProgressEvent.model_validate(event))
                for sequence, event in await cursor.fetchall()
            )
