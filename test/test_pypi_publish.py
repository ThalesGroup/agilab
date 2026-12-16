from __future__ import annotations

import importlib.util
import subprocess
import sys
import threading
import tomllib
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import pytest


REPO_ROOT = Path(__file__).resolve().parents[1]
TOOLS_ROOT = REPO_ROOT / "tools"
sys.path.insert(0, str(TOOLS_ROOT))

from package_split_contract import (  # noqa: E402
    LIBRARY_PACKAGE_CONTRACTS,
    WHEEL_ONLY_PACKAGE_NAMES,
)


MODULE_PATH = REPO_ROOT / "tools/pypi_publish.py"


@pytest.fixture(autouse=True)
def isolate_publisher_docs_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep release unit tests independent from operator docs configuration."""
    monkeypatch.delenv("AGILAB_DOCS_SOURCE", raising=False)
    monkeypatch.delenv("DOCS_REPOSITORY", raising=False)


def _load_pypi_publish():
    spec = importlib.util.spec_from_file_location("pypi_publish_test_module", MODULE_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _base_cfg(module, **overrides):
    values = {
        "repo": "pypi",
        "dist": "both",
        "skip_existing": True,
        "retries": 1,
        "dry_run": False,
        "verbose": False,
        "version": None,
        "purge_before": False,
        "purge_after": False,
        "cleanup_only": False,
        "clean_days": None,
        "clean_delete_project": False,
        "cleanup_user": None,
        "cleanup_pass": None,
        "cleanup_timeout": 0,
        "skip_cleanup": True,
        "yank_previous": False,
        "git_tag": False,
        "git_commit_version": False,
        "git_reset_on_failure": False,
        "pypirc_check": False,
        "packages": None,
        "gen_docs": False,
    }
    values.update(overrides)
    return module.Cfg(**values)


def _write_public_docs_index(repo_root: Path) -> Path:
    index = repo_root / "docs" / "source" / "index.rst"
    index.parent.mkdir(parents=True, exist_ok=True)
    index.write_text(
        "For release-level evidence, inspect the `latest public GitHub release\n"
        "<https://github.com/ThalesGroup/agilab/releases/tag/v2026.07.29>`__.\n",
        encoding="utf-8",
    )
    return index


def _prepare_minimal_tagged_release_main(
    module,
    tmp_path,
    monkeypatch,
    order,
    *,
    gen_docs=False,
):
    project_dir = tmp_path / "agi-env"
    project_dir.mkdir()
    pyproject = project_dir / "pyproject.toml"
    pyproject.write_text(
        "[project]\nname = 'agi-env'\nversion = '2026.03.16'\ndependencies = []\n",
        encoding="utf-8",
    )
    docs_repo = tmp_path
    canonical_index = docs_repo / "docs" / "source" / "index.rst"
    canonical_index.parent.mkdir(parents=True, exist_ok=True)
    _write_public_docs_index(tmp_path)
    cfg = _base_cfg(
        module,
        repo="pypi",
        version="2026.07.30",
        git_tag=True,
        git_commit_version=True,
        git_reset_on_failure=True,
        packages=["agi-env"],
        gen_docs=gen_docs,
    )

    monkeypatch.setattr(module, "parse_args", lambda: object())
    monkeypatch.setattr(module, "make_cfg", lambda _args: cfg)
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(module, "CORE", [("agi-env", pyproject, project_dir)])
    monkeypatch.setattr(module, "UMBRELLA", ("agilab", tmp_path / "missing.toml", tmp_path))
    monkeypatch.setattr(module, "find_docs_repository", lambda: (None, None))
    monkeypatch.setattr(module, "ensure_docs_repo_release_ready", lambda _repo: [])
    monkeypatch.setattr(module, "ensure_docs_repo_push_ready", lambda _repo: None)
    monkeypatch.setattr(module, "pypi_releases", lambda *_args, **_kwargs: set())
    monkeypatch.setattr(module, "remove_symlinks_for_umbrella", list)
    monkeypatch.setattr(module, "restore_symlinks", lambda _entries: None)
    monkeypatch.setattr(module, "sync_builtin_app_versions", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        module,
        "dist_files",
        lambda _project_dir: [str(project_dir / "dist" / "fake.whl")],
    )
    monkeypatch.setattr(module, "twine_check", lambda _files: None)
    monkeypatch.setattr(
        module,
        "twine_upload",
        lambda *_args, **_kwargs: order.append("upload"),
    )
    monkeypatch.setattr(module, "update_selected_badges", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "uv_build_project", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "run_release_preflight", lambda _cfg: None)
    monkeypatch.setattr(module, "run_pre_upload_external_install_guard", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "run_pre_upload_release_guard", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "run_release_local_coverage_prerequisite", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "compute_date_tag", lambda: "2026.07.30")
    monkeypatch.setattr(
        module,
        "update_public_release_references",
        lambda *_args, **_kwargs: order.append("release-refs"),
    )
    return docs_repo


def _write_wheel_metadata(
    path: Path, *, requires_dist: list[str], name: str | None = "agilab",
    provides_extra: list[str] | None = None,
) -> None:
    metadata = "\n".join(
        [
            "Metadata-Version: 2.1",
            *([f"Name: {name}"] if name is not None else []),
            "Version: 2026.5.5",
            *(f"Requires-Dist: {requirement}" for requirement in requires_dist),
            *(f"Provides-Extra: {extra}" for extra in provides_extra or []),
            "",
        ]
    )
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("agilab-2026.5.5.dist-info/METADATA", metadata)


def test_shields_badge_uses_stable_cache_endpoint() -> None:
    module = _load_pypi_publish()

    badge = module.shields_badge("2026.03.23", "agilab")

    assert "https://img.shields.io/pypi/v/agilab.svg?cacheSeconds=300" in badge


def test_update_badge_rewrites_readme_link(tmp_path, monkeypatch) -> None:
    module = _load_pypi_publish()
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)

    readme = tmp_path / "README.md"
    readme.write_text(
        "[![PyPI version](https://img.shields.io/pypi/v/agilab.svg)]"
        "(https://pypi.org/project/agilab/)\n",
        encoding="utf-8",
    )

    changed = module.update_badge(readme, "agilab", "2026.03.23")

    assert changed is True
    assert "https://img.shields.io/pypi/v/agilab.svg?cacheSeconds=300" in readme.read_text(encoding="utf-8")


def test_update_badge_is_noop_when_pattern_is_missing(tmp_path, monkeypatch) -> None:
    module = _load_pypi_publish()
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)

    readme = tmp_path / "README.md"
    readme.write_text("No badge here.\n", encoding="utf-8")

    changed = module.update_badge(readme, "agilab", "2026.03.23")

    assert changed is False
    assert readme.read_text(encoding="utf-8") == "No badge here.\n"


def test_update_badge_is_noop_when_badge_is_already_current(tmp_path, monkeypatch) -> None:
    module = _load_pypi_publish()
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)

    current = "[![PyPI version](https://img.shields.io/pypi/v/agilab.svg?cacheSeconds=300)](https://pypi.org/project/agilab/)\n"
    readme = tmp_path / "README.md"
    readme.write_text(current, encoding="utf-8")

    changed = module.update_badge(readme, "agilab", "2026.03.23")

    assert changed is False
    assert readme.read_text(encoding="utf-8") == current


def test_render_static_badge_svg_expands_for_post_release() -> None:
    module = _load_pypi_publish()

    badge = module.render_static_badge_svg("2026.04.07.post1")

    assert 'aria-label="pypi: v2026.04.07.post1"' in badge
    assert 'width="158"' in badge
    assert ">v2026.04.07.post1</text>" in badge


def test_update_static_badge_rewrites_svg(tmp_path, monkeypatch) -> None:
    module = _load_pypi_publish()
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)

    badge = tmp_path / "badges" / "pypi-version-agilab.svg"
    badge.parent.mkdir(parents=True)
    badge.write_text(module.render_static_badge_svg("2026.04.07"), encoding="utf-8")

    changed = module.update_static_badge(badge, "2026.04.07.post1")

    assert changed is True
    text = badge.read_text(encoding="utf-8")
    assert 'aria-label="pypi: v2026.04.07.post1"' in text
    assert 'width="158"' in text


def test_git_paths_to_commit_includes_release_coverage_badges(tmp_path, monkeypatch) -> None:
    module = _load_pypi_publish()

    coverage_badge = tmp_path / "badges" / "coverage-agilab.svg"
    coverage_badge.parent.mkdir(parents=True)
    coverage_badge.write_text("<svg />\n", encoding="utf-8")

    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(module, "CORE", [])
    monkeypatch.setattr(module, "UMBRELLA", ("agilab", tmp_path / "missing.toml", tmp_path))
    monkeypatch.setattr(module, "builtin_app_pyprojects", lambda: [])
    monkeypatch.setattr(module, "PUBLIC_RELEASE_METADATA_PATHS", [])

    assert "badges/coverage-agilab.svg" in module.git_paths_to_commit()


def test_fetch_url_text_falls_back_to_curl(monkeypatch) -> None:
    module = _load_pypi_publish()

    def _raise(*_args, **_kwargs):
        raise RuntimeError("urllib down")

    monkeypatch.setattr(module.urllib.request, "urlopen", _raise)
    monkeypatch.setattr(module.shutil, "which", lambda name: "/usr/bin/curl" if name == "curl" else None)
    monkeypatch.setattr(
        module.subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(args[0], 0, stdout="simple body", stderr=""),
    )

    assert module.fetch_url_text("https://example.test") == "simple body"


def test_pypi_releases_uses_simple_index_when_json_is_stale(monkeypatch) -> None:
    module = _load_pypi_publish()

    monkeypatch.setattr(module, "fetch_url_json", lambda *_args, **_kwargs: {"releases": {"2026.4.18": []}})
    monkeypatch.setattr(
        module,
        "fetch_url_text",
        lambda *_args, **_kwargs: '<a href="https://files.pythonhosted.org/packages/x/agilab-2026.4.19.tar.gz">agilab-2026.4.19.tar.gz</a>',
    )

    assert module.pypi_releases("agilab", "pypi") == {"2026.4.18", "2026.4.19"}


def test_pypi_releases_parses_release_candidate_versions_from_simple_index(monkeypatch) -> None:
    module = _load_pypi_publish()

    monkeypatch.setattr(module, "fetch_url_json", lambda *_args, **_kwargs: {"releases": {}})
    monkeypatch.setattr(
        module,
        "fetch_url_text",
        lambda *_args, **_kwargs: (
            '<a href="https://files.pythonhosted.org/packages/x/agilab-2026.5.18rc1.tar.gz">'
            "agilab-2026.5.18rc1.tar.gz</a>"
        ),
    )

    assert module.pypi_releases("agilab", "pypi") == {"2026.5.18rc1"}


def test_sync_builtin_app_versions_lower_bounds_internal_runtime_deps(tmp_path, monkeypatch) -> None:
    module = _load_pypi_publish()
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
    pyproject = tmp_path / "src/agilab/apps/builtin/flight_telemetry_project/pyproject.toml"
    pyproject.parent.mkdir(parents=True)
    pyproject.write_text(
        "\n".join(
            [
                "[project]",
                'name = "flight_telemetry_project"',
                'version = "2026.04.28.post3"',
                'dependencies = ["agi-env", "agi-node>=2026.04.28.post3", "streamlit"]',
                "",
                "[tool.uv.sources]",
                'agi-env = { path = "../../../core/agi-env", editable = true }',
                'agi-node = { path = "../../../core/agi-node", editable = true }',
                "",
            ]
        ),
        encoding="utf-8",
    )

    updated = module.sync_builtin_app_versions(
        "2026.04.28.post4",
        {"agi-env": "2026.04.28.post4", "agi-node": "2026.04.28.post4"},
    )

    text = pyproject.read_text(encoding="utf-8")
    assert updated == [pyproject]
    assert 'version = "2026.04.28.post4"' in text
    assert '"agi-env>=2026.04.28.post4"' in text
    assert '"agi-node>=2026.04.28.post4"' in text
    assert "[tool.uv.sources]" in text


@pytest.mark.parametrize(
    "package_name",
    ["agi-app-weather-forecast", "agi-page-timeseries-forecast"],
)
def test_release_prep_raises_only_selected_asset_internal_floors(
    tmp_path: Path,
    package_name: str,
) -> None:
    module = _load_pypi_publish()
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(
        "\n".join(
            [
                "[project]",
                f'name = "{package_name}"',
                'version = "2026.07.17"',
                "dependencies = [",
                '  "agi-env[cli]>=2026.05.31,<2027.0; python_version >= \'3.12\'",',
                '  "agi-node>=2026.05.31,<2027.0",',
                '  "requests>=2,<3",',
                "]",
                "",
                "[project.optional-dependencies]",
                'analysis = ["agi-gui>=2026.05.31,<2027.0"]',
                "",
            ]
        ),
        encoding="utf-8",
    )

    changed = module.pin_internal_deps_for_package(
        package_name,
        pyproject,
        {
            "agi-env": "2026.07.30",
            "agi-node": "2026.07.30",
            "agi-gui": "2026.07.30",
        },
        selected_release_versions={
            "agi-env": "2026.07.30",
            package_name: "2026.07.30",
        },
    )

    project = tomllib.loads(pyproject.read_text(encoding="utf-8"))["project"]
    assert changed is True
    assert project["dependencies"] == [
        "agi-env[cli]>=2026.07.30,<2027.0; python_version >= '3.12'",
        "agi-node>=2026.05.31,<2027.0",
        "requests>=2,<3",
    ]
    assert project["optional-dependencies"]["analysis"] == [
        "agi-gui>=2026.05.31,<2027.0"
    ]


def test_release_prep_keeps_exact_pin_behavior_for_bundle_packages(tmp_path: Path) -> None:
    module = _load_pypi_publish()
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(
        "\n".join(
            [
                "[project]",
                'name = "agi-core"',
                'version = "2026.07.17"',
                'dependencies = ["agi-env>=2026.05.31,<2027.0", "requests>=2,<3"]',
                "",
            ]
        ),
        encoding="utf-8",
    )

    changed = module.pin_internal_deps_for_package(
        "agi-core",
        pyproject,
        {"agi-env": "2026.07.30"},
        selected_release_versions={"agi-env": "2026.07.30"},
    )

    dependencies = tomllib.loads(pyproject.read_text(encoding="utf-8"))["project"][
        "dependencies"
    ]
    assert changed is True
    assert dependencies == ["agi-env==2026.07.30", "requests>=2,<3"]


def test_release_prep_rejects_selected_asset_version_above_preserved_cap(
    tmp_path: Path,
) -> None:
    module = _load_pypi_publish()
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(
        "[project]\n"
        'name = "agi-app-weather-forecast"\n'
        'version = "2026.07.17"\n'
        'dependencies = ["agi-env>=2026.05.31,<2027.0"]\n',
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="excluded by asset requirement"):
        module.pin_internal_deps_for_package(
            "agi-app-weather-forecast",
            pyproject,
            {"agi-env": "2027.01.01"},
            selected_release_versions={"agi-env": "2027.01.01"},
        )


@pytest.mark.parametrize(
    "requirement",
    [
        "agi-env>2026.07.30,<2027.0",
        "agi-env>=2026.08.01,<2027.0",
    ],
    ids=["strict-equal-floor", "higher-floor"],
)
def test_release_prep_rejects_asset_floor_that_excludes_selected_version(
    tmp_path: Path,
    requirement: str,
) -> None:
    module = _load_pypi_publish()
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(
        "[project]\n"
        'name = "agi-app-weather-forecast"\n'
        'version = "2026.07.17"\n'
        f'dependencies = ["{requirement}"]\n',
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="excluded by asset requirement"):
        module.pin_internal_deps_for_package(
            "agi-app-weather-forecast",
            pyproject,
            {"agi-env": "2026.07.30"},
            selected_release_versions={"agi-env": "2026.07.30"},
        )


def test_main_does_not_rewrite_builtin_apps_for_umbrella_build(tmp_path, monkeypatch) -> None:
    module = _load_pypi_publish()

    umbrella_pyproject = tmp_path / "pyproject.toml"
    umbrella_pyproject.write_text(
        "[project]\nname = 'agilab'\nversion = '2026.04.28.post3'\ndependencies = []\n",
        encoding="utf-8",
    )
    cfg = module.Cfg(
        repo="testpypi",
        dist="both",
        skip_existing=True,
        retries=1,
        dry_run=False,
        verbose=False,
        version="2026.04.28.post4",
        purge_before=False,
        purge_after=False,
        cleanup_only=False,
        clean_days=None,
        clean_delete_project=False,
        cleanup_user=None,
        cleanup_pass=None,
        cleanup_timeout=0,
        skip_cleanup=True,
        yank_previous=False,
        git_tag=False,
        git_commit_version=False,
        git_reset_on_failure=True,
        pypirc_check=False,
        packages=["agilab"],
        gen_docs=False,
    )
    order: list[str] = []

    monkeypatch.setattr(module, "parse_args", lambda: object())
    monkeypatch.setattr(module, "make_cfg", lambda _args: cfg)
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
    _write_public_docs_index(tmp_path)
    monkeypatch.setattr(module, "CORE", [])
    monkeypatch.setattr(module, "UMBRELLA", ("agilab", umbrella_pyproject, tmp_path))
    monkeypatch.setattr(module, "pypi_releases", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(module, "remove_symlinks_for_umbrella", lambda: [])
    monkeypatch.setattr(module, "restore_symlinks", lambda _entries: None)
    monkeypatch.setattr(module, "update_selected_badges", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "sync_builtin_app_versions", lambda *_args, **_kwargs: order.append("sync-builtin"))
    monkeypatch.setattr(module, "uv_build_repo_root", lambda *_args, **_kwargs: order.append("build-root"))
    monkeypatch.setattr(module, "dist_files_root", lambda: [str(tmp_path / "dist" / "agilab.whl")])
    monkeypatch.setattr(module, "twine_check", lambda _files: None)
    monkeypatch.setattr(module, "twine_upload", lambda *_args, **_kwargs: None)

    module.main()

    assert order == ["build-root"]


def test_require_safe_pypi_release_rejects_missing_repo_sync_flags() -> None:
    module = _load_pypi_publish()

    cfg = module.Cfg(
        repo="pypi",
        dist="both",
        skip_existing=True,
        retries=1,
        dry_run=False,
        verbose=False,
        version=None,
        purge_before=False,
        purge_after=False,
        cleanup_only=False,
        clean_days=None,
        clean_delete_project=False,
        cleanup_user=None,
        cleanup_pass=None,
        cleanup_timeout=0,
        skip_cleanup=True,
        yank_previous=False,
        git_tag=False,
        git_commit_version=False,
        git_reset_on_failure=False,
        pypirc_check=False,
        packages=["agilab"],
        gen_docs=False,
    )

    try:
        module.require_safe_pypi_release(cfg)
    except SystemExit as exc:
        assert "--git-commit-version" in str(exc)
        assert "--git-tag" in str(exc)
        assert "--git-reset-on-failure" in str(exc)
    else:
        raise AssertionError("require_safe_pypi_release() should reject unsafe real PyPI publish settings")


def test_require_safe_pypi_release_accepts_valid_real_pypi_settings(monkeypatch) -> None:
    module = _load_pypi_publish()
    monkeypatch.setenv("AGILAB_ALLOW_LOCAL_PYPI_TWINE", "1")

    cfg = module.Cfg(
        repo="pypi",
        dist="both",
        skip_existing=True,
        retries=1,
        dry_run=False,
        verbose=False,
        version=None,
        purge_before=False,
        purge_after=False,
        cleanup_only=False,
        clean_days=None,
        clean_delete_project=False,
        cleanup_user=None,
        cleanup_pass=None,
        cleanup_timeout=0,
        skip_cleanup=True,
        yank_previous=False,
        git_tag=True,
        git_commit_version=True,
        git_reset_on_failure=True,
        pypirc_check=False,
        packages=["agilab"],
        gen_docs=False,
    )

    module.require_safe_pypi_release(cfg)


def test_twine_upload_rejects_real_pypi_uploads(monkeypatch) -> None:
    module = _load_pypi_publish()
    monkeypatch.setenv("AGILAB_ALLOW_LOCAL_PYPI_TWINE", "1")

    with pytest.raises(SystemExit, match="require a separately approved trusted publisher"):
        module.twine_upload(["dist/agilab-2026.06.13.whl"], "pypi", True, 1)


def test_require_safe_pypi_release_rejects_skipping_release_preflight() -> None:
    module = _load_pypi_publish()

    cfg = module.Cfg(
        repo="pypi",
        dist="both",
        skip_existing=True,
        retries=1,
        dry_run=False,
        verbose=False,
        version=None,
        purge_before=False,
        purge_after=False,
        cleanup_only=False,
        clean_days=None,
        clean_delete_project=False,
        cleanup_user=None,
        cleanup_pass=None,
        cleanup_timeout=0,
        skip_cleanup=True,
        yank_previous=False,
        git_tag=True,
        git_commit_version=True,
        git_reset_on_failure=True,
        pypirc_check=False,
        packages=["agilab"],
        gen_docs=False,
        release_preflight=False,
    )

    try:
        module.require_safe_pypi_release(cfg)
    except SystemExit as exc:
        assert "--skip-release-preflight" in str(exc)
    else:
        raise AssertionError("require_safe_pypi_release() should reject skipping real release preflight")


def test_public_post_release_policy_rejects_post_release_even_with_legacy_env(monkeypatch) -> None:
    module = _load_pypi_publish()
    monkeypatch.setenv("AGILAB_ALLOW_PYPI_POST_RELEASE", "1")
    monkeypatch.setenv("AGILAB_PYPI_POST_RELEASE_REASON", "critical provenance attestation repair")

    with pytest.raises(SystemExit) as excinfo:
        module.require_public_post_release_policy(
            _base_cfg(module, repo="pypi", git_tag=True, git_commit_version=True, git_reset_on_failure=True),
            {"agilab": "2026.05.18.post1"},
        )

    message = str(excinfo.value)
    assert ".postN releases are forbidden" in message
    assert "YYYY.MM.DD.N" in message
    assert "vYYYY.MM.DD_N" in message


def test_public_post_release_policy_accepts_hotfix_and_rejects_dry_run_post_release() -> None:
    module = _load_pypi_publish()
    module.require_public_post_release_policy(
        _base_cfg(module, repo="pypi", git_tag=True, git_commit_version=True, git_reset_on_failure=True),
        {"agilab": "2026.05.18.1"},
    )

    with pytest.raises(SystemExit) as excinfo:
        module.require_public_post_release_policy(
            _base_cfg(module, repo="pypi", dry_run=True),
            {"agilab": "2026.05.18.post1"},
        )

    assert ".postN releases are forbidden" in str(excinfo.value)


def test_release_preflight_profiles_only_for_real_pypi() -> None:
    module = _load_pypi_publish()

    assert module.release_preflight_profiles(module.Cfg(repo="testpypi", dist="both", skip_existing=True, retries=1, dry_run=False, verbose=False, version=None, purge_before=False, purge_after=False, cleanup_only=False, clean_days=None, clean_delete_project=False, cleanup_user=None, cleanup_pass=None, cleanup_timeout=0, skip_cleanup=True, yank_previous=False, git_tag=False, git_commit_version=False, git_reset_on_failure=False, pypirc_check=False, packages=None, gen_docs=False)) == []

    profiles = module.release_preflight_profiles(
        module.Cfg(
            repo="pypi",
            dist="both",
            skip_existing=True,
            retries=1,
            dry_run=False,
            verbose=False,
            version=None,
            purge_before=False,
            purge_after=False,
            cleanup_only=False,
            clean_days=None,
            clean_delete_project=False,
            cleanup_user=None,
            cleanup_pass=None,
            cleanup_timeout=0,
            skip_cleanup=True,
            yank_previous=False,
            git_tag=True,
            git_commit_version=True,
            git_reset_on_failure=True,
            pypirc_check=False,
            packages=["agilab"],
            gen_docs=False,
        )
    )

    assert profiles == [
        "docs",
        "installer",
        "shared-core-typing",
        "dependency-policy",
        "release-proof",
    ]


def test_run_release_preflight_cleans_stale_coverage_before_workflow(tmp_path, monkeypatch) -> None:
    module = _load_pypi_publish()
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
    stale_paths = [
        tmp_path / ".coverage.agi-gui",
        tmp_path / ".coverage.agi-core-combined",
        tmp_path / "coverage-agi-gui.xml",
    ]
    for path in stale_paths:
        path.write_text("stale", encoding="utf-8")
    calls = []

    def fake_run(cmd, *, cwd=None, **_kwargs):
        calls.append((cmd, cwd, [path.exists() for path in stale_paths]))

    monkeypatch.setattr(module, "run", fake_run)

    module.run_release_preflight(
        _base_cfg(
            module,
            repo="pypi",
            git_tag=False,
            git_commit_version=True,
            git_reset_on_failure=True,
        )
    )

    assert calls
    assert calls[0][1] == tmp_path
    assert calls[0][2] == [False, False, False]
    assert "tools/workflow_parity.py" in calls[0][0]
    assert calls[0][0][-2:] == ["--profile", "release-proof"]


def test_validate_wheel_external_machine_metadata_rejects_unmarked_mlx(tmp_path) -> None:
    module = _load_pypi_publish()
    wheel = tmp_path / "agilab-2026.5.5-py3-none-any.whl"
    _write_wheel_metadata(wheel, requires_dist=["mlx>=0.31.2", "mlx-lm>=0.31.3"])

    with pytest.raises(SystemExit, match="external-machine safe"):
        module.validate_wheel_external_machine_metadata([str(wheel)])


def test_validate_wheel_external_machine_metadata_accepts_apple_silicon_marked_mlx(tmp_path) -> None:
    module = _load_pypi_publish()
    wheel = tmp_path / "agilab-2026.5.5-py3-none-any.whl"
    marker = 'sys_platform == "darwin" and platform_machine == "arm64"'
    _write_wheel_metadata(
        wheel,
        requires_dist=[f"mlx>=0.31.2; {marker}", f"mlx-lm>=0.31.3; {marker}"],
    )

    module.validate_wheel_external_machine_metadata([str(wheel)])


def test_pre_upload_external_install_guard_dry_runs_release_wheel_matrix(tmp_path, monkeypatch) -> None:
    module = _load_pypi_publish()
    wheel = tmp_path / "agilab-2026.5.5-py3-none-any.whl"
    _write_wheel_metadata(wheel, requires_dist=[])
    calls: list[list[str]] = []

    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(module, "EXTERNAL_INSTALL_PLATFORMS", ("x86_64-pc-windows-msvc", "x86_64-unknown-linux-gnu"))
    monkeypatch.setattr(module, "run", lambda cmd, **_kwargs: calls.append(cmd))

    module.run_pre_upload_external_install_guard(
        _base_cfg(module, repo="pypi", git_tag=True, git_commit_version=True, git_reset_on_failure=True),
        [str(wheel), str(tmp_path / "agilab-2026.5.5.tar.gz")],
    )

    assert len(calls) == 2
    assert all("--dry-run" in call for call in calls)
    assert all("--python-version" in call and "3.13" in call for call in calls)
    assert [call[call.index("--python-platform") + 1] for call in calls] == [
        "x86_64-pc-windows-msvc",
        "x86_64-unknown-linux-gnu",
    ]
    assert all(str(wheel) in call for call in calls)


def test_external_install_platforms_cover_both_macos_architectures_without_duplicates() -> None:
    module = _load_pypi_publish()

    assert set(module.EXTERNAL_INSTALL_PLATFORMS) == {
        "x86_64-pc-windows-msvc", "x86_64-unknown-linux-gnu",
        "x86_64-apple-darwin", "aarch64-apple-darwin",
    }
    assert len(module.EXTERNAL_INSTALL_PLATFORMS) == len(set(module.EXTERNAL_INSTALL_PLATFORMS))


def test_pre_upload_external_install_guard_resolves_root_extras_with_local_library_wheels(tmp_path, monkeypatch) -> None:
    module = _load_pypi_publish()
    wheel = tmp_path / "agilab-2026.5.5-py3-none-any.whl"
    library = tmp_path / "agi_web-2026.5.5-py3-none-any.whl"
    _write_wheel_metadata(wheel, requires_dist=['missing-ui-package==0; extra == "ui"'],
                          name="AgIlAb", provides_extra=["notebook", "offline", "ui", "core"])
    _write_wheel_metadata(library, requires_dist=[], name="agi-web", provides_extra=["notebook"])
    calls: list[list[str]] = []
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(module, "run", lambda cmd, **_kwargs: calls.append(cmd))

    module.run_pre_upload_external_install_guard(
        _base_cfg(module, repo="pypi"), [str(wheel), str(library)],
    )

    assert len(calls) == 2 * len(module.EXTERNAL_INSTALL_PLATFORMS)
    targets = [call[call.index("--target") + 1] for call in calls]
    assert len(set(targets)) == len(targets)
    for platform in module.EXTERNAL_INSTALL_PLATFORMS:
        platform_calls = [call for call in calls if call[call.index("--python-platform") + 1] == platform]
        assert len(platform_calls) == 2
        base, combined = platform_calls
        assert str(wheel) in base and f"{wheel}[core,ui,notebook]" in combined
        assert str(library) in base and str(library) in combined
        assert Path(base[base.index("--target") + 1]).parts[-2:] == (platform, "base")
        assert Path(combined[combined.index("--target") + 1]).parts[-2:] == (platform, "root-core-ui-notebook")
        assert all("--no-build" not in call for call in platform_calls)


@pytest.mark.parametrize(
    ("name", "extras"),
    [("agilab", []), ("agilab", ["notebook-agent"]), ("agi-web", ["core", "ui", "notebook"])],
)
def test_pre_upload_external_install_guard_retains_bare_matrix_without_root_standard_extras(
    tmp_path, monkeypatch, name, extras,
) -> None:
    module = _load_pypi_publish()
    wheel = tmp_path / "package-2026.5.5-py3-none-any.whl"
    _write_wheel_metadata(wheel, requires_dist=[], name=name, provides_extra=extras)
    calls: list[list[str]] = []
    monkeypatch.setattr(module, "run", lambda cmd, **_kwargs: calls.append(cmd))

    module.run_pre_upload_external_install_guard(_base_cfg(module, repo="pypi"), [str(wheel)])

    assert len(calls) == len(module.EXTERNAL_INSTALL_PLATFORMS)
    assert all(call[-1] == str(wheel) for call in calls)


def test_pre_upload_external_install_guard_propagates_extra_only_resolver_failure(tmp_path, monkeypatch) -> None:
    module = _load_pypi_publish()
    wheel = tmp_path / "agilab-2026.5.5-py3-none-any.whl"
    _write_wheel_metadata(wheel, requires_dist=['missing-ui-package==0; extra == "ui"'], provides_extra=["ui"])
    calls: list[list[str]] = []

    def resolver(cmd, **_kwargs):
        calls.append(cmd)
        if cmd[-1] == f"{wheel}[ui]":
            raise SystemExit("synthetic UI dependency resolution failure")

    monkeypatch.setattr(module, "run", resolver)

    with pytest.raises(SystemExit, match="synthetic UI dependency resolution failure"):
        module.run_pre_upload_external_install_guard(_base_cfg(module, repo="pypi"), [str(wheel)])

    assert len(calls) == 2
    assert calls[0][-1] == str(wheel)
    assert calls[1][-1] == f"{wheel}[ui]"


@pytest.mark.parametrize(
    ("name", "extras", "error"),
    [(None, [], "one valid Name"), ("invalid/name", [], "one valid Name"),
     ("agilab", ["ui", "UI"], "duplicate Provides-Extra"),
     ("agilab", ["not a valid extra"], "invalid Provides-Extra")],
)
def test_pre_upload_external_install_guard_rejects_invalid_profile_metadata_before_resolving(
    tmp_path, monkeypatch, name, extras, error,
) -> None:
    module = _load_pypi_publish()
    wheel = tmp_path / "agilab-2026.5.5-py3-none-any.whl"
    _write_wheel_metadata(wheel, requires_dist=[], name=name, provides_extra=extras)
    calls: list[list[str]] = []
    monkeypatch.setattr(module, "run", lambda cmd, **_kwargs: calls.append(cmd))

    with pytest.raises(SystemExit, match=error):
        module.run_pre_upload_external_install_guard(_base_cfg(module, repo="pypi"), [str(wheel)])

    assert calls == []


def test_pre_upload_external_install_guard_rejects_ambiguous_root_wheels(tmp_path, monkeypatch) -> None:
    module = _load_pypi_publish()
    wheels = [tmp_path / "agilab-2026.5.5-py3-none-any.whl", tmp_path / "agilab-2026.5.6-py3-none-any.whl"]
    for wheel in wheels:
        _write_wheel_metadata(wheel, requires_dist=[], provides_extra=["ui"])
    calls: list[list[str]] = []
    monkeypatch.setattr(module, "run", lambda cmd, **_kwargs: calls.append(cmd))

    with pytest.raises(SystemExit, match="at most one root agilab wheel"):
        module.run_pre_upload_external_install_guard(_base_cfg(module, repo="pypi"), [str(wheel) for wheel in wheels])

    assert calls == []


@pytest.mark.parametrize("ambiguity", ["duplicate-name", "duplicate-metadata"])
def test_pre_upload_external_install_guard_rejects_ambiguous_wheel_identity(
    tmp_path, monkeypatch, ambiguity,
) -> None:
    module = _load_pypi_publish()
    wheel = tmp_path / "agilab-2026.5.5-py3-none-any.whl"
    metadata = "Metadata-Version: 2.1\nName: agilab\nVersion: 2026.5.5\nProvides-Extra: ui\n"
    with zipfile.ZipFile(wheel, "w") as archive:
        if ambiguity == "duplicate-name":
            metadata += "Name: agi-web\n"
        archive.writestr("agilab-2026.5.5.dist-info/METADATA", metadata)
        if ambiguity == "duplicate-metadata":
            archive.writestr("other-2026.5.5.dist-info/METADATA", metadata)
    calls: list[list[str]] = []
    monkeypatch.setattr(module, "run", lambda cmd, **_kwargs: calls.append(cmd))
    error = "one valid Name" if ambiguity == "duplicate-name" else "exactly one dist-info/METADATA"

    with pytest.raises(SystemExit, match=error):
        module.run_pre_upload_external_install_guard(_base_cfg(module, repo="pypi"), [str(wheel)])

    assert calls == []


def test_compute_unified_version_rejects_auto_post_when_latest_release_is_newer_on_pypi(monkeypatch) -> None:
    module = _load_pypi_publish()

    class _FixedDatetime:
        @staticmethod
        def now(_tz):
            return datetime(2026, 4, 24, 10, 0, 0, tzinfo=timezone.utc)

    releases = {
        "agi-env": {"2026.4.25"},
        "agi-node": {"2026.4.25"},
        "agilab": {"2026.4.25"},
    }

    monkeypatch.setattr(module, "datetime", _FixedDatetime)
    monkeypatch.setattr(
        module,
        "pypi_releases",
        lambda name, _repo: releases.get(name, set()),
    )

    try:
        module.compute_unified_version(
            ["agi-env", "agi-node", "agilab"],
            "pypi",
            None,
        )
    except SystemExit as exc:
        assert "Automatic .postN PyPI version bumps are disabled" in str(exc)
        assert "agi-env: 2026.4.25" in str(exc)
    else:
        raise AssertionError("compute_unified_version() should not auto-create .postN on real PyPI")


def test_compute_unified_version_uses_today_base_without_post_on_pypi(monkeypatch) -> None:
    module = _load_pypi_publish()

    class _FixedDatetime:
        @staticmethod
        def now(_tz):
            return datetime(2026, 4, 29, 10, 0, 0, tzinfo=timezone.utc)

    monkeypatch.setattr(module, "datetime", _FixedDatetime)
    monkeypatch.setattr(module, "pypi_releases", lambda *_args, **_kwargs: set())

    chosen, collisions = module.compute_unified_version(
        ["agi-env", "agi-node", "agilab"],
        "pypi",
        None,
    )

    assert chosen == "2026.04.29"
    assert collisions == {"agi-env": [], "agi-node": [], "agilab": []}


def test_compute_unified_version_accepts_explicit_release_candidate_on_pypi(monkeypatch) -> None:
    module = _load_pypi_publish()

    monkeypatch.setattr(module, "pypi_releases", lambda *_args, **_kwargs: set())

    chosen, collisions = module.compute_unified_version(
        ["agi-env", "agilab"],
        "pypi",
        "2026.05.18rc1",
    )

    assert chosen == "2026.05.18rc1"
    assert collisions == {"agi-env": [], "agilab": []}


def test_compute_unified_version_handles_testpypi_canonicalized_date_posts(monkeypatch) -> None:
    module = _load_pypi_publish()

    class _FixedDatetime:
        @staticmethod
        def now(_tz):
            return datetime(2026, 4, 28, 10, 0, 0, tzinfo=timezone.utc)

    releases = {
        "agi-env": {"2026.4.28.post2"},
        "agi-node": {"2026.4.28.post1"},
        "agilab": {"2026.4.28.post2"},
    }

    monkeypatch.setattr(module, "datetime", _FixedDatetime)
    monkeypatch.setattr(
        module,
        "pypi_releases",
        lambda name, _repo: releases.get(name, set()),
    )

    chosen, collisions = module.compute_unified_version(
        ["agi-env", "agi-node", "agilab"],
        "testpypi",
        None,
    )

    assert chosen == "2026.04.28.post3"
    assert collisions == {
        "agi-env": ["2026.4.28.post2"],
        "agi-node": ["2026.4.28.post1"],
        "agilab": ["2026.4.28.post2"],
    }


def test_compute_unified_version_rejects_explicit_canonical_collision_on_pypi(monkeypatch) -> None:
    module = _load_pypi_publish()

    releases = {
        "agi-env": {"2026.4.28.post2"},
        "agilab": {"2026.4.28.post2"},
    }
    monkeypatch.setattr(
        module,
        "pypi_releases",
        lambda name, _repo: releases.get(name, set()),
    )

    try:
        module.compute_unified_version(
            ["agi-env", "agilab"],
            "pypi",
            "2026.04.28.post2",
        )
    except SystemExit as exc:
        assert "Automatic .postN PyPI version bumps are disabled" in str(exc)
        assert "agi-env: 2026.4.28.post2" in str(exc)
    else:
        raise AssertionError("compute_unified_version() should reject explicit collisions on real PyPI")


def test_compute_unified_version_rejects_free_explicit_version_below_latest_release(monkeypatch) -> None:
    module = _load_pypi_publish()

    releases = {
        "agi-env": {"2026.4.25"},
        "agilab": {"2026.4.25"},
    }
    monkeypatch.setattr(
        module,
        "pypi_releases",
        lambda name, _repo: releases.get(name, set()),
    )

    try:
        module.compute_unified_version(["agi-env", "agilab"], "pypi", "2026.4.24.post1")
    except SystemExit as exc:
        assert "Computed version 2026.4.24.post1 is lower than existing release 2026.4.25" in str(exc)
    else:
        raise AssertionError("compute_unified_version() should reject computed lower versions")


def test_compute_date_tag_without_collision(monkeypatch) -> None:
    module = _load_pypi_publish()

    class _FixedDatetime:
        @staticmethod
        def now(_tz):
            return datetime(2026, 3, 20, 10, 0, 0, tzinfo=timezone.utc)

    monkeypatch.setattr(module, "datetime", _FixedDatetime)
    monkeypatch.setattr(module, "_tag_exists", lambda _tag, repo=None: False)

    assert module.compute_date_tag() == "2026.03.20"


def test_compute_date_tag_with_collisions(monkeypatch) -> None:
    module = _load_pypi_publish()

    class _FixedDatetime:
        @staticmethod
        def now(_tz):
            return datetime(2026, 3, 20, 10, 0, 0, tzinfo=timezone.utc)

    existing = {"v2026.03.20", "v2026.03.20-2"}
    monkeypatch.setattr(module, "datetime", _FixedDatetime)
    monkeypatch.setattr(module, "_tag_exists", lambda tag, repo=None: tag in existing)

    assert module.compute_date_tag() == "2026.03.20-3"


def test_compute_release_tag_for_hotfix_uses_underscore_suffix(monkeypatch) -> None:
    module = _load_pypi_publish()
    monkeypatch.setattr(module, "_tag_exists", lambda _tag, repo=None: False)

    assert module.compute_release_tag_for_version("2026.03.20.1") == "2026.03.20_1"


def test_compute_release_tag_for_hotfix_keeps_retry_collision_suffix(monkeypatch) -> None:
    module = _load_pypi_publish()
    existing = {"v2026.03.20_1", "v2026.03.20_1-2"}
    monkeypatch.setattr(module, "_tag_exists", lambda tag, repo=None: tag in existing)

    assert module.compute_release_tag_for_version("2026.03.20.1") == "2026.03.20_1-3"


def test_github_release_notes_lists_published_packages() -> None:
    module = _load_pypi_publish()

    notes = module.github_release_notes("2026.4.27", ["agi-env", "agilab"])

    assert "Published AGILAB 2026.4.27 to PyPI." in notes
    assert "Packages: agi-env, agilab" in notes


def test_create_or_update_github_release_creates_missing_release(monkeypatch, tmp_path) -> None:
    module = _load_pypi_publish()
    calls: list[list[str]] = []

    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(module.shutil, "which", lambda name: "/usr/bin/gh" if name == "gh" else None)
    monkeypatch.setattr(
        module.subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(args[0], 1),
    )
    monkeypatch.setattr(module, "run", lambda cmd, cwd=None, env=None, timeout=None: calls.append(cmd))

    module.create_or_update_github_release("2026.04.24", "2026.4.27", ["agilab"])

    assert calls == [
        [
            "/usr/bin/gh",
            "release",
            "create",
            "v2026.04.24",
            "--title",
            "AGILAB 2026.4.27",
            "--notes",
            "Published AGILAB 2026.4.27 to PyPI.\n\nPackages: agilab\n",
            "--verify-tag",
            "--latest",
        ]
    ]


def test_create_or_update_github_release_updates_existing_release(monkeypatch, tmp_path) -> None:
    module = _load_pypi_publish()
    calls: list[list[str]] = []

    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(module.shutil, "which", lambda name: "/usr/bin/gh" if name == "gh" else None)
    monkeypatch.setattr(
        module.subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(args[0], 0),
    )
    monkeypatch.setattr(module, "run", lambda cmd, cwd=None, env=None, timeout=None: calls.append(cmd))

    module.create_or_update_github_release("v2026.04.24", "2026.4.27", ["agilab"])

    assert calls == [
        [
            "/usr/bin/gh",
            "release",
            "edit",
            "v2026.04.24",
            "--title",
            "AGILAB 2026.4.27",
            "--notes",
            "Published AGILAB 2026.4.27 to PyPI.\n\nPackages: agilab\n",
            "--latest",
        ]
    ]


def test_create_or_update_github_release_requires_gh(monkeypatch) -> None:
    module = _load_pypi_publish()
    monkeypatch.setattr(module.shutil, "which", lambda _name: None)

    try:
        module.create_or_update_github_release("2026.04.24", "2026.4.27", ["agilab"])
    except SystemExit as exc:
        assert "requires the GitHub CLI" in str(exc)
    else:
        raise AssertionError("create_or_update_github_release() should require gh")


def test_delete_former_github_release_deletes_first_non_current_release(monkeypatch, tmp_path) -> None:
    module = _load_pypi_publish()
    calls: list[list[str]] = []

    def fake_subprocess_run(cmd, **_kwargs):
        assert cmd == ["/usr/bin/gh", "release", "list", "--limit", "20", "--json", "tagName"]
        return subprocess.CompletedProcess(
            cmd,
            0,
            stdout='[{"tagName": "v2026.04.29"}, {"tagName": "v2026.04.28"}, {"tagName": "v2026.04.27"}]',
            stderr="",
        )

    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(module.shutil, "which", lambda name: "/usr/bin/gh" if name == "gh" else None)
    monkeypatch.setattr(module.subprocess, "run", fake_subprocess_run)
    monkeypatch.setattr(module, "run", lambda cmd, cwd=None, env=None, timeout=None: calls.append(cmd))

    deleted = module.delete_former_github_release("2026.04.29")

    assert deleted == "v2026.04.28"
    assert calls == [["/usr/bin/gh", "release", "delete", "v2026.04.28", "--yes"]]


def test_delete_former_github_release_noops_when_only_current_release_exists(monkeypatch, tmp_path) -> None:
    module = _load_pypi_publish()
    calls: list[list[str]] = []

    def fake_subprocess_run(cmd, **_kwargs):
        return subprocess.CompletedProcess(cmd, 0, stdout='[{"tagName": "v2026.04.29"}]', stderr="")

    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(module.shutil, "which", lambda name: "/usr/bin/gh" if name == "gh" else None)
    monkeypatch.setattr(module.subprocess, "run", fake_subprocess_run)
    monkeypatch.setattr(module, "run", lambda cmd, cwd=None, env=None, timeout=None: calls.append(cmd))

    assert module.delete_former_github_release("v2026.04.29") is None
    assert calls == []


def test_require_safe_pypi_release_rejects_former_release_delete_without_github_release() -> None:
    module = _load_pypi_publish()

    cfg = module.Cfg(
        repo="testpypi",
        dist="both",
        skip_existing=True,
        retries=1,
        dry_run=False,
        verbose=False,
        version=None,
        purge_before=False,
        purge_after=False,
        cleanup_only=False,
        clean_days=None,
        clean_delete_project=False,
        cleanup_user=None,
        cleanup_pass=None,
        cleanup_timeout=0,
        skip_cleanup=True,
        yank_previous=False,
        git_tag=False,
        git_commit_version=False,
        git_reset_on_failure=False,
        pypirc_check=False,
        packages=["agilab"],
        gen_docs=False,
        delete_former_github_release=True,
    )

    try:
        module.require_safe_pypi_release(cfg)
    except SystemExit as exc:
        assert "--delete-former-github-release requires --repo pypi --git-tag" in str(exc)
    else:
        raise AssertionError("require_safe_pypi_release() should reject impossible GitHub release cleanup")


def test_exact_release_regex_normalizes_zero_padded_versions() -> None:
    module = _load_pypi_publish()

    assert module.exact_release_regex("2026.04.29.post1") == r"^2026\.4\.29\.post1$"








def test_find_docs_repository_rejects_relative_external_repository(
    tmp_path, monkeypatch
) -> None:
    module = _load_pypi_publish()
    repo_root = tmp_path / "agilab"
    repo_root.mkdir()
    monkeypatch.setattr(module, "REPO_ROOT", repo_root)
    monkeypatch.delenv("AGILAB_DOCS_SOURCE", raising=False)

    generic_docs_repo = repo_root / "docs_repo"
    docs_source = generic_docs_repo / "docs" / "source"
    docs_source.mkdir(parents=True)
    (docs_source / "index.rst").write_text("Index\n", encoding="utf-8")

    monkeypatch.setenv("DOCS_REPOSITORY", "docs_repo")
    monkeypatch.setattr(module, "_is_git_repo", lambda path: path == generic_docs_repo)
    monkeypatch.chdir(tmp_path)

    with pytest.raises(SystemExit, match="external and private documentation exports are disabled"):
        module.find_docs_repository()


def test_find_docs_repository_rejects_relative_external_source(
    tmp_path, monkeypatch
) -> None:
    module = _load_pypi_publish()
    repo_root = tmp_path / "agilab"
    repo_root.mkdir()
    docs_repo = repo_root / "canonical_docs"
    docs_source = docs_repo / "docs" / "source"
    docs_source.mkdir(parents=True)
    (docs_source / "index.rst").write_text("Index\n", encoding="utf-8")
    monkeypatch.setattr(module, "REPO_ROOT", repo_root)
    monkeypatch.setenv("AGILAB_DOCS_SOURCE", "canonical_docs/docs/source")
    monkeypatch.setenv("DOCS_REPOSITORY", "must-not-be-used")
    monkeypatch.setattr(module, "_is_git_repo", lambda path: path == docs_repo)
    monkeypatch.chdir(tmp_path)

    with pytest.raises(SystemExit, match="external and private documentation exports are disabled"):
        module.find_docs_repository()


def test_find_docs_repository_rejects_arbitrary_source_even_inside_git_repo(
    tmp_path, monkeypatch
) -> None:
    module = _load_pypi_publish()
    repo_root = tmp_path / "agilab"
    repo_root.mkdir()
    docs_repo = repo_root / "canonical-repository"
    docs_source = docs_repo / "publication-tree"
    docs_source.mkdir(parents=True)
    (docs_source / "index.rst").write_text("Index\n", encoding="utf-8")
    monkeypatch.setattr(module, "REPO_ROOT", repo_root)
    monkeypatch.setenv("AGILAB_DOCS_SOURCE", "canonical-repository/publication-tree")
    monkeypatch.setenv("DOCS_REPOSITORY", "must-not-be-used")
    monkeypatch.setattr(module, "_is_git_repo", lambda path: path == docs_repo)

    with pytest.raises(SystemExit, match="external and private documentation exports are disabled"):
        module.find_docs_repository()


def test_planned_docs_release_rejects_missing_public_index(
    tmp_path, monkeypatch
) -> None:
    module = _load_pypi_publish()
    repo_root = tmp_path / "agilab"
    repo_root.mkdir()
    docs_repo = repo_root
    docs_source = docs_repo / "docs" / "source"
    docs_source.mkdir(parents=True)
    (docs_source / "guide.rst").write_text("Guide\n", encoding="utf-8")
    monkeypatch.setattr(module, "REPO_ROOT", repo_root)
    monkeypatch.setenv("AGILAB_DOCS_SOURCE", str(docs_source))
    monkeypatch.setattr(module, "_is_git_repo", lambda path: path == docs_repo)

    with pytest.raises(SystemExit, match="public docs index not found before publication"):
        module.validate_planned_docs_release("v2026.07.30")


@pytest.mark.parametrize("release_path", ["releases/tag/v2026.07.29", "releases/latest"])
def test_validate_planned_docs_release_is_non_mutating_for_future_tag(
    tmp_path, monkeypatch, release_path
) -> None:
    module = _load_pypi_publish()
    sync_docs = module._sync_docs_source_module()
    repo_root = tmp_path / "agilab"
    docs_repo = repo_root
    canonical_source = docs_repo / "docs" / "source"
    public_source = repo_root / "docs" / "source"
    canonical_source.mkdir(parents=True)
    public_source.mkdir(parents=True, exist_ok=True)
    old_index = (
        "For release-level evidence, inspect the `latest public GitHub release\n"
        f"<https://github.com/ThalesGroup/agilab/{release_path}>`__.\n"
    )
    (canonical_source / "index.rst").write_text(old_index, encoding="utf-8")
    (public_source / "index.rst").write_text(old_index, encoding="utf-8")
    sync_docs.write_target_only_mirror_stamp(public_source)
    stamp_path = sync_docs.stamp_path_for_target(public_source)
    before = {
        "canonical": (canonical_source / "index.rst").read_bytes(),
        "public": (public_source / "index.rst").read_bytes(),
        "stamp": stamp_path.read_bytes(),
    }
    monkeypatch.setattr(module, "REPO_ROOT", repo_root)
    monkeypatch.setenv("AGILAB_DOCS_SOURCE", str(canonical_source))
    monkeypatch.setattr(module, "_is_git_repo", lambda path: path == docs_repo)

    module.validate_planned_docs_release("v2099.01.01")

    assert (canonical_source / "index.rst").read_bytes() == before["canonical"]
    assert (public_source / "index.rst").read_bytes() == before["public"]
    assert stamp_path.read_bytes() == before["stamp"]


def test_docs_release_scope_follows_public_source(
    tmp_path, monkeypatch
) -> None:
    module = _load_pypi_publish()
    repo_root = tmp_path / "agilab"
    docs_repo = repo_root
    canonical_source = docs_repo / "docs" / "source"
    canonical_source.mkdir(parents=True)
    (canonical_source / "index.rst").write_text("Index\n", encoding="utf-8")
    monkeypatch.setattr(module, "REPO_ROOT", repo_root)
    monkeypatch.setenv("AGILAB_DOCS_SOURCE", str(canonical_source))
    monkeypatch.setattr(
        module,
        "_git_repository_root_for_path",
        lambda _path: docs_repo,
    )
    monkeypatch.setattr(
        module,
        "_git_status_paths",
        lambda _repo: ["docs/source/index.rst"],
    )

    assert module.ensure_docs_repo_release_ready(docs_repo) == [
        "docs/source/index.rst"
    ]


def test_docs_release_scope_rejects_paths_outside_public_source(
    tmp_path, monkeypatch
) -> None:
    module = _load_pypi_publish()
    repo_root = tmp_path / "agilab"
    docs_repo = repo_root
    canonical_source = docs_repo / "docs" / "source"
    canonical_source.mkdir(parents=True)
    (canonical_source / "index.rst").write_text("Index\n", encoding="utf-8")
    monkeypatch.setattr(module, "REPO_ROOT", repo_root)
    monkeypatch.setenv("AGILAB_DOCS_SOURCE", str(canonical_source))
    monkeypatch.setattr(
        module,
        "_git_repository_root_for_path",
        lambda _path: docs_repo,
    )
    monkeypatch.setattr(
        module,
        "_git_status_paths",
        lambda _repo: ["outside/unrelated.rst"],
    )

    with pytest.raises(SystemExit, match="release-managed docs/source/"):
        module.ensure_docs_repo_release_ready(docs_repo)


def test_unpublished_commit_scope_follows_public_source(
    tmp_path, monkeypatch
) -> None:
    module = _load_pypi_publish()
    repo_root = tmp_path / "agilab"
    docs_repo = repo_root
    canonical_source = docs_repo / "docs" / "source"
    canonical_source.mkdir(parents=True)
    (canonical_source / "index.rst").write_text("Index\n", encoding="utf-8")
    monkeypatch.setattr(module, "REPO_ROOT", repo_root)
    monkeypatch.setenv("AGILAB_DOCS_SOURCE", str(canonical_source))
    monkeypatch.setattr(
        module,
        "_git_repository_root_for_path",
        lambda _path: docs_repo,
    )
    monkeypatch.setattr(
        module.subprocess,
        "run",
        lambda *_args, **_kwargs: subprocess.CompletedProcess(
            ["git"], 0, stdout="abc123\n", stderr=""
        ),
    )
    monkeypatch.setattr(
        module,
        "_git_commit_paths",
        lambda _repo, _revision: ["docs/source/index.rst"],
    )

    assert module._unpublished_non_release_commits(docs_repo, "origin/main") == []


def test_main_rejects_missing_public_index_before_build_or_upload(
    tmp_path, monkeypatch
) -> None:
    module = _load_pypi_publish()
    repo_root = tmp_path / "agilab"
    repo_root.mkdir()
    docs_repo = repo_root
    docs_source = docs_repo / "docs" / "source"
    docs_source.mkdir(parents=True)
    (docs_source / "guide.rst").write_text("Guide\n", encoding="utf-8")
    cfg = _base_cfg(
        module,
        repo="pypi",
        version="2026.07.30",
        git_tag=True,
        packages=["agilab"],
    )
    calls: list[str] = []
    monkeypatch.setattr(module, "REPO_ROOT", repo_root)
    monkeypatch.setenv("AGILAB_DOCS_SOURCE", str(docs_source))
    monkeypatch.setattr(module, "_is_git_repo", lambda path: path == docs_repo)
    monkeypatch.setattr(module, "parse_args", lambda: object())
    monkeypatch.setattr(module, "make_cfg", lambda _args: cfg)
    monkeypatch.setattr(module, "require_safe_pypi_release", lambda _cfg: None)
    monkeypatch.setattr(
        module,
        "run_release_preflight",
        lambda _cfg: calls.append("preflight"),
    )
    monkeypatch.setattr(
        module,
        "uv_build_repo_root",
        lambda *_args, **_kwargs: calls.append("build"),
    )
    monkeypatch.setattr(
        module,
        "twine_upload",
        lambda *_args, **_kwargs: calls.append("upload"),
    )

    with pytest.raises(SystemExit, match="public docs index not found before publication"):
        module.main()

    assert calls == ["preflight"]


@pytest.mark.parametrize(
    ("key", "value", "message"),
    [
        ("AGILAB_DOCS_SOURCE", "", "AGILAB_DOCS_SOURCE is configured but empty"),
        (
            "AGILAB_DOCS_SOURCE",
            "missing/docs/source",
            "external and private documentation exports are disabled",
        ),
        ("DOCS_REPOSITORY", "", "DOCS_REPOSITORY is configured but empty"),
        (
            "DOCS_REPOSITORY",
            "missing-docs-repo",
            "external and private documentation exports are disabled",
        ),
    ],
)
def test_find_docs_repository_rejects_invalid_explicit_configuration_without_fallback(
    tmp_path, monkeypatch, key, value, message
) -> None:
    module = _load_pypi_publish()
    repo_root = tmp_path / "agilab"
    repo_root.mkdir()
    default_repo = tmp_path / "thales_agilab"
    default_repo.mkdir()
    monkeypatch.setattr(module, "REPO_ROOT", repo_root)
    monkeypatch.delenv("AGILAB_DOCS_SOURCE", raising=False)
    monkeypatch.delenv("DOCS_REPOSITORY", raising=False)
    monkeypatch.setenv(key, value)
    monkeypatch.setattr(module, "_is_git_repo", lambda path: path == default_repo)

    with pytest.raises(SystemExit, match=message):
        module.find_docs_repository()


@pytest.mark.parametrize(
    ("key", "value", "message"),
    [
        (
            "AGILAB_DOCS_SOURCE",
            "configured_docs/docs/source",
            "external and private documentation exports are disabled",
        ),
        (
            "DOCS_REPOSITORY",
            "configured_docs",
            "external and private documentation exports are disabled",
        ),
    ],
)
def test_find_docs_repository_rejects_explicit_non_git_path_without_fallback(
    tmp_path, monkeypatch, key, value, message
) -> None:
    module = _load_pypi_publish()
    repo_root = tmp_path / "agilab"
    repo_root.mkdir()
    configured_repo = repo_root / "configured_docs"
    configured_source = configured_repo / "docs" / "source"
    configured_source.mkdir(parents=True)
    (configured_source / "index.rst").write_text("Index\n", encoding="utf-8")
    default_repo = tmp_path / "thales_agilab"
    default_repo.mkdir()
    monkeypatch.setattr(module, "REPO_ROOT", repo_root)
    monkeypatch.delenv("AGILAB_DOCS_SOURCE", raising=False)
    monkeypatch.delenv("DOCS_REPOSITORY", raising=False)
    monkeypatch.setenv(key, value)
    monkeypatch.setattr(module, "_is_git_repo", lambda path: path == default_repo)

    with pytest.raises(SystemExit, match=message):
        module.find_docs_repository()


def test_builtin_app_pyprojects_includes_worker_manifests(tmp_path, monkeypatch) -> None:
    module = _load_pypi_publish()
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)

    app_pyproject = tmp_path / "src/agilab/apps/builtin/demo_project/pyproject.toml"
    worker_pyproject = tmp_path / "src/agilab/apps/builtin/demo_project/src/demo_worker/pyproject.toml"
    app_pyproject.parent.mkdir(parents=True)
    worker_pyproject.parent.mkdir(parents=True)
    app_pyproject.write_text("[project]\nname='demo_project'\nversion='1.0.0'\n", encoding="utf-8")
    worker_pyproject.write_text("[project]\nname='demo_worker'\nversion='1.0.0'\n", encoding="utf-8")

    assert module.builtin_app_pyprojects() == [app_pyproject, worker_pyproject]


def test_publishable_libs_include_asset_packages_in_release_order() -> None:
    module = _load_pypi_publish()

    package_names = [name for name, *_ in module.publishable_libs()]

    assert package_names == [package.name for package in LIBRARY_PACKAGE_CONTRACTS]
    assert "agi-pages" in package_names
    assert "agi-apps" in package_names
    assert package_names.index("agi-gui") < package_names.index("agi-pages")
    assert package_names.index("agi-core") < package_names.index("agi-apps")


def test_asset_packages_are_wheel_only_for_release_tooling() -> None:
    module = _load_pypi_publish()

    for package in WHEEL_ONLY_PACKAGE_NAMES:
        assert module.effective_dist_kind(package, "wheel") == "wheel"
        assert module.effective_dist_kind(package, "both") == "wheel"
        with pytest.raises(SystemExit, match=f"{package} is wheel-only"):
            module.effective_dist_kind(package, "sdist")
    assert module.effective_dist_kind("agilab", "both") == "both"


def test_git_paths_to_commit_collects_expected_files_without_duplicates(tmp_path, monkeypatch) -> None:
    module = _load_pypi_publish()
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)

    core_dir = tmp_path / "core" / "agi-env"
    core_dir.mkdir(parents=True)
    core_toml = core_dir / "pyproject.toml"
    core_toml.write_text("[project]\nname='agi-env'\nversion='1.0.0'\n", encoding="utf-8")
    core_readme = core_dir / "README.md"
    core_readme.write_text("core\n", encoding="utf-8")

    umbrella_dir = tmp_path
    umbrella_toml = umbrella_dir / "pyproject.toml"
    umbrella_toml.write_text("[project]\nname='agilab'\nversion='1.0.0'\n", encoding="utf-8")
    umbrella_readme = umbrella_dir / "README.md"
    umbrella_readme.write_text("umbrella\n", encoding="utf-8")
    umbrella_badge = tmp_path / "badges" / "pypi-version-agilab.svg"
    umbrella_badge.parent.mkdir(parents=True)
    umbrella_badge.write_text("badge\n", encoding="utf-8")
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text("# Changelog\n", encoding="utf-8")
    docs_index = tmp_path / "docs" / "source" / "index.rst"
    docs_index.parent.mkdir(parents=True)
    docs_index.write_text("docs\n", encoding="utf-8")
    docs_stamp = tmp_path / "docs" / ".docs_source_mirror_stamp.json"
    docs_stamp.write_text("{}\n", encoding="utf-8")
    release_proof_data = tmp_path / "docs" / "source" / "data" / "release_proof.toml"
    release_proof_data.parent.mkdir(parents=True, exist_ok=True)
    release_proof_data.write_text("[release]\n", encoding="utf-8")
    release_proof_page = tmp_path / "docs" / "source" / "release-proof.rst"
    release_proof_page.write_text("Release proof\n", encoding="utf-8")
    public_demo_test = tmp_path / "test" / "test_public_demo_links.py"
    public_demo_test.parent.mkdir(parents=True)
    public_demo_test.write_text("tests\n", encoding="utf-8")

    builtin_dir = tmp_path / "src" / "agilab" / "apps" / "builtin" / "flight_telemetry_project"
    builtin_dir.mkdir(parents=True)
    builtin_toml = builtin_dir / "pyproject.toml"
    builtin_toml.write_text("[project]\nname='flight_telemetry_project'\nversion='1.0.0'\n", encoding="utf-8")

    monkeypatch.setattr(module, "CORE", [("agi-env", core_toml, core_dir)])
    monkeypatch.setattr(module, "UMBRELLA", ("agilab", umbrella_toml, umbrella_dir))
    monkeypatch.setattr(module, "builtin_app_pyprojects", lambda: [builtin_toml, builtin_toml])

    paths = module.git_paths_to_commit(include_docs=True)

    assert paths == [
        "core/agi-env/pyproject.toml",
        "core/agi-env/README.md",
        "pyproject.toml",
        "src/agilab/apps/builtin/flight_telemetry_project/pyproject.toml",
        "README.md",
        "badges/pypi-version-agilab.svg",
        "CHANGELOG.md",
        "docs/.docs_source_mirror_stamp.json",
        "docs/source/index.rst",
        "docs/source/data/release_proof.toml",
        "docs/source/release-proof.rst",
    ]


def test_update_public_release_references_updates_docs_and_changelog_not_tests(tmp_path, monkeypatch) -> None:
    module = _load_pypi_publish()
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)

    docs_repo = tmp_path / "thales_agilab"
    canonical_index = docs_repo / "docs" / "source" / "index.rst"
    canonical_index.parent.mkdir(parents=True)
    canonical_index.write_text(
        "For release-level evidence, inspect the `latest public GitHub release\n"
        "<https://github.com/ThalesGroup/agilab/releases/tag/v2026.04.01>`__.\n",
        encoding="utf-8",
    )
    public_index = tmp_path / "docs" / "source" / "index.rst"
    public_index.parent.mkdir(parents=True)
    public_index.write_text(canonical_index.read_text(encoding="utf-8"), encoding="utf-8")
    stamp = tmp_path / "docs" / ".docs_source_mirror_stamp.json"
    stamp.write_text("{}\n", encoding="utf-8")
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text("# Changelog\n\n## [2026.04.01] - 2026-04-01\n\nOld.\n", encoding="utf-8")
    public_test = tmp_path / "test" / "test_public_demo_links.py"
    public_test.parent.mkdir(parents=True)
    public_test.write_text(
        'RELEASES_URL = "https://github.com/ThalesGroup/agilab/releases"\n'
        'LATEST_RELEASE_URL = f"{RELEASES_URL}/tag/v2026.04.01"\n',
        encoding="utf-8",
    )

    def _fake_sync(source: Path) -> None:
        raise AssertionError(f"public release must not copy a separate docs tree: {source}")

    monkeypatch.setattr(module, "find_docs_repository", lambda: (docs_repo, "default"))
    monkeypatch.setattr(module, "sync_docs_source_mirror", _fake_sync)
    refreshed_release_proofs: list[str] = []
    monkeypatch.setattr(module, "update_release_proof_references", refreshed_release_proofs.append)

    module.update_public_release_references(
        "2026.04.24",
        "2026.4.27",
        ["agilab", "agi-core", "agi-env"],
    )

    release_url = "https://github.com/ThalesGroup/agilab/releases/tag/v2026.04.24"
    assert "v2026.04.01" in canonical_index.read_text(encoding="utf-8")
    assert release_url in public_index.read_text(encoding="utf-8")
    changelog_text = changelog.read_text(encoding="utf-8")
    assert "## [2026.4.27] - 2026-04-24" in changelog_text
    assert "Published AGILAB `2026.4.27` to PyPI for `agilab`, `agi-core`, and `agi-env`." in changelog_text
    assert f"[2026.4.27]: {release_url}" in changelog_text
    assert 'LATEST_RELEASE_URL = f"{RELEASES_URL}/tag/v2026.04.01"' in public_test.read_text(encoding="utf-8")
    assert refreshed_release_proofs == ["2026.04.24"]


def test_changelog_release_entry_moves_unreleased_notes_into_new_release(
    tmp_path, monkeypatch
) -> None:
    module = _load_pypi_publish()
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text(
        "# Changelog\n\n"
        "## Unreleased\n\n"
        "### Security\n\n"
        "- Hardened the runtime boundary.\n\n"
        "### Changed\n\n"
        "- Added replay evidence.\n\n"
        "## [2026.07.04] - 2026-07-04\n\n"
        "Previous release.\n",
        encoding="utf-8",
    )

    module.update_changelog_release_entry(
        "2026.07.17",
        "v2026.07.17",
        ["agi-core", "agilab"],
    )

    text = changelog.read_text(encoding="utf-8")
    assert "## Unreleased\n\n## [2026.07.17]" in text
    release = text.split("## [2026.07.17]", 1)[1].split("## [2026.07.04]", 1)[0]
    assert "- Hardened the runtime boundary." in release
    assert "- Added replay evidence." in release
    assert release.count("### Changed") == 1
    assert "./dev actions pypi-publish" in release
    assert "Pushing a tag does not trigger" in release
    assert "after pushing the tag" not in release
    assert "Published AGILAB `2026.07.17` to PyPI for `agi-core` and `agilab`." in release


def test_changelog_release_entry_repair_preserves_existing_notes_and_unreleased(
    tmp_path, monkeypatch
) -> None:
    module = _load_pypi_publish()
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text(
        "# Changelog\n\n"
        "## Unreleased\n\n"
        "### Fixed\n\n"
        "- A fix merged after the release.\n\n"
        "## [2026.07.17] - 2026-07-17\n\n"
        "GitHub Release: https://github.com/ThalesGroup/agilab/releases/tag/v2026.07.17\n\n"
        "### Security\n\n"
        "- Original detailed release note.\n",
        encoding="utf-8",
    )

    module.update_changelog_release_entry(
        "2026.07.17",
        "v2026.07.17",
        ["agilab"],
    )

    text = changelog.read_text(encoding="utf-8")
    assert "- A fix merged after the release." in text
    assert "- Original detailed release note." in text
    assert text.count("## [2026.07.17]") == 1


def test_update_public_demo_release_test_skips_manifest_backed_constant(tmp_path, monkeypatch) -> None:
    module = _load_pypi_publish()
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
    public_test = tmp_path / "test" / "test_public_demo_links.py"
    public_test.parent.mkdir(parents=True)
    text = (
        'RELEASES_URL = "https://github.com/ThalesGroup/agilab/releases"\n'
        'LATEST_RELEASE_URL = _release_proof_manifest()["release"]["github_release_url"]\n'
    )
    public_test.write_text(text, encoding="utf-8")

    module.update_public_demo_release_test("2026.04.24")

    assert public_test.read_text(encoding="utf-8") == text


def test_update_release_proof_references_refreshes_public_owned_proof_only(
    tmp_path, monkeypatch
) -> None:
    module = _load_pypi_publish()
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
    script = tmp_path / "tools" / "release_proof_report.py"
    script.parent.mkdir(parents=True)
    script.write_text("print('ok')\n", encoding="utf-8")
    public_source = tmp_path / "docs" / "source"
    manifest = public_source / "data" / "release_proof.toml"
    manifest.parent.mkdir(parents=True)
    manifest.write_text("[release]\n", encoding="utf-8")
    commands: list[list[str]] = []
    monkeypatch.setattr(
        module,
        "run",
        lambda cmd, cwd=None, **_kwargs: commands.append(
            [str(part) for part in cmd]
        ),
    )

    module.update_release_proof_references("2026.04.24")

    command = commands[0]
    assert "--docs-source" in command
    assert str(public_source) in command
    assert "--github-release-tag" in command
    assert "v2026.04.24" in command
    assert "--github-release-url" in command
    assert "https://github.com/ThalesGroup/agilab/releases/tag/v2026.04.24" in command


def test_update_public_docs_stamp_claims_public_authored_source(
    tmp_path, monkeypatch
) -> None:
    module = _load_pypi_publish()
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
    script = tmp_path / "tools" / "sync_docs_source.py"
    script.parent.mkdir(parents=True)
    script.write_text("print('ok')\n", encoding="utf-8")
    public_source = tmp_path / "docs" / "source"
    public_source.mkdir(parents=True)
    commands: list[list[str]] = []
    monkeypatch.setattr(
        module,
        "run",
        lambda cmd, cwd=None, **_kwargs: commands.append([str(part) for part in cmd]),
    )

    module.update_public_docs_mirror_stamp_from_current_tree()

    command = commands[0]
    assert "--refresh-target-integrity-stamp" not in command
    assert "--write-target-only-stamp" in command
    assert "--source" not in command
    assert command[command.index("--target") + 1] == str(public_source)


def _public_release_docs_stamp_case(tmp_path, monkeypatch, *, ui_present=True):
    module = _load_pypi_publish()
    sync_docs = module._sync_docs_source_module()
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(sync_docs, "REPO_ROOT", tmp_path)
    target = tmp_path / "docs/source"
    (target / "data").mkdir(parents=True)
    (target / "index.rst").write_text("Public index\n", encoding="utf-8")
    (target / "data/release_proof.toml").write_text('[release]\ntag = "old"\n', encoding="utf-8")
    (target / "release-proof.rst").write_text("Old release proof\n", encoding="utf-8")
    if ui_present:
        (target / "data/ui_robot_evidence.json").write_text('{"fixture":"reviewed original proof"}', encoding="utf-8")
    stamp = sync_docs.write_target_only_mirror_stamp(target)
    (tmp_path / "tools").mkdir()
    (tmp_path / "tools/sync_docs_source.py").write_text("# fixture\n", encoding="utf-8")

    def run_sync(command, **_kwargs):
        if sync_docs.main(command[2:]):
            raise subprocess.CalledProcessError(1, command)

    monkeypatch.setattr(module, "run", run_sync)
    return module, sync_docs, target, stamp


@pytest.mark.parametrize("mutation", ["changed", "created", "deleted"])
def test_release_stamp_refresh_refuses_unapproved_ui_evidence_changes(
    tmp_path, monkeypatch, mutation,
) -> None:
    module, sync_docs, target, stamp = _public_release_docs_stamp_case(
        tmp_path, monkeypatch, ui_present=mutation != "created",
    )
    before = stamp.read_bytes()
    evidence = target / "data/ui_robot_evidence.json"
    if mutation == "deleted":
        evidence.unlink()
    else:
        evidence.write_text('{"fixture":"unapproved replacement proof"}', encoding="utf-8")
    (target / "data/release_proof.toml").write_text('[release]\ntag = "new"\n', encoding="utf-8")

    with pytest.raises(subprocess.CalledProcessError):
        module.update_public_docs_mirror_stamp_from_current_tree()

    assert stamp.read_bytes() == before
    assert not sync_docs.verify_target_mirror_integrity(target)[0]


def test_release_stamp_refresh_updates_release_proofs_with_unchanged_ui(
    tmp_path, monkeypatch,
) -> None:
    module, sync_docs, target, stamp = _public_release_docs_stamp_case(tmp_path, monkeypatch)
    before, error = sync_docs._read_stamp(target)
    assert before and error is None
    (target / "index.rst").write_text("Release-owned public index update\n", encoding="utf-8")
    (target / "data/release_proof.toml").write_text('[release]\ntag = "new"\n', encoding="utf-8")
    (target / "release-proof.rst").write_text("New release proof\n", encoding="utf-8")

    module.update_public_docs_mirror_stamp_from_current_tree()

    after, error = sync_docs._read_stamp(target)
    assert after and error is None
    assert after["source_status"] == "unavailable"
    assert after["source_digest_sha256"] is None
    before_files = before["public_owned_files_sha256"]
    after_files = after["public_owned_files_sha256"]
    assert after_files["data/ui_robot_evidence.json"] == before_files["data/ui_robot_evidence.json"]
    for path in ("data/release_proof.toml", "release-proof.rst"):
        assert after_files[path] != before_files[path]
    assert after["target_digest_sha256"] != before["target_digest_sha256"]
    ok, message = sync_docs.verify_target_mirror_integrity(target)
    assert ok, message


@pytest.mark.parametrize("replacement", [None, "{", '{"format_version": 2}'])
def test_release_dispatch_cannot_bootstrap_missing_or_replaced_stamp(
    tmp_path, monkeypatch, replacement,
) -> None:
    module = _load_pypi_publish()
    sync_docs = module._sync_docs_source_module()
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(sync_docs, "REPO_ROOT", tmp_path)
    target = tmp_path / "docs/source"
    (target / "data").mkdir(parents=True)
    (target / "index.rst").write_text("Public index\n", encoding="utf-8")
    evidence = target / "data/ui_robot_evidence.json"
    evidence.write_text('{"fixture":"old proof"}', encoding="utf-8")
    stamp = sync_docs.write_target_only_mirror_stamp(target)
    (tmp_path / "tools").mkdir()
    (tmp_path / "tools/sync_docs_source.py").write_text("# fixture\n", encoding="utf-8")

    def run_after_concurrent_change(command, **_kwargs):
        stamp.unlink()
        if replacement is not None:
            stamp.write_text(replacement, encoding="utf-8")
        evidence.write_text('{"fixture":"unapproved new proof"}', encoding="utf-8")
        if sync_docs.main(command[2:]):
            raise subprocess.CalledProcessError(1, command)

    monkeypatch.setattr(module, "run", run_after_concurrent_change)

    with pytest.raises(subprocess.CalledProcessError):
        module.update_public_docs_mirror_stamp_from_current_tree()

    if replacement is None:
        assert not stamp.exists()
    else:
        assert stamp.read_text(encoding="utf-8") == replacement
    assert evidence.read_text(encoding="utf-8") == '{"fixture":"unapproved new proof"}'


def test_public_release_reference_refresh_replaces_legacy_mirror_stamp_with_public_ownership(
    tmp_path, monkeypatch
) -> None:
    module = _load_pypi_publish()
    sync_docs = module._sync_docs_source_module()
    repo_root = tmp_path / "agilab"
    canonical_source = tmp_path / "canonical" / "docs" / "source"
    public_source = repo_root / "docs" / "source"
    canonical_source.mkdir(parents=True)
    (public_source / "data").mkdir(parents=True)
    (canonical_source / "index.rst").write_text("Index\n", encoding="utf-8")
    (public_source / "index.rst").write_text("Index\n", encoding="utf-8")
    proof_manifest = public_source / "data" / "release_proof.toml"
    proof_page = public_source / "release-proof.rst"
    proof_manifest.write_text('[release]\ntag = "old"\n', encoding="utf-8")
    proof_page.write_text("Old proof\n", encoding="utf-8")
    sync_docs.write_mirror_stamp(canonical_source, public_source)
    monkeypatch.setattr(module, "REPO_ROOT", repo_root)
    monkeypatch.setattr(module, "update_docs_index_release_link", lambda _tag: None)
    monkeypatch.setattr(module, "update_static_badge", lambda *_args: None)
    monkeypatch.setattr(module, "update_changelog_release_entry", lambda *_args: None)
    monkeypatch.setattr(module, "update_public_demo_release_test", lambda *_args: None)

    def refresh_proof(_tag: str) -> None:
        proof_manifest.write_text('[release]\ntag = "new"\n', encoding="utf-8")
        proof_page.write_text("New proof\n", encoding="utf-8")

    monkeypatch.setattr(module, "update_release_proof_references", refresh_proof)
    monkeypatch.setattr(
        module,
        "update_public_docs_mirror_stamp_from_current_tree",
        lambda: sync_docs.write_target_only_mirror_stamp(public_source),
    )

    module.update_public_release_references(
        "v2026.07.30",
        "2026.07.30",
        ["agilab"],
    )

    ok, message = sync_docs.verify_target_mirror_integrity(public_source)
    assert ok, message


@pytest.mark.parametrize("release_path", ["tag/v2026.07.30", "latest"])
def test_guard_release_refresh_does_not_rewrite_managed_docs_index(
    tmp_path, monkeypatch, release_path
) -> None:
    module = _load_pypi_publish()
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
    public_index = tmp_path / "docs" / "source" / "index.rst"
    public_index.parent.mkdir(parents=True)
    original = (
        "Canonical mirror content must remain unchanged.\n"
        "`latest public GitHub release\n"
        f"<https://github.com/ThalesGroup/agilab/releases/{release_path}>`__.\n"
    )
    public_index.write_text(original, encoding="utf-8")

    monkeypatch.setattr(
        module,
        "update_docs_index_release_link",
        lambda _tag: pytest.fail("hosted release guard must not update the docs index"),
    )
    monkeypatch.setattr(module, "update_static_badge", lambda *_args: None)
    monkeypatch.setattr(module, "update_changelog_release_entry", lambda *_args: None)
    monkeypatch.setattr(module, "update_public_demo_release_test", lambda *_args: None)
    refresh_calls: list[str] = []
    monkeypatch.setattr(
        module,
        "update_release_proof_references_in_source",
        lambda *_args: refresh_calls.append("proof"),
    )
    monkeypatch.setattr(
        module,
        "update_public_docs_mirror_stamp_from_current_tree",
        lambda: refresh_calls.append("stamp"),
    )

    module.update_public_release_references_for_guard(
        "v2026.07.30",
        "2026.07.30",
        ["agilab"],
    )

    assert public_index.read_text(encoding="utf-8") == original
    assert refresh_calls == ["proof", "stamp"]


def test_guard_rejects_stale_public_index_before_release_metadata_mutation(
    tmp_path, monkeypatch
) -> None:
    module = _load_pypi_publish()
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
    public_index = tmp_path / "docs" / "source" / "index.rst"
    public_index.parent.mkdir(parents=True)
    public_index.write_text(
        # The expected URL is a strict prefix of this wrong tag; substring
        # matching would incorrectly accept it.
        "https://github.com/ThalesGroup/agilab/releases/tag/v2026.07.300\n",
        encoding="utf-8",
    )
    mutations: list[str] = []
    monkeypatch.setattr(
        module,
        "update_static_badge",
        lambda *_args: mutations.append("badge"),
    )
    monkeypatch.setattr(
        module,
        "update_changelog_release_entry",
        lambda *_args: mutations.append("changelog"),
    )
    monkeypatch.setattr(
        module,
        "update_public_demo_release_test",
        lambda *_args: mutations.append("test"),
    )

    with pytest.raises(SystemExit, match="public docs index is not prepared"):
        module.update_public_release_references_for_guard(
            "v2026.07.30",
            "2026.07.30",
            ["agilab"],
        )

    assert mutations == []


def test_guard_rejects_matching_historical_url_when_latest_link_is_stale(
    tmp_path, monkeypatch
) -> None:
    module = _load_pypi_publish()
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
    public_index = tmp_path / "docs" / "source" / "index.rst"
    public_index.parent.mkdir(parents=True)
    public_index.write_text(
        "Historical release: "
        "https://github.com/ThalesGroup/agilab/releases/tag/v2026.07.30\n\n"
        "`latest public GitHub release\n"
        "<https://github.com/ThalesGroup/agilab/releases/tag/v2026.07.29>`__.\n",
        encoding="utf-8",
    )

    with pytest.raises(SystemExit, match="public docs index is not prepared"):
        module.assert_public_docs_index_release_link("v2026.07.30")


@pytest.mark.parametrize(
    "release_paths",
    [
        (),
        ("latest", "latest"),
        ("latest", "tag/v2026.07.30"),
        ("latest-extra",),
        ("latest?tag=v2026.07.30",),
    ],
)
def test_guard_rejects_missing_ambiguous_or_invalid_release_links(
    tmp_path, monkeypatch, release_paths
) -> None:
    module = _load_pypi_publish()
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
    public_index = tmp_path / "docs" / "source" / "index.rst"
    public_index.parent.mkdir(parents=True)
    public_index.write_text(
        "".join(
            "`latest public GitHub release\n"
            f"<https://github.com/ThalesGroup/agilab/releases/{path}>`__.\n"
            for path in release_paths
        ),
        encoding="utf-8",
    )

    with pytest.raises(SystemExit, match="public docs index is not prepared"):
        module.assert_public_docs_index_release_link("v2026.07.30")


@pytest.mark.parametrize("release_path", ["tag/v2026.07.29", "latest"])
def test_replace_latest_release_url_updates_only_marker_bound_link(release_path) -> None:
    module = _load_pypi_publish()
    historical_url = (
        "https://github.com/ThalesGroup/agilab/releases/tag/v2026.07.28"
    )
    text = (
        f"Historical release: {historical_url}\n\n"
        "`latest public GitHub release\n"
        f"<https://github.com/ThalesGroup/agilab/releases/{release_path}>`__.\n"
    )
    expected_url = "https://github.com/ThalesGroup/agilab/releases/tag/v2026.07.30"

    updated = module._replace_latest_release_url(text, expected_url)

    assert historical_url in updated
    if release_path == "latest":
        assert updated == text
    else:
        assert (
            "`latest public GitHub release\n" f"<{expected_url}>`__."
        ) in updated


def test_update_docs_index_release_link_updates_public_source_without_private_repo(tmp_path, monkeypatch) -> None:
    module = _load_pypi_publish()
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
    public_index = _write_public_docs_index(tmp_path)
    monkeypatch.setattr(
        module, "find_docs_repository",
        lambda: (_ for _ in ()).throw(AssertionError("separate docs discovery is forbidden")),
    )

    module.update_docs_index_release_link("2026.04.24")

    assert "https://github.com/ThalesGroup/agilab/releases/tag/v2026.04.24" in public_index.read_text(encoding="utf-8")


def test_main_rejects_invalid_explicit_version(monkeypatch) -> None:
    module = _load_pypi_publish()

    cfg = module.Cfg(
        repo="testpypi",
        dist="both",
        skip_existing=True,
        retries=1,
        dry_run=False,
        verbose=False,
        version="2026-03-23",
        purge_before=False,
        purge_after=False,
        cleanup_only=False,
        clean_days=None,
        clean_delete_project=False,
        cleanup_user=None,
        cleanup_pass=None,
        cleanup_timeout=0,
        skip_cleanup=True,
        yank_previous=False,
        git_tag=False,
        git_commit_version=False,
        git_reset_on_failure=False,
        pypirc_check=False,
        packages=["agi-env"],
        gen_docs=False,
    )

    monkeypatch.setattr(module, "parse_args", lambda: object())
    monkeypatch.setattr(module, "make_cfg", lambda _args: cfg)

    try:
        module.main()
    except SystemExit as exc:
        assert "Invalid --version format" in str(exc)
    else:
        raise AssertionError("main() should reject an invalid explicit version")


def test_main_rejects_real_pypi_publish_without_repo_sync_flags(monkeypatch) -> None:
    module = _load_pypi_publish()

    cfg = module.Cfg(
        repo="pypi",
        dist="both",
        skip_existing=True,
        retries=1,
        dry_run=False,
        verbose=False,
        version=None,
        purge_before=False,
        purge_after=False,
        cleanup_only=False,
        clean_days=None,
        clean_delete_project=False,
        cleanup_user=None,
        cleanup_pass=None,
        cleanup_timeout=0,
        skip_cleanup=True,
        yank_previous=False,
        git_tag=False,
        git_commit_version=False,
        git_reset_on_failure=False,
        pypirc_check=False,
        packages=["agilab"],
        gen_docs=False,
    )

    monkeypatch.setattr(module, "parse_args", lambda: object())
    monkeypatch.setattr(module, "make_cfg", lambda _args: cfg)

    try:
        module.main()
    except SystemExit as exc:
        assert "Real PyPI releases must run with" in str(exc)
    else:
        raise AssertionError("main() should reject unsafe real PyPI publish settings")


def test_main_rejects_explicit_version_lower_than_latest_release(tmp_path, monkeypatch) -> None:
    module = _load_pypi_publish()

    project_dir = tmp_path / "agi-env"
    project_dir.mkdir()
    pyproject = project_dir / "pyproject.toml"
    pyproject.write_text(
        "[project]\nname = 'agi-env'\nversion = '2026.03.16'\ndependencies = []\n",
        encoding="utf-8",
    )

    cfg = module.Cfg(
        repo="testpypi",
        dist="both",
        skip_existing=True,
        retries=1,
        dry_run=False,
        verbose=False,
        version="2026.03.22",
        purge_before=False,
        purge_after=False,
        cleanup_only=False,
        clean_days=None,
        clean_delete_project=False,
        cleanup_user=None,
        cleanup_pass=None,
        cleanup_timeout=0,
        skip_cleanup=True,
        yank_previous=False,
        git_tag=False,
        git_commit_version=False,
        git_reset_on_failure=False,
        pypirc_check=False,
        packages=["agi-env"],
        gen_docs=False,
    )

    monkeypatch.setattr(module, "parse_args", lambda: object())
    monkeypatch.setattr(module, "make_cfg", lambda _args: cfg)
    monkeypatch.setattr(module, "CORE", [("agi-env", pyproject, project_dir)])
    monkeypatch.setattr(module, "pypi_releases", lambda *_args, **_kwargs: {"2026.03.23"})

    try:
        module.main()
    except SystemExit as exc:
        assert "is lower than existing release 2026.03.23" in str(exc)
    else:
        raise AssertionError("main() should reject a lower explicit version")


def test_main_updates_badges_before_build(tmp_path, monkeypatch) -> None:
    module = _load_pypi_publish()

    project_dir = tmp_path / "agi-env"
    project_dir.mkdir()
    pyproject = project_dir / "pyproject.toml"
    pyproject.write_text(
        "\n".join(
            [
                "[project]",
                'name = "agi-env"',
                'version = "2026.03.16"',
                'dependencies = []',
                "",
            ]
        ),
        encoding="utf-8",
    )

    order: list[str] = []

    cfg = module.Cfg(
        repo="testpypi",
        dist="both",
        skip_existing=True,
        retries=1,
        dry_run=False,
        verbose=False,
        version="2026.03.23",
        purge_before=False,
        purge_after=False,
        cleanup_only=False,
        clean_days=None,
        clean_delete_project=False,
        cleanup_user=None,
        cleanup_pass=None,
        cleanup_timeout=0,
        skip_cleanup=True,
        yank_previous=False,
        git_tag=False,
        git_commit_version=False,
        git_reset_on_failure=True,
        pypirc_check=False,
        packages=["agi-env"],
        gen_docs=False,
    )

    monkeypatch.setattr(module, "parse_args", lambda: object())
    monkeypatch.setattr(module, "make_cfg", lambda _args: cfg)
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
    _write_public_docs_index(tmp_path)
    monkeypatch.setattr(module, "CORE", [("agi-env", pyproject, project_dir)])
    monkeypatch.setattr(module, "UMBRELLA", ("agilab", tmp_path / "missing.toml", tmp_path))
    monkeypatch.setattr(module, "pypi_releases", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(module, "remove_symlinks_for_umbrella", lambda: [])
    monkeypatch.setattr(module, "restore_symlinks", lambda _entries: None)
    monkeypatch.setattr(module, "sync_builtin_app_versions", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "dist_files", lambda _project_dir: [str(project_dir / "dist" / "fake.whl")])
    monkeypatch.setattr(module, "twine_check", lambda _files: None)
    monkeypatch.setattr(module, "twine_upload", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "update_selected_badges", lambda *_args, **_kwargs: order.append("badge"))
    monkeypatch.setattr(module, "uv_build_project", lambda *_args, **_kwargs: order.append("build"))

    module.main()

    assert order[:2] == ["badge", "build"]


def test_main_runs_release_preflight_before_build(tmp_path, monkeypatch) -> None:
    module = _load_pypi_publish()

    project_dir = tmp_path / "agi-env"
    project_dir.mkdir()
    pyproject = project_dir / "pyproject.toml"
    pyproject.write_text(
        "\n".join(
            [
                "[project]",
                'name = "agi-env"',
                'version = "2026.03.16"',
                'dependencies = []',
                "",
            ]
        ),
        encoding="utf-8",
    )

    order: list[str] = []

    cfg = module.Cfg(
        repo="pypi",
        dist="both",
        skip_existing=True,
        retries=1,
        dry_run=False,
        verbose=False,
        version="2026.03.23",
        purge_before=False,
        purge_after=False,
        cleanup_only=False,
        clean_days=None,
        clean_delete_project=False,
        cleanup_user=None,
        cleanup_pass=None,
        cleanup_timeout=0,
        skip_cleanup=True,
        yank_previous=False,
        git_tag=True,
        git_commit_version=True,
        git_reset_on_failure=True,
        pypirc_check=False,
        packages=["agi-env"],
        gen_docs=False,
    )

    monkeypatch.setattr(module, "parse_args", lambda: object())
    monkeypatch.setattr(module, "make_cfg", lambda _args: cfg)
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
    _write_public_docs_index(tmp_path)
    monkeypatch.setattr(module, "CORE", [("agi-env", pyproject, project_dir)])
    monkeypatch.setattr(module, "UMBRELLA", ("agilab", tmp_path / "missing.toml", tmp_path))
    monkeypatch.setattr(module, "pypi_releases", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(module, "remove_symlinks_for_umbrella", lambda: [])
    monkeypatch.setattr(module, "restore_symlinks", lambda _entries: None)
    monkeypatch.setattr(module, "sync_builtin_app_versions", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "dist_files", lambda _project_dir: [str(project_dir / "dist" / "fake.whl")])
    monkeypatch.setattr(module, "twine_check", lambda _files: None)
    monkeypatch.setattr(module, "twine_upload", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "update_selected_badges", lambda *_args, **_kwargs: order.append("badge"))
    monkeypatch.setattr(module, "uv_build_project", lambda *_args, **_kwargs: order.append("build"))
    monkeypatch.setattr(module, "run_release_preflight", lambda _cfg: order.append("preflight"))
    monkeypatch.setattr(
        module,
        "run_pre_upload_external_install_guard",
        lambda *_args, **_kwargs: order.append("external-install-guard"),
    )
    monkeypatch.setattr(
        module,
        "run_pre_upload_release_guard",
        lambda *_args, **_kwargs: order.append("pre-upload-guard"),
    )
    monkeypatch.setattr(
        module,
        "run_release_local_coverage_prerequisite",
        lambda *_args, **_kwargs: order.append("coverage-workflow"),
    )
    monkeypatch.setattr(module, "git_commit_version", lambda *_args, **_kwargs: order.append("commit"))
    monkeypatch.setattr(module, "compute_date_tag", lambda: "2026.03.23")
    monkeypatch.setattr(module, "update_public_release_references", lambda *_args, **_kwargs: order.append("release-refs"))
    monkeypatch.setattr(module, "create_and_push_tag", lambda *_args, **_kwargs: order.append("tag"))
    monkeypatch.setattr(module, "create_or_update_github_release", lambda *_args, **_kwargs: order.append("github-release"))

    module.main()

    assert order[:5] == ["preflight", "badge", "build", "external-install-guard", "pre-upload-guard"]


def test_main_dry_run_restores_release_files(tmp_path, monkeypatch) -> None:
    module = _load_pypi_publish()

    project_dir = tmp_path / "agi-env"
    project_dir.mkdir(parents=True)
    pyproject = project_dir / "pyproject.toml"
    original_text = (
        "[project]\n"
        "name = 'agi-env'\n"
        "version = '2026.03.16'\n"
        "dependencies = []\n"
    )
    pyproject.write_text(original_text, encoding="utf-8")

    cfg = module.Cfg(
        repo="testpypi",
        dist="both",
        skip_existing=True,
        retries=1,
        dry_run=True,
        verbose=False,
        version="2026.03.23",
        purge_before=False,
        purge_after=False,
        cleanup_only=False,
        clean_days=None,
        clean_delete_project=False,
        cleanup_user=None,
        cleanup_pass=None,
        cleanup_timeout=0,
        skip_cleanup=True,
        yank_previous=False,
        git_tag=False,
        git_commit_version=False,
        git_reset_on_failure=False,
        pypirc_check=False,
        packages=["agi-env"],
        gen_docs=False,
    )

    monkeypatch.setattr(module, "parse_args", lambda: object())
    monkeypatch.setattr(module, "make_cfg", lambda _args: cfg)
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
    _write_public_docs_index(tmp_path)
    monkeypatch.setattr(module, "CORE", [("agi-env", pyproject, project_dir)])
    monkeypatch.setattr(module, "UMBRELLA", ("agilab", tmp_path / "missing.toml", tmp_path))
    monkeypatch.setattr(module, "pypi_releases", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(module, "remove_symlinks_for_umbrella", lambda: [])
    monkeypatch.setattr(module, "restore_symlinks", lambda _entries: None)
    monkeypatch.setattr(module, "sync_builtin_app_versions", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "dist_files", lambda _project_dir: [])
    monkeypatch.setattr(module, "update_selected_badges", lambda *_args, **_kwargs: None)

    module.main()

    assert pyproject.read_text(encoding="utf-8") == original_text


def test_main_build_only_verifies_without_credentials_or_upload_and_restores_metadata(
    tmp_path, monkeypatch
) -> None:
    module = _load_pypi_publish()

    project_dir = tmp_path / "agi-env"
    project_dir.mkdir(parents=True)
    pyproject = project_dir / "pyproject.toml"
    original_text = (
        "[project]\n"
        "name = 'agi-env'\n"
        "version = '2026.03.16'\n"
        "dependencies = []\n"
    )
    pyproject.write_text(original_text, encoding="utf-8")
    order: list[str] = []

    cfg = _base_cfg(
        module,
        repo="testpypi",
        version="2026.03.23",
        packages=["agi-env"],
        build_only=True,
        pypirc_check=True,
    )

    monkeypatch.setattr(module, "parse_args", lambda: object())
    monkeypatch.setattr(module, "make_cfg", lambda _args: cfg)
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
    _write_public_docs_index(tmp_path)
    monkeypatch.setattr(module, "CORE", [("agi-env", pyproject, project_dir)])
    monkeypatch.setattr(
        module, "UMBRELLA", ("agilab", tmp_path / "missing.toml", tmp_path)
    )
    monkeypatch.setattr(module, "pypi_releases", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(module, "remove_symlinks_for_umbrella", lambda: [])
    monkeypatch.setattr(module, "restore_symlinks", lambda _entries: None)
    monkeypatch.setattr(
        module, "sync_builtin_app_versions", lambda *_args, **_kwargs: None
    )
    monkeypatch.setattr(
        module,
        "dist_files",
        lambda _project_dir: [str(project_dir / "dist" / "fake.whl")],
    )
    monkeypatch.setattr(
        module,
        "assert_pypirc_has",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("build-only must not read upload credentials")
        ),
    )
    monkeypatch.setattr(
        module, "uv_build_project", lambda *_args, **_kwargs: order.append("build")
    )
    monkeypatch.setattr(module, "twine_check", lambda _files: order.append("check"))
    monkeypatch.setattr(
        module,
        "twine_upload",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("build-only must not upload")
        ),
    )
    monkeypatch.setattr(
        module, "update_selected_badges", lambda *_args, **_kwargs: None
    )

    module.main()

    assert order == ["build", "check"]
    assert pyproject.read_text(encoding="utf-8") == original_text


def test_main_dry_run_does_not_report_stale_dist_artifacts(tmp_path, monkeypatch, capsys) -> None:
    module = _load_pypi_publish()

    project_dir = tmp_path / "agi-env"
    project_dir.mkdir(parents=True)
    pyproject = project_dir / "pyproject.toml"
    pyproject.write_text(
        "[project]\nname = 'agi-env'\nversion = '2026.03.16'\ndependencies = []\n",
        encoding="utf-8",
    )
    stale_dist = project_dir / "dist" / "agi_env-2026.03.16-py3-none-any.whl"
    stale_dist.parent.mkdir()
    stale_dist.write_text("stale", encoding="utf-8")

    cfg = module.Cfg(
        repo="testpypi",
        dist="both",
        skip_existing=True,
        retries=1,
        dry_run=True,
        verbose=False,
        version="2026.03.23",
        purge_before=False,
        purge_after=False,
        cleanup_only=False,
        clean_days=None,
        clean_delete_project=False,
        cleanup_user=None,
        cleanup_pass=None,
        cleanup_timeout=0,
        skip_cleanup=True,
        yank_previous=False,
        git_tag=False,
        git_commit_version=False,
        git_reset_on_failure=False,
        pypirc_check=False,
        packages=["agi-env"],
        gen_docs=False,
    )

    monkeypatch.setattr(module, "parse_args", lambda: object())
    monkeypatch.setattr(module, "make_cfg", lambda _args: cfg)
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
    _write_public_docs_index(tmp_path)
    monkeypatch.setattr(module, "CORE", [("agi-env", pyproject, project_dir)])
    monkeypatch.setattr(module, "UMBRELLA", ("agilab", tmp_path / "missing.toml", tmp_path))
    monkeypatch.setattr(module, "pypi_releases", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(module, "remove_symlinks_for_umbrella", lambda: [])
    monkeypatch.setattr(module, "restore_symlinks", lambda _entries: None)
    monkeypatch.setattr(module, "sync_builtin_app_versions", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        module,
        "dist_files",
        lambda _project_dir: (_ for _ in ()).throw(AssertionError("dry-run must not read dist")),
    )
    monkeypatch.setattr(module, "update_selected_badges", lambda *_args, **_kwargs: None)

    module.main()

    output = capsys.readouterr().out
    assert str(stale_dist) not in output
    assert "[build] agi-env: (dry-run would build both artifacts for 2026.03.23)" in output


def test_main_refreshes_badges_before_collision_rebuild(tmp_path, monkeypatch) -> None:
    module = _load_pypi_publish()

    project_dir = tmp_path / "agi-env"
    project_dir.mkdir()
    pyproject = project_dir / "pyproject.toml"
    pyproject.write_text(
        "\n".join(
            [
                "[project]",
                'name = "agi-env"',
                'version = "2026.03.16"',
                'dependencies = []',
                "",
            ]
        ),
        encoding="utf-8",
    )

    order: list[str] = []
    upload_calls = {"count": 0}

    cfg = module.Cfg(
        repo="testpypi",
        dist="both",
        skip_existing=True,
        retries=1,
        dry_run=False,
        verbose=False,
        version="2026.03.23.post1",
        purge_before=False,
        purge_after=False,
        cleanup_only=False,
        clean_days=None,
        clean_delete_project=False,
        cleanup_user=None,
        cleanup_pass=None,
        cleanup_timeout=0,
        skip_cleanup=True,
        yank_previous=False,
        git_tag=False,
        git_commit_version=False,
        git_reset_on_failure=False,
        pypirc_check=False,
        packages=["agi-env"],
        gen_docs=False,
    )

    def _twine_upload(*_args, **_kwargs):
        upload_calls["count"] += 1
        if upload_calls["count"] == 1:
            module.UPLOAD_COLLISION_DETECTED = True
            module.UPLOAD_SUCCESS_COUNT = 0
        else:
            module.UPLOAD_COLLISION_DETECTED = False
            module.UPLOAD_SUCCESS_COUNT = 1

    monkeypatch.setattr(module, "parse_args", lambda: object())
    monkeypatch.setattr(module, "make_cfg", lambda _args: cfg)
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
    _write_public_docs_index(tmp_path)
    monkeypatch.setattr(module, "CORE", [("agi-env", pyproject, project_dir)])
    monkeypatch.setattr(module, "UMBRELLA", ("agilab", tmp_path / "missing.toml", tmp_path))
    monkeypatch.setattr(module, "pypi_releases", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(module, "remove_symlinks_for_umbrella", lambda: [])
    monkeypatch.setattr(module, "restore_symlinks", lambda _entries: None)
    monkeypatch.setattr(module, "sync_builtin_app_versions", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "dist_files", lambda _project_dir: [str(project_dir / "dist" / "fake.whl")])
    monkeypatch.setattr(module, "twine_check", lambda _files: None)
    monkeypatch.setattr(module, "twine_upload", _twine_upload)
    monkeypatch.setattr(module, "update_selected_badges", lambda *_args, **_kwargs: order.append("badge"))
    monkeypatch.setattr(module, "uv_build_project", lambda *_args, **_kwargs: order.append("build"))
    monkeypatch.setattr(module, "next_free_post_for_all", lambda *_args, **_kwargs: "2026.03.23.post2")

    module.main()

    assert order[:4] == ["badge", "build", "badge", "build"]


@pytest.mark.parametrize("upload_success_count", [0, 1])
def test_main_rejects_real_pypi_collision_instead_of_post_rebuild(
    tmp_path, monkeypatch, upload_success_count
) -> None:
    module = _load_pypi_publish()

    project_dir = tmp_path / "agi-env"
    project_dir.mkdir()
    pyproject = project_dir / "pyproject.toml"
    pyproject.write_text(
        "\n".join(
            [
                "[project]",
                'name = "agi-env"',
                'version = "2026.03.16"',
                'dependencies = []',
                "",
            ]
        ),
        encoding="utf-8",
    )

    order: list[str] = []
    cfg = module.Cfg(
        repo="pypi",
        dist="both",
        skip_existing=True,
        retries=1,
        dry_run=False,
        verbose=False,
        version="2026.03.23",
        purge_before=False,
        purge_after=False,
        cleanup_only=False,
        clean_days=None,
        clean_delete_project=False,
        cleanup_user=None,
        cleanup_pass=None,
        cleanup_timeout=0,
        skip_cleanup=True,
        yank_previous=False,
        git_tag=True,
        git_commit_version=True,
        git_reset_on_failure=True,
        pypirc_check=False,
        packages=["agi-env"],
        gen_docs=False,
    )

    def _twine_upload(*_args, **_kwargs):
        module.UPLOAD_COLLISION_DETECTED = True
        module.UPLOAD_SUCCESS_COUNT = upload_success_count

    monkeypatch.setattr(module, "parse_args", lambda: object())
    monkeypatch.setattr(module, "make_cfg", lambda _args: cfg)
    monkeypatch.setattr(module, "run_release_preflight", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
    _write_public_docs_index(tmp_path)
    monkeypatch.setattr(module, "CORE", [("agi-env", pyproject, project_dir)])
    monkeypatch.setattr(module, "UMBRELLA", ("agilab", tmp_path / "missing.toml", tmp_path))
    monkeypatch.setattr(module, "pypi_releases", lambda *_args, **_kwargs: set())
    monkeypatch.setattr(module, "remove_symlinks_for_umbrella", lambda: [])
    monkeypatch.setattr(module, "restore_symlinks", lambda _entries: None)
    monkeypatch.setattr(module, "sync_builtin_app_versions", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "dist_files", lambda _project_dir: [str(project_dir / "dist" / "fake.whl")])
    monkeypatch.setattr(module, "twine_check", lambda _files: None)
    monkeypatch.setattr(module, "twine_upload", _twine_upload)
    monkeypatch.setattr(module, "update_selected_badges", lambda *_args, **_kwargs: order.append("badge"))
    monkeypatch.setattr(module, "uv_build_project", lambda *_args, **_kwargs: order.append("build"))
    monkeypatch.setattr(module, "compute_date_tag", lambda: "2026.03.23")
    monkeypatch.setattr(module, "run_pre_upload_external_install_guard", lambda *_args, **_kwargs: order.append("external-install-guard"))
    monkeypatch.setattr(module, "run_pre_upload_release_guard", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        module,
        "run_release_local_coverage_prerequisite",
        lambda *_args, **_kwargs: order.append("coverage-workflow"),
    )
    monkeypatch.setattr(module, "next_free_post_for_all", lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("must not auto-post for pypi")))
    monkeypatch.setattr(module, "update_release_proof_references", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "git_commit_version", lambda *_args, **_kwargs: order.append("commit"))
    monkeypatch.setattr(module, "restore_release_file_state", lambda _snapshot: order.append("reset"))

    try:
        module.main()
    except SystemExit as exc:
        assert "Automatic .postN PyPI version bumps are disabled" in str(exc)
    else:
        raise AssertionError("main() should reject real PyPI upload collisions")

    assert order == ["badge", "build", "external-install-guard", "coverage-workflow", "reset"]


def test_twine_upload_reports_summary_and_skip_existing(monkeypatch, capsys) -> None:
    module = _load_pypi_publish()

    files = ["first.whl", "second.whl"]
    calls = {"count": 0}

    def _fake_run(_cmd, cwd=None, text=None, capture_output=None, env=None):
        calls["count"] += 1
        if calls["count"] == 1:
            return subprocess.CompletedProcess(_cmd, 0, stdout="ok", stderr="")
        return subprocess.CompletedProcess(
            _cmd,
            1,
            stdout="",
            stderr="HTTPError: 400 Bad Request from already used filename",
        )

    monkeypatch.setattr(module.subprocess, "run", _fake_run)

    module.twine_upload(files, "testpypi", True, 1)

    out = capsys.readouterr().out
    assert "[upload] uploaded: first.whl" in out
    assert "[upload] skipped existing (already on server): second.whl" in out
    assert "[upload] summary: uploaded=1 skipped_existing=1 total=2 repo=testpypi" in out
    assert module.UPLOAD_SUCCESS_COUNT == 1
    assert module.UPLOAD_SKIPPED_EXISTING_COUNT == 1


def test_main_does_not_reset_release_files_after_success(tmp_path, monkeypatch) -> None:
    module = _load_pypi_publish()

    project_dir = tmp_path / "agi-env"
    project_dir.mkdir()
    pyproject = project_dir / "pyproject.toml"
    pyproject.write_text(
        "[project]\nname = 'agi-env'\nversion = '2026.03.16'\ndependencies = []\n",
        encoding="utf-8",
    )

    cfg = module.Cfg(
        repo="testpypi",
        dist="both",
        skip_existing=True,
        retries=1,
        dry_run=False,
        verbose=False,
        version="2026.03.23",
        purge_before=False,
        purge_after=False,
        cleanup_only=False,
        clean_days=None,
        clean_delete_project=False,
        cleanup_user=None,
        cleanup_pass=None,
        cleanup_timeout=0,
        skip_cleanup=True,
        yank_previous=False,
        git_tag=False,
        git_commit_version=False,
        git_reset_on_failure=True,
        pypirc_check=False,
        packages=["agi-env"],
        gen_docs=False,
    )

    reset_calls: list[str] = []

    monkeypatch.setattr(module, "parse_args", lambda: object())
    monkeypatch.setattr(module, "make_cfg", lambda _args: cfg)
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
    _write_public_docs_index(tmp_path)
    monkeypatch.setattr(module, "CORE", [("agi-env", pyproject, project_dir)])
    monkeypatch.setattr(module, "UMBRELLA", ("agilab", tmp_path / "missing.toml", tmp_path))
    monkeypatch.setattr(module, "pypi_releases", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(module, "remove_symlinks_for_umbrella", lambda: [])
    monkeypatch.setattr(module, "restore_symlinks", lambda _entries: None)
    monkeypatch.setattr(module, "sync_builtin_app_versions", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "dist_files", lambda _project_dir: [str(project_dir / "dist" / "fake.whl")])
    monkeypatch.setattr(module, "twine_check", lambda _files: None)
    monkeypatch.setattr(module, "twine_upload", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "update_selected_badges", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "uv_build_project", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "restore_release_file_state", lambda _snapshot: reset_calls.append("reset"))

    module.main()

    assert reset_calls == []


def test_main_commits_after_successful_upload_before_tagging(tmp_path, monkeypatch) -> None:
    module = _load_pypi_publish()

    project_dir = tmp_path / "agi-env"
    project_dir.mkdir()
    pyproject = project_dir / "pyproject.toml"
    pyproject.write_text(
        "[project]\nname = 'agi-env'\nversion = '2026.03.16'\ndependencies = []\n",
        encoding="utf-8",
    )

    cfg = module.Cfg(
        repo="pypi",
        dist="both",
        skip_existing=True,
        retries=1,
        dry_run=False,
        verbose=False,
        version="2026.03.23",
        purge_before=False,
        purge_after=False,
        cleanup_only=False,
        clean_days=None,
        clean_delete_project=False,
        cleanup_user=None,
        cleanup_pass=None,
        cleanup_timeout=0,
        skip_cleanup=True,
        yank_previous=False,
        git_tag=True,
        git_commit_version=True,
        git_reset_on_failure=True,
        pypirc_check=False,
        packages=["agi-env"],
        gen_docs=False,
    )

    order: list[str] = []

    monkeypatch.setattr(module, "parse_args", lambda: object())
    monkeypatch.setattr(module, "make_cfg", lambda _args: cfg)
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
    _write_public_docs_index(tmp_path)
    monkeypatch.setattr(module, "CORE", [("agi-env", pyproject, project_dir)])
    monkeypatch.setattr(module, "UMBRELLA", ("agilab", tmp_path / "missing.toml", tmp_path))
    monkeypatch.setattr(module, "pypi_releases", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(module, "remove_symlinks_for_umbrella", lambda: [])
    monkeypatch.setattr(module, "restore_symlinks", lambda _entries: None)
    monkeypatch.setattr(module, "sync_builtin_app_versions", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "dist_files", lambda _project_dir: [str(project_dir / "dist" / "fake.whl")])
    monkeypatch.setattr(module, "twine_check", lambda _files: None)
    monkeypatch.setattr(module, "twine_upload", lambda *_args, **_kwargs: order.append("upload"))
    monkeypatch.setattr(module, "update_selected_badges", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "uv_build_project", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "run_release_preflight", lambda _cfg: order.append("preflight"))
    monkeypatch.setattr(
        module,
        "run_pre_upload_external_install_guard",
        lambda *_args, **_kwargs: order.append("external-install-guard"),
    )
    monkeypatch.setattr(
        module,
        "run_pre_upload_release_guard",
        lambda *_args, **_kwargs: order.append("pre-upload-guard"),
    )
    monkeypatch.setattr(
        module,
        "run_release_local_coverage_prerequisite",
        lambda *_args, **_kwargs: order.append("coverage-workflow"),
    )
    monkeypatch.setattr(module, "git_commit_version", lambda *_args, **_kwargs: order.append("commit"))
    monkeypatch.setattr(module, "compute_date_tag", lambda: "2026.03.23")
    monkeypatch.setattr(module, "update_public_release_references", lambda *_args, **_kwargs: order.append("release-refs"))
    monkeypatch.setattr(module, "create_and_push_tag", lambda *_args, **_kwargs: order.append("tag"))
    monkeypatch.setattr(module, "create_or_update_github_release", lambda *_args, **_kwargs: order.append("github-release"))

    module.main()

    assert order == [
        "preflight",
        "external-install-guard",
        "pre-upload-guard",
        "coverage-workflow",
        "upload",
        "release-refs",
        "commit",
        "tag",
        "github-release",
    ]


def test_main_does_not_publish_release_metadata_when_upload_fails(tmp_path, monkeypatch) -> None:
    module = _load_pypi_publish()

    project_dir = tmp_path / "agi-env"
    project_dir.mkdir()
    pyproject = project_dir / "pyproject.toml"
    pyproject.write_text(
        "[project]\nname = 'agi-env'\nversion = '2026.03.16'\ndependencies = []\n",
        encoding="utf-8",
    )

    cfg = _base_cfg(
        module,
        repo="pypi",
        version="2026.03.23",
        git_tag=True,
        git_commit_version=True,
        git_reset_on_failure=True,
        packages=["agi-env"],
    )
    order: list[str] = []

    monkeypatch.setattr(module, "parse_args", lambda: object())
    monkeypatch.setattr(module, "make_cfg", lambda _args: cfg)
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
    _write_public_docs_index(tmp_path)
    monkeypatch.setattr(module, "CORE", [("agi-env", pyproject, project_dir)])
    monkeypatch.setattr(module, "UMBRELLA", ("agilab", tmp_path / "missing.toml", tmp_path))
    monkeypatch.setattr(module, "pypi_releases", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(module, "remove_symlinks_for_umbrella", lambda: [])
    monkeypatch.setattr(module, "restore_symlinks", lambda _entries: None)
    monkeypatch.setattr(module, "sync_builtin_app_versions", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "dist_files", lambda _project_dir: [str(project_dir / "dist" / "fake.whl")])
    monkeypatch.setattr(module, "twine_check", lambda _files: None)
    monkeypatch.setattr(
        module,
        "twine_upload",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("upload failed")),
    )
    monkeypatch.setattr(module, "update_selected_badges", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "uv_build_project", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "run_release_preflight", lambda _cfg: order.append("preflight"))
    monkeypatch.setattr(module, "run_pre_upload_external_install_guard", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "run_pre_upload_release_guard", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "run_release_local_coverage_prerequisite", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "compute_date_tag", lambda: "2026.03.23")
    monkeypatch.setattr(module, "update_public_release_references", lambda *_args, **_kwargs: order.append("release-refs"))
    monkeypatch.setattr(module, "git_commit_version", lambda *_args, **_kwargs: order.append("commit"))
    monkeypatch.setattr(module, "create_and_push_tag", lambda *_args, **_kwargs: order.append("tag"))
    monkeypatch.setattr(module, "create_or_update_github_release", lambda *_args, **_kwargs: order.append("github-release"))
    monkeypatch.setattr(module, "restore_release_file_state", lambda _snapshot: order.append("reset"))

    with pytest.raises(RuntimeError, match="upload failed"):
        module.main()

    assert order == ["preflight", "reset"]


def test_main_deletes_former_github_release_after_current_release(tmp_path, monkeypatch) -> None:
    module = _load_pypi_publish()

    project_dir = tmp_path / "agi-env"
    project_dir.mkdir()
    pyproject = project_dir / "pyproject.toml"
    pyproject.write_text(
        "[project]\nname = 'agi-env'\nversion = '2026.03.16'\ndependencies = []\n",
        encoding="utf-8",
    )

    cfg = module.Cfg(
        repo="pypi",
        dist="both",
        skip_existing=True,
        retries=1,
        dry_run=False,
        verbose=False,
        version="2026.03.23",
        purge_before=False,
        purge_after=False,
        cleanup_only=False,
        clean_days=None,
        clean_delete_project=False,
        cleanup_user=None,
        cleanup_pass=None,
        cleanup_timeout=0,
        skip_cleanup=True,
        yank_previous=False,
        git_tag=True,
        git_commit_version=True,
        git_reset_on_failure=True,
        pypirc_check=False,
        packages=["agi-env"],
        gen_docs=False,
        delete_former_github_release=True,
    )

    order: list[str] = []

    monkeypatch.setattr(module, "parse_args", lambda: object())
    monkeypatch.setattr(module, "make_cfg", lambda _args: cfg)
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
    _write_public_docs_index(tmp_path)
    monkeypatch.setattr(module, "CORE", [("agi-env", pyproject, project_dir)])
    monkeypatch.setattr(module, "UMBRELLA", ("agilab", tmp_path / "missing.toml", tmp_path))
    monkeypatch.setattr(module, "pypi_releases", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(module, "remove_symlinks_for_umbrella", lambda: [])
    monkeypatch.setattr(module, "restore_symlinks", lambda _entries: None)
    monkeypatch.setattr(module, "sync_builtin_app_versions", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "dist_files", lambda _project_dir: [str(project_dir / "dist" / "fake.whl")])
    monkeypatch.setattr(module, "twine_check", lambda _files: None)
    monkeypatch.setattr(module, "twine_upload", lambda *_args, **_kwargs: order.append("upload"))
    monkeypatch.setattr(module, "update_selected_badges", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "uv_build_project", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "run_release_preflight", lambda _cfg: order.append("preflight"))
    monkeypatch.setattr(
        module,
        "run_pre_upload_external_install_guard",
        lambda *_args, **_kwargs: order.append("external-install-guard"),
    )
    monkeypatch.setattr(
        module,
        "run_pre_upload_release_guard",
        lambda *_args, **_kwargs: order.append("pre-upload-guard"),
    )
    monkeypatch.setattr(
        module,
        "run_release_local_coverage_prerequisite",
        lambda *_args, **_kwargs: order.append("coverage-workflow"),
    )
    monkeypatch.setattr(module, "git_commit_version", lambda *_args, **_kwargs: order.append("commit"))
    monkeypatch.setattr(module, "compute_date_tag", lambda: "2026.03.23")
    monkeypatch.setattr(module, "update_public_release_references", lambda *_args, **_kwargs: order.append("release-refs"))
    monkeypatch.setattr(module, "create_and_push_tag", lambda *_args, **_kwargs: order.append("tag"))
    monkeypatch.setattr(module, "create_or_update_github_release", lambda *_args, **_kwargs: order.append("github-release"))
    monkeypatch.setattr(module, "delete_former_github_release", lambda *_args, **_kwargs: order.append("delete-former"))

    module.main()

    assert order == [
        "preflight",
        "external-install-guard",
        "pre-upload-guard",
        "coverage-workflow",
        "upload",
        "release-refs",
        "commit",
        "tag",
        "github-release",
        "delete-former",
    ]


def test_git_commit_version_pushes_branch_when_requested(monkeypatch) -> None:
    module = _load_pypi_publish()

    calls: list[list[str]] = []

    monkeypatch.setattr(module, "git_paths_to_commit", lambda include_docs=False: ["pyproject.toml"])
    monkeypatch.setattr(module, "current_git_branch", lambda repo=module.REPO_ROOT: "main")
    monkeypatch.setattr(
        module.subprocess,
        "run",
        lambda *_args, **_kwargs: subprocess.CompletedProcess(["git"], 1),
    )
    monkeypatch.setattr(module, "run", lambda cmd, cwd=None, env=None, timeout=None: calls.append(cmd))

    module.git_commit_version("2026.03.23", push=True)

    assert calls == [
        ["git", "add", "pyproject.toml"],
        ["git", "commit", "-m", "chore(release): bump version to 2026.03.23"],
        ["git", "push", "origin", "main"],
    ]


def test_git_commit_version_blocks_dirty_release_metadata_after_commit(monkeypatch) -> None:
    module = _load_pypi_publish()

    calls: list[list[str]] = []

    monkeypatch.setattr(module, "git_paths_to_commit", lambda include_docs=False: ["pyproject.toml"])
    monkeypatch.setattr(module, "current_git_branch", lambda repo=module.REPO_ROOT: "main")

    def fake_subprocess_run(cmd, *_args, **_kwargs):
        if cmd[:3] == ["git", "diff", "--cached"]:
            return subprocess.CompletedProcess(cmd, 1)
        if cmd[:3] == ["git", "status", "--porcelain"]:
            return subprocess.CompletedProcess(cmd, 0, stdout=" M pyproject.toml\n")
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(module.subprocess, "run", fake_subprocess_run)
    monkeypatch.setattr(module, "run", lambda cmd, cwd=None, env=None, timeout=None: calls.append(cmd))

    try:
        module.git_commit_version("2026.03.23", push=True)
    except SystemExit as exc:
        assert "release metadata paths are still dirty after the release commit" in str(exc)
        assert "pyproject.toml" in str(exc)
    else:
        raise AssertionError("git_commit_version() should reject dirty release metadata after commit")

    assert calls == [
        ["git", "add", "pyproject.toml"],
        ["git", "commit", "-m", "chore(release): bump version to 2026.03.23"],
    ]


def test_ensure_docs_repo_release_ready_rejects_unrelated_dirty_paths(tmp_path, monkeypatch) -> None:
    module = _load_pypi_publish()

    docs_repo = tmp_path
    monkeypatch.setattr(module, "REPO_ROOT", docs_repo)
    canonical_index = docs_repo / "docs" / "source" / "index.rst"
    canonical_index.parent.mkdir(parents=True)
    canonical_index.write_text("Index\n", encoding="utf-8")

    monkeypatch.setattr(module, "_git_status_paths", lambda _repo: ["docs/source/quick-start.rst", "apps/templates"])

    with pytest.raises(SystemExit, match="mixed-scope release commit") as exc_info:
        module.ensure_docs_repo_release_ready(docs_repo)

    assert "apps/templates" in str(exc_info.value)


def test_git_status_paths_preserves_cross_boundary_rename_source(tmp_path, monkeypatch) -> None:
    module = _load_pypi_publish()
    docs_repo = tmp_path / "public-agilab"
    monkeypatch.setattr(module, "REPO_ROOT", docs_repo)
    docs_repo.mkdir()

    def git(*args: str) -> str:
        completed = subprocess.run(
            ["git", *args],
            cwd=docs_repo,
            check=True,
            capture_output=True,
            text=True,
        )
        return completed.stdout.strip()

    git("init", "--quiet")
    git("config", "user.name", "AGILAB Test")
    git("config", "user.email", "agilab-test@example.invalid")
    outside = docs_repo / "outside.txt"
    outside.write_text("outside\n", encoding="utf-8")
    git("add", "outside.txt")
    git("commit", "--quiet", "-m", "initial")
    (docs_repo / "docs/source").mkdir(parents=True)
    git("mv", "outside.txt", "docs/source/moved.txt")

    assert module._git_status_paths(docs_repo) == [
        "docs/source/moved.txt",
        "outside.txt",
    ]
    with pytest.raises(SystemExit, match="outside.txt"):
        module.ensure_docs_repo_release_ready(docs_repo)


def test_generate_docs_builds_only_public_source_in_public_checkout(monkeypatch, tmp_path) -> None:
    module = _load_pypi_publish()
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
    public_index = _write_public_docs_index(tmp_path)
    calls: list[tuple[list[str], Path | None]] = []
    monkeypatch.setattr(
        module, "find_docs_repository",
        lambda: (_ for _ in ()).throw(AssertionError("separate docs discovery is forbidden")),
    )
    monkeypatch.setattr(
        module, "run",
        lambda cmd, cwd=None, **_kwargs: calls.append((cmd, cwd)),
    )

    module.generate_docs_in_docs_repository()

    assert calls == [(
        ["uv", "run",
         "--with-requirements", "docs/sphinx-build-requirements.txt",
         "python", "-m", "sphinx", "-b", "html",
         str(public_index.parent), str(tmp_path / "docs" / "html")],
        tmp_path,
    )]


def test_git_commit_docs_repository_pushes_only_release_managed_docs_paths(monkeypatch, tmp_path) -> None:
    module = _load_pypi_publish()

    docs_repo = tmp_path / "thales_agilab"
    docs_repo.mkdir()

    calls: list[tuple[list[str], Path]] = []

    monkeypatch.setattr(module, "find_docs_repository", lambda: (docs_repo, "default"))
    monkeypatch.setattr(
        module,
        "ensure_docs_repo_release_ready",
        lambda _repo: ["docs/source/quick-start.rst", "docs/source/demos.rst"],
    )
    monkeypatch.setattr(module, "ensure_docs_repo_push_ready", lambda _repo: None)
    monkeypatch.setattr(module, "current_git_branch", lambda repo=module.REPO_ROOT: "main")
    monkeypatch.setattr(
        module.subprocess,
        "run",
        lambda *_args, **_kwargs: subprocess.CompletedProcess(["git"], 1),
    )
    monkeypatch.setattr(
        module,
        "run",
        lambda cmd, cwd=None, env=None, timeout=None: calls.append((cmd, cwd)),
    )

    module.git_commit_docs_repository("2026.04.21", push=True)

    assert calls == [
        (["git", "add", "-A", "--", "docs/source/demos.rst", "docs/source/quick-start.rst"], docs_repo),
        (
            [
                "git",
                "commit",
                "-m",
                "docs(release): sync docs for 2026.04.21",
                "--",
                "docs/source/demos.rst",
                "docs/source/quick-start.rst",
            ],
            docs_repo,
        ),
        (["git", "push", "origin", "main"], docs_repo),
    ]


def test_git_commit_docs_repository_leaves_unrelated_staged_change_outside_commit(
    tmp_path,
    monkeypatch,
) -> None:
    module = _load_pypi_publish()
    docs_repo = tmp_path / "thales_agilab"
    docs_repo.mkdir()

    def git(*args: str) -> str:
        completed = subprocess.run(
            ["git", *args],
            cwd=docs_repo,
            check=True,
            capture_output=True,
            text=True,
        )
        return completed.stdout.strip()

    git("init", "--quiet")
    git("config", "user.name", "AGILAB Test")
    git("config", "user.email", "agilab-test@example.invalid")
    docs_path = docs_repo / "docs/source/release.rst"
    docs_path.parent.mkdir(parents=True)
    docs_path.write_text("old docs\n", encoding="utf-8")
    outside = docs_repo / "outside.txt"
    outside.write_text("old outside\n", encoding="utf-8")
    git("add", "docs/source/release.rst", "outside.txt")
    git("commit", "--quiet", "-m", "initial")

    docs_path.write_text("new docs\n", encoding="utf-8")
    outside.write_text("new outside\n", encoding="utf-8")
    git("add", "outside.txt")

    monkeypatch.setattr(module, "find_docs_repository", lambda: (docs_repo, "test"))
    monkeypatch.setattr(
        module,
        "ensure_docs_repo_release_ready",
        lambda _repo: ["docs/source/release.rst"],
    )

    module.git_commit_docs_repository("2026.04.21")

    assert git("show", "--format=", "--name-only", "HEAD") == "docs/source/release.rst"
    assert git("diff", "--cached", "--name-only") == "outside.txt"


def test_docs_repository_commit_required_for_release_link_updates() -> None:
    module = _load_pypi_publish()

    assert module.should_commit_docs_repository_after_release(
        docs_repo_ready=True,
        gen_docs=False,
        release_tag="2026.04.29-4",
    )
    assert module.should_commit_docs_repository_after_release(
        docs_repo_ready=True,
        gen_docs=True,
        release_tag=None,
    )
    assert not module.should_commit_docs_repository_after_release(
        docs_repo_ready=False,
        gen_docs=True,
        release_tag="2026.04.29-4",
    )
    assert not module.should_commit_docs_repository_after_release(
        docs_repo_ready=True,
        gen_docs=False,
        release_tag=None,
    )


def test_ensure_docs_repo_push_ready_allows_up_to_date_or_release_only_commits(monkeypatch, tmp_path) -> None:
    module = _load_pypi_publish()
    docs_repo = tmp_path / "thales_agilab"
    docs_repo.mkdir()

    monkeypatch.setattr(module, "_git_upstream", lambda _repo: "origin/main")
    monkeypatch.setattr(module, "_git_ahead_behind", lambda _repo, _upstream: (1, 0))
    monkeypatch.setattr(module, "_unpublished_non_release_commits", lambda _repo, _upstream: [])

    module.ensure_docs_repo_push_ready(docs_repo)


def test_ensure_docs_repo_push_ready_blocks_unpublished_non_release_commits(monkeypatch, tmp_path) -> None:
    module = _load_pypi_publish()
    docs_repo = tmp_path
    monkeypatch.setattr(module, "REPO_ROOT", docs_repo)
    docs_repo.mkdir(exist_ok=True)

    monkeypatch.setattr(module, "_git_upstream", lambda _repo: "origin/main")
    monkeypatch.setattr(module, "_git_ahead_behind", lambda _repo, _upstream: (2, 0))
    monkeypatch.setattr(
        module,
        "_unpublished_non_release_commits",
        lambda _repo, _upstream: ["abc1234 app change"],
    )

    try:
        module.ensure_docs_repo_push_ready(docs_repo)
    except SystemExit as exc:
        assert "unpublished non-docs commits" in str(exc)
        assert "abc1234 app change" in str(exc)
    else:
        raise AssertionError("ensure_docs_repo_push_ready() should reject non-docs commits")


def test_ensure_docs_repo_push_ready_blocks_behind_upstream(monkeypatch, tmp_path) -> None:
    module = _load_pypi_publish()
    docs_repo = tmp_path / "thales_agilab"
    docs_repo.mkdir()

    monkeypatch.setattr(module, "_git_upstream", lambda _repo: "origin/main")
    monkeypatch.setattr(module, "_git_ahead_behind", lambda _repo, _upstream: (0, 3))

    try:
        module.ensure_docs_repo_push_ready(docs_repo)
    except SystemExit as exc:
        assert "is behind origin/main by 3 commit(s)" in str(exc)
    else:
        raise AssertionError("ensure_docs_repo_push_ready() should reject behind branches")


def test_non_generated_tag_release_checks_docs_repo_before_publication(
    monkeypatch, tmp_path
) -> None:
    module = _load_pypi_publish()
    docs_repo = tmp_path / "thales_agilab"
    docs_repo.mkdir()
    cfg = _base_cfg(
        module,
        repo="pypi",
        git_tag=True,
        gen_docs=False,
        dry_run=False,
    )
    calls: list[str] = []
    monkeypatch.setattr(
        module,
        "ensure_docs_repo_release_ready",
        lambda _repo: calls.append("dirty-scope") or [],
    )
    monkeypatch.setattr(
        module,
        "ensure_docs_repo_push_ready",
        lambda _repo: calls.append("push-state"),
    )

    module.ensure_docs_repo_prepublication_ready(docs_repo, cfg)

    assert calls == ["dirty-scope", "push-state"]


def test_create_and_push_tag_includes_docs_repo_when_requested(monkeypatch, tmp_path) -> None:
    module = _load_pypi_publish()

    docs_repo = tmp_path / "thales_agilab"
    docs_repo.mkdir()

    calls: list[tuple[Path, str, str, str]] = []

    monkeypatch.setattr(module, "find_apps_repository", lambda: (None, None))
    monkeypatch.setattr(module, "find_docs_repository", lambda: (docs_repo, "default"))
    monkeypatch.setattr(module, "_git_status_paths", lambda _repo: [])
    monkeypatch.setattr(module, "_tag_exists", lambda _tag, repo=None: False)
    monkeypatch.setattr(
        module,
        "_create_tag_in_repo",
        lambda repo_path, tag_ref, release_label, remote: calls.append((repo_path, tag_ref, release_label, remote)),
    )

    module.create_and_push_tag("2026.04.21", include_apps_repo=False, include_docs_repo=True)

    assert calls == [
        (module.REPO_ROOT, "v2026.04.21", "2026.04.21", "origin"),
        (docs_repo, "v2026.04.21", "2026.04.21", "origin"),
    ]


def test_create_and_push_tag_blocks_uncommitted_docs_release_paths(monkeypatch, tmp_path) -> None:
    module = _load_pypi_publish()

    docs_repo = tmp_path
    monkeypatch.setattr(module, "REPO_ROOT", docs_repo)
    docs_repo.mkdir(exist_ok=True)

    monkeypatch.setattr(module, "find_apps_repository", lambda: (None, None))
    monkeypatch.setattr(module, "find_docs_repository", lambda: (docs_repo, "default"))
    monkeypatch.setattr(module, "_git_status_paths", lambda _repo: ["docs/source/quick-start.rst"])
    monkeypatch.setattr(module, "_create_tag_in_repo", lambda *_args, **_kwargs: None)

    try:
        module.create_and_push_tag("2026.04.21", include_apps_repo=False, include_docs_repo=True)
    except SystemExit as exc:
        assert "docs/source/quick-start.rst" in str(exc)
    else:
        raise AssertionError("create_and_push_tag() should reject uncommitted docs release paths")


def test_main_generates_public_docs_before_public_commit_and_tag(tmp_path, monkeypatch) -> None:
    module = _load_pypi_publish()

    project_dir = tmp_path / "agi-env"
    project_dir.mkdir()
    pyproject = project_dir / "pyproject.toml"
    pyproject.write_text(
        "[project]\nname = 'agi-env'\nversion = '2026.03.16'\ndependencies = []\n",
        encoding="utf-8",
    )

    docs_repo = tmp_path / "thales_agilab"
    canonical_index = docs_repo / "docs" / "source" / "index.rst"
    canonical_index.parent.mkdir(parents=True)
    canonical_index.write_text("Index\n", encoding="utf-8")

    cfg = module.Cfg(
        repo="pypi",
        dist="both",
        skip_existing=True,
        retries=1,
        dry_run=False,
        verbose=False,
        version="2026.04.23",
        purge_before=False,
        purge_after=False,
        cleanup_only=False,
        clean_days=None,
        clean_delete_project=False,
        cleanup_user=None,
        cleanup_pass=None,
        cleanup_timeout=0,
        skip_cleanup=True,
        yank_previous=False,
        git_tag=True,
        git_commit_version=True,
        git_reset_on_failure=True,
        pypirc_check=False,
        packages=["agi-env"],
        gen_docs=True,
    )

    order: list[str] = []

    monkeypatch.setattr(module, "parse_args", lambda: object())
    monkeypatch.setattr(module, "make_cfg", lambda _args: cfg)
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
    _write_public_docs_index(tmp_path)
    monkeypatch.setattr(module, "CORE", [("agi-env", pyproject, project_dir)])
    monkeypatch.setattr(module, "UMBRELLA", ("agilab", tmp_path / "missing.toml", tmp_path))
    monkeypatch.setattr(module, "find_docs_repository", lambda: (docs_repo, "env:DOCS_REPOSITORY"))
    monkeypatch.setattr(module, "ensure_docs_repo_release_ready", lambda _repo: [])
    monkeypatch.setattr(module, "ensure_docs_repo_push_ready", lambda _repo: None)
    monkeypatch.setattr(module, "pypi_releases", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(module, "remove_symlinks_for_umbrella", lambda: [])
    monkeypatch.setattr(module, "restore_symlinks", lambda _entries: None)
    monkeypatch.setattr(module, "sync_builtin_app_versions", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "dist_files", lambda _project_dir: [str(project_dir / "dist" / "fake.whl")])
    monkeypatch.setattr(module, "twine_check", lambda _files: None)
    monkeypatch.setattr(module, "twine_upload", lambda *_args, **_kwargs: order.append("upload"))
    monkeypatch.setattr(module, "update_selected_badges", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "uv_build_project", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "run_release_preflight", lambda _cfg: order.append("preflight"))
    monkeypatch.setattr(
        module,
        "run_pre_upload_external_install_guard",
        lambda *_args, **_kwargs: order.append("external-install-guard"),
    )
    monkeypatch.setattr(
        module,
        "run_pre_upload_release_guard",
        lambda *_args, **_kwargs: order.append("pre-upload-guard"),
    )
    monkeypatch.setattr(
        module,
        "run_release_local_coverage_prerequisite",
        lambda *_args, **_kwargs: order.append("coverage-workflow"),
    )
    monkeypatch.setattr(module, "generate_docs_in_docs_repository", lambda: order.append("gen-docs"))
    monkeypatch.setattr(module, "git_commit_version", lambda *_args, **_kwargs: order.append("commit"))
    monkeypatch.setattr(module, "git_commit_docs_repository", lambda *_args, **_kwargs: order.append("commit-docs"))
    monkeypatch.setattr(module, "compute_date_tag", lambda: "2026.04.23")
    monkeypatch.setattr(module, "update_public_release_references", lambda *_args, **_kwargs: order.append("release-refs"))
    monkeypatch.setattr(module, "create_and_push_tag", lambda *_args, **_kwargs: order.append("tag"))
    monkeypatch.setattr(module, "create_or_update_github_release", lambda *_args, **_kwargs: order.append("github-release"))

    module.main()

    assert order == [
        "preflight",
        "external-install-guard",
        "pre-upload-guard",
        "gen-docs",
        "coverage-workflow",
        "upload",
        "release-refs",
        "commit",
        "tag",
        "github-release",
    ]


def test_main_never_commits_pushes_or_tags_a_separate_docs_repository(
    tmp_path, monkeypatch
) -> None:
    module = _load_pypi_publish()
    order: list[str] = []
    _prepare_minimal_tagged_release_main(module, tmp_path, monkeypatch, order)
    def reject_separate_docs(*_args, **_kwargs):
        raise AssertionError("separate docs repository must not participate")
    monkeypatch.setattr(module, "git_commit_docs_repository", reject_separate_docs)
    monkeypatch.setattr(module, "ensure_docs_repo_release_ready", reject_separate_docs)
    monkeypatch.setattr(module, "ensure_docs_repo_push_ready", reject_separate_docs)
    monkeypatch.setattr(
        module, "git_commit_version",
        lambda *_args, **_kwargs: order.append("public-push"),
    )
    def tag_public_only(_tag, *, include_docs_repo, **_kwargs):
        assert include_docs_repo is False
        order.append("public-tag")
    monkeypatch.setattr(module, "create_and_push_tag", tag_public_only)
    monkeypatch.setattr(
        module, "create_or_update_github_release",
        lambda *_args: order.append("public-release"),
    )

    module.main()

    assert order == ["upload", "release-refs", "public-push", "public-tag", "public-release"]


def test_main_rejects_external_generator_source_before_build_or_upload(
    tmp_path,
    monkeypatch,
) -> None:
    module = _load_pypi_publish()
    order: list[str] = []
    docs_repo = _prepare_minimal_tagged_release_main(
        module,
        tmp_path,
        monkeypatch,
        order,
        gen_docs=True,
    )
    arbitrary_source = docs_repo / "publication-tree"
    arbitrary_source.mkdir()
    (arbitrary_source / "index.rst").write_text("Index\n", encoding="utf-8")
    monkeypatch.setenv("AGILAB_DOCS_SOURCE", str(arbitrary_source))
    monkeypatch.setattr(
        module,
        "uv_build_project",
        lambda *_args, **_kwargs: order.append("build"),
    )

    with pytest.raises(SystemExit, match="external and private documentation exports are disabled"):
        module.main()

    assert order == []


def test_main_rejects_external_repository_override_before_build_or_upload(
    tmp_path,
    monkeypatch,
) -> None:
    module = _load_pypi_publish()
    order: list[str] = []
    _prepare_minimal_tagged_release_main(
        module,
        tmp_path,
        monkeypatch,
        order,
        gen_docs=True,
    )
    monkeypatch.setenv("DOCS_REPOSITORY", str(tmp_path / "missing-private-repository"))
    monkeypatch.setattr(
        module,
        "uv_build_project",
        lambda *_args, **_kwargs: order.append("build"),
    )

    with pytest.raises(
        SystemExit,
        match="external and private documentation exports are disabled",
    ):
        module.main()

    assert order == []


def test_main_restores_public_snapshot_before_canonical_mutation_begins(
    tmp_path,
    monkeypatch,
) -> None:
    module = _load_pypi_publish()
    order: list[str] = []
    _prepare_minimal_tagged_release_main(
        module,
        tmp_path,
        monkeypatch,
        order,
        gen_docs=True,
    )
    pyproject = tmp_path / "agi-env" / "pyproject.toml"
    original = pyproject.read_bytes()
    monkeypatch.setattr(
        module,
        "run_pre_upload_release_guard",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            RuntimeError("pre-mutation guard failed")
        ),
    )

    with pytest.raises(RuntimeError, match="pre-mutation guard failed"):
        module.main()

    assert pyproject.read_bytes() == original


def test_main_preserves_clean_generator_output_after_later_failure(
    tmp_path,
    monkeypatch,
) -> None:
    module = _load_pypi_publish()
    order: list[str] = []
    docs_repo = _prepare_minimal_tagged_release_main(
        module,
        tmp_path,
        monkeypatch,
        order,
        gen_docs=True,
    )
    canonical_source = docs_repo / "docs" / "source"
    dirty_file = canonical_source / "operator-dirty.rst"
    deleted_file = canonical_source / "deleted-by-generator.rst"
    empty_directory = canonical_source / "operator-empty"
    generated_file = canonical_source / "created-by-generator.rst"
    dirty_file.write_bytes(b"operator dirty bytes\n")
    dirty_file.chmod(0o640)
    deleted_file.write_bytes(b"restore me\n")
    empty_directory.mkdir()
    empty_directory.chmod(0o500)
    canonical_source.chmod(0o750)

    def mutate_canonical_tree() -> None:
        dirty_file.write_bytes(b"generated replacement\n")
        dirty_file.chmod(0o600)
        deleted_file.unlink()
        empty_directory.rmdir()
        generated_file.write_bytes(b"new generated file\n")

    monkeypatch.setattr(module, "generate_docs_in_docs_repository", mutate_canonical_tree)
    monkeypatch.setattr(
        module,
        "run_release_local_coverage_prerequisite",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            RuntimeError("later guard failed")
        ),
    )

    with pytest.raises(
        module.CanonicalDocsManualRecoveryRequiredError,
        match="automatic rollback of both the canonical docs tree and public release metadata is disabled",
    ) as exc_info:
        module.main()

    assert isinstance(exc_info.value.__context__, RuntimeError)
    assert "later guard failed" in str(exc_info.value.__context__)
    assert dirty_file.read_bytes() == b"generated replacement\n"
    assert dirty_file.stat().st_mode & 0o777 == 0o600
    assert not deleted_file.exists()
    assert not empty_directory.exists()
    assert canonical_source.stat().st_mode & 0o777 == 0o750
    assert generated_file.read_bytes() == b"new generated file\n"
    manifest = tmp_path / "agi-env" / "pyproject.toml"
    assert tomllib.loads(manifest.read_text(encoding="utf-8"))["project"]["version"] == "2026.07.30"


def test_main_preserves_partial_generator_writes_when_mutation_fails(
    tmp_path,
    monkeypatch,
) -> None:
    module = _load_pypi_publish()
    order: list[str] = []
    docs_repo = _prepare_minimal_tagged_release_main(
        module,
        tmp_path,
        monkeypatch,
        order,
        gen_docs=True,
    )
    canonical_source = docs_repo / "docs" / "source"
    operator_file = canonical_source / "operator-dirty.rst"
    generated_file = canonical_source / "partial-generator-output.rst"
    operator_file.write_bytes(b"operator bytes before generator\n")

    def partially_fail_generator() -> None:
        operator_file.write_bytes(b"generator partial replacement\n")
        generated_file.write_bytes(b"partial generated output\n")
        raise RuntimeError("generator failed after partial writes")

    monkeypatch.setattr(
        module,
        "generate_docs_in_docs_repository",
        partially_fail_generator,
    )

    with pytest.raises(
        module.CanonicalDocsManualRecoveryRequiredError,
        match="All live release state was preserved",
    ) as exc_info:
        module.main()

    assert isinstance(exc_info.value.__context__, RuntimeError)
    assert "generator failed after partial writes" in str(exc_info.value.__context__)
    assert operator_file.read_bytes() == b"generator partial replacement\n"
    assert generated_file.read_bytes() == b"partial generated output\n"


def test_main_preserves_operator_write_during_canonical_generator(
    tmp_path,
    monkeypatch,
) -> None:
    module = _load_pypi_publish()
    order: list[str] = []
    docs_repo = _prepare_minimal_tagged_release_main(
        module,
        tmp_path,
        monkeypatch,
        order,
        gen_docs=True,
    )
    canonical_source = docs_repo / "docs" / "source"
    operator_file = canonical_source / "operator-dirty.rst"
    generated_file = canonical_source / "release-generated.rst"
    concurrent_file = canonical_source / "concurrent-operator-file.rst"
    operator_file.write_bytes(b"operator bytes before release\n")
    generator_entered = threading.Event()
    operator_finished = threading.Event()

    def successful_generator() -> None:
        generator_entered.set()
        assert operator_finished.wait(timeout=5)
        generated_file.write_bytes(b"owned generated output\n")

    def operator_edit() -> None:
        assert generator_entered.wait(timeout=5)
        operator_file.write_bytes(b"concurrent operator edit\n")
        concurrent_file.write_bytes(b"concurrent operator file\n")
        operator_finished.set()

    operator_thread = threading.Thread(target=operator_edit, daemon=True)
    operator_thread.start()

    monkeypatch.setattr(
        module,
        "generate_docs_in_docs_repository",
        successful_generator,
    )
    monkeypatch.setattr(
        module,
        "run_release_local_coverage_prerequisite",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            RuntimeError("later guard failed after concurrent work")
        ),
    )
    monkeypatch.setattr(
        module,
        "restore_release_file_state",
        lambda _snapshot: order.append("public-restore"),
    )

    with pytest.raises(
        module.CanonicalDocsManualRecoveryRequiredError,
        match="All live release state was preserved",
    ) as exc_info:
        module.main()
    operator_thread.join(timeout=5)

    assert not operator_thread.is_alive()
    assert isinstance(exc_info.value.__context__, RuntimeError)
    assert operator_file.read_bytes() == b"concurrent operator edit\n"
    assert concurrent_file.read_bytes() == b"concurrent operator file\n"
    assert generated_file.read_bytes() == b"owned generated output\n"
    assert "public-restore" not in order


def test_main_preserves_successful_release_reference_mutation_after_later_failure(
    tmp_path,
    monkeypatch,
) -> None:
    module = _load_pypi_publish()
    order: list[str] = []
    docs_repo = _prepare_minimal_tagged_release_main(
        module,
        tmp_path,
        monkeypatch,
        order,
    )
    canonical_index = docs_repo / "docs" / "source" / "index.rst"
    def update_release_references(*_args, **_kwargs) -> None:
        canonical_index.write_bytes(b"release-owned reference update\n")

    def fail_before_commit(*_args, **_kwargs) -> None:
        raise RuntimeError("public commit hook failed")

    monkeypatch.setattr(
        module,
        "update_public_release_references",
        update_release_references,
    )
    monkeypatch.setattr(
        module,
        "git_commit_version",
        fail_before_commit,
    )

    with pytest.raises(
        module.CanonicalDocsManualRecoveryRequiredError,
        match="release-reference update.*All live release state was preserved",
    ) as exc_info:
        module.main()

    assert isinstance(exc_info.value.__context__, RuntimeError)
    assert "public commit hook failed" in str(exc_info.value.__context__)
    assert canonical_index.read_bytes() == b"release-owned reference update\n"


def test_main_preserves_partial_release_reference_mutation_on_failure(
    tmp_path,
    monkeypatch,
) -> None:
    module = _load_pypi_publish()
    order: list[str] = []
    docs_repo = _prepare_minimal_tagged_release_main(
        module,
        tmp_path,
        monkeypatch,
        order,
    )
    canonical_index = docs_repo / "docs" / "source" / "index.rst"

    def partially_fail_release_references(*_args, **_kwargs) -> None:
        canonical_index.write_bytes(b"partial release-reference update\n")
        raise RuntimeError("release-reference update failed")

    monkeypatch.setattr(
        module,
        "update_public_release_references",
        partially_fail_release_references,
    )

    with pytest.raises(
        module.CanonicalDocsManualRecoveryRequiredError,
        match="release-reference update.*All live release state was preserved",
    ) as exc_info:
        module.main()

    assert isinstance(exc_info.value.__context__, RuntimeError)
    assert "release-reference update failed" in str(exc_info.value.__context__)
    assert canonical_index.read_bytes() == b"partial release-reference update\n"


def test_main_preserves_release_bytes_after_post_push_failure(
    tmp_path, monkeypatch
) -> None:
    module = _load_pypi_publish()
    order: list[str] = []
    docs_repo = _prepare_minimal_tagged_release_main(
        module,
        tmp_path,
        monkeypatch,
        order,
    )
    canonical_generated_file = docs_repo / "docs" / "source" / "generated.rst"

    def update_release_references(*_args, **_kwargs) -> None:
        order.append("release-refs")
        canonical_generated_file.write_bytes(b"generated after snapshot\n")

    monkeypatch.setattr(
        module,
        "update_public_release_references",
        update_release_references,
    )

    def record_commit(label):
        def commit(*_args, on_commit=None, **_kwargs):
            order.append(label)
            assert on_commit is not None
            on_commit()
            return True

        return commit

    monkeypatch.setattr(
        module,
        "git_commit_docs_repository",
        record_commit("canonical-push"),
    )
    monkeypatch.setattr(
        module,
        "git_commit_version",
        record_commit("public-push"),
    )
    monkeypatch.setattr(
        module,
        "create_and_push_tag",
        lambda *_args, **_kwargs: order.append("tag-push"),
    )
    monkeypatch.setattr(
        module,
        "create_or_update_github_release",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            RuntimeError("GitHub Release failed")
        ),
    )
    monkeypatch.setattr(
        module,
        "restore_release_file_state",
        lambda _snapshot: order.append("restore"),
    )

    with pytest.raises(
        module.CanonicalDocsManualRecoveryRequiredError,
        match="All live release state was preserved",
    ) as exc_info:
        module.main()

    assert isinstance(exc_info.value.__context__, RuntimeError)
    assert "GitHub Release failed" in str(exc_info.value.__context__)
    assert order == [
        "upload",
        "release-refs",
        "public-push",
        "tag-push",
    ]
    assert canonical_generated_file.read_bytes() == b"generated after snapshot\n"


def test_pre_upload_release_guard_runs_before_irreversible_upload(monkeypatch) -> None:
    module = _load_pypi_publish()

    cfg = module.Cfg(
        repo="pypi",
        dist="both",
        skip_existing=True,
        retries=1,
        dry_run=False,
        verbose=False,
        version="2026.04.23",
        purge_before=False,
        purge_after=False,
        cleanup_only=False,
        clean_days=None,
        clean_delete_project=False,
        cleanup_user=None,
        cleanup_pass=None,
        cleanup_timeout=0,
        skip_cleanup=True,
        yank_previous=False,
        git_tag=True,
        git_commit_version=True,
        git_reset_on_failure=True,
        pypirc_check=False,
        packages=["agilab"],
        gen_docs=False,
    )
    calls: list[str] = []

    monkeypatch.setattr(
        module,
        "validate_planned_docs_release",
        lambda *_args, **_kwargs: calls.append("docs-plan-validation"),
    )
    monkeypatch.setattr(module, "run_release_preflight", lambda _cfg: calls.append("preflight"))

    def fake_run(cmd, **_kwargs):
        command_text = " ".join(str(part) for part in cmd)
        if "generate_component_coverage_badges.py" in command_text:
            calls.append("coverage-badge-refresh")
        elif "coverage_badge_guard.py" in command_text:
            assert "--require-fresh-xml" not in cmd
            if "--changed-only" in cmd:
                assert "--allow-badge-only" in cmd
                calls.append("coverage-guard-changed-only")
            else:
                assert "--allow-badge-only" not in cmd
                calls.append("coverage-guard-all")
        else:
            calls.append(command_text)

    monkeypatch.setattr(module, "run", fake_run)

    module.run_pre_upload_release_guard(
        cfg,
        planned_tag="2026.04.23",
        chosen_version="2026.04.23.post1",
        version_targets=["agilab"],
    )

    assert calls == [
        "docs-plan-validation",
        "preflight",
        "coverage-guard-all",
        "coverage-guard-changed-only",
    ]


def test_local_release_coverage_accepts_current_source_without_dispatch(monkeypatch) -> None:
    module = _load_pypi_publish()
    cfg = _base_cfg(module, repo="pypi", git_tag=True)
    calls = []
    monkeypatch.setattr(module, "run", lambda *args, **kwargs: pytest.fail("coverage must not dispatch GitHub"))
    def verify(path, *, root):
        calls.append((path, root))
        return {"status": "passed", "profiles": {"coverage": "passed"}}
    module.run_release_local_coverage_prerequisite(cfg, verify_fn=verify)
    assert calls and calls[0][1] == module.REPO_ROOT
    assert not hasattr(module, "trigger_coverage_workflow")


@pytest.mark.parametrize("result", [
    {"status": "missing", "profiles": {}},
    {"status": "failed", "profiles": {"coverage": "passed"}},
    {"status": "passed", "profiles": {"agi-env": "passed"}},
    {"status": "passed", "profiles": {"coverage": "skipped"}},
])
def test_local_release_coverage_blocks_without_dispatch(monkeypatch, result) -> None:
    module = _load_pypi_publish()
    cfg = _base_cfg(module, repo="pypi", git_tag=True)
    monkeypatch.setattr(module, "run", lambda *args, **kwargs: pytest.fail("failure must not dispatch GitHub"))
    with pytest.raises(SystemExit, match="local coverage receipt"):
        module.run_release_local_coverage_prerequisite(cfg, verify_fn=lambda *args, **kwargs: result)


def test_local_coverage_gate_skips_nonpublishing_builds(monkeypatch) -> None:
    module = _load_pypi_publish()
    cfg = _base_cfg(module, repo="pypi", git_tag=True)
    cfg.build_only = True
    module.run_release_local_coverage_prerequisite(cfg, verify_fn=lambda *a, **k: pytest.fail("build-only is not publication"))


def test_main_resets_release_files_only_when_publish_fails(tmp_path, monkeypatch) -> None:
    module = _load_pypi_publish()

    project_dir = tmp_path / "agi-env"
    project_dir.mkdir()
    pyproject = project_dir / "pyproject.toml"
    pyproject.write_text(
        "[project]\nname = 'agi-env'\nversion = '2026.03.16'\ndependencies = []\n",
        encoding="utf-8",
    )

    cfg = module.Cfg(
        repo="testpypi",
        dist="both",
        skip_existing=True,
        retries=1,
        dry_run=False,
        verbose=False,
        version="2026.03.23",
        purge_before=False,
        purge_after=False,
        cleanup_only=False,
        clean_days=None,
        clean_delete_project=False,
        cleanup_user=None,
        cleanup_pass=None,
        cleanup_timeout=0,
        skip_cleanup=True,
        yank_previous=False,
        git_tag=False,
        git_commit_version=False,
        git_reset_on_failure=True,
        pypirc_check=False,
        packages=["agi-env"],
        gen_docs=False,
    )

    reset_calls: list[str] = []

    monkeypatch.setattr(module, "parse_args", lambda: object())
    monkeypatch.setattr(module, "make_cfg", lambda _args: cfg)
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
    _write_public_docs_index(tmp_path)
    monkeypatch.setattr(module, "CORE", [("agi-env", pyproject, project_dir)])
    monkeypatch.setattr(module, "UMBRELLA", ("agilab", tmp_path / "missing.toml", tmp_path))
    monkeypatch.setattr(module, "pypi_releases", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(module, "remove_symlinks_for_umbrella", lambda: [])
    monkeypatch.setattr(module, "restore_symlinks", lambda _entries: None)
    monkeypatch.setattr(module, "sync_builtin_app_versions", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "dist_files", lambda _project_dir: [str(project_dir / "dist" / "fake.whl")])
    monkeypatch.setattr(module, "twine_check", lambda _files: None)
    monkeypatch.setattr(
        module,
        "twine_upload",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(subprocess.CalledProcessError(1, ["twine"])),
    )
    monkeypatch.setattr(module, "update_selected_badges", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "uv_build_project", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "restore_release_file_state", lambda _snapshot: reset_calls.append("reset"))

    try:
        module.main()
    except subprocess.CalledProcessError:
        pass
    else:
        raise AssertionError("main() should propagate upload failures")

    assert reset_calls == ["reset"]


def test_guard_can_prepare_metadata_before_exact_publication_proof(tmp_path, monkeypatch):
    module = _load_pypi_publish()
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
    index = tmp_path / "docs" / "source" / "index.rst"
    index.parent.mkdir(parents=True)
    index.write_text(
        "`latest public GitHub release\n"
        "<https://github.com/ThalesGroup/agilab/releases/latest>`__.\n",
        encoding="utf-8",
    )
    calls = []
    monkeypatch.setattr(module, "update_static_badge", lambda *args: calls.append("badge"))
    monkeypatch.setattr(module, "update_changelog_release_entry", lambda *args: calls.append("changelog"))
    monkeypatch.setattr(
        module, "update_release_proof_references_in_source",
        lambda *args: pytest.fail("proof must wait for the exact publication identity"),
    )
    monkeypatch.setattr(
        module, "update_public_docs_mirror_stamp_from_current_tree",
        lambda: pytest.fail("mirror stamp must wait for the completed proof"),
    )
    module.update_public_release_references_for_guard(
        "v2026.09.07", "2026.09.07", ["agilab"], refresh_proof=False,
    )
    assert calls == ["badge", "changelog"]


@pytest.mark.parametrize("helper", ["cleanup_leave_latest", "delete_exact_pypi_releases"])
def test_publisher_cleanup_helpers_cannot_delete_without_backup_contract(monkeypatch, helper):
    module = _load_pypi_publish()
    cfg = _base_cfg(module, skip_cleanup=False, delete_pypi_releases=["2026.6.19"])
    monkeypatch.setattr(module.subprocess, "run", lambda *a, **k: pytest.fail("cleanup must not execute a subprocess"))
    with pytest.raises(SystemExit, match="tools/pypi_release_retention.py"):
        getattr(module, helper)(cfg, ["agi-gui"])


@pytest.mark.parametrize("flag", ["purge_before", "purge_after", "cleanup_only", "delete_pypi_releases", "clean_delete_project"])
def test_publisher_rejects_cleanup_options_before_release_mutation(monkeypatch, flag):
    module = _load_pypi_publish()
    value = ["2026.6.19"] if flag == "delete_pypi_releases" else True
    cfg = _base_cfg(module, **{flag: value})
    monkeypatch.setattr(module, "parse_args", lambda: object())
    monkeypatch.setattr(module, "make_cfg", lambda args: cfg)
    monkeypatch.setattr(module, "capture_release_file_state", lambda *a, **k: pytest.fail("cleanup must stop before release mutations"))
    with pytest.raises(SystemExit, match="separate from publication"):
        module.main()

def test_tagged_release_default_preflight_reuses_coverage_and_rechecks_before_upload(tmp_path, monkeypatch):
    module = _load_pypi_publish()
    cfg = _base_cfg(module, repo="pypi", git_tag=True)
    assert cfg.release_preflight
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
    xml = tmp_path / "coverage-agi-web.xml"
    xml.write_text("verified coverage")
    source = tmp_path / "prepared-source.py"
    source.write_text("validated")
    gates, commands = [], []
    original_gate = module.run_release_local_coverage_prerequisite
    def verify(path, *, root):
        assert root == tmp_path and xml.read_text() == "verified coverage"
        gates.append("verified")
        return {"status": "passed" if source.read_text() == "validated" else "failed",
                "profiles": {"coverage": "passed"}}
    def gate(current):
        return original_gate(current, verify_fn=verify)
    monkeypatch.setattr(module, "run_release_local_coverage_prerequisite", gate)
    monkeypatch.setattr(module, "clean_release_preflight_coverage_artifacts",
                        lambda: pytest.fail("a verified coverage artifact must not be cleaned"))
    monkeypatch.setattr(module, "run_release_coverage_badge_refresh",
                        lambda: pytest.fail("a verified coverage badge must not be rewritten"))
    monkeypatch.setattr(module, "run", lambda argv, **kwargs: commands.append(argv))
    module.run_pre_upload_release_guard(cfg, planned_tag=None, chosen_version="2026.11.06",
                                       version_targets=["agilab"])
    parity = next(command for command in commands if "tools/workflow_parity.py" in command)
    assert not {"agi-env", "agi-core-combined", "agi-gui", "agi-web", "coverage"} & set(parity)
    assert {"docs", "installer", "shared-core-typing", "dependency-policy", "release-proof"} <= set(parity)
    gate(cfg)  # main's final gate immediately before the irreversible upload.
    assert len(gates) == 2 and xml.read_text() == "verified coverage"
    source.write_text("changed after validation")
    with pytest.raises(SystemExit, match="local coverage receipt"):
        gate(cfg)


def _prepare_release_rollback_case(module, tmp_path, monkeypatch, mode, after_write):
    order = []
    _prepare_minimal_tagged_release_main(module, tmp_path, monkeypatch, order)
    cfg = module.make_cfg(None)
    cfg.repo = "testpypi"
    cfg.git_tag = False
    cfg.git_commit_version = False
    cfg.git_reset_on_failure = mode == "early-failure"
    cfg.dry_run = mode == "dry-run"
    cfg.build_only = mode == "build-only"
    pyproject = tmp_path / "agi-env" / "pyproject.toml"
    pyproject.write_bytes(pyproject.read_bytes() + b"# existing operator edit\n")
    original = pyproject.read_bytes()
    original_badges = module.update_release_badge_for_project

    def after_last_controlled_write(*args, **kwargs):
        result = original_badges(*args, **kwargs)
        after_write(pyproject)
        return result

    monkeypatch.setattr(
        module, "update_release_badge_for_project", after_last_controlled_write
    )
    if mode == "early-failure":
        def fail_before_upload(_files):
            raise RuntimeError("simulated pre-canonical failure")
        monkeypatch.setattr(module, "twine_check", fail_before_upload)
    return pyproject, original, order


def test_initial_capture_failure_preserves_local_edits(tmp_path, monkeypatch):
    module = _load_pypi_publish()
    path, original, _ = _prepare_release_rollback_case(
        module, tmp_path, monkeypatch, "early-failure", lambda _: None
    )
    invalid = path.parent / "README.md"
    invalid.mkdir()
    commands = []
    monkeypatch.setattr(module, "run", lambda argv, **kwargs: commands.append(argv))

    with pytest.raises(module.ReleaseFileConflictError, match="not a regular file"):
        module.main()

    assert commands == []
    assert invalid.is_dir()
    assert path.read_bytes() == original


@pytest.mark.parametrize("mode", ["dry-run", "build-only", "early-failure"])
def test_release_rollback_preserves_editor_write_after_owned_write(
    tmp_path, monkeypatch, mode
):
    module = _load_pypi_publish()
    edited = {}

    def editor_write(path):
        edited["bytes"] = path.read_bytes() + b"# concurrent editor edit\n"
        path.write_bytes(edited["bytes"])

    pyproject, _, order = _prepare_release_rollback_case(
        module, tmp_path, monkeypatch, mode, editor_write
    )
    failure = None
    try:
        module.main()
    except RuntimeError as exc:
        failure = exc

    assert pyproject.read_bytes() == edited["bytes"]
    assert failure is not None and "concurrent" in str(failure)
    assert str(pyproject) in str(failure)
    assert order == []
    assert module._ACTIVE_RELEASE_JOURNAL.get() is None


@pytest.mark.parametrize("result", ["pass", "guard-failure", "editor"])
def test_build_only_rolls_back_rendered_coverage_badges(tmp_path, monkeypatch, result):
    module = _load_pypi_publish()
    real_guard = module.run_pre_upload_release_guard
    _prepare_minimal_tagged_release_main(module, tmp_path, monkeypatch, [])
    cfg = module.make_cfg(None)
    cfg.build_only = True
    cfg.git_tag = cfg.git_commit_version = cfg.git_reset_on_failure = False
    monkeypatch.setattr(module, "run_pre_upload_release_guard", real_guard)
    renderer = module.coverage_badges
    monkeypatch.setattr(renderer, "REPO_ROOT", tmp_path)
    xml = tmp_path / "coverage.xml"
    xml.write_text('<coverage lines-covered="1" lines-valid="2"/>')
    badges = tmp_path / "badges"
    badges.mkdir()
    target = badges / "coverage-existing.svg"
    new = badges / "coverage-new.svg"
    target.write_bytes(b"operator original")
    monkeypatch.setattr(renderer, "COMPONENTS", {
        name: {"label": name, "xml": xml, "badge": path}
        for name, path in [("existing", target), ("new", new)]
    })
    checked = []

    def check_badges(argv, **kwargs):
        if "tools/coverage_badge_guard.py" in argv:
            assert b"50%" in target.read_bytes() and b"50%" in new.read_bytes()
            checked.append(argv)
            if result == "editor":
                target.write_bytes(b"edit after refresh")
            if result != "pass":
                raise RuntimeError("guard failed")

    monkeypatch.setattr(module, "run", check_badges)
    if result == "pass":
        module.main()
    else:
        with pytest.raises(RuntimeError, match="concurrent" if result == "editor" else "guard failed"):
            module.main()
    assert checked
    assert target.read_bytes() == (b"edit after refresh" if result == "editor" else b"operator original")
    assert not new.exists()


def test_release_snapshot_does_not_own_untouched_or_later_created_files(
    tmp_path, monkeypatch
):
    module = _load_pypi_publish()
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
    untouched = tmp_path / "untouched.txt"
    appeared = tmp_path / "appeared.txt"
    untouched.write_bytes(b"before")
    snapshot = module.capture_release_file_state(["untouched.txt", "appeared.txt"])
    untouched.write_bytes(b"editor changed an untouched file")
    appeared.write_bytes(b"editor created this file")

    module.restore_release_file_state(snapshot)

    assert untouched.read_bytes() == b"editor changed an untouched file"
    assert appeared.read_bytes() == b"editor created this file"


@pytest.mark.parametrize("replacement", ["symlink", "same-byte-replacement"])
def test_release_rollback_preserves_replaced_owned_file(
    tmp_path, monkeypatch, replacement
):
    module = _load_pypi_publish()
    outside = tmp_path / "operator-target.txt"
    outside.write_bytes(b"operator-owned target")
    if replacement == "symlink":
        probe = tmp_path / "symlink-probe"
        try:
            probe.symlink_to(outside)
        except (OSError, NotImplementedError):
            pytest.skip("symlink creation is unavailable on this platform")
        probe.unlink()
    expected = {}

    def replace_after_write(path):
        expected["bytes"] = path.read_bytes()
        if replacement == "symlink":
            path.unlink()
            path.symlink_to(outside)
        else:
            candidate = path.with_name("editor-replacement.toml")
            candidate.write_bytes(expected["bytes"])
            candidate.replace(path)
            expected["inode"] = path.stat().st_ino

    pyproject, _, _ = _prepare_release_rollback_case(
        module, tmp_path, monkeypatch, "dry-run", replace_after_write
    )
    failure = None
    try:
        module.main()
    except RuntimeError as exc:
        failure = exc

    assert outside.read_bytes() == b"operator-owned target"
    if replacement == "symlink":
        assert pyproject.is_symlink()
    else:
        assert pyproject.read_bytes() == expected["bytes"]
        assert pyproject.stat().st_ino == expected["inode"]
    assert failure is not None and str(pyproject) in str(failure)
    assert module._ACTIVE_RELEASE_JOURNAL.get() is None


@pytest.mark.parametrize(
    "writer", ["save_doc", "update_badge", "update_static_badge", "_write_text_if_changed"]
)
def test_controlled_release_writers_restore_their_own_postimage(
    tmp_path, monkeypatch, writer
):
    module = _load_pypi_publish()
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
    path = tmp_path / "metadata.txt"
    if writer == "save_doc":
        original = b"[project]\nname='agi-env'\nversion='2026.03.16'\n# operator edit\n"

        def write():
            doc = module.load_doc(path)
            doc["project"]["version"] = "2026.03.23"
            module.save_doc(path, doc)
    elif writer == "update_badge":
        original = (
            b"[![PyPI version](https://img.shields.io/pypi/v/agi-env.svg)]"
            b"(https://pypi.org/project/agi-env/)"
        )

        def write():
            module.update_badge(path, "agi-env", "2026.03.23")
    elif writer == "update_static_badge":
        original = module.render_static_badge_svg("2026.03.16").encode()

        def write():
            module.update_static_badge(path, "2026.03.23")
    else:
        original = b"operator preimage"

        def write():
            module._write_text_if_changed(path, "release postimage")
    path.write_bytes(original)
    snapshot = module.capture_release_file_state(["metadata.txt"])
    token = module._ACTIVE_RELEASE_JOURNAL.set(snapshot)
    try:
        write()
        assert path.read_bytes() != original
        module.restore_release_file_state(snapshot)
        assert path.read_bytes() == original
        inode = path.stat().st_ino
        module.restore_release_file_state(snapshot)
        assert path.read_bytes() == original and path.stat().st_ino == inode
    finally:
        module._ACTIVE_RELEASE_JOURNAL.reset(token)


def test_main_restores_outer_journal_context_after_uncontended_success(
    tmp_path, monkeypatch
):
    module = _load_pypi_publish()
    pyproject, original, _ = _prepare_release_rollback_case(
        module, tmp_path, monkeypatch, "dry-run", lambda _path: None
    )
    outer = module.ReleaseFileState()
    token = module._ACTIVE_RELEASE_JOURNAL.set(outer)
    try:
        module.main()
        assert pyproject.read_bytes() == original
        assert module._ACTIVE_RELEASE_JOURNAL.get() is outer
    finally:
        module._ACTIVE_RELEASE_JOURNAL.reset(token)


def test_plain_release_snapshot_cannot_claim_changed_file(tmp_path):
    module = _load_pypi_publish()
    path = tmp_path / "metadata.txt"
    path.write_bytes(b"before")
    inode = path.stat().st_ino
    module.restore_release_file_state({path: b"before"})
    assert path.stat().st_ino == inode
    path.write_bytes(b"editor write")
    with pytest.raises(RuntimeError, match="preserved"):
        module.restore_release_file_state({path: b"before"})
    assert path.read_bytes() == b"editor write"


@pytest.mark.parametrize("relative_path", ["created-by-release.txt", "new/nested/created.txt"])
def test_owned_new_release_file_is_removed_on_uncontended_rollback(
    tmp_path, monkeypatch, relative_path
):
    module = _load_pypi_publish()
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
    path = tmp_path / relative_path
    snapshot = module.capture_release_file_state([relative_path])
    token = module._ACTIVE_RELEASE_JOURNAL.set(snapshot)
    try:
        module._write_text_if_changed(path, "release-owned")
        assert path.read_text() == "release-owned"
        module.restore_release_file_state(snapshot)
        assert not path.exists()
    finally:
        module._ACTIVE_RELEASE_JOURNAL.reset(token)



def test_release_journal_does_not_adopt_generator_paths_outside_snapshot(
    tmp_path, monkeypatch
):
    module = _load_pypi_publish()
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
    tracked = tmp_path / "tracked.txt"
    generated = tmp_path / "generator-owned.txt"
    tracked.write_text("original")
    snapshot = module.capture_release_file_state([tracked.name])
    token = module._ACTIVE_RELEASE_JOURNAL.set(snapshot)
    try:
        module._write_text_if_changed(generated, "generated outside rollback scope")
        assert generated not in snapshot
        module.restore_release_file_state(snapshot)
        assert generated.read_text() == "generated outside rollback scope"
        assert tracked.read_text() == "original"
    finally:
        module._ACTIVE_RELEASE_JOURNAL.reset(token)


@pytest.mark.parametrize("original", [b"operator preimage", None])
def test_failed_second_controlled_release_write_keeps_prior_rollback_ownership(tmp_path, monkeypatch, original):
    module = _load_pypi_publish()
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
    path = tmp_path / "release-metadata.txt"
    if original is not None:
        path.write_bytes(original)
    snapshot = module.capture_release_file_state([path.name])
    token = module._ACTIVE_RELEASE_JOURNAL.set(snapshot)
    try:
        module._write_release_text(path, "first owned postimage")
        prior = snapshot.owned_images[path]
        def fail_before_replace(*_args):
            raise OSError("simulated atomic replacement failure")
        monkeypatch.setattr(module.os, "replace", fail_before_replace)
        with pytest.raises(OSError, match="simulated atomic replacement failure"):
            module._write_release_text(path, "second unpublished postimage")
        assert path.read_bytes() == b"first owned postimage"
        assert snapshot.owned_images[path] == prior
        monkeypatch.undo()
        module.restore_release_file_state(snapshot)
        if original is None:
            assert not path.exists()
        else:
            assert path.read_bytes() == original
    finally:
        module._ACTIVE_RELEASE_JOURNAL.reset(token)
