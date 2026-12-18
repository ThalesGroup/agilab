from __future__ import annotations

import importlib.util
import json
import os
import runpy
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SECURITY_CHECK_PATH = ROOT / "src" / "agilab" / "security_check.py"
SPEC = importlib.util.spec_from_file_location("agilab.security_check", SECURITY_CHECK_PATH)
assert SPEC and SPEC.loader
security_check = importlib.util.module_from_spec(SPEC)
sys.modules["agilab.security_check"] = security_check
SPEC.loader.exec_module(security_check)


def _touch_now(path: Path) -> None:
    package = {"name": "demo", "version": "1.0"}
    if path.name == "pip-audit.json":
        payload = {"dependencies": [dict(package, vulns=[])]}
    else:
        payload = {"bomFormat": "CycloneDX", "components": [package]}
    path.write_text(json.dumps(payload), encoding="utf-8")


def _init_apps_repository(
    path: Path,
    *,
    origin: str | None = None,
) -> None:
    path.mkdir(exist_ok=True)
    subprocess.run(
        ["git", "init", "-b", "main"],
        cwd=path,
        check=True,
        capture_output=True,
        text=True,
    )
    subprocess.run(["git", "config", "user.email", "test@example.invalid"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=path, check=True)
    (path / "README.md").write_text("reviewed\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=path, check=True)
    subprocess.run(
        ["git", "commit", "-m", "reviewed"],
        cwd=path,
        check=True,
        capture_output=True,
        text=True,
    )
    if origin:
        subprocess.run(["git", "remote", "add", "origin", origin], cwd=path, check=True)
    subprocess.run(
        ["git", "checkout", "--detach"],
        cwd=path,
        check=True,
        capture_output=True,
        text=True,
    )


def test_env_file_parser_path_resolution_and_secret_placeholders(tmp_path: Path):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "\n".join(
            [
                "# ignored",
                "not-an-assignment",
                "export APPS_REPOSITORY='relative-apps'",
                "=missing_key",
                "OPENAI_API_KEY=your-api-key",
                "CI_TOKEN=sk-test-placeholder",
                "REAL_PASSWORD=not-a-placeholder",
            ]
        ),
        encoding="utf-8",
    )

    values = security_check._parse_env_file(env_file)

    assert values["APPS_REPOSITORY"] == "relative-apps"
    assert "" not in values
    assert security_check._resolve_path(values["APPS_REPOSITORY"], cwd=tmp_path) == (
        tmp_path / "relative-apps"
    )
    assert security_check._looks_like_secret_value(values["OPENAI_API_KEY"]) is False
    assert security_check._looks_like_secret_value(values["CI_TOKEN"]) is False
    assert security_check._looks_like_secret_value(values["REAL_PASSWORD"]) is True


def test_git_state_supports_gitdir_files_detached_heads_and_unknown_heads(tmp_path: Path):
    worktree = tmp_path / "worktree"
    real_git_dir = tmp_path / "real-git"
    worktree.mkdir()
    real_git_dir.mkdir()
    (worktree / ".git").write_text("gitdir: ../real-git\n", encoding="utf-8")
    detached = "0123456789abcdef0123456789abcdef01234567"
    (real_git_dir / "HEAD").write_text(detached + "\n", encoding="utf-8")

    detached_state = security_check._git_head_state(worktree)

    assert detached_state["head_state"] == "detached"
    assert detached_state["commit"] == detached

    (real_git_dir / "HEAD").write_text("not-a-known-head-state\n", encoding="utf-8")

    unknown_state = security_check._git_head_state(worktree)

    assert unknown_state["head_state"] == "unknown"
    assert unknown_state["head"] == "not-a-known-head-state"


def test_defensive_parsers_handle_malformed_git_secret_and_native_config(tmp_path: Path):
    worktree = tmp_path / "worktree"
    worktree.mkdir()
    (worktree / ".git").write_text("not-a-gitdir-file\n", encoding="utf-8")

    assert security_check._resolve_git_dir(worktree) is None

    git_dir = tmp_path / "real-git"
    git_dir.mkdir()
    (worktree / ".git").write_text(f"gitdir: {git_dir}\n", encoding="utf-8")

    assert security_check._git_head_state(worktree) == {
        "is_git_checkout": True,
        "head_state": "unknown",
    }
    assert security_check._looks_like_secret_value("") is False

    native_config = tmp_path / ".agilab" / "config.toml"
    native_config.parent.mkdir()
    native_config.write_text("[server\n", encoding="utf-8")
    with pytest.raises(security_check.tomllib.TOMLDecodeError):
        security_check._native_config_address(tmp_path)

    native_config.write_text("server = 'not-a-table'\n", encoding="utf-8")
    with pytest.raises(security_check._NativeConfigSchemaError):
        security_check._native_config_address(tmp_path)


def test_apps_repository_check_reports_missing_file_nongit_and_pinned_checkout(tmp_path: Path):
    missing = security_check._check_apps_repository(
        {"APPS_REPOSITORY": "missing-apps"},
        cwd=tmp_path,
    )
    assert missing.status == "warn"
    assert "missing path" in missing.summary

    app_file = tmp_path / "apps-file"
    app_file.write_text("", encoding="utf-8")
    file_check = security_check._check_apps_repository(
        {"APPS_REPOSITORY": str(app_file)},
        cwd=tmp_path,
    )
    assert file_check.status == "warn"
    assert "not a directory" in file_check.summary

    app_dir = tmp_path / "apps"
    app_dir.mkdir()
    nongit_check = security_check._check_apps_repository(
        {"APPS_REPOSITORY": str(app_dir)},
        cwd=tmp_path,
    )
    assert nongit_check.status == "warn"
    assert "not a Git checkout" in nongit_check.summary

    _init_apps_repository(app_dir)
    pinned_check = security_check._check_apps_repository(
        {"APPS_REPOSITORY": str(app_dir)},
        cwd=tmp_path,
    )
    assert pinned_check.status == "pass"
    assert pinned_check.details["head_state"] == "detached"
    assert pinned_check.details["untrusted_content_boundary"]["source"]["kind"] == (
        "external_app_repository"
    )
    assert pinned_check.details["untrusted_content_boundary"]["trust"]["status"] == "untrusted"


def test_shared_profile_requires_apps_repository_origin_allowlist(tmp_path: Path):
    apps = tmp_path / "apps"
    origin = "https://github.com/ThalesGroup/agilab-apps"
    _init_apps_repository(apps, origin=origin)

    missing_allowlist = security_check._check_apps_repository(
        {"APPS_REPOSITORY": str(apps)},
        cwd=tmp_path,
        profile="shared",
    )
    assert missing_allowlist.status == "fail"
    assert "allowlist" in missing_allowlist.summary

    allowlisted = security_check._check_apps_repository(
        {
            "APPS_REPOSITORY": str(apps),
            "AGILAB_APPS_REPOSITORY_ALLOWLIST": origin,
        },
        cwd=tmp_path,
        profile="shared",
    )
    assert allowlisted.status == "pass"
    assert allowlisted.details["allowlist_configured"] is True

    allowlist_file = tmp_path / "allowlist.txt"
    allowlist_file.write_text(f"# comment\n{origin}; https://example.invalid/apps\n", encoding="utf-8")
    allowlisted_by_file = security_check._check_apps_repository(
        {
            "APPS_REPOSITORY": str(apps),
            "AGILAB_APPS_REPOSITORY_ALLOWLIST_FILE": str(allowlist_file),
        },
        cwd=tmp_path,
        profile="shared",
    )
    assert allowlisted_by_file.status == "pass"


def test_apps_repository_policy_is_shared_by_security_gate_and_installers() -> None:
    from agilab.security import apps_repository_policy

    assert security_check.evaluate_apps_repository_policy is apps_repository_policy.evaluate_apps_repository_policy

    bash = (Path("src/agilab/install_apps.sh")).read_text(encoding="utf-8")
    powershell = (Path("src/agilab/install_apps.ps1")).read_text(encoding="utf-8")
    policy_path = "security/apps_repository_policy.py"
    assert policy_path in bash
    assert policy_path in powershell
    assert "BASH_SOURCE[0]" in bash
    assert "$PSScriptRoot" in powershell
    assert "run --no-project --no-config python -I" in bash
    assert "run --no-project --no-config python -I" in powershell
    assert "AGILAB_APPS_POLICY_PYTHON" not in bash
    assert "AGILAB_APPS_POLICY_PYTHON" not in powershell


def test_apps_repository_policy_rejects_forged_git_metadata(tmp_path: Path) -> None:
    apps = tmp_path / "forged-apps"
    git_dir = apps / ".git"
    git_dir.mkdir(parents=True)
    origin = "https://example.invalid/reviewed-apps.git"
    (git_dir / "HEAD").write_text(
        "0123456789abcdef0123456789abcdef01234567\n",
        encoding="utf-8",
    )
    (git_dir / "config").write_text(
        f'[remote "origin"]\n    url = {origin}\n',
        encoding="utf-8",
    )

    check = security_check._check_apps_repository(
        {
            "APPS_REPOSITORY": str(apps),
            "AGILAB_APPS_REPOSITORY_ALLOWLIST": origin,
        },
        cwd=tmp_path,
        profile="shared",
    )

    assert check.status == "fail"
    assert "not a Git checkout" in check.summary
    assert check.details["git_verified"] is False


def test_shared_apps_repository_policy_rejects_dirty_detached_checkout(
    tmp_path: Path,
) -> None:
    apps = tmp_path / "apps"
    origin = "https://example.invalid/reviewed-apps.git"
    _init_apps_repository(apps, origin=origin)
    (apps / "README.md").write_text("unreviewed change\n", encoding="utf-8")

    check = security_check._check_apps_repository(
        {
            "APPS_REPOSITORY": str(apps),
            "AGILAB_APPS_REPOSITORY_ALLOWLIST": origin,
        },
        cwd=tmp_path,
        profile="shared",
    )

    assert check.status == "fail"
    assert "unreviewed working-tree content" in check.summary
    assert check.details["worktree_clean"] is False


def test_shared_apps_repository_policy_rejects_ignored_executable_content(
    tmp_path: Path,
) -> None:
    apps = tmp_path / "apps"
    origin = "https://example.invalid/reviewed-apps.git"
    _init_apps_repository(apps, origin=origin)
    (apps / ".gitignore").write_text("apps-pages/\n", encoding="utf-8")
    subprocess.run(["git", "add", ".gitignore"], cwd=apps, check=True)
    subprocess.run(
        ["git", "commit", "-m", "ignore local pages"],
        cwd=apps,
        check=True,
        capture_output=True,
        text=True,
    )
    ignored_page = apps / "apps-pages" / "unreviewed_page"
    ignored_page.mkdir(parents=True)
    (ignored_page / "page.py").write_text("raise SystemExit('unreviewed')\n", encoding="utf-8")

    check = security_check._check_apps_repository(
        {
            "APPS_REPOSITORY": str(apps),
            "AGILAB_APPS_REPOSITORY_ALLOWLIST": origin,
        },
        cwd=tmp_path,
        profile="shared",
    )

    assert check.status == "fail"
    assert "unreviewed working-tree content" in check.summary
    assert check.details["worktree_clean"] is False


def test_apps_repository_policy_ignores_git_environment_repository_redirection(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    trusted = tmp_path / "trusted"
    origin = "https://example.invalid/reviewed-apps.git"
    _init_apps_repository(trusted, origin=origin)
    untrusted = tmp_path / "not-a-repository"
    untrusted.mkdir()
    monkeypatch.setenv("GIT_DIR", str(trusted / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(trusted))

    check = security_check._check_apps_repository(
        {
            "APPS_REPOSITORY": str(untrusted),
            "AGILAB_APPS_REPOSITORY_ALLOWLIST": origin,
        },
        cwd=tmp_path,
        profile="shared",
    )

    assert check.status == "fail"
    assert "not a Git checkout" in check.summary
    assert check.details["git_verified"] is False


def test_apps_repository_policy_ignores_git_environment_origin_spoofing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    apps = tmp_path / "apps"
    _init_apps_repository(apps)
    spoofed_origin = "https://example.invalid/reviewed-apps.git"
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "remote.origin.url")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", spoofed_origin)

    check = security_check._check_apps_repository(
        {
            "APPS_REPOSITORY": str(apps),
            "AGILAB_APPS_REPOSITORY_ALLOWLIST": spoofed_origin,
        },
        cwd=tmp_path,
        profile="shared",
    )

    assert check.status == "fail"
    assert "no origin URL" in check.summary
    assert check.details["origin_url"] is None


@pytest.mark.skipif(os.name == "nt", reason="POSIX fsmonitor hook fixture")
def test_apps_repository_policy_does_not_execute_repository_fsmonitor_hook(
    tmp_path: Path,
) -> None:
    apps = tmp_path / "apps"
    origin = "https://example.invalid/reviewed-apps.git"
    _init_apps_repository(apps, origin=origin)
    sentinel = tmp_path / "FSMONITOR-EXECUTED"
    hook = tmp_path / "fsmonitor-hook"
    hook.write_text(
        f"#!/bin/sh\nprintf executed > {str(sentinel)!r}\n",
        encoding="utf-8",
    )
    hook.chmod(0o755)
    subprocess.run(
        ["git", "config", "core.fsmonitor", str(hook)],
        cwd=apps,
        check=True,
    )
    subprocess.run(
        ["git", "status", "--porcelain=v1"],
        cwd=apps,
        check=True,
        capture_output=True,
        text=True,
    )
    assert sentinel.is_file(), "fixture must prove ordinary git status executes the hook"
    sentinel.unlink()

    check = security_check._check_apps_repository(
        {
            "APPS_REPOSITORY": str(apps),
            "AGILAB_APPS_REPOSITORY_ALLOWLIST": origin,
        },
        cwd=tmp_path,
        profile="shared",
    )

    assert check.status == "pass"
    assert not sentinel.exists()


def test_shared_profile_requires_origin_url_for_pinned_apps_repository(tmp_path: Path):
    apps = tmp_path / "apps"
    _init_apps_repository(apps)

    check = security_check._check_apps_repository(
        {"APPS_REPOSITORY": str(apps)},
        cwd=tmp_path,
        profile="shared",
    )

    assert check.status == "fail"
    assert "no origin URL" in check.summary
    assert security_check._git_config_value(tmp_path / "missing", 'remote "origin"', "url") is None


@pytest.mark.parametrize(
    ("settings", "host", "status"),
    [
        ({"AGILAB_UI_ADDRESS": "0.0.0.0"}, "0.0.0.0", "fail"),
        ({"AGILAB_UI_ADDRESS": "192.0.2.12"}, "192.0.2.12", "fail"),
        ({"AGILAB_UI_HOST": "ui.example"}, "ui.example", "fail"),
        ({"AGILAB_UI_HOST": "::1"}, "::1", "pass"),
        ({"AGILAB_UI_HOST": "localhost"}, "localhost", "pass"),
        (
            {"AGILAB_UI_HOST": "127.0.0.1", "AGILAB_UI_ADDRESS": "0.0.0.0"},
            "127.0.0.1",
            "pass",
        ),
        ({"AGILAB_UI_HOST": "  ", "AGILAB_UI_ADDRESS": "0.0.0.0"}, "0.0.0.0", "fail"),
    ],
)
def test_native_ui_address_report_matches_launch_guard(
    tmp_path: Path, monkeypatch, settings, host, status
):
    from agilab.security.ui_public_bind_guard import configured_ui_host

    def unexpected_config_read(_home):
        raise AssertionError(
            "Explicit address overrides must not read native configuration"
        )

    monkeypatch.setattr(
        security_check, "_native_config_address", unexpected_config_read
    )
    check = security_check._check_ui_exposure(settings, home=tmp_path, profile="shared")

    assert configured_ui_host(settings) == host
    assert check.details["host"] == host
    assert check.status == status


@pytest.mark.parametrize("profile", security_check.PROFILES)
@pytest.mark.parametrize("env_name", ["AGILAB_UI_HOST", "AGILAB_UI_ADDRESS"])
@pytest.mark.parametrize("case", ["malformed", "unreadable"])
@pytest.mark.parametrize("host", ["127.0.0.1", "0.0.0.0"])
def test_native_ui_explicit_address_overrides_invalid_config(
    tmp_path: Path, monkeypatch, profile, env_name, case, host
):
    native = tmp_path / ".agilab/config.toml"
    native.parent.mkdir()
    native.write_text(
        "[server\n" if case == "malformed" else "[server]\naddress = '127.0.0.1'\n",
        encoding="utf-8",
    )
    original_read = Path.read_text

    def read_text(path, *args, **kwargs):
        if case == "unreadable" and path.resolve() == native.resolve():
            raise PermissionError("CONFIG_SECRET")
        return original_read(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", read_text)
    error = (
        PermissionError
        if case == "unreadable"
        else security_check.tomllib.TOMLDecodeError
    )
    with pytest.raises(error):
        security_check._native_config_address(tmp_path)

    check = security_check._check_ui_exposure(
        {env_name: host}, home=tmp_path, profile=profile
    )
    expected = (
        "pass" if host == "127.0.0.1" else "warn" if profile == "local" else "fail"
    )
    assert check.status == expected
    assert check.details["host"] == host
    assert "CONFIG_SECRET" not in json.dumps(check.as_dict())


@pytest.mark.skipif(
    os.name != "posix" or not hasattr(os, "mkfifo"),
    reason="POSIX FIFO support required",
)
@pytest.mark.parametrize("profile", security_check.PROFILES)
def test_native_ui_fifo_config_is_rejected_without_reading(
    tmp_path: Path, monkeypatch, profile
):
    native = tmp_path / ".agilab/config.toml"
    native.parent.mkdir()
    os.mkfifo(native)

    def unexpected_read_text(*_args, **_kwargs):
        raise AssertionError("Native UI FIFO must be rejected before read_text")

    monkeypatch.setattr(Path, "read_text", unexpected_read_text)
    with pytest.raises(OSError, match="Native UI configuration is not a regular file"):
        security_check._native_config_address(tmp_path)

    check = security_check._check_ui_exposure({}, home=tmp_path, profile=profile)

    assert check.status == ("warn" if profile == "local" else "fail")
    assert check.details == {
        "host": None,
        "config_path": "~/.agilab/config.toml",
        "config_status": "unreadable",
    }
    assert "unknown" in check.summary
    assert "readable regular UTF-8 TOML file" in check.remediation


@pytest.mark.skipif(os.name != "posix", reason="POSIX symlink support required")
@pytest.mark.parametrize("profile", security_check.PROFILES)
def test_native_ui_symlink_to_regular_config_is_read(tmp_path: Path, profile):
    target = tmp_path / "native-ui-config.toml"
    target.write_text("[server]\naddress = '127.0.0.1'\n", encoding="utf-8")
    native = tmp_path / ".agilab/config.toml"
    native.parent.mkdir()
    native.symlink_to(target)

    assert security_check._native_config_address(tmp_path) == "127.0.0.1"
    check = security_check._check_ui_exposure({}, home=tmp_path, profile=profile)

    assert check.status == "pass"
    assert check.details["host"] == "127.0.0.1"


@pytest.mark.parametrize("profile", security_check.PROFILES)
@pytest.mark.parametrize("address", ["", "   "])
def test_native_ui_blank_config_address_remains_exposed(
    tmp_path: Path, profile, address
):
    native = tmp_path / ".agilab/config.toml"
    native.parent.mkdir()
    native.write_text(f"[server]\naddress = '{address}'\n", encoding="utf-8")

    assert security_check._native_config_address(tmp_path) == ""
    check = security_check._check_ui_exposure({}, home=tmp_path, profile=profile)

    assert check.status == ("warn" if profile == "local" else "fail")
    assert check.details == {
        "host": "0.0.0.0",
        "public_bind_ok": False,
        "auth_or_tls_indicator": False,
    }


def test_native_ui_report_reads_agilab_config_and_ignores_retired_streamlit_config(tmp_path: Path):
    legacy = tmp_path / ".streamlit/config.toml"
    legacy.parent.mkdir()
    legacy.write_text("[server]\naddress = '0.0.0.0'\n", encoding="utf-8")
    check = security_check._check_ui_exposure({}, home=tmp_path, profile="shared")
    assert check.status == "pass"
    assert check.details["host"] == "127.0.0.1"

    native = tmp_path / ".agilab/config.toml"
    native.parent.mkdir()
    native.write_text("[server]\naddress = '192.0.2.12'\n", encoding="utf-8")
    check = security_check._check_ui_exposure({}, home=tmp_path, profile="shared")
    assert check.status == "fail"
    assert check.details["host"] == "192.0.2.12"

    check = security_check._check_ui_exposure({"AGILAB_UI_HOST": "127.0.0.1"}, home=tmp_path, profile="shared")
    assert check.status == "pass"
    assert check.details["host"] == "127.0.0.1"


@pytest.mark.parametrize("profile", security_check.PROFILES)
@pytest.mark.parametrize(
    "content",
    [None, "", "title = 'demo'\n", "[server]\n", "[server]\naddress = ' 127.0.0.1 '\n"],
)
def test_native_ui_absent_or_valid_config_keeps_local_default(
    tmp_path: Path, profile, content
):
    if content is not None:
        native = tmp_path / ".agilab/config.toml"
        native.parent.mkdir()
        native.write_text(content, encoding="utf-8")

    check = security_check._check_ui_exposure({}, home=tmp_path, profile=profile)

    assert check.status == "pass"
    assert check.details == {"host": "127.0.0.1"}


@pytest.mark.parametrize("profile", security_check.PROFILES)
@pytest.mark.parametrize(
    ("case", "content", "config_status"),
    [
        ("malformed", b"[server\nsecret = 'CONFIG_SECRET'\n", "invalid"),
        ("invalid_utf8", b"# CONFIG_SECRET\xff\n", "invalid"),
        ("server_type", b"server = 'CONFIG_SECRET'\n", "invalid"),
        ("address_type", b"[server]\naddress = ['CONFIG_SECRET']\n", "invalid"),
        ("address_boolean", b"[server]\naddress = false\n", "invalid"),
        ("address_integer", b"[server]\naddress = 443\n", "invalid"),
        ("unreadable", b"[server]\naddress = '127.0.0.1'\n", "unreadable"),
        ("directory", None, "unreadable"),
    ],
)
def test_native_ui_config_failures_report_unknown_address(
    tmp_path: Path, monkeypatch, profile, case, content, config_status
):
    native = tmp_path / ".agilab/config.toml"
    native.parent.mkdir()
    if content is None:
        native.mkdir()
    else:
        native.write_bytes(content)
    original_read = Path.read_text

    def read_text(path, *args, **kwargs):
        if case == "unreadable" and path.resolve() == native.resolve():
            raise PermissionError("CONFIG_SECRET")
        return original_read(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", read_text)
    check = security_check._check_ui_exposure(
        {"AGILAB_UI_HOST": " ", "AGILAB_UI_ADDRESS": " "},
        home=tmp_path,
        profile=profile,
    )

    assert check.status == ("warn" if profile == "local" else "fail")
    assert check.details == {
        "host": None,
        "config_path": "~/.agilab/config.toml",
        "config_status": config_status,
    }
    assert "unknown" in check.summary
    assert "~/.agilab/config.toml" in check.remediation
    assert "AGILAB_UI_HOST/AGILAB_UI_ADDRESS" in check.remediation
    assert "CONFIG_SECRET" not in json.dumps(check.as_dict())


@pytest.mark.parametrize("strict", [False, True])
@pytest.mark.parametrize(
    "case", ["absent", "normal", "malformed", "invalid_utf8", "unreadable"]
)
def test_native_ui_config_cli_json_and_strict(
    tmp_path: Path, monkeypatch, capsys, case, strict
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(os, "environ", {})
    for name in ("pip-audit.json", "sbom-cyclonedx.json"):
        _touch_now(tmp_path / name)
    native = tmp_path / ".agilab/config.toml"
    native.parent.mkdir()
    if case != "absent":
        content = {
            "normal": b"[server]\naddress = '127.0.0.1'\n",
            "malformed": b"[server\nsecret = 'CONFIG_SECRET'\n",
            "invalid_utf8": b"# CONFIG_SECRET\xff\n",
            "unreadable": b"[server]\naddress = '127.0.0.1'\n",
        }[case]
        native.write_bytes(content)
    original_read = Path.read_text

    def read_text(path, *args, **kwargs):
        if case == "unreadable" and path.resolve() == native.resolve():
            raise PermissionError("CONFIG_SECRET")
        return original_read(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", read_text)
    args = ["--json", "--env-file", str(tmp_path / "missing.env")]
    if strict:
        args.append("--strict")

    result = security_check.main(args)

    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    failed_config = case not in {"absent", "normal"}
    check = next(
        check for check in payload["checks"] if check["id"] == "ui_network_exposure"
    )
    assert result == int(strict and failed_config)
    assert payload["status"] == check["status"] == ("warn" if failed_config else "pass")
    assert payload["summary"]["warnings"] == int(failed_config)
    assert payload["summary"]["failures"] == 0
    assert check["details"]["host"] == (None if failed_config else "127.0.0.1")
    assert "CONFIG_SECRET" not in captured.out + captured.err


def test_cluster_share_and_ui_exposure_pass_boundaries(tmp_path: Path):
    cluster_share = tmp_path / "clustershare"
    local_share = tmp_path / "localshare"
    cluster_share.mkdir()
    local_share.mkdir()
    cluster_check = security_check._check_cluster_share(
        {
            "AGI_CLUSTER_SHARE": str(cluster_share),
            "AGI_LOCAL_SHARE": str(local_share),
            "AGI_SCHEDULER_IP": "192.168.20.111",
            "AGI_WORKERS": "192.168.20.15",
        },
        cwd=tmp_path,
    )

    assert cluster_check.status == "pass"
    assert cluster_check.details["cluster_share"] == str(cluster_share)

    native_config = tmp_path / ".agilab" / "config.toml"
    native_config.parent.mkdir()
    native_config.write_text("[server]\naddress = '0.0.0.0'\n", encoding="utf-8")

    exposure_check = security_check._check_ui_exposure(
        {"AGILAB_PUBLIC_BIND_OK": "1", "AGILAB_AUTH_REQUIRED": "yes"},
        home=tmp_path,
    )

    assert exposure_check.status == "pass"
    assert exposure_check.details["host"] == "0.0.0.0"
    assert exposure_check.details["auth_or_tls_indicator"] is True


def test_shared_public_bind_requires_reviewed_evidence_artifact(tmp_path: Path):
    native_config = tmp_path / ".agilab" / "config.toml"
    native_config.parent.mkdir()
    native_config.write_text("[server]\naddress = '0.0.0.0'\n", encoding="utf-8")

    missing_evidence = security_check._check_ui_exposure(
        {"AGILAB_PUBLIC_BIND_OK": "1", "AGILAB_AUTH_REQUIRED": "yes"},
        home=tmp_path,
        cwd=tmp_path,
        profile="shared",
    )

    assert missing_evidence.status == "fail"
    assert "evidence artifact" in missing_evidence.summary
    assert missing_evidence.details["public_bind_evidence"]["valid"] is False

    evidence = tmp_path / "public-bind-evidence.json"
    evidence.write_text('{"reverse_proxy": "reviewed"}\n', encoding="utf-8")
    with_evidence = security_check._check_ui_exposure(
        {
            "AGILAB_PUBLIC_BIND_OK": "1",
            "AGILAB_AUTH_REQUIRED": "yes",
            "AGILAB_PUBLIC_BIND_EVIDENCE": str(evidence),
        },
        home=tmp_path,
        cwd=tmp_path,
        profile="shared",
    )

    assert with_evidence.status == "pass"
    assert with_evidence.details["public_bind_evidence"]["valid"] is True


def test_cluster_share_reports_missing_unusable_and_world_writable_paths(tmp_path: Path):
    missing = security_check._check_cluster_share(
        {"AGI_WORKERS": "worker1"},
        cwd=tmp_path,
    )
    assert missing.status == "warn"
    assert "not configured" in missing.summary

    unusable = security_check._check_cluster_share(
        {"AGI_CLUSTER_SHARE": str(tmp_path / "missing-share")},
        cwd=tmp_path,
        profile="cluster",
    )
    assert unusable.status == "fail"
    assert "not an existing writable directory" in unusable.summary

    world_writable = tmp_path / "world"
    world_writable.mkdir()
    world_writable.chmod(0o777)
    try:
        world = security_check._check_cluster_share(
            {"AGI_CLUSTER_SHARE": str(world_writable)},
            cwd=tmp_path,
            profile="cluster",
        )
    finally:
        world_writable.chmod(0o755)
    assert world.status == "fail"
    assert "world-writable" in world.summary


def test_optional_profiles_ignore_nonlocal_provider_and_print_text_skips_bad_checks(capsys):
    ignored = security_check._check_optional_profiles({"LAB_LLM_PROVIDER": "openai"})
    assert ignored.status == "pass"

    local = security_check._check_optional_profiles({"LAB_LLM_PROVIDER": "local-ollama"})
    assert local.status == "warn"
    assert local.details["enabled_keys"] == ["LAB_LLM_PROVIDER"]

    security_check._print_text(
        {
            "status": "warn",
            "summary": {"warnings": 1},
            "checks": [
                "not-a-check",
                {
                    "status": "warn",
                    "label": "Synthetic warning",
                    "summary": "needs attention",
                    "remediation": "fix it",
                },
            ],
        }
    )

    output = capsys.readouterr().out
    assert "AGILAB security-check: WARN (1 warning(s), 0 failure(s), profile=local)" in output
    assert "Synthetic warning" in output
    assert "not-a-check" not in output


def test_build_report_passes_for_clean_local_profile(tmp_path: Path):
    cwd = tmp_path / "repo"
    home = tmp_path / "home"
    cwd.mkdir()
    home.mkdir()
    pip_audit = cwd / "pip-audit.json"
    sbom = cwd / "sbom-cyclonedx.json"
    _touch_now(pip_audit)
    _touch_now(sbom)

    report = security_check.build_report(
        environ={},
        cwd=cwd,
        home=home,
        now=datetime.now(timezone.utc),
    )

    assert report["schema"] == security_check.SCHEMA
    assert report["schema_version"] == security_check.SCHEMA_VERSION
    assert report["kind"] == "agilab.security_check"
    assert report["status"] == "pass"
    assert report["summary"]["warnings"] == 0
    assert {check["status"] for check in report["checks"]} == {"pass"}

    with pytest.raises(ValueError, match="unknown security-check profile"):
        security_check.build_report(profile="unknown", cwd=cwd, home=home)


def test_build_report_warns_on_adoption_risks_without_leaking_secret_values(tmp_path: Path):
    cwd = tmp_path / "repo"
    home = tmp_path / "home"
    apps = tmp_path / "apps"
    cluster_share = tmp_path / "clustershare"
    env_file = home / ".agilab" / ".env"
    cwd.mkdir()
    home.mkdir()
    apps.mkdir()
    cluster_share.mkdir()
    (apps / ".git").mkdir()
    (apps / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    env_file.parent.mkdir(parents=True)
    env_file.write_text(
        "\n".join(
            [
                f"APPS_REPOSITORY={apps}",
                "OPENAI_API_KEY=sk-real-secret-should-not-print",
                f"AGI_CLUSTER_SHARE={cluster_share}",
                f"AGI_LOCAL_SHARE={cluster_share}",
                "AGI_SCHEDULER_IP=192.0.2.10",
                "AGILAB_UI_HOST=0.0.0.0",
                "INSTALL_LOCAL_MODELS=gpt-oss",
            ]
        ),
        encoding="utf-8",
    )

    report = security_check.build_report(
        env_file=env_file,
        environ={},
        cwd=cwd,
        home=home,
        now=datetime.now(timezone.utc),
    )

    warning_ids = {
        check["id"]
        for check in report["checks"]
        if check["status"] == "warn"
    }
    assert report["status"] == "warn"
    assert warning_ids == {
        "apps_repository_pin",
        "persisted_plaintext_secrets",
        "cluster_share_isolation",
        "ui_network_exposure",
        "optional_runtime_profiles",
        "supply_chain_artifacts",
    }
    serialized = json.dumps(report, sort_keys=True)
    assert "OPENAI_API_KEY" in serialized
    assert "sk-real-secret-should-not-print" not in serialized


def test_build_report_respects_explicit_empty_environ(tmp_path: Path, monkeypatch):
    cwd = tmp_path / "repo"
    home = tmp_path / "home"
    cluster_share = tmp_path / "clustershare"
    polluted_local_share = tmp_path / "polluted-localshare"
    env_file = home / ".agilab" / ".env"
    cwd.mkdir()
    home.mkdir()
    cluster_share.mkdir()
    polluted_local_share.mkdir()
    env_file.parent.mkdir(parents=True)
    env_file.write_text(
        "\n".join(
            [
                f"AGI_CLUSTER_SHARE={cluster_share}",
                f"AGI_LOCAL_SHARE={cluster_share}",
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("AGI_LOCAL_SHARE", str(polluted_local_share))

    report = security_check.build_report(
        env_file=env_file,
        environ={},
        cwd=cwd,
        home=home,
        now=datetime.now(timezone.utc),
    )

    cluster_check = next(
        check for check in report["checks"] if check["id"] == "cluster_share_isolation"
    )
    assert cluster_check["status"] == "warn"
    assert cluster_check["details"]["local_share"] == str(cluster_share)
    assert cluster_check["details"]["same_as_local_share"] is True


def test_cli_json_strict_returns_nonzero_on_warnings(tmp_path: Path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    env_file = tmp_path / ".env"
    env_file.write_text("AGILAB_UI_HOST=0.0.0.0\n", encoding="utf-8")

    rc = security_check.main(["--json", "--strict", "--env-file", str(env_file)])

    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    assert rc == 1
    assert payload["schema"] == security_check.SCHEMA
    assert payload["status"] == "warn"


def test_cli_default_is_advisory_even_when_warnings_exist(tmp_path: Path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    env_file = tmp_path / ".env"
    env_file.write_text("AGILAB_UI_HOST=0.0.0.0\n", encoding="utf-8")

    rc = security_check.main(["--env-file", str(env_file)])

    captured = capsys.readouterr()
    assert rc == 0
    assert "AGILAB security-check: WARN" in captured.out
    assert "UI network exposure" in captured.out


def test_build_report_warns_when_generated_code_autorun_has_no_sandbox(tmp_path: Path):
    cwd = tmp_path / "repo"
    home = tmp_path / "home"
    cwd.mkdir()
    home.mkdir()
    _touch_now(cwd / "pip-audit.json")
    _touch_now(cwd / "sbom-cyclonedx.json")

    report = security_check.build_report(
        environ={"UOAIC_AUTOFIX": "1"},
        cwd=cwd,
        home=home,
        now=datetime.now(timezone.utc),
    )

    check = next(item for item in report["checks"] if item["id"] == "generated_code_execution_boundary")
    assert check["status"] == "warn"
    assert "AGILAB_GENERATED_CODE_SANDBOX" in check["remediation"]


def test_build_report_accepts_generated_code_sandbox_indicator(tmp_path: Path):
    cwd = tmp_path / "repo"
    home = tmp_path / "home"
    cwd.mkdir()
    home.mkdir()
    _touch_now(cwd / "pip-audit.json")
    _touch_now(cwd / "sbom-cyclonedx.json")

    report = security_check.build_report(
        environ={"UOAIC_AUTOFIX": "1", "AGILAB_GENERATED_CODE_SANDBOX": "container"},
        cwd=cwd,
        home=home,
        now=datetime.now(timezone.utc),
    )

    check = next(item for item in report["checks"] if item["id"] == "generated_code_execution_boundary")
    assert check["status"] == "pass"
    assert check["details"]["sandbox"] == "container"


def test_shared_profile_rejects_process_sandbox_without_limits(tmp_path: Path):
    cwd = tmp_path / "repo"
    home = tmp_path / "home"
    cwd.mkdir()
    home.mkdir()
    _touch_now(cwd / "pip-audit.json")
    _touch_now(cwd / "sbom-cyclonedx.json")

    report = security_check.build_report(
        profile="shared",
        environ={"UOAIC_AUTOFIX": "1", "AGILAB_GENERATED_CODE_SANDBOX": "process"},
        cwd=cwd,
        home=home,
        now=datetime.now(timezone.utc),
    )

    check = next(item for item in report["checks"] if item["id"] == "generated_code_execution_boundary")
    assert report["status"] == "fail"
    assert check["status"] == "fail"
    assert "AGILAB_GENERATED_CODE_PROCESS_LIMITS" in check["remediation"]


def test_script_entrypoint_exits_with_main_status(tmp_path: Path, monkeypatch, capsys):
    home = tmp_path / "home"
    home.mkdir()
    _touch_now(tmp_path / "pip-audit.json")
    _touch_now(tmp_path / "sbom-cyclonedx.json")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(sys, "argv", [str(SECURITY_CHECK_PATH), "--json"])

    try:
        runpy.run_path(str(SECURITY_CHECK_PATH), run_name="__main__")
    except SystemExit as exc:
        assert exc.code == 0
    else:  # pragma: no cover - the script contract is to raise SystemExit.
        raise AssertionError("security_check script did not exit")

    payload = json.loads(capsys.readouterr().out)
    assert payload["kind"] == "agilab.security_check"
    assert payload["status"] == "pass"



@pytest.mark.parametrize(
    ("age_seconds", "fresh"),
    [(-1, False), (0, True), (30 * 86400, True), (30 * 86400 + 1, False)],
)
def test_security_artifact_age_boundaries(tmp_path, age_seconds, fresh):
    now = datetime(2026, 11, 14, tzinfo=timezone.utc)
    artifact = tmp_path / "scan.json"
    artifact.write_text("{}", encoding="utf-8")
    timestamp = now.timestamp() - age_seconds
    os.utime(artifact, (timestamp, timestamp))

    state = security_check._artifact_state(artifact, now=now, max_age_days=30)

    assert state["fresh"] is fresh


def test_security_future_supply_chain_artifact_refuses_shared_check(tmp_path):
    now = datetime(2026, 11, 14, tzinfo=timezone.utc)
    audit = tmp_path / "pip-audit.json"
    sbom = tmp_path / "sbom-cyclonedx.json"
    for artifact, offset in [(audit, 1), (sbom, 0)]:
        artifact.write_text("{}", encoding="utf-8")
        timestamp = now.timestamp() + offset
        os.utime(artifact, (timestamp, timestamp))

    check = security_check._check_supply_chain_artifacts(
        cwd=tmp_path, now=now, pip_audit_json=audit, sbom_json=sbom,
        max_age_days=30, profile="shared",
    )

    assert check.status == "fail"
    assert check.details["pip_audit"]["fresh"] is False
    assert check.details["sbom"]["fresh"] is True


@pytest.mark.parametrize(
    "problem",
    ["finding", "skipped", "empty", "wrong-version", "invalid", "sbom-finding", "missing-vulns"],
)
def test_fresh_evidence_must_cover_clean_audited_packages(tmp_path: Path, problem: str) -> None:
    audit = tmp_path / "pip-audit.json"
    sbom = tmp_path / "sbom-cyclonedx.json"
    _touch_now(audit)
    _touch_now(sbom)
    kwargs = dict(profile="shared", environ={}, cwd=tmp_path, home=tmp_path)
    assert security_check.build_report(**kwargs)["status"] == "pass"
    data = json.loads(audit.read_text())
    bom = json.loads(sbom.read_text())
    dep = data["dependencies"][0]
    if problem == "finding":
        dep["vulns"] = [{"id": "test-advisory"}]
    elif problem == "skipped":
        dep["skip_reason"] = "not audited"
    elif problem == "empty":
        data["dependencies"] = []
    elif problem == "wrong-version":
        dep["version"] = "9"
    elif problem == "missing-vulns":
        dep.pop("vulns")
    elif problem == "sbom-finding":
        bom["vulnerabilities"] = [{"id": "test-advisory"}]
    audit.write_text("{" if problem == "invalid" else json.dumps(data))
    sbom.write_text(json.dumps(bom))
    report = security_check.build_report(**kwargs)
    check = next(c for c in report["checks"] if c["id"] == "supply_chain_artifacts")
    assert check["status"] == "fail"
    assert check["details"]["pip_audit"]["fresh"]
    assert check["details"]["sbom"]["fresh"]
