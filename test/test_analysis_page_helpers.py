from __future__ import annotations

import asyncio
import contextlib
from contextlib import contextmanager
import importlib.util
import json
import os
import signal
import subprocess
import sys
import threading
import time
import tomllib
import types
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import psutil


pytestmark = pytest.mark.usefixtures("streamlit_loopback_config")

MODULE_PATH = Path("src/agilab/pages/4_ANALYSIS.py")
STATE_MODULE_PATH = Path("src/agilab/analysis_page_state.py")


class _FakeAnalysisTemplateStreamlit:
    query_params: dict[str, str] = {}

    def __init__(self) -> None:
        self.events: list[tuple[str, object]] = []

    def set_page_config(self, **kwargs):
        self.events.append(("set_page_config", kwargs))

    def title(self, value):
        self.events.append(("title", value))

    def info(self, value):
        self.events.append(("info", value))

    def error(self, value):
        self.events.append(("error", value))

    def stop(self):
        raise RuntimeError("streamlit stop")

    def subheader(self, value):
        self.events.append(("subheader", value))

    def caption(self, value):
        self.events.append(("caption", value))

    def warning(self, value):
        self.events.append(("warning", value))

    def success(self, value):
        self.events.append(("success", value))

    def write(self, value):
        self.events.append(("write", value))

    def expander(self, *_args, **_kwargs):
        class _Context:
            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, traceback):
                return False

        return _Context()


def _load_analysis_module():
    spec = importlib.util.spec_from_file_location("agilab_analysis_page_tests", MODULE_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _load_analysis_state_module():
    spec = importlib.util.spec_from_file_location("agilab_analysis_page_state_tests", STATE_MODULE_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_read_config_loads_valid_toml(tmp_path: Path):
    module = _load_analysis_module()
    config_path = tmp_path / "view.toml"
    config_path.write_text('title = "demo"\n', encoding="utf-8")

    assert module._read_config(config_path) == {"title": "demo"}


def test_read_config_reports_invalid_toml(tmp_path: Path, monkeypatch):
    module = _load_analysis_module()
    errors: list[str] = []
    monkeypatch.setattr(module, "st", SimpleNamespace(error=lambda message: errors.append(str(message))))
    config_path = tmp_path / "view.toml"
    config_path.write_text("title = \n", encoding="utf-8")

    assert module._read_config(config_path) == {}
    assert any(message.startswith("Error loading configuration:") for message in errors)


def test_write_config_creates_parent_and_persists_toml(tmp_path: Path):
    module = _load_analysis_module()
    config_path = tmp_path / "nested" / "view.toml"

    module._write_config(config_path, {"title": "demo"})

    data = tomllib.loads(config_path.read_text(encoding="utf-8"))
    assert data == {
        "__meta__": {"schema": "agilab.app_settings.v1", "version": 1},
        "title": "demo",
    }


def test_write_config_preserves_unowned_app_settings_sections(tmp_path: Path):
    module = _load_analysis_module()
    config_path = tmp_path / "app_settings.toml"
    config_path.write_text(
        "[cluster]\ncluster_enabled = false\nuser = \"agi\"\n\n"
        "[pages]\nview_module = [\"old\"]\n",
        encoding="utf-8",
    )

    module._write_config(
        config_path,
        {"pages": {"view_module": ["view_maps"]}},
        keys=module._ANALYSIS_APP_SETTINGS_KEYS,
    )

    payload = tomllib.loads(config_path.read_text(encoding="utf-8"))
    assert payload["cluster"] == {"cluster_enabled": False, "user": "agi"}
    assert payload["pages"] == {"view_module": ["view_maps"]}


def test_write_config_applies_stale_snapshot_leaf_delta_to_latest_table(
    tmp_path: Path,
) -> None:
    module = _load_analysis_module()
    config_path = tmp_path / "app_settings.toml"
    config_path.write_text(
        "[pages]\nview_module = [\"old\"]\n\n"
        "[pages.app_ui]\nentrypoint = \"concurrent.py\"\n",
        encoding="utf-8",
    )
    previous = {
        "pages": {
            "view_module": ["old"],
            "app_ui": {"entrypoint": "stale.py"},
        }
    }
    updated = {
        "pages": {
            "view_module": ["view_maps"],
            "app_ui": {"entrypoint": "stale.py"},
        }
    }

    module._write_config(
        config_path,
        updated,
        keys=module._ANALYSIS_APP_SETTINGS_KEYS,
        previous=previous,
    )

    payload = tomllib.loads(config_path.read_text(encoding="utf-8"))
    assert payload["pages"]["view_module"] == ["view_maps"]
    assert payload["pages"]["app_ui"] == {"entrypoint": "concurrent.py"}


def test_write_config_reports_oserror(tmp_path: Path, monkeypatch):
    module = _load_analysis_module()
    errors: list[str] = []
    monkeypatch.setattr(module, "st", SimpleNamespace(error=lambda message: errors.append(str(message))))

    def _raise_dump(_cfg, _stream):
        raise OSError("disk full")

    monkeypatch.setattr(module.tomli_w, "dump", _raise_dump)
    config_path = tmp_path / "nested" / "view.toml"

    module._write_config(config_path, {"title": "demo"})

    assert errors == ["Error updating configuration: disk full"]


def test_analysis_sidebar_notebook_url_encodes_project_and_path(tmp_path: Path):
    module = _load_analysis_module()
    notebook_path = tmp_path / "flight notebook.ipynb"

    url = module._analysis_sidebar_notebook_url("flight_telemetry_project", notebook_path)

    assert url.startswith("?")
    assert "active_app=flight_telemetry_project" in url
    assert "current_notebook=" in url
    assert "flight+notebook.ipynb" in url or "flight%20notebook.ipynb" in url


def test_discover_project_notebooks_skips_checkpoints_and_sorts(tmp_path: Path):
    module = _load_analysis_module()
    module._NOTEBOOK_DISCOVERY_CACHE.clear()
    project_root = tmp_path / "flight_telemetry_project"
    notebooks_root = project_root / "notebooks"
    (notebooks_root / "extra").mkdir(parents=True)
    (notebooks_root / ".ipynb_checkpoints").mkdir()
    (notebooks_root / "lab_stages.ipynb").write_text("{}", encoding="utf-8")
    (notebooks_root / "extra" / "demo.ipynb").write_text("{}", encoding="utf-8")
    (notebooks_root / ".ipynb_checkpoints" / "lab_stages-checkpoint.ipynb").write_text(
        "{}",
        encoding="utf-8",
    )

    notebooks = module.discover_project_notebooks(project_root)

    assert list(notebooks) == ["extra/demo.ipynb", "lab_stages.ipynb"]
    assert notebooks["lab_stages.ipynb"] == (notebooks_root / "lab_stages.ipynb").resolve()


def test_discover_project_notebooks_prunes_ignored_directories_during_walk(
    tmp_path: Path,
    monkeypatch,
):
    module = _load_analysis_module()
    notebooks_root = tmp_path / "notebooks"
    included = notebooks_root / "included" / "demo.ipynb"
    excluded = notebooks_root / ".venv" / "ignored.ipynb"
    excluded_venv = notebooks_root / "venv" / "ignored.ipynb"
    checkpoint = (
        notebooks_root / ".ipynb_checkpoints" / "demo-checkpoint.ipynb"
    )
    included.parent.mkdir(parents=True)
    excluded.parent.mkdir(parents=True)
    excluded_venv.parent.mkdir(parents=True)
    checkpoint.parent.mkdir(parents=True)
    included.write_text("{}", encoding="utf-8")
    excluded.write_text("{}", encoding="utf-8")
    excluded_venv.write_text("{}", encoding="utf-8")
    checkpoint.write_text("{}", encoding="utf-8")
    original_walk = os.walk
    walked_roots: list[Path] = []

    def guarded_walk(root, *args, **kwargs):
        iterator = original_walk(root, *args, **kwargs)
        for dirpath, dirnames, filenames in iterator:
            walked_roots.append(Path(dirpath))
            yield dirpath, dirnames, filenames
            if Path(dirpath) == notebooks_root:
                assert ".venv" not in dirnames
                assert ".ipynb_checkpoints" not in dirnames
                assert "venv" not in dirnames

    def reject_rglob(*_args, **_kwargs):
        raise AssertionError("notebook discovery must prune with os.walk")

    monkeypatch.setattr(module.os, "walk", guarded_walk)
    monkeypatch.setattr(Path, "rglob", reject_rglob)

    assert module._discover_project_notebooks_uncached(notebooks_root) == {
        "included/demo.ipynb": included.resolve()
    }
    assert excluded.parent not in walked_roots
    assert excluded_venv.parent not in walked_roots
    assert checkpoint.parent not in walked_roots


def test_rename_paths_and_contents_uses_one_tree_snapshot(tmp_path: Path, monkeypatch):
    module = _load_analysis_module()
    bundle_root = tmp_path / "bundle"
    source_file = bundle_root / "old_project" / "old_project.py"
    readme = bundle_root / "README.md"
    source_file.parent.mkdir(parents=True)
    source_file.write_text("from old_project import run\n", encoding="utf-8")
    readme.write_text("Clone old_project.\n", encoding="utf-8")
    original_rglob = Path.rglob
    traversal_count = 0

    def counted_rglob(path: Path, pattern: str, *args, **kwargs):
        nonlocal traversal_count
        if path == bundle_root and pattern == "*":
            traversal_count += 1
        return original_rglob(path, pattern, *args, **kwargs)

    monkeypatch.setattr(Path, "rglob", counted_rglob)

    module._rename_paths_and_contents(
        bundle_root,
        {"old_project": "new_project"},
    )

    renamed_file = bundle_root / "new_project" / "new_project.py"
    assert traversal_count == 1
    assert renamed_file.read_text(encoding="utf-8") == (
        "from new_project import run\n"
    )
    assert readme.read_text(encoding="utf-8") == "Clone new_project.\n"
    assert source_file.exists() is False


def test_rename_paths_and_contents_defers_content_writes_until_renames_succeed(
    tmp_path: Path,
    monkeypatch,
):
    module = _load_analysis_module()
    bundle_root = tmp_path / "bundle"
    source_root = bundle_root / "old_project"
    source_file = source_root / "old_project.py"
    readme = bundle_root / "README.md"
    source_file.parent.mkdir(parents=True)
    source_file.write_text("from old_project import run\n", encoding="utf-8")
    readme.write_text("Clone old_project.\n", encoding="utf-8")
    original_rename = Path.rename

    def fail_parent_rename(path: Path, target: Path):
        if path == source_root:
            raise OSError("parent rename failed")
        return original_rename(path, target)

    monkeypatch.setattr(Path, "rename", fail_parent_rename)

    with pytest.raises(OSError, match="parent rename failed"):
        module._rename_paths_and_contents(
            bundle_root,
            {"old_project": "new_project"},
        )

    partially_renamed_file = source_root / "new_project.py"
    assert partially_renamed_file.read_text(encoding="utf-8") == (
        "from old_project import run\n"
    )
    assert readme.read_text(encoding="utf-8") == "Clone old_project.\n"


def test_rename_paths_and_contents_preserves_destination_collisions(
    tmp_path: Path,
    monkeypatch,
):
    module = _load_analysis_module()
    bundle_root = tmp_path / "bundle"
    source_root = bundle_root / "old_project"
    old_file = source_root / "old_project.py"
    existing_destination = source_root / "new_project.py"
    source_root.mkdir(parents=True)
    old_file.write_text("old_project source\n", encoding="utf-8")
    existing_destination.write_text("old_project destination\n", encoding="utf-8")
    original_rglob = Path.rglob
    traversal_count = 0

    def counted_rglob(path: Path, pattern: str, *args, **kwargs):
        nonlocal traversal_count
        if path == bundle_root and pattern == "*":
            traversal_count += 1
        return original_rglob(path, pattern, *args, **kwargs)

    monkeypatch.setattr(Path, "rglob", counted_rglob)

    module._rename_paths_and_contents(
        bundle_root,
        {"old_project": "new_project"},
    )

    renamed_root = bundle_root / "new_project"
    assert traversal_count == 1
    assert (renamed_root / "old_project.py").read_text(encoding="utf-8") == (
        "new_project source\n"
    )
    assert (renamed_root / "new_project.py").read_text(encoding="utf-8") == (
        "new_project destination\n"
    )


def test_discover_views_uses_cache_until_directory_signature_changes(tmp_path: Path, monkeypatch):
    module = _load_analysis_module()
    module._VIEW_DISCOVERY_CACHE.clear()
    pages_root = tmp_path / "apps-pages"
    pages_root.mkdir()
    first_view = (pages_root / "view_a.py").resolve()
    first_view.write_text("def main(): pass\n", encoding="utf-8")
    calls: list[Path] = []

    def fake_discover(root: Path) -> list[Path]:
        calls.append(root)
        return [path.resolve() for path in sorted(root.glob("*.py"))]

    monkeypatch.setattr(module, "_discover_views_uncached", fake_discover)

    assert module.discover_views(pages_root) == [first_view]
    assert module.discover_views(pages_root) == [first_view]
    assert calls == [pages_root.resolve()]

    second_view = (pages_root / "view_b.py").resolve()
    second_view.write_text("def main(): pass\n", encoding="utf-8")

    assert module.discover_views(pages_root) == [first_view, second_view]
    assert calls == [pages_root.resolve(), pages_root.resolve()]


def test_discover_views_skips_scaffold_templates(tmp_path: Path):
    module = _load_analysis_module()
    module._VIEW_DISCOVERY_CACHE.clear()
    pages_root = tmp_path / "apps-pages"
    real_view_root = pages_root / "view_real" / "src" / "view_real"
    template_root = pages_root / "templates" / "analysis_page_template" / "src" / "view_demo"
    real_view_root.mkdir(parents=True)
    template_root.mkdir(parents=True)
    real_view = (real_view_root / "view_real.py").resolve()
    template_view = (template_root / "view_demo.py").resolve()
    real_view.write_text("def main(): pass\n", encoding="utf-8")
    template_view.write_text("def main(): pass\n", encoding="utf-8")

    assert module.discover_views(pages_root) == [real_view]
    assert module._find_view_entry("templates", pages_root) is None


def test_discover_project_notebooks_uses_cache_until_directory_signature_changes(
    tmp_path: Path,
    monkeypatch,
):
    module = _load_analysis_module()
    module._NOTEBOOK_DISCOVERY_CACHE.clear()
    project_root = tmp_path / "flight_telemetry_project"
    notebooks_root = project_root / "notebooks"
    notebooks_root.mkdir(parents=True)
    templates_root = notebooks_root / "templates"
    templates_root.mkdir()
    first_notebook = (notebooks_root / "lab_stages.ipynb").resolve()
    first_notebook.write_text("{}", encoding="utf-8")
    calls: list[Path] = []

    def fake_discover(root: Path) -> dict[str, Path]:
        calls.append(root)
        return {
            path.resolve().relative_to(root).as_posix(): path.resolve()
            for path in sorted(root.rglob("*.ipynb"), key=lambda item: item.as_posix())
        }

    monkeypatch.setattr(module, "_discover_project_notebooks_uncached", fake_discover)

    assert module.discover_project_notebooks(project_root) == {
        "lab_stages.ipynb": first_notebook,
    }
    assert module.discover_project_notebooks(project_root) == {
        "lab_stages.ipynb": first_notebook,
    }
    assert calls == [notebooks_root.resolve()]

    extra_root = notebooks_root / "extra"
    extra_root.mkdir()
    second_notebook = (extra_root / "demo.ipynb").resolve()
    second_notebook.write_text("{}", encoding="utf-8")
    os.utime(extra_root)

    assert module.discover_project_notebooks(project_root) == {
        "extra/demo.ipynb": second_notebook,
        "lab_stages.ipynb": first_notebook,
    }
    assert calls == [notebooks_root.resolve(), notebooks_root.resolve()]

    template_notebook = (templates_root / "kept.ipynb").resolve()
    template_notebook.write_text("{}", encoding="utf-8")
    os.utime(templates_root)

    assert module.discover_project_notebooks(project_root) == {
        "extra/demo.ipynb": second_notebook,
        "lab_stages.ipynb": first_notebook,
        "templates/kept.ipynb": template_notebook,
    }
    assert calls == [
        notebooks_root.resolve(),
        notebooks_root.resolve(),
        notebooks_root.resolve(),
    ]


def test_configured_notebook_options_filters_unavailable_entries():
    module = _load_analysis_module()

    selected = module._configured_notebook_options(
        ["lab_stages.ipynb", "missing.ipynb", "extra\\demo.ipynb", "lab_stages.ipynb"],
        ["extra/demo.ipynb", "lab_stages.ipynb"],
    )

    assert selected == ["lab_stages.ipynb", "extra/demo.ipynb"]


def test_resolve_discovered_views_skips_broken_entry(tmp_path: Path, monkeypatch):
    module = _load_analysis_module()
    good_view = tmp_path / "good_view.py"
    broken_view = tmp_path / "broken_view.py"
    good_view.write_text("", encoding="utf-8")
    broken_view.write_text("", encoding="utf-8")

    def _fake_root(path: Path):
        if path == broken_view:
            raise OSError("bad path")
        return None

    monkeypatch.setattr(module, "_resolve_page_project_root", _fake_root)
    monkeypatch.setattr(module, "_find_view_entrypoint", lambda path: path)

    resolved = module._resolve_discovered_views([good_view, broken_view])

    assert resolved == {"good_view": good_view}


def test_render_selected_view_route_reports_error(monkeypatch):
    module = _load_analysis_module()
    errors: list[str] = []
    captions: list[str] = []
    code_blocks: list[tuple[str, str | None]] = []
    monkeypatch.setattr(
        module,
        "st",
        SimpleNamespace(
            error=lambda message: errors.append(str(message)),
            caption=lambda message: captions.append(str(message)),
            code=lambda body, language=None: code_blocks.append((str(body), language)),
        ),
    )

    async def _raise_render(_path: Path):
        raise RuntimeError("broken view")

    monkeypatch.setattr(module, "render_view_page", _raise_render)

    handled = asyncio.run(module._render_selected_view_route("/tmp/view.py"))

    assert handled is True
    assert errors == ["Failed to render view: broken view"]
    assert captions == ["Full traceback"]
    assert code_blocks
    assert "RuntimeError: broken view" in code_blocks[0][0]
    assert code_blocks[0][1] == "text"


def test_render_selected_view_route_ignores_main_route():
    module = _load_analysis_module()

    handled = asyncio.run(module._render_selected_view_route("main"))

    assert handled is False


def test_render_view_page_embeds_sidecar_with_streamlit_iframe(tmp_path: Path, monkeypatch):
    module = _load_analysis_module()
    view_path = tmp_path / "view_demo.py"
    view_path.write_text("", encoding="utf-8")
    calls: list[tuple[str, dict[str, object]]] = []
    sidebar_hides: list[str] = []

    class _Column:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    fake_logger = SimpleNamespace(info=lambda *_args, **_kwargs: None, error=lambda *_args, **_kwargs: None)
    fake_env = SimpleNamespace(
        apps_path=None,
        target=None,
        app=None,
        active_app="",
        AGILAB_LOG_ABS=tmp_path,
        logger=fake_logger,
    )
    fake_st = SimpleNamespace(
        session_state={"env": fake_env},
        query_params={"current_page": str(view_path), "datadir_rel": "sample"},
        columns=lambda _spec: [_Column(), _Column(), _Column()],
        button=lambda *_args, **_kwargs: False,
        subheader=lambda *_args, **_kwargs: None,
        iframe=lambda src, **kwargs: calls.append((src, kwargs)),
    )

    monkeypatch.setattr(module, "st", fake_st)
    monkeypatch.setattr(module, "_hide_parent_sidebar", lambda: sidebar_hides.append("hide"))
    monkeypatch.setattr(module, "_is_hosted_analysis_runtime", lambda _env: False)
    monkeypatch.setattr(module, "_ensure_sidecar", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(module, "_port_for", lambda _key: 8765)

    asyncio.run(module.render_view_page(view_path))

    assert calls == [
        ("http://127.0.0.1:8765/?datadir_rel=sample&embed=true", {"height": 900})
    ]
    assert sidebar_hides == []


def test_hide_parent_sidebar_emits_sidecar_sidebar_css(monkeypatch):
    module = _load_analysis_module()
    markdown_calls: list[tuple[tuple, dict]] = []

    monkeypatch.setattr(
        module,
        "st",
        SimpleNamespace(markdown=lambda *args, **kwargs: markdown_calls.append((args, kwargs))),
    )

    module._hide_parent_sidebar()

    assert len(markdown_calls) == 1
    css = markdown_calls[0][0][0]
    assert '[data-testid="stSidebar"] { display: none !important; }' in css
    assert '[data-testid="stAppViewContainer"] { margin-left: 0 !important; }' in css


def test_render_view_page_back_button_sets_app_surface_overview_flag(tmp_path: Path, monkeypatch):
    module = _load_analysis_module()
    view_path = tmp_path / "view_demo.py"
    view_path.write_text("", encoding="utf-8")

    class _Column:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    def _raise_rerun():
        raise RuntimeError("rerun")

    fake_logger = SimpleNamespace(info=lambda *_args, **_kwargs: None, error=lambda *_args, **_kwargs: None)
    fake_env = SimpleNamespace(
        apps_path=None,
        target=None,
        app=None,
        active_app="",
        AGILAB_LOG_ABS=tmp_path,
        logger=fake_logger,
    )
    fake_st = SimpleNamespace(
        session_state={"env": fake_env},
        query_params={"current_page": str(view_path)},
        columns=lambda _spec: [_Column(), _Column(), _Column()],
        button=lambda *_args, **_kwargs: True,
        subheader=lambda *_args, **_kwargs: None,
        rerun=_raise_rerun,
    )

    monkeypatch.setattr(module, "st", fake_st)
    monkeypatch.setattr(module, "_hide_parent_sidebar", lambda: None)

    try:
        asyncio.run(
            module.render_view_page(
                view_path,
                back_query_params={module._APP_SURFACE_HIDE_QUERY_PARAM: "true"},
            )
        )
    except RuntimeError as exc:
        assert str(exc) == "rerun"
    else:
        raise AssertionError("Back action should rerun the Streamlit page")

    assert "current_page" not in fake_st.session_state
    assert fake_st.query_params["current_page"] == "main"
    assert fake_st.query_params[module._APP_SURFACE_HIDE_QUERY_PARAM] == "true"


def test_main_does_not_hide_parent_sidebar_on_main_route(tmp_path: Path, monkeypatch):
    module = _load_analysis_module()
    sidebar_hides: list[str] = []

    fake_st = SimpleNamespace(
        query_params={"active_app": "flight_telemetry_project"},
        session_state={},
        info=lambda *_args, **_kwargs: None,
    )
    fake_env = SimpleNamespace(
        app="flight_telemetry_project",
        projects=["flight_telemetry_project"],
        AGILAB_PAGES_ABS=str(tmp_path / "pages"),
        resolve_user_app_settings_file=lambda _project: tmp_path / "app_settings.toml",
    )

    async def _false(*_args, **_kwargs):
        return False

    async def _render_configured(*_args, **_kwargs):
        return True

    monkeypatch.setattr(module, "st", fake_st)
    monkeypatch.setattr(module, "_initialize_analysis_env", lambda _request: fake_env)
    monkeypatch.setattr(module, "_hide_parent_sidebar", lambda: sidebar_hides.append("hide"))
    monkeypatch.setattr(module, "_read_config", lambda _path: {})
    monkeypatch.setattr(module, "_migrate_declared_app_ui_page_config", lambda *_args, **_kwargs: False)
    monkeypatch.setattr(module, "_migrate_declared_app_surface_config", lambda *_args, **_kwargs: False)
    monkeypatch.setattr(module, "_migrate_legacy_analysis_page_config", lambda *_args, **_kwargs: False)
    monkeypatch.setattr(module, "discover_views", lambda _path: [])
    monkeypatch.setattr(module, "_resolve_discovered_views", lambda _views: {})
    monkeypatch.setattr(module, "_consume_legacy_app_ui_route_for_app_surface", lambda *_args, **_kwargs: False)
    monkeypatch.setattr(module, "_render_selected_notebook_route", _false)
    monkeypatch.setattr(module, "_render_selected_view_route", _false)
    monkeypatch.setattr(module, "_render_configured_app_surface", _render_configured)
    monkeypatch.setattr(module, "_active_app_path_for_env", lambda _env: tmp_path / "app")
    monkeypatch.setattr(module, "render_page_header", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "render_project_selector", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "_store_active_app", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "_active_app_arg_for_env", lambda _env: "")
    monkeypatch.setattr(module, "_render_analysis_sidebar_view_launcher", lambda **_kwargs: None)
    monkeypatch.setattr(module, "_render_analysis_sidebar_notebook_launcher", lambda **_kwargs: None)

    asyncio.run(module.main())

    assert sidebar_hides == []


def test_main_renders_analysis_shell_header_once(
    tmp_path: Path, monkeypatch
) -> None:
    module = _load_analysis_module()
    events: list[tuple[str, dict[str, Any]]] = []

    class _Context:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, traceback):
            return False

    fake_st = SimpleNamespace(
        query_params={"active_app": "flight_telemetry_project"},
        session_state={},
        info=lambda *_args, **_kwargs: None,
        caption=lambda *_args, **_kwargs: None,
        expander=lambda *_args, **_kwargs: _Context(),
        multiselect=lambda *_args, **_kwargs: [],
    )
    fake_env = SimpleNamespace(
        app="flight_telemetry_project",
        projects=["flight_telemetry_project"],
        AGILAB_PAGES_ABS=str(tmp_path / "pages"),
        resolve_user_app_settings_file=lambda _project: tmp_path / "app_settings.toml",
    )

    async def _false(*_args, **_kwargs):
        return False

    monkeypatch.setattr(module, "st", fake_st)
    monkeypatch.setattr(module, "_initialize_analysis_env", lambda _request: fake_env)
    monkeypatch.setattr(
        module,
        "configure_page_config",
        lambda *_args, **kwargs: events.append(("config", dict(kwargs))) or True,
    )
    monkeypatch.setattr(
        module,
        "render_page_header",
        lambda *_args, **_kwargs: events.append(("header", {})),
    )
    monkeypatch.setattr(module, "_read_config", lambda _path: {})
    monkeypatch.setattr(module, "_migrate_declared_app_ui_page_config", lambda *_args, **_kwargs: False)
    monkeypatch.setattr(module, "_migrate_declared_app_surface_config", lambda *_args, **_kwargs: False)
    monkeypatch.setattr(module, "_migrate_legacy_analysis_page_config", lambda *_args, **_kwargs: False)
    monkeypatch.setattr(module, "discover_views", lambda _path: [])
    monkeypatch.setattr(module, "_resolve_discovered_views", lambda _views: {})
    monkeypatch.setattr(module, "discover_project_notebooks", lambda _active_app_path: {})
    monkeypatch.setattr(module, "_consume_legacy_app_ui_route_for_app_surface", lambda *_args, **_kwargs: False)
    monkeypatch.setattr(module, "_render_selected_notebook_route", _false)
    monkeypatch.setattr(module, "_render_selected_view_route", _false)
    monkeypatch.setattr(module, "_render_configured_app_surface", _false)
    monkeypatch.setattr(module, "_active_app_path_for_env", lambda _env: tmp_path / "app")
    monkeypatch.setattr(module, "_store_active_app", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "_render_analysis_project_sidebar_label", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "_render_analysis_sidebar_view_launcher", lambda **_kwargs: None)
    monkeypatch.setattr(module, "_render_analysis_sidebar_notebook_launcher", lambda **_kwargs: None)
    monkeypatch.setattr(module, "_render_analysis_workspace_overview", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "render_project_evidence_drawer", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "render_context_expander", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "_render_analysis_surface_guide", lambda **_kwargs: None)
    monkeypatch.setattr(module, "_render_custom_analysis_page_authoring", lambda **_kwargs: None)

    asyncio.run(module.main())

    assert events == [("header", {})]


def test_main_renders_sidebar_launchers_once_when_route_helper_falls_through(
    tmp_path: Path,
    monkeypatch,
):
    module = _load_analysis_module()
    launcher_calls: list[tuple[str, tuple[str, ...]]] = []
    view_path = tmp_path / "pages" / "view_demo.py"
    view_path.parent.mkdir(parents=True)
    view_path.write_text("def render(): pass\n", encoding="utf-8")

    class _Context:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, traceback):
            return False

    fake_st = SimpleNamespace(
        query_params={
            "active_app": "flight_telemetry_project",
            "current_page": "view_demo",
        },
        session_state={},
    )
    fake_st.info = lambda *_args, **_kwargs: None
    fake_st.caption = lambda *_args, **_kwargs: None
    fake_st.expander = lambda *_args, **_kwargs: _Context()
    fake_st.multiselect = (
        lambda _label, _options, *, key, **_kwargs: list(fake_st.session_state.get(key, []))
    )
    fake_env = SimpleNamespace(
        app="flight_telemetry_project",
        projects=["flight_telemetry_project"],
        AGILAB_PAGES_ABS=str(view_path.parent),
        resolve_user_app_settings_file=lambda _project: tmp_path / "app_settings.toml",
    )

    async def _false(*_args, **_kwargs):
        return False

    monkeypatch.setattr(module, "st", fake_st)
    monkeypatch.setattr(module, "_initialize_analysis_env", lambda _request: fake_env)
    monkeypatch.setattr(module, "_read_config", lambda _path: {"pages": {"view_module": ["view_demo"]}})
    monkeypatch.setattr(module, "_write_config", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "_migrate_declared_app_ui_page_config", lambda *_args, **_kwargs: False)
    monkeypatch.setattr(module, "_migrate_declared_app_surface_config", lambda *_args, **_kwargs: False)
    monkeypatch.setattr(module, "_migrate_legacy_analysis_page_config", lambda *_args, **_kwargs: False)
    monkeypatch.setattr(module, "discover_views", lambda _path: [view_path])
    monkeypatch.setattr(module, "_resolve_discovered_views", lambda _views: {"view_demo": view_path})
    monkeypatch.setattr(module, "discover_project_notebooks", lambda _active_app_path: {})
    monkeypatch.setattr(module, "_consume_legacy_app_ui_route_for_app_surface", lambda *_args, **_kwargs: False)
    monkeypatch.setattr(module, "_render_selected_notebook_route", _false)
    monkeypatch.setattr(module, "_render_selected_view_route", _false)
    monkeypatch.setattr(module, "_render_configured_app_surface", _false)
    monkeypatch.setattr(module, "_active_app_path_for_env", lambda _env: tmp_path / "app")
    monkeypatch.setattr(module, "render_page_header", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "_store_active_app", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "_render_analysis_project_sidebar_label", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        module,
        "_render_analysis_sidebar_view_launcher",
        lambda **kwargs: launcher_calls.append(
            ("views", tuple(kwargs.get("selected_views") or ()))
        ),
    )
    monkeypatch.setattr(
        module,
        "_render_analysis_sidebar_notebook_launcher",
        lambda **kwargs: launcher_calls.append(
            ("notebooks", tuple(kwargs.get("selected_notebooks") or ()))
        ),
    )
    monkeypatch.setattr(module, "_render_analysis_workspace_overview", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "render_project_evidence_drawer", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "render_context_expander", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "_render_analysis_surface_guide", lambda **_kwargs: None)
    monkeypatch.setattr(module, "_render_custom_analysis_page_authoring", lambda **_kwargs: None)

    asyncio.run(module.main())

    assert launcher_calls == [
        ("views", ("view_demo",)),
        ("notebooks", ()),
    ]


def test_main_renders_analysis_context_after_evidence_overview(tmp_path: Path, monkeypatch):
    module = _load_analysis_module()
    events: list[str] = []

    class _Context:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, traceback):
            return False

    fake_st = SimpleNamespace(
        query_params={"active_app": "flight_telemetry_project"},
        session_state={},
    )
    fake_st.info = lambda _message: None
    fake_st.caption = lambda _message: None
    fake_st.expander = lambda *_args, **_kwargs: _Context()
    fake_st.multiselect = (
        lambda _label, _options, *, key, **_kwargs: list(fake_st.session_state.get(key, []))
    )
    fake_env = SimpleNamespace(
        app="flight_telemetry_project",
        projects=["flight_telemetry_project"],
        AGILAB_PAGES_ABS=str(tmp_path / "pages"),
        resolve_user_app_settings_file=lambda _project: tmp_path / "app_settings.toml",
    )

    async def _false(*_args, **_kwargs):
        return False

    monkeypatch.setattr(module, "st", fake_st)
    monkeypatch.setattr(module, "_initialize_analysis_env", lambda _request: fake_env)
    monkeypatch.setattr(module, "_read_config", lambda _path: {})
    monkeypatch.setattr(module, "_write_config", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "_migrate_declared_app_ui_page_config", lambda *_args, **_kwargs: False)
    monkeypatch.setattr(module, "_migrate_declared_app_surface_config", lambda *_args, **_kwargs: False)
    monkeypatch.setattr(module, "_migrate_legacy_analysis_page_config", lambda *_args, **_kwargs: False)
    monkeypatch.setattr(module, "discover_views", lambda _path: [])
    monkeypatch.setattr(module, "_resolve_discovered_views", lambda _views: {})
    monkeypatch.setattr(module, "discover_project_notebooks", lambda _active_app_path: {})
    monkeypatch.setattr(module, "_consume_legacy_app_ui_route_for_app_surface", lambda *_args, **_kwargs: False)
    monkeypatch.setattr(module, "_render_selected_notebook_route", _false)
    monkeypatch.setattr(module, "_render_selected_view_route", _false)
    monkeypatch.setattr(module, "_render_configured_app_surface", _false)
    monkeypatch.setattr(module, "_active_app_path_for_env", lambda _env: tmp_path / "app")
    monkeypatch.setattr(module, "render_page_header", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "_store_active_app", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "_render_analysis_project_sidebar_label", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "_render_analysis_sidebar_view_launcher", lambda **_kwargs: None)
    monkeypatch.setattr(module, "_render_analysis_sidebar_notebook_launcher", lambda **_kwargs: None)
    monkeypatch.setattr(module, "_render_analysis_surface_guide", lambda **_kwargs: None)
    monkeypatch.setattr(module, "_render_custom_analysis_page_authoring", lambda **_kwargs: None)
    monkeypatch.setattr(
        module,
        "_render_analysis_workspace_overview",
        lambda *_args, **_kwargs: events.append("Discovered evidence"),
    )
    monkeypatch.setattr(
        module,
        "render_project_evidence_drawer",
        lambda *_args, **_kwargs: events.append("Evidence drawer"),
    )
    monkeypatch.setattr(
        module,
        "render_context_expander",
        lambda *_args, **_kwargs: events.append("Analysis context"),
    )

    asyncio.run(module.main())

    assert events == ["Discovered evidence", "Evidence drawer", "Analysis context"]


def test_render_configured_app_surface_skips_when_hidden_or_overview_requested(tmp_path: Path, monkeypatch):
    module = _load_analysis_module()
    app = tmp_path / "demo_project"
    surface = app / "src" / "demo" / "app_surface.py"
    surface.parent.mkdir(parents=True)
    surface.write_text("def render(**_kwargs): pass\n", encoding="utf-8")
    render_calls: list[Path] = []

    async def _capture_render(path: Path, **_kwargs):
        render_calls.append(path)

    fake_st = SimpleNamespace(
        query_params={module._APP_SURFACE_HIDE_QUERY_PARAM: "true"},
    )

    monkeypatch.setattr(module, "st", fake_st)
    monkeypatch.setattr(module, "render_view_page", _capture_render)

    rendered = asyncio.run(
        module._render_configured_app_surface(
            app,
            {"app_surface": {"title": "Demo Surface", "entrypoint": "demo/app_surface.py"}},
        )
    )

    assert rendered is False
    assert render_calls == []

    fake_st.query_params = {"current_page": "main"}
    rendered = asyncio.run(
        module._render_configured_app_surface(
            app,
            {"app_surface": {"title": "Demo Surface", "entrypoint": "demo/app_surface.py"}},
            current_page="main",
        )
    )

    assert rendered is False
    assert render_calls == []


def test_legacy_app_ui_route_opens_declared_app_surface(tmp_path: Path, monkeypatch):
    module = _load_analysis_module()
    app = tmp_path / "demo_project"
    surface = app / "src" / "demo" / "app_surface.py"
    surface.parent.mkdir(parents=True)
    surface.write_text("def render(**_kwargs): pass\n", encoding="utf-8")
    (app / "src" / "app_settings.toml").write_text(
        "\n".join(
            [
                "[app_surface]",
                'title = "Demo Surface"',
                'entrypoint = "demo/app_surface.py"',
                "",
            ]
        ),
        encoding="utf-8",
    )
    legacy_route = tmp_path / "apps-pages" / "app_ui" / "src" / "app_ui" / "app_ui.py"
    fake_st = SimpleNamespace(
        query_params={
            "current_page": str(legacy_route),
            module._APP_SURFACE_HIDE_QUERY_PARAM: "true",
        },
    )

    monkeypatch.setattr(module, "st", fake_st)

    assert module._consume_legacy_app_ui_route_for_app_surface(str(legacy_route), app) is True
    assert "current_page" not in fake_st.query_params
    assert module._APP_SURFACE_HIDE_QUERY_PARAM not in fake_st.query_params


def test_legacy_view_app_ui_route_opens_declared_app_surface(
    tmp_path: Path, monkeypatch
):
    module = _load_analysis_module()
    app = tmp_path / "demo_project"
    surface = app / "src" / "demo" / "app_surface.py"
    surface.parent.mkdir(parents=True)
    surface.write_text("def render(**_kwargs): pass\n", encoding="utf-8")
    (app / "src" / "app_settings.toml").write_text(
        "\n".join(
            [
                "[app_surface]",
                'title = "Demo Surface"',
                'entrypoint = "demo/app_surface.py"',
                "",
            ]
        ),
        encoding="utf-8",
    )
    legacy_route = (
        tmp_path
        / "apps-pages"
        / "view_app_ui"
        / "src"
        / "view_app_ui"
        / "view_app_ui.py"
    )
    fake_st = SimpleNamespace(
        query_params={
            "current_page": str(legacy_route),
            module._APP_SURFACE_HIDE_QUERY_PARAM: "true",
        },
    )

    monkeypatch.setattr(module, "st", fake_st)

    assert module._consume_legacy_app_ui_route_for_app_surface(str(legacy_route), app) is True
    assert "current_page" not in fake_st.query_params
    assert module._APP_SURFACE_HIDE_QUERY_PARAM not in fake_st.query_params


def test_invalid_app_ui_route_without_declared_ui_is_cleared(
    tmp_path: Path, monkeypatch
):
    module = _load_analysis_module()
    app = tmp_path / "network_sim_project"
    settings = app / "src" / "app_settings.toml"
    settings.parent.mkdir(parents=True)
    settings.write_text(
        "\n".join(
            [
                "[pages]",
                'view_module = ["tri_gtia_view"]',
                "",
            ]
        ),
        encoding="utf-8",
    )
    app_ui_route = tmp_path / "apps-pages" / "app_ui" / "src" / "app_ui" / "app_ui.py"
    fake_st = SimpleNamespace(
        query_params={
            "current_page": str(app_ui_route),
            module._APP_SURFACE_HIDE_QUERY_PARAM: "true",
        },
    )

    monkeypatch.setattr(module, "st", fake_st)

    assert module._consume_invalid_app_ui_route(str(app_ui_route), app) is True
    assert "current_page" not in fake_st.query_params
    assert module._APP_SURFACE_HIDE_QUERY_PARAM not in fake_st.query_params


def test_stale_app_ui_selection_without_declared_ui_is_removed(tmp_path: Path):
    module = _load_analysis_module()
    app = tmp_path / "network_sim_project"
    settings = app / "src" / "app_settings.toml"
    settings.parent.mkdir(parents=True)
    settings.write_text(
        "\n".join(
            [
                "[pages]",
                'view_module = ["tri_gtia_view"]',
                "",
            ]
        ),
        encoding="utf-8",
    )
    cfg = {
        "pages": {
            "view_module": ["app_ui", "tri_gtia_view", "view_app_ui"],
            "default_view": "app_ui",
            "default_views": ["view_app_ui", "tri_gtia_view"],
            "app_ui": {"title": "Stale", "entrypoint": "missing.py"},
            "view_app_ui": {"title": "Legacy", "entrypoint": "missing.py"},
        }
    }

    assert module._remove_stale_app_ui_selection(app, cfg) is True

    assert cfg["pages"]["view_module"] == ["tri_gtia_view"]
    assert cfg["pages"]["default_views"] == ["tri_gtia_view"]
    assert "default_view" not in cfg["pages"]
    assert "app_ui" not in cfg["pages"]
    assert "view_app_ui" not in cfg["pages"]


def test_stale_app_ui_session_selection_without_declared_ui_is_filtered(
    tmp_path: Path,
):
    module = _load_analysis_module()
    app = tmp_path / "network_sim_project"
    settings = app / "src" / "app_settings.toml"
    settings.parent.mkdir(parents=True)
    settings.write_text(
        "\n".join(
            [
                "[pages]",
                'view_module = ["tri_gtia_view"]',
                "",
            ]
        ),
        encoding="utf-8",
    )
    app_ui = tmp_path / "app_ui.py"
    tri_gtia = tmp_path / "tri_gtia_view.py"
    app_ui.write_text("", encoding="utf-8")
    tri_gtia.write_text("", encoding="utf-8")
    cfg = {"pages": {"view_module": ["tri_gtia_view"]}}
    pages_cfg = module._selection_pages_config_without_invalid_app_ui(
        dict(cfg["pages"]),
        app,
        cfg,
    )

    state = module.build_analysis_view_selection_state(
        pages_cfg=pages_cfg,
        current_page="main",
        configured_views=["app_ui", "tri_gtia_view"],
        resolved_pages={"app_ui": app_ui, "tri_gtia_view": tri_gtia},
        custom_view_lookup={},
        session_selection=["app_ui", "tri_gtia_view"],
        has_session_selection=True,
    )

    assert "app_ui" not in state.view_names
    assert state.widget_selection == ("tri_gtia_view",)
    assert state.selected_views == ("tri_gtia_view",)


def test_unavailable_linked_source_shows_notebook_warning(tmp_path, monkeypatch):
    module = _load_analysis_module()
    warnings = []
    monkeypatch.setattr(module, "st", SimpleNamespace(warning=warnings.append))
    monkeypatch.setattr(module, "_notebook_view_sync_status", lambda _: {
        "state": "partially_verified", "summary": "Linked sources unavailable for comparison: 1."
    })
    module._render_notebook_view_sync_status(tmp_path / "view.ipynb")
    assert warnings == ["Notebook sync: Linked sources unavailable for comparison: 1."]


def test_render_notebook_page_embeds_project_jupyter_sidecar(tmp_path: Path, monkeypatch):
    module = _load_analysis_module()
    project_root = tmp_path / "apps" / "flight_telemetry_project"
    notebook_path = project_root / "notebooks" / "lab_stages.ipynb"
    notebook_path.parent.mkdir(parents=True)
    notebook_path.write_text("{}", encoding="utf-8")
    calls: list[tuple[str, dict[str, object]]] = []
    status_events: list[tuple[str, str]] = []
    sync_status_paths: list[Path] = []
    sidebar_hides: list[str] = []

    class _Column:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    fake_logger = SimpleNamespace(info=lambda *_args, **_kwargs: None, error=lambda *_args, **_kwargs: None)
    fake_env = SimpleNamespace(
        apps_path=project_root.parent,
        target=None,
        app="flight_telemetry_project",
        active_app="",
        AGILAB_LOG_ABS=tmp_path,
        logger=fake_logger,
    )
    fake_st = SimpleNamespace(
        session_state={"env": fake_env},
        query_params={"current_notebook": str(notebook_path), "active_app": "flight_telemetry_project"},
        columns=lambda _spec: [_Column(), _Column(), _Column()],
        button=lambda *_args, **_kwargs: False,
        subheader=lambda *_args, **_kwargs: None,
        caption=lambda value: status_events.append(("caption", str(value))),
        warning=lambda value: status_events.append(("warning", str(value))),
        error=lambda value: status_events.append(("error", str(value))),
        info=lambda value: status_events.append(("info", str(value))),
        iframe=lambda src, **kwargs: calls.append((src, kwargs)),
    )

    monkeypatch.setattr(module, "st", fake_st)
    monkeypatch.setattr(
        module,
        "_build_reuse_suggestion_report",
        lambda **_kwargs: {"matches": []},
    )
    monkeypatch.setattr(
        module,
        "_notebook_view_sync_status",
        lambda path: sync_status_paths.append(Path(path)) or {
            "state": "notebook_changed",
            "summary": "The notebook changed since export.",
        },
    )
    monkeypatch.setattr(module, "_hide_parent_sidebar", lambda: sidebar_hides.append("hide"))
    monkeypatch.setattr(module, "_is_hosted_analysis_runtime", lambda _env: False)
    monkeypatch.setattr(module, "_ensure_notebook_sidecar", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(module, "_notebook_sidecar_token", lambda _key: "test-token")
    monkeypatch.setattr(module, "_port_for", lambda _key: 8766)

    asyncio.run(module.render_notebook_page(notebook_path))

    assert calls == [
        (
            "http://127.0.0.1:8766/lab/tree/notebooks/lab_stages.ipynb?active_app=flight_telemetry_project&embed=true&token=test-token",
            {"height": 900},
        )
    ]
    assert sync_status_paths == [notebook_path.resolve()]
    assert status_events == [
        ("warning", "Notebook sync: The notebook changed since export."),
        (
            "caption",
            "Notebook reuse check: no similar AGILAB view or project found for the saved notebook.",
        ),
    ]
    assert sidebar_hides == []


def test_render_notebook_reuse_suggestions_reads_saved_file(
    tmp_path: Path, monkeypatch
):
    module = _load_analysis_module()
    notebook_path = tmp_path / "route.ipynb"
    notebook_path.write_text("{}", encoding="utf-8")
    info_messages: list[str] = []
    captured_paths: list[Path] = []
    fake_st = SimpleNamespace(
        fragment=lambda **_kwargs: (lambda fn: fn),
        info=lambda value: info_messages.append(str(value)),
        caption=lambda value: info_messages.append(str(value)),
    )

    monkeypatch.setattr(module, "st", fake_st)
    monkeypatch.setattr(
        module,
        "_build_reuse_suggestion_report",
        lambda **kwargs: captured_paths.append(Path(kwargs["from_path"]))
        or {
            "matches": [
                {
                    "kind": "page",
                    "id": "view_maps_network",
                    "when_to_use": "Use for route and trajectory review.",
                }
            ]
        },
    )

    module._render_notebook_reuse_suggestions(notebook_path)

    assert captured_paths == [notebook_path]
    assert "view_maps_network" in info_messages[0]


def test_ensure_notebook_sidecar_starts_lab_root_and_allows_iframe(tmp_path: Path, monkeypatch):
    module = _load_analysis_module()
    project_root = tmp_path / "apps" / "flight_telemetry_project"
    notebook_path = project_root / "notebooks" / "lab_stages.ipynb"
    notebook_path.parent.mkdir(parents=True)
    notebook_path.write_text("{}", encoding="utf-8")
    polluted_venv = project_root / ".venv"
    polluted_venv.mkdir()
    (polluted_venv / "pyvenv.cfg").write_text(
        "home = /uv/python/cpython-3.14+freethreaded/bin\nversion_info = 3.14\n",
        encoding="utf-8",
    )
    commands: list[tuple[object, str, dict[str, str] | None]] = []

    class _FakeProcess:
        returncode = None

        def poll(self):
            return None

    log_messages: list[str] = []
    fake_logger = SimpleNamespace(
        info=lambda message, *args, **_kwargs: log_messages.append(
            str(message) % args if args else str(message)
        ),
        error=lambda *_args, **_kwargs: None,
    )
    fake_env = SimpleNamespace(
        envars={"127.0.0.1_CMD_PREFIX": 'export PATH="$HOME/.local/bin:$PATH";'},
        uv="uv --quiet",
        python_uv_spec="3.14.6+gil",
        AGILAB_LOG_ABS=tmp_path,
        logger=fake_logger,
    )
    fake_st = SimpleNamespace(session_state={"env": fake_env})

    registry_calls: list[dict[str, object]] = []

    class FakeRegistry:
        @staticmethod
        def ensure(**kwargs):
            registry_calls.append(dict(kwargs))
            process = kwargs["launcher"](8766, kwargs.get("token") or "sidecar-token")
            assert isinstance(process, _FakeProcess)
            return SimpleNamespace(
                endpoint="http://127.0.0.1:8766",
                port=8766,
                token="sidecar-token",
                pid=123,
                process_started_at=1.0,
                health_signature="signed",
            )

    monkeypatch.setattr(module, "st", fake_st)
    monkeypatch.setattr(module, "DEFAULT_SIDECAR_REGISTRY", FakeRegistry())
    monkeypatch.setattr(module, "_notebook_sidecar_token", lambda _key: "sidecar-token")
    monkeypatch.setenv("UV_PYTHON", "3.14t")

    def _fake_exec_bg(_env, cmd, cwd: str, process_env=None):
        commands.append((cmd, cwd, process_env))
        return _FakeProcess()

    monkeypatch.setattr(module, "exec_bg", _fake_exec_bg)

    assert module._ensure_notebook_sidecar("notebook-key", notebook_path, 8766, project_root) is True

    assert len(commands) == 1
    command, cwd, process_env = commands[0]
    assert isinstance(command, list)
    assert cwd == str(project_root.resolve())
    assert command[:3] == ["uv", "--quiet", "--preview-features"]
    assert "export" not in command
    assert process_env is not None
    assert process_env["PATH"].startswith(f"{Path.home()}/.local/bin:")
    assert command[command.index("--python") + 1] == "3.14.6+gil"
    assert command[command.index("--project") + 1] == str(project_root.resolve())
    assert f"--ServerApp.root_dir={project_root.resolve()}" in command
    assert "jupyter" in command
    assert "lab" in command
    assert "--no-browser" in command
    assert str(notebook_path.resolve()) not in command
    assert "--ServerApp.token=sidecar-token" in command
    assert "--ServerApp.token=" not in command
    assert "--ServerApp.allow_origin=*" not in command
    assert "--ServerApp.disable_check_xsrf=True" not in command
    assert any(part.startswith("--ServerApp.allow_origin_pat=") for part in command)
    assert any(part.startswith("--ServerApp.tornado_settings=") for part in command)
    assert not any("frame-ancestors *;" in part for part in command)
    assert any(
        "frame-ancestors http://127.0.0.1:* http://localhost:*;" in part
        for part in command
    )
    assert not any("'" in part for part in command)
    assert registry_calls[0]["key"] == str(project_root.resolve())
    assert all("sidecar-token" not in message for message in log_messages)
    assert any("<redacted>" in message for message in log_messages)


def test_notebook_python_uv_spec_falls_back_to_running_interpreter(monkeypatch):
    module = _load_analysis_module()
    controller_python = "/controller-venv/bin/python"
    monkeypatch.setattr(module, "sys", SimpleNamespace(executable=controller_python))

    assert module._notebook_python_uv_spec(SimpleNamespace()) == controller_python


def test_exec_bg_clears_parent_python_environment(tmp_path: Path, monkeypatch):
    module = _load_analysis_module()
    captured: dict[str, object] = {}

    class _FakeProcess:
        pass

    def _fake_popen(command, **kwargs):
        captured["command"] = command
        captured["env"] = kwargs["env"]
        captured["cwd"] = kwargs["cwd"]
        return _FakeProcess()

    monkeypatch.setenv("PYTHONPATH", "/bad/pythonpath")
    monkeypatch.setenv("VIRTUAL_ENV", "/bad/manager-venv")
    monkeypatch.setattr(module.subprocess, "Popen", _fake_popen)

    fake_env = SimpleNamespace(
        out_log=str(tmp_path / "sidecar.log"),
        err_log=str(tmp_path / "sidecar.err"),
    )
    process = module.exec_bg(
        fake_env,
        ["uv", "run", "--project", str(tmp_path), "python", "-m", "streamlit"],
        cwd=str(tmp_path),
        process_env={"PATH": "/tool/bin"},
    )

    assert isinstance(process, _FakeProcess)
    assert captured["cwd"] == str(tmp_path)
    assert captured["command"][0] == "uv"
    child_env = captured["env"]
    assert child_env["PATH"] == "/tool/bin"
    assert "PYTHONPATH" not in child_env
    assert "VIRTUAL_ENV" not in child_env


def test_exec_bg_retains_owned_process_identity(tmp_path: Path, monkeypatch):
    module = _load_analysis_module()
    captured: dict[str, object] = {}

    class _FakeProcess:
        pid = 4242

    def _fake_popen(command, **kwargs):
        captured["command"] = command
        captured.update(kwargs)
        return _FakeProcess()

    monkeypatch.setattr(module.subprocess, "Popen", _fake_popen)
    fake_env = SimpleNamespace(
        out_log=str(tmp_path / "prepare.log"),
        err_log=str(tmp_path / "prepare.err"),
    )

    process = module.exec_bg(
        fake_env,
        ["uv", "sync"],
        cwd=str(tmp_path),
        owned_process_group=True,
    )

    assert process._agilab_owned_process_group is True
    assert process._agilab_owned_process_token
    assert isinstance(process._agilab_owned_process_started_at, float)
    child_env = captured["env"]
    assert (
        child_env[module._ANALYSIS_PREPARATION_TOKEN_ENV]
        == process._agilab_owned_process_token
    )
    if os.name == "nt":
        assert process._agilab_owned_process_group_id is None
        assert captured["creationflags"] == module.subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        assert process._agilab_owned_process_group_id == process.pid
        assert captured["start_new_session"] is True


def test_source_bootstrap_stamp_invalidates_when_core_path_changes(tmp_path: Path):
    module = _load_analysis_module()
    project_root = tmp_path / "page_project"
    (project_root / ".venv" / "bin").mkdir(parents=True)
    (project_root / ".venv" / "bin" / "python").write_text("", encoding="utf-8")
    (project_root / "pyproject.toml").write_text("[project]\nname='page-project'\n", encoding="utf-8")

    first_core = tmp_path / "core" / "agi-env"
    second_core = tmp_path / "other-core" / "agi-env"
    first_core.mkdir(parents=True)
    second_core.mkdir(parents=True)
    (first_core / "pyproject.toml").write_text("[project]\nname='agi-env'\n", encoding="utf-8")
    (second_core / "pyproject.toml").write_text("[project]\nname='agi-env'\n", encoding="utf-8")

    assert module._source_bootstrap_is_fresh(project_root, first_core) is False

    module._write_source_bootstrap_stamp(project_root, first_core)

    assert module._source_bootstrap_is_fresh(project_root, first_core) is True
    assert module._source_bootstrap_is_fresh(project_root, second_core) is False


def test_ensure_sidecar_skips_source_bootstrap_when_stamp_is_fresh(tmp_path: Path, monkeypatch):
    module = _load_analysis_module()
    project_root = tmp_path / "page_project"
    (project_root / ".venv" / "bin").mkdir(parents=True)
    (project_root / ".venv" / "bin" / "python").write_text("", encoding="utf-8")
    (project_root / "pyproject.toml").write_text("[project]\nname='page-project'\n", encoding="utf-8")
    view_path = project_root / "src" / "view_demo.py"
    view_path.parent.mkdir()
    view_path.write_text("", encoding="utf-8")

    core_root = tmp_path / "core" / "agi-env"
    env_package = core_root / "src" / "agi_env"
    env_package.mkdir(parents=True)
    (core_root / "pyproject.toml").write_text("[project]\nname='agi-env'\n", encoding="utf-8")
    module._write_page_sync_stamp(project_root)
    module._write_source_bootstrap_stamp(project_root, core_root)

    commands: list[tuple[object, str, dict[str, str] | None]] = []
    class _FakeProcess:
        returncode = None

        def wait(self, timeout=None):
            return 0

        def poll(self):
            return None

    fake_logger = SimpleNamespace(
        info=lambda *_args, **_kwargs: None,
        warning=lambda *_args, **_kwargs: None,
        error=lambda *_args, **_kwargs: None,
    )
    fake_env = SimpleNamespace(
        envars={"127.0.0.1_CMD_PREFIX": 'export PATH="$HOME/.local/bin:$PATH";'},
        uv="uv --quiet",
        is_source_env=True,
        env_pck=env_package,
        AGILAB_LOG_ABS=tmp_path,
        logger=fake_logger,
    )
    fake_st = SimpleNamespace(session_state={"env": fake_env})

    class FakeRegistry:
        @staticmethod
        def get(**_kwargs):
            return None

        @staticmethod
        @contextmanager
        def preparation_guard(**_kwargs):
            yield

        @staticmethod
        def ensure(**kwargs):
            process = kwargs["launcher"](8765, "unused-token")
            assert isinstance(process, _FakeProcess)
            return SimpleNamespace(
                endpoint="http://127.0.0.1:8765",
                port=8765,
                token="unused-token",
                pid=124,
                process_started_at=2.0,
                health_signature="signed",
            )

    monkeypatch.setattr(module, "st", fake_st)
    monkeypatch.setattr(module, "DEFAULT_SIDECAR_REGISTRY", FakeRegistry())

    def _fake_exec_bg(_env, cmd, cwd: str, process_env=None):
        commands.append((cmd, cwd, process_env))
        return _FakeProcess()

    monkeypatch.setattr(module, "exec_bg", _fake_exec_bg)

    assert module._ensure_sidecar("view-key", view_path, 8765, "flight_telemetry_project") is True

    assert len(commands) == 1
    command, cwd, process_env = commands[0]
    assert isinstance(command, list)
    assert cwd == str(project_root.resolve())
    assert command[:2] == ["uv", "--quiet"]
    assert "export" not in command
    assert process_env is not None
    assert process_env["PATH"].startswith(f"{Path.home()}/.local/bin:")
    assert "agi_web.react_python_host" in command
    assert "streamlit" not in command
    assert "run" in command
    assert str(view_path) in command
    assert "--active-app" in command
    assert "flight_telemetry_project" in command
    assert "sync" not in command
    assert "ensurepip" not in command
    assert "pip" not in command
    assert not any("'" in part for part in command)


def test_concurrent_analysis_sidecars_prepare_and_launch_project_once(
    tmp_path: Path,
    monkeypatch,
):
    module = _load_analysis_module()
    project_root = tmp_path / "page_project"
    (project_root / ".venv" / "bin").mkdir(parents=True)
    (project_root / ".venv" / "bin" / "python").write_text("", encoding="utf-8")
    (project_root / "pyproject.toml").write_text(
        "[project]\nname='page-project'\n",
        encoding="utf-8",
    )
    view_path = project_root / "src" / "view_demo.py"
    view_path.parent.mkdir()
    view_path.write_text("", encoding="utf-8")

    commands: list[list[str]] = []
    commands_lock = threading.Lock()

    class _FakeProcess:
        pid = 123

        def wait(self, timeout=None):
            return 0

        def poll(self):
            return None

    logger = SimpleNamespace(
        info=lambda *_args, **_kwargs: None,
        warning=lambda *_args, **_kwargs: None,
        error=lambda *_args, **_kwargs: None,
    )
    env = SimpleNamespace(
        envars={},
        uv="uv",
        is_source_env=False,
        AGILAB_LOG_ABS=tmp_path,
        logger=logger,
    )
    monkeypatch.setattr(module, "st", SimpleNamespace(session_state={"env": env}))

    class FakeRegistry:
        def __init__(self):
            self.guard = threading.Lock()
            self.get_barrier = threading.Barrier(2)
            self.get_calls = 0
            self.get_calls_lock = threading.Lock()
            self.lease = None
            self.ensure_calls = 0

        def get(self, **_kwargs):
            with self.get_calls_lock:
                self.get_calls += 1
                call_number = self.get_calls
                observed = self.lease
            if call_number <= 2:
                self.get_barrier.wait(timeout=5)
            return observed

        @contextmanager
        def preparation_guard(self, **_kwargs):
            with self.guard:
                yield

        def ensure(self, **kwargs):
            self.ensure_calls += 1
            kwargs["launcher"](8765, "unused-token")
            self.lease = SimpleNamespace(
                endpoint="http://127.0.0.1:8765",
                port=8765,
                token="unused-token",
                pid=123,
                process_started_at=1.0,
                health_signature="signed",
            )
            return self.lease

    registry = FakeRegistry()
    monkeypatch.setattr(module, "DEFAULT_SIDECAR_REGISTRY", registry)

    def _fake_exec_bg(_env, cmd, **_kwargs):
        with commands_lock:
            commands.append(list(cmd))
        return _FakeProcess()

    monkeypatch.setattr(module, "exec_bg", _fake_exec_bg)

    results: list[bool] = []
    result_lock = threading.Lock()

    def _run() -> None:
        result = module._ensure_sidecar(
            "view-key",
            view_path,
            8765,
            "flight_telemetry_project",
        )
        with result_lock:
            results.append(result)

    threads = [threading.Thread(target=_run) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)

    assert all(not thread.is_alive() for thread in threads)
    assert results == [True, True]
    assert registry.ensure_calls == 1
    assert sum("sync" in command for command in commands) == 1
    assert sum("agi_web.react_python_host" in command for command in commands) == 1


def test_atomic_sync_stamp_failure_preserves_previous_payload(
    tmp_path: Path,
    monkeypatch,
):
    module = _load_analysis_module()
    destination = tmp_path / "stamp.json"
    destination.write_text('{"old":true}', encoding="utf-8")

    def _fail_replace(_source, _destination):
        raise OSError("publication failed")

    monkeypatch.setattr(module.os, "replace", _fail_replace)

    with pytest.raises(OSError, match="publication failed"):
        module._write_json_atomic(destination, {"new": True})

    assert destination.read_text(encoding="utf-8") == '{"old":true}'
    assert list(tmp_path.glob(".*.tmp")) == []


def test_resolve_default_view_accepts_named_view(tmp_path: Path):
    module = _load_analysis_module()
    view_path = tmp_path / "view_maps_network.py"
    view_path.write_text("", encoding="utf-8")

    key, resolved = module._resolve_default_view(
        "view_maps_network",
        ["view_maps_network", "view_maps"],
        {"view_maps_network": view_path},
        {},
    )

    assert key == "view_maps_network"
    assert resolved == view_path


def test_resolve_default_view_returns_none_when_missing():
    module = _load_analysis_module()

    key, resolved = module._resolve_default_view(
        "view_maps_network",
        ["view_maps"],
        {},
        {},
    )

    assert key is None
    assert resolved is None


def test_migrate_legacy_flight_analysis_page_config_keeps_network_available():
    module = _load_analysis_module()
    cfg = {
        "pages": {
            "default_view": "view_maps_network",
            "view_module": ["view_maps_network", "custom_view", "custom_view"],
        }
    }

    changed = module._migrate_legacy_analysis_page_config("flight_telemetry_project", cfg)

    assert changed is True
    assert "default_view" not in cfg["pages"]
    assert cfg["pages"]["view_module"] == [
        "view_maps",
        "view_maps_network",
        "custom_view",
    ]
    assert "excluded_views" not in cfg["pages"]


def test_migrate_legacy_flight_analysis_page_config_unhides_network_page():
    module = _load_analysis_module()
    cfg = {
        "pages": {
            "default_view": "view_maps",
            "view_module": ["view_maps"],
            "excluded_views": ["view_maps_network", "custom_hidden"],
        }
    }

    changed = module._migrate_legacy_analysis_page_config("flight_telemetry_project", cfg)

    assert changed is True
    assert cfg["pages"]["default_view"] == "view_maps"
    assert cfg["pages"]["view_module"] == ["view_maps", "view_maps_network"]
    assert cfg["pages"]["excluded_views"] == ["custom_hidden"]


def test_migrate_legacy_analysis_page_config_leaves_network_apps_unchanged():
    module = _load_analysis_module()
    cfg = {
        "pages": {
            "default_view": "view_maps_network",
            "view_module": ["view_queue_resilience", "view_maps_network"],
        }
    }

    changed = module._migrate_legacy_analysis_page_config("uav_queue_project", cfg)

    assert changed is False
    assert cfg["pages"]["default_view"] == "view_maps_network"
    assert cfg["pages"]["view_module"] == ["view_queue_resilience", "view_maps_network"]


def test_migrate_legacy_analysis_page_config_preserves_custom_flight_defaults():
    module = _load_analysis_module()
    cfg = {
        "pages": {
            "default_view": "view_default",
            "view_module": [],
        }
    }

    changed = module._migrate_legacy_analysis_page_config("flight_telemetry_project", cfg)

    assert changed is False
    assert cfg["pages"] == {"default_view": "view_default", "view_module": []}


def test_merge_pending_view_selection_stages_new_view_before_widget(tmp_path: Path):
    module = _load_analysis_module()
    entry = tmp_path / "my_view" / "main.py"
    entry.parent.mkdir(parents=True)
    entry.write_text("from agi_web import python_ui as st\n", encoding="utf-8")
    session_state = {
        "pending_view_selection__demo_project": str(entry),
        "view_selection__demo_project": ["view_maps"],
    }
    custom_view_lookup: dict[str, Path] = {}

    module._merge_pending_view_selection(
        session_state, "demo_project", tmp_path, custom_view_lookup
    )

    entry_key = str(entry.resolve())
    assert "pending_view_selection__demo_project" not in session_state
    assert session_state["view_selection__demo_project"] == ["view_maps", entry_key]
    assert custom_view_lookup[entry_key] == entry.resolve()


def test_merge_pending_view_selection_ignores_unresolvable_pending_value(tmp_path: Path):
    module = _load_analysis_module()
    session_state = {"pending_view_selection__demo_project": str(tmp_path / "missing")}
    custom_view_lookup: dict[str, Path] = {}

    module._merge_pending_view_selection(
        session_state, "demo_project", tmp_path, custom_view_lookup
    )

    assert "pending_view_selection__demo_project" not in session_state
    assert "view_selection__demo_project" not in session_state
    assert custom_view_lookup == {}


def test_persisted_view_module_keeps_configured_but_unresolved_views():
    module = _load_analysis_module()

    persisted = module._persisted_view_module(
        ("view_maps",),
        ["view_maps", "view_missing", "view_dropped"],
        ["view_maps", "view_dropped"],
    )

    assert persisted == ["view_maps", "view_missing"]


def test_migrate_declared_app_ui_page_config_adds_app_ui_once(tmp_path: Path):
    module = _load_analysis_module()
    app = tmp_path / "demo_project"
    settings = app / "src" / "app_settings.toml"
    settings.parent.mkdir(parents=True)
    settings.write_text(
        "\n".join(
            [
                "[pages]",
                'view_module = ["app_ui"]',
                "",
                "[pages.app_ui]",
                'title = "Demo UI"',
                'entrypoint = "demo/ui.py"',
                "",
            ]
        ),
        encoding="utf-8",
    )
    cfg = {"pages": {"view_module": []}}

    changed = module._migrate_declared_app_ui_page_config(app, cfg)
    second_changed = module._migrate_declared_app_ui_page_config(app, cfg)

    assert changed is True
    assert second_changed is False
    assert cfg["pages"]["view_module"] == ["app_ui"]
    assert cfg["pages"]["app_ui"] == {
        "title": "Demo UI",
        "entrypoint": "demo/ui.py",
    }


def test_migrate_declared_app_ui_page_config_accepts_legacy_view_app_ui(
    tmp_path: Path,
):
    module = _load_analysis_module()
    app = tmp_path / "demo_project"
    settings = app / "src" / "app_settings.toml"
    settings.parent.mkdir(parents=True)
    settings.write_text(
        "\n".join(
            [
                "[pages]",
                "restrict_to_view_module = true",
                'view_module = ["view_app_ui"]',
                "",
                "[pages.view_app_ui]",
                'title = "Legacy Demo UI"',
                'entrypoint = "demo/ui.py"',
                "",
            ]
        ),
        encoding="utf-8",
    )
    cfg = {"pages": {"view_module": []}}

    changed = module._migrate_declared_app_ui_page_config(app, cfg)
    second_changed = module._migrate_declared_app_ui_page_config(app, cfg)

    assert changed is True
    assert second_changed is False
    assert cfg["pages"]["restrict_to_view_module"] is True
    assert cfg["pages"]["view_module"] == ["app_ui"]
    assert cfg["pages"]["app_ui"] == {
        "title": "Legacy Demo UI",
        "entrypoint": "demo/ui.py",
    }


def test_migrate_declared_app_ui_page_config_honors_restricted_seed_views(tmp_path: Path):
    module = _load_analysis_module()
    app = tmp_path / "demo_project"
    settings = app / "src" / "app_settings.toml"
    settings.parent.mkdir(parents=True)
    settings.write_text(
        "\n".join(
            [
                "[pages]",
                "restrict_to_view_module = true",
                'view_module = ["app_ui"]',
                "",
                "[pages.app_ui]",
                'title = "Demo UI"',
                'entrypoint = "demo/ui.py"',
                "",
            ]
        ),
        encoding="utf-8",
    )
    cfg = {
        "pages": {
            "view_module": ["app_ui", "view_training_analysis"],
            "app_ui": {"entrypoint": "demo/ui.py", "title": "Demo UI"},
        }
    }

    changed = module._migrate_declared_app_ui_page_config(app, cfg)
    second_changed = module._migrate_declared_app_ui_page_config(app, cfg)

    assert changed is True
    assert second_changed is False
    assert cfg["pages"]["restrict_to_view_module"] is True
    assert cfg["pages"]["view_module"] == ["app_ui"]


def test_migrate_declared_app_surface_config_replaces_legacy_app_ui_bridge(tmp_path: Path):
    module = _load_analysis_module()
    app = tmp_path / "demo_project"
    settings = app / "src" / "app_settings.toml"
    settings.parent.mkdir(parents=True)
    settings.write_text(
        "\n".join(
            [
                "[pages]",
                "restrict_to_view_module = true",
                "view_module = []",
                "",
                "[app_surface]",
                'title = "Demo Surface"',
                'entrypoint = "demo/app_surface.py"',
                "",
            ]
        ),
        encoding="utf-8",
    )
    cfg = {
        "pages": {
            "view_module": ["app_ui", "view_training_analysis"],
            "app_ui": {"entrypoint": "demo/ui.py", "title": "Demo UI"},
        }
    }

    changed = module._migrate_declared_app_surface_config(app, cfg)
    second_changed = module._migrate_declared_app_surface_config(app, cfg)

    assert changed is True
    assert second_changed is False
    assert cfg["app_surface"] == {
        "title": "Demo Surface",
        "entrypoint": "demo/app_surface.py",
    }
    assert cfg["pages"] == {
        "restrict_to_view_module": True,
        "view_module": ["app_ui"],
    }


def test_migrate_declared_app_surface_config_keeps_single_sidebar_launcher(tmp_path: Path):
    module = _load_analysis_module()
    app = tmp_path / "demo_project"
    settings = app / "src" / "app_settings.toml"
    settings.parent.mkdir(parents=True)
    settings.write_text(
        "\n".join(
            [
                "[pages]",
                "restrict_to_view_module = true",
                "view_module = []",
                "",
                "[app_surface]",
                'title = "Demo Surface"',
                'entrypoint = "demo/app_surface.py"',
                "",
            ]
        ),
        encoding="utf-8",
    )
    cfg = {"pages": {"view_module": []}}

    changed = module._migrate_declared_app_surface_config(app, cfg)

    assert changed is True
    assert cfg["pages"]["restrict_to_view_module"] is True
    assert cfg["pages"]["view_module"] == ["app_ui"]
    assert "app_ui" not in cfg["pages"]


def test_configured_view_options_restricts_to_declared_available_views(tmp_path: Path):
    module = _load_analysis_module()
    view_maps = tmp_path / "view_maps.py"
    view_maps_network = tmp_path / "view_maps_network.py"

    options = module._configured_view_options(
        ["view_maps", "view_maps_network", "missing"],
        ["view_maps", "view_maps_network", "view_training_analysis"],
        {"view_maps": view_maps, "view_maps_network": view_maps_network},
    )

    assert options == ["view_maps", "view_maps_network"]


def test_analysis_sidebar_view_url_encodes_project_and_path(tmp_path: Path):
    module = _load_analysis_module()
    view_path = tmp_path / "view maps.py"

    url = module._analysis_sidebar_view_url("flight_telemetry_project", view_path)

    assert url.startswith("?")
    assert "active_app=flight_telemetry_project" in url
    assert "current_page=" in url
    assert "view+maps.py" in url or "view%20maps.py" in url


def test_excluded_view_options_normalizes_configured_names():
    module = _load_analysis_module()
    cfg = {"pages": {"excluded_views": [" view_maps_network ", "", 42]}}

    assert module._excluded_view_options(cfg) == {"view_maps_network"}


def test_page_apps_path_prefers_agilab_apps_over_legacy_src_apps(tmp_path: Path):
    module = _load_analysis_module()
    page_file = tmp_path / "src" / "agilab" / "pages" / "4_ANALYSIS.py"
    page_file.parent.mkdir(parents=True)
    page_file.write_text("", encoding="utf-8")
    legacy_apps = tmp_path / "src" / "apps"
    legacy_apps.mkdir(parents=True)
    bundled_apps = tmp_path / "src" / "agilab" / "apps"
    bundled_apps.mkdir(parents=True)

    assert module._page_apps_path(page_file) == bundled_apps.resolve()


def test_resolve_app_path_accepts_builtin_project_name(tmp_path: Path):
    module = _load_analysis_module()
    apps_path = tmp_path / "apps"
    flight_telemetry_project = apps_path / "builtin" / "flight_telemetry_project"
    flight_telemetry_project.mkdir(parents=True)

    assert module._resolve_app_path(apps_path, "flight_telemetry_project") == flight_telemetry_project.resolve()


def test_default_app_path_prefers_builtin_flight_telemetry_project(tmp_path: Path):
    module = _load_analysis_module()
    apps_path = tmp_path / "apps"
    generic_project = apps_path / "alpha_project"
    flight_telemetry_project = apps_path / "builtin" / "flight_telemetry_project"
    generic_project.mkdir(parents=True)
    flight_telemetry_project.mkdir(parents=True)

    assert module._default_app_path(apps_path) == flight_telemetry_project.resolve()


def test_initialize_analysis_env_uses_builtin_flight_for_query_shorthand(
    tmp_path: Path,
    monkeypatch,
):
    module = _load_analysis_module()
    apps_path = tmp_path / "apps"
    flight_telemetry_project = apps_path / "builtin" / "flight_telemetry_project"
    flight_telemetry_project.mkdir(parents=True)
    stored_apps: list[Path] = []

    class FakeAgiEnv:
        session_for_app_calls: list[tuple[Path, str, int]] = []

        @classmethod
        def session_for_app(cls, *, apps_path: Path, app: str, verbose: int):
            cls.session_for_app_calls.append((apps_path, app, verbose))
            return cls(apps_path=apps_path, app=app, verbose=verbose)

        @classmethod
        def for_app(cls, **_kwargs):
            raise AssertionError("ANALYSIS must not borrow the process singleton")

        def __init__(self, *, apps_path: Path, app: str, verbose: int):
            self.apps_path = apps_path
            self.app = app
            self.verbose = verbose
            self.active_app = apps_path / "builtin" / app
            self.is_source_env = True
            self.is_worker_env = False

    fake_st = SimpleNamespace(
        session_state={},
        error=lambda message: (_ for _ in ()).throw(AssertionError(message)),
        stop=lambda: (_ for _ in ()).throw(AssertionError("st.stop should not be called")),
    )

    monkeypatch.setattr(module, "st", fake_st)
    monkeypatch.setattr(module, "AgiEnv", FakeAgiEnv)
    monkeypatch.setattr(module, "_page_apps_path", lambda: apps_path)
    monkeypatch.setattr(module, "load_last_active_app", lambda: None)
    monkeypatch.setattr(module, "store_last_active_app", stored_apps.append)

    env = module._initialize_analysis_env("flight_telemetry_project")

    assert env.apps_path == apps_path.resolve()
    assert env.app == "flight_telemetry_project"
    assert FakeAgiEnv.session_for_app_calls == [
        (apps_path.resolve(), "flight_telemetry_project", 0)
    ]
    assert fake_st.session_state["first_run"] is False
    assert fake_st.session_state["apps_path"] == str(apps_path.resolve())
    assert fake_st.session_state["app"] == "flight_telemetry_project"
    assert stored_apps == [flight_telemetry_project.resolve()]


def test_initialize_analysis_env_defaults_to_builtin_flight_telemetry_project(
    tmp_path: Path,
    monkeypatch,
):
    module = _load_analysis_module()
    apps_path = tmp_path / "apps"
    flight_telemetry_project = apps_path / "builtin" / "flight_telemetry_project"
    flight_telemetry_project.mkdir(parents=True)

    class FakeAgiEnv:
        session_for_app_calls: list[tuple[Path, str, int]] = []

        @classmethod
        def for_app(cls, *, apps_path: Path, app: str, verbose: int):
            raise AssertionError("analysis must not borrow the CLI singleton")

        @classmethod
        def session_for_app(cls, *, apps_path: Path, app: str, verbose: int):
            cls.session_for_app_calls.append((apps_path, app, verbose))
            return cls(apps_path=apps_path, app=app, verbose=verbose)

        def __init__(self, *, apps_path: Path, app: str, verbose: int):
            self.apps_path = apps_path
            self.app = app
            self.verbose = verbose
            self.active_app = apps_path / "builtin" / app
            self.is_source_env = True
            self.is_worker_env = False

    fake_st = SimpleNamespace(
        session_state={},
        error=lambda message: (_ for _ in ()).throw(AssertionError(message)),
        stop=lambda: (_ for _ in ()).throw(AssertionError("st.stop should not be called")),
    )

    monkeypatch.setattr(module, "st", fake_st)
    monkeypatch.setattr(module, "AgiEnv", FakeAgiEnv)
    monkeypatch.setattr(module, "_page_apps_path", lambda: apps_path)
    monkeypatch.setattr(module, "load_last_active_app", lambda: None)
    monkeypatch.setattr(module, "store_last_active_app", lambda _path: None)

    env = module._initialize_analysis_env(None)

    assert env.apps_path == apps_path.resolve()
    assert env.app == "flight_telemetry_project"
    assert FakeAgiEnv.session_for_app_calls == [
        (apps_path.resolve(), "flight_telemetry_project", 0)
    ]
    assert fake_st.session_state["first_run"] is False


def test_builtin_flight_telemetry_project_defaults_to_view_maps_and_enables_network_page():
    settings_path = Path("src/agilab/apps/builtin/flight_telemetry_project/src/app_settings.toml")
    cfg = _load_analysis_module()._read_config(settings_path)

    assert cfg["pages"]["default_view"] == "view_maps"
    assert cfg["pages"]["view_module"] == ["view_maps", "view_maps_network"]
    assert cfg["pages"].get("excluded_views", []) == []


def test_analysis_page_state_defaults_flight_to_view_maps_and_enables_network(tmp_path: Path):
    state_module = _load_analysis_state_module()
    view_maps = tmp_path / "view_maps.py"
    view_maps_network = tmp_path / "view_maps_network.py"
    view_barycentric = tmp_path / "view_barycentric.py"

    state = state_module.build_analysis_view_selection_state(
        pages_cfg={
            "default_view": "view_maps",
            "view_module": ["view_maps", "view_maps_network"],
        },
        current_page=None,
        configured_views=["view_maps", "view_maps_network"],
        resolved_pages={
            "view_maps": view_maps,
            "view_maps_network": view_maps_network,
            "view_barycentric": view_barycentric,
        },
        custom_view_lookup={},
    )

    assert state.view_names == ("view_barycentric", "view_maps", "view_maps_network")
    assert state.default_view_name == "view_maps"
    assert state.default_view_names == ("view_maps",)
    assert state.widget_selection == ("view_maps", "view_maps_network")
    assert state.selected_views == ("view_maps", "view_maps_network")
    assert state.config_view_module == ("view_maps", "view_maps_network")
    assert state.default_route_path is None


def test_analysis_page_state_sanitizes_stale_session_selection_before_widget(tmp_path: Path):
    state_module = _load_analysis_state_module()
    view_maps = tmp_path / "view_maps.py"
    view_maps_network = tmp_path / "view_maps_network.py"

    state = state_module.build_analysis_view_selection_state(
        pages_cfg={
            "default_view": "view_maps",
            "excluded_views": ["view_maps_network"],
        },
        current_page=None,
        configured_views=[],
        resolved_pages={
            "view_maps": view_maps,
            "view_maps_network": view_maps_network,
        },
        custom_view_lookup={},
        session_selection=["view_maps_network", "missing"],
        has_session_selection=True,
    )

    assert state.view_names == ("view_maps",)
    assert state.widget_selection == ("view_maps",)
    assert state.default_route_path is None


def test_analysis_page_state_supports_multiple_default_views(tmp_path: Path):
    state_module = _load_analysis_state_module()
    view_maps = tmp_path / "view_maps.py"
    view_barycentric = tmp_path / "view_barycentric.py"

    state = state_module.build_analysis_view_selection_state(
        pages_cfg={
            "default_views": ["view_maps", "view_barycentric"],
            "view_module": [],
        },
        current_page=None,
        configured_views=[],
        resolved_pages={
            "view_maps": view_maps,
            "view_barycentric": view_barycentric,
        },
        custom_view_lookup={},
    )

    assert state.default_view_name == "view_maps"
    assert state.default_view_names == ("view_maps", "view_barycentric")
    assert state.widget_selection == ("view_maps", "view_barycentric")
    assert state.config_view_module == ("view_maps", "view_barycentric")
    assert state.default_route_path is None


def test_analysis_page_state_keeps_custom_selection_as_resolved_config_path(tmp_path: Path):
    state_module = _load_analysis_state_module()
    custom_view = tmp_path / "custom_view.py"
    custom_key = str(custom_view)

    state = state_module.build_analysis_view_selection_state(
        pages_cfg={},
        current_page="main",
        configured_views=[],
        resolved_pages={},
        custom_view_lookup={custom_key: custom_view},
        session_selection=[custom_key],
        has_session_selection=True,
    )

    assert state.view_names == (custom_key,)
    assert state.selected_views == (custom_key,)
    assert state.config_view_module == (str(custom_view.resolve()),)
    assert state.default_route_path is None


def test_analysis_page_state_uses_default_only_before_explicit_session_selection(tmp_path: Path):
    state_module = _load_analysis_state_module()
    default_view = tmp_path / "view_barycentric.py"

    initial_state = state_module.build_analysis_view_selection_state(
        pages_cfg={"default_view": "view_barycentric", "view_module": []},
        current_page="main",
        configured_views=[],
        resolved_pages={"view_barycentric": default_view},
        custom_view_lookup={},
    )
    explicit_state = state_module.build_analysis_view_selection_state(
        pages_cfg={"default_view": "view_barycentric", "view_module": []},
        current_page="main",
        configured_views=[],
        resolved_pages={"view_barycentric": default_view},
        custom_view_lookup={},
        session_selection=[],
        has_session_selection=True,
    )

    assert initial_state.config_view_module == ("view_barycentric",)
    assert explicit_state.config_view_module == ()


def test_analysis_page_state_restricts_to_configured_normalized_views(tmp_path: Path):
    state_module = _load_analysis_state_module()
    view_maps = tmp_path / "view_maps.py"
    view_network = tmp_path / "view_maps_network.py"

    state = state_module.build_analysis_view_selection_state(
        pages_cfg={
            "restrict_to_view_module": True,
            "default_views": ["!! view_maps", "view_maps", "missing_view"],
        },
        current_page=None,
        configured_views=["?? view_maps", "view_maps", "view_maps_network"],
        resolved_pages={
            "view_maps": view_maps,
            "view_maps_network": view_network,
        },
        custom_view_lookup={},
    )

    assert state.view_names == ("view_maps", "view_maps_network")
    assert state.default_view_names == ("view_maps",)
    assert state.widget_selection == ("view_maps", "view_maps_network")
    assert state.config_view_module == ("view_maps", "view_maps_network")


def test_analysis_page_state_restricted_views_ignore_stale_session_selection(tmp_path: Path):
    state_module = _load_analysis_state_module()
    app_ui = tmp_path / "app_ui.py"
    training = tmp_path / "view_training_analysis.py"

    state = state_module.build_analysis_view_selection_state(
        pages_cfg={
            "restrict_to_view_module": True,
            "default_view": "app_ui",
        },
        current_page=None,
        configured_views=["app_ui"],
        resolved_pages={
            "app_ui": app_ui,
            "view_training_analysis": training,
        },
        custom_view_lookup={},
        session_selection=["view_training_analysis"],
        has_session_selection=True,
    )

    assert state.view_names == ("app_ui",)
    assert state.widget_selection == ("app_ui",)
    assert state.config_view_module == ("app_ui",)


def test_analysis_page_state_falls_back_to_all_views_when_restrict_config_is_empty(tmp_path: Path):
    state_module = _load_analysis_state_module()
    view_maps = tmp_path / "view_maps.py"
    custom_view = tmp_path / "custom.py"
    custom_key = str(custom_view)

    state = state_module.build_analysis_view_selection_state(
        pages_cfg={"restrict_to_view_module": True},
        current_page=None,
        configured_views=["missing_view"],
        resolved_pages={"view_maps": view_maps},
        custom_view_lookup={custom_key: custom_view},
    )

    assert state.view_names == (custom_key, "view_maps")
    assert state.widget_selection == ()


def test_app_surface_migration_selects_app_ui_by_default(tmp_path: Path):
    module = _load_analysis_module()
    active_app_path = tmp_path / "app_surface_project"
    surface_module = active_app_path / "src" / "demo_surface"
    surface_module.mkdir(parents=True)
    (surface_module / "app.py").write_text("def main():\n    pass\n", encoding="utf-8")
    (active_app_path / "src" / "app_settings.toml").write_text(
        """
[pages]
restrict_to_view_module = true
view_module = []

[app_surface]
title = "Demo surface"
entrypoint = "demo_surface/app.py"
default = "streamlit"
""".lstrip(),
        encoding="utf-8",
    )
    cfg = {"pages": {"restrict_to_view_module": True, "view_module": []}}

    changed = module._migrate_declared_app_surface_config(active_app_path, cfg)

    assert changed is True
    assert cfg["pages"]["restrict_to_view_module"] is True
    assert cfg["pages"]["view_module"] == ["app_ui"]
    assert "app_ui" not in cfg["pages"]
    assert cfg["app_surface"]["entrypoint"] == "demo_surface/app.py"


def test_app_ui_label_uses_declared_title_not_internal_route() -> None:
    module = _load_analysis_module()
    builtin_names = {"app_ui", "view_maps"}

    assert (
        module._view_label(
            "app_ui",
            builtin_names,
            app_surface_cfg={
                "title": "PyTorch Playground",
                "entrypoint": "pytorch_playground/app_surface.py",
            },
        )
        == "PyTorch Playground"
    )
    assert (
        module._view_label(
            "app_ui",
            builtin_names,
            app_ui_page_cfg={
                "title": "Flight Telemetry Project",
                "entrypoint": "demo/ui.py",
            },
        )
        == "Flight Telemetry"
    )
    assert module._view_label("app_ui", builtin_names) == "App UI"
    assert module._view_label("view_maps", builtin_names) == "view_maps"


def test_analysis_page_state_handles_invalid_and_unresolved_defaults(tmp_path: Path):
    state_module = _load_analysis_state_module()

    assert state_module.normalize_view_name(None) == ""
    assert state_module.normalize_view_name("") == ""
    assert state_module._resolve_default_view(42, (), {}, {}) == (None, None)
    assert state_module._resolve_default_view("   ", (), {}, {}) == (None, None)
    assert state_module._resolve_default_view("missing_path", ("missing_path",), {}, {}) == (None, None)


def test_create_analysis_page_bundle_writes_blank_template(tmp_path: Path, monkeypatch):
    module = _load_analysis_module()

    entrypoint = module._create_analysis_page_bundle(tmp_path, "demo_view", "")

    assert entrypoint == tmp_path / "demo_view" / "src" / "demo_view" / "demo_view.py"
    assert entrypoint.exists()
    assert (tmp_path / "demo_view" / "README.md").is_file()
    assert (tmp_path / "demo_view" / "src" / "demo_view" / "__init__.py").is_file()

    contract = tomllib.loads((tmp_path / "demo_view" / "agilab.template.toml").read_text(encoding="utf-8"))
    assert contract["entrypoint"] == "src/demo_view/demo_view.py"
    assert "src/demo_view/view_demo.py" not in (tmp_path / "demo_view" / "agilab.template.toml").read_text(
        encoding="utf-8"
    )

    pyproject = tomllib.loads((tmp_path / "demo_view" / "pyproject.toml").read_text(encoding="utf-8"))
    assert pyproject["project"]["name"] == "view-demo-view"
    dependencies = pyproject["project"]["dependencies"]
    assert any(dependency.startswith("agi-web>=") for dependency in dependencies)
    assert not any(dependency.startswith("streamlit") for dependency in dependencies)
    assert any(dependency.startswith("agi-env>=") for dependency in dependencies)

    template_text = entrypoint.read_text(encoding="utf-8")
    assert "except (ImportError, ModuleNotFoundError, OSError) as exc" in template_text
    assert 'PAGE_TITLE = "demo_view"' in template_text
    assert 'PAGE_HELP_HTML = "explore-help.html"' in template_text
    assert "src/view_demo/view_demo.py" not in template_text
    assert "get_docs_menu_items(html_file=PAGE_HELP_HTML)" in template_text

    fake_streamlit = _FakeAnalysisTemplateStreamlit()
    import agi_web

    monkeypatch.setitem(sys.modules, "agi_web.python_ui", fake_streamlit)
    monkeypatch.setattr(agi_web, "python_ui", fake_streamlit, raising=False)
    spec = importlib.util.spec_from_file_location("generated_demo_view", entrypoint)
    assert spec is not None and spec.loader is not None
    generated_module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(generated_module)

    generated_module.main()

    assert ("title", "demo_view") in fake_streamlit.events
    assert any(event == "info" and "AGILAB Analysis" in str(value) for event, value in fake_streamlit.events)


def test_clone_source_label_falls_back_to_absolute_path(tmp_path: Path):
    module = _load_analysis_module()
    page_file = tmp_path / "view_demo.py"
    page_file.write_text("", encoding="utf-8")
    foreign_root = tmp_path / "other_root"
    foreign_root.mkdir()

    label = module._clone_source_label(page_file, foreign_root)

    assert label == f"view_demo ({page_file})"


def test_analysis_view_profile_describes_known_and_custom_views():
    module = _load_analysis_module()

    assert module._analysis_view_profile("view_maps")[0] == "Map evidence"
    assert module._analysis_view_profile("view_live_artifacts")[0] == "Live artifacts"
    assert module._analysis_view_profile("/tmp/custom_page.py")[0] == "Custom analysis"


def test_scan_analysis_artifacts_counts_supported_outputs(tmp_path: Path):
    module = _load_analysis_module()
    data_root = tmp_path / "export" / "flight"
    (data_root / "dataset").mkdir(parents=True)
    (data_root / "dataset" / "tracks.csv").write_text("x\n", encoding="utf-8")
    (data_root / "dataset" / "summary.json").write_text("{}\n", encoding="utf-8")
    (data_root / "dataset" / "notes.txt").write_text("ignore\n", encoding="utf-8")

    summary = module._scan_analysis_artifacts(data_root)

    assert summary["count"] == 2
    assert summary["examples"] == ["dataset/summary.json", "dataset/tracks.csv"]
    assert summary["exists"] is True


def test_terminate_process_quietly_kills_and_reaps_after_timeout():
    module = _load_analysis_module()

    class _FakeProcess:
        def __init__(self):
            self.terminated = False
            self.killed = False
            self.wait_calls = 0

        def poll(self):
            return None

        def terminate(self):
            self.terminated = True

        def kill(self):
            self.killed = True

        def wait(self, timeout: int):
            self.wait_calls += 1
            if self.wait_calls == 1:
                raise module.subprocess.TimeoutExpired(cmd="demo", timeout=timeout)
            return -9

    process = _FakeProcess()

    module._terminate_process_quietly(process)

    assert process.terminated is True
    assert process.killed is True
    assert process.wait_calls == 2


def test_wait_owned_preparation_process_times_out_and_reaps(monkeypatch):
    module = _load_analysis_module()

    class _NeverFinishes:
        def __init__(self):
            self.terminated = False
            self.reaped = False

        def poll(self):
            return None

        def wait(self, timeout=None):
            if not self.terminated:
                raise module.subprocess.TimeoutExpired(cmd="uv sync", timeout=timeout)
            self.reaped = True
            return -15

        def terminate(self):
            self.terminated = True

        def kill(self):
            raise AssertionError("terminate should be sufficient")

    process = _NeverFinishes()
    monkeypatch.setattr(
        module,
        "_ANALYSIS_PREPARATION_PROCESS_TIMEOUT_SECONDS",
        0.01,
    )

    with pytest.raises(RuntimeError, match="preparation timed out"):
        module._wait_owned_preparation_process(process)

    assert process.terminated is True
    assert process.reaped is True


@pytest.mark.skipif(os.name == "nt", reason="POSIX process-group regression")
def test_terminate_process_quietly_stops_owned_descendant_tree(tmp_path):
    module = _load_analysis_module()
    child_pid_path = tmp_path / "child.pid"
    parent_code = (
        "import subprocess, sys, time\n"
        "from pathlib import Path\n"
        "child = subprocess.Popen([sys.executable, '-c', "
        "'import time; time.sleep(30)'])\n"
        f"Path({str(child_pid_path)!r}).write_text(str(child.pid), encoding='utf-8')\n"
        "time.sleep(30)\n"
    )
    process = subprocess.Popen(
        [sys.executable, "-c", parent_code],
        start_new_session=True,
    )
    setattr(process, "_agilab_owned_process_group", True)
    try:
        deadline = time.monotonic() + 5
        while not child_pid_path.exists():
            if time.monotonic() >= deadline:
                raise TimeoutError("descendant PID was not published")
            time.sleep(0.01)
        child_pid = int(child_pid_path.read_text(encoding="utf-8"))

        module._terminate_process_quietly(process)

        assert process.poll() is not None
        try:
            child = psutil.Process(child_pid)
            child.wait(timeout=3)
        except psutil.NoSuchProcess:
            pass
        else:
            assert not child.is_running() or child.status() == psutil.STATUS_ZOMBIE
    finally:
        if process.poll() is None:
            with contextlib.suppress(OSError):
                os.killpg(process.pid, signal.SIGKILL)
            process.wait(timeout=5)


@pytest.mark.skipif(os.name == "nt", reason="POSIX process-group regression")
def test_wait_owned_preparation_process_stops_child_after_wrapper_exits(tmp_path):
    module = _load_analysis_module()
    child_pid_path = tmp_path / "detached-child.pid"
    ownership_token = f"analysis-test-{os.getpid()}-{time.monotonic_ns()}"
    parent_code = (
        "import subprocess, sys\n"
        "from pathlib import Path\n"
        "child = subprocess.Popen([sys.executable, '-c', "
        "'import time; time.sleep(30)'])\n"
        f"Path({str(child_pid_path)!r}).write_text(str(child.pid), encoding='utf-8')\n"
    )
    process_env = dict(os.environ)
    process_env[module._ANALYSIS_PREPARATION_TOKEN_ENV] = ownership_token
    process = subprocess.Popen(
        [sys.executable, "-c", parent_code],
        start_new_session=True,
        env=process_env,
    )
    setattr(process, "_agilab_owned_process_group", True)
    setattr(process, "_agilab_owned_process_group_id", process.pid)
    setattr(process, "_agilab_owned_process_token", ownership_token)
    setattr(process, "_agilab_owned_process_started_at", time.time())
    setattr(
        process,
        "_agilab_owned_process_username",
        psutil.Process(os.getpid()).username(),
    )
    child_pid: int | None = None
    try:
        deadline = time.monotonic() + 5
        while not child_pid_path.exists():
            if time.monotonic() >= deadline:
                raise TimeoutError("descendant PID was not published")
            time.sleep(0.01)
        child_pid = int(child_pid_path.read_text(encoding="utf-8"))
        process.wait(timeout=5)
        assert process.poll() == 0
        assert psutil.Process(child_pid).is_running()

        assert module._wait_owned_preparation_process(process) == 0

        try:
            child = psutil.Process(child_pid)
            child.wait(timeout=3)
        except psutil.NoSuchProcess:
            pass
        else:
            assert not child.is_running() or child.status() == psutil.STATUS_ZOMBIE
    finally:
        if child_pid is not None:
            with contextlib.suppress(psutil.NoSuchProcess):
                child = psutil.Process(child_pid)
                if child.is_running() and child.status() != psutil.STATUS_ZOMBIE:
                    child.kill()
                    child.wait(timeout=3)
        with contextlib.suppress(OSError, subprocess.TimeoutExpired):
            os.killpg(process.pid, signal.SIGKILL)
            process.wait(timeout=5)


def test_terminate_process_quietly_rejects_unreaped_parent_after_kill_timeout(
    monkeypatch,
):
    module = _load_analysis_module()
    monkeypatch.setattr(
        module,
        "_ANALYSIS_PREPARATION_TERMINATE_TIMEOUT_SECONDS",
        0.01,
    )

    class _UnreapedProcess:
        pid = 999_999_999

        def __init__(self):
            self.terminate_calls = 0
            self.kill_calls = 0
            self.wait_calls = 0

        def poll(self):
            return None

        def terminate(self):
            self.terminate_calls += 1

        def kill(self):
            self.kill_calls += 1

        def wait(self, timeout=None):
            self.wait_calls += 1
            raise module.subprocess.TimeoutExpired(cmd="uv sync", timeout=timeout)

    process = _UnreapedProcess()

    with pytest.raises(RuntimeError, match="parent pid 999999999 was not reaped"):
        module._terminate_process_quietly(process)

    assert process.terminate_calls == 1
    assert process.kill_calls == 1
    assert process.wait_calls == 2


def test_terminate_process_quietly_rejects_inaccessible_owned_token_candidate(
    monkeypatch,
):
    module = _load_analysis_module()
    started_at = time.time()

    class _CompletedWrapper:
        pid = 7001
        _agilab_owned_process_group = False
        _agilab_owned_process_token = "owned-token"
        _agilab_owned_process_started_at = started_at
        _agilab_owned_process_username = "analysis-owner"

        @staticmethod
        def poll():
            return 0

    class _InaccessibleCandidate:
        pid = 7002

        @staticmethod
        def create_time():
            return started_at

        @staticmethod
        def username():
            return "analysis-owner"

        def environ(self):
            raise module.psutil.AccessDenied(self.pid)

    monkeypatch.setattr(
        module.psutil,
        "process_iter",
        lambda attrs: iter([_InaccessibleCandidate()]),
    )

    with pytest.raises(RuntimeError, match="ownership token unavailable.*7002"):
        module._terminate_process_quietly(_CompletedWrapper())


def test_analysis_preparation_interruption_terminates_and_reaps_owned_process(
    tmp_path: Path,
    monkeypatch,
):
    module = _load_analysis_module()
    project_root = tmp_path / "page_project"
    project_root.mkdir()
    (project_root / "pyproject.toml").write_text(
        "[project]\nname='page-project'\n",
        encoding="utf-8",
    )
    view_path = project_root / "view_demo.py"
    view_path.write_text("", encoding="utf-8")

    class _InterruptedProcess:
        def __init__(self):
            self.terminated = False
            self.reaped = False

        def wait(self, timeout=None):
            if not self.terminated:
                raise KeyboardInterrupt
            self.reaped = True
            return -15

        def poll(self):
            return None

        def terminate(self):
            self.terminated = True

        def kill(self):
            raise AssertionError("terminate should be sufficient")

    process = _InterruptedProcess()
    guard_exited = False

    class _Registry:
        @staticmethod
        def get(**_kwargs):
            return None

        @staticmethod
        @contextmanager
        def preparation_guard(**_kwargs):
            nonlocal guard_exited
            try:
                yield
            finally:
                guard_exited = True

    env = SimpleNamespace(
        is_source_env=False,
        logger=SimpleNamespace(
            info=lambda *_args, **_kwargs: None,
            warning=lambda *_args, **_kwargs: None,
        ),
    )
    monkeypatch.setattr(module, "DEFAULT_SIDECAR_REGISTRY", _Registry())
    monkeypatch.setattr(module, "exec_bg", lambda *_args, **_kwargs: process)

    with pytest.raises(KeyboardInterrupt):
        module._ensure_prepared_analysis_sidecar(
            env=env,
            view_page=view_path,
            active_app="demo_project",
            page_root=project_root,
            project="demo_project",
            registry_key="demo",
            uv=["uv"],
            uv_process_env={},
        )

    assert process.terminated is True
    assert process.reaped is True
    assert guard_exited is True


def test_is_hosted_analysis_runtime_uses_agi_env_envars():
    module = _load_analysis_module()

    assert module._is_hosted_analysis_runtime(SimpleNamespace(envars={})) is False
    assert module._is_hosted_analysis_runtime(SimpleNamespace(envars={"SPACE_HOST": "demo.hf.space"})) is True
    assert module._is_hosted_analysis_runtime(SimpleNamespace(envars={"SPACE_ID": "user/demo"})) is True


def test_is_hosted_analysis_runtime_uses_process_environment(monkeypatch):
    module = _load_analysis_module()

    monkeypatch.setenv("SPACE_ID", "user/demo")

    assert module._is_hosted_analysis_runtime(SimpleNamespace(envars={})) is True


def test_render_view_page_uses_inline_rendering_in_hf_space(tmp_path: Path, monkeypatch):
    module = _load_analysis_module()
    view_path = tmp_path / "view_demo.py"
    view_path.write_text("", encoding="utf-8")
    inline_calls: list[tuple[Path, str]] = []

    class _Column:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    fake_logger = SimpleNamespace(info=lambda *_args, **_kwargs: None, error=lambda *_args, **_kwargs: None)
    fake_env = SimpleNamespace(
        apps_path=None,
        target=None,
        app=None,
        active_app="",
        AGILAB_LOG_ABS=tmp_path,
        envars={},
        logger=fake_logger,
    )
    fake_st = SimpleNamespace(
        session_state={"env": fake_env},
        columns=lambda _spec: [_Column(), _Column(), _Column()],
        button=lambda *_args, **_kwargs: False,
        subheader=lambda *_args, **_kwargs: None,
        markdown=lambda *_args, **_kwargs: None,
    )

    async def _capture_inline(path: Path, active_app: str) -> None:
        inline_calls.append((path, active_app))

    monkeypatch.setenv("SPACE_ID", "user/demo")
    monkeypatch.setattr(module, "st", fake_st)
    monkeypatch.setattr(module, "_render_view_page_inline", _capture_inline)
    monkeypatch.setattr(
        module,
        "_ensure_sidecar",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("HF Space must not launch localhost sidecar")),
    )

    asyncio.run(module.render_view_page(view_path))

    assert inline_calls == [(view_path, "")]


def test_render_view_page_inline_executes_page_main_with_active_app(tmp_path: Path, monkeypatch):
    module = _load_analysis_module()
    fake_streamlit = types.ModuleType("streamlit")
    fake_streamlit.session_state = {"_agilab_page_configured": True}
    fake_streamlit.error = lambda *_args, **_kwargs: None
    fake_streamlit.info = lambda *_args, **_kwargs: None
    fake_streamlit.warning = lambda *_args, **_kwargs: None
    fake_streamlit.caption = lambda *_args, **_kwargs: None

    def _forbidden_set_page_config(*_args, **_kwargs):
        raise AssertionError("set_page_config should be suppressed during inline render")

    fake_streamlit.set_page_config = _forbidden_set_page_config
    import agi_web

    monkeypatch.setitem(sys.modules, "agi_web.python_ui", fake_streamlit)
    monkeypatch.setattr(agi_web, "python_ui", fake_streamlit, raising=False)
    monkeypatch.setattr(module, "st", fake_streamlit)

    active_app = tmp_path / "flight_telemetry_project"
    active_app.mkdir()
    page_path = tmp_path / "demo_view.py"
    page_path.write_text(
        """
import argparse
from agi_web import python_ui as st
from agi_pages.runtime import configure_streamlit_page

def main():
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--active-app", required=True)
    args, _ = parser.parse_known_args()
    st.session_state["inline_active_app"] = args.active_app
    configure_streamlit_page(st, title="Inline view")
""",
        encoding="utf-8",
    )

    asyncio.run(module._render_view_page_inline(page_path, str(active_app)))

    assert fake_streamlit.session_state["inline_active_app"] == str(active_app)


def test_render_view_page_inline_scopes_app_and_owned_editable_dependencies(
    tmp_path: Path,
    monkeypatch,
) -> None:
    module = _load_analysis_module()
    coordination = types.ModuleType("agilab_inline_editable_coordination")
    monkeypatch.setitem(sys.modules, coordination.__name__, coordination)

    active_app = tmp_path / "demo_project"
    app_source = active_app / "src"
    app_source.mkdir(parents=True)
    (app_source / "app_inline_helper.py").write_text(
        'VALUE = "app"\n',
        encoding="utf-8",
    )

    dependency_project = tmp_path / "manager_dependency"
    dependency_source = dependency_project / "src"
    dependency_source.mkdir(parents=True)
    (dependency_source / "manager_inline_dependency.py").write_text(
        'VALUE = "manager"\n',
        encoding="utf-8",
    )

    python_version = f"{sys.version_info.major}.{sys.version_info.minor}"
    manager_venv = active_app / ".venv"
    manager_venv.mkdir()
    (manager_venv / "pyvenv.cfg").write_text(
        f"version_info = {python_version}.0\n",
        encoding="utf-8",
    )
    site_packages = (
        manager_venv / "Lib" / "site-packages"
        if os.name == "nt"
        else manager_venv / "lib" / f"python{python_version}" / "site-packages"
    )
    site_packages.mkdir(parents=True)
    (site_packages / "manager-dependency.pth").write_text(
        f"{dependency_source}\n",
        encoding="utf-8",
    )
    dist_info = site_packages / "manager_dependency-1.0.dist-info"
    dist_info.mkdir()
    (dist_info / "direct_url.json").write_text(
        json.dumps(
            {
                "url": dependency_project.resolve().as_uri(),
                "dir_info": {"editable": True},
            }
        ),
        encoding="utf-8",
    )

    view_dir = tmp_path / "views"
    view_dir.mkdir()
    (view_dir / "view_inline_helper.py").write_text(
        'VALUE = "view"\n',
        encoding="utf-8",
    )
    page_path = view_dir / "demo_view.py"
    page_path.write_text(
        "import app_inline_helper\n"
        "import manager_inline_dependency\n"
        "import view_inline_helper\n"
        "import agilab_inline_editable_coordination as coordination\n\n"
        "def main():\n"
        "    coordination.values = (\n"
        "        view_inline_helper.VALUE,\n"
        "        app_inline_helper.VALUE,\n"
        "        manager_inline_dependency.VALUE,\n"
        "    )\n",
        encoding="utf-8",
    )
    original_path = list(sys.path)

    asyncio.run(module._render_view_page_inline(page_path, str(active_app)))

    assert coordination.values == ("view", "app", "manager")
    assert sys.path == original_path
    for imported_name in (
        "view_inline_helper",
        "app_inline_helper",
        "manager_inline_dependency",
    ):
        assert imported_name not in sys.modules


def test_render_view_page_inline_fails_fast_and_restores_process_state(tmp_path: Path, monkeypatch):
    module = _load_analysis_module()
    coordination = types.ModuleType("agilab_inline_test_coordination")
    monkeypatch.setitem(sys.modules, coordination.__name__, coordination)
    slow_page = tmp_path / "slow_view.py"
    slow_page.write_text(
        """
import agilab_inline_test_coordination as coordination

async def main():
    coordination.started.set()
    await coordination.release.wait()
""",
        encoding="utf-8",
    )
    other_page = tmp_path / "other_view.py"
    other_page.write_text("def main():\n    return None\n", encoding="utf-8")
    failing_page = tmp_path / "failing_view.py"
    failing_page.write_text(
        "async def main():\n    raise RuntimeError('inline boom')\n",
        encoding="utf-8",
    )
    original_argv = list(sys.argv)
    original_path = list(sys.path)

    async def exercise() -> None:
        coordination.started = asyncio.Event()
        coordination.release = asyncio.Event()
        first = asyncio.create_task(
            module._render_view_page_inline(slow_page, "alpha_project")
        )
        await asyncio.wait_for(coordination.started.wait(), timeout=2)
        with pytest.raises(module.HostedAnalysisBusyError, match="Another hosted analysis"):
            await module._render_view_page_inline(other_page, "beta_project")
        coordination.release.set()
        await asyncio.wait_for(first, timeout=2)

        with pytest.raises(RuntimeError, match="inline boom"):
            await module._render_view_page_inline(failing_page, "alpha_project")
        # The failing render must release the lease for the next session.
        await module._render_view_page_inline(other_page, "beta_project")

    asyncio.run(exercise())

    assert sys.argv == original_argv
    assert sys.path == original_path


def test_render_view_page_inline_isolates_transitive_helper_modules(
    tmp_path: Path,
    monkeypatch,
) -> None:
    module = _load_analysis_module()
    coordination = types.ModuleType("agilab_inline_helper_coordination")
    monkeypatch.setitem(sys.modules, coordination.__name__, coordination)
    alpha_dir = tmp_path / "alpha"
    beta_dir = tmp_path / "beta"
    alpha_dir.mkdir()
    beta_dir.mkdir()
    alpha_helper = alpha_dir / "helper.py"
    alpha_helper.write_text('VALUE = "alpha"\n', encoding="utf-8")
    beta_helper = beta_dir / "helper.py"
    beta_helper.write_text('VALUE = "beta"\n', encoding="utf-8")
    beta_page = beta_dir / "view.py"
    beta_page.write_text(
        "import helper\n"
        "import agilab_inline_helper_coordination as coordination\n\n"
        "def main():\n"
        "    coordination.value = helper.VALUE\n",
        encoding="utf-8",
    )
    helper_spec = importlib.util.spec_from_file_location("helper", alpha_helper)
    assert helper_spec is not None and helper_spec.loader is not None
    original_helper = importlib.util.module_from_spec(helper_spec)
    helper_spec.loader.exec_module(original_helper)
    monkeypatch.setitem(sys.modules, "helper", original_helper)
    inline_modules_before = {
        name for name in sys.modules if name.startswith("agilab_analysis_inline_")
    }

    asyncio.run(module._render_view_page_inline(beta_page, "beta_project"))

    assert coordination.value == "beta"
    assert sys.modules["helper"] is original_helper
    assert {
        name for name in sys.modules if name.startswith("agilab_analysis_inline_")
    } == inline_modules_before
