import json
from pathlib import Path

import pytest

from tools.release import dependency_review as guard

ROOT = Path(__file__).resolve().parents[1]
HEAD = "a" * 40
MERGE = "b" * 40
TAG = "v2026.12.11"
CLOSED = "2026-12-14T15:45:56Z"


def update(number, closed=None, merged=None):
    return dict(
        number=number,
        user={"login": "dependabot[bot]"},
        head={"sha": HEAD},
        updated_at=closed,
        closed_at=closed,
        merged_at=merged,
        merge_commit_sha=MERGE,
    )


@pytest.fixture
def queue(monkeypatch):
    data = {"open": [], "closed": [], "decisions": {}}

    def api(path):
        if path == "releases/latest":
            return {"tag_name": TAG, "published_at": "2026-12-11T12:00:00Z"}
        return data["open" if "state=open" in path else "closed"]

    def run(*cmd):
        if cmd[1] == "rev-parse":
            assert cmd[-1] == "HEAD^{commit}"
            return HEAD
        if cmd[1] == "ls-tree":
            return guard.DECISIONS
        assert cmd == ("git", "show", f"{HEAD}:{guard.DECISIONS}")
        return json.dumps(data["decisions"])

    monkeypatch.setattr(guard, "api", api)
    monkeypatch.setattr(guard, "run", run)
    return data


def test_tag_time_and_publication_time(queue):
    queue["closed"] = [update(1303, CLOSED)]
    queue["open"] = [update(1312)]
    with pytest.raises(ValueError, match="#1312.*#1303"):
        guard.review()
    queue["open"] = [update(1314)]
    with pytest.raises(ValueError, match="#1314"):
        guard.review()


def test_merged_update_must_be_in_candidate(queue, monkeypatch):
    queue["closed"] = [update(1314, CLOSED, CLOSED)]
    monkeypatch.setattr(guard, "contained", lambda merge, commit: False)
    with pytest.raises(ValueError, match="merged but absent"):
        guard.review()
    monkeypatch.setattr(
        guard, "contained", lambda merge, commit: (merge, commit) == (MERGE, HEAD)
    )
    guard.review()


@pytest.mark.parametrize(
    "invalid", [{"after": "v2026.12.10"}, {"head": MERGE}, {"reason": " "}]
)
def test_review_is_scoped(queue, invalid):
    queue["closed"] = [update(1303, CLOSED)]
    decision = {"after": TAG, "head": HEAD, "reason": "Replaced by #1314"}
    queue["decisions"]["1303"] = decision
    guard.review()
    decision.update(invalid)
    with pytest.raises(ValueError, match="#1303"):
        guard.review()


def test_exclude_prior_cycle_and_human_pr(queue):
    queue["closed"] = [update(1234, "2026-12-01T00:00:00Z")]
    queue["open"] = [{"user": {"login": "contributor"}}]
    guard.review()


def test_open_pagination_and_bad_inventory(queue, monkeypatch):
    pages = iter([[{"user": {"login": "person"}}] * 100, [update(1314)], {}])
    monkeypatch.setattr(guard, "api", lambda path: next(pages))
    since = guard.timestamp(CLOSED)
    assert list(guard.pulls("open", since)) == [update(1314)]
    with pytest.raises(ValueError, match="Invalid GitHub"):
        list(guard.pulls("closed", since))


@pytest.mark.parametrize("status", ["identical", "ahead", "behind", "diverged"])
def test_shallow_checkout(monkeypatch, status):
    monkeypatch.setattr(guard, "run", lambda *args: "true")

    def compare(path):
        assert path.startswith(f"compare/{MERGE}...{HEAD}?")
        return {"status": status}

    monkeypatch.setattr(guard, "api", compare)
    assert guard.contained(MERGE, HEAD) == (status in {"identical", "ahead"})


def test_release_boundaries():
    hook = (ROOT / ".githooks/pre-push").read_text()
    script = "tools/release/dependency_review.py"
    assert hook.index(script + ' "$oid"') < hook.index("AGILAB_SKIP_LOCAL_GUARDS")
    workflow = (ROOT / ".github/workflows/pypi-publish.yaml").read_text()
    approval = workflow.split("  release-approval:", 1)[1].split(
        "  build-library-packages:", 1
    )[0]
    assert "pull-requests: read" in approval
    assert "persist-credentials: false" in approval
    assert script + ' "$GITHUB_SHA"' in approval
