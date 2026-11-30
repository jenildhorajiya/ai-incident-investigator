"""Real PostgreSQL full-text, pgvector, and version history checks."""

import asyncio
import os
from uuid import uuid4

import psycopg
import pytest
from runbook_fixture import TokenHashEmbedder

from incident_api.runbooks.documents import parse_runbook
from incident_api.runbooks.models import RunbookToolError, SearchQuery
from incident_api.runbooks.repository import RunbookRepository
from incident_api.runbooks.service import RunbookRetriever

pytestmark = [
    pytest.mark.runbooks_postgres,
    pytest.mark.skipif(
        not os.getenv("RUNBOOK_DATABASE_URL"), reason="Requires pgvector"
    ),
]


def test_ingestion_search_and_historical_citations() -> None:
    dsn = os.environ["RUNBOOK_DATABASE_URL"]
    scope = f"test-{uuid4().hex}"
    slug = f"cache-{scope}"
    others = (f"gateway-{scope}", f"untagged-{scope}")

    def document(
        key: str, version: int, first: str, *, service="inventory-service", tag=scope
    ):
        return parse_runbook(
            f"""+++
slug = "{key}"
version = {version}
title = "Checkout cache"
service = "{service}"
tags = ["{tag}"]
+++
## Cache fallback {{#cache-fallback}}
{first}

## Check inventory {{#inventory}}
Find the inventory database span for the request.
"""
        )

    async def verify() -> None:
        repository = RunbookRepository(dsn)
        await repository.migrate()
        await repository.migrate()
        embedder = TokenHashEmbedder()
        retriever = RunbookRetriever(repository, embedder)
        version1 = document(slug, 1, "Cache fallback uses database reads.")
        initial = await repository.ingest(version1, embedder)
        assert initial.embedded == initial.chunks == 2
        repeated = await repository.ingest(version1, embedder)
        assert repeated.status == "unchanged" and repeated.embedded == 0
        assert len(embedder.calls) == 1
        with pytest.raises(RunbookToolError, match="Bump the runbook version"):
            await repository.ingest(document(slug, 1, "Edited in place"), embedder)
        assert len(embedder.calls) == 1

        await repository.ingest(
            document(others[0], 1, "Cache fallback", service="api-gateway"), embedder
        )
        await repository.ingest(
            document(others[1], 1, "Cache fallback", tag="other"), embedder
        )
        lookup = SearchQuery(
            text="cache fallback", service="inventory-service", tags=(scope,)
        )
        old_result = await retriever.search(lookup)
        assert all(row.citation.slug == slug for row in old_result)
        assert old_result[0].keyword_rank == old_result[0].vector_rank == 1
        original = old_result[0].citation

        class FailedEmbedder(TokenHashEmbedder):
            async def embed(self, texts):
                raise RunbookToolError(
                    "unavailable", "Fixture embedding request failed"
                )

        version2 = document(slug, 2, "Cache fallback now checks database capacity.")
        with pytest.raises(RunbookToolError, match="Fixture embedding"):
            await repository.ingest(version2, FailedEmbedder())
        assert {hit.citation.version for hit in await retriever.search(lookup)} == {1}

        published = await repository.ingest(version2, embedder)
        assert published.embedded == 1
        assert (await repository.ingest(version1, embedder)).status == "unchanged"
        new_result = await retriever.search(lookup)
        assert {row.citation.version for row in new_result} == {2}
        assert new_result[0].citation.section == original.section
        assert new_result[0].citation.sha256 != original.sha256
        history = await RunbookRetriever(repository).resolve(original)
        assert history and history.text == "Cache fallback uses database reads."
        assert (
            await retriever.resolve(original.model_copy(update={"sha256": "0" * 64}))
            is None
        )
        assert not await RunbookRetriever(repository).search(
            lookup.model_copy(update={"tags": (scope, "other")})
        )
        keyword_results = await RunbookRetriever(repository).search(lookup)
        assert keyword_results and all(
            result.vector_rank is None for result in keyword_results
        )
        async with await psycopg.AsyncConnection.connect(dsn) as connection:
            cursor = await connection.execute(
                """SELECT indexdef FROM pg_indexes WHERE indexname IN
                   ('runbooks_embedding_hnsw', 'runbooks_search_gin')"""
            )
            indexes = [row[0] for row in await cursor.fetchall()]
            assert any("USING hnsw" in definition for definition in indexes)
            assert any("USING gin" in definition for definition in indexes)

    async def cleanup() -> None:
        async with await psycopg.AsyncConnection.connect(dsn) as connection:
            await connection.execute(
                "DELETE FROM runbook_chunks WHERE slug = ANY(%s)", ([slug, *others],)
            )
            await connection.execute(
                "DELETE FROM runbook_versions WHERE slug = ANY(%s)", ([slug, *others],)
            )

    try:
        asyncio.run(verify())
    finally:
        asyncio.run(cleanup())


def test_retry_reuses_completed_embedding_batch() -> None:
    dsn = os.environ["RUNBOOK_DATABASE_URL"]
    slug = f"batch-{uuid4().hex}"
    runbook = parse_runbook(
        f"""+++
slug = "{slug}"
version = 1
title = "Batch test {slug}"
service = "inventory-service"
tags = ["test"]
+++
"""
        + "\n".join(
            f"## Batch section {index} {{#section-{index}}}\nCheck inventory."
            for index in range(17)
        )
    )

    class FailedSecondBatch(TokenHashEmbedder):
        async def embed(self, texts):
            if self.calls:
                raise RunbookToolError("unavailable", "Second batch interrupted")
            return await super().embed(texts)

    async def verify() -> None:
        repository = RunbookRepository(dsn)
        await repository.migrate()
        failed = FailedSecondBatch()
        with pytest.raises(RunbookToolError, match="Second batch interrupted"):
            await repository.ingest(runbook, failed)
        assert len(failed.calls[0]) == 16
        try:
            distinct = TokenHashEmbedder()
            published = await repository.ingest(runbook, distinct)
            # A fresh database can reuse only the completed batch while retrying.
            assert published.chunks == 17 and published.embedded == 1
            assert len(distinct.calls[0]) == 1
        finally:
            async with await psycopg.AsyncConnection.connect(dsn) as connection:
                await connection.execute(
                    "DELETE FROM runbook_chunks WHERE slug = %s", (slug,)
                )
                await connection.execute(
                    "DELETE FROM runbook_versions WHERE slug = %s", (slug,)
                )

    asyncio.run(verify())
