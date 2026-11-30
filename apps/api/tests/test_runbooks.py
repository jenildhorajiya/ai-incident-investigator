import asyncio
import json

import httpx
import pytest
from openai import AsyncOpenAI
from pydantic import ValidationError

from incident_api.runbooks.documents import CHUNK_CHARS, parse_runbook
from incident_api.runbooks.embeddings import (
    DEFAULT_MODEL,
    OpenAIEmbedder,
    vector_literal,
)
from incident_api.runbooks.models import (
    DIMENSIONS,
    Citation,
    Passage,
    RunbookToolError,
    SearchQuery,
)
from incident_api.runbooks.service import reciprocal_rank_fusion

FRONT = """+++
slug = "sample"
version = 1
title = "Example Runbook"
service = "inventory-service"
tags = ["cache", "checkout"]
+++
# Example
"""


def test_sections_have_stable_anchors_and_metadata_aware_chunks() -> None:
    source = (
        FRONT
        + """## Shared cache {#cache}
Do not treat code examples as headings.

~~~
## A code line
~~~
"""
        + "\n"
        + "X" * (CHUNK_CHARS + 50)
        + "\n\n## Pool {#pool}\nCheck connections.\n"
    )
    document = parse_runbook(source)
    updated = parse_runbook(source.replace("version = 1", "version = 2"))
    assert [chunk.citation.section for chunk in document.chunks] == [
        "cache",
        "cache",
        "pool",
    ]
    assert [chunk.embedding_hash for chunk in document.chunks] == [
        chunk.embedding_hash for chunk in updated.chunks
    ]
    assert all(len(chunk.text) <= CHUNK_CHARS for chunk in document.chunks)
    assert "## A code line" in document.chunks[0].text
    assert "inventory-service" in document.chunks[-1].embedding_input
    assert document.source_hash != updated.source_hash


@pytest.mark.parametrize(
    "body",
    [
        "## No anchor\nText",
        "## Empty {#empty}\n",
        "## First {#x}\nOne\n## Second {#x}\nTwo",
        "## Unclosed {#x}\n~~~\nx",
    ],
)
def test_rejects_invalid_section_inputs(body: str) -> None:
    with pytest.raises(ValueError):
        parse_runbook(FRONT + body)


def passage(slug: str) -> Passage:
    return Passage(
        citation=Citation(slug=slug, version=1, section="s", chunk=1, sha256="a" * 64),
        title=slug,
        section_title="Example",
        service="api-gateway",
        tags=(),
        text="Example",
    )


def test_rrf_fuses_independent_ranks_and_breaks_ties() -> None:
    a, b, c, d = [passage(key) for key in ("a", "b", "c", "d")]
    hits = reciprocal_rank_fusion([a, b, c], [b, d, a], 3)
    assert [hit.citation.slug for hit in hits] == ["b", "a", "d"]
    assert hits[0].keyword_rank == 2 and hits[0].vector_rank == 1
    assert hits[0].score == pytest.approx(1 / 62 + 1 / 61)
    assert [hit.citation.slug for hit in reciprocal_rank_fusion([b], [a], 2)] == [
        "a",
        "b",
    ]


@pytest.mark.parametrize(
    "changes",
    [
        {"limit": 11},
        {"service": "*"},
        {"tags": ["a", "b", "c", "d", "e"]},
        {"text": " "},
        {"text": "t" * 501},
        {"text": "bad\x00query"},
    ],
)
def test_search_input_is_bounded(changes: dict) -> None:
    with pytest.raises(ValidationError):
        SearchQuery.model_validate({"text": "valid", **changes})


def test_openai_embedding_wire_contract_and_index_order() -> None:
    captured = []

    def reply(request: httpx.Request) -> httpx.Response:
        captured.append(json.loads(request.content))
        assert request.method == "POST"
        assert request.url.path == "/v1/embeddings"
        return httpx.Response(
            200,
            json={
                "object": "list",
                "data": [
                    {
                        "object": "embedding",
                        "index": 1,
                        "embedding": [0, 1] * (DIMENSIONS // 2),
                    },
                    {
                        "object": "embedding",
                        "index": 0,
                        "embedding": [1, 0] * (DIMENSIONS // 2),
                    },
                ],
                "model": DEFAULT_MODEL,
                "usage": {"prompt_tokens": 4, "total_tokens": 4},
            },
        )

    async def verify() -> None:
        transport = httpx.MockTransport(reply)
        async with AsyncOpenAI(
            api_key="offline-test-placeholder",
            base_url="https://api.example.invalid/v1",
            http_client=httpx.AsyncClient(transport=transport),
        ) as client:
            rows = await OpenAIEmbedder(client).embed(["cache", "payment"])
        assert [row[:2] for row in rows] == [[1, 0], [0, 1]]
        assert all(vector_literal(row).startswith("[") for row in rows)

    asyncio.run(verify())
    assert captured == [
        {
            "model": DEFAULT_MODEL,
            "input": ["cache", "payment"],
            "dimensions": DIMENSIONS,
            "encoding_format": "float",
        }
    ]


@pytest.mark.parametrize(
    "vector", [[0.0] * DIMENSIONS, [1.0], [float("nan")] * DIMENSIONS]
)
def test_rejects_malformed_vectors(vector: list[float]) -> None:
    with pytest.raises(RunbookToolError) as failure:
        vector_literal(vector)
    assert failure.value.code == "invalid_embedding"
