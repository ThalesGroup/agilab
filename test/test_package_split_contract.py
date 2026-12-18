from __future__ import annotations

import importlib.util
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
from packaging.requirements import Requirement
from packaging.version import Version
from setuptools import find_packages

REPO_ROOT = Path(__file__).resolve().parents[1]
TOOLS_ROOT = REPO_ROOT / "tools"
sys.path.insert(0, str(TOOLS_ROOT))

from package_split_contract import (  # noqa: E402
    APP_PROJECT_PACKAGE_SPECS,
    ASSET_PACKAGE_NAMES,
    EXACT_INTERNAL_DEPENDENCY_PACKAGE_NAMES,
    LIBRARY_PACKAGE_CONTRACTS,
    PACKAGE_CONTRACTS,
    PACKAGE_NAMES,
    PROMOTED_APP_PROJECT_PACKAGE_NAMES,
    ROOT_EXTRA_INTERNAL_REQUIREMENTS,
    UMBRELLA_PACKAGE_CONTRACT,
    WHEEL_ONLY_PACKAGE_NAMES,
    is_self_extra_alias,
    package_by_name,
    project_path,
    pyproject_path,
    self_extra_alias_constraint_allows_project,
)


def test_package_split_contract_imports_without_site_packages() -> None:
    completed = subprocess.run(
        [sys.executable, "-S", str(TOOLS_ROOT / "package_split_contract.py")],
        cwd=REPO_ROOT,
        text=True,
        capture_output=True,
        check=False,
    )

    assert completed.returncode == 0, completed.stderr


def _load_toml(path: Path) -> dict:
    return tomllib.loads(path.read_text(encoding="utf-8"))


def _requirements(pyproject: Path, section: str) -> list[Requirement]:
    data = _load_toml(pyproject)
    project = data.get("project", {})
    if section == "dependencies":
        dependencies = project.get("dependencies", [])
    else:
        dependencies = project.get("optional-dependencies", {}).get(section, [])
    return [Requirement(dependency) for dependency in dependencies]


def _requirement_names(pyproject: Path, section: str) -> set[str]:
    return {
        requirement.name.lower() for requirement in _requirements(pyproject, section)
    }


def _exact_pin(requirement: Requirement) -> str | None:
    for specifier in requirement.specifier:
        if specifier.operator == "==":
            return specifier.version
    return None


def _has_lower_bound(requirement: Requirement) -> bool:
    return any(
        specifier.operator in {">=", "~="} for specifier in requirement.specifier
    )


def _load_pypi_publish():
    module_path = REPO_ROOT / "tools/pypi_publish.py"
    spec = importlib.util.spec_from_file_location(
        "pypi_publish_contract_test_module", module_path
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _load_release_plan():
    module_path = REPO_ROOT / "tools/release_plan.py"
    spec = importlib.util.spec_from_file_location(
        "release_plan_contract_test_module", module_path
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_package_contract_matches_pyproject_names_paths_and_roles() -> None:
    for package in PACKAGE_CONTRACTS:
        project_dir = project_path(REPO_ROOT, package)
        pyproject = pyproject_path(REPO_ROOT, package)
        assert project_dir.exists(), package.name
        assert pyproject.exists(), package.name

        data = _load_toml(pyproject)
        assert data["project"]["name"] == package.name
        assert data["project"]["version"]


def test_page_package_pyprojects_declare_pypi_discoverability_metadata() -> None:
    required_keywords = {
        "agilab",
        "thalesgroup",
        "react",
        "page-bundle",
        "reproducibility",
    }
    required_url_keys = {
        "Documentation",
        "Source",
        "Issues",
        "Homepage",
        "Repository",
        "Discussions",
        "Changelog",
    }

    for pyproject in sorted(
        (REPO_ROOT / "src/agilab/apps-pages").glob("*/pyproject.toml")
    ):
        data = _load_toml(pyproject)
        project = data["project"]
        package_name = project["name"]
        keywords = {str(keyword).lower() for keyword in project.get("keywords", [])}
        urls = project.get("urls", {})

        assert required_keywords <= keywords, package_name
        assert required_url_keys <= set(urls), package_name
        assert urls["Documentation"] == "https://thalesgroup.github.io/agilab"
        assert urls["Repository"] == "https://github.com/ThalesGroup/agilab"
        assert urls["Homepage"] == "https://github.com/ThalesGroup/agilab"
        assert urls["Source"].endswith(f"/{pyproject.parent.name}"), package_name


def test_internal_dependencies_follow_bundle_or_asset_version_policy() -> None:
    versions = {
        package.name: _load_toml(pyproject_path(REPO_ROOT, package))["project"][
            "version"
        ]
        for package in PACKAGE_CONTRACTS
    }
    internal_names = set(PACKAGE_NAMES)
    violations: list[str] = []

    for package in PACKAGE_CONTRACTS:
        pyproject = pyproject_path(REPO_ROOT, package)
        data = _load_toml(pyproject)
        project = data.get("project", {})
        dependency_sections = {"dependencies": project.get("dependencies", [])}
        dependency_sections.update(project.get("optional-dependencies", {}))

        for section, dependencies in dependency_sections.items():
            for dependency in dependencies:
                requirement = Requirement(dependency)
                if is_self_extra_alias(requirement, project_name=package.name):
                    # Alias extras are policy-neutral indirections. Their concrete
                    # requirements are validated in the referenced extra itself,
                    # but a supplied exact self-pin must still match this project.
                    if not self_extra_alias_constraint_allows_project(
                        requirement,
                        project_name=package.name,
                        project_version=str(project.get("version", "")),
                    ):
                        violations.append(
                            f"{package.name}:{section}:{requirement}: self-extra constraint must allow {project.get('version')}"
                        )
                    continue
                if requirement.name.lower() not in internal_names:
                    continue
                exact_version = _exact_pin(requirement)
                if package.name in ASSET_PACKAGE_NAMES:
                    if exact_version is not None:
                        violations.append(
                            f"{package.name}:{section}:{requirement}: asset payload must not exact-pin internal packages"
                        )
                    if not _has_lower_bound(requirement):
                        violations.append(
                            f"{package.name}:{section}:{requirement}: asset payload must declare a compatible runtime floor"
                        )
                    continue

                expected_version = versions[requirement.name.lower()]
                if package.name not in EXACT_INTERNAL_DEPENDENCY_PACKAGE_NAMES:
                    violations.append(f"{package.name}: missing version policy")
                elif exact_version != expected_version:
                    violations.append(
                        f"{package.name}:{section}:{requirement}: expected {requirement.name}=={expected_version}"
                    )

    assert violations == []


@pytest.mark.parametrize(
    ("requirement", "expected"),
    [
        ("agilab[local-llm]", True),
        ("agilab[local-llm]==2026.07.17.1", True),
        ("agilab[local-llm]==0", False),
        ("agilab[local-llm]<1", False),
        ("agilab[local-llm]==2026.07.17.1,!=2026.07.17.1", False),
    ],
)
def test_self_extra_alias_exact_pin_must_match_project(
    requirement: str,
    expected: bool,
) -> None:
    assert (
        self_extra_alias_constraint_allows_project(
            Requirement(requirement),
            project_name="agilab",
            project_version="2026.07.17.1",
        )
        is expected
    )


def test_queue_resilience_pages_require_the_shared_runtime_release() -> None:
    # The shared runtime landed in 4536816. Asset floors track that capability,
    # while subsequent shared-package releases can leave these pages unchanged.
    runtime_floor = Version("2026.07.17.1")
    shared_pyproject = REPO_ROOT / "src/agilab/lib/agi-pages/pyproject.toml"
    shared_version = _load_toml(shared_pyproject)["project"]["version"]
    root_pyproject = REPO_ROOT / "pyproject.toml"
    root_version = _load_toml(root_pyproject)["project"]["version"]
    shared_module = (
        REPO_ROOT / "src/agilab/lib/agi-pages/src/agi_pages/queue_resilience.py"
    )

    assert shared_module.is_file()
    assert Version(shared_version) >= runtime_floor
    assert Version(root_version) >= runtime_floor
    for page_name in ("view_queue_resilience", "view_relay_resilience"):
        pyproject = REPO_ROOT / "src/agilab/apps-pages" / page_name / "pyproject.toml"
        requirements = _requirements(pyproject, "dependencies")
        agi_pages = next(
            requirement
            for requirement in requirements
            if requirement.name.lower() == "agi-pages"
        )
        assert any(
            specifier.operator == ">="
            and Version(specifier.version) >= runtime_floor
            for specifier in agi_pages.specifier
        ), f"{pyproject}: agi-pages must require the shared queue runtime"
        assert Version(shared_version) in agi_pages.specifier, (
            f"{pyproject}: agi-pages must allow the current shared runtime"
        )

    for extra_name in ("ui", "pages"):
        requirements = _requirements(root_pyproject, extra_name)
        agi_pages = next(
            requirement
            for requirement in requirements
            if requirement.name.lower() == "agi-pages"
        )
        assert _exact_pin(agi_pages) == shared_version


def test_root_extras_and_uv_sources_match_package_split_contract() -> None:
    root_pyproject = REPO_ROOT / "pyproject.toml"
    base_internal = ROOT_EXTRA_INTERNAL_REQUIREMENTS["dependencies"]
    assert set(base_internal) <= _requirement_names(root_pyproject, "dependencies")

    base_names = _requirement_names(root_pyproject, "dependencies")
    optional_internal = {
        name
        for extra_name, names in ROOT_EXTRA_INTERNAL_REQUIREMENTS.items()
        if extra_name != "dependencies"
        for name in names
    }
    assert base_names.isdisjoint(optional_internal)

    for extra, package_names in ROOT_EXTRA_INTERNAL_REQUIREMENTS.items():
        if extra == "dependencies":
            continue
        requirement_names = _requirement_names(root_pyproject, extra)
        assert set(package_names) <= requirement_names, extra

    assert _requirement_names(root_pyproject, "pages") == {
        "agi-pages",
        "plotly",
        "pyarrow",
        "sqlalchemy",
        "starlette",
    }

    sources = (
        _load_toml(root_pyproject).get("tool", {}).get("uv", {}).get("sources", {})
    )
    for package in LIBRARY_PACKAGE_CONTRACTS:
        source = sources.get(package.name)
        assert source is not None, package.name
        assert source.get("editable") is True, package.name
        assert source.get("path", "").lstrip("./") == package.project, package.name


def test_root_ui_extra_covers_default_source_analysis_view_dependencies() -> None:
    root_pyproject = REPO_ROOT / "pyproject.toml"
    default_analysis_bundle = (
        REPO_ROOT / "src/agilab/apps-pages/view_maps/pyproject.toml"
    )
    required_names = {
        requirement.name.lower()
        for requirement in _requirements(default_analysis_bundle, "dependencies")
        if not requirement.name.lower().startswith("agi-")
    }

    assert required_names <= _requirement_names(root_pyproject, "ui")
    assert required_names <= _requirement_names(root_pyproject, "pages")


def test_publish_tool_uses_the_same_package_split_contract() -> None:
    module = _load_pypi_publish()

    assert [name for name, *_ in module.publishable_libs()] == [
        package.name for package in LIBRARY_PACKAGE_CONTRACTS
    ]
    assert module.ALL_PACKAGE_NAMES == list(PACKAGE_NAMES)
    assert module.WHEEL_ONLY_PACKAGES == set(WHEEL_ONLY_PACKAGE_NAMES)

    for package_name in WHEEL_ONLY_PACKAGE_NAMES:
        assert module.effective_dist_kind(package_name, "both") == "wheel"
    assert module.effective_dist_kind("agilab", "both") == "both"


def test_package_lookup_rejects_unknown_package() -> None:
    with pytest.raises(KeyError, match="not-a-public-package"):
        package_by_name("not-a-public-package")


def test_src_layout_packages_do_not_publish_top_level_init_modules() -> None:
    leaking_src_roots = [
        package.name
        for package in LIBRARY_PACKAGE_CONTRACTS
        if (project_path(REPO_ROOT, package) / "src" / "__init__.py").exists()
    ]

    assert leaking_src_roots == []


def test_root_wheel_excludes_local_artifacts_and_unbundled_sources() -> None:
    root_pyproject = REPO_ROOT / "pyproject.toml"
    setuptools_config = _load_toml(root_pyproject)["tool"]["setuptools"]
    finder = setuptools_config["packages"]["find"]
    package_data = setuptools_config.get("package-data", {}).get("agilab", [])

    assert finder["where"] == ["src"]
    assert set(finder["include"]) == {"agilab", "agilab.*", "agilab_mcp*"}
    assert {
        ".venv*",
        "agilab.apps",
        "agilab.apps-pages",
        "agilab.apps-pages.*",
        "agilab.apps.*",
        "agilab.core*",
        "agilab.examples*",
        "agilab.lib*",
        "build*",
        "test*",
    } <= set(finder["exclude"])
    assert not {
        ".coverage*",
        "*.pid",
        "apps/*",
        "build/*",
        "core/*",
        "coverage-*.xml",
    } & set(package_data)


def test_root_wheel_package_discovery_keeps_cli_subpackages() -> None:
    root_pyproject = REPO_ROOT / "pyproject.toml"
    finder = _load_toml(root_pyproject)["tool"]["setuptools"]["packages"]["find"]
    discovered = set(
        find_packages(
            where=str(REPO_ROOT / "src"),
            include=finder["include"],
            exclude=finder["exclude"],
        )
    )

    assert {
        "agilab.app_management",
        "agilab.data_connectors",
        "agilab.demos",
        "agilab.evidence",
        "agilab.notebooks",
        "agilab.pipeline",
        "agilab.security",
        "agilab.ui",
    } <= discovered
    assert not any(
        package == "agilab.apps"
        or package.startswith("agilab.apps-pages")
        or package.startswith("agilab.apps.")
        or package.startswith("agilab.core")
        or package.startswith("agilab.examples")
        or package.startswith("agilab.lib")
        for package in discovered
    )


def test_workflow_and_docs_cover_the_same_package_split() -> None:
    workflow = (REPO_ROOT / "test/fixtures/retired-publisher/pypi-publish.yaml").read_text(
        encoding="utf-8"
    )
    docs = (REPO_ROOT / "docs/source/package-publishing-policy.rst").read_text(
        encoding="utf-8"
    )
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    release_plan = _load_release_plan()

    assert "tools/release_plan.py" in workflow
    assert (
        "include: ${{ fromJSON(needs.release-plan.outputs.library_matrix) }}"
        in workflow
    )
    assert workflow.count("          - package: ") == 0
    assert release_plan.library_matrix() == [
        {
            "package": package.name,
            "project": package.project,
            "dist": package.dist,
            "pypi_project": package.name,
            "pypi_environment": package.pypi_environment,
            "artifact_policy": package.artifact_policy,
            "publish_to_pypi": (
                "true"
                if package.role in release_plan.PYPI_PUBLISH_ROLES
                or package.name in PROMOTED_APP_PROJECT_PACKAGE_NAMES
                else "false"
            ),
        }
        for package in LIBRARY_PACKAGE_CONTRACTS
    ]

    assert UMBRELLA_PACKAGE_CONTRACT.pypi_environment in workflow

    for package_name in PACKAGE_NAMES:
        assert f"``{package_name}``" in docs or f"`{package_name}`" in readme

    for package_name in WHEEL_ONLY_PACKAGE_NAMES:
        assert f"``{package_name}`` is published to PyPI as a wheel" in docs
        assert package_by_name(package_name).artifact_policy == "wheel-only"
    assert "agi-pages" not in WHEEL_ONLY_PACKAGE_NAMES
    assert "agi-apps" not in WHEEL_ONLY_PACKAGE_NAMES
    assert package_by_name("agi-pages").artifact_policy == "wheel+sdist"
    assert package_by_name("agi-apps").artifact_policy == "wheel+sdist"
    assert "``agi-pages`` wheel is published to PyPI as a\nwheel-only asset" not in docs


def test_app_project_package_contracts_match_declared_project_packages() -> None:
    app_project_contracts = [
        (package.name, package.project)
        for package in LIBRARY_PACKAGE_CONTRACTS
        if package.role == "app-project"
    ]

    assert app_project_contracts == list(APP_PROJECT_PACKAGE_SPECS)
    assert package_by_name("agi-core").role == "runtime-bundle"
    assert app_project_contracts
    package_names = [package.name for package in LIBRARY_PACKAGE_CONTRACTS]
    assert max(
        package_names.index(name) for name, _ in app_project_contracts
    ) < package_names.index("agi-apps")
