#!/usr/bin/env python3
"""Audit local AGILAB repository, release, docs, and PyPI robustness state."""

from __future__ import annotations

import argparse
import json
import os
import re
from pathlib import Path
import subprocess
import sys
from typing import Any, Sequence

try:
    from pypi_project_preflight import build_report as pypi_preflight_report
    from release.release_tag_guard import validate_release_tag
    from release_plan import impacted_release_package_names
except ModuleNotFoundError:  # pragma: no cover - used when imported as tools.*
    from tools.pypi_project_preflight import build_report as pypi_preflight_report
    from tools.release.release_tag_guard import validate_release_tag
    from tools.release_plan import impacted_release_package_names


ROOT = Path(__file__).resolve().parents[1]
SCHEMA_VERSION = "agilab.audit.v1"


def _split_values(values: Sequence[str] | None) -> list[str]:
    tokens: list[str] = []
    for value in values or ():
        tokens.extend(token for token in value.replace(",", " ").split() if token)
    return tokens


def _run(command: list[str], *, cwd: Path = ROOT, timeout: int = 60) -> tuple[int, str, str]:
    try:
        completed = subprocess.run(
            command,
            cwd=cwd,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError as exc:
        return 127, "", str(exc)
    return completed.returncode, completed.stdout.strip(), completed.stderr.strip()


def _git(args: list[str], *, cwd: Path = ROOT) -> tuple[int, str, str]:
    return _run(["git", *args], cwd=cwd)


def _is_expected_github_tag_checkout(*, detached: bool, head: str | None) -> bool:
    """GitHub release workflows check out tags as detached HEADs by design."""
    if not detached or not head:
        return False
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return False
    if os.environ.get("GITHUB_REF_TYPE") != "tag":
        return False
    expected_sha = os.environ.get("GITHUB_SHA", "")
    return bool(expected_sha and head == expected_sha)


def _worktrees() -> list[dict[str, str]]:
    rc, out, err = _git(["worktree", "list", "--porcelain"])
    if rc:
        return [{"error": err or out}]
    entries: list[dict[str, str]] = []
    current: dict[str, str] = {}
    for line in out.splitlines():
        if not line:
            if current:
                entries.append(current)
                current = {}
            continue
        key, _, value = line.partition(" ")
        current[key] = value
    if current:
        entries.append(current)
    return entries


def _maintenance_release_ref(
    path: Path, base_tag: str, head: str, package_names: Sequence[str]
) -> str:
    """Bind the publish checkout to a reviewed maintenance line."""
    if not re.fullmatch(r"v[0-9]{4}\.[0-9]{1,2}\.[0-9]{1,2}(?:_[0-9]+)?(?:-[0-9]+)?", base_tag):
        raise ValueError("Maintenance publication requires a published version tag as its base.")
    repository = os.environ.get("GITHUB_REPOSITORY", "")
    release_tag = os.environ.get("GITHUB_REF_NAME", "")
    if os.environ.get("GITHUB_EVENT_NAME") != "workflow_dispatch" or not re.fullmatch(
        r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository
    ):
        raise ValueError("Maintenance publication requires the manual GitHub release workflow.")
    validate_release_tag(path, release_tag, head)

    branch = f"maintenance/{base_tag[1:]}-security"
    ref = f"refs/heads/{branch}"
    rc, remote_ref, _ = _git(["ls-remote", "--exit-code", "origin", ref], cwd=path)
    if rc or remote_ref.split() != [head, ref]:
        raise ValueError(f"Maintenance release tag must match the current origin/{branch} tip.")

    rc, base, _ = _git(["rev-parse", "--verify", f"refs/tags/{base_tag}^{{commit}}"], cwd=path)
    if rc or base == head or any(
        _git(["merge-base", "--is-ancestor", base, target], cwd=path)[0]
        for target in ("origin/main", head)
    ):
        raise ValueError("The published base tag must be an ancestor of main and the maintenance commit.")
    rc, published, _ = _run(
        ["gh", "api", f"repos/{repository}/releases/tags/{base_tag}",
         "--jq", "select(.draft == false and .prerelease == false) | .tag_name"],
        cwd=path,
    )
    if rc or published != base_tag:
        raise ValueError("The maintenance base tag must have a published GitHub release.")
    rc, verified, _ = _run(
        ["gh", "api", f"repos/{repository}/commits/{head}",
         "--jq", ".commit.verification.verified"],
        cwd=path,
    )
    if rc or verified != "true":
        raise ValueError("The maintenance release commit must have a GitHub-verified signature.")

    expected = impacted_release_package_names(path, base)
    if not expected or set(package_names) != set(expected):
        raise ValueError(
            "Maintenance publication requires the explicit impacted package set: "
            + ", ".join(expected)
        )
    return f"origin/{branch}"


def _audit_worktree(
    path: Path,
    *,
    fetch: bool,
    maintenance_base_tag: str = "",
    package_names: Sequence[str] = (),
) -> dict[str, Any]:
    if not path.exists():
        return {
            "path": str(path),
            "status": "missing worktree path",
            "branch": None,
            "detached": False,
            "detached_expected": False,
            "head": None,
            "upstream": None,
            "ahead_behind_origin_main": None,
            "warnings": ["missing worktree path; run git worktree prune"],
        }
    fetch_failed = fetch and _git(["fetch", "--prune", "origin"], cwd=path)[0] != 0
    rc, status, err = _git(["status", "--short", "--branch", "--untracked-files=no"], cwd=path)
    branch_rc, branch, _branch_err = _git(["branch", "--show-current"], cwd=path)
    head_rc, head, _head_err = _git(["rev-parse", "--short", "HEAD"], cwd=path)
    head_full_rc, head_full, _head_full_err = _git(["rev-parse", "HEAD"], cwd=path)
    upstream_rc, upstream, _upstream_err = _git(
        ["rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"],
        cwd=path,
    )
    main_rc, main_counts, _main_err = _git(["rev-list", "--left-right", "--count", "HEAD...origin/main"], cwd=path)
    warnings: list[str] = []
    dirty_lines = [line for line in status.splitlines() if line and not line.startswith("## ")]
    detached = branch_rc == 0 and not branch
    expected_detached = _is_expected_github_tag_checkout(
        detached=detached,
        head=head_full if head_full_rc == 0 else None,
    )
    if dirty_lines:
        warnings.append("tracked changes present")
    if detached and not expected_detached:
        warnings.append("detached HEAD")
    comparison_ref = "origin/main"
    comparison_rc, comparison_counts = main_rc, main_counts
    if maintenance_base_tag:
        try:
            if not fetch or fetch_failed or rc or dirty_lines or not expected_detached:
                raise ValueError("Maintenance publication requires a clean, fetched, exact Actions tag checkout.")
            comparison_ref = _maintenance_release_ref(path, maintenance_base_tag, head_full, package_names)
            comparison_rc, comparison_counts, _ = _git(
                ["rev-list", "--left-right", "--count", f"HEAD...{comparison_ref}"], cwd=path
            )
            if comparison_rc:
                raise ValueError(f"Could not compare the release checkout to {comparison_ref}.")
        except ValueError as exc:
            warnings.append(str(exc))
    if comparison_rc == 0:
        ahead, behind = (int(part) for part in comparison_counts.split())
        if behind:
            warnings.append(f"behind {comparison_ref} by {behind}")
        if ahead:
            warnings.append(f"ahead of {comparison_ref} by {ahead}")
    return {
        "path": str(path),
        "status": status if rc == 0 else err,
        "branch": branch if branch_rc == 0 and branch else None,
        "detached": detached,
        "detached_expected": expected_detached,
        "head": head if head_rc == 0 else None,
        "upstream": upstream if upstream_rc == 0 else None,
        "ahead_behind_origin_main": main_counts if main_rc == 0 else None,
        "comparison_ref": comparison_ref,
        "warnings": warnings,
    }


def _command_check(name: str, command: list[str], *, timeout: int = 120) -> dict[str, Any]:
    rc, out, err = _run(command, timeout=timeout)
    return {
        "name": name,
        "status": "pass" if rc == 0 else "fail",
        "returncode": rc,
        "summary": (out or err).splitlines()[-1] if (out or err) else "",
    }


def _docs_canonical_alignment_check() -> dict[str, Any]:
    check = _command_check(
        "docs-canonical-alignment",
        [
            sys.executable,
            "tools/sync_docs_source.py",
            "--check",
            "--delete",
            "--skip-missing-source",
        ],
    )
    if (
        check["status"] == "pass"
        and "canonical drift NOT CHECKED" in check["summary"]
    ):
        check["status"] = "skipped"
    return check


def build_report(
    *,
    fetch: bool = True,
    network: bool = True,
    pypi_package_names: Sequence[str] | None = None,
    pypi_roles: Sequence[str] | None = None,
    allowed_missing_pypi_projects: Sequence[str] | None = None,
    maintenance_base_tag: str = "",
) -> dict[str, Any]:
    package_names = _split_values(pypi_package_names)
    paths = [Path(entry["worktree"]) for entry in _worktrees() if "worktree" in entry]
    if maintenance_base_tag and (
        not fetch or not network or not package_names or pypi_roles or ROOT not in paths
    ):
        raise ValueError("Maintenance publication requires a fetched worktree and an explicit PyPI package list.")
    worktree_reports = [
        _audit_worktree(
            path,
            fetch=fetch,
            maintenance_base_tag=maintenance_base_tag if path == ROOT else "",
            package_names=package_names,
        )
        for path in paths
    ]
    checks = [
        _command_check(
            "docs-mirror-target-integrity",
            [
                sys.executable,
                "tools/sync_docs_source.py",
                "--verify-target-integrity",
            ],
        ),
        _docs_canonical_alignment_check(),
        _command_check(
            "release-proof",
            [sys.executable, "tools/release_proof_report.py", "--check", "--compact"],
        ),
        _command_check(
            "release-handoff-guard",
            [sys.executable, "tools/release_handoff_guard.py", "--compact"],
        ),
    ]
    pypi_report: dict[str, Any] | None = None
    if network:
        pypi_report = pypi_preflight_report(
            repo_root=ROOT,
            package_names=_split_values(pypi_package_names),
            roles=_split_values(pypi_roles),
            allowed_missing_projects=[
                *_split_values(allowed_missing_pypi_projects),
                *_split_values([os.environ.get("AGILAB_ALLOW_MISSING_PYPI_PROJECTS", "")]),
            ],
        )
    warnings = [
        f"{report['path']}: {warning}"
        for report in worktree_reports
        for warning in report["warnings"]
    ]
    failed_checks = [check for check in checks if check["status"] == "fail"]
    if pypi_report and pypi_report["status"] != "pass":
        warnings.append(f"PyPI preflight blockers: {pypi_report['summary']['blockers']}")
    status = "pass" if not warnings and not failed_checks else "warn"
    return {
        "schema": SCHEMA_VERSION,
        "status": status,
        "worktrees": worktree_reports,
        "checks": checks,
        "pypi_preflight": pypi_report,
        "warnings": warnings,
    }


def render_text(report: dict[str, Any]) -> str:
    lines = ["AGILAB audit", f"status: {report['status']}", ""]
    lines.append("Worktrees:")
    for worktree in report["worktrees"]:
        label = worktree["branch"] or "detached"
        lines.append(f"- {worktree['path']}: {label} {worktree['head']}")
        if worktree.get("comparison_ref", "origin/main") != "origin/main":
            lines.append(f"  info: maintenance source compared to {worktree['comparison_ref']}")
        if worktree.get("detached_expected"):
            lines.append("  info: expected GitHub Actions tag checkout")
        for warning in worktree["warnings"]:
            lines.append(f"  warning: {warning}")
    lines.append("")
    lines.append("Checks:")
    for check in report["checks"]:
        lines.append(f"- {check['name']}: {check['status']} {check['summary']}")
    if report.get("pypi_preflight"):
        summary = report["pypi_preflight"]["summary"]
        lines.append("")
        allowed_missing = summary.get("allowed_missing_projects", 0)
        lines.append(
            "PyPI preflight: "
            f"{report['pypi_preflight']['status']} "
            f"({summary['current']}/{summary['checked']} current, "
            f"{summary['blockers']} blockers, {allowed_missing} allowed missing)"
        )
    if report["warnings"]:
        lines.append("")
        lines.append("Warnings:")
        lines.extend(f"- {warning}" for warning in report["warnings"])
    return "\n".join(lines)


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-fetch", action="store_true")
    parser.add_argument("--no-network", action="store_true")
    parser.add_argument("--pypi-package", dest="pypi_packages", action="append")
    parser.add_argument("--pypi-role", dest="pypi_roles", action="append")
    parser.add_argument(
        "--allow-missing-pypi-project",
        dest="allowed_missing_pypi_projects",
        action="append",
        help=(
            "Allow an explicitly selected missing PyPI project after its pending "
            "trusted publisher was registered. Matches package or PyPI project name."
        ),
    )
    parser.add_argument(
        "--maintenance-base-tag",
        default="",
        help="Published release tag that the audited maintenance line is based on.",
    )
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--strict", action="store_true", help="Exit non-zero on warnings.")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        report = build_report(
            fetch=not args.no_fetch,
            network=not args.no_network,
            pypi_package_names=args.pypi_packages,
            pypi_roles=args.pypi_roles,
            allowed_missing_pypi_projects=args.allowed_missing_pypi_projects,
            maintenance_base_tag=args.maintenance_base_tag,
        )
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        print(render_text(report))
    return 2 if args.strict and report["status"] != "pass" else 0


if __name__ == "__main__":
    raise SystemExit(main())
