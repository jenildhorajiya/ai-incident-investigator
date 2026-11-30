"""Durable dashboard ownership, atomic daily quota, and cursor-based reads."""

from pathlib import Path
from time import time_ns
from uuid import UUID

from psycopg.conninfo import conninfo_to_dict

from incident_api.investigation.models import InvestigationState, ProgressEvent
from incident_api.investigation.store import (
    PostgresInvestigationStore,
    PostgresSession,
)


def valid_hosted_dsn(dsn: str) -> bool:
    """Require direct, certificate-verified hosted database connections."""
    settings = conninfo_to_dict(dsn)
    host = settings.get("host", "")
    return bool(
        host
        and "-pooler" not in host
        and settings.get("sslmode")
        in {
            "verify-full",
            "verify-ca",
        }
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
        self,
        owner: str,
        limit: int,
        state: InvestigationState,
        *,
        daily_cost_nanos: int | None = None,
        active_limit: int = 2,
    ) -> None:
        async with await self._connect() as connection, connection.transaction():
            if daily_cost_nanos is not None:
                # Serialize hosted admission across processes and owners.
                await connection.execute(
                    "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                    ("dashboard-hosted-admission",),
                )
                active = await connection.execute(
                    """SELECT count(*) FROM investigations
                       JOIN dashboard_runs USING (id) WHERE snapshot->>'stage' <> 'done'
                       AND (snapshot->>'deadline_ns')::bigint > %s""",
                    (time_ns(),),
                )
                if (await active.fetchone())[0] >= active_limit:
                    raise QuotaExhausted(
                        "Live investigation capacity reached. Try again shortly."
                    )
                reservation = await connection.execute(
                    """INSERT INTO dashboard_daily_cost (day, reserved_nanos)
                       SELECT (now() AT TIME ZONE 'UTC')::date, %s
                       WHERE %s <= %s
                       ON CONFLICT (day) DO UPDATE
                       SET reserved_nanos = dashboard_daily_cost.reserved_nanos
                           + EXCLUDED.reserved_nanos
                       WHERE dashboard_daily_cost.reserved_nanos
                           + EXCLUDED.reserved_nanos <= %s
                       RETURNING reserved_nanos""",
                    (
                        state.limits.cost_nanos,
                        state.limits.cost_nanos,
                        daily_cost_nanos,
                        daily_cost_nanos,
                    ),
                )
                if await reservation.fetchone() is None:
                    raise QuotaExhausted("Daily project model budget reached (UTC).")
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
                raise QuotaExhausted("Daily investigation quota reached (UTC).")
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

    async def read_login(self, token_hash: str) -> tuple[int, str] | None:
        async with await self._connect() as connection:
            cursor = await connection.execute(
                """SELECT github_id, login FROM dashboard_hosted_sessions
                   WHERE token_hash = %s AND expires_at > clock_timestamp()""",
                (token_hash,),
            )
            return await cursor.fetchone()

    async def write_login(
        self,
        token_hash: str,
        github_id: int,
        login: str,
        seconds: int,
        *,
        previous: str | None,
    ) -> None:
        async with await self._connect() as connection, connection.transaction():
            await connection.execute(
                """DELETE FROM dashboard_hosted_sessions
                   WHERE expires_at <= clock_timestamp() OR token_hash = %s""",
                (previous,),
            )
            await connection.execute(
                """INSERT INTO dashboard_hosted_sessions
                   VALUES (%s, %s, %s,
                           clock_timestamp() + make_interval(secs => %s))""",
                (token_hash, github_id, login, seconds),
            )

    async def revoke_login(self, token_hash: str) -> None:
        async with await self._connect() as connection:
            await connection.execute(
                "DELETE FROM dashboard_hosted_sessions WHERE token_hash = %s",
                (token_hash,),
            )

    async def recoverable(self, limit: int) -> tuple[UUID, ...]:
        async with await self._connect() as connection:
            cursor = await connection.execute(
                """SELECT id FROM investigations JOIN dashboard_runs USING (id)
                   WHERE snapshot->>'stage' <> 'done'
                   AND (snapshot->>'deadline_ns')::bigint > %s
                   ORDER BY updated_at LIMIT %s""",
                (time_ns(), limit),
            )
            return tuple(row[0] for row in await cursor.fetchall())
