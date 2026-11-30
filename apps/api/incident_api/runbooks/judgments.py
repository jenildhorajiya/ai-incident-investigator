"""Section-level retrieval evaluation for a small judged query set."""

from pathlib import Path
from typing import Annotated

from pydantic import Field

from .models import CANDIDATES, DIMENSIONS, RRF_K, Record, SearchQuery, Slug, Version
from .service import RunbookRetriever

TOP_K = (1, 3, 5)


class RelevantSection(Record):
    slug: Slug
    version: Version
    section: Slug

    @property
    def key(self) -> tuple[str, int, str]:
        return self.slug, self.version, self.section


class Judgment(Record):
    id: Slug
    query: SearchQuery
    relevant: Annotated[tuple[RelevantSection, ...], Field(min_length=1, max_length=10)]


class JudgmentSet(Record):
    queries: Annotated[tuple[Judgment, ...], Field(min_length=1, max_length=32)]


def read_judgments(path: Path) -> JudgmentSet:
    with path.open("rb") as stream:
        raw = stream.read(64 * 1024 + 1)
    if len(raw) > 64 * 1024:
        raise ValueError("Judgment fixture exceeds 64 KiB")
    return JudgmentSet.model_validate_json(raw)


async def recall_report(
    retriever: RunbookRetriever, judgments: JudgmentSet, model: str | None
) -> dict:
    rows = []
    for judgment in judgments.queries:
        hits = await retriever.search(
            judgment.query.model_copy(update={"limit": max(TOP_K)})
        )
        relevant = {item.key for item in judgment.relevant}
        ranked = [hit.citation.key[:3] for hit in hits]
        rows.append(
            {
                "query_id": judgment.id,
                "relevant_sections": sorted(relevant),
                "retrieved_sections": ranked,
                "recall": {
                    str(k): len(relevant.intersection(ranked[:k])) / len(relevant)
                    for k in TOP_K
                },
            }
        )
    return {
        "embedding_model": model,
        "dimensions": DIMENSIONS if model else None,
        "keyword_index": "GIN, english weighted tsvector",
        "vector_index": "HNSW, cosine" if model else None,
        "candidate_limit_per_lane": CANDIDATES,
        "rrf_k": RRF_K,
        "query_count": len(rows),
        "recall_at_k": {
            str(k): sum(row["recall"][str(k)] for row in rows) / len(rows)
            for k in TOP_K
        },
        "queries": rows,
    }
