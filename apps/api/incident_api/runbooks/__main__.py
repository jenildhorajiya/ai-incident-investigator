"""Private runbook migration, ingestion, search, resolution and evaluation CLI."""

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

import psycopg
from openai import AsyncOpenAI
from pydantic import ValidationError

from incident_api.telemetry.models import Service

from .documents import read_runbook
from .embeddings import DEFAULT_MODEL, Embedder, OpenAIEmbedder
from .judgments import read_judgments, recall_report
from .models import Citation, RunbookToolError, SearchQuery
from .repository import RunbookRepository
from .service import RunbookRetriever


def required(name: str) -> str:
    if not (value := os.getenv(name)):
        raise ValueError(f"Set {name} before running this command")
    return value


def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("migrate")
    ingest = commands.add_parser("ingest")
    ingest.add_argument("paths", nargs="+", type=Path)
    search = commands.add_parser("search")
    search.add_argument("text")
    search.add_argument("--service", choices=list(Service))
    search.add_argument("--tag", action="append", default=[])
    search.add_argument("--limit", type=int, default=5)
    search.add_argument("--keyword-only", action="store_true")
    resolve = commands.add_parser("resolve")
    resolve.add_argument("citation", help="JSON citation returned by search")
    evaluate = commands.add_parser("evaluate")
    evaluate.add_argument("judgments", type=Path)
    evaluate.add_argument("--keyword-only", action="store_true")
    return parser.parse_args()


async def read(
    args: argparse.Namespace,
    repository: RunbookRepository,
    embedder: Embedder | None = None,
) -> None:
    tool = RunbookRetriever(repository, embedder)
    if args.command == "resolve":
        passage = await tool.resolve(Citation.model_validate_json(args.citation))
        if passage is None:
            raise ValueError("Citation was not found")
        print(passage.model_dump_json(indent=2))
    elif args.command == "search":
        query = SearchQuery(
            text=args.text, service=args.service, tags=args.tag, limit=args.limit
        )
        hits = await tool.search(query)
        print(json.dumps([hit.model_dump(mode="json") for hit in hits], indent=2))
    else:
        model = embedder.model if embedder is not None else None
        print(
            json.dumps(
                await recall_report(tool, read_judgments(args.judgments), model),
                indent=2,
            )
        )


async def execute(args: argparse.Namespace) -> None:
    repository = RunbookRepository(required("DATABASE_URL"))
    if args.command == "migrate":
        await repository.migrate()
        print("Runbook schema is ready.")
        return
    if args.command == "resolve" or getattr(args, "keyword_only", False):
        await read(args, repository)
        return
    async with AsyncOpenAI(
        api_key=required("OPENAI_API_KEY"),
        base_url="https://api.openai.com/v1",
        max_retries=0,
    ) as client:
        embedder = OpenAIEmbedder(
            client, os.getenv("RUNBOOK_EMBEDDING_MODEL", DEFAULT_MODEL)
        )
        if args.command == "ingest":
            if len(args.paths) > 64:
                raise ValueError("Ingest at most 64 runbook files per command")
            for path in args.paths:
                result = await repository.ingest(read_runbook(path), embedder)
                print(result.model_dump_json())
        else:
            await read(args, repository, embedder)


def main() -> None:
    try:
        asyncio.run(execute(arguments()))
    except ValidationError:
        sys.exit("Invalid runbook or retrieval input")
    except (RunbookToolError, ValueError) as error:
        sys.exit(str(error))
    except (OSError, psycopg.Error):
        sys.exit("Runbook file or database operation failed")


if __name__ == "__main__":
    main()
