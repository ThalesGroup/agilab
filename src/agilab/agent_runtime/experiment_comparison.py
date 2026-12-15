"""Compare verified agent experiments on the same frozen acceptance cohort."""

from pathlib import Path
from hashlib import sha256
from typing import NamedTuple

from agilab.agent_runtime.experiment import (
    confined,
    load_verified_experiment,
    seal,
)
from agilab.agent_runtime.usage import parse_codex_jsonl
from agilab.evidence.evidence_contract import sha256_payload


class ExperimentObservation(NamedTuple):
    row: dict
    cohort_sha256: str
    runtime_sha256: str
    plan_sha256: str
    attempt_id: str


def cohort_digest(plan: dict) -> str:
    """Identify the acceptance criteria shared across candidate implementations."""
    return sha256_payload(
        {
            "files": [f for f in plan["files"] if f["path"] != plan["entrypoint"]],
            "grader": plan["grader"],
            "checks": plan["checks"],
            **({"metric": plan["metric"]} if "metric" in plan else {}),
            "outputs": plan["outputs"],
        }
    )


def verified_observation(
    root: Path,
    receipt_path: str,
    usage_output: str | None = None,
    *,
    expected_file: dict | None = None,
) -> ExperimentObservation:
    plan, receipt = load_verified_experiment(
        root, receipt_path, expected_file=expected_file
    )
    usage = {"status": "not_observed", "usage": None}
    if usage_output is not None:
        if usage_output not in plan["outputs"]:
            raise ValueError(
                "Usage must be an output registered in the verified experiment"
            )
        path = f"attempts/{receipt['attempt_id']}/workspace/{usage_output}"
        descriptor = next((r for r in receipt["outputs"] if r["path"] == path), None)
        if descriptor is None:
            raise ValueError("Registered usage output is missing")
        with confined(root, path).open("rb") as stream:
            raw = stream.read(8 * 1024 * 1024 + 1)
        if (
            len(raw) != descriptor["size_bytes"]
            or sha256(raw).hexdigest() != descriptor["sha256"]
        ):
            raise ValueError("Usage bytes changed after receipt verification")
        usage = parse_codex_jsonl(raw.decode("utf-8"))
        usage["source"] = descriptor
        usage["basis"] = (
            "Single terminal provider report observed in a verified local artifact; not billing attestation"
        )
    accepted = int(receipt["status"] == "passed")
    tokens = usage["usage"]["total_tokens"] if usage.get("usage") else None
    row = {
        "receipt_sha256": receipt["sha256"],
        "status": receipt["status"],
        "process_status": receipt["runs"]["entrypoint"]["status"],
        "acceptance": receipt["acceptance"],
        "attempts": 1,
        "accepted_runs": accepted,
        "duration_seconds": sum(
            run["duration_seconds"] for run in receipt["runs"].values()
        ),
        "usage": usage,
        "tokens_per_accepted_run": tokens if accepted else None,
    }
    return ExperimentObservation(
        row,
        cohort_digest(plan),
        receipt["runtime"]["executable_sha256"],
        plan["sha256"],
        receipt["attempt_id"],
    )


def compare_experiments(
    *,
    baseline_root: Path,
    baseline_receipt: str,
    candidate_root: Path,
    candidate_receipt: str,
    baseline_usage_output: str | None = None,
    candidate_usage_output: str | None = None,
) -> dict:
    return compare_observations(
        verified_observation(
            baseline_root.resolve(), baseline_receipt, baseline_usage_output
        ),
        verified_observation(
            candidate_root.resolve(), candidate_receipt, candidate_usage_output
        ),
    )


def compare_observations(
    left: ExperimentObservation, right: ExperimentObservation
) -> dict:
    """Apply the same comparison rules to verified CLI and task observations."""
    baseline, candidate = left.row, right.row
    if baseline["receipt_sha256"] == candidate["receipt_sha256"]:
        raise ValueError(
            "Comparison requires distinct observations, not copies of one receipt"
        )
    if (
        left.cohort_sha256 != right.cohort_sha256
        or left.runtime_sha256 != right.runtime_sha256
    ):
        raise ValueError(
            "Comparison requires the same frozen cohort, grader, checks and interpreter"
        )
    return seal(
        {
            "schema": "agilab.agent_experiment_comparison.v1",
            "producer": "agilab.agent_runtime.experiment_comparison.compare_experiments",
            "cohort_sha256": left.cohort_sha256,
            "baseline": baseline,
            "candidate": candidate,
            "accepted_runs": baseline["accepted_runs"] + candidate["accepted_runs"],
            "attempts": 2,
            "improved_acceptance": candidate["accepted_runs"]
            > baseline["accepted_runs"],
            "claim_scope": "Paired local observations on one declared cohort, not a model-quality benchmark or population estimate.",
        }
    )
