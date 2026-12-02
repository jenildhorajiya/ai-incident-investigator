"""Run the Phase 6 incident benchmark offline or explicitly enable OpenAI."""

import argparse
import asyncio
import os
import sys
from pathlib import Path

from openai import AsyncOpenAI
from pydantic import ValidationError

from incident_api.investigation.models import Limits, Pricing
from incident_api.investigation.responses import ResponsesModel
from incident_api.telemetry.models import TelemetryToolError

from .dataset import DEFAULT_HELDOUT_SEED, load_holdout
from .models import Strategy
from .runner import benchmark, write_artifacts


def required(name: str) -> str:
    if not (value := os.getenv(name)):
        raise ValueError(f"Set {name} for a paid evaluation")
    return value


def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--captures", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--heldout-seed", type=int, default=DEFAULT_HELDOUT_SEED)
    parser.add_argument("--repetitions", type=int, choices=(1, 2, 3), default=1)
    parser.add_argument("--strategy", type=Strategy, choices=list(Strategy))
    parser.add_argument(
        "--paid", action="store_true", help="Explicitly enable OpenAI requests"
    )
    parser.add_argument(
        "--output-tokens",
        type=int,
        default=1800,
        help="Maximum output tokens per paid model call (default: 1800)",
    )
    parser.add_argument("--per-run-cost-nanos", type=int, default=10_000_000)
    parser.add_argument("--campaign-cost-nanos", type=int)
    args = parser.parse_args()
    if args.paid and not (
        args.campaign_cost_nanos and 0 < args.campaign_cost_nanos <= 1_000_000_000
    ):
        parser.error(
            "--paid requires a campaign cap between 1 and 1,000,000,000 nanodollars"
        )
    if not args.paid and args.campaign_cost_nanos is not None:
        parser.error("A campaign cap applies only to --paid")
    return args


async def execute(args: argparse.Namespace) -> None:
    if args.output.exists():
        raise ValueError("Choose a new benchmark output directory")
    output_limit = {"output_tokens": args.output_tokens} if args.paid else {}
    limits = Limits(cost_nanos=args.per_run_cost_nanos, **output_limit)
    cases = load_holdout(args.captures, args.heldout_seed)
    if args.paid:
        key = required("OPENAI_API_KEY")
        model_name = required("OPENAI_MODEL")
        pricing = Pricing.model_validate(
            {
                "input_nanos": required("OPENAI_INPUT_NANOS_PER_TOKEN"),
                "output_nanos": required("OPENAI_OUTPUT_NANOS_PER_TOKEN"),
            }
        )
        async with AsyncOpenAI(
            api_key=key,
            base_url="https://api.openai.com/v1",
            max_retries=0,
            timeout=25,
        ) as client:
            report, rows = await benchmark(
                cases,
                args.repetitions,
                limits,
                model=ResponsesModel(client, model_name),
                pricing=pricing,
                campaign_cost_nanos=args.campaign_cost_nanos,
                strategy_filter=args.strategy,
            )
    else:
        report, rows = await benchmark(
            cases,
            args.repetitions,
            limits,
            model=None,
            pricing=None,
            campaign_cost_nanos=0,
            strategy_filter=args.strategy,
        )
    write_artifacts(args.output, report, rows)
    print(f"Saved {len(rows)} benchmark rows to {args.output}")


def main() -> None:
    try:
        asyncio.run(execute(arguments()))
    except ValidationError:
        sys.exit("Invalid evaluation settings or label schema")
    except (OSError, ValueError, TelemetryToolError) as error:
        sys.exit(
            str(error)
            if isinstance(error, TelemetryToolError)
            else "Invalid evaluation configuration, capture set, or output path: "
            + str(error)
        )


if __name__ == "__main__":
    main()
