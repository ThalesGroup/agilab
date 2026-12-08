from __future__ import annotations

import importlib.util
from pathlib import Path
import subprocess
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = ROOT / "tools" / "agilab_audit.py"
sys.path.insert(0, str(ROOT / "tools"))

spec = importlib.util.spec_from_file_location("agilab_audit_test_module", MODULE_PATH)
assert spec is not None and spec.loader is not None
agilab_audit = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = agilab_audit
spec.loader.exec_module(agilab_audit)


_FULL_HEAD = "dcc3b7233bc4f2ef4147c39be2d2465f9bfb8a63"


def _fake_detached_git(args: list[str], *, cwd: Path) -> tuple[int, str, str]:
    del cwd
    if args == ["status", "--short", "--branch", "--untracked-files=no"]:
        return 0, "## HEAD (no branch)", ""
    if args == ["branch", "--show-current"]:
        return 0, "", ""
    if args == ["rev-parse", "--short", "HEAD"]:
        return 0, _FULL_HEAD[:7], ""
    if args == ["rev-parse", "HEAD"]:
        return 0, _FULL_HEAD, ""
    if args == ["rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"]:
        return 128, "", "fatal: no upstream configured"
    if args == ["rev-list", "--left-right", "--count", "HEAD...origin/main"]:
        return 0, "0\t0", ""
    raise AssertionError(f"unexpected git args: {args}")


def test_strict_audit_allows_expected_github_tag_detached_checkout(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(agilab_audit, "_git", _fake_detached_git)
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("GITHUB_REF_TYPE", "tag")
    monkeypatch.setenv("GITHUB_SHA", _FULL_HEAD)

    report = agilab_audit._audit_worktree(tmp_path, fetch=False)

    assert report["detached"] is True
    assert report["detached_expected"] is True
    assert "detached HEAD" not in report["warnings"]


def test_strict_audit_still_warns_on_unexpected_detached_checkout(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(agilab_audit, "_git", _fake_detached_git)
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    monkeypatch.delenv("GITHUB_REF_TYPE", raising=False)
    monkeypatch.delenv("GITHUB_SHA", raising=False)

    report = agilab_audit._audit_worktree(tmp_path, fetch=False)

    assert report["detached"] is True
    assert report["detached_expected"] is False
    assert "detached HEAD" in report["warnings"]


def test_audit_worktree_reports_missing_path_without_running_git(tmp_path: Path) -> None:
    missing = tmp_path / "stale-worktree"

    report = agilab_audit._audit_worktree(missing, fetch=True)

    assert report["status"] == "missing worktree path"
    assert report["head"] is None
    assert "missing worktree path; run git worktree prune" in report["warnings"]


def test_audit_preflight_accepts_selected_first_publish_project(monkeypatch) -> None:
    calls = []

    monkeypatch.setattr(agilab_audit, "_worktrees", lambda: [])
    monkeypatch.setattr(
        agilab_audit,
        "_command_check",
        lambda name, command, timeout=120: {
            "name": name,
            "status": "pass",
            "returncode": 0,
            "summary": "ok",
        },
    )

    def fake_preflight_report(**kwargs):
        calls.append(kwargs)
        return {
            "status": "pass",
            "summary": {
                "checked": 1,
                "current": 0,
                "to_publish": 0,
                "allowed_missing_projects": 1,
                "blockers": 0,
            },
        }

    monkeypatch.setattr(agilab_audit, "pypi_preflight_report", fake_preflight_report)
    monkeypatch.setenv("AGILAB_ALLOW_MISSING_PYPI_PROJECTS", "agi-app-extra")

    report = agilab_audit.build_report(
        fetch=False,
        network=True,
        pypi_package_names=["agi-app-data-quality-gate"],
        allowed_missing_pypi_projects=["agi-app-data-quality-gate"],
    )

    assert report["status"] == "pass"
    assert calls == [
        {
            "repo_root": agilab_audit.ROOT,
            "package_names": ["agi-app-data-quality-gate"],
            "roles": [],
            "allowed_missing_projects": [
                "agi-app-data-quality-gate",
                "agi-app-extra",
            ],
        }
    ]


def test_release_audit_separates_target_integrity_and_canonical_alignment(
    monkeypatch,
) -> None:
    commands: list[tuple[str, list[str]]] = []
    monkeypatch.setattr(agilab_audit, "_worktrees", lambda: [])

    def fake_command_check(name, command, timeout=120):
        del timeout
        commands.append((name, command))
        summary = (
            "canonical docs source unavailable; canonical drift NOT CHECKED"
            if name == "docs-canonical-alignment"
            else "checked-in docs mirror target integrity verified"
        )
        return {
            "name": name,
            "status": "pass",
            "returncode": 0,
            "summary": summary,
        }

    monkeypatch.setattr(agilab_audit, "_command_check", fake_command_check)

    report = agilab_audit.build_report(fetch=False, network=False)

    assert report["status"] == "pass"
    assert commands[0] == (
        "docs-mirror-target-integrity",
        [
            sys.executable,
            "tools/sync_docs_source.py",
            "--verify-target-integrity",
        ],
    )
    assert commands[1] == (
        "docs-canonical-alignment",
        [
            sys.executable,
            "tools/sync_docs_source.py",
            "--check",
            "--delete",
            "--skip-missing-source",
        ],
    )
    assert "target integrity verified" in report["checks"][0]["summary"]
    assert report["checks"][1]["status"] == "skipped"
    assert report["status"] == "pass"


def test_release_audit_fails_explicit_invalid_canonical_configuration(
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        agilab_audit,
        "_run",
        lambda *_args, **_kwargs: (
            2,
            "",
            "source directory not found: /definitely/missing (env:AGILAB_DOCS_SOURCE)",
        ),
    )

    check = agilab_audit._docs_canonical_alignment_check()

    assert check["status"] == "fail"
    assert check["returncode"] == 2
    assert "definitely/missing" in check["summary"]


@pytest.fixture
def maintenance_checkout(tmp_path, monkeypatch):
    for role in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{role}_NAME", "Release Audit Fixture")
        monkeypatch.setenv(f"GIT_{role}_EMAIL", "release-audit@example.invalid")

    repository = tmp_path / "source"
    origin = tmp_path / "origin"
    repository.mkdir()
    origin.mkdir()

    def git(*args, cwd=repository):
        return subprocess.check_output(["git", *args], cwd=cwd, text=True).strip()

    git("init", "--quiet", "--bare", cwd=origin)
    git("init", "--quiet", "--initial-branch=main")
    git("-c", "commit.gpgsign=false", "commit", "--allow-empty", "-m", "Published source")
    git("tag", "--no-sign", "v2026.11.02")
    git("branch", "maintenance/2026.11.02-security")
    git("-c", "commit.gpgsign=false", "commit", "--allow-empty", "-m", "Unreleased main change")
    git("switch", "maintenance/2026.11.02-security")
    git("-c", "commit.gpgsign=false", "commit", "--allow-empty", "-m", "Security backport")
    git("tag", "--no-sign", "v2026.12.08-2")
    head = git("rev-parse", "HEAD")
    git("remote", "add", "origin", str(origin))
    git("push", "origin", "main", "maintenance/2026.11.02-security", "--tags")
    git("switch", "--detach", "v2026.12.08-2")

    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("GITHUB_EVENT_NAME", "workflow_dispatch")
    monkeypatch.setenv("GITHUB_REF_TYPE", "tag")
    monkeypatch.setenv("GITHUB_REF_NAME", "v2026.12.08-2")
    monkeypatch.setenv("GITHUB_SHA", head)
    monkeypatch.setenv("GITHUB_REPOSITORY", "ThalesGroup/agilab")
    monkeypatch.setattr(
        agilab_audit, "impacted_release_package_names", lambda path, base: ["agi-web", "agilab"]
    )
    return repository, git


@pytest.mark.parametrize(
    ("case", "error"),
    [
        ("valid", None),
        ("wrong-packages", "explicit impacted package set"),
        ("unsigned-commit", "GitHub-verified signature"),
        ("unpublished-base", "published GitHub release"),
        ("moved-branch", "current origin/maintenance/2026.11.02-security tip"),
        ("wrong-tag", "expected"),
        ("automatic-event", "manual GitHub release workflow"),
    ],
)
def test_strict_audit_uses_only_an_authenticated_maintenance_release(
    monkeypatch, maintenance_checkout, case, error
):
    repository, git = maintenance_checkout
    normal_run = agilab_audit._run

    def run(command, **kwargs):
        if command[:2] == ["gh", "api"]:
            if "/releases/tags/" in command[2]:
                return (0, "" if case == "unpublished-base" else "v2026.11.02", "")
            return (0, "false" if case == "unsigned-commit" else "true", "")
        return normal_run(command, **kwargs)

    monkeypatch.setattr(agilab_audit, "_run", run)
    if case == "moved-branch":
        git("push", "origin", "+main:refs/heads/maintenance/2026.11.02-security")
    if case == "wrong-tag":
        monkeypatch.setenv("GITHUB_REF_NAME", "v2026.11.02")
    if case == "automatic-event":
        monkeypatch.setenv("GITHUB_EVENT_NAME", "push")

    standard = agilab_audit._audit_worktree(repository, fetch=True)
    assert standard["comparison_ref"] == "origin/main"
    assert "behind origin/main by 1" in standard["warnings"]
    report = agilab_audit._audit_worktree(
        repository,
        fetch=True,
        maintenance_base_tag="v2026.11.02",
        package_names=["agi-web"] if case == "wrong-packages" else ["agi-web", "agilab"],
    )
    if error is None:
        assert report["warnings"] == []
        assert report["ahead_behind_origin_main"].split() == ["1", "1"]
        assert report["comparison_ref"] == "origin/maintenance/2026.11.02-security"
    else:
        assert any(error in warning for warning in report["warnings"])
        assert report["comparison_ref"] == "origin/main"
