"""Private CLI for Phase 4 replay investigations."""

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from time import time_ns
from uuid import UUID, uuid4

import psycopg
from openai import AsyncOpenAI
from pydantic import ValidationError

from incident_api.runbooks.repository import RunbookRepository
from incident_api.runbooks.service import RunbookRetriever
from incident_api.telemetry import ReplayTelemetryProvider
from incident_api.telemetry.models import SECOND_NS, Service, TelemetryToolError

from .graph import Investigator
from .models import InvestigationRequest, InvestigationState, Limits, Pricing
from .responses import ResponsesModel
from .store import InvestigationBusy, PostgresInvestigationStore


def required(name: str) -> str:
    value = os.getenv(name)
    if not value:
        raise ValueError(f"Set {name} before running this command")
    return value


def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True, dest="command")
    commands.add_parser("migrate")
    start = commands.add_parser("start")
    start.add_argument("--replay", type=Path, required=True)
    start.add_argument("--window", choices=("baseline", "incident"), default="incident")
    start.add_argument("--question", required=True)
    start.add_argument("--service", choices=list(Service), action="append")
    start.add_argument(
        "--runbooks", action="store_true", help="Enable local keyword runbook search"
    )
    resume = commands.add_parser("resume")
    resume.add_argument("--replay", type=Path, required=True)
    resume.add_argument("--id", type=UUID, required=True)
    show = commands.add_parser("show")
    show.add_argument("--id", type=UUID, required=True)
    return parser.parse_args()


async def execute(args: argparse.Namespace) -> None:
    dsn = required("DATABASE_URL")
    database = PostgresInvestigationStore(dsn)
    if args.command == "migrate":
        await database.migrate()
        print("Investigation schema is ready.")
        return
    run_id = uuid4() if args.command == "start" else args.id
    async with database.session(run_id) as session:
        if args.command == "show":
            state = await session.load()
            print(
                json.dumps(
                    {
                        "state": state.model_dump(mode="json"),
                        "remaining": state.remaining,
                        "progress": [
                            event.model_dump(mode="json")
                            for event in await session.progress()
                        ],
                    },
                    indent=2,
                )
            )
            return

        provider = ReplayTelemetryProvider(args.replay)
        api_key = required("OPENAI_API_KEY")
        if args.command == "start":
            limits = Limits.model_validate(
                {
                    field: value
                    for field in Limits.model_fields
                    if (value := os.getenv(f"INVESTIGATION_{field.upper()}"))
                    is not None
                }
            )
            state = InvestigationState(
                id=run_id,
                request=InvestigationRequest(
                    question=args.question,
                    dataset_id=provider.dataset_id,
                    services=tuple(args.service or Service),
                    window=provider.recorded_window(args.window),
                    runbooks=args.runbooks,
                ),
                model=required("OPENAI_MODEL"),
                pricing=Pricing.model_validate(
                    {
                        "input_nanos": required("OPENAI_INPUT_NANOS_PER_TOKEN"),
                        "output_nanos": required("OPENAI_OUTPUT_NANOS_PER_TOKEN"),
                    }
                ),
                limits=limits,
                deadline_ns=time_ns() + limits.seconds * SECOND_NS,
            )
            await session.create(state)
        else:
            state = await session.load()

        print(f"Investigation ID {run_id}", file=sys.stderr, flush=True)
        async with AsyncOpenAI(
            api_key=api_key,
            base_url="https://api.openai.com/v1",
            max_retries=0,
            timeout=12,
        ) as client:
            model = ResponsesModel(client, state.model)
            result = await Investigator(
                provider,
                model,
                session,
                provider.dataset_id,
                runbooks=RunbookRetriever(RunbookRepository(dsn))
                if state.request.runbooks
                else None,
            ).run(state)
        if result.report is None:
            raise RuntimeError("Investigation did not reach a terminal state")
        print(result.report.model_dump_json(indent=2))


def main() -> None:
    try:
        asyncio.run(execute(arguments()))
    except ValidationError:
        sys.exit("Invalid investigation request or budget configuration")
    except (InvestigationBusy, LookupError, TelemetryToolError, ValueError) as error:
        sys.exit(str(error))
    except psycopg.Error:
        sys.exit("Investigation database operation failed")


if __name__ == "__main__":
    main()
