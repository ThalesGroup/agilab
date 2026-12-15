"""Independent acceptance using the frozen cohort and Python's statistics module."""

import json
import math
from pathlib import Path
import statistics
import sys

values = json.loads(Path("inputs.json").read_text())["values"]
actual = json.loads((Path(sys.argv[1]) / "result.json").read_text())["mean"]
expected = statistics.mean(value for value in values if value is not None)
checks = {
    "finite_mean": math.isfinite(actual),
    "missing_values_excluded": actual == expected,
}
score = {
    "schema": "agilab.eval_score.v1",
    "status": "pass",
    "metric": "absolute_error",
    "direction": "minimize",
    "unit": "value",
    "sample_count": 1,
    "value": abs(actual - expected),
}
print(
    json.dumps(
        {
            "schema": "agilab.agent_experiment_acceptance.v1",
            "checks": checks,
            "score": score,
        },
        sort_keys=True,
    )
)
