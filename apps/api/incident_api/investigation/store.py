"""PostgreSQL snapshots, progress events, and single-run session leases."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Protocol
from uuid import UUID

from psycopg import AsyncConnection
from psycopg.types.json import Jsonb

from .models import InvestigationState, ProgressEvent


class InvestigationBusy(Exception):
    """Another session currently owns this run."""


class SnapshotStore(Protocol):
    async def save(
        self, state: InvestigationState, event: ProgressEvent
    ) -> InvestigationState: ...


class PostgresInvestigationStore:
    def __init__(self, dsn: str) -> None:
        self._dsn = dsn

    async def _connect(self) -> AsyncConnection:
        return await AsyncConnection.connect(
            self._dsn,
            autocommit=True,
            connect_timeout=5,
            options="-c statement_timeout=3000 -c lock_timeout=1500",
        )

    async def migrate(self) -> None:
        migration = Path(__file__).with_name("migrations") / "0001_initial.sql"
        async with await self._connect() as connection, connection.transaction():
            await connection.execute(migration.read_text())

    @asynccontextmanager
    async def session(self, run_id: UUID) -> AsyncIterator[PostgresSession]:
        async with await self._connect() as connection:
            cursor = await connection.execute(
                "SELECT pg_try_advisory_lock(hashtextextended(%s, 0))", (str(run_id),)
            )
            row = await cursor.fetchone()
            if row is None or not row[0]:
                raise InvestigationBusy(
                    "This investigation already has an active session"
                )
            yield PostgresSession(connection, run_id)


class PostgresSession:
    def __init__(self, connection: AsyncConnection, run_id: UUID) -> None:
        self._connection = connection
        self.id = run_id

    async def create(self, state: InvestigationState) -> None:
        if state.id != self.id or state.revision != 0:
            raise ValueError("New investigation does not match its session")
        async with self._connection.transaction():
            await self._connection.execute(
                "INSERT INTO investigations (id, revision, snapshot) "
                "VALUES (%s, 0, %s)",
                (self.id, Jsonb(state.model_dump(mode="json"))),
            )
            await self._event(0, ProgressEvent(kind="created", stage=state.stage))

    async def load(self) -> InvestigationState:
        cursor = await self._connection.execute(
            "SELECT snapshot FROM investigations WHERE id = %s", (self.id,)
        )
        row = await cursor.fetchone()
        if row is None:
            raise LookupError("Investigation not found")
        return InvestigationState.model_validate(row[0])

    async def progress(self) -> tuple[ProgressEvent, ...]:
        cursor = await self._connection.execute(
            """SELECT event FROM investigation_progress
               WHERE investigation_id = %s ORDER BY sequence""",
            (self.id,),
        )
        return tuple(
            ProgressEvent.model_validate(row[0]) for row in await cursor.fetchall()
        )

    async def save(
        self, state: InvestigationState, event: ProgressEvent
    ) -> InvestigationState:
        if state.id != self.id:
            raise ValueError("Investigation does not match its session")
        updated = state.model_copy(update={"revision": state.revision + 1})
        async with self._connection.transaction():
            result = await self._connection.execute(
                """UPDATE investigations
                   SET revision = %s, snapshot = %s, updated_at = clock_timestamp()
                   WHERE id = %s AND revision = %s""",
                (
                    updated.revision,
                    Jsonb(updated.model_dump(mode="json")),
                    self.id,
                    state.revision,
                ),
            )
            if result.rowcount != 1:
                raise InvestigationBusy("Investigation revision changed")
            await self._event(updated.revision, event)
        return updated

    async def _event(self, sequence: int, event: ProgressEvent) -> None:
        await self._connection.execute(
            """INSERT INTO investigation_progress (investigation_id, sequence, event)
               VALUES (%s, %s, %s)""",
            (self.id, sequence, Jsonb(event.model_dump(mode="json"))),
        )
