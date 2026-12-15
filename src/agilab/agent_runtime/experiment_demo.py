"""Run the deterministic baseline/candidate experiment pilot without model services."""

import argparse
import json
from pathlib import Path

from agilab.agent_runtime.experiment import execute_experiment, prepare_experiment
from agilab.agent_runtime.experiment_comparison import compare_experiments
from agilab.evidence.skill_evaluation import persist_evaluation


def demo_source() -> Path:
    """Resolve assets beside this runtime, even under the repo's root package."""
    return Path(__file__).resolve().parents[1] / "resources" / "agent_experiment"


def prepare_variant(output: Path, variant: str, *, metric: dict | None = None):
    return prepare_experiment(
        source_root=demo_source(),
        output_dir=output,
        files=[f"{variant}.py", "grader.py", "inputs.json"],
        entrypoint=f"{variant}.py",
        grader="grader.py",
        outputs=["result.json"],
        checks=["finite_mean", "missing_values_excluded"],
        metric=metric,
    )


def run_demo(output: Path) -> dict:
    output = output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    for variant in ("baseline", "candidate"):
        prepare_variant(output / variant, variant)
        execute_experiment(output / variant, attempt_id="pilot")
    comparison = compare_experiments(
        baseline_root=output / "baseline",
        baseline_receipt="attempts/pilot/receipt.json",
        candidate_root=output / "candidate",
        candidate_receipt="attempts/pilot/receipt.json",
    )
    persist_evaluation(output, "comparison.json", comparison)
    return comparison


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    comparison = run_demo(args.output)
    print(
        json.dumps(
            {
                "comparison": str(args.output.resolve() / "comparison.json"),
                "baseline": comparison["baseline"]["status"],
                "candidate": comparison["candidate"]["status"],
                "model_usage": "not observed; deterministic fixture",
            },
            indent=2,
        )
    )
    return 0 if comparison["improved_acceptance"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
