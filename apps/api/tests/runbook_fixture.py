"""Reproducible, credential-free retrieval fixture and Recall@K runner."""

import asyncio
import hashlib
import json
import os
import re
from collections.abc import Sequence
from pathlib import Path

from incident_api.runbooks.documents import read_runbook
from incident_api.runbooks.judgments import read_judgments, recall_report
from incident_api.runbooks.models import DIMENSIONS
from incident_api.runbooks.repository import RunbookRepository
from incident_api.runbooks.service import RunbookRetriever

ROOT = Path(__file__).resolve().parents[3]
STOP_WORDS = frozenset(
    "a an and for from how in is it of on or the to was were what with".split()
)


class TokenHashEmbedder:
    """Hash word counts into a fixed vector without any learned model."""

    model = "fixture-token-hash-v1"

    def __init__(self) -> None:
        self.calls: list[tuple[str, ...]] = []

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        self.calls.append(tuple(texts))
        vectors = []
        for text in texts:
            vector = [0.0] * DIMENSIONS
            for token in re.findall(r"[a-z0-9]+", text.lower()):
                if token not in STOP_WORDS:
                    hashed = hashlib.sha256(token.encode()).digest()
                    position = int.from_bytes(hashed[:4], "big") % DIMENSIONS
                    vector[position] += 1.0
            vectors.append(vector)
        return vectors


async def measure() -> None:
    repository = RunbookRepository(os.environ["RUNBOOK_DATABASE_URL"])
    await repository.migrate()
    embedder = TokenHashEmbedder()
    corpus = {}
    for path in sorted((ROOT / "runbooks").glob("*.md")):
        runbook = read_runbook(path)
        await repository.ingest(runbook, embedder)
        corpus[path.name] = runbook.source_hash
    path = ROOT / "evals" / "runbooks" / "judged_queries.json"
    judgments = read_judgments(path)
    result = {
        "corpus_sha256": corpus,
        "judgment_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "keyword": await recall_report(RunbookRetriever(repository), judgments, None),
        "hybrid": await recall_report(
            RunbookRetriever(repository, embedder), judgments, embedder.model
        ),
    }
    print(json.dumps(result, sort_keys=True, indent=2))


if __name__ == "__main__":
    asyncio.run(measure())
