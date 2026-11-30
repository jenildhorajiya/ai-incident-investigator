"""Load held-out captures. Labels are owned by the evaluator only."""

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import Field

from incident_api.telemetry import ReplayTelemetryProvider
from incident_api.telemetry.models import Record, Service, TelemetryProvider

from .models import Cause, Task

DEV_SEED = 42
DEFAULT_HELDOUT_SEED = 73
MAX_CAPTURES = 24
CAPTURE_ID = re.compile(r"[0-9a-f]{32}")


class Labels(Record):
    schema_version: Literal[1]
    run_id: str
    manifest_sha256: str
    scenario: Cause
    seed: int
    affected_services: tuple[Service, ...] = Field(min_length=1, max_length=4)
    expected_cause: str
    expected_observable: str
    command: str
    recovery_status: Literal[200]


@dataclass(frozen=True)
class Case:
    labels: Labels
    provider: TelemetryProvider
    task: Task


def load_holdout(root: Path, seed: int) -> list[Case]:
    if seed == DEV_SEED:
        raise ValueError(
            "Seed 42 is reserved for development and cannot be scored as held-out"
        )
    cases = []
    directories = [
        path for path in sorted(root.iterdir()) if CAPTURE_ID.fullmatch(path.name)
    ]
    if len(directories) > MAX_CAPTURES:
        raise ValueError("Use a held-out directory with at most 24 captures")
    for directory in directories:
        label_path = directory / "evaluator" / "labels.json"
        if (
            directory.is_symlink()
            or label_path.parent.is_symlink()
            or label_path.is_symlink()
        ):
            raise ValueError("Held-out captures and labels must not be symlinks")
        with label_path.open("rb") as stream:
            raw = stream.read(16_385)
        if len(raw) > 16_384:
            raise ValueError("Evaluator labels exceed 16 KiB")
        labels = Labels.model_validate_json(raw)
        if labels.seed != seed:
            continue

        replay = directory / "replay"
        provider = ReplayTelemetryProvider(replay)
        manifest_hash = hashlib.sha256(
            (replay / "manifest.json").read_bytes()
        ).hexdigest()
        if not (
            directory.name == labels.run_id == provider.dataset_id
            and manifest_hash == labels.manifest_sha256
            and len(set(labels.affected_services)) == len(labels.affected_services)
        ):
            raise ValueError("Labels are not bound to this replay manifest")
        cases.append(
            Case(
                labels=labels,
                provider=provider,
                task=Task(
                    dataset_id=provider.dataset_id,
                    baseline=provider.recorded_window("baseline"),
                    incident=provider.recorded_window("incident"),
                ),
            )
        )
    if len(cases) != len(Cause) or {case.labels.scenario for case in cases} != set(
        Cause
    ):
        raise ValueError(
            "Expected exactly one capture per scenario for the held-out seed"
        )
    return sorted(cases, key=lambda case: case.labels.scenario.value)
