"""Exercise the local job interface, distribution checks and Pages trust boundary."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess
import sys
import zipfile

import pytest
import yaml

from tools import agilab_dev, local_actions as jobs
from tools.release import local_packages, local_pages
from tools.release.github_platform_policy import check_workflow_cost

ROOT = Path(__file__).resolve().parents[1]
PAGES = ROOT / ".github/workflows/docs-publish.yaml"


@pytest.mark.parametrize("options", [[], ["--help"], ["pypi-publish", "--help"]])
def test_local_action_help_is_visible_with_compact_logs(monkeypatch, capfd, options):
    monkeypatch.setenv("AGILAB_DEV_OUTPUT", "compact")
    monkeypatch.setattr(
        agilab_dev,
        "planned_commands",
        lambda args: [[sys.executable, "-m", "tools.local_actions", *args[1:]]],
    )
    assert agilab_dev.main(["actions", *options]) == 0
    captured = capfd.readouterr()
    assert "usage:" in captured.out
    assert ("--packages" if "pypi-publish" in options else "coverage") in captured.out
    assert "compact-output" not in captured.err


def test_verified_build_paths_and_pages_digest_survive_compact_output():
    digest = "a" * 64
    lines = [
        f"Prepared reports/agilab-pages.zip for main with SHA-256 {digest}. Nothing was uploaded.",
        "Built and checked 39 local packages in reports/dist. Nothing was uploaded.",
    ]
    summary, count, omitted = agilab_dev._summary_lines(
        "build log\n" + "\n".join(lines), max_lines=10, returncode=0
    )
    assert count == 2 and omitted == 1
    assert summary == [f"2: {lines[0]}", f"3: {lines[1]}"]


def test_replacements_are_local_and_explicit():
    assert len(set(jobs.ACTIONS)) == 14
    assert check_workflow_cost(ROOT)["status"] == "pass"
    assert agilab_dev.planned_commands(["actions", "coverage"])[0][-3:] == [
        "-m",
        "tools.local_actions",
        "coverage",
    ]
    for action in jobs.ACTIONS:
        if action == jobs.WINDOWS:
            continue
        options = {
            jobs.PENDING: ["--project-name", "agilab", "--environment", "pypi-agilab"],
            jobs.RETENTION: ["--delete-release", "agilab==1.0"],
        }.get(action, [])
        commands = jobs.plan(action, options)
        assert commands and all(
            "workflow" not in cmd and "dispatch" not in cmd for cmd in commands
        )
        if action in jobs.PACKAGES:
            assert commands == [[sys.executable, "-m", "tools.release.local_packages"]]
        elif action in (jobs.RETENTION, jobs.PENDING):
            assert "--dry-run" in commands[0]
    assert "create" not in jobs.plan(jobs.LABEL, [])[0]
    assert "create" in jobs.plan(jobs.LABEL, ["--apply"])[0]


@pytest.mark.parametrize(
    "action,options",
    [
        (jobs.PACKAGES[0], ["--upload"]),
        (jobs.PACKAGES[1], ["--repo", "pypi"]),
        (jobs.RETENTION, ["--delete-release", "agilab==1", "--confirm-delete"]),
        (jobs.PENDING, ["--project-name", "../x", "--environment", "pypi-agilab"]),
        ("coverage", ["--skip-tests"]),
    ],
)
def test_local_jobs_cannot_be_turned_into_publishers(action, options):
    with pytest.raises(SystemExit):
        jobs.plan(action, options)


def test_native_windows_qualification_cannot_be_claimed_on_another_os(monkeypatch):
    monkeypatch.setattr(jobs.platform, "system", lambda: "Darwin")
    with pytest.raises(SystemExit, match="native Windows"):
        jobs.main([jobs.WINDOWS])


def test_failure_stops_subsequent_jobs(monkeypatch):
    seen = []

    def fail(command, **kwargs):
        seen.append(command)
        return subprocess.CompletedProcess(command, 7)

    monkeypatch.setattr(jobs.subprocess, "run", fail)
    assert jobs.main(["ci"]) == 7
    assert len(seen) == 1


def test_local_package_sources_ignore_ambient_apps_and_reject_links(tmp_path):
    root, dest = tmp_path / "input", tmp_path / "output"
    root.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    (root / "tracked").write_text("current")
    subprocess.run(["git", "add", "tracked"], cwd=root, check=True)
    (root / "external-app").write_text("excluded")
    local_packages.copy_sources(root, dest)
    assert [path.name for path in dest.iterdir()] == ["tracked"]
    (root / "tracked").unlink()
    (root / "tracked").symlink_to(root / "external-app")
    with pytest.raises(ValueError, match="redirected"):
        local_packages.copy_sources(root, tmp_path / "other")


@pytest.mark.parametrize(
    "change",
    [
        "clean", "nested", "outside", "preexisting", "tracked", "staged",
        "untracked", "lookalike", "staged_inside", "head", "tag",
    ],
)
def test_tagged_local_build_accepts_only_its_own_staging(tmp_path, monkeypatch, change):
    for variable in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR"):
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "gitconfig"))
    root = tmp_path / "repo"
    root.mkdir()
    tag = "v2026.12.20"
    output = root / ("new folder/dist" if change == "nested" else "dist")
    if change == "outside":
        output = tmp_path / "dist"
    project = root / "pyproject.toml"
    project.write_text('[project]\nname = "demo"\nversion = "1.2.3"\n')

    def git(*args):
        subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)

    git("init", "-q")
    git("config", "user.name", "Test")
    git("config", "user.email", "test@example.invalid")
    git("add", "pyproject.toml")
    git("commit", "-qm", "source")
    git("tag", tag)
    if change == "preexisting":
        (root / ".agilab-build-other").write_text("unrelated")
    entry = {"package": "demo", "project": ".", "artifact_policy": "wheel-only"}
    monkeypatch.setattr(
        local_packages,
        "release_plan",
        lambda **kw: {"library_matrix": [entry], "umbrella_selected": "false"},
    )
    real_run = subprocess.run

    def fake_build(command, **kwargs):
        if command[0] != "uv":
            return real_run(command, **kwargs)
        assert change != "preexisting", "a dirty checkout must fail before building"
        target = Path(command[command.index("--out-dir") + 1])
        target.mkdir(parents=True)
        (target / "demo-1.2.3-py3-none-any.whl").write_bytes(b"wheel")
        if change in {"tracked", "staged"}:
            project.write_text("changed")
            if change == "staged":
                git("add", "pyproject.toml")
        elif change == "untracked":
            (root / "untracked").write_text("unexpected")
        elif change == "lookalike":
            sibling = target.parents[1].with_name(target.parents[1].name + "-other")
            sibling.mkdir()
            (sibling / "untracked").write_text("unexpected")
        elif change == "staged_inside":
            git("add", str(target.relative_to(root) / "demo-1.2.3-py3-none-any.whl"))
        elif change == "head":
            git("commit", "--allow-empty", "-qm", "new head")
        elif change == "tag":
            git("tag", "-d", tag)
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(local_packages.subprocess, "run", fake_build)
    monkeypatch.setattr(local_packages, "verify", lambda *args: None)
    if change in {"clean", "nested", "outside"}:
        local_packages.prepare(["demo"], output, root=root, tag=tag)
        assert (output / "demo/demo-1.2.3-py3-none-any.whl").read_bytes() == b"wheel"
    else:
        error = {"head": "source changed", "tag": "is missing"}.get(change, "clean checkout")
        with pytest.raises(ValueError, match=error):
            local_packages.prepare(["demo"], output, root=root, tag=tag)
        assert not output.exists()
    remaining = list(output.parent.glob(".agilab-build-*"))
    assert len(remaining) == (1 if change in {"preexisting", "lookalike"} else 0)


def test_distribution_verification_rejects_mixed_versions_and_records_hashes(
    tmp_path, monkeypatch
):
    (tmp_path / "pyproject.toml").write_text('[project]\nversion = "1.2.3"\n')
    output = tmp_path / "dist"
    output.mkdir()
    wheel = output / "agilab-1.2.3-py3-none-any.whl"
    wheel.write_bytes(b"wheel")
    entry = {"package": "agilab", "artifact_policy": "wheel-only"}
    checked = []
    monkeypatch.setattr(
        local_packages.subprocess,
        "run",
        lambda cmd, check: checked.append((cmd, check)),
    )
    local_packages.verify(tmp_path, output, entry)
    assert checked == [
        ([sys.executable, "-m", "twine", "check", "--strict", str(wheel)], True)
    ]
    manifest = json.loads((output / "agilab-artifact-hashes.json").read_text())
    assert (
        manifest["artifacts"][0]["sha256"]
        == hashlib.sha256(wheel.read_bytes()).hexdigest()
    )
    wheel.rename(output / "agilab-2.0-py3-none-any.whl")
    with pytest.raises(ValueError, match="Unexpected distributions"):
        local_packages.verify(tmp_path, output, entry)
    assert len(checked) == 1


def test_pages_zip_excludes_private_build_state_and_refuses_symlinks(tmp_path):
    source = tmp_path / "site"
    source.mkdir()
    (source / "index.html").write_text("public")
    (source / ".doctrees").mkdir()
    (source / ".doctrees/cache").write_text("private build paths")
    archive = tmp_path / "agilab-pages.zip"
    digest = local_pages.package_site(source, archive, "a" * 40)
    assert digest == hashlib.sha256(archive.read_bytes()).hexdigest()
    with zipfile.ZipFile(archive) as site:
        assert site.namelist() == ["index.html"]
    (source / "redirect").symlink_to(archive)
    with pytest.raises(ValueError, match="Redirected"):
        local_pages.package_site(source, archive, "a" * 40)
    assert digest == hashlib.sha256(archive.read_bytes()).hexdigest()


@pytest.mark.parametrize(
    "case", ["valid", "stale", "digest", "traversal", "invalid-id"]
)
def test_real_pages_verifier_offline(tmp_path, case):
    import os
    import shutil

    if not shutil.which("bash") or not shutil.which("shasum"):
        pytest.skip("Pages validation shell needs Bash and a SHA-256 tool")
    source = tmp_path / "source"
    source.mkdir()
    (source / "index.html").write_text("ok")
    archive = tmp_path / "fixture.zip"
    digest = local_pages.package_site(source, archive, "a" * 40)
    if case == "traversal":
        with zipfile.ZipFile(archive, "a") as out:
            out.writestr("../outside", "unsafe")
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    script = yaml.safe_load(PAGES.read_text())["jobs"]["deploy"]["steps"][0]["run"]
    # Supply the exact local bytes in place of the network request.
    prefix = "gh() { cat fixture.zip; }\n"
    if sys.platform == "darwin" or not shutil.which("sha256sum"):
        prefix += 'sha256sum() { shasum -a 256 "$@"; }\n'
    result = subprocess.run(
        ["bash", "-c", prefix + script],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        env={
            "PATH": os.environ["PATH"],
            "ASSET_ID": "bad" if case == "invalid-id" else "1",
            "GITHUB_REPOSITORY": "ThalesGroup/agilab",
            "GITHUB_SHA": ("b" if case == "stale" else "a") * 40,
            "SHA256": "0" * 64 if case == "digest" else digest,
        },
    )
    assert (result.returncode == 0) == (case == "valid"), result.stderr
    assert (tmp_path / "site/index.html").exists() == (case == "valid")
    assert not (tmp_path / "outside").exists()
