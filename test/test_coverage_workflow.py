from __future__ import annotations

import ast
from configparser import ConfigParser
import importlib.util
from pathlib import Path, PurePosixPath
import re
import shlex
import sys

import pytest


WORKFLOW_PATH = Path(".github/workflows/coverage.yml")
CODECOV_CONFIG_PATH = Path("codecov.yml")
AGI_ENV_COVERAGE_CONFIG = Path(".coveragerc.agi-env")
AGI_CORE_COVERAGE_CONFIG = Path(".coveragerc.agi-core")
SHARD_PLAN_PATH = Path("tools/coverage_shard_plan.py")
# Pinned identity of Codecov's public OpenPGP signing certificate.
CODECOV_UPLOADER_SIGNING_FINGERPRINT = "27034E7FDB850E0BBC2C62FF806BB28AED779869"


def _workflow_text() -> str:
    return WORKFLOW_PATH.read_text(encoding="utf-8")


def _agi_gui_run_block() -> str:
    return _run_block("Run agi-gui coverage chunk", "Archive agi-gui chunk coverage") + _agi_gui_static_args_text()


def _agi_gui_combine_block() -> str:
    return _run_block("Combine agi-gui coverage", "Write agi-gui coverage XML")


def _agi_env_run_block() -> str:
    return _run_block("Run agi-env coverage", "Upload agi-env coverage")


def _agi_core_run_block() -> str:
    return _run_block("Run agi-node + agi-cluster coverage", "Upload agi-node coverage")


def _run_block(start_name: str, end_name: str) -> str:
    workflow_text = _workflow_text()
    start_marker = f"      - name: {start_name}"
    end_marker = f"      - name: {end_name}"
    start = workflow_text.index(start_marker)
    end = workflow_text.index(end_marker, start)
    return workflow_text[start:end]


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


def _step_block(step_name: str) -> str:
    workflow_text = _workflow_text()
    start_marker = f"      - name: {step_name}"
    start = workflow_text.index(start_marker)
    next_step = workflow_text.find("\n      - name:", start + len(start_marker))
    if next_step == -1:
        next_step = len(workflow_text)
    return workflow_text[start:next_step]


def test_core_coverage_runs_shared_core_suite_once_for_node_and_cluster() -> None:
    workflow_text = _workflow_text()

    assert "  agi-core:" in workflow_text
    assert "Run agi-node + agi-cluster coverage" in workflow_text
    assert "--source=agi_node,agi_cluster" in workflow_text
    assert workflow_text.count("src/agilab/core/test") == 1
    assert workflow_text.count("src/agilab/core/agi-cluster/test") == 1
    assert "coverage-agi-node.xml" in workflow_text
    assert "coverage-agi-cluster.xml" in workflow_text
    assert "      - agi-core" in workflow_text
    assert "      - agi-node" not in workflow_text
    assert "      - agi-cluster" not in workflow_text


def test_core_coverage_uses_importlib_import_mode_for_src_layout() -> None:
    run_block = _agi_core_run_block()

    assert "--import-mode=importlib" in run_block
    assert "--rcfile=.coveragerc.agi-core" in run_block


def test_coverage_requires_explicit_manual_qualification() -> None:
    import yaml
    workflow = yaml.safe_load(_workflow_text())
    assert set(workflow.get("on", workflow.get(True))) == {"workflow_dispatch"}


def test_agi_env_coverage_installs_native_ui_source_dependency() -> None:
    run_block = _agi_env_run_block()

    assert "--with-editable ./src/agilab/lib/agi-web" in run_block
    assert "--with streamlit" not in run_block


def test_agi_env_coverage_uses_configured_source_directory() -> None:
    run_block = _agi_env_run_block()
    pytest_command = run_block.split("python -m pytest", 1)[1].split(
        "src/agilab/core/agi-env/test", 1
    )[0]
    args = shlex.split(pytest_command.replace("\\\n", " "))
    assert [arg for arg in args if arg == "--cov" or arg.startswith("--cov=")] == [
        "--cov"
    ]
    assert f"--cov-config={AGI_ENV_COVERAGE_CONFIG}" in args

    config = ConfigParser()
    config.read(AGI_ENV_COVERAGE_CONFIG, encoding="utf-8")
    assert config["run"]["source"].split() == ["src/agilab/core/agi-env/src/agi_env"]


def test_agi_env_coverage_excludes_ipython_signature_compatibility_line() -> None:
    config_text = AGI_ENV_COVERAGE_CONFIG.read_text(encoding="utf-8")

    assert r"_tb_kwargs\['theme_name'\] = 'NoColor'" in config_text
    assert "if _module is not None:" in config_text


def test_agi_core_coverage_excludes_defensive_compat_shim_fallback() -> None:
    config_text = AGI_CORE_COVERAGE_CONFIG.read_text(encoding="utf-8")

    assert "if _module is not None:" in config_text


def test_agi_core_coverage_installs_parquet_engine() -> None:
    run_block = _agi_core_run_block()

    assert run_block.count("--with fastparquet") == 3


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
        f"coverage.yml agi-gui job is out of sync with root test_view files; "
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


def test_agi_web_has_dedicated_coverage_job_and_badge_input() -> None:
    workflow_text = _workflow_text()
    run_block = _step_block("Run agi-web coverage")
    upload_block = _step_block("Upload agi-web coverage to Codecov")
    archive_block = _step_block("Archive agi-web coverage XML")

    assert "  agi-web:" in workflow_text
    assert '--with-editable "./src/agilab/lib/agi-web[notebook]"' in run_block
    assert "--cov=agi_web" in run_block
    assert "coverage-agi-web.xml" in run_block
    assert "src/agilab/lib/agi-web/test" in run_block
    assert "flags: agi-web" in upload_block
    assert "coverage-agi-web-xml" in archive_block
    assert "      - agi-web" in workflow_text
    assert "./merged-coverage/coverage-agi-web.xml" in workflow_text


def test_agi_gui_coverage_includes_pytorch_playground_app_surface_regressions() -> None:
    run_block = _agi_gui_run_block()

    assert "test/test_pytorch_playground_app.py" in run_block


def test_agi_gui_coverage_includes_reuse_catalog_regressions() -> None:
    run_block = _agi_gui_run_block()

    assert "test/test_reuse_catalog.py" in run_block


def test_agi_gui_coverage_uses_parallel_chunk_matrix_profile() -> None:
    run_block = _agi_gui_run_block()
    combine_block = _agi_gui_combine_block()
    xml_step = _step_block("Write agi-gui coverage XML")
    junit_upload = _step_block("Upload JUnit results")
    timing_step = _step_block("Write agi-gui timing report")
    timing_upload = _step_block("Upload agi-gui timing report")

    assert "tools/coverage_shard_plan.py write" in run_block
    assert "tools/coverage_shard_plan.py print-args" in run_block
    assert "test-results/coverage-agi-gui-shards/plan.json" in run_block
    assert 'mapfile -t pytest_args < "$RUNNER_TEMP/agi-gui-${label}.args"' in run_block
    assert 'run_gui_chunk "$label" "${pytest_args[@]}"' in run_block
    assert "execute_page or experiment_page or pipeline_page_project_selectbox" in run_block
    assert "not (execute_page or experiment_page or pipeline_page_project_selectbox)" in run_block
    assert "${{ matrix.chunk }}" in run_block
    assert "--append" not in run_block
    assert "--parallel-mode" in run_block
    assert 'test-results/coverage-agi-gui-${label}.db' in run_block
    assert '"coverage", "combine", "--keep"' in combine_block
    assert "python -m coverage xml" in xml_step
    assert "--cov=src/agilab" not in run_block
    assert "test-results/junit-agi-gui-*.xml" in junit_upload
    assert "tools/coverage_timing_report.py test-results/junit-agi-gui-*.xml" in timing_step
    assert "test-results/coverage-agi-gui-timing.md" in timing_step
    assert "test-results/coverage-agi-gui-timing.json" in timing_step
    assert 'cat test-results/coverage-agi-gui-timing.md >> "$GITHUB_STEP_SUMMARY"' in timing_step
    assert "coverage-gui-timing-report" in timing_upload
    assert "retention-days: 14" in timing_upload


def test_agi_gui_coverage_installs_ui_viz_and_notebook_extras_in_clean_ci_env() -> None:
    run_block = _agi_gui_run_block() + _step_block("Write agi-gui coverage XML")

    assert run_block.count("--extra ui") >= 2
    assert run_block.count("--extra viz") >= 2

    chunk_function = re.search(
        r"(?ms)^\s*run_gui_chunk\(\)\s*\{(.*?)^\s*\}",
        _agi_gui_run_block(),
    )
    assert chunk_function is not None
    uv_command = re.search(
        r"(?ms)^\s*timeout\s+\S+\s+uv\s+(.*?)\bpython\s+-m\s+coverage\s+run\b",
        chunk_function.group(1),
    )
    assert uv_command is not None
    uv_args = shlex.split(uv_command.group(1).replace("\\\n", " "), comments=True)
    assert "--group=test-ui" in uv_args or ("--group", "test-ui") in zip(
        uv_args, uv_args[1:]
    ), "source UI coverage chunks require the optional test-ui dependency group"
    assert "--extra=notebook" in uv_args or ("--extra", "notebook") in zip(
        uv_args, uv_args[1:]
    ), "source GUI chunks execute real notebook widget tests and require the notebook extra"


def test_agi_gui_general_coverage_installs_source_ui_test_dependencies() -> None:
    general_branch = re.search(
        r'(?ms)^\s*if\s+\[\s*"\$label"\s*=\s*general\s*\];\s*then(.*?)^\s*fi\b',
        _agi_gui_run_block(),
    )
    assert general_branch is not None
    uv_command = re.search(
        r"(?m)^\s*timeout\s+\S+\s+uv\s+([^\n]*?)\bpython\s+-m\s+tools\.testing\.root_test_runner\b",
        general_branch.group(1).replace("\\\n", " "),
    )
    assert uv_command is not None
    uv_args = shlex.split(uv_command.group(1).replace("\\\n", " "), comments=True)
    assert "--group=test-ui" in uv_args or ("--group", "test-ui") in zip(
        uv_args, uv_args[1:]
    ), "general coverage runs source UI tests and requires the test-ui dependency group"
    assert "--extra=notebook" in uv_args or ("--extra", "notebook") in zip(
        uv_args, uv_args[1:]
    ), "general source tests include notebook workflows and require the notebook extra"
    assert "--extra=observability" in uv_args or ("--extra", "observability") in zip(
        uv_args, uv_args[1:]
    ), "native observability tests require the declared optional exporter extra"
    assert re.search(
        r"\btools\.testing\.root_test_runner\s+--unclassified\b",
        general_branch.group(1),
    )


def test_agi_gui_general_ci_deadlines_cover_local_parity_budget() -> None:
    spec = importlib.util.spec_from_file_location(
        "workflow_parity_coverage_budget_contract", Path("tools/workflow_parity.py")
    )
    assert spec and spec.loader
    parity = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = parity
    spec.loader.exec_module(parity)

    general_branch = re.search(
        r'(?ms)^\s*if\s+\[\s*"\$label"\s*=\s*general\s*\];\s*then(.*?)^\s*fi\b',
        _agi_gui_run_block(),
    )
    assert general_branch is not None
    shell_limits = re.findall(
        r"^\s*timeout\s+(\d+)([smh])\s+uv\b", general_branch.group(1), re.MULTILINE
    )
    units = {"s": 1, "m": 60, "h": 3600}
    budgets = [int(amount) * units[unit] for amount, unit in shell_limits]
    local = [seconds for _, seconds in parity._agi_gui_specialized_coverage_steps("general")]
    assert len(budgets) == len(local)
    for hosted, required in zip(budgets, local, strict=True):
        assert hosted >= required
    shell_seconds = sum(budgets)

    gui_header = _workflow_text().split("\n  agi-gui:\n", 1)[1].split("\n    strategy:", 1)[0]
    job_timeout = re.search(r"(?m)^\s*timeout-minutes:\s*(.+)$", gui_header)
    assert job_timeout is not None
    value = job_timeout.group(1).strip()
    if value.isdecimal():
        job_minutes = int(value)
    else:
        conditional = re.fullmatch(
            r"\$\{\{\s*matrix\.chunk\s*==\s*'([^']+)'\s*&&\s*(\d+)\s*\|\|\s*(\d+)\s*\}\}",
            value,
        )
        assert conditional is not None
        job_minutes = int(conditional.group(2 if conditional.group(1) == "general" else 3))
    assert job_minutes * 60 >= shell_seconds + 5 * 60, (
        "The job must leave setup and diagnostic artifact time outside the test deadline"
    )


def test_agi_gui_coverage_parallelizes_chunks_before_combining() -> None:
    workflow_text = _workflow_text()

    assert "  agi-gui-combine:" in workflow_text
    assert "strategy:" in workflow_text
    assert "fail-fast: false" in workflow_text
    for chunk in ("support", "pipeline", "robots", "pages-flow", "pages-rest", "views", "reports"):
        assert f"          - {chunk}" in workflow_text
    assert "coverage-agi-gui-chunk-${{ matrix.chunk }}" in workflow_text
    assert "coverage-gui-junit-${{ matrix.chunk }}" in workflow_text
    assert "pattern: coverage-agi-gui-chunk-*" in workflow_text
    assert "pattern: coverage-gui-junit-*" in workflow_text
    assert "      - agi-gui-combine" in workflow_text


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

    assert not missing, f"coverage.yml references missing explicit test files: {missing}"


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
        f"coverage.yml agi-gui report wildcard is out of sync; "
        f"missing={missing}, extra={extra}"
    )


def test_agi_gui_coverage_excludes_workflow_policy_tests() -> None:
    run_block = _agi_gui_run_block()
    assert "test/test_*_workflow.py" not in run_block


def test_codecov_uploads_are_blocking_coverage_publication_gates() -> None:
    upload_steps = [
        "Upload agi-env coverage to Codecov",
        "Upload agi-node coverage to Codecov",
        "Upload agi-cluster coverage to Codecov",
        "Upload agi-gui coverage to Codecov",
        "Upload agi-web coverage to Codecov",
        "Upload repo-wide agilab coverage to Codecov",
    ]

    for step_name in upload_steps:
        block = _step_block(step_name)

        assert "uses: codecov/codecov-action@" in block
        assert "# v7.1.1" in block
        assert "continue-on-error: true" not in block
        assert "fail_ci_if_error: true" in block


def test_repo_wide_codecov_file_list_has_no_whitespace_tokens() -> None:
    block = _step_block("Upload repo-wide agilab coverage to Codecov")
    match = re.search(r"\n          files: (?P<files>\S+)\n", block)

    assert match is not None
    files = match.group("files")
    expected_files = [
        "./merged-coverage/coverage-agi-env.xml",
        "./merged-coverage/coverage-agi-node.xml",
        "./merged-coverage/coverage-agi-cluster.xml",
        "./merged-coverage/coverage-agi-gui.xml",
        "./merged-coverage/coverage-agi-web.xml",
        "./merged-coverage/coverage-gui-observed-core.xml",
    ]

    assert files.split(",") == expected_files
    assert all(token == token.strip() for token in files.split(","))


def test_codecov_uploads_import_verification_key_before_blocking_upload() -> None:
    workflow_text = _workflow_text()
    upload_steps = [
        ("Import Codecov uploader key for agi-env", "Upload agi-env coverage to Codecov"),
        ("Import Codecov uploader key for agi-node", "Upload agi-node coverage to Codecov"),
        ("Import Codecov uploader key for agi-cluster", "Upload agi-cluster coverage to Codecov"),
        ("Import Codecov uploader key for agi-gui", "Upload agi-gui coverage to Codecov"),
        ("Import Codecov uploader key for agi-web", "Upload agi-web coverage to Codecov"),
        ("Import Codecov uploader key for repo-wide upload", "Upload repo-wide agilab coverage to Codecov"),
    ]

    for import_step_name, upload_step_name in upload_steps:
        import_marker = f"      - name: {import_step_name}"
        upload_marker = f"      - name: {upload_step_name}"
        assert workflow_text.index(import_marker) < workflow_text.index(upload_marker)

        import_block = _step_block(import_step_name)
        upload_block = _step_block(upload_step_name)
        import_if_lines = [line.strip() for line in import_block.splitlines() if line.strip().startswith("if:")]
        upload_if_lines = [line.strip() for line in upload_block.splitlines() if line.strip().startswith("if:")]

        assert import_if_lines == upload_if_lines
        assert "shell: bash" in import_block
        assert "set -euo pipefail" in import_block
        assert "https://uploader.codecov.io/verification.gpg" in import_block
        assert "gpg --batch --import" in import_block
        assert f"gpg --batch --list-keys {CODECOV_UPLOADER_SIGNING_FINGERPRINT}" in import_block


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


def test_coverage_artifacts_have_short_retention_for_cost_control() -> None:
    for step_name in (
        "Archive agi-env coverage XML",
        "Archive agi-node coverage XML",
        "Archive agi-cluster coverage XML",
        "Archive agi-gui chunk coverage",
        "Upload agi-gui chunk JUnit",
        "Upload JUnit results",
        "Archive agi-gui coverage XML",
        "Archive agi-web coverage XML",
    ):
        block = _step_block(step_name)

        assert "uses: actions/upload-artifact@" in block
        assert "# v7" in block
        assert "retention-days: 3" in block

def test_codecov_waits_for_all_component_and_aggregate_uploads() -> None:
    """A partial component report must not trigger an early PR notification."""
    config = CODECOV_CONFIG_PATH.read_text(encoding="utf-8")
    uploads = len(re.findall(r"uses: codecov/codecov-action@", _workflow_text()))
    assert uploads > 1
    assert re.search(rf"codecov:\n  notify:\n    after_n_builds: {uploads}\n", config)
    assert re.search(rf"comment:\n  after_n_builds: {uploads}\n", config)
    assert "workflow_dispatch:" in _workflow_text()

def test_coverage_includes_isolated_general_tests_and_standalone_demo_processes():
    workflow = _workflow_text()
    combine = _agi_gui_combine_block()
    for name in ("general", "demos", "builtin"):
        assert f"          - {name}" in workflow
        assert f'"{name}"' in combine
        assert f"--coverage-data-file=test-results/coverage-agi-gui-{name}.db" in workflow
    assert "tools.testing.root_test_runner --unclassified" in workflow
    assert "tools.testing.root_test_runner --demos" in workflow
    assert "AGILAB_FREE_THREADING_PYTHON=" in workflow
    assert "--coverage-config=.coveragerc.demo-resources" in workflow
    assert "patch = subprocess" in Path(".coveragerc.demo-resources").read_text()
    assert 'src/agilab/demos/resources/*/tests.py' in CODECOV_CONFIG_PATH.read_text()



def test_demo_coverage_interpreter_survives_uv_command_exit():
    workflow = _workflow_text()
    assert "python -m venv --copies --without-pip" in workflow
    assert 'uv pip sync --python "$RUNNER_TEMP/coverage-free-threaded/bin/python"' in workflow
    assert 'export AGILAB_FREE_THREADING_PYTHON="$RUNNER_TEMP/coverage-free-threaded/bin/python"' in workflow
    assert "python tools/builtin_app_tests.py" in workflow



def test_aggregate_retains_core_observations_from_gui_suites():
    workflow = _workflow_text()
    combine = _step_block("Write agi-gui coverage XML")
    assert "--include='*/agi_node/*,*/agi_cluster/*,*/agi_env/*'" in combine
    assert "-o coverage-gui-observed-core.xml" in combine
    assert "            coverage-gui-observed-core.xml" in _step_block("Archive agi-gui coverage XML")
    assert "./merged-coverage/coverage-gui-observed-core.xml" in workflow
    # The component upload still uses its own bounded report.
    assert "files: ./coverage-agi-gui.xml" in workflow



def test_free_threaded_coverage_install_uses_versioned_hash_lock():
    chunk = _step_block("Run agi-gui coverage chunk")
    assert "--require-hashes --no-build .github/requirements/ci-free-threaded-coverage.txt" in chunk
    assert "uv.lock" not in chunk
    assert ".github/requirements/ci-free-threaded-coverage.txt" in Path("tools/workflow_parity.py").read_text()
    requirements = Path(".github/requirements/ci-free-threaded-coverage.txt").read_text()
    assert "coverage==7.16.1" in requirements
    assert "--hash=sha256:" in requirements



def test_optional_evidence_suites_use_their_supported_runtimes():
    import tomllib

    chunk = _step_block("Run agi-gui coverage chunk")
    source = Path("src/agilab/examples/telemetry_features/preview_telemetry_features.py").read_text()
    metadata = source.split("# ///")[1].splitlines()[1:]
    contract = tomllib.loads("\n".join(line.removeprefix("# ") for line in metadata))
    assert contract["requires-python"] == ">=3.12,<3.13"
    assert "--no-project --python 3.12" in chunk
    for dependency in contract["dependencies"]:
        assert f"--with '{dependency}'" in chunk
    assert "--with 'tiktoken==0.14.0'" in chunk
    assert "--junitxml=test-results/junit-agi-gui-demos-telemetry.xml" in chunk
    assert "test/test_telemetry_feature_evidence.py" in chunk


def test_hosted_root_and_general_coverage_prepare_browser_before_consuming_it():
    import yaml
    from tools.workflow_parity import _native_browser_test_prerequisite

    root = yaml.safe_load(Path(".github/workflows/root-test-suite.yml").read_text())
    steps = root["jobs"]["root-tests"]["steps"]
    script = next(step["run"] for step in steps if step.get("name") == "Run the root test suite")
    coverage = _step_block("Run agi-gui coverage chunk")
    general = coverage.split('if [ "$label" = general ]; then', 1)[1].split("exit 0", 1)[0]
    prepare, _ = _native_browser_test_prerequisite()
    for body in (script, general):
        commands = [shlex.split(line) for line in body.replace("\\\n", " ").splitlines()]
        commands = [args[2:] if args[:1] == ["timeout"] else args for args in commands]
        preparation = commands.index(prepare)
        consumer = next(i for i, cmd in enumerate(commands) if "tools.testing.root_test_runner" in cmd)
        assert preparation < consumer
        args = commands[consumer]
        assert ("--with", "playwright") in zip(args, args[1:])


def test_general_coverage_checkout_materializes_lfs_for_fresh_clone_proof():
    import yaml

    workflow = yaml.safe_load(_workflow_text())
    checkout = next(step for step in workflow['jobs']['agi-gui']['steps'] if step.get('name') == 'Checkout')
    assert checkout['with']['lfs'] == "${{ matrix.chunk == 'general' }}"
    root_suite = yaml.safe_load(Path('.github/workflows/root-test-suite.yml').read_text())
    root_checkout = next(step for step in root_suite['jobs']['root-tests']['steps'] if step.get('name') == 'Checkout')
    assert root_checkout['with']['lfs'] is True



def test_demo_environment_uses_every_tested_bundles_requirements():
    chunk = _step_block("Run agi-gui coverage chunk")
    assert "for test_file in src/agilab/demos/resources/*/tests.py" in chunk
    assert 'demo_requirements+=(--with-requirements "$requirements")' in chunk
    assert '"${demo_requirements[@]}"' in chunk

def test_complete_codecov_report_is_uploaded_before_badge_freshness_gate():
    import yaml
    jobs = yaml.safe_load(Path(".github/workflows/coverage.yml").read_text())["jobs"]
    steps = jobs["agilab"]["steps"]
    names = [step["name"] for step in steps]
    upload = names.index("Upload repo-wide agilab coverage to Codecov")
    badge_check = names.index("Verify committed badges are up to date")
    assert upload < badge_check
    assert steps[upload]["with"]["fail_ci_if_error"] is True
    assert steps[badge_check]["run"] == "git diff --exit-code -- badges/"
    assert not steps[badge_check].get("continue-on-error", False)
