"""Recalculate the published incident benchmark figures from versioned CSV rows."""

import csv
import json
from collections import defaultdict
from math import isclose
from pathlib import Path
from statistics import fmean


def verify(path: Path) -> None:
    document = json.loads(path.read_text())
    with path.with_suffix(".csv").open(newline="") as stream:
        csv_rows = list(csv.DictReader(stream))
    rows = {row["run_id"]: row for row in document["runs"]}
    if len(csv_rows) != len(rows) or set(rows) != {row["run_id"] for row in csv_rows}:
        raise ValueError(f"{path.parent.name} has mismatched run IDs")

    by_strategy = defaultdict(list)
    for row in csv_rows:
        recorded = rows[row["run_id"]]
        for key in ("benchmark_id", "scenario_id", "dataset_id", "strategy", "status"):
            if recorded[key] != row[key]:
                raise ValueError(f"{path.parent.name} has mismatched {key}")
        if row["status"] != "unavailable":
            by_strategy[row["strategy"]].append(row)

    print(f"{path.parent.name} ({document['benchmark_id']})")
    for strategy, score in document["aggregates"].items():
        attempts = by_strategy[strategy]
        count = len(attempts)
        complete = sum(row["status"] == "complete" for row in attempts)
        correct = sum(row["root_cause_correct"] == "True" for row in attempts)
        citations = sum(int(row["total_citations"]) for row in attempts)
        valid = sum(int(row["valid_citations"]) for row in attempts)
        computed = {
            "attempted_runs": count,
            "completion_rate": complete / count if count else None,
            "root_cause_accuracy": correct / count if count else None,
            "citation_validity": valid / citations if citations else None,
            "mean_latency_ms": (
                fmean(float(row["latency_ms"]) for row in attempts) if count else None
            ),
            "estimated_cost_nanos": (
                sum(int(row["estimated_cost_nanos"]) for row in attempts)
                if count
                else None
            ),
        }
        for metric, expected in computed.items():
            saved = score[metric]
            if saved != expected and (
                saved is None or expected is None or not isclose(saved, expected)
            ):
                raise ValueError(f"{path.parent.name}/{strategy}: {metric} differs")
        result = f"{complete}/{count} complete, {correct}/{count} correct"
        print(f"  {strategy}: {result if count else 'unavailable'}")


if __name__ == "__main__":
    for artifact in sorted(Path(__file__).parent.glob("*/results.json")):
        verify(artifact)
