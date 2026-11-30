"""Bounded OpenAI embedding adapter and pgvector input validation."""

import math
from collections.abc import Sequence
from typing import Protocol

from openai import APIError, APITimeoutError, AsyncOpenAI

from .models import DIMENSIONS, RunbookToolError

DEFAULT_MODEL = "text-embedding-3-small"
MAX_BATCH = 16


class Embedder(Protocol):
    model: str

    async def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


def vector_literal(vector: Sequence[float]) -> str:
    # pgvector stores float4 values. Reject vectors unsafe to use with cosine distance.
    if (
        len(vector) != DIMENSIONS
        or not all(math.isfinite(value) and abs(value) <= 1e10 for value in vector)
        or not any(abs(value) >= 1e-20 for value in vector)
    ):
        raise RunbookToolError("invalid_embedding", "Invalid runbook embedding")
    return "[" + ",".join(map(str, vector)) + "]"


class OpenAIEmbedder:
    def __init__(self, client: AsyncOpenAI, model: str = DEFAULT_MODEL) -> None:
        if not model.strip() or len(model) > 120:
            raise ValueError("An embedding model ID is required")
        self._client = client.with_options(max_retries=0, timeout=8)
        self.model = model

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        if not 1 <= len(texts) <= MAX_BATCH:
            raise ValueError("Embedding batch exceeds 16 inputs or is empty")
        try:
            response = await self._client.embeddings.create(
                model=self.model,
                input=list(texts),
                dimensions=DIMENSIONS,
                encoding_format="float",
            )
        except APITimeoutError:
            raise RunbookToolError("timeout", "Embedding request timed out") from None
        except APIError:
            raise RunbookToolError("unavailable", "Embedding request failed") from None
        data = sorted(response.data, key=lambda item: item.index)
        if [item.index for item in data] != list(range(len(texts))):
            raise RunbookToolError(
                "invalid_embedding", "Embedding response did not match inputs"
            )
        return [item.embedding for item in data]
