"""Store immutable runbook editions and read ranked candidates from PostgreSQL."""

import asyncio
from pathlib import Path

import psycopg
from psycopg import AsyncConnection
from psycopg.rows import dict_row

from .documents import Runbook, digest
from .embeddings import MAX_BATCH, Embedder, vector_literal
from .models import (
    CANDIDATES,
    Citation,
    IngestResult,
    Passage,
    RunbookToolError,
    SearchQuery,
)

PASSAGE = """
    c.slug, c.version, c.section, c.chunk, c.body_hash, c.section_title,
    c.body, v.title, v.service, v.tags
"""
JOINS = "FROM runbook_chunks c JOIN runbook_versions v USING (slug, version)"
FILTERS = """
    v.active
    AND (%(service)s::text IS NULL OR v.service = %(service)s)
    AND v.tags @> %(tags)s::text[]
"""
KEYWORD_SQL = f"""
    SELECT {PASSAGE}
    {JOINS}
    CROSS JOIN websearch_to_tsquery('english', %(text)s) AS q
    WHERE {FILTERS} AND c.search_document @@ q
    ORDER BY ts_rank_cd(c.search_document, q) DESC, c.slug, c.section, c.chunk
    LIMIT %(candidates)s
"""
VECTOR_SQL = f"""
    WITH nearest AS MATERIALIZED (
        SELECT e.model, e.input_hash, e.embedding <=> %(vector)s::vector AS distance
        FROM runbook_embeddings e
        WHERE e.model = %(model)s AND EXISTS (
            SELECT 1 {JOINS}
            WHERE {FILTERS}
              AND c.embedding_model = e.model AND c.embedding_hash = e.input_hash
        )
        ORDER BY e.embedding <=> %(vector)s::vector
        LIMIT %(candidates)s
    )
    SELECT {PASSAGE}
    {JOINS}
    JOIN nearest e
      ON c.embedding_model = e.model AND c.embedding_hash = e.input_hash
    WHERE {FILTERS}
    ORDER BY e.distance, c.slug, c.section, c.chunk
    LIMIT %(candidates)s
"""


def to_passage(row: dict) -> Passage:
    return Passage(
        citation=Citation(
            slug=row["slug"],
            version=row["version"],
            section=row["section"],
            chunk=row["chunk"],
            sha256=row["body_hash"],
        ),
        title=row["title"],
        section_title=row["section_title"],
        service=row["service"],
        tags=row["tags"],
        text=row["body"],
    )


class RunbookRepository:
    def __init__(self, dsn: str) -> None:
        self._dsn = dsn

    async def _connect(self) -> AsyncConnection:
        return await AsyncConnection.connect(
            self._dsn,
            autocommit=True,
            row_factory=dict_row,
            connect_timeout=4,
            options="-c statement_timeout=2500 -c lock_timeout=1500",
        )

    async def migrate(self) -> None:
        migration = Path(__file__).with_name("migrations") / "0001_runbooks.sql"
        async with await self._connect() as connection, connection.transaction():
            await connection.execute("SELECT pg_advisory_xact_lock(56335720)")
            await connection.execute(migration.read_text())

    async def ingest(self, runbook: Runbook, embedder: Embedder) -> IngestResult:
        """Cache successful batches, then atomically publish the active edition."""
        meta = runbook.metadata
        try:
            async with asyncio.timeout(45), await self._connect() as connection:
                lock = await connection.execute(
                    "SELECT pg_try_advisory_lock(hashtextextended(%s, 53)) AS acquired",
                    (meta.slug,),
                )
                if not (await lock.fetchone())["acquired"]:
                    raise RunbookToolError(
                        "unavailable", "This runbook is being ingested"
                    )

                versions = await connection.execute(
                    """SELECT version, source_hash, embedding_model
                       FROM runbook_versions
                       WHERE slug = %s AND (version = %s OR active)
                       ORDER BY version DESC""",
                    (meta.slug, meta.version),
                )
                rows = await versions.fetchall()
                for version in rows:
                    if version["version"] != meta.version:
                        continue
                    if (version["source_hash"], version["embedding_model"]) != (
                        runbook.source_hash,
                        embedder.model,
                    ):
                        raise RunbookToolError(
                            "version_conflict",
                            "Bump the runbook version before changing it",
                        )
                    return IngestResult(
                        slug=meta.slug,
                        version=meta.version,
                        status="unchanged",
                        chunks=len(runbook.chunks),
                        embedded=0,
                    )
                if rows and meta.version <= rows[0]["version"]:
                    raise RunbookToolError(
                        "version_conflict", "New runbook versions must increase"
                    )

                embedded = await self._fill_cache(connection, runbook, embedder)
                await self._publish(connection, runbook, embedder.model)
                return IngestResult(
                    slug=meta.slug,
                    version=meta.version,
                    status="published",
                    chunks=len(runbook.chunks),
                    embedded=embedded,
                )
        except (TimeoutError, psycopg.errors.QueryCanceled):
            raise RunbookToolError("timeout", "Runbook ingestion timed out") from None
        except psycopg.Error:
            raise RunbookToolError(
                "unavailable", "Runbook database unavailable"
            ) from None

    @staticmethod
    async def _fill_cache(
        connection: AsyncConnection, runbook: Runbook, embedder: Embedder
    ) -> int:
        inputs = {
            chunk.embedding_hash: chunk.embedding_input for chunk in runbook.chunks
        }
        cached = await connection.execute(
            "SELECT input_hash FROM runbook_embeddings "
            "WHERE model = %s AND input_hash = ANY(%s)",
            (embedder.model, list(inputs)),
        )
        known = {row["input_hash"] for row in await cached.fetchall()}
        missing = [key for key in inputs if key not in known]
        for offset in range(0, len(missing), MAX_BATCH):
            batch = missing[offset : offset + MAX_BATCH]
            vectors = await embedder.embed([inputs[key] for key in batch])
            if len(vectors) != len(batch):
                raise RunbookToolError(
                    "invalid_embedding", "Wrong number of embeddings"
                )
            values = [
                (embedder.model, key, vector_literal(vector))
                for key, vector in zip(batch, vectors, strict=True)
            ]
            async with connection.transaction(), connection.cursor() as cursor:
                await cursor.executemany(
                    """INSERT INTO runbook_embeddings (model, input_hash, embedding)
                       VALUES (%s, %s, %s::vector) ON CONFLICT DO NOTHING""",
                    values,
                )
        return len(missing)

    @staticmethod
    async def _publish(
        connection: AsyncConnection, runbook: Runbook, model: str
    ) -> None:
        meta = runbook.metadata
        async with connection.transaction(), connection.cursor() as cursor:
            await cursor.execute(
                "UPDATE runbook_versions SET active = false WHERE slug = %s AND active",
                (meta.slug,),
            )
            await cursor.execute(
                """INSERT INTO runbook_versions
                   (slug, version, title, service, tags, source_hash,
                    embedding_model, active)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, true)""",
                (
                    meta.slug,
                    meta.version,
                    meta.title,
                    meta.service.value,
                    list(meta.tags),
                    runbook.source_hash,
                    model,
                ),
            )
            await cursor.executemany(
                """INSERT INTO runbook_chunks
                   (slug, version, section, chunk, section_title, body, body_hash,
                    search_context, embedding_model, embedding_hash)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                [
                    (
                        *chunk.citation.key,
                        chunk.section_title,
                        chunk.text,
                        chunk.citation.sha256,
                        chunk.context,
                        model,
                        chunk.embedding_hash,
                    )
                    for chunk in runbook.chunks
                ],
            )

    async def candidates(
        self, query: SearchQuery, *, model: str | None, vector: str | None
    ) -> tuple[list[Passage], list[Passage]]:
        params = {
            "text": query.text,
            "service": query.service.value if query.service else None,
            "tags": list(query.tags),
            "candidates": CANDIDATES,
            "model": model,
            "vector": vector,
        }
        async with await self._connect() as connection, connection.transaction():
            await connection.execute(
                "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"
            )
            keyword = await connection.execute(KEYWORD_SQL, params)
            keywords = [to_passage(row) for row in await keyword.fetchall()]
            if vector is None:
                return keywords, []
            await connection.execute("SET LOCAL hnsw.iterative_scan = 'strict_order'")
            await connection.execute("SET LOCAL hnsw.max_scan_tuples = 2000")
            semantic = await connection.execute(VECTOR_SQL, params)
            return keywords, [to_passage(row) for row in await semantic.fetchall()]

    async def resolve(self, citation: Citation) -> Passage | None:
        async with await self._connect() as connection, connection.transaction():
            await connection.execute("SET TRANSACTION READ ONLY")
            cursor = await connection.execute(
                f"""SELECT {PASSAGE} {JOINS}
                    WHERE c.slug = %s AND c.version = %s AND c.section = %s
                      AND c.chunk = %s AND c.body_hash = %s""",
                (*citation.key, citation.sha256),
            )
            row = await cursor.fetchone()
            return (
                to_passage(row)
                if row and digest(row["body"]) == citation.sha256
                else None
            )
