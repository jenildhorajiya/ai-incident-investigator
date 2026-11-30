"""Parse small versioned Markdown runbooks and chunk within section boundaries."""

import hashlib
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

from .models import Citation, Metadata

MAX_BYTES = 64 * 1024
MAX_CHUNKS = 48
CHUNK_CHARS = 1200
HEADING = re.compile(r"^## (.+?) \{#([a-z0-9]+(?:-[a-z0-9]+)*)\}[ \t]*$")
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


@dataclass(frozen=True)
class Chunk:
    citation: Citation
    section_title: str
    context: str
    text: str

    @property
    def embedding_input(self) -> str:
        return f"{self.context}\n\n{self.text}"

    @property
    def embedding_hash(self) -> str:
        return digest(self.embedding_input)


@dataclass(frozen=True)
class Runbook:
    metadata: Metadata
    source_hash: str
    chunks: tuple[Chunk, ...]


def read_runbook(path: Path) -> Runbook:
    with path.open("rb") as stream:
        data = stream.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("Runbook exceeds 64 KiB")
    return parse_runbook(data.decode())


def parse_runbook(source: str) -> Runbook:
    if len(source.encode()) > MAX_BYTES or "\x00" in source:
        raise ValueError("Runbook exceeds 64 KiB or contains a NUL character")
    source = source.replace("\r\n", "\n")
    if not source.startswith("+++\n"):
        raise ValueError("Expected TOML front matter")
    headers, delimiter, body = source[4:].partition("\n+++\n")
    if not delimiter:
        raise ValueError("Missing front matter terminator")
    meta = Metadata.model_validate(tomllib.loads(headers))

    chunks = []
    for heading, anchor, text in sections(body):
        context = "\n".join(
            (meta.title, heading, meta.service.value, " ".join(meta.tags))
        )
        for number, piece in enumerate(split_section(text), 1):
            if len(chunks) >= MAX_CHUNKS:
                raise ValueError("Runbook exceeds 48 chunks")
            chunks.append(
                Chunk(
                    Citation(
                        slug=meta.slug,
                        version=meta.version,
                        section=anchor,
                        chunk=number,
                        sha256=digest(piece),
                    ),
                    heading,
                    context,
                    piece,
                )
            )
    return Runbook(meta, digest(source), tuple(chunks))


def sections(body: str) -> list[tuple[str, str, str]]:
    result = []
    anchors = set()
    current = None
    lines: list[str] = []
    fence = ""
    for line in body.splitlines():
        marker = FENCE.fullmatch(line)
        if marker is not None:
            if current is None:
                raise ValueError("Code blocks need an anchored H2 section")
            delimiter, suffix = marker.groups()
            if not fence:
                fence = delimiter
            elif delimiter.startswith(fence) and not suffix.strip():
                fence = ""
            lines.append(line)
            continue
        if not fence and line.startswith("## "):
            match = HEADING.fullmatch(line)
            if not match:
                raise ValueError("Each H2 needs a stable {#section-anchor}")
            if current is not None:
                result.append((*current, "\n".join(lines).strip()))
            title, anchor = match.groups()
            if not 1 <= len(title.strip()) <= 150:
                raise ValueError("Section titles must have 1 to 150 characters")
            if anchor in anchors:
                raise ValueError("Duplicate section anchor")
            anchors.add(anchor)
            current = (title, anchor)
            lines = []
        elif current is not None:
            lines.append(line)
        elif line.strip() and not line.startswith("# "):
            raise ValueError("Runbook content needs an anchored H2 section")
    if fence:
        raise ValueError("Unclosed Markdown code fence")
    if current is not None:
        result.append((*current, "\n".join(lines).strip()))
    if not result or any(not text for _, _, text in result):
        raise ValueError("Expected nonempty anchored sections")
    return result


def split_section(text: str) -> list[str]:
    pieces = []
    while len(text) > CHUNK_CHARS:
        # Prefer a paragraph or line boundary within the second half of the chunk.
        stop = text.rfind("\n\n", CHUNK_CHARS // 2, CHUNK_CHARS + 1)
        if stop < 0:
            stop = text.rfind("\n", CHUNK_CHARS // 2, CHUNK_CHARS + 1)
        if stop < 0:
            stop = CHUNK_CHARS
        pieces.append(text[:stop].strip())
        text = text[stop:].strip()
    if text:
        pieces.append(text)
    return pieces
