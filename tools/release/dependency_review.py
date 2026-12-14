"""Block releases with unresolved Dependabot changes on main.

To record a reviewed exception, commit maintenance/release_dependency_deferrals.json
in the candidate tree, e.g.
{"1303": {"after": "v2026.12.11", "head": "<full PR SHA>", "reason": "Replaced by #1314"}}
The next stable publication or a new PR head invalidates the decision.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from datetime import datetime
from typing import Iterator

REPO = "repos/ThalesGroup/agilab"
DECISIONS = "maintenance/release_dependency_deferrals.json"


def run(*args: str) -> str:
    return subprocess.check_output(args, text=True, timeout=90).strip()


def api(path: str):
    return json.loads(run("gh", "api", f"{REPO}/{path}"))


def timestamp(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")


def pulls(state: str, since: datetime) -> Iterator[dict]:
    page = 1
    while True:
        rows = api(
            f"pulls?base=main&state={state}&sort=updated&direction=desc&per_page=100&page={page}"
        )
        if not isinstance(rows, list):
            raise ValueError("Invalid GitHub pull request response")
        for pr in rows:
            if state == "closed" and timestamp(pr["updated_at"]) < since:
                return
            if pr["user"]["login"] != "dependabot[bot]":
                continue
            if state == "open" or timestamp(pr["closed_at"]) >= since:
                yield pr
        if len(rows) < 100:
            return
        page += 1


def contained(merge: str, candidate: str) -> bool:
    if not re.fullmatch("[0-9a-f]{40}", merge):
        raise ValueError("Missing or invalid merge commit")
    if run("git", "rev-parse", "--is-shallow-repository") == "true":
        return api(f"compare/{merge}...{candidate}?per_page=1")["status"] in {
            "identical",
            "ahead",
        }
    result = subprocess.run(
        ["git", "merge-base", "--is-ancestor", merge, candidate], check=False
    )
    if result.returncode not in (0, 1):
        raise ValueError(f"Cannot verify {merge}. Fetch main and retry.")
    return result.returncode == 0


def review(ref: str = "HEAD") -> None:
    candidate = run("git", "rev-parse", "--verify", f"{ref}^{{commit}}")
    release = api("releases/latest")
    tag = release["tag_name"]
    if not re.fullmatch(r"v[0-9][0-9.]*", tag):
        raise ValueError("Cannot identify the latest stable AGILAB release")
    since = timestamp(release["published_at"])
    decisions = {}
    if run("git", "ls-tree", "--name-only", candidate, "--", DECISIONS):
        decisions = json.loads(run("git", "show", f"{candidate}:{DECISIONS}"))
    blocked = []
    # Read open first so a PR closed during pagination is still considered.
    for state in ("open", "closed"):
        for pr in pulls(state, since):
            number = str(int(pr["number"]))
            if pr["merged_at"] is not None:
                if not contained(pr["merge_commit_sha"], candidate):
                    blocked.append(f"#{number} merged but absent from {candidate}")
                continue
            head = pr["head"]["sha"]
            decision = decisions.get(number, {})
            reason = decision.get("reason")
            if (
                decision.get("after") == tag
                and decision.get("head") == head
                and isinstance(reason, str)
                and reason.strip()
            ):
                print(f"Reviewed deferral #{number} at {head} after {tag}")
                continue
            blocked.append(f"#{number} {state} without merge, head {head}")
    if blocked:
        raise ValueError(
            f"Unresolved updates since {tag}: "
            + ", ".join(blocked)
            + f". Test and integrate before tagging. For unmerged exceptions see {DECISIONS} "
            "format in tools/release/dependency_review.py."
        )
    print(f"Dependency review passed for {candidate} since {tag}")


if __name__ == "__main__":
    try:
        review(*sys.argv[1:])
    except (
        OSError,
        subprocess.SubprocessError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
    ) as exc:
        sys.exit(f"Release dependency review failed: {exc}")
