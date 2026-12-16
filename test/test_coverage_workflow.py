from __future__ import annotations

import ast
from configparser import ConfigParser
import importlib.util
from pathlib import Path, PurePosixPath
import re
import sys

import pytest


from tools import workflow_parity

CODECOV_CONFIG_PATH = Path("codecov.yml")
AGI_ENV_COVERAGE_CONFIG = Path(".coveragerc.agi-env")
AGI_CORE_COVERAGE_CONFIG = Path(".coveragerc.agi-core")
SHARD_PLAN_PATH = Path("tools/coverage_shard_plan.py")


def _agi_gui_run_block() -> str:
    return _agi_gui_static_args_text()


def _load_shard_plan_module():
    spec = importlib.util.spec_from_file_location("coverage_shard_plan_workflow_test_module", SHARD_PLAN_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _agi_gui_static_args_text() -> str:
    module = _load_shard_plan_module()
    lines: list[str] = []
    for args in module.static_chunk_args().values():
        lines.extend(args)
    return "\n" + "\n".join(lines) + "\n"


def test_local_coverage_uses_the_canonical_component_suites():
    from argparse import Namespace
    profiles = workflow_parity._profile_commands(Namespace(components=None, skills=None,
                                                          app_path=None, worker_copy=False))
    assert [spec.label for spec in profiles["coverage"]] == [
        spec.label for name in ("agi-env", "agi-core-combined", "agi-gui", "agi-web", "badges")
        for spec in profiles[name]
    ]
    config = ConfigParser()
    config.read(AGI_ENV_COVERAGE_CONFIG, encoding="utf-8")
    assert config["run"]["source"].split() == ["src/agilab/core/agi-env/src/agi_env"]
    assert "--import-mode=importlib" in str(profiles["agi-core-combined"])
    assert "pyarrow" in str(profiles["agi-core-combined"])
    assert "coverage-agi-web.xml" in str(profiles["agi-web"])
    assert profiles["coverage"][-1].argv == ["git", "diff", "--exit-code", "--", "badges/"]


def test_agi_env_coverage_excludes_ipython_signature_compatibility_line() -> None:
    config_text = AGI_ENV_COVERAGE_CONFIG.read_text(encoding="utf-8")

    assert r"_tb_kwargs\['theme_name'\] = 'NoColor'" in config_text
    assert "if _module is not None:" in config_text


def test_agi_core_coverage_excludes_defensive_compat_shim_fallback() -> None:
    config_text = AGI_CORE_COVERAGE_CONFIG.read_text(encoding="utf-8")

    assert "if _module is not None:" in config_text


def test_agi_core_coverage_installs_parquet_engine() -> None:
    assert "pyarrow" in workflow_parity._agi_core_combined_profile()[0].argv


def test_agi_gui_coverage_lists_all_root_view_tests() -> None:
    run_block = _agi_gui_run_block()
    listed_tests: set[str] = set()
    for token in re.findall(r"test/test_view[^\s\\]+\.py", run_block):
        if "*" in token:
            listed_tests.update(path.as_posix() for path in Path().glob(token))
        else:
            listed_tests.add(token)
    expected_tests = {path.as_posix() for path in Path("test").glob("test_view*.py")}

    missing = sorted(expected_tests - listed_tests)
    extra = sorted(listed_tests - expected_tests)

    assert not missing and not extra, (
        f"Local agi-gui job is out of sync with root test_view files; "
        f"missing={missing}, extra={extra}"
    )


def test_agi_gui_coverage_includes_notebook_colab_support_helper() -> None:
    run_block = _agi_gui_run_block()

    assert "test/test_notebook_colab_support.py" in run_block
    assert "test/test_notebook_demo.py" in run_block


def test_agi_gui_coverage_includes_first_proof_and_notebook_import_helpers() -> None:
    run_block = _agi_gui_run_block()

    assert "test/test_first_proof_wizard.py" in run_block
    assert "test/test_notebook_import_doctor.py" in run_block


def test_agi_gui_coverage_includes_robot_contracts() -> None:
    run_block = _agi_gui_run_block()

    assert "test/test_agilab_widget_robot_matrix.py" in run_block
    assert "test/test_ui_robot_action_contract.py" in run_block


def test_agi_gui_coverage_includes_pages_lib_package_tests() -> None:
    run_block = _agi_gui_run_block()

    assert "src/agilab/lib/agi-gui/test" in run_block


def test_agi_gui_coverage_includes_pytorch_playground_app_surface_regressions() -> None:
    run_block = _agi_gui_run_block()

    assert "test/test_pytorch_playground_app.py" in run_block


def test_agi_gui_coverage_includes_reuse_catalog_regressions() -> None:
    run_block = _agi_gui_run_block()

    assert "test/test_reuse_catalog.py" in run_block


def test_agi_gui_coverage_includes_about_agilab_helpers() -> None:
    run_block = _agi_gui_run_block()

    assert "test/test_about_agilab_helpers.py" in run_block


def test_agi_gui_coverage_includes_core_ui_runtime_helpers() -> None:
    run_block = _agi_gui_run_block()

    assert "test/test_action_execution.py" in run_block
    assert "test/test_import_guard.py" in run_block
    assert "test/test_logging_utils.py" in run_block
    assert "test/test_page_bundle_registry.py" in run_block
    assert "test/test_runtime_diagnostics.py" in run_block
    assert "test/test_snippet_registry.py" in run_block


def test_agi_gui_coverage_includes_cluster_doctor_helpers() -> None:
    run_block = _agi_gui_run_block()

    assert "test/test_cluster_flight_validation.py" in run_block
    assert "test/test_cluster_lan_discovery.py" in run_block


def test_agi_gui_coverage_includes_dag_execution_helpers() -> None:
    run_block = _agi_gui_run_block()

    assert "test/test_dag_execution_adapters.py" in run_block
    assert "test/test_dag_execution_registry.py" in run_block
    assert "test/test_dag_run_engine.py" in run_block


def test_agi_gui_coverage_includes_workflow_contract_helpers() -> None:
    run_block = _agi_gui_run_block()

    assert "test/test_evidence_graph.py" in run_block
    assert "test/test_multi_app_dag_draft.py" in run_block
    assert "test/test_multi_app_dag_templates.py" in run_block
    assert "test/test_workflow_run_manifest.py" in run_block
    assert "test/test_workflow_runtime_contract.py" in run_block


def test_agi_gui_coverage_includes_pipeline_run_controls() -> None:
    run_block = _agi_gui_run_block()

    assert "test/test_pipeline_ai_support.py" in run_block
    assert "test/test_pipeline_page_state.py" in run_block
    assert "test/test_pipeline_recipe_memory.py" in run_block
    assert "test/test_pipeline_run_controls.py" in run_block


def test_agi_gui_coverage_includes_orchestrate_page_support() -> None:
    run_block = _agi_gui_run_block()

    assert "test/test_orchestrate_page_support.py" in run_block


def test_agi_gui_coverage_explicit_test_files_exist() -> None:
    run_block = _agi_gui_run_block()
    explicit_tests: set[Path] = set()
    for line in run_block.splitlines():
        token = line.strip().removesuffix("\\").strip()
        if not token.startswith("test/") or "*" in token:
            continue
        explicit_tests.add(Path(token))

    missing = sorted(path.as_posix() for path in explicit_tests if not path.is_file())

    assert not missing, f"The coverage plan references missing explicit test files: {missing}"


def test_agi_gui_coverage_includes_tracking_facade() -> None:
    run_block = _agi_gui_run_block()

    assert "test/test_tracking.py" in run_block


def test_agi_gui_coverage_includes_orchestrate_page_state() -> None:
    run_block = _agi_gui_run_block()

    assert "test/test_orchestrate_page_state.py" in run_block


def test_agi_gui_coverage_includes_analysis_page_helpers() -> None:
    run_block = _agi_gui_run_block()

    assert "test/test_analysis_page_helpers.py" in run_block


def test_agi_gui_coverage_includes_support_parity_helpers() -> None:
    run_block = _agi_gui_run_block()

    assert "test/test_agent_config_and_capabilities.py" in run_block
    assert "test/test_agent_run.py" in run_block
    assert "test/test_agent_trace.py" in run_block
    assert "test/test_agent_tool_safety.py" in run_block
    assert "test/test_app_surface.py" in run_block
    assert "test/test_audience_bridges.py" in run_block
    assert "test/test_code_editor_support.py" in run_block
    assert "test/test_env_file_utils.py" in run_block
    assert "test/test_environment_health.py" in run_block
    assert "test/test_kubernetes_job.py" in run_block
    assert "test/test_lightning_evidence.py" in run_block
    assert "test/test_security_check.py" in run_block
    assert "test/test_secret_uri.py" in run_block
    assert "test/test_ui_public_bind_guard.py" in run_block
    assert "test/test_venv_linker.py" in run_block
    assert "test/test_workflow_ui.py" in run_block


def test_agi_gui_coverage_includes_direct_generation_and_selector_tests() -> None:
    run_block = _agi_gui_run_block()

    assert "test/test_generated_actions.py" in run_block
    assert "test/test_page_project_selector.py" in run_block


def test_agi_gui_coverage_includes_report_helper_regressions() -> None:
    run_block = _agi_gui_run_block()

    assert "test/test_*_report.py" in run_block


def test_agi_gui_report_wildcard_covers_all_report_tests() -> None:
    run_block = _agi_gui_run_block()
    assert "test/test_*_report.py" in run_block

    listed_tests: set[str] = set()
    for token in re.findall(r"test/test_[^\s\\]+_report\.py", run_block):
        if "*" in token:
            listed_tests.update(path.as_posix() for path in Path().glob(token))
        else:
            listed_tests.add(token)

    report_tests = {path.as_posix() for path in Path("test").glob("test_*_report.py")}
    assert "test/test_run_diff_evidence_report.py" in report_tests
    assert "test/test_ci_artifact_harvest_report.py" in report_tests

    missing = sorted(report_tests - listed_tests)
    extra = sorted(listed_tests - report_tests)

    assert not missing and not extra, (
        f"Local agi-gui report wildcard is out of sync; "
        f"missing={missing}, extra={extra}"
    )


def test_agi_gui_coverage_excludes_workflow_policy_tests() -> None:
    run_block = _agi_gui_run_block()
    assert "test/test_*_workflow.py" not in run_block


def test_codecov_config_enforces_project_and_patch_coverage_floor() -> None:
    import yaml

    config = yaml.safe_load(CODECOV_CONFIG_PATH.read_text(encoding="utf-8"))
    status = config["coverage"]["status"]
    # A tolerance below the target would allow a green status below the minimum.
    assert status["project"]["default"] == {"target": "95%", "threshold": "0%"}
    assert status["patch"]["default"] == {"target": "75%", "threshold": "5%"}
    for flag in ("agi-env", "agi-node", "agi-cluster", "agi-core", "agi-gui", "agi-web"):
        check = status["project"][flag]
        assert check["target"] == "95%"
        assert check["threshold"] == "0%"
        assert check["flags"] == [flag]
        assert check["informational"] is False
        assert check["if_not_found"] == "failure"
        assert flag in config["flags"]
    assert config["flags"]["agi-web"]["paths"] == ["src/agilab/lib/agi-web"]



def _flag_routes_source(path: PurePosixPath, prefixes: tuple[str, ...]) -> bool:
    """Match configured literal prefixes as Codecov's processed report does."""
    return any(path.as_posix().startswith(prefix) for prefix in prefixes)


def test_agi_gui_flag_routes_canonical_sources_and_legacy_forwarding_targets() -> None:
    """Coverage follows real app modules rather than their former flat names."""
    import yaml

    config = yaml.safe_load(CODECOV_CONFIG_PATH.read_text(encoding="utf-8"))
    gui_paths = tuple(config["flags"]["agi-gui"]["paths"])
    app_root = Path("src/agilab")
    canonical_sources = {
        PurePosixPath(path.as_posix())
        for package in ("orchestrate", "pipeline", "ui", "about_page", "notebooks")
        for path in (app_root / package).rglob("*.py")
    }
    assert canonical_sources, "The canonical GUI source inventory must not be empty"

    # Parse declarations only: importing a shim could activate product dependencies
    # or SDK-selected workers. Explicitly retained entrypoints must keep covering
    # their declared implementation after relocation. Incidental prefix matches
    # do not transfer ownership of shared implementations into the GUI flag.
    forwarding_targets: dict[PurePosixPath, PurePosixPath] = {}
    for shim in app_root.glob("*.py"):
        shim_path = PurePosixPath(shim.as_posix())
        if shim_path.as_posix() not in gui_paths:
            continue
        tree = ast.parse(shim.read_text(encoding="utf-8"), filename=str(shim))
        for statement in tree.body:
            if not isinstance(statement, ast.Assign):
                continue
            if not any(
                isinstance(target, ast.Name) and target.id == "_TARGET_MODULE"
                for target in statement.targets
            ):
                continue
            target = statement.value
            assert isinstance(target, ast.Constant) and isinstance(target.value, str), (
                f"{shim} must declare its forwarding target as a module name"
            )
            forwarding_targets[shim_path] = PurePosixPath(
                "src", *target.value.split(".")
            ).with_suffix(".py")
    assert forwarding_targets, "Explicitly retained GUI forwarding shims must stay routed"
    missing_targets = {
        str(shim): str(target)
        for shim, target in forwarding_targets.items()
        if not Path(target).is_file() or not _flag_routes_source(target, gui_paths)
    }
    missing_sources = sorted(
        str(path) for path in canonical_sources if not _flag_routes_source(path, gui_paths)
    )
    assert not missing_targets and not missing_sources, (
        f"agi-gui drops canonical sources: {missing_sources}; "
        f"legacy forwarding targets: {missing_targets}"
    )


def test_agi_gui_flag_paths_exist_and_exclude_sdk_and_shared_web_sources() -> None:
    import yaml

    config = yaml.safe_load(CODECOV_CONFIG_PATH.read_text(encoding="utf-8"))
    gui_paths = tuple(config["flags"]["agi-gui"]["paths"])
    assert gui_paths
    assert all(Path(path).exists() for path in gui_paths), (
        "Remove stale GUI paths when their legacy module no longer exists"
    )
    for excluded in (
        PurePosixPath("src/agilab/core"),
        PurePosixPath("src/agilab/lib/agi-web"),
        PurePosixPath("src/agilab/apps"),
    ):
        assert not _flag_routes_source(excluded, gui_paths)
        assert not any(
            PurePosixPath(prefix) == excluded or excluded in PurePosixPath(prefix).parents
            for prefix in gui_paths
        ), (
            f"agi-gui must not absorb separately gated sources under {excluded}"
        )

@pytest.mark.parametrize(
    ("source", "expected"),
    (
        ("src/agilab/ui/page_bootstrap.py", True),
        ("src/agilab/orchestrate_page_support.py", True),
        ("src/agilab/pipeline_runtime.py", True),
        ("src/agilab/ui_public_bind_guard.py", True),
        ("src/agilab/core/agi-env/src/agi_env/app_env.py", False),
        ("src/agilab/lib/agi-web/src/agi_web/python_ui.py", False),
        ("src/agilab/apps/builtin/weather_forecast_project/src/weather_forecast/weather_forecast.py", False),
    ),
)
def test_gui_flag_prefix_selection_includes_flat_ui_aliases_without_absorbing_other_layers(
    source: str, expected: bool
) -> None:
    import yaml

    config = yaml.safe_load(CODECOV_CONFIG_PATH.read_text(encoding="utf-8"))
    gui_paths = tuple(config["flags"]["agi-gui"]["paths"])

    if expected:
        assert Path(source).is_file(), "Positive cases must be existing GUI entrypoints"
    assert _flag_routes_source(PurePosixPath(source), gui_paths) is expected


def test_gui_source_inventory_rejects_stale_config_without_canonical_targets(
    tmp_path: Path, monkeypatch
) -> None:
    import yaml

    stale = tmp_path / "stale_gui_flag_config.yml"
    stale.write_text(
        yaml.safe_dump(
            {
                "flags": {
                    "agi-gui": {
                        "paths": [
                            "src/agilab/lib/agi-gui",
                            "src/agilab/orchestrate_page_support.py",
                        ]
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setitem(globals(), "CODECOV_CONFIG_PATH", stale)

    with pytest.raises(AssertionError, match="agi-gui drops canonical sources") as failure:
        test_agi_gui_flag_routes_canonical_sources_and_legacy_forwarding_targets()
    assert "src/agilab/orchestrate/orchestrate_page_support.py" in str(failure.value)


def test_gui_explicit_forwarder_guard_rejects_a_target_relocated_outside_flag(
    tmp_path: Path, monkeypatch
) -> None:
    import yaml

    app_root = tmp_path / "src" / "agilab"
    packages = ("orchestrate", "pipeline", "ui", "about_page", "notebooks")
    for package in packages:
        source = app_root / package / "covered.py"
        source.parent.mkdir(parents=True)
        source.write_text("value = 1\n", encoding="utf-8")
    target = app_root / "security" / "relocated_guard.py"
    target.parent.mkdir()
    target.write_text("value = 2\n", encoding="utf-8")
    shim = app_root / "retained_entrypoint.py"
    shim.write_text(
        '_TARGET_MODULE = "agilab.security.relocated_guard"\n', encoding="utf-8"
    )
    config = tmp_path / "gui_flag_config.yml"
    config.write_text(
        yaml.safe_dump(
            {
                "flags": {
                    "agi-gui": {
                        "paths": [
                            *(f"src/agilab/{package}" for package in packages),
                            "src/agilab/retained_entrypoint.py",
                        ]
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setitem(globals(), "CODECOV_CONFIG_PATH", config)

    with pytest.raises(AssertionError, match="legacy forwarding targets") as failure:
        test_agi_gui_flag_routes_canonical_sources_and_legacy_forwarding_targets()
    assert "canonical sources: []" in str(failure.value)
    assert "src/agilab/security/relocated_guard.py" in str(failure.value)


def test_local_coverage_uses_real_subprocess_and_gui_core_evidence():
    commands = workflow_parity._agi_gui_profile()
    assert "coverage-gui-observed-core.xml" in str(commands)
    assert "3.14t" in str(commands)
    assert "3.12" in str(commands)
    assert not Path(".github/workflows/coverage.yml").exists()
