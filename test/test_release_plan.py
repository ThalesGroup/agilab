from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml


REPO_ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = REPO_ROOT / "tools" / "release_plan.py"
sys.path.insert(0, str(REPO_ROOT / "tools"))

from package_split_contract import (  # noqa: E402
    LIBRARY_PACKAGE_CONTRACTS,
    PROMOTED_APP_PROJECT_PACKAGE_NAMES,
    UMBRELLA_PACKAGE_CONTRACT,
    WHEEL_ONLY_PACKAGE_NAMES,
)


APP_PROJECT_PACKAGES = tuple(
    package for package in LIBRARY_PACKAGE_CONTRACTS if package.role == "app-project"
)
PAGE_BUNDLE_PACKAGES = tuple(
    package for package in LIBRARY_PACKAGE_CONTRACTS if package.role == "page-bundle"
)


def _load_module():
    spec = importlib.util.spec_from_file_location("release_plan_test_module", MODULE_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _expected_entry(package, module) -> dict[str, str]:
    publish_to_pypi = package.role in module.PYPI_PUBLISH_ROLES or package.name in PROMOTED_APP_PROJECT_PACKAGE_NAMES
    return {
        "package": package.name,
        "project": package.project,
        "dist": package.dist,
        "pypi_project": package.name,
        "pypi_environment": package.pypi_environment,
        "artifact_policy": package.artifact_policy,
        "publish_to_pypi": "true" if publish_to_pypi else "false",
    }


def test_release_plan_library_matrix_matches_package_split_contract() -> None:
    module = _load_module()

    assert module.library_matrix() == [
        _expected_entry(package, module) for package in LIBRARY_PACKAGE_CONTRACTS
    ]
    assert module.umbrella_package() == _expected_entry(UMBRELLA_PACKAGE_CONTRACT, module)


def test_release_plan_publishes_page_payloads_and_promoted_app_payloads() -> None:
    module = _load_module()
    matrix = {entry["package"]: entry for entry in module.library_matrix()}

    assert APP_PROJECT_PACKAGES
    assert PAGE_BUNDLE_PACKAGES
    for package_name in PROMOTED_APP_PROJECT_PACKAGE_NAMES:
        assert matrix[package_name]["publish_to_pypi"] == "true", package_name
    for package in APP_PROJECT_PACKAGES:
        if package.name not in PROMOTED_APP_PROJECT_PACKAGE_NAMES:
            assert matrix[package.name]["publish_to_pypi"] == "false", package.name
    for package in PAGE_BUNDLE_PACKAGES:
        assert matrix[package.name]["publish_to_pypi"] == "true", package.name
    assert matrix["agi-pages"]["publish_to_pypi"] == "true"
    assert matrix["agi-apps"]["publish_to_pypi"] == "true"


def test_release_plan_github_output_is_compact_and_parseable(tmp_path: Path) -> None:
    module = _load_module()
    output = tmp_path / "github_output.txt"

    module.write_github_output(output, module.release_plan())

    values = dict(line.split("=", 1) for line in output.read_text(encoding="utf-8").splitlines())
    assert json.loads(values["library_matrix"]) == module.library_matrix()
    assert json.loads(values["umbrella_package"]) == module.umbrella_package()
    assert values["library_selected"] == "true"
    assert values["umbrella_selected"] == "true"
    assert values["pypi_publish_selected"] == "true"
    assert values["pypi_existing_packages"] == ""
    assert "agi-env" in values["provenance_packages"]
    assert "\n" not in values["library_matrix"]


def test_release_plan_provenance_packages_match_selected_public_publish_set() -> None:
    module = _load_module()

    payload = module.release_plan()
    expected = [
        package.name
        for package in LIBRARY_PACKAGE_CONTRACTS
        if package.role in module.PYPI_PUBLISH_ROLES
        or package.name in PROMOTED_APP_PROJECT_PACKAGE_NAMES
    ]
    expected.append(UMBRELLA_PACKAGE_CONTRACT.name)

    assert payload["provenance_packages"] == expected


def test_release_plan_can_skip_pypi_packages_whose_artifacts_already_exist() -> None:
    module = _load_module()

    payload = module.release_plan(
        skip_existing_pypi=True,
        pypi_artifacts_exist=lambda package, _repo_root: package["package"] in {"agi-env", "agilab"},
    )

    selected_names = {package["package"] for package in payload["library_matrix"]}
    assert "agi-env" not in selected_names
    assert all(package["publish_to_pypi"] == "true" for package in payload["library_matrix"])
    assert "agilab" not in payload["provenance_packages"]
    assert payload["umbrella_selected"] == "false"
    assert payload["pypi_existing_packages"] == ["agi-env", "agilab"]
    assert payload["pypi_selection_mode"] == "missing-artifacts"
    assert payload["pypi_publish_selected"] == "true"


def test_release_plan_reports_no_publish_when_only_selected_package_already_exists() -> None:
    module = _load_module()

    payload = module.release_plan(
        package_names=["agilab"],
        skip_existing_pypi=True,
        pypi_artifacts_exist=lambda _package, _repo_root: True,
    )

    assert payload["library_matrix"] == []
    assert payload["umbrella_selected"] == "false"
    assert payload["pypi_publish_selected"] == "false"
    assert payload["provenance_packages"] == []
    assert payload["pypi_existing_packages"] == ["agilab"]


def test_release_plan_public_packages_default_to_wheel_and_sdist() -> None:
    module = _load_module()
    contracts = {
        package.name: package
        for package in (*LIBRARY_PACKAGE_CONTRACTS, UMBRELLA_PACKAGE_CONTRACT)
    }

    for package_name in module.release_plan()["provenance_packages"]:
        package = contracts[package_name]
        if package.name in WHEEL_ONLY_PACKAGE_NAMES:
            assert package.artifact_policy == "wheel-only", package.name
        else:
            assert package.artifact_policy == "wheel+sdist", package.name


def test_release_plan_can_target_page_packages_without_unrelated_apps() -> None:
    module = _load_module()

    payload = module.release_plan(roles=["page-bundle"])

    selected_names = {package["package"] for package in payload["library_matrix"]}
    assert selected_names == {package.name for package in PAGE_BUNDLE_PACKAGES}
    assert payload["library_selected"] == "true"
    assert payload["umbrella_selected"] == "false"
    assert payload["pypi_publish_selected"] == "true"
    assert set(payload["provenance_packages"]) == selected_names
    assert "agi-app-uav-relay-queue" not in selected_names


def test_release_plan_can_target_umbrella_only() -> None:
    module = _load_module()

    payload = module.release_plan(package_names=["agilab"])

    assert payload["library_matrix"] == []
    assert payload["library_selected"] == "false"
    assert payload["umbrella_selected"] == "true"
    assert payload["pypi_publish_selected"] == "true"
    assert payload["provenance_packages"] == ["agilab"]


def test_release_plan_maps_builtin_app_changes_to_promoted_app_package() -> None:
    module = _load_module()

    seeds = module.package_seeds_for_changed_paths(
        [
            "src/agilab/apps/builtin/pytorch_playground_project/src/pytorch_playground/playground_ui.py",
            "test/test_pytorch_playground_app.py",
        ],
        repo_root=REPO_ROOT,
    )

    assert seeds == ["agi-app-pytorch-playground"]


@pytest.mark.parametrize("with_stale_payload", [False, True], ids=["clean", "polluted"])
def test_builtin_app_aliases_use_provider_metadata(
    tmp_path: Path,
    monkeypatch,
    with_stale_payload: bool,
) -> None:
    module = _load_module()
    package_root = tmp_path / "src/agilab/lib/agi-app-example"
    provider = package_root / "src/agi_app_example/__init__.py"
    provider.parent.mkdir(parents=True)
    provider.write_text('PROJECT_NAME = "canonical_project"\n', encoding="utf-8")
    if with_stale_payload:
        (provider.parent / "project/stale_project").mkdir(parents=True)

    monkeypatch.setattr(
        module,
        "PACKAGE_CONTRACTS",
        (
            SimpleNamespace(
                name="agi-app-example",
                project="src/agilab/lib/agi-app-example",
                role="app-project",
            ),
        ),
    )

    assert module._builtin_app_aliases(tmp_path) == {
        "src/agilab/apps/builtin/canonical_project": "agi-app-example"
    }


def test_release_plan_expands_changed_app_to_exact_pin_dependents() -> None:
    module = _load_module()

    packages = module.impacted_release_package_names(
        REPO_ROOT,
        "unused",
        changed_paths=[
            "src/agilab/apps/builtin/pytorch_playground_project/src/pytorch_playground/app_surface.py",
        ],
    )

    assert packages == ["agi-app-pytorch-playground", "agi-apps", "agilab"]


def test_release_plan_expands_runtime_component_to_only_required_dependents() -> None:
    module = _load_module()

    packages = module.impacted_release_package_names(
        REPO_ROOT,
        "unused",
        changed_paths=[
            "src/agilab/core/agi-env/src/agi_env/project_clone_support.py",
        ],
    )

    assert packages == [
        "agi-env",
        "agi-gui",
        "agi-pages",
        "agi-node",
        "agi-cluster",
        "agi-core",
        "agi-apps",
        "agilab",
    ]
    assert "agi-app-flight-telemetry" not in packages
    assert "agi-app-pytorch-playground" not in packages


def test_release_plan_selects_changed_runtime_and_asset_app_together() -> None:
    module = _load_module()

    packages = module.impacted_release_package_names(
        REPO_ROOT,
        "unused",
        changed_paths=[
            "src/agilab/core/agi-env/src/agi_env/project/app_provider_registry.py",
            "src/agilab/lib/agi-app-weather-forecast/pyproject.toml",
        ],
    )

    assert packages == [
        "agi-env",
        "agi-gui",
        "agi-pages",
        "agi-node",
        "agi-cluster",
        "agi-core",
        "agi-app-weather-forecast",
        "agi-apps",
        "agilab",
    ]


def test_release_plan_can_select_impacted_packages_from_base_ref(monkeypatch) -> None:
    module = _load_module()
    monkeypatch.setattr(
        module,
        "changed_paths_since",
        lambda _repo_root, _base_ref: [
            "src/agilab/apps/builtin/pytorch_playground_project/src/pytorch_playground/playground_ui.py",
        ],
    )

    payload = module.release_plan(impact_base_ref="v2026.05.31")

    assert payload["impact_base_ref"] == "v2026.05.31"
    assert payload["impact_package_seeds"] == ["agi-app-pytorch-playground"]
    assert payload["impact_package_closure"] == [
        "agi-app-pytorch-playground",
        "agi-apps",
        "agilab",
    ]
    assert [package["package"] for package in payload["library_matrix"]] == [
        "agi-app-pytorch-playground",
        "agi-apps",
    ]
    assert payload["umbrella_selected"] == "true"
    assert payload["provenance_packages"] == [
        "agi-app-pytorch-playground",
        "agi-apps",
        "agilab",
    ]


@pytest.mark.parametrize("changed", [[], ["docs/source/index.rst"]])
@pytest.mark.parametrize("skip_existing", [False, True])
def test_empty_impact_skips_all_packages_and_registry_requests(monkeypatch, changed, skip_existing):
    module = _load_module()
    monkeypatch.setattr(module, "changed_paths_since", lambda *_: changed)
    options = {
        "impact_base_ref": "HEAD",
        "skip_existing_pypi": skip_existing,
        "pypi_artifacts_exist": lambda *_: pytest.fail("No artifacts to check"),
    }
    plan = module.release_plan(**options)
    assert module.library_matrix(**options) == plan["library_matrix"] == []
    assert plan["impact_package_seeds"] == plan["impact_package_closure"] == []
    assert plan["library_selected"] == plan["umbrella_selected"] == "false"
    assert plan["pypi_publish_selected"] == "false"
    assert plan["provenance_packages"] == []
    assert module.release_plan()["library_matrix"]
    assert module.release_plan(impact_base_ref="HEAD", roles=["app-project"])["library_matrix"]
    assert module.release_plan(impact_base_ref="HEAD", package_names=["agilab"])["umbrella_selected"] == "true"


def test_release_plan_rejects_unknown_filters() -> None:
    module = _load_module()

    with pytest.raises(ValueError, match="Unknown package"):
        module.release_plan(package_names=["missing-package"])
    with pytest.raises(ValueError, match="Unknown package role"):
        module.release_plan(roles=["missing-role"])


def test_release_plan_workflow_contract_rejects_static_library_matrix(tmp_path: Path) -> None:
    module = _load_module()
    workflow = tmp_path / "pypi-publish.yaml"
    workflow.write_text(
        """
publish-library-packages:
  strategy:
    matrix:
      include:
          - package: agi-env
""",
        encoding="utf-8",
    )

    missing = module.validate_workflow_contract(workflow)

    assert "library package matrix must not be hard-coded in the workflow" in missing


def test_release_plan_workflow_contract_rejects_destructive_cleanup_in_publication(
    tmp_path: Path,
) -> None:
    module = _load_module()
    workflow = tmp_path / "pypi-publish.yaml"
    workflow.write_text(
        """
pypi-release-retention:
tools/pypi_release_retention.py
""",
        encoding="utf-8",
    )

    missing = module.validate_workflow_contract(workflow)

    assert any("separate from destructive cleanup" in error for error in missing)

    workflow.write_text(
        workflow.read_text(encoding="utf-8") + "\n--allow-delete-failure-warning\n",
        encoding="utf-8",
    )

    assert any("separate from destructive cleanup" in error for error in module.validate_workflow_contract(workflow))


def test_release_plan_job_gate_validation_flags_semantic_violations(tmp_path: Path) -> None:
    module = _load_module()
    live = (REPO_ROOT / "test/fixtures/retired-publisher/pypi-publish.yaml").read_text(encoding="utf-8")
    workflow = tmp_path / "pypi-publish.yaml"

    workflow.write_text(
        live.replace(
            "if: ${{ !cancelled() && needs.release-approval.result == 'success' "
            "&& needs.release-plan.result == 'success' "
            "&& needs.release-audit.result == 'success'",
            "if: ${{ always() && needs.release-approval.result == 'success' "
            "&& needs.release-plan.result == 'success' "
            "&& needs.release-audit.result == 'success'",
        ),
        encoding="utf-8",
    )
    missing = module.validate_workflow_job_gates(workflow)
    assert any("must not use \"always()\"" in error for error in missing)

    workflow.write_text(
        live.replace(
            "      - release-audit\n      - release-plan\n"
            "    if: ${{ needs.release-plan.outputs.pypi_publish_selected",
            "      - release-plan\n"
            "    if: ${{ needs.release-plan.outputs.pypi_publish_selected",
        ),
        encoding="utf-8",
    )
    missing = module.validate_workflow_job_gates(workflow)
    assert any(
        "job 'test' must declare needs 'release-audit'" in error for error in missing
    )

    assert module.validate_workflow_job_gates(
        REPO_ROOT / "test/fixtures/retired-publisher/pypi-publish.yaml"
    ) == []


def test_release_plan_job_gate_contract_covers_credentialed_publishers() -> None:
    module = _load_module()

    for job_name in ("publish-library-packages", "publish-agilab"):
        contract = module.JOB_GATE_CONTRACT[job_name]
        assert "!cancelled()" in contract["if_required"]
        assert "always()" in contract["if_forbidden"]


@pytest.mark.parametrize("job_name", ["publish-library-packages", "publish-agilab"])
def test_release_plan_job_gate_validation_rejects_always_for_credentialed_publishers(
    tmp_path: Path, job_name: str
) -> None:
    module = _load_module()
    live_path = REPO_ROOT / "test/fixtures/retired-publisher/pypi-publish.yaml"
    document = yaml.safe_load(live_path.read_text(encoding="utf-8"))
    condition = document["jobs"][job_name]["if"]
    assert "!cancelled()" in condition
    document["jobs"][job_name]["if"] = condition.replace(
        "!cancelled()", "always()", 1
    )
    workflow = tmp_path / "pypi-publish.yaml"
    workflow.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")

    missing = module.validate_workflow_job_gates(workflow)

    assert any(
        f"job '{job_name}' if-gate must not use \"always()\"" in error
        for error in missing
    )


def test_release_plan_current_workflow_consumes_generated_matrix() -> None:
    module = _load_module()
    missing = module.validate_workflow_contract(
        REPO_ROOT / "test/fixtures/retired-publisher/pypi-publish.yaml"
    )

    assert missing == []


@pytest.mark.parametrize(
    ("requirements", "expected_message"),
    [
        (
            ".github/requirements/ci-publish.txt",
            "unprivileged build jobs must use the hash-locked publishing toolchain",
        ),
        (
            ".github/requirements/ci-hf-release.txt",
            "HF Space sync must use the hash-locked HF CLI dependency set",
        ),
    ],
)
def test_release_plan_workflow_contract_requires_locked_toolchains(
    tmp_path: Path,
    requirements: str,
    expected_message: str,
) -> None:
    module = _load_module()
    live = (REPO_ROOT / "test/fixtures/retired-publisher/pypi-publish.yaml").read_text(
        encoding="utf-8"
    )
    workflow = tmp_path / "pypi-publish.yaml"
    workflow.write_text(
        live.replace(
            f"--requirements {requirements}",
            "--requirements .github/requirements/unlocked.txt",
        ),
        encoding="utf-8",
    )

    missing = module.validate_workflow_contract(workflow)

    assert any(expected_message in error for error in missing)

def test_release_plan_requires_local_locked_installer(tmp_path: Path) -> None:
    module = _load_module()
    text = (REPO_ROOT / "test/fixtures/retired-publisher/pypi-publish.yaml").read_text()
    workflow = tmp_path / "pypi-publish.yaml"
    workflow.write_text(text.replace(
        "python tools/setup_locked_python_tools.py", "python tools/unlocked_tools.py",
    ))
    assert any(
        "locked local installer" in error
        for error in module.validate_workflow_contract(workflow)
    )
