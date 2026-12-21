from __future__ import annotations

from contextlib import contextmanager
import importlib
import json
import multiprocessing
import os
from pathlib import Path
import socket
import sys
import threading
import time
import tomllib
import types
from types import SimpleNamespace

import pytest


def _import_pipeline_run_controls():
    repo_root = Path(__file__).resolve().parents[1]
    src_root = Path(__file__).resolve().parents[1] / "src"
    package_root = src_root / "agilab"
    src_root_str = str(src_root)
    package_root_str = str(package_root)
    for import_root in (str(repo_root), src_root_str):
        if import_root not in sys.path:
            sys.path.insert(0, import_root)
    pkg = sys.modules.get("agilab")
    if pkg is None or not hasattr(pkg, "__path__"):
        pkg = types.ModuleType("agilab")
        pkg.__path__ = [package_root_str]
        pkg.__file__ = str(package_root / "__init__.py")
        sys.modules["agilab"] = pkg
    elif package_root_str not in list(pkg.__path__):
        pkg.__path__ = [package_root_str, *list(pkg.__path__)]
    importlib.invalidate_caches()
    # Import the implementation directly so another test importing the legacy
    # compatibility shim first cannot leave copied helper globals behind.
    return importlib.import_module("agilab.pipeline.pipeline_run_controls")



def _read_owned_pipeline_lock_payload(module, handle):
    with handle["io_lock"]:
        return module._read_pipeline_lock_payload(Path(handle["path"]))


def _pipeline_lock_process(root: str, ready, release) -> None:
    module = _import_pipeline_run_controls()
    module.st = _FakeStreamlit()
    root_path = Path(root)
    env = SimpleNamespace(
        app="demo",
        target="demo",
        home_abs=root_path,
        resolve_share_path=lambda relative: root_path / "share" / relative,
    )
    handle = module._acquire_pipeline_run_lock(env, "page")
    ready.put(bool(handle))
    release.wait(timeout=10)
    module._release_pipeline_run_lock(handle, "page")


class _FakePlaceholder:
    def __init__(self) -> None:
        self.codes: list[str] = []
        self.code_kwargs: list[dict] = []
        self.captions: list[str] = []

    def code(self, value: str, **kwargs) -> None:
        self.codes.append(value)
        self.code_kwargs.append(kwargs)

    def caption(self, value: str) -> None:
        self.captions.append(value)


class _FakeStreamlit:
    def __init__(self, session_state: dict | None = None) -> None:
        self.session_state = session_state or {}
        self.messages: list[tuple[str, str]] = []

    def error(self, message: str) -> None:
        self.messages.append(("error", str(message)))

    def warning(self, message: str) -> None:
        self.messages.append(("warning", str(message)))

    def info(self, message: str) -> None:
        self.messages.append(("info", str(message)))

    def success(self, message: str) -> None:
        self.messages.append(("success", str(message)))

    @contextmanager
    def spinner(self, message: str):
        self.messages.append(("spinner", str(message)))
        yield


def test_pipeline_run_controls_payloads_logs_and_log_file_setup(tmp_path, monkeypatch):
    module = _import_pipeline_run_controls()
    fake_st = _FakeStreamlit()
    monkeypatch.setattr(module, "st", fake_st)
    monkeypatch.setattr(module._pipeline_runtime, "mlflow_tracking_uri", lambda _env: "sqlite:///mlflow.db")
    monkeypatch.setattr(module._pipeline_stages, "stage_summary", lambda _entry, width=80: f"summary:{width}")

    env = SimpleNamespace(app="demo", runenv=tmp_path / "logs")
    run_name, tags, params, text_artifacts = module._mlflow_parent_payload(
        env,
        tmp_path / "lab",
        tmp_path / "lab_stages.toml",
        [0, 2],
    )

    assert run_name == "demo:lab:pipeline"
    assert tags["agilab.tracking_uri"] == "sqlite:///mlflow.db"
    assert params["sequence"] == "1,3"
    assert params["stage_count"] == 2
    assert params["profile"] == "balanced"
    assert params["max_workers"] == 1
    assert params["wave_count"] == 0
    assert params["agilab_version"]
    assert json.loads(text_artifacts["pipeline_metadata/sequence.json"])["sequence"] == [1, 3]

    stage_name, stage_tags, stage_params, stage_artifacts = module._mlflow_stage_payload(
        env,
        tmp_path / "lab",
        tmp_path / "lab_stages.toml",
        stage_index=1,
        entry={"D": "desc", "Q": "question", "M": "model", "C": "print(1)"},
        engine="agi.run",
        runtime_root="/runtime",
    )

    assert stage_name == "demo:lab:stage_2"
    assert stage_tags["agilab.summary"] == "summary:80"
    assert stage_params["engine"] == "agi.run"
    assert json.loads(stage_artifacts["stage_2/stage_entry.json"])["stage_index"] == 2

    for idx in range(205):
        module._append_run_log("trim", f"log-{idx}")
    assert len(fake_st.session_state["trim__run_logs"]) == 200
    assert fake_st.session_state["trim__run_logs"][0] == "log-5"

    log_file = tmp_path / "nested" / "run.log"
    placeholder = _FakePlaceholder()
    fake_st.session_state["page__run_log_file"] = str(log_file)
    module._push_run_log("page", "line one\n", placeholder)

    assert log_file.read_text(encoding="utf-8") == "line one\n"
    assert placeholder.codes[-1].endswith("line one\n")
    assert placeholder.code_kwargs[-1]["height"] == module.PIPELINE_RUN_LOG_HEIGHT

    secret = "sink-super-secret-value"
    module._push_run_log(
        "page",
        f"OPENAI_API_KEY={secret}\nAuthorization: Bearer {secret}",
        placeholder,
    )
    assert secret not in "\n".join(fake_st.session_state["page__run_logs"])
    assert secret not in log_file.read_text(encoding="utf-8")
    assert secret not in placeholder.codes[-1]
    assert "<redacted>" in placeholder.codes[-1]

    prepared, error = module._prepare_run_log_file("page", env, "bad prefix !")
    assert error is None
    assert prepared is not None
    assert prepared.name.startswith("bad_prefix_")
    assert prepared.name.endswith(".log.gz")
    module._push_run_log("page", "compressed message")
    from agilab.environment.log_storage import read_log_text

    assert read_log_text(prepared) == "compressed message\n"
    assert fake_st.session_state["page__last_run_log_file"] == str(prepared)

    bad_env = SimpleNamespace(app="demo", runenv=object())
    prepared, error = module._prepare_run_log_file("broken", bad_env, "run")
    assert prepared is None
    assert error
    assert "broken__run_log_file" not in fake_st.session_state


def test_stage_subprocess_redacts_stdout_stderr_and_failures(tmp_path, monkeypatch):
    module = _import_pipeline_run_controls()
    secret = "stage-super-secret-value"

    monkeypatch.setattr(
        module.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(
            stdout=f"OPENAI_API_KEY={secret}\n",
            stderr=f"Authorization: Bearer {secret}\n",
            returncode=0,
        ),
    )
    output = module._run_stage_subprocess(
        ["python", "stage.py"], cwd=tmp_path, extra_env={}
    )
    assert secret not in output
    assert output.count("<redacted>") == 2

    monkeypatch.setattr(
        module.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(
            stdout="",
            stderr=f"TOKEN={secret}\n",
            returncode=1,
        ),
    )
    with pytest.raises(RuntimeError) as exc_info:
        module._run_stage_subprocess(
            ["python", "stage.py"], cwd=tmp_path, extra_env={}
        )
    assert secret not in str(exc_info.value)
    assert "<redacted>" in str(exc_info.value)


def test_pipeline_run_controls_lock_helpers_cover_owner_and_lifecycle_edges(tmp_path, monkeypatch):
    module = _import_pipeline_run_controls()
    fake_st = _FakeStreamlit()
    monkeypatch.setattr(module, "st", fake_st)

    env = SimpleNamespace(
        app="demo",
        target="",
        home_abs=tmp_path,
        resolve_share_path=lambda relative: tmp_path / "share" / relative,
    )
    lock_path = module._pipeline_lock_path(env)
    assert lock_path == tmp_path / "share" / ".control" / "pipeline" / "demo" / "pipeline_run.lock"

    fallback_env = SimpleNamespace(app="fallback", target="", home_abs=tmp_path)
    fallback_path = module._pipeline_lock_path(fallback_env)
    assert fallback_path == (tmp_path / ".agilab_pipeline" / "fallback" / "pipeline_run.lock").resolve(
        strict=False
    )

    host = socket.gethostname()
    assert module._pipeline_lock_owner_alive({"host": "other", "pid": os.getpid()}) is None
    assert module._pipeline_lock_owner_alive({"host": host, "pid": "bad"}) is None
    assert module._pipeline_lock_owner_alive({"host": host, "pid": 0}) is None

    monkeypatch.setattr(module.os, "kill", lambda *_args: (_ for _ in ()).throw(ProcessLookupError()))
    assert module._pipeline_lock_owner_alive({"host": host, "pid": 123}) is False
    monkeypatch.setattr(module.os, "kill", lambda *_args: (_ for _ in ()).throw(PermissionError()))
    assert module._pipeline_lock_owner_alive({"host": host, "pid": 123}) is True
    monkeypatch.setattr(module.os, "kill", lambda *_args: (_ for _ in ()).throw(OSError()))
    assert module._pipeline_lock_owner_alive({"host": host, "pid": 123}) is None

    direct_lock = tmp_path / "direct.lock"
    monkeypatch.setattr(module, "_pipeline_lock_path", lambda _env: direct_lock)
    monkeypatch.setenv("AGILAB_PIPELINE_LOCK_TTL_SEC", "1")

    assert module._inspect_pipeline_run_lock(env) is None

    direct_lock.write_text(json.dumps({"host": "remote", "pid": 123, "app": "demo"}), encoding="utf-8")
    old = module.time.time() - 10
    os.utime(direct_lock, (old, old))
    state = module._inspect_pipeline_run_lock(env)

    assert state is not None
    assert state["is_stale"] is True
    assert "heartbeat expired" in state["stale_reason"]
    assert "host=remote" in state["owner_text"]

    assert module._clear_pipeline_run_lock(env, "page", reason="test") is True
    assert direct_lock.exists()
    assert module._read_pipeline_lock_payload(direct_lock) == {}
    assert module._clear_pipeline_run_lock(env, "page", reason="already gone") is True


def test_pipeline_lock_payload_read_retries_transient_heartbeat_rewrite(tmp_path, monkeypatch):
    module = _import_pipeline_run_controls()
    lock_path = tmp_path / "pipeline-run.lock"
    expected = {"token": "holder", "heartbeat_at": 123.0}
    lock_path.write_text(json.dumps(expected), encoding="utf-8")
    real_json_load = module.json.load
    attempts = 0
    sleeps = []

    def _flaky_json_load(stream):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise json.JSONDecodeError("transient heartbeat rewrite", "", 0)
        return real_json_load(stream)

    monkeypatch.setattr(module.json, "load", _flaky_json_load)
    monkeypatch.setattr(module.time, "sleep", sleeps.append)

    assert module._read_pipeline_lock_payload(lock_path) == expected
    assert attempts == 2
    assert sleeps == [0.001]


def test_pipeline_run_controls_acquire_refresh_release_and_busy_lock(tmp_path, monkeypatch):
    module = _import_pipeline_run_controls()
    fake_st = _FakeStreamlit()
    monkeypatch.setattr(module, "st", fake_st)
    monkeypatch.setenv("AGILAB_PIPELINE_LOCK_TTL_SEC", "1")

    env = SimpleNamespace(
        app="demo",
        target="demo-target",
        home_abs=tmp_path,
        resolve_share_path=lambda relative: tmp_path / "share" / relative,
    )

    handle = module._acquire_pipeline_run_lock(env, "page")
    assert handle is not None
    lock_path = Path(handle["path"])
    payload = _read_owned_pipeline_lock_payload(module, handle)
    assert payload["schema"] == module.PIPELINE_LOCK_SCHEMA

    before = payload["heartbeat_at"]
    module._refresh_pipeline_run_lock(handle)
    refreshed = _read_owned_pipeline_lock_payload(module, handle)
    assert refreshed["heartbeat_at"] >= before

    module._release_pipeline_run_lock(handle, "page")
    assert lock_path.exists()
    assert module._read_pipeline_lock_payload(lock_path) == {}
    assert any("Workflow lock released" in line for line in fake_st.session_state["page__run_logs"])

    owner = module._acquire_pipeline_run_lock(env, "page")
    assert owner is not None
    busy = module._acquire_pipeline_run_lock(env, "page")
    assert busy is None
    assert any(kind == "warning" and "already running" in message for kind, message in fake_st.messages)
    module._release_pipeline_run_lock(owner, "page")

    lock_path.write_text(json.dumps({"host": "remote", "pid": 123, "app": "demo"}), encoding="utf-8")
    old = module.time.time() - 10
    os.utime(lock_path, (old, old))
    stale_handle = module._acquire_pipeline_run_lock(env, "page")
    assert stale_handle is not None
    assert Path(stale_handle["path"]).exists()
    module._release_pipeline_run_lock(stale_handle, "page")

    monkeypatch.setattr(module, "_clear_pipeline_run_lock", lambda *_args, **_kwargs: False)
    assert module._acquire_pipeline_run_lock(env, "page", force=True) is None


def test_pipeline_run_controls_edge_branches_for_logs_ttl_and_lock_payloads(tmp_path, monkeypatch):
    module = _import_pipeline_run_controls()
    fake_st = _FakeStreamlit()
    monkeypatch.setattr(module, "st", fake_st)

    placeholder = _FakePlaceholder()
    bad_log_path = tmp_path / "bad-log-dir"
    bad_log_path.mkdir()
    fake_st.session_state["page__run_log_file"] = str(bad_log_path)
    module._push_run_log("page", "cannot append", placeholder)
    assert placeholder.codes[-1] == "cannot append"
    fake_st.session_state.pop("page__run_logs", None)
    monkeypatch.setattr(module, "_append_run_log", lambda *_args, **_kwargs: None)
    module._push_run_log("page", "", placeholder)
    assert placeholder.captions[-1] == "No runs recorded yet."

    calls: list[object] = []

    class _RerunStreamlit(_FakeStreamlit):
        def rerun(self, scope=None):
            calls.append(scope)
            if scope == "fragment":
                raise module.UIError("fragment unavailable")

    monkeypatch.setattr(module, "st", _RerunStreamlit(fake_st.session_state))
    module._rerun_fragment_or_app()
    assert calls == ["fragment", None]

    monkeypatch.delenv("AGILAB_PIPELINE_LOCK_TTL_SEC", raising=False)
    assert module._pipeline_lock_ttl_seconds() == module.PIPELINE_LOCK_DEFAULT_TTL_SEC
    monkeypatch.setenv("AGILAB_PIPELINE_LOCK_TTL_SEC", "not-a-number")
    assert module._pipeline_lock_ttl_seconds() == module.PIPELINE_LOCK_DEFAULT_TTL_SEC
    monkeypatch.setenv("AGILAB_PIPELINE_LOCK_TTL_SEC", "-1")
    assert module._pipeline_lock_ttl_seconds() == module.PIPELINE_LOCK_DEFAULT_TTL_SEC
    monkeypatch.setenv("AGILAB_PIPELINE_LOCK_TTL_SEC", "2.5")
    assert module._pipeline_lock_ttl_seconds() == 2.5

    missing = tmp_path / "missing.lock"
    invalid = tmp_path / "invalid.lock"
    list_payload = tmp_path / "list.lock"
    invalid.write_text("{", encoding="utf-8")
    list_payload.write_text("[]", encoding="utf-8")
    assert module._read_pipeline_lock_payload(missing) == {}
    assert module._read_pipeline_lock_payload(invalid) == {}
    assert module._read_pipeline_lock_payload(list_payload) == {}

    monkeypatch.setattr(module.os, "kill", lambda *_args: None)
    assert module._pipeline_lock_owner_alive({"host": socket.gethostname(), "pid": os.getpid()}) is True

    placeholder_obj = object()
    fake_st.session_state["page__run_placeholder"] = placeholder_obj
    assert module._get_run_placeholder("page") is placeholder_obj


def test_pipeline_run_controls_lock_failure_branches(tmp_path, monkeypatch):
    module = _import_pipeline_run_controls()
    fake_st = _FakeStreamlit()
    monkeypatch.setattr(module, "st", fake_st)
    env = SimpleNamespace(app="demo", target="demo")

    locked_dir = tmp_path / "lock-as-dir"
    locked_dir.mkdir()
    monkeypatch.setattr(module, "_pipeline_lock_path", lambda _env: locked_dir)
    assert module._clear_pipeline_run_lock(env, "page", reason="unit-test") is False
    assert any(kind == "error" and "Unable to clear workflow lock" in msg for kind, msg in fake_st.messages)

    lock_path = tmp_path / "cannot-open.lock"
    monkeypatch.setattr(module, "_pipeline_lock_path", lambda _env: lock_path)
    monkeypatch.setattr(module.os, "open", lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("disk full")))
    assert module._acquire_pipeline_run_lock(env, "page") is None
    assert any(kind == "error" and "Unable to acquire workflow lock" in msg for kind, msg in fake_st.messages)

    module._refresh_pipeline_run_lock(None)
    module._refresh_pipeline_run_lock({})
    module._refresh_pipeline_run_lock({"path": tmp_path / "unused.lock", "token": ""})
    module._refresh_pipeline_run_lock({"path": tmp_path / "missing.lock", "token": "token"})

    refresh_lock = tmp_path / "refresh.lock"
    module._refresh_pipeline_run_lock({"path": refresh_lock, "token": "token"})

    module._release_pipeline_run_lock(None, "page")
    module._release_pipeline_run_lock({}, "page")
    module._release_pipeline_run_lock({"path": tmp_path / "unused.lock", "token": ""}, "page")
    module._release_pipeline_run_lock({"path": tmp_path / "missing-release.lock", "token": "token"}, "page")

    release_lock = tmp_path / "release.lock"
    release_lock.write_text(json.dumps({"token": "other"}), encoding="utf-8")
    module._release_pipeline_run_lock({"path": release_lock, "token": "token"}, "page")
    assert release_lock.exists()

    release_dir = tmp_path / "release-dir"
    release_dir.mkdir()
    module._release_pipeline_run_lock({"path": release_dir, "token": "token"}, "page")


def test_pipeline_run_controls_stale_owner_and_retry_exhaustion_branches(tmp_path, monkeypatch):
    module = _import_pipeline_run_controls()
    fake_st = _FakeStreamlit()
    monkeypatch.setattr(module, "st", fake_st)
    monkeypatch.setenv("AGILAB_PIPELINE_LOCK_TTL_SEC", "3600")
    env = SimpleNamespace(app="demo", target="demo")

    lock_path = tmp_path / "owner.lock"
    lock_path.write_text(
        json.dumps({"host": socket.gethostname(), "pid": 123456, "app": "demo"}),
        encoding="utf-8",
    )
    monkeypatch.setattr(module, "_pipeline_lock_path", lambda _env: lock_path)
    monkeypatch.setattr(module.os, "kill", lambda *_args: (_ for _ in ()).throw(ProcessLookupError()))

    state = module._inspect_pipeline_run_lock(env)

    assert state is not None
    assert state["is_stale"] is True
    assert state["stale_reason"] == "owner process is no longer running on this host"

    missing_lock = tmp_path / "missing-clear.lock"
    monkeypatch.setattr(module, "_pipeline_lock_path", lambda _env: missing_lock)
    assert module._clear_pipeline_run_lock(env, "page", reason="race") is True

    sticky_lock = tmp_path / "sticky.lock"
    sticky_lock.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(module, "_pipeline_lock_path", lambda _env: sticky_lock)
    monkeypatch.setattr(module, "_try_pipeline_file_lock", lambda _fd: False)
    monkeypatch.setattr(
        module,
        "_inspect_pipeline_run_lock",
        lambda _env: {
            "path": sticky_lock,
            "is_stale": True,
            "stale_reason": "unit stale",
            "owner_text": "owner",
        },
    )
    monkeypatch.setattr(module, "_clear_pipeline_run_lock", lambda *_args, **_kwargs: True)

    assert module._acquire_pipeline_run_lock(env, "page") is None
    assert any(
        kind == "warning" and "after stale cleanup retries" in message
        for kind, message in fake_st.messages
    )

    monkeypatch.setattr(module, "_clear_pipeline_run_lock", lambda *_args, **_kwargs: False)
    assert module._acquire_pipeline_run_lock(env, "page") is None


def test_clear_pipeline_lock_does_not_unlock_unowned_file(tmp_path, monkeypatch):
    module = _import_pipeline_run_controls()
    fake_st = _FakeStreamlit()
    monkeypatch.setattr(module, "st", fake_st)
    lock_path = tmp_path / "busy.lock"
    monkeypatch.setattr(module, "_pipeline_lock_path", lambda _env: lock_path)
    monkeypatch.setattr(module, "_try_pipeline_file_lock", lambda _fd: False)
    monkeypatch.setattr(
        module,
        "_inspect_pipeline_run_lock",
        lambda _env: {"owner_text": "another session"},
    )
    unlocks: list[int] = []
    monkeypatch.setattr(module, "_unlock_pipeline_file", unlocks.append)

    assert module._clear_pipeline_run_lock(
        SimpleNamespace(app="demo", target="demo"),
        "page",
        reason="unit test",
    ) is False
    assert unlocks == []



def test_pipeline_lock_holds_identity_across_refresh_release_and_stale_clear(
    tmp_path, monkeypatch
):
    module = _import_pipeline_run_controls()
    fake_st = _FakeStreamlit()
    monkeypatch.setattr(module, "st", fake_st)
    monkeypatch.setenv("AGILAB_PIPELINE_LOCK_TTL_SEC", "0.15")
    env = SimpleNamespace(
        app="demo",
        target="demo",
        home_abs=tmp_path,
        resolve_share_path=lambda relative: tmp_path / "share" / relative,
    )
    first = second = None
    try:
        first = module._acquire_pipeline_run_lock(env, "page")
        assert first is not None
        initial_heartbeat = _read_owned_pipeline_lock_payload(module, first)[
            "heartbeat_at"
        ]
        target_base = tmp_path / "parallel-wave"
        target_base.mkdir()
        stages_file = target_base / "lab_stages.toml"
        stages_file.write_text("", encoding="utf-8")
        monkeypatch.setattr(
            module,
            "_resolve_stage_engine_runtime",
            lambda *_args, **_kwargs: ("agi.run", str(tmp_path)),
        )
        monkeypatch.setattr(
            module._pipeline_stages, "stage_summary", lambda *_args, **_kwargs: "stage"
        )
        monkeypatch.setattr(
            module._pipeline_runtime,
            "label_for_stage_runtime",
            lambda *_args, **_kwargs: "runtime",
        )
        monkeypatch.setattr(
            module._pipeline_runtime, "wrap_code_with_mlflow_resume", lambda code: code
        )
        monkeypatch.setattr(
            module._pipeline_runtime,
            "python_for_stage",
            lambda *_args, **_kwargs: "python",
        )
        monkeypatch.setattr(
            module, "_stage_output_records", lambda *_args, **_kwargs: []
        )

        wave_active = threading.Event()
        stage_started = threading.Event()
        completed_heartbeat = threading.Event()
        write_payload = module._write_pipeline_lock_payload

        def observe_completed_write(fd, payload):
            write_payload(fd, payload)
            if (
                fd == first["fd"]
                and threading.current_thread() is first["heartbeat_thread"]
                and wave_active.is_set()
                and stage_started.is_set()
            ):
                completed_heartbeat.set()

        def slow_stage(*_args, **_kwargs):
            stage_started.set()
            assert completed_heartbeat.wait(timeout=2.0), (
                "No real heartbeat completed during the wave"
            )
            time.sleep(0.22)
            return "ok"

        monkeypatch.setattr(
            module, "_write_pipeline_lock_payload", observe_completed_write
        )
        monkeypatch.setattr(module, "_run_stage_subprocess", slow_stage)
        records: list[dict] = []
        wave_active.set()
        try:
            assert (
                module._run_parallel_agi_wave(
                    stages=[{"C": "print(1)"}, {"C": "print(2)"}],
                    wave=[0, 1],
                    profile="balanced",
                    env=env,
                    index_page="page",
                    stages_file=stages_file,
                    run_id="heartbeat",
                    selected_map={},
                    engine_map={},
                    default_runtime="",
                    target_base=target_base,
                    max_workers=2,
                    manifest_stage_records=records,
                    log_placeholder=None,
                )
                == 2
            )
        finally:
            wave_active.clear()
        assert completed_heartbeat.is_set()
        heartbeat = _read_owned_pipeline_lock_payload(module, first)["heartbeat_at"]
        assert heartbeat > initial_heartbeat
        assert (
            module._clear_pipeline_run_lock(
                env, "page", reason="expired-looking metadata"
            )
            is False
        )
        module._release_pipeline_run_lock(first, "page")

        second = module._acquire_pipeline_run_lock(env, "page")
        assert second is not None
        second_token = _read_owned_pipeline_lock_payload(module, second)["token"]
        module._refresh_pipeline_run_lock(first)
        module._release_pipeline_run_lock(first, "page")
        assert (
            _read_owned_pipeline_lock_payload(module, second)["token"] == second_token
        )
    finally:
        for handle in (second, first):
            if handle is not None:
                module._release_pipeline_run_lock(handle, "page")
    assert first["fd"] is None and second["fd"] is None
    assert not first["heartbeat_thread"].is_alive()
    assert not second["heartbeat_thread"].is_alive()


def test_pipeline_lock_is_exclusive_across_processes(tmp_path, monkeypatch):
    module = _import_pipeline_run_controls()
    monkeypatch.setattr(module, "st", _FakeStreamlit())
    context = multiprocessing.get_context("spawn")
    ready = context.Queue()
    release = context.Event()
    process = context.Process(target=_pipeline_lock_process, args=(str(tmp_path), ready, release))
    process.start()
    assert ready.get(timeout=10) is True
    env = SimpleNamespace(
        app="demo",
        target="demo",
        home_abs=tmp_path,
        resolve_share_path=lambda relative: tmp_path / "share" / relative,
    )
    assert module._acquire_pipeline_run_lock(env, "page") is None
    release.set()
    process.join(timeout=10)
    assert process.exitcode == 0


def test_parallel_wave_rejects_equal_nested_and_aliased_declared_outputs(tmp_path):
    module = _import_pipeline_run_controls()
    env = SimpleNamespace(share_root=tmp_path)
    stages_file = tmp_path / "lab_stages.toml"
    stages = [
        {
            "id": "left",
            "deps": ["seed"],
            "C": "print('left')",
            "automation": {"parallel_safe": True, "outputs": ["out/data"]},
        },
        {
            "id": "right",
            "deps": ["seed"],
            "C": "print('right')",
            "automation": {"parallel_safe": True, "outputs": ["out/data/result.csv"]},
        },
        {"id": "seed", "C": "print('seed')"},
    ]

    waves, error, _ids, _deps = module._build_stage_waves(
        stages,
        [2, 0, 1],
        "balanced",
        env=env,
        stages_file=stages_file,
    )

    assert waves == []
    assert error is not None
    assert "overlapping output paths" in error
    assert "Add a dependency to serialize" in error
    assert module._declared_outputs_overlap("out/data", "out/data/result.csv") is True
    assert module._declared_outputs_overlap("out/data", "out/database") is False
    assert module._declared_outputs_overlap("a/../b", "b/result.json") is True
    assert module._declared_outputs_overlap("Case/Output", "case/output/result.json") is True

    real_dir = tmp_path / "real-output"
    real_dir.mkdir()
    alias_dir = tmp_path / "output-alias"
    try:
        alias_dir.symlink_to(real_dir, target_is_directory=True)
    except OSError:
        return
    assert module._declared_outputs_overlap(
        "output-alias/result",
        "real-output/result/file.json",
        env=env,
        stages_file=stages_file,
    ) is True


def test_parallel_wave_serializes_stages_without_complete_output_contracts(tmp_path, monkeypatch):
    module = _import_pipeline_run_controls()
    env = SimpleNamespace(share_root=tmp_path)
    stages_file = tmp_path / "lab_stages.toml"
    stages_file.write_text("", encoding="utf-8")
    monkeypatch.setattr(
        module,
        "_resolve_stage_engine_runtime",
        lambda *_args, **_kwargs: ("agi.run", str(tmp_path / "runtime")),
    )

    unknown_stages = [
        {"id": "seed", "C": "print('seed')"},
        {"id": "left", "deps": ["seed"], "C": "print('left')"},
        {"id": "right", "deps": ["seed"], "C": "print('right')"},
    ]
    waves, error, _ids, _deps = module._build_stage_waves(
        unknown_stages,
        [0, 1, 2],
        "balanced",
        env=env,
        stages_file=stages_file,
    )
    assert error is None
    assert waves == [[0], [1, 2]]
    reason = module._parallel_agi_wave_ineligibility_reason(
        unknown_stages,
        [1, 2],
        profile="balanced",
        env=env,
        stages_file=stages_file,
        selected_map={},
        engine_map={},
        default_runtime="",
    )

    assert reason is not None
    assert "parallel_safe" in reason
    assert module._parallel_agi_wave_eligible(
        unknown_stages,
        [1, 2],
        profile="balanced",
        env=env,
        stages_file=stages_file,
        selected_map={},
        engine_map={},
        default_runtime="",
    ) is False

    safe_stage = {
        "id": "safe",
        "C": "print('safe')",
        "automation": {"parallel_safe": True, "outputs": ["out/safe"]},
    }
    unsafe_stages = [
        {
            "id": "default_output",
            "D": "out/inferred-default",
            "C": "print('default')",
            "automation": {"parallel_safe": True},
        },
        {
            "id": "dynamic_output",
            "C": "print('dynamic')",
            "automation": {"parallel_safe": True, "outputs": ["out/{run_id}"]},
        },
        {
            "id": "shell_variable_output",
            "C": "print('dynamic')",
            "automation": {"parallel_safe": True, "outputs": ["$RUN_ROOT/out"]},
        },
    ]
    for unsafe_stage, expected in (
        (unsafe_stages[0], "complete `automation.outputs`"),
        (unsafe_stages[1], "dynamic or invalid"),
        (unsafe_stages[2], "dynamic or invalid"),
    ):
        reason = module._parallel_agi_wave_ineligibility_reason(
            [unsafe_stage, safe_stage],
            [0, 1],
            profile="balanced",
            env=env,
            stages_file=stages_file,
            selected_map={},
            engine_map={},
            default_runtime="",
        )
        assert reason is not None
        assert expected in reason


def test_parallel_wave_accepts_explicit_disjoint_output_contracts(tmp_path, monkeypatch):
    module = _import_pipeline_run_controls()
    env = SimpleNamespace(share_root=tmp_path)
    stages_file = tmp_path / "lab_stages.toml"
    stages_file.write_text("", encoding="utf-8")
    stages = [
        {"id": "seed", "C": "print('seed')"},
        {
            "id": "left",
            "deps": ["seed"],
            "C": "print('left')",
            "automation": {"parallel_safe": True, "outputs": ["out/left"]},
        },
        {
            "id": "right",
            "deps": ["seed"],
            "C": "print('right')",
            "automation": {"parallel_safe": True, "outputs": ["out/right"]},
        },
    ]
    monkeypatch.setattr(
        module,
        "_resolve_stage_engine_runtime",
        lambda *_args, **_kwargs: ("agi.run", str(tmp_path / "runtime")),
    )

    waves, error, _ids, _deps = module._build_stage_waves(
        stages,
        [0, 1, 2],
        "balanced",
        env=env,
        stages_file=stages_file,
    )
    assert error is None
    assert waves == [[0], [1, 2]]
    assert module._parallel_wave_output_conflict(
        [1, 2],
        entries_by_idx={1: stages[1], 2: stages[2]},
        stage_ids={1: "left", 2: "right"},
        env=env,
        stages_file=stages_file,
    ) is None
    assert module._parallel_agi_wave_eligible(
        stages,
        [1, 2],
        profile="balanced",
        env=env,
        stages_file=stages_file,
        selected_map={},
        engine_map={},
        default_runtime="",
    ) is True


def test_pipeline_run_controls_legacy_stage_formatting_and_clean_abort(tmp_path, monkeypatch):
    module = _import_pipeline_run_controls()
    fake_st = _FakeStreamlit()
    monkeypatch.setattr(module, "st", fake_st)

    stale_stages = [
        {"stage": idx, "line": idx + 10, "project": f"app-{idx}", "summary": f"summary-{idx}"}
        for idx in range(1, 7)
    ]

    formatted = module._format_legacy_stage_refs(stale_stages)

    assert "stage 1, line 11, app-1: summary-1" in formatted
    assert "1 more" in formatted

    assert module._abort_if_legacy_agi_run_stages(
        "page",
        tmp_path / "lab_stages.toml",
        [{"Q": "fresh", "C": "print('ok')"}],
        [0],
        None,
    ) is False

    assert module._abort_if_legacy_agi_run_stages(
        "page",
        tmp_path / "lab_stages.toml",
        [{"Q": "stale", "C": "await AGI.run(app_env, mode=0)", "R": "agi.run"}],
        [0],
        None,
    ) is True
    assert any(kind == "error" and "aborted before execution" in message for kind, message in fake_st.messages)


def test_pipeline_run_controls_run_all_stages_executes_runpy_and_agi_run(tmp_path, monkeypatch):
    module = _import_pipeline_run_controls()
    snippet_file = tmp_path / "snippet.py"
    snippet_file.write_text("print('snippet')", encoding="utf-8")
    runtime_root = tmp_path / "runtime"
    runtime_root.mkdir()
    stages_dir = tmp_path / "same" / "same"
    stages_dir.mkdir(parents=True)
    stages_file = stages_dir / "lab_stages.toml"
    stages_file.write_text("", encoding="utf-8")
    export_file = tmp_path / "export.csv"

    fake_st = _FakeStreamlit(
        {
            "page": [99, "old desc", "old q", "old model", "old code", "old detail", 0],
            "page__run_sequence": [0, 1, 2, 99],
            "page__details": {1: "detail from editor"},
            "page__engine_map": {1: "runpy"},
            "snippet_file": str(snippet_file),
            "df_file_out": str(export_file),
            "data": module.pd.DataFrame({"x": [1]}),
            "lab_selected_venv": "",
            "lab_selected_engine": "old-engine",
        }
    )
    monkeypatch.setattr(module, "st", fake_st)

    refreshes: list[dict] = []
    releases: list[dict] = []
    artifact_calls: list[dict] = []
    stream_calls: list[dict] = []
    saved_exports: list[str] = []
    mlflow_calls: list[dict] = []

    class FakeTracker:
        def __init__(self, run_id: str) -> None:
            self.run_id = run_id

        def __bool__(self) -> bool:
            return True

        def log_artifacts(self, **kwargs) -> None:
            artifact_calls.append(kwargs)

    @contextmanager
    def fake_start_tracker_run(_env, **kwargs):
        mlflow_calls.append(kwargs)
        yield FakeTracker(f"run-{len(mlflow_calls)}")

    monkeypatch.setattr(module._pipeline_runtime, "mlflow_tracking_uri", lambda _env: "sqlite:///mlflow.db")
    monkeypatch.setattr(module._pipeline_runtime, "start_tracker_run", fake_start_tracker_run)
    monkeypatch.setattr(
        module._pipeline_runtime,
        "build_mlflow_process_env",
        lambda _env, *, run_id=None: {"MLFLOW_RUN_ID": run_id or ""},
    )
    monkeypatch.setattr(module._pipeline_runtime, "wrap_code_with_mlflow_resume", lambda code: f"# wrapped\n{code}")
    monkeypatch.setattr(module._pipeline_runtime, "python_for_stage", lambda *_args, **_kwargs: "pythonX")
    monkeypatch.setattr(
        module._pipeline_runtime,
        "label_for_stage_runtime",
        lambda runtime, *, engine, code: f"{engine}:{Path(runtime).name if runtime else 'default'}",
    )
    monkeypatch.setattr(module._pipeline_runtime, "is_valid_runtime_root", lambda value: str(value) == str(runtime_root))
    monkeypatch.setattr(module._pipeline_stages, "normalize_runtime_path", lambda value: str(value or ""))
    monkeypatch.setattr(module._pipeline_stages, "is_runnable_stage", lambda entry: bool(entry.get("C")))
    monkeypatch.setattr(module._pipeline_stages, "stage_summary", lambda _entry, width=80: f"summary:{width}")
    monkeypatch.setattr(module, "run_lab", lambda *_args, **_kwargs: "")
    monkeypatch.setattr(module, "save_csv", lambda _data, target: saved_exports.append(str(target)) or True)
    monkeypatch.setattr(module, "_acquire_pipeline_run_lock", lambda *_args, **_kwargs: {"path": "lock", "token": "t"})
    monkeypatch.setattr(module, "_refresh_pipeline_run_lock", lambda handle: refreshes.append(handle))
    monkeypatch.setattr(module, "_release_pipeline_run_lock", lambda handle, *_args, **_kwargs: releases.append(handle))

    def fake_stream_run_command(env, index_page, cmd, cwd, **kwargs):
        stream_calls.append({"cmd": cmd, "cwd": cwd, "extra_env": kwargs.get("extra_env")})
        return "No such file or directory: missing.csv"

    stages = [
        {"D": "first", "Q": "q1", "M": "m1", "C": "print(1)"},
        {"D": "second", "Q": "q2", "M": "m2", "C": "print(2)", "E": str(runtime_root), "R": "runpy"},
        {"D": "skip", "Q": "q3", "M": "m3", "C": ""},
    ]
    env = SimpleNamespace(app="demo", active_app=str(runtime_root), copilot_file=tmp_path / "copilot.py")

    module.run_all_stages(
        tmp_path / "lab",
        "page",
        stages_file,
        tmp_path / "module.py",
        env,
        load_all_stages_fn=lambda *_args: stages,
        stream_run_command_fn=fake_stream_run_command,
    )

    assert any(kind == "success" and "Executed 2 stages." in message for kind, message in fake_st.messages)
    assert any("Run workflow completed: 2 stage(s) executed." in line for line in fake_st.session_state["page__run_logs"])
    assert any("No such file or directory" in line for line in fake_st.session_state["page__run_logs"])
    assert any("AGI_CLUSTER_SHARE" in line for line in fake_st.session_state["page__run_logs"])
    assert stream_calls[0]["cmd"][0] == "pythonX"
    assert stream_calls[0]["cwd"] == stages_dir.parent.resolve()
    assert stream_calls[0]["extra_env"]["MLFLOW_RUN_ID"] == "run-3"
    assert saved_exports == [str(export_file), str(export_file)]
    assert fake_st.session_state["df_file_in"] == str(export_file)
    assert fake_st.session_state["stage_checked"] is True
    assert fake_st.session_state["page"][0] == 99
    assert fake_st.session_state["lab_selected_venv"] == ""
    assert fake_st.session_state["lab_selected_engine"] == "old-engine"
    assert fake_st.session_state["page__force_blank_q"] is True
    assert fake_st.session_state["page__q_rev"] == 1
    assert fake_st.session_state["page__venv_map"][1] == str(runtime_root)
    assert refreshes and releases == [{"path": "lock", "token": "t"}]
    assert artifact_calls
    assert mlflow_calls[1]["nested"] is True


def test_run_all_stages_empty_selection_never_acquires_execution_lock(tmp_path, monkeypatch):
    module = _import_pipeline_run_controls()
    fake_st = _FakeStreamlit({
        "page": [0, "", "", "", "", "", 0],
        "page__run_sequence": [],
        "snippet_file": str(tmp_path / "snippet.py"),
    })
    monkeypatch.setattr(module, "st", fake_st)
    monkeypatch.setattr(module._pipeline_stages, "normalize_runtime_path", lambda value: str(value or ""))
    def unexpected_execution(*_args, **_kwargs):
        raise AssertionError("An empty selection must never begin execution")
    monkeypatch.setattr(module, "_acquire_pipeline_run_lock", unexpected_execution)
    module.run_all_stages(
        tmp_path / "lab", "page", tmp_path / "lab_stages.toml", tmp_path / "module.py",
        SimpleNamespace(app="demo", active_app="", copilot_file=tmp_path / "copilot.py"),
        load_all_stages_fn=lambda *_args: [{"C": "raise AssertionError('must not run')"}],
        stream_run_command_fn=unexpected_execution,
    )
    assert any(kind == "warning" and "No stages selected" in message for kind, message in fake_st.messages)
    assert fake_st.session_state["page__run_sequence"] == []


def test_pipeline_run_controls_run_all_stages_handles_early_exits(tmp_path, monkeypatch):
    module = _import_pipeline_run_controls()
    fake_st = _FakeStreamlit({"page": [0, "", "", "", "", "", 0]})
    monkeypatch.setattr(module, "st", fake_st)
    monkeypatch.setattr(module._pipeline_stages, "normalize_runtime_path", lambda value: str(value or ""))
    monkeypatch.setattr(module._pipeline_stages, "is_runnable_stage", lambda entry: bool(entry.get("C")))
    env = SimpleNamespace(app="demo", active_app="", copilot_file=tmp_path / "copilot.py")

    module.run_all_stages(
        tmp_path / "lab",
        "page",
        tmp_path / "lab_stages.toml",
        tmp_path / "module.py",
        env,
        load_all_stages_fn=lambda *_args: [],
        stream_run_command_fn=lambda *_args, **_kwargs: "",
    )
    assert any(kind == "info" and "No stages available" in message for kind, message in fake_st.messages)

    module.run_all_stages(
        tmp_path / "lab",
        "page",
        tmp_path / "lab_stages.toml",
        tmp_path / "module.py",
        env,
        load_all_stages_fn=lambda *_args: [{"C": "print(1)"}],
        stream_run_command_fn=lambda *_args, **_kwargs: "",
    )
    assert any(kind == "error" and "Snippet file is not configured" in message for kind, message in fake_st.messages)

    fake_st.session_state["snippet_file"] = str(tmp_path / "snippet.py")
    refused = []
    monkeypatch.setattr(module, "_acquire_pipeline_run_lock", lambda *a, **kw: refused.append(True))
    monkeypatch.setattr(module, "execute_pipeline_lifecycle", lambda *a, **kw: pytest.fail("Lock refused"))
    result = module.run_all_stages(
        tmp_path / "lab",
        "page",
        tmp_path / "lab_stages.toml",
        tmp_path / "module.py",
        env,
        load_all_stages_fn=lambda *_args: [{"C": "print(1)"}],
        stream_run_command_fn=lambda *_args, **_kwargs: "",
    )
    assert result is None and refused == [True]
    assert fake_st.session_state["page__run_logs"].count("Run pipeline invoked.") == 3


def test_pipeline_run_controls_run_all_stages_reports_no_runnable_code(tmp_path, monkeypatch):
    module = _import_pipeline_run_controls()
    snippet_file = tmp_path / "snippet.py"
    snippet_file.write_text("print('snippet')", encoding="utf-8")
    fake_st = _FakeStreamlit(
        {
            "page": [3, "old desc", "old q", "old model", "old code", "old detail", 0],
            "snippet_file": str(snippet_file),
            "lab_selected_venv": "",
            "lab_selected_engine": "",
        }
    )
    monkeypatch.setattr(module, "st", fake_st)
    releases: list[dict] = []

    @contextmanager
    def no_mlflow_run(*_args, **_kwargs):
        yield None

    monkeypatch.setattr(module._pipeline_runtime, "mlflow_tracking_uri", lambda _env: "")
    monkeypatch.setattr(module._pipeline_runtime, "start_mlflow_run", no_mlflow_run)
    monkeypatch.setattr(module._pipeline_stages, "normalize_runtime_path", lambda value: str(value or ""))
    monkeypatch.setattr(module._pipeline_stages, "is_runnable_stage", lambda entry: bool(entry.get("C")))
    monkeypatch.setattr(module, "_acquire_pipeline_run_lock", lambda *_args, **_kwargs: {"path": "lock", "token": "t"})
    monkeypatch.setattr(module, "_refresh_pipeline_run_lock", lambda _handle: None)
    monkeypatch.setattr(module, "_release_pipeline_run_lock", lambda handle, *_args, **_kwargs: releases.append(handle))

    env = SimpleNamespace(app="demo", active_app="", copilot_file=tmp_path / "copilot.py")
    module.run_all_stages(
        tmp_path / "lab",
        "page",
        tmp_path / "lab_stages.toml",
        tmp_path / "module.py",
        env,
        load_all_stages_fn=lambda *_args: [{"D": "skip", "Q": "no code", "M": "model", "C": ""}],
        stream_run_command_fn=lambda *_args, **_kwargs: "should not run",
    )

    assert any(kind == "info" and "No runnable code found" in message for kind, message in fake_st.messages)
    assert any("no runnable code found" in line for line in fake_st.session_state["page__run_logs"])
    assert fake_st.session_state["page"][0] == 3
    assert releases == [{"path": "lock", "token": "t"}]


def test_pipeline_run_controls_blocks_legacy_agi_run_before_lock(tmp_path, monkeypatch):
    module = _import_pipeline_run_controls()
    snippet_file = tmp_path / "snippet.py"
    snippet_file.write_text("print('snippet')", encoding="utf-8")
    fake_st = _FakeStreamlit(
        {
            "page": [0, "", "", "", "", "", 0],
            "page__run_sequence": [0],
            "snippet_file": str(snippet_file),
            "lab_selected_venv": "",
            "lab_selected_engine": "",
        }
    )
    monkeypatch.setattr(module, "st", fake_st)

    def fail_if_lock_acquired(*_args, **_kwargs):
        raise AssertionError("stale snippets must abort before acquiring workflow lock")

    monkeypatch.setattr(module, "_acquire_pipeline_run_lock", fail_if_lock_acquired)

    stale_code = (
        "from agi_cluster.agi_distributor import AGI\n"
        'APP = "flight_trajectory_project"\n'
        "async def main(app_env):\n"
        "    res = await AGI.run(app_env, mode=4, data_in='in', data_out='out')\n"
        "    return res\n"
    )
    env = SimpleNamespace(app="demo", active_app="", copilot_file=tmp_path / "copilot.py")

    module.run_all_stages(
        tmp_path / "lab",
        "page",
        tmp_path / "lab_stages.toml",
        tmp_path / "module.py",
        env,
        load_all_stages_fn=lambda *_args: [{"Q": "Generate flight trajectories", "C": stale_code, "R": "agi.run"}],
        stream_run_command_fn=lambda *_args, **_kwargs: "should not execute",
    )

    assert any(kind == "error" and "aborted before execution" in message for kind, message in fake_st.messages)
    assert any("RunRequest" in line and "stage 1" in line for line in fake_st.session_state["page__run_logs"])
    assert not any("Running stage 1" in line for line in fake_st.session_state["page__run_logs"])


def test_legacy_migration_preserves_user_code_and_only_changes_sdk_tokens():
    normalize = _import_pipeline_run_controls()._normalize_legacy_agi_run_request_code
    for code in (
        'print(dict(RunRequest=1, steps=2), "steps")',
        'StepRequestId = "StepRequest"  # steps',
        'from other import RunRequest\nRunRequest(steps=1)',
        'from agi_cluster.agi_distributor import RunRequest\nRunRequest = dict\nRunRequest(steps=1)',
        'from agi_cluster.agi_distributor import RunRequest\nfrom other import RunRequest\nRunRequest(steps=1)',
        'RunRequest(steps=',
    ):
        assert normalize(code) == (code, False)
    code = (
        "from agi_cluster.agi_distributor import RunRequest as R, StepRequest as S\n"
        "data = {'steps': 'StepRequest'}  # steps\n"
        "é = 'steps'; r = R(steps=[S(name='steps')])\n"
    )
    migrated = code.replace("StepRequest as S", "StageRequest as S").replace("R(steps=", "R(stages=")
    assert normalize(code) == (migrated, True)
    assert normalize(migrated) == (migrated, False)
    qualified = "import agi_cluster.agi_distributor as sdk\nsdk.RunRequest(steps=[sdk.StepRequest()])"
    assert normalize(qualified) == (
        "import agi_cluster.agi_distributor as sdk\nsdk.RunRequest(stages=[sdk.StageRequest()])", True
    )


def test_legacy_migration_resolves_sdk_names_in_their_own_scope():
    normalize = _import_pipeline_run_controls()._normalize_legacy_agi_run_request_code
    code = (
        "from other import RunRequest\n"
        "def make(value=RunRequest(steps='unrelated')):\n"
        "    from agi_cluster.agi_distributor import RunRequest, StepRequest\n"
        "    return RunRequest(steps=[StepRequest(name='steps')])\n"
        "async def other(RunRequest):\n"
        "    return RunRequest(steps='user')\n"
        "async def aliased():\n"
        "    import agi_cluster.agi_distributor as sdk\n"
        "    return sdk.RunRequest(steps=[sdk.StepRequest()])\n"
        "make()\n"
    )
    migrated = (
        code.replace("import RunRequest, StepRequest", "import RunRequest, StageRequest as StepRequest")
        .replace("RunRequest(steps=[", "RunRequest(stages=[")
        .replace("sdk.StepRequest()", "sdk.StageRequest()")
    )
    assert normalize(code) == (migrated, True)
    assert normalize(migrated) == (migrated, False)


def test_legacy_migration_preserves_shadowed_names_in_nested_scopes():
    normalize = _import_pipeline_run_controls()._normalize_legacy_agi_run_request_code
    code = (
        "from agi_cluster.agi_distributor import RunRequest\n"
        "def helper(RunRequest):\n"
        "    return RunRequest(steps=1)\n"
        "def make():\n"
        "    return RunRequest(steps=[])\n"
        "user = lambda RunRequest: RunRequest(steps=1)\n"
    )
    assert normalize(code) == (code.replace("steps=[]", "stages=[]"), True)


@pytest.mark.parametrize(
    ("statement", "module"),
    [
        ("import agi_cluster.agi_distributor", "agi_cluster.agi_distributor"),
        ("from agi_cluster import agi_distributor", "agi_distributor"),
        ("from agi_cluster import agi_distributor as sdk", "sdk"),
        ("from agi_cluster.agi_distributor import run_request_support as sdk", "sdk"),
        ("import agi_cluster.agi_distributor.api.run_request_support as sdk", "sdk"),
    ],
)
def test_legacy_migration_resolves_imported_modules(statement, module):
    normalize = _import_pipeline_run_controls()._normalize_legacy_agi_run_request_code
    code = (
        f"{statement}\n"
        f"request = {module}.RunRequest(steps=[{module}.StepRequest(name='steps')])\n"
    )
    expected = code.replace(".StepRequest(", ".StageRequest(").replace("steps=", "stages=")
    assert normalize(code) == (expected, True)
    assert normalize(expected) == (expected, False)


@pytest.mark.parametrize(
    "module",
    [
        "agi_cluster.agi_distributor",
        "agi_cluster.agi_distributor.run_request_support",
        "agi_cluster.agi_distributor.api.run_request_support",
    ],
)
def test_legacy_migration_preserves_imported_aliases_and_callbacks(module):
    normalize = _import_pipeline_run_controls()._normalize_legacy_agi_run_request_code
    code = (
        f"from {module} import (StepRequest as Step, RunRequest as Run)\n"
        f"from {module} import RunRequest as Run\n"
        "factory = Step\n"
        "request = Run(steps=[Step(name='steps')])\n"
        "def other(Run, Step):\n"
        "    return Run(steps=[Step()])\n"
    )
    expected = code.replace("StepRequest as Step", "StageRequest as Step").replace(
        "request = Run(steps=", "request = Run(stages="
    )
    assert normalize(code) == (expected, True)
    assert normalize(expected) == (expected, False)


def test_legacy_migration_limits_edits_to_the_active_sdk_binding():
    normalize = _import_pipeline_run_controls()._normalize_legacy_agi_run_request_code
    code = (
        "from other import agi_distributor as sdk\n"
        "before = sdk.RunRequest(steps=[sdk.StepRequest()])\n"
        "from agi_cluster import agi_distributor as sdk\n"
        "def make(value=sdk.RunRequest(steps=[])):\n"
        "    from other import sdk\n"
        "    return sdk.RunRequest(steps=[sdk.StepRequest()])\n"
        "items = [sdk.RunRequest(steps=1) for sdk in others]\n"
        "actual = sdk.RunRequest(steps=[sdk.StepRequest()])\n"
        "sdk = other\n"
        "after = sdk.RunRequest(steps=[sdk.StepRequest()])\n"
    )
    expected = code.replace("value=sdk.RunRequest(steps=", "value=sdk.RunRequest(stages=").replace(
        "actual = sdk.RunRequest(steps=[sdk.StepRequest()])",
        "actual = sdk.RunRequest(stages=[sdk.StageRequest()])",
    )
    assert normalize(code) == (expected, True)
    assert normalize(expected) == (expected, False)


def test_legacy_migration_respects_rebinding_and_qualified_callbacks():
    normalize = _import_pipeline_run_controls()._normalize_legacy_agi_run_request_code
    code = (
        "from other import RunRequest as R\n"
        "def user(): return R(steps='user')\n"
        "user()\n"
        "from agi_cluster.agi_distributor.agi_distributor import RunRequest as R\n"
        "from agi_cluster import agi_distributor as sdk\n"
        "make_step = sdk.StepRequest\n"
        "R = R(steps=[make_step(name='steps')])\n"
        "sdk.RunRequest = dict\n"
        "custom = sdk.RunRequest(steps='user')\n"
    )
    expected = code.replace("sdk.StepRequest", "sdk.StageRequest").replace(
        "R = R(steps=", "R = R(stages="
    )
    assert normalize(code) == (expected, True)
    assert normalize(expected) == (expected, False)


def test_legacy_migration_does_not_apply_a_later_import_to_an_earlier_closure():
    normalize = _import_pipeline_run_controls()._normalize_legacy_agi_run_request_code
    code = (
        "from other import RunRequest\n"
        "def build(): return RunRequest(steps='user')\n"
        "build()\n"
        "from agi_cluster.agi_distributor import RunRequest\n"
        "actual = RunRequest(steps=[])\n"
    )
    assert normalize(code) == (code.replace("steps=[]", "stages=[]"), True)


def test_pipeline_run_controls_normalizes_legacy_step_request_snippet() -> None:
    module = _import_pipeline_run_controls()
    stale_code = (
        "from agi_cluster.agi_distributor import AGI, RunRequest, StepRequest\n"
        "steps = [StepRequest(name='demo', args={})]\n"
        "request = RunRequest(mode=4, steps=steps)\n"
    )

    normalized, changed = module._normalize_legacy_agi_run_request_code(stale_code)

    assert changed is True
    assert "StageRequest as StepRequest" in normalized
    assert "steps = [StepRequest" in normalized
    assert "RunRequest(mode=4, stages=steps)" in normalized

    unchanged, changed = module._normalize_legacy_agi_run_request_code("steps = ['plain runpy loop']\n")
    assert changed is False
    assert unchanged == "steps = ['plain runpy loop']\n"


def test_pipeline_run_controls_run_all_stages_without_mlflow_tracks_runpy_no_output(tmp_path, monkeypatch):
    module = _import_pipeline_run_controls()
    snippet_file = tmp_path / "snippet.py"
    snippet_file.write_text("print('snippet')", encoding="utf-8")
    fake_st = _FakeStreamlit(
        {
            "page": [7, "old desc", "old q", "old model", "old code", "old detail", 0],
            "snippet_file": str(snippet_file),
            "lab_selected_venv": "",
            "lab_selected_engine": "old-engine",
        }
    )
    monkeypatch.setattr(module, "st", fake_st)

    run_lab_calls: list[dict] = []
    releases: list[dict] = []

    @contextmanager
    def no_mlflow_run(*_args, **_kwargs):
        yield None

    monkeypatch.setattr(module._pipeline_runtime, "mlflow_tracking_uri", lambda _env: "")
    monkeypatch.setattr(module._pipeline_runtime, "start_mlflow_run", no_mlflow_run)
    monkeypatch.setattr(module._pipeline_runtime, "build_mlflow_process_env", lambda _env, *, run_id=None: {})
    monkeypatch.setattr(
        module._pipeline_runtime,
        "label_for_stage_runtime",
        lambda runtime, *, engine, code: f"{engine}:{runtime or 'default'}",
    )
    monkeypatch.setattr(module._pipeline_runtime, "is_valid_runtime_root", lambda _value: False)
    monkeypatch.setattr(module._pipeline_stages, "normalize_runtime_path", lambda value: str(value or ""))
    monkeypatch.setattr(module._pipeline_stages, "is_runnable_stage", lambda entry: bool(entry.get("C")))
    monkeypatch.setattr(module._pipeline_stages, "stage_summary", lambda entry, width=80: entry.get("Q", ""))
    monkeypatch.setattr(module, "_acquire_pipeline_run_lock", lambda *_args, **_kwargs: {"path": "lock", "token": "t"})
    monkeypatch.setattr(module, "_refresh_pipeline_run_lock", lambda _handle: None)
    monkeypatch.setattr(module, "_release_pipeline_run_lock", lambda handle, *_args, **_kwargs: releases.append(handle))
    monkeypatch.setattr(
        module,
        "run_lab",
        lambda payload, snippet, copilot, **kwargs: run_lab_calls.append(
            {"payload": payload, "snippet": snippet, "copilot": copilot, "kwargs": kwargs}
        ) or "",
    )

    env = SimpleNamespace(app="demo", active_app="", copilot_file=tmp_path / "copilot.py")
    module.run_all_stages(
        tmp_path / "lab",
        "page",
        tmp_path / "stages" / "lab_stages.toml",
        tmp_path / "module.py",
        env,
        load_all_stages_fn=lambda *_args: [{"D": "desc", "Q": "question", "M": "model", "C": "print(1)"}],
        stream_run_command_fn=lambda *_args, **_kwargs: "should not run",
    )

    assert len(run_lab_calls) == 1
    assert run_lab_calls[0]["payload"] == ["desc", "question", "print(1)"]
    assert run_lab_calls[0]["snippet"] == str(snippet_file)
    assert run_lab_calls[0]["copilot"] == env.copilot_file
    env_overrides = run_lab_calls[0]["kwargs"]["env_overrides"]
    assert env_overrides["AGILAB_PIPELINE_PROFILE"] == "balanced"
    assert env_overrides["AGILAB_PIPELINE_STAGE_INDEX"] == "1"
    assert env_overrides["AGILAB_PIPELINE_RUN_ID"]
    assert env_overrides["AGILAB_PIPELINE_MANIFEST"].endswith(".json")
    assert any(kind == "success" and "Executed 1 stage." in message for kind, message in fake_st.messages)
    assert any("runpy executed (no captured stdout)" in line for line in fake_st.session_state["page__run_logs"])
    assert fake_st.session_state["page"][0] == 7
    assert fake_st.session_state["lab_selected_engine"] == "old-engine"
    assert releases == [{"path": "lock", "token": "t"}]


def test_pipeline_run_controls_missing_mlflow_cli_still_runs_without_tracker(
    tmp_path, monkeypatch
):
    module = _import_pipeline_run_controls()
    snippet_file = tmp_path / "snippet.py"
    snippet_file.write_text("print('snippet')", encoding="utf-8")
    fake_st = _FakeStreamlit(
        {
            "page": [0, "", "", "", "", "", 0],
            "snippet_file": str(snippet_file),
            "lab_selected_venv": "",
            "lab_selected_engine": "",
        }
    )
    monkeypatch.setattr(module, "st", fake_st)
    releases: list[dict] = []
    run_lab_calls: list[dict] = []

    class MissingMlflowCliError(RuntimeError):
        pass

    @contextmanager
    def no_mlflow_tracker(*_args, **_kwargs):
        yield None

    def fail_build_mlflow_process_env(*_args, **_kwargs):
        raise AssertionError("MLflow env should not be built without a tracker")

    monkeypatch.setattr(
        module._pipeline_runtime,
        "mlflow_tracking_uri",
        lambda _env: (_ for _ in ()).throw(
            MissingMlflowCliError("Install `agilab[mlflow]`")
        ),
    )
    monkeypatch.setattr(module._pipeline_runtime, "start_tracker_run", no_mlflow_tracker)
    monkeypatch.setattr(
        module._pipeline_runtime,
        "build_mlflow_process_env",
        fail_build_mlflow_process_env,
    )
    monkeypatch.setattr(
        module._pipeline_runtime,
        "label_for_stage_runtime",
        lambda runtime, *, engine, code: f"{engine}:{runtime or 'default'}",
    )
    monkeypatch.setattr(module._pipeline_runtime, "is_valid_runtime_root", lambda _value: False)
    monkeypatch.setattr(module._pipeline_stages, "normalize_runtime_path", lambda value: str(value or ""))
    monkeypatch.setattr(module._pipeline_stages, "is_runnable_stage", lambda entry: bool(entry.get("C")))
    monkeypatch.setattr(module._pipeline_stages, "stage_summary", lambda entry, width=80: entry.get("Q", ""))
    monkeypatch.setattr(module, "_acquire_pipeline_run_lock", lambda *_args, **_kwargs: {"path": "lock", "token": "t"})
    monkeypatch.setattr(module, "_refresh_pipeline_run_lock", lambda _handle: None)
    monkeypatch.setattr(module, "_release_pipeline_run_lock", lambda handle, *_args, **_kwargs: releases.append(handle))
    monkeypatch.setattr(
        module,
        "run_lab",
        lambda payload, snippet, copilot, **kwargs: run_lab_calls.append(
            {"payload": payload, "snippet": snippet, "copilot": copilot, "kwargs": kwargs}
        ) or "",
    )

    env = SimpleNamespace(app="demo", active_app="", copilot_file=tmp_path / "copilot.py")
    module.run_all_stages(
        tmp_path / "lab",
        "page",
        tmp_path / "lab_stages.toml",
        tmp_path / "module.py",
        env,
        load_all_stages_fn=lambda *_args: [{"D": "desc", "Q": "question", "M": "model", "C": "print(1)"}],
        stream_run_command_fn=lambda *_args, **_kwargs: "should not run",
    )

    env_overrides = run_lab_calls[0]["kwargs"]["env_overrides"]
    assert env_overrides["AGILAB_PIPELINE_PROFILE"] == "balanced"
    assert env_overrides["AGILAB_PIPELINE_STAGE_INDEX"] == "1"
    assert env_overrides["AGILAB_PIPELINE_RUN_ID"]
    assert env_overrides["AGILAB_PIPELINE_MANIFEST"].endswith(".json")
    assert any(kind == "success" and "Executed 1 stage." in message for kind, message in fake_st.messages)
    assert releases == [{"path": "lock", "token": "t"}]


def test_pipeline_run_controls_run_all_stages_uses_active_app_for_agi_engine(tmp_path, monkeypatch):
    module = _import_pipeline_run_controls()
    snippet_file = tmp_path / "snippet.py"
    snippet_file.write_text("print('snippet')", encoding="utf-8")
    runtime_root = tmp_path / "active_app_runtime"
    runtime_root.mkdir()
    fake_st = _FakeStreamlit(
        {
            "page": [4, "old desc", "old q", "old model", "old code", "old detail", 0],
            "snippet_file": str(snippet_file),
            "lab_selected_venv": "",
            "lab_selected_engine": "",
        }
    )
    monkeypatch.setattr(module, "st", fake_st)

    stream_calls: list[dict] = []
    releases: list[dict] = []

    @contextmanager
    def no_mlflow_run(*_args, **_kwargs):
        yield None

    monkeypatch.setattr(module._pipeline_runtime, "mlflow_tracking_uri", lambda _env: "")
    monkeypatch.setattr(module._pipeline_runtime, "start_mlflow_run", no_mlflow_run)
    monkeypatch.setattr(module._pipeline_runtime, "build_mlflow_process_env", lambda _env, *, run_id=None: {})
    monkeypatch.setattr(module._pipeline_runtime, "wrap_code_with_mlflow_resume", lambda code: code)
    monkeypatch.setattr(
        module._pipeline_runtime,
        "python_for_stage",
        lambda runtime, *, engine, code: f"python-for-{Path(runtime).name}",
    )
    monkeypatch.setattr(
        module._pipeline_runtime,
        "label_for_stage_runtime",
        lambda runtime, *, engine, code: f"{engine}:{Path(runtime).name if runtime else 'default'}",
    )
    monkeypatch.setattr(module._pipeline_runtime, "is_valid_runtime_root", lambda value: str(value) == str(runtime_root))
    monkeypatch.setattr(module._pipeline_stages, "normalize_runtime_path", lambda value: str(value or ""))
    monkeypatch.setattr(module._pipeline_stages, "is_runnable_stage", lambda entry: bool(entry.get("C")))
    monkeypatch.setattr(module._pipeline_stages, "stage_summary", lambda entry, width=80: entry.get("Q", ""))
    monkeypatch.setattr(module, "_acquire_pipeline_run_lock", lambda *_args, **_kwargs: {"path": "lock", "token": "t"})
    monkeypatch.setattr(module, "_refresh_pipeline_run_lock", lambda _handle: None)
    monkeypatch.setattr(module, "_release_pipeline_run_lock", lambda handle, *_args, **_kwargs: releases.append(handle))

    def fake_stream_run_command(env, index_page, cmd, cwd, **kwargs):
        stream_calls.append({"cmd": cmd, "cwd": cwd, "extra_env": kwargs.get("extra_env")})
        return "completed"

    env = SimpleNamespace(app="demo", active_app=str(runtime_root), copilot_file=tmp_path / "copilot.py")
    module.run_all_stages(
        tmp_path / "lab",
        "page",
        tmp_path / "stages" / "lab_stages.toml",
        tmp_path / "module.py",
        env,
        load_all_stages_fn=lambda *_args: [{"D": "desc", "Q": "question", "M": "model", "C": "print(1)", "R": "agi.run"}],
        stream_run_command_fn=fake_stream_run_command,
    )

    assert stream_calls
    assert stream_calls[0]["cmd"][0] == "python-for-active_app_runtime"
    assert fake_st.session_state["lab_selected_venv"] == ""
    assert any(
        "engine=agi.run, env=agi.run:active_app_runtime" in line
        for line in fake_st.session_state["page__run_logs"]
    )
    assert releases == [{"path": "lock", "token": "t"}]


def test_tescia_workflow_contract_selects_the_active_app_runtime(tmp_path) -> None:
    module = _import_pipeline_run_controls()
    repo_root = Path(__file__).resolve().parents[1]
    stages_file = (
        repo_root
        / "src/agilab/apps/builtin/learning_assessment_project/lab_stages.toml"
    )
    entries = tomllib.loads(stages_file.read_text(encoding="utf-8"))[
        "learning_assessment"
    ]
    runtime_root = tmp_path / "learning_assessment_project"
    runtime_python = runtime_root / ".venv" / "bin" / "python"
    runtime_python.parent.mkdir(parents=True)
    runtime_python.touch()
    env = SimpleNamespace(active_app=str(runtime_root))

    for index, entry in enumerate(entries):
        engine, selected_runtime = module._resolve_stage_engine_runtime(
            entry,
            env=env,
            idx=index,
            selected_map={},
            engine_map={},
            default_runtime="",
        )

        assert engine == "agi.run"
        assert selected_runtime == str(runtime_root)
        assert module._pipeline_runtime.python_for_stage(
            selected_runtime,
            engine=engine,
            code=entry["C"],
        ) == runtime_python


def test_utc_timestamp_is_timezone_aware_utc_with_legacy_z_format(monkeypatch):
    import re
    from datetime import datetime, timezone

    module = _import_pipeline_run_controls()

    class _FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            # Return a fixed aware UTC instant regardless of local tz.
            aware = datetime(2026, 7, 12, 8, 30, 15, 123456, tzinfo=timezone.utc)
            return aware if tz is None else aware.astimezone(tz)

    monkeypatch.setattr(module, "datetime", _FixedDateTime)

    stamp = module._utc_timestamp()

    # Historic naive "...Z" second-precision format must be preserved so existing
    # manifests/captions stay stable after dropping deprecated datetime.utcnow().
    assert stamp == "2026-07-12T08:30:15Z"
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", stamp)
    # No timezone offset leaked into the string.
    assert "+00:00" not in stamp


@pytest.mark.parametrize('cancelled', [False, True])
def test_run_all_stages_releases_lock_and_restores_view_when_publication_fails(tmp_path, monkeypatch, cancelled):
    module = _import_pipeline_run_controls()
    state = {'page': [9, '', '', '', '', '', 0], 'snippet_file': str(tmp_path / 'snippet.py'),
             'lab_selected_venv': '', 'lab_selected_engine': 'original'}
    fake_st = _FakeStreamlit(state)
    monkeypatch.setattr(module, 'st', fake_st)
    handle = {'token': 'owned'}
    released = []
    published = []
    monkeypatch.setattr(module, '_acquire_pipeline_run_lock', lambda *args, **kwargs: handle)
    monkeypatch.setattr(module, '_refresh_pipeline_run_lock', lambda *args: None)
    monkeypatch.setattr(module, '_release_pipeline_run_lock', lambda lock, *args: released.append(lock))
    @contextmanager
    def tracker(*args, **kwargs):
        yield None
    monkeypatch.setattr(module._pipeline_runtime, 'start_tracker_run', tracker)
    cancellation = KeyboardInterrupt('cancelled by operator')
    def run(*args, **kwargs):
        if cancelled:
            raise cancellation
        return ''
    monkeypatch.setattr(module, 'run_lab', run)
    def publish(**kwargs):
        published.append(kwargs)
        raise OSError('manifest write failed')
    monkeypatch.setattr(module, '_write_pipeline_automation_manifest', publish)
    stages_file = tmp_path / 'lab_stages.toml'
    stages_file.write_text('')
    env = SimpleNamespace(app='demo', active_app='', copilot_file=tmp_path / 'copilot.py')
    stages = [{'Q': 'first', 'C': 'print(1)'}, {'Q': 'second', 'C': 'print(2)'}]
    with pytest.raises(KeyboardInterrupt if cancelled else OSError) as found:
        module.run_all_stages(tmp_path, 'page', stages_file, tmp_path / 'module.py', env,
                              load_all_stages_fn=lambda *args: stages, stream_run_command_fn=lambda *args, **kwargs: '')
    assert released == [handle]
    assert state['page'][0] == 9
    assert state['lab_selected_engine'] == 'original'
    assert state['page__q_rev'] == 1
    assert published[0]['status'] == ('failed' if cancelled else 'completed')
    if cancelled:
        assert found.value is cancellation
        assert 'manifest write failed' in '\n'.join(found.value.__notes__)
        assert [item['status'] for item in published[0]['stages']] == ['failed', 'skipped_after_failure']

@pytest.mark.parametrize("raw, expected", [
    ({"z": {"b", "a"}, "a": (Path("first"), [None, False, 9, " "])}, ["first", "9", "a", "b"]),
    (True, []), (None, []), ("", []),
])
def test_nested_output_path_inventory_is_deterministic(raw, expected):
    module = _import_pipeline_run_controls()
    assert module._iter_path_specs(raw) == expected


@pytest.mark.parametrize("raw", [
    None, True, 1, "", [], {}, (), set(), ["ok", None],
    {"valid": "ok", "incomplete": []}, ["ok", {"broken": False}],
])
def test_parallel_contract_rejects_incomplete_output_declarations(raw):
    module = _import_pipeline_run_controls()
    outputs, reason = module._stage_parallel_output_contract(
        {"automation": {"parallel_safe": True, "outputs": raw}}
    )
    assert outputs == []
    assert "complete" in reason


@pytest.mark.parametrize("raw", [
    "https://host/output", "`command`", "$ROOT/out", "{root}/out", "out/*",
    "out/?", "out/[ab]", "%ROOT%/out",
])
def test_parallel_contract_rejects_dynamic_outputs(raw):
    module = _import_pipeline_run_controls()
    outputs, reason = module._stage_parallel_output_contract(
        {"automation": {"parallel_safe": True, "outputs": [raw]}}
    )
    assert outputs == []
    assert "dynamic or invalid" in reason


def test_parallel_contract_normalizes_nested_literal_roots_and_resolution_errors(tmp_path, monkeypatch):
    module = _import_pipeline_run_controls()
    entry = {"parallel_safe": "yes", "outputs": {"z": {"out/b", "out/a"}, "a": [Path("out/a")]}}
    assert module._stage_parallel_output_contract(entry) == (["out/a", "out/b"], None)
    for resolver in (lambda *_a, **_k: None, lambda *_a, **_k: (_ for _ in ()).throw(OSError("unavailable"))):
        monkeypatch.setattr(module, "_resolve_stage_output_path", resolver)
        outputs, reason = module._stage_parallel_output_contract(
            entry, env=SimpleNamespace(), stages_file=tmp_path / "stages.toml"
        )
        assert outputs == []
        assert "could not be resolved" in reason


@pytest.mark.parametrize("raw, expected", [
    ('"././out/result"', "out/result"),
    ("C:\\clustershare\\user\\output", "user/output"),
    ("/mnt/localshare/agi/result", "result"),
    ("/mnt/share/agi/result", "result"),
    ("https://example.test/result", ""), ("$ROOT/result", ""), ("", ""),
])
def test_dependency_paths_normalize_shares_without_treating_remote_urls_as_files(raw, expected):
    assert _import_pipeline_run_controls()._normalize_dependency_path(raw) == expected


def test_dependency_inference_extracts_file_fields_but_ignores_stage_identity():
    module = _import_pipeline_run_controls()
    entry = {
        "id": "not/a/path", "deps": ["not/a/path"],
        "input_paths": {"b": "https://host/remote", "a": ["./data/train", "$ROOT/missing"]},
        "C": "load('data/train'); save('data/model')",
    }
    assert module._literal_stage_paths(entry) == ["data/model", "data/train"]
    assert module._stage_deps({"depends_on": " "}) == []
    assert module._stage_deps({"dependencies": (" a ", "", 2)}) == ["a", "2"]
    assert module._stage_deps({"deps": False}) == []
    assert module._stage_declared_outputs({
        "D": "app/install", "outputs": ["./out/model", "$ROOT/dynamic"],
        "C": "data_out='out/data'; params={'output_dir': 'out/metrics'}",
    }) == ["out/data", "out/metrics", "out/model"]


def test_workflow_data_root_falls_back_after_invalid_environment_paths(tmp_path):
    module = _import_pipeline_run_controls()
    def unavailable():
        raise OSError("share disconnected")
    stages_file = tmp_path / "lab_stages.toml"
    env = SimpleNamespace(workflow_data_root_path=unavailable, share_root_path=lambda: None,
                          agi_share_path_abs=object(), share_root=tmp_path / "share")
    assert module._workflow_data_root(env, stages_file) == tmp_path / "share"
    assert module._workflow_data_root(SimpleNamespace(), stages_file) == tmp_path
    assert module._resolve_stage_output_path("$ROOT/out", env=env, stages_file=stages_file) is None
    assert module._resolve_stage_output_path(str(tmp_path / "absolute"), env=env, stages_file=stages_file) == tmp_path / "absolute"


@pytest.mark.parametrize("entry, selected, ui_engine, default, expected", [
    ({"E": "valid-entry", "R": "agi.run"}, "valid-selected", "runpy", "valid-default", ("agi.run", "valid-entry")),
    ({"E": "invalid", "R": "runpy"}, "valid-selected", "", "", ("agi.run", "valid-selected")),
    ({"R": "runpy"}, "", "agi.install", "", ("agi.install", "valid-active")),
    ({}, "", "", "", ("runpy", "")),
    ({}, "", "", "valid-default", ("agi.run", "valid-default")),
    ({"R": "agi.run"}, "", "", "", ("agi.run", "valid-active")),
])
def test_runtime_selection_preserves_explicit_agi_contract(entry, selected, ui_engine, default, expected, monkeypatch):
    module = _import_pipeline_run_controls()
    monkeypatch.setattr(module._pipeline_stages, "normalize_runtime_path", lambda value: str(value))
    monkeypatch.setattr(module._pipeline_runtime, "is_valid_runtime_root", lambda value: str(value).startswith("valid-"))
    result = module._resolve_stage_engine_runtime(
        entry, env=SimpleNamespace(active_app="valid-active"), idx=0,
        selected_map={0: selected}, engine_map={0: ui_engine}, default_runtime=default,
    )
    assert result == expected


@pytest.mark.parametrize("mutation, expected", [
    ({"enabled": False}, "disabled or skipped"),
    ({"automation": {"enabled": False}}, "disabled or skipped"),
    ({"skip": True}, "disabled or skipped"),
    ({"automation": {"skip": True}}, "disabled or skipped"),
    ({"parallel_safe": False}, "no complete parallel output contract"),
    ({"C": ""}, "not runnable"),
    ({"R": "runpy"}, "does not use an explicit AGI runtime"),
])
def test_parallel_wave_refuses_unrunnable_or_unsafe_stages(mutation, expected, tmp_path, monkeypatch):
    module = _import_pipeline_run_controls()
    monkeypatch.setattr(module._pipeline_stages, "is_runnable_stage", lambda entry: bool(entry.get("C")))
    monkeypatch.setattr(module, "_resolve_stage_engine_runtime", lambda entry, **kw: (entry["R"], "runtime" if entry["R"].startswith("agi.") else ""))
    stages = [
        {"id": "first", "C": "print(1)", "R": "agi.run", "parallel_safe": True, "outputs": ["first"]},
        {"id": "second", "C": "print(2)", "R": "agi.run", "parallel_safe": True, "outputs": ["second"]},
    ]
    stages[0].update(mutation)
    reason = module._parallel_agi_wave_ineligibility_reason(
        stages, [0, 1], profile="balanced", env=SimpleNamespace(),
        stages_file=tmp_path / "stages.toml", selected_map={}, engine_map={}, default_runtime="",
    )
    assert expected in reason
    assert "first" in reason

@pytest.mark.parametrize("failure", ["payload", "unlock", "close", "foreign_token"])
def test_pipeline_lock_release_closes_owned_fd_even_when_cleanup_fails(failure, tmp_path, monkeypatch):
    module = _import_pipeline_run_controls()
    fake_st = _FakeStreamlit()
    monkeypatch.setattr(module, "st", fake_st)
    lock_path = tmp_path / "owned.lock"
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    calls = []
    real_close = os.close
    def write_payload(actual_fd, payload):
        calls.append(("write", actual_fd, payload))
        if failure == "payload":
            raise OSError("cannot clear payload")
    def unlock(actual_fd):
        calls.append(("unlock", actual_fd))
        if failure == "unlock":
            raise OSError("cannot unlock")
    def close(actual_fd):
        calls.append(("close", actual_fd))
        real_close(actual_fd)
        if failure == "close":
            raise OSError("close acknowledgement failed")
    monkeypatch.setattr(module, "_write_pipeline_lock_payload", write_payload)
    monkeypatch.setattr(module, "_unlock_pipeline_file", unlock)
    # Keep the process-wide os module unchanged for other threads.
    monkeypatch.setattr(module, "os", SimpleNamespace(close=close))
    handle = {"path": str(lock_path), "token": "mine", "fd": fd,
              "payload": {"token": "other" if failure == "foreign_token" else "mine"}}
    module._release_pipeline_run_lock(handle, "cleanup")
    assert handle["fd"] is None
    assert ("unlock", fd) in calls and ("close", fd) in calls
    assert any(call[0] == "write" for call in calls) is (failure != "foreign_token")
    with pytest.raises(OSError):
        os.fstat(fd)
    if failure != "foreign_token":
        assert not fake_st.session_state.get("cleanup__run_logs")


def test_pipeline_output_evidence_distinguishes_missing_large_directory_and_hash_failure(tmp_path, monkeypatch):
    module = _import_pipeline_run_controls()
    stages = tmp_path / "stages.toml"
    (tmp_path / "directory").mkdir()
    (tmp_path / "large").write_bytes(b"larger than cap")
    (tmp_path / "small").write_bytes(b"x")
    monkeypatch.setattr(module, "PIPELINE_AUTOMATION_OUTPUT_HASH_MAX_BYTES", 1)
    records = module._stage_output_records(
        {"outputs": ["missing", "directory", "large", "small", "$INVALID/path"]},
        env=SimpleNamespace(), stages_file=stages,
    )
    by_spec = {row["spec"]: row for row in records}
    assert set(by_spec) == {"missing", "directory", "large", "small"}
    assert by_spec["missing"]["sha256_status"] == "missing"
    assert by_spec["missing"]["size_bytes"] is None
    assert by_spec["directory"]["sha256_status"] == "directory"
    assert by_spec["large"]["sha256_status"] == "too_large"
    assert by_spec["large"]["sha256"] == ""
    assert by_spec["small"]["sha256_status"] == "ok"
    assert len(by_spec["small"]["sha256"]) == 64
    original_read = Path.read_bytes
    def unreadable(path):
        if path == tmp_path / "small":
            raise PermissionError("output unreadable")
        return original_read(path)
    monkeypatch.setattr(Path, "read_bytes", unreadable)
    failed = module._stage_output_records({"outputs": ["small"]}, env=SimpleNamespace(), stages_file=stages)
    assert failed[0]["sha256_status"] == "error"
    assert failed[0]["sha256"] == ""


@pytest.mark.parametrize("value, expected", [(True, True), (None, False), (" off ", False), (" Y ", True), (0, False), (2, True)])
def test_pipeline_automation_flags_do_not_treat_false_strings_as_truthy(value, expected):
    assert _import_pipeline_run_controls()._truthy_pipeline_flag(value) is expected


def test_parallel_wave_records_all_outcomes_before_propagating_failure(tmp_path, monkeypatch):
    module = _import_pipeline_run_controls()
    fake_st = _FakeStreamlit()
    monkeypatch.setattr(module, "st", fake_st)
    monkeypatch.setattr(module, "_resolve_stage_engine_runtime", lambda *_a, **_k: ("agi.run", str(tmp_path)))
    monkeypatch.setattr(module._pipeline_runtime, "label_for_stage_runtime", lambda *_a, **_k: "runtime")
    monkeypatch.setattr(module._pipeline_runtime, "wrap_code_with_mlflow_resume", lambda code: code)
    monkeypatch.setattr(module._pipeline_runtime, "python_for_stage", lambda *_a, **_k: sys.executable)
    completed = []
    failure = RuntimeError("stage-one failed")
    def run_child(command, *, cwd, extra_env):
        index = extra_env["AGILAB_PIPELINE_STAGE_INDEX"]
        assert cwd == tmp_path
        assert extra_env["AGILAB_PIPELINE_PROFILE"] == "fast"
        assert extra_env["AGILAB_PIPELINE_RUN_ID"] == "run-123"
        assert Path(command[1]).is_file()
        completed.append(index)
        if index == "1":
            raise failure
        (tmp_path / "result.txt").write_text("ok", encoding="utf-8")
        return ""
    monkeypatch.setattr(module, "_run_stage_subprocess", run_child)
    records = []
    with pytest.raises(RuntimeError) as captured:
        module._run_parallel_agi_wave(
            stages=[
                {"C": "print('base')", "profiles": {"fast": {"C": "print('fast')"}}},
                {"C": "print('second')", "outputs": ["result.txt"]},
            ],
            wave=[0, 1], profile="fast", env=SimpleNamespace(runenv=tmp_path),
            index_page="wave", stages_file=tmp_path / "stages.toml", run_id="run-123",
            selected_map={}, engine_map={}, default_runtime="", target_base=tmp_path,
            max_workers=2, manifest_stage_records=records, log_placeholder=None,
        )
    assert captured.value is failure
    assert sorted(completed) == ["1", "2"]
    assert [record["status"] for record in records] == ["failed", "completed"]
    assert all(record["finished_at"] and record["duration_seconds"] >= 0 for record in records)
    assert records[0]["profile_override_applied"] is True
    assert records[0]["error"] == "stage-one failed"
    assert records[1]["outputs"][0]["sha256_status"] == "ok"
    assert "print('fast')" in Path(records[0]["script_path"]).read_text(encoding="utf-8")
    assert any("no captured stdout" in message for message in fake_st.session_state["wave__run_logs"])


def _execution_adapter_for_contract(module, tmp_path, stages, *, max_workers=1):
    plan = module.PipelineExecutionPlan(
        stages=stages, sequence=list(range(len(stages))), waves=[list(range(len(stages)))],
        profile="fast", max_workers=max_workers,
        stage_ids={idx: f"stage-{idx}" for idx in range(len(stages))}, stage_deps={},
    )
    return module._PipelineExecutionAdapter(
        lab_dir=tmp_path, index_page_str="adapter", stages_file=tmp_path / "lab_stages.toml",
        env=SimpleNamespace(runenv=tmp_path), stream_run_command_fn=lambda *_a, **_k: "",
        log_placeholder=None, plan=plan, selected_map={}, engine_map={}, details_store={},
        original_stage=None, original_selected="", original_engine="", snippet_file=None,
        lock_handle=None,
    )


@pytest.mark.parametrize("mode, expected", [
    ("disabled", "skipped_disabled"), ("cached", "skipped_outputs_exist"),
    ("empty", "skipped_not_runnable"),
])
def test_execution_adapter_records_skip_reason_without_starting_a_process(mode, expected, tmp_path, monkeypatch):
    module = _import_pipeline_run_controls()
    fake_st = _FakeStreamlit()
    monkeypatch.setattr(module, "st", fake_st)
    cached = tmp_path / "cached.txt"
    cached.write_text("already produced", encoding="utf-8")
    entry = {"C": "print(1)", "outputs": ["cached.txt"]}
    if mode == "disabled":
        entry["profiles"] = {"fast": {"enabled": False}}
    elif mode == "cached":
        entry["skip_if_outputs_exist"] = True
    else:
        entry["C"] = ""
    adapter = _execution_adapter_for_contract(module, tmp_path, [entry])
    state = module.PipelineRunState(run_id="skip-contract", started_at="now", started_monotonic=0)
    adapter._execute_stage(state, None, 0)
    assert state.executed == 0 and state.skipped == 1
    assert state.stage_records[0]["status"] == expected
    assert state.stage_records[0]["started_at"] == ""
    assert state.stage_records[0]["finished_at"]
    assert state.stage_records[0]["outputs"][0]["sha256_status"] == "ok"
    assert state.stage_records[0]["profile_override_applied"] is (mode == "disabled")


@pytest.mark.parametrize("parallel", [False, True])
def test_execution_adapter_wave_respects_eligibility_and_records_completed_count(parallel, tmp_path, monkeypatch):
    module = _import_pipeline_run_controls()
    monkeypatch.setattr(module, "st", _FakeStreamlit())
    adapter = _execution_adapter_for_contract(module, tmp_path, [{"C": "1"}, {"C": "2"}], max_workers=2)
    nested = tmp_path / "duplicated" / "duplicated"
    adapter.stages_file = nested / "stages.toml"
    calls = []
    monkeypatch.setattr(module, "_parallel_agi_wave_ineligibility_reason",
                        lambda *_a, **_k: None if parallel else "stage lacks a complete output contract")
    def run_parallel(**kwargs):
        assert kwargs["target_base"] == nested.parent
        assert kwargs["wave"] == [0, 1]
        calls.append("parallel")
        return 2
    monkeypatch.setattr(module, "_run_parallel_agi_wave", run_parallel)
    monkeypatch.setattr(adapter, "_execute_stage", lambda state, tracker, idx: calls.append(idx))
    state = module.PipelineRunState(run_id="wave-contract", started_at="now", started_monotonic=0)
    adapter._execute_wave(state, None, 1, [0, 1])
    assert calls == (["parallel"] if parallel else [0, 1])
    assert state.executed == (2 if parallel else 0)


def test_pipeline_lock_stale_cleanup_is_bounded_and_forced_failure_never_acquires(tmp_path, monkeypatch):
    module = _import_pipeline_run_controls()
    fake_st = _FakeStreamlit()
    monkeypatch.setattr(module, "st", fake_st)
    monkeypatch.setattr(module, "_pipeline_lock_path", lambda env: tmp_path / "stale.lock")
    monkeypatch.setattr(module, "_try_pipeline_file_lock", lambda fd: False)
    monkeypatch.setattr(module, "_inspect_pipeline_run_lock", lambda env: {"is_stale": True, "stale_reason": "expired"})
    cleanups = []
    monkeypatch.setattr(module, "_clear_pipeline_run_lock", lambda *args, **kwargs: cleanups.append(kwargs["reason"]) or True)
    assert module._acquire_pipeline_run_lock(SimpleNamespace(), "page") is None
    assert cleanups == ["expired", "expired"]
    assert any("after stale cleanup retries" in message for kind, message in fake_st.messages if kind == "warning")
    monkeypatch.setattr(module, "_clear_pipeline_run_lock", lambda *args, **kwargs: False)
    assert module._acquire_pipeline_run_lock(SimpleNamespace(), "page", force=True) is None


def test_pipeline_lock_startup_failure_releases_fd_and_stops_heartbeat(tmp_path, monkeypatch):
    module = _import_pipeline_run_controls()
    monkeypatch.setattr(module, "st", _FakeStreamlit())
    monkeypatch.setattr(module, "_pipeline_lock_path", lambda env: tmp_path / "startup.lock")
    handles = []
    stopped = []
    def fail_start(handle):
        handles.append(dict(handle))
        raise RuntimeError("heartbeat startup failed")
    monkeypatch.setattr(module, "_start_pipeline_lock_heartbeat", fail_start)
    monkeypatch.setattr(module, "_stop_pipeline_lock_heartbeat", lambda handle: stopped.append(handle["token"]))
    with pytest.raises(RuntimeError, match="heartbeat startup failed"):
        module._acquire_pipeline_run_lock(SimpleNamespace(), "page")
    assert len(handles) == 1
    assert stopped == [handles[0]["token"]]
    with pytest.raises(OSError):
        os.fstat(handles[0]["fd"])


def test_pipeline_lock_refresh_never_updates_foreign_owner_and_tolerates_write_failure(tmp_path, monkeypatch):
    module = _import_pipeline_run_controls()
    writes = []
    def fail_write(fd, payload):
        writes.append((fd, dict(payload)))
        raise OSError("filesystem unavailable")
    monkeypatch.setattr(module, "_write_pipeline_lock_payload", fail_write)
    handle = {"path": tmp_path / "lock", "token": "mine", "fd": 123,
              "payload": {"token": "another", "heartbeat_at": 0}}
    module._refresh_pipeline_run_lock(handle)
    assert writes == []
    handle["payload"]["token"] = "mine"
    module._refresh_pipeline_run_lock(handle)
    assert len(writes) == 1
    assert writes[0][1]["heartbeat_at"] > 0


@pytest.mark.parametrize("left, right, expected", [
    ("", "out", False), ("out", "", False), ("/out", "out", False),
    (".", "any/path", True), ("out", ".", True), ("OUT", "out/model", True),
    ("out/model", "out/models", False),
])
def test_output_conflict_detection_handles_root_scope_and_path_boundaries(left, right, expected):
    module = _import_pipeline_run_controls()
    assert module._declared_outputs_overlap(left, right) is expected


def test_output_conflict_detection_preserves_lexical_guard_when_share_resolution_fails(tmp_path, monkeypatch):
    module = _import_pipeline_run_controls()
    def unavailable(*args, **kwargs):
        raise OSError("share offline")
    monkeypatch.setattr(module, "_resolve_stage_output_path", unavailable)
    assert module._declared_outputs_overlap(
        "out", "out/model", env=SimpleNamespace(), stages_file=tmp_path / "stages.toml",
    )
    graph = module._pipeline_dependency_dot(
        stage_ids={0: 'train"model', 1: "evaluate", 2: "publish"},
        stage_deps={0: [], 1: ['train"model', "not-selected"], 2: ["evaluate"]},
        waves=[[0, 1, 999], [2]],
    )
    assert '"train\\"model" -> "evaluate"' in graph
    assert '"evaluate" -> "publish"' in graph
    assert "not-selected" not in graph
    assert "rank=same" in graph


@pytest.mark.parametrize("stat_error, expected", [(False, "not_regular_file"), (True, "stat_error")])
def test_stage_output_evidence_preserves_nonregular_and_unstatable_artifacts(stat_error, expected, tmp_path, monkeypatch):
    module = _import_pipeline_run_controls()
    class OutputPath:
        def exists(self):
            return True
        def is_file(self):
            return False
        def is_dir(self):
            return False
        def stat(self):
            if stat_error:
                raise PermissionError("artifact changed during inspection")
            return SimpleNamespace(st_size=0, st_mtime=123)
        def __str__(self):
            return str(tmp_path / "artifact")
    monkeypatch.setattr(module, "_resolve_stage_output_path", lambda *args, **kwargs: OutputPath())
    records = module._stage_output_records({"outputs": ["artifact"]}, env=SimpleNamespace(), stages_file=tmp_path / "stages.toml")
    assert records[0]["exists"] is True
    assert records[0]["sha256"] == ""
    assert records[0]["sha256_status"] == expected
    assert records[0]["size_bytes"] == (None if stat_error else 0)


@pytest.mark.parametrize("dependencies, error_text", [
    ({"first": ["second"], "second": ["first"]}, "cycle"),
    ({"first": ["missing"], "second": []}, "unknown stage id"),
])
def test_run_pipeline_rejects_dependency_errors_before_acquiring_any_lock(dependencies, error_text, tmp_path, monkeypatch):
    module = _import_pipeline_run_controls()
    fake_st = _FakeStreamlit({
        "page": [0, "", "", "", "", "", 0],
        "snippet_file": str(tmp_path / "snippet.py"),
    })
    monkeypatch.setattr(module, "st", fake_st)
    monkeypatch.setattr(module, "_acquire_pipeline_run_lock",
                        lambda *_a, **_k: pytest.fail("invalid dependency plans must not acquire a lock"))
    module.run_all_stages(
        tmp_path, "page", tmp_path / "stages.toml", tmp_path / "module",
        SimpleNamespace(), pipeline_max_workers="corrupt",
        pipeline_stage_deps=dependencies,
        load_all_stages_fn=lambda *_a: [
            {"id": "first", "C": "print(1)"}, {"id": "second", "C": "print(2)"},
        ],
        stream_run_command_fn=lambda *_a, **_k: pytest.fail("invalid plans must never execute"),
    )
    assert any(kind == "error" and error_text in message for kind, message in fake_st.messages)
    assert "page__last_pipeline_waves" not in fake_st.session_state
    assert any("Run workflow aborted" in message for message in fake_st.session_state["page__run_logs"])


@pytest.mark.parametrize("error", [OSError("disk full"), RuntimeError("replace failed"), TypeError("invalid payload"), ValueError("encoding failed")])
def test_manifest_write_failure_preserves_last_verified_manifest(error, tmp_path, monkeypatch):
    module = _import_pipeline_run_controls()
    fake_st = _FakeStreamlit({"page__last_pipeline_manifest_file": "previous-valid.json"})
    monkeypatch.setattr(module, "st", fake_st)
    attempted = []
    def fail_write(path, payload):
        attempted.append((path, payload))
        raise error
    monkeypatch.setattr(module, "_write_json_atomic", fail_write)
    result = module._write_pipeline_automation_manifest(
        env=SimpleNamespace(runenv=tmp_path), index_page="page", run_id="current-run",
        profile="balanced", status="completed", lab_dir=tmp_path, stages_file=tmp_path / "stages.toml",
        sequence=[0], waves=[[0]], max_workers=1, stage_ids={0: "first"}, stage_deps={0: []},
        stages=[], started_at="start", finished_at="finish", executed=1, skipped=0, error="",
    )
    assert result is None
    assert fake_st.session_state["page__last_pipeline_manifest_file"] == "previous-valid.json"
    assert len(attempted) == 1
    assert attempted[0][1]["run_id"] == "current-run"


def test_manifest_default_path_uses_project_scoped_logs_without_mutation(tmp_path, monkeypatch):
    module = _import_pipeline_run_controls()
    monkeypatch.setattr(module, "st", _FakeStreamlit())
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    run, latest = module._pipeline_manifest_paths(SimpleNamespace(target="project"), "page", "run-id")
    assert run == tmp_path / "log/execute/project/pipeline_automation_run-id.json"
    assert latest.parent == run.parent
    assert not run.parent.exists()


def test_owned_pipeline_lock_snapshot_waits_for_real_heartbeat_rewrite(
    tmp_path, monkeypatch
):
    module = _import_pipeline_run_controls()
    monkeypatch.setattr(module, "st", _FakeStreamlit())
    monkeypatch.setattr(module, "_start_pipeline_lock_heartbeat", lambda _handle: None)
    env = SimpleNamespace(
        app="demo",
        target="demo",
        home_abs=tmp_path,
        resolve_share_path=lambda relative: tmp_path / "share" / relative,
    )
    handle = module._acquire_pipeline_run_lock(env, "page")
    assert handle is not None
    path = Path(handle["path"])
    initial = _read_owned_pipeline_lock_payload(module, handle)
    identity = (path.stat().st_dev, path.stat().st_ino)
    truncated = threading.Event()
    resume_writer = threading.Event()
    reader_done = threading.Event()
    reader_lock_attempted = threading.Event()
    real_io_lock = handle["io_lock"]
    snapshots = []
    failures = []
    real_truncate = module.os.ftruncate

    def pause_after_truncate(fd, length):
        real_truncate(fd, length)
        if fd == handle["fd"] and length == 0:
            truncated.set()
            assert resume_writer.wait(timeout=5.0), (
                "Owned heartbeat writer was not resumed"
            )

    def refresh():
        try:
            module._refresh_pipeline_run_lock(handle)
        except BaseException as exc:
            failures.append(exc)

    def read_owned():
        try:
            snapshots.append(_read_owned_pipeline_lock_payload(module, handle))
        except BaseException as exc:
            failures.append(exc)
        finally:
            reader_done.set()

    writer = threading.Thread(target=refresh, name="owned-heartbeat-test-writer")
    reader = threading.Thread(target=read_owned, name="owned-heartbeat-test-reader")

    class ObservedReaderLock:
        def __enter__(self):
            if threading.current_thread() is reader:
                if real_io_lock.acquire(blocking=False):
                    real_io_lock.release()
                    raise AssertionError(
                        "Owned writer did not hold its actual heartbeat mutex"
                    )
                reader_lock_attempted.set()
            return real_io_lock.__enter__()

        def __exit__(self, *exc_info):
            return real_io_lock.__exit__(*exc_info)

    monkeypatch.setattr(module.os, "ftruncate", pause_after_truncate)
    try:
        writer.start()
        assert truncated.wait(timeout=2.0)
        assert module._read_pipeline_lock_payload(path) == {}
        assert (
            module._clear_pipeline_run_lock(env, "page", reason="paused real heartbeat")
            is False
        )
        assert module._acquire_pipeline_run_lock(env, "contender") is None
        assert module._acquire_pipeline_run_lock(env, "contender", force=True) is None
        # The writer has already captured and acquired the native mutex.
        # Forward only the reader's acquisition so production type checks stay intact.
        assert real_io_lock.locked()
        handle["io_lock"] = ObservedReaderLock()
        reader.start()
        assert reader_lock_attempted.wait(timeout=2.0), (
            "Owned reader did not attempt its actual heartbeat mutex"
        )
        assert real_io_lock.locked() and not resume_writer.is_set()
        assert not reader_done.is_set()
        resume_writer.set()
        writer.join(timeout=2.0)
        reader.join(timeout=2.0)
        assert not writer.is_alive() and not reader.is_alive()
        assert failures == []
        assert snapshots[0]["heartbeat_at"] >= initial["heartbeat_at"]
        assert snapshots[0]["token"] == handle["token"]
        assert (path.stat().st_dev, path.stat().st_ino) == identity
    finally:
        resume_writer.set()
        if writer.ident is not None:
            writer.join(timeout=2.0)
        if reader.ident is not None:
            reader.join(timeout=2.0)
        handle["io_lock"] = real_io_lock
        monkeypatch.setattr(module.os, "ftruncate", real_truncate)
        module._release_pipeline_run_lock(handle, "page")
    assert handle["fd"] is None
    assert not writer.is_alive() and not reader.is_alive()
    assert module._read_pipeline_lock_payload(path) == {}


@pytest.mark.parametrize("suffix", [".log", ".log.gz"])
def test_compressed_logs_preserve_automation_manifest_stems(
    tmp_path, monkeypatch, suffix
):
    module = _import_pipeline_run_controls()
    fake_st = _FakeStreamlit()
    monkeypatch.setattr(module, "st", fake_st)
    fake_st.session_state["page__run_log_file"] = str(
        tmp_path / ("pipeline_attempt" + suffix)
    )
    run, latest = module._pipeline_manifest_paths(
        SimpleNamespace(app="demo"), "page", "attempt"
    )
    assert run == tmp_path / "pipeline_attempt.pipeline_manifest.json"
    assert latest == tmp_path / module.PIPELINE_AUTOMATION_MANIFEST_FILENAME
