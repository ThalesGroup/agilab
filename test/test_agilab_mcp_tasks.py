"""MCP selects registered tasks but cannot register, approve or replay commands."""

import io
import json
import shutil
import time

import pytest

from agilab.agent_runtime import experiment
from agilab.agent_runtime.experiment_demo import demo_source
from agilab.agent_runtime.experiment import prepare_experiment
from agilab.agent_runtime.tasks import TaskStore
from agilab_mcp import server


def setup(tmp_path):
    source = tmp_path / "source"
    shutil.copytree(demo_source(), source)
    store = TaskStore(tmp_path / "store")
    register(store, source, "demo", "candidate.py")
    return store


def register(store, source, action, entrypoint):
    prepare_experiment(
        source_root=source,
        output_dir=store.root / "experiments" / action,
        files=[entrypoint, "grader.py", "inputs.json"],
        entrypoint=entrypoint,
        grader="grader.py",
        outputs=["result.json"],
        checks=["finite_mean", "missing_values_excluded"],
        arguments=["private-argument"],
    )
    store.register(action, f"experiments/{action}")


def call(session, name, **arguments):
    return server.handle_jsonrpc(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        },
        session=session,
    )


def test_opt_in_session_does_not_leak_to_default_tools(tmp_path):
    store = setup(tmp_path)
    enabled = server.ProtocolSession(task_store=store)
    default = server.ProtocolSession()
    enabled.version = "2025-11-25"
    names = {d["name"] for d in enabled.descriptors()}
    assert {"submit_agent_task", "start_agent_task", "cancel_agent_task"} <= names
    assert not any(
        name in names
        for name in (
            "approve_agent_task",
            "register_action",
            "retry_agent_task",
            "shell",
        )
    )
    assert "submit_agent_task" not in {d["name"] for d in default.descriptors()}
    assert "submit_agent_task" not in server.TOOLS
    assert (
        call(default, "submit_agent_task", action_id="demo", idempotency_key="key")[
            "error"
        ]["code"]
        == -32602
    )
    quickstart = call(enabled, "agent_quickstart")["result"]["structuredContent"]
    assert quickstart["task_boundary"]["approval_tools_enabled"] is False
    assert quickstart["task_boundary"]["execution_tools_enabled"] is True
    assert call(default, "agent_quickstart")["result"]["content"]
    assert server.server_manifest()["policy"]["read_only"]
    assert not server.server_manifest(store)["policy"]["read_only"]
    for d in enabled.descriptors():
        if d["name"] in {"submit_agent_task", "start_agent_task", "cancel_agent_task"}:
            assert d["annotations"]["readOnlyHint"] is False
            assert d["inputSchema"]["additionalProperties"] is False


def test_selected_task_round_trip_requires_local_digest_approval(tmp_path):
    store = setup(tmp_path)
    session = server.ProtocolSession(task_store=store)
    session.version = "2025-11-25"
    for action in ("missing", "../source/candidate.py"):
        error = call(session, "describe_task_action", action_id=action)["result"]
        assert error["isError"] and str(tmp_path) not in str(error)
        assert call(
            session, "submit_agent_task", action_id=action, idempotency_key="key"
        )["result"]["isError"]
    invalid = call(
        session,
        "submit_agent_task",
        action_id="demo",
        idempotency_key="key",
        command="touch arbitrary",
    )
    assert invalid["error"]["code"] == -32602
    response = call(
        session, "submit_agent_task", action_id="demo", idempotency_key="key"
    )["result"]
    state = response["structuredContent"]
    assert json.loads(response["content"][0]["text"]) == state
    assert call(session, "start_agent_task", task_id=state["task_id"], attempt=1)[
        "result"
    ]["isError"]
    assert not (
        store.root / f"experiments/demo/attempts/{state['attempt_id']}"
    ).exists()
    store.decide(
        state["task_id"],
        plan_sha256=state["plan_sha256"],
        attempt=state["attempt"],
        approve=True,
    )
    assert (
        "isError"
        not in call(session, "start_agent_task", task_id=state["task_id"], attempt=1)[
            "result"
        ]
    )
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        current = call(session, "read_agent_task", task_id=state["task_id"])["result"][
            "structuredContent"
        ]
        if current["status"] != "queued" and current["status"] != "running":
            break
        time.sleep(0.02)
    assert current["status"] == "completed"
    assert current["receipt"]["sha256"]
    again = call(session, "submit_agent_task", action_id="demo", idempotency_key="key")[
        "result"
    ]["structuredContent"]
    assert again == current


def test_stdio_and_cli_enabling_are_explicit(tmp_path, capsys):
    store = setup(tmp_path)
    request = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}) + "\n"
    output = io.StringIO()
    server.serve_stdio(
        stdin=io.StringIO(request),
        stdout=output,
        stderr=io.StringIO(),
        task_store=store,
    )
    names = {t["name"] for t in json.loads(output.getvalue())["result"]["tools"]}
    assert "submit_agent_task" in names
    assert server.main(["serve", "--task-root", str(store.root), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["mode"] == "registered-experiments"
    with pytest.raises(ValueError, match="cannot be combined"):
        server.main(["serve", "--task-root", str(store.root), "--read-only", "--json"])


REVIEW_TOOLS = {
    "list_agent_tasks",
    "describe_task_action",
    "read_agent_task_result",
    "compare_agent_tasks",
}


def response(session, name, **arguments):
    result = call(session, name, **arguments)["result"]
    assert not result.get("isError"), result
    assert json.loads(result["content"][0]["text"]) == result["structuredContent"]
    return result["structuredContent"]


def connect(store):
    session = server.ProtocolSession(task_store=TaskStore(store.root))
    session.version = "2025-11-25"
    guide = response(session, "agent_quickstart")
    assert REVIEW_TOOLS <= {tool["name"] for tool in guide["mcp_tools"]}
    return session


def run_approved(store, session, action):
    state = response(
        session,
        "submit_agent_task",
        action_id=action,
        idempotency_key=f"request-{action}",
    )
    store.decide(
        state["task_id"], plan_sha256=state["plan_sha256"], attempt=1, approve=True
    )
    return store.work(state["task_id"], attempt=1)


def test_review_contract_is_read_only_scoped_and_rejects_paths(tmp_path):
    store = setup(tmp_path)
    session = connect(store)
    assert REVIEW_TOOLS.isdisjoint(server.ProtocolSession().tools)
    for tool in session.descriptors():
        if tool["name"] in REVIEW_TOOLS:
            assert tool["annotations"]["readOnlyHint"]
            assert not tool["annotations"]["openWorldHint"]
            assert not tool["inputSchema"]["additionalProperties"]
            args = {
                name: 1 if name.endswith("attempt") else "demo"
                for name in tool["inputSchema"]["required"]
            }
            assert (
                call(session, tool["name"], **args, path="receipt.json")["error"][
                    "code"
                ]
                == -32602
            )
    for args in ({"offset": -1}, {"limit": 101}, {"limit": True}):
        assert call(session, "list_agent_tasks", **args)["error"]["code"] == -32602
    assert response(session, "list_agent_tasks")["tasks"] == []
    assert not (store.root / "tasks").exists()


def test_reconnect_recovers_current_attempts_without_reconciliation(tmp_path):
    store = setup(tmp_path)
    first = store.submit("demo", "key-one")
    second = store.submit("demo", "key-two")
    store.cancel(first["task_id"], attempt=1)
    store.continue_attempt(first["task_id"], attempt=1, retry=True)
    (store.root / "tasks" / ("0" * 32) / "states").mkdir(parents=True)
    session = connect(store)
    rows = []
    offset = 0
    while offset is not None:
        page = response(session, "list_agent_tasks", offset=offset, limit=1)
        assert not page["truncated"] and len(page["tasks"]) <= 1
        rows.extend(page["tasks"])
        offset = page["next_offset"]
    assert [r["task_id"] for r in rows] == sorted([first["task_id"], second["task_id"]])
    assert {r["task_id"]: r["attempt"] for r in rows} == {
        first["task_id"]: 2,
        second["task_id"]: 1,
    }
    for row in rows:
        assert row["status"] == "awaiting_approval"
        assert not {"approval", "receipt", "error"}.intersection(row)
        error = call(
            session,
            "read_agent_task_result",
            task_id=row["task_id"],
            attempt=row["attempt"],
        )["result"]
        assert error["isError"] and "No result is available" in str(error)
    assert not (store.root / "experiments/demo/attempts").exists()


def test_review_grades_and_compares_retained_receipts_after_reconnect(
    tmp_path, monkeypatch
):
    store = setup(tmp_path)
    source = tmp_path / "source"
    register(store, source, "baseline", "baseline.py")
    session = connect(store)
    preview, other = (
        response(session, "describe_task_action", action_id=action)
        for action in ("baseline", "demo")
    )
    assert preview["plan_sha256"] != other["plan_sha256"]
    assert preview["cohort_sha256"] == other["cohort_sha256"]
    assert preview["checks"] == ["finite_mean", "missing_values_excluded"]
    assert preview["input_files"] == 3 and preview["input_bytes"] > 0
    assert preview["output_count"] == 1 and preview["timeout_seconds"] == 60
    assert not (store.root / "tasks").exists()
    baseline, candidate = (
        run_approved(store, session, action) for action in ("baseline", "demo")
    )
    assert baseline["status"] == "failed"
    assert candidate["status"] == "completed"
    shutil.rmtree(source)
    monkeypatch.setattr(
        experiment, "source_status", lambda *_: pytest.fail("probed original source")
    )
    session = connect(store)
    before = {p: p.stat().st_mtime_ns for p in store.root.rglob("*")}
    base = {"task_id": baseline["task_id"], "attempt": 1}
    result = response(session, "read_agent_task_result", **base)
    assert result["result"]["process_status"] == "pass"
    assert result["result"]["acceptance"]["checks"]["missing_values_excluded"] is False
    pair = dict(
        baseline_task_id=baseline["task_id"],
        baseline_attempt=1,
        candidate_task_id=candidate["task_id"],
        candidate_attempt=1,
    )
    compared = response(session, "compare_agent_tasks", **pair)
    assert compared["improved_acceptance"] and compared["accepted_runs"] == 1
    assert compared["baseline"] == result["result"]
    assert compared["candidate"]["status"] == "passed"
    assert compared["candidate"]["usage"]["status"] == "not_observed"
    assert compared["cohort_sha256"] == preview["cohort_sha256"]
    for hidden in (
        str(tmp_path),
        "private-argument",
        "inputs.json",
        "stdout.txt",
        "request-demo",
    ):
        assert hidden not in json.dumps([preview, result, compared])
    assert before == {p: p.stat().st_mtime_ns for p in store.root.rglob("*")}
    same = {**pair, "candidate_task_id": baseline["task_id"]}
    assert call(session, "compare_agent_tasks", **same)["result"]["isError"]
    observe = session.task_store.observation

    def retry_during_comparison(task_id, *, attempt):
        observed = observe(task_id, attempt=attempt)
        if task_id == candidate["task_id"]:
            store.continue_attempt(baseline["task_id"], attempt=1, retry=True)
        return observed

    monkeypatch.setattr(session.task_store, "observation", retry_during_comparison)
    error = call(session, "compare_agent_tasks", **pair)["result"]
    assert error["isError"] and "baseline attempt changed" in str(error)
    stale = call(session, "read_agent_task_result", **base)["result"]
    assert stale["isError"] and "Attempt changed" in str(stale)
    assert "read_agent_task" in str(stale)
    assert call(session, "compare_agent_tasks", **pair)["result"]["isError"]


def test_comparison_rejects_a_different_frozen_cohort(tmp_path):
    store = setup(tmp_path)
    source = tmp_path / "source"
    session = connect(store)
    candidate = run_approved(store, session, "demo")
    (source / "inputs.json").write_text('{"values":[0, 1, null]}')
    register(store, source, "other", "candidate.py")
    other = run_approved(store, session, "other")
    assert candidate["status"] == other["status"] == "completed"
    error = call(
        session,
        "compare_agent_tasks",
        baseline_task_id=candidate["task_id"],
        baseline_attempt=1,
        candidate_task_id=other["task_id"],
        candidate_attempt=1,
    )["result"]
    assert error["isError"] and "same frozen cohort" in str(error)


def test_result_pins_receipt_bytes_and_rechecks_grader_evidence(tmp_path):
    store = setup(tmp_path)
    session = connect(store)
    state = run_approved(store, session, "demo")
    root = store.root / "experiments/demo"
    receipt = root / state["receipt"]["path"]
    original = receipt.read_bytes()
    args = {"task_id": state["task_id"], "attempt": 1}
    # Reformatting preserves the internal JSON seal but changes the recorded bytes.
    receipt.write_bytes(original + b" ")
    assert call(session, "read_agent_task_result", **args)["result"]["isError"]
    receipt.write_bytes(original)
    assert (
        response(session, "read_agent_task_result", **args)["result"]["status"]
        == "passed"
    )
    (receipt.parent / "grader/stdout.txt").write_text("private diagnostic")
    error = call(session, "read_agent_task_result", **args)["result"]
    assert error["isError"] and "private diagnostic" not in str(error)


def test_action_review_rejects_a_symlink_to_an_identical_plan(tmp_path):
    store = setup(tmp_path)
    session = connect(store)
    plan = store.root / "experiments/demo/plan.json"
    external = plan.rename(tmp_path / "outside.json")
    try:
        plan.symlink_to(external)
    except OSError:
        pytest.skip("symlink creation unavailable")
    error = call(session, "describe_task_action", action_id="demo")["result"]
    assert error["isError"] and str(external) not in str(error)
