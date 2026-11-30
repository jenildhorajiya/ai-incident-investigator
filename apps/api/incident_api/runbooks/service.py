"""Read-only keyword and hybrid retrieval with versioned citations."""

import asyncio

import psycopg

from .embeddings import Embedder, vector_literal
from .models import RRF_K, Citation, Passage, RunbookToolError, SearchHit, SearchQuery
from .repository import RunbookRepository


def reciprocal_rank_fusion(
    keyword: list[Passage], vector: list[Passage], limit: int
) -> tuple[SearchHit, ...]:
    passages = {row.citation.key: row for row in (*keyword, *vector)}
    keywords = {row.citation.key: rank for rank, row in enumerate(keyword, start=1)}
    vectors = {row.citation.key: rank for rank, row in enumerate(vector, start=1)}
    hits = [
        SearchHit(
            **row.model_dump(),
            keyword_rank=keywords.get(key),
            vector_rank=vectors.get(key),
            score=sum(
                1 / (RRF_K + rank)
                for rank in (keywords.get(key), vectors.get(key))
                if rank
            ),
        )
        for key, row in passages.items()
    ]
    hits.sort(key=lambda row: (-row.score, row.citation.key))
    return tuple(hits[:limit])


class RunbookRetriever:
    def __init__(
        self, repository: RunbookRepository, embedder: Embedder | None = None
    ) -> None:
        self._repository = repository
        self._embedder = embedder

    async def search(self, query: SearchQuery) -> tuple[SearchHit, ...]:
        try:
            async with asyncio.timeout(12):
                model, vector = None, None
                if self._embedder is not None:
                    embeddings = await self._embedder.embed([query.text])
                    if len(embeddings) != 1:
                        raise RunbookToolError(
                            "invalid_embedding", "Expected one query embedding"
                        )
                    vector = vector_literal(embeddings[0])
                    model = self._embedder.model
                keyword, semantic = await self._repository.candidates(
                    query, model=model, vector=vector
                )
        except (TimeoutError, psycopg.errors.QueryCanceled):
            raise RunbookToolError("timeout", "Runbook search timed out") from None
        except psycopg.Error:
            raise RunbookToolError(
                "unavailable", "Runbook database unavailable"
            ) from None
        return reciprocal_rank_fusion(keyword, semantic, query.limit)

    async def resolve(self, citation: Citation) -> Passage | None:
        try:
            async with asyncio.timeout(6):
                return await self._repository.resolve(citation)
        except (TimeoutError, psycopg.errors.QueryCanceled):
            raise RunbookToolError("timeout", "Citation lookup timed out") from None
        except psycopg.Error:
            raise RunbookToolError(
                "unavailable", "Runbook database unavailable"
            ) from None
