"""Compare two Responses output limits on one development replay."""

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from uuid import uuid4

from openai import AsyncOpenAI
from pydantic import ValidationError

from incident_api.investigation.models import Limits, Pricing, Usage
from incident_api.investigation.responses import InvestigationModel, ResponsesModel
from incident_api.telemetry import ReplayTelemetryProvider
from incident_api.telemetry.models import TelemetryProvider, TelemetryToolError

from .models import Strategy, Task
from .runner import implementation_revision
from .strategies import execute_trial

OUTPUT_LIMITS = (900, 1800)
TRIAL_COST_NANOS = 10_000_000


async def compare_limits(
    provider: TelemetryProvider, task: Task, model: InvestigationModel, pricing: Pricing
) -> list[dict]:
    """Keep the task, evidence selection, model, and budget fixed between attempts."""
    maximum = Usage(
        input_tokens=Limits().input_tokens, output_tokens=max(OUTPUT_LIMITS)
    )
    if pricing.cost(maximum) > TRIAL_COST_NANOS:
        raise ValueError(
            "Configured rates cannot fit both output limits under $0.01 per trial"
        )
    rows = []
    for cap in OUTPUT_LIMITS:
        run_id = uuid4()
        trial = await execute_trial(
            Strategy.SINGLE_PASS,
            provider,
            task,
            run_id,
            model=model,
            pricing=pricing,
            limits=Limits(output_tokens=cap, cost_nanos=TRIAL_COST_NANOS),
        )
        rows.append(
            {
                "run_id": str(run_id),
                "requested_output_tokens": cap,
                "effective_output_tokens": trial.effective_output_tokens,
                "status": trial.status,
                "failure_reason": trial.reason,
                "reported_usage": trial.reported_usage.model_dump(),
                "accounted_usage": trial.usage.model_dump(),
                "estimated_cost_nanos": trial.estimated_cost_nanos,
                "models_reported": sorted(trial.models_reported),
                "evidence_ids": list(trial.bundle.evidence),
            }
        )
    if rows[0]["evidence_ids"] != rows[1]["evidence_ids"]:
        raise ValueError("The two attempts did not collect the same evidence bundle")
    return rows


async def run(replay: Path, output: Path) -> None:
    if output.exists():
        raise ValueError("Choose a new canary result path")
    provider = ReplayTelemetryProvider(replay)
    task = Task(
        dataset_id=provider.dataset_id,
        baseline=provider.recorded_window("baseline"),
        incident=provider.recorded_window("incident"),
    )
    key, name = os.getenv("OPENAI_API_KEY"), os.getenv("OPENAI_MODEL")
    if not key or not name:
        raise ValueError("Set OPENAI_API_KEY and OPENAI_MODEL for the paid canary")
    pricing = Pricing.model_validate(
        {
            "input_nanos": os.getenv("OPENAI_INPUT_NANOS_PER_TOKEN"),
            "output_nanos": os.getenv("OPENAI_OUTPUT_NANOS_PER_TOKEN"),
        }
    )
    revision = implementation_revision()
    output.parent.mkdir(parents=True, exist_ok=True)
    async with AsyncOpenAI(
        api_key=key,
        base_url="https://api.openai.com/v1",
        max_retries=0,
        timeout=30,
    ) as client:
        rows = await compare_limits(
            provider, task, ResponsesModel(client, name), pricing
        )
    report = {
        "schema_version": 1,
        "kind": "development_output_limit_canary",
        "dataset_id": task.dataset_id,
        "revision": revision,
        "model_requested": name,
        "pricing": pricing.model_dump(),
        "per_trial_cost_cap_nanos": TRIAL_COST_NANOS,
        "runs": rows,
    }
    with output.open("x") as stream:
        json.dump(report, stream, indent=2, sort_keys=True)
        stream.write("\n")
    for row in rows:
        print(
            f"{row['requested_output_tokens']} tokens — {row['status']}"
            f" ({row['failure_reason'] or 'report accepted'})"
        )
    print(f"Saved output-limit canary to {output}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--replay", required=True, type=Path, help="Development replay directory"
    )
    parser.add_argument(
        "--output", required=True, type=Path, help="New JSON result path"
    )
    args = parser.parse_args()
    try:
        asyncio.run(run(args.replay, args.output))
    except ValidationError:
        sys.exit("Set valid input and output token prices before running the canary")
    except (OSError, ValueError, TelemetryToolError) as error:
        sys.exit(str(error))


if __name__ == "__main__":
    main()
