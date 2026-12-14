#!/usr/bin/env python3
"""Render and validate the AGILAB release proof documentation page."""

from __future__ import annotations

import argparse
import copy
from datetime import UTC, datetime
import importlib.util
import json
import os
from pathlib import Path
import re
from string import Formatter
import subprocess
import sys
import textwrap
from typing import Any, Mapping, Sequence
import tomllib


REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
DEFAULT_DOCS_SOURCE = REPO_ROOT / "docs" / "source"
MANIFEST_RELATIVE_PATH = Path("data/release_proof.toml")
UI_ROBOT_EVIDENCE_RELATIVE_PATH = Path("data/ui_robot_evidence.json")
OUTPUT_RELATIVE_PATH = Path("release-proof.rst")
SCHEMA = "agilab.release_proof.v1"
GITHUB_RUN_FIELDS = (
    "databaseId",
    "attempt",
    "workflowName",
    "headSha",
    "status",
    "conclusion",
    "url",
    "createdAt",
    "event",
)
DEFAULT_GITHUB_BRANCH = "main"
DEFAULT_GITHUB_RUN_LIMIT = 50
DEFAULT_GITHUB_MAX_AGE_DAYS = 45
SOURCE_VERSION_RELATIONS = frozenset({"exact", "ahead"})
UI_ROBOT_EVIDENCE_MODES = frozenset({"release", "historical"})
DEFAULT_GITHUB_WORKFLOWS = (
    "repo-guardrails",
    "docs-source-guard",
    "docs-publish",
    "coverage",
)
GITHUB_WORKFLOW_SUMMARIES = {
    "repo-guardrails": (
        "passed repository guardrails; skipped jobs remain out of scope unless "
        "separately evidenced"
    ),
    "docs-source-guard": "passed docs mirror and release-proof consistency checks",
    "docs-publish": "built the public documentation from the managed docs mirror",
    "coverage": "passed component coverage and badge freshness checks",
}
GITHUB_WORKFLOW_IDS = {
    "repo-guardrails": "release-guardrails",
    "docs-source-guard": "docs-source-guard",
    "docs-publish": "docs-publish",
    "coverage": "coverage",
}


class _SafeFormatDict(dict[str, Any]):
    def __missing__(self, key: str) -> str:
        raise KeyError(f"unknown release proof template key: {key}")


def _load_toml(path: Path) -> dict[str, Any]:
    with path.open("rb") as stream:
        return tomllib.load(stream)


def load_manifest(path: Path) -> dict[str, Any]:
    manifest = _load_toml(path)
    if manifest.get("schema") != SCHEMA:
        raise ValueError(f"{path} must declare schema = {SCHEMA!r}")
    return manifest


def _format_toml_scalar(value: Any) -> str:
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return str(value)
    raise TypeError(f"unsupported TOML scalar: {type(value).__name__}")


def _format_toml_list_item(value: Any) -> str:
    if isinstance(value, Mapping):
        raise TypeError("mapping values must be written as TOML tables")
    return _format_toml_scalar(value)


def _dump_toml_key_value(lines: list[str], key: str, value: Any) -> None:
    if isinstance(value, list):
        if all(not isinstance(item, Mapping) for item in value):
            if not value:
                lines.append(f"{key} = []")
                return
            lines.append(f"{key} = [")
            for item in value:
                lines.append(f"  {_format_toml_list_item(item)},")
            lines.append("]")
            return
        raise TypeError(f"{key} must be emitted as an array table")
    if isinstance(value, Mapping):
        raise TypeError(f"{key} must be emitted as a table")
    lines.append(f"{key} = {_format_toml_scalar(value)}")


def dump_manifest(manifest: Mapping[str, Any]) -> str:
    lines: list[str] = []
    first_block = True
    for key, value in manifest.items():
        if isinstance(value, Mapping):
            if not first_block:
                lines.append("")
            lines.append(f"[{key}]")
            for child_key, child_value in value.items():
                _dump_toml_key_value(lines, str(child_key), child_value)
            first_block = False
            continue
        if isinstance(value, list) and any(isinstance(item, Mapping) for item in value):
            for item in value:
                if not isinstance(item, Mapping):
                    raise TypeError(f"{key} mixes table and scalar values")
                if not first_block:
                    lines.append("")
                lines.append(f"[[{key}]]")
                for child_key, child_value in item.items():
                    _dump_toml_key_value(lines, str(child_key), child_value)
                first_block = False
            continue
        _dump_toml_key_value(lines, str(key), value)
        first_block = False
    lines.append("")
    return "\n".join(lines)


def write_manifest(path: Path, manifest: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dump_manifest(manifest), encoding="utf-8")


def _template_context(manifest: Mapping[str, Any]) -> dict[str, Any]:
    release = manifest.get("release", {})
    if not isinstance(release, Mapping):
        raise TypeError("[release] must be a table")
    ui_robot = manifest.get("ui_robot", {})
    if not isinstance(ui_robot, Mapping):
        raise TypeError("[ui_robot] must be a table")
    package_name = str(release.get("package_name", ""))
    package_version = str(release.get("package_version", ""))
    package_extras = release.get("package_extras", []) or []
    if not isinstance(package_extras, list):
        raise TypeError("[release].package_extras must be a list when provided")
    extras = [str(extra).strip() for extra in package_extras if str(extra).strip()]
    package_spec_name = f"{package_name}[{','.join(sorted(extras))}]" if extras else package_name
    return {
        **{str(key): value for key, value in release.items()},
        "package_spec": f"{package_spec_name}=={package_version}",
        "expected_app_count": ui_robot.get("expected_app_count"),
    }


def _format_template(text: str, context: Mapping[str, Any]) -> str:
    # Validate field names explicitly so a release manifest typo fails clearly.
    for _, field_name, _, _ in Formatter().parse(text):
        if field_name and field_name not in context:
            raise KeyError(f"unknown release proof template key: {field_name}")
    return text.format_map(_SafeFormatDict(context))


def _format_templates(values: Sequence[Any], context: Mapping[str, Any]) -> list[str]:
    return [_format_template(str(value), context) for value in values]


def _append_wrapped(
    lines: list[str],
    text: str,
    *,
    initial_indent: str = "",
    subsequent_indent: str | None = None,
) -> None:
    subsequent = initial_indent if subsequent_indent is None else subsequent_indent
    wrapped = textwrap.wrap(
        text,
        width=79,
        initial_indent=initial_indent,
        subsequent_indent=subsequent,
        break_long_words=False,
        break_on_hyphens=False,
    )
    if wrapped:
        lines.extend(wrapped)
    else:
        lines.append(initial_indent.rstrip())


def _append_paragraphs(lines: list[str], paragraphs: Sequence[Any], context: Mapping[str, Any]) -> None:
    for index, paragraph in enumerate(_format_templates(paragraphs, context)):
        if index:
            lines.append("")
        _append_wrapped(lines, paragraph)


def _append_code_block(
    lines: list[str],
    commands: Sequence[Any],
    context: Mapping[str, Any],
    *,
    indent: str = "",
) -> None:
    lines.append("")
    lines.append(f"{indent}.. code-block:: bash")
    lines.append("")
    for command in _format_templates(commands, context):
        lines.append(f"{indent}   {command}")


def _required_table(name: str, manifest: Mapping[str, Any]) -> Mapping[str, Any]:
    value = manifest.get(name)
    if not isinstance(value, Mapping):
        raise TypeError(f"[{name}] must be a table")
    return value


def _required_list(name: str, manifest: Mapping[str, Any]) -> list[Any]:
    value = manifest.get(name, [])
    if not isinstance(value, list):
        raise TypeError(f"{name} must be a list")
    return value


def _ui_robot_provenance_suffix(
    evidence_path: Path | None,
    ui_robot: Mapping[str, Any],
) -> str:
    """Return an honest UI-robot provenance and release-binding sentence.

    The provenance lives in ui_robot_evidence.json (the single source of truth),
    so the rendered page surfaces the evidence age instead of hiding it.
    """
    if evidence_path is None or not evidence_path.exists():
        return ""
    try:
        evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    generated_at = str(evidence.get("generated_at") or "").strip()
    source = evidence.get("source") or {}
    result = evidence.get("result") or {}
    run_id = str(source.get("run_id") or "").strip()
    head_sha = str(source.get("head_sha") or "").strip()
    parts: list[str] = []
    if run_id:
        parts.append(f"run ``{run_id}``")
    if head_sha:
        parts.append(f"commit ``{head_sha[:12]}``")
    if generated_at:
        parts.append(f"generated ``{generated_at}``")
    mode = str(ui_robot.get("mode", "") or "").strip()
    prefix = (
        " Release-bound UI robot evidence: "
        if mode == "release"
        else " Historical UI robot baseline: "
    )
    suffix = prefix + (", ".join(parts) if parts else "provenance unavailable") + "."
    if mode == "historical":
        actual_app_count = result.get("app_count")
        expected_app_count = ui_robot.get("expected_app_count")
        if actual_app_count is not None and expected_app_count is not None:
            suffix += (
                f" It records ``{actual_app_count}`` apps while this release expects "
                f"``{expected_app_count}``; it is not UI proof for this release."
            )
        else:
            suffix += " It is not UI proof for this release."
    return suffix


def render_release_proof(
    manifest: Mapping[str, Any],
    *,
    ui_robot_evidence_path: Path | None = None,
) -> str:
    context = _template_context(manifest)
    release = _required_table("release", manifest)
    ui_robot = _required_table("ui_robot", manifest)
    proof_command = _required_table("proof_command", manifest)
    verification = _required_table("verification", manifest)
    scope = _required_table("scope", manifest)
    maintenance = manifest.get("maintenance", {})
    ci_runs = _required_list("ci_runs", manifest)
    proof_bullets = _required_list("proof_bullets", manifest)
    related_pages = _required_list("related_pages", manifest)

    title = str(manifest.get("title", "Release Proof"))
    lines: list[str] = [title, "=" * len(title), ""]
    lines.extend(
        [
            ".. This page is generated from docs/source/data/release_proof.toml by",
            "   tools/release_proof_report.py. Edit the TOML and rerender.",
            "",
        ]
    )
    _append_paragraphs(lines, _required_list("intro", manifest), context)
    if "maintenance_publication" in manifest:
        published = _required_table("maintenance_publication", manifest)
        version = published["package_version"]
        pypi_version = ".".join(str(n) for n in _version_key(str(version)) or ())
        packages = ", ".join(f"``{name}``" for name in published["packages"])
        repo_url = published["github_release_url"].partition("/releases/tag/")[0]
        attempt_url = f"{repo_url}/actions/runs/{published['run_id']}/attempts/{published['attempt']}"
        lines.extend(["", "Maintenance publication", "-----------------------", ""])
        lines.extend([
            f"`PyPI {version} <https://pypi.org/project/agilab/{pypi_version}/>`__ and "
            f"`{published['github_release_tag']} <{published['github_release_url']}>`__ "
            f"cover {packages}.",
            "",
            f"`Publication attempt {published['attempt']} <{attempt_url}>`__ published the packages "
            "and release assets. The hosted demo sync failed and the release proof job was skipped. "
            "The evidence below applies to the earlier release.",
            "",
        ])
    if str(release.get("source_version_relation", "") or "").strip() == "ahead":
        lines.extend(["", ".. note::", ""])
        _append_wrapped(
            lines,
            (
                "The source checkout is intentionally ahead of the recorded release "
                f"``{context['package_version']}``. The package and links below still "
                "describe that exact published release."
            ),
            initial_indent="   ",
            subsequent_indent="   ",
        )

    lines.extend(
        [
            "",
            "Recorded release proof",
            "----------------------",
            "",
            ".. list-table::",
            "   :header-rows: 1",
            "   :widths: 24 76",
            "",
            "   * - Item",
            "     - Public evidence",
            "   * - Package version",
            (
                f"     - ``{context['package_spec']}`` on "
                f"`PyPI <{release['pypi_url']}>`__"
            ),
            "   * - GitHub release",
            (
                f"     - `{release['github_release_tag']} "
                f"<{release['github_release_url']}>`__"
            ),
        ]
    )
    dataset_release_tag = str(release.get("dataset_release_tag", "") or "")
    dataset_release_url = str(release.get("dataset_release_url", "") or "")
    dataset_count = release.get("dataset_count")
    dataset_manifest_sha256 = str(release.get("dataset_manifest_sha256", "") or "")
    if dataset_release_tag and dataset_release_url:
        dataset_details = f"`{dataset_release_tag} <{dataset_release_url}>`__"
        if dataset_count is not None and dataset_manifest_sha256:
            dataset_details += (
                f" for ``{dataset_count}`` tracked dataset files; "
                f"manifest ``{dataset_manifest_sha256}``"
            )
        lines.extend(["   * - Dataset release", f"     - {dataset_details}"])
    elif dataset_count is not None and dataset_manifest_sha256:
        lines.extend(
            [
                "   * - Dataset manifest",
                (
                    f"     - ``{dataset_count}`` tracked dataset files; "
                    f"manifest ``{dataset_manifest_sha256}``. Public dataset "
                    "archive links are listed only when the matching GitHub "
                    "release tag and assets are live."
                ),
            ]
        )
    lines.extend(
        [
            "   * - Hosted demo",
            (
                f"     - `{release['hf_space_label']} <{release['hf_space_url']}>`__ "
                f"at Space commit ``{release['hf_space_commit']}``"
            ),
        ]
    )
    for run in ci_runs:
        if not isinstance(run, Mapping):
            raise TypeError("each [[ci_runs]] entry must be a table")
        label = str(run["label"])
        workflow = str(run["workflow"])
        run_id = str(run["run_id"])
        url = str(run["url"])
        summary = _format_template(str(run["summary"]), context)
        head_sha = str(run.get("head_sha", "") or "").strip()
        commit_suffix = f" at commit ``{head_sha[:12]}``" if head_sha else ""
        lines.extend(
            [
                f"   * - {label}",
                f"     - `{workflow} run {run_id} <{url}>`__{commit_suffix} {summary}",
            ]
        )

    lines.extend(["", "What was proved", "---------------", ""])
    _append_wrapped(lines, _format_template(str(proof_command["summary"]), context), initial_indent="- ")
    _append_code_block(lines, proof_command.get("commands", []), context, indent="  ")
    lines.append("")
    provenance_suffix = _ui_robot_provenance_suffix(ui_robot_evidence_path, ui_robot)
    for bullet in _format_templates(proof_bullets, context):
        if provenance_suffix and "ui_robot_evidence.json" in bullet:
            bullet = bullet + provenance_suffix
        _append_wrapped(lines, bullet, initial_indent="- ", subsequent_indent="  ")

    lines.extend(["", "How to verify it again", "----------------------", ""])
    _append_paragraphs(lines, [verification["intro"]], context)
    _append_code_block(lines, verification.get("commands", []), context)
    lines.append("")
    _append_paragraphs(lines, [verification["follow_up"]], context)

    if maintenance:
        if not isinstance(maintenance, Mapping):
            raise TypeError("[maintenance] must be a table")
        lines.extend(["", "Maintainer refresh", "------------------", ""])
        _append_paragraphs(lines, [maintenance["intro"]], context)
        _append_code_block(lines, maintenance.get("commands", []), context)
        follow_up = maintenance.get("follow_up")
        if follow_up:
            lines.append("")
            _append_paragraphs(lines, [follow_up], context)

    lines.extend(["", "Scope and limits", "----------------", ""])
    _append_paragraphs(lines, [scope["paragraph"]], context)

    lines.extend(["", "Related pages", "-------------", ""])
    for page in related_pages:
        lines.append(f"- :doc:`{page}`")
    lines.append("")
    return "\n".join(lines)


def _check_result(
    check_id: str,
    passed: bool,
    summary: str,
    *,
    evidence: Sequence[str] = (),
    details: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "id": check_id,
        "status": "pass" if passed else "fail",
        "summary": summary,
        "evidence": list(evidence),
        "details": dict(details or {}),
    }


def _load_project_version(repo_root: Path) -> str | None:
    pyproject = repo_root / "pyproject.toml"
    if not pyproject.exists():
        return None
    payload = _load_toml(pyproject)
    project = payload.get("project", {})
    if not isinstance(project, Mapping):
        return None
    version = project.get("version")
    return str(version) if version is not None else None


def _version_key(version: str) -> tuple[int, ...] | None:
    parts = re.findall(r"\d+", version)
    if not parts:
        return None
    return tuple(int(part) for part in parts)


def _version_not_newer(left: str, right: str) -> bool:
    """Return True when left is the same version as, or older than, right."""

    left_key = _version_key(left)
    right_key = _version_key(right)
    if left_key is None or right_key is None:
        return left == right
    max_len = max(len(left_key), len(right_key))
    padded_left = left_key + (0,) * (max_len - len(left_key))
    padded_right = right_key + (0,) * (max_len - len(right_key))
    return padded_left <= padded_right


def _version_is_newer(left: str, right: str) -> bool:
    """Return True when left is strictly newer than right."""

    if _version_key(left) is None or _version_key(right) is None:
        return False
    return left != right and not _version_not_newer(left, right)


def _source_version_check(
    release: Mapping[str, Any],
    project_version: str | None,
) -> tuple[bool, str, dict[str, Any]]:
    manifest_version = str(release.get("package_version", "") or "")
    relation = str(release.get("source_version_relation", "") or "").strip()
    relation_is_valid = relation in SOURCE_VERSION_RELATIONS
    if project_version is None:
        passed = relation_is_valid
        summary = (
            "pyproject.toml not present; source-version relation is valid"
            if passed
            else "release source-version relation is missing or invalid"
        )
    elif relation == "exact":
        passed = project_version == manifest_version
        summary = (
            "manifest package version exactly matches pyproject.toml"
            if passed
            else "exact release proof does not match pyproject.toml"
        )
    elif relation == "ahead":
        passed = _version_is_newer(project_version, manifest_version)
        summary = (
            "source checkout is explicitly and strictly ahead of the public release"
            if passed
            else "source-ahead mode requires pyproject.toml to be newer than the manifest"
        )
    else:
        passed = False
        summary = "release source-version relation is missing or invalid"
    return (
        passed,
        summary,
        {
            "pyproject_version": project_version,
            "manifest_version": manifest_version,
            "source_version_relation": relation,
            "allowed_relations": sorted(SOURCE_VERSION_RELATIONS),
            "exact_match": project_version == manifest_version,
        },
    )


def _run_git(repo_root: Path, args: Sequence[str]) -> str | None:
    completed = subprocess.run(
        ["git", *args],
        cwd=repo_root,
        check=False,
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0:
        return None
    return completed.stdout.strip()


def _release_tag_prefix(package_version: str) -> str | None:
    match = re.match(r"^(\d{4}\.\d{2}\.\d{2})", package_version)
    return match.group(1) if match else None


def _latest_local_release_tag(repo_root: Path, package_version: str) -> str | None:
    prefix = _release_tag_prefix(package_version)
    if not prefix:
        return None
    output = _run_git(repo_root, ["tag", "--list", f"v{prefix}*", "--sort=-v:refname"])
    if not output:
        return None
    return output.splitlines()[0].strip() or None


def _local_tag_exists(repo_root: Path, tag: str) -> bool:
    output = _run_git(repo_root, ["tag", "--list", tag])
    return bool(output and output.splitlines())


def _local_tag_commit(repo_root: Path, tag: str) -> str | None:
    if not tag:
        return None
    return _run_git(repo_root, ["rev-list", "-n", "1", tag])


def _local_release_apps(repo_root: Path, release_ref: str) -> list[str] | None:
    if not release_ref:
        return None
    output = _run_git(
        repo_root,
        [
            "ls-tree",
            "--full-tree",
            "-d",
            "--name-only",
            f"{release_ref}:src/agilab/apps/builtin",
        ],
    )
    if output is None:
        return None
    return sorted(
        {
            line.strip()
            for line in output.splitlines()
            if line.strip().endswith("_project")
        }
    )


def _local_release_app_count(repo_root: Path, release_ref: str) -> int | None:
    apps = _local_release_apps(repo_root, release_ref)
    return len(apps) if apps is not None else None


def _github_repo_base_url(repo_root: Path) -> str | None:
    remote = _run_git(repo_root, ["remote", "get-url", "origin"])
    if not remote:
        return None
    remote = remote.strip()
    if remote.startswith("https://github.com/"):
        return remote.removesuffix(".git")
    ssh_match = re.match(r"git@github\.com:(?P<repo>[^/]+/[^/]+?)(?:\.git)?$", remote)
    if ssh_match:
        return f"https://github.com/{ssh_match.group('repo')}"
    return None


def _github_repo_name(repo_root: Path) -> str | None:
    base_url = _github_repo_base_url(repo_root)
    if not base_url:
        return None
    prefix = "https://github.com/"
    if not base_url.startswith(prefix):
        return None
    return base_url.removeprefix(prefix)


def _dataset_release_evidence(repo_root: Path, *, code_release_tag: str) -> dict[str, Any] | None:
    module_path = repo_root / "tools" / "dataset_release_assets.py"
    if not module_path.exists():
        return None
    spec = importlib.util.spec_from_file_location("agilab_dataset_release_assets", module_path)
    if not spec or not spec.loader:
        return None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    records = module.discover_dataset_records(repo_root)
    if not records:
        return None
    manifest = module.build_manifest(records, code_release_tag)
    base_url = _github_repo_base_url(repo_root)
    dataset_release_tag = str(manifest["dataset_release_tag"])
    evidence = {
        "dataset_release_tag": dataset_release_tag,
        "dataset_manifest_sha256": str(manifest["dataset_manifest_sha256"]),
        "dataset_count": int(manifest["dataset_count"]),
    }
    if base_url and _local_tag_exists(repo_root, dataset_release_tag):
        evidence["dataset_release_url"] = f"{base_url}/releases/tag/{dataset_release_tag}"
    return evidence


def _run_gh_json(args: Sequence[str]) -> Any:
    completed = subprocess.run(
        ["gh", *args],
        cwd=REPO_ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout).strip()
        raise RuntimeError(f"gh {' '.join(args)} failed: {detail}")
    try:
        return json.loads(completed.stdout or "null")
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"gh {' '.join(args)} returned invalid JSON: {exc}") from exc


def _github_json_fields() -> str:
    return ",".join(GITHUB_RUN_FIELDS)


def _normalize_github_run(row: Mapping[str, Any]) -> dict[str, str]:
    return {field: str(row.get(field, "") or "") for field in GITHUB_RUN_FIELDS}


def _github_run_id(row: Mapping[str, Any]) -> str:
    value = row.get("databaseId", "")
    return str(value or "")


def _github_run_is_success(row: Mapping[str, Any]) -> bool:
    return (
        str(row.get("status", "")) == "completed"
        and str(row.get("conclusion", "")) == "success"
        and bool(_github_run_id(row))
        and bool(row.get("url"))
    )


def _github_workflow_name_matches(expected: str, actual: str) -> bool:
    return actual in {
        expected,
        f".github/workflows/{expected}.yaml",
        f".github/workflows/{expected}.yml",
    }


def _github_created_at(value: str) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.removesuffix("Z") + "+00:00")
    except ValueError:
        return None


def _resolve_github_repo(repo_root: Path, explicit_repo: str | None) -> str:
    repo = explicit_repo or _github_repo_name(repo_root)
    if not repo:
        raise RuntimeError("unable to infer GitHub repository from origin; pass --github-repo OWNER/REPO")
    return repo


def _latest_successful_github_runs(
    *,
    repo: str,
    workflows: Sequence[str],
    branch: str | None,
    head_sha: str | None,
    limit: int,
) -> dict[str, dict[str, str]]:
    args = [
        "run",
        "list",
        "--repo",
        repo,
        "--limit",
        str(limit),
        "--json",
        _github_json_fields(),
    ]
    if branch:
        args.extend(["--branch", branch])
    rows = _run_gh_json(args)
    if not isinstance(rows, list):
        raise RuntimeError("gh run list did not return a JSON list")

    wanted = set(workflows)
    found: dict[str, dict[str, str]] = {}
    for raw_row in rows:
        if not isinstance(raw_row, Mapping):
            continue
        workflow = str(raw_row.get("workflowName", "") or "")
        if workflow not in wanted or workflow in found:
            continue
        if head_sha and str(raw_row.get("headSha", "") or "") != head_sha:
            continue
        if not _github_run_is_success(raw_row):
            continue
        found[workflow] = _normalize_github_run(raw_row)

    missing = [workflow for workflow in workflows if workflow not in found]
    if missing:
        qualifier = f" for head {head_sha}" if head_sha else ""
        raise RuntimeError(
            "missing successful GitHub workflow runs"
            f"{qualifier}: {', '.join(missing)}"
        )
    return found


def refresh_manifest_from_github(
    manifest: Mapping[str, Any],
    *,
    repo_root: Path = REPO_ROOT,
    github_repo: str | None = None,
    github_branch: str | None = DEFAULT_GITHUB_BRANCH,
    github_head_sha: str | None = None,
    workflows: Sequence[str] = DEFAULT_GITHUB_WORKFLOWS,
    run_limit: int = DEFAULT_GITHUB_RUN_LIMIT,
) -> dict[str, Any]:
    repo = _resolve_github_repo(repo_root, github_repo)
    runs = _latest_successful_github_runs(
        repo=repo,
        workflows=workflows,
        branch=github_branch,
        head_sha=github_head_sha,
        limit=run_limit,
    )

    refreshed = copy.deepcopy(dict(manifest))
    ci_runs = refreshed.get("ci_runs", [])
    if not isinstance(ci_runs, list):
        raise TypeError("ci_runs must be a list")

    managed_workflows = set(workflows)
    by_workflow: dict[str, dict[str, Any]] = {}
    normalized_runs: list[dict[str, Any]] = []
    for entry in ci_runs:
        if not isinstance(entry, Mapping):
            raise TypeError("each [[ci_runs]] entry must be a table")
        copied = dict(entry)
        workflow = str(copied.get("workflow", "") or "")
        if workflow in managed_workflows and workflow in by_workflow:
            continue
        normalized_runs.append(copied)
        if workflow and workflow not in by_workflow:
            by_workflow[workflow] = copied

    for workflow in workflows:
        run = runs[workflow]
        entry = by_workflow.get(workflow)
        if entry is None:
            entry = {
                "id": GITHUB_WORKFLOW_IDS.get(workflow, workflow),
                "label": workflow,
                "workflow": workflow,
            }
            normalized_runs.append(entry)
            by_workflow[workflow] = entry
        entry["run_id"] = _github_run_id(run)
        entry["url"] = str(run["url"])
        entry["head_sha"] = str(run["headSha"])
        entry["summary"] = GITHUB_WORKFLOW_SUMMARIES.get(
            workflow,
            "passed the public release proof workflow gate",
        )

    refreshed["ci_runs"] = normalized_runs
    if "pypi-publish" in runs:
        publication = runs["pypi-publish"]
        refreshed = refresh_publication_run(
            refreshed,
            run_id=_github_run_id(publication),
            attempt=str(publication.get("attempt", "") or ""),
            repo_root=repo_root,
            github_repo=repo,
        )
    return refreshed


def refresh_manifest_from_local(
    manifest: Mapping[str, Any],
    *,
    repo_root: Path = REPO_ROOT,
    github_release_tag: str | None = None,
    github_release_url: str | None = None,
    hf_space_commit: str | None = None,
) -> dict[str, Any]:
    refreshed = copy.deepcopy(dict(manifest))
    release = refreshed.get("release")
    if not isinstance(release, dict):
        raise TypeError("[release] must be a table")
    ui_robot = refreshed.get("ui_robot")
    if not isinstance(ui_robot, dict):
        raise TypeError("[ui_robot] must be a table")

    package_version = _load_project_version(repo_root) or str(release.get("package_version", ""))
    if package_version:
        release["package_version"] = package_version
        release["source_version_relation"] = "exact"
        publication = refreshed.get("maintenance_publication")
        if publication and _version_not_newer(str(publication["package_version"]), package_version):
            refreshed.pop("maintenance_publication")

    previous_tag = str(release.get("github_release_tag", "") or "")
    tag = github_release_tag or _latest_local_release_tag(repo_root, package_version)
    if tag:
        release["github_release_tag"] = tag
        base_url = _github_repo_base_url(repo_root)
        release["github_release_url"] = github_release_url or (
            f"{base_url}/releases/tag/{tag}" if base_url else str(release.get("github_release_url", ""))
        )
        tag_commit = _local_tag_commit(repo_root, tag)
        if tag_commit:
            release["github_release_commit"] = tag_commit
        elif tag != previous_tag:
            release.pop("github_release_commit", None)
        release_app_count = _local_release_app_count(repo_root, tag)
        if release_app_count is not None:
            ui_robot["expected_app_count"] = release_app_count
    elif github_release_url:
        release["github_release_url"] = github_release_url

    if hf_space_commit:
        release["hf_space_commit"] = hf_space_commit

    code_release_tag = str(release.get("github_release_tag", "") or tag or "dev")
    dataset_evidence = _dataset_release_evidence(repo_root, code_release_tag=code_release_tag)
    if dataset_evidence:
        release.update(dataset_evidence)

    return refreshed


def _text_contains(path: Path, expected: str) -> bool | None:
    if not path.exists():
        return None
    return expected in path.read_text(encoding="utf-8")


def _pypi_badge_version(path: Path) -> str | None:
    if not path.exists():
        return None
    text = path.read_text(encoding="utf-8")
    match = re.search(r"""aria-label=["']pypi:\s*v([^"']+)["']""", text)
    return match.group(1).strip() if match else ""


def _latest_changelog_release(text: str) -> tuple[str | None, str]:
    matches = list(re.finditer(r"(?m)^## \[([^\]]+)\][^\n]*$", text))
    if not matches:
        return None, ""
    latest = matches[0]
    section_end = matches[1].start() if len(matches) > 1 else len(text)
    return latest.group(1).strip(), text[latest.start() : section_end]


def _changelog_section_has_release_url(section: str, release_url: str) -> bool:
    return f"GitHub Release: {release_url}" in {
        line.strip() for line in section.splitlines()
    }


def _publication_binding_check(
    release: Mapping[str, Any], ci_runs: Sequence[Any]
) -> dict[str, Any]:
    rows = [
        row
        for row in ci_runs
        if isinstance(row, Mapping) and row.get("workflow") == "pypi-publish"
    ]
    commit = str(release.get("github_release_commit", "") or "")
    failures = []
    if len(rows) != 1:
        failures.append(f"expected one publication run, found {len(rows)}")
    elif not commit or rows[0].get("head_sha") != commit:
        failures.append(
            f"publication run {rows[0].get('run_id')} records {rows[0].get('head_sha')}; "
            f"expected release commit {commit or '<missing>'}"
        )
    return _check_result(
        "publication_binding",
        not failures,
        "publication run must match the declared release commit",
        evidence=[str(MANIFEST_RELATIVE_PATH)],
        details={"release_commit": commit, "failures": failures},
    )


def _publication_run_args(repo: str, run_id: str, attempt: str) -> list[str]:
    if (
        not run_id.isdecimal()
        or int(run_id) < 1
        or not attempt.isdecimal()
        or int(attempt) < 1
    ):
        raise ValueError("publication run ID and attempt must be positive integers")
    return [
        "run",
        "view",
        run_id,
        "--repo",
        repo,
        "--attempt",
        attempt,
        "--json",
        _github_json_fields() + ",jobs",
    ]


def _publication_jobs_succeeded(raw: Mapping[str, Any]) -> bool:
    jobs = raw.get("jobs", [])
    if not isinstance(jobs, list) or not jobs:
        return False
    if any(
        not isinstance(job, Mapping) or not isinstance(job.get("name"), str)
        for job in jobs
    ):
        return False
    by_name = {job["name"]: job for job in jobs}
    if len(by_name) != len(jobs):
        return False
    required = {
        "release-approval",
        "publish-release-assets",
        "pypi-provenance-evidence",
    }
    if not required.issubset(by_name):
        return False
    succeeded = {
        name
        for name, job in by_name.items()
        if job.get("status") == "completed" and job.get("conclusion") == "success"
    }
    return required.issubset(succeeded) and any(
        name == "publish-agilab" or name.startswith("publish-library-packages (")
        for name in succeeded
    )


def _maintenance_publication_check(
    publication: Mapping[str, Any],
    release: Mapping[str, Any],
    *,
    repo_root: Path,
    check_github_runs: bool,
    github_repo: str | None,
) -> dict[str, Any]:
    """Bind the maintenance notice separately from successful release proof."""
    version = str(publication["package_version"])
    tag = str(publication["github_release_tag"])
    commit = str(publication["github_release_commit"])
    url = str(publication["github_release_url"])
    base = str(release["github_release_url"]).partition("/releases/tag/")[0]
    run_id, attempt = str(publication["run_id"]), str(publication["attempt"])
    packages = publication["packages"]
    valid = (
        bool(re.fullmatch(r"\d{4}\.\d{2}\.\d{2}", version))
        and _version_is_newer(version, str(release["package_version"]))
        and bool(re.fullmatch(rf"v{re.escape(version)}(?:-[1-9]\d*)?", tag))
        and url == f"{base}/releases/tag/{tag}"
        and bool(re.fullmatch(r"[a-f0-9]{40}", commit))
        and _local_tag_commit(repo_root, tag) in (None, commit)
        and bool(re.fullmatch(r"[1-9]\d*", run_id) and re.fullmatch(r"[1-9]\d*", attempt))
        and isinstance(packages, list) and "agilab" in packages
        and all(isinstance(name, str) and re.fullmatch(r"agi[a-z0-9-]+", name) for name in packages)
        and len(packages) == len(set(packages))
        and publication["space_result"] == "failure" and publication["proof_result"] == "skipped"
    )
    if valid and check_github_runs:
        try:
            repo = _resolve_github_repo(repo_root, github_repo)
            run = _run_gh_json(_publication_run_args(repo, run_id, attempt))
            valid = (
                isinstance(run, Mapping)
                and _github_run_id(run) == run_id and str(run.get("attempt")) == attempt
                and run.get("headSha") == commit and run.get("status") == "completed"
                and run.get("conclusion") == "failure"
                and _github_workflow_name_matches("pypi-publish", str(run.get("workflowName")))
                and _publication_jobs_succeeded(run)
            )
            if valid:
                results = {job["name"]: job.get("conclusion") for job in run["jobs"]}
                libraries = {
                    name.partition("(")[2].partition(",")[0].strip()
                    for name, result in results.items()
                    if name.startswith("publish-library-packages (") and result == "success"
                }
                valid = (
                    results.get("publish-agilab") == "success"
                    and libraries == set(packages) - {"agilab"}
                    and results.get("sync-hf-space") == publication["space_result"]
                    and results.get("publish-release-proof") == publication["proof_result"]
                )
        except (RuntimeError, ValueError):
            valid = False
    return _check_result(
        "maintenance_publication", valid,
        "Maintenance publication metadata is consistent." if valid else "Maintenance publication mismatch.",
        evidence=[url], details={"github_checked": check_github_runs, "version": version},
    )


def _active_publication_is_ready(
    raw: Mapping[str, Any], *, repo: str, run_id: str, attempt: str, release_commit: str
) -> bool:
    # Only the exact proof-producing job may validate its already-finished
    # publication prerequisites while its enclosing workflow is still active.
    context = {
        "GITHUB_ACTIONS": "true",
        "GITHUB_JOB": "publish-release-proof",
        "GITHUB_REPOSITORY": repo,
        "GITHUB_RUN_ID": run_id,
        "GITHUB_RUN_ATTEMPT": attempt,
        "GITHUB_SHA": release_commit,
    }
    if any(os.environ.get(key) != value for key, value in context.items()):
        return False
    if raw.get("status") != "in_progress" or raw.get("conclusion"):
        return False
    if not _publication_jobs_succeeded(raw):
        return False
    jobs = raw["jobs"]
    by_name = {job["name"]: job for job in jobs}
    required = {
        "release-approval",
        "publish-agilab",
        "publish-release-assets",
        "pypi-provenance-evidence",
        "sync-hf-space",
    }
    if not required.issubset(by_name):
        return False
    if any(by_name[name].get("conclusion") != "success" for name in required):
        return False
    producer = by_name.get("publish-release-proof", {})
    if producer.get("status") != "in_progress":
        return False
    return all(
        job.get("status") == "completed"
        and job.get("conclusion") in {"success", "skipped"}
        for name, job in by_name.items()
        if name != "publish-release-proof"
    ) and len(by_name) == len(jobs)


def _publication_run_failures(
    raw: Mapping[str, Any], *, repo: str, run_id: str, attempt: str, release_commit: str
) -> list[str]:
    failures = []
    if _github_run_id(raw) != run_id:
        failures.append("publication run ID differs from GitHub")
    if str(raw.get("attempt", "")) != attempt:
        failures.append("publication attempt differs from GitHub")
    if not _github_workflow_name_matches(
        "pypi-publish", str(raw.get("workflowName", ""))
    ):
        failures.append("publication workflow is not pypi-publish")
    if not release_commit or raw.get("headSha") != release_commit:
        failures.append("publication run does not match the release commit")
    expected_url = f"https://github.com/{repo}/actions/runs/{run_id}"
    if str(raw.get("url", "")) not in {
        expected_url,
        f"{expected_url}/attempts/{attempt}",
    }:
        failures.append("publication URL does not match the repository and run")
    if not _publication_jobs_succeeded(raw):
        failures.append("publication jobs are missing, skipped, or unsuccessful")
    if not _github_run_is_success(raw) and not _active_publication_is_ready(
        raw, repo=repo, run_id=run_id, attempt=attempt, release_commit=release_commit
    ):
        failures.append(
            "publication workflow is not successful; active producer prerequisites are not complete"
        )
    return failures


def refresh_publication_run(
    manifest: Mapping[str, Any],
    *,
    run_id: str,
    attempt: str,
    repo_root: Path = REPO_ROOT,
    github_repo: str | None = None,
) -> dict[str, Any]:
    repo = _resolve_github_repo(repo_root, github_repo)
    raw = _run_gh_json(_publication_run_args(repo, run_id, attempt))
    if not isinstance(raw, Mapping):
        raise ValueError("publication run lookup did not return an object")
    release_commit = str(
        _required_table("release", manifest).get("github_release_commit", "") or ""
    )
    failures = _publication_run_failures(
        raw, repo=repo, run_id=run_id, attempt=attempt, release_commit=release_commit
    )
    if failures:
        raise ValueError("; ".join(failures))
    refreshed = copy.deepcopy(dict(manifest))
    ci_runs = _required_list("ci_runs", refreshed)
    rows = [
        row
        for row in ci_runs
        if isinstance(row, dict) and row.get("workflow") == "pypi-publish"
    ]
    if len(rows) > 1:
        raise ValueError("publication evidence contains duplicate pypi-publish rows")
    row = (
        rows[0]
        if rows
        else {"id": "pypi-publish", "label": "PyPI publish", "workflow": "pypi-publish"}
    )
    if not rows:
        ci_runs.append(row)
    row.update(
        run_id=run_id,
        attempt=attempt,
        head_sha=release_commit,
        url=f"https://github.com/{repo}/actions/runs/{run_id}/attempts/{attempt}",
        summary="publication workflow for the recorded release commit; see the linked attempt for its final result",
    )
    return refreshed


def _ci_run_urls_are_consistent(ci_runs: Sequence[Any]) -> bool:
    for run in ci_runs:
        if not isinstance(run, Mapping):
            return False
        run_id = str(run.get("run_id", ""))
        url = str(run.get("url", ""))
        head_sha = str(run.get("head_sha", ""))
        attempt = str(run.get("attempt", "") or "")
        suffix = f"/actions/runs/{run_id}" + (f"/attempts/{attempt}" if attempt else "")
        if (
            not run_id
            or not url.endswith(suffix)
            or (attempt and (not attempt.isdecimal() or int(attempt) < 1))
            or re.fullmatch(r"[0-9a-f]{40}", head_sha) is None
        ):
            return False
    return True


def _github_ci_runs_check(
    ci_runs: Sequence[Any],
    *,
    repo_root: Path,
    github_repo: str | None,
    max_age_days: int,
    now: datetime | None = None,
    release_commit: str | None = None,
) -> dict[str, Any]:
    checked_at = now or datetime.now(UTC)
    try:
        repo = _resolve_github_repo(repo_root, github_repo)
    except RuntimeError as exc:
        return _check_result(
            "github_ci_runs",
            False,
            "manifest CI runs could not be checked against GitHub",
            evidence=[],
            details={"error": str(exc)},
        )

    details: list[dict[str, Any]] = []
    failures: list[str] = []
    active_producer = False
    for run in ci_runs:
        if not isinstance(run, Mapping):
            failures.append("malformed ci_runs entry")
            continue
        run_id = str(run.get("run_id", "") or "")
        workflow = str(run.get("workflow", "") or "")
        if not run_id:
            failures.append(f"{workflow or '<unknown>'}: missing run_id")
            continue
        attempt = str(run.get("attempt", "") or "")
        try:
            args = (
                _publication_run_args(repo, run_id, attempt)
                if workflow == "pypi-publish" and attempt
                else [
                    "run",
                    "view",
                    run_id,
                    "--repo",
                    repo,
                    "--json",
                    _github_json_fields(),
                ]
            )
            raw = _run_gh_json(args)
        except (RuntimeError, ValueError) as exc:
            failures.append(f"{workflow or run_id}: {exc}")
            continue
        if not isinstance(raw, Mapping):
            failures.append(
                f"{workflow or run_id}: gh run view did not return an object"
            )
            continue

        github_run = _normalize_github_run(raw)
        github_workflow = github_run["workflowName"]
        created_at = _github_created_at(github_run["createdAt"])
        age_days = None
        if created_at is not None:
            age_days = max((checked_at - created_at).total_seconds() / 86400, 0.0)
        run_failures: list[str] = []
        if not _github_workflow_name_matches(workflow, github_workflow):
            run_failures.append(
                f"workflow mismatch: expected {workflow}, got {github_workflow}"
            )
        if workflow == "pypi-publish" and attempt and release_commit is not None:
            run_failures.extend(
                _publication_run_failures(
                    raw,
                    repo=repo,
                    run_id=run_id,
                    attempt=attempt,
                    release_commit=release_commit,
                )
            )
            if not run_failures and raw.get("status") == "in_progress":
                active_producer = True
        elif not _github_run_is_success(raw):
            run_failures.append(
                "run is not successful: "
                f"status={github_run['status']} conclusion={github_run['conclusion']}"
            )
        if workflow == "pypi-publish" and release_commit is not None:
            if not release_commit or github_run["headSha"] != release_commit:
                run_failures.append(
                    "publication run differs from the declared release commit"
                )
        if _github_run_id(raw) != run_id:
            run_failures.append("manifest run ID differs from GitHub")
        expected_url = str(run.get("url", "") or "")
        if expected_url and github_run["url"] and expected_url != github_run["url"]:
            run_failures.append("manifest URL differs from GitHub run URL")
        expected_head_sha = str(run.get("head_sha", "") or "")
        if not expected_head_sha:
            run_failures.append("manifest head_sha is missing")
        elif github_run["headSha"] != expected_head_sha:
            run_failures.append("manifest head_sha differs from GitHub run head SHA")
        if age_days is None:
            run_failures.append("run createdAt timestamp is missing or invalid")
        elif age_days > max_age_days:
            run_failures.append(
                f"run is stale: {age_days:.1f} days old > {max_age_days}"
            )

        details.append(
            {
                "workflow": workflow,
                "run_id": run_id,
                "github_workflow": github_workflow,
                "status": github_run["status"],
                "conclusion": github_run["conclusion"],
                "head_sha": github_run["headSha"],
                "expected_head_sha": expected_head_sha,
                "created_at": github_run["createdAt"],
                "age_days": age_days,
                "url": github_run["url"],
                "failures": run_failures,
            }
        )
        failures.extend(f"{workflow or run_id}: {failure}" for failure in run_failures)

    return _check_result(
        "github_ci_runs",
        not failures,
        (
            (
                "publication prerequisites succeeded; producer workflow is still in progress"
                if active_producer
                else "manifest CI runs exist on GitHub, succeeded, and are fresh"
            )
            if not failures
            else "manifest CI runs are missing, failed, or stale on GitHub"
        ),
        evidence=[str(MANIFEST_RELATIVE_PATH)],
        details={
            "repo": repo,
            "max_age_days": max_age_days,
            "producer_workflow_in_progress": active_producer,
            "checked_at": checked_at.isoformat(),
            "runs": details,
            "failures": failures,
        },
    )


def _load_ui_robot_evidence_module() -> Any:
    module_path = REPO_ROOT / "tools" / "ui_robot_evidence.py"
    spec = importlib.util.spec_from_file_location("ui_robot_evidence_for_release_proof", module_path)
    if not spec or not spec.loader:
        raise RuntimeError(f"unable to load UI robot evidence tool: {module_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _ui_robot_evidence_check(
    evidence_path: Path,
    *,
    release: Mapping[str, Any],
    ui_robot: Mapping[str, Any],
    repo_root: Path,
    github_repo: str | None,
    check_github_runs: bool,
) -> dict[str, Any]:
    try:
        ui_robot_evidence = _load_ui_robot_evidence_module()
        evidence = ui_robot_evidence.load_evidence(evidence_path)
        validation_checks = ui_robot_evidence.validate_evidence(evidence)
    except Exception as exc:
        return _check_result(
            "ui_robot_evidence",
            False,
            "UI robot release evidence is missing or malformed",
            evidence=[str(evidence_path)],
            details={"error": str(exc)},
        )

    source = evidence.get("source") if isinstance(evidence.get("source"), Mapping) else {}
    result = evidence.get("result") if isinstance(evidence.get("result"), Mapping) else {}
    failures = [
        f"{check['id']}: {check['summary']}"
        for check in validation_checks
        if check.get("status") != "pass"
    ]
    mode = str(ui_robot.get("mode", "") or "").strip()
    expected_release_commit = str(
        release.get("github_release_commit", "") or ""
    ).strip()
    expected_app_count = ui_robot.get("expected_app_count")
    evidence_head_sha = str(source.get("head_sha", "") or "").strip()
    evidence_app_count = result.get("app_count")
    raw_evidence_apps = result.get("apps")
    evidence_apps = (
        list(raw_evidence_apps)
        if isinstance(raw_evidence_apps, list)
        and raw_evidence_apps == sorted(
            {
                app.strip()
                for app in raw_evidence_apps
                if isinstance(app, str) and app.strip()
            }
        )
        else None
    )
    release_ref = str(release.get("github_release_tag", "") or "").strip()
    local_release_apps = _local_release_apps(repo_root, release_ref)
    exact_app_inventory_matches = (
        local_release_apps is not None and evidence_apps == local_release_apps
    )
    if mode not in UI_ROBOT_EVIDENCE_MODES:
        failures.append(
            "manifest: ui_robot.mode must be one of "
            + ", ".join(sorted(UI_ROBOT_EVIDENCE_MODES))
        )
    if type(expected_app_count) is not int or expected_app_count < 0:
        failures.append(
            "manifest: ui_robot.expected_app_count must be a non-negative integer"
        )
    represented_release = (
        mode == "release"
        and bool(expected_release_commit)
        and evidence_head_sha == expected_release_commit
        and evidence_app_count == expected_app_count
        and exact_app_inventory_matches
    )
    if mode == "release":
        if not expected_release_commit:
            failures.append(
                "release: github_release_commit is required for release-bound UI evidence"
            )
        elif evidence_head_sha != expected_release_commit:
            failures.append(
                "release: UI evidence head SHA does not match github_release_commit"
            )
        if evidence_app_count != expected_app_count:
            failures.append(
                "release: UI evidence app_count does not match ui_robot.expected_app_count"
            )
        if local_release_apps is None:
            failures.append(
                "release: exact app inventory is unavailable from the local release tag tree"
            )
        elif evidence_apps is None:
            failures.append(
                "release: UI evidence does not record a sorted, unique exact app inventory"
            )
        elif evidence_apps != local_release_apps:
            failures.append(
                "release: UI evidence apps do not match the release tag inventory"
            )
    github_run: dict[str, Any] | None = None
    if check_github_runs:
        try:
            repo = _resolve_github_repo(repo_root, github_repo)
            run_id = str(source.get("run_id", "") or "")
            raw = _run_gh_json(
                [
                    "run",
                    "view",
                    run_id,
                    "--repo",
                    repo,
                    "--json",
                    _github_json_fields(),
                ]
            )
            if not isinstance(raw, Mapping):
                raise RuntimeError("gh run view did not return an object")
            github_run = _normalize_github_run(raw)
            if github_run["workflowName"] != ui_robot_evidence.WORKFLOW_NAME:
                failures.append(
                    "github: workflow mismatch: "
                    f"expected {ui_robot_evidence.WORKFLOW_NAME}, got {github_run['workflowName']}"
                )
            if not _github_run_is_success(raw):
                failures.append(
                    "github: run is not successful: "
                    f"status={github_run['status']} conclusion={github_run['conclusion']}"
                )
            if source.get("run_url") and github_run["url"] and source.get("run_url") != github_run["url"]:
                failures.append("github: evidence run URL differs from GitHub run URL")
            if source.get("head_sha") and github_run["headSha"] and source.get("head_sha") != github_run["headSha"]:
                failures.append("github: evidence head SHA differs from GitHub run head SHA")
        except Exception as exc:
            failures.append(f"github: {exc}")

    if failures:
        summary = "UI robot matrix evidence is missing, failed, or inconsistent"
    elif mode == "historical":
        summary = "UI robot historical baseline is healthy but is not proof for the current release"
    else:
        summary = "UI robot evidence is bound to the release commit and expected app inventory"
    return _check_result(
        "ui_robot_evidence",
        not failures,
        summary,
        evidence=[
            str(evidence_path.relative_to(repo_root))
            if evidence_path.is_relative_to(repo_root)
            else str(evidence_path)
        ],
        details={
            "run_id": source.get("run_id", ""),
            "run_url": source.get("run_url", ""),
            "head_sha": source.get("head_sha", ""),
            "app_count": result.get("app_count", 0),
            "apps": evidence_apps,
            "mode": mode,
            "expected_release_commit": expected_release_commit,
            "expected_app_count": expected_app_count,
            "local_release_apps": local_release_apps,
            "exact_app_inventory_matches": exact_app_inventory_matches,
            "represents_release": represented_release,
            "page_count": result.get("page_count", 0),
            "widget_count": result.get("widget_count", 0),
            "interacted_count": result.get("interacted_count", 0),
            "probed_count": result.get("probed_count", 0),
            "failed_count": result.get("failed_count", 0),
            "validation_checks": validation_checks,
            "github_run": github_run,
            "failures": failures,
        },
    )


LOCAL_WORKFLOW_PROFILES = {
    "repo-guardrails": {
        "local-guardrails",
        "guardrails-extended",
        "base-python-compat",
        "public-install",
    },
    "docs-source-guard": {"docs-guard"},
    "coverage": {"agi-env", "agi-core-combined", "agi-gui", "agi-web", "badges"},
}


def _local_validation_checks(
    paths: Sequence[Path],
    *,
    repo_root: Path,
) -> tuple[list[dict[str, Any]], set[str]]:
    from tools.testing.local_validation_receipt import verify_receipt

    checks: list[dict[str, Any]] = []
    observed: set[str] = set()
    passed: set[str] = set()
    for path in paths:
        receipt = verify_receipt(path, root=repo_root)
        profiles = set(receipt.get("profiles", {}))
        observed.update(profiles)
        if receipt["status"] == "passed":
            passed.update(profiles)
        checks.append(
            _check_result(
                "local_validation_receipt",
                receipt["status"] == "passed",
                "Local source/input/verifier/runtime binding: " + receipt["status"],
                evidence=[str(path)],
                details=receipt,
            )
        )
    # Composite profiles have exactly these declared command contracts.
    for profiles in (observed, passed):
        if "local" in profiles:
            profiles.update(("local-guardrails", "docs-guard"))
        if "docs" in profiles:
            profiles.add("docs-guard")
        if "coverage" in profiles:
            profiles.update(LOCAL_WORKFLOW_PROFILES["coverage"])
    replaced = set()
    for workflow, required in LOCAL_WORKFLOW_PROFILES.items():
        if not observed.intersection(required):
            continue
        missing = sorted(required - passed)
        checks.append(
            _check_result(
                "local_" + workflow,
                not missing,
                (
                    "Verified local portable validation; hosted platform/service qualification remains separate."
                    if not missing
                    else "Missing or unsuccessful local profiles: " + ", ".join(missing)
                ),
                evidence=[str(path) for path in paths],
                details={
                    "required_profiles": sorted(required),
                    "missing_profiles": missing,
                    "scope": "recorded source and host only",
                    "publication": False,
                },
            )
        )
        if not missing:
            replaced.add(workflow)
    return checks, replaced


def build_report(
    *,
    manifest_path: Path,
    output_path: Path,
    repo_root: Path = REPO_ROOT,
    check_github_runs: bool = False,
    github_repo: str | None = None,
    github_max_age_days: int = DEFAULT_GITHUB_MAX_AGE_DAYS,
    local_validation_receipts: Sequence[Path] = (),
) -> dict[str, Any]:
    manifest = load_manifest(manifest_path)
    rendered = render_release_proof(
        manifest,
        ui_robot_evidence_path=manifest_path.parent / UI_ROBOT_EVIDENCE_RELATIVE_PATH.name,
    )
    release = _required_table("release", manifest)
    ui_robot = _required_table("ui_robot", manifest)
    ci_runs = _required_list("ci_runs", manifest)
    package_version = str(release["package_version"])
    github_release_url = str(release["github_release_url"])
    github_release_tag = str(release["github_release_tag"])
    github_release_commit = str(release.get("github_release_commit", "") or "").strip()
    dataset_release_tag = str(release.get("dataset_release_tag", "") or "")
    dataset_release_url = str(release.get("dataset_release_url", "") or "")
    dataset_manifest_sha256 = str(release.get("dataset_manifest_sha256", "") or "")
    dataset_count = release.get("dataset_count")
    checks: list[dict[str, Any]] = []

    checks.append(_publication_binding_check(release, ci_runs))

    project_version = _load_project_version(repo_root)
    version_matches, version_summary, version_details = _source_version_check(
        release,
        project_version,
    )
    checks.append(
        _check_result(
            "pyproject_version",
            version_matches,
            version_summary,
            evidence=["pyproject.toml", str(manifest_path)],
            details=version_details,
        )
    )
    expected_release_url_suffix = f"/releases/tag/{github_release_tag}"
    checks.append(
        _check_result(
            "github_release_url",
            github_release_url.rstrip("/").endswith(expected_release_url_suffix),
            "manifest GitHub release URL ends with the exact release tag",
            evidence=[str(manifest_path)],
            details={"tag": github_release_tag, "url": github_release_url},
        )
    )
    local_release_commit = _local_tag_commit(repo_root, github_release_tag)
    release_commit_matches = bool(github_release_commit) and (
        local_release_commit is None or local_release_commit == github_release_commit
    )
    if not github_release_commit:
        release_commit_summary = "manifest does not record the release commit"
    elif local_release_commit is None:
        release_commit_summary = "manifest records the release commit; local tag is unavailable"
    elif release_commit_matches:
        release_commit_summary = "manifest release commit matches the local tag"
    else:
        release_commit_summary = "manifest release commit differs from the local tag"
    checks.append(
        _check_result(
            "github_release_commit",
            release_commit_matches,
            release_commit_summary,
            evidence=[str(manifest_path), github_release_tag],
            details={
                "manifest_commit": github_release_commit,
                "local_tag_commit": local_release_commit,
            },
        )
    )
    expected_app_count = ui_robot.get("expected_app_count")
    local_release_app_count = _local_release_app_count(repo_root, github_release_tag)
    release_app_count_matches = (
        type(expected_app_count) is int
        and expected_app_count >= 0
        and (
            local_release_app_count is None
            or local_release_app_count == expected_app_count
        )
    )
    if type(expected_app_count) is not int or expected_app_count < 0:
        release_app_count_summary = "manifest release app count is missing or invalid"
    elif local_release_app_count is None:
        release_app_count_summary = (
            "manifest records the release app count; local tag tree is unavailable"
        )
    elif release_app_count_matches:
        release_app_count_summary = "manifest app count matches the release tag inventory"
    else:
        release_app_count_summary = "manifest app count differs from the release tag inventory"
    checks.append(
        _check_result(
            "release_app_inventory",
            release_app_count_matches,
            release_app_count_summary,
            evidence=[str(manifest_path), github_release_tag],
            details={
                "expected_app_count": expected_app_count,
                "local_release_app_count": local_release_app_count,
            },
        )
    )
    if dataset_release_url:
        checks.append(
            _check_result(
                "dataset_release_url",
                bool(dataset_release_tag) and dataset_release_tag in dataset_release_url,
                "manifest dataset release URL contains the dataset release tag",
                evidence=[str(manifest_path)],
                details={"tag": dataset_release_tag, "url": dataset_release_url},
            )
        )
    if dataset_manifest_sha256 or dataset_count is not None:
        checks.append(
            _check_result(
                "dataset_manifest",
                bool(dataset_manifest_sha256) and isinstance(dataset_count, int) and dataset_count >= 0,
                "manifest records dataset content evidence without requiring a public archive link",
                evidence=[str(manifest_path)],
                details={
                    "dataset_manifest_sha256": dataset_manifest_sha256,
                    "dataset_count": dataset_count,
                    "dataset_release_tag": dataset_release_tag,
                    "dataset_release_url": dataset_release_url,
                },
            )
        )
    published = release
    if "maintenance_publication" in manifest:
        published = _required_table("maintenance_publication", manifest)
        checks.append(_maintenance_publication_check(
            published, release, repo_root=repo_root,
            check_github_runs=check_github_runs, github_repo=github_repo,
        ))
    published_version = str(published["package_version"])
    badge_path = repo_root / "badges" / "pypi-version-agilab.svg"
    badge_version = _pypi_badge_version(badge_path)
    badge_matches = badge_path.exists() and badge_version == published_version
    if not badge_path.exists():
        badge_summary = "PyPI badge is missing"
    elif not badge_version:
        badge_summary = "PyPI badge does not expose a version in its aria-label"
    elif badge_matches:
        badge_summary = "PyPI badge exactly matches manifest package version"
    else:
        badge_summary = "PyPI badge version differs from the manifest"
    checks.append(
        _check_result(
            "pypi_badge_version",
            badge_matches,
            badge_summary,
            evidence=[
                str(badge_path.relative_to(repo_root))
                if badge_path.exists()
                else str(badge_path)
            ],
            details={
                "badge_version": badge_version,
                "manifest_version": published_version,
            },
        )
    )
    changelog = repo_root / "CHANGELOG.md"
    changelog_text = changelog.read_text(encoding="utf-8") if changelog.exists() else ""
    latest_changelog_version, latest_changelog_section = _latest_changelog_release(
        changelog_text
    )
    changelog_release_url_matches = _changelog_section_has_release_url(
        latest_changelog_section,
        str(published['github_release_url']),
    )
    changelog_matches = changelog.exists() and (
        latest_changelog_version == published_version
        and changelog_release_url_matches
    )
    changelog_summary = (
        "CHANGELOG latest release entry exactly matches the manifest"
        if changelog_matches
        else "CHANGELOG latest release entry is missing or differs from the manifest"
    )
    checks.append(
        _check_result(
            "changelog_release",
            changelog_matches,
            changelog_summary,
            evidence=["CHANGELOG.md", str(manifest_path)],
            details={
                "latest_changelog_version": latest_changelog_version,
                "manifest_version": published_version,
                "release_url_in_latest_section": changelog_release_url_matches,
            },
        )
    )
    readme = repo_root / "README.md"
    readme_contains = _text_contains(readme, "https://thalesgroup.github.io/agilab/release-proof.html")
    checks.append(
        _check_result(
            "readme_release_proof_link",
            readme_contains is not False,
            (
                "README links to the public release proof page"
                if readme_contains is not None
                else "README not present; skipped README link cross-check"
            ),
            evidence=["README.md"],
        )
    )
    checks.append(
        _check_result(
            "ci_run_urls",
            _ci_run_urls_are_consistent(ci_runs),
            "CI run URLs match their run IDs and record exact commit identities",
            evidence=[str(manifest_path)],
        )
    )
    checks.append(
        _ui_robot_evidence_check(
            manifest_path.parent / UI_ROBOT_EVIDENCE_RELATIVE_PATH.name,
            release=release,
            ui_robot=ui_robot,
            repo_root=repo_root,
            github_repo=github_repo,
            check_github_runs=check_github_runs,
        )
    )
    local_checks, local_workflows = _local_validation_checks(
        local_validation_receipts, repo_root=repo_root
    )
    checks.extend(local_checks)
    github_runs = [run for run in ci_runs if run.get("workflow") not in local_workflows]
    if check_github_runs:
        checks.append(
            _github_ci_runs_check(
                github_runs,
                repo_root=repo_root,
                github_repo=github_repo,
                max_age_days=github_max_age_days,
                release_commit=github_release_commit,
            )
        )
    output_matches = output_path.exists() and output_path.read_text(encoding="utf-8") == rendered
    checks.append(
        _check_result(
            "rendered_page",
            output_matches,
            "release-proof.rst matches the rendered manifest output",
            evidence=[str(manifest_path), str(output_path)],
        )
    )

    failed = [check for check in checks if check["status"] != "pass"]
    return {
        "report": "AGILAB release proof report",
        "maintenance_publication": manifest.get("maintenance_publication"),
        "schema": SCHEMA,
        "status": "pass" if not failed else "fail",
        "manifest": str(manifest_path),
        "output": str(output_path),
        "release": {
            "package_name": str(release["package_name"]),
            "package_version": package_version,
            "github_release_tag": github_release_tag,
            "github_release_url": github_release_url,
            "github_release_commit": github_release_commit,
            "source_version_relation": str(
                release.get("source_version_relation", "") or ""
            ),
            "expected_app_count": expected_app_count,
            "dataset_release_tag": dataset_release_tag,
            "dataset_release_url": dataset_release_url,
            "hf_space_url": str(release["hf_space_url"]),
            "hf_space_commit": str(release["hf_space_commit"]),
        },
        "summary": {
            "check_count": len(checks),
            "passed": len(checks) - len(failed),
            "failed": len(failed),
        },
        "checks": checks,
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--docs-source",
        type=Path,
        default=DEFAULT_DOCS_SOURCE,
        help="Docs source root containing data/release_proof.toml.",
    )
    parser.add_argument(
        "--data", type=Path, default=None, help="Override manifest path."
    )
    parser.add_argument(
        "--output", type=Path, default=None, help="Override RST output path."
    )
    parser.add_argument(
        "--local-validation-receipt",
        type=Path,
        action="append",
        default=[],
        help="Verify source-bound local parity evidence for portable checks. Repeat for separate profiles. Missing/failed/skipped profiles fail; Pages and publication still require GitHub evidence.",
    )
    parser.add_argument(
        "--refresh-from-local",
        action="store_true",
        help=(
            "Update the manifest from local release evidence: pyproject.toml, the matching "
            "local git release tag, and the GitHub origin URL."
        ),
    )
    parser.add_argument(
        "--refresh-from-github",
        action="store_true",
        help=(
            "Update [[ci_runs]] from the latest successful GitHub Actions runs for the "
            "selected workflows."
        ),
    )
    parser.add_argument("--github-release-tag", default=None, help="Override refreshed GitHub release tag.")
    parser.add_argument("--github-release-url", default=None, help="Override refreshed GitHub release URL.")
    parser.add_argument("--hf-space-commit", default=None, help="Override refreshed Hugging Face Space commit.")
    parser.add_argument(
        "--github-repo",
        default=None,
        help="GitHub repository for run evidence as OWNER/REPO. Defaults to origin.",
    )
    parser.add_argument(
        "--github-branch",
        default=DEFAULT_GITHUB_BRANCH,
        help="Branch used when refreshing GitHub run evidence. Use an empty value to disable branch filtering.",
    )
    parser.add_argument(
        "--github-head-sha",
        default=None,
        help="Optional commit SHA that refreshed GitHub run evidence must match.",
    )
    parser.add_argument(
        "--github-workflow",
        action="append",
        dest="github_workflows",
        default=None,
        help=(
            "Workflow display name to refresh from GitHub. May be repeated. "
            "Defaults to repo-guardrails, docs-source-guard, docs-publish, and coverage."
        ),
    )
    parser.add_argument(
        "--github-run-limit",
        type=int,
        default=DEFAULT_GITHUB_RUN_LIMIT,
        help="Maximum GitHub Actions runs to inspect when refreshing run evidence.",
    )
    parser.add_argument(
        "--github-max-age-days",
        type=int,
        default=DEFAULT_GITHUB_MAX_AGE_DAYS,
        help="Maximum allowed age for CI runs when --check-github-runs is used.",
    )
    parser.add_argument(
        "--check-github-runs",
        action="store_true",
        help="Fail if manifest CI run IDs are missing, failed, mismatched, or stale on GitHub.",
    )
    parser.add_argument(
        "--publication-run-id",
        default=None,
        help="Bind the PyPI evidence to this exact publication run (requires --publication-run-attempt).",
    )
    parser.add_argument(
        "--publication-run-attempt",
        default=None,
        help="Exact publication workflow attempt.",
    )
    parser.add_argument("--render", action="store_true", help="Write the rendered RST page.")
    parser.add_argument("--check", action="store_true", help="Fail if manifest checks or rendered page drift.")
    parser.add_argument("--compact", action="store_true", help="Emit compact JSON.")
    parser.add_argument("--quiet", action="store_true", help="Suppress JSON output.")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(list(argv) if argv is not None else None)
    docs_source = args.docs_source
    manifest_path = args.data or docs_source / MANIFEST_RELATIVE_PATH
    output_path = args.output or docs_source / OUTPUT_RELATIVE_PATH

    manifest = load_manifest(manifest_path)
    if args.refresh_from_local:
        manifest = refresh_manifest_from_local(
            manifest,
            repo_root=REPO_ROOT,
            github_release_tag=args.github_release_tag,
            github_release_url=args.github_release_url,
            hf_space_commit=args.hf_space_commit,
        )
    if args.refresh_from_github:
        local_checks, local_workflows = _local_validation_checks(
            args.local_validation_receipt, repo_root=REPO_ROOT
        )
        if any(check["status"] != "pass" for check in local_checks):
            raise ValueError(
                "Local validation evidence is missing, failed, skipped or stale; manifest refresh refused."
            )
        manifest = refresh_manifest_from_github(
            manifest,
            repo_root=REPO_ROOT,
            github_repo=args.github_repo,
            github_branch=args.github_branch or None,
            github_head_sha=args.github_head_sha,
            workflows=tuple(
                workflow
                for workflow in (args.github_workflows or DEFAULT_GITHUB_WORKFLOWS)
                if workflow not in local_workflows
            ),
            run_limit=args.github_run_limit,
        )
    publication_run_id = args.publication_run_id
    publication_attempt = args.publication_run_attempt
    # An old release attempt reuses its original YAML but imports the current
    # tool from main. Its explicit Actions job identity supports that recovery.
    if (
        not publication_run_id
        and not publication_attempt
        and args.refresh_from_local
        and args.check_github_runs
        and os.environ.get("GITHUB_ACTIONS") == "true"
        and os.environ.get("GITHUB_JOB") == "publish-release-proof"
    ):
        publication_run_id = os.environ.get("GITHUB_RUN_ID")
        publication_attempt = os.environ.get("GITHUB_RUN_ATTEMPT")
        if not publication_run_id or not publication_attempt:
            raise ValueError(
                "publication producer context is missing its run ID or attempt"
            )
    if publication_run_id or publication_attempt:
        if not publication_run_id or not publication_attempt:
            raise ValueError("publication run ID and attempt must be provided together")
        manifest = refresh_publication_run(
            manifest,
            run_id=publication_run_id,
            attempt=publication_attempt,
            repo_root=REPO_ROOT,
            github_repo=args.github_repo,
        )
    if args.refresh_from_local or args.refresh_from_github or publication_run_id:
        write_manifest(manifest_path, manifest)

    rendered = render_release_proof(
        manifest,
        ui_robot_evidence_path=manifest_path.parent / UI_ROBOT_EVIDENCE_RELATIVE_PATH.name,
    )
    if args.render:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(rendered, encoding="utf-8")

    report = build_report(
        manifest_path=manifest_path,
        output_path=output_path,
        repo_root=REPO_ROOT,
        check_github_runs=args.check_github_runs,
        github_repo=args.github_repo,
        github_max_age_days=args.github_max_age_days,
        local_validation_receipts=args.local_validation_receipt,
    )
    if not args.quiet:
        if args.compact:
            print(json.dumps(report, sort_keys=True, separators=(",", ":")))
        else:
            print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if (not args.check or report["status"] == "pass") else 1


if __name__ == "__main__":
    raise SystemExit(main())
