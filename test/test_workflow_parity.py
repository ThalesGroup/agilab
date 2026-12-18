from __future__ import annotations

import importlib.util
import json
import re
import runpy
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest


MODULE_PATH = Path("tools/workflow_parity.py").resolve()

SHARD_PLAN_PATH = Path("tools/coverage_shard_plan.py").resolve()
UI_ROBOT_MATRIX_PLAN_PATH = Path("tools/testing/ui_robot_matrix_plan.py").resolve()


def _has_with_dependency(argv: list[str], dependency: str) -> bool:
    return any(
        arg == "--with" and index + 1 < len(argv) and argv[index + 1] == dependency
        for index, arg in enumerate(argv)
    )


def _has_extra(argv: list[str], extra: str) -> bool:
    return any(
        arg == "--extra" and index + 1 < len(argv) and argv[index + 1] == extra
        for index, arg in enumerate(argv)
    )


def _option_values(argv: list[str], option: str) -> list[str]:
    return [argv[index + 1] for index, arg in enumerate(argv[:-1]) if arg == option]


def _load_module():
    spec = importlib.util.spec_from_file_location(
        "workflow_parity_test_module", MODULE_PATH
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _cache_args(cache_path: Path, *, no_result_cache: bool = False) -> SimpleNamespace:
    return SimpleNamespace(
        profile=["skills"],
        components=None,
        skills=None,
        app_path=None,
        worker_copy=None,
        keep_going=False,
        result_cache=True,
        result_cache_path=str(cache_path),
        no_result_cache=no_result_cache,
        select_ui_robot_profiles=False,
        changed_file=[],
        changed_base="",
    )


def _coverage_workflow_agi_gui_targets() -> dict[str, list[str]]:
    spec = importlib.util.spec_from_file_location(
        "coverage_shard_plan_workflow_parity_test_module", SHARD_PLAN_PATH
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module.static_chunk_args()


def _ui_robot_matrix_plan() -> dict[str, object]:
    spec = importlib.util.spec_from_file_location(
        "workflow_parity_ui_robot_matrix_plan_test_module",
        UI_ROBOT_MATRIX_PLAN_PATH,
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module.build_plan()


def _parity_agi_gui_targets(module) -> dict[str, list[str]]:
    args = SimpleNamespace(
        components=None, skills=None, app_path=None, worker_copy=None
    )
    commands = module._profile_commands(args)["agi-gui"][
        : len(module._agi_gui_static_chunk_args())
    ]
    targets_by_chunk: dict[str, list[str]] = {}
    for command in commands:
        match = re.fullmatch(r"agi-gui coverage \(([a-z-]+)\)", command.label)
        assert match is not None
        ignore_index = command.argv.index(
            "--ignore=src/agilab/test/test_model_returns_code.py"
        )
        targets_by_chunk[match.group(1)] = command.argv[ignore_index + 1 :]
    return targets_by_chunk


def test_coverage_shard_plan_module_fails_closed_when_loader_is_missing(
    monkeypatch,
) -> None:
    module = _load_module()
    monkeypatch.setattr(
        module.importlib.util, "spec_from_file_location", lambda *_args, **_kwargs: None
    )

    try:
        module._coverage_shard_plan_module()
    except RuntimeError as exc:
        assert "cannot load coverage shard planner" in str(exc)
    else:
        raise AssertionError(
            "_coverage_shard_plan_module should fail when the module spec is missing"
        )


def test_agi_gui_workflow_parity_matches_coverage_workflow_targets() -> None:
    module = _load_module()
    expected = {
        chunk: module._expand_repo_globs(paths)
        for chunk, paths in _coverage_workflow_agi_gui_targets().items()
    }
    actual = _parity_agi_gui_targets(module)

    assert set(actual) == set(expected)
    for chunk in sorted(expected):
        missing = sorted(set(expected[chunk]) - set(actual[chunk]))
        extra = sorted(set(actual[chunk]) - set(expected[chunk]))
        assert not missing and not extra, (
            f"workflow_parity agi-gui chunk {chunk!r} drifted from the coverage shard plan; "
            f"missing={missing}, extra={extra}"
        )


def test_agi_gui_test_chunks_select_real_notebook_dependency_profile() -> None:
    module = _load_module()
    chunks = [
        command
        for command in module._agi_gui_profile()
        if command.label.startswith("agi-gui coverage (") and "--extra" in command.argv
    ]
    assert len(chunks) == len(module._agi_gui_static_chunk_args())
    for command in chunks:
        assert {"ui", "viz", "notebook"} <= set(
            _option_values(command.argv, "--extra")
        ), (
            f"{command.label} executes source notebook widget tests and needs the notebook extra"
        )


def test_expand_repo_globs_preserves_unmatched_patterns() -> None:
    module = _load_module()

    expanded = module._expand_repo_globs(
        ["test/test_workflow_parity.py", "missing-ui-robot-*.py"]
    )

    assert "test/test_workflow_parity.py" in expanded
    assert "missing-ui-robot-*.py" in expanded


def test_ty_typing_profile_omits_missing_optional_stubs(
    monkeypatch, tmp_path: Path
) -> None:
    module = _load_module()
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)

    command = module._shared_core_ty_typing_profile()[0]

    assert command.label == "shared-core strict ty typing"
    assert "--error-on-warning" in command.argv
    assert "--warn" not in command.argv
    assert "stubs" not in _option_values(command.argv, "--extra-search-path")
    assert "stubs" not in command.argv


def test_profile_commands_cover_expected_coverage_and_docs_contracts() -> None:
    module = _load_module()
    args = SimpleNamespace(
        components=None, skills=None, app_path=None, worker_copy=None
    )

    profiles = module._profile_commands(args)
    agi_env = profiles["agi-env"][0]
    agi_core_combined = profiles["agi-core-combined"]
    agi_node = profiles["agi-node"][0]
    agi_cluster = profiles["agi-cluster"][0]
    agi_gui_commands = profiles["agi-gui"]
    agi_gui_chunk_count = len(module._agi_gui_static_chunk_args())
    agi_gui_chunks = agi_gui_commands[:agi_gui_chunk_count]
    agi_gui_combine = agi_gui_commands[-4]
    agi_gui_timing = agi_gui_commands[-3]
    agi_gui_xml = agi_gui_commands[-2]
    agi_gui_argv = [arg for command in agi_gui_commands for arg in command.argv]
    docs_commands = profiles["docs"]
    release_proof_docs = next(command for command in docs_commands if command.label == "release proof manifest check")
    diagram_wording_docs = next(command for command in docs_commands if command.label == "docs diagram wording check")
    docs = next(command for command in docs_commands if command.label == "docs sphinx build")
    badges = profiles["badges"]
    strict_typing = profiles["shared-core-typing"][0]
    descriptions = module._profile_descriptions()
    assert "temporary strict mypy release guard" in descriptions["shared-core-typing"]
    assert "forward shared-core strict ty" in descriptions["ty-typing"]
    dependency_policy = profiles["dependency-policy"][0]
    release_proof = profiles["release-proof"][0]
    security_adoption_commands = profiles["security-adoption"]
    supply_chain_adoption = security_adoption_commands[0]
    security_adoption = security_adoption_commands[1]
    shared_go_gate = security_adoption_commands[2]
    production_readiness = profiles["production-readiness"][0]
    cloud_emulators = profiles["cloud-emulators"]
    ui_robot_contract = profiles["ui-robot-contract"]
    ui_robot_coverage_contract = ui_robot_contract[0]
    ui_robot_action_contract = ui_robot_contract[1]
    ui_robot_canary = profiles["ui-robot-canary"][0]
    ui_frontend_smoke = profiles["ui-frontend-smoke"][0]
    ui_robot_matrix_commands = profiles["ui-robot-matrix"]
    ui_robot_matrix = {
        command.label.removeprefix("ui robot matrix (").removesuffix(")"): command
        for command in ui_robot_matrix_commands
        if command.label.startswith("ui robot matrix (")
    }
    ui_artifact_capture_robot = profiles["ui-artifact-capture-robot"][0]
    ui_history_robot = profiles["ui-history-robot"][0]
    ui_mobile_robot = profiles["ui-mobile-robot"][0]
    ui_release_evidence_robot = profiles["ui-release-evidence-robot"][0]
    ui_first_proof_robot = profiles["ui-first-proof-robot"][0]
    ui_keyboard_robot = profiles["ui-keyboard-robot"][0]
    ui_layout_robot = profiles["ui-layout-robot"][0]
    ui_accessibility_robot = profiles["ui-accessibility-robot"][0]
    ui_browser_error_robot = profiles["ui-browser-error-robot"][0]
    ui_above_fold_robot = profiles["ui-above-fold-robot"][0]
    ui_visual_baseline_robot = profiles["ui-visual-baseline-robot"]
    agi_web_visual = profiles["agi-web-visual"][0]
    agi_web_cross_browser = profiles["agi-web-cross-browser"]
    ui_trend_robot = profiles["ui-trend-robot"][0]
    ui_cross_browser_robot = profiles["ui-cross-browser-robot"]
    hf_install_robot = profiles["hf-install-robot"][0]
    hf_visual_smoke_robot = profiles["hf-visual-smoke-robot"][0]

    assert agi_env.timeout_seconds == 20 * 60
    assert agi_env.env["COVERAGE_FILE"] == ".coverage.agi-env"
    assert [arg for arg in agi_env.argv if arg == "--cov" or arg.startswith("--cov=")] == [
        "--cov"
    ]
    assert "--cov-config=.coveragerc.agi-env" in agi_env.argv
    assert "coverage-agi-env.xml" in " ".join(agi_env.argv)
    assert "./src/agilab/lib/agi-web" in _option_values(agi_env.argv, "--with-editable")
    assert not any("streamlit" in argument.lower() for argument in agi_env.argv)
    assert agi_env.argv[-1] == "src/agilab/core/agi-env/test"

    assert len(agi_core_combined) == 3
    combined_run = agi_core_combined[0]
    combined_node_xml = agi_core_combined[1]
    combined_cluster_xml = agi_core_combined[2]
    assert combined_run.timeout_seconds == 20 * 60
    assert "--rcfile=.coveragerc.agi-core" in combined_run.argv
    assert combined_run.argv[-2:] == [
        "src/agilab/core/test",
        "src/agilab/core/agi-cluster/test",
    ]
    assert "--import-mode=importlib" in combined_run.argv
    assert "--data-file=.coverage.agi-core-combined" in combined_run.argv
    assert "--source=agi_node,agi_cluster" in combined_run.argv
    assert _has_with_dependency(combined_run.argv, "pyarrow")
    assert _has_with_dependency(combined_node_xml.argv, "pyarrow")
    assert _has_with_dependency(combined_cluster_xml.argv, "pyarrow")
    assert "pytest" in combined_run.argv
    assert combined_node_xml.timeout_seconds == 5 * 60
    assert "--rcfile=.coveragerc.agi-core" in combined_node_xml.argv
    assert "--data-file=.coverage.agi-core-combined" in combined_node_xml.argv
    assert "-o" in combined_node_xml.argv
    assert "coverage-agi-node.xml" in combined_node_xml.argv
    assert "--include=*/agi_node/*" in combined_node_xml.argv
    assert combined_cluster_xml.timeout_seconds == 5 * 60
    assert "--rcfile=.coveragerc.agi-core" in combined_cluster_xml.argv
    assert "--data-file=.coverage.agi-core-combined" in combined_cluster_xml.argv
    assert "-o" in combined_cluster_xml.argv
    assert "coverage-agi-cluster.xml" in combined_cluster_xml.argv
    assert "--include=*/agi_cluster/*" in combined_cluster_xml.argv

    assert agi_node.timeout_seconds == 20 * 60
    assert agi_node.env["COVERAGE_FILE"] == ".coverage.agi-node"
    assert "--cov=agi_node" in agi_node.argv
    assert "--import-mode=importlib" in agi_node.argv
    assert "coverage-agi-node.xml" in " ".join(agi_node.argv)
    assert _has_with_dependency(agi_node.argv, "pyarrow")
    assert agi_node.argv[-1] == "src/agilab/core/test"

    assert agi_cluster.timeout_seconds == 20 * 60
    assert agi_cluster.env["COVERAGE_FILE"] == ".coverage.agi-cluster"
    assert "--cov=agi_cluster" in agi_cluster.argv
    assert "--import-mode=importlib" in agi_cluster.argv
    assert "coverage-agi-cluster.xml" in " ".join(agi_cluster.argv)
    assert _has_with_dependency(agi_cluster.argv, "pyarrow")
    assert agi_cluster.argv[-2:] == [
        "src/agilab/core/test",
        "src/agilab/core/agi-cluster/test",
    ]

    assert [command.label for command in agi_gui_commands] == [
        "agi-gui coverage (support)",
        "agi-gui coverage (pipeline)",
        "agi-gui coverage (robots)",
        "agi-gui coverage (pages-flow)",
        "agi-gui coverage (pages-rest)",
        "agi-gui coverage (views)",
        "agi-gui coverage (reports)",
        "agi-gui coverage (general)",
        "agi-gui coverage (demos)",
        "agi-gui coverage (builtin)",
        "agi-gui coverage combine",
        "agi-gui timing report",
        "agi-gui coverage xml",
        "GUI observed-core coverage xml",
    ]
    assert all(command.timeout_seconds == 8 * 60 for command in agi_gui_chunks)
    assert all(
        command.env["AGILAB_DISABLE_BACKGROUND_SERVICES"] == "1"
        for command in agi_gui_commands
    )
    standard_gui_commands = [
        command for command in agi_gui_commands if command.argv[0] == "uv"
    ]
    assert all(_has_extra(command.argv, "ui") for command in standard_gui_commands)
    assert all(_has_extra(command.argv, "viz") for command in standard_gui_commands)
    assert all(
        any(
            command.argv[i : i + 2] == ["--group", "test-ui"]
            for i in range(len(command.argv) - 1)
        )
        for command in standard_gui_commands
    )
    assert agi_gui_commands[0].remove_paths[:2] == [
        ".coverage.agi-gui",
        "coverage-agi-gui.xml",
    ]
    assert all("coverage" in command.argv for command in agi_gui_chunks)
    assert all("--append" not in command.argv for command in agi_gui_chunks)
    assert all("--parallel-mode" in command.argv for command in agi_gui_chunks)
    assert (
        "test-results/coverage-agi-gui-support.db.*" in agi_gui_commands[0].remove_paths
    )
    assert (
        "test-results/coverage-agi-gui-support.manifest.json"
        in agi_gui_commands[0].remove_paths
    )
    assert (
        "test-results/coverage-agi-gui-pipeline.db.*"
        in agi_gui_commands[1].remove_paths
    )
    assert (
        "test-results/coverage-agi-gui-pipeline.manifest.json"
        in agi_gui_commands[1].remove_paths
    )
    assert (
        "--data-file=test-results/coverage-agi-gui-support.db"
        in agi_gui_commands[0].argv
    )
    assert "coverage_db_paths" in " ".join(agi_gui_commands[0].argv)
    assert "test-results/coverage-agi-gui-support.manifest.json" in " ".join(
        agi_gui_commands[0].argv
    )
    agi_gui_combine_argv = " ".join(agi_gui_combine.argv)
    assert "'coverage', 'combine'" in agi_gui_combine_argv
    assert "--data-file=.coverage.agi-gui" in agi_gui_combine_argv
    assert "--keep" in agi_gui_combine_argv
    assert agi_gui_combine.env["COVERAGE_FILE"] == ".coverage.agi-gui"
    assert module.AGI_GUI_COVERAGE_MANIFEST_WAIT_SECONDS >= 90.0
    assert "Missing agi-gui coverage manifests" in agi_gui_combine_argv
    assert "coverage_db_paths" in agi_gui_combine_argv
    assert "range(120)" not in agi_gui_combine_argv
    assert "stat().st_size > 0" in agi_gui_combine_argv
    assert (
        "test-results/coverage-agi-gui-pipeline.manifest.json" in agi_gui_combine_argv
    )
    assert agi_gui_timing.timeout_seconds == 60
    assert "tools/coverage_timing_report.py" in agi_gui_timing.argv
    assert "test-results/junit-agi-gui-*.xml" in agi_gui_timing.argv
    assert "test-results/coverage-agi-gui-timing.md" in agi_gui_timing.argv
    assert "test-results/coverage-agi-gui-timing.json" in agi_gui_timing.argv
    assert "coverage-agi-gui.xml" in agi_gui_xml.argv
    assert "src/agilab/lib/agi-gui/test" in agi_gui_argv
    assert "test/test_about_agilab_helpers.py" in agi_gui_argv
    assert "test/test_app_template_registry.py" in agi_gui_argv
    assert "test/test_cluster_flight_validation.py" in agi_gui_argv
    assert "test/test_cluster_lan_discovery.py" in agi_gui_argv
    assert "test/test_dag_distributed_submitter.py" in agi_gui_argv
    assert "test/test_agilab_dev_shortcuts.py" in agi_gui_argv
    assert "test/test_env_footprint.py" in agi_gui_argv
    assert "test/test_ga_regression_selector.py" in agi_gui_argv
    assert "test/test_pipeline_mistral.py" in agi_gui_argv
    assert "test/test_pipeline_openai_compatible.py" in agi_gui_argv
    assert "test/test_notebook_colab_support.py" in agi_gui_argv
    assert "test/test_notebook_import_sample.py" in agi_gui_argv
    assert "test/test_pinned_expander.py" in agi_gui_argv
    assert "test/test_workflow_ui.py" in agi_gui_argv
    assert "test/test_agilab_web_robot.py" in agi_gui_argv
    assert "test/test_agilab_widget_robot_matrix.py" in agi_gui_argv
    assert "test/test_agilab_widget_robot.py" in agi_gui_argv
    assert "test/test_first_launch_robot.py" in agi_gui_argv
    assert "test/test_screenshot_manifest.py" in agi_gui_argv
    assert "test/test_ui_robot_coverage_contract.py" in agi_gui_argv
    assert "test/test_ui_robot_action_contract.py" in agi_gui_argv
    assert "test/test_ui_robot_failure_replay.py" in agi_gui_argv
    assert "test/test_ui_robot_canary.py" in agi_gui_argv
    assert "test/test_ui_robot_trend_report.py" in agi_gui_argv
    assert "test/test_ui_visual_baseline_report.py" in agi_gui_argv
    assert "test/test_ui_pages.py" in agi_gui_argv
    assert "--data-file=test-results/coverage-agi-gui-pages-flow.db" in agi_gui_argv
    assert "--data-file=test-results/coverage-agi-gui-pages-rest.db" in agi_gui_argv
    assert (
        "execute_page or experiment_page or pipeline_page_project_selectbox"
        in agi_gui_argv
    )
    assert (
        "not (execute_page or experiment_page or pipeline_page_project_selectbox)"
        in agi_gui_argv
    )
    assert "test/test_view*.py" not in agi_gui_argv
    assert "test/test_view_maps.py" in agi_gui_argv
    assert "test/test_ci_provider_artifacts.py" in agi_gui_argv
    assert "test/test_ci_artifact_harvest_report.py" in agi_gui_argv
    assert "test/test_*_workflow.py" not in agi_gui_argv
    assert release_proof_docs.label == "release proof manifest check"
    assert release_proof_docs.argv[-2:] == ["--check", "--compact"]
    assert diagram_wording_docs.label == "docs diagram wording check"
    assert diagram_wording_docs.argv[-1] == "tools/docs_diagram_wording_check.py"
    assert docs.argv[-2:] == ["docs/source", "docs/html"]
    assert _option_values(docs.argv, "--with-requirements") == ["docs/sphinx-build-requirements.txt"]
    docs_requirements = module.REPO_ROOT / "docs/sphinx-build-requirements.txt"
    assert "sphinx-rtd-theme>=3.1" in docs_requirements.read_text(encoding="utf-8").splitlines()
    assert docs.remove_paths == ["docs/html"]
    assert badges[-1].label == "badge drift guard"
    assert badges[-1].argv == ["git", "diff", "--exit-code", "--", "badges/"]
    assert strict_typing.argv[-1] == "tools/shared_core_strict_typing.py"
    assert dependency_policy.label == "dependency policy"
    assert dependency_policy.argv[-1] == "test/test_pyproject_dependency_hygiene.py"
    assert "addopts=" in dependency_policy.argv
    assert (
        release_proof.label
        == "fresh source clone first-proof plus notebook import/export proof"
    )
    assert release_proof.env["AGILAB_RUN_RELEASE_PROOF_SLOW"] == "1"
    assert release_proof.timeout_seconds == 15 * 60
    assert "-m" in release_proof.argv
    assert "release_proof" in release_proof.argv
    assert release_proof.argv[-1].endswith(
        "test_newcomer_first_proof_passes_from_fresh_source_clone"
    )
    assert [command.label for command in security_adoption_commands] == [
        "base supply-chain scan for shared go gate",
        "security adoption check",
        "shared-use go gate artifact",
    ]
    assert supply_chain_adoption.argv[-6:] == [
        "tools/profile_supply_chain_scan.py",
        "--profile",
        "base",
        "--output-dir",
        "test-results/supply-chain",
        "--run",
    ]
    assert supply_chain_adoption.ensure_dirs == ["test-results/supply-chain"]
    assert supply_chain_adoption.remove_paths == ["test-results/supply-chain/base"]
    assert security_adoption.argv[-7:] == [
        "tools/security_adoption_check.py",
        "--output",
        "test-results/security-check.json",
        "--pip-audit-json",
        "test-results/supply-chain/base/pip-audit.json",
        "--sbom-json",
        "test-results/supply-chain/base/sbom-cyclonedx.json",
    ]
    assert security_adoption.ensure_dirs == ["test-results"]
    assert security_adoption.remove_paths == ["test-results/security-check.json"]
    assert shared_go_gate.argv[-9:] == [
        "tools/shared_go_gate.py",
        "--security-check-json",
        "test-results/security-check.json",
        "--supply-chain-dir",
        "test-results/supply-chain",
        "--install-profile",
        "base",
        "--output",
        "test-results/shared_go_gate.json",
    ]
    assert shared_go_gate.ensure_dirs == ["test-results"]
    assert shared_go_gate.remove_paths == ["test-results/shared_go_gate.json"]
    assert production_readiness.label == "production readiness gate"
    assert production_readiness.argv[-5:] == [
        "tools/production_readiness_report.py",
        "--run-docs-profile",
        "--output",
        "test-results/production-readiness.json",
        "--compact",
    ]
    assert production_readiness.timeout_seconds == 5 * 60
    assert production_readiness.ensure_dirs == ["test-results"]
    assert production_readiness.remove_paths == [
        "test-results/production-readiness.json"
    ]
    assert [command.label for command in cloud_emulators] == [
        "cloud emulator connector evidence",
        "cloud emulator connector tests",
    ]
    assert cloud_emulators[0].argv[-2:] == [
        "tools/data_connector_cloud_emulator_report.py",
        "--compact",
    ]
    assert (
        cloud_emulators[1].argv[-1]
        == "test/test_data_connector_cloud_emulator_report.py"
    )
    assert [command.label for command in ui_robot_contract] == [
        "ui robot coverage contract",
        "ui robot action contract",
    ]
    assert ui_robot_coverage_contract.timeout_seconds == 2 * 60
    assert ui_robot_coverage_contract.argv[-2:] == [
        "tools/ui_robot_coverage_contract.py",
        "--json",
    ]
    assert ui_robot_action_contract.timeout_seconds == 2 * 60
    assert ui_robot_action_contract.argv[-2:] == [
        "tools/ui_robot_action_contract.py",
        "--json",
    ]
    assert ui_robot_canary.label == "ui robot fault-injection canary"
    assert ui_robot_canary.timeout_seconds == 5 * 60
    assert "tools/ui_robot_canary.py" in ui_robot_canary.argv
    assert "test-results/ui-robot-canary.json" in ui_robot_canary.argv
    assert _has_with_dependency(ui_robot_canary.argv, "playwright")
    assert _has_with_dependency(ui_robot_canary.argv, "pillow")
    assert ui_frontend_smoke.label == "ui frontend smoke robot"
    assert ui_frontend_smoke.timeout_seconds == 5 * 60
    assert ui_frontend_smoke.remove_paths == ["screenshots/ui-frontend-smoke"]
    assert "tools/agilab_web_robot.py" in ui_frontend_smoke.argv
    assert "--frontend-smoke-only" in ui_frontend_smoke.argv
    assert "--dev-scope-before-smoke" in ui_frontend_smoke.argv
    assert "--timeout" in ui_frontend_smoke.argv
    assert "--target-seconds" in ui_frontend_smoke.argv
    assert "45" in ui_frontend_smoke.argv
    assert "screenshots/ui-frontend-smoke" in ui_frontend_smoke.argv
    assert _has_extra(ui_frontend_smoke.argv, "ui")
    assert _has_with_dependency(ui_frontend_smoke.argv, "playwright")
    matrix_plan = _ui_robot_matrix_plan()
    expected_matrix_rows = {
        str(row["shard"]): row for row in matrix_plan["matrix"]["include"]
    }
    assert set(ui_robot_matrix) == set(expected_matrix_rows)
    for shard, command in ui_robot_matrix.items():
        expected_row = expected_matrix_rows[shard]
        assert command.label == f"ui robot matrix ({shard})"
        assert command.timeout_seconds == 50 * 60
        assert command.remove_paths == [
            f"test-results/ui-robot-matrix/{shard}",
            f"screenshots/ui-robot-matrix/{shard}",
        ]
        assert "tools/agilab_widget_robot_matrix.py" in command.argv
        assert set(str(expected_row["scenarios"]).split()) == set(
            _option_values(command.argv, "--scenario")
        )
        assert _option_values(command.argv, "--apps") == [expected_row["apps"]]
        assert "--quiet-progress" not in command.argv
        assert "--json" in command.argv
        assert "--no-result-cache" in command.argv
        assert command.argv[command.argv.index("--scenario-timeout") + 1] == "900"
        assert "--fail-fast" in command.argv
        assert "--screenshot-dir" in command.argv
        assert f"screenshots/ui-robot-matrix/{shard}" in command.argv
        assert f"test-results/ui-robot-matrix/{shard}/failure-bundles" in command.argv
        assert "--retry-failed-with-artifacts" in command.argv
        assert (
            f"test-results/ui-robot-matrix/{shard}/failure-artifacts/traces"
            in command.argv
        )
        assert "--retry-har-dir" not in command.argv
        assert "--retry-video-dir" not in command.argv
        assert command.argv[command.argv.index("--failure-retry-timeout") + 1] == "300"
        assert _has_with_dependency(command.argv, "playwright")
        assert _has_extra(command.argv, "ai")
    assert ui_artifact_capture_robot.label == "ui artifact capture robot"
    assert ui_artifact_capture_robot.timeout_seconds == 15 * 60
    assert "isolated-project-page" in ui_artifact_capture_robot.argv
    assert "flight_telemetry_project" in ui_artifact_capture_robot.argv
    assert "--trace-dir" in ui_artifact_capture_robot.argv
    assert (
        "test-results/ui-artifact-capture-robot/traces"
        in ui_artifact_capture_robot.argv
    )
    assert "--har-dir" in ui_artifact_capture_robot.argv
    assert (
        "test-results/ui-artifact-capture-robot/har" in ui_artifact_capture_robot.argv
    )
    assert "--video-dir" in ui_artifact_capture_robot.argv
    assert (
        "test-results/ui-artifact-capture-robot/video" in ui_artifact_capture_robot.argv
    )
    assert ui_artifact_capture_robot.remove_paths == [
        "test-results/ui-artifact-capture-robot",
        "screenshots/ui-artifact-capture-robot",
    ]
    assert _has_with_dependency(ui_artifact_capture_robot.argv, "playwright")
    assert ui_history_robot.label == "ui browser history robot"
    assert ui_history_robot.timeout_seconds == 30 * 60
    assert ui_history_robot.remove_paths == [
        "test-results/ui-history-robot",
        "screenshots/ui-history-robot",
    ]
    assert "tools/agilab_widget_robot_matrix.py" in ui_history_robot.argv
    assert "isolated-browser-history" in ui_history_robot.argv
    assert "screenshots/ui-history-robot" in ui_history_robot.argv
    assert "test-results/ui-history-robot/failure-bundles" in ui_history_robot.argv
    assert _has_with_dependency(ui_history_robot.argv, "playwright")
    assert ui_mobile_robot.label == "ui mobile viewport robot"
    assert ui_mobile_robot.timeout_seconds == 30 * 60
    assert ui_mobile_robot.remove_paths == [
        "test-results/ui-mobile-robot",
        "screenshots/ui-mobile-robot",
    ]
    assert "isolated-mobile-core-pages" in ui_mobile_robot.argv
    assert "screenshots/ui-mobile-robot" in ui_mobile_robot.argv
    assert "test-results/ui-mobile-robot/failure-bundles" in ui_mobile_robot.argv
    assert _has_with_dependency(ui_mobile_robot.argv, "playwright")
    assert ui_release_evidence_robot.label == "ui release evidence robot"
    assert ui_release_evidence_robot.timeout_seconds == 45 * 60
    assert ui_release_evidence_robot.remove_paths == [
        "test-results/ui-release-evidence-robot",
        "screenshots/ui-release-evidence-robot",
    ]
    assert "isolated-release-evidence" in ui_release_evidence_robot.argv
    assert "isolated-fresh-session-core-pages" in ui_release_evidence_robot.argv
    assert "--no-result-cache" in ui_release_evidence_robot.argv
    assert "screenshots/ui-release-evidence-robot" in ui_release_evidence_robot.argv
    assert (
        "test-results/ui-release-evidence-robot/failure-bundles"
        in ui_release_evidence_robot.argv
    )
    assert _has_with_dependency(ui_release_evidence_robot.argv, "playwright")
    assert ui_first_proof_robot.label == "ui first-proof golden path robot"
    assert ui_first_proof_robot.timeout_seconds == 45 * 60
    assert ui_first_proof_robot.remove_paths == [
        "test-results/ui-first-proof-robot",
        "screenshots/ui-first-proof-robot",
    ]
    assert "current-home-first-proof-golden-path" in ui_first_proof_robot.argv
    assert "flight_telemetry_project" in ui_first_proof_robot.argv
    assert "screenshots/ui-first-proof-robot" in ui_first_proof_robot.argv
    assert (
        "test-results/ui-first-proof-robot/failure-bundles" in ui_first_proof_robot.argv
    )
    assert _has_with_dependency(ui_first_proof_robot.argv, "playwright")
    assert ui_keyboard_robot.label == "ui keyboard focus robot"
    assert ui_keyboard_robot.timeout_seconds == 30 * 60
    assert ui_keyboard_robot.remove_paths == [
        "test-results/ui-keyboard-robot",
        "screenshots/ui-keyboard-robot",
    ]
    assert "isolated-keyboard-focus-core-pages" in ui_keyboard_robot.argv
    assert "test-results/ui-keyboard-robot/failure-bundles" in ui_keyboard_robot.argv
    assert _has_with_dependency(ui_keyboard_robot.argv, "playwright")
    assert ui_layout_robot.label == "ui layout integrity robot"
    assert ui_layout_robot.timeout_seconds == 45 * 60
    assert ui_layout_robot.remove_paths == [
        "test-results/ui-layout-robot",
        "screenshots/ui-layout-robot",
    ]
    assert "isolated-layout-integrity-desktop" in ui_layout_robot.argv
    assert "isolated-layout-integrity-mobile" in ui_layout_robot.argv
    assert "test-results/ui-layout-robot/failure-bundles" in ui_layout_robot.argv
    assert _has_with_dependency(ui_layout_robot.argv, "playwright")
    assert ui_accessibility_robot.label == "ui accessibility semantics robot"
    assert ui_accessibility_robot.timeout_seconds == 30 * 60
    assert ui_accessibility_robot.remove_paths == [
        "test-results/ui-accessibility-robot",
        "screenshots/ui-accessibility-robot",
    ]
    assert "isolated-accessibility-core-pages" in ui_accessibility_robot.argv
    assert (
        "test-results/ui-accessibility-robot/failure-bundles"
        in ui_accessibility_robot.argv
    )
    assert _has_with_dependency(ui_accessibility_robot.argv, "playwright")
    assert ui_browser_error_robot.label == "ui browser error robot"
    assert ui_browser_error_robot.timeout_seconds == 30 * 60
    assert ui_browser_error_robot.remove_paths == [
        "test-results/ui-browser-error-robot",
        "screenshots/ui-browser-error-robot",
    ]
    assert "isolated-browser-error-core-pages" in ui_browser_error_robot.argv
    assert (
        "test-results/ui-browser-error-robot/failure-bundles"
        in ui_browser_error_robot.argv
    )
    assert _has_with_dependency(ui_browser_error_robot.argv, "playwright")
    assert ui_above_fold_robot.label == "ui above-fold primary targets robot"
    assert ui_above_fold_robot.timeout_seconds == 30 * 60
    assert ui_above_fold_robot.remove_paths == [
        "test-results/ui-above-fold-robot",
        "screenshots/ui-above-fold-robot",
    ]
    assert "isolated-above-fold-core-pages" in ui_above_fold_robot.argv
    assert (
        "test-results/ui-above-fold-robot/failure-bundles" in ui_above_fold_robot.argv
    )
    assert _has_with_dependency(ui_above_fold_robot.argv, "playwright")
    assert [command.label for command in ui_visual_baseline_robot] == [
        "ui visual baseline screenshot capture",
        "ui visual baseline report",
    ]
    assert ui_visual_baseline_robot[0].remove_paths == [
        "test-results/ui-visual-baseline-robot",
        "screenshots/ui-visual-baseline-robot",
    ]
    assert "isolated-visual-baseline-core-pages" in ui_visual_baseline_robot[0].argv
    assert "flight_telemetry_project" in ui_visual_baseline_robot[0].argv
    assert (
        "screenshots/ui-visual-baseline-robot/current"
        in ui_visual_baseline_robot[0].argv
    )
    assert "tools/ui_visual_baseline_report.py" in ui_visual_baseline_robot[1].argv
    assert "--advisory" in ui_visual_baseline_robot[1].argv
    assert _has_with_dependency(ui_visual_baseline_robot[0].argv, "playwright")
    assert _has_with_dependency(ui_visual_baseline_robot[1].argv, "pillow")
    assert agi_web_visual.label == "agi-web WebGL visual regression"
    assert "tools/agi_web_visual_regression.py" in agi_web_visual.argv
    assert agi_web_visual.argv[agi_web_visual.argv.index("--browser") + 1] == "chromium"
    assert "screenshots/agi-web-visual-regression" in agi_web_visual.argv
    assert "docs/source/_static/agi-web-visual-baseline" in agi_web_visual.argv
    assert (
        agi_web_visual.argv[agi_web_visual.argv.index("--max-render-ms") + 1] == "2500"
    )
    assert (
        agi_web_visual.argv[agi_web_visual.argv.index("--max-diff-ratio") + 1] == "0.08"
    )
    assert _has_with_dependency(agi_web_visual.argv, "playwright")
    assert _has_with_dependency(agi_web_visual.argv, "pillow")
    assert [command.label for command in agi_web_cross_browser] == [
        "agi-web cross-browser playwright browsers",
        "agi-web cross-browser visual smoke",
    ]
    assert agi_web_cross_browser[0].remove_paths == [
        "test-results/agi-web-cross-browser",
        "screenshots/agi-web-cross-browser",
    ]
    assert agi_web_cross_browser[0].argv[-4:] == [
        "install",
        "chromium",
        "firefox",
        "webkit",
    ]
    assert (
        agi_web_cross_browser[1].argv[
            agi_web_cross_browser[1].argv.index("--browser") + 1
        ]
        == "all"
    )
    assert "--allow-canvas-fallback" in agi_web_cross_browser[1].argv
    assert (
        agi_web_cross_browser[1].argv[
            agi_web_cross_browser[1].argv.index("--max-render-ms") + 1
        ]
        == "4000"
    )
    assert all(
        _has_with_dependency(command.argv, "playwright")
        for command in agi_web_cross_browser
    )
    assert _has_with_dependency(agi_web_cross_browser[1].argv, "pillow")
    assert ui_trend_robot.label == "ui robot trend report"
    assert "tools/ui_robot_trend_report.py" in ui_trend_robot.argv
    assert "test-results/ui-robot-trend-report.json" in ui_trend_robot.argv
    assert "--max-total-seconds" in ui_trend_robot.argv
    assert "--max-mean-page-seconds" in ui_trend_robot.argv
    assert [command.label for command in ui_cross_browser_robot] == [
        "ui cross-browser playwright browsers",
        "ui cross-browser robot (firefox)",
        "ui cross-browser robot (webkit)",
    ]
    assert ui_cross_browser_robot[0].remove_paths == [
        "test-results/ui-cross-browser-robot",
        "screenshots/ui-cross-browser-robot",
    ]
    assert ui_cross_browser_robot[0].argv[-4:] == [
        "playwright",
        "install",
        "firefox",
        "webkit",
    ]
    assert "isolated-cross-browser-core-pages" in ui_cross_browser_robot[1].argv
    assert (
        ui_cross_browser_robot[1].argv[
            ui_cross_browser_robot[1].argv.index("--browser") + 1
        ]
        == "firefox"
    )
    assert "isolated-cross-browser-core-pages" in ui_cross_browser_robot[2].argv
    assert (
        ui_cross_browser_robot[2].argv[
            ui_cross_browser_robot[2].argv.index("--browser") + 1
        ]
        == "webkit"
    )
    assert all(
        _has_with_dependency(command.argv, "playwright")
        for command in ui_cross_browser_robot
    )
    assert hf_install_robot.label == "hf first-proof install robot"
    assert hf_install_robot.timeout_seconds == 25 * 60
    assert hf_install_robot.remove_paths == [
        "test-results/hf-install-robot",
        "screenshots/hf-install-robot",
    ]
    assert "tools/agilab_widget_robot_matrix.py" in hf_install_robot.argv
    assert "hf-first-proof-install" in hf_install_robot.argv
    assert (
        "flight_telemetry_project,pytorch_playground_project,weather_forecast_project"
        in hf_install_robot.argv
    )
    assert "https://huggingface.co/spaces/jpmorard/agilab" in hf_install_robot.argv
    assert "--active-app" not in hf_install_robot.argv
    assert "screenshots/hf-install-robot" in hf_install_robot.argv
    assert "test-results/hf-install-robot/failure-bundles" in hf_install_robot.argv
    assert _has_with_dependency(hf_install_robot.argv, "playwright")
    assert hf_visual_smoke_robot.label == "hf first-proof visual smoke robot"
    assert hf_visual_smoke_robot.timeout_seconds == 25 * 60
    assert hf_visual_smoke_robot.remove_paths == [
        "test-results/hf-visual-smoke-robot",
        "screenshots/hf-visual-smoke-robot",
    ]
    assert "hf-first-proof-visual-smoke" in hf_visual_smoke_robot.argv
    assert "hf-first-proof-app-pages-visual-smoke" in hf_visual_smoke_robot.argv
    assert "hf-first-proof-view-maps-visual-smoke" in hf_visual_smoke_robot.argv
    assert hf_visual_smoke_robot.argv.count("--scenario") == 3
    assert (
        "flight_telemetry_project,pytorch_playground_project,weather_forecast_project"
        in hf_visual_smoke_robot.argv
    )
    assert "https://huggingface.co/spaces/jpmorard/agilab" in hf_visual_smoke_robot.argv
    assert "--active-app" not in hf_visual_smoke_robot.argv
    assert "screenshots/hf-visual-smoke-robot" in hf_visual_smoke_robot.argv
    assert _has_with_dependency(hf_visual_smoke_robot.argv, "playwright")


def _complete_specialized_test_manifests(test_results: Path) -> None:
    for chunk in ("general", "demos", "builtin"):
        manifest_path = test_results / f"coverage-agi-gui-{chunk}.manifest.json"
        manifest = json.loads(manifest_path.read_text())
        junit_path = test_results / f"junit-agi-gui-{chunk}-tests.xml"
        junit_path.write_text("<testsuite tests='1'/>")
        junit_paths = [junit_path.as_posix()]
        if chunk == "demos":
            telemetry = test_results / "junit-agi-gui-demos-telemetry.xml"
            telemetry.write_text("<testsuite tests='1'/>")
            junit_paths.append(telemetry.as_posix())
        expected_steps = {"general": 2, "demos": 4, "builtin": 1}[chunk]
        manifest.update(
            junit_paths=junit_paths,
            expected_steps=expected_steps,
            completed_steps=[{"returncode": 0}] * expected_steps,
        )
        manifest_path.write_text(json.dumps(manifest))


def test_agi_gui_profile_covers_actual_workflow_matrix_and_specialized_lanes() -> None:
    module = _load_module()
    matrix_chunks = [*_coverage_workflow_agi_gui_targets(), "general", "demos", "builtin"]
    planned_chunks = [
        match.group(1)
        for command in module._agi_gui_profile()
        if (match := re.fullmatch(r"agi-gui coverage \(([a-z-]+)\)", command.label))
    ]
    assert planned_chunks == matrix_chunks
    assert len(matrix_chunks) == 10
    assert set(module.AGI_GUI_COVERAGE_CHUNKS) == set(matrix_chunks)
    general_steps = module._agi_gui_specialized_coverage_steps("general")
    assert len(general_steps) == 2
    prepare, prepare_timeout = general_steps[0]
    assert prepare_timeout == 300
    assert _has_with_dependency(prepare, "playwright")
    assert "--no-project" not in prepare
    assert "test-ui" in _option_values(prepare, "--group")
    assert prepare[-4:] == ["-m", "playwright", "install", "chromium"]
    general, timeout = general_steps[1]
    assert timeout == 25 * 60
    assert _has_with_dependency(general, "playwright")
    assert "--unclassified" in general
    assert _has_with_dependency(general, "tiktoken==0.14.0")
    assert {"ui", "viz", "notebook", "observability"} <= set(
        _option_values(general, "--extra")
    )
    assert "observability" in _option_values(
        module._root_tests_profile()[-1].argv, "--extra"
    )
    root_profile = module._root_tests_profile()
    assert root_profile[0].label == "root native browser prerequisite"
    assert root_profile[0].argv[-4:] == ["-m", "playwright", "install", "chromium"]
    assert _has_with_dependency(root_profile[-1].argv, "playwright")
    builtin_steps = module._agi_gui_specialized_coverage_steps("builtin")
    assert len(builtin_steps) == 1
    assert builtin_steps[0][1] == 16 * 60
    assert "tools/builtin_app_tests.py" in builtin_steps[0][0]
    assert "--keep-going" in builtin_steps[0][0]
    demos_steps = module._agi_gui_specialized_coverage_steps("demos")
    assert [timeout for _, timeout in demos_steps] == [300, 300, 960, 180]
    prepare, locked_tools, demos, telemetry = [argv for argv, _ in demos_steps]
    assert _option_values(prepare, "--python") == ["3.14t"]
    assert {"--copies", "--without-pip"} <= set(prepare)
    assert {"--require-hashes", "--no-build"} <= set(locked_tools)
    assert ".github/requirements/ci-free-threaded-coverage.txt" in locked_tools
    assert _option_values(demos, "--python") == ["3.13"]
    assert (
        "--demos" in demos and "--coverage-config=.coveragerc.demo-resources" in demos
    )
    expected_requirements = sorted(
        path.with_name("requirements.txt").relative_to(module.REPO_ROOT).as_posix()
        for path in module.REPO_ROOT.glob("src/agilab/demos/resources/*/tests.py")
    )
    assert _option_values(demos, "--with-requirements") == expected_requirements
    assert _option_values(telemetry, "--python") == ["3.12"]
    for pin in (
        "featuretools==1.31.0",
        "pandas==2.3.3",
        "woodwork==0.31.0",
        "setuptools==80.9.0",
        "coverage==7.16.1",
    ):
        assert _has_with_dependency(telemetry, pin)
    assert "--noconftest" in telemetry
    assert "--junitxml=test-results/junit-agi-gui-demos-telemetry.xml" in telemetry
    for label in ("general", "demos", "builtin"):
        command = module._agi_gui_specialized_coverage_chunk(label)
        assert command.env["AGILAB_DISABLE_BACKGROUND_SERVICES"] == "1"
    demos_code = module._agi_gui_specialized_coverage_chunk("demos").argv[-1]
    assert "TemporaryDirectory" in demos_code
    assert "AGILAB_FREE_THREADING_PYTHON" in demos_code


@pytest.mark.parametrize(
    ("os_name", "python_parts"),
    [("nt", ("Scripts", "python.exe")), ("posix", ("bin", "python"))],
    ids=["windows-layout", "posix-layout"],
)
def test_agi_gui_demos_runner_uses_platform_venv_python(
    tmp_path: Path, monkeypatch, os_name: str, python_parts: tuple[str, str]
) -> None:
    module = _load_module()
    command = module._agi_gui_specialized_coverage_chunk("demos")
    test_results = tmp_path / "test-results"
    test_results.mkdir()
    calls = []
    temporary_paths = []
    created_python = None

    def temporary_directory(**kwargs):
        directory = tempfile.TemporaryDirectory(dir=tmp_path, **kwargs)
        temporary_paths.append(Path(directory.name))
        return directory

    def run(argv, *, env, timeout, check):
        nonlocal created_python
        assert timeout > 0 and check is False
        calls.append((list(argv), env.copy()))
        if "venv" in argv:
            created_python = Path(argv[-1]).joinpath(*python_parts)
            created_python.parent.mkdir(parents=True)
            created_python.touch()
        elif argv[:3] == ["uv", "pip", "sync"]:
            python = Path(argv[argv.index("--python") + 1])
            return SimpleNamespace(returncode=0 if python.is_file() else 2)
        else:
            python = Path(env["AGILAB_FREE_THREADING_PYTHON"])
            if not python.is_file():
                return SimpleNamespace(returncode=2)
            if "--demos" in argv:
                (test_results / "coverage-agi-gui-demos.db.fixture").write_text(
                    "coverage fixture"
                )
                (test_results / "junit-agi-gui-demos-tests.xml").write_text(
                    "<testsuite tests='1'/>"
                )
            elif "test/test_telemetry_feature_evidence.py" in argv:
                (test_results / "junit-agi-gui-demos-telemetry.xml").write_text(
                    "<testsuite tests='1'/>"
                )
            else:
                raise AssertionError(f"unexpected demos command: {argv}")
        return SimpleNamespace(returncode=0)

    monkeypatch.chdir(tmp_path)
    # Simulate the platform lookup and child processes without changing host pathlib.
    with monkeypatch.context() as patch:
        patch.setitem(sys.modules, "os", SimpleNamespace(name=os_name, environ={}))
        patch.setitem(
            sys.modules,
            "subprocess",
            SimpleNamespace(run=run, TimeoutExpired=subprocess.TimeoutExpired),
        )
        patch.setitem(
            sys.modules,
            "tempfile",
            SimpleNamespace(TemporaryDirectory=temporary_directory),
        )
        with pytest.raises(SystemExit) as exc:
            exec(command.argv[-1], {})

    assert exc.value.code == 0
    assert created_python is not None
    assert len(calls) == 4
    sync_argv = calls[1][0]
    assert sync_argv[sync_argv.index("--python") + 1] == str(created_python)
    assert all(
        env["AGILAB_FREE_THREADING_PYTHON"] == str(created_python)
        for _, env in calls
    )
    manifest = json.loads(
        (test_results / "coverage-agi-gui-demos.manifest.json").read_text()
    )
    assert manifest["returncode"] == 0
    assert manifest["expected_steps"] == len(manifest["completed_steps"]) == 4
    assert all(step["returncode"] == 0 for step in manifest["completed_steps"])
    assert all(not path.exists() for path in temporary_paths)


def test_agi_gui_combine_rejects_missing_specialized_lanes(
    tmp_path, monkeypatch, capsys
) -> None:
    module = _load_module()
    monkeypatch.setattr(module, "AGI_GUI_COVERAGE_MANIFEST_WAIT_SECONDS", 0.0)
    test_results = tmp_path / "test-results"
    test_results.mkdir()
    for chunk in module._agi_gui_static_chunk_args():
        db = test_results / f"coverage-agi-gui-{chunk}.db.fragment"
        db.write_text("fragment")
        (test_results / f"junit-agi-gui-{chunk}.xml").write_text("<testsuite/>")
        (test_results / f"coverage-agi-gui-{chunk}.manifest.json").write_text(
            json.dumps(
                {
                    "schema": module.AGI_GUI_COVERAGE_MANIFEST_SCHEMA,
                    "chunk": chunk,
                    "returncode": 0,
                    "data_file": db.as_posix().removesuffix(".fragment"),
                    "coverage_db_paths": [db.as_posix()],
                }
            )
        )
    monkeypatch.chdir(tmp_path)

    def unexpected_combine(*_args, **_kwargs):
        raise AssertionError("partial GUI data must never reach coverage combine")

    monkeypatch.setitem(
        sys.modules, "subprocess", SimpleNamespace(run=unexpected_combine)
    )
    try:
        exec(module._agi_gui_coverage_combine_code(), {})
    except SystemExit as exc:
        assert exc.code == 1
    else:
        raise AssertionError("missing specialized lanes were accepted")
    output = capsys.readouterr().out
    for chunk in ("general", "demos", "builtin"):
        assert f"coverage-agi-gui-{chunk}.manifest.json" in output


def test_agi_gui_combine_rejects_failing_specialized_report(
    tmp_path, monkeypatch, capsys
) -> None:
    module = _load_module()
    monkeypatch.setattr(module, "AGI_GUI_COVERAGE_MANIFEST_WAIT_SECONDS", 0.0)
    test_results = tmp_path / "test-results"
    test_results.mkdir()
    for chunk in module.AGI_GUI_COVERAGE_CHUNKS:
        db = test_results / f"coverage-agi-gui-{chunk}.db.fragment"
        db.write_text("fragment")
        (test_results / f"coverage-agi-gui-{chunk}.manifest.json").write_text(
            json.dumps(
                {
                    "schema": module.AGI_GUI_COVERAGE_MANIFEST_SCHEMA,
                    "chunk": chunk,
                    "returncode": 0,
                    "data_file": db.as_posix().removesuffix(".fragment"),
                    "coverage_db_paths": [db.as_posix()],
                }
            )
        )
    _complete_specialized_test_manifests(test_results)
    (test_results / "junit-agi-gui-demos-telemetry.xml").write_text(
        "<testsuite failures='1'/>"
    )
    monkeypatch.chdir(tmp_path)

    def unexpected_combine(*_args, **_kwargs):
        raise AssertionError("failing telemetry must never reach coverage combine")

    monkeypatch.setitem(
        sys.modules, "subprocess", SimpleNamespace(run=unexpected_combine)
    )
    try:
        exec(module._agi_gui_coverage_combine_code(), {})
    except SystemExit as exc:
        assert exc.code == 1
    else:
        raise AssertionError("failing telemetry was accepted")
    assert "demos: missing or failing JUnit" in capsys.readouterr().out


@pytest.mark.parametrize("bad_step", ["missing", "failed"])
def test_agi_gui_combine_rejects_incomplete_general_steps(
    tmp_path, monkeypatch, capsys, bad_step
) -> None:
    module = _load_module()
    monkeypatch.setattr(module, "AGI_GUI_COVERAGE_MANIFEST_WAIT_SECONDS", 0.0)
    test_results = tmp_path / "test-results"
    test_results.mkdir()
    for chunk in module.AGI_GUI_COVERAGE_CHUNKS:
        db = test_results / f"coverage-agi-gui-{chunk}.db.fragment"
        db.write_text("fragment")
        (test_results / f"coverage-agi-gui-{chunk}.manifest.json").write_text(
            json.dumps(
                {
                    "schema": module.AGI_GUI_COVERAGE_MANIFEST_SCHEMA,
                    "chunk": chunk,
                    "returncode": 0,
                    "data_file": db.as_posix().removesuffix(".fragment"),
                    "coverage_db_paths": [db.as_posix()],
                }
            )
        )
    _complete_specialized_test_manifests(test_results)
    path = test_results / "coverage-agi-gui-general.manifest.json"
    manifest = json.loads(path.read_text())
    if bad_step == "missing":
        manifest["completed_steps"].pop()
    else:
        manifest["completed_steps"][0]["returncode"] = 1
    path.write_text(json.dumps(manifest))
    monkeypatch.chdir(tmp_path)

    def unexpected_combine(*_args, **_kwargs):
        raise AssertionError("incomplete general evidence must never reach coverage combine")

    monkeypatch.setitem(
        sys.modules, "subprocess", SimpleNamespace(run=unexpected_combine)
    )
    try:
        exec(module._agi_gui_coverage_combine_code(), {})
    except SystemExit as exc:
        assert exc.code == 1
    else:
        raise AssertionError("incomplete general evidence was accepted")
    assert "general: incomplete specialized steps" in capsys.readouterr().out


def test_agi_gui_coverage_chunk_wrapper_writes_manifest(tmp_path) -> None:
    module = _load_module()
    data_file = tmp_path / "coverage-agi-gui-demo.db"
    db_fragment = Path(f"{data_file}.worker")
    junit_path = tmp_path / "junit-agi-gui-demo.xml"
    manifest_path = tmp_path / "coverage-agi-gui-demo.manifest.json"
    chunk_code = module._agi_gui_coverage_chunk_code(
        "demo",
        data_file.as_posix(),
        junit_path.as_posix(),
        manifest_path.as_posix(),
    )
    inner_code = (
        "from pathlib import Path\n"
        f"Path({db_fragment.as_posix()!r}).write_text('coverage fragment', encoding='utf-8')\n"
        f"Path({junit_path.as_posix()!r}).write_text('<testsuite/>', encoding='utf-8')\n"
    )

    completed = subprocess.run(
        [sys.executable, "-c", chunk_code, "-c", inner_code],
        check=False,
        cwd=tmp_path,
    )

    assert completed.returncode == 0
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["schema"] == module.AGI_GUI_COVERAGE_MANIFEST_SCHEMA
    assert manifest["chunk"] == "demo"
    assert manifest["returncode"] == 0
    assert manifest["data_file"] == data_file.as_posix()
    assert manifest["junit_path"] == junit_path.as_posix()
    assert manifest["coverage_db_paths"] == [db_fragment.as_posix()]


def test_agi_gui_coverage_combine_recovers_missing_success_manifest(
    tmp_path, monkeypatch
) -> None:
    module = _load_module()
    monkeypatch.setattr(module, "AGI_GUI_COVERAGE_MANIFEST_WAIT_SECONDS", 0.0)
    test_results = tmp_path / "test-results"
    test_results.mkdir()
    recovered_chunk = "pipeline"
    combined_commands: list[list[str]] = []

    for chunk in module.AGI_GUI_COVERAGE_CHUNKS:
        db_fragment = test_results / f"coverage-agi-gui-{chunk}.db.fragment"
        db_fragment.write_text("coverage-db\n", encoding="utf-8")
        (test_results / f"junit-agi-gui-{chunk}.xml").write_text(
            "<testsuite/>\n", encoding="utf-8"
        )
        if chunk == recovered_chunk:
            continue
        (test_results / f"coverage-agi-gui-{chunk}.manifest.json").write_text(
            json.dumps(
                {
                    "schema": module.AGI_GUI_COVERAGE_MANIFEST_SCHEMA,
                    "chunk": chunk,
                    "returncode": 0,
                    "data_file": f"test-results/coverage-agi-gui-{chunk}.db",
                    "junit_path": f"test-results/junit-agi-gui-{chunk}.xml",
                    "coverage_db_paths": [
                        f"test-results/coverage-agi-gui-{chunk}.db.fragment"
                    ],
                }
            ),
            encoding="utf-8",
        )

    _complete_specialized_test_manifests(test_results)

    def fake_run(cmd, check=False):
        combined_commands.append(list(cmd))
        return SimpleNamespace(returncode=0)

    monkeypatch.chdir(tmp_path)
    monkeypatch.setitem(sys.modules, "subprocess", SimpleNamespace(run=fake_run))

    try:
        exec(module._agi_gui_coverage_combine_code(), {})
    except SystemExit as exc:
        assert exc.code == 0

    assert combined_commands
    combine_args = combined_commands[0]
    assert "--data-file=.coverage.agi-gui" in combine_args
    assert any(
        "coverage-agi-gui-combine-inputs" in arg
        and "coverage-agi-gui-pipeline.db.fragment" in arg
        for arg in combine_args
    )


def test_agi_gui_coverage_combine_deduplicates_parallel_base_paths(
    tmp_path, monkeypatch
) -> None:
    module = _load_module()
    monkeypatch.setattr(module, "AGI_GUI_COVERAGE_MANIFEST_WAIT_SECONDS", 0.0)
    test_results = tmp_path / "test-results"
    test_results.mkdir()
    combined_commands: list[list[str]] = []

    for chunk in module.AGI_GUI_COVERAGE_CHUNKS:
        base_db = test_results / f"coverage-agi-gui-{chunk}.db"
        worker_db = test_results / f"{base_db.name}.worker"
        base_db.write_text("coverage-base\n", encoding="utf-8")
        worker_db.write_text("coverage-worker\n", encoding="utf-8")
        (test_results / f"coverage-agi-gui-{chunk}.manifest.json").write_text(
            json.dumps(
                {
                    "schema": module.AGI_GUI_COVERAGE_MANIFEST_SCHEMA,
                    "chunk": chunk,
                    "returncode": 0,
                    "data_file": f"test-results/coverage-agi-gui-{chunk}.db",
                    "junit_path": f"test-results/junit-agi-gui-{chunk}.xml",
                    "coverage_db_paths": [
                        f"test-results/coverage-agi-gui-{chunk}.db",
                        f"test-results/coverage-agi-gui-{chunk}.db.worker",
                    ],
                }
            ),
            encoding="utf-8",
        )

    _complete_specialized_test_manifests(test_results)

    def fake_run(cmd, check=False):
        combined_commands.append(list(cmd))
        return SimpleNamespace(returncode=0)

    monkeypatch.chdir(tmp_path)
    monkeypatch.setitem(sys.modules, "subprocess", SimpleNamespace(run=fake_run))

    try:
        exec(module._agi_gui_coverage_combine_code(), {})
    except SystemExit as exc:
        assert exc.code == 0

    assert combined_commands
    combine_args = combined_commands[0]
    assert any(
        "coverage-agi-gui-combine-inputs" in arg
        and "coverage-agi-gui-support.db.worker" in arg
        for arg in combine_args
    )
    assert "test-results/coverage-agi-gui-support.db" not in combine_args


def test_agi_gui_coverage_combine_rediscovers_current_db_when_manifest_is_stale(
    tmp_path, monkeypatch
) -> None:
    module = _load_module()
    monkeypatch.setattr(module, "AGI_GUI_COVERAGE_MANIFEST_WAIT_SECONDS", 0.0)
    test_results = tmp_path / "test-results"
    test_results.mkdir()
    stale_chunk = "pages-rest"
    combined_commands: list[list[str]] = []

    for chunk in module.AGI_GUI_COVERAGE_CHUNKS:
        current_db = test_results / f"coverage-agi-gui-{chunk}.db.current"
        current_db.write_text("coverage-db\n", encoding="utf-8")
        manifest_paths = [current_db.as_posix()]
        if chunk == stale_chunk:
            manifest_paths = [f"test-results/coverage-agi-gui-{chunk}.db.stale"]
        (test_results / f"coverage-agi-gui-{chunk}.manifest.json").write_text(
            json.dumps(
                {
                    "schema": module.AGI_GUI_COVERAGE_MANIFEST_SCHEMA,
                    "chunk": chunk,
                    "returncode": 0,
                    "data_file": f"test-results/coverage-agi-gui-{chunk}.db",
                    "junit_path": f"test-results/junit-agi-gui-{chunk}.xml",
                    "coverage_db_paths": manifest_paths,
                }
            ),
            encoding="utf-8",
        )

    _complete_specialized_test_manifests(test_results)

    def fake_run(cmd, check=False):
        combined_commands.append(list(cmd))
        return SimpleNamespace(returncode=0)

    monkeypatch.chdir(tmp_path)
    monkeypatch.setitem(sys.modules, "subprocess", SimpleNamespace(run=fake_run))

    try:
        exec(module._agi_gui_coverage_combine_code(), {})
    except SystemExit as exc:
        assert exc.code == 0

    assert combined_commands
    assert any(
        "coverage-agi-gui-combine-inputs" in arg
        and "coverage-agi-gui-pages-rest.db.current" in arg
        for arg in combined_commands[0]
    )
    assert all(
        "coverage-agi-gui-pages-rest.db.stale" not in arg
        for arg in combined_commands[0]
    )


def test_agi_gui_coverage_combine_does_not_recover_failing_junit(
    tmp_path, monkeypatch, capsys
) -> None:
    module = _load_module()
    monkeypatch.setattr(module, "AGI_GUI_COVERAGE_MANIFEST_WAIT_SECONDS", 0.0)
    test_results = tmp_path / "test-results"
    test_results.mkdir()
    recovered_chunk = "pipeline"

    for chunk in module.AGI_GUI_COVERAGE_CHUNKS:
        db_fragment = test_results / f"coverage-agi-gui-{chunk}.db.fragment"
        db_fragment.write_text("coverage-db\n", encoding="utf-8")
        failures = "1" if chunk == recovered_chunk else "0"
        (test_results / f"junit-agi-gui-{chunk}.xml").write_text(
            f'<testsuite failures="{failures}" errors="0"/>\n',
            encoding="utf-8",
        )
        if chunk == recovered_chunk:
            continue
        (test_results / f"coverage-agi-gui-{chunk}.manifest.json").write_text(
            json.dumps(
                {
                    "schema": module.AGI_GUI_COVERAGE_MANIFEST_SCHEMA,
                    "chunk": chunk,
                    "returncode": 0,
                    "data_file": f"test-results/coverage-agi-gui-{chunk}.db",
                    "junit_path": f"test-results/junit-agi-gui-{chunk}.xml",
                    "coverage_db_paths": [
                        f"test-results/coverage-agi-gui-{chunk}.db.fragment"
                    ],
                }
            ),
            encoding="utf-8",
        )

    _complete_specialized_test_manifests(test_results)

    monkeypatch.chdir(tmp_path)

    try:
        exec(module._agi_gui_coverage_combine_code(), {})
    except SystemExit as exc:
        assert exc.code == 1

    assert "coverage-agi-gui-pipeline.manifest.json" in capsys.readouterr().out


def test_badges_profile_accepts_component_filter() -> None:
    module = _load_module()

    badges = module._badges_profile(["agilab", "agi-env"])

    assert badges[0].argv[-3:] == ["--components", "agilab", "agi-env"]


def test_selected_profiles_uses_bounded_current_host_guards_by_default() -> None:
    module = _load_module()
    args = SimpleNamespace(profile=None)

    selected = module._selected_profiles(args)

    assert selected == ["local"]
    assert "agi-core-combined" not in selected
    assert "cloud-emulators" not in selected
    assert "agi-node" not in selected
    assert "agi-cluster" not in selected
    assert "release-proof" not in selected
    assert "security-adoption" not in selected
    assert "production-readiness" not in selected
    assert "ui-robot-contract" not in selected
    assert "ui-robot-canary" not in selected
    assert "ui-frontend-smoke" not in selected
    assert "ui-robot-matrix" not in selected
    assert "ui-artifact-capture-robot" not in selected
    assert "ui-history-robot" not in selected
    assert "ui-mobile-robot" not in selected
    assert "ui-release-evidence-robot" not in selected
    assert "ui-first-proof-robot" not in selected
    assert "ui-keyboard-robot" not in selected
    assert "ui-layout-robot" not in selected
    assert "ui-accessibility-robot" not in selected
    assert "ui-browser-error-robot" not in selected
    assert "ui-above-fold-robot" not in selected
    assert "ui-visual-baseline-robot" not in selected
    assert "agi-web-visual" not in selected
    assert "agi-web-cross-browser" not in selected
    assert "ui-trend-robot" not in selected
    assert "ui-cross-browser-robot" not in selected
    assert "hf-install-robot" not in selected
    assert "hf-visual-smoke-robot" not in selected


def test_selected_profiles_can_select_ui_robot_profiles_from_changed_files() -> None:
    module = _load_module()
    args = SimpleNamespace(
        profile=None,
        select_ui_robot_profiles=True,
        changed_file=[
            "tools/agilab_widget_robot.py",
            "docs/source/_static/page-shots/home.png",
        ],
        changed_base="",
    )

    selected = module._selected_profiles(args)

    assert selected == [
        "ui-robot-contract",
        "ui-robot-canary",
        "ui-artifact-capture-robot",
        "ui-visual-baseline-robot",
        "ui-trend-robot",
    ]


def test_ui_robot_profile_selection_covers_change_classes() -> None:
    module = _load_module()

    assert module.select_ui_robot_profiles_for_files(
        [".github/workflows/coverage.yml"]
    ) == [
        "ui-robot-contract",
        "ui-robot-canary",
        "ui-trend-robot",
    ]
    assert module.select_ui_robot_profiles_for_files([".github/workflows/ci.yml"]) == [
        "ui-robot-contract",
        "ui-robot-canary",
        "ui-frontend-smoke",
        "ui-trend-robot",
    ]
    assert module.select_ui_robot_profiles_for_files(
        ["src/agilab/pages/project.py"]
    ) == [
        "ui-frontend-smoke",
        "ui-robot-matrix",
        "ui-history-robot",
        "ui-mobile-robot",
        "ui-keyboard-robot",
        "ui-layout-robot",
        "ui-accessibility-robot",
        "ui-browser-error-robot",
        "ui-above-fold-robot",
        "ui-trend-robot",
    ]
    assert module.select_ui_robot_profiles_for_files(
        [".github/workflows/huggingface.yml"]
    ) == [
        "hf-install-robot",
        "hf-visual-smoke-robot",
    ]
    assert module.select_ui_robot_profiles_for_files(["tools/hf_space_smoke.py"]) == [
        "hf-install-robot",
        "hf-visual-smoke-robot",
    ]
    assert module.select_ui_robot_profiles_for_files(
        ["tools/hf_space_release_sync.py"]
    ) == [
        "hf-install-robot",
        "hf-visual-smoke-robot",
    ]
    assert module.select_ui_robot_profiles_for_files(["tools/workflow_parity.py"]) == [
        "ui-robot-contract",
        "ui-robot-canary",
        "ui-frontend-smoke",
    ]
    assert module.select_ui_robot_profiles_for_files(["tools/agilab_web_robot.py"]) == [
        "ui-frontend-smoke",
    ]
    assert module.select_ui_robot_profiles_for_files(
        ["src/agilab/lib/agi-web/src/agi_web/component.py"]
    ) == [
        "agi-web-visual",
    ]
    assert module.select_ui_robot_profiles_for_files(
        ["tools/agi_web_visual_regression.py"]
    ) == [
        "agi-web-visual",
    ]
    assert module.select_ui_robot_profiles_for_files(["pyproject.toml"]) == [
        "ui-frontend-smoke",
    ]
    assert module.select_ui_robot_profiles_for_files(
        ["tools/run_configs/agilab/agilab-run-dev.sh"]
    ) == [
        "ui-frontend-smoke",
    ]
    assert module.select_ui_robot_profiles_for_files(["README.md"]) == [
        "ui-robot-contract"
    ]


def test_selected_ui_robot_profiles_reads_dirty_tree_when_no_files_given(
    monkeypatch,
) -> None:
    module = _load_module()
    monkeypatch.setattr(
        module,
        "_git_changed_files",
        lambda base="": ["tools/ui_robot_canary.py"],
    )
    args = SimpleNamespace(
        changed_file=[],
        changed_base="",
    )

    assert module._selected_ui_robot_profiles(args) == [
        "ui-robot-contract",
        "ui-robot-canary",
        "ui-artifact-capture-robot",
        "ui-trend-robot",
    ]


def test_git_changed_files_collects_unique_paths(monkeypatch) -> None:
    module = _load_module()
    calls: list[list[str]] = []

    def _fake_run(argv, **_kwargs):
        calls.append(list(argv))
        if argv[:2] == ["git", "diff"] and argv[-1] == "HEAD":
            return SimpleNamespace(returncode=0, stdout="tools/a.py\0shared.py\0")
        if argv == [
            "git",
            "diff",
            "--no-renames",
            "--name-only",
            "-z",
            "origin/main...HEAD",
        ]:
            return SimpleNamespace(returncode=0, stdout="tools/a.py\0shared.py\0")
        if argv[:4] == ["git", "diff", "--no-renames", "--cached"]:
            return SimpleNamespace(returncode=1, stdout="")
        return SimpleNamespace(returncode=0, stdout="shared.py\0untracked.py\0")

    monkeypatch.setattr(module.subprocess, "run", _fake_run)

    assert module._git_changed_files() == ["tools/a.py", "shared.py", "untracked.py"]
    assert calls == [
        ["git", "diff", "--no-renames", "--name-only", "-z", "HEAD"],
        ["git", "diff", "--no-renames", "--cached", "--name-only", "-z"],
        ["git", "ls-files", "--others", "--exclude-standard", "-z"],
    ]

    calls.clear()
    assert module._git_changed_files("origin/main") == ["tools/a.py", "shared.py"]
    assert calls == [
        ["git", "diff", "--no-renames", "--name-only", "-z", "origin/main...HEAD"]
    ]


def test_installer_profile_adds_contract_check_when_app_path_is_provided() -> None:
    module = _load_module()
    args = SimpleNamespace(
        components=None,
        skills=None,
        app_path="src/agilab/apps/builtin/flight_telemetry_project",
        worker_copy="~/wenv/builtin/flight_telemetry_worker",
    )

    profiles = module._profile_commands(args)
    installer_commands = profiles["installer"]

    assert len(installer_commands) == 3
    assert installer_commands[0].argv == [
        "bash",
        "-n",
        "install.sh",
        "src/agilab/install_apps.sh",
        "src/agilab/core/install.sh",
    ]
    contract = installer_commands[-1]
    assert contract.label == "installer contract check"
    assert contract.argv[-4:] == [
        "--app-path",
        "src/agilab/apps/builtin/flight_telemetry_project",
        "--worker-copy",
        "~/wenv/builtin/flight_telemetry_worker",
    ]


def test_installer_profile_contract_check_allows_missing_worker_copy() -> None:
    module = _load_module()

    commands = module._installer_profile(
        "src/agilab/apps/builtin/pytorch_playground_project",
        worker_copy=None,
    )

    contract = commands[-1]
    assert contract.label == "installer contract check"
    assert contract.argv[-2:] == [
        "--app-path",
        "src/agilab/apps/builtin/pytorch_playground_project",
    ]
    assert "--worker-copy" not in contract.argv


def test_builtin_app_tests_profile_runs_app_local_runner() -> None:
    module = _load_module()
    args = SimpleNamespace(
        components=None, skills=None, app_path=None, worker_copy=None
    )

    command = module._profile_commands(args)["builtin-app-tests"][0]

    assert command.label == "built-in app tests"
    assert command.argv == [
        "uv",
        "--preview-features",
        "extra-build-dependencies",
        "run",
        "python",
        "tools/builtin_app_tests.py",
    ]


def test_builtin_app_tests_profile_is_accepted_by_parser(capsys) -> None:
    module = _load_module()

    assert (
        module.main(["--profile", "builtin-app-tests", "--print-only", "--json"]) == 0
    )
    payload = json.loads(capsys.readouterr().out)

    assert payload["profiles"] == ["builtin-app-tests"]
    assert payload["commands"]["builtin-app-tests"][0]["label"] == "built-in app tests"


def test_prepare_command_removes_globbed_coverage_fragments(
    tmp_path, monkeypatch
) -> None:
    module = _load_module()
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
    results_dir = tmp_path / "test-results"
    results_dir.mkdir()
    stale_dir = results_dir / "stale-dir"
    stale_dir.mkdir()
    (stale_dir / "old.txt").write_text("old")
    exact = results_dir / "coverage-agi-gui-pages.db"
    fragment = results_dir / "coverage-agi-gui-pages.db.m41.123.abc"
    unrelated = results_dir / "coverage-agi-gui-views.db.m41.123.abc"
    exact.write_text("exact")
    fragment.write_text("fragment")
    unrelated.write_text("unrelated")

    module._prepare_command(
        module.CommandSpec(
            label="cleanup",
            argv=["true"],
            ensure_dirs=["test-results"],
            remove_paths=[
                "test-results/coverage-agi-gui-pages.db",
                "test-results/coverage-agi-gui-pages.db.*",
                "test-results/stale-dir",
                "test-results/missing-file",
            ],
        )
    )

    assert not exact.exists()
    assert not fragment.exists()
    assert not stale_dir.exists()
    assert unrelated.exists()


def test_run_command_executes_with_env_and_cwd(tmp_path, monkeypatch) -> None:
    module = _load_module()
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
    workdir = tmp_path / "work"
    spec = module.CommandSpec(
        label="demo",
        argv=[
            sys.executable,
            "-c",
            "import os, pathlib; pathlib.Path('out.txt').write_text(os.environ['DEMO_ENV'])",
        ],
        env={"DEMO_ENV": "ok"},
        cwd="work",
        timeout_seconds=10,
        ensure_dirs=["work"],
    )

    result = module._run_command(spec)

    assert result.returncode == 0
    assert result.cwd == str(workdir)
    assert result.env == {"DEMO_ENV": "ok"}
    assert (workdir / "out.txt").read_text(encoding="utf-8") == "ok"


def test_run_profiles_reuses_cached_success_without_executing(
    tmp_path, monkeypatch
) -> None:
    module = _load_module()
    cache_path = tmp_path / "workflow-parity-cache.json"
    spec = module.CommandSpec(
        label="cached success",
        argv=[sys.executable, "-c", "raise SystemExit(9)"],
        timeout_seconds=10,
    )
    commands_by_profile = {"installer": [spec]}
    monkeypatch.setattr(module, "_profile_commands", lambda _args: commands_by_profile)
    monkeypatch.setattr(module, "_git_changed_files", lambda base="": [])
    args = _cache_args(cache_path)
    descriptions = module._profile_descriptions()
    cache_key = module._run_result_cache_key(
        ["installer"],
        commands_by_profile,
        descriptions,
        changed_files=[],
        cache_path=cache_path,
    )
    cached_result = module.ProfileResult(
        profile="installer",
        description=descriptions["installer"],
        success=True,
        commands=[
            module.CommandResult(
                label=spec.label,
                argv=spec.argv,
                returncode=0,
                duration_seconds=12.0,
                cwd=str(module.REPO_ROOT),
                env={},
            )
        ],
    )
    module._store_run_results(
        cache_path,
        module._empty_result_cache(),
        cache_key,
        ["installer"],
        [cached_result],
    )

    results = module.run_profiles(["installer"], args=args)

    assert results[0].success is True
    assert results[0].commands[0].returncode == 0
    assert results[0].commands[0].duration_seconds == 0.0


def test_run_profiles_records_successful_result_cache(tmp_path, monkeypatch) -> None:
    module = _load_module()
    cache_path = tmp_path / "workflow-parity-cache.json"
    spec = module.CommandSpec(
        label="quick success",
        argv=[sys.executable, "-c", "pass"],
        timeout_seconds=10,
    )
    commands_by_profile = {"installer": [spec]}
    monkeypatch.setattr(module, "_profile_commands", lambda _args: commands_by_profile)
    monkeypatch.setattr(module, "_git_changed_files", lambda base="": [])
    args = _cache_args(cache_path)

    results = module.run_profiles(["installer"], args=args)

    assert results[0].success is True
    cache_key = module._run_result_cache_key(
        ["installer"],
        commands_by_profile,
        module._profile_descriptions(),
        changed_files=[],
        cache_path=cache_path,
    )
    cached = module._cached_run_results(
        module._load_result_cache(cache_path), cache_key, ["installer"]
    )
    assert cached is not None
    assert cached[0].commands[0].label == "quick success"


def test_run_profiles_does_not_cache_failures(tmp_path, monkeypatch) -> None:
    module = _load_module()
    cache_path = tmp_path / "workflow-parity-cache.json"
    spec = module.CommandSpec(
        label="quick failure",
        argv=[sys.executable, "-c", "raise SystemExit(7)"],
        timeout_seconds=10,
    )
    commands_by_profile = {"installer": [spec]}
    monkeypatch.setattr(module, "_profile_commands", lambda _args: commands_by_profile)
    monkeypatch.setattr(module, "_git_changed_files", lambda base="": [])
    args = _cache_args(cache_path)

    results = module.run_profiles(["installer"], args=args)

    assert results[0].success is False
    cache_key = module._run_result_cache_key(
        ["installer"],
        commands_by_profile,
        module._profile_descriptions(),
        changed_files=[],
        cache_path=cache_path,
    )
    cached = module._cached_run_results(
        module._load_result_cache(cache_path), cache_key, ["installer"]
    )
    assert cached is None


def test_run_profiles_no_result_cache_bypasses_cached_success(
    tmp_path, monkeypatch
) -> None:
    module = _load_module()
    cache_path = tmp_path / "workflow-parity-cache.json"
    spec = module.CommandSpec(
        label="uncached failure",
        argv=[sys.executable, "-c", "raise SystemExit(5)"],
        timeout_seconds=10,
    )
    commands_by_profile = {"installer": [spec]}
    monkeypatch.setattr(module, "_profile_commands", lambda _args: commands_by_profile)
    monkeypatch.setattr(module, "_git_changed_files", lambda base="": [])
    descriptions = module._profile_descriptions()
    cache_key = module._run_result_cache_key(
        ["installer"],
        commands_by_profile,
        descriptions,
        changed_files=[],
        cache_path=cache_path,
    )
    module._store_run_results(
        cache_path,
        module._empty_result_cache(),
        cache_key,
        ["installer"],
        [
            module.ProfileResult(
                profile="installer",
                description=descriptions["installer"],
                success=True,
                commands=[
                    module.CommandResult(
                        label=spec.label,
                        argv=spec.argv,
                        returncode=0,
                        duration_seconds=0.1,
                        cwd=str(module.REPO_ROOT),
                        env={},
                    )
                ],
            )
        ],
    )

    results = module.run_profiles(
        ["installer"], args=_cache_args(cache_path, no_result_cache=True)
    )

    assert results[0].success is False
    assert results[0].commands[0].returncode == 5


def test_run_profiles_stops_on_first_failure_by_default() -> None:
    module = _load_module()
    args = SimpleNamespace(
        profile=["skills", "badges"],
        components=None,
        skills=None,
        app_path=None,
        worker_copy=None,
        keep_going=False,
    )
    seen = []

    def _fake_runner(spec):
        seen.append(spec.label)
        return module.CommandResult(
            label=spec.label,
            argv=spec.argv,
            returncode=1,
            duration_seconds=0.01,
            cwd=str(module.REPO_ROOT),
            env=spec.env,
        )

    results = module.run_profiles(["skills", "badges"], args=args, runner=_fake_runner)

    assert [result.profile for result in results] == ["skills"]
    assert seen == ["validate codex skills"]
    assert results[0].success is False


def test_result_cache_helpers_round_trip_successful_profile(
    tmp_path, monkeypatch
) -> None:
    module = _load_module()
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(
        module, "RESULT_CACHE_INPUT_GLOBS", ("present.txt", "*.yml", "missing.txt")
    )
    monkeypatch.setattr(module, "RESULT_CACHE_HASH_LIMIT_BYTES", 128)
    (tmp_path / "present.txt").write_text("present", encoding="utf-8")
    (tmp_path / "workflow.yml").write_text("workflow", encoding="utf-8")
    changed = tmp_path / "changed.txt"
    changed.write_text("changed", encoding="utf-8")
    outside = tmp_path.parent / "outside-workflow-parity.txt"
    outside.write_text("outside", encoding="utf-8")
    cache_path = tmp_path / ".pytest_cache" / "agilab" / "workflow_parity_results.json"
    args = SimpleNamespace(
        result_cache=True,
        no_result_cache=False,
        result_cache_path=str(cache_path),
        changed_file=[changed.as_posix()],
        changed_base="origin/main",
        select_ui_robot_profiles=True,
    )

    assert module._result_cache_enabled(args, module._run_command) is True
    assert (
        module._result_cache_enabled(
            SimpleNamespace(result_cache=False, no_result_cache=False),
            module._run_command,
        )
        is False
    )
    assert (
        module._result_cache_enabled(
            SimpleNamespace(
                result_cache=False, no_result_cache=False, print_only=False
            ),
            module._run_command,
            ["dependency-policy"],
        )
        is True
    )
    assert (
        module._result_cache_enabled(
            SimpleNamespace(
                result_cache=False, no_result_cache=False, print_only=False
            ),
            module._run_command,
            ["docs"],
        )
        is False
    )
    assert (
        module._result_cache_enabled(
            SimpleNamespace(
                result_cache=False, no_result_cache=False, print_only=False
            ),
            module._run_command,
            ["ui-frontend-smoke"],
        )
        is False
    )
    assert (
        module._result_cache_enabled(
            SimpleNamespace(no_result_cache=True), module._run_command
        )
        is False
    )
    assert module._result_cache_enabled(args, lambda _spec: None) is False
    assert module._result_cache_path(args) == cache_path
    assert module._result_cache_changed_files(args) == [changed.as_posix()]
    assert module._repo_relative_or_absolute(tmp_path / "present.txt") == "present.txt"
    assert module._repo_relative_or_absolute(outside) == outside.as_posix()

    input_paths = module._result_cache_input_paths(
        [changed.as_posix(), cache_path.as_posix()], cache_path
    )

    assert input_paths == ["present.txt", "workflow.yml", "missing.txt", "changed.txt"]
    signatures = module._result_cache_fingerprints([changed.as_posix()], cache_path)
    signatures_by_path = {signature["path"]: signature for signature in signatures}
    assert signatures_by_path["present.txt"]["state"] == "file"
    assert "sha256" in signatures_by_path["present.txt"]
    assert signatures_by_path["missing.txt"]["state"] == "missing"
    assert (
        module._file_sha256(tmp_path / "present.txt")
        == signatures_by_path["present.txt"]["sha256"]
    )

    command_spec = module.CommandSpec(
        label="cacheable", argv=["python", "-V"], env={"DEMO": "1"}
    )
    commands_by_profile = {"skills": [command_spec]}
    descriptions = {"skills": "Validate skills"}
    monkeypatch.setattr(module, "_git_head", lambda: "abc123")
    monkeypatch.setenv("CI", "true")

    key = module._run_result_cache_key(
        ["skills"],
        commands_by_profile,
        descriptions,
        changed_files=[changed.as_posix()],
        cache_path=cache_path,
    )

    assert len(key) == 64
    result = module.ProfileResult(
        profile="skills",
        description="Validate skills",
        success=True,
        commands=[
            module.CommandResult(
                label="cacheable",
                argv=["python", "-V"],
                returncode=0,
                duration_seconds=3.5,
                cwd=str(tmp_path),
                env={"DEMO": "1"},
            )
        ],
    )
    state = module._empty_result_cache()
    module._store_run_results(cache_path, state, key, ["skills"], [result])

    loaded = module._load_result_cache(cache_path)
    cached = module._cached_run_results(loaded, key, ["skills"])

    assert loaded["schema"] == module.RESULT_CACHE_SCHEMA
    assert cached is not None
    assert cached[0].profile == "skills"
    assert cached[0].success is True
    assert cached[0].commands[0].duration_seconds == 0.0
    assert cached[0].commands[0].env == {"DEMO": "1"}


def test_result_cache_helpers_reject_invalid_payloads_and_prune(
    tmp_path, monkeypatch
) -> None:
    module = _load_module()
    monkeypatch.setattr(module, "RESULT_CACHE_MAX_ENTRIES", 2)
    cache_path = tmp_path / "workflow_parity_results.json"

    assert module._load_result_cache(cache_path) == module._empty_result_cache()
    cache_path.write_text("{bad json", encoding="utf-8")
    assert module._load_result_cache(cache_path) == module._empty_result_cache()
    cache_path.write_text(
        json.dumps({"schema": "wrong", "entries": {}}), encoding="utf-8"
    )
    assert module._load_result_cache(cache_path) == module._empty_result_cache()
    cache_path.write_text(
        json.dumps({"schema": module.RESULT_CACHE_SCHEMA, "entries": []}),
        encoding="utf-8",
    )
    assert module._load_result_cache(cache_path) == module._empty_result_cache()

    assert module._command_result_from_cache(None) is None
    assert (
        module._command_result_from_cache(
            {"label": "bad", "argv": [1], "env": {}, "returncode": 0, "cwd": "."}
        )
        is None
    )
    assert (
        module._command_result_from_cache(
            {"label": "bad", "argv": [], "env": [], "returncode": 0, "cwd": "."}
        )
        is None
    )
    assert (
        module._command_result_from_cache(
            {"label": "bad", "argv": [], "env": {}, "returncode": "0", "cwd": "."}
        )
        is None
    )
    assert module._profile_result_from_cache(None) is None
    assert (
        module._profile_result_from_cache(
            {"profile": 3, "description": "desc", "success": True, "commands": []}
        )
        is None
    )
    assert (
        module._profile_result_from_cache(
            {
                "profile": "skills",
                "description": "desc",
                "success": True,
                "commands": {},
            }
        )
        is None
    )
    assert (
        module._profile_result_from_cache(
            {
                "profile": "skills",
                "description": "desc",
                "success": True,
                "commands": [{"label": "bad"}],
            }
        )
        is None
    )
    assert module._cached_run_results({"entries": []}, "key", ["skills"]) is None
    assert (
        module._cached_run_results(
            {"entries": {"key": {"profiles": ["docs"], "results": []}}},
            "key",
            ["skills"],
        )
        is None
    )
    assert (
        module._cached_run_results(
            {"entries": {"key": {"profiles": ["skills"], "results": {}}}},
            "key",
            ["skills"],
        )
        is None
    )
    assert (
        module._cached_run_results(
            {"entries": {"key": {"profiles": ["skills"], "results": [{"profile": 3}]}}},
            "key",
            ["skills"],
        )
        is None
    )

    entries = {
        "invalid": "not-a-cache-entry",
        "old": {"stored_at": 1.0},
        "middle": {"stored_at": 2.0},
        "new": {"stored_at": 3.0},
    }
    module._prune_result_cache(entries)

    assert set(entries) == {"middle", "new"}

    bad_state = {"schema": module.RESULT_CACHE_SCHEMA, "entries": []}
    module._write_result_cache(cache_path, bad_state)
    assert json.loads(cache_path.read_text(encoding="utf-8"))["entries"] == []
    missing_entries_path = tmp_path / "missing-entries.json"
    module._store_run_results(
        missing_entries_path,
        {"schema": module.RESULT_CACHE_SCHEMA, "entries": []},
        "key",
        ["skills"],
        [],
    )
    assert not missing_entries_path.exists()


def test_result_cache_helpers_cover_git_and_signature_failures(
    tmp_path, monkeypatch
) -> None:
    module = _load_module()
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)

    def _failing_git_run(_argv, **_kwargs):
        return SimpleNamespace(returncode=1, stdout="", stderr="fatal")

    monkeypatch.setattr(module.subprocess, "run", _failing_git_run)
    assert module._git_head() == ""

    target = tmp_path / "hash-error.txt"
    target.write_text("content", encoding="utf-8")
    monkeypatch.setattr(
        module, "_file_sha256", lambda _path: (_ for _ in ()).throw(OSError("denied"))
    )

    signature = module._file_signature("hash-error.txt")

    assert signature["state"] == "file"
    assert signature["sha256_error"] == "OSError"


def test_result_cache_input_paths_deduplicate_and_sign_directory_or_large_file(
    tmp_path, monkeypatch
) -> None:
    module = _load_module()
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(
        module, "RESULT_CACHE_INPUT_GLOBS", ("same.txt", "same.txt", "payload")
    )
    monkeypatch.setattr(module, "RESULT_CACHE_HASH_LIMIT_BYTES", 4)
    (tmp_path / "same.txt").write_text("same", encoding="utf-8")
    (tmp_path / "payload").write_text("too large", encoding="utf-8")
    (tmp_path / "artifact-dir").mkdir()
    cache_path = tmp_path / "workflow-parity-cache.json"

    input_paths = module._result_cache_input_paths(
        ["same.txt", "artifact-dir", cache_path.as_posix()],
        cache_path,
    )
    signatures = module._result_cache_fingerprints(["artifact-dir"], cache_path)
    signatures_by_path = {signature["path"]: signature for signature in signatures}

    assert input_paths == ["same.txt", "payload", "artifact-dir"]
    assert signatures_by_path["payload"]["state"] == "file"
    assert "sha256" not in signatures_by_path["payload"]
    assert signatures_by_path["artifact-dir"]["state"] == "directory"
    assert "sha256" not in signatures_by_path["artifact-dir"]


def test_main_print_only_json_lists_selected_profile_commands(capsys) -> None:
    module = _load_module()

    exit_code = module.main(
        [
            "--profile",
            "skills",
            "--skills",
            "agilab-installer",
            "--print-only",
            "--json",
        ]
    )

    assert exit_code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["profiles"] == ["skills"]
    first = payload["commands"]["skills"][0]
    assert first["label"] == "sync shared skills"
    assert first["argv"] == [
        "python3",
        "tools/sync_agent_skills.py",
        "--skills",
        "agilab-installer",
    ]
    skill_labels = [command["label"] for command in payload["commands"]["skills"]]
    assert "guard repo agent skill quality" in skill_labels


def test_main_list_profiles_and_print_only_human(capsys) -> None:
    module = _load_module()

    assert module.main(["--list-profiles", "--json"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert "skills" in listed

    assert module.main(["--list-profiles"]) == 0
    assert "skills:" in capsys.readouterr().out

    assert module.main(["--profile", "skills", "--print-only"]) == 0
    printed = capsys.readouterr().out
    assert "Selected profiles:" in printed
    assert "- skills:" in printed


def test_main_runs_profile_and_renders_results(capsys, monkeypatch) -> None:
    module = _load_module()
    result = module.ProfileResult(
        profile="skills",
        description="Validate skills",
        success=True,
        commands=[
            module.CommandResult(
                label="validate codex skills",
                argv=["python", "tools/validate_agent_skills.py"],
                returncode=0,
                duration_seconds=0.01,
                cwd=str(module.REPO_ROOT),
                env={},
            )
        ],
    )
    monkeypatch.setattr(module, "run_profiles", lambda _selected, *, args: [result])

    assert module.main(["--profile", "skills", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["results"][0]["success"] is True

    assert module.main(["--profile", "skills"]) == 0
    rendered = capsys.readouterr().out
    assert "[PASS] skills" in rendered
    assert "validate codex skills" in rendered


def test_main_accepts_production_readiness_profile(capsys) -> None:
    module = _load_module()

    exit_code = module.main(
        ["--profile", "production-readiness", "--print-only", "--json"]
    )

    assert exit_code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["profiles"] == ["production-readiness"]
    command = payload["commands"]["production-readiness"][0]
    assert command["label"] == "production readiness gate"
    assert command["argv"][-5:] == [
        "tools/production_readiness_report.py",
        "--run-docs-profile",
        "--output",
        "test-results/production-readiness.json",
        "--compact",
    ]


def test_workflow_parity_module_entrypoint_lists_profiles(monkeypatch, capsys) -> None:
    monkeypatch.setattr(
        sys, "argv", ["workflow_parity.py", "--list-profiles", "--json"]
    )

    try:
        runpy.run_path(MODULE_PATH.as_posix(), run_name="__main__")
    except SystemExit as exc:
        assert exc.code == 0
    else:
        raise AssertionError(
            "workflow_parity __main__ should terminate through SystemExit"
        )

    listed = json.loads(capsys.readouterr().out)
    assert "skills" in listed


def test_workflow_parity_modernization_profiles_are_registered() -> None:
    module = _load_module()
    args = SimpleNamespace(
        components=None,
        skills=None,
        app_path=None,
        worker_copy=None,
    )

    profiles = module._profile_commands(args)

    assert profiles["uv-preflight"][0].argv == [
        "python",
        "tools/uv_version_preflight.py",
    ]
    assert profiles["pandas-compat"][0].argv == [
        "python",
        "tools/pandas_compat_audit.py",
    ]
    descriptions = module._profile_descriptions()
    assert "uv binary" in descriptions["uv-preflight"]
    assert "pandas 3" in descriptions["pandas-compat"]


def test_local_qualification_profiles_are_explicit_and_portable_defaults_do_not_install():
    module = _load_module()
    args = module._build_parser().parse_args([])
    names = {"ci-tool-lock-integrity", "ci-tool-lock-audit", "polars-2-runtime"}
    assert not names.intersection(module._selected_profiles(args))
    profiles = module._profile_commands(args)
    assert profiles["ci-tool-lock-integrity"][0].argv == [
        sys.executable, "tools/ci_tool_lock_integrity.py",
        "--requirements-dir", ".github/requirements",
    ]
    audit = profiles["ci-tool-lock-audit"]
    assert len(audit) == 2
    assert "Linux" in audit[0].argv[-1] and "x86_64" in audit[0].argv[-1]
    assert "--with" in audit[1].argv and "uv==0.10.7" in audit[1].argv
    assert _option_values(audit[1].argv, "--python") == ["3.13"]
    assert _option_values(audit[1].argv, "--requirements") == [
        ".github/requirements/ci-lock-audit.txt"
    ]
    assert audit[1].argv[audit[1].argv.index("--run") + 1:] == [
        "python", "tools/ci_tool_lock_integrity.py",
        "--requirements-dir", ".github/requirements", "--audit",
    ]
    polars = profiles["polars-2-runtime"][0]
    assert "tools/testing/agilab_polars_2_runtime_qualification.py" in polars.argv
    assert _option_values(polars.argv, "--python") == [sys.executable]
    assert _has_with_dependency(polars.argv, "polars==2.2.0")
    assert _has_with_dependency(polars.argv, "pydantic==2.14.0")
    assert _has_with_dependency(polars.argv, "pytest==9.1.1")
    assert len(_option_values(polars.argv, "--with-editable")) == 5
    assert _option_values(polars.argv, "--expected-platform") == [module.platform.system()]
    assert _option_values(polars.argv, "--expected-python") == [
        ".".join(module.platform.python_version_tuple()[:2])
    ]


def test_opt_in_polars_print_only_selects_output_directory_without_execution(capsys):
    module = _load_module()
    assert module.main([
        "--profile", "polars-2-runtime", "--polars-output-dir", "test-results/custom-evidence",
        "--print-only", "--json",
    ]) == 0
    output = json.loads(capsys.readouterr().out)
    assert output["profiles"] == ["polars-2-runtime"]
    command = output["commands"]["polars-2-runtime"][0]
    assert _option_values(command["argv"], "--output-dir") == ["test-results/custom-evidence"]


@pytest.mark.parametrize("profile", ["ci-tool-lock-audit", "polars-2-runtime", "docs"])
def test_evidence_and_live_audit_profiles_execute_even_with_explicit_cached_success(
    tmp_path, monkeypatch, profile,
):
    module = _load_module()
    cache_path = tmp_path / "workflow-parity-cache.json"
    spec = module.CommandSpec(
        label="fresh failure", argv=[sys.executable, "-c", "raise SystemExit(7)"],
    )
    commands = {profile: [spec]}
    monkeypatch.setattr(module, "_profile_commands", lambda _args: commands)
    monkeypatch.setattr(module, "_git_changed_files", lambda base="": [])
    args = _cache_args(cache_path)
    key = module._run_result_cache_key(
        [profile], commands, module._profile_descriptions(),
        changed_files=[], cache_path=cache_path,
    )
    cached = module.ProfileResult(
        profile=profile, description=module._profile_descriptions()[profile],
        success=True,
        commands=[module.CommandResult(
            label=spec.label, argv=spec.argv, returncode=0,
            duration_seconds=1, cwd=str(module.REPO_ROOT), env={},
        )],
    )
    module._store_run_results(
        cache_path, module._empty_result_cache(), key, [profile], [cached],
    )
    before = cache_path.read_bytes()
    results = module.run_profiles([profile], args=args)
    assert results[0].success is False
    assert results[0].commands[0].returncode == 7
    assert cache_path.read_bytes() == before
    assert module._result_cache_enabled(args, module._run_command, ["installer", profile]) is False


@pytest.mark.parametrize("fixed_input", [
    ".github/requirements/ci-example.in",
    ".github/requirements/ci-example.txt",
    "tools/ci_tool_lock_integrity.py",
])
def test_lock_integrity_cache_invalidates_despite_unrelated_explicit_changed_file(
    tmp_path, monkeypatch, fixed_input,
):
    module = _load_module()
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(module, "_git_head", lambda: "a" * 40)
    monkeypatch.setattr(
        module, "_git_changed_files",
        lambda base="": pytest.fail("Explicit changed-file should remain independent"),
    )
    changed = tmp_path / fixed_input
    changed.parent.mkdir(parents=True, exist_ok=True)
    changed.write_text("original input", encoding="utf-8")
    profile = "ci-tool-lock-integrity"
    cache_path = tmp_path / "cache.json"
    spec = module.CommandSpec(
        label="rerun changed lock validation",
        argv=[sys.executable, "-c", "raise SystemExit(7)"],
    )
    commands = {profile: [spec]}
    monkeypatch.setattr(module, "_profile_commands", lambda _args: commands)
    args = module._build_parser().parse_args([
        "--profile", profile, "--result-cache",
        "--result-cache-path", str(cache_path), "--changed-file", "README.md",
    ])
    assert module._result_cache_changed_files(args) == ["README.md"]
    key = module._run_result_cache_key(
        [profile], commands, module._profile_descriptions(),
        changed_files=["README.md"], cache_path=cache_path,
    )
    cached = module.ProfileResult(
        profile=profile, description=module._profile_descriptions()[profile],
        success=True,
        commands=[module.CommandResult(
            label=spec.label, argv=spec.argv, returncode=0,
            duration_seconds=1, cwd=str(tmp_path), env={},
        )],
    )
    module._store_run_results(
        cache_path, module._empty_result_cache(), key, [profile], [cached],
    )
    assert module.run_profiles([profile], args=args)[0].success is True
    changed.write_text("modified input", encoding="utf-8")
    result = module.run_profiles([profile], args=args)[0]
    assert result.success is False
    assert result.commands[0].returncode == 7


def test_default_polars_profile_runs_twice_with_distinct_preserved_evidence(tmp_path):
    module = _load_module()
    args = module._build_parser().parse_args(["--profile", "polars-2-runtime"])
    outputs = []

    def record_evidence(spec):
        relative = _option_values(spec.argv, "--output-dir")[0]
        assert relative.startswith("test-results/polars-2-runtime-local-")
        output = tmp_path / relative
        output.mkdir(parents=True, exist_ok=False)
        (output / "evidence.txt").write_text(str(len(outputs)), encoding="utf-8")
        outputs.append(output)
        return module.CommandResult(
            label=spec.label, argv=spec.argv, returncode=0,
            duration_seconds=0, cwd=str(module.REPO_ROOT), env=spec.env,
        )

    for _ in range(2):
        assert module.run_profiles(
            ["polars-2-runtime"], args=args, runner=record_evidence,
        )[0].success is True
    assert outputs[0] != outputs[1]
    assert [(output / "evidence.txt").read_text() for output in outputs] == ["0", "1"]


def test_extended_guardrails_bind_base_and_runtime_profiles():
    commands = _load_module()._guardrails_extended_profile()
    scans = [c.argv for c in commands if "tools/profile_supply_chain_scan.py" in c.argv]
    checks = [c.argv for c in commands if "tools/security_hygiene_report.py" in c.argv]
    assert len(scans) == len(checks) == 3
    outputs = set()
    for profile, scan, check in zip(("base", "core", "ui"), scans, checks, strict=True):
        assert scan[scan.index("--profile") + 1] == profile
        assert "--run" in scan and "--require-scan-artifacts" in check
        root = Path(scan[scan.index("--output-dir") + 1]) / profile
        for flag, name in [
            ("--pip-audit-json", "pip-audit.json"),
            ("--sbom-json", "sbom-cyclonedx.json"),
            ("--scan-requirements", "requirements.txt"),
        ]:
            assert Path(check[check.index(flag) + 1]) == root / name
        outputs.add(check[check.index("--output") + 1])
    assert len(outputs) == 3
