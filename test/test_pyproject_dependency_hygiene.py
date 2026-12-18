from __future__ import annotations

import sys
import tomllib
from pathlib import Path

from packaging.markers import default_environment
from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = REPO_ROOT / "src"
SRC_PACKAGE = SRC_ROOT / "agilab"
TOOLS_ROOT = REPO_ROOT / "tools"
sys.path.insert(0, str(SRC_ROOT))
sys.path.insert(0, str(TOOLS_ROOT))

import agilab as _agilab_package  # noqa: E402

if str(SRC_PACKAGE) not in _agilab_package.__path__:
    _agilab_package.__path__.insert(0, str(SRC_PACKAGE))

from package_split_contract import (  # noqa: E402
    APP_PROJECT_PACKAGE_SPECS,
    PACKAGE_NAMES,
    ROOT_EXTRA_INTERNAL_REQUIREMENTS,
    is_self_extra_alias,
)

from agilab.app_management.app_template_registry import (  # noqa: E402
    discover_app_templates,
)


def _load_pyproject(path: Path) -> dict:
    return tomllib.loads(path.read_text(encoding="utf-8"))


def _dependency_names(path: Path) -> set[str]:
    data = _load_pyproject(path)
    dependencies = data.get("project", {}).get("dependencies", [])
    return {Requirement(dependency).name.lower() for dependency in dependencies}


def _dependencies(path: Path) -> list[Requirement]:
    data = _load_pyproject(path)
    return [Requirement(dependency) for dependency in data.get("project", {}).get("dependencies", [])]


def _runtime_dependencies(path: Path) -> list[Requirement]:
    data = _load_pyproject(path)
    project = data.get("project", {})
    dependencies = list(project.get("dependencies", []))
    for optional_dependencies in project.get("optional-dependencies", {}).values():
        dependencies.extend(optional_dependencies)
    return [Requirement(dependency) for dependency in dependencies]


def _payload_dependency_pyprojects() -> list[Path]:
    pyprojects = [
        *(REPO_ROOT / "src/agilab/apps-pages").glob("*/pyproject.toml"),
        *(REPO_ROOT / "src/agilab/apps-pages/templates").glob("*/pyproject.toml"),
        *(REPO_ROOT / "src/agilab/apps/builtin").glob("*_project/pyproject.toml"),
        *(REPO_ROOT / "src/agilab/apps/builtin").glob("*_project/src/*_worker/pyproject.toml"),
        *(template.pyproject_path for template in discover_app_templates(REPO_ROOT / "src/agilab/apps/templates")),
        *(REPO_ROOT / "src/agilab/lib").glob("agi-app-*/pyproject.toml"),
        *(REPO_ROOT / "src/agilab/lib").glob("agi-app-*/src/*/project/*_project/pyproject.toml"),
        *(REPO_ROOT / "src/agilab/lib").glob("agi-app-*/src/*/project/*_project/src/*_worker/pyproject.toml"),
    ]
    return sorted({pyproject for pyproject in pyprojects if "build" not in pyproject.parts})


def _optional_dependency_names(path: Path, extra: str) -> set[str]:
    return {requirement.name.lower() for requirement in _optional_dependencies(path, extra)}


def _optional_dependencies(path: Path, extra: str, _seen: frozenset[str] = frozenset()) -> list[Requirement]:
    data = _load_pyproject(path)
    project_name = data.get("project", {}).get("name", "").lower()
    requirements: list[Requirement] = []
    for dependency in data.get("project", {}).get("optional-dependencies", {}).get(extra, []):
        requirement = Requirement(dependency)
        # Expand self-referential extras (e.g. offline = ["agilab[local-llm]"])
        # into the aliased extra's concrete requirements.
        if is_self_extra_alias(requirement, project_name=project_name):
            for aliased_extra in requirement.extras:
                if aliased_extra in _seen:
                    continue
                requirements.extend(
                    _optional_dependencies(path, aliased_extra, _seen | {extra})
                )
        else:
            requirements.append(requirement)
    return requirements


def _has_version_floor(requirement: Requirement) -> bool:
    return any(spec.operator in {">=", "~=", "=="} for spec in requirement.specifier)


def _has_upper_bound(requirement: Requirement) -> bool:
    return any(spec.operator in {"<", "<="} for spec in requirement.specifier)


def _has_minimum_version(requirement: Requirement, minimum: str) -> bool:
    minimum_version = tuple(int(part) for part in minimum.split("."))
    for spec in requirement.specifier:
        if spec.operator not in {">=", "~=", "=="}:
            continue
        version = tuple(int(part) for part in spec.version.split(".")[: len(minimum_version)])
        if version >= minimum_version:
            return True
    return False


def _is_internal_requirement(requirement: Requirement) -> bool:
    name = requirement.name.lower().replace("_", "-")
    return name == "agilab" or name.startswith("agi-")


def _requires_python_floor(requires_python: str) -> tuple[int, int] | None:
    floor: tuple[int, int] | None = None
    for specifier in SpecifierSet(requires_python):
        if specifier.operator not in {">=", "~=", "=="}:
            continue
        version = tuple(int(part) for part in specifier.version.split(".")[:2])
        if len(version) != 2:
            continue
        if floor is None or version > floor:
            floor = version
    return floor


def _marker_excludes_python_below(requirement: Requirement, floor: tuple[int, int]) -> bool:
    if requirement.marker is None:
        return False
    major, minor = floor
    if minor == 0:
        major -= 1
        minor = 99
    else:
        minor -= 1
    env = default_environment()
    env["python_version"] = f"{major}.{minor}"
    env["python_full_version"] = f"{major}.{minor}.99"
    return not requirement.marker.evaluate(env)


def _project_pyprojects(
    repo_root: Path = REPO_ROOT,
    src_package: Path = SRC_PACKAGE,
) -> list[Path]:
    ignored_parts = {"build", "dist", "__pycache__"}
    return [
        repo_root / "pyproject.toml",
        *[
            path
            for path in sorted(src_package.rglob("pyproject.toml"))
            if not any(
                part in ignored_parts or part.startswith(".venv")
                for part in path.relative_to(src_package).parts
            )
        ],
    ]


def test_project_pyprojects_ignore_prefixed_virtual_environments(tmp_path: Path) -> None:
    src_package = tmp_path / "src" / "agilab"
    root_pyproject = tmp_path / "pyproject.toml"
    package_pyproject = src_package / "owned" / "pyproject.toml"
    polluted_pyproject = (
        src_package
        / "owned"
        / ".venv.agilab-linking"
        / "site-packages"
        / "third-party"
        / "pyproject.toml"
    )
    for path in (root_pyproject, package_pyproject, polluted_pyproject):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("[project]\nrequires-python = \">=3.12\"\n", encoding="utf-8")

    assert _project_pyprojects(tmp_path, src_package) == [
        root_pyproject,
        package_pyproject,
    ]


def test_python_support_floor_is_312_or_newer() -> None:
    violations: list[str] = []
    for path in _project_pyprojects():
        project = _load_pyproject(path).get("project", {})
        requires_python = str(project.get("requires-python", ""))
        floor = _requires_python_floor(requires_python) if requires_python else None
        classifiers = set(project.get("classifiers", []))
        rel = path.relative_to(REPO_ROOT)

        if rel in {
            Path("src/agilab/demos/resources/milp_energy_demo/pyproject.toml"),
            Path("src/agilab/demos/resources/milp_energy_demo_astra/pyproject.toml"),
            Path("src/agilab/demos/resources/free_threading_demo_rtx/pyproject.toml"),
            Path("src/agilab/demos/resources/milp_energy_demo_rtx/pyproject.toml"),
        }:
            # Immutable standalone notebook-agent output, with its own Python
            # contract. Receipt tests bind its exact bytes; it is not an AGILAB
            # package. Keep it compatible with AGILAB's supported floor.
            assert SpecifierSet(requires_python).contains("3.12")
            continue
        if floor is not None and floor < (3, 12):
            violations.append(f"{rel}: requires-python={requires_python}")
        if "Programming Language :: Python :: 3.11" in classifiers:
            violations.append(f"{rel}: declares Python 3.11 classifier")

    root_project = _load_pyproject(REPO_ROOT / "pyproject.toml")["project"]
    assert root_project["requires-python"].startswith(">=3.12")
    assert "Programming Language :: Python :: 3.12" in root_project["classifiers"]
    assert violations == []


def test_root_requires_python_matches_published_classifiers() -> None:
    project = _load_pyproject(REPO_ROOT / "pyproject.toml")["project"]
    classifiers = set(project.get("classifiers", []))
    requires_python = SpecifierSet(project["requires-python"])

    assert "3.13" in requires_python
    assert "3.14" in requires_python
    assert "3.15" not in requires_python
    assert "Programming Language :: Python :: 3.14" in classifiers


def test_root_extra_self_aliases_accept_declared_project_version() -> None:
    project = _load_pyproject(REPO_ROOT / "pyproject.toml")["project"]
    for extra, specifications in project.get("optional-dependencies", {}).items():
        for specification in specifications:
            requirement = Requirement(specification)
            if is_self_extra_alias(requirement, project_name=project["name"]):
                assert requirement.specifier.contains(project["version"], prereleases=True), (
                    f"{extra}: {requirement} excludes the declared project version {project['version']}"
                )


def test_native_chart_pages_own_plotly_runtime() -> None:
    # Robots and installed page launchers resolve the page's environment, without
    # the framework UI extra. Native line/bar charts also require Plotly.
    chart_pages = (
        "autoencoder_latentspace",
        "view_queue_resilience",
        "view_relay_resilience",
        "view_scenario_cockpit",
        "view_shap_explanation",
    )
    missing = [
        page
        for page in chart_pages
        if "plotly" not in _dependency_names(
            REPO_ROOT / "src/agilab/apps-pages" / page / "pyproject.toml"
        )
    ]
    assert not missing, f"Native chart pages missing their Plotly runtime: {missing}"


def test_root_base_dependencies_do_not_own_app_or_example_stacks() -> None:
    deps = _dependency_names(REPO_ROOT / "pyproject.toml")

    app_or_example_owned = {
        *{
            package
            for extra, packages in ROOT_EXTRA_INTERNAL_REQUIREMENTS.items()
            if extra != "dependencies"
            for package in packages
        },
        "asyncssh",
        "fastparquet",
        "geojson",
        "geopy",
        "humanize",
        "jupyter-ai",
        "jupyterlab",
        "keras",
        "matplotlib",
        "mlflow",
        "mlx",
        "mlx-lm",
        "noise",
        "numba",
        "networkx",
        "openai",
        "plotly",
        "polars",
        "pulp",
        "py7zr",
        "scipy",
        "seaborn",
        "sgp4",
        "simpy",
        "skforecast",
        "streamlit",
        "tomli",
        "tomli_w",
    }
    assert deps.isdisjoint(app_or_example_owned)

    # Bare installs keep only the CLI shell and tiny Python 3.13 stdlib shims.
    # Runtime packages are opt-in through the `core`, `ui`, or `examples` extras.
    assert "agi-core" not in deps


def test_root_runtime_dependencies_have_explicit_version_policy() -> None:
    pyproject = REPO_ROOT / "pyproject.toml"
    internal_exact_pins: set[str] = set()
    violations: list[str] = []

    for requirement in _dependencies(pyproject):
        name = requirement.name.lower()
        if name in internal_exact_pins:
            if not any(spec.operator == "==" for spec in requirement.specifier):
                violations.append(f"{requirement}: internal package must be exactly pinned")
            continue
        if not _has_version_floor(requirement):
            violations.append(f"{requirement}: missing lower bound or compatible version floor")
        if not _has_upper_bound(requirement):
            violations.append(f"{requirement}: missing upper bound")

    assert violations == []


def test_internal_dependencies_do_not_broaden_python_support() -> None:
    projects_by_name: dict[str, tuple[Path, str]] = {}
    for pyproject in _project_pyprojects():
        data = _load_pyproject(pyproject)
        project = data.get("project", {})
        name = str(project.get("name", "")).lower().replace("_", "-")
        if name:
            projects_by_name[name] = (pyproject, str(project.get("requires-python", "")))

    violations: list[str] = []
    for pyproject in _project_pyprojects():
        data = _load_pyproject(pyproject)
        project = data.get("project", {})
        project_name = str(project.get("name", pyproject)).lower().replace("_", "-")
        project_floor = _requires_python_floor(str(project.get("requires-python", ""))) or (0, 0)
        dependencies = [
            *project.get("dependencies", []),
            *[
                dependency
                for extra_dependencies in project.get("optional-dependencies", {}).values()
                for dependency in extra_dependencies
            ],
        ]
        for dependency in dependencies:
            requirement = Requirement(dependency)
            dependency_name = requirement.name.lower().replace("_", "-")
            internal = projects_by_name.get(dependency_name)
            if internal is None:
                continue
            _internal_pyproject, dependency_requires_python = internal
            dependency_floor = _requires_python_floor(dependency_requires_python) or (0, 0)
            if dependency_floor <= project_floor:
                continue
            if _marker_excludes_python_below(requirement, dependency_floor):
                continue
            violations.append(
                f"{pyproject.relative_to(REPO_ROOT)}: {project_name} supports "
                f"{project.get('requires-python')} but depends on {requirement} "
                f"which requires {dependency_requires_python}"
            )

    assert violations == []


def test_root_apple_silicon_dependencies_are_optional_and_platform_marked() -> None:
    root_requirements = {requirement.name.lower(): requirement for requirement in _dependencies(REPO_ROOT / "pyproject.toml")}
    assert {"mlx", "mlx-lm"}.isdisjoint(root_requirements)

    requirements = {
        requirement.name.lower(): requirement
        for requirement in _optional_dependencies(REPO_ROOT / "pyproject.toml", "local-llm")
    }

    windows_env = default_environment()
    windows_env.update(
        {
            "os_name": "nt",
            "platform_machine": "AMD64",
            "platform_system": "Windows",
            "sys_platform": "win32",
        }
    )
    linux_env = default_environment()
    linux_env.update(
        {
            "os_name": "posix",
            "platform_machine": "x86_64",
            "platform_system": "Linux",
            "sys_platform": "linux",
        }
    )
    mac_arm_env = default_environment()
    mac_arm_env.update(
        {
            "os_name": "posix",
            "platform_machine": "arm64",
            "platform_system": "Darwin",
            "sys_platform": "darwin",
        }
    )

    for name in ("mlx", "mlx-lm"):
        requirement = requirements[name]
        assert requirement.marker is not None
        assert requirement.marker.evaluate(windows_env) is False
        assert requirement.marker.evaluate(linux_env) is False
        assert requirement.marker.evaluate(mac_arm_env) is True


def test_root_optional_extras_own_ai_and_visualization_stacks() -> None:
    pyproject = REPO_ROOT / "pyproject.toml"

    assert _optional_dependency_names(pyproject, "ai") == {"openai"}
    assert _optional_dependency_names(pyproject, "agents") == {"openai"}
    assert _optional_dependency_names(pyproject, "preview") == {"pillow"}
    assert _optional_dependency_names(pyproject, "core") == set(ROOT_EXTRA_INTERNAL_REQUIREMENTS["core"])
    assert set(ROOT_EXTRA_INTERNAL_REQUIREMENTS["examples"]) | {"jupyterlab", "matplotlib", "plotly"} <= _optional_dependency_names(pyproject, "examples")
    assert _optional_dependency_names(pyproject, "pages") == set(ROOT_EXTRA_INTERNAL_REQUIREMENTS["pages"]) | {
        "plotly",
        "pyarrow",
        "sqlalchemy",
        "starlette",
    }
    assert {"matplotlib", "plotly"} <= _optional_dependency_names(pyproject, "viz")
    assert set(ROOT_EXTRA_INTERNAL_REQUIREMENTS["ui"]) | {
        "networkx",
        "pandas",
        "plotly",
        "pyarrow",
        "sqlalchemy",
        "agi-web",
        "tomli_w",
    } <= _optional_dependency_names(pyproject, "ui")
    assert {"mlflow-skinny"} <= _optional_dependency_names(pyproject, "mlflow") <= {
        "mlflow-skinny",
        "idna",
        "starlette",
    }
    assert {"build", "pytest", "pytest-cov", "pip-audit", "cyclonedx-bom", "twine", "wheel"} <= _optional_dependency_names(
        pyproject, "dev"
    )
    assert {"gpt-oss", "mlx", "mlx-lm", "transformers", "torch"} <= _optional_dependency_names(
        pyproject, "local-llm"
    )
    assert _optional_dependency_names(pyproject, "offline") == _optional_dependency_names(pyproject, "local-llm")

    optional_dependencies = _load_pyproject(pyproject).get("project", {}).get("optional-dependencies", {})
    violations: list[str] = []
    for extra_name, dependencies in optional_dependencies.items():
        for dependency in dependencies:
            requirement = Requirement(dependency)
            if requirement.name.lower() == "agilab" and requirement.extras:
                # Self-referential extra alias; expanded requirements are
                # checked under the aliased extra itself.
                continue
            if not _has_version_floor(requirement):
                violations.append(f"{extra_name}: {requirement}")
            if not _is_internal_requirement(requirement) and not _has_upper_bound(requirement):
                violations.append(f"{extra_name}: {requirement} missing upper bound")

    assert violations == []


def test_pillow_profiles_and_demo_installers_keep_security_floor() -> None:
    # The Pillow advisories affecting 12.x are first patched in 13.0.0.
    locations = {
        f"root[{extra}]": _optional_dependencies(REPO_ROOT / "pyproject.toml", extra)
        for extra in ("preview", "notebook-agent")
    }
    for demo in ("free_threading_demo", "free_threading_demo_astra"):
        project = REPO_ROOT / "src/agilab/demos/resources" / demo
        locations[f"{demo}/pyproject.toml"] = _dependencies(project / "pyproject.toml")
        locations[f"{demo}/requirements.txt"] = [
            Requirement(line)
            for line in (project / "requirements.txt").read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        ]

    for location, requirements in locations.items():
        pillow = [requirement for requirement in requirements if requirement.name.lower() == "pillow"]
        assert len(pillow) == 1, location
        requirement = pillow[0]
        assert _has_minimum_version(requirement, "13.0.0"), location
        assert _has_upper_bound(requirement), location
        assert requirement.specifier.contains("13.0.0"), location
        assert not requirement.specifier.contains("12.3.0"), location


def test_root_starlette_profiles_keep_supply_chain_safe_floor() -> None:
    pyproject = REPO_ROOT / "pyproject.toml"

    for extra_name in ("ui", "pages", "examples", "mlflow", "local-llm", "offline"):
        requirements = {
            requirement.name.lower().replace("_", "-"): requirement
            for requirement in _optional_dependencies(pyproject, extra_name)
        }
        assert "starlette" in requirements
        expected_floor = "1.3.1" if extra_name in {"local-llm", "offline"} else "1.0.1"
        assert _has_minimum_version(requirements["starlette"], expected_floor)
        assert _has_upper_bound(requirements["starlette"])


def test_root_local_llm_profiles_keep_transitive_vulnerability_safe_floors() -> None:
    pyproject = REPO_ROOT / "pyproject.toml"
    expected_floors = {
        "langchain": "1.3.9",
        "pypdf": "7.0.1",
        "python-multipart": "0.0.31",
        "starlette": "1.3.1",
        "tornado": "6.5.7",
    }

    for extra_name in ("local-llm", "offline"):
        requirements = {
            requirement.name.lower().replace("_", "-"): requirement
            for requirement in _optional_dependencies(pyproject, extra_name)
        }
        for package_name, minimum_version in expected_floors.items():
            assert package_name in requirements
            assert _has_minimum_version(requirements[package_name], minimum_version)
            assert _has_upper_bound(requirements[package_name])


def test_root_cryptography_profiles_keep_supply_chain_safe_floor() -> None:
    pyproject = REPO_ROOT / "pyproject.toml"

    for extra_name in ("ui", "proof"):
        requirements = {
            requirement.name.lower().replace("_", "-"): requirement
            for requirement in _optional_dependencies(pyproject, extra_name)
        }
        assert "cryptography" in requirements
        assert _has_minimum_version(requirements["cryptography"], "48.0.1")
        assert _has_upper_bound(requirements["cryptography"])


def test_root_profiles_use_maintained_dependencies() -> None:
    requirements = {
        requirement.name.lower().replace("_", "-"): requirement
        for requirement in _optional_dependencies(REPO_ROOT / "pyproject.toml", "examples")
    }

    for extra in ("notebook-agent", "local-llm"):
        names = _optional_dependency_names(REPO_ROOT / "pyproject.toml", extra)
        assert "httpx" in names and "requests" not in names
    ui = _load_pyproject(REPO_ROOT / "pyproject.toml")["dependency-groups"]["test-ui"]
    assert "toml" not in {Requirement(spec).name for spec in ui if isinstance(spec, str)}
    assert "bleach" not in requirements
    assert _has_minimum_version(requirements["nbconvert"], "7.18")
    assert _has_upper_bound(requirements["nbconvert"])


def test_root_dev_dependency_group_keeps_pip_supply_chain_safe_floor() -> None:
    dev_dependencies = _load_pyproject(REPO_ROOT / "pyproject.toml").get("dependency-groups", {}).get("dev", [])
    requirements = {Requirement(dependency).name.lower().replace("_", "-"): Requirement(dependency) for dependency in dev_dependencies}

    assert "pip" in requirements
    assert _has_minimum_version(requirements["pip"], "26.1.2")


def test_agi_gui_keeps_starlette_supply_chain_safe_floor() -> None:
    requirements = {
        requirement.name.lower().replace("_", "-"): requirement
        for requirement in _dependencies(REPO_ROOT / "src/agilab/lib/agi-gui/pyproject.toml")
    }

    assert "starlette" in requirements
    assert _has_minimum_version(requirements["starlette"], "1.0.1")
    assert _has_upper_bound(requirements["starlette"])


def test_builtin_app_manifests_depend_on_core_packages_not_core_internals() -> None:
    app_roots = sorted(
        pyproject.parent
        for pyproject in (REPO_ROOT / "src/agilab/apps/builtin").glob("*_project/pyproject.toml")
    )
    assert app_roots

    copied_core_internals = {
        "astor",
        "cython",
        "dask",
        "humanize",
        "msgpack",
        "numba",
        "parso",
        "pathspec",
        "psutil",
        "python-dotenv",
        "scipy",
        "setuptools",
        "tomli",
        "tomlkit",
        "typing-inspection",
        "wheel",
    }

    for app_root in app_roots:
        pyproject = app_root / "pyproject.toml"
        data = _load_pyproject(pyproject)
        deps = _dependency_names(pyproject)

        assert deps.isdisjoint(copied_core_internals), app_root.name
        assert {"agi-env", "agi-node"} <= deps, app_root.name
        assert "agi-cluster" not in deps, app_root.name

        sources = data.get("tool", {}).get("uv", {}).get("sources", {})
        assert "agi-cluster" not in sources, app_root.name
        for package in ("agi-env", "agi-node"):
            raw_path = sources.get(package, {}).get("path")
            assert raw_path, f"{app_root.name}: missing local source for {package}"
            assert (app_root / raw_path).resolve(strict=False).exists()


def test_builtin_worker_manifests_have_resolvable_core_sources() -> None:
    worker_pyprojects = sorted((REPO_ROOT / "src/agilab/apps/builtin").glob("*_project/src/*_worker/pyproject.toml"))
    assert worker_pyprojects
    core_worker_pyprojects: list[Path] = []

    for pyproject in worker_pyprojects:
        data = _load_pyproject(pyproject)
        deps = _dependency_names(pyproject)
        if deps.isdisjoint({"agi-env", "agi-node"}):
            continue
        core_worker_pyprojects.append(pyproject)
        assert {"agi-env", "agi-node"} <= deps, pyproject
        assert "agi-cluster" not in deps, pyproject

        sources = data.get("tool", {}).get("uv", {}).get("sources", {})
        assert "agi-cluster" not in sources, pyproject
        for package in ("agi-env", "agi-node"):
            raw_path = sources.get(package, {}).get("path")
            assert raw_path, f"{pyproject}: missing local source for {package}"
            assert (pyproject.parent / raw_path).resolve(strict=False).exists(), f"{pyproject}: {package} -> {raw_path}"

    assert core_worker_pyprojects


def test_worker_manifests_do_not_depend_on_streamlit() -> None:
    worker_pyprojects = sorted(
        {
            *(REPO_ROOT / "src/agilab/apps/builtin").glob("*_project/src/*_worker/pyproject.toml"),
            *(REPO_ROOT / "src/agilab/lib").glob("agi-app-*/src/*/project/*_project/src/*_worker/pyproject.toml"),
        }
    )
    assert worker_pyprojects

    violations = [
        pyproject.relative_to(REPO_ROOT).as_posix()
        for pyproject in worker_pyprojects
        if "streamlit" in _dependency_names(pyproject)
    ]

    assert violations == []


def test_all_manifest_and_lock_profiles_exclude_retired_dependencies() -> None:
    """Keep retired UI and training dependencies out of every install profile."""
    def retired(name: str) -> bool:
        normalized = name.lower().replace("_", "-")
        return normalized.startswith(("streamlit", "tensorflow", "tf-nightly", "tf-keras", "keras")) or normalized in {
            "universal-offline-ai-chatbot", "bleach", "langchain-community",
            "fastparquet", "ydata-profiling", "barviz", "legacy-cgi", "standard-imghdr",
        }

    pyprojects = _project_pyprojects()
    violations: list[str] = []
    for pyproject in sorted(set(pyprojects)):
        if "build" in pyproject.parts:
            continue
        data = _load_pyproject(pyproject)
        groups = [
            data.get("project", {}).get("dependencies", []),
            *data.get("project", {}).get("optional-dependencies", {}).values(),
            *data.get("dependency-groups", {}).values(),
        ]
        for group in groups:
            for dependency in group:
                if not isinstance(dependency, str):
                    continue
                if retired(Requirement(dependency).name):
                    violations.append(f"{pyproject.relative_to(REPO_ROOT)}: {dependency}")
    lock = _load_pyproject(REPO_ROOT / "uv.lock")
    for package in lock["package"]:
        if retired(package["name"]):
            violations.append(f"uv.lock: {package['name']}")
        for dependency in package.get("dependencies", []):
            if retired(dependency["name"]):
                violations.append(f"uv.lock: {package['name']} -> {dependency['name']}")
    assert violations == []


def test_shared_core_runtime_dependencies_are_not_copied_meta_stacks() -> None:
    stale_by_manifest = {
        "src/agilab/core/agi-env/pyproject.toml": {
            "astor",
            "humanize",
            "numba",
            "setuptools",
        },
        "src/agilab/core/agi-node/pyproject.toml": {
            "dask",
            "msgpack",
            "numba",
            "python-dotenv",
            "scikit-learn",
            "scipy",
            "tomli",
            "typing-inspection",
            "wheel",
        },
        "src/agilab/core/agi-cluster/pyproject.toml": {
            "astor",
            "cython",
            "jupyter",
            "msgpack",
            "mypy",
            "numba",
            "parso",
            "pathspec",
            "pydantic",
            "py7zr",
            "python-dotenv",
            "requests",
            "scipy",
            "setuptools",
            "tomli",
            "typing-inspection",
            "urllib3",
            "wheel",
        },
    }

    for relative_path, stale_names in stale_by_manifest.items():
        deps = _dependency_names(REPO_ROOT / relative_path)
        assert deps.isdisjoint(stale_names), relative_path

    node_pyproject = REPO_ROOT / "src/agilab/core/agi-node/pyproject.toml"
    node_deps = _dependency_names(node_pyproject)
    node_sources = _load_pyproject(node_pyproject).get("tool", {}).get("uv", {}).get("sources", {})
    assert {"agi-env", "cython", "humanize", "numpy", "pandas", "polars", "psutil"} <= node_deps
    assert "agi-cluster" not in node_deps
    assert "agi-cluster" not in node_sources
    assert {
        "agi-env",
        "agi-node",
        "asyncssh",
        "dask",
        "humanize",
        "numpy",
        "packaging",
        "polars",
        "psutil",
        "scikit-learn",
        "tomlkit",
    } <= _dependency_names(REPO_ROOT / "src/agilab/core/agi-cluster/pyproject.toml")


def test_promoted_app_packages_depend_on_runtime_pair_not_core_bundle() -> None:
    # Compatibility distributions forward to a full app package; only app
    # payload providers own the runtime pair directly.
    package_pyprojects = sorted(
        REPO_ROOT / project / "pyproject.toml"
        for _, project in APP_PROJECT_PACKAGE_SPECS
    )
    assert package_pyprojects

    for pyproject in package_pyprojects:
        deps = _dependency_names(pyproject)
        sources = _load_pyproject(pyproject).get("tool", {}).get("uv", {}).get("sources", {})
        assert {"agi-env", "agi-node"} <= deps, pyproject
        assert "agi-core" not in deps, pyproject
        assert "agi-cluster" not in deps, pyproject
        assert {"agi-env", "agi-node"} <= set(sources), pyproject
        assert "agi-core" not in sources, pyproject
        assert "agi-cluster" not in sources, pyproject


def test_agi_env_does_not_hardcode_upper_core_package_names() -> None:
    env_source = REPO_ROOT / "src/agilab/core/agi-env/src/agi_env"
    allowed_policy_files = {
        Path("source/snippet_contract.py"),
    }
    forbidden_tokens = (
        "agi_node",
        "agi_cluster",
        "agi_core",
        "agi-node",
        "agi-cluster",
        "agi-core",
        "node_pck",
        "cluster_pck",
        "core_pck",
        "agi_distributor",
    )
    violations: list[str] = []

    for path in sorted(env_source.rglob("*.py")):
        relative_path = path.relative_to(env_source)
        if relative_path in allowed_policy_files:
            continue
        text = path.read_text(encoding="utf-8")
        for token in forbidden_tokens:
            if token in text:
                violations.append(f"{relative_path}: {token}")

    assert violations == []


def test_agi_gui_declares_the_native_react_python_view_runtime() -> None:
    deps = _dependency_names(REPO_ROOT / "src/agilab/lib/agi-gui/pyproject.toml")

    assert {"agi-env", "agi-web", "watchdog"} <= deps
    assert deps.isdisjoint({"gitpython", "streamlit", "streamlit_code_editor", "streamlit-modal", "streamlit_extras"})


def test_app_pages_importing_agi_env_declare_runtime_pair() -> None:
    violations: list[str] = []

    for pyproject in sorted((REPO_ROOT / "src/agilab/apps-pages").glob("*/pyproject.toml")):
        source_dir = pyproject.parent / "src"
        if not source_dir.exists():
            continue
        imports_agi_env = any(
            "from agi_env" in path.read_text(encoding="utf-8", errors="ignore")
            or "import agi_env" in path.read_text(encoding="utf-8", errors="ignore")
            for path in sorted(source_dir.rglob("*.py"))
        )
        if not imports_agi_env:
            continue

        dependencies = _dependency_names(pyproject)
        sources = set(_load_pyproject(pyproject).get("tool", {}).get("uv", {}).get("sources", {}))
        missing_dependencies = {"agi-env", "agi-node"} - dependencies
        missing_sources = {"agi-env", "agi-node"} - sources
        if missing_dependencies or missing_sources:
            relative = pyproject.relative_to(REPO_ROOT).as_posix()
            violations.append(
                f"{relative}: missing dependencies={sorted(missing_dependencies)} "
                f"sources={sorted(missing_sources)}"
            )

    assert violations == []


def test_app_templates_keep_dependency_lists_app_local() -> None:
    templates = discover_app_templates(REPO_ROOT / "src/agilab/apps/templates").templates
    assert templates

    stale_template_deps = {
        "cython",
        "dask",
        "geopy",
        "humanize",
        "ipython",
        "numpy",
        "parso",
        "psutil",
        "python-dotenv",
        "requests",
        "setuptools",
    }

    for template in templates:
        deps = _dependency_names(template.pyproject_path)
        assert deps.isdisjoint(stale_template_deps), template.name
        assert {"pydantic", "agi-web"} <= deps, template.name


def test_non_core_app_manifests_avoid_exact_pins_except_known_runtime_caps() -> None:
    app_pyprojects = _payload_dependency_pyprojects()
    allowed_exact_pins: dict[str, set[str]] = {}
    internal_packages = {name.lower() for name in PACKAGE_NAMES}

    violations: list[str] = []
    for pyproject in sorted(app_pyprojects):
        data = _load_pyproject(pyproject)
        relative_path = pyproject.relative_to(REPO_ROOT).as_posix()
        allowed = allowed_exact_pins.get(relative_path, set())
        for dependency in data.get("project", {}).get("dependencies", []):
            requirement = Requirement(dependency)
            if requirement.name.lower() in allowed:
                continue
            if requirement.name.lower() in internal_packages:
                continue
            if any(spec.operator == "==" for spec in requirement.specifier):
                violations.append(f"{relative_path}: {dependency}")

    assert violations == []


def test_app_page_payload_dependencies_have_bounded_runtime_windows() -> None:
    violations: list[str] = []

    for pyproject in _payload_dependency_pyprojects():
        relative_path = pyproject.relative_to(REPO_ROOT).as_posix()
        for requirement in _runtime_dependencies(pyproject):
            if _is_internal_requirement(requirement):
                continue
            if not _has_version_floor(requirement):
                violations.append(f"{relative_path}: {requirement} missing lower bound")
            if not _has_upper_bound(requirement):
                violations.append(f"{relative_path}: {requirement} missing upper bound")

    assert violations == []


def test_shared_core_third_party_dependencies_avoid_exact_runtime_pins() -> None:
    pyprojects = [
        REPO_ROOT / "src/agilab/core/agi-env/pyproject.toml",
        REPO_ROOT / "src/agilab/core/agi-node/pyproject.toml",
        REPO_ROOT / "src/agilab/core/agi-cluster/pyproject.toml",
    ]
    internal_packages = {"agi-env", "agi-node", "agi-cluster"}

    violations: list[str] = []
    for pyproject in pyprojects:
        relative_path = pyproject.relative_to(REPO_ROOT).as_posix()
        for requirement in _dependencies(pyproject):
            if requirement.name.lower() in internal_packages:
                continue
            if any(spec.operator == "==" for spec in requirement.specifier):
                violations.append(f"{relative_path}: {requirement}")

    assert violations == []


def test_shared_core_third_party_dependencies_have_bounded_runtime_windows() -> None:
    pyprojects = [
        REPO_ROOT / "src/agilab/core/agi-env/pyproject.toml",
        REPO_ROOT / "src/agilab/core/agi-node/pyproject.toml",
        REPO_ROOT / "src/agilab/core/agi-cluster/pyproject.toml",
    ]

    violations: list[str] = []
    for pyproject in pyprojects:
        relative_path = pyproject.relative_to(REPO_ROOT).as_posix()
        for requirement in _dependencies(pyproject):
            if _is_internal_requirement(requirement):
                continue
            if not _has_version_floor(requirement):
                violations.append(f"{relative_path}: {requirement} missing lower bound")
            if not _has_upper_bound(requirement):
                violations.append(f"{relative_path}: {requirement} missing upper bound")

    assert violations == []


def test_stale_or_component_ui_dependencies_are_bounded() -> None:
    checked = {
        # Internal agi-web follows the exact bundle-version policy checked by
        # test_package_split_contract; third-party components use a range.
        "src/agilab/lib/agi-gui/pyproject.toml": {"watchdog"},
        "src/agilab/apps-pages/view_barycentric/pyproject.toml": {"plotly", "scikit-learn", "sqlalchemy"},
        "src/agilab/apps-pages/autoencoder_latentspace/pyproject.toml": {
            "plotly",
            "torch",
            "scikit-learn",
            "sqlalchemy",
        },
    }

    violations: list[str] = []
    for relative_path, requirement_names in checked.items():
        requirements = {requirement.name.lower(): requirement for requirement in _dependencies(REPO_ROOT / relative_path)}
        missing = requirement_names - set(requirements)
        if missing:
            violations.append(f"{relative_path}: missing expected dependencies {sorted(missing)}")
            continue
        for requirement_name in sorted(requirement_names):
            requirement = requirements[requirement_name]
            if not _has_version_floor(requirement) or not _has_upper_bound(requirement):
                violations.append(f"{relative_path}: {requirement} must have lower and upper bounds")

    assert violations == []



def test_root_pdf_profiles_exclude_known_vulnerable_versions() -> None:
    """Keep both direct and aliased profiles above the published pypdf advisories."""
    for extra in ("local-llm", "offline"):
        pdf = next(
            dependency
            for dependency in _optional_dependencies(REPO_ROOT / "pyproject.toml", extra)
            if dependency.name.lower() == "pypdf"
        )
        # GHSA-5849-834g-hvw5 and GHSA-fhff-j4m8-439h.
        for vulnerable_version in ("6.13.0", "6.21.4", "7.0.0"):
            assert vulnerable_version not in pdf.specifier, (extra, vulnerable_version)
        assert "7.0.1" in pdf.specifier
        assert "8.0.0" not in pdf.specifier
        assert pdf.marker is not None
        assert pdf.marker.evaluate({"python_version": "3.12"})
        assert not pdf.marker.evaluate({"python_version": "3.11"})
