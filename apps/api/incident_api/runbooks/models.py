"""Versioned runbook data and the read-only tool contract."""

from typing import Annotated, Literal, Protocol

from pydantic import AfterValidator, Field, StringConstraints

from incident_api.telemetry.models import Record, Service

Slug = Annotated[str, Field(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$", max_length=72)]
Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Version = Annotated[int, Field(strict=True, ge=1, le=2**31 - 1)]
DIMENSIONS = 1536
CANDIDATES = 20
RRF_K = 60


def no_nul(text: str) -> str:
    if "\x00" in text:
        raise ValueError("Query contains a NUL character")
    return text


QueryText = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=500),
    AfterValidator(no_nul),
]


class Metadata(Record):
    slug: Slug
    version: Version
    title: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=150)
    ]
    service: Service
    tags: Annotated[tuple[Slug, ...], Field(max_length=8)]


class Citation(Record):
    slug: Slug
    version: Version
    section: Slug
    chunk: Annotated[int, Field(strict=True, ge=1, le=64)]
    sha256: Digest

    @property
    def key(self) -> tuple[str, int, str, int]:
        return self.slug, self.version, self.section, self.chunk


class SearchQuery(Record):
    text: QueryText
    service: Service | None = None
    tags: Annotated[tuple[Slug, ...], Field(max_length=4)] = ()
    limit: Annotated[int, Field(strict=True, ge=1, le=10)] = 5


class Passage(Record):
    citation: Citation
    title: str
    section_title: str
    service: Service
    tags: tuple[Slug, ...]
    text: str


class SearchHit(Passage):
    score: float
    keyword_rank: int | None
    vector_rank: int | None


class RunbookSearch(Protocol):
    async def search(self, query: SearchQuery) -> tuple[SearchHit, ...]: ...


class IngestResult(Record):
    slug: Slug
    version: Version
    status: Literal["published", "unchanged"]
    chunks: int
    embedded: int


ErrorCode = Literal["timeout", "unavailable", "invalid_embedding", "version_conflict"]


class RunbookToolError(Exception):
    def __init__(self, code: ErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code
