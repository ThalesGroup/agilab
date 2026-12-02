#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
agilab local publisher for TestPyPI using ~/.pypirc.

Highlights
- Builds with uv (wheels and/or sdists). No pep517 shim.
- Per-package versions for published AGI components, bundles, and payload packages.
  Real PyPI never auto-bumps to .postN; choose an explicit new version instead.
  Public package hotfixes use YYYY.MM.DD.N. GitHub release tags use
  vYYYY.MM.DD_N for the same-day id. Use release-candidate versions or TestPyPI
  for release rehearsals; TestPyPI may auto-bump .postN for retries.
- Robust pyproject.toml editing with tomlkit (preserves formatting, trailing newline).
- TestPyPI twine auth from ~/.pypirc; CLI --username/--password are ONLY for cleanup/purge.
- PyPI deletion is handled separately by the exact, backed-up cleanup CLI.
- Publication never deletes PyPI releases.
- Optional yank previous versions on PyPI.
- Optional git tag (date-based), GitHub Release, and commit of version bumps.

Typical:
  uv run tools/pypi_publish.py --repo testpypi
  # Real PyPI publication must use .github/workflows/pypi-publish.yaml
  # with PyPI Trusted Publishing / OIDC.

Notes
- Real PyPI uploads are offloaded to the GitHub pypi-publish workflow only so
  published files show Trusted Publishing / OIDC provenance.
- Cleanup/purge uses PyPI web login and needs real account USER/PASS (not token).
"""

from __future__ import annotations

import argparse
import configparser
import contextlib
import glob
import hashlib
import json
import os
import pathlib
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timezone
from email.message import Message
from email.parser import Parser
from typing import Callable, Dict, List, Tuple
from html.parser import HTMLParser

try:
    from package_split_contract import (
        APP_PACKAGE_NAMES,
        ASSET_PACKAGE_NAMES,
        CORE_PACKAGE_NAMES,
        EXACT_INTERNAL_DEPENDENCY_PACKAGE_NAMES,
        PACKAGE_NAMES,
        PAGE_PACKAGE_NAMES,
        UMBRELLA_PACKAGE_CONTRACT,
        WHEEL_ONLY_PACKAGE_NAMES,
        package_by_name,
    )
except ModuleNotFoundError:  # pragma: no cover - used when imported as tools.pypi_publish
    from tools.package_split_contract import (
        APP_PACKAGE_NAMES,
        ASSET_PACKAGE_NAMES,
        CORE_PACKAGE_NAMES,
        EXACT_INTERNAL_DEPENDENCY_PACKAGE_NAMES,
        PACKAGE_NAMES,
        PAGE_PACKAGE_NAMES,
        UMBRELLA_PACKAGE_CONTRACT,
        WHEEL_ONLY_PACKAGE_NAMES,
        package_by_name,
    )

# third-party bootstrap (install if missing)
def _ensure_pkgs():
    need = []
    try:
        import tomlkit  # type: ignore  # noqa: F401
    except Exception:
        need.append("tomlkit")
    try:
        import packaging  # type: ignore  # noqa: F401
    except Exception:
        need.append("packaging")
    if need:
        subprocess.run([sys.executable, "-m", "pip", "install", "--upgrade", *need], check=True)

_ensure_pkgs()
from tomlkit import parse as toml_parse, dumps as toml_dumps  # type: ignore  # noqa: E402
from packaging.markers import default_environment  # type: ignore  # noqa: E402
from packaging.requirements import InvalidRequirement, Requirement  # type: ignore  # noqa: E402
from packaging.utils import canonicalize_name  # type: ignore  # noqa: E402
from packaging.version import Version, InvalidVersion  # type: ignore  # noqa: E402

try:
    import generate_component_coverage_badges as coverage_badges
except ModuleNotFoundError:  # Imported as tools.pypi_publish
    from tools import generate_component_coverage_badges as coverage_badges

try:
    from release_plan import impacted_release_package_names  # noqa: E402
except ModuleNotFoundError:  # pragma: no cover - used when imported as tools.pypi_publish
    from tools.release_plan import impacted_release_package_names  # noqa: E402

# upload-state flags (set by twine_upload)
UPLOAD_COLLISION_DETECTED: bool = False
UPLOAD_SUCCESS_COUNT: int = 0
UPLOAD_SKIPPED_EXISTING_COUNT: int = 0
VERSION_PATTERN = r"\d+\.\d+\.\d+(?:\.\d+)?(?:(?:a|b|rc)\d+)?(?:\.post\d+)?"
VERSION_RE = re.compile(rf"^{VERSION_PATTERN}$", re.IGNORECASE)


# ---------- CLI ----------
def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="Publish agilab wheels/sdists to (Test)PyPI using ~/.pypirc")

    # Destination
    ap.add_argument("--repo", choices=["testpypi", "pypi"], required=True, help="Target repo section in ~/.pypirc")

    # Build selection
    ap.add_argument("--dist", choices=["wheel", "sdist", "both"], default="both", help="What to build with uv (default: both)")

    # Behavior
    ap.add_argument("--skip-existing", action="store_true", default=True, help="Twine skip-existing (default on)")
    ap.add_argument("--retries", type=int, default=1, help="Twine upload retries (default: 1)")
    ap.add_argument("--dry-run", action="store_true", help="Plan only; print decisions and exit before build/upload")
    ap.add_argument(
        "--build-only",
        action="store_true",
        help=(
            "Build and verify distributions without upload, cleanup, git, or docs side effects. "
            "This supports an unprivileged build job followed by a credentialed "
            "artifact-only publisher."
        ),
    )
    ap.add_argument(
        "--packages",
        nargs="+",
        choices=ALL_PACKAGE_NAMES,
        help="Limit build/upload to the specified packages (default: all)"
    )
    ap.add_argument(
        "--impact-base-ref",
        help=(
            "When --packages is omitted, build/upload only packages changed since this "
            "git ref plus transitive exact-pin dependents."
        ),
    )
    ap.add_argument("--verbose", action="store_true", help="Verbose logging for cleanup")

    # Version control
    ap.add_argument(
        "--version",
        help=(
            "Explicit version 'X.Y.Z[.N][rcN][.postN]'. If omitted, base=UTC YYYY.MM.DD. "
            "Real PyPI refuses automatic .postN bumps when that version is already used; "
            ".postN is forbidden on public PyPI. Use package version YYYY.MM.DD.N "
            "and release tag vYYYY.MM.DD_N for same-day hotfixes."
        ),
    )

    # Cleanup / purge (web login)
    ap.add_argument("--purge-before", action="store_true", help="Disabled: use the separate exact cleanup CLI")
    ap.add_argument("--purge-after", action="store_true", help="Disabled: use the separate exact cleanup CLI")
    ap.add_argument("--cleanup-only", action="store_true", help="Disabled: use the separate exact cleanup CLI")
    ap.add_argument("--days", type=int, default=None, help="Cleanup: only delete releases in the last N days")
    ap.add_argument("--delete-project", action="store_true", help="Disabled: publication never deletes PyPI projects")
    # IMPORTANT: The following two are ONLY for cleanup/purge (not for twine)
    ap.add_argument("--username", help="Cleanup/Purge web-login username (NOT used for twine)")
    ap.add_argument("--password", help="Cleanup/Purge web-login password (NOT used for twine)")
    ap.add_argument("--cleanup-timeout", type=int, default=60, help="Cleanup timeout seconds (0 disables)")
    ap.add_argument("--skip-cleanup", action="store_true", help="Disable cleanup entirely")
    ap.add_argument(
        "--delete-pypi-release",
        action="append",
        default=[],
        metavar="VERSION",
        help=(
            "Disabled: use tools/pypi_release_retention.py with explicit package==version targets and verified backups."
        ),
    )
    ap.add_argument(
        "--delete-former-pypi-release",
        dest="delete_pypi_release",
        action="append",
        metavar="VERSION",
        help="Alias for --delete-pypi-release.",
    )

    # Yank
    ap.add_argument("--yank-previous", action="store_true", help="On PyPI, yank versions older than the chosen version")

    # Git
    ap.add_argument(
        "--local-coverage-receipt",
        help="Current-source local coverage receipt for a real tagged PyPI publication; never starts GitHub coverage",
    )
    ap.add_argument(
        "--git-tag",
        action="store_true",
        help="Create & push date tag (vYYYY.MM.DD[-N]) on PyPI",
    )
    ap.add_argument(
        "--git-commit-version",
        action="store_true",
        help="git add/commit pyproject version bumps",
    )
    ap.add_argument(
        "--git-reset-on-failure",
        action="store_true",
        help="On failure, git checkout -- pyproject files",
    )
    ap.add_argument(
        "--delete-former-github-release",
        action="store_true",
        help=(
            "After creating the current GitHub Release, delete the previous GitHub Release entry. "
            "The underlying git tag and PyPI files are kept."
        ),
    )

    # Docs
    ap.add_argument(
        "--gen-docs",
        action="store_true",
        help="Regenerate docs and sync the docs repository after publishing",
    )
    ap.add_argument(
        "--skip-release-preflight",
        dest="release_preflight",
        action="store_false",
        help="Skip the local release preflight before publishing (not allowed for real PyPI releases).",
    )

    # Preflight
    ap.add_argument("--no-pypirc-check", dest="pypirc_check", action="store_false", help="Skip ~/.pypirc preflight")

    if "--usage" in sys.argv:
        ap.print_help()
        sys.exit(0)

    return ap.parse_args()


@dataclass
class Cfg:
    repo: str
    dist: str
    skip_existing: bool
    retries: int
    dry_run: bool
    verbose: bool
    version: str | None
    purge_before: bool
    purge_after: bool
    cleanup_only: bool
    clean_days: int | None
    clean_delete_project: bool
    cleanup_user: str | None
    cleanup_pass: str | None
    cleanup_timeout: int
    skip_cleanup: bool
    yank_previous: bool
    git_tag: bool
    git_commit_version: bool
    git_reset_on_failure: bool
    pypirc_check: bool
    packages: list[str] | None
    gen_docs: bool
    impact_base_ref: str | None = None
    release_preflight: bool = True
    delete_former_github_release: bool = False
    delete_pypi_releases: list[str] | None = None
    build_only: bool = False
    local_coverage_receipt: str | None = None


def make_cfg(args: argparse.Namespace) -> Cfg:
    return Cfg(
        repo=args.repo,
        dist=args.dist,
        skip_existing=bool(args.skip_existing),
        retries=int(args.retries),
        dry_run=bool(args.dry_run),
        verbose=bool(args.verbose),
        version=args.version.strip().lstrip("v") if args.version else None,
        purge_before=bool(args.purge_before),
        purge_after=bool(args.purge_after),
        cleanup_only=bool(args.cleanup_only),
        clean_days=args.days,
        clean_delete_project=bool(args.delete_project),
        cleanup_user=args.username,
        cleanup_pass=args.password,
        cleanup_timeout=max(0, int(args.cleanup_timeout or 0)),
        skip_cleanup=bool(args.skip_cleanup),
        yank_previous=bool(args.yank_previous),
        git_tag=bool(args.git_tag),
        git_commit_version=bool(args.git_commit_version),
        git_reset_on_failure=bool(args.git_reset_on_failure),
        delete_former_github_release=bool(getattr(args, "delete_former_github_release", False)),
        pypirc_check=bool(getattr(args, "pypirc_check", True)),
        packages=list(args.packages) if getattr(args, "packages", None) else None,
        impact_base_ref=args.impact_base_ref.strip() if getattr(args, "impact_base_ref", None) else None,
        gen_docs=bool(getattr(args, "gen_docs", False)),
        release_preflight=bool(getattr(args, "release_preflight", True)),
        delete_pypi_releases=list(getattr(args, "delete_pypi_release", []) or []),
        build_only=bool(getattr(args, "build_only", False)),
        local_coverage_receipt=getattr(args, "local_coverage_receipt", None),
    )


# ---------- Repo layout (agilab) ----------
REPO_ROOT = pathlib.Path.cwd().resolve()

def _package_entry(package_name: str) -> Tuple[str, pathlib.Path, pathlib.Path]:
    package = package_by_name(package_name)
    project_dir = REPO_ROOT if package.project == "." else REPO_ROOT / package.project
    return package.name, REPO_ROOT / package.pyproject, project_dir


CORE: List[Tuple[str, pathlib.Path, pathlib.Path]] = [_package_entry(name) for name in CORE_PACKAGE_NAMES]
def page_libs() -> List[Tuple[str, pathlib.Path, pathlib.Path]]:
    return [entry for entry in (_package_entry(name) for name in PAGE_PACKAGE_NAMES) if entry[1].exists()]


def app_libs() -> List[Tuple[str, pathlib.Path, pathlib.Path]]:
    return [entry for entry in (_package_entry(name) for name in APP_PACKAGE_NAMES) if entry[1].exists()]


def publishable_libs() -> List[Tuple[str, pathlib.Path, pathlib.Path]]:
    libs: List[Tuple[str, pathlib.Path, pathlib.Path]] = []
    inserted_page_libs = False
    inserted_app_libs = False
    for entry in CORE:
        libs.append(entry)
        if entry[0] == "agi-env":
            libs.extend(page_libs())
            inserted_page_libs = True
        if entry[0] == "agi-core":
            libs.extend(app_libs())
            inserted_app_libs = True
    if not inserted_page_libs:
        libs.extend(page_libs())
    if not inserted_app_libs:
        libs.extend(app_libs())
    return libs


UMBRELLA = _package_entry(UMBRELLA_PACKAGE_CONTRACT.name)
ALL_PACKAGE_NAMES = [name for name, *_ in publishable_libs()] + [UMBRELLA[0]]
WHEEL_ONLY_PACKAGES = set(WHEEL_ONLY_PACKAGE_NAMES)

APPS_REPO_ENV_KEYS: tuple[str, ...] = ("APPS_REPOSITORY",)
DEFAULT_APPS_REPO_DIRNAME = "agilab-apps"
APPS_REPO_REMOTE_ENV = "APPS_REPOSITORY_REMOTE"
DOCS_REPO_REMOTE_ENV = "DOCS_REPOSITORY_REMOTE"
GITHUB_RELEASES_URL = "https://github.com/ThalesGroup/agilab/releases"
GITHUB_REPO = "ThalesGroup/agilab"
PUBLIC_RELEASE_METADATA_PATHS: tuple[str, ...] = (
    "CHANGELOG.md",
    "docs/.docs_source_mirror_stamp.json",
    "docs/source/index.rst",
    "docs/source/data/release_proof.toml",
    "docs/source/release-proof.rst",
)
GITHUB_RELEASE_URL_RE = re.compile(
    r"https://github\.com/ThalesGroup/agilab/releases/tag/v[0-9A-Za-z._-]+"
)
LATEST_PUBLIC_GITHUB_RELEASE_URL = "https://github.com/ThalesGroup/agilab/releases/latest"
LATEST_PUBLIC_GITHUB_RELEASE_LINK_RE = re.compile(
    rf"(?P<prefix>`latest public GitHub release\s*<)"
    rf"(?P<url>{GITHUB_RELEASE_URL_RE.pattern}|{re.escape(LATEST_PUBLIC_GITHUB_RELEASE_URL)})"
    r"(?P<suffix>>`__)"
)

PYPI_JSON = {
    "testpypi": "https://test.pypi.org/pypi/{name}/json",
    "pypi":     "https://pypi.org/pypi/{name}/json",
}
PYPI_SIMPLE = {
    "testpypi": "https://test.pypi.org/simple/{name}/",
    "pypi":     "https://pypi.org/simple/{name}/",
}

BADGE_PATTERN = re.compile(
    r"\[!\[PyPI version\]\(https://img\.shields\.io/[^)]+\)\]\(https://pypi\.org/project/[^)]+\)"
)


def builtin_app_pyprojects() -> List[pathlib.Path]:
    base = REPO_ROOT / "src/agilab" / "apps" / "builtin"
    if not base.exists():
        return []
    candidates = {
        path
        for pattern in ("*_project/pyproject.toml", "*_project/src/*_worker/pyproject.toml")
        for path in base.glob(pattern)
        if path.is_file()
    }
    return sorted(candidates)


def sync_builtin_app_versions(new_version: str, pins: Dict[str, str] | None = None) -> List[pathlib.Path]:
    updated: List[pathlib.Path] = []
    for pyproject_path in builtin_app_pyprojects():
        set_version_in_pyproject(pyproject_path, new_version)
        if pins:
            pin_internal_deps(pyproject_path, pins, operator=">=")
        rel = pyproject_path.relative_to(REPO_ROOT)
        print(f"[version] builtin app {rel}: {new_version}")
        updated.append(pyproject_path)
    return updated



# ---------- Utils ----------
def run(cmd: List[str], cwd: pathlib.Path | None = None, env: dict | None = None, timeout: int | None = None):
    print("+", " ".join(map(str, cmd)))
    merged = os.environ.copy()
    if env:
        merged.update(env)
    subprocess.run(cmd, cwd=str(cwd or REPO_ROOT), check=True, text=True, env=merged, timeout=timeout)


def assert_pypirc_has(repo_name: str):
    p = pathlib.Path.home() / ".pypirc"
    if not p.exists():
        sys.exit(f"ERROR: {p} not found. Create it with a [{repo_name}] section.")
    cfg = configparser.RawConfigParser()
    cfg.read(p)
    if not cfg.has_section(repo_name):
        sys.exit(f"ERROR: {p} missing section [{repo_name}]. Add it to use --repo {repo_name}.")


def read_cleanup_creds_from_pypirc(repo_name: str) -> tuple[str | None, str | None]:
    p = pathlib.Path.home() / ".pypirc"
    if not p.exists():
        return None, None
    cfg = configparser.RawConfigParser()
    cfg.read(p)
    section = f"{repo_name}_cleanup"
    if not cfg.has_section(section):
        return None, None
    username = (cfg.get(section, "username", fallback="") or "").strip() or None
    password = (cfg.get(section, "password", fallback="") or "").strip() or None
    return username, password


def cleanup_host(repo_name: str) -> str:
    return "https://test.pypi.org/" if repo_name == "testpypi" else "https://pypi.org/"


def cleanup_credentials(cfg: Cfg, *, required: bool = False) -> tuple[str, str] | None:
    pypirc_user, pypirc_pass = read_cleanup_creds_from_pypirc(cfg.repo)

    # precedence: CLI > env > ~/.pypirc cleanup section
    cleanup_user = (
        (cfg.cleanup_user or "").strip()
        or (os.environ.get("PYPI_USERNAME") or "").strip()
        or pypirc_user
        or ""
    )
    cleanup_pass = (
        (cfg.cleanup_pass or "").strip()
        or (os.environ.get("PYPI_CLEANUP_PASSWORD") or "").strip()
        or (os.environ.get("PYPI_PASSWORD") or "").strip()
        or pypirc_pass
        or ""
    )

    if not cleanup_user or not cleanup_pass:
        message = "cleanup web-login credentials via CLI, env, or ~/.pypirc are required; tokens won't work here."
        if required:
            raise SystemExit(f"ERROR: {message}")
        print(f"[cleanup] Skipping: requires {message}")
        return None
    if cleanup_user == "__token__" or str(cleanup_pass).startswith("pypi-"):
        message = "cleanup needs real account credentials, not an API token."
        if required:
            raise SystemExit(f"ERROR: {message}")
        print(f"[cleanup] Skipping: {message}")
        return None
    return cleanup_user, cleanup_pass


def exact_release_regex(version: str) -> str:
    try:
        normalized = str(Version(version.strip().lstrip("v")))
    except InvalidVersion as exc:
        raise SystemExit(f"ERROR: Invalid --delete-pypi-release version: {version!r}") from exc
    return f"^{re.escape(normalized)}$"


def load_doc(p: pathlib.Path):
    return toml_parse(p.read_text(encoding="utf-8"))


def save_doc(p: pathlib.Path, doc):
    out = toml_dumps(doc)
    # Keep trailing newline if original had it (nice for diffs)
    raw = p.read_text(encoding="utf-8") if p.exists() else ""
    if raw.endswith("\n") and not out.endswith("\n"):
        out += "\n"
    _write_release_text(p, out)


_name_pat = re.compile(r'^[A-Za-z0-9_.-]+')
def clean_name(name: str) -> str:
    m = _name_pat.match(str(name))
    return m.group(0) if m else str(name)


def sanitize_project_names(paths: List[pathlib.Path]):
    for p in paths:
        if not p.exists():
            continue
        doc = load_doc(p)
        proj = doc.get("project") or {}
        raw = str(proj.get("name", ""))
        cleaned = clean_name(raw)
        if raw and raw != cleaned:
            proj["name"] = cleaned
            doc["project"] = proj
            save_doc(p, doc)
            print(f"[fix] {p.relative_to(REPO_ROOT)}: '{raw}' -> '{cleaned}'")


# ---------- Version work ----------
def fetch_url_text(url: str, *, timeout: int = 10) -> str:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            return response.read().decode("utf-8", "ignore")
    except Exception as urllib_exc:
        curl = shutil.which("curl")
        if not curl:
            raise RuntimeError(f"{url}: {urllib_exc}") from urllib_exc
        try:
            proc = subprocess.run(
                [curl, "-fsSL", "--max-time", str(timeout), url],
                check=True,
                text=True,
                capture_output=True,
            )
            return proc.stdout
        except subprocess.CalledProcessError as curl_exc:
            raise RuntimeError(f"{url}: urllib={urllib_exc}; curl={curl_exc}") from curl_exc


def fetch_url_json(url: str, *, timeout: int = 10) -> dict:
    text = fetch_url_text(url, timeout=timeout)
    data = json.loads(text) or {}
    if not isinstance(data, dict):
        raise RuntimeError(f"{url}: expected JSON object")
    return data


class _SimpleVersionParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.versions: set[str] = set()

    def handle_data(self, data: str) -> None:
        self.versions |= set(re.findall(VERSION_PATTERN, data or "", flags=re.IGNORECASE))


def pypi_releases(name: str, repo_target: str) -> set[str]:
    url = PYPI_JSON[repo_target].format(name=name)
    releases: set[str] = set()

    try:
        data = fetch_url_json(url, timeout=10)
        releases |= set((data.get("releases") or {}).keys())
    except Exception as e:
        print(f"[warn] Could not fetch releases for {name} from {url}: {e}")

    simple_url = PYPI_SIMPLE[repo_target].format(name=name)

    try:
        html = fetch_url_text(simple_url, timeout=10)
        parser = _SimpleVersionParser()
        parser.feed(html)
        releases |= parser.versions
    except Exception as e:
        print(f"[warn] Could not fetch simple index for {name} from {simple_url}: {e}")

    if releases:
        return releases

    # Do NOT silently ignore; this commonly leads to version collisions later.
    return {"0.0.0.post0"}


def require_safe_pypi_release(cfg: Cfg) -> None:
    if cfg.delete_former_github_release and (cfg.repo != "pypi" or not cfg.git_tag):
        raise SystemExit(
            "ERROR: --delete-former-github-release requires --repo pypi --git-tag "
            "because it runs after the new GitHub Release has been created."
        )
    if cfg.repo != "pypi" or cfg.dry_run or cfg.cleanup_only or cfg.build_only:
        return
    missing: list[str] = []
    if not cfg.git_commit_version:
        missing.append("--git-commit-version")
    if not cfg.git_tag:
        missing.append("--git-tag")
    if not cfg.git_reset_on_failure:
        missing.append("--git-reset-on-failure")
    if missing:
        raise SystemExit(
            "ERROR: Real PyPI releases must run with "
            + ", ".join(missing)
            + " so the repo state, tag state, and rollback path stay aligned."
        )
    if not cfg.release_preflight:
        raise SystemExit(
            "ERROR: Real PyPI releases must keep the local release preflight enabled. "
            "Do not use --skip-release-preflight for a real PyPI publish."
        )


def is_post_release_version(version: str) -> bool:
    try:
        return Version(version).post is not None
    except InvalidVersion:
        return bool(re.search(r"(?:^|[._-])post\d+\Z", version, flags=re.IGNORECASE))


def require_public_post_release_policy(cfg: Cfg, package_versions: Dict[str, str]) -> None:
    """Reject public PyPI .postN releases; use YYYY.MM.DD.N hotfix versions instead."""

    if cfg.repo != "pypi" or cfg.cleanup_only:
        return
    post_versions = {
        package: version
        for package, version in sorted(package_versions.items())
        if is_post_release_version(version)
    }
    if not post_versions:
        return

    formatted = ", ".join(f"{package}={version}" for package, version in post_versions.items())
    raise SystemExit(
        "ERROR: Public PyPI .postN releases are forbidden for new AGILAB publications. "
        f"Selected post-release versions: {formatted}. Use a release candidate or TestPyPI for "
        "rehearsal, publish YYYY.MM.DD for a stable release, or publish package "
        "version YYYY.MM.DD.N with release tag vYYYY.MM.DD_N for a same-day hotfix."
    )


def release_preflight_profiles(cfg: Cfg) -> list[str]:
    if cfg.repo != "pypi" or cfg.dry_run or cfg.cleanup_only or not cfg.release_preflight:
        return []
    coverage = (
        []
        if release_local_coverage_required(cfg)
        else ["agi-env", "agi-core-combined", "agi-gui", "agi-web"]
    )
    return [
        *coverage,
        "docs",
        "installer",
        "shared-core-typing",
        "dependency-policy",
        "release-proof",
    ]


RELEASE_PREFLIGHT_COVERAGE_ARTIFACTS = (
    ".coverage",
    ".coverage.agi-env",
    ".coverage.agi-core-combined",
    ".coverage.agi-gui",
    ".coverage.agi-node",
    ".coverage.agi-cluster",
    "coverage-agi-env.xml",
    "coverage-agi-node.xml",
    "coverage-agi-cluster.xml",
    "coverage-agi-gui.xml",
    "coverage-agi-core.xml",
    "coverage-agilab.xml",
)


def clean_release_preflight_coverage_artifacts() -> None:
    """Remove stale local coverage artifacts before release workflow parity."""
    for rel_path in RELEASE_PREFLIGHT_COVERAGE_ARTIFACTS:
        path = REPO_ROOT / rel_path
        try:
            if path.is_dir():
                shutil.rmtree(path)
            else:
                path.unlink()
        except FileNotFoundError:
            pass


def run_release_preflight(cfg: Cfg) -> None:
    profiles = release_preflight_profiles(cfg)
    if not profiles:
        return
    if release_local_coverage_required(cfg):
        run_release_local_coverage_prerequisite(cfg)
    else:
        clean_release_preflight_coverage_artifacts()
    cmd = [
        "uv",
        "--preview-features",
        "extra-build-dependencies",
        "run",
        "python",
        "tools/workflow_parity.py",
    ]
    for profile in profiles:
        cmd.extend(["--profile", profile])
    print("[preflight] Running required local release preflight: " + ", ".join(profiles))
    run(cmd, cwd=REPO_ROOT)


def run_release_coverage_badge_refresh() -> None:
    """Refresh coverage badges from the release preflight XML before tagging."""

    print("[preflight] Refreshing release coverage badges from local coverage XML")
    coverage_badges.generate_badges(
        None, REPO_ROOT / "coverage-agilab.combined.xml", write_badge=_write_release_text
    )
    run([sys.executable, "tools/coverage_badge_guard.py"], cwd=REPO_ROOT)


def run_pre_upload_release_guard(
    cfg: Cfg,
    *,
    planned_tag: str | None,
    chosen_version: str,
    version_targets: list[str],
) -> None:
    """Prove release metadata is locally pushable before irreversible upload."""
    if cfg.repo != "pypi" or cfg.dry_run or cfg.cleanup_only:
        return
    if planned_tag is not None:
        validate_planned_docs_release(planned_tag)
    print(f"[preflight] Running pre-upload release metadata guard for {chosen_version}")
    run_release_preflight(cfg)
    if release_local_coverage_required(cfg):
        run([sys.executable, "tools/coverage_badge_guard.py"], cwd=REPO_ROOT)
    else:
        run_release_coverage_badge_refresh()
    run(
        [
            sys.executable,
            "tools/coverage_badge_guard.py",
            "--changed-only",
            "--allow-badge-only",
        ],
        cwd=REPO_ROOT,
    )


def release_local_coverage_required(cfg: Cfg) -> bool:
    return (
        cfg.repo == "pypi"
        and cfg.git_tag
        and not cfg.dry_run
        and not cfg.cleanup_only
        and not cfg.build_only
    )


def run_release_local_coverage_prerequisite(
    cfg: Cfg,
    *,
    verify_fn=None,
) -> None:
    """Require current-source local coverage proof; never dispatch portable CI."""
    if not release_local_coverage_required(cfg):
        return
    if verify_fn is None:
        if str(REPO_ROOT) not in sys.path:
            sys.path.insert(0, str(REPO_ROOT))
        from tools.testing.local_validation_receipt import verify_receipt

        verify_fn = verify_receipt
    receipt = pathlib.Path(
        cfg.local_coverage_receipt or "reports/local-validation/agilab-coverage.json"
    )
    if not receipt.is_absolute():
        receipt = REPO_ROOT / receipt
    result = verify_fn(receipt, root=REPO_ROOT)
    if (
        result.get("status") != "passed"
        or result.get("profiles", {}).get("coverage") != "passed"
    ):
        raise SystemExit(
            "ERROR: current-source local coverage receipt is missing, incomplete, failed or stale. "
            "Run ./dev flow coverage --receipt reports/local-validation/agilab-coverage.json "
            "after preparing the release source. No GitHub coverage workflow is dispatched."
        )
    print(
        "[preflight] Verified current-source local coverage, artifacts and runtime: "
        + str(receipt)
    )


EXTERNAL_INSTALL_PLATFORMS: tuple[str, ...] = (
    "x86_64-pc-windows-msvc",
    "x86_64-unknown-linux-gnu",
    "x86_64-apple-darwin",
    "aarch64-apple-darwin",
)

NON_APPLE_SILICON_MARKER_ENVS: dict[str, dict[str, str]] = {
    "windows-x64": {
        "os_name": "nt",
        "platform_machine": "AMD64",
        "platform_system": "Windows",
        "sys_platform": "win32",
    },
    "linux-x64": {
        "os_name": "posix",
        "platform_machine": "x86_64",
        "platform_system": "Linux",
        "sys_platform": "linux",
    },
    "macos-x64": {
        "os_name": "posix",
        "platform_machine": "x86_64",
        "platform_system": "Darwin",
        "sys_platform": "darwin",
    },
}
APPLE_SILICON_ONLY_REQUIREMENTS: set[str] = {"mlx", "mlx-lm"}


def _wheel_files(files: List[str]) -> list[pathlib.Path]:
    return sorted(pathlib.Path(file) for file in files if str(file).endswith(".whl"))


def _wheel_metadata(wheel_path: pathlib.Path) -> Message:
    with zipfile.ZipFile(wheel_path) as archive:
        metadata_paths = [name for name in archive.namelist() if name.endswith(".dist-info/METADATA")]
        if len(metadata_paths) != 1:
            raise SystemExit(
                f"ERROR: {wheel_path.name} must contain exactly one dist-info/METADATA file "
                f"for release dependency validation; found {len(metadata_paths)}."
            )
        return Parser().parsestr(archive.read(metadata_paths[0]).decode("utf-8", "replace"))


def _wheel_requires_dist(wheel_path: pathlib.Path) -> list[str]:
    return list(_wheel_metadata(wheel_path).get_all("Requires-Dist") or [])


def _external_install_profiles(wheels: list[pathlib.Path]) -> list[tuple[str, list[str]]]:
    """Keep the base matrix and activate advertised standard root-wheel extras."""
    base_arguments = [str(wheel) for wheel in wheels]
    profiles = [("base", base_arguments)]
    root_wheels: list[tuple[int, pathlib.Path, list[str]]] = []
    name_pattern = r"[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?"
    for index, wheel in enumerate(wheels):
        metadata = _wheel_metadata(wheel)
        names = metadata.get_all("Name") or []
        if len(names) != 1 or re.fullmatch(name_pattern, names[0].strip()) is None:
            raise SystemExit(f"ERROR: {wheel.name} must contain one valid Name for external install profile validation.")
        if canonicalize_name(names[0].strip()) != "agilab":
            continue
        advertised_extras: set[str] = set()
        for extra in metadata.get_all("Provides-Extra") or []:
            if re.fullmatch(name_pattern, extra.strip()) is None:
                raise SystemExit(f"ERROR: {wheel.name} contains an invalid Provides-Extra value {extra!r}.")
            normalized = canonicalize_name(extra.strip())
            if normalized in advertised_extras:
                raise SystemExit(f"ERROR: {wheel.name} contains duplicate Provides-Extra values for {normalized!r}.")
            advertised_extras.add(normalized)
        extras = [extra for extra in ("core", "ui", "notebook") if extra in advertised_extras]
        root_wheels.append((index, wheel, extras))
    if len(root_wheels) > 1:
        raise SystemExit("ERROR: External install profile validation requires at most one root agilab wheel.")
    if root_wheels and root_wheels[0][2]:
        index, wheel, extras = root_wheels[0]
        profile_arguments = base_arguments.copy()
        profile_arguments[index] = f"{wheel}[{','.join(extras)}]"
        profiles.append(("root-" + "-".join(extras), profile_arguments))
    return profiles


def _marker_env(overrides: dict[str, str]) -> dict[str, str]:
    env = default_environment()
    env.update(overrides)
    return env


def validate_wheel_external_machine_metadata(files: List[str]) -> None:
    """Catch platform-scoped dependency mistakes before a wheel reaches PyPI."""
    violations: list[str] = []
    for wheel_path in _wheel_files(files):
        for raw_requirement in _wheel_requires_dist(wheel_path):
            try:
                requirement = Requirement(raw_requirement)
            except InvalidRequirement as exc:
                violations.append(f"{wheel_path.name}: invalid Requires-Dist {raw_requirement!r}: {exc}")
                continue
            if requirement.name.lower() not in APPLE_SILICON_ONLY_REQUIREMENTS:
                continue
            for env_name, env_overrides in NON_APPLE_SILICON_MARKER_ENVS.items():
                marker = requirement.marker
                if marker is None or marker.evaluate(_marker_env(env_overrides)):
                    violations.append(
                        f"{wheel_path.name}: {requirement} must be excluded on {env_name}; "
                        "Apple MLX dependencies are only valid on darwin/arm64"
                    )

    if violations:
        raise SystemExit(
            "ERROR: release artifact dependency metadata is not external-machine safe:\n- "
            + "\n- ".join(violations)
        )


def run_pre_upload_external_install_guard(cfg: Cfg, files: List[str]) -> None:
    """Dry-run the built wheels against external install platforms before upload."""
    if cfg.repo != "pypi" or cfg.dry_run or cfg.cleanup_only:
        return
    wheels = _wheel_files(files)
    if not wheels:
        raise SystemExit("ERROR: Real PyPI release requires wheel artifacts for external install matrix validation.")

    validate_wheel_external_machine_metadata(files)
    profiles = _external_install_profiles(wheels)

    with tempfile.TemporaryDirectory(prefix="agilab-release-install-matrix-") as tmp_dir:
        tmp_root = pathlib.Path(tmp_dir)
        for platform in EXTERNAL_INSTALL_PLATFORMS:
            for profile, wheel_arguments in profiles:
                target = tmp_root / platform / profile
                print(f"[preflight] External install matrix guard: {platform} ({profile})")
                run(
                    [
                        "uv",
                        "pip",
                        "install",
                        "--dry-run",
                        "--target",
                        str(target),
                        "--python-version",
                        "3.13",
                        "--python-platform",
                        platform,
                        *wheel_arguments,
                    ],
                    cwd=REPO_ROOT,
                    timeout=300,
                )


def split_base_and_post(ver: str) -> Tuple[str, int | None]:
    m = re.match(r"^(.*?)(?:\.post(\d+))?$", ver)
    if not m:
        return ver, None
    base, postn = m.groups()
    return base, (int(postn) if postn is not None else None)


def normalize_base(v: str) -> str:
    base, _ = split_base_and_post(v)
    return base


def safe_ver(x: str) -> Version:
    try:
        return Version(x)
    except InvalidVersion:
        return Version("0")


def versions_equivalent(left: str, right: str) -> bool:
    try:
        return Version(left) == Version(right)
    except InvalidVersion:
        return left == right


def release_exists(candidate: str, releases: set[str]) -> bool:
    return any(versions_equivalent(candidate, release) for release in releases)


def max_base_across_packages(package_names: List[str], repo_target: str) -> str:
    all_versions = set()
    for n in package_names:
        all_versions |= pypi_releases(n, repo_target)
    if not all_versions:
        return datetime.now(timezone.utc).strftime("%Y.%m.%d")  # seed by date
    bases = {normalize_base(v) for v in all_versions if v}
    return max(bases, key=safe_ver)


def latest_existing_release(package_names: List[str], repo_target: str) -> str | None:
    latest: str | None = None
    for name in package_names:
        releases = {v for v in pypi_releases(name, repo_target) if v and v != "0.0.0.post0"}
        if not releases:
            continue
        candidate = max(releases, key=safe_ver)
        if latest is None or safe_ver(candidate) > safe_ver(latest):
            latest = candidate
    return latest


def next_free_post_for_all(package_names: List[str], repo_target: str, base: str) -> str:
    per_pkg = {n: pypi_releases(n, repo_target) for n in package_names}

    # start beyond current max .post across all pkgs
    k_start = 1
    for releases in per_pkg.values():
        max_post = 0
        release_parts = [split_base_and_post(release) for release in releases]
        if any(post is None and versions_equivalent(release_base, base) for release_base, post in release_parts):
            max_post = 0
        for release_base, post in release_parts:
            if versions_equivalent(release_base, base) and post is not None and post > max_post:
                max_post = post
        k_start = max(k_start, max_post + 1)

    k = k_start
    while True:
        cand = f"{base}.post{k}"
        if all(not release_exists(cand, per_pkg[name]) for name in package_names):
            return cand
        k += 1


def _raise_pypi_auto_post_disabled(version: str, repo_target: str, collisions: Dict[str, List[str]] | None = None) -> None:
    collision_lines = []
    for package, releases in sorted((collisions or {}).items()):
        if releases:
            collision_lines.append(f"{package}: {', '.join(releases)}")
    detail = f" Existing releases: {'; '.join(collision_lines)}." if collision_lines else ""
    raise SystemExit(
        f"ERROR: {repo_target} release version {version} is already used. "
        "Automatic .postN PyPI version bumps are disabled; choose an explicit new release version."
        f"{detail}"
    )


def compute_unified_version(core_names: List[str], repo_target: str, base_version: str | None) -> Tuple[str, Dict[str, List[str]]]:
    collisions: Dict[str, List[str]] = {n: [] for n in core_names}

    if base_version:
        provided = base_version
        provided_base = normalize_base(provided)
        existing_by_pkg = {n: pypi_releases(n, repo_target) for n in core_names}
        provided_in_use = any(
            versions_equivalent(provided, release)
            for rels in existing_by_pkg.values()
            for release in rels
        )
        if not provided_in_use:
            chosen = provided
            base = provided_base
        else:
            base = provided_base
            for name, releases in existing_by_pkg.items():
                collisions[name] = sorted(
                    {release for release in releases if versions_equivalent(provided, release)},
                    key=safe_ver,
                )
            if repo_target == "pypi":
                _raise_pypi_auto_post_disabled(provided, repo_target, collisions)
            chosen = next_free_post_for_all(core_names, repo_target, base)
    else:
        today_base = datetime.now(timezone.utc).strftime("%Y.%m.%d")
        latest = latest_existing_release(core_names, repo_target)
        latest_base = normalize_base(latest) if latest else None
        base = (
            latest_base
            if latest_base is not None and safe_ver(latest_base) > safe_ver(today_base)
            else today_base
        )
        if repo_target == "pypi":
            existing_by_pkg = {n: pypi_releases(n, repo_target) for n in core_names}
            for name, releases in existing_by_pkg.items():
                collisions[name] = sorted(
                    {
                        release
                        for release in releases
                        if versions_equivalent(normalize_base(release), base)
                    },
                    key=safe_ver,
                )
            if any(collisions.values()):
                _raise_pypi_auto_post_disabled(base, repo_target, collisions)
            chosen = base
        else:
            # TestPyPI is often reused during release rehearsals, so keep .postN there.
            chosen = next_free_post_for_all(core_names, repo_target, base)

    latest = latest_existing_release(core_names, repo_target)
    if latest is not None and safe_ver(chosen) < safe_ver(latest):
        raise SystemExit(
            f"ERROR: Computed version {chosen} is lower than existing release "
            f"{latest} on {repo_target}. Choose an explicit --version >= the latest release."
        )

    # report collisions that influenced bump
    for n in core_names:
        rels = pypi_releases(n, repo_target)
        hits: List[str] = []
        for v in rels:
            b, post = split_base_and_post(v)
            if not versions_equivalent(b, base):
                continue
            if post is None or safe_ver(v) < safe_ver(chosen):
                hits.append(v)
        collisions[n] = sorted(set(hits), key=safe_ver)

    return chosen, collisions


def compute_package_versions(
    targets: List[Tuple[str, pathlib.Path, pathlib.Path]],
    repo_target: str,
    explicit_version: str | None,
) -> Tuple[Dict[str, str], Dict[str, List[str]]]:
    versions: Dict[str, str] = {}
    collisions: Dict[str, List[str]] = {}
    for name, toml_path, _project_dir in targets:
        if explicit_version is not None:
            chosen, package_collisions = compute_unified_version([name], repo_target, explicit_version)
            versions[name] = chosen
            collisions.update(package_collisions)
            continue

        chosen = get_version_from_pyproject(toml_path)
        versions[name] = chosen
        releases = pypi_releases(name, repo_target)
        hits = sorted(release for release in releases if versions_equivalent(chosen, release))
        if hits:
            collisions[name] = hits
        latest = latest_existing_release([name], repo_target)
        if latest is not None and safe_ver(chosen) < safe_ver(latest):
            raise SystemExit(
                f"ERROR: {name} pyproject version {chosen} is lower than existing release "
                f"{latest} on {repo_target}. Choose a version >= the latest release."
            )
    return versions, collisions


def primary_release_version(package_versions: Dict[str, str]) -> str:
    for package_name in (UMBRELLA[0], "agi-core", "agi-pages", "agi-apps"):
        version = package_versions.get(package_name)
        if version:
            return version
    try:
        return next(iter(package_versions.values()))
    except StopIteration as exc:
        raise SystemExit("ERROR: no packages selected for release") from exc


_REQUIREMENT_PREFIX_RE = re.compile(
    r"^(?P<prefix>\s*[A-Za-z0-9_.-]+(?:\s*\[[^\]]*\])?)(?P<specifiers>.*)$"
)
_LOWER_BOUND_TOKEN_RE = re.compile(
    r"^(?P<leading>\s*)(?P<operator>>=|>)(?P<spacing>\s*)"
    r"(?P<version>[^,\s]+)(?P<trailing>\s*)$"
)


def _raise_requirement_floor(raw_requirement: str, target_version: str) -> str:
    """Raise one compatible requirement floor without discarding its other clauses."""

    requirement = Requirement(raw_requirement)
    if requirement.url is not None:
        raise ValueError(
            f"cannot raise the release floor of direct-URL requirement {raw_requirement!r}"
        )

    target = Version(target_version)
    requirement_text, marker_separator, marker_text = raw_requirement.partition(";")
    match = _REQUIREMENT_PREFIX_RE.fullmatch(requirement_text)
    if match is None:  # pragma: no cover - Requirement already validated the common syntax
        raise ValueError(f"cannot locate requirement specifiers in {raw_requirement!r}")

    specifier_text = match.group("specifiers")
    tokens = specifier_text.split(",") if specifier_text.strip() else []
    lower_bounds: list[tuple[int, str, Version, re.Match[str]]] = []
    for index, token in enumerate(tokens):
        token_match = _LOWER_BOUND_TOKEN_RE.fullmatch(token)
        if token_match is None:
            continue
        lower_bounds.append(
            (
                index,
                token_match.group("operator"),
                Version(token_match.group("version")),
                token_match,
            )
        )

    if lower_bounds:
        index, operator, current_floor, token_match = max(
            lower_bounds,
            key=lambda item: (item[2], item[1] == ">"),
        )
        if current_floor > target or (current_floor == target and operator == ">"):
            raise ValueError(
                f"selected release {requirement.name}=={target_version} is excluded by "
                f"asset requirement {raw_requirement!r}"
            )
        if current_floor == target:
            return raw_requirement
        tokens[index] = (
            f"{token_match.group('leading')}>={token_match.group('spacing')}"
            f"{target_version}{token_match.group('trailing')}"
        )
        updated_specifiers = ",".join(tokens)
    else:
        stripped_specifiers = specifier_text.rstrip()
        trailing_space = specifier_text[len(stripped_specifiers):]
        separator = "," if stripped_specifiers else ""
        updated_specifiers = (
            f"{stripped_specifiers}{separator}>={target_version}{trailing_space}"
        )

    marker_suffix = f"{marker_separator}{marker_text}" if marker_separator else ""
    updated_requirement = (
        f"{match.group('prefix')}{updated_specifiers}{marker_suffix}"
    )
    parsed_updated = Requirement(updated_requirement)
    if not parsed_updated.specifier.contains(target, prereleases=True):
        raise ValueError(
            f"selected release {requirement.name}=={target_version} is excluded by "
            f"asset requirement {raw_requirement!r}"
        )
    return updated_requirement


def raise_selected_internal_dependency_floors(
    pyproject_path: pathlib.Path,
    selected_release_versions: Dict[str, str],
) -> bool:
    """Raise asset floors only for internal dependencies in this release set."""

    if not pyproject_path.exists() or not selected_release_versions:
        return False
    internal_names = {canonicalize_name(name) for name in PACKAGE_NAMES}
    selected_versions = {
        canonicalize_name(name): version
        for name, version in selected_release_versions.items()
        if canonicalize_name(name) in internal_names
    }
    if not selected_versions:
        return False

    doc = load_doc(pyproject_path)
    proj = doc.get("project") or {}
    changed = False

    def _raise_seq(seq):
        nonlocal changed
        updated = []
        for dependency in seq:
            raw_dependency = str(dependency)
            requirement = Requirement(raw_dependency)
            target_version = selected_versions.get(canonicalize_name(requirement.name))
            if target_version is None:
                updated.append(raw_dependency)
                continue
            raised = _raise_requirement_floor(raw_dependency, target_version)
            changed = changed or raised != raw_dependency
            updated.append(raised)
        return updated

    if "dependencies" in proj and proj["dependencies"] is not None:
        proj["dependencies"] = _raise_seq(proj["dependencies"])
    if "optional-dependencies" in proj and proj["optional-dependencies"] is not None:
        for group, dependencies in list(proj["optional-dependencies"].items()):
            proj["optional-dependencies"][group] = _raise_seq(dependencies)

    if changed:
        doc["project"] = proj
        save_doc(pyproject_path, doc)
    return changed


def pin_internal_deps_for_package(
    package_name: str,
    pyproject_path: pathlib.Path,
    pins: Dict[str, str],
    *,
    selected_release_versions: Dict[str, str] | None = None,
) -> bool:
    if package_name in EXACT_INTERNAL_DEPENDENCY_PACKAGE_NAMES:
        return pin_internal_deps(pyproject_path, pins)
    if package_name in ASSET_PACKAGE_NAMES:
        return raise_selected_internal_dependency_floors(
            pyproject_path,
            selected_release_versions or {},
        )
    return False


# ---------- TOML ops ----------
def get_version_from_pyproject(pyproject_path: str | pathlib.Path) -> str:
    p = pathlib.Path(pyproject_path)
    if not p.exists():
        raise RuntimeError(f"pyproject not found: {p}")
    raw = p.read_text(encoding="utf-8")
    doc = toml_parse(raw)
    try:
        return str(doc["project"]["version"])
    except KeyError as exc:
        raise RuntimeError(f"[project].version missing in {p}") from exc


def set_version_in_pyproject(pyproject_path: str | pathlib.Path, new_version: str) -> None:
    """
    Robustly set [project].version using tomlkit (preserves formatting/comments/EOL).
    If missing, insert after 'name' if present, else at top of [project].
    """
    p = pathlib.Path(pyproject_path)
    if not p.exists():
        raise RuntimeError(f"pyproject not found: {p}")

    raw = p.read_text(encoding="utf-8")
    try:
        doc = toml_parse(raw)
    except Exception as e:
        raise RuntimeError(f"Failed to parse TOML in {p}: {e}")

    if "project" not in doc:
        raise RuntimeError(f"[project] section not found in {p}")
    proj = doc["project"]

    if "version" in proj:
        proj["version"] = str(new_version)
    else:
        # Insert after 'name' if exists for nicer ordering
        try:
            keys = list(proj.keys())
            if "name" in proj:
                idx = keys.index("name") + 1
            else:
                idx = 0
            proj.insert(idx, "version", str(new_version))
        except Exception:
            proj["version"] = str(new_version)

    doc["project"] = proj
    save_doc(p, doc)


def pin_internal_deps(pyproject_path: pathlib.Path, pins: Dict[str, str], *, operator: str = "==") -> bool:
    if not pyproject_path.exists():
        return False
    doc = load_doc(pyproject_path)
    proj = doc.get("project") or {}
    changed = False

    def _pin_seq(seq):
        nonlocal changed
        out = []
        for dep in seq:
            s = str(dep)
            parts = s.split(";", 1)
            left, marker = parts[0].strip(), (";" + parts[1] if len(parts) == 2 else "")
            m = re.match(r"^([A-Za-z0-9_.-]+)(\[[^\]]+\])?", left)
            if m:
                pkg, extras = m.group(1), (m.group(2) or "")
                if pkg in pins:
                    s = f"{pkg}{extras}{operator}{pins[pkg]}{marker}"
                    changed = True
            out.append(s)
        return out

    if "dependencies" in proj and proj["dependencies"] is not None:
        proj["dependencies"] = _pin_seq(proj["dependencies"])
    if "optional-dependencies" in proj and proj["optional-dependencies"] is not None:
        for g, arr in list(proj["optional-dependencies"].items()):
            proj["optional-dependencies"][g] = _pin_seq(arr)

    if changed:
        doc["project"] = proj
        save_doc(pyproject_path, doc)
    return changed


# ---------- README badge helpers ----------
def shields_badge(_version: str, package_name: str) -> str:
    return (
        f"[![PyPI version](https://img.shields.io/pypi/v/{package_name}.svg?cacheSeconds=300)]"
        f"(https://pypi.org/project/{package_name}/)"
    )


def static_badge_path(package_name: str) -> pathlib.Path:
    return REPO_ROOT / "badges" / f"pypi-version-{package_name}.svg"


def render_static_badge_svg(version: str) -> str:
    version_text = f"v{version}"
    left_width = 38
    right_width = max(87, int(round(len(version_text) * 6.2 + 15)))
    total_width = left_width + right_width
    value_x = left_width + right_width / 2

    def _fmt(value: float) -> str:
        return str(int(value)) if float(value).is_integer() else f"{value:.1f}"

    return "\n".join(
        [
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{total_width}" height="20" role="img" aria-label="pypi: {version_text}">',
            '<linearGradient id="b" x2="0" y2="100%">',
            '  <stop offset="0" stop-color="#fff" stop-opacity=".7"/>',
            '  <stop offset=".1" stop-opacity=".1"/>',
            '  <stop offset=".9" stop-opacity=".3"/>',
            '  <stop offset="1" stop-opacity=".5"/>',
            '</linearGradient>',
            '<mask id="a">',
            f'  <rect width="{total_width}" height="20" rx="3" fill="#fff"/>',
            '</mask>',
            '<g mask="url(#a)">',
            f'  <rect width="{left_width}" height="20" fill="#555"/>',
            f'  <rect x="{left_width}" width="{right_width}" height="20" fill="#0a7aca"/>',
            f'  <rect width="{total_width}" height="20" fill="url(#b)"/>',
            '</g>',
            '<g fill="#fff" text-anchor="middle" font-family="DejaVu Sans,Verdana,Geneva,sans-serif" font-size="11">',
            '  <text x="19" y="15" fill="#010101" fill-opacity=".3">pypi</text>',
            '  <text x="19" y="14">pypi</text>',
            f'  <text x="{_fmt(value_x)}" y="15" fill="#010101" fill-opacity=".3">{version_text}</text>',
            f'  <text x="{_fmt(value_x)}" y="14">{version_text}</text>',
            '</g>',
            '</svg>',
            '',
        ]
    )


def update_badge(readme_path: pathlib.Path, package_name: str, version: str) -> bool:
    if not readme_path.exists():
        return False
    text = readme_path.read_text(encoding="utf-8")
    replacement = shields_badge(version, package_name)
    if BADGE_PATTERN.search(text):
        new_text = BADGE_PATTERN.sub(replacement, text, count=1)
    else:
        return False
    if new_text == text:
        return False
    _write_release_text(readme_path, new_text)
    rel = readme_path.relative_to(REPO_ROOT)
    print(f"[badge] {rel}: set PyPI badge to {version}")
    return True


def update_static_badge(svg_path: pathlib.Path, version: str) -> bool:
    if not svg_path.exists():
        return False
    rendered = render_static_badge_svg(version)
    current = svg_path.read_text(encoding="utf-8")
    if current == rendered:
        return False
    _write_release_text(svg_path, rendered)
    rel = svg_path.relative_to(REPO_ROOT)
    print(f"[badge] {rel}: set static PyPI badge to {version}")
    return True


def update_selected_badges(selected_core: List[Tuple[str, pathlib.Path, pathlib.Path]], include_umbrella: bool):
    touched = False
    for name, toml_path, project_dir in selected_core:
        readme = project_dir / "README.md"
        if not toml_path.exists():
            continue
        version = get_version_from_pyproject(toml_path)
        touched |= update_badge(readme, name, version)
        touched |= update_static_badge(static_badge_path(name), version)
    if include_umbrella:
        umbrella_toml = UMBRELLA[1]
        if umbrella_toml.exists():
            version = get_version_from_pyproject(umbrella_toml)
            readme = UMBRELLA[2] / "README.md"
            touched |= update_badge(readme, UMBRELLA[0], version)
            touched |= update_static_badge(static_badge_path(UMBRELLA[0]), version)
    return touched


def update_release_badge_for_project(
    package_name: str,
    toml_path: pathlib.Path,
    project_dir: pathlib.Path,
    *,
    include_static_badge: bool = True,
) -> bool:
    if not toml_path.exists():
        return False
    version = get_version_from_pyproject(toml_path)
    touched = update_badge(project_dir / "README.md", package_name, version)
    if include_static_badge:
        touched |= update_static_badge(static_badge_path(package_name), version)
    return touched


@dataclass(frozen=True)
class _ReleaseFileImage:
    content: bytes | None
    fingerprint: tuple | None
    parent_identity: tuple[int, int] | None


class ReleaseFileState(dict):
    """Preimages and ownership established only by controlled release writes."""

    def __init__(self):
        super().__init__()
        self.original_images: dict[pathlib.Path, _ReleaseFileImage] = {}
        self.owned_images: dict[pathlib.Path, _ReleaseFileImage] = {}


class ReleaseFileConflictError(RuntimeError):
    """A release write or rollback refused to replace unowned current state."""


_ACTIVE_RELEASE_JOURNAL: ContextVar[ReleaseFileState | None] = ContextVar(
    "publisher_release_file_journal", default=None
)


def _release_metadata_identity(metadata):
    # Keep fields stable across our temporary-file rename, including owner/mode.
    return (
        metadata.st_dev, metadata.st_ino, metadata.st_size,
        metadata.st_mtime_ns, metadata.st_mode, metadata.st_uid, metadata.st_gid,
    )


def _release_parent_identity(path: pathlib.Path) -> tuple[int, int]:
    parent = path.parent
    metadata = parent.lstat()
    if (
        not stat.S_ISDIR(metadata.st_mode)
        or parent.is_symlink()
        or getattr(parent, "is_junction", lambda: False)()
    ):
        raise ReleaseFileConflictError(f"release parent is not a regular directory: {parent}")
    return metadata.st_dev, metadata.st_ino


def _release_fingerprint(metadata, content: bytes) -> tuple:
    return (*_release_metadata_identity(metadata), hashlib.sha256(content).hexdigest())


def _capture_release_file(path: pathlib.Path) -> _ReleaseFileImage:
    try:
        parent_identity = _release_parent_identity(path)
    except FileNotFoundError:
        return _ReleaseFileImage(None, None, None)
    try:
        before = path.lstat()
    except FileNotFoundError:
        if _release_parent_identity(path) != parent_identity:
            raise ReleaseFileConflictError(f"release parent changed: {path.parent}")
        return _ReleaseFileImage(None, None, parent_identity)
    if not stat.S_ISREG(before.st_mode):
        raise ReleaseFileConflictError(f"release path is not a regular file: {path}")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    with os.fdopen(os.open(path, flags), "rb") as handle:
        opened = os.fstat(handle.fileno())
        if _release_metadata_identity(opened) != _release_metadata_identity(before):
            raise ReleaseFileConflictError(f"release file changed while opened: {path}")
        content = handle.read()
        finished = os.fstat(handle.fileno())
    after = path.lstat()
    if (
        _release_metadata_identity(after) != _release_metadata_identity(before)
        or _release_metadata_identity(finished) != _release_metadata_identity(before)
        or _release_parent_identity(path) != parent_identity
    ):
        raise ReleaseFileConflictError(f"release file changed while read: {path}")
    return _ReleaseFileImage(content, _release_fingerprint(after, content), parent_identity)


def _replace_release_bytes(
    path: pathlib.Path,
    content: bytes,
    expected: _ReleaseFileImage,
    journal: ReleaseFileState | None = None,
) -> _ReleaseFileImage:
    # The caller retains source/resource custody across comparison and replace.
    # These checks detect observed replacement; they are not filesystem CAS.
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.release-", dir=path.parent
    )
    temporary = pathlib.Path(temporary_name)
    temporary_identity = None
    try:
        with os.fdopen(descriptor, "wb") as handle:
            opened = os.fstat(handle.fileno())
            temporary_identity = opened.st_dev, opened.st_ino
            if expected.fingerprint is not None:
                os.chmod(temporary, stat.S_IMODE(expected.fingerprint[4]))
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
            owned = _ReleaseFileImage(
                content,
                _release_fingerprint(os.fstat(handle.fileno()), content),
                expected.parent_identity,
            )
        if _capture_release_file(path) != expected:
            raise ReleaseFileConflictError(f"release file changed concurrently: {path}")
        prior_owned = journal.owned_images.get(path) if journal is not None else None
        if journal is not None:
            # Record our exact temporary inode before publishing it.
            journal.owned_images[path] = owned
        try:
            os.replace(temporary, path)
        except OSError:
            # A known pre-publication failure must retain earlier write custody.
            # Keep the new evidence if replacement may have occurred.
            if journal is not None:
                with contextlib.suppress(OSError, ReleaseFileConflictError):
                    if _capture_release_file(path) == expected:
                        if prior_owned is None:
                            journal.owned_images.pop(path, None)
                        else:
                            journal.owned_images[path] = prior_owned
            raise
        if _capture_release_file(path) != owned:
            raise ReleaseFileConflictError(f"release file was replaced during publication: {path}")
        return owned
    finally:
        try:
            current = temporary.lstat()
        except FileNotFoundError:
            pass
        else:
            if (current.st_dev, current.st_ino) == temporary_identity:
                temporary.unlink()


def _write_release_bytes(path: pathlib.Path, content: bytes) -> None:
    path = pathlib.Path(path).absolute()
    current = _capture_release_file(path)
    journal = _ACTIVE_RELEASE_JOURNAL.get()
    if journal is not None and path not in journal.original_images:
        # Do not expand rollback custody after a generator/callback has run.
        journal = None
    if journal is not None:
        expected = journal.owned_images.get(path, journal.original_images[path])
        if (
            expected.content is None
            and expected.parent_identity is None
            and current.content is None
        ):
            # A controlled helper may have created missing parent directories.
            # The leaf must still be absent; rollback never removes directories.
            expected = current
        if current != expected:
            raise ReleaseFileConflictError(f"release file changed concurrently: {path}")
    else:
        expected = current
    if current.content != content:
        _replace_release_bytes(path, content, expected, journal)


def _write_release_text(path: pathlib.Path, text: str) -> None:
    _write_release_bytes(path, text.replace("\n", os.linesep).encode("utf-8"))


def capture_release_file_state(paths: List[str]) -> Dict[pathlib.Path, bytes | None]:
    snapshot = ReleaseFileState()
    for rel_path in paths:
        path = (REPO_ROOT / rel_path).absolute()
        image = _capture_release_file(path)
        snapshot[path] = image.content
        snapshot.original_images[path] = image
    return snapshot


def restore_release_file_state(snapshot: Dict[pathlib.Path, bytes | None]) -> None:
    conflicts = []
    for path, content in snapshot.items():
        path = pathlib.Path(path).absolute()
        if isinstance(snapshot, ReleaseFileState) and path not in snapshot.owned_images:
            continue
        try:
            if not isinstance(snapshot, ReleaseFileState) and content is None:
                try:
                    path.lstat()
                except FileNotFoundError:
                    continue
            current = _capture_release_file(path)
            if not isinstance(snapshot, ReleaseFileState):
                if current.content != content:
                    raise ReleaseFileConflictError("plain snapshot has no write ownership")
                continue
            original = snapshot.original_images[path]
            owned = snapshot.owned_images[path]
            if current == original:
                snapshot.owned_images[path] = current
                continue
            if current != owned:
                raise ReleaseFileConflictError("release postimage changed concurrently")
            if content is None:
                if current.content is not None:
                    path.unlink()
                restored = _capture_release_file(path)
                if restored.content is not None:
                    raise ReleaseFileConflictError("release path reappeared during rollback")
            elif current.content == content:
                restored = current
            else:
                restored = _replace_release_bytes(path, content, current)
            snapshot.owned_images[path] = restored
        except (OSError, ReleaseFileConflictError):
            conflicts.append(str(path))
    if conflicts:
        raise ReleaseFileConflictError(
            "release rollback preserved concurrent or unowned paths; inspect and "
            "recover them explicitly: " + ", ".join(conflicts)
        )


class CanonicalDocsManualRecoveryRequiredError(RuntimeError):
    """Raised after canonical mutation begins and automatic rollback is unsafe."""


@contextlib.contextmanager
def defer_sigint(label: str):
    interrupted = {"value": False}
    previous_handler = signal.getsignal(signal.SIGINT)

    def _handler(signum, frame):
        interrupted["value"] = True
        print(f"[signal] Deferring interrupt during {label}; stopping once it completes.")

    signal.signal(signal.SIGINT, _handler)
    try:
        yield interrupted
    finally:
        signal.signal(signal.SIGINT, previous_handler)


# ---------- Build ----------
def uv_build_project(project_dir: pathlib.Path, dist_kind: str):
    # clean
    for sub in ("dist", "build"):
        d = project_dir / sub
        if d.exists():
            shutil.rmtree(d)
    for egg in project_dir.rglob("*.egg-info"):
        shutil.rmtree(egg, ignore_errors=True)

    # build with uv
    if dist_kind in ("wheel", "both"):
        run(["uv", "build", "--project", str(project_dir), "--wheel"], cwd=project_dir)
    if dist_kind in ("sdist", "both"):
        run(["uv", "build", "--project", str(project_dir), "--sdist"], cwd=project_dir)


def effective_dist_kind(package_name: str, requested: str) -> str:
    """Return the build artifact kind supported by a published package."""
    if package_name in WHEEL_ONLY_PACKAGES:
        if requested == "sdist":
            raise SystemExit(
                f"ERROR: {package_name} is wheel-only by package policy. "
                "Use --dist wheel or --dist both."
            )
        if requested == "both":
            return "wheel"
    return requested


def uv_build_repo_root(dist_kind: str):
    for sub in ("dist", "build"):
        d = REPO_ROOT / sub
        if d.exists():
            shutil.rmtree(d)
    if dist_kind in ("wheel", "both"):
        run(["uv", "build", "--wheel"], cwd=REPO_ROOT)
    if dist_kind in ("sdist", "both"):
        run(["uv", "build", "--sdist"], cwd=REPO_ROOT)


def dist_files(project_dir: pathlib.Path) -> List[str]:
    return sorted(glob.glob(str((project_dir / "dist" / "*").resolve())))


def dist_files_root() -> List[str]:
    return sorted(glob.glob(str((REPO_ROOT / "dist" / "*").resolve())))


# ---------- Twine ----------
def twine_check(files: List[str]):
    if not files:
        raise SystemExit("No artifacts to check")
    run([sys.executable, "-m", "twine", "check", *files], cwd=REPO_ROOT)


def twine_upload(files: List[str], repo: str, skip_existing: bool, retries: int):
    global UPLOAD_COLLISION_DETECTED, UPLOAD_SUCCESS_COUNT, UPLOAD_SKIPPED_EXISTING_COUNT
    if not files:
        raise SystemExit("No artifacts to upload")
    if repo == "pypi":
        raise SystemExit(
            "ERROR: Real PyPI uploads are offloaded to the GitHub pypi-publish workflow. "
            "Use the workflow so PyPI files are uploaded via Trusted Publishing/OIDC."
        )
    UPLOAD_COLLISION_DETECTED = False
    UPLOAD_SUCCESS_COUNT = 0
    UPLOAD_SKIPPED_EXISTING_COUNT = 0
    print(f"+ twine upload -r {repo} ({len(files)} files)")
    base_cmd = [sys.executable, "-m", "twine", "upload", "--non-interactive", "-r", repo, "--verbose"]
    if skip_existing:
        base_cmd.append("--skip-existing")

    def _is_reuse_output(s: str) -> bool:
        s = (s or "").lower()
        keys = [
            "this filename has already been used",
            "file name has already been used",
            "file already exists",
            "filename already exists",
            "400 bad request",
            "409 conflict",
        ]
        return any(k in s for k in keys)

    for f in files:
        cmd = base_cmd + [f]
        fname = os.path.basename(f)
        for attempt in range(1, int(retries) + 1):
            proc = subprocess.run(
                cmd, cwd=str(REPO_ROOT), text=True, capture_output=True, env=os.environ.copy()
            )
            out = (proc.stdout or "") + (proc.stderr or "")
            if proc.returncode == 0:
                UPLOAD_SUCCESS_COUNT += 1
                print(f"[upload] uploaded: {fname}")
                break
            # returncode != 0
            if skip_existing and _is_reuse_output(out):
                UPLOAD_COLLISION_DETECTED = True
                UPLOAD_SKIPPED_EXISTING_COUNT += 1
                print(f"[upload] skipped existing (already on server): {fname}")
                # continue with next file without failing
                break
            if attempt >= retries:
                if out.strip():
                    print(out)
                raise subprocess.CalledProcessError(proc.returncode, cmd, output=proc.stdout, stderr=proc.stderr)
            print(f"[upload] error on {fname} (attempt {attempt}/{retries}); retrying...")
    print(
        f"[upload] summary: uploaded={UPLOAD_SUCCESS_COUNT} "
        f"skipped_existing={UPLOAD_SKIPPED_EXISTING_COUNT} total={len(files)} repo={repo}"
    )

# ---------- Cleanup/Purge (web login) ----------
def cleanup_leave_latest(cfg: Cfg, packages: list[str]):
    if cfg.skip_cleanup:
        return
    raise SystemExit("ERROR: broad PyPI cleanup is disabled; use tools/pypi_release_retention.py with explicit --delete-release, verified backups and --confirm-delete")


def delete_exact_pypi_releases(cfg: Cfg, packages: list[str]) -> None:
    if not cfg.delete_pypi_releases or cfg.skip_cleanup:
        return
    raise SystemExit("ERROR: PyPI deletion is separate from publication; use tools/pypi_release_retention.py with explicit --delete-release, verified backups and --confirm-delete")


# ---------- Yank ----------
def yank_previous_versions(cfg: Cfg, packages: list[str], chosen: str):
    if cfg.repo != "pypi":
        return
    print(f"[yank] Attempting to yank versions older than {chosen} on {cfg.repo}")
    for name in packages:
        rels = sorted(pypi_releases(name, cfg.repo), key=safe_ver)
        for v in rels:
            if safe_ver(v) < safe_ver(chosen):
                cmd = [sys.executable, "-m", "twine", "yank", "-r", cfg.repo, name, v, "-y"]
                try:
                    run(cmd, cwd=REPO_ROOT)
                    print(f"[yank] Yanked {name} {v}")
                except Exception as e:
                    print(f"[yank] warning: could not yank {name} {v}: {e}")


# ---------- Symlink handling (umbrella) ----------
def remove_symlinks_for_umbrella() -> list[tuple[pathlib.Path, str, bool]]:
    """
    Remove only top-level symlinks under src/agilab/apps and src/agilab/apps-pages.
    Return list to restore (path, target, is_dir).
    """
    removed: list[tuple[pathlib.Path, str, bool]] = []
    for rel in ("src/agilab/apps", "src/agilab/apps-pages"):
        base = REPO_ROOT / rel
        if not base.exists():
            continue
        try:
            for p in base.iterdir():
                if p.is_symlink():
                    try:
                        target = os.readlink(str(p))
                    except OSError:
                        target = ""
                    is_dir = p.is_dir()
                    print(f"[symlink] removing {p}")
                    p.unlink(missing_ok=True)
                    removed.append((p, target, is_dir))
        except Exception:
            pass
    return removed


def restore_symlinks(entries: list[tuple[pathlib.Path, str, bool]]):
    for path, target, is_dir in entries:
        try:
            if not target:
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            os.symlink(target, path, target_is_directory=is_dir)
            print(f"[symlink] restored {path} -> {target}")
        except Exception as e:
            print(f"[symlink] warning: failed to restore {path}: {e}")


# ---------- Git ----------
def _tag_exists(tag: str, repo: pathlib.Path = REPO_ROOT) -> bool:
    try:
        subprocess.run(
            ["git", "rev-parse", "-q", "--verify", f"refs/tags/{tag}"],
            cwd=str(repo),
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except subprocess.CalledProcessError:
        return False


def compute_date_tag() -> str:
    base = datetime.now(timezone.utc).strftime("%Y.%m.%d")
    tag = base
    n = 2
    while _tag_exists(f"v{tag}"):
        tag = f"{base}-{n}"
        n += 1
    return tag


def hotfix_release_tag_base(version: str) -> str | None:
    match = re.fullmatch(r"(\d{4}\.\d{1,2}\.\d{1,2})\.(\d+)", version.strip())
    if not match:
        return None
    return f"{match.group(1)}_{match.group(2)}"


def compute_release_tag_for_version(version: str) -> str:
    base = hotfix_release_tag_base(version)
    if base is None:
        return compute_date_tag()
    tag = base
    n = 2
    while _tag_exists(f"v{tag}"):
        tag = f"{base}-{n}"
        n += 1
    return tag


def _is_git_repo(path: pathlib.Path) -> bool:
    try:
        subprocess.run(
            ["git", "rev-parse", "--git-dir"],
            cwd=str(path),
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return True
    except (subprocess.CalledProcessError, FileNotFoundError, NotADirectoryError):
        return False


def _candidate_repo_paths(env_keys: tuple[str, ...], default_dirname: str) -> List[Tuple[str, pathlib.Path]]:
    candidates: List[Tuple[str, pathlib.Path]] = []
    for key in env_keys:
        value = os.environ.get(key)
        if value:
            candidates.append((f"env:{key}", pathlib.Path(value).expanduser()))
    default_path = (REPO_ROOT.parent / default_dirname).expanduser()
    candidates.append(("default", default_path))
    return candidates


def find_apps_repository() -> Tuple[pathlib.Path | None, str | None]:
    for source, raw_path in _candidate_repo_paths(APPS_REPO_ENV_KEYS, DEFAULT_APPS_REPO_DIRNAME):
        try:
            resolved = raw_path.resolve()
        except FileNotFoundError:
            resolved = raw_path
        if not resolved.exists():
            if source.startswith("env:"):
                print(f"[git] apps repository path '{resolved}' from {source.split(':',1)[1]} does not exist; skipping")
            continue
        if not _is_git_repo(resolved):
            if source.startswith("env:"):
                print(f"[git] apps repository path '{resolved}' from {source.split(':',1)[1]} is not a git repository; skipping")
            continue
        return resolved, source
    return None, None


def _sync_docs_source_module():
    try:
        from tools import sync_docs_source
    except ModuleNotFoundError:  # pragma: no cover - direct tools/ execution
        import sync_docs_source  # type: ignore[no-redef]
    return sync_docs_source


def _git_repository_root_for_path(path: pathlib.Path) -> pathlib.Path | None:
    try:
        completed = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=str(path),
            check=True,
            text=True,
            capture_output=True,
        )
    except (subprocess.CalledProcessError, FileNotFoundError, NotADirectoryError):
        pass
    else:
        root = (completed.stdout or "").strip()
        if completed.returncode == 0 and root:
            return pathlib.Path(root).resolve()

    # Keep the injected predicate fallback for callers/tests that provide a
    # virtual repository detector instead of a real Git checkout.
    candidates: list[pathlib.Path] = []
    for candidate in (path, *path.parents):
        if _is_git_repo(candidate):
            candidates.append(candidate)
        elif candidates:
            break
    return candidates[-1] if candidates else None


def _find_docs_repository_details() -> tuple[
    pathlib.Path | None,
    pathlib.Path | None,
    str | None,
]:
    # Validate stale overrides without discovering a private sibling or coupling
    # a public release to its files, commits or tags.
    try:
        _sync_docs_source_module().canonical_source_configuration(REPO_ROOT)
    except ValueError as exc:
        raise SystemExit(f"ERROR: {exc}") from exc
    return None, None, None


def find_docs_repository() -> Tuple[pathlib.Path | None, str | None]:
    docs_repo, _source_path, origin = _find_docs_repository_details()
    return docs_repo, origin


def _canonical_source_for_docs_repository(docs_repo: pathlib.Path) -> pathlib.Path:
    try:
        if pathlib.Path(docs_repo).resolve() != REPO_ROOT.resolve():
            raise ValueError("external documentation repositories are disabled")
        return _sync_docs_source_module().require_public_docs_source(
            REPO_ROOT / "docs" / "source", REPO_ROOT
        )
    except ValueError as exc:
        raise SystemExit(f"ERROR: {exc}") from exc


def require_conventional_docs_generation_source(
    docs_repo: pathlib.Path,
    canonical_source: pathlib.Path,
) -> None:
    """Require the only output root understood by the canonical generator."""

    conventional_source = docs_repo / "docs" / "source"
    try:
        matches_generator_root = os.path.samefile(
            canonical_source,
            conventional_source,
        )
    except (FileNotFoundError, OSError):
        matches_generator_root = False
    if not matches_generator_root:
        raise SystemExit(
            "ERROR: --gen-docs requires the canonical docs source to be the "
            "generator-owned <docs-repository>/docs/source directory; "
            f"resolved source={canonical_source}, expected={conventional_source}. "
            "Remove --gen-docs or configure the conventional source before publishing."
        )


def _git_status_paths(repo: pathlib.Path) -> list[str]:
    proc = subprocess.run(
        ["git", "status", "--porcelain=v1", "-z", "--untracked-files=all"],
        cwd=str(repo),
        check=True,
        text=True,
        capture_output=True,
    )
    paths: list[str] = []
    records = proc.stdout.split("\0")
    index = 0
    while index < len(records):
        record = records[index]
        index += 1
        if not record:
            continue
        if len(record) < 4 or record[2] != " ":
            raise RuntimeError(f"unexpected git status record: {record!r}")
        status = record[:2]
        paths.append(record[3:])
        if "R" in status or "C" in status:
            if index >= len(records) or not records[index]:
                raise RuntimeError(f"missing source path for git status record: {record!r}")
            paths.append(records[index])
            index += 1
    return sorted(set(paths))


def _docs_repo_release_path_prefix(repo: pathlib.Path) -> str:
    source = _canonical_source_for_docs_repository(repo)
    try:
        relative_source = source.resolve().relative_to(repo.resolve())
    except ValueError as exc:
        raise SystemExit(
            "ERROR: canonical docs source is outside its Git repository: "
            f"source={source} repository={repo}"
        ) from exc
    normalized = relative_source.as_posix().strip("/")
    if not normalized or normalized == ".":
        raise SystemExit(
            "ERROR: canonical docs source cannot be the repository root; "
            f"got {source}"
        )
    return normalized + "/"


def _is_docs_repo_release_path(path: str, *, repo: pathlib.Path) -> bool:
    prefix = _docs_repo_release_path_prefix(repo)
    return path == prefix.rstrip("/") or path.startswith(prefix)


def _git_upstream(repo: pathlib.Path) -> str | None:
    proc = subprocess.run(
        ["git", "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"],
        cwd=str(repo),
        check=False,
        text=True,
        capture_output=True,
    )
    if proc.returncode != 0:
        return None
    upstream = proc.stdout.strip()
    return upstream or None


def _git_ahead_behind(repo: pathlib.Path, upstream: str) -> tuple[int, int]:
    proc = subprocess.run(
        ["git", "rev-list", "--left-right", "--count", f"{upstream}...HEAD"],
        cwd=str(repo),
        check=True,
        text=True,
        capture_output=True,
    )
    left_count, right_count = proc.stdout.strip().split()
    behind = int(left_count)
    ahead = int(right_count)
    return ahead, behind


def _git_commit_paths(repo: pathlib.Path, revision: str) -> list[str]:
    proc = subprocess.run(
        [
            "git",
            "diff-tree",
            "--no-renames",
            "--no-commit-id",
            "--name-only",
            "-z",
            "-r",
            revision,
        ],
        cwd=str(repo),
        check=True,
        text=True,
        capture_output=True,
    )
    return [path for path in proc.stdout.split("\0") if path]


def _git_commit_summary(repo: pathlib.Path, revision: str) -> str:
    proc = subprocess.run(
        ["git", "show", "-s", "--format=%h %s", revision],
        cwd=str(repo),
        check=True,
        text=True,
        capture_output=True,
    )
    return proc.stdout.strip()


def _unpublished_non_release_commits(repo: pathlib.Path, upstream: str) -> list[str]:
    proc = subprocess.run(
        ["git", "rev-list", "--reverse", f"{upstream}..HEAD"],
        cwd=str(repo),
        check=True,
        text=True,
        capture_output=True,
    )
    non_release: list[str] = []
    for revision in [line.strip() for line in proc.stdout.splitlines() if line.strip()]:
        paths = _git_commit_paths(repo, revision)
        if not paths or any(
            not _is_docs_repo_release_path(path, repo=repo) for path in paths
        ):
            non_release.append(_git_commit_summary(repo, revision))
    return non_release


def ensure_docs_repo_push_ready(repo: pathlib.Path) -> None:
    upstream = _git_upstream(repo)
    if not upstream:
        raise SystemExit(
            f"ERROR: docs repository '{repo}' has no upstream branch; "
            "refusing to push release-managed docs from an ambiguous branch."
        )

    ahead, behind = _git_ahead_behind(repo, upstream)
    if behind:
        raise SystemExit(
            f"ERROR: docs repository '{repo}' is behind {upstream} by {behind} commit(s). "
            "Rebase or replay the docs release from an up-to-date clean checkout before publishing."
        )

    if ahead:
        non_release = _unpublished_non_release_commits(repo, upstream)
        if non_release:
            raise SystemExit(
                f"ERROR: docs repository '{repo}' has unpublished non-docs commits outside "
                f"release-managed {_docs_repo_release_path_prefix(repo)}; refusing to "
                "push the docs release branch: "
                + ", ".join(non_release)
            )


def ensure_docs_repo_release_ready(repo: pathlib.Path) -> list[str]:
    dirty_paths = _git_status_paths(repo)
    if not dirty_paths:
        return []
    release_paths = [
        path for path in dirty_paths if _is_docs_repo_release_path(path, repo=repo)
    ]
    unrelated_paths = [
        path for path in dirty_paths if not _is_docs_repo_release_path(path, repo=repo)
    ]
    if unrelated_paths:
        raise SystemExit(
            "ERROR: docs repository has dirty paths outside release-managed "
            f"{_docs_repo_release_path_prefix(repo)}; "
            "refusing to create a mixed-scope release commit: "
            + ", ".join(sorted(unrelated_paths))
        )
    return release_paths


def ensure_docs_repo_prepublication_ready(repo: pathlib.Path, cfg: Cfg) -> list[str]:
    """Fail before release mutation if the canonical docs repo cannot finalize."""

    release_paths = ensure_docs_repo_release_ready(repo)
    if cfg.repo == "pypi" and cfg.git_tag and not cfg.dry_run:
        ensure_docs_repo_push_ready(repo)
    return release_paths


def _create_tag_in_repo(repo_path: pathlib.Path, tag_ref: str, release_label: str, remote: str):
    run(["git", "tag", "-a", tag_ref, "-m", f"Release {release_label}"], cwd=repo_path)
    run(["git", "push", remote, tag_ref], cwd=repo_path)


def create_and_push_tag(tag: str, *, include_apps_repo: bool = True, include_docs_repo: bool = False):
    tag_ref = f"v{tag}"
    _create_tag_in_repo(REPO_ROOT, tag_ref, tag, "origin")
    print(f"[git] created and pushed {tag_ref}")

    if include_apps_repo:
        apps_repo, source = find_apps_repository()
        if not apps_repo:
            print("[git] apps repository not found; skipping secondary tag")
        else:
            apps_remote = os.environ.get(APPS_REPO_REMOTE_ENV, "origin")
            if _tag_exists(tag_ref, apps_repo):
                print(f"[git] apps repository '{apps_repo}' already has {tag_ref}; skipping secondary tag push")
            else:
                try:
                    _create_tag_in_repo(apps_repo, tag_ref, tag, apps_remote)
                except subprocess.CalledProcessError as exc:
                    raise SystemExit(
                        f"ERROR: failed to tag apps repository at {apps_repo} ({apps_remote}): {exc}"
                    ) from exc
                print(f"[git] created and pushed {tag_ref} in apps repository ({apps_repo})")

    if include_docs_repo:
        docs_repo, source = find_docs_repository()
        if not docs_repo:
            print("[git] docs repository not found; skipping docs tag")
            return
        dirty_release_paths = ensure_docs_repo_release_ready(docs_repo)
        if dirty_release_paths:
            raise SystemExit(
                f"ERROR: docs repository '{docs_repo}' has uncommitted release-managed docs paths: "
                + ", ".join(sorted(dirty_release_paths))
            )
        docs_remote = os.environ.get(DOCS_REPO_REMOTE_ENV, "origin")
        if _tag_exists(tag_ref, docs_repo):
            print(f"[git] docs repository '{docs_repo}' already has {tag_ref}; skipping docs tag push")
            return
        try:
            _create_tag_in_repo(docs_repo, tag_ref, tag, docs_remote)
        except subprocess.CalledProcessError as exc:
            raise SystemExit(
                f"ERROR: failed to tag docs repository at {docs_repo} ({docs_remote}): {exc}"
            ) from exc
        print(f"[git] created and pushed {tag_ref} in docs repository ({docs_repo})")


def github_release_notes(chosen_version: str, package_names: list[str]) -> str:
    packages = ", ".join(package_names)
    return (
        f"Published AGILAB {chosen_version} to PyPI.\n\n"
        f"Packages: {packages}\n"
    )


def create_or_update_github_release(tag: str, chosen_version: str, package_names: list[str]) -> None:
    tag_ref = tag if tag.startswith("v") else f"v{tag}"
    gh = shutil.which("gh")
    if not gh:
        raise SystemExit(
            "ERROR: GitHub Release creation requires the GitHub CLI ('gh'). "
            "Install gh or create the release manually before considering the PyPI release complete."
        )

    title = f"AGILAB {chosen_version}"
    notes = github_release_notes(chosen_version, package_names)
    view = subprocess.run(
        [gh, "release", "view", tag_ref],
        cwd=str(REPO_ROOT),
        check=False,
        text=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    if view.returncode == 0:
        run([gh, "release", "edit", tag_ref, "--title", title, "--notes", notes, "--latest"], cwd=REPO_ROOT)
        print(f"[github] updated GitHub Release {tag_ref}")
        return

    run(
        [
            gh,
            "release",
            "create",
            tag_ref,
            "--title",
            title,
            "--notes",
            notes,
            "--verify-tag",
            "--latest",
        ],
        cwd=REPO_ROOT,
    )
    print(f"[github] created GitHub Release {tag_ref}")


def delete_former_github_release(current_tag: str, *, limit: int = 20) -> str | None:
    current_ref = current_tag if current_tag.startswith("v") else f"v{current_tag}"
    gh = shutil.which("gh")
    if not gh:
        raise SystemExit(
            "ERROR: --delete-former-github-release requires the GitHub CLI ('gh'). "
            "Install gh or delete the former GitHub Release manually."
        )

    proc = subprocess.run(
        [gh, "release", "list", "--limit", str(limit), "--json", "tagName"],
        cwd=str(REPO_ROOT),
        check=False,
        text=True,
        capture_output=True,
    )
    if proc.returncode != 0:
        raise SystemExit(
            "ERROR: could not list GitHub Releases before deleting the former release: "
            + (proc.stderr or proc.stdout or "").strip()
        )

    try:
        releases = json.loads(proc.stdout or "[]")
    except json.JSONDecodeError as exc:
        raise SystemExit(f"ERROR: could not parse GitHub Release list JSON: {exc}") from exc

    former_ref = None
    for release in releases:
        tag_name = str((release or {}).get("tagName") or "").strip()
        if tag_name and tag_name != current_ref:
            former_ref = tag_name
            break

    if former_ref is None:
        print(f"[github] no former GitHub Release found to delete before {current_ref}")
        return None

    run([gh, "release", "delete", former_ref, "--yes"], cwd=REPO_ROOT)
    print(f"[github] deleted former GitHub Release {former_ref}; tag kept")
    return former_ref


def github_release_url(tag: str) -> str:
    tag_ref = tag if tag.startswith("v") else f"v{tag}"
    return f"{GITHUB_RELEASES_URL}/tag/{tag_ref}"


def _write_text_if_changed(path: pathlib.Path, text: str) -> bool:
    old = path.read_text(encoding="utf-8") if path.exists() else ""
    if old == text:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    _write_release_text(path, text)
    return True


def _replace_latest_release_url(text: str, release_url: str) -> str:
    try:
        match = _latest_public_github_release_link(text)
    except ValueError as exc:
        raise SystemExit(f"ERROR: docs/source/index.rst {exc}") from exc
    if match.group("url") == LATEST_PUBLIC_GITHUB_RELEASE_URL:
        # The landing page may use stable navigation; release proof pins the tag.
        return text
    return text[: match.start("url")] + release_url + text[match.end("url") :]


def _latest_public_github_release_link(text: str) -> re.Match[str]:
    matches = list(LATEST_PUBLIC_GITHUB_RELEASE_LINK_RE.finditer(text))
    if len(matches) != 1:
        raise ValueError(
            "must contain exactly one managed `latest public GitHub release "
            "<https://github.com/ThalesGroup/agilab/releases/latest>`__ link "
            "or its pinned /tag/v... form; "
            f"found {len(matches)}"
        )
    return matches[0]


def sync_docs_source_mirror(source: pathlib.Path) -> None:
    """Validate the public source; importing another repository is disabled."""
    try:
        _sync_docs_source_module().require_public_docs_source(source, REPO_ROOT)
    except ValueError as exc:
        raise SystemExit(f"ERROR: {exc}") from exc


def update_docs_index_release_link(tag: str) -> None:
    release_url = github_release_url(tag)
    try:
        configuration = _sync_docs_source_module().canonical_source_configuration(REPO_ROOT)
    except ValueError as exc:
        raise SystemExit(f"ERROR: {exc}") from exc
    public_index = configuration.path / "index.rst"
    if not public_index.is_file():
        raise SystemExit(f"ERROR: public docs index not found: {public_index}")
    text = public_index.read_text(encoding="utf-8")
    if _write_text_if_changed(public_index, _replace_latest_release_url(text, release_url)):
        print(f"[docs] updated public latest release link: {public_index}")


def validate_planned_docs_release(tag: str) -> None:
    """Validate a future release using only this checkout's public docs."""
    try:
        canonical_source = _sync_docs_source_module().canonical_source_configuration(REPO_ROOT).path
    except ValueError as exc:
        raise SystemExit(f"ERROR: {exc}") from exc
    canonical_index = canonical_source / "index.rst"
    if not canonical_index.is_file():
        raise SystemExit(
            f"ERROR: public docs index not found before publication: {canonical_index}"
        )
    planned_index = _replace_latest_release_url(
        canonical_index.read_text(encoding="utf-8"),
        github_release_url(tag),
    )
    if _latest_public_github_release_link(planned_index).group("url") not in (
        github_release_url(tag), LATEST_PUBLIC_GITHUB_RELEASE_URL
    ):
        raise SystemExit(
            "ERROR: public docs index cannot represent the planned release tag: "
            f"{tag}"
        )

    ok, message = _sync_docs_source_module().verify_target_mirror_integrity(canonical_source)
    if not ok:
        raise SystemExit(
            "ERROR: public docs integrity must pass before release metadata is "
            f"prepared: {message}"
        )


def _format_package_list(package_names: list[str]) -> str:
    quoted = [f"`{name}`" for name in package_names]
    if not quoted:
        return "the selected packages"
    if len(quoted) == 1:
        return quoted[0]
    if len(quoted) == 2:
        return f"{quoted[0]} and {quoted[1]}"
    return ", ".join(quoted[:-1]) + f", and {quoted[-1]}"


def _release_date_from_tag(tag: str) -> str:
    tag_body = tag[1:] if tag.startswith("v") else tag
    date_part = tag_body.split("-", 1)[0]
    match = re.fullmatch(r"(\d{4})\.(\d{1,2})\.(\d{1,2})", date_part)
    if not match:
        return datetime.now(timezone.utc).strftime("%Y-%m-%d")
    year, month, day = (int(part) for part in match.groups())
    return f"{year:04d}-{month:02d}-{day:02d}"


def _release_changed_notes(package_names: list[str], chosen_version: str) -> str:
    packages = _format_package_list(package_names)
    return (
        f"- Published AGILAB `{chosen_version}` to PyPI for {packages}.\n"
        "- Updated release metadata so public docs, changelog, PyPI, and GitHub "
        "Releases point to the same source tag.\n"
        "- Kept release follow-up available through the explicit "
        "workflow_dispatch release workflow; pushing a tag does not trigger it.\n"
    )


def _merge_release_changed_notes(
    unreleased_body: str,
    *,
    package_names: list[str],
    chosen_version: str,
) -> str:
    body = unreleased_body.strip()
    notes = _release_changed_notes(package_names, chosen_version)
    if not body:
        return f"### Changed\n\n{notes}"

    changed_heading = re.search(r"^### Changed[ \t]*\n", body, flags=re.MULTILINE)
    if changed_heading:
        return (
            body[: changed_heading.end()]
            + "\n"
            + notes
            + body[changed_heading.end() :].lstrip("\n")
        ).rstrip()
    return f"{body}\n\n### Changed\n\n{notes}".rstrip()


def _consume_unreleased_body(text: str) -> tuple[str, str]:
    unreleased_re = re.compile(
        r"^(?P<heading>## Unreleased[^\n]*\n)(?P<body>.*?)(?=^## \[|\Z)",
        re.MULTILINE | re.DOTALL,
    )
    match = unreleased_re.search(text)
    if not match:
        return text, ""
    body = match.group("body").strip()
    cleared = (
        text[: match.start()]
        + match.group("heading").rstrip()
        + "\n\n"
        + text[match.end() :]
    )
    return cleared, body


def _changelog_section(
    chosen_version: str,
    tag: str,
    package_names: list[str],
    *,
    unreleased_body: str = "",
) -> str:
    release_url = github_release_url(tag)
    release_date = _release_date_from_tag(tag)
    release_notes = _merge_release_changed_notes(
        unreleased_body,
        package_names=package_names,
        chosen_version=chosen_version,
    )
    return (
        f"## [{chosen_version}] - {release_date}\n\n"
        f"GitHub Release: {release_url}\n\n"
        f"{release_notes}\n"
    )


def update_changelog_release_entry(chosen_version: str, tag: str, package_names: list[str]) -> None:
    path = REPO_ROOT / "CHANGELOG.md"
    if not path.exists():
        print("[release] CHANGELOG.md not found; skipping changelog release entry")
        return

    text = path.read_text(encoding="utf-8")
    heading_re = re.compile(
        rf"^## \[{re.escape(chosen_version)}\] - .+?(?=^## \[|\Z)",
        re.MULTILINE | re.DOTALL,
    )
    if heading_re.search(text):
        # Repair runs must not erase detailed notes already recorded for the
        # release or consume newer work that has since entered Unreleased.
        updated = text
    else:
        text, unreleased_body = _consume_unreleased_body(text)
        section = _changelog_section(
            chosen_version,
            tag,
            package_names,
            unreleased_body=unreleased_body,
        )
        first_heading = re.search(r"^## \[", text, flags=re.MULTILINE)
        if first_heading:
            updated = text[: first_heading.start()] + section + "\n" + text[first_heading.start():]
        else:
            updated = text.rstrip() + "\n\n" + section

    link_ref = f"[{chosen_version}]: {github_release_url(tag)}"
    link_re = re.compile(rf"^\[{re.escape(chosen_version)}\]: .*$", re.MULTILINE)
    if link_re.search(updated):
        updated = link_re.sub(link_ref, updated, count=1)
    elif updated.endswith("\n"):
        updated += link_ref + "\n"
    else:
        updated += "\n" + link_ref + "\n"

    if _write_text_if_changed(path, updated):
        print(f"[release] updated changelog entry for {chosen_version}")


def update_public_demo_release_test(tag: str) -> None:
    path = REPO_ROOT / "test/test_public_demo_links.py"
    if not path.exists():
        print("[release] public demo link test not found; skipping latest release constant")
        return
    tag_ref = tag if tag.startswith("v") else f"v{tag}"
    text = path.read_text(encoding="utf-8")
    updated, count = re.subn(
        r'^LATEST_RELEASE_URL = f"\{RELEASES_URL\}/tag/v[^"]+"$',
        f'LATEST_RELEASE_URL = f"{{RELEASES_URL}}/tag/{tag_ref}"',
        text,
        count=1,
        flags=re.MULTILINE,
    )
    if count == 0:
        manifest_backed = (
            'LATEST_RELEASE_URL = _release_proof_manifest()["release"]["github_release_url"]'
            in text
        )
        if manifest_backed:
            print("[release] latest release test derives from release_proof.toml")
            return
        raise SystemExit(f"ERROR: could not update LATEST_RELEASE_URL in {path}")
    if _write_text_if_changed(path, updated):
        print(f"[release] updated latest release test constant to {tag_ref}")


def update_release_proof_references_in_source(tag: str, docs_source: pathlib.Path) -> None:
    tag_ref = tag if tag.startswith("v") else f"v{tag}"
    release_url = github_release_url(tag_ref)
    script = REPO_ROOT / "tools" / "release_proof_report.py"
    if not script.exists():
        raise SystemExit(f"ERROR: release proof report script not found: {script}")

    run(
        [
            sys.executable,
            str(script),
            "--docs-source",
            str(docs_source),
            "--refresh-from-local",
            "--github-release-tag",
            tag_ref,
            "--github-release-url",
            release_url,
            "--render",
            "--check",
            "--compact",
        ],
        cwd=REPO_ROOT,
    )


def update_release_proof_references(tag: str) -> None:
    public_source = REPO_ROOT / "docs/source"
    manifest = public_source / "data/release_proof.toml"
    if not manifest.exists():
        raise SystemExit(f"ERROR: public release proof manifest not found: {manifest}")
    update_release_proof_references_in_source(tag, public_source)


def update_public_docs_mirror_stamp_from_current_tree() -> None:
    try:
        public_source = _sync_docs_source_module().require_public_docs_source(
            REPO_ROOT / "docs/source", REPO_ROOT
        )
    except ValueError as exc:
        raise SystemExit(f"ERROR: {exc}") from exc
    script = REPO_ROOT / "tools" / "sync_docs_source.py"
    if not public_source.exists() or not script.exists():
        return
    run(
        [
            sys.executable,
            str(script),
            "--target",
            str(public_source),
            "--write-target-only-stamp",
            "--quiet",
        ],
        cwd=REPO_ROOT,
    )


def update_public_release_references(tag: str, chosen_version: str, package_names: list[str]) -> None:
    update_docs_index_release_link(tag)
    update_static_badge(static_badge_path(UMBRELLA[0]), chosen_version)
    update_changelog_release_entry(chosen_version, tag, package_names)
    update_release_proof_references(tag)
    update_public_docs_mirror_stamp_from_current_tree()


def assert_public_docs_index_release_link(tag: str) -> None:
    """Accept stable release navigation or a link pinned to the intended tag."""

    public_index = REPO_ROOT / "docs/source/index.rst"
    release_url = github_release_url(tag)
    if not public_index.is_file():
        raise SystemExit(f"ERROR: public docs index not found: {public_index}")
    try:
        managed_link = _latest_public_github_release_link(
            public_index.read_text(encoding="utf-8")
        )
    except ValueError as exc:
        raise SystemExit(
            "ERROR: public docs index is not prepared for the release tag: "
            f"{exc}"
        ) from exc
    if managed_link.group("url") not in (release_url, LATEST_PUBLIC_GITHUB_RELEASE_URL):
        raise SystemExit(
            "ERROR: public docs index is not prepared for the release tag; update "
            "the canonical docs source and sync it before release metadata: "
            f"expected {release_url} or {LATEST_PUBLIC_GITHUB_RELEASE_URL} in {public_index}"
        )


def update_public_release_references_for_guard(
    tag: str,
    chosen_version: str,
    package_names: list[str],
    *,
    refresh_proof: bool = True,
) -> None:
    """Update release metadata; defer proof/stamp when the caller binds publication evidence."""

    assert_public_docs_index_release_link(tag)
    update_static_badge(static_badge_path(UMBRELLA[0]), chosen_version)
    update_changelog_release_entry(chosen_version, tag, package_names)
    public_source = REPO_ROOT / "docs/source"
    if public_source.exists() and refresh_proof:
        update_release_proof_references_in_source(tag, public_source)
        update_public_docs_mirror_stamp_from_current_tree()


def generate_docs_in_docs_repository():
    """Build public documentation locally without a private generator."""
    try:
        source = _sync_docs_source_module().canonical_source_configuration(REPO_ROOT).path
    except ValueError as exc:
        raise SystemExit(f"ERROR: {exc}") from exc
    run(
        ["uv", "run",
         "--with-requirements", "docs/sphinx-build-requirements.txt",
         "python", "-m", "sphinx", "-b", "html",
         str(source), str(REPO_ROOT / "docs" / "html")],
        cwd=REPO_ROOT,
    )


def git_commit_docs_repository(
    chosen_version: str,
    *,
    push: bool = False,
    on_commit: Callable[[], None] | None = None,
) -> bool:
    docs_repo, _source = find_docs_repository()
    if not docs_repo:
        print("[git] docs repository not found; skipping docs repo commit")
        return False

    if push:
        ensure_docs_repo_push_ready(docs_repo)

    dirty_paths = ensure_docs_repo_release_ready(docs_repo)
    if not dirty_paths:
        print("[git] no docs repository release changes to commit")
        return False

    unique_paths = sorted(set(dirty_paths))
    run(["git", "add", "-A", "--", *unique_paths], cwd=docs_repo)
    diff_status = subprocess.run(
        ["git", "diff", "--cached", "--quiet", "--", *unique_paths],
        cwd=str(docs_repo),
        check=False,
    )
    if diff_status.returncode == 0:
        print("[git] no staged docs repository changes to commit")
        return False

    run(
        [
            "git",
            "commit",
            "-m",
            f"docs(release): sync docs for {chosen_version}",
            "--",
            *unique_paths,
        ],
        cwd=docs_repo,
    )
    if on_commit is not None:
        on_commit()
    print(f"[git] committed docs repository changes for {chosen_version}")
    if push:
        ensure_docs_repo_push_ready(docs_repo)
        branch = current_git_branch(docs_repo)
        remote = os.environ.get(DOCS_REPO_REMOTE_ENV, "origin")
        run(["git", "push", remote, branch], cwd=docs_repo)
        print(f"[git] pushed docs repository changes on {branch}")
    return True


def should_commit_docs_repository_after_release(
    *,
    docs_repo_ready: bool,
    gen_docs: bool,
    release_tag: str | None,
) -> bool:
    """Commit docs repo changes created by release reference updates or docs generation."""

    return docs_repo_ready and (gen_docs or release_tag is not None)


def git_paths_to_commit(include_docs: bool = False) -> list[str]:
    paths: list[str] = []
    for _, toml_path, project_dir in publishable_libs():
        if toml_path.exists():
            paths.append(str(toml_path.relative_to(REPO_ROOT)))
        readme = project_dir / "README.md"
        if readme.exists():
            paths.append(str(readme.relative_to(REPO_ROOT)))
    if UMBRELLA[1].exists():
        paths.append(str(UMBRELLA[1].relative_to(REPO_ROOT)))
    for pyproject_path in builtin_app_pyprojects():
        paths.append(str(pyproject_path.relative_to(REPO_ROOT)))
    umbrella_readme = UMBRELLA[2] / "README.md"
    if umbrella_readme.exists():
        paths.append(str(umbrella_readme.relative_to(REPO_ROOT)))
    for package_name in [name for name, *_ in publishable_libs()] + [UMBRELLA[0]]:
        badge_path = static_badge_path(package_name)
        if badge_path.exists():
            paths.append(str(badge_path.relative_to(REPO_ROOT)))
    for coverage_badge_path in sorted((REPO_ROOT / "badges").glob("coverage-*.svg")):
        paths.append(str(coverage_badge_path.relative_to(REPO_ROOT)))
    for rel_path in PUBLIC_RELEASE_METADATA_PATHS:
        release_path = REPO_ROOT / rel_path
        if release_path.exists():
            paths.append(rel_path)
    # Generated HTML stays out of git even when --gen-docs is requested.
    # Docs publication consumes the generated site separately from release metadata.
    # Preserve order but drop duplicates
    seen: set[str] = set()
    unique: list[str] = []
    for p in paths:
        if p not in seen:
            seen.add(p)
            unique.append(p)
    return unique


def current_git_branch(repo: pathlib.Path = REPO_ROOT) -> str:
    result = subprocess.run(
        ["git", "rev-parse", "--abbrev-ref", "HEAD"],
        cwd=str(repo),
        check=True,
        text=True,
        capture_output=True,
    )
    return result.stdout.strip()


def git_commit_version(
    chosen_version: str,
    include_docs: bool = False,
    *,
    push: bool = False,
    on_commit: Callable[[], None] | None = None,
) -> bool:
    files = git_paths_to_commit(include_docs=include_docs)
    if not files:
        print("[git] nothing to commit")
        return False
    app_prefixed = [f for f in files if f.startswith("src/agilab/apps/")]
    regular_files = [f for f in files if not f.startswith("src/agilab/apps/")]
    if regular_files:
        run(["git", "add", *regular_files], cwd=REPO_ROOT)
    if app_prefixed:
        # app paths can live under ignored parent globs; stage tracked updates only.
        run(["git", "add", "-u", *app_prefixed], cwd=REPO_ROOT)
    diff_status = subprocess.run(
        ["git", "diff", "--cached", "--quiet"],
        cwd=str(REPO_ROOT),
        check=False,
    )
    if diff_status.returncode == 0:
        print("[git] no staged release metadata changes to commit")
        ensure_release_metadata_committed(files)
        return False
    run(["git", "commit", "-m", f"chore(release): bump version to {chosen_version}"], cwd=REPO_ROOT)
    if on_commit is not None:
        on_commit()
    ensure_release_metadata_committed(files)
    print(f"[git] committed version bump to {chosen_version}")
    if push:
        branch = current_git_branch(REPO_ROOT)
        run(["git", "push", "origin", branch], cwd=REPO_ROOT)
        print(f"[git] pushed release metadata on {branch}")
    return True


def ensure_release_metadata_committed(files: list[str]) -> None:
    if not files:
        return
    proc = subprocess.run(
        ["git", "status", "--porcelain", "--", *files],
        cwd=str(REPO_ROOT),
        check=False,
        text=True,
        capture_output=True,
    )
    dirty = [line for line in (proc.stdout or "").splitlines() if line.strip()]
    if dirty:
        formatted = "\n".join(f"  {line}" for line in dirty)
        raise SystemExit(
            "ERROR: release metadata paths are still dirty after the release commit. "
            "Refusing to tag a source tree that does not match the uploaded artifacts:\n"
            f"{formatted}"
        )


def git_reset_pyprojects():
    files = git_paths_to_commit()
    if not files:
        return
    try:
        run(["git", "checkout", "--", *files], cwd=REPO_ROOT)
        print("[git] reset release metadata edits")
    except Exception as e:
        print(f"[git] warning: could not reset release metadata files: {e}")


# ---------- Main ----------
def _run_publisher():
    args = parse_args()
    cfg = make_cfg(args)
    if cfg.purge_before or cfg.purge_after or cfg.cleanup_only or cfg.delete_pypi_releases or cfg.clean_delete_project:
        raise SystemExit("ERROR: PyPI deletion is separate from publication; use tools/pypi_release_retention.py with explicit --delete-release, verified backups and --confirm-delete")
    upload_completed = False
    release_finalized = False
    release_metadata_committed = False
    release_references_updated = False
    docs_generated = False
    release_snapshot: Dict[pathlib.Path, bytes | None] | None = None
    docs_repo_ready = False
    docs_source_ready: pathlib.Path | None = None
    canonical_mutation_started = False
    canonical_mutation_labels: list[str] = []
    irreversible_release_started = False

    def mark_irreversible_release_started() -> None:
        nonlocal irreversible_release_started
        irreversible_release_started = True

    def run_canonical_docs_mutation(
        label: str,
        mutation: Callable[[], object],
    ) -> object:
        nonlocal canonical_mutation_started
        # There is no reliable CAS primitive for an arbitrary generator that
        # mutates a directory in place. Cross the recovery boundary before the
        # callback so direct operator writes during it can never be mistaken for
        # release-owned state and deleted by a later rollback.
        canonical_mutation_started = True
        canonical_mutation_labels.append(label)
        return mutation()

    print(f"[config] repo={cfg.repo} python={sys.executable} dist={cfg.dist} "
          f"skip_existing={cfg.skip_existing} retries={cfg.retries} clean={not cfg.skip_cleanup}")

    if cfg.build_only and any(
        (
            cfg.purge_before,
            cfg.purge_after,
            cfg.cleanup_only,
            cfg.yank_previous,
            cfg.git_tag,
            cfg.git_commit_version,
            cfg.gen_docs,
            bool(cfg.delete_pypi_releases),
            cfg.delete_former_github_release,
        )
    ):
        raise SystemExit(
            "ERROR: --build-only cannot be combined with cleanup, yank, git, docs, "
            "or release-deletion operations."
        )

    require_safe_pypi_release(cfg)
    if cfg.pypirc_check and not cfg.build_only:
        assert_pypirc_has(cfg.repo)
    run_release_preflight(cfg)
    if cfg.gen_docs or (cfg.repo == "pypi" and cfg.git_tag):
        try:
            docs_source_ready = _sync_docs_source_module().canonical_source_configuration(REPO_ROOT).path
        except ValueError as exc:
            raise SystemExit(f"ERROR: {exc}") from exc
        public_index = docs_source_ready / "index.rst"
        if not public_index.is_file():
            raise SystemExit(f"ERROR: public docs index not found before publication: {public_index}")

    # Validate explicit version if provided
    if cfg.version is not None and not VERSION_RE.fullmatch(cfg.version):
        raise SystemExit("ERROR: Invalid --version format. Use X.Y.Z, X.Y.ZrcN, or X.Y.Z.postN")

    if cfg.impact_base_ref and not cfg.packages:
        cfg.packages = impacted_release_package_names(REPO_ROOT, cfg.impact_base_ref)
        if not cfg.packages:
            raise SystemExit(
                f"ERROR: no package-impacting changes found since {cfg.impact_base_ref!r}."
            )
        print(
            "[impact] selected packages from "
            f"{cfg.impact_base_ref}: {', '.join(cfg.packages)}"
        )

    selected_packages = set(cfg.packages or ALL_PACKAGE_NAMES)
    unknown = selected_packages - set(ALL_PACKAGE_NAMES)
    if unknown:
        raise SystemExit(f"ERROR: Unknown package(s): {', '.join(sorted(unknown))}")

    selected_core_entries = [entry for entry in publishable_libs() if entry[0] in selected_packages]
    build_umbrella = UMBRELLA[0] in selected_packages
    if not selected_core_entries and not build_umbrella:
        raise SystemExit("ERROR: --packages must include at least one buildable package")

    selected_core_names = [name for name, *_ in selected_core_entries]
    version_targets = selected_core_names + ([UMBRELLA[0]] if build_umbrella else [])
    build_entries = selected_core_entries + ([UMBRELLA] if build_umbrella else [])

    if cfg.cleanup_only and cfg.delete_pypi_releases:
        delete_exact_pypi_releases(cfg, version_targets)
        return

    if cfg.version is not None:
        latest_existing = latest_existing_release(version_targets, cfg.repo)
        if latest_existing is not None and safe_ver(cfg.version) < safe_ver(latest_existing):
            raise SystemExit(
                f"ERROR: Explicit --version {cfg.version} is lower than existing release "
                f"{latest_existing} on {cfg.repo}. Choose a version >= the latest release."
            )

    removed_symlinks: list[tuple[pathlib.Path, str, bool]] = []
    try:
        # Snapshot release metadata before ANY mutation (including name
        # sanitization) so failure recovery restores the developer's own
        # uncommitted edits instead of blanket-reverting via git checkout.
        snapshot_paths = git_paths_to_commit(include_docs=cfg.gen_docs)
        # A build can generate a badge that was absent at startup.
        for config in coverage_badges.COMPONENTS.values():
            badge = str(config["badge"].relative_to(coverage_badges.REPO_ROOT))
            if badge not in snapshot_paths:
                snapshot_paths.append(badge)
        release_snapshot = capture_release_file_state(snapshot_paths)
        if isinstance(release_snapshot, ReleaseFileState):
            _ACTIVE_RELEASE_JOURNAL.set(release_snapshot)

        if not cfg.dry_run and build_umbrella:
            removed_symlinks = remove_symlinks_for_umbrella()

        # Name hygiene
        sanitize_project_names([p for _, p, _ in selected_core_entries])

        package_versions, collisions = compute_package_versions(build_entries, cfg.repo, cfg.version)
        chosen = primary_release_version(package_versions)
        require_public_post_release_policy(cfg, package_versions)

        print("[plan] Package versions:")
        for name in version_targets:
            print(f"  - {name}: {package_versions[name]}")
        date_tag = normalize_base(chosen)  # primary date base (YYYY.MM.DD)
        print(f"[plan] Tag base (UTC): {date_tag}")
        planned_tag = compute_release_tag_for_version(chosen) if cfg.repo == "pypi" and cfg.git_tag else None
        if cfg.dry_run:
            print("[dry-run] Collisions per package:")
            for n in version_targets:
                hits = collisions.get(n) or []
                print(f"  - {n}: {', '.join(hits) if hits else '(none)'}")

        # Cleanup-only path
        if cfg.cleanup_only:
            cleanup_leave_latest(cfg, version_targets)
            return

        # Optional purge BEFORE
        if cfg.purge_before:
            cleanup_leave_latest(cfg, version_targets)

        # Apply version + pin internal deps, then build
        current_versions = {name: get_version_from_pyproject(toml) for name, toml, _ in publishable_libs()}
        pins = current_versions.copy()
        pins.update(package_versions)

        # Update README badges before building so the packaged long_description
        # and uploaded PyPI page embed the new versioned badge immediately.
        # A build-only run keeps the umbrella badge tied to the published release proof.
        update_selected_badges(selected_core_entries, build_umbrella and not cfg.build_only)

        all_files: List[str] = []

        # core
        for name, toml, project in selected_core_entries:
            package_version = package_versions[name]
            try:
                set_version_in_pyproject(toml, package_version)
            except Exception as e:
                raise SystemExit(f"fatal: Could not update version in {toml}\n{e}")
            pin_internal_deps_for_package(
                name,
                toml,
                pins,
                selected_release_versions=package_versions,
            )
            update_release_badge_for_project(name, toml, project)
            dist_kind = effective_dist_kind(name, cfg.dist)
            if cfg.dry_run:
                print(f"[build] {name}: (dry-run would build {dist_kind} artifacts for {package_version})")
                files = []
            else:
                uv_build_project(project, dist_kind)
                files = dist_files(project)
                if files:
                    print(f"[build] {name}: {', '.join(files)}")
            all_files.extend(files)

        # umbrella
        if build_umbrella:
            package_version = package_versions[UMBRELLA[0]]
            _, umbrella_toml, _ = UMBRELLA
            try:
                set_version_in_pyproject(umbrella_toml, package_version)
            except Exception as e:
                raise SystemExit(f"fatal: Could not update version in {umbrella_toml}\n{e}")
            pin_internal_deps_for_package(
                UMBRELLA[0],
                umbrella_toml,
                pins,
                selected_release_versions=package_versions,
            )
            update_release_badge_for_project(
                UMBRELLA[0],
                umbrella_toml,
                UMBRELLA[2],
                include_static_badge=not cfg.build_only,
            )
            if cfg.dry_run:
                print(f"[build] umbrella: (dry-run would build {cfg.dist} artifacts for {package_version})")
                root_files = []
            else:
                uv_build_repo_root(cfg.dist)
                root_files = dist_files_root()
                if root_files:
                    print(f"[build] umbrella: {', '.join(root_files)}")
            all_files.extend(root_files)

        # Dry-run end
        if cfg.dry_run:
            print("[dry-run] Would twine check & upload:")
            for f in all_files:
                print("  -", f)
            return

        run_pre_upload_external_install_guard(cfg, all_files)
        run_pre_upload_release_guard(
            cfg,
            planned_tag=planned_tag,
            chosen_version=chosen,
            version_targets=version_targets,
        )

        if cfg.repo == "pypi" and cfg.gen_docs:
            run_canonical_docs_mutation(
                "canonical docs generation",
                generate_docs_in_docs_repository,
            )
            docs_generated = True

        run_release_local_coverage_prerequisite(cfg)

        # Twine
        twine_check(all_files)
        if cfg.build_only:
            print(
                f"[build-only] verified {len(all_files)} distribution "
                "artifact(s); upload skipped"
            )
            if release_snapshot is not None:
                restore_release_file_state(release_snapshot)
                release_snapshot = None
            release_finalized = True
            return
        twine_upload(all_files, cfg.repo, cfg.skip_existing, cfg.retries)
        if not cfg.dry_run and cfg.repo == "pypi" and UPLOAD_COLLISION_DETECTED:
            raise SystemExit(
                f"ERROR: PyPI upload reported a version collision for {chosen}. "
                "Automatic .postN PyPI version bumps are disabled; choose an explicit new release version."
            )
        if not cfg.dry_run and UPLOAD_COLLISION_DETECTED and UPLOAD_SUCCESS_COUNT == 0:
            print('[auto-bump] upload collision detected; bumping to next .postN and retrying upload...')
            package_versions2 = {
                name: next_free_post_for_all([name], cfg.repo, normalize_base(version))
                for name, version in package_versions.items()
            }
            chosen2 = primary_release_version(package_versions2)
            pins2 = pins.copy()
            pins2.update(package_versions2)
            update_selected_badges(selected_core_entries, build_umbrella)
            all_files2: List[str] = []
            for name, toml, project in selected_core_entries:
                set_version_in_pyproject(toml, package_versions2[name])
                pin_internal_deps_for_package(
                    name,
                    toml,
                    pins2,
                    selected_release_versions=package_versions2,
                )
                update_release_badge_for_project(name, toml, project)
                uv_build_project(project, effective_dist_kind(name, cfg.dist))
                all_files2.extend(dist_files(project))
            if build_umbrella:
                _, umbrella_toml, _ = UMBRELLA
                set_version_in_pyproject(umbrella_toml, package_versions2[UMBRELLA[0]])
                pin_internal_deps_for_package(
                    UMBRELLA[0],
                    umbrella_toml,
                    pins2,
                    selected_release_versions=package_versions2,
                )
                update_release_badge_for_project(UMBRELLA[0], umbrella_toml, UMBRELLA[2])
                uv_build_repo_root(cfg.dist)
                all_files2.extend(dist_files_root())
            run_pre_upload_external_install_guard(cfg, all_files2)
            run_pre_upload_release_guard(
                cfg,
                planned_tag=planned_tag,
                chosen_version=chosen2,
                version_targets=version_targets,
            )
            if cfg.repo == "pypi" and cfg.gen_docs:
                run_canonical_docs_mutation(
                    "canonical docs regeneration after upload collision",
                    generate_docs_in_docs_repository,
                )
                docs_generated = True
            twine_check(all_files2)
            globals()['UPLOAD_COLLISION_DETECTED'] = False
            globals()['UPLOAD_SUCCESS_COUNT'] = 0
            twine_upload(all_files2, cfg.repo, cfg.skip_existing, cfg.retries)
            chosen = chosen2
            package_versions = package_versions2

        if not cfg.dry_run:
            update_selected_badges(selected_core_entries, build_umbrella)
            upload_completed = True

        # Yank (optional, PyPI only)
        if cfg.yank_previous:
            yank_previous_versions(cfg, version_targets, chosen)

        if cfg.delete_pypi_releases:
            delete_exact_pypi_releases(cfg, version_targets)

        # Purge AFTER (optional)
        if cfg.purge_after:
            cleanup_leave_latest(cfg, version_targets)

        if cfg.gen_docs and not docs_generated:
            if cfg.dry_run:
                print("[docs] --gen-docs requested; skipping because this is a dry-run")
            else:
                run_canonical_docs_mutation(
                    "canonical docs generation",
                    generate_docs_in_docs_repository,
                )

        # Git tag/commit (optional)
        if cfg.git_commit_version or (cfg.repo == "pypi" and cfg.git_tag):
            with defer_sigint("release metadata finalization") as deferred_interrupt:
                tag = planned_tag if cfg.repo == "pypi" and cfg.git_tag else None
                if tag is not None and not release_references_updated:
                    run_canonical_docs_mutation(
                        "release-reference update",
                        lambda: update_public_release_references(
                            tag,
                            chosen,
                            version_targets,
                        ),
                    )
                    release_references_updated = True
                if cfg.git_commit_version and not release_metadata_committed:
                    if should_commit_docs_repository_after_release(
                        docs_repo_ready=docs_repo_ready,
                        gen_docs=cfg.gen_docs,
                        release_tag=tag,
                    ):
                        git_commit_docs_repository(
                            chosen,
                            push=True,
                            on_commit=mark_irreversible_release_started,
                        )
                    git_commit_version(
                        chosen,
                        include_docs=cfg.gen_docs,
                        push=True,
                        on_commit=mark_irreversible_release_started,
                    )
                if tag is not None:
                    # Tag creation may succeed locally or remotely before a later
                    # secondary-repository operation fails. Never restore stale
                    # release bytes across that publication boundary.
                    mark_irreversible_release_started()
                    create_and_push_tag(tag, include_docs_repo=bool(docs_repo_ready))
                    create_or_update_github_release(tag, chosen, version_targets)
                    release_finalized = True
                    if cfg.delete_former_github_release:
                        delete_former_github_release(tag)
            release_finalized = True
            if deferred_interrupt["value"]:
                raise KeyboardInterrupt("Interrupted after release metadata finalization")
        else:
            release_finalized = upload_completed

    finally:
        failure_active = sys.exc_info()[0] is not None
        if removed_symlinks:
            restore_symlinks(removed_symlinks)
        if cfg.dry_run and release_snapshot is not None:
            restore_release_file_state(release_snapshot)
        if (
            failure_active
            and not cfg.dry_run
            and not release_finalized
            and canonical_mutation_started
        ):
            mutations = ", ".join(canonical_mutation_labels)
            raise CanonicalDocsManualRecoveryRequiredError(
                "canonical docs mutation began before the release failed "
                f"({mutations}); automatic rollback of both the canonical docs tree "
                "and public release metadata is disabled because concurrent operator "
                "writes cannot be distinguished from generator output. All live "
                "release state was preserved; inspect both repositories and recover "
                "or commit them explicitly."
            )
        if (
            cfg.git_reset_on_failure
            and not cfg.dry_run
            and not release_finalized
            and irreversible_release_started
        ):
            print(
                "[git] release commit/tag finalization started; preserving current "
                "metadata for explicit recovery instead of restoring stale bytes"
            )
        elif (cfg.build_only or cfg.git_reset_on_failure) and not cfg.dry_run and not release_finalized:
            if release_snapshot is not None:
                restore_release_file_state(release_snapshot)
                print("[git] restored release metadata files to pre-run snapshot")
            elif not cfg.build_only:
                git_reset_pyprojects()


def main():
    token = _ACTIVE_RELEASE_JOURNAL.set(None)
    try:
        return _run_publisher()
    finally:
        _ACTIVE_RELEASE_JOURNAL.reset(token)


if __name__ == "__main__":
    main()
