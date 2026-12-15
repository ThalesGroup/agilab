"""The publisher must have a verified local result or run the same suites itself."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys

import pytest

from tools.release import local_preflight as local
from tools.testing import local_validation_receipt as evidence


TAG = "v2026.12.15_1-2"


@pytest.fixture
def candidate(tmp_path, monkeypatch):
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "empty.gitconfig"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    repo = tmp_path / "candidate"
    repo.mkdir()
    monkeypatch.setattr(local, "ROOT", repo)
    local.git("init", "--quiet")
    local.git("config", "user.name", "Release Test")
    local.git("config", "user.email", "test@example.invalid")
    local.git("commit", "--allow-empty", "-m", "candidate")
    return local.clean_head()


def test_ordinary_tags_keep_hosted_suites(candidate):
    for name, args in [("v2026.12.15", []), (TAG, ["-m", "Ordinary release"])]:
        local.git("tag", *args, name)
        assert not local.verified_local_tag(name, candidate)


def _signed_response(monkeypatch, commit, message):
    monkeypatch.setenv("GITHUB_REF", f"refs/tags/{TAG}")
    monkeypatch.setenv("GITHUB_REF_PROTECTED", "true")
    signature = "-----BEGIN SSH SIGNATURE-----\nfixture\n-----END SSH SIGNATURE-----\n"
    local.git("tag", "-m", message + "\n" + signature, TAG)
    oid = local.git("rev-parse", f"refs/tags/{TAG}")
    info = {
        "verification": {
            "verified": True,
            "reason": "valid",
            "payload": (local.git("cat-file", "tag", oid) + "\n").removesuffix(
                signature
            ),
            "signature": signature,
        },
        "object": {"sha": commit, "type": "commit"},
        "sha": oid,
        "tag": TAG,
    }
    original = subprocess.check_output

    def fake_github(argv, **kwargs):
        if argv == ["gh", "api", f"repos/ThalesGroup/agilab/git/ref/tags/{TAG}"]:
            return json.dumps(
                {"ref": f"refs/tags/{TAG}", "object": {"sha": info["sha"]}}
            ).encode()
        if argv[0] == "gh":
            assert argv == ["gh", "api", f"repos/ThalesGroup/agilab/git/tags/{oid}"]
            return json.dumps(info).encode()
        return original(argv, **kwargs)

    monkeypatch.setattr(subprocess, "check_output", fake_github)
    return info


def test_verified_tag_only_skips_covered_suites(candidate, monkeypatch):
    info = _signed_response(
        monkeypatch, candidate, local.declaration(candidate, "a" * 64)
    )
    assert local.verified_local_tag(TAG, candidate)
    info["verification"]["verified"] = False
    with pytest.raises(ValueError, match="verified signature"):
        local.verified_local_tag(TAG, candidate)
    info["verification"]["verified"] = True
    info["verification"]["payload"] = info["verification"]["payload"].split(
        local.MARKER
    )[0]
    with pytest.raises(ValueError):
        local.verified_local_tag(TAG, candidate)


@pytest.mark.parametrize(
    "change", ["wrong head", "incomplete", "failed", "duplicate", "bad hash"]
)
def test_invalid_declaration_stops_publication(candidate, monkeypatch, change):
    claim = local.declaration(candidate, "a" * 64)
    altered = {
        "wrong head": claim.replace(candidate, "f" * 40),
        "incomplete": claim.replace("agi-gui,", ""),
        "failed": claim.replace("passed", "failed"),
        "duplicate": claim + "\n" + claim,
        "bad hash": claim[:-1],
    }[change]
    _signed_response(monkeypatch, candidate, altered)
    with pytest.raises(ValueError, match="declaration"):
        local.verified_local_tag(TAG, candidate)


def test_dirty_source_or_existing_tag_cannot_be_signed(candidate):
    (local.ROOT / "untracked.py").touch()
    with pytest.raises(ValueError, match="clean checkout"):
        local.prepare(TAG, None)
    (local.ROOT / "untracked.py").unlink()
    local.git("tag", TAG)
    with pytest.raises(ValueError, match="already exists"):
        local.prepare(TAG, None)


def test_failed_suite_never_creates_tag(candidate, monkeypatch):
    run = subprocess.run

    def fail_suite(argv, **kwargs):
        if argv[0] == sys.executable:
            assert argv[1:3] == ["-m", "tools.workflow_parity"]
            assert argv[3:-2] == [
                part for profile in local.PROFILES for part in ("--profile", profile)
            ]
            assert argv[-2] == "--receipt" and kwargs["check"]
            raise subprocess.CalledProcessError(1, argv)
        return run(argv, **kwargs)

    monkeypatch.setattr(subprocess, "run", fail_suite)
    with pytest.raises(subprocess.CalledProcessError):
        local.prepare(TAG, None)
    assert not local.git("tag", "--list")


@pytest.mark.parametrize("state", ["passed", "failed", "missing", "stale"])
def test_only_verified_receipt_for_this_head_can_sign(candidate, monkeypatch, state):
    path = local.ROOT / ".git" / "receipt.json"
    payload = {
        "source": {"head": "f" * 40 if state == "stale" else candidate},
        "private": "do-not-export",
    }
    path.write_text(json.dumps(payload))
    sha = hashlib.sha256(path.read_bytes()).hexdigest()

    def verify(file, *, root, expected_sha256):
        assert (file, root, expected_sha256) == (path, local.ROOT, sha)
        profiles = dict.fromkeys(local.PROFILES, "passed")
        if state == "missing":
            del profiles["agi-gui"]
        return {
            "status": "failed" if state == "failed" else "passed",
            "profiles": profiles,
            "failures": ["invalid"],
        }

    monkeypatch.setattr(evidence, "verify_receipt", verify)
    original = subprocess.run
    signed = []

    def record(argv, **kwargs):
        if argv[:3] == ["git", "tag", "-s"]:
            signed.append(argv)
            return
        return original(argv, **kwargs)

    monkeypatch.setattr(subprocess, "run", record)
    if state == "passed":
        local.prepare(None, path)
        assert not signed
        local.prepare(TAG, path)
        assert signed == [
            [
                "git",
                "tag",
                "-s",
                "-m",
                f"AGILAB {TAG}\n\n{local.declaration(candidate, sha)}",
                TAG,
                candidate,
            ]
        ]
    else:
        with pytest.raises(ValueError):
            local.prepare(TAG, path)
        assert not signed


@pytest.mark.parametrize(
    "ref,protected", [("refs/heads/main", "true"), (f"refs/tags/{TAG}", "false")]
)
def test_unprotected_or_branch_dispatch_keeps_full_tests(
    candidate, monkeypatch, ref, protected
):
    _signed_response(monkeypatch, candidate, local.declaration(candidate, "a" * 64))
    monkeypatch.setenv("GITHUB_REF", ref)
    monkeypatch.setenv("GITHUB_REF_PROTECTED", protected)
    assert not local.verified_local_tag(TAG, candidate)


def test_same_commit_retag_or_unsigned_suffix_cannot_skip_tests(candidate, monkeypatch):
    info = _signed_response(
        monkeypatch, candidate, local.declaration(candidate, "a" * 64)
    )
    signature = info["verification"]["signature"]
    info["verification"]["signature"] = signature + "unsigned"
    with pytest.raises(ValueError, match="verified signature"):
        local.verified_local_tag(TAG, candidate)
    info["verification"]["signature"] = signature
    info["sha"] = "0" * 40
    with pytest.raises(ValueError, match="tag object changed"):
        local.verified_local_tag(TAG, candidate)


def test_dev_entry_point_keeps_signing_explicit(monkeypatch):
    from tools import agilab_dev

    for args, tag in [(["--check-only"], None), ([TAG], TAG)]:
        (command,) = agilab_dev.planned_commands(["release-tag", *args])
        assert command[command.index("--no-project") :] == [
            "--no-project",
            "--python",
            "3.13",
            "python",
            "-m",
            "tools.release.local_preflight",
            "prepare",
            *args,
        ]
        calls = []
        monkeypatch.setattr(local, "prepare", lambda *a: calls.append(a))
        monkeypatch.setattr(sys, "argv", ["preflight", "prepare", *args])
        local.main()
        assert calls == [(tag, None)]

    for invalid in [[], [TAG, "--check-only"]]:
        monkeypatch.setattr(sys, "argv", ["preflight", "prepare", *invalid])
        with pytest.raises(SystemExit) as exc:
            local.main()
        assert exc.value.code == 2


@pytest.mark.parametrize("source_on_path", [False, True])
def test_planning_does_not_change_the_receipt_runtime(source_on_path):
    """A fresh driver must not discover build metadata under src midway."""
    check = """
import sys
sys.path.insert(0, ".")
from types import SimpleNamespace
from tools import workflow_parity
from tools.testing.local_validation_receipt import runtime_identity

if len(sys.argv) > 1:
    sys.path.append(sys.argv[1])
before = list(sys.path)
identity = runtime_identity()
workflow_parity._profile_commands(SimpleNamespace(
    components=None, skills=None, app_path=None, worker_copy=None, polars_output_dir=None,
))
assert sys.path == before, [entry for entry in sys.path if entry not in before]
assert runtime_identity() == identity
"""
    args = [sys.executable, "-I", "-S", "-c", check]
    if source_on_path:
        args.append(str(local.ROOT / "src"))
    subprocess.run(args, cwd=local.ROOT, check=True)
