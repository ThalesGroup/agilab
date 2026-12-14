from __future__ import annotations

import hashlib
import importlib
import importlib.util
import json
import os
import re
from dataclasses import replace
from datetime import datetime
from pathlib import Path
import sys
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest

from agi_env.snippet_contract import snippet_contract_block


def _ensure_agilab_package_path() -> None:
    package_root = Path("src/agilab").resolve()
    package = sys.modules.get("agilab")
    package_spec = importlib.util.spec_from_file_location(
        "agilab",
        package_root / "__init__.py",
        submodule_search_locations=[str(package_root)],
    )
    if package is None:
        assert package_spec is not None and package_spec.loader is not None
        package = importlib.util.module_from_spec(package_spec)
        sys.modules["agilab"] = package
        package_spec.loader.exec_module(package)
        return

    package_paths = list(getattr(package, "__path__", []) or [])
    package_root_text = str(package_root)
    if package_root_text not in package_paths:
        package.__path__ = [package_root_text, *package_paths]
    package.__spec__ = package_spec
    package.__file__ = str(package_root / "__init__.py")
    package.__package__ = "agilab"


def _load_module(module_name: str, relative_path: str):
    _ensure_agilab_package_path()
    module_path = Path(relative_path)
    importlib.invalidate_caches()
    spec = importlib.util.spec_from_file_location(module_name, module_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


pipeline_lab = _load_module("agilab.pipeline_lab", "src/agilab/pipeline_lab.py")


@pytest.fixture(autouse=True)
def isolate_workflow_cockpit(monkeypatch, request):
    # These stage-editor tests use a deliberately small UI fake. The cockpit's
    # tables and tabs are exercised by its model tests and native page tests.
    # The previous provider skipped this fragment outside its script runtime.
    if request.node.name.startswith("test_display_lab_tab"):
        monkeypatch.setattr(pipeline_lab, "_render_workflow_cockpit", lambda **kwargs: None)


class _State(dict):
    def __getattr__(self, name):
        try:
            return self[name]
        except KeyError as exc:
            raise AttributeError(name) from exc

    def __setattr__(self, name, value):
        self[name] = value


class _Ctx:
    def __init__(self, owner=None):
        self._owner = owner

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def __getattr__(self, name):
        if self._owner is None:
            raise AttributeError(name)
        return getattr(self._owner, name)


class _FakeColumnConfig:
    @staticmethod
    def SelectboxColumn(label, **kwargs):
        return {"type": "selectbox", "label": label, **kwargs}


class _FakeStreamlit:
    def __init__(
        self,
        session_state=None,
        *,
        buttons=None,
        selectboxes=None,
        multiselects=None,
        checkboxes=None,
        data_editors=None,
    ):
        self.session_state = _State(session_state or {})
        self._buttons = buttons or {}
        self._selectboxes = selectboxes or {}
        self._multiselects = multiselects or {}
        self._checkboxes = checkboxes or {}
        self._data_editors = data_editors or {}
        self.messages: list[tuple[str, str]] = []
        self.button_calls: list[tuple[str, dict[str, object]]] = []
        self.data_editor_calls: list[tuple[str, dict[str, object]]] = []
        self.dataframes: list[object] = []
        self.graphviz_sources: list[str] = []
        self.multiselect_calls: list[tuple[str, list[object], str | None]] = []
        self.checkbox_calls: list[tuple[str, str | None]] = []
        self.selectbox_calls: list[tuple[str, list[object], str | None]] = []
        self.text_area_labels: list[str] = []
        self.column_config = _FakeColumnConfig()

    def fragment(self, func):
        return func

    def info(self, message):
        self.messages.append(("info", str(message)))

    def warning(self, message):
        self.messages.append(("warning", str(message)))

    def caption(self, message):
        self.messages.append(("caption", str(message)))

    def markdown(self, message, **_kwargs):
        self.messages.append(("markdown", str(message)))

    def code(self, message, language=None, **_kwargs):
        self.messages.append(("code", str(message)))

    def error(self, message):
        self.messages.append(("error", str(message)))

    def success(self, message):
        self.messages.append(("success", str(message)))

    def rerun(self):
        self.messages.append(("rerun", "called"))

    def expander(self, _label, expanded=False):
        self.messages.append(("expander", str(expanded)))
        return _Ctx(self)

    def form(self, key, **_kwargs):
        self.messages.append(("form", str(key)))
        return _Ctx(self)

    def form_submit_button(self, label, key=None, **kwargs):
        return self.button(label, key=key, **kwargs)

    def columns(self, specs, gap=None):
        count = len(specs) if isinstance(specs, (list, tuple)) else int(specs)
        return [_Ctx(self) for _ in range(count)]

    def container(self, **_kwargs):
        return _Ctx(self)

    def multiselect(self, _label, options, key=None, format_func=None, help=None):
        self.multiselect_calls.append((str(_label), list(options), key))
        value = self._multiselects.get(key, self.session_state.get(key, list(options)))
        self.session_state[key] = list(value)
        return list(value)

    def graphviz_chart(self, chart, width=None):
        self.graphviz_sources.append(str(chart))
        self.messages.append(("graphviz", str(bool(chart))))

    def metric(self, label, value, delta=None, help=None):
        self.messages.append(("metric", f"{label}={value}"))

    def dataframe(self, data, **_kwargs):
        self.dataframes.append(data)
        self.messages.append(("dataframe", str(len(data) if hasattr(data, "__len__") else "unknown")))

    def divider(self):
        self.messages.append(("divider", "called"))

    def empty(self):
        return _Ctx(self)

    def selectbox(self, _label, options, key=None, help=None, **_kwargs):
        self.selectbox_calls.append((str(_label), list(options), key))
        value = self._selectboxes.get(key, self.session_state.get(key, options[0]))
        self.session_state[key] = value
        return value

    def text_area(self, _label, key=None, placeholder=None, label_visibility=None, on_change=None, **_kwargs):
        self.text_area_labels.append(str(_label))
        self.session_state.setdefault(key, "")
        return self.session_state[key]

    def text_input(self, _label, value="", disabled=False, key=None, **_kwargs):
        self.session_state.setdefault(key, value)
        return self.session_state[key]

    def checkbox(self, _label, value=False, key=None, **_kwargs):
        self.checkbox_calls.append((str(_label), key))
        lookup_key = key or _label
        checked = self._checkboxes.get(lookup_key, self.session_state.get(lookup_key, value))
        self.session_state[lookup_key] = bool(checked)
        return bool(checked)

    def data_editor(self, data, key=None, **_kwargs):
        self.data_editor_calls.append((str(key), dict(_kwargs)))
        if key in self._data_editors:
            value = self._data_editors[key]
        else:
            value = self.session_state.get(key, data)
        self.session_state[key] = value
        length = len(value) if hasattr(value, "__len__") else "unknown"
        self.messages.append(("data_editor", f"{key}={length}"))
        return value

    def button(self, _label, key=None, **_kwargs):
        self.button_calls.append((str(key or _label), dict(_kwargs)))
        return bool(self._buttons.get(key or _label, False))

    def download_button(self, _label, *, key=None, **_kwargs):
        self.messages.append(("download_button", str(key or _label)))
        return False


def _load_pipeline_lab_with_missing(*missing_modules: str):
    module_name = f"agilab.pipeline_lab_fallback_{len(missing_modules)}_{abs(hash(missing_modules))}"
    original_import = __import__
    original_import_module = importlib.import_module

    def _patched_import(name, globals=None, locals=None, fromlist=(), level=0):
        if name in missing_modules:
            exc = ModuleNotFoundError(name)
            exc.name = name
            raise exc
        return original_import(name, globals, locals, fromlist, level)

    def _patched_import_module(name, package=None):
        if name in missing_modules:
            exc = ModuleNotFoundError(name)
            exc.name = name
            raise exc
        return original_import_module(name, package)

    with (
        patch("builtins.__import__", _patched_import),
        patch("importlib.import_module", _patched_import_module),
    ):
        return _load_module(module_name, "src/agilab/pipeline_lab.py")


def _make_lab_deps(**overrides):
    defaults = dict(
        load_all_stages=lambda *_args, **_kwargs: [],
        save_stage=lambda *_args, **_kwargs: None,
        remove_stage=lambda *_args, **_kwargs: None,
        force_persist_stage=lambda *_args, **_kwargs: None,
        capture_pipeline_snapshot=lambda *_args, **_kwargs: {},
        restore_pipeline_snapshot=lambda *_args, **_kwargs: None,
        run_all_stages=lambda *_args, **_kwargs: None,
        prepare_run_log_file=lambda *_args, **_kwargs: None,
        get_run_placeholder=lambda *_args, **_kwargs: None,
        push_run_log=lambda *_args, **_kwargs: None,
        rerun_fragment_or_app=lambda *_args, **_kwargs: None,
        bump_history_revision=lambda *_args, **_kwargs: None,
        ask_gpt=lambda *_args, **_kwargs: ["", "generated question", "model", "print('ok')"],
        configure_assistant_engine=lambda *_args, **_kwargs: None,
        maybe_autofix_generated_code=lambda *_args, **_kwargs: None,
        load_df_cached=lambda *_args, **_kwargs: None,
        ensure_safe_service_template=lambda *_args, **_kwargs: None,
        inspect_pipeline_run_lock=lambda *_args, **_kwargs: None,
        refresh_pipeline_run_lock=lambda *_args, **_kwargs: None,
        acquire_pipeline_run_lock=lambda *_args, **_kwargs: None,
        release_pipeline_run_lock=lambda *_args, **_kwargs: None,
        label_for_stage_runtime=lambda *_args, **_kwargs: "",
        python_for_stage=lambda *_args, **_kwargs: "python",
        python_for_venv=lambda *_args, **_kwargs: "python",
        stream_run_command=lambda *_args, **_kwargs: None,
        run_locked_stage=lambda *_args, **_kwargs: None,
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (None, None),
        render_pipeline_view=lambda *_args, **_kwargs: None,
        default_df="",
        safe_service_template_filename="AGI_serve_safe_start_template.py",
        safe_service_template_marker="# marker",
    )
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


def _safe_action_stage(*, pinned: bool, question: str = "keep Paris rows") -> dict[str, Any]:
    contract = {
        "schema_version": pipeline_lab._generated_actions_module.GENERATED_ACTIONS_SCHEMA_VERSION,
        "kind": pipeline_lab._generated_actions_module.GENERATED_ACTIONS_KIND,
        "actions": [{"action": "filter_rows", "column": "station", "operator": "eq", "value": "Paris"}],
        "notes": question,
    }
    extra_fields = pipeline_lab.stage_generation_extra_fields(
        contract,
        mode=pipeline_lab.GENERATION_MODE_SAFE_ACTIONS,
        pinned=pinned,
    )
    return {
        "D": "",
        "Q": question,
        "M": "safe-model",
        "C": pipeline_lab.safe_action_contract_stage_code(contract),
        "E": "",
        **extra_fields,
    }


def _safe_action_option_label(stage: dict[str, Any], *, stage_index: int = 0) -> str:
    digest = str(stage[pipeline_lab.STAGE_ACTION_CONTRACT_SHA256_FIELD])[:8]
    state = "pinned" if bool(stage[pipeline_lab.STAGE_SAFE_ACTION_PINNED_FIELD]) else "saved"
    return f"Stage {stage_index + 1} [{state}]: Safe action contract: filter rows. ({digest})"


def test_valid_runtime_path_rejects_non_runtime_roots(monkeypatch):
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw).strip() if raw else "")
    monkeypatch.setattr(pipeline_lab, "_is_valid_runtime_root", lambda raw: str(raw) == "/valid/runtime")

    assert pipeline_lab._valid_runtime_path(" /valid/runtime ") == "/valid/runtime"
    assert pipeline_lab._valid_runtime_path("/tmp/exported_notebooks/demo.ipynb") == ""
    assert pipeline_lab._valid_runtime_path("") == ""


def test_valid_runtime_choices_filters_invalid_and_deduplicates(monkeypatch):
    valid_paths = {"/valid/runtime_a", "/valid/runtime_b"}
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw).strip() if raw else "")
    monkeypatch.setattr(pipeline_lab, "_is_valid_runtime_root", lambda raw: str(raw) in valid_paths)

    assert pipeline_lab._valid_runtime_choices(
        [
            "/valid/runtime_a",
            "/tmp/exported_notebooks/demo.ipynb",
            "/valid/runtime_a",
            None,
            " /valid/runtime_b ",
        ]
    ) == ["/valid/runtime_a", "/valid/runtime_b"]


def test_get_existing_snippets_deduplicates_and_disambiguates_labels(monkeypatch, tmp_path):
    stages_file = tmp_path / "lab_stages.toml"
    stages_file.write_text("", encoding="utf-8")

    snippet_dir = tmp_path / "snippets"
    snippet_dir.mkdir()
    explicit_snippet = snippet_dir / "AGI_run.py"
    explicit_snippet.write_text("print('explicit')\n", encoding="utf-8")

    safe_template = tmp_path / "templates" / "AGI_run.py"
    safe_template.parent.mkdir(parents=True)
    safe_template.write_text("print('safe')\n", encoding="utf-8")

    runenv_dir = tmp_path / "runenv"
    runenv_dir.mkdir()
    runenv_snippet = runenv_dir / "AGI_run_flight_telemetry.py"
    runenv_snippet.write_text("print('runenv')\n", encoding="utf-8")

    app_settings = tmp_path / "app_settings.toml"
    app_settings.write_text("x=1\n", encoding="utf-8")
    settings_time = datetime(2026, 4, 1, 11, 0, 0).timestamp()
    new_time = datetime(2026, 4, 1, 12, 0, 0).timestamp()
    os.utime(app_settings, (settings_time, settings_time))
    os.utime(runenv_snippet, (new_time, new_time))

    fake_st = SimpleNamespace(session_state={"snippet_file": str(explicit_snippet)})
    monkeypatch.setattr(pipeline_lab, "st", fake_st)

    env = SimpleNamespace(
        runenv=runenv_dir,
        app_settings_file=app_settings,
        app="flight_telemetry_project",
    )
    deps = SimpleNamespace(
        ensure_safe_service_template=lambda *_args, **_kwargs: safe_template,
        safe_service_template_filename="unused.py",
        safe_service_template_marker="marker",
    )

    option_map = pipeline_lab.get_existing_snippets(env, stages_file, deps)

    labels = list(option_map.keys())
    assert "AGI_run.py" in labels
    assert "AGI_run.py (templates)" in labels
    assert "AGI_run_flight_telemetry.py" in labels
    assert len(option_map) == 3


def test_get_existing_snippets_filters_stale_and_wrong_app_runenv_snippets(monkeypatch, tmp_path):
    stages_file = tmp_path / "lab_stages.toml"
    stages_file.write_text("", encoding="utf-8")

    runenv_dir = tmp_path / "runenv"
    runenv_dir.mkdir()

    stale_install = runenv_dir / "AGI_install_flight_telemetry.py"
    stale_install.write_text("print('stale')\n", encoding="utf-8")

    fresh_run = runenv_dir / "AGI_run_flight_telemetry.py"
    fresh_run.write_text("print('fresh')\n", encoding="utf-8")

    wrong_app_run = runenv_dir / "AGI_run_other.py"
    wrong_app_run.write_text("print('other')\n", encoding="utf-8")

    app_settings = tmp_path / "app_settings.toml"
    app_settings.write_text("x=1\n", encoding="utf-8")

    old_time = datetime(2026, 4, 1, 10, 0, 0).timestamp()
    new_time = datetime(2026, 4, 1, 12, 0, 0).timestamp()
    os.utime(stale_install, (old_time, old_time))
    os.utime(app_settings, (new_time, new_time))
    os.utime(fresh_run, (new_time + 60, new_time + 60))

    fake_st = SimpleNamespace(session_state={})
    monkeypatch.setattr(pipeline_lab, "st", fake_st)

    env = SimpleNamespace(
        runenv=runenv_dir,
        app_settings_file=app_settings,
        app="flight_telemetry_project",
    )
    deps = SimpleNamespace(
        ensure_safe_service_template=lambda *_args, **_kwargs: None,
        safe_service_template_filename="unused.py",
        safe_service_template_marker="marker",
    )

    option_map = pipeline_lab.get_existing_snippets(env, stages_file, deps)

    assert option_map == {"AGI_run_flight_telemetry.py": fresh_run}


def test_get_existing_snippets_warns_and_filters_stale_agi_api_snippets(monkeypatch, tmp_path):
    stages_file = tmp_path / "lab_stages.toml"
    stages_file.write_text("", encoding="utf-8")
    runenv_dir = tmp_path / "runenv"
    runenv_dir.mkdir()

    stale_snippet = runenv_dir / "AGI_install_flight_telemetry.py"
    stale_snippet.write_text(
        "from agi_cluster.agi_distributor import AGI\n"
        "async def main():\n"
        "    await AGI.install(None)\n",
        encoding="utf-8",
    )
    current_snippet = runenv_dir / "AGI_run_flight_telemetry.py"
    current_snippet.write_text(
        "from agi_cluster.agi_distributor import AGI\n"
        "from agi_env import AgiEnv\n"
        f"{snippet_contract_block(app='flight_telemetry_project')}\n"
        "async def main():\n"
        "    await AGI.run(AgiEnv(apps_path='/tmp/apps', app='flight_telemetry_project'))\n",
        encoding="utf-8",
    )

    app_settings = tmp_path / "app_settings.toml"
    app_settings.write_text("x=1\n", encoding="utf-8")
    settings_time = datetime(2026, 4, 1, 11, 0, 0).timestamp()
    new_time = datetime(2026, 4, 1, 12, 0, 0).timestamp()
    os.utime(app_settings, (settings_time, settings_time))
    os.utime(stale_snippet, (new_time, new_time))
    os.utime(current_snippet, (new_time, new_time))

    fake_st = _FakeStreamlit()
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    env = SimpleNamespace(runenv=runenv_dir, app_settings_file=app_settings, app="flight_telemetry_project")
    deps = SimpleNamespace(
        ensure_safe_service_template=lambda *_args, **_kwargs: None,
        safe_service_template_filename="unused.py",
        safe_service_template_marker="marker",
    )

    option_map = pipeline_lab.get_existing_snippets(env, stages_file, deps)

    assert option_map == {"AGI_run_flight_telemetry.py": current_snippet}
    warning_messages = [message for kind, message in fake_st.messages if kind == "warning"]
    assert warning_messages
    assert "AGILAB core snippet API changed" in warning_messages[0]
    assert str(stale_snippet) in warning_messages[0]


def test_get_existing_snippets_cleanup_button_deletes_stale_generated_snippets(monkeypatch, tmp_path):
    stages_file = tmp_path / "lab_stages.toml"
    stages_file.write_text("", encoding="utf-8")
    runenv_dir = tmp_path / "runenv"
    runenv_dir.mkdir()
    stale_snippet = runenv_dir / "AGI_run_flight_telemetry.py"
    stale_snippet.write_text(
        "from agi_cluster.agi_distributor import AGI\n"
        "async def main():\n"
        "    await AGI.run(None)\n",
        encoding="utf-8",
    )
    app_settings = tmp_path / "app_settings.toml"
    app_settings.write_text("x=1\n", encoding="utf-8")
    settings_time = datetime(2026, 4, 1, 11, 0, 0).timestamp()
    new_time = datetime(2026, 4, 1, 12, 0, 0).timestamp()
    os.utime(app_settings, (settings_time, settings_time))
    os.utime(stale_snippet, (new_time, new_time))

    reruns = []
    fake_st = _FakeStreamlit(
        {
            "snippet_file": str(stale_snippet),
            "clean_stale_snippets_flight_telemetry_project__armed": True,
        },
        buttons={"clean_stale_snippets_flight_telemetry_project__confirm": True},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    env = SimpleNamespace(runenv=runenv_dir, app_settings_file=app_settings, app="flight_telemetry_project")
    deps = SimpleNamespace(
        ensure_safe_service_template=lambda *_args, **_kwargs: None,
        rerun_fragment_or_app=lambda: reruns.append("rerun"),
        safe_service_template_filename="unused.py",
        safe_service_template_marker="marker",
    )

    option_map = pipeline_lab.get_existing_snippets(env, stages_file, deps)

    assert option_map == {}
    assert not stale_snippet.exists()
    assert "snippet_file" not in fake_st.session_state
    assert reruns == ["rerun"]
    assert any(kind == "success" and "Deleted 1 stale" in message for kind, message in fake_st.messages)


def test_get_existing_snippets_cleanup_warns_when_delete_fails(monkeypatch, tmp_path):
    stages_file = tmp_path / "lab_stages.toml"
    stages_file.write_text("", encoding="utf-8")
    runenv_dir = tmp_path / "runenv"
    runenv_dir.mkdir()
    stale_snippet = runenv_dir / "AGI_run_flight_telemetry.py"
    stale_snippet.write_text(
        "from agi_cluster.agi_distributor import AGI\n"
        "async def main():\n"
        "    await AGI.run(None)\n",
        encoding="utf-8",
    )
    app_settings = tmp_path / "app_settings.toml"
    app_settings.write_text("x=1\n", encoding="utf-8")
    settings_time = datetime(2026, 4, 1, 11, 0, 0).timestamp()
    new_time = datetime(2026, 4, 1, 12, 0, 0).timestamp()
    os.utime(app_settings, (settings_time, settings_time))
    os.utime(stale_snippet, (new_time, new_time))

    fake_st = _FakeStreamlit(
        {"clean_stale_snippets_flight_telemetry_project__armed": True},
        buttons={"clean_stale_snippets_flight_telemetry_project__confirm": True},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "clean_stale_snippet_files", lambda paths: ([], list(paths)))
    env = SimpleNamespace(runenv=runenv_dir, app_settings_file=app_settings, app="flight_telemetry_project")
    deps = SimpleNamespace(
        ensure_safe_service_template=lambda *_args, **_kwargs: None,
        safe_service_template_filename="unused.py",
        safe_service_template_marker="marker",
    )

    assert pipeline_lab.get_existing_snippets(env, stages_file, deps) == {}
    assert any(kind == "warning" and "Could not delete 1 stale" in message for kind, message in fake_st.messages)


def test_get_existing_snippets_handles_candidate_path_edge_cases(monkeypatch, tmp_path):
    stages_file = tmp_path / "lab_stages.toml"
    stages_file.write_text("", encoding="utf-8")

    snippet_dir = tmp_path / "snippets"
    snippet_dir.mkdir()

    class _BrokenCandidate:
        suffix = ".py"

        def __init__(self, path: Path):
            self._path = path
            self.name = path.name
            self.parent = path.parent

        def expanduser(self):
            raise RuntimeError("boom")

        def exists(self):
            return True

        def is_file(self):
            return True

        def resolve(self):
            raise OSError("resolve failed")

        def __str__(self):
            return str(self._path)

    snippet = snippet_dir / "AGI_run.py"
    snippet.write_text("print('ok')\n", encoding="utf-8")
    fake_st = SimpleNamespace(session_state={})
    monkeypatch.setattr(pipeline_lab, "st", fake_st)

    env = SimpleNamespace(runenv=None, app_settings_file=tmp_path / "missing.toml", app="flight_telemetry_project")
    deps = SimpleNamespace(
        ensure_safe_service_template=lambda *_args, **_kwargs: _BrokenCandidate(snippet),
        safe_service_template_filename="unused.py",
        safe_service_template_marker="marker",
    )

    option_map = pipeline_lab.get_existing_snippets(env, stages_file, deps)

    assert list(option_map.keys()) == ["AGI_run.py"]
    assert str(option_map["AGI_run.py"]) == str(snippet)


def test_get_existing_snippets_disambiguates_multiple_duplicate_labels(monkeypatch, tmp_path):
    stages_file = tmp_path / "lab_stages.toml"
    stages_file.write_text("", encoding="utf-8")
    fake_st = SimpleNamespace(session_state={})
    monkeypatch.setattr(pipeline_lab, "st", fake_st)

    root_a = tmp_path / "a"
    root_b = tmp_path / "b"
    root_c = tmp_path / "c"
    root_a.mkdir()
    root_b.mkdir()
    root_c.mkdir()
    for root in (root_a, root_b, root_c):
        (root / "AGI_run.py").write_text(f"print('{root.name}')\n", encoding="utf-8")

    env = SimpleNamespace(runenv=None, app_settings_file=tmp_path / "missing.toml", app="flight_telemetry_project")
    safe_templates = iter([root_b / "AGI_run.py"])
    deps = SimpleNamespace(
        ensure_safe_service_template=lambda *_args, **_kwargs: next(safe_templates),
        safe_service_template_filename="unused.py",
        safe_service_template_marker="marker",
    )

    monkeypatch.setitem(fake_st.session_state, "snippet_file", str(root_c / "AGI_run.py"))
    option_map = pipeline_lab.get_existing_snippets(env, root_a / "lab_stages.toml", deps)

    assert list(option_map.keys()) == [
        "AGI_run.py",
        "AGI_run.py (b)",
        "AGI_run.py (c)",
    ]


def test_get_existing_snippets_skips_exact_duplicate_paths(monkeypatch, tmp_path):
    stages_file = tmp_path / "lab_stages.toml"
    stages_file.write_text("", encoding="utf-8")
    snippet = tmp_path / "AGI_run.py"
    snippet.write_text("print('same')\n", encoding="utf-8")

    fake_st = SimpleNamespace(session_state={"snippet_file": str(snippet)})
    monkeypatch.setattr(pipeline_lab, "st", fake_st)

    env = SimpleNamespace(runenv=None, app_settings_file=tmp_path / "missing.toml", app="flight_telemetry_project")
    deps = SimpleNamespace(
        ensure_safe_service_template=lambda *_args, **_kwargs: snippet,
        safe_service_template_filename="unused.py",
        safe_service_template_marker="marker",
    )

    option_map = pipeline_lab.get_existing_snippets(env, stages_file, deps)

    assert option_map == {"AGI_run.py": snippet}


def test_get_existing_snippets_uses_incremented_label_for_same_parent_names(monkeypatch, tmp_path):
    stages_file = tmp_path / "lab_stages.toml"
    stages_file.write_text("", encoding="utf-8")

    shared_left = tmp_path / "left" / "common"
    shared_right = tmp_path / "right" / "common"
    shared_left.mkdir(parents=True)
    shared_right.mkdir(parents=True)
    (shared_left / "AGI_run.py").write_text("print('left')\n", encoding="utf-8")
    (shared_right / "AGI_run.py").write_text("print('right')\n", encoding="utf-8")
    run_script = tmp_path / "AGI_run.py"
    run_script.write_text("print('root')\n", encoding="utf-8")

    fake_st = SimpleNamespace(session_state={"snippet_file": str(shared_left / "AGI_run.py")})
    monkeypatch.setattr(pipeline_lab, "st", fake_st)

    env = SimpleNamespace(runenv=None, app_settings_file=tmp_path / "missing.toml", app="flight_telemetry_project")
    deps = SimpleNamespace(
        ensure_safe_service_template=lambda *_args, **_kwargs: shared_right / "AGI_run.py",
        safe_service_template_filename="unused.py",
        safe_service_template_marker="marker",
    )

    option_map = pipeline_lab.get_existing_snippets(env, stages_file, deps)

    assert list(option_map.keys()) == [
        "AGI_run.py",
        "AGI_run.py (common)",
        "AGI_run.py (common #2)",
    ]


def test_get_existing_snippets_skips_runenv_files_with_unstatable_mtime(monkeypatch, tmp_path):
    stages_file = tmp_path / "lab_stages.toml"
    stages_file.write_text("", encoding="utf-8")
    runenv_dir = tmp_path / "runenv"
    runenv_dir.mkdir()
    bad_run = runenv_dir / "AGI_run_flight_telemetry.py"
    bad_run.write_text("print('bad')\n", encoding="utf-8")

    app_settings = tmp_path / "app_settings.toml"
    app_settings.write_text("x=1\n", encoding="utf-8")
    fake_st = SimpleNamespace(session_state={})
    monkeypatch.setattr(pipeline_lab, "st", fake_st)

    original_stat = Path.stat

    def _patched_stat(self, *args, **kwargs):
        if self == bad_run:
            raise OSError("stat failed")
        return original_stat(self, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", _patched_stat)

    env = SimpleNamespace(runenv=runenv_dir, app_settings_file=app_settings, app="flight_telemetry_project")
    deps = SimpleNamespace(
        ensure_safe_service_template=lambda *_args, **_kwargs: None,
        safe_service_template_filename="unused.py",
        safe_service_template_marker="marker",
    )

    assert pipeline_lab.get_existing_snippets(env, stages_file, deps) == {}


def test_get_existing_snippets_ignores_runenv_glob_errors(monkeypatch, tmp_path):
    stages_file = tmp_path / "lab_stages.toml"
    stages_file.write_text("", encoding="utf-8")
    runenv_dir = tmp_path / "runenv"
    runenv_dir.mkdir()
    fake_st = SimpleNamespace(session_state={})
    monkeypatch.setattr(pipeline_lab, "st", fake_st)

    original_glob = Path.glob

    def _patched_glob(self, pattern, *args, **kwargs):
        if self == runenv_dir:
            raise OSError("glob failed")
        return original_glob(self, pattern, *args, **kwargs)

    monkeypatch.setattr(Path, "glob", _patched_glob)

    env = SimpleNamespace(runenv=runenv_dir, app_settings_file=tmp_path / "missing.toml", app="flight_telemetry_project")
    deps = SimpleNamespace(
        ensure_safe_service_template=lambda *_args, **_kwargs: None,
        safe_service_template_filename="unused.py",
        safe_service_template_marker="marker",
    )

    assert pipeline_lab.get_existing_snippets(env, stages_file, deps) == {}


def test_pipeline_lab_import_falls_back_when_pipeline_modules_are_unavailable():
    fallback = _load_pipeline_lab_with_missing("agilab.pipeline_stages", "agilab.pipeline_runtime")

    assert callable(fallback.get_existing_snippets)
    assert callable(fallback.display_lab_tab)
    assert fallback.ORCHESTRATE_LOCKED_STAGE_KEY == pipeline_lab.ORCHESTRATE_LOCKED_STAGE_KEY


def test_pipeline_lab_import_falls_back_when_code_editor_support_is_unavailable():
    fallback = _load_pipeline_lab_with_missing("agilab.code_editor_support")

    assert fallback.normalize_custom_buttons([{"name": "Run"}]) == [{"name": "Run"}]
    assert fallback.normalize_custom_buttons({"buttons": [{"name": "Run"}]}) == [{"name": "Run"}]


def test_pipeline_lab_import_fallback_raises_when_code_editor_support_local_spec_is_missing(monkeypatch):
    original_spec = importlib.util.spec_from_file_location

    def _fake_spec(name, location, *args, **kwargs):
        if name == "agilab_code_editor_support_fallback":
            return None
        return original_spec(name, location, *args, **kwargs)

    monkeypatch.setattr(importlib.util, "spec_from_file_location", _fake_spec)

    with pytest.raises(ModuleNotFoundError, match="code_editor_support"):
        _load_pipeline_lab_with_missing("agilab.code_editor_support")


def test_pipeline_lab_import_fallback_raises_when_pipeline_stages_local_spec_is_missing(monkeypatch):
    original_spec = importlib.util.spec_from_file_location

    def _fake_spec(name, location, *args, **kwargs):
        if name == "agilab_pipeline_stages_fallback":
            return None
        return original_spec(name, location, *args, **kwargs)

    monkeypatch.setattr(importlib.util, "spec_from_file_location", _fake_spec)

    with pytest.raises(ModuleNotFoundError, match="pipeline_stages"):
        _load_pipeline_lab_with_missing("agilab.pipeline_stages", "agilab.pipeline_runtime")


def test_pipeline_lab_import_fallback_raises_when_pipeline_runtime_local_spec_is_missing(monkeypatch):
    original_spec = importlib.util.spec_from_file_location

    def _fake_spec(name, location, *args, **kwargs):
        if name == "agilab_pipeline_runtime_fallback":
            return None
        return original_spec(name, location, *args, **kwargs)

    monkeypatch.setattr(importlib.util, "spec_from_file_location", _fake_spec)

    with pytest.raises(ModuleNotFoundError, match="pipeline_runtime"):
        _load_pipeline_lab_with_missing("agilab.pipeline_stages", "agilab.pipeline_runtime")


def test_pipeline_lab_helper_functions_cover_editor_text_and_engine_defaults():
    assert pipeline_lab._normalize_editor_text(None) == ""
    assert pipeline_lab._normalize_editor_text("   ") == ""
    assert pipeline_lab._normalize_editor_text("print('ok')") == "print('ok')"

    assert pipeline_lab._resolve_stage_engine("", "", "") == "runpy"
    assert pipeline_lab._resolve_stage_engine("", "", "/tmp/runtime") == "agi.run"
    assert pipeline_lab._resolve_stage_engine("agi.run", "runpy", "") == "agi.run"
    assert pipeline_lab._resolve_stage_engine("", "runpy", "") == "runpy"


def test_repo_root_for_multi_app_dag_falls_back_when_data_catalog_missing(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    original_is_dir = Path.is_dir

    def no_docs_data(self: Path):
        if self.as_posix().endswith("docs/source/data"):
            return False
        return original_is_dir(self)

    monkeypatch.setattr(Path, "is_dir", no_docs_data)

    assert pipeline_lab._repo_root_for_multi_app_dag() == Path(pipeline_lab.__file__).resolve().parents[2]


def test_multi_app_dag_display_name_ignores_blank_payload_labels(tmp_path):
    dag_path = tmp_path / "fallback_name.json"
    dag_path.write_text(json.dumps({"label": "   ", "dag_id": "   "}) + "\n", encoding="utf-8")

    assert pipeline_lab._multi_app_dag_display_name(str(dag_path), Path.cwd()) == "fallback_name"


def test_global_runner_panel_uses_flight_two_app_dag_and_persists_state(monkeypatch, tmp_path):
    fake_st = _FakeStreamlit()
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    env = SimpleNamespace(app="flight_telemetry_project", target="flight_telemetry_project")

    pipeline_lab._render_global_runner_state_panel(env, tmp_path, "demo")

    state_path = tmp_path / ".agilab" / "runner_state.json"
    assert state_path.is_file()
    state = pipeline_lab.load_runner_state(state_path)
    assert state["source"]["dag_path"] == "src/agilab/apps/builtin/flight_telemetry_project/dag_templates/flight_to_weather.json"
    assert fake_st.session_state["demo_pipeline_scope"] == pipeline_lab.PIPELINE_SCOPE_MULTI_APP_DAG
    assert fake_st.session_state["demo_global_runner_source"] == pipeline_lab.GLOBAL_DAG_SOURCE_APP_TEMPLATES
    assert state["summary"]["runnable_unit_ids"] == ["flight_context"]
    assert state["summary"]["blocked_unit_ids"] == ["weather_forecast_review"]
    assert ("expander", "True") in fake_st.messages
    assert ("metric", "Steps=2") in fake_st.messages
    assert any(kind == "caption" and "2 stages · 1 ready · 1 waiting" in message for kind, message in fake_st.messages)
    assert fake_st.session_state["demo_global_runner_graph_stage"] == "flight_context"
    assert ("dataframe", "2") in fake_st.messages
    edit_token = pipeline_lab._multi_app_dag_source_token(
        "src/agilab/apps/builtin/flight_telemetry_project/dag_templates/flight_to_weather.json"
    )
    assert ("Edit plan", f"demo_global_runner_edit_contract_{edit_token}") in fake_st.checkbox_calls
    assert not fake_st.multiselect_calls


def test_global_runner_panel_uses_active_app_dag_template(monkeypatch, tmp_path):
    fake_st = _FakeStreamlit()
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    env = SimpleNamespace(app="uav_queue_project", target="uav_queue_project")

    pipeline_lab._render_global_runner_state_panel(env, tmp_path, "demo")

    state = pipeline_lab.load_runner_state(tmp_path / ".agilab" / "runner_state.json")
    assert fake_st.session_state["demo_pipeline_scope"] == pipeline_lab.PIPELINE_SCOPE_MULTI_APP_DAG
    assert state["source"]["dag_path"] == (
        "src/agilab/apps/builtin/uav_queue_project/dag_templates/uav_queue_to_relay.json"
    )
    assert fake_st.session_state["demo_global_runner_source"] == pipeline_lab.GLOBAL_DAG_SOURCE_APP_TEMPLATES
    assert state["summary"]["runnable_unit_ids"] == ["queue_baseline"]
    assert state["summary"]["blocked_unit_ids"] == ["relay_followup"]
    assert any(kind == "caption" and message.startswith("Executable ·") for kind, message in fake_st.messages)
    assert any(kind == "caption" and message.startswith("Runs with:") for kind, message in fake_st.messages)
    assert any(call[0] == "demo_global_runner_run_next_stage" for call in fake_st.button_calls)


def test_global_runner_panel_explains_empty_app_template_and_workspace_sources(monkeypatch, tmp_path):
    repo_root = tmp_path / "repo"
    repo_root.mkdir()
    env = SimpleNamespace(app="unknown_project", target="unknown_project")

    monkeypatch.setattr(pipeline_lab, "_repo_root_for_multi_app_dag", lambda: repo_root)
    monkeypatch.setattr(pipeline_lab, "_global_runner_dag_path", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(pipeline_lab, "_multi_app_dag_app_template_options", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(pipeline_lab, "_multi_app_dag_sample_options", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(pipeline_lab, "_multi_app_dag_workspace_options", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(
        pipeline_lab,
        "_load_or_create_global_runner_state",
        lambda *_args, **_kwargs: (
            {"summary": {}, "source": {}, "units": [], "events": [], "artifacts": []},
            tmp_path / "state.json",
            None,
        ),
    )
    monkeypatch.setattr(pipeline_lab, "_render_global_runner_state_view", lambda **_kwargs: None)

    app_template_st = _FakeStreamlit(
        {
            "demo_pipeline_scope": pipeline_lab.PIPELINE_SCOPE_MULTI_APP_DAG,
            "demo_global_runner_source": pipeline_lab.GLOBAL_DAG_SOURCE_APP_TEMPLATES,
        }
    )
    monkeypatch.setattr(pipeline_lab, "st", app_template_st)
    pipeline_lab._render_global_runner_state_panel(env, tmp_path, "demo")
    assert (
        "info",
        "No app workflow template is bundled for this active project yet.",
    ) in app_template_st.messages

    workspace_st = _FakeStreamlit(
        {
            "demo_pipeline_scope": pipeline_lab.PIPELINE_SCOPE_MULTI_APP_DAG,
            "demo_global_runner_source": pipeline_lab.GLOBAL_DAG_SOURCE_WORKSPACE,
        }
    )
    monkeypatch.setattr(pipeline_lab, "st", workspace_st)
    pipeline_lab._render_global_runner_state_panel(env, tmp_path, "demo")
    assert ("info", "No workspace plan has been saved for this project yet.") in workspace_st.messages


def test_global_runner_readiness_summary_prioritizes_running_and_scope():
    summary = pipeline_lab._multi_app_dag_readiness_summary(
        {
            "summary": {
                "unit_count": 3,
                "runnable_unit_ids": ["beta"],
                "blocked_unit_ids": ["gamma"],
                "running_unit_ids": ["alpha"],
                "completed_unit_ids": [],
                "failed_unit_ids": [],
            },
            "provenance": {"real_app_execution": True},
            "units": [
                {
                    "id": "gamma",
                    "dispatch_status": "blocked",
                    "artifact_dependencies": [{"artifact": "alpha_metrics"}],
                    "operator_ui": {"blocked_by_artifacts": ["alpha_metrics"]},
                }
            ],
        }
    )

    assert summary["stage_count"] == 3
    assert summary["dependency_count"] == 1
    assert summary["next_action"] == "Monitor running step `alpha`."
    assert summary["execution_scope"] == "live app execution"


def test_global_runner_readiness_summary_describes_blocked_artifact():
    summary = pipeline_lab._multi_app_dag_readiness_summary(
        {
            "summary": {
                "unit_count": 1,
                "runnable_unit_ids": [],
                "blocked_unit_ids": ["consumer"],
                "running_unit_ids": [],
                "completed_unit_ids": [],
                "failed_unit_ids": [],
            },
            "units": [
                {
                    "id": "consumer",
                    "dispatch_status": "blocked",
                    "artifact_dependencies": [{"artifact": "producer_metrics"}],
                    "operator_ui": {"blocked_by_artifacts": ["producer_metrics"]},
                }
            ],
        }
    )

    assert summary["next_action"] == "Wait for `consumer` until `producer_metrics` is ready."
    assert summary["execution_scope"] == "preview only, no app run"


def test_pipeline_stages_runner_state_builds_single_app_preview_dag(tmp_path):
    stages = [
        {"D": "Load data", "Q": "Load input dataframe", "M": "gpt-a", "C": "print('load')", "E": "", "R": ""},
        {"D": "", "Q": "Train model", "M": "gpt-b", "C": "print('train')", "E": "/tmp/runtime", "R": ""},
    ]
    env = SimpleNamespace(app="demo_project", target="demo_project")

    state = pipeline_lab._build_pipeline_stages_runner_state(
        env,
        stages_file=tmp_path / "lab_stages.toml",
        pipeline_stages=stages,
        now="2026-05-07T00:00:00Z",
    )

    assert state["source"]["source_type"] == "lab_stages"
    assert state["source"]["stage_count"] == 2
    assert state["source"]["stage_count"] == 2
    assert state["source"]["execution_order"] == ["stage_001", "stage_002"]
    assert state["summary"]["runnable_unit_ids"] == ["stage_001"]
    assert state["summary"]["blocked_unit_ids"] == ["stage_002"]
    first, second = state["units"]
    assert first["app"] == "demo_project"
    assert first["executor"] == "runpy"
    assert first["produces"] == [
        {"artifact": "stage_001_complete", "kind": "pipeline_stage_completion", "path": "pipeline/stage_001.json"}
    ]
    assert second["executor"] == "agi.run"
    assert second["depends_on"] == ["stage_001"]
    assert second["artifact_dependencies"][0]["artifact"] == "stage_001_complete"


def test_pipeline_stages_runner_state_writes_workflow_evidence(tmp_path):
    stages_file = tmp_path / "lab_stages.toml"
    stages_file.write_text("", encoding="utf-8")
    env = SimpleNamespace(app="demo_project", target="demo_project")

    state, state_path = pipeline_lab._load_or_create_pipeline_stages_runner_state(
        env,
        tmp_path,
        stages_file=stages_file,
        pipeline_stages=[{"D": "Load", "Q": "load data", "C": "print('load')", "M": "model-a"}],
        index_page="demo",
        session_state={},
    )
    evidence = pipeline_lab._latest_workflow_evidence_summary(state_path)

    assert state["summary"]["unit_count"] == 1
    assert evidence["available"] is True
    assert evidence["status_label"] == "planned"
    assert evidence["unit_count"] == 1
    assert evidence["phase"] == "planned"
    assert evidence["event_count"] == 1
    assert "Run next stage" in evidence["enabled_controls"]
    assert Path(evidence["manifest_path"]).is_file()
    assert Path(evidence["ledger_path"]).is_file()
    assert Path(evidence["graph_path"]).is_file()


def test_render_workflow_run_evidence_displays_latest_manifest(monkeypatch, tmp_path):
    fake_st = _FakeStreamlit()
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    state_path = tmp_path / ".agilab" / "runner_state.json"
    state = pipeline_lab._build_pipeline_stages_runner_state(
        SimpleNamespace(app="demo_project", target="demo_project"),
        stages_file=tmp_path / "lab_stages.toml",
        pipeline_stages=[
            {"D": "Load", "Q": "load data", "C": "print('load')", "M": "model-a"},
            {"D": "Train", "Q": "train model", "C": "print('train')", "M": "model-b"},
        ],
    )
    pipeline_lab.write_runner_state(state_path, state)
    pipeline_lab.write_workflow_run_evidence(
        state=state,
        state_path=state_path,
        repo_root=Path.cwd(),
        lab_dir=tmp_path,
        trigger={"surface": "test", "action": "render"},
    )

    pipeline_lab._render_workflow_run_evidence(state_path)

    assert ("markdown", "**Plan evidence**") in fake_st.messages
    assert ("metric", "Evidence=planned") in fake_st.messages
    assert ("metric", "Steps=2") in fake_st.messages
    assert ("metric", "Creates=2") in fake_st.messages
    assert ("metric", "Uses=1") in fake_st.messages
    assert any(
        kind == "caption" and "Runtime phase: `planned`; events: 1" in message
        for kind, message in fake_st.messages
    )
    assert any(kind == "caption" and message.startswith("Manifest: `") for kind, message in fake_st.messages)
    assert any(kind == "caption" and message.startswith("Ledger: `") for kind, message in fake_st.messages)
    assert any(kind == "caption" and message.startswith("Evidence graph: `") for kind, message in fake_st.messages)
    assert any(kind == "metric" and message.startswith("Nodes=") for kind, message in fake_st.messages)
    assert ("metric", "Graph=valid") in fake_st.messages
    assert any(kind == "markdown" and message == "**Nodes**" for kind, message in fake_st.messages)


def test_render_workflow_run_evidence_handles_missing_pointer(monkeypatch, tmp_path):
    fake_st = _FakeStreamlit()
    monkeypatch.setattr(pipeline_lab, "st", fake_st)

    pipeline_lab._render_workflow_run_evidence(tmp_path / ".agilab" / "runner_state.json")

    assert ("markdown", "**Plan evidence**") in fake_st.messages
    assert any("No workflow evidence has been recorded" in message for kind, message in fake_st.messages if kind == "caption")


def test_render_existing_execution_log_uses_runenv_manifest_and_latest_log(monkeypatch, tmp_path):
    fake_st = _FakeStreamlit()
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    runenv = tmp_path / "runenv"
    runenv.mkdir()
    old_log = runenv / "run_20260501_000000.log"
    old_log.write_text("old\n", encoding="utf-8")
    latest_log = runenv / "run_20260501_000001.log"
    latest_log.write_text("latest\n", encoding="utf-8")
    old_time = 1_800_000_000
    latest_time = old_time + 10
    os.utime(old_log, (old_time, old_time))
    os.utime(latest_log, (latest_time, latest_time))
    manifest_path = runenv / "run_manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "kind": "agilab.run_manifest",
                "run_id": "run-demo",
                "path_id": "demo-path",
                "label": "Demo run",
                "status": "pass",
                "command": {"label": "demo", "argv": ["agilab"], "cwd": str(tmp_path), "env_overrides": {}},
                "environment": {
                    "python_version": "3.13.13",
                    "python_executable": sys.executable,
                    "platform": "test",
                    "repo_root": str(tmp_path),
                    "active_app": str(tmp_path / "demo_project"),
                    "app_name": "demo_project",
                },
                "timing": {
                    "started_at": "2026-05-11T06:37:45Z",
                    "finished_at": "2026-05-11T06:38:00Z",
                    "duration_seconds": 15.25,
                    "target_seconds": 60.0,
                },
                "artifacts": [],
                "validations": [{"label": "proof", "status": "pass", "summary": "ok", "details": {}}],
                "created_at": "2026-05-11T06:38:00Z",
            }
        ),
        encoding="utf-8",
    )

    pipeline_lab._render_existing_execution_log(runenv, key_prefix="demo")

    assert ("markdown", "**Execution log**") in fake_st.messages
    assert ("caption", "Status: Done") in fake_st.messages
    assert ("caption", "Started: 2026-05-11T06:37:45Z") in fake_st.messages
    assert ("caption", "Duration: 15.25s") in fake_st.messages
    assert ("caption", f"Log: {latest_log}") in fake_st.messages
    assert ("caption", f"Run manifest: `{manifest_path}`") in fake_st.messages
    assert ("download_button", "demo:latest_log") in fake_st.messages


def test_render_existing_execution_log_handles_missing_runenv(monkeypatch):
    fake_st = _FakeStreamlit()
    monkeypatch.setattr(pipeline_lab, "st", fake_st)

    pipeline_lab._render_existing_execution_log(None, key_prefix="demo")

    assert ("markdown", "**Execution log**") in fake_st.messages
    assert any("No execution log directory is configured" in message for kind, message in fake_st.messages if kind == "caption")


def test_global_runner_panel_renders_project_stages_as_preview_dag(monkeypatch, tmp_path):
    stages = [
        {"D": "Load data", "Q": "Load input dataframe", "M": "gpt-a", "C": "print('load')", "E": "", "R": ""},
        {"D": "Train model", "Q": "Train model", "M": "gpt-b", "C": "print('train')", "E": "", "R": ""},
    ]
    fake_st = _FakeStreamlit()
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    env = SimpleNamespace(app="demo_project", target="demo_project")

    pipeline_lab._render_global_runner_state_panel(
        env,
        tmp_path,
        "demo",
        pipeline_stages=stages,
        stages_file=tmp_path / "lab_stages.toml",
    )

    state = pipeline_lab.load_runner_state(tmp_path / ".agilab" / "runner_state.json")
    assert fake_st.session_state["demo_pipeline_scope"] == pipeline_lab.PIPELINE_SCOPE_PROJECT
    assert fake_st.session_state["demo_global_runner_source"] == pipeline_lab.GLOBAL_DAG_SOURCE_PROJECT_STAGES
    assert state["source"]["source_type"] == "lab_stages"
    assert state["summary"]["runnable_unit_ids"] == ["stage_001"]
    assert state["summary"]["blocked_unit_ids"] == ["stage_002"]
    assert any(kind == "caption" and message.startswith("Plan path:") for kind, message in fake_st.messages)
    assert any(kind == "caption" and message.startswith("Preview-only ·") for kind, message in fake_st.messages)
    assert all(call[0] != "demo_global_runner_run_next_stage" for call in fake_st.button_calls)
    assert any(call[0] == "demo_global_runner_dispatch_next" for call in fake_st.button_calls)
    assert all(label != "Show graph" for label, _key in fake_st.checkbox_calls)
    assert ("Show snippet code", "demo_global_runner_show_snippets") in fake_st.checkbox_calls
    assert fake_st.graphviz_sources
    assert not any(kind == "code" and "print('load')" in message for kind, message in fake_st.messages)
    workplan_tables = [
        table
        for table in fake_st.dataframes
        if isinstance(table, list) and table and isinstance(table[0], dict) and "Step" in table[0]
    ]
    assert any(row["Step"] == "stage_001" and row["Runs with"] == "runpy" for table in workplan_tables for row in table)


def test_global_runner_panel_shows_selected_project_stage_snippet_code(monkeypatch, tmp_path):
    stages = [
        {"D": "Load data", "Q": "Load input dataframe", "M": "gpt-a", "C": "print('load')", "E": "", "R": ""},
        {"D": "Train model", "Q": "Train model", "M": "gpt-b", "C": "print('train')", "E": "", "R": ""},
    ]
    fake_st = _FakeStreamlit(
        checkboxes={"demo_global_runner_show_snippets": True},
        selectboxes={"demo_global_runner_snippet_stage": "stage_002"},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    env = SimpleNamespace(app="demo_project", target="demo_project")

    pipeline_lab._render_global_runner_state_panel(
        env,
        tmp_path,
        "demo",
        pipeline_stages=stages,
        stages_file=tmp_path / "lab_stages.toml",
    )

    assert ("Show snippet code", "demo_global_runner_show_snippets") in fake_st.checkbox_calls
    assert fake_st.session_state["demo_global_runner_snippet_stage"] == "stage_002"
    assert any(kind == "caption" and message == "Prompt: Train model" for kind, message in fake_st.messages)
    assert any(kind == "code" and "print('train')" in message for kind, message in fake_st.messages)
    assert not any(kind == "code" and "print('load')" in message for kind, message in fake_st.messages)


def test_pipeline_scope_multi_app_dag_excludes_project_stages_source(monkeypatch, tmp_path):
    stages = [
        {"D": "Load data", "Q": "Load input dataframe", "M": "gpt-a", "C": "print('load')", "E": "", "R": ""},
        {"D": "Train model", "Q": "Train model", "M": "gpt-b", "C": "print('train')", "E": "", "R": ""},
    ]
    fake_st = _FakeStreamlit(
        {"demo_pipeline_scope": pipeline_lab.PIPELINE_SCOPE_MULTI_APP_DAG},
        selectboxes={"demo_global_runner_source": pipeline_lab.GLOBAL_DAG_SOURCE_SAMPLES},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    env = SimpleNamespace(app="demo_project", target="demo_project")

    pipeline_lab._render_global_runner_state_panel(
        env,
        tmp_path,
        "demo",
        pipeline_stages=stages,
        stages_file=tmp_path / "lab_stages.toml",
    )

    dag_source_calls = [call for call in fake_st.selectbox_calls if call[0] == "Workplan source"]
    assert dag_source_calls
    assert pipeline_lab.GLOBAL_DAG_SOURCE_PROJECT_STAGES not in dag_source_calls[-1][1]
    assert fake_st.session_state["demo_pipeline_scope"] == pipeline_lab.PIPELINE_SCOPE_MULTI_APP_DAG
    assert fake_st.session_state["demo_global_runner_source"] != pipeline_lab.GLOBAL_DAG_SOURCE_PROJECT_STAGES


def test_global_runner_panel_project_stages_dispatch_is_preview_only(monkeypatch, tmp_path):
    stages = [
        {"D": "Load data", "Q": "Load input dataframe", "M": "gpt-a", "C": "print('load')", "E": "", "R": ""},
        {"D": "Train model", "Q": "Train model", "M": "gpt-b", "C": "print('train')", "E": "", "R": ""},
    ]
    fake_st = _FakeStreamlit(buttons={"demo_global_runner_dispatch_next": True})
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    env = SimpleNamespace(app="demo_project", target="demo_project")

    pipeline_lab._render_global_runner_state_panel(
        env,
        tmp_path,
        "demo",
        pipeline_stages=stages,
        stages_file=tmp_path / "lab_stages.toml",
    )

    state = pipeline_lab.load_runner_state(tmp_path / ".agilab" / "runner_state.json")
    assert state["run_status"] == "running"
    assert state["summary"]["running_unit_ids"] == ["stage_001"]
    assert state["summary"]["blocked_unit_ids"] == ["stage_002"]
    assert state["provenance"]["real_app_execution"] is False
    assert state["provenance"]["dispatch_mode"] == "pipeline_stages_preview"
    assert any(kind == "success" and "stage_001" in message for kind, message in fake_st.messages)
    assert ("rerun", "called") in fake_st.messages


def test_global_runner_panel_empty_project_stage_and_error_branches(monkeypatch, tmp_path):
    fake_st = _FakeStreamlit(
        {
            "demo_pipeline_scope": pipeline_lab.PIPELINE_SCOPE_PROJECT,
            "demo_global_runner_source": pipeline_lab.GLOBAL_DAG_SOURCE_PROJECT_STAGES,
        }
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    env = SimpleNamespace(app="demo_project", target="demo_project")

    pipeline_lab._render_global_runner_state_panel(
        env,
        tmp_path,
        "demo",
        pipeline_stages=[],
        stages_file=tmp_path / "lab_stages.toml",
    )

    assert ("info", "No project stages are recorded yet.") in fake_st.messages

    error_st = _FakeStreamlit(
        {
            "demo_pipeline_scope": pipeline_lab.PIPELINE_SCOPE_PROJECT,
            "demo_global_runner_source": pipeline_lab.GLOBAL_DAG_SOURCE_PROJECT_STAGES,
        }
    )
    monkeypatch.setattr(pipeline_lab, "st", error_st)
    monkeypatch.setattr(
        pipeline_lab,
        "_load_or_create_pipeline_stages_runner_state",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("stage preview failed")),
    )
    pipeline_lab._render_global_runner_state_panel(
        env,
        tmp_path,
        "demo",
        pipeline_stages=[
            {
                "D": "Load",
                "Q": "Load data",
                "M": "gpt-test",
                "C": "print('load')",
                "E": "",
                "R": "",
            }
        ],
        stages_file=tmp_path / "lab_stages.toml",
    )

    assert ("error", "Project stages DAG preview is unavailable.") in error_st.messages
    assert ("caption", "Full diagnostic") in error_st.messages
    assert ("code", "stage preview failed") in error_st.messages


def test_global_runner_panel_editor_warning_and_failure_branches(monkeypatch, tmp_path):
    repo_root = tmp_path / "repo"
    repo_root.mkdir()
    selected = "broken.json"
    token = pipeline_lab._multi_app_dag_source_token(selected)
    fake_st = _FakeStreamlit(
        {
            "demo_global_runner_source": pipeline_lab.GLOBAL_DAG_SOURCE_CUSTOM,
            "demo_global_runner_dag_path": selected,
            f"demo_global_runner_dag_id_{token}": "draft",
            f"demo_global_runner_label_{token}": "Draft",
            f"demo_global_runner_description_{token}": "Draft plan.",
        },
        buttons={
            "demo_global_runner_validate": True,
            "demo_global_runner_save_draft": True,
            "demo_global_runner_save_app_template": True,
        },
        checkboxes={
            f"demo_global_runner_edit_contract_{token}": True,
            f"demo_global_runner_controlled_contract_{token}": True,
            "demo_global_runner_show_json_preview": True,
        },
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "_repo_root_for_multi_app_dag", lambda: repo_root)
    monkeypatch.setattr(pipeline_lab, "app_dag_template_paths", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(pipeline_lab, "_multi_app_dag_sample_options", lambda _root: [])
    monkeypatch.setattr(pipeline_lab, "_multi_app_dag_workspace_options", lambda _root, _lab_dir: [])
    monkeypatch.setattr(pipeline_lab, "_load_multi_app_dag_payload", lambda _path: ({}, "Plan JSON is broken."))
    monkeypatch.setattr(pipeline_lab, "_multi_app_dag_stage_options", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(pipeline_lab, "_multi_app_dag_validation_error", lambda *_args, **_kwargs: "")
    monkeypatch.setattr(pipeline_lab, "_save_multi_app_dag_draft", lambda *_args, **_kwargs: (None, "draft denied"))
    monkeypatch.setattr(
        pipeline_lab,
        "_save_multi_app_dag_app_template",
        lambda *_args, **_kwargs: (None, "template denied"),
    )
    monkeypatch.setattr(
        pipeline_lab,
        "_load_or_create_global_runner_state",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("preview denied")),
    )
    env = SimpleNamespace(app="alpha_project", target="alpha_project")

    pipeline_lab._render_global_runner_state_panel(env, tmp_path / "lab", "demo")

    assert ("warning", "Plan JSON is broken.") in fake_st.messages
    assert ("warning", "Select at least two steps to create a valid multi-app plan.") in fake_st.messages
    assert ("warning", "Select at least one output before adding step inputs.") in fake_st.messages
    assert ("warning", "Select at least one step input to create a cross-app plan.") in fake_st.messages
    assert ("caption", "Read-only workflow file generated from the fields above.") in fake_st.messages
    assert ("success", "Plan draft is valid.") in fake_st.messages
    assert ("error", "Plan draft was not saved.") in fake_st.messages
    assert ("code", "draft denied") in fake_st.messages
    assert ("error", "App workflow template was not saved.") in fake_st.messages
    assert ("code", "template denied") in fake_st.messages
    assert ("error", "Multi-app DAG preview is unavailable.") in fake_st.messages
    assert ("code", "preview denied") in fake_st.messages


def test_pipeline_stages_runner_state_syncs_completed_stages_from_run_logs(tmp_path):
    stages = [
        {"D": "Load data", "Q": "Load input dataframe", "M": "gpt-a", "C": "print('load')", "E": "", "R": ""},
        {"D": "Train model", "Q": "Train model", "M": "gpt-b", "C": "print('train')", "E": "", "R": ""},
    ]
    session_state = {
        "demo__last_run_status": "complete",
        "demo__run_logs": [
            "Running stage 1...",
            'Stage 1: engine=runpy, env=default, summary="load"',
            "Running stage 2...",
            'Stage 2: engine=runpy, env=default, summary="train"',
            "Run workflow completed: 2 stage(s) executed.",
        ],
    }
    env = SimpleNamespace(app="demo_project", target="demo_project")

    state, _ = pipeline_lab._load_or_create_pipeline_stages_runner_state(
        env,
        tmp_path,
        stages_file=tmp_path / "lab_stages.toml",
        pipeline_stages=stages,
        index_page="demo",
        session_state=session_state,
    )

    assert state["run_status"] == "completed"
    assert state["summary"]["completed_unit_ids"] == ["stage_001", "stage_002"]
    assert state["summary"]["available_artifact_ids"] == ["stage_001_complete", "stage_002_complete"]
    assert state["source"]["execution_sync"]["status"] == "complete"
    assert state["provenance"]["dispatch_mode"] == "pipeline_stages_log_sync"


def test_pipeline_stages_runner_state_syncs_failed_stage_from_run_logs(tmp_path):
    stages = [
        {"D": "Load data", "Q": "Load input dataframe", "M": "gpt-a", "C": "print('load')", "E": "", "R": ""},
        {"D": "Train model", "Q": "Train model", "M": "gpt-b", "C": "print('train')", "E": "", "R": ""},
        {"D": "Report", "Q": "Render report", "M": "gpt-c", "C": "print('report')", "E": "", "R": ""},
    ]
    session_state = {
        "demo__last_run_status": "failed",
        "demo__run_logs": [
            "Running stage 1...",
            'Stage 1: engine=runpy, env=default, summary="load"',
            "Running stage 2...",
            "Traceback: demo failure",
        ],
    }
    env = SimpleNamespace(app="demo_project", target="demo_project")

    state, _ = pipeline_lab._load_or_create_pipeline_stages_runner_state(
        env,
        tmp_path,
        stages_file=tmp_path / "lab_stages.toml",
        pipeline_stages=stages,
        index_page="demo",
        session_state=session_state,
    )

    assert state["run_status"] == "failed"
    assert state["summary"]["completed_unit_ids"] == ["stage_001"]
    assert state["summary"]["failed_unit_ids"] == ["stage_002"]
    assert state["summary"]["blocked_unit_ids"] == ["stage_003"]
    assert state["artifacts"][0]["status"] == "available"
    assert state["artifacts"][1]["status"] == "planned"


def test_pipeline_stages_runner_state_marks_stale_when_stages_newer_than_run_log(tmp_path):
    stages_file = tmp_path / "lab_stages.toml"
    stages_file.write_text("[[stages]]\nQ = 'new'\nC = 'print(1)'\n", encoding="utf-8")
    log_file = tmp_path / "pipeline.log"
    log_file.write_text(
        "Running stage 1...\n"
        'Stage 1: engine=runpy, env=default, summary="old"\n'
        "Run workflow completed: 1 stage(s) executed.\n",
        encoding="utf-8",
    )
    os.utime(log_file, (1000, 1000))
    os.utime(stages_file, (2000, 2000))
    stages = [{"D": "Load data", "Q": "Load input dataframe", "M": "gpt-a", "C": "print('load')", "E": "", "R": ""}]
    session_state = {
        "demo__last_run_status": "complete",
        "demo__last_run_log_file": str(log_file),
    }
    env = SimpleNamespace(app="demo_project", target="demo_project")

    state, _ = pipeline_lab._load_or_create_pipeline_stages_runner_state(
        env,
        tmp_path,
        stages_file=stages_file,
        pipeline_stages=stages,
        index_page="demo",
        session_state=session_state,
    )

    assert state["run_status"] == "stale"
    assert state["summary"]["stale_unit_ids"] == ["stage_001"]
    assert state["source"]["execution_sync"]["reason"] == "lab_stages.toml is newer than the latest workflow run log."
    assert pipeline_lab._multi_app_dag_readiness_summary(state)["next_action"] == (
        "Run the workflow again or reset the preview after editing project stages."
    )


def test_global_runner_panel_renders_project_stages_synced_from_pipeline_logs(monkeypatch, tmp_path):
    stages = [
        {"D": "Load data", "Q": "Load input dataframe", "M": "gpt-a", "C": "print('load')", "E": "", "R": ""},
        {"D": "Train model", "Q": "Train model", "M": "gpt-b", "C": "print('train')", "E": "", "R": ""},
    ]
    fake_st = _FakeStreamlit(
        {
            "demo__last_run_status": "complete",
            "demo__run_logs": [
                "Running stage 1...",
                'Stage 1: engine=runpy, env=default, summary="load"',
                "Running stage 2...",
                'Stage 2: engine=runpy, env=default, summary="train"',
            ],
        },
        checkboxes={"demo_global_runner_show_graph": True},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    env = SimpleNamespace(app="demo_project", target="demo_project")

    pipeline_lab._render_global_runner_state_panel(
        env,
        tmp_path,
        "demo",
        pipeline_stages=stages,
        stages_file=tmp_path / "lab_stages.toml",
    )

    state = pipeline_lab.load_runner_state(tmp_path / ".agilab" / "runner_state.json")
    assert state["run_status"] == "completed"
    assert state["summary"]["completed_unit_ids"] == ["stage_001", "stage_002"]
    assert ("metric", "Completed=2") in fake_st.messages
    assert any("stage_001" in source and "done" in source for source in fake_st.graphviz_sources)


def test_global_runner_panel_dispatch_button_marks_next_unit_running(monkeypatch, tmp_path):
    fake_st = _FakeStreamlit(buttons={"demo_global_runner_dispatch_next": True})
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    env = SimpleNamespace(app="flight_telemetry_project", target="flight_telemetry_project")

    pipeline_lab._render_global_runner_state_panel(env, tmp_path, "demo")

    state = pipeline_lab.load_runner_state(tmp_path / ".agilab" / "runner_state.json")
    assert state["run_status"] == "running"
    assert state["summary"]["running_unit_ids"] == ["flight_context"]
    assert state["summary"]["blocked_unit_ids"] == ["weather_forecast_review"]
    assert any(kind == "success" and "flight_context" in message for kind, message in fake_st.messages)
    assert ("rerun", "called") in fake_st.messages


def test_global_runner_panel_real_run_executes_controlled_queue_stage(monkeypatch, tmp_path):
    fake_st = _FakeStreamlit(
        {
            "demo_global_runner_source": pipeline_lab.GLOBAL_DAG_SOURCE_SAMPLES,
            "demo_global_runner_library": "docs/source/data/multi_app_dag_sample.json",
        },
        buttons={"demo_global_runner_run_next_stage": True},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    calls: list[Path] = []

    def _fake_queue_run(
        *, repo_root: Path, run_root: Path, idempotency_token: str
    ) -> dict[str, object]:
        assert idempotency_token.endswith(":queue_baseline")
        calls.append(run_root)
        metrics = {"packets_generated": 8, "packets_delivered": 7}
        return {
            "summary_metrics_path": _write_global_runner_fixture_artifact(
                run_root, "queue/summary.json", metrics
            ),
            "reduce_artifact_path": _write_global_runner_fixture_artifact(
                run_root,
                "queue/reduce.json",
                {"packets_delivered": 7},
            ),
            "summary_metrics": metrics,
        }

    monkeypatch.setattr(pipeline_lab, "run_multi_app_dag_queue_baseline_app", _fake_queue_run)
    env = SimpleNamespace(app="uav_queue_project", target="uav_queue_project")

    pipeline_lab._render_global_runner_state_panel(env, tmp_path, "demo")

    state = pipeline_lab.load_runner_state(tmp_path / ".agilab" / "runner_state.json")
    assert calls == [tmp_path / ".agilab" / "multi_app_dag_real_runs" / "queue_baseline"]
    assert state["summary"]["completed_unit_ids"] == ["queue_baseline"]
    assert state["summary"]["runnable_unit_ids"] == ["relay_followup"]
    assert state["summary"]["available_artifact_ids"] == ["queue_metrics", "queue_reduce_summary"]
    assert state["summary"]["real_executed_unit_ids"] == ["queue_baseline"]
    assert state["provenance"]["real_app_execution"] is True
    assert state["provenance"]["real_execution_scope"] == "controlled_uav_queue_to_relay_stage"
    queue = next(unit for unit in state["units"] if unit["id"] == "queue_baseline")
    relay = next(unit for unit in state["units"] if unit["id"] == "relay_followup")
    assert queue["dispatch_status"] == "completed"
    assert queue["execution_mode"] == "real_app_entry"
    assert queue["real_execution"]["summary_metrics"]["packets_delivered"] == 7
    summary_path = calls[0] / "queue" / "summary.json"
    summary_bytes = summary_path.read_bytes()
    assert queue["produces"] == [
        {
            "artifact": "queue_metrics",
            "kind": "summary_metrics",
            "path": str(summary_path),
            "resolved_path": str(summary_path.resolve()),
            "sha256": hashlib.sha256(summary_bytes).hexdigest(),
            "size_bytes": len(summary_bytes),
        }
    ]
    assert relay["dispatch_status"] == "runnable"
    assert relay["unblocked_by"] == ["queue_metrics"]
    assert any(kind == "success" and "queue_baseline" in message for kind, message in fake_st.messages)
    assert ("rerun", "called") in fake_st.messages


def test_global_runner_panel_real_run_executes_active_app_template_queue_stage(monkeypatch, tmp_path):
    fake_st = _FakeStreamlit(buttons={"demo_global_runner_run_next_stage": True})
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    calls: list[Path] = []

    def _fake_queue_run(
        *, repo_root: Path, run_root: Path, idempotency_token: str
    ) -> dict[str, object]:
        assert idempotency_token.endswith(":queue_baseline")
        calls.append(run_root)
        metrics = {"packets_generated": 8, "packets_delivered": 7}
        return {
            "summary_metrics_path": _write_global_runner_fixture_artifact(
                run_root, "queue/summary.json", metrics
            ),
            "reduce_artifact_path": _write_global_runner_fixture_artifact(
                run_root,
                "queue/reduce.json",
                {"packets_delivered": 7},
            ),
            "summary_metrics": metrics,
        }

    monkeypatch.setattr(pipeline_lab, "run_multi_app_dag_queue_baseline_app", _fake_queue_run)
    env = SimpleNamespace(app="uav_queue_project", target="uav_queue_project")

    pipeline_lab._render_global_runner_state_panel(env, tmp_path, "demo")

    state = pipeline_lab.load_runner_state(tmp_path / ".agilab" / "runner_state.json")
    assert state["source"]["dag_path"] == (
        "src/agilab/apps/builtin/uav_queue_project/dag_templates/uav_queue_to_relay.json"
    )
    assert calls == [tmp_path / ".agilab" / "multi_app_dag_real_runs" / "queue_baseline"]
    assert state["summary"]["completed_unit_ids"] == ["queue_baseline"]
    assert state["summary"]["real_executed_unit_ids"] == ["queue_baseline"]
    assert any(kind == "caption" and message.startswith("Executable ·") for kind, message in fake_st.messages)


def _write_global_runner_fixture_artifact(
    run_root: Path, relative_path: str, payload: dict[str, object]
) -> str:
    artifact_path = run_root / relative_path
    artifact_path.parent.mkdir(parents=True, exist_ok=True)
    artifact_path.write_text(json.dumps(payload) + "\n", encoding="utf-8")
    return str(artifact_path)


def _register_global_runner_fixture_executor(
    monkeypatch, *, unit_id: str, artifact_id: str, artifact_path: str
) -> None:
    build_engine = pipeline_lab._multi_app_dag_engine

    def execute_stage(
        *, repo_root: Path, run_root: Path, idempotency_token: str
    ) -> dict[str, object]:
        assert idempotency_token.endswith(f":{unit_id}")
        metrics = {"stage_completed": 1}
        output_path = _write_global_runner_fixture_artifact(
            run_root, artifact_path, metrics
        )
        return {
            "summary_metrics_path": output_path,
            "summary_metrics": metrics,
            "produced_artifacts": [{"artifact": artifact_id, "path": output_path}],
        }

    def configured_engine(*args, **kwargs):
        engine = build_engine(*args, **kwargs)
        return replace(engine, stage_run_fns={unit_id: execute_stage})

    monkeypatch.setattr(pipeline_lab, "_multi_app_dag_engine", configured_engine)


def test_global_runner_panel_runs_flight_contract_adapter(monkeypatch, tmp_path):
    fake_st = _FakeStreamlit(buttons={"demo_global_runner_run_next_stage": True})
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    _register_global_runner_fixture_executor(
        monkeypatch,
        unit_id="flight_context",
        artifact_id="flight_reduce_summary",
        artifact_path="flight_analysis/reduce_summary_worker_0.json",
    )
    env = SimpleNamespace(app="flight_telemetry_project", target="flight_telemetry_project")

    pipeline_lab._render_global_runner_state_panel(env, tmp_path, "demo")

    state = pipeline_lab.load_runner_state(tmp_path / ".agilab" / "runner_state.json")
    assert state["source"]["dag_path"] == (
        "src/agilab/apps/builtin/flight_telemetry_project/dag_templates/flight_to_weather.json"
    )
    assert state["summary"]["completed_unit_ids"] == ["flight_context"]
    assert state["summary"]["runnable_unit_ids"] == ["weather_forecast_review"]
    assert state["summary"]["available_artifact_ids"] == ["flight_reduce_summary"]
    assert state["summary"]["controlled_executed_unit_ids"] == ["flight_context"]
    assert state["provenance"]["real_app_execution"] is False
    assert state["provenance"]["controlled_execution"] is True
    assert state["provenance"]["controlled_execution_scope"] == "controlled_contract_dag_stage"
    flight = next(unit for unit in state["units"] if unit["id"] == "flight_context")
    assert flight["execution_mode"] == "contract_adapter"
    assert flight["contract_execution"]["summary_metrics"]["stage_completed"] == 1
    assert any(kind == "success" and "flight_context" in message for kind, message in fake_st.messages)
    assert ("rerun", "called") in fake_st.messages


def test_global_runner_panel_runs_ready_contract_batch(monkeypatch, tmp_path):
    fake_st = _FakeStreamlit(buttons={"demo_global_runner_run_ready_stages": True})
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    _register_global_runner_fixture_executor(
        monkeypatch,
        unit_id="flight_context",
        artifact_id="flight_reduce_summary",
        artifact_path="flight_analysis/reduce_summary_worker_0.json",
    )
    env = SimpleNamespace(app="flight_telemetry_project", target="flight_telemetry_project")

    pipeline_lab._render_global_runner_state_panel(env, tmp_path, "demo")

    state = pipeline_lab.load_runner_state(tmp_path / ".agilab" / "runner_state.json")
    assert state["source"]["dag_path"] == (
        "src/agilab/apps/builtin/flight_telemetry_project/dag_templates/flight_to_weather.json"
    )
    assert state["summary"]["completed_unit_ids"] == ["flight_context"]
    assert state["summary"]["runnable_unit_ids"] == ["weather_forecast_review"]
    assert state["summary"]["controlled_executed_unit_ids"] == ["flight_context"]
    assert state["provenance"]["controlled_execution"] is True
    assert any(kind == "success" and "flight_context" in message for kind, message in fake_st.messages)
    assert ("rerun", "called") in fake_st.messages


def test_global_runner_panel_runs_ready_batch_with_distributed_backend(monkeypatch, tmp_path):
    fake_st = _FakeStreamlit(
        buttons={"demo_global_runner_run_ready_stages": True},
        selectboxes={"demo_global_runner_stage_backend": pipeline_lab.GLOBAL_DAG_STAGE_BACKEND_DISTRIBUTED},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    submissions: list[str] = []

    def _submit_stage(
        *,
        repo_root: Path,
        lab_dir: Path,
        run_root: Path,
        unit: dict[str, object],
        artifact: dict[str, object],
        execution_contract: dict[str, object],
        timestamp: str,
        idempotency_token: str,
    ) -> dict[str, object]:
        assert idempotency_token.endswith(f":{unit['id']}")
        submissions.append(str(unit["id"]))
        metrics = {"stage_completed": 1, "distributed_submissions": 1}
        return {
            "summary_metrics_path": _write_global_runner_fixture_artifact(
                run_root,
                "flight/distributed-summary.json",
                metrics,
            ),
            "reduce_artifact_path": _write_global_runner_fixture_artifact(
                run_root,
                "flight/distributed-reduce.json",
                {"flight_count": 1},
            ),
            "summary_metrics": metrics,
        }

    repo_root = Path.cwd()
    dag_path = repo_root / "src/agilab/apps/builtin/flight_telemetry_project/dag_templates/flight_to_weather.json"
    engine = pipeline_lab.DagRunEngine(
        repo_root=repo_root,
        lab_dir=tmp_path,
        dag_path=dag_path,
        stage_submit_fn=_submit_stage,
        now_fn=lambda: "2026-05-07T00:00:00Z",
    )
    state, state_path, loaded_dag_path = engine.load_or_create_state()

    pipeline_lab._render_global_runner_state_view(
        state=state,
        state_path=state_path,
        dag_path=loaded_dag_path,
        dag_engine=engine,
        repo_root=repo_root,
        index_page_str="demo",
        distributed_request_preview_rows=[
            {
                "Stage": "flight_context",
                "App": "flight_telemetry_project",
                "Status": "runnable",
                "Backend": "distributed",
                "Nodes": "2",
                "Worker slots": "2",
                "Scheduler": "192.168.20.111:8786",
                "Workers Data Path": "clustershare/agi",
                "Mode": "15",
                "Apps path": "src/agilab/apps/builtin",
                "Request": '{"params":{},"stages":[]}',
            }
        ],
    )

    saved_state = pipeline_lab.load_runner_state(state_path)
    assert submissions == ["flight_context"]
    assert fake_st.session_state["demo_global_runner_stage_backend"] == (
        pipeline_lab.GLOBAL_DAG_STAGE_BACKEND_DISTRIBUTED
    )
    assert saved_state["summary"]["completed_unit_ids"] == ["flight_context"]
    flight = next(unit for unit in saved_state["units"] if unit["id"] == "flight_context")
    assert flight["execution_mode"] == "distributed_stage"
    assert flight["distributed_execution"]["summary_metrics"]["distributed_submissions"] == 1
    assert "contract_execution" not in flight
    assert any(
        isinstance(dataframe, list)
        and dataframe
        and isinstance(dataframe[0], dict)
        and dataframe[0].get("Backend") == "distributed"
        for dataframe in fake_st.dataframes
    )
    assert any(kind == "success" and "distributed" in message for kind, message in fake_st.messages)
    assert ("rerun", "called") in fake_st.messages


def test_global_runner_panel_wires_distributed_backend_from_orchestrate_settings(monkeypatch, tmp_path):
    fake_st = _FakeStreamlit(
        {
            "app_settings": {
                "cluster": {
                    "cluster_enabled": True,
                    "scheduler": "192.168.20.111:8786",
                    "workers": {"192.168.20.111": 1, "192.168.20.15": 1},
                    "workers_data_path": "clustershare/agi",
                }
            },
            "cluster_verbose": 1,
        },
        buttons={"demo_global_runner_run_ready_stages": True},
        selectboxes={"demo_global_runner_stage_backend": pipeline_lab.GLOBAL_DAG_STAGE_BACKEND_DISTRIBUTED},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    submissions: list[str] = []
    builder_calls: list[dict[str, object]] = []

    def _submit_stage(**kwargs):
        submissions.append(str(kwargs["unit"]["id"]))
        return {
            "summary_metrics_path": _write_global_runner_fixture_artifact(
                kwargs["run_root"],
                "flight/distributed-summary.json",
                {"distributed_submissions": 1},
            ),
            "reduce_artifact_path": _write_global_runner_fixture_artifact(
                kwargs["run_root"],
                "flight/distributed-reduce.json",
                {"flight_count": 1},
            ),
            "summary_metrics": {"distributed_submissions": 1},
        }

    def _build_submitter(**kwargs):
        builder_calls.append(kwargs)
        return _submit_stage

    monkeypatch.setattr(pipeline_lab, "build_multi_app_dag_distributed_stage_submitter", _build_submitter)
    env = SimpleNamespace(app="flight_telemetry_project", target="flight_telemetry_project")

    pipeline_lab._render_global_runner_state_panel(env, tmp_path, "demo")

    state = pipeline_lab.load_runner_state(tmp_path / ".agilab" / "runner_state.json")
    assert builder_calls
    assert builder_calls[-1]["app_settings"] == fake_st.session_state["app_settings"]
    assert builder_calls[-1]["verbose"] == 1
    assert submissions == ["flight_context"]
    flight = next(unit for unit in state["units"] if unit["id"] == "flight_context")
    assert flight["execution_mode"] == "distributed_stage"
    assert flight["distributed_execution"]["summary_metrics"]["distributed_submissions"] == 1
    assert ("rerun", "called") in fake_st.messages


def test_global_runner_panel_real_run_executes_controlled_relay_stage(monkeypatch, tmp_path):
    fake_st = _FakeStreamlit(
        {
            "demo_global_runner_source": pipeline_lab.GLOBAL_DAG_SOURCE_SAMPLES,
            "demo_global_runner_library": "docs/source/data/multi_app_dag_sample.json",
        },
        buttons={"demo_global_runner_run_next_stage": True},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    state_path = tmp_path / ".agilab" / "runner_state.json"
    proof = pipeline_lab.persist_runner_state(
        repo_root=Path.cwd(),
        output_path=state_path,
        dag_path=Path("docs/source/data/multi_app_dag_sample.json"),
    )

    def _fake_queue_run(*, run_root: Path, **_kwargs) -> dict[str, object]:
        metrics = {"packets_generated": 8, "packets_delivered": 7}
        return {
            "summary_metrics_path": _write_global_runner_fixture_artifact(
                run_root, "queue/summary.json", metrics
            ),
            "reduce_artifact_path": _write_global_runner_fixture_artifact(
                run_root,
                "queue/reduce.json",
                {"packets_delivered": 7},
            ),
            "summary_metrics": metrics,
        }

    state = pipeline_lab._run_next_controlled_multi_app_dag_stage(
        proof.runner_state,
        repo_root=Path.cwd(),
        dag_path=Path.cwd() / "docs/source/data/multi_app_dag_sample.json",
        lab_dir=tmp_path,
        run_queue_fn=_fake_queue_run,
        now_fn=lambda: "2026-05-07T00:00:00Z",
    ).state
    pipeline_lab.write_runner_state(state_path, state)
    relay_calls: list[dict[str, object]] = []

    def _fake_relay_run(
        *,
        repo_root: Path,
        run_root: Path,
        queue_result: dict[str, object],
        idempotency_token: str,
    ) -> dict[str, object]:
        assert idempotency_token.endswith(":relay_followup")
        relay_calls.append({"run_root": run_root, "queue_result": queue_result})
        metrics = {"packets_generated": 5, "packets_delivered": 5}
        return {
            "summary_metrics_path": _write_global_runner_fixture_artifact(
                run_root, "relay/summary.json", metrics
            ),
            "reduce_artifact_path": _write_global_runner_fixture_artifact(
                run_root,
                "relay/reduce.json",
                {"packets_delivered": 5},
            ),
            "summary_metrics": metrics,
            "consumed_artifacts": [
                {
                    "artifact": "queue_metrics",
                    "path": str(queue_result.get("summary_metrics_path", "")),
                    "producer": "queue_baseline",
                }
            ],
        }

    monkeypatch.setattr(pipeline_lab, "run_multi_app_dag_relay_followup_app", _fake_relay_run)
    env = SimpleNamespace(app="uav_queue_project", target="uav_queue_project")

    pipeline_lab._render_global_runner_state_panel(env, tmp_path, "demo")

    state = pipeline_lab.load_runner_state(state_path)
    assert relay_calls == [
        {
            "run_root": tmp_path / ".agilab" / "multi_app_dag_real_runs" / "relay_followup",
            "queue_result": state["units"][0]["real_execution"],
        }
    ]
    assert state["run_status"] == "completed"
    assert state["summary"]["completed_unit_ids"] == ["queue_baseline", "relay_followup"]
    assert state["summary"]["real_executed_unit_ids"] == ["queue_baseline", "relay_followup"]
    assert set(state["summary"]["available_artifact_ids"]) == {
        "queue_metrics",
        "queue_reduce_summary",
        "relay_metrics",
        "relay_reduce_summary",
    }
    relay = next(unit for unit in state["units"] if unit["id"] == "relay_followup")
    assert relay["dispatch_status"] == "completed"
    assert relay["real_execution"]["consumed_artifacts"][0]["path"] == str(
        tmp_path
        / ".agilab"
        / "multi_app_dag_real_runs"
        / "queue_baseline"
        / "queue"
        / "summary.json"
    )


def test_global_runner_panel_keeps_unsupported_dag_preview_only(monkeypatch, tmp_path):
    selected = "docs/source/data/multi_app_dag_flight_sample.json"
    fake_st = _FakeStreamlit(
        {
            "demo_global_runner_source": pipeline_lab.GLOBAL_DAG_SOURCE_SAMPLES,
            "demo_global_runner_library": selected,
        }
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    env = SimpleNamespace(app="flight_telemetry_project", target="flight_telemetry_project")

    pipeline_lab._render_global_runner_state_panel(env, tmp_path, "demo")

    assert any(kind == "caption" and message.startswith("Preview-only ·") for kind, message in fake_st.messages)
    assert fake_st.graphviz_sources
    assert all(call[0] != "demo_global_runner_run_next_stage" for call in fake_st.button_calls)
    assert any("other plans stay preview-only" in message for kind, message in fake_st.messages if kind == "caption")


def test_global_runner_panel_selects_workspace_draft_as_preview_only(monkeypatch, tmp_path):
    draft_dir = tmp_path / ".agilab" / "multi_app_dags"
    draft_dir.mkdir(parents=True)
    draft_path = draft_dir / "workspace-dag.json"
    sample_text = Path("docs/source/data/multi_app_dag_sample.json").read_text(encoding="utf-8")
    draft_path.write_text(sample_text, encoding="utf-8")
    fake_st = _FakeStreamlit(
        selectboxes={
            "demo_global_runner_source": pipeline_lab.GLOBAL_DAG_SOURCE_WORKSPACE,
            "demo_global_runner_workspace_dag": str(draft_path),
        }
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    env = SimpleNamespace(app="uav_queue_project", target="uav_queue_project")

    pipeline_lab._render_global_runner_state_panel(env, tmp_path, "demo")

    assert fake_st.session_state["demo_global_runner_source"] == pipeline_lab.GLOBAL_DAG_SOURCE_WORKSPACE
    assert fake_st.session_state["demo_global_runner_workspace_dag"] == str(draft_path)
    assert any(kind == "caption" and message.startswith("Preview-only ·") for kind, message in fake_st.messages)
    assert fake_st.graphviz_sources
    assert all(call[0] != "demo_global_runner_run_next_stage" for call in fake_st.button_calls)
    assert any("other plans stay preview-only" in message for kind, message in fake_st.messages if kind == "caption")


def test_multi_app_dag_execution_history_rows_skip_planning_and_sort_latest_first():
    rows = pipeline_lab._multi_app_dag_execution_history_rows(
        {
            "events": [
                {
                    "timestamp": "2026-05-07T00:00:00Z",
                    "kind": "run_planned",
                    "unit_id": "",
                    "from_status": "",
                    "to_status": "planned",
                    "detail": "created",
                },
                {
                    "timestamp": "2026-05-07T00:01:00Z",
                    "kind": "unit_dispatched",
                    "unit_id": "queue_baseline",
                    "from_status": "runnable",
                    "to_status": "running",
                    "detail": "preview",
                },
                {
                    "timestamp": "2026-05-07T00:02:00Z",
                    "kind": "unit_completed",
                    "unit_id": "queue_baseline",
                    "from_status": "running",
                    "to_status": "completed",
                    "detail": "real run",
                },
            ]
        }
    )

    assert [row["Event"] for row in rows] == ["unit completed", "unit dispatched"]
    assert rows[0]["Stage"] == "queue_baseline"
    assert rows[0]["Status"] == "running -> done"


def test_global_runner_panel_recreates_state_when_selected_dag_changes(monkeypatch, tmp_path):
    fake_st = _FakeStreamlit(
        {
            "demo_global_runner_dag_path": "docs/source/data/multi_app_dag_sample.json",
        },
        selectboxes={"demo_global_runner_source": pipeline_lab.GLOBAL_DAG_SOURCE_CUSTOM},
        checkboxes={"demo_global_runner_show_graph": True},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    env = SimpleNamespace(app="flight_telemetry_project", target="flight_telemetry_project")

    state_path = tmp_path / ".agilab" / "runner_state.json"
    state_path.parent.mkdir(parents=True)
    state_path.write_text(
        json.dumps(
            {
                "source": {"dag_path": "docs/source/data/multi_app_dag_flight_sample.json"},
                "summary": {},
                "units": [],
            }
        ),
        encoding="utf-8",
    )

    pipeline_lab._render_global_runner_state_panel(env, tmp_path, "demo")

    state = pipeline_lab.load_runner_state(state_path)
    assert state["source"]["dag_path"] == "docs/source/data/multi_app_dag_sample.json"
    assert state["summary"]["runnable_unit_ids"] == ["queue_baseline"]
    assert state["summary"]["blocked_unit_ids"] == ["relay_followup"]
    assert fake_st.graphviz_sources
    assert "queue_baseline" in fake_st.graphviz_sources[-1]
    assert "artifact:queue_metrics" in fake_st.graphviz_sources[-1]


def test_global_runner_panel_reset_rebuilds_matching_runner_state(monkeypatch, tmp_path):
    fake_st = _FakeStreamlit(buttons={"demo_global_runner_reset": True})
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    env = SimpleNamespace(app="flight_telemetry_project", target="flight_telemetry_project")

    state_path = tmp_path / ".agilab" / "runner_state.json"
    proof = pipeline_lab.persist_runner_state(
        repo_root=Path.cwd(),
        output_path=state_path,
        dag_path=Path("docs/source/data/multi_app_dag_flight_sample.json"),
    )
    dispatched = pipeline_lab.dispatch_next_runnable(proof.runner_state)
    pipeline_lab.write_runner_state(state_path, dispatched.state)

    pipeline_lab._render_global_runner_state_panel(env, tmp_path, "demo")

    state = pipeline_lab.load_runner_state(state_path)
    assert state["run_status"] == "planned"
    assert state["summary"]["runnable_unit_ids"] == ["flight_context"]
    assert state["summary"]["running_unit_ids"] == []


def test_global_runner_panel_saves_visual_editor_as_workspace_draft(monkeypatch, tmp_path):
    selected = "docs/source/data/multi_app_dag_flight_sample.json"
    token = pipeline_lab._multi_app_dag_source_token(selected)
    fake_st = _FakeStreamlit(
        {
            "demo_global_runner_source": pipeline_lab.GLOBAL_DAG_SOURCE_SAMPLES,
            "demo_global_runner_library": selected,
            "demo_global_runner_dag_path": "",
            f"demo_global_runner_dag_id_{token}": "flight-dag-edited",
            f"demo_global_runner_label_{token}": "Edited flight DAG",
        },
        buttons={"demo_global_runner_save_draft": True},
        checkboxes={f"demo_global_runner_edit_contract_{token}": True},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    env = SimpleNamespace(app="flight_telemetry_project", target="flight_telemetry_project")

    pipeline_lab._render_global_runner_state_panel(env, tmp_path, "demo")

    draft_path = tmp_path / ".agilab" / "multi_app_dags" / "flight-dag-edited.json"
    assert draft_path.is_file()
    state = pipeline_lab.load_runner_state(tmp_path / ".agilab" / "runner_state.json")
    assert state["source"]["dag_path"] == str(draft_path)
    assert state["summary"]["runnable_unit_ids"] == ["flight_context"]
    assert any(kind == "success" and "Saved plan draft" in message for kind, message in fake_st.messages)
    assert ("rerun", "called") in fake_st.messages
    assert fake_st.session_state[pipeline_lab._multi_app_dag_pending_source_key("demo")] == {
        "source": pipeline_lab.GLOBAL_DAG_SOURCE_WORKSPACE,
        "dag_path": str(draft_path),
    }
    assert "Edit DAG JSON draft" not in fake_st.text_area_labels
    assert any(label == "Steps" for label, _options, _key in fake_st.multiselect_calls)
    assert any(
        label == "Creates" and key == f"demo_global_runner_produces_{token}"
        for label, _options, key in fake_st.multiselect_calls
    )
    assert any(
        label == "Uses" and key == f"demo_global_runner_needs_{token}"
        for label, _options, key in fake_st.multiselect_calls
    )
    draft_payload = json.loads(draft_path.read_text(encoding="utf-8"))
    assert draft_payload["edges"] == [
        {
            "from": "flight_context",
            "to": "weather_forecast_review",
            "artifact": "flight_reduce_summary",
            "handoff": "Use flight trajectory reduce summary as the forecast-review context.",
        }
    ]
    meteo_node = next(node for node in draft_payload["nodes"] if node["id"] == "weather_forecast_review")
    assert meteo_node["consumes"][0]["id"] == "flight_reduce_summary"
    assert not fake_st.data_editor_calls


def test_global_runner_panel_reports_invalid_visual_editor_as_code(monkeypatch, tmp_path):
    selected = "docs/source/data/multi_app_dag_flight_sample.json"
    token = pipeline_lab._multi_app_dag_source_token(selected)
    fake_st = _FakeStreamlit(
        {
            "demo_global_runner_source": pipeline_lab.GLOBAL_DAG_SOURCE_SAMPLES,
            "demo_global_runner_library": selected,
            "demo_global_runner_dag_path": "",
            f"demo_global_runner_dag_id_{token}": "",
        },
        buttons={"demo_global_runner_validate": True},
        checkboxes={f"demo_global_runner_edit_contract_{token}": True},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    env = SimpleNamespace(app="flight_telemetry_project", target="flight_telemetry_project")

    pipeline_lab._render_global_runner_state_panel(env, tmp_path, "demo")

    assert ("error", "Plan draft is not valid.") in fake_st.messages
    assert ("caption", "Validation details") in fake_st.messages
    assert any(kind == "code" and "dag_id is required" in message for kind, message in fake_st.messages)
    assert not (tmp_path / ".agilab" / "multi_app_dags").exists()
    assert "Edit DAG JSON draft" not in fake_st.text_area_labels


@pytest.mark.parametrize("artifact_table", ["produced", "consumed"])
def test_global_runner_panel_preserves_invalid_artifact_draft_without_saving(
    monkeypatch, tmp_path, artifact_table
):
    selected = "docs/source/data/multi_app_dag_flight_sample.json"
    source_path = Path(selected)
    original_source = source_path.read_bytes()
    token = pipeline_lab._multi_app_dag_source_token(selected)
    metadata_key = f"demo_global_runner_dag_id_{token}"
    fake_st = _FakeStreamlit(
        {
            "demo_global_runner_source": pipeline_lab.GLOBAL_DAG_SOURCE_SAMPLES,
            "demo_global_runner_library": selected,
            "demo_global_runner_dag_path": "",
            metadata_key: "keep-unsaved-editor",
        },
        buttons={"demo_global_runner_save_draft": True},
        checkboxes={f"demo_global_runner_edit_contract_{token}": True},
    )
    orphan_rows = [{"node": "removed_stage", "id": "metrics", "path": "metrics.json"}]
    selection_helper = (
        "_selected_artifact_rows"
        if artifact_table == "produced"
        else "_consumes_rows_from_handoffs"
    )
    monkeypatch.setattr(pipeline_lab, selection_helper, lambda *_args: orphan_rows)
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    env = SimpleNamespace(
        app="flight_telemetry_project", target="flight_telemetry_project"
    )

    pipeline_lab._render_global_runner_state_panel(env, tmp_path, "demo")

    table_label = (
        "Produced artifacts" if artifact_table == "produced" else "Consumed artifacts"
    )
    assert any(
        kind == "error" and table_label in message and "removed_stage" in message
        for kind, message in fake_st.messages
    )
    assert fake_st.session_state[metadata_key] == "keep-unsaved-editor"
    assert source_path.read_bytes() == original_source
    assert not (tmp_path / ".agilab" / "multi_app_dags").exists()
    assert not (tmp_path / ".agilab" / "runner_state.json").exists()


def _seed_minimal_builtin_app(repo_root: Path, app_name: str) -> None:
    app_dir = repo_root / "src" / "agilab" / "apps" / "builtin" / app_name
    app_dir.mkdir(parents=True)
    (app_dir / "pyproject.toml").write_text("[project]\nname = \"demo\"\nversion = \"0.0.0\"\n", encoding="utf-8")
    (app_dir / "pipeline_view.dot").write_text(
        'digraph pipeline { start [label="Start"]; done [label="Done"]; start -> done; }\n',
        encoding="utf-8",
    )


def _write_alpha_beta_dag(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "schema": pipeline_lab.MULTI_APP_DAG_SCHEMA,
                "dag_id": "alpha-beta",
                "label": "Alpha beta",
                "description": "Pass alpha metrics to beta.",
                "execution": {"mode": "sequential_dependency_order", "runner_status": "contract_only"},
                "nodes": [
                    {
                        "id": "alpha",
                        "app": "alpha_project",
                        "purpose": "Run alpha.",
                        "produces": [
                            {"id": "alpha_metrics", "kind": "summary_metrics", "path": "alpha/metrics.json"}
                        ],
                    },
                    {
                        "id": "beta",
                        "app": "beta_project",
                        "purpose": "Run beta.",
                        "consumes": [
                            {"id": "alpha_metrics", "kind": "summary_metrics", "path": "alpha/metrics.json"}
                        ],
                        "produces": [
                            {"id": "beta_metrics", "kind": "summary_metrics", "path": "beta/metrics.json"}
                        ],
                    },
                ],
                "edges": [
                    {
                        "from": "alpha",
                        "to": "beta",
                        "artifact": "alpha_metrics",
                        "handoff": "Use alpha metrics.",
                    }
                ],
            }
        )
        + "\n",
        encoding="utf-8",
    )


def test_multi_app_dag_path_source_and_label_helpers_cover_edge_branches(monkeypatch, tmp_path):
    repo_root = tmp_path / "repo"
    docs_data = repo_root / "docs" / "source" / "data"
    docs_data.mkdir(parents=True)
    sample_path = docs_data / "multi_app_dag_sample.json"
    sample_path.write_text(json.dumps({"label": "Sample DAG", "nodes": [], "edges": []}), encoding="utf-8")
    broken_sample = docs_data / "multi_app_dag_broken.json"
    broken_sample.write_text("not json", encoding="utf-8")
    draft_dir = repo_root / ".agilab" / pipeline_lab.GLOBAL_DAG_DRAFT_DIRNAME
    draft_dir.mkdir(parents=True)
    draft_path = draft_dir / "draft.json"
    draft_path.write_text(json.dumps({"dag_id": "draft-plan"}), encoding="utf-8")
    app_template = repo_root / "templates" / "app.json"
    app_template.parent.mkdir()
    app_template.write_text(json.dumps({"label": "App template"}), encoding="utf-8")
    monkeypatch.setattr(
        pipeline_lab,
        "app_dag_template_paths",
        lambda _repo, app_name="", include_all_when_empty=True: ["templates/app.json"],
    )

    assert pipeline_lab._resolve_multi_app_dag_input("", repo_root) is None
    assert pipeline_lab._multi_app_dag_label("", repo_root) == "No plan selected"
    assert pipeline_lab._multi_app_dag_label(str(sample_path.relative_to(repo_root)), repo_root).startswith("Sample DAG - ")
    assert pipeline_lab._multi_app_dag_label(str(broken_sample.relative_to(repo_root)), repo_root).endswith(
        "multi_app_dag_broken.json"
    )
    assert pipeline_lab._multi_app_dag_display_name("", repo_root) == "not selected"
    assert pipeline_lab._multi_app_dag_display_name(str(broken_sample.relative_to(repo_root)), repo_root) == (
        "multi_app_dag_broken"
    )
    assert pipeline_lab._multi_app_dag_workspace_options(repo_root, repo_root) == [
        f".agilab/{pipeline_lab.GLOBAL_DAG_DRAFT_DIRNAME}/draft.json"
    ]
    assert pipeline_lab._multi_app_dag_library_options(repo_root, repo_root) == [
        "templates/app.json",
        "docs/source/data/multi_app_dag_broken.json",
        "docs/source/data/multi_app_dag_sample.json",
        f".agilab/{pipeline_lab.GLOBAL_DAG_DRAFT_DIRNAME}/draft.json",
    ]
    assert pipeline_lab._global_runner_dag_path(SimpleNamespace(app="demo_project"), repo_root) == app_template


def test_multi_app_dag_pending_source_selection_covers_sources_and_rejections(monkeypatch, tmp_path):
    fake_st = _FakeStreamlit()
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    repo_root = tmp_path / "repo"
    repo_root.mkdir()
    dag_path = repo_root / "dag.json"
    dag_path.write_text("{}", encoding="utf-8")
    kwargs = {
        "source_key": "source",
        "app_template_key": "app_template",
        "library_key": "library",
        "workspace_key": "workspace",
        "dag_input_key": "custom",
        "app_template_options": ["dag.json"],
        "sample_options": ["sample.json"],
        "workspace_options": ["workspace.json"],
        "source_options": None,
    }

    pipeline_lab._apply_multi_app_dag_pending_source_selection("demo", **kwargs)
    assert fake_st.session_state == {}

    fake_st.session_state[pipeline_lab._multi_app_dag_pending_source_key("demo")] = {"source": "unknown", "dag_path": "x"}
    pipeline_lab._apply_multi_app_dag_pending_source_selection("demo", **kwargs)
    assert "source" not in fake_st.session_state

    pipeline_lab._queue_multi_app_dag_source_selection(
        "demo",
        source=pipeline_lab.GLOBAL_DAG_SOURCE_PROJECT_STAGES_LEGACY,
        dag_path=dag_path,
        repo_root=repo_root,
        notice="queued",
    )
    pipeline_lab._apply_multi_app_dag_pending_source_selection("demo", **kwargs)
    assert fake_st.session_state["source"] == pipeline_lab.GLOBAL_DAG_SOURCE_PROJECT_STAGES
    assert fake_st.session_state["custom"] == "dag.json"
    assert fake_st.session_state[pipeline_lab._multi_app_dag_notice_key("demo")] == "queued"

    for source, state_key, selected in [
        (pipeline_lab.GLOBAL_DAG_SOURCE_APP_TEMPLATES, "app_template", "dag.json"),
        (pipeline_lab.GLOBAL_DAG_SOURCE_SAMPLES, "library", "sample.json"),
        (pipeline_lab.GLOBAL_DAG_SOURCE_WORKSPACE, "workspace", "workspace.json"),
        (pipeline_lab.GLOBAL_DAG_SOURCE_CUSTOM, "custom", "custom.json"),
    ]:
        fake_st.session_state[pipeline_lab._multi_app_dag_pending_source_key("demo")] = {
            "source": source,
            "dag_path": selected,
        }
        pipeline_lab._apply_multi_app_dag_pending_source_selection("demo", **kwargs)
        assert fake_st.session_state["source"] == source
        assert fake_st.session_state[state_key] == selected

    assert pipeline_lab._pipeline_scope_from_source(pipeline_lab.GLOBAL_DAG_SOURCE_PROJECT_STAGES_LEGACY, False) == (
        pipeline_lab.PIPELINE_SCOPE_PROJECT
    )
    assert pipeline_lab._pipeline_scope_from_source(pipeline_lab.GLOBAL_DAG_SOURCE_CUSTOM, True) == (
        pipeline_lab.PIPELINE_SCOPE_MULTI_APP_DAG
    )
    assert pipeline_lab._pipeline_scope_from_source("", True) == pipeline_lab.PIPELINE_SCOPE_PROJECT
    assert pipeline_lab._pipeline_scope_from_source("", False) == pipeline_lab.PIPELINE_SCOPE_MULTI_APP_DAG
    assert pipeline_lab._default_multi_app_dag_source(
        default_dag_text="",
        app_template_options=[],
        sample_options=[],
        workspace_options=["workspace.json"],
    ) == pipeline_lab.GLOBAL_DAG_SOURCE_WORKSPACE
    assert pipeline_lab._default_multi_app_dag_source(
        default_dag_text="",
        app_template_options=[],
        sample_options=[],
        workspace_options=[],
    ) == pipeline_lab.GLOBAL_DAG_SOURCE_CUSTOM


def test_multi_app_dag_payload_save_and_template_validation_branches(monkeypatch, tmp_path):
    repo_root = tmp_path / "repo"
    repo_root.mkdir()
    _seed_minimal_builtin_app(repo_root, "alpha_project")
    payload = pipeline_lab._empty_multi_app_dag_payload()
    payload.update(
        {
            "dag_id": "Alpha beta template",
            "label": "Alpha beta template",
            "execution": dict(pipeline_lab.CONTROLLED_CONTRACT_EXECUTION),
            "nodes": [{"id": "alpha", "app": "alpha_project", "purpose": "Run alpha."}],
            "edges": [],
        }
    )
    editor_text = json.dumps(payload)

    assert pipeline_lab._multi_app_dag_editor_text(None) == ""
    assert pipeline_lab._load_multi_app_dag_payload(None)[1] == "No plan is selected."
    invalid_payload, invalid_error = pipeline_lab._multi_app_dag_payload_from_text("[1]")
    assert invalid_payload is None
    assert invalid_error == "Plan JSON must be a JSON object."
    assert "Invalid JSON" in pipeline_lab._multi_app_dag_validation_error("{", repo_root)
    assert pipeline_lab._multi_app_dag_has_controlled_contract_marker({}) is False
    assert pipeline_lab._portable_multi_app_dag_stem({"label": " !!! "}, "fallback") == "multi-app-dag-draft"

    monkeypatch.setattr(pipeline_lab, "format_validation_error_for_user", lambda *_args, **_kwargs: "schema error")
    assert pipeline_lab._save_multi_app_dag_draft(tmp_path, editor_text, repo_root)[1] == "schema error"
    assert pipeline_lab._save_multi_app_dag_app_template(repo_root, active_app_name="alpha_project", editor_text=editor_text)[1] == (
        "schema error"
    )

    monkeypatch.setattr(pipeline_lab, "format_validation_error_for_user", lambda *_args, **_kwargs: "")
    draft_path, draft_error = pipeline_lab._save_multi_app_dag_draft(tmp_path, editor_text, repo_root)
    assert draft_error == ""
    assert draft_path is not None and draft_path.name == "Alpha-beta-template.json"

    without_marker = dict(payload)
    without_marker["execution"] = {}
    assert "Enable executable app template" in pipeline_lab._save_multi_app_dag_app_template(
        repo_root,
        active_app_name="alpha_project",
        editor_text=json.dumps(without_marker),
    )[1]
    assert "not a checked-in built-in app" in pipeline_lab._save_multi_app_dag_app_template(
        repo_root,
        active_app_name="missing_project",
        editor_text=editor_text,
    )[1]
    missing_node = dict(payload)
    missing_node["nodes"] = [{"id": "beta", "app": "beta_project"}]
    assert "must include" in pipeline_lab._save_multi_app_dag_app_template(
        repo_root,
        active_app_name="alpha_project",
        editor_text=json.dumps(missing_node),
    )[1]
    template_path, template_error = pipeline_lab._save_multi_app_dag_app_template(
        repo_root,
        active_app_name="alpha_project",
        editor_text=editor_text,
    )
    assert template_error == ""
    assert template_path is not None and template_path.is_file()


def test_multi_app_dag_visual_editor_and_workplan_helpers_cover_default_rows(monkeypatch, tmp_path):
    monkeypatch.setattr(pipeline_lab, "builtin_app_names", lambda _repo: ["alpha_project", "gamma_project"])
    payload = {
        "nodes": [
            "bad",
            {
                "id": "alpha",
                "app": "alpha_project",
                "purpose": "Run alpha.",
                "produces": [{"id": "alpha_metrics", "kind": "summary_metrics", "path": "alpha/metrics.json"}, "bad"],
                "consumes": [{"id": "seed", "kind": "input", "path": "seed.json"}, "bad"],
            },
            {"id": "", "app": "ignored"},
        ],
        "edges": [
            {"from": "alpha", "to": "gamma", "artifact": "alpha_metrics", "handoff": "Use metrics."},
            "bad",
        ],
    }

    tables = pipeline_lab._multi_app_dag_editor_tables(payload)
    assert list(tables["nodes"]["id"]) == ["alpha", ""]
    assert list(tables["produces"]["id"]) == ["alpha_metrics"]
    assert list(tables["consumes"]["id"]) == ["seed"]
    assert pipeline_lab._multi_app_dag_editor_tables({"nodes": "bad"})["nodes"].empty

    stages = pipeline_lab._multi_app_dag_stage_options(tmp_path, payload)
    assert stages["alpha"]["app"] == "alpha_project"
    assert stages["alpha_project"]["purpose"] == "Run alpha."
    assert pipeline_lab._stage_label("alpha", stages) == "alpha (alpha_project - Run alpha.)"
    assert pipeline_lab._stage_label("missing", stages) == "missing"
    selected_rows = pipeline_lab._selected_stage_rows(["alpha", "missing"], stages)
    assert selected_rows == [{"id": "alpha", "app": "alpha_project", "purpose": "Run alpha."}]

    artifact_options = pipeline_lab._multi_app_dag_artifact_options(["alpha", "gamma"], tables)
    assert artifact_options["alpha::alpha_metrics"]["path"] == "alpha/metrics.json"
    assert artifact_options["gamma::gamma_summary"]["kind"] == "summary_metrics"
    assert pipeline_lab._artifact_option_label("gamma::gamma_summary", artifact_options) == (
        "gamma creates gamma_summary (summary_metrics, gamma/summary.json)"
    )
    assert pipeline_lab._artifact_option_label("missing", {}) == "missing creates "
    handoff_options = pipeline_lab._multi_app_dag_handoff_options(["alpha", "gamma"], artifact_options, payload)
    assert handoff_options["alpha::gamma::alpha_metrics"]["handoff"] == "Use metrics."
    assert pipeline_lab._handoff_option_label("alpha::gamma::alpha_metrics", handoff_options) == (
        "gamma uses alpha_metrics from alpha"
    )
    assert pipeline_lab._parse_handoff_key("bad") == ("", "", "")
    assert pipeline_lab._default_artifact_keys(artifact_options, tables) == ["alpha::alpha_metrics"]
    assert pipeline_lab._default_handoff_keys(handoff_options, payload) == ["alpha::gamma::alpha_metrics"]
    assert pipeline_lab._selected_artifact_rows(["missing", "gamma::gamma_summary"], artifact_options) == [
        artifact_options["gamma::gamma_summary"]
    ]
    assert pipeline_lab._selected_handoff_rows(["missing", "alpha::gamma::alpha_metrics"], handoff_options) == [
        handoff_options["alpha::gamma::alpha_metrics"]
    ]
    assert pipeline_lab._workplan_output_rows([artifact_options["gamma::gamma_summary"]])[0]["Creates"] == (
        "gamma_summary"
    )
    assert pipeline_lab._need_option_label("alpha::gamma::alpha_metrics", handoff_options) == (
        "gamma uses alpha_metrics from alpha"
    )
    assert pipeline_lab._workplan_need_rows([handoff_options["alpha::gamma::alpha_metrics"]])[0]["How it is used"] == (
        "Use metrics."
    )
    assert pipeline_lab._workplan_step_rows(selected_rows)[0]["Step"] == "alpha"
    assert pipeline_lab._consumes_rows_from_handoffs(
        [handoff_options["alpha::gamma::alpha_metrics"], handoff_options["alpha::gamma::alpha_metrics"]],
        artifact_options,
    ) == [{"node": "gamma", "id": "alpha_metrics", "kind": "summary_metrics", "path": "alpha/metrics.json"}]


def test_multi_app_dag_display_summary_helpers_cover_fallbacks():
    state = {
        "summary": {"available_artifact_ids": ["alpha_metrics"]},
        "artifacts": [{"artifact": "alpha_metrics", "status": "available"}],
        "units": [
            "bad",
            {
                "id": "alpha",
                "app": "alpha_project",
                "dispatch_status": "completed",
                "executor": "",
                "execution_contract": {"command": ["python", "-m", "alpha"]},
                "produces": [{"artifact": "alpha_metrics"}],
            },
            {
                "id": "beta",
                "app": "beta_project",
                "dispatch_status": "blocked",
                "operator_ui": {"blocked_by_artifacts": ["alpha_metrics"]},
                "artifact_dependencies": [
                    {
                        "artifact": "alpha_metrics",
                        "from": "alpha",
                        "from_app": "alpha_project",
                        "source_path": "alpha/metrics.json",
                        "handoff": "Use metrics.",
                    },
                    "bad",
                ],
                "produces": "bad",
            },
        ],
    }

    display_rows = pipeline_lab._state_units_for_display(state)
    assert display_rows[0]["executor"] == "command: python -m alpha"
    assert display_rows[1]["blocked_by"] == "alpha_metrics"
    assert pipeline_lab._state_units_for_display({"units": "bad"}) == []
    assert pipeline_lab._workplan_artifact_id("bad") == ""
    assert pipeline_lab._multi_app_dag_workplan_needs({"artifact_dependencies": "bad"}) == "none"
    assert pipeline_lab._multi_app_dag_workplan_needs({"artifact_dependencies": [{"id": "seed"}]}) == "seed"
    assert pipeline_lab._multi_app_dag_workplan_produces({"produces": "bad"}) == "none"
    assert pipeline_lab._multi_app_dag_workplan_rows_for_display({"units": "bad"}) == []
    rows = pipeline_lab._multi_app_dag_workplan_rows_for_display(state)
    assert rows[0]["Creates"] == "alpha_metrics"
    assert rows[1]["Uses"] == "alpha_metrics from alpha"
    assert pipeline_lab._artifact_handoffs_for_display({"units": "bad"}) == []
    handoffs = pipeline_lab._artifact_handoffs_for_display(state)
    assert handoffs[0]["Status"] == "available"
    assert pipeline_lab._multi_app_dag_units({"units": "bad"}) == []
    assert pipeline_lab._multi_app_dag_unit_count({"summary": {"unit_count": "bad"}, "units": [{"id": "alpha"}]}) == 1
    assert pipeline_lab._multi_app_dag_next_action({"summary": {"failed_unit_ids": ["alpha"]}}) == "Inspect failed step `alpha`."
    assert pipeline_lab._multi_app_dag_next_action({"summary": {"completed_unit_ids": ["alpha"], "unit_count": 1}}) == (
        "All steps completed."
    )
    assert pipeline_lab._multi_app_dag_next_action({"summary": {"unit_count": "bad"}, "units": []}) == (
        "No ready step is available."
    )
    assert pipeline_lab._multi_app_dag_execution_scope({"provenance": "bad"}) == "preview only, no app run"
    assert pipeline_lab._multi_app_dag_execution_scope({"provenance": {"controlled_execution": True}}) == (
        "controlled step execution"
    )
    assert pipeline_lab._multi_app_dag_execution_scope(
        {"provenance": {"controlled_execution": True, "dispatch_mode": "controlled_contract_stage_execution"}}
    ) == "controlled contract execution"
    support = SimpleNamespace(supported=True, status="Executable")
    assert pipeline_lab._multi_app_dag_execution_status({"summary": {"stale_unit_ids": ["alpha"]}}, support) == (
        "Stale: project stages changed"
    )
    assert pipeline_lab._multi_app_dag_execution_status({"summary": {"failed_unit_ids": ["alpha"]}}, support) == (
        "Failed stage"
    )
    assert pipeline_lab._multi_app_dag_execution_status({"summary": {"completed_unit_ids": ["alpha"], "unit_count": 1}}, support) == (
        "Done"
    )
    assert pipeline_lab._multi_app_dag_execution_status(
        {"summary": {"blocked_unit_ids": ["beta"], "runnable_unit_ids": [], "unit_count": 2}},
        support,
    ) == "Waiting for outputs"
    assert pipeline_lab._multi_app_dag_execution_status({}, SimpleNamespace(supported=False, status="Preview-only")) == (
        "Preview-only"
    )


def test_workflow_status_run_log_and_dot_helpers_cover_edge_branches(monkeypatch, tmp_path):
    fake_st = _FakeStreamlit()
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    state_path = tmp_path / ".agilab" / "runner_state.json"
    latest_path = pipeline_lab._workflow_evidence_latest_path(state_path)
    assert latest_path.name == pipeline_lab.LATEST_WORKFLOW_EVIDENCE_FILENAME
    assert pipeline_lab._resolve_workflow_evidence_path("manifest.json", latest_path) == (
        latest_path.parent / "manifest.json"
    )
    assert pipeline_lab._workflow_evidence_status_label("fail") == "failed"
    assert pipeline_lab._workflow_evidence_status_label("unknown") == "planned/running"
    assert pipeline_lab._workflow_evidence_status_label("", "") == "not recorded"
    assert pipeline_lab._run_manifest_status_label("fail") == "failed"
    assert pipeline_lab._run_manifest_status_label("") == "waiting"
    assert pipeline_lab._workflow_run_log_dir(SimpleNamespace(runenv=tmp_path / "runenv")) == tmp_path / "runenv"
    assert pipeline_lab._workflow_run_log_dir(SimpleNamespace(app="", target="")) is None
    assert str(pipeline_lab._workflow_run_log_dir(SimpleNamespace(target="demo_project"))).endswith(
        "log/execute/demo_project"
    )
    assert pipeline_lab._format_duration_seconds(None) == ""
    assert pipeline_lab._format_duration_seconds(-1) == ""
    assert pipeline_lab._format_duration_seconds(75.2) == "1m 15s"

    run_log_dir = tmp_path / "runenv"
    run_log_dir.mkdir()
    (run_log_dir / pipeline_lab.RUN_MANIFEST_FILENAME).write_text("not json", encoding="utf-8")
    bad_manifest_summary = pipeline_lab._latest_operational_run_summary(run_log_dir)
    assert bad_manifest_summary["available"] is True
    assert bad_manifest_summary["status"] == "warning"
    assert "could not be read" in bad_manifest_summary["message"]

    latest_path.parent.mkdir(parents=True)
    latest_path.write_text("[]", encoding="utf-8")
    unreadable_evidence = pipeline_lab._latest_workflow_evidence_summary(state_path)
    assert unreadable_evidence["available"] is False
    assert unreadable_evidence["status_label"] == "unreadable"
    missing_graph = pipeline_lab._workflow_evidence_graph_details(tmp_path / "missing_graph.json")
    assert missing_graph["available"] is False
    assert missing_graph["status"] == "missing"
    bad_graph_path = tmp_path / "bad_graph.json"
    bad_graph_path.write_text("[]", encoding="utf-8")
    bad_graph = pipeline_lab._workflow_evidence_graph_details(bad_graph_path)
    assert bad_graph["available"] is False
    assert bad_graph["status"] == "unreadable"
    assert pipeline_lab._enabled_workflow_control_labels({"controls": "bad"}) == ()
    assert pipeline_lab._enabled_workflow_control_labels(
        {"controls": [{"label": "Run next stage", "enabled": True}, {"label": "Hidden", "enabled": False}, "bad"]}
    ) == ("Run next stage",)

    pipeline_lab._render_multi_app_dag_execution_capability(
        contract_name="Demo",
        execution_status="Executable",
        real_run_support=SimpleNamespace(adapter="adapter-a", message="Ready to run."),
    )
    assert ("caption", "Ready to run.") in fake_st.messages

    assert pipeline_lab._multi_app_dag_dot({"units": "bad"}) == ""
    dot = pipeline_lab._multi_app_dag_dot(
        {
            "artifacts": [{"artifact": "ready_metrics", "status": "available"}],
            "units": [
                "bad",
                {"id": "", "dispatch_status": "runnable"},
                {
                    "id": "alpha",
                    "app": "alpha_project",
                    "dispatch_status": "completed",
                    "execution_contract": {"command": "python alpha.py"},
                    "produces": [
                        {"artifact": "ready_metrics"},
                        {"artifact": ""},
                        "bad",
                    ],
                },
                {
                    "id": "beta",
                    "app": "beta_project",
                    "dispatch_status": "blocked",
                    "artifact_dependencies": [
                        {"artifact": "ready_metrics"},
                        {"artifact": ""},
                        "bad",
                    ],
                },
            ],
        }
    )
    assert "ready_metrics" in dot and "available" in dot
    assert "alpha\\ndone" in dot
    assert "alpha\\\\ndone" not in dot


def test_pipeline_stage_execution_evidence_helpers_cover_running_and_stale_branches(monkeypatch, tmp_path):
    log_file = tmp_path / "pipeline.log"
    log_file.write_text(
        "Running stage 1...\n"
        'Stage 1: engine=runpy, env=default, summary="load"\n'
        "Running stage 2...\n",
        encoding="utf-8",
    )
    session_state = {
        "demo__last_run_status": "running",
        "demo__run_logs": ("Running stage 1...", "Running stage 2..."),
        "demo__last_run_log_file": str(log_file),
    }
    evidence = pipeline_lab._pipeline_stages_execution_evidence(
        index_page="demo",
        session_state=session_state,
        stages_file=None,
        stage_count=3,
    )
    assert evidence["has_evidence"] is True
    assert evidence["completed"] == [0]
    assert evidence["running"] == [1]
    assert pipeline_lab._pipeline_stages_execution_evidence(
        index_page="",
        session_state=session_state,
        stages_file=None,
        stage_count=3,
    ) == {"has_evidence": False}
    assert pipeline_lab._pipeline_log_lines_from_session("demo", None) == []
    assert pipeline_lab._pipeline_stages_unit_index({"order_index": "bad"}) is None
    assert pipeline_lab._pipeline_stages_unit_index({"order_index": -1}) is None

    state = pipeline_lab._build_pipeline_stages_runner_state(
        SimpleNamespace(app="demo_project", target="demo_project"),
        stages_file=tmp_path / "lab_stages.toml",
        pipeline_stages=[
            {"D": "Load", "Q": "load", "C": "print('load')"},
            {"D": "Train", "Q": "train", "C": "print('train')"},
            {"D": "Report", "Q": "report", "C": "print('report')"},
        ],
        now="2026-05-07T00:00:00Z",
    )
    state["artifacts"].append("bad")
    pipeline_lab._apply_pipeline_stages_execution_evidence(state, evidence)
    assert state["summary"]["completed_unit_ids"] == ["stage_001"]
    assert state["summary"]["running_unit_ids"] == ["stage_002"]
    assert state["summary"]["blocked_unit_ids"] == ["stage_003"]
    assert state["provenance"]["dispatch_mode"] == "pipeline_stages_log_sync"
    assert pipeline_lab._pipeline_stages_state_has_execution_sync({"source": "bad"}) is False
    pipeline_lab._pipeline_stages_set_artifact_statuses({"artifacts": "bad"}, {"stage_001_complete"})
    pipeline_lab._apply_pipeline_stages_execution_evidence(state, {"has_evidence": False})

    stale_state = {"source": {}, "provenance": {}, "events": "bad", "artifacts": [], "units": [{"id": "stage_001"}]}
    monkeypatch.setattr(pipeline_lab, "_multi_app_dag_now_iso", lambda: "2026-05-07T00:00:00Z")
    pipeline_lab._mark_pipeline_stages_state_stale(stale_state, reason="changed", previous_digest="old")
    assert stale_state["run_status"] == "stale"
    assert stale_state["source"]["previous_stages_digest"] == "old"
    assert stale_state["events"][0]["kind"] == "run_stale"
    assert pipeline_lab._pipeline_stages_dag_summary({"events": "bad", "units": [{"id": "a", "dispatch_status": "failed"}]})[
        "event_count"
    ] == 0
    assert pipeline_lab._pipeline_stage_executor_label({"R": "custom.run", "E": "/tmp/runtime"}) == "custom.run"
    assert pipeline_lab._pipeline_stage_executor_label({"E": "/tmp/runtime"}) == "agi.run"
    assert pipeline_lab._pipeline_stage_purpose({"Q": "", "C": ""}, 4) == "Project stage 5"
    assert pipeline_lab._pipeline_stage_snippet_rows([{"Q": "empty", "C": "   "}]) == []


def test_pipeline_lab_additional_helper_edges(monkeypatch, tmp_path):
    fake_st = _FakeStreamlit(
        {"demo_global_runner_show_snippets": True},
        checkboxes={"demo_global_runner_show_snippets": True},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    snippet_rows = [
        {
            "unit": "stage_001",
            "label": "Stage 1 - Load",
            "source": "orchestrate",
            "model": "gpt-5-mini",
            "prompt": "Load data.",
            "code": "print('load')",
        }
    ]
    pipeline_lab._render_project_stage_snippet_preview(snippet_rows, index_page_str="demo")
    assert fake_st.session_state["demo_global_runner_snippet_stage"] == "stage_001"
    assert ("caption", "Snippet source: `orchestrate`") in fake_st.messages
    assert ("caption", "Model: `gpt-5-mini`") in fake_st.messages
    assert ("caption", "Prompt: Load data.") in fake_st.messages
    assert ("code", "print('load')") in fake_st.messages
    pipeline_lab._render_project_stage_snippet_preview([], index_page_str="demo")

    assert pipeline_lab._multi_app_dag_existing_handoffs({"edges": "bad"}) == {}
    tables = {
        "produces": pipeline_lab.pd.DataFrame(
            [{"node": "alpha", "id": "alpha_metrics", "kind": "summary_metrics", "path": "alpha.json"}]
        )
    }
    artifact_options = {
        "alpha::alpha_metrics": {"node": "alpha", "id": "alpha_metrics", "kind": "summary_metrics", "path": "alpha.json"},
        "beta::beta_summary": {"node": "beta", "id": "beta_summary", "kind": "summary_metrics", "path": "beta.json"},
    }
    assert pipeline_lab._default_artifact_keys(artifact_options, tables) == ["alpha::alpha_metrics"]
    assert pipeline_lab._default_artifact_keys({"beta::beta_summary": artifact_options["beta::beta_summary"]}, tables) == [
        "beta::beta_summary"
    ]
    assert pipeline_lab._default_handoff_keys(
        {"alpha::beta::alpha_metrics": {"from": "alpha", "to": "beta", "artifact": "alpha_metrics"}},
        {"edges": [{"from": "alpha", "to": "beta", "artifact": "alpha_metrics"}]},
    ) == ["alpha::beta::alpha_metrics"]
    assert pipeline_lab._artifact_handoffs_for_display(
        {"units": [{"id": "beta", "artifact_dependencies": "bad"}]}
    ) == []
    assert pipeline_lab._multi_app_dag_units({"units": ["bad", {"id": "alpha"}]}) == [{"id": "alpha"}]
    assert pipeline_lab._multi_app_dag_status_ids(
        {"units": [{"id": "alpha", "dispatch_status": "runnable"}, {"id": "", "dispatch_status": "runnable"}]},
        "runnable",
    ) == ["alpha"]
    assert pipeline_lab._multi_app_dag_next_action(
        {"summary": {"blocked_unit_ids": ["beta"]}, "units": [{"id": "beta", "operator_ui": {}}]}
    ) == "Wait for `beta`."
    assert pipeline_lab._multi_app_dag_next_action({"summary": {"running_unit_ids": ["alpha"]}}) == (
        "Monitor running step `alpha`."
    )
    assert pipeline_lab._multi_app_dag_next_action({"summary": {"runnable_unit_ids": ["alpha"]}}) == "Preview `alpha`."
    assert pipeline_lab._multi_app_dag_execution_scope({"provenance": {"real_app_execution": True}}) == (
        "live app execution"
    )
    assert pipeline_lab._multi_app_dag_execution_status({}, SimpleNamespace(supported=True, status="Ready")) == "Ready"
    assert pipeline_lab._multi_app_dag_readiness_summary(
        {"summary": {"unit_count": 2, "runnable_unit_ids": ["a"], "blocked_unit_ids": ["b"]}}
    )["blocked_count"] == 1

    assert pipeline_lab._resolve_workflow_evidence_path(tmp_path / "evidence.json", tmp_path / "latest.json") == (
        tmp_path / "evidence.json"
    )
    assert pipeline_lab._workflow_evidence_status_label("pass") == "completed"
    assert pipeline_lab._workflow_evidence_status_label("", "running") == "running"
    assert pipeline_lab._run_manifest_status_label("pass") == "done"
    run_log_dir = tmp_path / "logs"
    run_log_dir.mkdir()
    old_log = run_log_dir / "run_old.log"
    new_log = run_log_dir / "run_new.log"
    old_log.write_text("old", encoding="utf-8")
    new_log.write_text("new", encoding="utf-8")
    assert pipeline_lab._latest_run_log_file(run_log_dir) == new_log
    assert pipeline_lab._latest_operational_run_summary(None)["available"] is False
    assert pipeline_lab._latest_operational_run_summary(run_log_dir)["status"] == "done"

    assert pipeline_lab._stage_indices_from_log_pattern(["stage x"], re.compile(r"stage ([a-z])"), stage_count=3) == []
    failed_log = tmp_path / "failed.log"
    failed_log.write_text("Running stage 1...\n", encoding="utf-8")
    failed_evidence = pipeline_lab._pipeline_stages_execution_evidence(
        index_page="demo",
        session_state={"demo__last_run_status": "failed", "demo__last_run_log_file": str(failed_log)},
        stages_file=None,
        stage_count=2,
    )
    assert failed_evidence["failed"] == [0]
    stages_file = tmp_path / "lab_stages.toml"
    stages_file.write_text("newer", encoding="utf-8")
    stale_evidence = pipeline_lab._pipeline_stages_execution_evidence(
        index_page="demo",
        session_state={"demo__last_run_status": "pass", "demo__run_logs": ["Completed stage 1."], "demo__last_run_log_file": str(failed_log)},
        stages_file=stages_file,
        stage_count=2,
    )
    assert stale_evidence["stale"] is True

    state = pipeline_lab._build_pipeline_stages_runner_state(
        SimpleNamespace(app="demo_project", target="demo_project"),
        stages_file=stages_file,
        pipeline_stages=[
            {"D": "Load", "Q": "load", "C": "print('load')"},
            {"D": "Report", "Q": "report", "C": "print('report')"},
        ],
    )
    pipeline_lab._apply_pipeline_stages_execution_evidence(
        state,
        {
            "has_evidence": True,
            "last_status": "pass",
            "completed": [0],
            "running": [],
            "failed": [],
            "log_file": str(failed_log),
            "sync_token": "token",
            "stale": False,
        },
    )
    assert state["summary"]["runnable_unit_ids"] == ["stage_002"]
    assert state["source"]["execution_sync"]["sync_token"] == "token"

    failed_state = pipeline_lab._build_pipeline_stages_runner_state(
        SimpleNamespace(app="demo_project", target="demo_project"),
        stages_file=stages_file,
        pipeline_stages=[{"D": "Load", "Q": "load", "C": "print('load')"}],
    )
    failed_state["source"] = "bad"
    failed_state["provenance"] = "bad"
    pipeline_lab._apply_pipeline_stages_execution_evidence(
        failed_state,
        {
            "has_evidence": True,
            "last_status": "failed",
            "completed": [],
            "running": [],
            "failed": [0],
            "log_file": str(failed_log),
            "sync_token": "failed",
            "stale": False,
        },
    )
    assert failed_state["summary"]["failed_unit_ids"] == ["stage_001"]

    stale_state = {"source": "bad", "provenance": "bad", "events": [], "artifacts": [], "units": ["bad"]}
    pipeline_lab._mark_pipeline_stages_state_stale(stale_state, reason="changed")
    assert stale_state["events"][0]["kind"] == "run_stale"


def test_pipeline_lab_remaining_multi_app_dag_helper_edges(monkeypatch, tmp_path):
    repo_root = tmp_path / "repo"
    docs_data = repo_root / "docs" / "source" / "data"
    docs_data.mkdir(parents=True)
    list_payload = docs_data / "multi_app_dag_list.json"
    list_payload.write_text("[]", encoding="utf-8")

    assert pipeline_lab._multi_app_dag_label(str(list_payload.relative_to(repo_root)), repo_root).endswith(
        "docs/source/data/multi_app_dag_list.json"
    )
    assert pipeline_lab._multi_app_dag_display_name(str(list_payload.relative_to(repo_root)), repo_root) == (
        "multi_app_dag_list"
    )
    assert pipeline_lab._load_multi_app_dag_payload(list_payload)[1] == "Plan JSON must be a JSON object."
    assert "Invalid JSON" in pipeline_lab._save_multi_app_dag_app_template(
        repo_root,
        active_app_name="alpha_project",
        editor_text="{",
    )[1]

    monkeypatch.setattr(pipeline_lab, "app_dag_template_paths", lambda *_args, **_kwargs: ["duplicate.json"])
    monkeypatch.setattr(pipeline_lab, "_multi_app_dag_sample_options", lambda _root: ["duplicate.json", "sample.json"])
    monkeypatch.setattr(pipeline_lab, "_multi_app_dag_workspace_options", lambda _root, _lab: ["sample.json", "draft.json"])
    assert pipeline_lab._multi_app_dag_library_options(repo_root, tmp_path) == [
        "duplicate.json",
        "sample.json",
        "draft.json",
    ]
    assert pipeline_lab._parse_handoff_key("not-a-handoff") == ("", "", "")
    assert pipeline_lab._parse_handoff_key("alpha::beta::metrics") == ("alpha", "beta", "metrics")
    assert pipeline_lab._multi_app_dag_workplan_rows_for_display({"units": "bad"}) == []
    assert pipeline_lab._multi_app_dag_workplan_rows_for_display(
        {
            "units": [
                {
                    "id": "alpha",
                    "app": "alpha_project",
                    "artifact_dependencies": "bad",
                    "produces": "bad",
                },
                "bad",
            ]
        }
    )[0]["Uses"] == "none"
    assert pipeline_lab._pipeline_stages_state_matches(
        {"source": "bad"},
        stages_file=tmp_path / "lab_stages.toml",
        pipeline_stages=[],
    ) is False

    class _FormattingFakeStreamlit(_FakeStreamlit):
        def selectbox(self, _label, options, key=None, help=None, format_func=None, **_kwargs):
            if format_func is not None and options:
                self.messages.append(("format", str(format_func(options[0]))))
            return super().selectbox(_label, options, key=key, help=help, **_kwargs)

    snippet_st = _FormattingFakeStreamlit(
        checkboxes={"demo_global_runner_show_snippets": True},
        selectboxes={"demo_global_runner_snippet_stage": "stage_001"},
    )
    monkeypatch.setattr(pipeline_lab, "st", snippet_st)
    pipeline_lab._render_project_stage_snippet_preview(
        [
            {
                "unit": "stage_001",
                "label": "Stage 1",
                "source": "lab_stages.toml",
                "model": "gpt-test",
                "prompt": "build",
                "code": "print('stage')",
            }
        ],
        index_page_str="demo",
    )
    assert ("format", "Stage 1") in snippet_st.messages
    assert ("code", "print('stage')") in snippet_st.messages

    class _PreviewEngine:
        def real_run_support(self, _state):
            return SimpleNamespace(supported=False, status="Preview-only", adapter="", message="preview")

        def distributed_stage_supported(self):
            return False

        def dispatch_next_runnable_transaction(self, _state):
            return SimpleNamespace(ok=False, message="No preview step.")

    preview_state = {
        "summary": "bad",
        "source": "bad",
        "units": [
            {
                "id": "alpha",
                "app": "alpha_project",
                "dispatch_status": "blocked",
                "artifact_dependencies": [{"artifact": "input", "from": "producer"}],
            }
        ],
        "artifacts": [],
        "events": [],
        "provenance": {},
    }
    view_st = _FakeStreamlit(
        buttons={"demo_global_runner_dispatch_next": True},
        checkboxes={"demo_global_runner_show_artifacts": True},
    )
    monkeypatch.setattr(pipeline_lab, "st", view_st)
    pipeline_lab._render_global_runner_state_view(
        state=preview_state,
        state_path=tmp_path / ".agilab" / "runner_state.json",
        dag_path=None,
        dag_engine=_PreviewEngine(),
        repo_root=tmp_path,
        index_page_str="demo",
    )
    assert ("caption", "Multi-app plan") in view_st.messages
    assert ("caption", "Output handoffs") in view_st.messages
    assert ("caption", "Execution history: no step has been started yet.") in view_st.messages
    assert ("warning", "No preview step.") in view_st.messages

    empty_view_st = _FakeStreamlit()
    monkeypatch.setattr(pipeline_lab, "st", empty_view_st)
    pipeline_lab._render_global_runner_state_view(
        state={"summary": "bad", "source": "bad", "units": [], "events": [], "artifacts": []},
        state_path=tmp_path / ".agilab" / "empty_runner_state.json",
        dag_path=None,
        dag_engine=_PreviewEngine(),
        repo_root=tmp_path,
        index_page_str="demo_empty",
    )
    assert ("caption", pipeline_lab.GLOBAL_DAG_EMPTY_STATE) in empty_view_st.messages

    monkeypatch.setattr(pipeline_lab, "builtin_app_names", lambda _root: ["alpha_project"])
    stages = pipeline_lab._multi_app_dag_stage_options(
        repo_root,
        {
            "nodes": [
                {"id": "alpha", "app": "existing_project", "purpose": "Existing alpha."},
                {"id": "alpha_project", "app": "other_project", "purpose": "Existing app-name fallback."},
            ]
        },
    )
    assert set(stages) == {"alpha", "alpha_project"}
    assert stages["alpha"]["app"] == "existing_project"

    tables = {
        "produces": pipeline_lab.pd.DataFrame(
            [
                {"node": "alpha", "id": "", "kind": "bad", "path": "bad"},
                {"node": "missing", "id": "missing_metrics", "kind": "summary", "path": "missing.json"},
            ]
        )
    }
    artifact_options = pipeline_lab._multi_app_dag_artifact_options(["alpha"], tables)
    assert artifact_options["alpha::alpha_summary"]["path"] == "alpha/summary.json"
    assert pipeline_lab._parse_handoff_key("bad-key") == ("", "", "")

    fake_st = _FakeStreamlit(session_state={"cluster_verbose": "2", "app_settings": {"cluster": {}}})
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "load_dag_distributed_settings", lambda *_args, **_kwargs: {"enabled": False})
    monkeypatch.setattr(pipeline_lab, "dag_distributed_stage_config_from_settings", lambda *_args, **_kwargs: None)
    assert pipeline_lab._multi_app_dag_distributed_request_preview_rows(SimpleNamespace(), {}, repo_root) == []
    fake_config = SimpleNamespace(enabled=True)
    monkeypatch.setattr(pipeline_lab, "dag_distributed_stage_config_from_settings", lambda *_args, **_kwargs: fake_config)
    monkeypatch.setattr(
        pipeline_lab,
        "build_distributed_request_preview_rows",
        lambda state, *, repo_root, config: [{"repo_root": str(repo_root), "config": config.enabled}],
    )
    assert pipeline_lab._multi_app_dag_distributed_request_preview_rows(SimpleNamespace(), {"units": []}, repo_root) == [
        {"repo_root": str(repo_root), "config": True}
    ]

    captured: dict[str, Any] = {}

    def _build_submitter(**kwargs):
        captured.update(kwargs)
        return lambda *_args, **_kwargs: {"ok": True}

    monkeypatch.setattr(pipeline_lab, "build_multi_app_dag_distributed_stage_submitter", _build_submitter)
    engine = pipeline_lab._multi_app_dag_engine(repo_root, tmp_path, None, env=SimpleNamespace())
    assert engine.stage_submit_fn is not None
    assert captured["verbose"] == 2
    batch_calls: dict[str, Any] = {}

    def _fake_ready_runner(state, **kwargs):
        batch_calls["state"] = state
        batch_calls.update(kwargs)
        return SimpleNamespace(ok=True)

    monkeypatch.setattr(pipeline_lab, "run_ready_controlled_multi_app_dag_stages", _fake_ready_runner)
    assert pipeline_lab._run_ready_controlled_multi_app_dag_stages(
        {"units": []},
        repo_root=repo_root,
        dag_path=None,
        lab_dir=tmp_path,
    ).ok is True
    assert batch_calls["run_queue_fn"] is pipeline_lab.run_multi_app_dag_queue_baseline_app
    assert pipeline_lab._global_runner_state_path(tmp_path) == tmp_path / ".agilab" / "runner_state.json"
    assert pipeline_lab._runner_state_dag_matches({"source": {}}, None, repo_root) is True
    assert pipeline_lab._controlled_multi_app_dag_real_run_supported({}, None, repo_root) is False


def test_pipeline_lab_remaining_display_and_log_edges(monkeypatch, tmp_path):
    assert pipeline_lab._multi_app_dag_executor_label({}) == "preview"
    assert pipeline_lab._multi_app_dag_executor_label({"execution_contract": {"entrypoint": "alpha.main"}}) == "alpha.main"
    assert pipeline_lab._multi_app_dag_executor_label({"execution_contract": {"command": [" ", "python", "", "-m", "alpha"]}}) == (
        "command: python -m alpha"
    )
    assert pipeline_lab._multi_app_dag_executor_label({"execution_contract": {"command": []}}) == "preview"
    assert pipeline_lab._artifact_handoffs_for_display(
        {
            "summary": {"available_artifact_ids": []},
            "units": [
                {"id": "alpha", "artifact_dependencies": [{"artifact": ""}]},
                {"id": "beta", "artifact_dependencies": [{"artifact": "metrics", "from": "alpha"}]},
            ],
        }
    )[0]["Status"] == "missing"
    assert pipeline_lab._multi_app_dag_next_action(
        {
            "summary": {"blocked_unit_ids": ["beta"]},
            "units": [
                {"id": "alpha", "operator_ui": {"blocked_by_artifacts": ["other"]}},
                {"id": "beta", "operator_ui": {"blocked_by_artifacts": ["metrics"]}},
            ],
        }
    ) == "Wait for `beta` until `metrics` is ready."

    class BadGlobPath:
        def expanduser(self):
            return self

        def glob(self, _pattern):
            raise OSError("glob boom")

    assert pipeline_lab._latest_run_log_file(BadGlobPath()) is None

    class FakeLogPath:
        def __init__(self, name: str, mtime: float | None):
            self.name = name
            self._mtime = mtime

        def is_file(self):
            return True

        def stat(self):
            if self._mtime is None:
                raise OSError("stat boom")
            return SimpleNamespace(st_mtime=self._mtime)

    bad_stat = FakeLogPath("run_bad.log", None)
    good_stat = FakeLogPath("run_good.log", 1.0)

    class FakeLogDir:
        def expanduser(self):
            return self

        def glob(self, _pattern):
            return [good_stat, bad_stat]

    assert pipeline_lab._latest_run_log_file(FakeLogDir()) is good_stat

    state = pipeline_lab._build_pipeline_stages_runner_state(
        SimpleNamespace(app="demo_project", target="demo_project"),
        stages_file=tmp_path / "lab_stages.toml",
        pipeline_stages=[{"D": "Load", "Q": "load", "C": "print('load')"}],
    )
    state["units"].append({"id": "bad", "order_index": "bad"})
    pipeline_lab._apply_pipeline_stages_execution_evidence(
        state,
        {
            "has_evidence": True,
            "last_status": "pass",
            "completed": [0],
            "running": [],
            "failed": [],
            "log_file": "",
            "sync_token": "token",
            "stale": False,
        },
    )
    assert state["summary"]["completed_unit_ids"] == ["stage_001"]


def test_pipeline_lab_rebuilds_stale_synced_pipeline_state(monkeypatch, tmp_path):
    lab_dir = tmp_path / "lab"
    stages_file = tmp_path / "lab_stages.toml"
    stages_file.write_text("demo_project = []\n", encoding="utf-8")
    old_stages = [{"D": "Old", "Q": "old", "C": "print('old')"}]
    new_stages = [{"D": "New", "Q": "new", "C": "print('new')"}]
    previous_state = pipeline_lab._build_pipeline_stages_runner_state(
        SimpleNamespace(app="demo_project", target="demo_project"),
        stages_file=stages_file,
        pipeline_stages=old_stages,
        now="2026-05-07T00:00:00Z",
    )
    previous_state["source"]["execution_sync"] = {
        "has_evidence": True,
        "sync_token": "old",
    }
    state_path = lab_dir / ".agilab" / pipeline_lab.GLOBAL_RUNNER_STATE_FILENAME
    pipeline_lab.write_runner_state(state_path, previous_state)

    monkeypatch.setattr(pipeline_lab, "_multi_app_dag_now_iso", lambda: "2026-05-08T00:00:00Z")
    state, returned_path = pipeline_lab._load_or_create_pipeline_stages_runner_state(
        SimpleNamespace(app="demo_project", target="demo_project"),
        lab_dir,
        stages_file=stages_file,
        pipeline_stages=new_stages,
        index_page="demo",
        session_state={},
        reset=False,
    )

    assert returned_path == state_path
    assert state["run_status"] == "stale"
    assert state["source"]["previous_stages_digest"] == pipeline_lab._pipeline_stages_digest(old_stages)
    assert any(event["kind"] == "run_stale" for event in state["events"])


def test_project_preview_writer_rejects_stale_state_before_publishing_evidence(
    monkeypatch,
    tmp_path,
):
    lab_dir = tmp_path / "lab"
    state_path = lab_dir / ".agilab" / pipeline_lab.GLOBAL_RUNNER_STATE_FILENAME
    observed = {"generation": 1, "run_status": "planned"}
    completed = {"generation": 2, "run_status": "completed"}
    replacement = {"generation": 3, "run_status": "planned"}
    pipeline_lab.write_runner_state(state_path, observed)
    observed_revision = pipeline_lab.runner_state_revision(observed)
    pipeline_lab.write_runner_state(state_path, completed)
    evidence_calls: list[dict[str, object]] = []
    monkeypatch.setattr(
        pipeline_lab,
        "write_workflow_run_evidence",
        lambda **kwargs: evidence_calls.append(kwargs),
    )

    with pytest.raises(pipeline_lab.RunnerStateConflictError, match="another session"):
        pipeline_lab._write_pipeline_stages_runner_state_with_evidence(
            state_path,
            replacement,
            lab_dir=lab_dir,
            trigger={"surface": "workflow", "action": "project_stages_state_written"},
            expected_revision=observed_revision,
        )

    assert pipeline_lab.load_runner_state(state_path) == completed
    assert evidence_calls == []


def test_dag_action_guidance_uses_execution_order_not_inspected_stage(monkeypatch, tmp_path):
    input_path = _write_global_runner_fixture_artifact(
        tmp_path, "dag-ready-input.json", {"input_rows": 1}
    )
    state = {
        "units": [
            {
                "id": "A",
                "dispatch_status": "blocked",
                "artifact_dependencies": [{"artifact": "ready_input"}],
            },
            {"id": "B", "dispatch_status": "runnable"},
        ],
        "artifacts": [
            {"artifact": "ready_input", "status": "available", "path": input_path}
        ],
    }
    original = json.dumps(state)
    fake_st = _FakeStreamlit({"demo_global_runner_graph_stage": "B"})
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    engine = SimpleNamespace(
        real_run_support=lambda _state: SimpleNamespace(supported=True, status="Executable", message="", adapter="controlled_contract_dag"),
        distributed_stage_supported=lambda: False,
    )
    pipeline_lab._render_global_runner_state_view(
        state=state, state_path=tmp_path / "state.json", dag_path=None,
        dag_engine=engine, repo_root=tmp_path, index_page_str="demo",
    )
    assert ("caption", "B: ready") in fake_st.messages
    assert ("caption", "Next run: `A`.") in fake_st.messages
    assert ("caption", "Batch run (2): `A`, `B`.") in fake_st.messages
    assert ("caption", "Next preview: `B`.") in fake_st.messages
    assert json.dumps(state) == original


@pytest.mark.parametrize("distributed", [False, True])
def test_dag_run_actions_precede_optional_graph_and_keep_readiness_targets(
    monkeypatch, tmp_path, distributed,
):
    from agi_web import python_ui
    from agi_web.testing import AppTest

    input_path = _write_global_runner_fixture_artifact(
        tmp_path, "dag-ready-input.json", {"input_rows": 1}
    )
    state = {
        "units": [
            {
                "id": "A",
                "dispatch_status": "blocked",
                "artifact_dependencies": [{"artifact": "ready_input"}],
            },
            {"id": "B", "dispatch_status": "runnable"},
        ],
        "artifacts": [
            {"artifact": "ready_input", "status": "available", "path": input_path}
        ],
    }
    original = json.dumps(state)
    monkeypatch.setattr(pipeline_lab, "st", python_ui)
    engine = SimpleNamespace(
        real_run_support=lambda _state: SimpleNamespace(
            supported=True, status="Executable", message="", adapter="controlled_contract_dag",
        ),
        distributed_stage_supported=lambda: distributed,
    )
    app = AppTest.from_function(lambda: pipeline_lab._render_global_runner_state_view(
        state=state, state_path=tmp_path / "state.json", dag_path=None,
        dag_engine=engine, repo_root=tmp_path, index_page_str="demo",
    ))
    app.session_state["demo_global_runner_graph_stage"] = "B"
    if distributed:
        app.session_state["demo_global_runner_stage_backend"] = pipeline_lab.GLOBAL_DAG_STAGE_BACKEND_DISTRIBUTED
    app.run()
    assert not app.exception

    def walk(nodes, ancestors=()):
        for node in nodes:
            yield node, ancestors
            yield from walk(node["children"], (*ancestors, node))

    nodes = list(walk(app._session.last_nodes["main"]))
    run_index, (run_button, ancestors) = next((index, entry) for index, entry in enumerate(nodes)
                                            if entry[0]["kind"] == "button" and entry[0]["props"]["label"] == "Run next stage")
    inspect_index = next(index for index, (node, _) in enumerate(nodes)
                         if node["kind"] == "selectbox" and node["props"]["label"] == "Inspect stage")
    graph_index, (_, graph_ancestors) = next((index, entry) for index, entry in enumerate(nodes)
                                            if entry[0]["kind"] == "graphviz_chart")
    assert run_index < inspect_index < graph_index
    assert not any(node["kind"] == "expander" and not node["props"]["expanded"] for node in ancestors)
    assert any(node["kind"] == "expander" and node["props"]["label"] == "Graph preview"
               and not node["props"]["expanded"] for node in graph_ancestors)
    assert bool(run_button["props"].get("disabled")) is distributed
    assert app.session_state["demo_global_runner_graph_stage"] == "B"
    captions = [node["props"].get("body", "") for node, _ in nodes if node["kind"] == "caption"]
    if not distributed:
        assert "Next run: `A`." in captions
    assert "Batch run (2): `A`, `B`." in captions
    assert json.dumps(state) == original


def test_dag_blocker_guidance_links_to_producer_and_shares_status_labels(monkeypatch):
    for status, label, advice in (
        ("runnable", "ready", "Run this producer"),
        ("blocked", "waiting", "Resolve this producer"),
        ("running", "running", "Wait for this producer"),
        ("failed", "failed", "Inspect this producer's failure"),
        ("completed", "done", "Check its artifacts"),
        ("stale", "stale", "Review this producer"),
    ):
        producer = {"id": "producer", "dispatch_status": status, "produces": [{"artifact": "needed"}]}
        consumer = {"id": "consumer", "dispatch_status": "blocked", "artifact_dependencies": [
            {"artifact": "needed", "from": "producer"}, {"artifact": "present"},
        ], "operator_ui": {"blocked_by_artifacts": ["needed", "present"]}}
        state = {"units": [producer, consumer], "artifacts": [{"artifact": "present", "status": "available"}]}
        original = json.dumps(state)
        missing = pipeline_lab._multi_app_dag_missing_inputs(state, consumer)
        assert missing == [{"artifact": "needed", "producers": [{"id": "producer", "state": label}]}]
        fake_st = _FakeStreamlit({"demo_graph_stage": "consumer"})
        monkeypatch.setattr(pipeline_lab, "st", fake_st)
        pipeline_lab._render_multi_app_dag_graph(state, key_prefix="demo")
        assert f"producer\\n{label}" in fake_st.graphviz_sources[-1]
        assert ("caption", "Missing output: `needed`.") in fake_st.messages
        assert ("caption", "Missing output: `present`.") not in fake_st.messages
        assert any(kind == "caption" and f"Producer `producer`: {label}. {advice}" in text for kind, text in fake_st.messages)
        dict(fake_st.button_calls)["demo_inspect_producer_producer"]["on_click"]()
        pipeline_lab._render_multi_app_dag_graph(state, key_prefix="demo")
        assert fake_st.session_state["demo_graph_stage"] == "producer"
        assert ("caption", f"producer: {label}") in fake_st.messages
        assert json.dumps(state) == original


def test_dag_blocker_guidance_handles_external_and_undeclared_inputs(monkeypatch):
    consumer = {"id": "consumer", "dispatch_status": "blocked", "artifact_dependencies": [
        {"artifact": "external", "from": "absent_producer"}, {"artifact": "unowned"},
    ]}
    state = {"units": [consumer]}
    fake_st = _FakeStreamlit({})
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    pipeline_lab._render_multi_app_dag_blockers(state, consumer, key_prefix="demo")
    assert any(kind == "caption" and "not in plan" in text for kind, text in fake_st.messages)
    assert any(kind == "caption" and "No producer is declared" in text for kind, text in fake_st.messages)
    assert not fake_st.button_calls
    state["artifacts"] = [{"artifact": name, "status": "available"} for name in ("external", "unowned")]
    assert pipeline_lab._multi_app_dag_missing_inputs(state, consumer) == []
    pipeline_lab._render_multi_app_dag_blockers(state, consumer, key_prefix="demo")
    assert any(kind == "caption" and "No missing input is recorded" in text for kind, text in fake_st.messages)


def test_dag_backend_controls_never_fall_back_to_local_execution(monkeypatch, tmp_path):
    state = {"units": [{"id": "alpha", "app": "alpha_project", "dispatch_status": "runnable"}]}
    for backend in (pipeline_lab.GLOBAL_DAG_STAGE_BACKEND_LOCAL, pipeline_lab.GLOBAL_DAG_STAGE_BACKEND_DISTRIBUTED):
        for action in ("run_next_stage", "run_ready_stages"):
            calls = []
            fake_st = _FakeStreamlit(
                {"demo_global_runner_stage_backend": backend},
                buttons={f"demo_global_runner_{action}": True},
            )
            monkeypatch.setattr(pipeline_lab, "st", fake_st)
            def run_next(_state):
                calls.append("local-next")
                return SimpleNamespace(ok=False, message="No work")
            def run_ready(_state, *, execution_backend):
                calls.append(execution_backend)
                return SimpleNamespace(ok=False, message="No work", executed_unit_ids=(), failed_unit_ids=())
            engine = SimpleNamespace(
                real_run_support=lambda _state: SimpleNamespace(supported=True, status="Executable", message="", adapter="test"),
                distributed_stage_supported=lambda: True,
                run_next_controlled_stage_transaction=run_next,
                run_ready_controlled_stages_transaction=run_ready,
            )
            pipeline_lab._render_global_runner_state_view(
                state=state, state_path=tmp_path / "runner_state.json", dag_path=None,
                dag_engine=engine, repo_root=tmp_path, index_page_str="demo",
            )
            disabled = dict(fake_st.button_calls)["demo_global_runner_run_next_stage"]["disabled"]
            assert disabled == (backend == pipeline_lab.GLOBAL_DAG_STAGE_BACKEND_DISTRIBUTED)
            expected = [backend] if action == "run_ready_stages" else ([] if disabled else ["local-next"])
            assert calls == expected


def test_dag_focus_preserves_neighbors_and_complete_stage_inspection(monkeypatch):
    units = [
        {"id": f"stage_{idx:02}", "app": "full_project_identifier", "dispatch_status": "runnable" if idx == 0 else "blocked",
         "artifact_dependencies": [{"artifact": f"output_{idx - 1}"}] if idx else [],
         "produces": [{"artifact": f"output_{idx}"}]}
        for idx in range(40)
    ]
    state = {"units": units, "artifacts": []}
    original = json.dumps(state)
    focused = pipeline_lab._multi_app_dag_graph_state(state, "stage_20", focus=True)
    assert [unit["id"] for unit in focused["units"]] == ["stage_19", "stage_20", "stage_21"]
    assert json.dumps(state) == original
    assert pipeline_lab._multi_app_dag_graph_state(state, "stage_20", focus=False) is state
    fake_st = _FakeStreamlit({})
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    pipeline_lab._render_multi_app_dag_graph({"units": units[:2]}, key_prefix="demo")
    assert fake_st.session_state["demo_graph_scope"] == "Whole plan"
    pipeline_lab._render_multi_app_dag_graph(state, key_prefix="demo")
    assert fake_st.session_state["demo_graph_scope"] == "Selected stage and neighbors"
    assert '"stage_39"' not in fake_st.graphviz_sources[-1]
    assert next(options for label, options, _key in fake_st.selectbox_calls if label == "Inspect stage" and len(options) == 40) == [unit["id"] for unit in units]
    fake_st.session_state["demo_graph_stage"] = "stage_20"
    pipeline_lab._render_multi_app_dag_graph(state, key_prefix="demo")
    assert '"stage_20"' in fake_st.graphviz_sources[-1]
    assert "penwidth=3" in fake_st.graphviz_sources[-1]
    assert ("caption", "App: full_project_identifier") in fake_st.messages
    assert any(kind == "caption" and "output_19" in message for kind, message in fake_st.messages)


@pytest.mark.parametrize("fan_in", [False, True])
def test_dag_neighbor_groups_bound_wide_graphs_and_reach_every_stage(monkeypatch, fan_in):
    leaves = [
        {"id": f"branch_{idx:02}", "produces": [{"artifact": f"output_{idx}"}]} if fan_in else
        {"id": f"branch_{idx:02}", "artifact_dependencies": [{"artifact": f"output_{idx}", "from": "hub"}]}
        for idx in range(40)
    ]
    hub = {"id": "hub", "dispatch_status": "runnable",
           "artifact_dependencies" if fan_in else "produces": [{"artifact": f"output_{idx}"} for idx in range(40)]}
    state = {"units": [hub, *leaves]}
    original = json.dumps(state)
    fake_st = _FakeStreamlit()
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    seen = set()
    for page in range(14):
        pipeline_lab._render_multi_app_dag_graph(state, key_prefix="wide")
        fake_st.session_state["wide_graph_neighbor_page"] = page
        pipeline_lab._render_multi_app_dag_graph(state, key_prefix="wide")
        dot = fake_st.graphviz_sources[-1]
        assert '"hub"' in dot and "artifact:" not in dot
        visible = {unit["id"] for unit in leaves if f'"{unit["id"]}"' in dot}
        assert 1 <= len(visible) <= 3
        assert not seen & visible
        seen |= visible
    assert seen == {unit["id"] for unit in leaves}
    fake_st.session_state["wide_graph_stage"] = "branch_39"
    pipeline_lab._render_multi_app_dag_graph(state, key_prefix="wide")
    assert fake_st.session_state["wide_graph_neighbor_page"] == 0
    assert '"hub"' in fake_st.graphviz_sources[-1]
    assert '"branch_39"' in fake_st.graphviz_sources[-1]
    assert json.dumps(state) == original


def test_dag_focus_respects_explicit_producer_and_plain_stage_dependencies():
    state = {"units": [
        {"id": "actual", "produces": [{"artifact": "shared"}]},
        {"id": "unrelated", "produces": [{"artifact": "shared"}]},
        {"id": "setup"},
        {"id": "consumer", "depends_on": ["setup"],
         "artifact_dependencies": [{"artifact": "shared", "from": "actual"}]},
    ]}
    focused = pipeline_lab._multi_app_dag_graph_state(state, "consumer", focus=True)
    assert [unit["id"] for unit in focused["units"]] == ["actual", "setup", "consumer"]
    dot = pipeline_lab._multi_app_dag_dot(focused, stages_only=True)
    assert '"actual" -> "consumer"' in dot
    assert '"setup" -> "consumer"' in dot
    assert "unrelated" not in dot


def test_dag_stage_outputs_distinguish_plans_from_attributed_records_without_file_reads(tmp_path):
    secret_file = tmp_path / "output.json"
    secret_file.write_text("file contents must stay private")
    stage = {"id": "A", "produces": [
        {"artifact": "result", "path": "planned/result.json"},
        {"artifact": "missing", "path": "planned/missing.json"},
        {"artifact": "unattributed", "path": "planned/unattributed.json"},
    ]}
    state = {"units": [stage], "artifacts": [
        {"artifact": "result", "producer": "A", "status": "available", "path": str(secret_file), "sha256": "recorded-digest"},
        {"artifact": "missing", "producer": "B", "status": "available", "path": "/other-stage/output.json"},
        {"artifact": "unattributed", "status": "available", "path": "/unattributed/output.json"},
        {"artifact": "extra", "producer": "A", "status": "missing", "path": "https://example.test?token=secret"},
    ]}
    original = json.dumps(state)
    rows = pipeline_lab._multi_app_dag_stage_output_rows(state, stage)
    assert [row["Status"] for row in rows] == ["recorded available", "planned", "planned", "recorded missing"]
    assert rows[0]["Location"] == str(secret_file)
    assert rows[0]["Recorded SHA-256"] == "recorded-digest"
    assert rows[1]["Location"] == "planned/missing.json"
    assert "secret" not in rows[-1]["Location"]
    assert "file contents must stay private" not in json.dumps(rows)
    assert json.dumps(state) == original


def test_dag_stage_trace_is_filtered_bounded_redacted_and_keeps_full_download(monkeypatch):
    stage = {"id": "A", "dispatch_status": "failed"}
    state = {"units": [stage], "events": [
        {"unit_id": unit, "kind": "unit_failed", "timestamp": f"2026-09-08T10:00:{idx:02}Z",
         "from_status": "running", "to_status": "failed", "detail": "TOKEN=private " + "x" * 400}
        for unit in ("A", "B") for idx in range(30)
    ]}
    fake_st = _FakeStreamlit()
    downloads = []
    fake_st.download_button = lambda label, **kwargs: downloads.append((label, kwargs))
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    pipeline_lab._render_multi_app_dag_stage_evidence(state, stage, key_prefix="trace")
    visible = fake_st.dataframes[0]
    assert len(visible) == 20 and set(visible["Stage"]) == {"A"}
    assert visible.iloc[0]["Time"].endswith("29Z")
    assert max(visible["Detail"].str.len()) <= 220
    assert "private" not in visible.to_csv(index=False)
    assert len(downloads[0][1]["data"].splitlines()) == 31
    assert "private" not in downloads[0][1]["data"]
    assert ("caption", "Showing the latest 20 of 30 recorded events.") in fake_st.messages
    assert any("not verified here" in message for _kind, message in fake_st.messages)


def test_dag_stage_evidence_empty_state_does_not_borrow_other_stage_events(monkeypatch):
    fake_st = _FakeStreamlit()
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    pipeline_lab._render_multi_app_dag_stage_evidence(
        {"events": [{"unit_id": "B", "kind": "unit_completed"}]}, {"id": "A"}, key_prefix="empty",
    )
    assert ("caption", "No events recorded for this stage yet.") in fake_st.messages
    assert ("caption", "No outputs declared or recorded for this stage.") in fake_st.messages
    assert not fake_st.dataframes


def test_selected_execution_graph_matches_waves_and_excludes_unselected_stages():
    dot = pipeline_lab._workflow_dependency_dot(
        stage_ids_by_idx={2: "C", 0: "A"}, deps_by_stage_id={"C": [], "A": []},
        labels_by_stage_id={"A": "first", "B": "excluded", "C": "third"}, waves=[[2], [0]],
    )
    assert '"B"' not in dot and "excluded" not in dot
    assert dot.index('"C" [label=') < dot.index('"A" [label=')
    assert '"C" -> "A" [style=dashed, label="next"]' in dot
    assert "wave 1" in dot and "wave 2" in dot
    dot = pipeline_lab._workflow_dependency_dot(
        stage_ids_by_idx={2: "C", 0: "A"}, deps_by_stage_id={"C": ["A"]},
        labels_by_stage_id={"A": "first", "B": "excluded", "C": "third"}, waves=[[0], [2]],
    )
    assert '"A" -> "C";' in dot
    assert 'label="next"' not in dot


def test_global_runner_state_view_covers_live_action_failure_branches(monkeypatch, tmp_path):
    base_state = {
        "summary": {
            "unit_count": 1,
            "running_count": 0,
            "completed_count": 0,
            "failed_count": 0,
            "runnable_unit_ids": ["alpha"],
            "blocked_unit_ids": [],
            "running_unit_ids": [],
            "completed_unit_ids": [],
            "failed_unit_ids": [],
            "stale_unit_ids": [],
        },
        "source": {"dag_path": ""},
        "units": [{"id": "alpha", "app": "alpha_project", "dispatch_status": "runnable"}],
        "artifacts": [],
        "provenance": {},
    }

    class _Engine:
        def __init__(self, *, run_next=None, run_ready=None, dispatch=None, distributed=False):
            self._run_next = run_next
            self._run_ready = run_ready
            self._dispatch = dispatch
            self._distributed = distributed
            self.written: list[dict[str, object]] = []

        def real_run_support(self, _state):
            return SimpleNamespace(supported=True, status="Executable", adapter="adapter-a", message="")

        def distributed_stage_supported(self):
            return self._distributed

        def run_next_controlled_stage_transaction(self, _state):
            if isinstance(self._run_next, BaseException):
                raise self._run_next
            result = self._run_next or SimpleNamespace(
                ok=False,
                message="No stage is ready.",
                state=base_state,
            )
            if result.ok:
                self.written.append(result.state)
            return result

        def run_ready_controlled_stages_transaction(self, _state, *, execution_backend):
            if isinstance(self._run_ready, BaseException):
                raise self._run_ready
            result = self._run_ready or SimpleNamespace(
                ok=True,
                message="No batch work.",
                state=base_state,
                executed_unit_ids=(),
                failed_unit_ids=(),
            )
            if result.executed_unit_ids or result.failed_unit_ids:
                self.written.append(result.state)
            return result

        def dispatch_next_runnable_transaction(self, _state):
            return self._dispatch or SimpleNamespace(ok=False, message="No preview step.")

    def _render(fake_st, engine):
        monkeypatch.setattr(pipeline_lab, "st", fake_st)
        pipeline_lab._render_global_runner_state_view(
            state=dict(base_state),
            state_path=tmp_path / ".agilab" / "runner_state.json",
            dag_path=None,
            dag_engine=engine,
            repo_root=tmp_path,
            index_page_str="demo",
            dag_label_override="Demo plan",
        )

    run_next_error_st = _FakeStreamlit(buttons={"demo_global_runner_run_next_stage": True})
    _render(run_next_error_st, _Engine(run_next=RuntimeError("boom")))
    assert ("error", "Controlled workflow step execution failed.") in run_next_error_st.messages
    assert ("code", "boom") in run_next_error_st.messages

    stale_state_st = _FakeStreamlit(buttons={"demo_global_runner_run_next_stage": True})
    stale_state_error = pipeline_lab.RunnerStateConflictError(
        tmp_path / ".agilab" / "runner_state.json",
        expected_revision="old",
        actual_revision="new",
    )
    _render(stale_state_st, _Engine(run_next=stale_state_error))
    assert (
        "warning",
        "Workflow state changed in another session. Reloading the latest state.",
    ) in stale_state_st.messages
    assert ("rerun", "called") in stale_state_st.messages

    run_next_warning_st = _FakeStreamlit(buttons={"demo_global_runner_run_next_stage": True})
    _render(run_next_warning_st, _Engine(run_next=SimpleNamespace(ok=False, message="No stage.", state=base_state)))
    assert ("warning", "No stage.") in run_next_warning_st.messages

    run_ready_error_st = _FakeStreamlit(buttons={"demo_global_runner_run_ready_stages": True})
    _render(run_ready_error_st, _Engine(run_ready=RuntimeError("batch boom")))
    assert ("error", "Controlled DAG batch execution failed.") in run_ready_error_st.messages
    assert ("code", "batch boom") in run_ready_error_st.messages

    run_ready_empty_st = _FakeStreamlit(buttons={"demo_global_runner_run_ready_stages": True})
    _render(run_ready_empty_st, _Engine())
    assert ("warning", "No batch work.") in run_ready_empty_st.messages

    batch_failed = SimpleNamespace(
        ok=False,
        message="Batch failed.",
        state={**base_state, "run_status": "failed"},
        executed_unit_ids=(),
        failed_unit_ids=("alpha",),
    )
    run_ready_failed_st = _FakeStreamlit(buttons={"demo_global_runner_run_ready_stages": True})
    failed_engine = _Engine(run_ready=batch_failed)
    _render(run_ready_failed_st, failed_engine)
    assert failed_engine.written == [batch_failed.state]
    assert ("warning", "Batch failed.") in run_ready_failed_st.messages
    assert ("rerun", "called") in run_ready_failed_st.messages

    distributed_st = _FakeStreamlit(
        buttons={"demo_global_runner_dispatch_next": True},
        selectboxes={"demo_global_runner_stage_backend": pipeline_lab.GLOBAL_DAG_STAGE_BACKEND_DISTRIBUTED},
    )
    _render(distributed_st, _Engine(distributed=True))
    assert any("Distributed backend is selected" in message for kind, message in distributed_st.messages if kind == "warning")
    assert ("warning", "No preview step.") in distributed_st.messages


def test_save_multi_app_dag_app_template_requires_controlled_marker(tmp_path):
    repo_root = tmp_path / "repo"
    _seed_minimal_builtin_app(repo_root, "alpha_project")
    _seed_minimal_builtin_app(repo_root, "beta_project")
    dag_path = tmp_path / "alpha_beta.json"
    _write_alpha_beta_dag(dag_path)

    template_path, error = pipeline_lab._save_multi_app_dag_app_template(
        repo_root,
        active_app_name="alpha_project",
        editor_text=dag_path.read_text(encoding="utf-8"),
    )

    assert template_path is None
    assert "Enable executable app template" in error


def test_global_runner_panel_saves_executable_app_template(monkeypatch, tmp_path):
    repo_root = tmp_path / "repo"
    _seed_minimal_builtin_app(repo_root, "alpha_project")
    _seed_minimal_builtin_app(repo_root, "beta_project")
    dag_path = tmp_path / "alpha_beta.json"
    _write_alpha_beta_dag(dag_path)
    selected = str(dag_path)
    token = pipeline_lab._multi_app_dag_source_token(selected)
    fake_st = _FakeStreamlit(
        {
            "demo_global_runner_source": pipeline_lab.GLOBAL_DAG_SOURCE_CUSTOM,
            "demo_global_runner_dag_path": selected,
            f"demo_global_runner_dag_id_{token}": "alpha-beta-executable",
            f"demo_global_runner_label_{token}": "Alpha beta executable",
        },
        buttons={"demo_global_runner_save_app_template": True},
        checkboxes={
            f"demo_global_runner_edit_contract_{token}": True,
            f"demo_global_runner_controlled_contract_{token}": True,
        },
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "_repo_root_for_multi_app_dag", lambda: repo_root)
    env = SimpleNamespace(app="alpha_project", target="alpha_project")

    pipeline_lab._render_global_runner_state_panel(env, tmp_path / "lab", "demo")

    template_path = (
        repo_root
        / "src"
        / "agilab"
        / "apps"
        / "builtin"
        / "alpha_project"
        / "dag_templates"
        / "alpha-beta-executable.json"
    )
    assert template_path.is_file()
    payload = json.loads(template_path.read_text(encoding="utf-8"))
    assert payload["execution"] == pipeline_lab.CONTROLLED_CONTRACT_EXECUTION
    state = pipeline_lab.load_runner_state(tmp_path / "lab" / ".agilab" / "runner_state.json")
    assert state["source"]["dag_path"] == (
        "src/agilab/apps/builtin/alpha_project/dag_templates/alpha-beta-executable.json"
    )
    pending_key = pipeline_lab._multi_app_dag_pending_source_key("demo")
    assert fake_st.session_state[pending_key] == {
        "source": pipeline_lab.GLOBAL_DAG_SOURCE_APP_TEMPLATES,
        "dag_path": "src/agilab/apps/builtin/alpha_project/dag_templates/alpha-beta-executable.json",
    }
    assert any(kind == "success" and "Saved executable app workflow template" in message for kind, message in fake_st.messages)

    fake_st._buttons = {}
    pipeline_lab._render_global_runner_state_panel(env, tmp_path / "lab", "demo")

    assert pending_key not in fake_st.session_state
    assert fake_st.session_state["demo_global_runner_source"] == pipeline_lab.GLOBAL_DAG_SOURCE_APP_TEMPLATES
    assert fake_st.session_state["demo_global_runner_app_template"] == (
        "src/agilab/apps/builtin/alpha_project/dag_templates/alpha-beta-executable.json"
    )


def test_global_runner_panel_saves_reloads_and_runs_executable_app_template(monkeypatch, tmp_path):
    repo_root = tmp_path / "repo"
    _seed_minimal_builtin_app(repo_root, "alpha_project")
    _seed_minimal_builtin_app(repo_root, "beta_project")
    dag_path = tmp_path / "alpha_beta.json"
    _write_alpha_beta_dag(dag_path)
    selected = str(dag_path)
    token = pipeline_lab._multi_app_dag_source_token(selected)
    fake_st = _FakeStreamlit(
        {
            "demo_global_runner_source": pipeline_lab.GLOBAL_DAG_SOURCE_CUSTOM,
            "demo_global_runner_dag_path": selected,
            f"demo_global_runner_dag_id_{token}": "alpha-beta-executable",
            f"demo_global_runner_label_{token}": "Alpha beta executable",
        },
        buttons={"demo_global_runner_save_app_template": True},
        checkboxes={
            f"demo_global_runner_edit_contract_{token}": True,
            f"demo_global_runner_controlled_contract_{token}": True,
        },
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "_repo_root_for_multi_app_dag", lambda: repo_root)
    _register_global_runner_fixture_executor(
        monkeypatch,
        unit_id="alpha",
        artifact_id="alpha_metrics",
        artifact_path="alpha/metrics.json",
    )
    env = SimpleNamespace(app="alpha_project", target="alpha_project")
    lab_dir = tmp_path / "lab"

    pipeline_lab._render_global_runner_state_panel(env, lab_dir, "demo")
    fake_st._buttons = {"demo_global_runner_run_next_stage": True}
    fake_st._checkboxes["demo_global_runner_show_graph"] = True
    pipeline_lab._render_global_runner_state_panel(env, lab_dir, "demo")

    template_rel = "src/agilab/apps/builtin/alpha_project/dag_templates/alpha-beta-executable.json"
    state = pipeline_lab.load_runner_state(lab_dir / ".agilab" / "runner_state.json")
    assert state["source"]["dag_path"] == template_rel
    assert state["summary"]["completed_unit_ids"] == ["alpha"]
    assert state["summary"]["runnable_unit_ids"] == ["beta"]
    assert state["summary"]["available_artifact_ids"] == ["alpha_metrics"]
    alpha = next(unit for unit in state["units"] if unit["id"] == "alpha")
    beta = next(unit for unit in state["units"] if unit["id"] == "beta")
    assert alpha["execution_mode"] == "contract_adapter"
    assert alpha["contract_execution"]["summary_metrics"]["stage_completed"] == 1
    assert alpha["execution_contract"] == {"entrypoint": "alpha_project.alpha"}
    assert beta["execution_contract"] == {"entrypoint": "beta_project.beta"}
    workplan_tables = [
        table
        for table in fake_st.dataframes
        if isinstance(table, list) and table and isinstance(table[0], dict) and "Runs with" in table[0]
    ]
    assert any(
        row["Step"] == "alpha" and row["Runs with"] == "alpha_project.alpha"
        for table in workplan_tables
        for row in table
    )
    assert any(
        row["Step"] == "beta" and row["Uses"] == "alpha_metrics from alpha"
        for table in workplan_tables
        for row in table
    )
    assert any(kind == "caption" and "Runs with: alpha_project.alpha" in message for kind, message in fake_st.messages)
    assert any(kind == "success" and "Executed `alpha`" in message for kind, message in fake_st.messages)


def test_global_runner_artifact_handoffs_mark_available_and_missing():
    rows = pipeline_lab._artifact_handoffs_for_display(
        {
            "artifacts": [{"artifact": "ready_metrics", "status": "available"}],
            "units": [
                {
                    "id": "consumer",
                    "app": "downstream_project",
                    "artifact_dependencies": [
                        {
                            "artifact": "ready_metrics",
                            "from": "producer",
                            "from_app": "upstream_project",
                            "source_path": "analysis/ready.json",
                            "handoff": "Use validated metrics.",
                        },
                        {
                            "artifact": "missing_metrics",
                            "from": "producer",
                            "from_app": "upstream_project",
                            "source_path": "analysis/missing.json",
                            "handoff": "Use later metrics.",
                        },
                    ],
                }
            ],
        }
    )

    assert [row["Status"] for row in rows] == ["available", "missing"]
    assert rows[0]["From app"] == "upstream_project"
    assert rows[1]["Used by step"] == "consumer"


def test_global_runner_error_diagnostic_renders_as_code(monkeypatch, tmp_path):
    fake_st = _FakeStreamlit()
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(
        pipeline_lab,
        "_load_or_create_global_runner_state",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(ValueError("bad dag\nline 2")),
    )
    env = SimpleNamespace(app="flight_telemetry_project", target="flight_telemetry_project")

    pipeline_lab._render_global_runner_state_panel(env, tmp_path, "demo")

    assert ("error", "Multi-app plan preview is unavailable.") in fake_st.messages
    assert ("caption", "Full diagnostic") in fake_st.messages
    assert ("code", "bad dag\nline 2") in fake_st.messages


def test_display_lab_tab_empty_pipeline_renders_generator_form(monkeypatch, tmp_path):
    fake_st = _FakeStreamlit({"demo": [0, "", "", "", "", "", 0]})
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")

    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={}, app="flight_telemetry_project")
    deps = _make_lab_deps()

    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)

    assert ("info", "No stages recorded yet. Generate your first stage below.") in fake_st.messages
    assert fake_st.session_state["demo"][0] == 0
    assert fake_st.session_state["demo"][-1] == 0
    assert fake_st.session_state["demo_new_q"] == ""


def test_display_lab_tab_empty_pipeline_still_renders_conceptual_view(
    monkeypatch,
    tmp_path,
):
    fake_st = _FakeStreamlit({"demo": [0, "", "", "", "", "", 0]})
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
    monkeypatch.setattr(
        pipeline_lab,
        "normalize_runtime_path",
        lambda raw: str(raw) if raw else "",
    )
    deps = _make_lab_deps(
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (
            "pipeline_view.dot",
            "digraph { source -> evidence }",
        )
    )
    env = SimpleNamespace(
        active_app=tmp_path / "r_runtime_bridge_project",
        envars={},
        app="r_runtime_bridge_project",
    )

    pipeline_lab.display_lab_tab(
        tmp_path,
        "demo",
        tmp_path / "lab_stages.toml",
        tmp_path / "r_runtime_bridge_project",
        env,
        deps,
    )

    assert "digraph { source -> evidence }" in fake_st.graphviz_sources
    assert ("info", "No stages recorded yet. Generate your first stage below.") in fake_st.messages


def test_display_lab_tab_empty_pipeline_populates_safe_action_templates(monkeypatch, tmp_path):
    fake_st = _FakeStreamlit({"demo": [0, "", "", "", "", "", 0]})
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")

    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={}, app="flight_telemetry_project")
    deps = _make_lab_deps()

    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)

    safe_action_calls = [call for call in fake_st.selectbox_calls if call[0] == "Existing Safe Action"]
    assert safe_action_calls
    options = safe_action_calls[0][1]
    assert pipeline_lab.PINNED_SAFE_ACTION_NEW in options
    assert f"{pipeline_lab.SAFE_ACTION_TEMPLATE_PREFIX}Filter rows" in options
    assert f"{pipeline_lab.SAFE_ACTION_TEMPLATE_PREFIX}Group and aggregate" in options


def test_display_lab_tab_loads_selected_dataframe_without_index_inference(monkeypatch, tmp_path):
    calls: list[tuple[Path, bool | None]] = []
    df_path = tmp_path / "export.csv"
    df_path.write_text("time_label,value\n00:00:01,10\n", encoding="utf-8")
    fake_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 0],
            "demo__run_sequence": [0],
            "df_file": str(df_path),
        },
        multiselects={"demo_run_sequence_widget": [0]},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "code_editor", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
    monkeypatch.setattr(pipeline_lab, "_is_valid_runtime_root", lambda raw: bool(raw))
    monkeypatch.setattr(pipeline_lab, "get_existing_snippets", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(pipeline_lab, "get_custom_buttons", lambda: [])
    monkeypatch.setattr(pipeline_lab, "get_info_bar", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_css_text", lambda: {})
    monkeypatch.setattr(pipeline_lab, "render_dataframe_preview", lambda *_args, **_kwargs: None)

    def _load_df_cached(path: Path, *, with_index: bool = True):
        calls.append((path, with_index))
        return pipeline_lab.pd.DataFrame({"time_label": ["00:00:01"], "value": [10]})

    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={}, app="flight_telemetry_project")
    deps = _make_lab_deps(
        load_all_stages=lambda *_args, **_kwargs: [{"D": "", "Q": "q", "M": "m", "C": "print('a')", "E": ""}],
        load_df_cached=_load_df_cached,
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (None, None),
        render_pipeline_view=lambda *_args, **_kwargs: None,
        inspect_pipeline_run_lock=lambda *_args, **_kwargs: None,
    )

    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)

    assert calls == [(df_path, False)]
    assert list(fake_st.session_state["loaded_df"]["time_label"]) == ["00:00:01"]


def test_display_lab_tab_hides_dataframe_empty_state_for_dag_project(monkeypatch, tmp_path):
    fake_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 0],
            "demo__run_sequence": [0],
            "loaded_df": pipeline_lab.pd.DataFrame({"stale": [1]}),
        },
        multiselects={"demo_run_sequence_widget": [0]},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "code_editor", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
    monkeypatch.setattr(pipeline_lab, "_is_valid_runtime_root", lambda raw: bool(raw))
    monkeypatch.setattr(pipeline_lab, "get_existing_snippets", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(pipeline_lab, "get_custom_buttons", lambda: [])
    monkeypatch.setattr(pipeline_lab, "get_info_bar", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_css_text", lambda: {})

    deps = _make_lab_deps(
        load_all_stages=lambda *_args, **_kwargs: [{"D": "", "Q": "q", "M": "m", "C": "print('a')", "E": ""}],
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (None, None),
        render_pipeline_view=lambda *_args, **_kwargs: None,
        inspect_pipeline_run_lock=lambda *_args, **_kwargs: None,
    )
    env = SimpleNamespace(
        active_app=tmp_path / "multi_app_dag_project",
        envars={},
        app="multi_app_dag_project",
        target="multi_app_dag",
        base_worker_cls="PolarsWorker",
    )

    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "multi_app_dag_project", env, deps)

    rendered_text = "\n".join(message for _kind, message in fake_st.messages)
    assert fake_st.session_state["loaded_df"] is None
    assert "No data loaded yet." not in rendered_text
    assert "Load dataframe" not in rendered_text
    assert "Dataframe:" not in rendered_text
    assert "instead of a dataframe export" in rendered_text


def test_display_lab_tab_recovers_stages_from_toml_when_loader_returns_empty(monkeypatch, tmp_path):
    fake_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 0],
            "demo_run_sequence_widget": [0],
        },
        multiselects={"demo_run_sequence_widget": [0]},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(
        pipeline_lab,
        "code_editor",
        lambda body, **_kwargs: fake_st.messages.append(("code", str(body))),
    )
    monkeypatch.setattr(pipeline_lab, "get_custom_buttons", lambda: [])
    monkeypatch.setattr(pipeline_lab, "get_info_bar", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_css_text", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
    monkeypatch.setattr(pipeline_lab, "_is_valid_runtime_root", lambda raw: bool(raw))
    monkeypatch.setattr(pipeline_lab, "get_existing_snippets", lambda *_args, **_kwargs: {})

    module_path = tmp_path / "flight_telemetry_project"
    module_key = pipeline_lab._module_keys(module_path)[0]
    stages_file = tmp_path / "lab_stages.toml"
    stages_file.write_text(
        f'"{module_key}" = [{{Q = "fallback", M = "demo", C = "print(\\"ok\\")", D = "", E = ""}}]\n',
        encoding="utf-8",
    )

    env = SimpleNamespace(active_app=module_path, envars={}, app="flight_telemetry_project")
    deps = _make_lab_deps(
        load_all_stages=lambda *_args, **_kwargs: [],
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (None, None),
        render_pipeline_view=lambda *_args, **_kwargs: None,
        inspect_pipeline_run_lock=lambda *_args, **_kwargs: None,
    )

    pipeline_lab.display_lab_tab(tmp_path, "demo", stages_file, module_path, env, deps)

    assert fake_st.session_state["demo"][-1] == 1
    assert fake_st.session_state["demo__run_sequence"] == [0]


def test_display_lab_tab_empty_pipeline_warns_when_first_snippet_cannot_be_read(monkeypatch, tmp_path):
    snippet_path = tmp_path / "AGI_run_demo.py"
    snippet_path.write_text("print('snippet')\n", encoding="utf-8")

    fake_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 0],
            "demo_new_stage_source": snippet_path.name,
        },
        selectboxes={"demo_new_stage_source": snippet_path.name},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")

    original_read_text = Path.read_text

    def _patched_read_text(self, *args, **kwargs):
        if self == snippet_path:
            raise OSError("cannot read")
        return original_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", _patched_read_text)

    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={}, app="flight_telemetry_project")
    deps = _make_lab_deps(
        ensure_safe_service_template=lambda *_args, **_kwargs: snippet_path,
    )

    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)

    assert any(
        level == "warning" and "Unable to read snippet" in message
        for level, message in fake_st.messages
    )


def test_display_lab_tab_empty_pipeline_hides_stale_hf_snippet_runtime(monkeypatch, tmp_path):
    stale_runtime = "/app/src/agilab/apps/builtin/flight_telemetry_project"
    snippet_path = tmp_path / "AGI_run_demo.py"
    snippet_path.write_text("print('snippet')\n", encoding="utf-8")

    fake_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 0],
            "demo_new_stage_source": snippet_path.name,
        },
        selectboxes={"demo_new_stage_source": snippet_path.name},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [stale_runtime])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
    monkeypatch.setattr(
        pipeline_lab,
        "_is_valid_runtime_root",
        lambda raw: bool(raw) and not str(raw).startswith("/app/"),
    )
    monkeypatch.setattr(pipeline_lab, "get_existing_snippets", lambda *_args, **_kwargs: {snippet_path.name: snippet_path})

    env = SimpleNamespace(active_app=stale_runtime, envars={}, app="flight_telemetry_project")
    deps = _make_lab_deps()

    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)

    assert fake_st.session_state["demo_first_snippet_venv_ro"] == "Use AGILAB environment"


def test_display_lab_tab_existing_stage_prunes_invalid_runtime_selection(monkeypatch, tmp_path):
    valid_runtime = tmp_path / "flight_telemetry_project"
    valid_runtime.mkdir()
    invalid_runtime = tmp_path / "exported_notebooks" / "lab_stages.ipynb"
    invalid_runtime.parent.mkdir()
    invalid_runtime.write_text("{}", encoding="utf-8")
    fake_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 0],
            "demo__run_sequence": [0],
            "demo__venv_map": {0: str(invalid_runtime)},
            "demo_venv_0": str(invalid_runtime),
            "demo_stage_init_0": True,
        },
        multiselects={"demo_run_sequence_widget": [0]},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "code_editor", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(pipeline_lab, "get_custom_buttons", lambda: [])
    monkeypatch.setattr(pipeline_lab, "get_info_bar", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_css_text", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [valid_runtime, invalid_runtime])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
    monkeypatch.setattr(pipeline_lab, "_is_valid_runtime_root", lambda raw: str(raw) == str(valid_runtime))
    monkeypatch.setattr(pipeline_lab, "get_existing_snippets", lambda *_args, **_kwargs: {})

    env = SimpleNamespace(active_app=valid_runtime, envars={}, app="flight_telemetry_project")
    deps = _make_lab_deps(
        load_all_stages=lambda *_args, **_kwargs: [
            {"D": "", "Q": "q", "M": "m", "C": "print('seed')", "E": str(invalid_runtime)}
        ],
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (None, None),
        render_pipeline_view=lambda *_args, **_kwargs: None,
        inspect_pipeline_run_lock=lambda *_args, **_kwargs: None,
    )

    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", valid_runtime, env, deps)

    assert fake_st.session_state["demo__venv_map"] == {}
    assert fake_st.session_state["demo_venv_0"] == "Use AGILAB environment"


def test_display_lab_tab_empty_pipeline_warns_when_first_snippet_is_empty(monkeypatch, tmp_path):
    snippet_path = tmp_path / "AGI_run_demo.py"
    snippet_path.write_text("", encoding="utf-8")

    fake_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 0],
            "demo_new_stage_source": snippet_path.name,
        },
        buttons={"demo_add_first_snippet_btn": True},
        selectboxes={"demo_new_stage_source": snippet_path.name},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")

    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={}, app="flight_telemetry_project")
    deps = _make_lab_deps(
        ensure_safe_service_template=lambda *_args, **_kwargs: snippet_path,
    )

    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)

    assert ("warning", "Selected snippet is empty.") in fake_st.messages


def test_display_lab_tab_empty_pipeline_warns_when_prompt_missing(monkeypatch, tmp_path):
    fake_st = _FakeStreamlit(
        {"demo": [0, "", "", "", "", "", 0], "demo_new_q": ""},
        buttons={"demo_add_first_stage_btn": True},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")

    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={}, app="flight_telemetry_project")
    deps = _make_lab_deps()

    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)

    assert ("warning", "Enter a prompt before generating code.") in fake_st.messages


def test_display_lab_tab_renders_assistant_engine_next_to_first_prompt(monkeypatch, tmp_path):
    fake_st = _FakeStreamlit({"demo": [0, "", "", "", "", "", 0]})
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")

    calls: list[object] = []
    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={}, app="flight_telemetry_project")
    deps = _make_lab_deps(
        configure_assistant_engine=lambda _env, *, container=None: calls.append(container),
    )

    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)

    assert calls == [fake_st]
    assert "Ask code generator:" in fake_st.text_area_labels


def test_display_lab_tab_empty_pipeline_generates_first_stage_with_runtime(monkeypatch, tmp_path):
    runtime_root = tmp_path / "runtime_a"
    (runtime_root / ".venv").mkdir(parents=True)
    saved: dict[str, object] = {}

    fake_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 0],
            "demo_new_q": "build topology",
        },
        buttons={"demo_add_first_stage_btn": True},
        selectboxes={"demo_new_venv": str(runtime_root)},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [runtime_root])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
    monkeypatch.setattr(pipeline_lab, "_is_valid_runtime_root", lambda raw: str(raw) == str(runtime_root))

    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={"OPENAI_MODEL": "demo"}, app="flight_telemetry_project")

    def _save_stage(_module_path, answer, _current_stage, _nstages, _stages_file, **kwargs):
        saved.update(
            answer=answer,
            venv_map=kwargs.get("venv_map"),
            engine_map=kwargs.get("engine_map"),
            extra_fields=kwargs.get("extra_fields"),
        )

    deps = _make_lab_deps(
        save_stage=_save_stage,
        bump_history_revision=lambda: saved.setdefault("bumped", True),
    )

    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)

    assert saved["venv_map"] == {0: str(runtime_root)}
    assert saved["engine_map"] == {0: "agi.run"}
    extra_fields = saved["extra_fields"]
    assert extra_fields[pipeline_lab.STAGE_GENERATION_MODE_FIELD] == pipeline_lab.GENERATION_MODE_SAFE_ACTIONS
    assert extra_fields[pipeline_lab.STAGE_ACTION_CONTRACT_FIELD] is None
    assert extra_fields[pipeline_lab.STAGE_ACTION_CONTRACT_SHA256_FIELD] == ""
    assert extra_fields[pipeline_lab.STAGE_SAFE_ACTION_PINNED_FIELD] is False
    assert extra_fields[pipeline_lab.STAGE_DATAFRAME_SCHEMA_SHA256_FIELD]
    assert saved["bumped"] is True
    assert ("rerun", "called") in fake_st.messages


def test_display_lab_tab_empty_pipeline_warns_when_generated_stage_has_no_code(monkeypatch, tmp_path):
    fake_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 0],
            "demo_new_q": "build topology",
        },
        buttons={"demo_add_first_stage_btn": True},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")

    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={}, app="flight_telemetry_project")
    deps = _make_lab_deps(
        ask_gpt=lambda *_args, **_kwargs: ["", "question", "model", "", "No runnable code."],
    )

    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)

    assert ("warning", "No runnable code.") in fake_st.messages


def test_display_lab_tab_existing_stage_defaults_to_runpy_without_runtime(monkeypatch, tmp_path):
    fake_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 0],
            "demo__run_sequence": [0],
        },
        multiselects={"demo_run_sequence_widget": [0]},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "code_editor", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(pipeline_lab, "get_custom_buttons", lambda: [])
    monkeypatch.setattr(pipeline_lab, "get_info_bar", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_css_text", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
    monkeypatch.setattr(pipeline_lab, "_is_valid_runtime_root", lambda raw: bool(raw))
    monkeypatch.setattr(pipeline_lab, "get_existing_snippets", lambda *_args, **_kwargs: {})

    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={}, app="flight_telemetry_project")
    deps = _make_lab_deps(
        load_all_stages=lambda *_args, **_kwargs: [
            {"D": "", "Q": "alpha", "M": "m", "C": "print('a')", "E": "", "R": ""}
        ],
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (None, None),
        render_pipeline_view=lambda *_args, **_kwargs: None,
        inspect_pipeline_run_lock=lambda *_args, **_kwargs: None,
    )

    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)

    assert fake_st.session_state["demo__engine_map"][0] == "runpy"


def test_display_lab_tab_empty_pipeline_imports_first_snippet(monkeypatch, tmp_path):
    snippet_path = tmp_path / "AGI_run_demo.py"
    snippet_path.write_text("print('snippet')\n", encoding="utf-8")
    saved: dict[str, object] = {}

    fake_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 0],
            "demo_new_stage_source": snippet_path.name,
        },
        buttons={"demo_add_first_snippet_btn": True},
        selectboxes={"demo_new_stage_source": snippet_path.name},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
    monkeypatch.setattr(
        pipeline_lab,
        "_normalize_imported_orchestrate_snippet",
        lambda code, default_runtime="": ("normalized", "agi.run", default_runtime),
    )

    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={}, app="flight_telemetry_project")
    deps = _make_lab_deps(
        ensure_safe_service_template=lambda *_args, **_kwargs: snippet_path,
        save_stage=lambda module_path, answer, current_stage, nstages, stages_file, venv_map=None, engine_map=None, extra_fields=None: saved.update(
            answer=answer,
            venv_map=venv_map,
            engine_map=engine_map,
            extra_fields=extra_fields,
        ),
        bump_history_revision=lambda: saved.setdefault("bumped", True),
    )

    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)

    assert saved["engine_map"] == {0: "agi.run"}
    assert saved["extra_fields"][pipeline_lab.ORCHESTRATE_LOCKED_STAGE_KEY] is True
    assert saved["extra_fields"][pipeline_lab.ORCHESTRATE_LOCKED_SOURCE_KEY] == str(snippet_path)
    assert fake_st.session_state["demo__details"][0] == f"Imported from {snippet_path}"


def test_display_lab_tab_empty_pipeline_clears_stale_sequence_preferences(monkeypatch, tmp_path):
    persisted = []
    fake_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 0],
            "demo__run_sequence": [1, 2],
        }
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
    monkeypatch.setattr(
        pipeline_lab,
        "_persist_sequence_preferences",
        lambda _module_path, _stages_file, seq: persisted.append(list(seq)),
    )

    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={}, app="flight_telemetry_project")
    deps = _make_lab_deps()

    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)

    assert fake_st.session_state["demo__run_sequence"] == []
    assert persisted == [[]]


def test_display_lab_tab_existing_stages_updates_sequence_and_runtime_selection(monkeypatch, tmp_path):
    persisted_sequences = []
    render_calls = []
    runtime_root = tmp_path / "runtime_a"
    (runtime_root / ".venv").mkdir(parents=True)
    fake_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 0],
            "demo_total_stages": 1,
            "demo__run_sequence": [0],
            "demo__venv_map": {0: ""},
            "demo_run_sequence_widget": [1],
        },
        multiselects={"demo_run_sequence_widget": [1]},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "code_editor", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(pipeline_lab, "get_custom_buttons", lambda: [])
    monkeypatch.setattr(pipeline_lab, "get_info_bar", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_css_text", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [runtime_root])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
    monkeypatch.setattr(pipeline_lab, "_is_valid_runtime_root", lambda raw: bool(raw))
    monkeypatch.setattr(
        pipeline_lab,
        "_persist_sequence_preferences",
        lambda _module_path, _stages_file, seq: persisted_sequences.append(list(seq)),
    )
    monkeypatch.setattr(pipeline_lab, "get_existing_snippets", lambda *_args, **_kwargs: {})

    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={}, app="flight_telemetry_project")
    deps = _make_lab_deps(
        load_all_stages=lambda *_args, **_kwargs: [
            {"D": "", "Q": "alpha", "M": "m", "C": "print('a')", "E": ""},
            {"D": "", "Q": "beta", "M": "m", "C": "print('b')", "E": str(runtime_root)},
        ],
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (None, None),
        render_pipeline_view=lambda *args, **kwargs: render_calls.append((args, kwargs)),
        inspect_pipeline_run_lock=lambda *_args, **_kwargs: None,
    )

    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)

    assert fake_st.session_state["demo__run_sequence"] == [1]
    assert fake_st.session_state["demo__venv_map"][1] == str(runtime_root)
    assert persisted_sequences[0] == [0, 1]
    assert persisted_sequences[-1] == [1]
    assert render_calls


def test_display_lab_tab_existing_stages_drops_stale_hf_runtime_selection(monkeypatch, tmp_path):
    stale_runtime = "/app/src/agilab/apps/builtin/flight_telemetry_project"
    fake_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 0],
            "demo__run_sequence": [0],
            "demo__venv_map": {0: stale_runtime},
            "demo_venv_0": stale_runtime,
        },
        multiselects={"demo_run_sequence_widget": [0]},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "code_editor", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(pipeline_lab, "get_custom_buttons", lambda: [])
    monkeypatch.setattr(pipeline_lab, "get_info_bar", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_css_text", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [stale_runtime])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
    monkeypatch.setattr(
        pipeline_lab,
        "_is_valid_runtime_root",
        lambda raw: bool(raw) and not str(raw).startswith("/app/"),
    )
    monkeypatch.setattr(pipeline_lab, "get_existing_snippets", lambda *_args, **_kwargs: {})

    env = SimpleNamespace(active_app=stale_runtime, envars={}, app="flight_telemetry_project")
    deps = _make_lab_deps(
        load_all_stages=lambda *_args, **_kwargs: [
            {"D": "", "Q": "alpha", "M": "m", "C": "print('a')", "E": stale_runtime, "R": "agi.run"},
        ],
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (None, None),
        render_pipeline_view=lambda *_args, **_kwargs: None,
        inspect_pipeline_run_lock=lambda *_args, **_kwargs: None,
    )

    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)

    assert fake_st.session_state["demo__venv_map"] == {}
    assert fake_st.session_state["demo_venv_0"] == "Use AGILAB environment"


def test_display_lab_tab_renders_from_page_state_visible_stages(monkeypatch, tmp_path):
    render_calls = []
    fake_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 0],
            "demo__run_sequence": [0, 1],
        }
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "code_editor", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(pipeline_lab, "get_custom_buttons", lambda: [])
    monkeypatch.setattr(pipeline_lab, "get_info_bar", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_css_text", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
    monkeypatch.setattr(pipeline_lab, "_is_valid_runtime_root", lambda raw: bool(raw))
    monkeypatch.setattr(pipeline_lab, "get_existing_snippets", lambda *_args, **_kwargs: {})

    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={}, app="flight_telemetry_project")
    deps = _make_lab_deps(
        load_all_stages=lambda *_args, **_kwargs: [
            {"D": "", "Q": "", "M": "", "C": "", "E": ""},
            {"D": "", "Q": "visible", "M": "m", "C": "print('visible')", "E": ""},
        ],
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (None, None),
        render_pipeline_view=lambda *args, **kwargs: render_calls.append((args, kwargs)),
        inspect_pipeline_run_lock=lambda *_args, **_kwargs: None,
    )

    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)

    rendered_stages = render_calls[-1][0][0]
    assert [stage["Q"] for stage in rendered_stages] == ["visible"]
    assert fake_st.session_state["demo__run_sequence"] == [1]
    assert fake_st.session_state["demo_run_sequence_widget"] == [1]
    assert 1 in fake_st.session_state["demo__engine_map"]
    assert 0 not in fake_st.session_state["demo__engine_map"]


def test_display_lab_tab_existing_stages_warns_for_empty_add_snippet(monkeypatch, tmp_path):
    snippet_path = tmp_path / "AGI_run_empty.py"
    snippet_path.write_text("", encoding="utf-8")
    fake_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 0],
            "demo_new_stage_source": snippet_path.name,
            "demo__run_sequence": [0],
        },
        buttons={"demo_add_stage_snippet_btn": True},
        selectboxes={"demo_new_stage_source": snippet_path.name},
        multiselects={"demo_run_sequence_widget": [0]},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "code_editor", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(pipeline_lab, "get_custom_buttons", lambda: [])
    monkeypatch.setattr(pipeline_lab, "get_info_bar", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_css_text", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
    monkeypatch.setattr(pipeline_lab, "_is_valid_runtime_root", lambda raw: bool(raw))
    monkeypatch.setattr(pipeline_lab, "get_existing_snippets", lambda *_args, **_kwargs: {snippet_path.name: snippet_path})

    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={}, app="flight_telemetry_project")
    deps = _make_lab_deps(
        load_all_stages=lambda *_args, **_kwargs: [
            {"D": "", "Q": "alpha", "M": "m", "C": "print('a')", "E": ""}
        ],
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (None, None),
        render_pipeline_view=lambda *_args, **_kwargs: None,
        inspect_pipeline_run_lock=lambda *_args, **_kwargs: None,
    )

    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)

    assert ("warning", "Selected snippet is empty.") in fake_st.messages


def test_display_lab_tab_locked_stage_run_and_remove_confirm(monkeypatch, tmp_path):
    run_calls = []
    remove_calls = []
    fake_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 0],
            "demo__run_sequence": [0],
            "demo_confirm_delete_0": True,
        },
        buttons={
            "demo_run_locked_0": True,
            "demo_delete_confirm_0": True,
        },
        multiselects={"demo_run_sequence_widget": [0]},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
    monkeypatch.setattr(pipeline_lab, "_is_valid_runtime_root", lambda raw: bool(raw))
    monkeypatch.setattr(pipeline_lab, "get_existing_snippets", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(pipeline_lab, "get_custom_buttons", lambda: [])
    monkeypatch.setattr(pipeline_lab, "get_info_bar", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_css_text", lambda: {})

    entry = {
        "D": "",
        "Q": "locked",
        "M": "m",
        "C": "print('locked')",
        pipeline_lab.ORCHESTRATE_LOCKED_STAGE_KEY: True,
        pipeline_lab.ORCHESTRATE_LOCKED_SOURCE_KEY: str(tmp_path / "AGI_run_demo.py"),
    }
    deps = _make_lab_deps(
        load_all_stages=lambda *_args, **_kwargs: [entry],
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (None, None),
        render_pipeline_view=lambda *_args, **_kwargs: None,
        inspect_pipeline_run_lock=lambda *_args, **_kwargs: None,
        run_locked_stage=lambda *args, **kwargs: run_calls.append((args, kwargs)),
        capture_pipeline_snapshot=lambda *_args, **_kwargs: {"stages": 1},
        remove_stage=lambda *args, **kwargs: remove_calls.append((args, kwargs)),
    )
    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={}, app="flight_telemetry_project")

    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)

    assert run_calls
    assert remove_calls
    snapshot = fake_st.session_state["demo__undo_delete_snapshot"]
    assert snapshot["label"] == "remove stage 1"
    assert "timestamp" in snapshot


def test_display_lab_tab_nonlocked_save_persists_editor_changes(monkeypatch, tmp_path):
    saved = []
    forced = []
    reruns = []
    fake_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 0],
            "demo__run_sequence": [0],
        },
        buttons={"demo_save_0": True},
        multiselects={"demo_run_sequence_widget": [0]},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
    monkeypatch.setattr(pipeline_lab, "_is_valid_runtime_root", lambda raw: bool(raw))
    monkeypatch.setattr(pipeline_lab, "get_existing_snippets", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(pipeline_lab, "get_custom_buttons", lambda: [])
    monkeypatch.setattr(pipeline_lab, "get_info_bar", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_css_text", lambda: {})
    monkeypatch.setattr(
        pipeline_lab,
        "code_editor",
        lambda *_args, **_kwargs: {"text": "print('edited')", "type": None},
    )

    entry = {"D": "desc", "Q": "question", "M": "model", "C": "print('old')", "E": ""}
    deps = _make_lab_deps(
        load_all_stages=lambda *_args, **_kwargs: [entry],
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (None, None),
        render_pipeline_view=lambda *_args, **_kwargs: None,
        inspect_pipeline_run_lock=lambda *_args, **_kwargs: None,
        save_stage=lambda *args, **kwargs: saved.append((args, kwargs)),
        force_persist_stage=lambda *args, **kwargs: forced.append((args, kwargs)),
        rerun_fragment_or_app=lambda: reruns.append("fragment"),
    )
    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={}, app="flight_telemetry_project")

    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)

    assert saved
    assert forced
    assert reruns == ["fragment"]
    assert fake_st.session_state["demo_pending_c_0"] == "print('edited')"


def test_display_lab_tab_revert_restores_previous_snapshot(monkeypatch, tmp_path):
    saved = []
    reruns = []
    fake_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 0],
            "demo__run_sequence": [0],
            "demo_stage_init_0": True,
            "demo_q_stage_0": "latest question",
            "demo_code_stage_0": "print('latest')",
            "demo_undo_0": [("initial question", "print('initial')"), ("latest question", "print('latest')")],
        },
        buttons={"demo_revert_0": True},
        multiselects={"demo_run_sequence_widget": [0]},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
    monkeypatch.setattr(pipeline_lab, "_is_valid_runtime_root", lambda raw: bool(raw))
    monkeypatch.setattr(pipeline_lab, "get_existing_snippets", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(pipeline_lab, "get_custom_buttons", lambda: [])
    monkeypatch.setattr(pipeline_lab, "get_info_bar", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_css_text", lambda: {})
    monkeypatch.setattr(pipeline_lab, "code_editor", lambda *_args, **_kwargs: None)

    entry = {"D": "desc", "Q": "initial question", "M": "model", "C": "print('initial')", "E": ""}
    deps = _make_lab_deps(
        load_all_stages=lambda *_args, **_kwargs: [entry],
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (None, None),
        render_pipeline_view=lambda *_args, **_kwargs: None,
        inspect_pipeline_run_lock=lambda *_args, **_kwargs: None,
        save_stage=lambda *args, **kwargs: saved.append((args, kwargs)),
        rerun_fragment_or_app=lambda: reruns.append("fragment"),
    )
    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={}, app="flight_telemetry_project")

    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)

    assert saved
    args, kwargs = saved[-1]
    assert args[1][1] == "initial question"
    assert args[1][3] == "print('initial')"
    assert fake_st.session_state["demo_pending_q_0"] == "initial question"
    assert fake_st.session_state["demo_pending_c_0"] == "print('initial')"
    assert fake_st.session_state["demo_editor_rev_0"] == 1
    assert reruns == ["fragment"]


def test_hydrate_pipeline_page_run_state_recovers_reload_from_lock_log(tmp_path):
    log_file = tmp_path / "pipeline_20260706_120000_000001.log"
    log_file.write_text(
        "Run workflow started... logs will be saved to pipeline.log\n"
        "Running stage 1...\n"
        "Running stage 2...\n",
        encoding="utf-8",
    )
    session_state: dict[str, Any] = {}
    lock_state = {
        "is_stale": False,
        "owner_text": "pid 123",
        "payload": {"log_file_path": str(log_file)},
    }

    result = pipeline_lab._hydrate_pipeline_page_run_state_from_disk(
        "demo",
        SimpleNamespace(runenv=tmp_path, app="demo_project", target="demo_project"),
        session_state,
        lambda _env: lock_state,
    )

    assert result["status"] == "running"
    assert result["loaded_lines"] == 3
    assert result["log_file"] == str(log_file)
    assert session_state["demo__last_run_status"] == "running"
    assert session_state["demo__last_run_log_file"] == str(log_file)
    assert session_state["demo__run_logs"][-1] == "Running stage 2..."
    assert "Reconnected" in session_state["demo__run_state_hydrated_notice"]


def test_hydrate_pipeline_page_run_state_respects_cleared_page_logs(tmp_path):
    log_file = tmp_path / "pipeline_20260706_120000_000001.log"
    log_file.write_text("Running stage 1...\n", encoding="utf-8")
    session_state: dict[str, Any] = {"demo__run_logs": []}

    result = pipeline_lab._hydrate_pipeline_page_run_state_from_disk(
        "demo",
        SimpleNamespace(runenv=tmp_path, app="demo_project", target="demo_project"),
        session_state,
        lambda _env: None,
    )

    assert result["loaded_lines"] == 0
    assert session_state["demo__run_logs"] == []
    assert session_state["demo__last_run_log_file"] == str(log_file)


def test_display_lab_tab_run_pipeline_and_delete_all(monkeypatch, tmp_path):
    run_calls = []
    remove_calls = []
    bumped = []
    pushed_logs = []
    finish_calls = []
    fake_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 2],
            "demo__run_sequence": [0, 1],
            "demo_confirm_delete_all": True,
            "demo__details": {0: "a", 1: "b"},
            "demo__venv_map": {0: "runtime-a"},
        },
        buttons={"demo_run_all": True, "demo_delete_all_confirm": True},
        multiselects={"demo_run_sequence_widget": [0, 1]},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
    monkeypatch.setattr(pipeline_lab, "_is_valid_runtime_root", lambda raw: bool(raw))
    monkeypatch.setattr(pipeline_lab, "get_existing_snippets", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(pipeline_lab, "get_custom_buttons", lambda: [])
    monkeypatch.setattr(pipeline_lab, "get_info_bar", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_css_text", lambda: {})
    monkeypatch.setattr(pipeline_lab, "code_editor", lambda *_args, **_kwargs: None)

    def _finish_pipeline_run_command(*, session_state, index_page, succeeded, message=None):
        finish_calls.append((index_page, succeeded, message))
        session_state[f"{index_page}__last_run_status"] = "complete" if succeeded else "failed"
        return pipeline_lab._pipeline_page_state_module.PipelineCommandResult(
            status=(
                pipeline_lab._pipeline_page_state_module.PipelineCommandStatus.SUCCESS
                if succeeded
                else pipeline_lab._pipeline_page_state_module.PipelineCommandStatus.FAILED
            ),
            message=message or "finished",
        )

    monkeypatch.setattr(pipeline_lab, "finish_pipeline_run_command", _finish_pipeline_run_command)

    deps = _make_lab_deps(
        load_all_stages=lambda *_args, **_kwargs: [
            {"D": "", "Q": "alpha", "M": "m1", "C": "print('a')", "E": ""},
            {"D": "", "Q": "beta", "M": "m2", "C": "print('b')", "E": ""},
        ],
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (None, None),
        render_pipeline_view=lambda *_args, **_kwargs: None,
        inspect_pipeline_run_lock=lambda *_args, **_kwargs: None,
        prepare_run_log_file=lambda *_args, **_kwargs: (tmp_path / "pipeline.log", None),
        push_run_log=lambda *_args, **kwargs: pushed_logs.append(kwargs.get("message") if "message" in kwargs else _args[1]),
        get_run_placeholder=lambda *_args, **_kwargs: None,
        run_all_stages=lambda *args, **kwargs: run_calls.append((args, kwargs)) or SimpleNamespace(status="completed"),
        capture_pipeline_snapshot=lambda *_args, **_kwargs: {"stages": ["alpha", "beta"]},
        remove_stage=lambda *args, **kwargs: remove_calls.append((args, kwargs)),
        bump_history_revision=lambda: bumped.append(True),
    )
    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={}, app="flight_telemetry_project")

    stages_file = tmp_path / "lab_stages.toml"
    module_path = tmp_path / "flight_telemetry_project"
    pipeline_lab.display_lab_tab(tmp_path, "demo", stages_file, module_path, env, deps)

    assert run_calls
    assert run_calls[-1][1]["force_lock_clear"] is False
    assert finish_calls == [("demo", True, "Workflow run finished. Inspect Run logs.")]
    assert remove_calls
    assert [call[0][1] for call in remove_calls] == ["1", "0"]
    assert fake_st.session_state["demo"] == [0, "", "", "", "", "", 0]
    assert fake_st.session_state["demo__run_sequence"] == []
    assert fake_st.session_state["demo__details"] == {}
    assert fake_st.session_state["demo__venv_map"] == {}
    assert fake_st.session_state["lab_selected_venv"] == ""
    assert fake_st.session_state["demo__undo_delete_snapshot"]["label"] == "delete pipeline"
    assert bumped
    assert any("Run workflow started" in str(message) for message in pushed_logs)
    assert fake_st.messages.count(("rerun", "called")) >= 2


@pytest.mark.parametrize("failure_type", [RuntimeError, KeyboardInterrupt])
def test_display_lab_tab_run_pipeline_records_failure(monkeypatch, tmp_path, failure_type):
    finish_calls = []
    history_calls = []
    fake_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 1],
            "demo__run_sequence": [0],
        },
        buttons={"demo_run_all": True},
        multiselects={"demo_run_sequence_widget": [0]},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
    monkeypatch.setattr(pipeline_lab, "_is_valid_runtime_root", lambda raw: bool(raw))
    monkeypatch.setattr(pipeline_lab, "get_existing_snippets", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(pipeline_lab, "get_custom_buttons", lambda: [])
    monkeypatch.setattr(pipeline_lab, "get_info_bar", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_css_text", lambda: {})
    monkeypatch.setattr(pipeline_lab, "code_editor", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        pipeline_lab,
        "record_action_history",
        lambda *args, **kwargs: history_calls.append((args, kwargs)),
    )

    def _finish_pipeline_run_command(*, session_state, index_page, succeeded, message=None):
        finish_calls.append((index_page, succeeded, message))
        return pipeline_lab._pipeline_page_state_module.PipelineCommandResult(
            status=pipeline_lab._pipeline_page_state_module.PipelineCommandStatus.FAILED,
            message="Workflow run failed. Inspect Run logs.",
        )

    monkeypatch.setattr(pipeline_lab, "finish_pipeline_run_command", _finish_pipeline_run_command)

    deps = _make_lab_deps(
        load_all_stages=lambda *_args, **_kwargs: [
            {"D": "", "Q": "alpha", "M": "m1", "C": "print('a')", "E": ""}
        ],
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (None, None),
        render_pipeline_view=lambda *_args, **_kwargs: None,
        inspect_pipeline_run_lock=lambda *_args, **_kwargs: None,
        prepare_run_log_file=lambda *_args, **_kwargs: (tmp_path / "pipeline.log", None),
        get_run_placeholder=lambda *_args, **_kwargs: None,
        run_all_stages=lambda *_args, **_kwargs: (_ for _ in ()).throw(failure_type("run boom")),
    )
    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={}, app="flight_telemetry_project")

    with pytest.raises(failure_type, match="run boom"):
        pipeline_lab.display_lab_tab(
            tmp_path,
            "demo",
            tmp_path / "lab_stages.toml",
            tmp_path / "flight_telemetry_project",
            env,
            deps,
        )

    assert finish_calls == [("demo", False, None)]
    assert history_calls[-1][1]["title"] == "Workflow run failed"
    assert ("error", "Workflow run failed. Inspect Run logs.") in fake_st.messages


def test_display_lab_tab_warns_when_pipeline_start_is_blocked(monkeypatch, tmp_path):
    fake_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 1],
            "demo__run_sequence": [0],
        },
        buttons={"demo_run_all": True},
        multiselects={"demo_run_sequence_widget": [0]},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
    monkeypatch.setattr(pipeline_lab, "_is_valid_runtime_root", lambda raw: bool(raw))
    monkeypatch.setattr(pipeline_lab, "get_existing_snippets", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(pipeline_lab, "get_custom_buttons", lambda: [])
    monkeypatch.setattr(pipeline_lab, "get_info_bar", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_css_text", lambda: {})
    monkeypatch.setattr(pipeline_lab, "code_editor", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        pipeline_lab,
        "start_pipeline_run_command",
        lambda **_kwargs: pipeline_lab._pipeline_page_state_module.PipelineCommandResult(
            status=pipeline_lab._pipeline_page_state_module.PipelineCommandStatus.FAILED,
            message="Workflow is already running.",
        ),
    )
    deps = _make_lab_deps(
        load_all_stages=lambda *_args, **_kwargs: [
            {"D": "", "Q": "alpha", "M": "m1", "C": "print('a')", "E": ""}
        ],
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (None, None),
        render_pipeline_view=lambda *_args, **_kwargs: None,
        inspect_pipeline_run_lock=lambda *_args, **_kwargs: None,
        run_all_stages=lambda *_args, **_kwargs: pytest.fail("blocked start must not run stages"),
    )
    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={}, app="flight_telemetry_project")

    pipeline_lab.display_lab_tab(
        tmp_path,
        "demo",
        tmp_path / "lab_stages.toml",
        tmp_path / "flight_telemetry_project",
        env,
        deps,
    )

    assert ("warning", "Workflow is already running.") in fake_st.messages
    assert ("rerun", "called") not in fake_st.messages


def test_display_lab_tab_refuses_run_when_page_state_detects_legacy_snippet(monkeypatch, tmp_path):
    run_calls = []
    legacy_code = (
        "from agi_cluster.agi_distributor import AGI\n"
        "async def main(app_env):\n"
        "    await AGI.run(app_env, mode=0)\n"
    )
    fake_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 1],
            "demo__run_sequence": [0],
        },
        buttons={"demo_run_all": True},
        multiselects={"demo_run_sequence_widget": [0]},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(
        pipeline_lab,
        "code_editor",
        lambda body, **_kwargs: fake_st.messages.append(("code", str(body))),
    )
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
    monkeypatch.setattr(pipeline_lab, "_is_valid_runtime_root", lambda raw: bool(raw))
    monkeypatch.setattr(pipeline_lab, "get_existing_snippets", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(pipeline_lab, "get_custom_buttons", lambda: [])
    monkeypatch.setattr(pipeline_lab, "get_info_bar", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_css_text", lambda: {})

    deps = _make_lab_deps(
        load_all_stages=lambda *_args, **_kwargs: [
            {"D": "", "Q": "legacy run", "M": "m", "C": legacy_code, "E": "", "R": "agi.run"}
        ],
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (None, None),
        render_pipeline_view=lambda *_args, **_kwargs: None,
        inspect_pipeline_run_lock=lambda *_args, **_kwargs: None,
        run_all_stages=lambda *args, **kwargs: run_calls.append((args, kwargs)),
    )
    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={}, app="flight_telemetry_project")

    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)

    assert run_calls == []
    assert any(
        kind == "warning" and "stale AGI.run snippets" in message
        for kind, message in fake_st.messages
    )


@pytest.mark.parametrize("generation_mode", [pipeline_lab.GENERATION_MODE_SAFE_ACTIONS, pipeline_lab.GENERATION_MODE_PYTHON_SNIPPET])
def test_display_lab_tab_existing_stages_generates_new_stage(monkeypatch, tmp_path, generation_mode):
    saved = []
    autofix_calls = []
    runtime_root = tmp_path / "runtime_b"
    (runtime_root / ".venv").mkdir(parents=True)
    fake_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 0],
            "demo__run_sequence": [0],
            "demo_new_q": "new generated stage",
        },
        buttons={"demo_add_stage_btn": True},
        selectboxes={"demo_new_venv": str(runtime_root),
                     "demo_new_generation_mode": pipeline_lab.GENERATION_MODE_LABELS[generation_mode]},
        multiselects={"demo_run_sequence_widget": [0]},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "code_editor", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [runtime_root])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
    monkeypatch.setattr(pipeline_lab, "_is_valid_runtime_root", lambda raw: bool(raw))
    monkeypatch.setattr(pipeline_lab, "get_existing_snippets", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(pipeline_lab, "get_custom_buttons", lambda: [])
    monkeypatch.setattr(pipeline_lab, "get_info_bar", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_css_text", lambda: {})

    deps = _make_lab_deps(
        load_all_stages=lambda *_args, **_kwargs: [
            {"D": "", "Q": "alpha", "M": "m", "C": "print('a')", "E": ""}
        ],
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (None, None),
        render_pipeline_view=lambda *_args, **_kwargs: None,
        inspect_pipeline_run_lock=lambda *_args, **_kwargs: None,
        ask_gpt=lambda *_args, **_kwargs: ["", "new generated stage", "model", "print('new')", "detail"],
        maybe_autofix_generated_code=lambda **kwargs: autofix_calls.append(kwargs) or ("print('fixed')", "fixed-model", "fixed-detail"),
        save_stage=lambda *args, **kwargs: saved.append((args, kwargs)),
    )
    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={}, app="flight_telemetry_project")

    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)

    assert saved
    args, kwargs = saved[-1]
    assert args[2] == 1
    assert kwargs["venv_map"][1] == str(runtime_root)
    assert kwargs["engine_map"][1] == "agi.run"
    assert kwargs["extra_fields"][pipeline_lab.STAGE_GENERATION_MODE_FIELD] == generation_mode
    if generation_mode == pipeline_lab.GENERATION_MODE_PYTHON_SNIPPET:
        assert len(autofix_calls) == 1
        assert autofix_calls[0]["merged_code"] == "# detail\nprint('new')"
        assert args[1][2:5] == ["fixed-model", "print('fixed')", "fixed-detail"]
    else:
        assert autofix_calls == []
        assert args[1][3] == "print('new')"
    assert ("rerun", "called") in fake_st.messages


def test_display_lab_tab_existing_stages_warns_when_safe_action_generation_has_no_code(monkeypatch, tmp_path):
    fake_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 0],
            "demo__run_sequence": [0],
            "demo_new_q": "new generated stage",
        },
        buttons={"demo_add_stage_btn": True},
        multiselects={"demo_run_sequence_widget": [0]},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "code_editor", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
    monkeypatch.setattr(pipeline_lab, "_is_valid_runtime_root", lambda raw: bool(raw))
    monkeypatch.setattr(pipeline_lab, "get_existing_snippets", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(pipeline_lab, "get_custom_buttons", lambda: [])
    monkeypatch.setattr(pipeline_lab, "get_info_bar", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_css_text", lambda: {})

    deps = _make_lab_deps(
        load_all_stages=lambda *_args, **_kwargs: [
            {"D": "", "Q": "alpha", "M": "m", "C": "print('a')", "E": ""}
        ],
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (None, None),
        render_pipeline_view=lambda *_args, **_kwargs: None,
        inspect_pipeline_run_lock=lambda *_args, **_kwargs: None,
        ask_gpt=lambda *_args, **_kwargs: ["", "new generated stage", "model", "", ""],
    )
    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={}, app="flight_telemetry_project")

    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)

    assert ("warning", "The assistant did not return runnable stage code.") in fake_st.messages


def test_display_lab_tab_lists_saved_safe_actions_after_safe_mode(monkeypatch, tmp_path):
    safe_stage = _safe_action_stage(pinned=False)
    raw_stage = {
        "D": "",
        "Q": "raw python",
        "M": "model",
        "C": "print('raw')",
        "E": "",
        pipeline_lab.STAGE_GENERATION_MODE_FIELD: pipeline_lab.GENERATION_MODE_PYTHON_SNIPPET,
        pipeline_lab.STAGE_ACTION_CONTRACT_FIELD: safe_stage[pipeline_lab.STAGE_ACTION_CONTRACT_FIELD],
        pipeline_lab.STAGE_SAFE_ACTION_PINNED_FIELD: True,
    }
    fake_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 0],
            "demo__run_sequence": [0, 1],
        },
        multiselects={"demo_run_sequence_widget": [0, 1]},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "code_editor", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
    monkeypatch.setattr(pipeline_lab, "_is_valid_runtime_root", lambda raw: bool(raw))
    monkeypatch.setattr(pipeline_lab, "get_existing_snippets", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(pipeline_lab, "get_custom_buttons", lambda: [])
    monkeypatch.setattr(pipeline_lab, "get_info_bar", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_css_text", lambda: {})

    deps = _make_lab_deps(
        load_all_stages=lambda *_args, **_kwargs: [safe_stage, raw_stage],
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (None, None),
        render_pipeline_view=lambda *_args, **_kwargs: None,
        inspect_pipeline_run_lock=lambda *_args, **_kwargs: None,
    )
    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={}, app="flight_telemetry_project")

    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)

    safe_action_calls = [call for call in fake_st.selectbox_calls if call[0] == "Existing Safe Action"]
    assert safe_action_calls
    options = safe_action_calls[0][1]
    assert options[0] == pipeline_lab.PINNED_SAFE_ACTION_NEW
    assert _safe_action_option_label(safe_stage) in options
    assert all("raw python" not in str(option) for option in options)


def test_display_lab_tab_selected_safe_action_populates_existing_code_editor(monkeypatch, tmp_path):
    safe_stage = _safe_action_stage(pinned=True, question="keep Paris rows")
    editable_stage = {
        "D": "",
        "Q": "old prompt",
        "M": "model",
        "C": "print('old')",
        "E": "",
        pipeline_lab.STAGE_GENERATION_MODE_FIELD: pipeline_lab.GENERATION_MODE_SAFE_ACTIONS,
        pipeline_lab.STAGE_ACTION_CONTRACT_FIELD: None,
        pipeline_lab.STAGE_SAFE_ACTION_PINNED_FIELD: False,
    }
    selected_label = _safe_action_option_label(safe_stage, stage_index=1)
    editor_bodies = []
    fake_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 0],
            "demo__run_sequence": [0, 1],
        },
        selectboxes={"demo_safe_action_choice_0": selected_label},
        multiselects={"demo_run_sequence_widget": [0, 1]},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "code_editor", lambda body, **_kwargs: editor_bodies.append(str(body)) or None)
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
    monkeypatch.setattr(pipeline_lab, "_is_valid_runtime_root", lambda raw: bool(raw))
    monkeypatch.setattr(pipeline_lab, "get_existing_snippets", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(pipeline_lab, "get_custom_buttons", lambda: [])
    monkeypatch.setattr(pipeline_lab, "get_info_bar", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_css_text", lambda: {})

    deps = _make_lab_deps(
        load_all_stages=lambda *_args, **_kwargs: [editable_stage, safe_stage],
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (None, None),
        render_pipeline_view=lambda *_args, **_kwargs: None,
        inspect_pipeline_run_lock=lambda *_args, **_kwargs: None,
    )
    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={}, app="flight_telemetry_project")

    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)

    assert fake_st.session_state["demo_q_stage_0"] == "keep Paris rows"
    assert fake_st.session_state["demo_code_stage_0"] == safe_stage["C"]
    assert editor_bodies[0] == safe_stage["C"]


def test_display_lab_tab_selected_safe_action_template_populates_existing_code_editor(monkeypatch, tmp_path):
    editable_stage = {
        "D": "",
        "Q": "old prompt",
        "M": "model",
        "C": "print('old')",
        "E": "",
        pipeline_lab.STAGE_GENERATION_MODE_FIELD: pipeline_lab.GENERATION_MODE_SAFE_ACTIONS,
        pipeline_lab.STAGE_ACTION_CONTRACT_FIELD: None,
        pipeline_lab.STAGE_SAFE_ACTION_PINNED_FIELD: False,
    }
    selected_label = f"{pipeline_lab.SAFE_ACTION_TEMPLATE_PREFIX}Filter rows"
    editor_bodies = []
    fake_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 0],
            "demo__run_sequence": [0],
        },
        selectboxes={"demo_safe_action_choice_0": selected_label},
        multiselects={"demo_run_sequence_widget": [0]},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "code_editor", lambda body, **_kwargs: editor_bodies.append(str(body)) or None)
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
    monkeypatch.setattr(pipeline_lab, "_is_valid_runtime_root", lambda raw: bool(raw))
    monkeypatch.setattr(pipeline_lab, "get_existing_snippets", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(pipeline_lab, "get_custom_buttons", lambda: [])
    monkeypatch.setattr(pipeline_lab, "get_info_bar", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_css_text", lambda: {})

    deps = _make_lab_deps(
        load_all_stages=lambda *_args, **_kwargs: [editable_stage],
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (None, None),
        render_pipeline_view=lambda *_args, **_kwargs: None,
        inspect_pipeline_run_lock=lambda *_args, **_kwargs: None,
    )
    env = SimpleNamespace(active_app=tmp_path / "sb3_trainer_project", envars={}, app="sb3_trainer_project")

    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "sb3_trainer_project", env, deps)

    assert fake_st.session_state["demo_q_stage_0"] == "Filter rows using a column condition and keep only relevant observations."
    assert "AGILAB Safe Action template: Filter rows" in fake_st.session_state["demo_code_stage_0"]
    assert 'column = "column_name"' in fake_st.session_state["demo_code_stage_0"]
    assert "df = df[df[column] == value].copy()" in fake_st.session_state["demo_code_stage_0"]
    assert "intentionally a no-op" not in fake_st.session_state["demo_code_stage_0"]
    assert editor_bodies[0] == fake_st.session_state["demo_code_stage_0"]


@pytest.mark.parametrize("loader_mode", ["current", "legacy", "legacy_unavailable", "unavailable", "invalid", "cached"])
def test_display_lab_tab_add_stage_reuses_selected_pinned_safe_action(monkeypatch, tmp_path, loader_mode):
    pinned_stage = _safe_action_stage(pinned=True)
    selected_label = _safe_action_option_label(pinned_stage)
    saved = []
    frame = pipeline_lab.pd.DataFrame({"station": ["Paris"]})
    load_calls = []
    def load_cached(path, **kwargs):
        load_calls.append(kwargs)
        if loader_mode == "cached":
            pytest.fail("an existing DataFrame must take precedence over disk")
        if loader_mode.startswith("legacy") and kwargs:
            raise TypeError("old loader has no with_index argument")
        if loader_mode in {"unavailable", "legacy_unavailable"}:
            raise OSError("data source unavailable")
        return {"invalid": True} if loader_mode == "invalid" else frame
    fake_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 0],
            "demo__run_sequence": [0],
            "demo_new_q": "",
            "df_file": str(tmp_path / "selected.csv"),
            "loaded_df": frame if loader_mode == "cached" else None,
        },
        buttons={"demo_add_stage_btn": True},
        selectboxes={"demo_safe_action_choice_add": selected_label},
        multiselects={"demo_run_sequence_widget": [0]},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "code_editor", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
    monkeypatch.setattr(pipeline_lab, "_is_valid_runtime_root", lambda raw: bool(raw))
    monkeypatch.setattr(pipeline_lab, "get_existing_snippets", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(pipeline_lab, "get_custom_buttons", lambda: [])
    monkeypatch.setattr(pipeline_lab, "get_info_bar", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_css_text", lambda: {})

    deps = _make_lab_deps(
        load_df_cached=load_cached,
        load_all_stages=lambda *_args, **_kwargs: [pinned_stage],
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (None, None),
        render_pipeline_view=lambda *_args, **_kwargs: None,
        inspect_pipeline_run_lock=lambda *_args, **_kwargs: None,
        ask_gpt=lambda *_args, **_kwargs: pytest.fail("pinned Safe Action reuse must not call the assistant"),
        save_stage=lambda *args, **kwargs: saved.append((args, kwargs)),
    )
    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={}, app="flight_telemetry_project")

    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)

    assert saved
    args, kwargs = saved[-1]
    assert args[2] == 1
    assert args[1][1] == "keep Paris rows"
    assert args[1][3] == pinned_stage["C"]
    assert kwargs["extra_fields"][pipeline_lab.STAGE_SAFE_ACTION_PINNED_FIELD] is True
    assert kwargs["extra_fields"][pipeline_lab.STAGE_ACTION_CONTRACT_FIELD] == pinned_stage[pipeline_lab.STAGE_ACTION_CONTRACT_FIELD]


    if loader_mode == "cached":
        assert load_calls == []
    elif loader_mode.startswith("legacy"):
        assert load_calls == [{"with_index": False}, {}]
    else:
        assert load_calls == [{"with_index": False}]

def test_display_lab_tab_pin_safe_action_persists_pinned_metadata(monkeypatch, tmp_path):
    safe_stage = _safe_action_stage(pinned=False)
    saved = []
    reruns = []
    fake_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 0],
            "demo__run_sequence": [0],
        },
        buttons={"demo_pin_safe_action_0": True},
        multiselects={"demo_run_sequence_widget": [0]},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "code_editor", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
    monkeypatch.setattr(pipeline_lab, "_is_valid_runtime_root", lambda raw: bool(raw))
    monkeypatch.setattr(pipeline_lab, "get_existing_snippets", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(pipeline_lab, "get_custom_buttons", lambda: [])
    monkeypatch.setattr(pipeline_lab, "get_info_bar", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_css_text", lambda: {})

    deps = _make_lab_deps(
        load_all_stages=lambda *_args, **_kwargs: [safe_stage],
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (None, None),
        render_pipeline_view=lambda *_args, **_kwargs: None,
        inspect_pipeline_run_lock=lambda *_args, **_kwargs: None,
        save_stage=lambda *args, **kwargs: saved.append((args, kwargs)),
        rerun_fragment_or_app=lambda: reruns.append("fragment"),
    )
    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={}, app="flight_telemetry_project")

    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)

    assert saved
    args, kwargs = saved[-1]
    assert args[1][3] == safe_stage["C"]
    assert kwargs["extra_fields"][pipeline_lab.STAGE_SAFE_ACTION_PINNED_FIELD] is True
    assert kwargs["extra_fields"][pipeline_lab.STAGE_ACTION_CONTRACT_FIELD] == safe_stage[pipeline_lab.STAGE_ACTION_CONTRACT_FIELD]
    assert reruns == ["fragment"]


def test_display_lab_tab_overlay_save_persists_editor_payload(monkeypatch, tmp_path):
    saved = []
    forced = []
    reruns = []
    fake_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 0],
            "demo__run_sequence": [0],
        },
        multiselects={"demo_run_sequence_widget": [0]},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
    monkeypatch.setattr(pipeline_lab, "_is_valid_runtime_root", lambda raw: bool(raw))
    monkeypatch.setattr(pipeline_lab, "get_existing_snippets", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(pipeline_lab, "get_custom_buttons", lambda: [])
    monkeypatch.setattr(pipeline_lab, "get_info_bar", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_css_text", lambda: {})
    monkeypatch.setattr(
        pipeline_lab,
        "code_editor",
        lambda *_args, **_kwargs: {"text": "print('overlay save')", "type": "save"},
    )

    entry = {"D": "desc", "Q": "question", "M": "model", "C": "print('old')", "E": ""}
    deps = _make_lab_deps(
        load_all_stages=lambda *_args, **_kwargs: [entry],
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (None, None),
        render_pipeline_view=lambda *_args, **_kwargs: None,
        inspect_pipeline_run_lock=lambda *_args, **_kwargs: None,
        save_stage=lambda *args, **kwargs: saved.append((args, kwargs)),
        force_persist_stage=lambda *args, **kwargs: forced.append((args, kwargs)),
        rerun_fragment_or_app=lambda: reruns.append("fragment"),
    )
    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={}, app="flight_telemetry_project")

    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)

    assert saved
    assert forced
    assert fake_st.session_state["demo_pending_c_0"] == "print('overlay save')"
    assert reruns == ["fragment"]


def test_display_lab_tab_overlay_run_streams_stage_and_logs_artifacts(monkeypatch, tmp_path):
    runtime_root = tmp_path / "runtime"
    (runtime_root / ".venv").mkdir(parents=True)
    pushed_logs = []
    stream_calls = []
    artifact_calls = []

    fake_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 0],
            "demo__run_sequence": [0],
            "snippet_file": str(tmp_path / "snippet.py"),
            "df_file_out": str(tmp_path / "export.csv"),
        },
        multiselects={"demo_run_sequence_widget": [0]},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [runtime_root])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
    monkeypatch.setattr(pipeline_lab, "_is_valid_runtime_root", lambda raw: bool(raw))
    monkeypatch.setattr(pipeline_lab, "get_existing_snippets", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(pipeline_lab, "get_custom_buttons", lambda: [])
    monkeypatch.setattr(pipeline_lab, "get_info_bar", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_css_text", lambda: {})
    monkeypatch.setattr(
        pipeline_lab,
        "code_editor",
        lambda *_args, **_kwargs: {"text": "print('overlay run')", "type": "run"},
    )
    monkeypatch.setattr(pipeline_lab, "wrap_code_with_mlflow_resume", lambda code: f"# wrapped\n{code}")
    monkeypatch.setattr(pipeline_lab, "build_mlflow_process_env", lambda env, run_id=None: {"MLFLOW_RUN_ID": run_id or ""})
    monkeypatch.setattr(
        pipeline_lab,
        "start_mlflow_run",
        lambda *args, **kwargs: _Ctx(
            SimpleNamespace(
                __enter__=lambda self=None: {"run": SimpleNamespace(info=SimpleNamespace(run_id="run-123"))},
                __exit__=lambda self, exc_type, exc, tb: False,
            )
        ),
    )

    class _RunContext:
        def __enter__(self):
            return {"run": SimpleNamespace(info=SimpleNamespace(run_id="run-123"))}

        def __exit__(self, exc_type, exc, tb):
            return False

    monkeypatch.setattr(pipeline_lab, "start_mlflow_run", lambda *args, **kwargs: _RunContext())
    monkeypatch.setattr(
        pipeline_lab,
        "log_mlflow_artifacts",
        lambda *args, **kwargs: artifact_calls.append((args, kwargs)),
    )

    entry = {"D": "desc", "Q": "question", "M": "model", "C": "print('old')", "E": str(runtime_root), "R": "agi.run"}
    deps = _make_lab_deps(
        load_all_stages=lambda *_args, **_kwargs: [entry],
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (None, None),
        render_pipeline_view=lambda *_args, **_kwargs: None,
        inspect_pipeline_run_lock=lambda *_args, **_kwargs: None,
        prepare_run_log_file=lambda *_args, **_kwargs: (tmp_path / "stage.log", None),
        push_run_log=lambda *_args, **kwargs: pushed_logs.append(kwargs.get("message") if "message" in kwargs else _args[1]),
        get_run_placeholder=lambda *_args, **_kwargs: None,
        python_for_stage=lambda *_args, **_kwargs: "python-run",
        label_for_stage_runtime=lambda *_args, **_kwargs: "runtime",
        stream_run_command=lambda *args, **kwargs: stream_calls.append((args, kwargs)) or "No such file or directory: missing.csv",
        rerun_fragment_or_app=lambda: pushed_logs.append("rerun"),
    )
    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={}, app="flight_telemetry_project")

    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)

    assert stream_calls
    assert artifact_calls
    assert any("Run stage 1 started" in str(message) for message in pushed_logs)
    assert any("Hint: for AGI app stages" in str(message) for message in pushed_logs)


def test_display_lab_tab_existing_stage_run_button_generates_and_autofixes(monkeypatch, tmp_path):
    saved = []
    pushed_logs = []
    reruns = []
    fake_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 0],
            "demo__run_sequence": [0],
            "demo_q_stage_0": "new prompt",
            "demo_code_stage_0": "print('old')",
        },
        buttons={"demo_run_0": True},
        selectboxes={"demo_generation_mode_0": pipeline_lab.GENERATION_MODE_LABELS[pipeline_lab.GENERATION_MODE_PYTHON_SNIPPET]},
        multiselects={"demo_run_sequence_widget": [0]},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
    monkeypatch.setattr(pipeline_lab, "_is_valid_runtime_root", lambda raw: bool(raw))
    monkeypatch.setattr(pipeline_lab, "get_existing_snippets", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(pipeline_lab, "get_custom_buttons", lambda: [])
    monkeypatch.setattr(pipeline_lab, "get_info_bar", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_css_text", lambda: {})
    monkeypatch.setattr(pipeline_lab, "code_editor", lambda *_args, **_kwargs: None)

    entry = {"D": "desc", "Q": "question", "M": "model", "C": "print('old')", "E": ""}
    deps = _make_lab_deps(
        load_all_stages=lambda *_args, **_kwargs: [entry],
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (None, None),
        render_pipeline_view=lambda *_args, **_kwargs: None,
        inspect_pipeline_run_lock=lambda *_args, **_kwargs: None,
        ask_gpt=lambda *_args, **_kwargs: ["", "generated question", "model-x", "print('generated')", "detail"],
        maybe_autofix_generated_code=lambda **_kwargs: ("print('fixed')", "fixed-model", "fixed-detail"),
        save_stage=lambda *args, **kwargs: saved.append((args, kwargs)),
        push_run_log=lambda *_args, **kwargs: pushed_logs.append(kwargs.get("message") if "message" in kwargs else _args[1]),
        get_run_placeholder=lambda *_args, **_kwargs: None,
        rerun_fragment_or_app=lambda: reruns.append("fragment"),
    )
    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={}, app="flight_telemetry_project")

    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)

    assert saved
    assert fake_st.session_state["demo_pending_q_0"] == "generated question"
    assert fake_st.session_state["demo_pending_c_0"] == "print('fixed')"
    assert fake_st.session_state["demo__details"][0] == "fixed-detail"
    assert reruns == ["fragment"]
    assert any("Stage 1:" in str(message) for message in pushed_logs)


def test_display_lab_tab_existing_stages_imports_additional_snippet(monkeypatch, tmp_path):
    saved = []
    snippet_path = tmp_path / "AGI_run_demo.py"
    snippet_path.write_text("print('snippet')\n", encoding="utf-8")
    fake_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 0],
            "demo_new_stage_source": snippet_path.name,
            "demo__run_sequence": [0],
        },
        buttons={"demo_add_stage_snippet_btn": True},
        selectboxes={"demo_new_stage_source": snippet_path.name},
        multiselects={"demo_run_sequence_widget": [0]},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "code_editor", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
    monkeypatch.setattr(pipeline_lab, "_is_valid_runtime_root", lambda raw: bool(raw))
    monkeypatch.setattr(pipeline_lab, "get_existing_snippets", lambda *_args, **_kwargs: {snippet_path.name: snippet_path})
    monkeypatch.setattr(pipeline_lab, "get_custom_buttons", lambda: [])
    monkeypatch.setattr(pipeline_lab, "get_info_bar", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_css_text", lambda: {})

    deps = _make_lab_deps(
        load_all_stages=lambda *_args, **_kwargs: [
            {"D": "", "Q": "alpha", "M": "m", "C": "print('a')", "E": ""}
        ],
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (None, None),
        render_pipeline_view=lambda *_args, **_kwargs: None,
        inspect_pipeline_run_lock=lambda *_args, **_kwargs: None,
        save_stage=lambda *args, **kwargs: saved.append((args, kwargs)),
    )
    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={}, app="flight_telemetry_project")

    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)

    assert saved
    args, kwargs = saved[-1]
    assert args[2] == 1
    assert kwargs["engine_map"][1] == "runpy"
    assert fake_st.session_state["demo__details"][1].startswith("Imported from")


def test_display_lab_tab_overlay_run_covers_fallback_runtime_and_missing_snippet(monkeypatch, tmp_path):
    runtime_root = tmp_path / "runtime"
    (runtime_root / ".venv").mkdir(parents=True)
    fake_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 0],
            "demo__run_sequence": [0],
            "lab_selected_venv": str(runtime_root),
        },
        multiselects={"demo_run_sequence_widget": [0]},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
    monkeypatch.setattr(pipeline_lab, "_is_valid_runtime_root", lambda raw: bool(raw))
    monkeypatch.setattr(pipeline_lab, "get_existing_snippets", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(pipeline_lab, "get_custom_buttons", lambda: [])
    monkeypatch.setattr(pipeline_lab, "get_info_bar", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_css_text", lambda: {})
    monkeypatch.setattr(
        pipeline_lab,
        "code_editor",
        lambda *_args, **_kwargs: {"text": "print('overlay run')", "type": "run"},
    )

    entry = {"D": "desc", "Q": "question", "M": "model", "C": "print('old')", "E": "", "R": ""}
    deps = _make_lab_deps(
        load_all_stages=lambda *_args, **_kwargs: [entry],
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (None, None),
        render_pipeline_view=lambda *_args, **_kwargs: None,
        inspect_pipeline_run_lock=lambda *_args, **_kwargs: None,
        get_run_placeholder=lambda *_args, **_kwargs: None,
    )
    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={}, app="flight_telemetry_project")

    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)

    assert fake_st.session_state["lab_selected_venv"] == str(runtime_root)
    assert fake_st.session_state["demo_venv_0"] == str(runtime_root)
    assert any(kind == "error" and "Snippet file is not configured" in message for kind, message in fake_st.messages)


def test_display_lab_tab_applies_pending_updates_and_reruns_fragment(monkeypatch, tmp_path):
    fake_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 0],
            "demo__run_sequence": [0],
            "demo_q_stage_0": "stale prompt",
            "demo_code_stage_0": "print('stale')",
            "demo_pending_q_0": "fresh prompt",
            "demo_pending_c_0": "print('fresh')",
        },
        multiselects={"demo_run_sequence_widget": [0]},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
    monkeypatch.setattr(pipeline_lab, "_is_valid_runtime_root", lambda raw: bool(raw))
    monkeypatch.setattr(pipeline_lab, "get_existing_snippets", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(pipeline_lab, "get_custom_buttons", lambda: [])
    monkeypatch.setattr(pipeline_lab, "get_info_bar", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_css_text", lambda: {})
    monkeypatch.setattr(pipeline_lab, "code_editor", lambda *_args, **_kwargs: None)

    deps = _make_lab_deps(
        load_all_stages=lambda *_args, **_kwargs: [{"D": "", "Q": "q", "M": "m", "C": "print('old')", "E": ""}],
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (None, None),
        render_pipeline_view=lambda *_args, **_kwargs: None,
        inspect_pipeline_run_lock=lambda *_args, **_kwargs: None,
        rerun_fragment_or_app=lambda: fake_st.messages.append(("rerun-fragment", "called")),
    )
    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={}, app="flight_telemetry_project")

    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)

    assert fake_st.session_state["demo_q_stage_0"] == "fresh prompt"
    assert fake_st.session_state["demo_code_stage_0"] == "print('fresh')"
    assert any(kind == "rerun-fragment" for kind, _ in fake_st.messages)


def test_display_lab_tab_sequence_lock_cancel_and_undo_paths(monkeypatch, tmp_path):
    fake_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 0],
            "demo__run_sequence": [],
            "demo_run_sequence_widget": [],
            "demo_confirm_force_run": True,
            "demo_confirm_delete_all": True,
            "demo__undo_delete_snapshot": {"stages": [{"Q": "q"}], "label": "latest delete"},
        },
        buttons={
            "demo_force_run_cancel": True,
            "demo_delete_all_cancel": True,
            "demo_undo_delete": True,
        },
        multiselects={"demo_run_sequence_widget": []},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
    monkeypatch.setattr(pipeline_lab, "_is_valid_runtime_root", lambda raw: bool(raw))
    monkeypatch.setattr(pipeline_lab, "get_existing_snippets", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(pipeline_lab, "get_custom_buttons", lambda: [])
    monkeypatch.setattr(pipeline_lab, "get_info_bar", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_css_text", lambda: {})
    monkeypatch.setattr(pipeline_lab, "code_editor", lambda *_args, **_kwargs: None)

    deps = _make_lab_deps(
        load_all_stages=lambda *_args, **_kwargs: [{"D": "", "Q": "q", "M": "m", "C": "print('a')", "E": ""}],
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (None, None),
        render_pipeline_view=lambda *_args, **_kwargs: None,
        inspect_pipeline_run_lock=lambda *_args, **_kwargs: {
            "owner_text": "owner-1",
            "stale_reason": "missing heartbeat",
            "is_stale": False,
        },
        restore_pipeline_snapshot=lambda *_args, **_kwargs: "restore boom",
    )
    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={}, app="flight_telemetry_project")

    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)

    assert fake_st.session_state["demo__run_sequence"] == []
    assert "demo_confirm_force_run" not in fake_st.session_state
    assert "demo_confirm_delete_all" not in fake_st.session_state
    assert any(kind == "info" and "looks stale" in message for kind, message in fake_st.messages)
    assert any(kind == "error" and "Undo failed: restore boom" in message for kind, message in fake_st.messages)


def test_display_lab_tab_stage_delete_and_undo_success_paths(monkeypatch, tmp_path):
    fake_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 0],
            "demo__run_sequence": [0],
            "demo__undo_delete_snapshot": {"stages": [{"Q": "q"}], "label": "latest delete"},
        },
        buttons={
            "demo_delete_0": True,
            "demo_undo_delete": True,
        },
        multiselects={"demo_run_sequence_widget": [0]},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
    monkeypatch.setattr(pipeline_lab, "_is_valid_runtime_root", lambda raw: bool(raw))
    monkeypatch.setattr(pipeline_lab, "get_existing_snippets", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(pipeline_lab, "get_custom_buttons", lambda: [])
    monkeypatch.setattr(pipeline_lab, "get_info_bar", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_css_text", lambda: {})
    monkeypatch.setattr(pipeline_lab, "code_editor", lambda *_args, **_kwargs: None)

    deps = _make_lab_deps(
        load_all_stages=lambda *_args, **_kwargs: [{"D": "", "Q": "q", "M": "m", "C": "print('a')", "E": ""}],
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (None, None),
        render_pipeline_view=lambda *_args, **_kwargs: None,
        inspect_pipeline_run_lock=lambda *_args, **_kwargs: None,
        capture_pipeline_snapshot=lambda *_args, **_kwargs: {"stages": [{"Q": "q"}]},
        restore_pipeline_snapshot=lambda *_args, **_kwargs: None,
    )
    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={}, app="flight_telemetry_project")

    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)

    assert fake_st.session_state["demo_confirm_delete_0"] is True
    assert any(kind == "success" and "Deleted stages restored." in message for kind, message in fake_st.messages)
    assert any(kind == "rerun" and message == "called" for kind, message in fake_st.messages)


def test_display_lab_tab_overlay_run_uses_active_app_when_agi_engine_has_no_runtime(monkeypatch, tmp_path):
    active_app = tmp_path / "flight_telemetry_project"
    active_app.mkdir()
    pushed_logs = []
    stream_calls = []

    fake_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 0],
            "demo__run_sequence": [0],
            "snippet_file": str(tmp_path / "snippet.py"),
        },
        multiselects={"demo_run_sequence_widget": [0]},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
    monkeypatch.setattr(pipeline_lab, "_is_valid_runtime_root", lambda raw: bool(raw))
    monkeypatch.setattr(pipeline_lab, "get_existing_snippets", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(pipeline_lab, "get_custom_buttons", lambda: [])
    monkeypatch.setattr(pipeline_lab, "get_info_bar", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_css_text", lambda: {})
    monkeypatch.setattr(
        pipeline_lab,
        "code_editor",
        lambda *_args, **_kwargs: {"text": "print('overlay run')", "type": "run"},
    )
    monkeypatch.setattr(pipeline_lab, "wrap_code_with_mlflow_resume", lambda code: code)
    monkeypatch.setattr(pipeline_lab, "build_mlflow_process_env", lambda env, run_id=None: {})

    class _RunContext:
        def __enter__(self):
            return {"run": SimpleNamespace(info=SimpleNamespace(run_id="run-123"))}

        def __exit__(self, exc_type, exc, tb):
            return False

    monkeypatch.setattr(pipeline_lab, "start_mlflow_run", lambda *args, **kwargs: _RunContext())
    monkeypatch.setattr(pipeline_lab, "log_mlflow_artifacts", lambda *args, **kwargs: None)

    entry = {"D": "desc", "Q": "question", "M": "model", "C": "print('old')", "E": "", "R": "agi.run"}
    deps = _make_lab_deps(
        load_all_stages=lambda *_args, **_kwargs: [entry],
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (None, None),
        render_pipeline_view=lambda *_args, **_kwargs: None,
        inspect_pipeline_run_lock=lambda *_args, **_kwargs: None,
        prepare_run_log_file=lambda *_args, **_kwargs: (tmp_path / "stage.log", None),
        push_run_log=lambda *_args, **kwargs: pushed_logs.append(kwargs.get("message") if "message" in kwargs else _args[1]),
        get_run_placeholder=lambda *_args, **_kwargs: None,
        python_for_stage=lambda *_args, **_kwargs: "python-run",
        label_for_stage_runtime=lambda *_args, **_kwargs: "runtime",
        stream_run_command=lambda *args, **kwargs: stream_calls.append((args, kwargs)) or "",
        rerun_fragment_or_app=lambda: pushed_logs.append("rerun"),
    )
    env = SimpleNamespace(active_app=active_app, envars={}, app="flight_telemetry_project")

    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", active_app, env, deps)

    assert fake_st.session_state["lab_selected_venv"] == str(active_app)
    assert stream_calls


def test_display_lab_tab_renders_conceptual_view_when_available(monkeypatch, tmp_path):
    render_calls = []
    fake_st = _FakeStreamlit(
        {"demo": [0, "", "", "", "", "", 0], "demo__run_sequence": [2, 0]},
        multiselects={"demo_run_sequence_widget": [2, 0]},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "code_editor", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
    monkeypatch.setattr(pipeline_lab, "_is_valid_runtime_root", lambda raw: bool(raw))
    monkeypatch.setattr(pipeline_lab, "get_existing_snippets", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(pipeline_lab, "get_custom_buttons", lambda: [])
    monkeypatch.setattr(pipeline_lab, "get_info_bar", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_css_text", lambda: {})

    deps = _make_lab_deps(
        load_all_stages=lambda *_args, **_kwargs: [{"id": stage_id, "D": "", "Q": stage_id, "M": "m", "C": "print(1)", "E": ""} for stage_id in ("A", "B", "C")],
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: ("pipeline_view.dot", "digraph { a -> b }"),
        render_pipeline_view=lambda *args, **kwargs: render_calls.append((args, kwargs)),
        inspect_pipeline_run_lock=lambda *_args, **_kwargs: None,
    )
    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={}, app="flight_telemetry_project")

    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)

    assert ("graphviz", "True") in fake_st.messages
    assert render_calls[-1][1]["title"] == "Saved stages overview"


    assert len(render_calls[-1][0][0]) == 3
    graph = next(source for source in fake_st.graphviz_sources if "digraph workflow_dependencies" in source)
    assert '"B"' not in graph
    assert '"C" -> "A" [style=dashed, label="next"]' in graph


def test_display_lab_tab_existing_stages_warns_when_add_prompt_missing(monkeypatch, tmp_path):
    fake_st = _FakeStreamlit(
        {"demo": [0, "", "", "", "", "", 0], "demo__run_sequence": [0], "demo_new_q": ""},
        buttons={"demo_add_stage_btn": True},
        multiselects={"demo_run_sequence_widget": [0]},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "code_editor", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
    monkeypatch.setattr(pipeline_lab, "_is_valid_runtime_root", lambda raw: bool(raw))
    monkeypatch.setattr(pipeline_lab, "get_existing_snippets", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(pipeline_lab, "get_custom_buttons", lambda: [])
    monkeypatch.setattr(pipeline_lab, "get_info_bar", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_css_text", lambda: {})

    deps = _make_lab_deps(
        load_all_stages=lambda *_args, **_kwargs: [{"D": "", "Q": "q", "M": "m", "C": "print('a')", "E": ""}],
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (None, None),
        render_pipeline_view=lambda *_args, **_kwargs: None,
        inspect_pipeline_run_lock=lambda *_args, **_kwargs: None,
    )
    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={}, app="flight_telemetry_project")

    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)

    assert ("warning", "Enter a prompt before generating code.") in fake_st.messages


def test_display_lab_tab_existing_stages_warns_when_add_snippet_cannot_be_read(monkeypatch, tmp_path):
    snippet_path = tmp_path / "AGI_run_demo.py"
    snippet_path.write_text("print('snippet')\n", encoding="utf-8")
    fake_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 0],
            "demo_new_stage_source": snippet_path.name,
            "demo__run_sequence": [0],
        },
        selectboxes={"demo_new_stage_source": snippet_path.name},
        multiselects={"demo_run_sequence_widget": [0]},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "code_editor", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
    monkeypatch.setattr(pipeline_lab, "_is_valid_runtime_root", lambda raw: bool(raw))
    monkeypatch.setattr(pipeline_lab, "get_existing_snippets", lambda *_args, **_kwargs: {snippet_path.name: snippet_path})
    monkeypatch.setattr(pipeline_lab, "get_custom_buttons", lambda: [])
    monkeypatch.setattr(pipeline_lab, "get_info_bar", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_css_text", lambda: {})

    original_read_text = Path.read_text

    def _patched_read_text(self, *args, **kwargs):
        if self == snippet_path:
            raise OSError("cannot read")
        return original_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", _patched_read_text)

    deps = _make_lab_deps(
        load_all_stages=lambda *_args, **_kwargs: [{"D": "", "Q": "q", "M": "m", "C": "print('a')", "E": ""}],
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (None, None),
        render_pipeline_view=lambda *_args, **_kwargs: None,
        inspect_pipeline_run_lock=lambda *_args, **_kwargs: None,
    )
    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={}, app="flight_telemetry_project")

    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)

    assert any(kind == "warning" and "Unable to read snippet" in message for kind, message in fake_st.messages)


def test_display_lab_tab_arms_force_unlock_and_delete_all(monkeypatch, tmp_path):
    fake_st = _FakeStreamlit(
        {"demo": [0, "", "", "", "", "", 0], "demo__run_sequence": [0]},
        buttons={"demo_force_run_arm": True, "demo_delete_all": True},
        multiselects={"demo_run_sequence_widget": [0]},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "code_editor", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
    monkeypatch.setattr(pipeline_lab, "_is_valid_runtime_root", lambda raw: bool(raw))
    monkeypatch.setattr(pipeline_lab, "get_existing_snippets", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(pipeline_lab, "get_custom_buttons", lambda: [])
    monkeypatch.setattr(pipeline_lab, "get_info_bar", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_css_text", lambda: {})

    deps = _make_lab_deps(
        load_all_stages=lambda *_args, **_kwargs: [{"D": "", "Q": "q", "M": "m", "C": "print('a')", "E": ""}],
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (None, None),
        render_pipeline_view=lambda *_args, **_kwargs: None,
        inspect_pipeline_run_lock=lambda *_args, **_kwargs: {"owner_text": "owner-1", "is_stale": False},
    )
    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={}, app="flight_telemetry_project")

    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)

    assert fake_st.session_state["demo_confirm_force_run"] is True
    assert fake_st.session_state["demo_confirm_delete_all"] is True
    assert fake_st.messages.count(("rerun", "called")) >= 2


def test_display_lab_tab_preview_and_logs_cover_clear_and_last_log(monkeypatch, tmp_path):
    preview_calls = []
    fake_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 0],
            "demo__run_sequence": [0],
            "demo__run_logs": ["line 1"],
            "demo__last_run_log_file": str(tmp_path / "pipeline.log"),
            "loaded_df": pipeline_lab.pd.DataFrame({"value": [1]}),
        },
        buttons={"demo__clear_logs_global": True},
        multiselects={"demo_run_sequence_widget": [0]},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "code_editor", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
    monkeypatch.setattr(pipeline_lab, "_is_valid_runtime_root", lambda raw: bool(raw))
    monkeypatch.setattr(pipeline_lab, "get_existing_snippets", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(pipeline_lab, "get_custom_buttons", lambda: [])
    monkeypatch.setattr(pipeline_lab, "get_info_bar", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_css_text", lambda: {})
    monkeypatch.setattr(
        pipeline_lab,
        "render_dataframe_preview",
        lambda df, truncation_label=None: preview_calls.append((len(df), truncation_label)),
    )

    deps = _make_lab_deps(
        load_all_stages=lambda *_args, **_kwargs: [{"D": "", "Q": "q", "M": "m", "C": "print('a')", "E": ""}],
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (None, None),
        render_pipeline_view=lambda *_args, **_kwargs: None,
        inspect_pipeline_run_lock=lambda *_args, **_kwargs: None,
    )
    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={}, app="flight_telemetry_project")

    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)

    assert preview_calls == [(1, "WORKFLOW preview limited")]
    assert fake_st.session_state["demo__run_logs"] == []
    assert any(kind == "caption" and "No runs recorded yet." in message for kind, message in fake_st.messages)
    assert any(kind == "caption" and "Most recent run log" in message for kind, message in fake_st.messages)
    assert all(
        key != "pinned_expander:toggle:pipeline_run_logs:demo"
        for key, _kwargs in fake_st.button_calls
    )


def test_display_lab_tab_can_pin_run_logs(monkeypatch, tmp_path):
    log_file = tmp_path / "pipeline.log"
    editor_calls: list[dict[str, object]] = []

    def _code_editor(body, **kwargs):
        editor_calls.append({"body": body, **kwargs})
        return {"type": "pin_to_sidebar", "text": body}

    fake_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 0],
            "demo__run_sequence": [0],
            "demo__run_logs": ["line 1", "line 2"],
            "demo__last_run_log_file": str(log_file),
            "loaded_df": pipeline_lab.pd.DataFrame({"value": [1]}),
        },
        multiselects={"demo_run_sequence_widget": [0]},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "code_editor", _code_editor)
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
    monkeypatch.setattr(pipeline_lab, "_is_valid_runtime_root", lambda raw: bool(raw))
    monkeypatch.setattr(pipeline_lab, "get_existing_snippets", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(pipeline_lab, "get_custom_buttons", lambda: [])
    monkeypatch.setattr(pipeline_lab, "get_info_bar", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_css_text", lambda: {})
    monkeypatch.setattr(pipeline_lab, "render_dataframe_preview", lambda *_args, **_kwargs: None)

    deps = _make_lab_deps(
        load_all_stages=lambda *_args, **_kwargs: [{"D": "", "Q": "q", "M": "m", "C": "print('a')", "E": ""}],
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (None, None),
        render_pipeline_view=lambda *_args, **_kwargs: None,
        inspect_pipeline_run_lock=lambda *_args, **_kwargs: None,
    )
    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={}, app="flight_telemetry_project")

    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)

    panels = fake_st.session_state["agilab:pinned_expanders"]
    log_editor = next(call for call in editor_calls if call["body"] == "line 1\nline 2")
    buttons = log_editor["buttons"]
    assert isinstance(buttons, list)
    assert [button["name"] for button in buttons[:2]] == ["Copy", "Pin"]
    assert log_editor["theme"] == "dark"
    assert log_editor["height"] == 400
    assert panels["pipeline_run_logs:demo"]["title"] == "Workflow logs: flight_telemetry_project"
    assert panels["pipeline_run_logs:demo"]["body"] == "line 1\nline 2"
    assert panels["pipeline_run_logs:demo"]["source"] == f"WORKFLOW {log_file}"
    assert ("rerun", "called") in fake_st.messages


def test_display_lab_tab_locked_stage_delete_paths(monkeypatch, tmp_path):
    removed: list[tuple[str, str, str, str]] = []
    entry = {
        "D": "",
        "Q": "q",
        "M": "m",
        "C": "print('a')",
        "E": "",
        pipeline_lab.ORCHESTRATE_LOCKED_STAGE_KEY: True,
        pipeline_lab.ORCHESTRATE_LOCKED_SOURCE_KEY: str(tmp_path / "AGI_run.py"),
    }

    def _configure(fake_st):
        monkeypatch.setattr(pipeline_lab, "st", fake_st)
        monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
        monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
        monkeypatch.setattr(pipeline_lab, "_is_valid_runtime_root", lambda raw: bool(raw))
        monkeypatch.setattr(pipeline_lab, "get_existing_snippets", lambda *_args, **_kwargs: {})
        monkeypatch.setattr(pipeline_lab, "get_custom_buttons", lambda: [])
        monkeypatch.setattr(pipeline_lab, "get_info_bar", lambda: {})
        monkeypatch.setattr(pipeline_lab, "get_css_text", lambda: {})
        monkeypatch.setattr(pipeline_lab, "code_editor", lambda *_args, **_kwargs: None)

    deps = _make_lab_deps(
        load_all_stages=lambda *_args, **_kwargs: [entry],
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (None, None),
        render_pipeline_view=lambda *_args, **_kwargs: None,
        inspect_pipeline_run_lock=lambda *_args, **_kwargs: None,
        capture_pipeline_snapshot=lambda *_args, **_kwargs: {"stages": [entry.copy()]},
        remove_stage=lambda *args, **_kwargs: removed.append(tuple(str(arg) for arg in args[:4])),
    )
    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={}, app="flight_telemetry_project")

    arm_st = _FakeStreamlit(
        {"demo": [0, "", "", "", "", "", 0], "demo__run_sequence": [0]},
        buttons={"demo_delete_0": True},
        multiselects={"demo_run_sequence_widget": [0]},
    )
    _configure(arm_st)
    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)
    assert arm_st.session_state["demo_confirm_delete_0"] is True

    cancel_st = _FakeStreamlit(
        {"demo": [0, "", "", "", "", "", 0], "demo__run_sequence": [0], "demo_confirm_delete_0": True},
        buttons={"demo_delete_cancel_0": True},
        multiselects={"demo_run_sequence_widget": [0]},
    )
    _configure(cancel_st)
    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)
    assert "demo_confirm_delete_0" not in cancel_st.session_state

    delete_st = _FakeStreamlit(
        {"demo": [0, "", "", "", "", "", 0], "demo__run_sequence": [0], "demo_confirm_delete_0": True},
        buttons={"demo_delete_confirm_0": True},
        multiselects={"demo_run_sequence_widget": [0]},
    )
    _configure(delete_st)
    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)
    assert removed
    assert isinstance(delete_st.session_state["demo__undo_delete_snapshot"], dict)
    assert any(kind == "rerun" and message == "called" for kind, message in delete_st.messages)


def test_display_lab_tab_overlay_run_covers_runpy_and_missing_log_path(monkeypatch, tmp_path):
    pushed_logs: list[str] = []
    run_lab_calls: list[tuple[tuple, dict]] = []
    placeholder_messages: list[str] = []
    placeholder = SimpleNamespace(caption=lambda message: placeholder_messages.append(str(message)))

    fake_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 0],
            "demo__run_sequence": [0],
            "snippet_file": str(tmp_path / "snippet.py"),
            "demo__run_placeholder": placeholder,
        },
        multiselects={"demo_run_sequence_widget": [0]},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
    monkeypatch.setattr(pipeline_lab, "_is_valid_runtime_root", lambda raw: bool(raw))
    monkeypatch.setattr(pipeline_lab, "get_existing_snippets", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(pipeline_lab, "get_custom_buttons", lambda: [])
    monkeypatch.setattr(pipeline_lab, "get_info_bar", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_css_text", lambda: {})
    monkeypatch.setattr(
        pipeline_lab,
        "code_editor",
        lambda *_args, **_kwargs: {"text": "print('overlay run')", "type": "run"},
    )
    monkeypatch.setattr(
        pipeline_lab,
        "run_lab",
        lambda *args, **kwargs: run_lab_calls.append((args, kwargs)) or "",
    )
    monkeypatch.setattr(pipeline_lab, "build_mlflow_process_env", lambda env, run_id=None: {})

    class _RunContext:
        def __enter__(self):
            return None

        def __exit__(self, exc_type, exc, tb):
            return False

    monkeypatch.setattr(pipeline_lab, "start_mlflow_run", lambda *args, **kwargs: _RunContext())
    monkeypatch.setattr(pipeline_lab, "log_mlflow_artifacts", lambda *args, **kwargs: None)

    entry = {"D": "desc", "Q": "question", "M": "model", "C": "print('old')", "E": "", "R": ""}
    deps = _make_lab_deps(
        load_all_stages=lambda *_args, **_kwargs: [entry],
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (None, None),
        render_pipeline_view=lambda *_args, **_kwargs: None,
        inspect_pipeline_run_lock=lambda *_args, **_kwargs: None,
        prepare_run_log_file=lambda *_args, **_kwargs: (None, "no log"),
        push_run_log=lambda *_args, **kwargs: pushed_logs.append(kwargs.get("message") if "message" in kwargs else _args[1]),
        get_run_placeholder=lambda *_args, **_kwargs: placeholder,
        rerun_fragment_or_app=lambda: pushed_logs.append("rerun"),
    )
    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={}, app="flight_telemetry_project", copilot_file=tmp_path / "copilot.py")

    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)

    assert placeholder_messages == []
    assert ("caption", "Starting overlay run…") in fake_st.messages
    assert "demo__run_placeholder" not in fake_st.session_state
    assert run_lab_calls
    assert any("unable to prepare log file: no log" in message for message in pushed_logs)
    assert any("runpy executed (no captured stdout)" in message for message in pushed_logs)


def test_display_lab_tab_overlay_run_logs_missing_file_hint(monkeypatch, tmp_path):
    pushed_logs: list[str] = []

    fake_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 0],
            "demo__run_sequence": [0],
            "snippet_file": str(tmp_path / "snippet.py"),
        },
        multiselects={"demo_run_sequence_widget": [0]},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
    monkeypatch.setattr(pipeline_lab, "_is_valid_runtime_root", lambda raw: bool(raw))
    monkeypatch.setattr(pipeline_lab, "get_existing_snippets", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(pipeline_lab, "get_custom_buttons", lambda: [])
    monkeypatch.setattr(pipeline_lab, "get_info_bar", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_css_text", lambda: {})
    monkeypatch.setattr(
        pipeline_lab,
        "code_editor",
        lambda *_args, **_kwargs: {"text": "print('overlay run')", "type": "run"},
    )
    monkeypatch.setattr(pipeline_lab, "wrap_code_with_mlflow_resume", lambda code: code)
    monkeypatch.setattr(pipeline_lab, "build_mlflow_process_env", lambda env, run_id=None: {})

    class _RunContext:
        def __enter__(self):
            return None

        def __exit__(self, exc_type, exc, tb):
            return False

    monkeypatch.setattr(pipeline_lab, "start_mlflow_run", lambda *args, **kwargs: _RunContext())
    monkeypatch.setattr(pipeline_lab, "log_mlflow_artifacts", lambda *args, **kwargs: None)

    runtime_root = tmp_path / "runtime"
    (runtime_root / ".venv").mkdir(parents=True)
    entry = {"D": "desc", "Q": "question", "M": "model", "C": "print('old')", "E": str(runtime_root), "R": ""}
    deps = _make_lab_deps(
        load_all_stages=lambda *_args, **_kwargs: [entry],
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (None, None),
        render_pipeline_view=lambda *_args, **_kwargs: None,
        inspect_pipeline_run_lock=lambda *_args, **_kwargs: None,
        prepare_run_log_file=lambda *_args, **_kwargs: (tmp_path / "stage.log", None),
        push_run_log=lambda *_args, **kwargs: pushed_logs.append(kwargs.get("message") if "message" in kwargs else _args[1]),
        get_run_placeholder=lambda *_args, **_kwargs: None,
        python_for_stage=lambda *_args, **_kwargs: "python-run",
        label_for_stage_runtime=lambda *_args, **_kwargs: "runtime",
        stream_run_command=lambda *_args, **_kwargs: "No such file or directory",
    )
    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={}, app="flight_telemetry_project")

    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)

    assert any("Output (stage 1):" in message for message in pushed_logs)
    assert any("Check whether the upstream stage created the expected file" in message for message in pushed_logs)


def test_display_lab_tab_import_snippet_without_runtime_resets_sequence(monkeypatch, tmp_path):
    snippet_path = tmp_path / "AGI_run_demo.py"
    snippet_path.write_text("print('snippet')\n", encoding="utf-8")
    save_calls: list[tuple[tuple, dict]] = []

    fake_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 0],
            "demo_new_stage_source": snippet_path.name,
            "demo__run_sequence": [],
            "demo_run_sequence_widget": [],
        },
        buttons={"demo_add_stage_snippet_btn": True},
        selectboxes={"demo_new_stage_source": snippet_path.name},
        multiselects={"demo_run_sequence_widget": []},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "code_editor", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
    monkeypatch.setattr(pipeline_lab, "_is_valid_runtime_root", lambda raw: bool(raw))
    monkeypatch.setattr(pipeline_lab, "get_existing_snippets", lambda *_args, **_kwargs: {snippet_path.name: snippet_path})
    monkeypatch.setattr(pipeline_lab, "get_custom_buttons", lambda: [])
    monkeypatch.setattr(pipeline_lab, "get_info_bar", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_css_text", lambda: {})
    monkeypatch.setattr(
        pipeline_lab,
        "_normalize_imported_orchestrate_snippet",
        lambda code, default_runtime="": (code, "runpy", ""),
    )

    deps = _make_lab_deps(
        load_all_stages=lambda *_args, **_kwargs: [{"D": "", "Q": "q", "M": "m", "C": "print('a')", "E": ""}],
        save_stage=lambda *args, **kwargs: save_calls.append((args, kwargs)),
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (None, None),
        render_pipeline_view=lambda *_args, **_kwargs: None,
        inspect_pipeline_run_lock=lambda *_args, **_kwargs: None,
    )
    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={}, app="flight_telemetry_project")

    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)

    assert fake_st.session_state["demo__run_sequence"] == []
    assert save_calls[-1][1]["venv_map"] == {}


@pytest.mark.parametrize("refused", [False, True])
def test_display_lab_tab_stale_lock_run_logs_without_file(monkeypatch, tmp_path, refused):
    history = []
    monkeypatch.setattr(pipeline_lab, "record_action_history", lambda *a, **kw: history.append(kw))
    pushed_logs: list[str] = []
    run_all_calls: list[tuple[tuple, dict]] = []
    fake_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 0],
            "demo__run_sequence": [0],
            "demo__run_logs": ["existing log"],
        },
        buttons={"demo_force_run_stale": True},
        multiselects={"demo_run_sequence_widget": [0]},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(
        pipeline_lab,
        "code_editor",
        lambda body, **_kwargs: fake_st.messages.append(("code", str(body))),
    )
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
    monkeypatch.setattr(pipeline_lab, "_is_valid_runtime_root", lambda raw: bool(raw))
    monkeypatch.setattr(pipeline_lab, "get_existing_snippets", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(pipeline_lab, "get_custom_buttons", lambda: [])
    monkeypatch.setattr(pipeline_lab, "get_info_bar", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_css_text", lambda: {})

    deps = _make_lab_deps(
        load_all_stages=lambda *_args, **_kwargs: [{"D": "", "Q": "q", "M": "m", "C": "print('a')", "E": ""}],
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (None, None),
        render_pipeline_view=lambda *_args, **_kwargs: None,
        inspect_pipeline_run_lock=lambda *_args, **_kwargs: {"owner_text": "owner-1", "is_stale": True},
        prepare_run_log_file=lambda *_args, **_kwargs: (None, "no log"),
        push_run_log=lambda *_args, **kwargs: pushed_logs.append(kwargs.get("message") if "message" in kwargs else _args[1]),
        get_run_placeholder=lambda *_args, **_kwargs: None,
        run_all_stages=lambda *args, **kwargs: run_all_calls.append((args, kwargs)) or (
            None if refused else SimpleNamespace(status="completed")
        ),
    )
    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={}, app="flight_telemetry_project")

    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)

    assert run_all_calls and run_all_calls[-1][1]["force_lock_clear"] is True
    assert "demo__run_log_file" not in fake_st.session_state
    if refused:
        assert history[-1]["status"] == "failed"
        assert history[-1]["title"] == "Workflow did not start"
        assert fake_st.session_state["demo__last_run_status"] == "failed"
        assert ("rerun", "called") not in fake_st.messages
        return
    assert history[-1]["status"] == "done"
    assert any("unable to prepare log file: no log" in message for message in pushed_logs)
    assert any(kind == "code" and "existing log" in message for kind, message in fake_st.messages)


def test_display_lab_tab_add_stage_without_selected_runtime_uses_runpy(monkeypatch, tmp_path):
    save_calls: list[tuple[tuple, dict]] = []
    fake_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 0],
            "demo__run_sequence": [0],
            "demo_new_q": "generate code",
        },
        buttons={"demo_add_stage_btn": True},
        multiselects={"demo_run_sequence_widget": [0]},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "code_editor", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
    monkeypatch.setattr(pipeline_lab, "_is_valid_runtime_root", lambda raw: bool(raw))
    monkeypatch.setattr(pipeline_lab, "get_existing_snippets", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(pipeline_lab, "get_custom_buttons", lambda: [])
    monkeypatch.setattr(pipeline_lab, "get_info_bar", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_css_text", lambda: {})

    deps = _make_lab_deps(
        load_all_stages=lambda *_args, **_kwargs: [{"D": "", "Q": "q", "M": "m", "C": "print('a')", "E": ""}],
        save_stage=lambda *args, **kwargs: save_calls.append((args, kwargs)),
        ask_gpt=lambda *_args, **_kwargs: [Path("df.csv"), "new question", "model", "print('new')", "detail"],
        maybe_autofix_generated_code=lambda **kwargs: (kwargs["merged_code"], kwargs["model_label"], kwargs["detail"]),
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (None, None),
        render_pipeline_view=lambda *_args, **_kwargs: None,
        inspect_pipeline_run_lock=lambda *_args, **_kwargs: None,
        bump_history_revision=lambda *_args, **_kwargs: None,
    )
    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={}, app="flight_telemetry_project")

    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)

    assert save_calls[-1][1]["engine_map"][1] == "runpy"


def test_display_lab_tab_dirty_locked_source_and_experiment_reload_paths(monkeypatch, tmp_path):
    fake_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 0],
            "demo__run_sequence": [0],
            "demo_q_stage_0_dirty": True,
            "_experiment_reload_required": True,
            "loaded_df": pipeline_lab.pd.DataFrame({"value": [1]}),
        },
        multiselects={"demo_run_sequence_widget": [0]},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "code_editor", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
    monkeypatch.setattr(pipeline_lab, "_is_valid_runtime_root", lambda raw: bool(raw))
    monkeypatch.setattr(pipeline_lab, "get_existing_snippets", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(pipeline_lab, "get_custom_buttons", lambda: [])
    monkeypatch.setattr(pipeline_lab, "get_info_bar", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_css_text", lambda: {})

    deps = _make_lab_deps(
        load_all_stages=lambda *_args, **_kwargs: [
            {
                "D": "",
                "Q": "q",
                "M": "m",
                "C": "print('a')",
                "E": "",
                pipeline_lab.ORCHESTRATE_LOCKED_STAGE_KEY: True,
            }
        ],
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (None, None),
        render_pipeline_view=lambda *_args, **_kwargs: None,
        inspect_pipeline_run_lock=lambda *_args, **_kwargs: None,
        rerun_fragment_or_app=lambda: fake_st.messages.append(("rerun-fragment", "called")),
    )
    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={}, app="flight_telemetry_project")

    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)

    assert any(kind == "caption" and "Imported from ORCHESTRATE." in message for kind, message in fake_st.messages)
    assert any(kind == "rerun-fragment" for kind, _ in fake_st.messages)
    assert any(kind == "rerun" and message == "called" for kind, message in fake_st.messages)


def test_display_lab_tab_overlay_duplicate_guards_skip_repeat_save_and_run(monkeypatch, tmp_path):
    save_calls: list[tuple[tuple, dict]] = []
    stream_calls: list[tuple[tuple, dict]] = []

    def _configure(fake_st):
        monkeypatch.setattr(pipeline_lab, "st", fake_st)
        monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
        monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
        monkeypatch.setattr(pipeline_lab, "_is_valid_runtime_root", lambda raw: bool(raw))
        monkeypatch.setattr(pipeline_lab, "get_existing_snippets", lambda *_args, **_kwargs: {})
        monkeypatch.setattr(pipeline_lab, "get_custom_buttons", lambda: [])
        monkeypatch.setattr(pipeline_lab, "get_info_bar", lambda: {})
        monkeypatch.setattr(pipeline_lab, "get_css_text", lambda: {})

    deps = _make_lab_deps(
        load_all_stages=lambda *_args, **_kwargs: [{"D": "", "Q": "q", "M": "m", "C": "print('a')", "E": ""}],
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (None, None),
        render_pipeline_view=lambda *_args, **_kwargs: None,
        inspect_pipeline_run_lock=lambda *_args, **_kwargs: None,
        save_stage=lambda *args, **kwargs: save_calls.append((args, kwargs)),
        stream_run_command=lambda *args, **kwargs: stream_calls.append((args, kwargs)) or "",
    )
    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={}, app="flight_telemetry_project")

    save_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 0],
            "demo__run_sequence": [0],
            "demo_overlay_done_0": True,
        },
        multiselects={"demo_run_sequence_widget": [0]},
    )
    _configure(save_st)
    monkeypatch.setattr(
        pipeline_lab,
        "code_editor",
        lambda *_args, **_kwargs: {"text": "print('overlay save')", "type": "save"},
    )
    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)
    assert "demo_overlay_done_0" not in save_st.session_state
    assert save_calls == []

    run_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 0],
            "demo__run_sequence": [0],
            "demo_overlay_done_0": True,
            "snippet_file": str(tmp_path / "snippet.py"),
        },
        multiselects={"demo_run_sequence_widget": [0]},
    )
    _configure(run_st)
    monkeypatch.setattr(
        pipeline_lab,
        "code_editor",
        lambda *_args, **_kwargs: {"text": "print('overlay run')", "type": "run"},
    )
    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)
    assert "demo_overlay_done_0" not in run_st.session_state
    assert stream_calls == []


def test_display_lab_tab_run_button_reuses_existing_code_when_generation_returns_blank(monkeypatch, tmp_path):
    save_calls: list[tuple[tuple, dict]] = []
    fake_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 0],
            "demo__run_sequence": [0],
            "demo_q_stage_0": "new prompt",
            "demo_code_stage_0": "print('existing')",
        },
        buttons={"demo_run_0": True},
        selectboxes={"demo_generation_mode_0": pipeline_lab.GENERATION_MODE_LABELS[pipeline_lab.GENERATION_MODE_PYTHON_SNIPPET]},
        multiselects={"demo_run_sequence_widget": [0]},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "code_editor", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
    monkeypatch.setattr(pipeline_lab, "_is_valid_runtime_root", lambda raw: bool(raw))
    monkeypatch.setattr(pipeline_lab, "get_existing_snippets", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(pipeline_lab, "get_custom_buttons", lambda: [])
    monkeypatch.setattr(pipeline_lab, "get_info_bar", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_css_text", lambda: {})

    deps = _make_lab_deps(
        load_all_stages=lambda *_args, **_kwargs: [{"D": "", "Q": "q", "M": "m", "C": "print('existing')", "E": ""}],
        save_stage=lambda *args, **kwargs: save_calls.append((args, kwargs)),
        ask_gpt=lambda *_args, **_kwargs: [Path("df.csv"), "generated question", "model", "", "detail"],
        maybe_autofix_generated_code=lambda **kwargs: (kwargs["merged_code"], kwargs["model_label"], kwargs["detail"]),
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (None, None),
        render_pipeline_view=lambda *_args, **_kwargs: None,
        inspect_pipeline_run_lock=lambda *_args, **_kwargs: None,
        bump_history_revision=lambda *_args, **_kwargs: None,
    )
    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={}, app="flight_telemetry_project")

    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)

    saved_answer = save_calls[-1][0][1]
    assert saved_answer[3] == "print('existing')"


def test_display_lab_tab_safe_generation_failure_keeps_existing_code(monkeypatch, tmp_path):
    save_calls: list[tuple[tuple, dict]] = []
    fake_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 0],
            "demo__run_sequence": [0],
            "demo_q_stage_0": "new prompt",
            "demo_code_stage_0": "print('existing')",
        },
        buttons={"demo_run_0": True},
        multiselects={"demo_run_sequence_widget": [0]},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "code_editor", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
    monkeypatch.setattr(pipeline_lab, "_is_valid_runtime_root", lambda raw: bool(raw))
    monkeypatch.setattr(pipeline_lab, "get_existing_snippets", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(pipeline_lab, "get_custom_buttons", lambda: [])
    monkeypatch.setattr(pipeline_lab, "get_info_bar", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_css_text", lambda: {})

    deps = _make_lab_deps(
        load_all_stages=lambda *_args, **_kwargs: [{"D": "", "Q": "q", "M": "m", "C": "print('existing')", "E": ""}],
        save_stage=lambda *args, **kwargs: save_calls.append((args, kwargs)),
        ask_gpt=lambda *_args, **_kwargs: [
            Path("df.csv"),
            "generated question",
            "model",
            "",
            "Safe action generation failed: invalid generated action JSON",
            {
                pipeline_lab.STAGE_GENERATION_MODE_FIELD: pipeline_lab.GENERATION_MODE_SAFE_ACTIONS,
                pipeline_lab.STAGE_ACTION_CONTRACT_FIELD: None,
            },
        ],
        maybe_autofix_generated_code=lambda **kwargs: (_ for _ in ()).throw(AssertionError("safe mode must not auto-fix")),
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (None, None),
        render_pipeline_view=lambda *_args, **_kwargs: None,
        inspect_pipeline_run_lock=lambda *_args, **_kwargs: None,
        bump_history_revision=lambda *_args, **_kwargs: None,
    )
    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={}, app="flight_telemetry_project")

    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)

    assert save_calls == []
    assert any(
        kind == "warning" and "Safe action generation failed" in message
        for kind, message in fake_st.messages
    )


def test_display_lab_tab_nonlocked_delete_confirm_and_cancel_paths(monkeypatch, tmp_path):
    removed: list[tuple[str, str, str, str]] = []

    def _configure(fake_st):
        monkeypatch.setattr(pipeline_lab, "st", fake_st)
        monkeypatch.setattr(pipeline_lab, "code_editor", lambda *_args, **_kwargs: None)
        monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
        monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
        monkeypatch.setattr(pipeline_lab, "_is_valid_runtime_root", lambda raw: bool(raw))
        monkeypatch.setattr(pipeline_lab, "get_existing_snippets", lambda *_args, **_kwargs: {})
        monkeypatch.setattr(pipeline_lab, "get_custom_buttons", lambda: [])
        monkeypatch.setattr(pipeline_lab, "get_info_bar", lambda: {})
        monkeypatch.setattr(pipeline_lab, "get_css_text", lambda: {})

    deps = _make_lab_deps(
        load_all_stages=lambda *_args, **_kwargs: [{"D": "", "Q": "q", "M": "m", "C": "print('a')", "E": ""}],
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (None, None),
        render_pipeline_view=lambda *_args, **_kwargs: None,
        inspect_pipeline_run_lock=lambda *_args, **_kwargs: None,
        capture_pipeline_snapshot=lambda *_args, **_kwargs: {"stages": [{"Q": "q"}]},
        remove_stage=lambda *args, **_kwargs: removed.append(tuple(str(arg) for arg in args[:4])),
    )
    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={}, app="flight_telemetry_project")

    cancel_st = _FakeStreamlit(
        {"demo": [0, "", "", "", "", "", 0], "demo__run_sequence": [0], "demo_confirm_delete_0": True},
        buttons={"demo_delete_cancel_0": True},
        multiselects={"demo_run_sequence_widget": [0]},
    )
    _configure(cancel_st)
    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)
    assert "demo_confirm_delete_0" not in cancel_st.session_state

    delete_st = _FakeStreamlit(
        {"demo": [0, "", "", "", "", "", 0], "demo__run_sequence": [0], "demo_confirm_delete_0": True},
        buttons={"demo_delete_confirm_0": True},
        multiselects={"demo_run_sequence_widget": [0]},
    )
    _configure(delete_st)
    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)
    assert removed
    assert any(kind == "rerun" and message == "called" for kind, message in delete_st.messages)


def test_display_lab_tab_overlay_paths_cover_same_sig_none_text_and_entry_runtime(monkeypatch, tmp_path):
    save_calls: list[tuple[tuple, dict]] = []

    def _configure(fake_st):
        monkeypatch.setattr(pipeline_lab, "st", fake_st)
        monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
        monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
        monkeypatch.setattr(pipeline_lab, "_is_valid_runtime_root", lambda raw: bool(raw))
        monkeypatch.setattr(pipeline_lab, "get_existing_snippets", lambda *_args, **_kwargs: {})
        monkeypatch.setattr(pipeline_lab, "get_custom_buttons", lambda: [])
        monkeypatch.setattr(pipeline_lab, "get_info_bar", lambda: {})
        monkeypatch.setattr(pipeline_lab, "get_css_text", lambda: {})

    deps = _make_lab_deps(
        load_all_stages=lambda *_args, **_kwargs: [{"D": "", "Q": "q", "M": "m", "C": "print('seed')", "E": "", "R": ""}],
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (None, None),
        render_pipeline_view=lambda *_args, **_kwargs: None,
        inspect_pipeline_run_lock=lambda *_args, **_kwargs: None,
        save_stage=lambda *args, **kwargs: save_calls.append((args, kwargs)),
        force_persist_stage=lambda *_args, **_kwargs: None,
        bump_history_revision=lambda *_args, **_kwargs: None,
    )
    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={}, app="flight_telemetry_project")

    repeat_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 0],
            "demo__run_sequence": [0],
            "demo_overlay_sig_0": ("save", "print('repeat')"),
        },
        multiselects={"demo_run_sequence_widget": [0]},
    )
    _configure(repeat_st)
    monkeypatch.setattr(
        pipeline_lab,
        "code_editor",
        lambda *_args, **_kwargs: {"text": "print('repeat')", "type": "save"},
    )
    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)
    assert save_calls == []

    none_text_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 0],
            "demo__run_sequence": [0],
        },
        multiselects={"demo_run_sequence_widget": [0]},
    )
    _configure(none_text_st)
    monkeypatch.setattr(
        pipeline_lab,
        "code_editor",
        lambda *_args, **_kwargs: {"text": None, "type": "save"},
    )
    none_text_deps = _make_lab_deps(
        load_all_stages=lambda *_args, **_kwargs: [{"D": "", "Q": "q", "M": "m", "C": "print('fallback')", "E": "", "R": ""}],
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (None, None),
        render_pipeline_view=lambda *_args, **_kwargs: None,
        inspect_pipeline_run_lock=lambda *_args, **_kwargs: None,
        save_stage=lambda *args, **kwargs: save_calls.append((args, kwargs)),
        force_persist_stage=lambda *_args, **_kwargs: None,
        bump_history_revision=lambda *_args, **_kwargs: None,
    )
    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, none_text_deps)
    assert save_calls[-1][0][1][3] == "print('fallback')"

    runtime_root = tmp_path / "runtime"
    (runtime_root / ".venv").mkdir(parents=True)
    run_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 0],
            "demo__run_sequence": [0],
        },
        multiselects={"demo_run_sequence_widget": [0]},
    )
    _configure(run_st)
    monkeypatch.setattr(
        pipeline_lab,
        "code_editor",
        lambda *_args, **_kwargs: {"text": "print('overlay run')", "type": "run"},
    )
    run_deps = _make_lab_deps(
        load_all_stages=lambda *_args, **_kwargs: [{"D": "", "Q": "q", "M": "m", "C": "print('seed')", "E": str(runtime_root), "R": "custom.engine"}],
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (None, None),
        render_pipeline_view=lambda *_args, **_kwargs: None,
        inspect_pipeline_run_lock=lambda *_args, **_kwargs: None,
        get_run_placeholder=lambda *_args, **_kwargs: None,
    )
    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, run_deps)
    assert run_st.session_state["demo__venv_map"][0] == str(runtime_root)
    assert run_st.session_state["demo__engine_map"][0] == "agi.run"


def test_display_lab_tab_ignores_invalid_stages_file_toml(monkeypatch, tmp_path):
    stages_file = tmp_path / "lab_stages.toml"
    stages_file.write_text("not = [valid", encoding="utf-8")
    fake_st = _FakeStreamlit({"demo": [0, "", "", "", "", "", 0]})
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
    monkeypatch.setattr(pipeline_lab, "_is_valid_runtime_root", lambda raw: bool(raw))
    monkeypatch.setattr(pipeline_lab, "get_existing_snippets", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(pipeline_lab, "get_custom_buttons", lambda: [])
    monkeypatch.setattr(pipeline_lab, "get_info_bar", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_css_text", lambda: {})

    deps = _make_lab_deps(
        load_all_stages=lambda *_args, **_kwargs: [],
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (None, None),
        render_pipeline_view=lambda *_args, **_kwargs: None,
    )
    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={}, app="flight_telemetry_project")

    pipeline_lab.display_lab_tab(tmp_path, "demo", stages_file, tmp_path / "flight_telemetry_project", env, deps)

    assert fake_st.session_state["demo"][-1] == 0
    assert any(kind == "info" and "No stages recorded yet" in message for kind, message in fake_st.messages)


def test_display_lab_tab_reseeds_missing_or_blank_editor_state(monkeypatch, tmp_path):
    fake_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 0],
            "demo__run_sequence": [0],
            "demo_stage_init_0": True,
            "demo_code_stage_0": "",
        },
        multiselects={"demo_run_sequence_widget": [0]},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
    monkeypatch.setattr(pipeline_lab, "_is_valid_runtime_root", lambda raw: bool(raw))
    monkeypatch.setattr(pipeline_lab, "get_existing_snippets", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(pipeline_lab, "get_custom_buttons", lambda: [])
    monkeypatch.setattr(pipeline_lab, "get_info_bar", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_css_text", lambda: {})
    monkeypatch.setattr(pipeline_lab, "code_editor", lambda *_args, **_kwargs: None)

    deps = _make_lab_deps(
        load_all_stages=lambda *_args, **_kwargs: [{"D": "", "Q": "fresh q", "M": "m", "C": "print('seed')", "E": ""}],
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (None, None),
        render_pipeline_view=lambda *_args, **_kwargs: None,
        inspect_pipeline_run_lock=lambda *_args, **_kwargs: None,
    )
    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={}, app="flight_telemetry_project")

    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)

    assert fake_st.session_state["demo_q_stage_0"] == "fresh q"
    assert fake_st.session_state["demo_code_stage_0"] == "print('seed')"
    assert fake_st.session_state["demo_ignore_blank_editor_0"] is True


def test_display_lab_tab_reapplies_pending_code_over_existing_editor_state(monkeypatch, tmp_path):
    fake_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 0],
            "demo__run_sequence": [0],
            "demo_stage_init_0": True,
            "demo_code_stage_0": "print('old')",
            "demo_code_stage_0_apply_pending": "print('new')",
        },
        multiselects={"demo_run_sequence_widget": [0]},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
    monkeypatch.setattr(pipeline_lab, "_is_valid_runtime_root", lambda raw: bool(raw))
    monkeypatch.setattr(pipeline_lab, "get_existing_snippets", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(pipeline_lab, "get_custom_buttons", lambda: [])
    monkeypatch.setattr(pipeline_lab, "get_info_bar", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_css_text", lambda: {})
    monkeypatch.setattr(pipeline_lab, "code_editor", lambda *_args, **_kwargs: None)

    deps = _make_lab_deps(
        load_all_stages=lambda *_args, **_kwargs: [{"D": "", "Q": "q", "M": "m", "C": "print('seed')", "E": ""}],
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (None, None),
        render_pipeline_view=lambda *_args, **_kwargs: None,
        inspect_pipeline_run_lock=lambda *_args, **_kwargs: None,
    )
    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={}, app="flight_telemetry_project")

    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)

    assert fake_st.session_state["demo_code_stage_0"] == "print('new')"
    assert fake_st.session_state["demo_editor_resync_sig_0"] == "print('new')"


def test_display_lab_tab_overlay_blank_editor_keeps_existing_code(monkeypatch, tmp_path):
    fake_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 0],
            "demo__run_sequence": [0],
            "demo_stage_init_0": True,
            "demo_code_stage_0": "print('keep')",
            "demo_ignore_blank_editor_0": True,
        },
        multiselects={"demo_run_sequence_widget": [0]},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
    monkeypatch.setattr(pipeline_lab, "_is_valid_runtime_root", lambda raw: bool(raw))
    monkeypatch.setattr(pipeline_lab, "get_existing_snippets", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(pipeline_lab, "get_custom_buttons", lambda: [])
    monkeypatch.setattr(pipeline_lab, "get_info_bar", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_css_text", lambda: {})
    monkeypatch.setattr(
        pipeline_lab,
        "code_editor",
        lambda *_args, **_kwargs: {"text": "", "type": None},
    )

    deps = _make_lab_deps(
        load_all_stages=lambda *_args, **_kwargs: [{"D": "", "Q": "q", "M": "m", "C": "print('keep')", "E": ""}],
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (None, None),
        render_pipeline_view=lambda *_args, **_kwargs: None,
        inspect_pipeline_run_lock=lambda *_args, **_kwargs: None,
    )
    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={}, app="flight_telemetry_project")

    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)

    assert fake_st.session_state["demo_code_stage_0"] == "print('keep')"
    assert "demo_ignore_blank_editor_0" not in fake_st.session_state


def test_display_lab_tab_overlay_run_uses_entry_runtime_and_default_engine(monkeypatch, tmp_path):
    runtime_root = tmp_path / "runtime"
    (runtime_root / ".venv").mkdir(parents=True)
    fake_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 0],
            "demo__run_sequence": [0],
        },
        selectboxes={"demo_venv_0": "Use AGILAB environment"},
        multiselects={"demo_run_sequence_widget": [0]},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
    monkeypatch.setattr(pipeline_lab, "_is_valid_runtime_root", lambda raw: bool(raw))
    monkeypatch.setattr(pipeline_lab, "get_existing_snippets", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(pipeline_lab, "get_custom_buttons", lambda: [])
    monkeypatch.setattr(pipeline_lab, "get_info_bar", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_css_text", lambda: {})
    monkeypatch.setattr(
        pipeline_lab,
        "code_editor",
        lambda *_args, **_kwargs: {"text": "print('overlay run')", "type": "run"},
    )

    deps = _make_lab_deps(
        load_all_stages=lambda *_args, **_kwargs: [{"D": "", "Q": "q", "M": "m", "C": "print('seed')", "E": str(runtime_root), "R": ""}],
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (None, None),
        render_pipeline_view=lambda *_args, **_kwargs: None,
        inspect_pipeline_run_lock=lambda *_args, **_kwargs: None,
        get_run_placeholder=lambda *_args, **_kwargs: None,
    )
    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={}, app="flight_telemetry_project")

    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)

    assert fake_st.session_state["demo__venv_map"][0] == str(runtime_root)
    assert fake_st.session_state["demo__engine_map"][0] == "agi.run"


def test_display_lab_tab_overlay_run_uses_active_app_for_agi_engine(monkeypatch, tmp_path):
    active_runtime = tmp_path / "active_runtime"
    (active_runtime / ".venv").mkdir(parents=True)
    fake_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 0],
            "demo__run_sequence": [0],
        },
        selectboxes={"demo_venv_0": "Use AGILAB environment"},
        multiselects={"demo_run_sequence_widget": [0]},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
    monkeypatch.setattr(pipeline_lab, "_is_valid_runtime_root", lambda raw: bool(raw))
    monkeypatch.setattr(pipeline_lab, "get_existing_snippets", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(pipeline_lab, "get_custom_buttons", lambda: [])
    monkeypatch.setattr(pipeline_lab, "get_info_bar", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_css_text", lambda: {})
    monkeypatch.setattr(
        pipeline_lab,
        "code_editor",
        lambda *_args, **_kwargs: {"text": "print('overlay run')", "type": "run"},
    )

    deps = _make_lab_deps(
        load_all_stages=lambda *_args, **_kwargs: [{"D": "", "Q": "q", "M": "m", "C": "print('seed')", "E": "", "R": "agi.custom"}],
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (None, None),
        render_pipeline_view=lambda *_args, **_kwargs: None,
        inspect_pipeline_run_lock=lambda *_args, **_kwargs: None,
        get_run_placeholder=lambda *_args, **_kwargs: None,
    )
    env = SimpleNamespace(active_app=active_runtime, envars={}, app="flight_telemetry_project")

    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)

    assert fake_st.session_state["lab_selected_venv"] == str(active_runtime)
    assert fake_st.session_state["demo__engine_map"][0] == "agi.custom"


def test_display_lab_tab_preserves_deselection_across_reruns_and_reload(monkeypatch, tmp_path):
    class _FormattingStreamlit(_FakeStreamlit):
        def multiselect(self, _label, options, key=None, format_func=None, help=None):
            if format_func is not None:
                self.messages.extend(("formatted", str(format_func(option))) for option in options)
            return super().multiselect(_label, options, key=key, format_func=format_func, help=help)

    fake_st = _FormattingStreamlit(
        {
            "demo": [0, "", "", "", "", "", 0],
            "demo__run_sequence": [0],
            "demo_run_sequence_widget": [99],
        },
        multiselects={"demo_run_sequence_widget": []},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
    monkeypatch.setattr(pipeline_lab, "_is_valid_runtime_root", lambda raw: bool(raw))
    monkeypatch.setattr(pipeline_lab, "get_existing_snippets", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(pipeline_lab, "get_custom_buttons", lambda: [])
    monkeypatch.setattr(pipeline_lab, "get_info_bar", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_css_text", lambda: {})
    monkeypatch.setattr(pipeline_lab, "code_editor", lambda *_args, **_kwargs: None)

    deps = _make_lab_deps(
        load_all_stages=lambda *_args, **_kwargs: [{"D": "", "Q": "q", "M": "m", "C": "print('seed')", "E": ""}],
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (None, None),
        render_pipeline_view=lambda *_args, **_kwargs: None,
        inspect_pipeline_run_lock=lambda *_args, **_kwargs: None,
    )
    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={}, app="flight_telemetry_project")

    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)

    assert fake_st.session_state["demo__run_sequence"] == []
    assert any(kind == "formatted" and message.startswith("Stage 1") for kind, message in fake_st.messages)


    for reload_preferences in (False, True):
        if reload_preferences:
            fake_st.session_state.pop("demo__run_sequence")
            fake_st.session_state.pop("demo_run_sequence_widget")
        pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)
        assert fake_st.session_state["demo__run_sequence"] == []
        assert any(kind in {"warning", "caption", "info"} and "No stages selected" in message for kind, message in fake_st.messages)


def test_display_lab_tab_appends_custom_initial_runtime_label(monkeypatch, tmp_path):
    custom_runtime = str(tmp_path / "custom-runtime")
    fake_st = _FakeStreamlit(
        {
            "demo": [0, "", "", "", "", "", 0],
            "demo__run_sequence": [0],
            "demo_stage_init_0": True,
            "demo_venv_0": custom_runtime,
        },
        multiselects={"demo_run_sequence_widget": [0]},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda _env: [])
    monkeypatch.setattr(pipeline_lab, "normalize_runtime_path", lambda raw: str(raw) if raw else "")
    monkeypatch.setattr(pipeline_lab, "_is_valid_runtime_root", lambda raw: bool(raw))
    monkeypatch.setattr(pipeline_lab, "get_existing_snippets", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(pipeline_lab, "get_custom_buttons", lambda: [])
    monkeypatch.setattr(pipeline_lab, "get_info_bar", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_css_text", lambda: {})
    monkeypatch.setattr(pipeline_lab, "code_editor", lambda *_args, **_kwargs: None)

    deps = _make_lab_deps(
        load_all_stages=lambda *_args, **_kwargs: [{"D": "", "Q": "q", "M": "m", "C": "print('seed')", "E": ""}],
        load_pipeline_conceptual_dot=lambda *_args, **_kwargs: (None, None),
        render_pipeline_view=lambda *_args, **_kwargs: None,
        inspect_pipeline_run_lock=lambda *_args, **_kwargs: None,
    )
    env = SimpleNamespace(active_app=tmp_path / "flight_telemetry_project", envars={}, app="flight_telemetry_project")

    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "flight_telemetry_project", env, deps)

    assert fake_st.session_state["demo_venv_0"] == custom_runtime


def test_safe_action_pin_stage_update_rewrites_to_canonical_safe_action_code():
    contract = {
        "schema_version": 1,
        "kind": "agilab.generated_dataframe_actions",
        "actions": [{"action": "select_columns", "columns": ["x"]}],
    }
    entry = {
        pipeline_lab.STAGE_GENERATION_MODE_FIELD: pipeline_lab.GENERATION_MODE_SAFE_ACTIONS,
        pipeline_lab.STAGE_ACTION_CONTRACT_FIELD: contract,
    }

    code, fields = pipeline_lab.safe_action_pin_stage_update(
        entry,
        code_current="# user edit\n",
        pinned=True,
    )

    assert fields[pipeline_lab.STAGE_SAFE_ACTION_PINNED_FIELD] is True
    assert fields[pipeline_lab.STAGE_ACTION_CONTRACT_FIELD]["actions"][0]["action"] == "select_columns"
    assert code == pipeline_lab.safe_action_contract_stage_code(fields[pipeline_lab.STAGE_ACTION_CONTRACT_FIELD])
    assert "This stage is not raw model Python." in code
    assert "# user edit" not in code


def test_safe_action_pin_stage_update_unpins_without_rewriting_code_and_rejects_python_snippets():
    contract = {
        "schema_version": 1,
        "kind": "agilab.generated_dataframe_actions",
        "actions": [{"action": "select_columns", "columns": ["x"]}],
    }
    entry = {
        pipeline_lab.STAGE_GENERATION_MODE_FIELD: pipeline_lab.GENERATION_MODE_SAFE_ACTIONS,
        pipeline_lab.STAGE_ACTION_CONTRACT_FIELD: contract,
    }

    code, fields = pipeline_lab.safe_action_pin_stage_update(
        entry,
        code_current="# reviewed custom display edit\n",
        pinned=False,
    )

    assert code == "# reviewed custom display edit\n"
    assert fields[pipeline_lab.STAGE_SAFE_ACTION_PINNED_FIELD] is False

    with pytest.raises(ValueError, match="Only Safe Action stages"):
        pipeline_lab.safe_action_pin_stage_update(
            {pipeline_lab.STAGE_GENERATION_MODE_FIELD: pipeline_lab.GENERATION_MODE_PYTHON_SNIPPET},
            code_current="print('raw')\n",
            pinned=True,
        )


def test_safe_action_pin_stage_update_rejects_missing_contract():
    with pytest.raises(ValueError, match="validated Safe Action contract"):
        pipeline_lab.safe_action_pin_stage_update(
            {pipeline_lab.STAGE_GENERATION_MODE_FIELD: pipeline_lab.GENERATION_MODE_SAFE_ACTIONS},
            code_current="df = df.copy()\n",
            pinned=True,
        )


def test_safe_action_pin_stage_update_revalidates_contract_against_dataframe_schema():
    contract = {
        "schema_version": 1,
        "kind": "agilab.generated_dataframe_actions",
        "actions": [{"action": "select_columns", "columns": ["missing"]}],
    }
    entry = {
        pipeline_lab.STAGE_GENERATION_MODE_FIELD: pipeline_lab.GENERATION_MODE_SAFE_ACTIONS,
        pipeline_lab.STAGE_ACTION_CONTRACT_FIELD: contract,
    }

    with pytest.raises(Exception, match="unknown dataframe column"):
        pipeline_lab.safe_action_pin_stage_update(
            entry,
            code_current="df = df.copy()\n",
            pinned=True,
            dataframe=pipeline_lab.pd.DataFrame({"present": [1]}),
        )


def test_safe_action_pin_stage_update_records_schema_hash_for_valid_dataframe():
    contract = {
        "schema_version": 1,
        "kind": "agilab.generated_dataframe_actions",
        "actions": [{"action": "select_columns", "columns": ["x"]}],
    }
    entry = {
        pipeline_lab.STAGE_GENERATION_MODE_FIELD: pipeline_lab.GENERATION_MODE_SAFE_ACTIONS,
        pipeline_lab.STAGE_ACTION_CONTRACT_FIELD: contract,
    }

    _code, fields = pipeline_lab.safe_action_pin_stage_update(
        entry,
        code_current="df = df.copy()\n",
        pinned=True,
        dataframe=pipeline_lab.pd.DataFrame({"x": [1]}),
    )

    assert fields[pipeline_lab.STAGE_DATAFRAME_SCHEMA_SHA256_FIELD]
    assert fields[pipeline_lab.STAGE_ACTION_CONTRACT_SHA256_FIELD]


@pytest.mark.parametrize("contents", ["not-json", "[]", "null", "{}"])
def test_automation_manifest_summary_ignores_absent_or_empty_evidence(monkeypatch, tmp_path, contents):
    path = tmp_path / "automation-evidence.json"
    path.write_text(contents)
    fake_st = _FakeStreamlit()
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    pipeline_lab._render_pipeline_automation_manifest_summary(str(path), key_prefix="summary")
    pipeline_lab._render_pipeline_automation_manifest_summary(str(tmp_path / "missing.json"), key_prefix="missing")
    assert fake_st.messages == []
    assert pipeline_lab._load_pipeline_automation_manifest("") is None


@pytest.mark.parametrize("show_outputs", [False, True])
@pytest.mark.parametrize("graph", ["", "digraph pipeline { prepare -> train; }"])
def test_automation_manifest_summary_exposes_recorded_evidence_on_request(
    monkeypatch, tmp_path, show_outputs, graph
):
    manifest = {
        "schema": pipeline_lab._pipeline_run_controls_module.PIPELINE_AUTOMATION_SCHEMA,
        "status": "failed", "profile": "balanced", "max_workers": 2,
        "duration_seconds": 65.5, "waves": [[0], [1, 2]], "error": "training failed",
        "summary": {"stage_count": 3, "executed": 2, "skipped": 1, "failed": 1},
        "dependency_graph_dot": graph,
        "stages": [
            {"stage_index": 0, "status": "passed", "outputs": [
                {"spec": "features.csv", "exists": True, "is_file": True,
                 "size_bytes": 12, "sha256_status": "ok", "sha256": "a" * 64,
                 "path": "artifacts/features.csv"},
                {"spec": "large.bin", "exists": True, "is_file": True,
                 "sha256_status": "too_large"},
            ]},
            {"stage_index": 1, "status": "failed", "outputs": [
                {"spec": "model.bin", "exists": False},
            ]},
        ],
    }
    path = tmp_path / "automation-evidence.json"
    path.write_text(json.dumps(manifest))
    before = path.read_bytes()
    fake_st = _FakeStreamlit(checkboxes={
        "summary_automation_manifest_outputs": show_outputs,
        "summary_automation_manifest_graph": True,
    })
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    tables = []
    monkeypatch.setattr(pipeline_lab, "render_paginated_dataframe",
                        lambda _st, frame, **kwargs: tables.append((frame, kwargs)))
    pipeline_lab._render_pipeline_automation_manifest_summary(str(path), key_prefix="summary")
    metrics = {text for kind, text in fake_st.messages if kind == "metric"}
    assert {
        "Status=failed", "Schema=current", "Profile=balanced", "Workers=2",
        "Waves=2", "Duration=1m 5.5s", "Stages=3", "Executed=2", "Skipped=1",
        "Failed=1", "Outputs=3", "Existing=2", "Hashed=1", "Too large=1",
    } <= metrics
    assert ("error", "Run error: training failed") in fake_st.messages
    assert ("caption", "Declared outputs missing in latest manifest: 1") in fake_st.messages
    assert ("caption", "Waves: 0 -> 1 + 2") in fake_st.messages
    assert bool(tables) is show_outputs
    if show_outputs:
        frame, options = tables[0]
        assert frame["spec"].tolist() == ["features.csv", "large.bin", "model.bin"]
        assert frame["exists"].tolist() == [True, True, False]
        assert options["key"] == "summary_automation_manifest_outputs_table"
    assert fake_st.graphviz_sources == ([graph] if graph else [])
    if not graph:
        assert ("caption", "No dependency graph was recorded in this manifest.") in fake_st.messages
    assert path.read_bytes() == before


def test_automation_manifest_summary_defaults_without_optional_outputs(monkeypatch, tmp_path):
    path = tmp_path / "minimal-automation-evidence.json"
    path.write_text(json.dumps({"status": "passed", "waves": "unavailable"}))
    fake_st = _FakeStreamlit()
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    pipeline_lab._render_pipeline_automation_manifest_summary(str(path), key_prefix="minimal")
    metrics = {text for kind, text in fake_st.messages if kind == "metric"}
    assert {"Status=passed", "Schema=unknown", "Profile=balanced", "Workers=1",
            "Waves=0", "Duration=unknown", "Stages=0"} <= metrics
    assert not fake_st.graphviz_sources
    assert not any(label == "Show output evidence" for label, _ in fake_st.checkbox_calls)

@pytest.mark.parametrize("outcome", ["unselected", "success", "token_conflict", "state_conflict", "no_tokens"])
def test_durable_runner_recovery_uses_exact_token_and_never_dispatches(outcome, monkeypatch, tmp_path):
    state = {
        "summary": {}, "source": {}, "units": [], "artifacts": [],
        "active_execution": {"attempt_id": "attempt-7", "unit_tokens": {"alpha": "exact-token"}},
    }
    if outcome == "no_tokens":
        state["active_execution"]["unit_tokens"] = None
    clicked = outcome not in {"unselected", "no_tokens"}
    key = "recover_global_runner_recover_" + pipeline_lab._multi_app_dag_source_token("exact-token")
    fake_st = _FakeStreamlit(buttons={key: clicked})
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    recovered = []

    class Engine:
        def real_run_support(self, state):
            return SimpleNamespace(supported=True, message="", status="Executable", adapter="test")

        def recover_execution_attempt_transaction(self, actual_state, **kwargs):
            assert actual_state is state
            recovered.append(kwargs)
            if outcome == "token_conflict":
                raise pipeline_lab.RunnerStateAttemptConflictError(
                    tmp_path / "state.json", expected_attempt_id="attempt-7", actual_attempt_id="attempt-8"
                )
            if outcome == "state_conflict":
                raise pipeline_lab.RunnerStateConflictError(
                    tmp_path / "state.json", expected_revision="old", actual_revision="new"
                )

    pipeline_lab._render_global_runner_state_view(
        state=state, state_path=tmp_path / "state.json", dag_path=None,
        dag_engine=Engine(), repo_root=tmp_path, index_page_str="recover",
    )
    assert any("final outcome is unknown" in message for _, message in fake_st.messages)
    assert not any(label in {"Run next stage", "Run ready stages", "Preview next ready step"}
                   for label, _ in fake_st.button_calls)
    assert recovered == ([{"unit_id": "alpha", "idempotency_token": "exact-token"}] if clicked else [])
    if outcome == "success":
        assert any(kind == "success" and "Prepare this stage's retry explicitly" in message for kind, message in fake_st.messages)
    elif outcome.endswith("conflict"):
        assert any("recovery token changed" in message for _, message in fake_st.messages)
        assert not any(kind == "success" for kind, _ in fake_st.messages)
    assert (("rerun", "called") in fake_st.messages) is clicked


@pytest.mark.parametrize("action", ["run_next_stage", "run_ready_stages", "dispatch_next"])
def test_runner_state_conflict_during_actions_reload_without_success(action, monkeypatch, tmp_path):
    state = {"summary": {}, "source": {}, "units": [], "artifacts": []}
    fake_st = _FakeStreamlit(buttons={f"conflict_global_runner_{action}": True})
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    calls = []

    class Engine:
        def real_run_support(self, state):
            return SimpleNamespace(supported=True, message="", status="Executable", adapter="test")

        def fail(self, state, **kwargs):
            calls.append(kwargs)
            raise pipeline_lab.RunnerStateConflictError(
                tmp_path / "state.json", expected_revision="old", actual_revision="new"
            )

        run_next_controlled_stage_transaction = fail
        run_ready_controlled_stages_transaction = fail
        dispatch_next_runnable_transaction = fail

    pipeline_lab._render_global_runner_state_view(
        state=state, state_path=tmp_path / "state.json", dag_path=None,
        dag_engine=Engine(), repo_root=tmp_path, index_page_str="conflict",
    )
    assert len(calls) == 1
    assert any("Workflow state changed in another session" in message for _, message in fake_st.messages)
    assert ("rerun", "called") in fake_st.messages
    assert not any(kind == "success" for kind, _ in fake_st.messages)


@pytest.mark.parametrize("action", ["run_next_stage", "run_ready_stages"])
def test_runner_actions_stop_for_required_recovery_without_rerun(action, monkeypatch, tmp_path):
    fake_st = _FakeStreamlit(buttons={f"recovery_global_runner_{action}": True})
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    class Engine:
        def real_run_support(self, state):
            return SimpleNamespace(supported=True, message="", status="Executable", adapter="test")

        def fail(self, state, **kwargs):
            raise pipeline_lab.RunnerStateRecoveryRequiredError(tmp_path / "state.json", attempt_id="attempt-7")

        run_next_controlled_stage_transaction = fail
        run_ready_controlled_stages_transaction = fail

    pipeline_lab._render_global_runner_state_view(
        state={"summary": {}, "source": {}, "units": [], "artifacts": []},
        state_path=tmp_path / "state.json", dag_path=None,
        dag_engine=Engine(), repo_root=tmp_path, index_page_str="recovery",
    )
    assert any("active workflow attempt must be recovered" in message for _, message in fake_st.messages)
    assert not any(kind in {"success", "rerun", "error"} for kind, _ in fake_st.messages)

@pytest.mark.parametrize("lines, lock, expected", [
    (["Run workflow completed"], None, "complete"),
    (["Run workflow completed", "Command failed"], {"is_stale": True}, "failed"),
    (["Traceback: failure"], {"is_stale": False}, "running"),
    ([], {"is_stale": True}, ""),
    (["Traceback old"] + ["recent progress"] * 25, None, ""),
])
def test_pipeline_recovered_log_status_uses_current_lock_and_recent_tail(lines, lock, expected):
    assert pipeline_lab._infer_pipeline_page_log_status(lines, lock) == expected


def test_pipeline_log_hydration_preserves_live_session_logs_and_explicit_failure(tmp_path, monkeypatch):
    disk_log = tmp_path / "pipeline_saved.log"
    disk_log.write_text("Run workflow completed\n", encoding="utf-8")
    monkeypatch.setattr(pipeline_lab, "_workflow_run_log_dir", lambda env: tmp_path)
    state = {
        "page__run_logs": ("in-memory progress", "Command failed"),
        "page__last_run_log_file": str(disk_log),
        "page__last_run_status": "failed",
    }
    result = pipeline_lab._hydrate_pipeline_page_run_state_from_disk("page", object(), state, None)
    assert result == {"lock_state": None, "log_file": str(disk_log), "loaded_lines": 0, "status": "failed"}
    assert state["page__run_logs"] == ("in-memory progress", "Command failed")
    assert "page__run_state_hydrated_notice" not in state


def test_pipeline_log_hydration_reconnects_to_lock_owned_log_before_newer_unrelated_log(tmp_path, monkeypatch):
    owned_log = tmp_path / "run_owned.log"
    owned_log.write_text("line 1\nline 2\n", encoding="utf-8")
    unrelated_log = tmp_path / "pipeline_other.log"
    unrelated_log.write_text("Command failed\n", encoding="utf-8")
    monkeypatch.setattr(pipeline_lab, "_workflow_run_log_dir", lambda env: tmp_path)
    lock = {"is_stale": False, "payload": {"log_file_path": str(owned_log)}}
    state = {}
    result = pipeline_lab._hydrate_pipeline_page_run_state_from_disk("page", object(), state, lambda env: lock)
    assert result["log_file"] == str(owned_log)
    assert result["status"] == "running"
    assert result["loaded_lines"] == 2
    assert state["page__run_logs"] == ["line 1", "line 2"]
    assert "Reconnected" in state["page__run_state_hydrated_notice"]


@pytest.mark.parametrize("lock", [None, [], {}, {"payload": []}, {"payload": {}}, {"payload": {"log_file_path": "/nonexistent/agilab-test-only.log"}}])
def test_pipeline_log_recovery_ignores_incomplete_or_stale_log_references(lock):
    assert pipeline_lab._pipeline_page_log_from_lock(lock) is None


@pytest.mark.parametrize("populated", [False, True])
def test_workflow_cockpit_displays_preflight_blockers_and_evidence_from_local_artifacts(populated, tmp_path, monkeypatch):
    import inspect

    render = inspect.unwrap(pipeline_lab._render_workflow_cockpit)
    fake_st = _FakeStreamlit()
    fake_st.tabs = lambda labels: [_Ctx(fake_st) for _ in labels]
    monkeypatch.setitem(render.__globals__, "st", fake_st)
    monkeypatch.setitem(render.__globals__, "_workflow_cockpit_roots", lambda *_a: [tmp_path])
    monkeypatch.setitem(render.__globals__, "_workflow_cockpit_input_roots", lambda *_a: [tmp_path])
    monkeypatch.setitem(render.__globals__, "_workflow_cockpit_pandas_paths", lambda: [tmp_path])
    tables = {}
    monkeypatch.setitem(render.__globals__, "render_paginated_dataframe",
                        lambda _st, data, **kwargs: tables.setdefault(kwargs["key"], data))
    stages = []
    manifest_path = ""
    if populated:
        (tmp_path / "model.pkl").write_bytes(b"opaque model")
        (tmp_path / "risky.py").write_text("import pandas as pd\ndf['x'][0] = 3\n", encoding="utf-8")
        manifest = tmp_path / "manifest.json"
        manifest.write_text(json.dumps({"status": "success", "outputs": [
            {"exists": True, "sha256": "a" * 64}
        ]}), encoding="utf-8")
        manifest_path = str(manifest)
        stages = [
            {"id": "train", "R": "runpy", "inputs": ["missing.csv"], "outputs": ["trained.pkl"]},
            {"id": "evaluate", "deps": ["train"], "R": "agi.run", "outputs": ["scores.json"]},
        ]
    render(
        key_prefix="contract", env=SimpleNamespace(), lab_dir=tmp_path,
        stages_file=tmp_path / "lab_stages.toml", stages=stages,
        sequence=list(range(len(stages))), waves=[[0], [1]] if populated else [],
        stage_ids_by_idx={0: "train", 1: "evaluate"} if populated else {},
        deps_by_stage_id={"train": [], "evaluate": ["train"]} if populated else {},
        manifest_path=manifest_path, dependency_error="dependency cycle" if populated else None,
    )
    if populated:
        assert any(kind == "error" and "Autopilot blocked" in message for kind, message in fake_st.messages)
        assert any("Positive evidence" in message for _, message in fake_st.messages)
        assert any("Risk categories" in message for _, message in fake_st.messages)
        assert {"contract_cockpit_autopilot_blockers", "contract_cockpit_autopilot_warnings",
                "contract_cockpit_models", "contract_cockpit_data", "contract_cockpit_pandas"} <= set(tables)
    else:
        assert any("No declared data paths" in message for _, message in fake_st.messages)
        assert any("No model artifacts" in message for _, message in fake_st.messages)
        assert any(kind == "success" and "No pandas" in message for kind, message in fake_st.messages)


def test_invalid_evidence_graph_shows_issues_and_inspectable_rows_without_writing(tmp_path, monkeypatch):
    fake_st = _FakeStreamlit()
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    tables = {}
    monkeypatch.setattr(pipeline_lab, "render_paginated_dataframe",
                        lambda _st, data, **kwargs: tables.setdefault(kwargs["key"], data))
    graph = tmp_path / "workflow-evidence-graph.json"
    graph.write_text(json.dumps({
        "schema": "unsupported", "summary": [],
        "nodes": [{"id": "n", "kind": "artifact", "label": "output"}],
        "edges": [{"source": "n", "target": "absent", "kind": "produced"}],
    }), encoding="utf-8")
    before = graph.read_bytes()
    pipeline_lab._render_workflow_evidence_graph(graph)
    assert any(kind == "warning" for kind, _ in fake_st.messages)
    assert any("nodes" in key for key in tables)
    assert any("edges" in key for key in tables)
    assert graph.read_bytes() == before
    pipeline_lab._render_workflow_evidence_graph(tmp_path / "missing.json")
    assert any("does not exist" in message for _, message in fake_st.messages)


def test_multi_app_readiness_view_exposes_blocked_plan_and_next_action(monkeypatch):
    fake_st = _FakeStreamlit()
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    state = {"summary": {"unit_count": 1, "blocked_unit_ids": ["a"]},
             "units": [{"id": "a", "dispatch_status": "blocked", "deps": ["missing"]}]}
    pipeline_lab._render_multi_app_dag_readiness(state)
    assert ("markdown", "**Plan readiness**") in fake_st.messages
    assert any("Next action:" in message for _, message in fake_st.messages)
    assert any("Run mode:" in message for _, message in fake_st.messages)


@pytest.mark.parametrize("action", ["save_automation_settings", "suggest_stage_dependencies", "save_stage_dependencies"])
def test_workflow_dependency_controls_persist_only_reviewed_changes(action, tmp_path, monkeypatch):
    stages = [
        {"id": "train", "Q": "Train", "C": "print('train')", "outputs": ["out/model"]},
        {"id": "evaluate", "Q": "Evaluate", "C": "load('out/model')", "inputs": ["out/model"]},
    ]
    fake_st = _FakeStreamlit(
        {"demo": [0, "", "", "", "", "", 0],
         "demo__pipeline_stage_deps": "corrupt",
         "demo__pipeline_deps_evaluate": ["train"]},
        buttons={f"demo_{action}": True},
    )
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    monkeypatch.setattr(pipeline_lab, "code_editor", lambda *_a, **_k: None)
    monkeypatch.setattr(pipeline_lab, "get_custom_buttons", lambda: [])
    monkeypatch.setattr(pipeline_lab, "get_info_bar", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_css_text", lambda: {})
    monkeypatch.setattr(pipeline_lab, "get_available_virtualenvs", lambda env: [])
    monkeypatch.setattr(pipeline_lab, "get_existing_snippets", lambda *_a, **_k: {})
    automation = []
    monkeypatch.setattr(pipeline_lab, "_persist_automation_preferences",
                        lambda module, path, settings, **kwargs: automation.append(settings))
    persisted = []
    reruns = []
    bumps = []
    deps = _make_lab_deps(
        load_all_stages=lambda *_a, **_k: stages,
        force_persist_stage=lambda module, path, index, entry: persisted.append((index, entry)),
        rerun_fragment_or_app=lambda: reruns.append(True),
        bump_history_revision=lambda: bumps.append(True),
    )
    env = SimpleNamespace(active_app=tmp_path / "demo_project", envars={}, app="demo_project")
    pipeline_lab.display_lab_tab(tmp_path, "demo", tmp_path / "lab_stages.toml", tmp_path / "demo_project", env, deps)
    assert reruns == [True]
    if action == "save_automation_settings":
        assert len(automation) == 1
        assert set(automation[0]) == {"profile", "max_workers"}
        assert persisted == []
    elif action == "suggest_stage_dependencies":
        assert fake_st.session_state["demo__pipeline_stage_deps"] == {"train": [], "evaluate": ["train"]}
        assert fake_st.session_state["demo__pipeline_deps_evaluate"] == ["train"]
        assert persisted == [] and bumps == []
    else:
        assert [(index, entry["id"], entry["deps"]) for index, entry in persisted] == [
            (0, "train", []), (1, "evaluate", ["train"]),
        ]
        assert bumps == [True]
    assert all("deps" not in entry for entry in stages)


def test_stale_snippet_cleanup_preserves_unrelated_selection_and_refuses_unknown_path_state(tmp_path, monkeypatch):
    stale = tmp_path / "stale.py"
    unrelated = tmp_path / "unrelated.py"
    stale.write_text("stale", encoding="utf-8")
    fake_st = _FakeStreamlit({"snippet_file": str(unrelated)})
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    assert pipeline_lab._stale_snippet_paths_resolved([stale]) is False
    pipeline_lab._clear_selected_stale_snippet([stale])
    assert fake_st.session_state["snippet_file"] == str(unrelated)
    fake_st.session_state["snippet_file"] = str(tmp_path / "." / "stale.py")
    pipeline_lab._clear_selected_stale_snippet([stale])
    assert "snippet_file" not in fake_st.session_state
    pipeline_lab._clear_selected_stale_snippet([stale])
    stale.unlink()
    assert pipeline_lab._stale_snippet_paths_resolved([stale]) is True
    # Corrupt persisted session values must not authorize cleanup completion.
    assert pipeline_lab._stale_snippet_paths_resolved([{"path": "invalid"}]) is False
    assert pipeline_lab._stale_snippet_path_key({"path": "invalid"}) == "{'path': 'invalid'}"
    pipeline_lab._rerun_after_stale_snippet_cleanup(SimpleNamespace())
    assert ("rerun", "called") in fake_st.messages


def test_workflow_cockpit_roots_survive_unavailable_share_methods(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    def unavailable():
        raise OSError("share disconnected")
    env = SimpleNamespace(app="", workflow_data_root_path=unavailable, share_root_path=unavailable, runenv=tmp_path)
    roots = pipeline_lab._workflow_cockpit_input_roots(env, tmp_path, tmp_path / "stages.toml")
    assert roots == [tmp_path, tmp_path / "home" / "localshare" / "agi"]


@pytest.mark.parametrize("project_scope", [False, True])
def test_workflow_graph_concurrent_state_conflict_reruns_before_rendering_stale_state(project_scope, tmp_path, monkeypatch):
    fake_st = _FakeStreamlit({
        "conflict_pipeline_scope": pipeline_lab.PIPELINE_SCOPE_PROJECT if project_scope else pipeline_lab.PIPELINE_SCOPE_MULTI_APP_DAG,
    })
    monkeypatch.setattr(pipeline_lab, "st", fake_st)
    def conflict(*args, **kwargs):
        raise pipeline_lab.RunnerStateConflictError(tmp_path / "state.json", expected_revision="stale", actual_revision="current")
    target = "_load_or_create_pipeline_stages_runner_state" if project_scope else "_load_or_create_global_runner_state"
    monkeypatch.setattr(pipeline_lab, target, conflict)
    monkeypatch.setattr(pipeline_lab, "_render_global_runner_state_view",
                        lambda **kwargs: pytest.fail("stale state must not be rendered"))
    pipeline_lab._render_global_runner_state_panel(
        SimpleNamespace(app="flight_telemetry_project", target="flight_telemetry_project"),
        tmp_path, "conflict", pipeline_stages=[{"C": "print(1)"}] if project_scope else None,
        stages_file=tmp_path / "lab_stages.toml",
    )
    assert any(kind == "warning" and "changed in another session" in message for kind, message in fake_st.messages)
    assert ("rerun", "called") in fake_st.messages
    assert not any(kind == "error" for kind, _ in fake_st.messages)


def test_compressed_pipeline_logs_keep_stage_history_beyond_visible_tail(tmp_path):
    from agilab.environment.log_storage import open_log

    path = tmp_path / "pipeline_saved.log.gz"
    with open_log(path, "xt") as stream:
        stream.write("Running stage 1\nStage 1: engine=runpy runtime=/runtime\n")
        stream.write("progress\n" * 300)
        stream.write("Running stage 2\n")
        stream.flush()
        assert pipeline_lab._latest_pipeline_page_log_file(tmp_path) == path
        assert pipeline_lab._read_pipeline_page_log_tail(path, max_lines=2) == [
            "progress",
            "Running stage 2",
        ]
        state = {
            "page__last_run_log_file": str(path),
            "page__last_run_status": "running",
        }
        lines = pipeline_lab._pipeline_log_lines_from_session("page", state)
        assert "Stage 1: engine=runpy runtime=/runtime" in lines
        assert len(lines) == 303
        evidence = pipeline_lab._pipeline_stages_execution_evidence(
            index_page="page",
            session_state=state,
            stages_file=None,
            stage_count=2,
        )
        assert evidence["completed"] == [0]
        assert evidence["running"] == [1]
    run = tmp_path / "run_saved.log.gz"
    with open_log(run, "xt") as stream:
        stream.write("run complete\n")
    assert pipeline_lab._latest_run_log_file(tmp_path) == run
