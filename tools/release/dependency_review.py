"""Block releases with unresolved Dependabot changes on the publication line.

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

if __package__:
    from .release_tag_guard import is_release_version_tag
else:
    from release_tag_guard import is_release_version_tag

REPO = "repos/ThalesGroup/agilab"
DECISIONS = "maintenance/release_dependency_deferrals.json"


def run(*args: str) -> str:
    return subprocess.check_output(args, text=True, timeout=90).strip()


def api(path: str):
    return json.loads(run("gh", "api", f"{REPO}/{path}"))


def timestamp(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")


def pulls(state: str, since: datetime, branch: str = "main") -> Iterator[dict]:
    page = 1
    while True:
        rows = api(
            f"pulls?base={branch}&state={state}&sort=updated&direction=desc&per_page=100&page={page}"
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
        raise ValueError(f"Cannot verify {merge}. Fetch the release branch and retry.")
    return result.returncode == 0


def publication_line(candidate: str, base: str | None) -> tuple[str, dict]:
    # The approval job passes its audited input, including empty for main.
    # Local validation and tag pushes have only the nominated commit.
    if base is None:
        prefix = "refs/heads/maintenance/"
        refs = api("git/matching-refs/heads/maintenance/")
        if not isinstance(refs, list):
            raise ValueError("Invalid maintenance branch inventory")
        matches = [
            "v" + row["ref"].removeprefix(prefix).removesuffix("-security")
            for row in refs
            if row["object"]["sha"] == candidate
            and row["ref"].startswith(prefix)
            and row["ref"].endswith("-security")
        ]
        if len(matches) > 1:
            raise ValueError("Ambiguous maintenance branch tip")
        base = matches[0] if matches else ""
        if base and api(f"compare/main...{candidate}?per_page=1")["status"] in {
            "identical",
            "behind",
        }:
            base = ""
    if not base:
        return "main", api("releases/latest")
    if not is_release_version_tag(base):
        raise ValueError("Invalid maintenance base tag")
    branch = f"maintenance/{base[1:]}-security"
    if api(f"git/ref/heads/{branch}")["object"]["sha"] != candidate:
        raise ValueError(f"Candidate must match the current {branch} tip")
    release = api(f"releases/tags/{base}")
    if release["tag_name"] != base or release["draft"] or release["prerelease"]:
        raise ValueError("Maintenance base must be a published stable release")
    if api(f"compare/{base}...{candidate}?per_page=1")["status"] != "ahead":
        raise ValueError("Maintenance candidate must descend from the base tag")
    return branch, release


def review(ref: str = "HEAD", maintenance_base: str | None = None) -> None:
    candidate = run("git", "rev-parse", "--verify", f"{ref}^{{commit}}")
    branch, release = publication_line(candidate, maintenance_base)
    tag = release["tag_name"]
    if not is_release_version_tag(tag):
        raise ValueError("Cannot identify the latest stable AGILAB release")
    since = timestamp(release["published_at"])
    decisions = {}
    if run("git", "ls-tree", "--name-only", candidate, "--", DECISIONS):
        decisions = json.loads(run("git", "show", f"{candidate}:{DECISIONS}"))
    blocked = []
    # Read open first so a PR closed during pagination is still considered.
    for state in ("open", "closed"):
        for pr in pulls(state, since, branch):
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
    print(f"Dependency review passed for {candidate} on {branch} since {tag}")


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
