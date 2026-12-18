"""Advisory local security preflight for AGILAB adoption."""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import stat
import tomllib
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

from agilab.environment.env_file_utils import read_mutable_env_text

try:
    from agilab.security import apps_repository_policy as _apps_repository_policy
except ImportError:  # pragma: no cover - supports direct script execution.
    import apps_repository_policy as _apps_repository_policy  # type: ignore[no-redef]

evaluate_apps_repository_policy = (
    _apps_repository_policy.evaluate_apps_repository_policy
)
APPS_ALLOWLIST_ENV = _apps_repository_policy.APPS_ALLOWLIST_ENV
APPS_ALLOWLIST_FILE_ENV = _apps_repository_policy.APPS_ALLOWLIST_FILE_ENV
_apps_repository_allowlist = _apps_repository_policy.apps_repository_allowlist
_git_config_value = _apps_repository_policy._git_config_value
_git_head_state = _apps_repository_policy._git_head_state
_git_origin_url = _apps_repository_policy._git_origin_url
_redact_url = _apps_repository_policy._redact_url
_resolve_git_dir = _apps_repository_policy._resolve_git_dir
_split_allowlist = _apps_repository_policy._split_allowlist

try:
    from .untrusted_content_boundary import build_external_source_boundary
except ImportError:  # pragma: no cover - supports direct script execution.
    try:
        from untrusted_content_boundary import (
            build_external_source_boundary,  # type: ignore[no-redef]
        )
    except ImportError:
        _boundary_path = Path(__file__).resolve().parent / "untrusted_content_boundary.py"
        _boundary_spec = importlib.util.spec_from_file_location(
            "agilab_untrusted_content_boundary_local",
            _boundary_path,
        )
        if _boundary_spec is None or _boundary_spec.loader is None:
            raise
        _boundary_module = importlib.util.module_from_spec(_boundary_spec)
        _boundary_spec.loader.exec_module(_boundary_module)
        build_external_source_boundary = _boundary_module.build_external_source_boundary


SCHEMA = "agilab.security_check.v1"
SCHEMA_VERSION = 1
DEFAULT_ARTIFACT_MAX_AGE_DAYS = 30
PROFILES = ("local", "shared", "cluster", "public-ui")
SECRET_KEY_RE = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL)", re.IGNORECASE)
LOCAL_HOSTS = {"", "127.0.0.1", "localhost", "::1"}
PUBLIC_BIND_OK_ENV = "AGILAB_PUBLIC_BIND_OK"
PUBLIC_BIND_EVIDENCE_ENV = "AGILAB_PUBLIC_BIND_EVIDENCE"
PLACEHOLDER_SECRET_VALUES = {
    "empty",
    "none",
    "null",
    "placeholder",
    "your-api-key",
    "your-key",
    "change-me",
    "changeme",
}


@dataclass(frozen=True)
class Check:
    id: str
    label: str
    status: str
    summary: str
    remediation: str
    details: Mapping[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "status": self.status,
            "summary": self.summary,
            "remediation": self.remediation,
            "details": dict(self.details),
        }


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _truthy(value: str | None) -> bool:
    return str(value or "").strip().lower() in {"1", "true", "yes", "on", "enabled"}


def _is_hardening_profile(profile: str) -> bool:
    return profile in {"shared", "cluster", "public-ui"}


def _status_for_profile(*, profile: str, local_status: str = "warn") -> str:
    return "fail" if _is_hardening_profile(profile) else local_status


def _parse_env_file(path: Path) -> dict[str, str]:
    if not path.is_file():
        return {}
    result: dict[str, str] = {}
    for raw_line in read_mutable_env_text(path, errors="ignore").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip().removeprefix("export ").strip()
        value = value.strip().strip("'\"")
        if key:
            result[key] = value
    return result


def _merged_config(environ: Mapping[str, str], env_file_values: Mapping[str, str]) -> dict[str, str]:
    merged = dict(env_file_values)
    merged.update({key: value for key, value in environ.items() if value is not None})
    return merged


def _resolve_path(raw_path: str | None, *, cwd: Path) -> Path | None:
    value = str(raw_path or "").strip().strip("'\"")
    if not value:
        return None
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = cwd / path
    return path


def _check_apps_repository(config: Mapping[str, str], *, cwd: Path, profile: str = "local") -> Check:
    result = evaluate_apps_repository_policy(
        config,
        cwd=cwd,
        strict=_is_hardening_profile(profile),
        allow_floating=False,
    )
    details = dict(result.details)
    raw_path = details.get("path")
    if raw_path:
        path = Path(str(raw_path))
        details["untrusted_content_boundary"] = build_external_source_boundary(
            path,
            source_kind="external_app_repository",
            source_name="APPS_REPOSITORY",
            trust_status="untrusted",
            metadata={
                "origin_url": details.get("origin_url"),
                "allowlist_configured": details.get("allowlist_configured", False),
            },
        )
    return Check(
        "apps_repository_pin",
        "External apps repository pinning",
        result.status,
        result.summary,
        result.remediation,
        details,
    )


def _looks_like_secret_value(value: str) -> bool:
    stripped = value.strip()
    if not stripped:
        return False
    lower = stripped.lower()
    if lower in PLACEHOLDER_SECRET_VALUES:
        return False
    if lower.startswith("sk-test"):
        return False
    return True


def _check_persisted_secrets(
    env_file: Path,
    env_file_values: Mapping[str, str],
    *,
    profile: str = "local",
) -> Check:
    keys = sorted(
        key
        for key, value in env_file_values.items()
        if SECRET_KEY_RE.search(key) and _looks_like_secret_value(value)
    )
    if not keys:
        return Check(
            "persisted_plaintext_secrets",
            "Plaintext local secrets",
            "pass",
            "No likely sensitive secret values were found in the AGILAB env file.",
            "Keep shared/sensitive secrets in a keyring, vault, or short-lived session environment.",
            {"env_file": str(env_file), "secret_keys": []},
        )
    return Check(
        "persisted_plaintext_secrets",
        "Plaintext local secrets",
        _status_for_profile(profile=profile),
        "Likely sensitive keys are persisted in the AGILAB env file.",
        "Move these values to a keyring, vault, or short-lived environment variables; avoid command-line secrets.",
        {"env_file": str(env_file), "secret_keys": keys},
    )


def _check_cluster_share(config: Mapping[str, str], *, cwd: Path, profile: str = "local") -> Check:
    cluster_share = _resolve_path(config.get("AGI_CLUSTER_SHARE"), cwd=cwd)
    local_share = _resolve_path(config.get("AGI_LOCAL_SHARE"), cwd=cwd)
    scheduler = str(config.get("AGI_SCHEDULER_IP") or "").strip()
    workers = str(config.get("AGI_WORKERS") or config.get("AGI_CLUSTER_WORKERS") or "").strip()
    cluster_requested = bool(cluster_share or workers or scheduler not in LOCAL_HOSTS)
    if profile == "cluster":
        cluster_requested = True
    if not cluster_requested:
        return Check(
            "cluster_share_isolation",
            "Cluster share isolation",
            "pass",
            "Cluster mode does not appear to be requested.",
            "No action required for local-only use.",
            {
                "cluster_share": str(cluster_share) if cluster_share else None,
                "scheduler": scheduler or None,
                "workers_configured": bool(workers),
            },
        )
    details = {
        "cluster_share": str(cluster_share) if cluster_share else None,
        "local_share": str(local_share) if local_share else None,
        "scheduler": scheduler or None,
        "workers_configured": bool(workers),
    }
    if cluster_share is None:
        return Check(
            "cluster_share_isolation",
            "Cluster share isolation",
            _status_for_profile(profile=profile),
            "Cluster mode appears requested but AGI_CLUSTER_SHARE is not configured.",
            "Configure an explicit per-user shared cluster mount and rerun the cluster gate.",
            details,
        )
    exists = cluster_share.exists()
    is_dir = cluster_share.is_dir()
    writable = exists and is_dir and os.access(cluster_share, os.W_OK)
    same_as_local = bool(
        cluster_share
        and local_share
        and exists
        and local_share.exists()
        and cluster_share.resolve() == local_share.resolve()
    )
    world_writable = bool(exists and is_dir and (cluster_share.stat().st_mode & 0o002))
    details |= {
        "cluster_share_exists": exists,
        "cluster_share_is_dir": is_dir,
        "cluster_share_writable": writable,
        "same_as_local_share": same_as_local,
        "world_writable": world_writable,
    }
    if not exists or not is_dir or not writable:
        return Check(
            "cluster_share_isolation",
            "Cluster share isolation",
            _status_for_profile(profile=profile),
            "Cluster share is not an existing writable directory.",
            "Mount or create a per-user cluster share before running distributed workloads.",
            details,
        )
    if same_as_local:
        return Check(
            "cluster_share_isolation",
            "Cluster share isolation",
            _status_for_profile(profile=profile),
            "Cluster share is the same path as the local share.",
            "Use a distinct shared mount for cluster data; do not silently degrade to localshare.",
            details,
        )
    if world_writable:
        return Check(
            "cluster_share_isolation",
            "Cluster share isolation",
            _status_for_profile(profile=profile),
            "Cluster share is world-writable.",
            "Restrict the cluster share to the trusted operator or per-user group before shared use.",
            details,
        )
    return Check(
        "cluster_share_isolation",
        "Cluster share isolation",
        "pass",
        "Cluster mode has an explicit writable share distinct from localshare.",
        "Validate the worker-side mount contract and sentinel round-trip before running shared workloads.",
        details,
    )


class _NativeConfigSchemaError(ValueError):
    """Native UI configuration has an unsupported server or address type."""


def _native_config_address(home: Path) -> str | None:
    config_path = home / ".agilab" / "config.toml"
    try:
        if not stat.S_ISREG(config_path.stat().st_mode):
            raise OSError("Native UI configuration is not a regular file")
        text = config_path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    payload = tomllib.loads(text)
    server = payload.get("server", {})
    if not isinstance(server, dict):
        raise _NativeConfigSchemaError("server must be a TOML table")
    value = server.get("address")
    if value is None:
        return None
    if not isinstance(value, str):
        raise _NativeConfigSchemaError("server.address must be a string")
    return value.strip()


def _public_bind_evidence_state(
    config: Mapping[str, str],
    *,
    cwd: Path,
) -> dict[str, Any]:
    raw_path = str(config.get(PUBLIC_BIND_EVIDENCE_ENV) or "").strip()
    if not raw_path:
        return {
            "configured": False,
            "path": None,
            "exists": False,
            "non_empty": False,
            "valid": False,
        }
    path = _resolve_path(raw_path, cwd=cwd)
    exists = bool(path and path.is_file())
    size_bytes = path.stat().st_size if exists and path else 0
    return {
        "configured": True,
        "path": str(path) if path else raw_path,
        "exists": exists,
        "non_empty": size_bytes > 0,
        "valid": exists and size_bytes > 0,
        "size_bytes": size_bytes if exists else None,
    }


def _check_ui_exposure(
    config: Mapping[str, str],
    *,
    home: Path,
    cwd: Path | None = None,
    profile: str = "local",
) -> Check:
    from agilab.security.ui_public_bind_guard import (
        PUBLIC_BIND_CONTROL_ENVS,
        configured_ui_host,
        host_is_exposed,
    )

    host = configured_ui_host(config)
    # This report describes declared launch settings. A running host supplies
    # its effective address directly to the same guard and takes precedence.
    if not any(
        str(config.get(name) or "").strip()
        for name in ("AGILAB_UI_HOST", "AGILAB_UI_ADDRESS")
    ):
        try:
            file_address = _native_config_address(home)
        except (
            OSError,
            UnicodeDecodeError,
            tomllib.TOMLDecodeError,
            _NativeConfigSchemaError,
        ) as exc:
            return Check(
                "ui_network_exposure",
                "UI network exposure",
                _status_for_profile(profile=profile),
                "Native UI configuration is unreadable or invalid; the bind address is unknown.",
                (
                    "Ensure ~/.agilab/config.toml is a readable regular UTF-8 TOML file "
                    "with a valid server.address type, or set "
                    "AGILAB_UI_HOST/AGILAB_UI_ADDRESS explicitly."
                ),
                {
                    "host": None,
                    "config_path": "~/.agilab/config.toml",
                    "config_status": "unreadable"
                    if isinstance(exc, OSError)
                    else "invalid",
                },
            )
        if file_address is not None:
            host = configured_ui_host(
                config, ui_config_getter=lambda _option: file_address
            )
    if not host_is_exposed(host):
        return Check(
            "ui_network_exposure",
            "UI network exposure",
            "pass",
            "No public bind address was detected from native launch settings or AGILAB config.",
            "Keep local UI binds on 127.0.0.1 unless an authenticated TLS front end is configured.",
            {"host": host or None},
        )
    public_bind_ok = _truthy(config.get(PUBLIC_BIND_OK_ENV))
    auth_or_tls = any(_truthy(config.get(name)) for name in PUBLIC_BIND_CONTROL_ENVS)
    if public_bind_ok and auth_or_tls:
        evidence = _public_bind_evidence_state(config, cwd=cwd or home)
        details = {
            "host": host,
            "public_bind_ok": True,
            "auth_or_tls_indicator": True,
            "public_bind_evidence": evidence,
        }
        if _is_hardening_profile(profile) and not evidence["valid"]:
            return Check(
                "ui_network_exposure",
                "UI network exposure",
                "fail",
                "UI public-bind controls are declared without a reviewed evidence artifact.",
                (
                    "Keep public binds behind verified auth/TLS/network controls, then set "
                    f"{PUBLIC_BIND_EVIDENCE_ENV} to a non-empty evidence file before passing "
                    "the shared/public adoption gate."
                ),
                details,
            )
        return Check(
            "ui_network_exposure",
            "UI network exposure",
            "pass",
            "UI binds publicly with explicit public-bind acknowledgement and auth/TLS indicator.",
            "Keep the front-end control evidence current before exposing sensitive data.",
            details,
        )
    return Check(
        "ui_network_exposure",
        "UI network exposure",
        _status_for_profile(profile=profile),
        "UI appears configured to bind publicly without the full public-bind control pair.",
        (
            "Bind to 127.0.0.1, or set AGILAB_PUBLIC_BIND_OK=1 together with an auth/TLS "
            "indicator after a reverse proxy or equivalent control is actually configured."
        ),
        {
            "host": host,
            "public_bind_ok": public_bind_ok,
            "auth_or_tls_indicator": auth_or_tls,
        },
    )


def _check_optional_profiles(config: Mapping[str, str], *, profile: str = "local") -> Check:
    enabled: dict[str, str] = {}
    for key in (
        "INSTALL_LOCAL_MODELS",
        "AGILAB_INSTALL_LOCAL_MODELS",
        "AGILAB_INSTALL_PROFILE",
        "LAB_LLM_PROVIDER",
        "UOAIC_MODEL",
        "UOAIC_OLLAMA_ENDPOINT",
    ):
        value = str(config.get(key) or "").strip()
        if value:
            enabled[key] = value
    local_provider = enabled.get("LAB_LLM_PROVIDER", "").lower()
    if local_provider and not (
        local_provider.startswith("ollama") or "local" in local_provider or "vllm" in local_provider
    ):
        enabled.pop("LAB_LLM_PROVIDER", None)
    if not enabled:
        return Check(
            "optional_runtime_profiles",
            "Optional runtime profiles",
            "pass",
            "No optional local-model or installer profile indicators were detected.",
            "Keep optional profiles disabled unless the deployment needs them.",
            {"enabled_keys": []},
        )
    return Check(
        "optional_runtime_profiles",
        "Optional runtime profiles",
        "warn",
        "Optional local-model or installer profile indicators are configured.",
        "Review dry-run output and supply-chain evidence before enabling local-model, Ollama, or cluster automation profiles.",
        {"enabled_keys": sorted(enabled), "profile": profile},
    )


def _check_generated_code_execution(config: Mapping[str, str], *, profile: str = "local") -> Check:
    enabled = {
        key: str(config.get(key) or "").strip()
        for key in (
            "UOAIC_AUTOFIX",
            "AGILAB_GENERATED_CODE_AUTORUN",
        )
        if _truthy(str(config.get(key) or ""))
    }
    if not enabled:
        return Check(
            "generated_code_execution_boundary",
            "Generated-code execution boundary",
            "pass",
            "Generated-code auto-run indicators are not enabled.",
            "Keep model-generated code reviewed, or run it in a constrained process/container before shared use.",
            {"enabled_keys": []},
        )
    sandbox = str(config.get("AGILAB_GENERATED_CODE_SANDBOX") or "").strip().lower()
    process_limits = _truthy(config.get("AGILAB_GENERATED_CODE_PROCESS_LIMITS"))
    if sandbox in {"container", "vm"} or (sandbox == "process" and process_limits):
        return Check(
            "generated_code_execution_boundary",
            "Generated-code execution boundary",
            "pass",
            "Generated-code auto-run is enabled with an explicit sandbox boundary.",
            "Verify the configured sandbox really limits filesystem, network, CPU, RAM, time, and secrets.",
            {
                "enabled_keys": sorted(enabled),
                "sandbox": sandbox,
                "process_limits": process_limits,
            },
        )
    if sandbox == "process":
        return Check(
            "generated_code_execution_boundary",
            "Generated-code execution boundary",
            _status_for_profile(profile=profile),
            "Generated-code auto-run uses process mode without an explicit resource-limit indicator.",
            (
                "Prefer AGILAB_GENERATED_CODE_SANDBOX=container|vm for shared use. If using process "
                "mode, enforce filesystem, network, CPU, RAM, time, and secret boundaries and set "
                "AGILAB_GENERATED_CODE_PROCESS_LIMITS=1."
            ),
            {
                "enabled_keys": sorted(enabled),
                "sandbox": sandbox,
                "process_limits": process_limits,
            },
        )
    return Check(
        "generated_code_execution_boundary",
        "Generated-code execution boundary",
        _status_for_profile(profile=profile),
        "Generated-code auto-run is enabled without an explicit sandbox indicator.",
        "Run generated code in a constrained process/container/VM and set AGILAB_GENERATED_CODE_SANDBOX=process|container|vm when that boundary is in place.",
        {"enabled_keys": sorted(enabled), "sandbox": sandbox or None, "process_limits": process_limits},
    )


def _artifact_state(path: Path, *, now: datetime, max_age_days: int) -> dict[str, Any]:
    try:
        metadata = path.lstat()
    except OSError:
        return {"path": str(path), "exists": False}
    if not stat.S_ISREG(metadata.st_mode):
        return {"path": str(path), "exists": False}
    mtime = datetime.fromtimestamp(metadata.st_mtime, timezone.utc)
    age_days = (now - mtime).total_seconds() / 86400
    return {
        "path": str(path),
        "exists": True,
        "age_days": round(age_days, 3),
        "fresh": 0 <= age_days <= max_age_days,
    }


def _clean_supply_chain_evidence(audit_path: Path, sbom_path: Path) -> bool:
    """Check findings and package coverage here. The shared gate also binds the export."""
    try:
        audit = json.loads(audit_path.read_text(encoding="utf-8"))
        sbom = json.loads(sbom_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return False

    dependencies = audit.get("dependencies") if isinstance(audit, dict) else audit
    if not isinstance(dependencies, list) or not dependencies:
        return False
    if not isinstance(sbom, dict) or sbom.get("bomFormat") != "CycloneDX":
        return False
    components = sbom.get("components")
    if not isinstance(components, list) or sbom.get("vulnerabilities", []) != []:
        return False

    def identity(item: dict[str, Any]) -> tuple[str, str] | None:
        name, version = item.get("name"), item.get("version")
        if not isinstance(name, str) or not isinstance(version, str):
            return None
        if not name.strip() or not version.strip():
            return None
        return re.sub(r"[-_.]+", "-", name.strip().lower()), version.strip()

    inventory = set()
    for component in components:
        if not isinstance(component, dict):
            return False
        # The requirements producer also records unversioned local editables.
        if component.get("name") == "unknown" and "version" not in component:
            continue
        key = identity(component)
        if key is None or key in inventory:
            return False
        inventory.add(key)

    audited = set()
    for dependency in dependencies:
        if not isinstance(dependency, dict) or "skip_reason" in dependency:
            return False
        key = identity(dependency)
        if key is None or key[0] in audited or key not in inventory:
            return False
        if dependency.get("vulns") != []:
            return False
        audited.add(key[0])
    return True


def _check_supply_chain_artifacts(
    *,
    cwd: Path,
    now: datetime,
    pip_audit_json: Path | None,
    sbom_json: Path | None,
    max_age_days: int,
    profile: str,
) -> Check:
    pip_path = pip_audit_json or cwd / "pip-audit.json"
    sbom_path = sbom_json or cwd / "sbom-cyclonedx.json"
    pip_state = _artifact_state(pip_path, now=now, max_age_days=max_age_days)
    sbom_state = _artifact_state(sbom_path, now=now, max_age_days=max_age_days)
    fresh = bool(pip_state.get("fresh")) and bool(sbom_state.get("fresh"))
    if fresh and _clean_supply_chain_evidence(pip_path, sbom_path):
        return Check(
            "supply_chain_artifacts",
            "Supply-chain scan artifacts",
            "pass",
            "Recent audit and CycloneDX reports cover the scanned packages without findings.",
            "Regenerate these artifacts for each deployed install profile.",
            {"pip_audit": pip_state, "sbom": sbom_state, "max_age_days": max_age_days},
        )
    return Check(
        "supply_chain_artifacts",
        "Supply-chain scan artifacts",
        _status_for_profile(profile=profile),
        (
            "Audit or CycloneDX evidence is invalid, incomplete, or reports findings."
            if fresh
            else "Recent pip-audit and CycloneDX SBOM artifacts were not both found."
        ),
        "Generate profile-specific artifacts with tools/profile_supply_chain_scan.py --profile all --run, or archive equivalent pip-audit JSON and CycloneDX SBOM files for each deployed profile.",
        {
            "pip_audit": pip_state,
            "sbom": sbom_state,
            "max_age_days": max_age_days,
            "profile": profile,
        },
    )


def build_report(
    *,
    profile: str = "local",
    env_file: Path | None = None,
    environ: Mapping[str, str] | None = None,
    cwd: Path | None = None,
    home: Path | None = None,
    now: datetime | None = None,
    pip_audit_json: Path | None = None,
    sbom_json: Path | None = None,
    artifact_max_age_days: int = DEFAULT_ARTIFACT_MAX_AGE_DAYS,
) -> dict[str, Any]:
    if profile not in PROFILES:
        raise ValueError(f"unknown security-check profile: {profile}")
    cwd = (cwd or Path.cwd()).resolve()
    home = (home or Path.home()).resolve()
    env_file = (env_file or home / ".agilab" / ".env").expanduser()
    env_file_values = _parse_env_file(env_file)
    config = _merged_config(os.environ if environ is None else environ, env_file_values)
    now = now or _utc_now()
    checks = [
        _check_apps_repository(config, cwd=cwd, profile=profile),
        _check_persisted_secrets(env_file, env_file_values, profile=profile),
        _check_cluster_share(config, cwd=cwd, profile=profile),
        _check_ui_exposure(config, home=home, cwd=cwd, profile=profile),
        _check_generated_code_execution(config, profile=profile),
        _check_optional_profiles(config, profile=profile),
        _check_supply_chain_artifacts(
            cwd=cwd,
            now=now,
            pip_audit_json=pip_audit_json,
            sbom_json=sbom_json,
            max_age_days=artifact_max_age_days,
            profile=profile,
        ),
    ]
    warning_count = sum(1 for check in checks if check.status == "warn")
    failure_count = sum(1 for check in checks if check.status == "fail")
    status = "fail" if failure_count else "warn" if warning_count else "pass"
    return {
        "schema_version": SCHEMA_VERSION,
        "kind": "agilab.security_check",
        "schema": SCHEMA,
        "status": status,
        "generated_at": now.isoformat(),
        "summary": {
            "check_count": len(checks),
            "warnings": warning_count,
            "failures": failure_count,
            "env_file": str(env_file),
            "advisory": True,
            "profile": profile,
        },
        "checks": [check.as_dict() for check in checks],
    }


def _print_text(report: Mapping[str, Any]) -> None:
    status = str(report.get("status", "unknown")).upper()
    summary = report.get("summary") if isinstance(report.get("summary"), dict) else {}
    warnings = summary.get("warnings", 0)
    failures = summary.get("failures", 0)
    profile = summary.get("profile", "local")
    print(
        f"AGILAB security-check: {status} "
        f"({warnings} warning(s), {failures} failure(s), profile={profile})"
    )
    for check in report.get("checks", []):
        if not isinstance(check, dict):
            continue
        marker = str(check.get("status", "unknown")).upper()
        print(f"- [{marker}] {check.get('label')}: {check.get('summary')}")
        if check.get("status") in {"warn", "fail"}:
            print(f"  remediation: {check.get('remediation')}")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run an advisory AGILAB local security preflight."
    )
    parser.add_argument(
        "--profile",
        choices=PROFILES,
        default="local",
        help=(
            "Adoption profile to evaluate. local is advisory; shared, cluster, "
            "and public-ui promote deployment-boundary risks to failures."
        ),
    )
    parser.add_argument("--json", action="store_true", help="Print machine-readable JSON.")
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Return a non-zero exit code when advisory warnings are found.",
    )
    parser.add_argument("--env-file", type=Path, default=None, help="AGILAB .env file to inspect.")
    parser.add_argument("--pip-audit-json", type=Path, default=None)
    parser.add_argument("--sbom-json", type=Path, default=None)
    parser.add_argument(
        "--artifact-max-age-days",
        type=int,
        default=DEFAULT_ARTIFACT_MAX_AGE_DAYS,
        help="Maximum accepted age for pip-audit/SBOM artifacts.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(list(argv) if argv is not None else None)
    report = build_report(
        profile=args.profile,
        env_file=args.env_file,
        pip_audit_json=args.pip_audit_json,
        sbom_json=args.sbom_json,
        artifact_max_age_days=args.artifact_max_age_days,
    )
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        _print_text(report)
    return 1 if args.strict and report["status"] != "pass" else 0


if __name__ == "__main__":
    raise SystemExit(main())
