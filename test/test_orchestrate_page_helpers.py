from __future__ import annotations

import ast
import builtins
from concurrent.futures import ThreadPoolExecutor
import importlib
import importlib.util
import json
from importlib.machinery import ModuleSpec
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path, PosixPath
from types import SimpleNamespace
import types

import pytest
from agi_web.python_view_session import UIError
from agi_web.testing import AppTest

pytestmark = pytest.mark.usefixtures("streamlit_loopback_config")

REPO_ROOT = Path(__file__).resolve().parents[1]


class _CaptureCodeSink:
    def __init__(self) -> None:
        self.calls: list[tuple[tuple[object, ...], dict[str, object]]] = []

    def code(self, *args: object, **kwargs: object) -> None:
        self.calls.append((args, kwargs))

    def __call__(self, *args: object, **kwargs: object) -> None:
        self.calls.append((args, kwargs))


class _NotebookExpanderStreamlit:
    def __init__(self, *, fail_on_info: bool = False) -> None:
        self.session_state: dict[str, str] = {}
        self.captions: list[str] = []
        self.expanders: list[tuple[str, bool]] = []
        self.infos: list[str] = []
        self.downloads: list[tuple[str, dict[str, object]]] = []
        self._fail_on_info = fail_on_info

    def expander(self, label: str, *, expanded: bool = False):
        self.expanders.append((label, expanded))
        return self

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        return False

    def caption(self, message: str) -> None:
        self.captions.append(message)

    def info(self, message: str) -> None:
        if self._fail_on_info:
            raise AssertionError("download render should not show the empty-state info")
        self.infos.append(message)

    def download_button(self, label: str, **kwargs: object) -> None:
        self.downloads.append((label, kwargs))


def _import_agilab_module(module_name: str):
    src_root = Path(__file__).resolve().parents[1] / "src"
    package_root = src_root / "agilab"
    src_root_str = str(src_root)
    package_root_str = str(package_root)
    if src_root_str not in sys.path:
        sys.path.insert(0, src_root_str)
    pkg = types.ModuleType("agilab")
    pkg.__path__ = [package_root_str]
    pkg.__file__ = str(package_root / "__init__.py")
    pkg.__package__ = "agilab"
    spec = ModuleSpec("agilab", loader=None, is_package=True)
    spec.submodule_search_locations = [package_root_str]
    pkg.__spec__ = spec
    sys.modules["agilab"] = pkg
    importlib.invalidate_caches()
    return importlib.import_module(module_name)


def _prime_current_agilab_package() -> None:
    src_root = Path(__file__).resolve().parents[1] / "src"
    package_root = src_root / "agilab"
    src_root_str = str(src_root)
    package_root_str = str(package_root)
    if src_root_str not in sys.path:
        sys.path.insert(0, src_root_str)
    pkg = types.ModuleType("agilab")
    pkg.__path__ = [package_root_str]
    pkg.__file__ = str(package_root / "__init__.py")
    pkg.__package__ = "agilab"
    spec = ModuleSpec("agilab", loader=None, is_package=True)
    spec.submodule_search_locations = [package_root_str]
    pkg.__spec__ = spec
    sys.modules["agilab"] = pkg


_ORCHESTRATE_PAGE_HELPERS_MODULE = None
_ORCHESTRATE_MODULE = None


def _load_orchestrate_page_helpers_module():
    global _ORCHESTRATE_PAGE_HELPERS_MODULE
    if _ORCHESTRATE_PAGE_HELPERS_MODULE is not None:
        return _ORCHESTRATE_PAGE_HELPERS_MODULE
    _prime_current_agilab_package()
    module_path = Path("src/agilab/orchestrate_page_helpers.py")
    spec = importlib.util.spec_from_file_location(
        "agilab_orchestrate_page_helpers_tests", module_path
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    _ORCHESTRATE_PAGE_HELPERS_MODULE = module
    return module


def _load_orchestrate_page_helpers_module_with_import_failures(
    monkeypatch, names_to_fail: set[str]
):
    src_root = Path(__file__).resolve().parents[1] / "src"
    package_root = src_root / "agilab"
    src_root_str = str(src_root)
    package_root_str = str(package_root)
    if src_root_str not in sys.path:
        sys.path.insert(0, src_root_str)
    pkg = sys.modules.get("agilab")
    if pkg is None or not hasattr(pkg, "__path__"):
        pkg = types.ModuleType("agilab")
        pkg.__path__ = [package_root_str]
        sys.modules["agilab"] = pkg
    else:
        package_path = list(pkg.__path__)
        if package_root_str not in package_path:
            pkg.__path__ = [package_root_str, *package_path]

    for name in names_to_fail:
        sys.modules.pop(name, None)

    real_import = builtins.__import__
    real_import_module = importlib.import_module

    def _fake_import(name, globals=None, locals=None, fromlist=(), level=0):
        if name in names_to_fail:
            exc = ModuleNotFoundError(f"forced missing {name}")
            exc.name = name
            raise exc
        return real_import(name, globals, locals, fromlist, level)

    def _fake_import_module(name, package=None):
        if name in names_to_fail:
            exc = ModuleNotFoundError(f"forced missing {name}")
            exc.name = name
            raise exc
        return real_import_module(name, package)

    monkeypatch.setattr(builtins, "__import__", _fake_import)
    monkeypatch.setattr(importlib, "import_module", _fake_import_module)

    module_path = Path("src/agilab/orchestrate_page_helpers.py")
    spec = importlib.util.spec_from_file_location(
        "agilab_orchestrate_page_helpers_fallback_tests", module_path
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _load_orchestrate_module():
    global _ORCHESTRATE_MODULE
    if _ORCHESTRATE_MODULE is not None:
        return _ORCHESTRATE_MODULE
    _prime_current_agilab_package()
    module_path = Path("src/agilab/pages/2_ORCHESTRATE.py")
    spec = importlib.util.spec_from_file_location(
        "agilab_orchestrate_page_tests", module_path
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    _ORCHESTRATE_MODULE = module
    return module


def _load_orchestrate_module_with_mixed_checkout(monkeypatch, stale_root: Path):
    src_root = Path(__file__).resolve().parents[1] / "src"
    src_root_str = str(src_root)
    if src_root_str not in sys.path:
        sys.path.insert(0, src_root_str)
    pkg = types.ModuleType("agilab")
    pkg.__path__ = [str(stale_root)]
    pkg.__file__ = str(stale_root / "__init__.py")
    pkg.__package__ = "agilab"
    spec_pkg = ModuleSpec("agilab", loader=None, is_package=True)
    spec_pkg.submodule_search_locations = [str(stale_root)]
    pkg.__spec__ = spec_pkg
    monkeypatch.setitem(sys.modules, "agilab", pkg)

    module_path = Path("src/agilab/pages/2_ORCHESTRATE.py")
    spec = importlib.util.spec_from_file_location(
        "agilab_orchestrate_page_importerror_tests", module_path
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


orchestrate_page_support = _import_agilab_module("agilab.orchestrate_page_support")


def test_orchestrate_readiness_cards_use_compact_path_captions(tmp_path):
    module = _load_orchestrate_module()

    project_root = tmp_path / "apps" / "demo_project"
    manager_venv = project_root / ".venv"

    assert module._compact_path_caption(manager_venv) == ".venv in demo_project"
    assert (
        module._compact_data_share_caption(f"3 files in {tmp_path / 'export' / 'demo'}")
        == "3 files"
    )
    assert module._compact_path_caption("short status") == "short status"


def test_orchestrate_args_codec_imports_are_app_scoped_and_restore_process_state(
    tmp_path: Path,
    monkeypatch,
) -> None:
    module = _load_orchestrate_module()

    def _build_app(project: str):
        app_root = tmp_path / f"{project}_project"
        app_src = app_root / "src"
        app_src.mkdir(parents=True)
        settings_file = app_src / "app_settings.toml"
        settings_file.write_text("", encoding="utf-8")
        (app_src / f"{project}.py").write_text(
            "\n".join(
                [
                    "from pathlib import Path",
                    f"PROJECT = {project!r}",
                    "def load_args_payload(_path):",
                    "    return {'project': PROJECT, 'loaded': True}",
                    "def persist_args_payload(args, path):",
                    "    Path(path).write_text(PROJECT, encoding='utf-8')",
                    "    return {'project': PROJECT, **args}",
                    "",
                ]
            ),
            encoding="utf-8",
        )
        return SimpleNamespace(
            active_app=app_root,
            app=f"{project}_project",
            app_settings_file=settings_file,
        )

    alpha_env = _build_app("alpha")
    beta_env = _build_app("beta")
    sentinel = types.ModuleType("alpha")
    sentinel.PROJECT = "sentinel"
    monkeypatch.setitem(sys.modules, "alpha", sentinel)
    original_path = list(sys.path)

    def _exercise(env, project: str):
        loaded = module._load_args_payload_via_codec(env)
        persisted = module._persist_args_payload_via_codec(env, {"value": project})
        return loaded, persisted, Path(env.app_settings_file).read_text(encoding="utf-8")

    with ThreadPoolExecutor(max_workers=2) as executor:
        alpha_future = executor.submit(_exercise, alpha_env, "alpha")
        beta_future = executor.submit(_exercise, beta_env, "beta")
        alpha_result = alpha_future.result(timeout=5)
        beta_result = beta_future.result(timeout=5)

    assert alpha_result == (
        {"project": "alpha", "loaded": True},
        {"project": "alpha", "value": "alpha"},
        "alpha",
    )
    assert beta_result == (
        {"project": "beta", "loaded": True},
        {"project": "beta", "value": "beta"},
        "beta",
    )
    assert sys.path == original_path
    assert sys.modules["alpha"] is sentinel
    assert str(alpha_env.active_app / "src") not in sys.path
    assert str(beta_env.active_app / "src") not in sys.path


def test_orchestrate_args_codec_returns_none_for_apps_without_hooks(
    tmp_path: Path,
) -> None:
    module = _load_orchestrate_module()
    app_root = tmp_path / "plain_project"
    (app_root / "src").mkdir(parents=True)
    settings_file = app_root / "src" / "app_settings.toml"
    settings_file.write_text("", encoding="utf-8")
    env = SimpleNamespace(
        active_app=app_root,
        app="plain_project",
        app_settings_file=settings_file,
    )

    assert module._load_args_payload_via_codec(env) is None
    assert module._persist_args_payload_via_codec(env, {"value": 1}) is None


def test_orchestrate_workplan_chunk_rendering_accepts_rich_chunk_records():
    module = _load_orchestrate_module()

    assert module._workplan_chunk_partition_and_size(
        ("trajectory_a", 12, "worker", "file", "sat", "orbit", "start", "end", "meta"),
        fallback_label="fallback",
    ) == ("trajectory_a", 12)
    assert module._workplan_chunk_partition_and_size(
        {"partition": "trajectory_b", "work_items": 9, "ignored": "metadata"},
        fallback_label="fallback",
    ) == ("trajectory_b", 9)
    assert module._workplan_chunk_partition_and_size(
        ("trajectory_c",),
        fallback_label="fallback",
    ) == ("trajectory_c", "?")


def test_orchestrate_deployment_log_cache_stays_separate_from_run_log(monkeypatch):
    module = _load_orchestrate_module()
    fake_st = SimpleNamespace(session_state={"log_text": "run log after execute"})
    monkeypatch.setattr(module, "st", fake_st)

    sink = _CaptureCodeSink()
    module._refresh_deployment_log(sink, ["deploy line 1", "", "deploy line 2"])

    assert fake_st.session_state["log_text"] == "run log after execute"
    assert (
        fake_st.session_state[module.DEPLOYMENT_LOG_CACHE_KEY]
        == "deploy line 1\ndeploy line 2"
    )
    assert sink.calls[-1][0][0] == "deploy line 1\ndeploy line 2"


def test_page_helpers_rerun_fragment_or_app_falls_back_on_streamlit_api_error():
    module = _load_orchestrate_page_helpers_module()
    calls: list[tuple[str, object | None]] = []

    def _rerun(*, scope=None):
        calls.append(("rerun", scope))
        if scope == "fragment":
            raise UIError("bad scope")

    module.rerun_fragment_or_app(_rerun, UIError)

    assert calls == [("rerun", "fragment"), ("rerun", None)]


def test_page_helpers_fallback_loader_handles_missing_support_imports(monkeypatch):
    module = _load_orchestrate_page_helpers_module_with_import_failures(
        monkeypatch,
        {"agilab.orchestrate_page_support", "agilab.orchestrate_support"},
    )

    payload: dict[str, object] = {}
    module.init_session_state(payload, {"answer": 42})

    assert payload["answer"] == 42
    resolved = module.resolve_share_candidate("clustershare", "/home/agi")
    assert resolved.name == "clustershare"
    assert str(resolved).endswith("/home/agi/clustershare")
    assert module.configured_cluster_share_matches(
        resolved,
        cluster_share_path="clustershare",
        home_abs="/home/agi",
    )
    assert module.looks_like_shared_path(Path("/mnt/share"), Path("/repo")) is True


def test_orchestrate_page_raises_mixed_checkout_error(monkeypatch, tmp_path):
    stale_root = tmp_path / "stale" / "agilab"
    stale_root.mkdir(parents=True)

    with pytest.raises(ImportError, match="Mixed AGILAB checkout detected"):
        _load_orchestrate_module_with_mixed_checkout(monkeypatch, stale_root)


def test_profile_report_uses_current_provider_and_handles_missing_extra(monkeypatch):
    module = _load_orchestrate_module()
    messages = []
    state = {"env": SimpleNamespace(python_version="3.14.6")}
    monkeypatch.setattr(module, "st", SimpleNamespace(session_state=state, info=messages.append))
    provider = SimpleNamespace(ProfileReport=lambda df, minimal: (df, minimal))
    monkeypatch.setitem(sys.modules, "data_profiling", provider)
    assert module.generate_profile_report("sample") == ("sample", True)
    monkeypatch.setitem(sys.modules, "data_profiling", None)
    assert module.generate_profile_report("missing") is None
    assert "fg-data-profiling" in messages[-1]


def test_orchestrate_stats_report_is_disabled_on_unsupported_python_versions():
    module = _load_orchestrate_module()

    for version in ("3.12.11", "3.13.14", "3.14.6"):
        assert module.profile_report_disabled_reason_for_python(version) == ""
    for version in ("3.11", "3.15"):
        assert "requires Python" in module.profile_report_disabled_reason_for_python(version)

    execute_source = Path("src/agilab/orchestrate/orchestrate_execute.py").read_text(
        encoding="utf-8"
    )
    assert "stats_button_enabled" in execute_source
    assert "disabled=not stats_button_enabled" in execute_source


def test_page_helpers_delegate_scheduler_worker_and_safe_eval(monkeypatch):
    module = _load_orchestrate_page_helpers_module()
    captured = {}

    def _fake_scheduler(value, *, is_valid_ip, on_error):
        captured["scheduler"] = (value, is_valid_ip("127.0.0.1"))
        on_error("scheduler-error")
        return "scheduler"

    def _fake_workers(value, *, is_valid_ip, on_error, default_workers=None):
        captured["workers"] = (value, is_valid_ip("127.0.0.1"), default_workers)
        on_error("workers-error")
        return {"127.0.0.1": 2}

    def _fake_safe_eval(expression, expected_type, error_message, *, on_error):
        captured["safe_eval"] = (expression, expected_type, error_message)
        on_error("safe-eval-error")
        return 7

    monkeypatch.setattr(module, "_parse_and_validate_scheduler_impl", _fake_scheduler)
    monkeypatch.setattr(module, "_parse_and_validate_workers_impl", _fake_workers)
    monkeypatch.setattr(module, "_safe_eval_impl", _fake_safe_eval)

    errors: list[str] = []
    assert (
        module.parse_and_validate_scheduler(
            "127.0.0.1:9000",
            is_valid_ip=lambda ip: ip == "127.0.0.1",
            on_error=errors.append,
        )
        == "scheduler"
    )
    assert module.parse_and_validate_workers(
        "127.0.0.1:2",
        is_valid_ip=lambda ip: ip == "127.0.0.1",
        on_error=errors.append,
        default_workers={"a": 1},
    ) == {"127.0.0.1": 2}
    assert module.safe_eval("1 + 1", int, "bad", on_error=errors.append) == 7

    assert captured["scheduler"] == ("127.0.0.1:9000", True)
    assert captured["workers"] == ("127.0.0.1:2", True, {"a": 1})
    assert captured["safe_eval"] == ("1 + 1", int, "bad")
    assert errors == ["scheduler-error", "workers-error", "safe-eval-error"]


def test_page_helpers_delegate_state_log_and_install_wrappers(monkeypatch, tmp_path):
    module = _load_orchestrate_page_helpers_module()
    captured: dict[str, object] = {}

    monkeypatch.setattr(
        module,
        "_init_session_state_impl",
        lambda session_state, defaults: session_state.update(defaults),
    )
    monkeypatch.setattr(
        module,
        "_clear_log_impl",
        lambda session_state: session_state.clear(),
    )
    monkeypatch.setattr(
        module,
        "_update_log_impl",
        lambda *args, **kwargs: captured.setdefault("update_log", (args, kwargs)),
    )
    monkeypatch.setattr(
        module,
        "_append_log_lines_impl",
        lambda *args, **kwargs: captured.setdefault("append_log_lines", (args, kwargs)),
    )
    monkeypatch.setattr(
        module, "_log_indicates_install_failure_impl", lambda lines: lines == ["failed"]
    )
    monkeypatch.setattr(
        module,
        "_clear_cached_distribution_impl",
        lambda load_distribution_fn: load_distribution_fn(),
    )
    monkeypatch.setattr(
        module,
        "_clear_mount_table_cache_impl",
        lambda mount_table: mount_table.cache_clear(),
    )
    monkeypatch.setattr(
        module,
        "_resolve_share_candidate_impl",
        lambda path_value, home_abs, *, path_type=Path: path_type(home_abs)
        / str(path_value),
    )
    monkeypatch.setattr(
        module,
        "_display_log_impl",
        lambda *args, **kwargs: captured.setdefault("display_log", (args, kwargs)),
    )
    monkeypatch.setattr(
        module,
        "_toggle_select_all_impl",
        lambda session_state: session_state.__setitem__("all", True),
    )
    monkeypatch.setattr(
        module,
        "_update_select_all_impl",
        lambda session_state: session_state.__setitem__("updated", True),
    )
    monkeypatch.setattr(
        module,
        "_capture_dataframe_preview_state_impl",
        lambda session_state: {"preview": dict(session_state)},
    )
    monkeypatch.setattr(
        module,
        "_restore_dataframe_preview_state_impl",
        lambda session_state, payload: session_state.update(payload),
    )
    monkeypatch.setattr(
        module, "_is_app_installed_impl", lambda env: getattr(env, "ready", False)
    )
    monkeypatch.setattr(
        module,
        "_app_install_status_impl",
        lambda env: {"ready": getattr(env, "ready", False)},
    )

    session_state = {"x": 1}
    module.init_session_state(session_state, {"answer": 42})
    assert session_state["answer"] == 42
    module.clear_log(session_state)
    assert session_state == {}

    traceback_state = {"active": True}
    module.update_log(
        session_state,
        "placeholder",
        "message",
        max_lines=10,
        cluster_verbose=1,
        traceback_state=traceback_state,
        strip_ansi_fn=str,
        is_dask_shutdown_noise_fn=lambda _line: False,
        log_display_max_lines=50,
        live_log_min_height=120,
    )
    module.reset_traceback_skip(traceback_state)
    assert traceback_state["active"] is False

    module.append_log_lines(
        [],
        "payload",
        cluster_verbose=1,
        traceback_state={"active": False},
        is_dask_shutdown_noise_fn=lambda _line: False,
    )
    assert module.log_indicates_install_failure(["failed"]) is True

    query_params: dict[str, object] = {}
    module.set_active_app_query_param(
        query_params, "demo_project", streamlit_api_exception=UIError
    )
    assert query_params["active_app"] == "demo_project"

    calls = {"distribution": 0, "mount": 0}
    module.clear_cached_distribution(
        lambda: calls.__setitem__("distribution", calls["distribution"] + 1)
    )
    module.clear_mount_table_cache(
        SimpleNamespace(
            cache_clear=lambda: calls.__setitem__("mount", calls["mount"] + 1)
        )
    )
    assert calls == {"distribution": 1, "mount": 1}

    assert module.resolve_share_candidate("clustershare", "/home/agi") == Path(
        "/home/agi/clustershare"
    )
    assert module.configured_cluster_share_matches(
        Path("/home/agi/clustershare"),
        cluster_share_path="clustershare",
        home_abs="/home/agi",
    )
    assert (
        module.benchmark_display_date(tmp_path / "missing", "already-set")
        == "already-set"
    )

    module.display_log(
        "stdout",
        "stderr",
        session_state={},
        strip_ansi_fn=str,
    )
    toggle_state: dict[str, object] = {}
    module.toggle_select_all(toggle_state)
    module.update_select_all(toggle_state)
    assert toggle_state == {"all": True, "updated": True}

    preview = module.capture_dataframe_preview_state({"a": 1})
    restored: dict[str, object] = {}
    module.restore_dataframe_preview_state(restored, {"restored": 1})
    assert preview == {"preview": {"a": 1}}
    assert restored == {"restored": 1}
    assert module.is_app_installed(SimpleNamespace(ready=True)) is True
    assert module.app_install_status(SimpleNamespace(ready=True)) == {"ready": True}

    assert "update_log" in captured
    assert "append_log_lines" in captured
    assert "display_log" in captured


def test_orchestrate_action_elapsed_status_updates_non_widget_state():
    module = _load_orchestrate_page_helpers_module()
    ticks = iter([100.0, 103.4, 166.0])
    captions: list[str] = []
    placeholder = SimpleNamespace(caption=captions.append)
    session_state: dict[str, object] = {}

    started = module.start_action_elapsed(
        session_state,
        "demo_action",
        monotonic_fn=lambda: next(ticks),
    )
    assert started == 100.0
    assert session_state["demo_action__elapsed_seconds"] == 0.0

    elapsed = module.update_action_elapsed_status(
        placeholder,
        session_state,
        "demo_action",
        "RUN",
        started_monotonic=started,
        monotonic_fn=lambda: next(ticks),
    )
    assert elapsed == pytest.approx(3.4)
    assert captions[-1] == "RUN: running for 3s"

    finished = module.finish_action_elapsed(
        placeholder,
        session_state,
        "demo_action",
        "RUN",
        started_monotonic=started,
        monotonic_fn=lambda: next(ticks),
    )
    assert finished == pytest.approx(66.0)
    assert session_state["demo_action__elapsed_seconds"] == pytest.approx(66.0)
    assert captions[-1] == "RUN: completed in 1m 6s"


def test_orchestrate_action_label_case_policy_is_explicit():
    support = _import_agilab_module("agilab.orchestrate_page_support")

    assert support.ORCHESTRATE_ACTION_LABELS == {
        "deploy_workers": "Deploy scheduler & workers",
        "check_distribute": "CHECK distribute",
        "run": "RUN",
        "run_benchmark": "RUN benchmark",
        "run_workflow": "RUN orchestration",
        "run_load_export": "Run -> Load -> Export",
        "load_output": "Load output",
        "delete_output": "Delete output",
        "confirm_delete": "Confirm delete",
        "undo_last_delete": "Undo last delete",
        "stats_report": "STATS report",
        "export_dataframe": "EXPORT dataframe",
        "refresh_lan_discovery": "Refresh LAN discovery",
        "build_cluster_plan": "Build cluster plan",
        "start_service": "START service",
        "submit_job": "SUBMIT job",
        "status_service": "STATUS service",
        "health_gate": "HEALTH gate",
        "export_snapshot": "EXPORT snapshot",
        "stop_service": "STOP service",
    }


def test_page_helpers_looks_like_shared_path_delegates_project_root(
    monkeypatch, tmp_path
):
    module = _load_orchestrate_page_helpers_module()
    captured = {}

    def _fake_impl(path, *, project_root):
        captured["value"] = (path, project_root)
        return True

    monkeypatch.setattr(module, "_looks_like_shared_path_impl", _fake_impl)

    candidate = tmp_path / "clustershare"
    project_root = tmp_path / "repo"

    assert module.looks_like_shared_path(candidate, project_root) is True
    assert captured["value"] == (candidate, project_root)


def test_page_helpers_import_fallback_raises_when_local_specs_are_missing():
    original_spec = importlib.util.spec_from_file_location

    with pytest.MonkeyPatch.context() as mp:

        def _page_support_missing(name, location, *args, **kwargs):
            if name == "agilab_orchestrate_page_support_fallback":
                return None
            return original_spec(name, location, *args, **kwargs)

        mp.setattr(importlib.util, "spec_from_file_location", _page_support_missing)
        with pytest.raises(ModuleNotFoundError, match="orchestrate_page_support"):
            _load_orchestrate_page_helpers_module_with_import_failures(
                mp, {"agilab.orchestrate_page_support"}
            )

    with pytest.MonkeyPatch.context() as mp:

        def _support_missing(name, location, *args, **kwargs):
            if name == "agilab_orchestrate_support_fallback":
                return None
            return original_spec(name, location, *args, **kwargs)

        mp.setattr(importlib.util, "spec_from_file_location", _support_missing)
        with pytest.raises(ModuleNotFoundError, match="orchestrate_support"):
            _load_orchestrate_page_helpers_module_with_import_failures(
                mp, {"agilab.orchestrate_support"}
            )


def test_orchestrate_page_support_snippet_and_mode_helpers():
    env = SimpleNamespace(apps_path="/tmp/apps", app="demo_project")

    install_snippet = orchestrate_page_support.build_install_snippet(
        env=env,
        verbose=2,
        mode=7,
        scheduler='"127.0.0.1:8786"',
        workers="{'127.0.0.1': 1}",
        workers_data_path='"/tmp/share"',
    )
    run_snippet = orchestrate_page_support.build_run_snippet(
        env=env,
        verbose=3,
        run_mode=15,
        scheduler='"127.0.0.1:8786"',
        workers="{'127.0.0.1': 2}",
        workers_data_path='"/tmp/share"',
        rapids_enabled=True,
        benchmark_best_single_node=True,
        run_args={"foo": "bar", "n": 2},
    )
    distrib_snippet = orchestrate_page_support.build_distribution_snippet(
        env=env,
        verbose=1,
        scheduler="None",
        workers="None",
        args_serialized="",
    )

    assert 'APP = "demo_project"' in install_snippet
    assert "# Deploy scheduler & workers intentionally calls AGI.install." in install_snippet
    assert "reuses an already-ready local manager environment" in install_snippet
    assert "AGI.install(" in install_snippet
    assert "AGI.deploy" not in install_snippet
    assert "modes_enabled=7" in install_snippet
    assert 'workers_data_path="/tmp/share"' in install_snippet
    manager_install_snippet = orchestrate_page_support.build_manager_install_snippet(
        env=env,
        verbose=3,
        mode=7,
    )
    assert "Deploy scheduler & workers manager preinstall" in manager_install_snippet
    assert "modes_enabled=7" in manager_install_snippet
    assert "scheduler=None" in manager_install_snippet
    assert "workers=None" in manager_install_snippet
    assert "workers_data_path=None" in manager_install_snippet
    assert "RunRequest(" in run_snippet
    assert "mode=15" in run_snippet
    assert 'workflow_share_root="/tmp/share"' in run_snippet
    assert "rapids_enabled=True" in run_snippet
    assert "benchmark_best_single_node=True" in run_snippet
    assert 'RUN_PARAMS = json.loads(\'{"foo": "bar", "n": 2}\')' in run_snippet
    assert "get_distrib" in distrib_snippet
    assert "workers=None" in distrib_snippet
    assert ",\n        \n" not in distrib_snippet

    payload = orchestrate_page_support.serialize_args_payload(
        {"dataset": "flight/source", "limit": 5, "enabled": True}
    )
    assert payload == 'dataset="flight/source", limit=5, enabled=True'
    assert (
        orchestrate_page_support.optional_string_expr(True, "tcp://127.0.0.1:8786")
        == '"tcp://127.0.0.1:8786"'
    )
    assert orchestrate_page_support.optional_string_expr(False, "ignored") == "None"
    assert (
        orchestrate_page_support.optional_python_expr(True, {"127.0.0.1": 1})
        == "{'127.0.0.1': 1}"
    )
    assert (
        orchestrate_page_support.optional_python_expr(False, {"127.0.0.1": 1}) == "None"
    )

    run_mode = orchestrate_page_support.compute_run_mode(
        {"pool": True, "cython": True, "rapids": True},
        cluster_enabled=True,
    )
    assert run_mode == 15
    assert (
        orchestrate_page_support.describe_run_mode(run_mode, False)
        == "Run mode 15: rapids and dask and pool and cython"
    )
    assert (
        orchestrate_page_support.describe_run_mode([0, 7, 15], True)
        == "Run mode benchmark (selected modes: 0, 7, 15)"
    )
    assert orchestrate_page_support.order_benchmark_display_columns(
        ["order", "mode", "nodes", "node", "variant", "seconds"]
    ) == ["order", "variant", "nodes", "node", "mode", "seconds"]


def test_orchestrate_notebook_document_exports_current_recipe():
    module = _load_orchestrate_module()
    env = SimpleNamespace(app="demo_project", target="demo")
    snippets = [
        ("Deploy scheduler & workers", "print('install')\n"),
        ("RUN", "print('run')"),
    ]

    document = module._orchestrate_notebook_document(env, snippets)

    assert (
        module._orchestrate_snippet_state_key(env, "run")
        == "orchestrate:notebook_snippet:demo_project:run"
    )
    assert document["nbformat"] == 4
    assert document["nbformat_minor"] == 5
    assert document["metadata"]["agilab"]["schema"] == "agilab.orchestrate_notebook.v1"
    assert document["metadata"]["agilab"]["app"] == "demo_project"
    assert document["metadata"]["agilab"]["snippet_labels"] == ["Deploy scheduler & workers", "RUN"]
    assert any(
        "Notebook import remains on the WORKFLOW page" in "".join(cell["source"])
        for cell in document["cells"]
    )
    assert any(
        "Deploy scheduler & workers prepares manager/worker environments and RUN executes" in "".join(cell["source"])
        for cell in document["cells"]
    )
    assert any(
        "Deploy scheduler & workers uses the existing AGI.install API" in "".join(cell["source"])
        for cell in document["cells"]
    )
    code_cells = [cell for cell in document["cells"] if cell["cell_type"] == "code"]
    assert ["".join(cell["source"]) for cell in code_cells] == [
        "print('install')\n",
        "print('run')\n",
    ]


def test_orchestrate_notebook_document_mentions_distribute_only_when_present():
    module = _load_orchestrate_module()
    env = SimpleNamespace(app="demo_project", target="demo")

    document = module._orchestrate_notebook_document(
        env,
        [
            ("Deploy scheduler & workers", "print('install')"),
            ("CHECK distribute", "print('check')"),
            ("RUN", "print('run')"),
        ],
    )

    assert any(
        "CHECK distribute previews work" in "".join(cell["source"])
        for cell in document["cells"]
    )


def _async_orchestrate_notebook_recipe(module):
    env = SimpleNamespace(apps_path="/tmp/apps", app="demo_project", is_source_env=False)
    snippets = [
        (
            "Deploy scheduler & workers",
            module.build_install_snippet(
                env=env, verbose=1, mode=0, scheduler="None", workers="None",
                workers_data_path="None",
            ),
        ),
        (
            "CHECK distribute",
            module.build_distribution_snippet(
                env=env, verbose=1, scheduler="None", workers="None",
                args_serialized="data_in='/tmp/input', data_out='/tmp/output'",
            ),
        ),
        (
            "RUN",
            module.build_run_snippet(
                env=env, verbose=1, run_mode=0, scheduler="None", workers="None",
                run_args={"data_in": "/tmp/input", "data_out": "/tmp/output"},
            ),
        ),
    ]
    return snippets, module._orchestrate_notebook_document(env, snippets)


def test_orchestrate_notebook_awaits_all_async_cells_and_preserves_scripts():
    module = _load_orchestrate_module()
    snippets, document = _async_orchestrate_notebook_recipe(module)
    code_cells = [cell for cell in document["cells"] if cell["cell_type"] == "code"]

    assert len(code_cells) == 3
    for (_, snippet), cell in zip(snippets, code_cells, strict=True):
        compile(snippet, "orchestrate-script.py", "exec")
        assert snippet.endswith('if __name__ == "__main__":\n    asyncio.run(main())')
        source = "".join(cell["source"])
        assert source == snippet.rsplit('\nif __name__ == "__main__":', 1)[0] + "\nawait main()\n"
        compile(source, "orchestrate-notebook-cell", "exec", ast.PyCF_ALLOW_TOP_LEVEL_AWAIT)
        assert "asyncio.run(main())" not in source


@pytest.mark.parametrize(
    "source",
    [
        "print('plain Python')",
        "%%time\nprint('notebook magic')",
        "async def main():\n    print(",
        'def main():\n    return 1\nif __name__ == "__main__":\n    main()',
        'async def main():\n    return 1\nif __name__ == "__main__":\n    asyncio.run(other())',
        'async def main():\n    return 1\nif __name__ == "__main__":\n    asyncio.run(main())\nelse:\n    print("imported")',
        'async def main():\n    return 1\ntext = \'if __name__ == "__main__":\\n    asyncio.run(main())\'',
    ],
)
def test_orchestrate_notebook_preserves_other_entrypoints(source):
    assert _load_orchestrate_module()._orchestrate_notebook_source(source) == source


def _orchestrate_notebook_sdk_bootstrap():
    return '''import asyncio, sys, types
calls = []
class Request:
    def __init__(self, **kwargs):
        self.__dict__.update(kwargs)
class FakeAGI:
    @staticmethod
    async def install(env, **kwargs):
        await asyncio.sleep(0)
        calls.append(("install", kwargs))
        return "installed"
    @staticmethod
    async def get_distrib(env, **kwargs):
        await asyncio.sleep(0)
        calls.append(("get_distrib", kwargs))
        return "distributed"
    @staticmethod
    async def run(env, *, request):
        await asyncio.sleep(0)
        calls.append(("run", request.__dict__))
        return "ran"
for name in ("agi_cluster", "agi_cluster.agi_distributor", "agi_env", "agi_env.source", "agi_env.source.snippet_contract"):
    sys.modules[name] = types.ModuleType(name)
sys.modules["agi_cluster.agi_distributor"].AGI = FakeAGI
sys.modules["agi_cluster.agi_distributor"].RunRequest = Request
sys.modules["agi_cluster.agi_distributor"].StageRequest = Request
sys.modules["agi_env"].AgiEnv = Request
sys.modules["agi_env.source.snippet_contract"].require_supported_snippet_api = lambda api: None
'''


@pytest.mark.parametrize("preserve_state", [False, True])
def test_orchestrate_notebook_import_executes_edited_async_cells(preserve_state):
    from agilab.notebooks.notebook_pipeline_import import (
        build_lab_stages_preview,
        build_notebook_import_preflight,
        build_notebook_pipeline_import,
    )

    snippets, document = _async_orchestrate_notebook_recipe(_load_orchestrate_module())
    for cell in document["cells"]:
        if cell["cell_type"] == "code":
            # Author edits in the exported notebook must remain authoritative.
            source = "".join(cell["source"]).replace("/tmp/input", "/tmp/edited-input")
            source = source.replace("    print(res)", "    print('author edit', res)")
            cell["source"] = source.splitlines(keepends=True)
    original_document = json.dumps(document, sort_keys=True)
    imported = build_notebook_pipeline_import(notebook=document, source_notebook="orchestrate.ipynb")
    preflight = build_notebook_import_preflight(imported)
    assert not any(item["rule"] == "invalid_python_cell" for item in preflight["risks"])
    stages = build_lab_stages_preview(
        imported, module_name="demo", preserve_notebook_state=preserve_state
    )["demo"]
    assert len(stages) == (1 if preserve_state else 3)
    adapted_sources = (
        [cell["source"] for cell in stages[0]["NB_SOURCE_CELLS"]]
        if preserve_state else [stage["C"] for stage in stages]
    )
    for (_, script), adapted in zip(snippets, adapted_sources, strict=True):
        expected = script.rsplit('if __name__ == "__main__":', 1)[0] + "asyncio.run(main())\n"
        expected = expected.replace("/tmp/input", "/tmp/edited-input")
        expected = expected.replace("    print(res)", "    print('author edit', res)")
        assert adapted == expected
    assert json.dumps(document, sort_keys=True) == original_document
    program = _orchestrate_notebook_sdk_bootstrap() + "\n"
    for stage in stages:
        program += stage["C"] + "\n"
    program += """assert [name for name, _ in calls] == ["install", "get_distrib", "run"]
assert calls[1][1]["data_in"] == calls[2][1]["data_in"] == "/tmp/edited-input"
assert calls[1][1]["data_out"] == calls[2][1]["data_out"] == "/tmp/output"
print("imported stages awaited")
"""
    result = subprocess.run(
        [sys.executable, "-I", "-c", program], capture_output=True, text=True, timeout=30
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.count("author edit") == 3
    assert result.stdout.endswith("imported stages awaited\n")


@pytest.mark.parametrize(
    "source",
    [
        "",
        "print('plain Python')",
        "import asyncio\ndef main():\n    return 1\nawait main()",
        "import asyncio\nasync def main():\n    return 1\nawait other()",
        "import asyncio\nasync def main():\n    return 1\nawait main(1)",
        "async def main():\n    return 1\nawait main()",
        "import asyncio as aio\nasync def main():\n    return 1\nawait main()",
        "import asyncio\nasync def main():\n    return 1\nprint('keep'); await main()",
        "import asyncio\nasync def main():\n    return 1\nawait main()\nprint('after')",
        "import asyncio\nasync def main():\n    return 1\ntext = 'await main()'",
        "%%time\nawait main()",
    ],
)
def test_orchestrate_notebook_import_preserves_other_entrypoints(source):
    from agilab.notebooks.notebook_pipeline_import import _source_from_stage

    assert _source_from_stage({"source_lines": [source]}) == source


def test_orchestrate_notebook_async_cells_execute_in_fresh_ipython_kernel(tmp_path):
    nbformat = pytest.importorskip("nbformat")
    nbclient = pytest.importorskip("nbclient")
    pytest.importorskip("ipykernel")
    from jupyter_client import KernelManager
    from jupyter_client.kernelspec import KernelSpecManager

    _, document = _async_orchestrate_notebook_recipe(_load_orchestrate_module())
    # Test the actual exported SDK call sites while keeping deployment and user
    # configuration outside this event-loop regression.
    bootstrap = _orchestrate_notebook_sdk_bootstrap() + "\nassert asyncio.get_running_loop().is_running()\n"
    sources = ["".join(cell["source"]) for cell in document["cells"] if cell["cell_type"] == "code"]
    verify = '''assert [name for name, _ in calls] == ["install", "get_distrib", "run"]
assert calls[1][1]["data_in"] == calls[2][1]["data_in"] == "/tmp/input"
assert calls[1][1]["data_out"] == calls[2][1]["data_out"] == "/tmp/output"
print("all three exported async cells awaited")
'''
    notebook = nbformat.v4.new_notebook(
        cells=[nbformat.v4.new_code_cell(source) for source in [bootstrap, *sources, verify]]
    )
    kernel_name = "agilab-orchestrate-notebook-await-regression"
    spec_dir = tmp_path / "kernels" / kernel_name
    spec_dir.mkdir(parents=True)
    (spec_dir / "kernel.json").write_text(
        json.dumps({"argv": [sys.executable, "-I", "-m", "ipykernel_launcher", "-f", "{connection_file}"],
                    "display_name": "AGILAB notebook await regression", "language": "python"}),
        encoding="utf-8",
    )
    manager = KernelManager(
        kernel_name=kernel_name,
        kernel_spec_manager=KernelSpecManager(kernel_dirs=[str(spec_dir.parent)]),
    )
    kernel_env = {
        key: value for key, value in os.environ.items()
        if key not in {"PYTHONPATH", "PYTHONHOME", "IPYTHONDIR", "JUPYTER_CONFIG_DIR"}
    }
    kernel_env.update(IPYTHONDIR=str(tmp_path / "ipython"), JUPYTER_CONFIG_DIR=str(tmp_path / "jupyter"))
    try:
        result = nbclient.NotebookClient(
            notebook, km=manager, timeout=45, startup_timeout=45,
            resources={"metadata": {"path": str(tmp_path)}},
        ).execute(env=kernel_env)
    finally:
        if manager.has_kernel:
            manager.shutdown_kernel(now=True)
        manager.cleanup_resources()
    assert result.cells[-1].outputs[0].text.strip() == "all three exported async cells awaited"


def test_orchestrate_notebook_snippet_store_and_empty_render(monkeypatch):
    module = _load_orchestrate_module()
    fake_st = _NotebookExpanderStreamlit()
    monkeypatch.setattr(module, "st", fake_st)
    env = SimpleNamespace(target="fallback_project")

    module._store_orchestrate_notebook_snippet(env, "run", "print('run')")
    key = "orchestrate:notebook_snippet:fallback_project:run"
    assert fake_st.session_state[key] == "print('run')"

    module._store_orchestrate_notebook_snippet(env, "run", None)
    assert key not in fake_st.session_state

    module._render_orchestrate_notebook_expander(env)

    assert fake_st.expanders == [("Notebook", False)]
    assert fake_st.downloads == []
    assert fake_st.infos == [
        "No orchestration snippets are available yet. Configure Deploy scheduler & workers or RUN first."
    ]


def test_orchestrate_notebook_empty_render_mentions_distribute_when_worker_exists(
    monkeypatch, tmp_path
):
    module = _load_orchestrate_module()
    fake_st = _NotebookExpanderStreamlit()
    monkeypatch.setattr(module, "st", fake_st)
    worker_path = tmp_path / "src" / "demo_worker" / "demo_worker.py"
    worker_path.parent.mkdir(parents=True)
    worker_path.write_text("class DemoWorker: pass\n", encoding="utf-8")
    env = SimpleNamespace(target="fallback_project", worker_path=worker_path)

    module._render_orchestrate_notebook_expander(env)

    assert fake_st.infos == [
        "No orchestration snippets are available yet. Configure Deploy scheduler & workers, CHECK distribute, or RUN first."
    ]


def test_orchestrate_notebook_expander_downloads_available_snippets(monkeypatch):
    module = _load_orchestrate_module()
    fake_st = _NotebookExpanderStreamlit(fail_on_info=True)
    monkeypatch.setattr(module, "st", fake_st)
    env = SimpleNamespace(app="demo_project", target="fallback")
    module._store_orchestrate_notebook_snippet(env, "install", "print('install')")
    module._store_orchestrate_notebook_snippet(env, "distribution", "")
    module._store_orchestrate_notebook_snippet(env, "run", "print('run')")

    module._render_orchestrate_notebook_expander(env)

    assert fake_st.expanders == [("Notebook", False)]
    assert len(fake_st.downloads) == 1
    label, kwargs = fake_st.downloads[0]
    assert label == "Download orchestration notebook"
    assert kwargs["file_name"] == "demo_project_orchestrate.ipynb"
    assert kwargs["mime"] == "application/x-ipynb+json"
    assert kwargs["key"] == "orchestrate:notebook_download:demo_project"

    payload = json.loads(kwargs["data"].decode("utf-8"))
    assert payload["metadata"]["agilab"]["snippet_labels"] == ["Deploy scheduler & workers", "RUN"]
    code_sources = [
        "".join(cell["source"])
        for cell in payload["cells"]
        if cell["cell_type"] == "code"
    ]
    assert code_sources == ["print('install')\n", "print('run')\n"]
    assert fake_st.captions[-1] == "Includes: Deploy scheduler & workers, RUN"


def test_orchestrate_page_support_distribution_plan_helpers():
    workers = ["10.0.0.1-1", "10.0.0.2-1"]
    work_plan_metadata = [[("A", 2)], [("B", 3)]]
    work_plan = [[["a.csv"]], [["b.csv"]]]
    selection_key = orchestrate_page_support.workplan_selection_key("A", 0, 0)

    new_metadata, new_plan = orchestrate_page_support.reassign_distribution_plan(
        workers=workers,
        work_plan_metadata=work_plan_metadata,
        work_plan=work_plan,
        selections={selection_key: "10.0.0.2-1"},
    )
    assert new_metadata == [[], [("A", 2), ("B", 3)]]
    assert new_plan == [[], [["a.csv"], ["b.csv"]]]

    unchanged_metadata, unchanged_plan = (
        orchestrate_page_support.reassign_distribution_plan(
            workers=workers,
            work_plan_metadata=work_plan_metadata,
            work_plan=work_plan,
            selections={},
        )
    )
    assert unchanged_metadata == [[("A", 2)], [("B", 3)]]
    assert unchanged_plan == [[["a.csv"]], [["b.csv"]]]

    updated = orchestrate_page_support.update_distribution_payload(
        {"workers": {"127.0.0.1": 1}, "unchanged": True},
        target_args={"foo": "bar"},
        work_plan_metadata=[[("A", 1)]],
        work_plan=[[["a.csv"]]],
    )
    assert updated == {
        "workers": {"127.0.0.1": 1},
        "unchanged": True,
        "target_args": {"foo": "bar"},
        "work_plan_metadata": [[("A", 1)]],
        "work_plan": [[["a.csv"]]],
    }


def test_apply_distribution_plan_action_updates_distribution_tree_json(tmp_path):
    module = _load_orchestrate_module()
    dist_tree_path = tmp_path / "distribution_tree.json"
    dist_tree_path.write_text(
        json.dumps(
            {
                "workers": {"10.0.0.1": 1, "10.0.0.2": 1},
                "target_args": {"old": True},
                "work_plan_metadata": [[["A", 2]], [["B", 3]]],
                "work_plan": [[["a.csv"]], [["b.csv"]]],
                "keep": "unchanged",
            }
        ),
        encoding="utf-8",
    )
    workers = ["10.0.0.1-1", "10.0.0.2-1"]
    selection_key = orchestrate_page_support.workplan_selection_key("A", 0, 0)

    result = module._apply_distribution_plan_action(
        dist_tree_path=dist_tree_path,
        workers=workers,
        work_plan_metadata=[[["A", 2]], [["B", 3]]],
        work_plan=[[["a.csv"]], [["b.csv"]]],
        selections={selection_key: "10.0.0.2-1"},
        target_args={"new": "value"},
    )

    saved = json.loads(dist_tree_path.read_text(encoding="utf-8"))
    assert result.status == "success"
    assert result.title == "Distribution plan updated."
    assert saved["keep"] == "unchanged"
    assert saved["target_args"] == {"new": "value"}
    assert saved["work_plan_metadata"] == [[], [["A", 2], ["B", 3]]]
    assert saved["work_plan"] == [[], [["a.csv"], ["b.csv"]]]


def test_apply_distribution_plan_action_reports_missing_distribution_plan(tmp_path):
    module = _load_orchestrate_module()
    dist_tree_path = tmp_path / "missing.json"

    result = module._apply_distribution_plan_action(
        dist_tree_path=dist_tree_path,
        workers=["10.0.0.1-1"],
        work_plan_metadata=[[["A", 1]]],
        work_plan=[[["a.csv"]]],
        selections={},
        target_args={},
    )

    assert result.status == "error"
    assert result.title == "Distribution plan file does not exist."
    assert "CHECK distribute" in str(result.next_action)
    assert result.data["dist_tree_path"] == dist_tree_path


def test_apply_distribution_plan_action_reports_invalid_distribution_plan(tmp_path):
    module = _load_orchestrate_module()
    dist_tree_path = tmp_path / "distribution_tree.json"
    dist_tree_path.write_text("{bad json", encoding="utf-8")

    result = module._apply_distribution_plan_action(
        dist_tree_path=dist_tree_path,
        workers=["10.0.0.1-1"],
        work_plan_metadata=[[["A", 1]]],
        work_plan=[[["a.csv"]]],
        selections={},
        target_args={},
    )

    assert result.status == "error"
    assert result.title == "Distribution plan file is not valid JSON."
    assert "CHECK distribute" in str(result.next_action)


def test_apply_distribution_plan_action_reports_unserializable_payload(tmp_path):
    module = _load_orchestrate_module()
    dist_tree_path = tmp_path / "distribution_tree.json"
    original_payload = {
        "workers": {"10.0.0.1": 1},
        "target_args": {"old": True},
        "work_plan_metadata": [[["A", 1]]],
        "work_plan": [[["a.csv"]]],
    }
    dist_tree_path.write_text(json.dumps(original_payload), encoding="utf-8")

    result = module._apply_distribution_plan_action(
        dist_tree_path=dist_tree_path,
        workers=["10.0.0.1-1"],
        work_plan_metadata=[[["A", 1]]],
        work_plan=[[["a.csv"]]],
        selections={},
        target_args={"bad": object()},
    )

    assert result.status == "error"
    assert result.title == "Distribution plan could not be saved."
    assert json.loads(dist_tree_path.read_text(encoding="utf-8")) == original_payload


def test_orchestrate_page_support_log_filters_and_display_helpers():
    assert orchestrate_page_support.strip_ansi("\x1b[31merror\x1b[0m") == "error"
    assert orchestrate_page_support.is_dask_shutdown_noise("Stream is closed")
    assert orchestrate_page_support.is_dask_shutdown_noise(
        'File "/usr/local/lib/python3.11/site-packages/distributed/comm.py", line 1'
    )
    assert orchestrate_page_support.is_dask_shutdown_noise(
        "Traceback (most recent call last):"
    )

    text = "\n".join(
        ["normal message", "StreamClosedError", "another line", "stream is closed"]
    )
    assert (
        orchestrate_page_support.filter_noise_lines(text)
        == "normal message\nanother line"
    )

    block = "\n".join(f"line {i}" for i in range(1, 6))
    assert (
        orchestrate_page_support.format_log_block(block, newest_first=True, max_lines=3)
        == "line 5\nline 4\nline 3"
    )
    assert (
        orchestrate_page_support.format_log_block(
            block, newest_first=False, max_lines=3
        )
        == "line 3\nline 4\nline 5"
    )

    log = "\n".join(
        [
            "normal warning",
            "VIRTUAL_ENV=/tmp/.venv does not match the project environment path .venv",
            "final",
        ]
    )
    assert (
        orchestrate_page_support.filter_warning_messages(log) == "normal warning\nfinal"
    )
    assert not orchestrate_page_support.log_indicates_install_failure(
        ["all good", "installation complete"]
    )
    assert not orchestrate_page_support.log_indicates_install_failure(
        [
            "Remote command stderr: error: Permission denied (os error 13)",
            "Failed to update uv on 192.168.20.15 (skipping self update): Process exited with non-zero exit status 2",
            "None",
            "Process finished",
        ]
    )
    assert not orchestrate_page_support.log_indicates_install_failure(
        [
            "error: Self-update is only available for uv binaries installed via the standalone installation scripts.",
            "app.execution_support._raise_nonzero_process_result Command failed with exit code 2: uv --quiet self update",
            "app.deployment_prepare_support.prepare_local_env Failed to update uv (skipping self update): Command failed with exit code 2",
            "app.deployment_orchestration_support.deploy_application Installing flight_telemetry_project",
            "Process finished",
        ]
    )
    assert orchestrate_page_support.log_indicates_install_failure(
        ["TRACEBACK", "Command failed with exit code 1"]
    )
    assert orchestrate_page_support.log_indicates_install_failure(
        ["worker deploy failed: Process exited with non-zero exit status 2"]
    )
    assert orchestrate_page_support.log_indicates_install_failure(
        ["Worker 192.168.20.15 connect error: network is unreachable"]
    )

    buffer: list[str] = []
    state = {"active": False}
    orchestrate_page_support.append_log_lines(
        buffer,
        "\n".join(
            [
                "normal",
                "Traceback (most recent call last):",
                "stream is closed",
                "",
                "next",
            ]
        ),
        cluster_verbose=1,
        traceback_state=state,
    )
    assert buffer == ["normal", "next"]
    assert state["active"] is False

    sink = _CaptureCodeSink()
    session_state: dict[str, object] = {}
    traceback_state = {"active": False}
    for i in range(1, 5):
        orchestrate_page_support.update_log(
            session_state,
            sink,
            f"line {i}",
            max_lines=3,
            cluster_verbose=2,
            traceback_state=traceback_state,
            strip_ansi_fn=orchestrate_page_support.strip_ansi,
            is_dask_shutdown_noise_fn=orchestrate_page_support.is_dask_shutdown_noise,
            log_display_max_lines=2,
            live_log_min_height=160,
        )
    assert session_state["log_text"] == "line 2\nline 3\nline 4\n"
    assert sink.calls[-1][0][0] == "line 3\nline 4"

    warnings: list[str] = []
    errors: list[str] = []
    code_sink = _CaptureCodeSink()
    orchestrate_page_support.display_log(
        stdout="normal output\nwarning: deprecated option\n",
        stderr="",
        session_state={},
        strip_ansi_fn=orchestrate_page_support.strip_ansi,
        filter_warning_messages_fn=lambda value: value,
        format_log_block_fn=lambda value: value,
        warning_fn=warnings.append,
        error_fn=errors.append,
        code_fn=code_sink,
        log_display_height=300,
    )
    assert warnings == ["Warnings occurred during cluster installation:"]
    assert errors == []

    warnings.clear()
    errors.clear()
    code_sink = _CaptureCodeSink()
    orchestrate_page_support.display_log(
        stdout="",
        stderr="something failed",
        session_state={"log_text": "fallback log"},
        strip_ansi_fn=orchestrate_page_support.strip_ansi,
        filter_warning_messages_fn=lambda value: value,
        format_log_block_fn=lambda value: value,
        warning_fn=warnings.append,
        error_fn=errors.append,
        code_fn=code_sink,
        log_display_height=300,
    )
    assert warnings == []
    assert errors == ["Errors occurred during cluster installation:"]
    rendered_log = code_sink.calls[-1][0][0]
    assert "AGILAB compact log" in rendered_log
    assert "something failed" in rendered_log
    assert code_sink.calls[-1][1]["language"] == "text"


def test_orchestrate_page_support_dataframe_state_helpers():
    session_state: dict[str, object] = {
        "loaded_df": {"rows": 1},
        "loaded_graph": {"nodes": 3},
        "loaded_source_path": "/tmp/source.csv",
        "df_cols": ["a", "b"],
        "selected_cols": ["a"],
        "check_all": False,
        "_force_export_open": True,
        "dataframe_deleted": False,
        "export_col_0": True,
        "export_col_1": False,
    }
    captured = orchestrate_page_support.capture_dataframe_preview_state(session_state)
    assert captured["loaded_df"] == {"rows": 1}
    assert captured["df_cols"] == ["a", "b"]
    assert captured["selected_cols"] == ["a"]

    target: dict[str, object] = {}
    orchestrate_page_support.restore_dataframe_preview_state(
        target,
        payload={
            "loaded_df": "restored_df",
            "loaded_graph": "restored_graph",
            "loaded_source_path": "/tmp/restored.csv",
            "df_cols": ["x", "y"],
            "selected_cols": ["y"],
            "check_all": True,
            "force_export_open": False,
            "dataframe_deleted": True,
        },
    )
    assert target["loaded_df"] == "restored_df"
    assert target["loaded_graph"] == "restored_graph"
    assert target["loaded_source_path"] == "/tmp/restored.csv"
    assert target["df_cols"] == ["x", "y"]
    assert target["selected_cols"] == ["x", "y"]
    assert target["check_all"] is True
    assert target["_force_export_open"] is False
    assert target["dataframe_deleted"] is True
    assert target["export_col_0"] is True
    assert target["export_col_1"] is True

    select_state: dict[str, object] = {
        "df_cols": ["a", "b", "c"],
        "selected_cols": ["a"],
        "check_all": False,
    }
    orchestrate_page_support.toggle_select_all(select_state)
    assert select_state["selected_cols"] == []
    select_state["check_all"] = True
    orchestrate_page_support.toggle_select_all(select_state)
    assert select_state["selected_cols"] == ["a", "b", "c"]
    select_state.update(
        {"export_col_0": True, "export_col_1": True, "export_col_2": False}
    )
    orchestrate_page_support.update_select_all(select_state)
    assert select_state["check_all"] is False
    assert select_state["selected_cols"] == ["a", "b"]


def test_orchestrate_page_support_additional_edge_branches(tmp_path):
    assert orchestrate_page_support.is_dask_shutdown_noise("") is False
    assert (
        orchestrate_page_support.is_dask_shutdown_noise(
            "The above exception was the direct cause of the following exception:"
        )
        is True
    )
    assert orchestrate_page_support.is_dask_shutdown_noise("Traceback") is True
    assert (
        orchestrate_page_support.format_log_block("", newest_first=False, max_lines=3)
        == ""
    )
    assert orchestrate_page_support.describe_run_mode(-1, False) == "Run mode unknown"
    snippet = orchestrate_page_support.build_distribution_snippet(
        env=SimpleNamespace(apps_path="/tmp/apps", app="demo_project"),
        verbose=1,
        scheduler='"127.0.0.1:8786"',
        workers="{'127.0.0.1': 1}",
        args_serialized='foo="bar"',
    )
    assert 'foo="bar"' in snippet

    metadata, plan = orchestrate_page_support.reassign_distribution_plan(
        workers=["10.0.0.1-1"],
        work_plan_metadata=[[("A", 1)], [("B", 2)]],
        work_plan=[[["a.csv"]], [["b.csv"]]],
        selections={
            orchestrate_page_support.workplan_selection_key(
                "B", 1, 0
            ): "missing-worker",
        },
    )
    assert metadata == [[("A", 1)]]
    assert plan == [[["a.csv"]]]

    buffer: list[str] = []
    orchestrate_page_support.append_log_lines(
        buffer,
        "first\n\nsecond",
        cluster_verbose=2,
        traceback_state={"active": False},
    )
    assert buffer == ["first", "second"]

    trace_state = {"active": True}
    sink = _CaptureCodeSink()
    session_state = {"log_text": "before\n"}
    orchestrate_page_support.update_log(
        session_state,
        sink,
        "",
        max_lines=10,
        cluster_verbose=1,
        traceback_state=trace_state,
        strip_ansi_fn=orchestrate_page_support.strip_ansi,
        is_dask_shutdown_noise_fn=orchestrate_page_support.is_dask_shutdown_noise,
        log_display_max_lines=5,
        live_log_min_height=100,
    )
    assert trace_state["active"] is False
    orchestrate_page_support.update_log(
        session_state,
        sink,
        "Traceback (most recent call last):",
        max_lines=10,
        cluster_verbose=1,
        traceback_state=trace_state,
        strip_ansi_fn=orchestrate_page_support.strip_ansi,
        is_dask_shutdown_noise_fn=orchestrate_page_support.is_dask_shutdown_noise,
        log_display_max_lines=5,
        live_log_min_height=100,
    )
    assert trace_state["active"] is True
    orchestrate_page_support.update_log(
        session_state,
        sink,
        "StreamClosedError",
        max_lines=10,
        cluster_verbose=1,
        traceback_state={"active": False},
        strip_ansi_fn=orchestrate_page_support.strip_ansi,
        is_dask_shutdown_noise_fn=orchestrate_page_support.is_dask_shutdown_noise,
        log_display_max_lines=5,
        live_log_min_height=100,
    )
    assert session_state["log_text"] == "before\n"

    code_sink = _CaptureCodeSink()
    orchestrate_page_support.display_log(
        stdout="",
        stderr="",
        session_state={},
        strip_ansi_fn=orchestrate_page_support.strip_ansi,
        filter_warning_messages_fn=lambda value: value,
        format_log_block_fn=lambda value: value,
        warning_fn=lambda _message: None,
        error_fn=lambda _message: None,
        code_fn=code_sink,
        log_display_height=250,
    )
    assert code_sink.calls[-1][0][0] == "No logs available"

    session_state = {"log_text": "busy"}
    orchestrate_page_support.clear_log(session_state)
    assert session_state["log_text"] == ""

    orchestrate_page_support.clear_cached_distribution(lambda: None)
    orchestrate_page_support.clear_mount_table_cache(object())
    stamped = tmp_path / "benchmark.txt"
    stamped.write_text("x", encoding="utf-8")
    assert (
        orchestrate_page_support.benchmark_display_date(stamped, "preset") == "preset"
    )
    auto_date = orchestrate_page_support.benchmark_display_date(stamped, "")
    assert auto_date
    assert auto_date.count(":") == 2
    assert (
        orchestrate_page_support.benchmark_display_date(tmp_path / "missing", "") == ""
    )
    assert orchestrate_page_support.log_indicates_install_failure([]) is False

    restored = {
        "export_col_0": True,
        "loaded_graph": "stale",
        "loaded_source_path": "stale",
    }
    orchestrate_page_support.restore_dataframe_preview_state(restored, {})
    assert "loaded_graph" not in restored
    assert "loaded_source_path" not in restored
    assert "export_col_0" not in restored
    assert restored["selected_cols"] == []

    toggle_state = {"check_all": False, "df_cols": ["a", "b"]}
    orchestrate_page_support.toggle_select_all(toggle_state)
    assert toggle_state["selected_cols"] == []

    update_state = {"df_cols": "oops", "export_col_0": True}
    orchestrate_page_support.update_select_all(update_state)
    assert update_state["check_all"] is True
    assert update_state["selected_cols"] == []


def test_update_delete_confirm_state_sets_and_clears_flag(monkeypatch):
    module = _load_orchestrate_module()
    fake_st = SimpleNamespace(session_state={})
    monkeypatch.setattr(module, "st", fake_st)

    rerun_needed = module._update_delete_confirm_state(
        "delete_key",
        delete_armed_clicked=True,
        delete_cancel_clicked=False,
    )
    assert rerun_needed is True
    assert fake_st.session_state["delete_key"] is True

    rerun_needed = module._update_delete_confirm_state(
        "delete_key",
        delete_armed_clicked=False,
        delete_cancel_clicked=True,
    )
    assert rerun_needed is True
    assert "delete_key" not in fake_st.session_state

    rerun_needed = module._update_delete_confirm_state(
        "delete_key",
        delete_armed_clicked=False,
        delete_cancel_clicked=False,
    )
    assert rerun_needed is False


def test_is_app_installed_requires_manager_and_worker_venvs():
    module = _load_orchestrate_module()

    def seed_fake_venv(venv: Path, *modules: str) -> None:
        python = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        python.parent.mkdir(parents=True, exist_ok=True)
        python.write_text("# fake python for install status test\n", encoding="utf-8")
        if os.name == "nt":
            site_packages = venv / "Lib" / "site-packages"
        else:
            site_packages = (
                venv
                / "lib"
                / f"python{sys.version_info.major}.{sys.version_info.minor}"
                / "site-packages"
            )
        site_packages.mkdir(parents=True, exist_ok=True)
        for module_name in modules:
            package_dir = site_packages / module_name
            package_dir.mkdir(parents=True, exist_ok=True)
            (package_dir / "__init__.py").write_text("", encoding="utf-8")
            if module_name == "agi_cluster":
                distributor_dir = package_dir / "agi_distributor"
                distributor_dir.mkdir(parents=True, exist_ok=True)
                (distributor_dir / "__init__.py").write_text(
                    "class StageRequest: ...\n", encoding="utf-8"
                )

    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        active_app = root / "flight_trajectory_project"
        worker_root = root / "wenv" / "flight_trajectory_worker"
        active_app.mkdir(parents=True)
        worker_root.mkdir(parents=True)

        env = SimpleNamespace(active_app=active_app, wenv_abs=worker_root)

        status = module._app_install_status(env)
        assert status["manager_ready"] is False
        assert status["worker_ready"] is False
        assert module._is_app_installed(env) is False

        seed_fake_venv(active_app / ".venv", "agi_env", "agi_node", "agi_cluster")
        status = module._app_install_status(env)
        assert status["manager_ready"] is True
        assert status["worker_ready"] is False
        assert module._is_app_installed(env) is False

        seed_fake_venv(worker_root / ".venv", "agi_env", "agi_node")
        status = module._app_install_status(env)
        assert status["manager_ready"] is True
        assert status["worker_ready"] is True
        assert module._is_app_installed(env) is True


def test_install_status_warning_skips_first_launch_missing_manager(tmp_path: Path):
    module = _load_orchestrate_module()
    install_status = {
        "manager_ready": False,
        "worker_ready": True,
        "manager_exists": False,
        "worker_exists": True,
        "manager_problem": f"environment path does not exist: {tmp_path / 'flight_telemetry_project' / '.venv'}",
        "worker_problem": "",
    }

    assert module._install_status_warning_message(install_status) is None
    label, caption = module._runtime_status_label(install_status)
    assert label == "Needs deployment"
    assert (
        caption
        == "Manager environment has not been created yet. Run Deploy scheduler & workers before RUN."
    )


def test_install_status_warning_reports_existing_stale_environment():
    module = _load_orchestrate_module()
    install_status = {
        "manager_ready": False,
        "worker_ready": True,
        "manager_exists": True,
        "worker_exists": True,
        "manager_problem": "missing modules: agi_cluster",
        "worker_problem": "",
    }

    warning = module._install_status_warning_message(install_status)
    assert warning is not None
    assert "Environment deployment is incomplete or stale" in warning
    assert "missing modules: agi_cluster" in warning
    label, caption = module._runtime_status_label(install_status)
    assert label == "Needs deployment"
    assert caption == "missing modules: agi_cluster"


def test_install_status_workerless_labels_skip_worker_staleness():
    module = _load_orchestrate_module()
    install_status = {
        "workerless": True,
        "manager_ready": True,
        "worker_ready": True,
        "manager_exists": True,
        "worker_exists": True,
        "manager_problem": "",
        "worker_problem": "worker path not configured",
    }

    assert module._install_status_warning_message(install_status) is None
    assert module._runtime_status_label(install_status) == (
        "Ready",
        "Manager environment can import AGILAB runtime packages.",
    )


@pytest.mark.parametrize("prepare_succeeds", [True, False])
def test_execute_page_install_refreshes_status_before_run_gate(monkeypatch, tmp_path, prepare_succeeds):
    module = _load_orchestrate_module()

    class _State(dict):
        def __getattr__(self, name):
            try:
                return self[name]
            except KeyError as exc:
                raise AttributeError(name) from exc

        def __setattr__(self, name, value):
            self[name] = value

    class _Placeholder:
        def __init__(self):
            self.warnings = []
            self.empty_calls = 0

        def code(self, *_args, **_kwargs):
            return None

        def warning(self, *args, **_kwargs):
            self.warnings.append(args[0] if args else "")
            return None

        def empty(self):
            self.empty_calls += 1
            return None

    class _FakeStreamlit:
        def __init__(self):
            self.session_state = _State(
                app_settings={
                    "args": {},
                    "cluster": {
                        "verbose": 1,
                        "cluster_enabled": False,
                        "scheduler": "",
                        "workers": {},
                        "workers_data_path": "",
                    },
                },
                mode=1,
                log_text="",
            )
            self.buttons = {}
            self.placeholders = []

        def expander(self, *_args, **_kwargs):
            return self

        def spinner(self, *_args, **_kwargs):
            return self

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def caption(self, *_args, **_kwargs):
            return None

        def warning(self, *_args, **_kwargs):
            return None

        def code(self, *_args, **_kwargs):
            return None

        def empty(self):
            placeholder = _Placeholder()
            self.placeholders.append(placeholder)
            return placeholder

        def button(self, label, **kwargs):
            key = str(kwargs.get("key") or label)
            self.buttons[key] = dict(kwargs)
            return key == "install_btn" and not bool(kwargs.get("disabled"))

    active_app = tmp_path / "pytorch_playground_project"
    active_app.mkdir()
    env = SimpleNamespace(
        app="pytorch_playground_project",
        active_app=active_app,
        agi_cluster=None,
        is_source_env=False,
        is_worker_env=False,
        snippet_tail="asyncio.run(main())",
    )
    initial_status = {
        "workerless": False,
        "manager_ready": False,
        "worker_ready": False,
        "manager_exists": True,
        "worker_exists": True,
        "manager_problem": "missing modules: pathspec, psutil",
        "worker_problem": "missing modules: pathspec",
    }
    refreshed_status = {
        "workerless": False,
        "manager_ready": True,
        "worker_ready": True,
        "manager_exists": True,
        "worker_exists": True,
        "manager_problem": "",
        "worker_problem": "",
    }
    fake_st = _FakeStreamlit()
    install_calls = []

    async def _fake_install_worker_action(*_args, **_kwargs):
        install_calls.append("install")
        return SimpleNamespace(
            status="success" if prepare_succeeds else "error",
            data={"install_log": ["installed" if prepare_succeeds else "prepare failed"]},
        )

    monkeypatch.setattr(module, "st", fake_st)
    monkeypatch.setattr(module, "render_cluster_settings_ui", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "_render_orchestrate_resource_summary", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "build_install_snippet", lambda **_kwargs: "asyncio.run(main())")
    monkeypatch.setattr(module, "_store_orchestrate_notebook_snippet", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "consume_pending_install_action", lambda _session_state: False)
    monkeypatch.setattr(module, "_reset_traceback_skip", lambda: None)
    monkeypatch.setattr(module, "clear_log", lambda: None)
    monkeypatch.setattr(module, "_append_log_lines", lambda local_log, line: local_log.append(line))
    monkeypatch.setattr(module, "_install_worker_action", _fake_install_worker_action)
    monkeypatch.setattr(module, "render_action_result", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "_app_install_status", lambda _env: refreshed_status)

    verbose, returned_status = module.asyncio.run(
        module._render_deployment_panel(
            env,
            initial_verbose=0,
            show_install=True,
            install_status=initial_status,
        )
    )

    assert verbose == 1
    assert returned_status is (refreshed_status if prepare_succeeds else initial_status)
    assert install_calls == ["install"]
    assert fake_st.buttons["install_btn"]["disabled"] is False
    assert "SET ARGS" not in fake_st.session_state
    assert bool(fake_st.session_state.get("show_run")) is prepare_succeeds
    assert "_orchestrate_pending_action" not in fake_st.session_state
    install_warning_slot = fake_st.placeholders[0]
    assert install_warning_slot.warnings == [
        "Environment deployment is incomplete or stale. Run Deploy scheduler & workers before RUN / LOAD / EXPORT. "
        "missing modules: pathspec, psutil | missing modules: pathspec"
    ]
    assert install_warning_slot.empty_calls == int(prepare_succeeds)


@pytest.mark.parametrize("ready", [False, True])
def test_orchestrate_primary_command_precedes_details_with_original_prerequisites(
    monkeypatch, tmp_path, ready,
):
    from agi_web import python_ui

    module = _load_orchestrate_module()
    project = tmp_path / "owned_project"
    project.mkdir()
    (project / "pyproject.toml").write_text(
        "[project]\nname = 'owned-project'\n"
        "[tool.agilab.app]\nruntime = 'local'\nworkerless = true\n",
        encoding="utf-8",
    )
    env = SimpleNamespace(
        app=project.name, projects=[project.name], active_app=project, target="owned",
        AGILAB_EXPORT_ABS=tmp_path / "export", TABLE_MAX_ROWS=100, envars={},
    )
    install_status = {
        "workerless": True, "manager_ready": ready, "manager_exists": ready,
        "manager_problem": "" if ready else "Manager environment missing.",
    }
    settings = {"args": {"input_file": "preserved-input.csv"}, "cluster": {"verbose": 0}}
    order = []
    execution = []

    async def deployment(_env, *, initial_verbose, install_status, **_kwargs):
        order.append("deployment")
        with python_ui.expander("Resources fixture", expanded=False):
            python_ui.caption("Resource controls remain available")
        return initial_verbose, install_status

    async def distribution(*_args, **_kwargs):
        order.append("arguments")
        with python_ui.expander("Arguments fixture", expanded=False):
            python_ui.caption(settings["args"]["input_file"])

    async def run_panels(*_args, **_kwargs):
        order.append("run options")
        return True, False, "owned-run-command"

    async def execute(**kwargs):
        order.append("execute")
        execution.append(kwargs)
        python_ui.button("RUN", key="owned_run", disabled=not kwargs["install_ready"])

    monkeypatch.setattr(module, "st", python_ui)
    monkeypatch.setattr(module, "_ensure_page_env", lambda *_args, **_kwargs: env)
    monkeypatch.setattr(module, "resolve_active_app", lambda _env: (env.app, False))
    monkeypatch.setattr(module, "_realign_session_env_with_page_root", lambda *_args: False)
    monkeypatch.setattr(module, "render_page_chrome", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "background_services_enabled", lambda: False)
    monkeypatch.setattr(module, "_consume_first_proof_action_query_seed", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "_app_install_status", lambda _env: install_status)
    monkeypatch.setattr(module, "global_diagnostics_verbose", lambda **_kwargs: 0)
    monkeypatch.setattr(module, "_render_deployment_panel", deployment)
    monkeypatch.setattr(module, "_render_distribution_panel", distribution)
    monkeypatch.setattr(module, "_render_run_panels", run_panels)
    monkeypatch.setattr(module, "render_execute_section", execute)
    app = AppTest.from_function(lambda: module.asyncio.run(module.page()))
    app.session_state["app_settings"] = settings
    app.run()
    assert not app.exception
    assert len(app.title) == 1
    assert app.title[0].value == "Configure and run your project"
    assert order == ["deployment", "arguments", "run options", "execute"]
    assert execution[0]["cmd"] == "owned-run-command"
    assert execution[0]["install_ready"] is ready
    assert execution[0]["worker_env_required"] is False
    assert bool(execution[0]["install_disabled_reason"]) is not ready
    assert app.session_state["app_settings"] == settings

    def walk(nodes):
        for node in nodes:
            yield node
            yield from walk(node["children"])

    nodes = list(walk(app._session.last_nodes["main"]))
    command_index = next(index for index, node in enumerate(nodes)
                         if node["kind"] == "button" and node["props"]["label"] == "RUN")
    health_index = next(index for index, node in enumerate(nodes)
                        if node["kind"] == "expander" and node["props"]["label"] == "Environment health")
    resource_index = next(index for index, node in enumerate(nodes)
                          if node["kind"] == "expander" and node["props"]["label"] == "Resources fixture")
    assert command_index < health_index < resource_index
    assert nodes[health_index]["props"]["expanded"] is False
    assert bool(nodes[command_index]["props"]["disabled"]) is not ready
    assert any(node["kind"] == "expander" and node["props"]["label"] == "Notebook" for node in nodes)


def test_set_active_app_query_param_ignores_streamlit_api_errors(monkeypatch):
    module = _load_orchestrate_module()

    class _BrokenQueryParams(dict):
        def __setitem__(self, key, value):
            raise UIError("no runtime")

    monkeypatch.setattr(
        module, "st", SimpleNamespace(query_params=_BrokenQueryParams())
    )

    module._set_active_app_query_param("demo_project")


def test_first_proof_orchestrate_query_seed_queues_install_and_cleans_url():
    module = _load_orchestrate_module()
    session_state: dict[str, object] = {}
    query_params = {
        "active_app": "flight_telemetry_project",
        "first_proof_action": "install",
    }

    action = module._consume_first_proof_action_query_seed(session_state, query_params)

    assert action == "install"
    assert session_state["_orchestrate_pending_install_action"] == "install"
    assert session_state["show_install"] is True
    assert "_orchestrate_pending_action" not in session_state
    assert "show_run" not in session_state
    assert query_params == {"active_app": "flight_telemetry_project"}


def test_first_proof_orchestrate_query_seed_forces_safe_local_mode():
    module = _load_orchestrate_module()
    env = SimpleNamespace(app="flight_telemetry_project")
    keys = module.cluster_widget_keys("flight_telemetry_project")
    session_state: dict[str, object] = {
        "app_settings": {
            "cluster": {
                "cluster_enabled": True,
                "cython": True,
                "pool": True,
                "rapids": True,
                "verbose": 3,
            }
        },
        keys["cluster_enabled"]: True,
        keys["cython"]: True,
        keys["pool"]: True,
        keys["rapids"]: True,
        "orchestrate_execution_view__flight_telemetry_project": "Serve",
        "benchmark_modes__flight_telemetry_project": [15],
        "benchmark_best_single_node__flight_telemetry_project": True,
        "benchmark": True,
        "dask": True,
        "mode": 15,
    }
    query_params = {"first_proof_action": "install"}

    action = module._consume_first_proof_action_query_seed(
        session_state, query_params, env=env
    )

    assert action == "install"
    cluster = session_state["app_settings"]["cluster"]  # type: ignore[index]
    assert cluster["verbose"] == 3
    for flag in module.FIRST_PROOF_SAFE_CLUSTER_FLAGS:
        assert cluster[flag] is False
        assert session_state[keys[flag]] is False
    assert session_state["orchestrate_execution_view__flight_telemetry_project"] == "Run now"
    assert session_state["benchmark_modes__flight_telemetry_project"] == []
    assert session_state["benchmark_best_single_node__flight_telemetry_project"] is False
    assert session_state["benchmark"] is False
    assert session_state["dask"] is False
    assert session_state["mode"] == 0


def test_first_proof_orchestrate_query_seed_queues_run_and_cleans_url():
    module = _load_orchestrate_module()
    session_state: dict[str, object] = {}
    query_params = {
        "active_app": "flight_telemetry_project",
        "first_proof_action": "run",
    }

    action = module._consume_first_proof_action_query_seed(session_state, query_params)

    assert action == "run"
    assert session_state["_orchestrate_pending_action"] == "run"
    assert session_state["show_run"] is True
    assert query_params == {"active_app": "flight_telemetry_project"}


def test_clear_cached_distribution_calls_clear_when_available():
    module = _load_orchestrate_module()
    called = {"count": 0}
    module.load_distribution.clear = lambda: called.__setitem__(
        "count", called["count"] + 1
    )

    module._clear_cached_distribution()

    assert called["count"] == 1


def test_load_distribution_returns_complete_distribution_contract(tmp_path: Path):
    module = _load_orchestrate_module()
    dist_tree = tmp_path / "distribution_tree.json"
    dist_tree.write_text(
        json.dumps(
            {
                "workers": {"10.0.0.1": 2, "10.0.0.2": 1},
                "work_plan_metadata": [[["A", 2]], [["B", 3]], []],
                "work_plan": [[["a.csv"]], [["b.csv"]], []],
                "partition_key": "plane",
                "nb_unit": "files",
                "weights_unit": "KB",
            }
        ),
        encoding="utf-8",
    )

    assert module.load_distribution(str(dist_tree)) == (
        ["10.0.0.1-1", "10.0.0.1-2", "10.0.0.2-1"],
        [[["A", 2]], [["B", 3]], []],
        [[["a.csv"]], [["b.csv"]], []],
        "plane",
        "files",
        "KB",
    )


def test_load_distribution_keeps_legacy_distribution_defaults(tmp_path: Path):
    module = _load_orchestrate_module()
    dist_tree = tmp_path / "distribution_tree.json"
    dist_tree.write_text(
        json.dumps(
            {
                "workers": {"127.0.0.1": 1},
                "work_plan_metadata": [],
                "work_plan": [],
            }
        ),
        encoding="utf-8",
    )

    assert module.load_distribution(str(dist_tree)) == (
        ["127.0.0.1-1"],
        [],
        [],
        "Partition",
        "Units",
        "Unit",
    )


@pytest.mark.asyncio
async def test_check_distribution_action_reports_success_and_uses_source_checkout_runtime(
    tmp_path: Path,
):
    module = _load_orchestrate_module()
    source_root = tmp_path / "source"
    source_pkg = source_root / "src" / "agilab"
    project_path = tmp_path / "project"
    (source_root / ".venv").mkdir(parents=True)
    (source_root / ".venv" / "pyvenv.cfg").write_text("", encoding="utf-8")
    source_pkg.mkdir(parents=True)
    (source_root / "pyproject.toml").write_text("[project]\nname = 'agilab'\n", encoding="utf-8")
    captured: dict[str, object] = {}

    async def _run_agi(cmd, log_callback=None, venv=None):
        captured["cmd"] = cmd
        captured["venv"] = venv
        log_callback("building distribution")
        return "distribution ready", ""

    env = SimpleNamespace(
        run_agi=_run_agi,
        snippet_tail="pass",
        is_source_env=True,
        is_worker_env=False,
        agi_cluster=tmp_path / "controller",
        agilab_pck=source_pkg,
    )

    result = await module._check_distribution_action(
        env,
        cmd="asyncio.run(main())",
        project_path=project_path,
    )

    assert result.status == "success"
    assert result.title == "Distribution built successfully."
    assert captured == {"cmd": "pass", "venv": source_root}
    assert result.data["runtime_root"] == source_root
    assert result.data["dist_log"] == ("building distribution", "distribution ready")


@pytest.mark.asyncio
async def test_check_distribution_action_accepts_stderr_when_process_succeeds(
    tmp_path: Path,
):
    module = _load_orchestrate_module()
    project_path = tmp_path / "project"
    captured: dict[str, object] = {}

    async def _run_agi(cmd, log_callback=None, venv=None):
        captured["cmd"] = cmd
        captured["venv"] = venv
        log_callback("building distribution")
        return "partial output", "worker failed"

    env = SimpleNamespace(
        run_agi=_run_agi,
        snippet_tail="pass",
        is_source_env=False,
        is_worker_env=False,
    )

    result = await module._check_distribution_action(
        env,
        cmd="asyncio.run(main())",
        project_path=project_path,
    )

    assert result.status == "success"
    assert result.title == "Distribution built successfully."
    assert result.detail is None
    assert captured == {"cmd": "pass", "venv": project_path}
    assert result.data["runtime_root"] == project_path
    assert result.data["stderr"] == "worker failed"
    assert result.data["dist_log"] == (
        "building distribution",
        "worker failed",
        "partial output",
    )


@pytest.mark.asyncio
async def test_check_distribution_action_prefers_project_runtime_when_controller_has_no_venv(
    tmp_path: Path,
):
    module = _load_orchestrate_module()
    controller_root = tmp_path / "controller"
    project_path = tmp_path / "project"
    controller_root.mkdir()
    captured: dict[str, object] = {}

    async def _run_agi(cmd, log_callback=None, venv=None):
        captured["cmd"] = cmd
        captured["venv"] = venv
        log_callback("building distribution")
        return "distribution ready", ""

    env = SimpleNamespace(
        run_agi=_run_agi,
        snippet_tail="pass",
        is_source_env=False,
        is_worker_env=False,
        agi_cluster=controller_root,
    )

    result = await module._check_distribution_action(
        env,
        cmd="asyncio.run(main())",
        project_path=project_path,
    )

    assert result.status == "success"
    assert captured == {"cmd": "pass", "venv": project_path}
    assert result.data["runtime_root"] == project_path


@pytest.mark.asyncio
async def test_check_distribution_action_prefers_controller_runtime_when_it_has_venv(
    tmp_path: Path,
):
    module = _load_orchestrate_module()
    controller_root = tmp_path / "controller"
    project_path = tmp_path / "project"
    (controller_root / ".venv").mkdir(parents=True)
    (controller_root / ".venv" / "pyvenv.cfg").write_text("", encoding="utf-8")
    captured: dict[str, object] = {}

    async def _run_agi(cmd, log_callback=None, venv=None):
        captured["cmd"] = cmd
        captured["venv"] = venv
        log_callback("building distribution")
        return "distribution ready", ""

    env = SimpleNamespace(
        run_agi=_run_agi,
        snippet_tail="pass",
        is_source_env=False,
        is_worker_env=True,
        agi_cluster=controller_root,
    )

    result = await module._check_distribution_action(
        env,
        cmd="asyncio.run(main())",
        project_path=project_path,
    )

    assert result.status == "success"
    assert captured == {"cmd": "pass", "venv": controller_root}
    assert result.data["runtime_root"] == controller_root


@pytest.mark.asyncio
async def test_check_distribution_action_accepts_noisy_stderr_logs(tmp_path: Path):
    module = _load_orchestrate_module()
    project_path = tmp_path / "project"
    stderr_log = "\n".join(
        [
            "flight_telemetry_project.runtime_misc_support.initialize_runtime_state AGI instance created for target flight with verbosity 1",
            "WARNING: Cache entry deserialization failed, entry ignored",
            "flight_telemetry_project.execution_support.run @python3.13: export PATH=\"~/.local/bin:$PATH\";uv --quiet run --no-sync python '/home/agilab/wenv/cli.py' kill 92836",
            "flight_telemetry_project.runtime_distribution_support.run_local debug=False",
            'flight_telemetry_project.execution_support.run_async Executing in /home/agilab/wenv/flight_telemetry_worker: uv --quiet run --preview-features python-upgrade --no-sync --project /home/agilab/wenv/flight_telemetry_worker --python 3.13.13 python -c "from pathlib import Path',
            "from agi_env import AgiEnv",
            "from agi_node.agi_dispatcher import  BaseWorker",
            "import asyncio",
            "async def main():",
            "  env = AgiEnv(apps_path=Path('/home/agilab/PycharmProjects/agilab/src/agilab/apps/builtin'), app='flight_telemetry_project', verbose=1)",
            "  BaseWorker._new(env=env, mode=48, verbose=1, args={'data_source': 'file', 'data_in': 'flight_telemetry/dataset', 'data_out': 'flight_telemetry/dataframe', 'files': '*', 'nfile': 1, 'nskip': 0, 'nread': 0, 'sampling_rate': 1.0, 'datemin': '2020-01-01', 'datemax': '2021-01-01', 'output_format': 'parquet', 'reset_target': False})",
            "  res = await BaseWorker._run(env=env, mode=48, workers={'127.0.0.1': 2}, args={'data_source': 'file', 'data_in': 'flight_telemetry/dataset', 'data_out': 'flight_telemetry/dataframe', 'files': '*', 'nfile': 1, 'nskip': 0, 'nread': 0, 'sampling_rate': 1.0, 'datemin': '2020-01-01', 'datemax': '2021-01-01', 'output_format': 'parquet', 'reset_target': False})",
            "  print(res)",
            "if __name__ == '__main__':",
            '  asyncio.run(main())"',
        ]
    )

    async def _run_agi(cmd, log_callback=None, venv=None):
        log_callback("building distribution")
        return "None", stderr_log

    env = SimpleNamespace(
        run_agi=_run_agi,
        snippet_tail="pass",
        is_source_env=False,
        is_worker_env=False,
    )

    result = await module._check_distribution_action(
        env,
        cmd="asyncio.run(main())",
        project_path=project_path,
    )

    assert result.status == "success"
    assert result.title == "Distribution built successfully."
    assert result.data["stderr"] == stderr_log
    assert result.data["dist_log"] == (
        "building distribution",
        *stderr_log.splitlines(),
        "None",
    )


@pytest.mark.asyncio
async def test_check_distribution_action_reports_run_exception(tmp_path: Path):
    module = _load_orchestrate_module()

    async def _run_agi(_cmd, log_callback=None, venv=None):
        raise RuntimeError("cluster unavailable")

    env = SimpleNamespace(
        run_agi=_run_agi,
        snippet_tail="pass",
        is_source_env=False,
        is_worker_env=False,
    )

    result = await module._check_distribution_action(
        env,
        cmd="asyncio.run(main())",
        project_path=tmp_path / "project",
    )

    assert result.status == "error"
    assert result.title == "Distribution build failed."
    assert result.detail == "cluster unavailable"
    assert result.data["dist_log"] == ("ERROR: cluster unavailable",)


@pytest.mark.asyncio
async def test_check_distribution_action_reports_log_detected_failure(tmp_path: Path):
    module = _load_orchestrate_module()

    async def _run_agi(_cmd, log_callback=None, venv=None):
        log_callback("TRACEBACK")
        log_callback("RuntimeError: Command failed with exit code 1")
        return "", ""

    env = SimpleNamespace(
        run_agi=_run_agi,
        snippet_tail="pass",
        is_source_env=False,
        is_worker_env=False,
    )

    result = await module._check_distribution_action(
        env,
        cmd="asyncio.run(main())",
        project_path=tmp_path / "project",
    )

    assert result.status == "error"
    assert result.title == "Distribution build failed."
    assert result.detail == "Detected distribution failure in logs."
    assert "CHECK distribute" in str(result.next_action)


@pytest.mark.asyncio
async def test_install_worker_action_workerless_uses_manager_messaging(tmp_path: Path):
    module = _load_orchestrate_module()
    local_log: list[str] = []

    async def _run_agi(_cmd, log_callback=None, venv=None):
        return "None\nProcess finished", ""

    env = SimpleNamespace(run_agi=_run_agi)

    result = await module._install_worker_action(
        env,
        install_command="install command",
        venv=tmp_path,
        local_log=local_log,
        workerless=True,
    )

    assert result.status == "success"
    assert result.title == "Manager environment ready."
    assert "✅ Manager environment ready." in result.data["install_log"]


@pytest.mark.asyncio
async def test_install_worker_action_reports_success(tmp_path: Path):
    module = _load_orchestrate_module()
    captured: dict[str, object] = {}
    local_log = ["=== Deploy scheduler & workers request ==="]

    async def _run_agi(cmd, log_callback=None, venv=None):
        captured["cmd"] = cmd
        captured["venv"] = venv
        log_callback("installing worker")
        return "None\nProcess finished", ""

    env = SimpleNamespace(run_agi=_run_agi)

    result = await module._install_worker_action(
        env,
        install_command="install command",
        venv=tmp_path,
        local_log=local_log,
    )

    assert result.status == "success"
    assert result.title == "Worker deployment completed."
    assert captured == {"cmd": "install command", "venv": None}
    assert result.data["stdout"] == "None\nProcess finished"
    assert result.data["stderr"] == ""
    assert result.data["venv"] == tmp_path
    assert result.data["install_log"] == (
        "=== Deploy scheduler & workers request ===",
        "installing worker",
        "None",
        "Process finished",
        "✅ Worker deployment complete.",
    )


@pytest.mark.asyncio
async def test_install_worker_action_refreshes_visible_log_during_worker_deploy(tmp_path: Path):
    module = _load_orchestrate_module()
    local_log: list[str] = []
    live_snapshots: list[tuple[str, ...]] = []
    live_messages: list[str] = []

    async def _run_agi(_cmd, log_callback=None, venv=None):
        assert log_callback is not None
        log_callback("Remote worker 192.168.20.15 installing dependencies")
        assert live_snapshots
        assert live_snapshots[-1] == (
            "Remote worker 192.168.20.15 installing dependencies",
        )
        return "deploy complete", ""

    env = SimpleNamespace(run_agi=_run_agi)

    result = await module._install_worker_action(
        env,
        install_command="install command",
        venv=tmp_path,
        local_log=local_log,
        on_log=lambda message: (
            live_messages.append(message),
            live_snapshots.append(tuple(local_log)),
        ),
    )

    assert result.status == "success"
    assert live_messages[0] == "Remote worker 192.168.20.15 installing dependencies"
    assert live_snapshots[0] == (
        "Remote worker 192.168.20.15 installing dependencies",
    )
    assert live_snapshots[-1][-1] == "✅ Worker deployment complete."


@pytest.mark.asyncio
async def test_install_worker_action_reports_success_with_empty_output(tmp_path: Path):
    module = _load_orchestrate_module()
    local_log: list[str] = []

    async def _run_agi(_cmd, log_callback=None, venv=None):
        return "", ""

    env = SimpleNamespace(run_agi=_run_agi)

    result = await module._install_worker_action(
        env,
        install_command="install command",
        venv=tmp_path,
        local_log=local_log,
    )

    assert result.status == "success"
    assert result.title == "Worker deployment completed."
    assert result.detail is None
    assert result.data["install_log"] == ("✅ Worker deployment complete.",)


@pytest.mark.asyncio
async def test_install_worker_action_allows_benign_returned_stderr(tmp_path: Path):
    module = _load_orchestrate_module()
    local_log: list[str] = []

    async def _run_agi(_cmd, log_callback=None, venv=None):
        return "", "warning: package manager wrote a non-fatal warning to stderr"

    env = SimpleNamespace(run_agi=_run_agi)

    result = await module._install_worker_action(
        env,
        install_command="install command",
        venv=tmp_path,
        local_log=local_log,
    )

    assert result.status == "success"
    assert result.title == "Worker deployment completed."
    assert result.detail is None
    assert (
        result.data["stderr"]
        == "warning: package manager wrote a non-fatal warning to stderr"
    )
    assert result.data["install_log"] == (
        "warning: package manager wrote a non-fatal warning to stderr",
        "✅ Worker deployment complete.",
    )


@pytest.mark.asyncio
async def test_install_worker_action_reports_fatal_returned_stderr(tmp_path: Path):
    module = _load_orchestrate_module()
    local_log: list[str] = []

    async def _run_agi(_cmd, log_callback=None, venv=None):
        return "", "RuntimeError: Command failed with exit code 1"

    env = SimpleNamespace(run_agi=_run_agi)

    result = await module._install_worker_action(
        env,
        install_command="install command",
        venv=tmp_path,
        local_log=local_log,
    )

    assert result.status == "error"
    assert result.title == "Worker deployment failed."
    assert result.detail == "RuntimeError: Command failed with exit code 1"
    assert result.data["install_log"] == (
        "RuntimeError: Command failed with exit code 1",
        "❌ Worker deployment finished with errors. Check logs above.",
    )


@pytest.mark.asyncio
async def test_install_worker_action_allows_benign_worker_stderr_log(tmp_path: Path):
    module = _load_orchestrate_module()
    local_log: list[str] = []

    async def _run_agi(_cmd, log_callback=None, venv=None):
        log_callback("Remote command stderr: error: Permission denied (os error 13)")
        log_callback(
            "Failed to update uv on 192.168.20.15 (skipping self update): "
            "Process exited with non-zero exit status 2"
        )
        return "done", ""

    env = SimpleNamespace(run_agi=_run_agi)

    result = await module._install_worker_action(
        env,
        install_command="install command",
        venv=tmp_path,
        local_log=local_log,
    )

    assert result.status == "success"
    assert result.title == "Worker deployment completed."
    assert result.detail is None
    assert result.data["stderr"] == ""
    assert result.data["install_log"] == (
        "Remote command stderr: error: Permission denied (os error 13)",
        "Failed to update uv on 192.168.20.15 (skipping self update): "
        "Process exited with non-zero exit status 2",
        "done",
        "✅ Worker deployment complete.",
    )


@pytest.mark.asyncio
async def test_install_worker_action_allows_recovered_local_uv_self_update_failure(
    tmp_path: Path,
):
    module = _load_orchestrate_module()
    local_log: list[str] = []

    async def _run_agi(_cmd, log_callback=None, venv=None):
        log_callback(
            "error: Self-update is only available for uv binaries installed via the standalone installation scripts."
        )
        log_callback(
            "app.execution_support._raise_nonzero_process_result Command failed with exit code 2: uv --quiet self update"
        )
        log_callback(
            "app.deployment_prepare_support.prepare_local_env Failed to update uv (skipping self update): Command failed with exit code 2"
        )
        return "None\nProcess finished", ""

    env = SimpleNamespace(run_agi=_run_agi)

    result = await module._install_worker_action(
        env,
        install_command="install command",
        venv=tmp_path,
        local_log=local_log,
    )

    assert result.status == "success"
    assert result.title == "Worker deployment completed."
    assert result.detail is None
    assert result.data["install_log"][-3:] == (
        "None",
        "Process finished",
        "✅ Worker deployment complete.",
    )


@pytest.mark.asyncio
async def test_install_worker_action_reports_log_detected_failure(tmp_path: Path):
    module = _load_orchestrate_module()
    local_log: list[str] = []

    async def _run_agi(_cmd, log_callback=None, venv=None):
        log_callback("TRACEBACK")
        log_callback("RuntimeError: Command failed with exit code 1")
        return "", ""

    env = SimpleNamespace(run_agi=_run_agi)

    result = await module._install_worker_action(
        env,
        install_command="install command",
        venv=tmp_path,
        local_log=local_log,
    )

    assert result.status == "error"
    assert result.detail == "Detected install failure in logs."
    assert "rerun Deploy scheduler & workers" in str(result.next_action)


@pytest.mark.asyncio
async def test_install_worker_action_reports_unreachable_worker_log(tmp_path: Path):
    module = _load_orchestrate_module()
    local_log: list[str] = []
    commands: list[str] = []

    async def _run_agi(cmd, log_callback=None, venv=None):
        commands.append(cmd)
        if cmd == "manager install command":
            log_callback("manager install complete")
            return "None\nProcess finished", ""
        log_callback("Worker 192.168.20.15 connect error: network is unreachable")
        return "None\nProcess finished", ""

    env = SimpleNamespace(run_agi=_run_agi)

    result = await module._install_worker_action(
        env,
        install_command="install command",
        manager_install_command="manager install command",
        venv=tmp_path,
        local_log=local_log,
    )

    assert commands == ["manager install command", "install command"]
    assert result.status == "error"
    assert result.title == "Worker deployment failed."
    assert result.detail == "Detected install failure in logs."
    assert "✅ Manager environment ready." in result.data["install_log"]
    assert "❌ Worker deployment finished with errors. Check logs above." in result.data["install_log"]


@pytest.mark.asyncio
async def test_install_worker_action_classifies_corrupted_dataset_archive(
    tmp_path: Path,
):
    module = _load_orchestrate_module()
    local_log: list[str] = []

    async def _run_agi(_cmd, log_callback=None, venv=None):
        log_callback(
            "agilab.data_archive_support.unzip_data Failed to extract '/tmp/dataset.7z': not a 7z file"
        )
        log_callback("py7zr.exceptions.Bad7zFile: not a 7z file")
        return "", ""

    env = SimpleNamespace(run_agi=_run_agi)

    result = await module._install_worker_action(
        env,
        install_command="install command",
        venv=tmp_path,
        local_log=local_log,
    )

    assert result.status == "error"
    assert result.title == "Dataset archive is invalid."
    assert result.detail == (
        "dataset.7z could not be extracted. The archive is missing, truncated, "
        "or not a valid .7z dataset archive."
    )
    assert result.data["failure_category"] == "archive"
    assert "rerun Deploy scheduler & workers" in str(result.next_action)
    assert "not a 7z file" not in str((result.title, result.detail, result.next_action))


@pytest.mark.asyncio
async def test_install_worker_action_reports_run_exception(tmp_path: Path):
    module = _load_orchestrate_module()
    local_log: list[str] = []

    async def _run_agi(_cmd, log_callback=None, venv=None):
        raise RuntimeError("uv missing")

    env = SimpleNamespace(run_agi=_run_agi)

    result = await module._install_worker_action(
        env,
        install_command="install command",
        venv=tmp_path,
        local_log=local_log,
    )

    assert result.status == "error"
    assert result.detail == "uv missing"
    assert result.data["install_log"] == (
        "ERROR: uv missing",
        "❌ Worker deployment finished with errors. Check logs above.",
    )


def test_clear_mount_table_cache_calls_cache_clear_when_available(monkeypatch):
    module = _load_orchestrate_module()
    called = {"count": 0}
    monkeypatch.setattr(
        module,
        "_mount_table",
        SimpleNamespace(
            cache_clear=lambda: called.__setitem__("count", called["count"] + 1)
        ),
    )

    module._clear_mount_table_cache()

    assert called["count"] == 1


def test_resolve_share_candidate_falls_back_when_resolve_fails(monkeypatch):
    module = _load_orchestrate_module()

    class _BrokenPath(PosixPath):
        def resolve(self, strict=False):
            raise OSError("broken link")

    monkeypatch.setattr(module, "Path", _BrokenPath)

    resolved = module._resolve_share_candidate("clustershare", "/home/agi")

    assert str(resolved) == "/home/agi/clustershare"


def test_app_args_env_uses_cluster_share_instead_of_stale_local_share(tmp_path):
    module = _load_orchestrate_module()
    local_share = tmp_path / "localshare" / "agi"
    cluster_share = tmp_path / "clustershare" / "agi"
    local_share.mkdir(parents=True)
    cluster_share.mkdir(parents=True)
    env = SimpleNamespace(
        home_abs=tmp_path,
        agi_share_path=Path("localshare/agi"),
        agi_share_path_abs=local_share,
        AGI_LOCAL_SHARE=str(local_share),
        AGI_CLUSTER_SHARE=str(cluster_share),
        envars={},
        share_root_path=lambda: local_share,
    )

    args_env = module._app_args_env_for_cluster(
        env,
        {
            "cluster_enabled": True,
            "workers_data_path": str(local_share),
        },
    )

    assert args_env is not env
    assert args_env.share_root_path() == cluster_share
    assert args_env.agi_share_path == cluster_share
    assert args_env.agi_share_path_abs == cluster_share
    assert (
        args_env.resolve_share_path("flight_telemetry/dataset")
        == cluster_share / "flight_telemetry/dataset"
    )
    assert args_env.envars["AGI_CLUSTER_SHARE"] == str(cluster_share)


@pytest.mark.parametrize(
    "workers_data_path",
    (
        "",
        ".",
        "./",
        "./.",
        "~",
        "~/",
        "/",
        "//",
        "/./",
        "/home/agi",
        "/home/agi/.",
        "//home/agi/.",
        "/Users/agi",
        "/Users/agi/.",
        "/root",
        "/root/.",
        "/var/root",
        "/var/root/.",
        "/etc",
        "/etc/.",
        "/mnt",
        "/mnt/.",
    ),
)
def test_cluster_args_share_root_rejects_degenerate_worker_roots(
    tmp_path,
    workers_data_path,
):
    module = _load_orchestrate_module()
    cluster_share = tmp_path / "clustershare" / "agi"
    env = SimpleNamespace(
        home_abs=tmp_path,
        agi_share_path=cluster_share,
        AGI_LOCAL_SHARE=str(tmp_path / "localshare"),
        AGI_CLUSTER_SHARE=str(cluster_share),
        envars={},
    )

    assert module._cluster_args_share_root(
        env,
        {"cluster_enabled": True, "workers_data_path": workers_data_path},
    ) == cluster_share.resolve(strict=False)


def test_cluster_args_share_root_keeps_dedicated_absolute_worker_root(tmp_path):
    module = _load_orchestrate_module()
    env = SimpleNamespace(
        home_abs=tmp_path,
        agi_share_path=tmp_path / "clustershare",
        AGI_LOCAL_SHARE=str(tmp_path / "localshare"),
        AGI_CLUSTER_SHARE=str(tmp_path / "clustershare"),
        envars={},
    )

    assert module._cluster_args_share_root(
        env,
        {"cluster_enabled": True, "workers_data_path": "/mnt/agilab"},
    ) == Path("/mnt/agilab").resolve(strict=False)


def test_cluster_app_args_env_confines_relative_absolute_parent_and_symlink_paths(
    tmp_path,
):
    module = _load_orchestrate_module()
    cluster_share = tmp_path / "clustershare" / "agi"
    workflow_root = cluster_share / "users" / "agi" / "workflow" / "session"
    workflow_input = workflow_root / "workflow" / "input"
    physical_input = cluster_share / "shared" / "input"
    workflow_input.mkdir(parents=True)
    physical_input.mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    (workflow_root / "escape-link").symlink_to(outside, target_is_directory=True)
    env = SimpleNamespace(
        home_abs=tmp_path,
        agi_share_path=cluster_share,
        agi_share_path_abs=cluster_share,
        AGI_LOCAL_SHARE=str(tmp_path / "localshare"),
        AGI_CLUSTER_SHARE=str(cluster_share),
        envars={},
        share_root_path=lambda: cluster_share,
    )
    args_env = module._app_args_env_for_cluster(
        env,
        {"cluster_enabled": True, "workers_data_path": str(workflow_root)},
    )

    assert args_env.resolve_share_path("valid/output") == workflow_root / "valid/output"
    assert args_env.resolve_share_input_path("workflow/input") == workflow_input
    assert args_env.resolve_share_input_path("shared/input") == physical_input
    assert args_env.resolve_share_input_path(physical_input) == physical_input
    with pytest.raises(ValueError, match="share root"):
        args_env.resolve_share_path(physical_input)
    for escaped in (outside, "../outside", "escape-link/payload"):
        with pytest.raises(ValueError, match="share root"):
            args_env.resolve_share_path(escaped)
        with pytest.raises(ValueError, match="share root"):
            args_env.resolve_share_input_path(escaped)


@pytest.mark.parametrize(
    "workers_data_path",
    (None, "", ".", "./", "./.", "~", "~/", "/", "//", "/./"),
    ids=(
        "parent-escape",
        "empty-root",
        "dot",
        "dot-slash",
        "dot-chain",
        "home",
        "home-slash",
        "root",
        "double-root",
        "root-dot",
    ),
)
def test_cluster_app_args_env_rejects_invalid_form_output_without_persisting(
    tmp_path,
    workers_data_path,
):
    module = _load_orchestrate_module()
    form_path = REPO_ROOT / "src/agilab/apps/builtin/minimal_app_project/src/app_args_form.py"
    settings_path = tmp_path / "minimal_app_project" / "app_settings.toml"
    settings_path.parent.mkdir()
    shutil.copyfile(form_path.parent / "app_settings.toml", settings_path)
    local_share = tmp_path / "localshare" / "agi"
    cluster_share = tmp_path / "clustershare" / "agi"
    local_share.mkdir(parents=True)
    cluster_share.mkdir(parents=True)
    env = SimpleNamespace(
        app="minimal_app_project",
        app_settings_file=str(settings_path),
        home_abs=tmp_path,
        agi_share_path=local_share,
        agi_share_path_abs=local_share,
        AGI_LOCAL_SHARE=str(local_share),
        AGI_CLUSTER_SHARE=str(cluster_share),
        envars={},
        share_root_path=lambda: local_share,
        humanize_validation_errors=lambda exc: [str(item) for item in exc.errors()],
    )
    args_env = module._app_args_env_for_cluster(
        env,
        {
            "cluster_enabled": True,
            "workers_data_path": (
                str(cluster_share) if workers_data_path is None else workers_data_path
            ),
        },
    )

    at = AppTest.from_file(str(form_path), default_timeout=30)
    at.session_state["env"] = args_env
    at.session_state["_env"] = args_env
    at.session_state["app_settings"] = {"args": {}, "cluster": {}}
    at.run()
    assert not at.exception
    settings_before = settings_path.read_bytes()
    args_before = dict(at.session_state["app_settings"]["args"])

    escaped_output = (
        "../escaped-output"
        if workers_data_path is None
        else str(tmp_path / "outside-share" / "escaped-output")
    )
    at.text_input(key="minimal_app_project:app_args_form:data_out").set_value(escaped_output)
    at.run()

    assert not at.exception
    assert any("Invalid data_out path" in str(item.value) for item in at.error)
    assert settings_path.read_bytes() == settings_before
    assert dict(at.session_state["app_settings"]["args"]) == args_before
    assert not any("Saved to" in str(item.value) for item in at.success)
    assert not any("Resolved input" in str(item.value) for item in at.caption)


def test_cluster_args_share_warning_accepts_configured_cluster_share(tmp_path):
    module = _load_orchestrate_module()
    local_share = tmp_path / "localshare" / "agi"
    cluster_share = tmp_path / "clustershare" / "agi"
    local_share.mkdir(parents=True)
    cluster_share.mkdir(parents=True)
    env = SimpleNamespace(
        home_abs=tmp_path,
        agi_share_path=Path("localshare/agi"),
        AGI_LOCAL_SHARE=str(local_share),
        AGI_CLUSTER_SHARE=str(cluster_share),
        envars={},
    )

    warning = module._cluster_args_share_warning(
        env,
        {
            "cluster_enabled": True,
            "workers_data_path": str(cluster_share),
        },
    )

    assert warning is None


def test_cluster_args_share_warning_accepts_sshfs_contract_with_local_scheduler_source(
    monkeypatch, tmp_path
):
    module = _load_orchestrate_module()
    monkeypatch.setattr(module, "_looks_like_shared_path", lambda _path: False)
    monkeypatch.setattr(module, "_fstype_for_path", lambda _path: "apfs")
    local_share = tmp_path / "localshare" / "agi"
    scheduler_share = tmp_path / "clustershare" / "agi"
    local_share.mkdir(parents=True)
    scheduler_share.mkdir(parents=True)
    env = SimpleNamespace(
        home_abs=tmp_path,
        agi_share_path=Path("localshare/agi"),
        AGI_LOCAL_SHARE=str(local_share),
        AGI_CLUSTER_SHARE=str(scheduler_share),
        envars={},
    )

    warning = module._cluster_args_share_warning(
        env,
        {
            "cluster_enabled": True,
            "workers_data_path": "/home/agi/clustershare/agi",
            "workers": {"192.168.20.130": 1},
        },
    )

    assert warning is None


def test_cluster_args_share_warning_accepts_local_cluster_on_local_filesystem(
    monkeypatch, tmp_path
):
    module = _load_orchestrate_module()
    monkeypatch.setattr(module, "_looks_like_shared_path", lambda _path: False)
    monkeypatch.setattr(module, "_fstype_for_path", lambda _path: "apfs")
    local_share = tmp_path / "localshare" / "agi"
    scheduler_share = tmp_path / "clustershare" / "agi"
    local_share.mkdir(parents=True)
    scheduler_share.mkdir(parents=True)
    env = SimpleNamespace(
        home_abs=tmp_path,
        agi_share_path=Path("localshare/agi"),
        AGI_LOCAL_SHARE=str(local_share),
        AGI_CLUSTER_SHARE=str(scheduler_share),
        envars={},
    )

    warning = module._cluster_args_share_warning(
        env,
        {
            "cluster_enabled": True,
            "workers_data_path": "/home/agi/clustershare/agi",
            "workers": {"127.0.0.1": 2},
        },
    )

    assert warning is None


def test_cluster_args_share_warning_accepts_cluster_share_as_active_share_path(
    monkeypatch, tmp_path
):
    module = _load_orchestrate_module()
    monkeypatch.setattr(module, "_looks_like_shared_path", lambda _path: False)
    monkeypatch.setattr(module, "_fstype_for_path", lambda _path: "apfs")
    local_share = tmp_path / "localshare" / "agi"
    scheduler_share = tmp_path / "clustershare" / "agi"
    local_share.mkdir(parents=True)
    scheduler_share.mkdir(parents=True)
    env = SimpleNamespace(
        home_abs=tmp_path,
        agi_share_path=scheduler_share,
        agi_share_path_abs=scheduler_share,
        AGI_LOCAL_SHARE=str(local_share),
        AGI_CLUSTER_SHARE=str(scheduler_share),
        envars={
            "AGI_LOCAL_SHARE": str(local_share),
            "AGI_CLUSTER_SHARE": str(scheduler_share),
        },
    )

    warning = module._cluster_args_share_warning(
        env,
        {
            "cluster_enabled": True,
            "workers_data_path": str(scheduler_share),
            "workers": {"192.168.20.130": 1},
        },
    )

    assert warning is None


def test_cluster_args_share_warning_rejects_cluster_share_that_points_to_local_share(
    monkeypatch, tmp_path
):
    module = _load_orchestrate_module()
    monkeypatch.setattr(module, "_looks_like_shared_path", lambda _path: False)
    monkeypatch.setattr(module, "_fstype_for_path", lambda _path: "apfs")
    local_share = tmp_path / "localshare" / "agi"
    local_share.mkdir(parents=True)
    env = SimpleNamespace(
        home_abs=tmp_path,
        agi_share_path=Path("localshare/agi"),
        AGI_LOCAL_SHARE=str(local_share),
        AGI_CLUSTER_SHARE=str(local_share),
        envars={},
    )

    warning = module._cluster_args_share_warning(
        env,
        {
            "cluster_enabled": True,
            "workers_data_path": "/home/agi/clustershare/agi",
            "workers": {"192.168.20.130": 1},
        },
    )

    assert warning is not None
    assert "worker-side SSHFS/shared mount target" in warning


def test_cluster_args_share_warning_reports_stale_local_workers_path(
    monkeypatch, tmp_path
):
    module = _load_orchestrate_module()
    monkeypatch.setattr(module, "_looks_like_shared_path", lambda _path: False)
    local_share = tmp_path / "localshare" / "agi"
    local_share.mkdir(parents=True)
    env = SimpleNamespace(
        home_abs=tmp_path,
        agi_share_path=Path("localshare/agi"),
        AGI_LOCAL_SHARE=str(local_share),
        AGI_CLUSTER_SHARE="",
        envars={},
    )

    warning = module._cluster_args_share_warning(
        env,
        {
            "cluster_enabled": True,
            "workers_data_path": str(local_share),
            "workers": {"192.168.20.130": 1},
        },
    )

    assert warning is not None
    assert "appears local" in warning
    assert "worker-side SSHFS/shared mount target" in warning
    assert str(local_share) in warning


def test_benchmark_display_date_uses_mtime_fallback(tmp_path: Path, monkeypatch):
    module = _load_orchestrate_module()
    benchmark = tmp_path / "benchmark.json"
    benchmark.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(os.path, "getmtime", lambda _path: 0)

    date_value = module._benchmark_display_date(benchmark, "")

    assert date_value == module.datetime.fromtimestamp(0).strftime("%Y-%m-%d %H:%M:%S")


def test_execution_mode_options_hide_serve_when_app_disables_service_mode(monkeypatch):
    module = _load_orchestrate_module()

    monkeypatch.setattr(module, "supports_service_mode", lambda _env: False)
    assert module._execution_mode_options(
        SimpleNamespace(app="pytorch_playground_project")
    ) == ("Run now",)

    monkeypatch.setattr(module, "supports_service_mode", lambda _env: True)
    assert module._execution_mode_options(
        SimpleNamespace(app="flight_telemetry_project")
    ) == ("Run now", "Serve")


def test_benchmark_display_date_returns_empty_string_when_stat_fails(
    tmp_path: Path, monkeypatch
):
    module = _load_orchestrate_module()
    benchmark = tmp_path / "benchmark.json"
    benchmark.write_text("{}", encoding="utf-8")

    def _raise_stat(_path):
        raise OSError("missing")

    monkeypatch.setattr(os.path, "getmtime", _raise_stat)

    date_value = module._benchmark_display_date(benchmark, "")

    assert date_value == ""


def test_benchmark_display_date_imports_os_when_not_provided(
    tmp_path: Path, monkeypatch
):
    module = _load_orchestrate_page_helpers_module()
    benchmark = tmp_path / "benchmark.json"
    benchmark.write_text("{}", encoding="utf-8")
    monkeypatch.setattr("os.path.getmtime", lambda _path: 0)

    assert module.benchmark_display_date(
        benchmark, ""
    ) == module.datetime.fromtimestamp(0).strftime("%Y-%m-%d %H:%M:%S")


def test_orchestrate_page_resolves_workerless_helper_from_guarded_source(tmp_path):
    """A fresh page binds the real app contract helper through its import guard."""
    _prime_current_agilab_package()
    page_path = Path("src/agilab/pages/2_ORCHESTRATE.py").resolve()
    spec = importlib.util.spec_from_file_location(
        "agilab_orchestrate_dynamic_workerless_binding_tests", page_path
    )
    assert spec is not None and spec.loader is not None
    page = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(page)
    support = importlib.import_module("agilab.orchestrate.orchestrate_page_support")

    assert page.app_declares_workerless is support.app_declares_workerless
    project = tmp_path / "explicit_workerless_project"
    project.mkdir()
    env = SimpleNamespace(active_app=project)
    assert page.app_declares_workerless(env) is False
    (project / "pyproject.toml").write_text(
        "[project]\nname = 'explicit-workerless-project'\n"
        "[tool.agilab.app]\nruntime = 'local'\nworkerless = true\n",
        encoding="utf-8",
    )
    assert page.app_declares_workerless(env) is True


def test_orchestrate_run_readiness_blocks_sdk_local_mode_with_stale_worker():
    module = _load_orchestrate_module()
    install_status = {
        "manager_exists": True,
        "manager_ready": True,
        "worker_ready": False,
        "worker_exists": True,
        "worker_problem": "missing modules: torch",
    }

    assert module._run_mode_requires_worker_environment(0) is True
    assert module._run_mode_requires_worker_environment("0") is True
    assert (
        module._install_ready_for_run(install_status, worker_required=True) is False
    )
    assert "missing modules: torch" in module._install_block_reason_for_run(
        install_status, worker_required=True
    )


def test_orchestrate_run_readiness_blocks_scaled_mode_with_stale_worker():
    module = _load_orchestrate_module()
    install_status = {
        "manager_exists": True,
        "manager_ready": True,
        "worker_ready": False,
        "worker_exists": True,
        "worker_problem": "missing modules: torch",
    }

    assert module._run_mode_requires_worker_environment(1) is True
    assert module._run_mode_requires_worker_environment([0, "4"]) is True
    assert (
        module._install_ready_for_run(install_status, worker_required=True) is False
    )
    assert "missing modules: torch" in module._install_block_reason_for_run(
        install_status, worker_required=True
    )
