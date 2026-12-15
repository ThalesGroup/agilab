"""The campaign adapter can plan and inspect, never approve or auto-start."""

import json
from pathlib import Path
import subprocess
import sys

import pytest

from agilab.agent_runtime.campaign import Campaigns, main, prepare_demo
from agilab.agent_runtime.experiment import prepare_experiment
from agilab.agent_runtime.tasks import TaskStore
from agilab_mcp import server


def connect(store):
    session = server.ProtocolSession(task_store=TaskStore(store.root))
    session.version = "2025-11-25"

    def call(name, *, invalid=False, error=False, **arguments):
        reply = server.handle_jsonrpc(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": name, "arguments": arguments},
            },
            session=session,
        )
        if invalid:
            assert reply["error"]["code"] == -32602
            return
        result = reply["result"]
        if error:
            assert result["isError"] and str(store.root) not in str(result)
            return result["content"][0]["text"]
        assert not result.get("isError"), result
        assert json.loads(result["content"][0]["text"]) == result["structuredContent"]
        return result["structuredContent"]

    guide = call("agent_quickstart")
    names = {tool["name"] for tool in guide["mcp_tools"] if "campaign" in tool["name"]}
    assert len(names) == 5
    assert names.isdisjoint(server.ProtocolSession().tools)
    assert not guide["task_boundary"]["approval_tools_enabled"]
    for tool in session.descriptors():
        if tool["name"] in names:
            assert tool["annotations"]["readOnlyHint"] == (
                tool["name"] != "submit_agent_campaign"
            )
            assert not tool["inputSchema"]["additionalProperties"]
    return call


@pytest.fixture
def demo(tmp_path):
    store = TaskStore(tmp_path / "tasks")
    prepare_demo(store.root)
    args = dict(
        campaign_id="mean",
        action_ids=["baseline", "candidate"],
        max_trials=2,
        budget_seconds=240,
    )
    return store, args


def run_trial(store, trial):
    store.decide(
        trial["task_id"], plan_sha256=trial["plan_sha256"], attempt=1, approve=True
    )
    return store.work(trial["task_id"], attempt=1)


def test_budget_preview_identity_and_local_approval(demo):
    store, args = demo
    call = connect(store)
    assert "exceeding" in call(
        "plan_agent_campaign", **{**args, "budget_seconds": 239}, error=True
    )
    call("plan_agent_campaign", **{**args, "action_ids": ["baseline"]}, invalid=True)
    for ids in (
        ["baseline", "baseline"],
        ["baseline", "missing"],
        ["baseline", "candidate", "other"],
    ):
        call("plan_agent_campaign", **{**args, "action_ids": ids}, error=True)
    for extra in (
        {"max_trials": True},
        {"budget_seconds": 0},
        {"command": "whoami"},
        {"max_trials": 17},
    ):
        call("plan_agent_campaign", **{**args, **extra}, invalid=True)
    call("read_agent_campaign", campaign_id="bad/name", error=True)
    plan = call("plan_agent_campaign", **args)
    assert plan["reserved_command_seconds"] == 240
    call("submit_agent_campaign", **args, plan_sha256="0" * 64, error=True)
    assert not (store.root / "campaigns").exists()
    assert not (store.root / "tasks").exists()
    report = call("submit_agent_campaign", **args, plan_sha256=plan["sha256"])
    assert report["observed_command_seconds"] is None
    assert not report["complete"] and report["ranking"] == []
    assert call("submit_agent_campaign", **args, plan_sha256=plan["sha256"]) == report
    for t in report["trials"]:
        assert t["next_action"] == "local_approval"
        call("start_agent_task", task_id=t["task_id"], attempt=1, error=True)
    call("export_agent_campaign_notebook", campaign_id="mean", error=True)
    changed = {**args, "max_trials": 3}
    other = call("plan_agent_campaign", **changed)
    call("submit_agent_campaign", **changed, plan_sha256=other["sha256"], error=True)
    assert len(store.tasks()["tasks"]) == 2


def test_recover_partial_submission_and_verify_export(demo, tmp_path, monkeypatch):
    store, args = demo
    campaigns = Campaigns(store)
    plan = campaigns.plan(**args)
    original = store.submit

    def stop_after_first(action_id, *a, **kw):
        if action_id == "candidate":
            raise RuntimeError("interrupted")
        return original(action_id, *a, **kw)

    monkeypatch.setattr(store, "submit", stop_after_first)
    with pytest.raises(RuntimeError, match="interrupted"):
        campaigns.submit(**args, plan_sha256=plan["sha256"])
    call = connect(store)
    saved = call("list_agent_campaigns")["campaigns"]
    assert saved == [{"campaign_id": "mean", "plan_sha256": plan["sha256"]}]
    before = call("read_agent_campaign", campaign_id="mean")
    assert before["trials"][1]["next_action"] == "submit_agent_campaign"
    resumed = call("submit_agent_campaign", **args, plan_sha256=plan["sha256"])
    assert resumed["trials"][0] == before["trials"][0]
    baseline, candidate = resumed["trials"]
    run_trial(store, candidate)
    partial = call("read_agent_campaign", campaign_id="mean")
    assert not partial["complete"] and not partial["leaders"] and not partial["ranking"]
    failed = run_trial(store, baseline)
    report = connect(store)("read_agent_campaign", campaign_id="mean")
    assert report["complete"] and report["measured_trials"] == 2
    assert report["ranking"] == report["leaders"] == ["candidate"]
    assert [t["score"] for t in report["trials"]] == [None, 0.0]
    assert report["observed_command_seconds"] == sum(
        t["duration_seconds"] for t in report["trials"]
    )
    export = call("export_agent_campaign_notebook", campaign_id="mean")
    assert export["report_sha256"] == report["sha256"]
    assert str(store.root) not in json.dumps(export)
    assert "inputs.json" not in json.dumps(export)
    context = {}
    for cell in export["notebook"]["cells"]:
        if cell["cell_type"] == "code":
            exec("".join(cell["source"]), context)
    assert context["report"] == report
    out = tmp_path / "export"
    cli = [str(store.root), "mean", "--output", str(out)]
    # The base wheel has no UI dependencies. Verify from a clean stdlib-only process.
    source = Path(server.__file__).resolve().parents[1]
    command = (
        "import sys; sys.path.insert(0,sys.argv.pop(1)); "
        "from agilab.agent_runtime.campaign import main; raise SystemExit(main())"
    )
    subprocess.run(
        [sys.executable, "-I", "-S", "-B", "-c", command, str(source), "export", *cli],
        cwd=tmp_path,
        check=True,
    )
    assert main(["verify", *cli]) == 0
    notebook = next(out.glob("*.ipynb"))
    notebook.write_bytes(notebook.read_bytes() + b" ")
    with pytest.raises(ValueError, match="manifest"):
        main(["verify", *cli])
    receipt = store.root / "experiments/baseline" / failed["receipt"]["path"]
    receipt.write_bytes(receipt.read_bytes() + b" ")
    call("read_agent_campaign", campaign_id="mean", error=True)
    call("export_agent_campaign_notebook", campaign_id="mean", error=True)


@pytest.mark.parametrize(
    "direction,expected",
    [
        ("minimize", ["low", "tie", "high"]),
        ("maximize", ["high", "low", "tie"]),
    ],
)
def test_numeric_ranking_ties_and_rejected_scores(tmp_path, direction, expected):
    store = TaskStore(tmp_path / "store")
    metric = dict(name="objective", unit="points", direction=direction, sample_count=4)
    (tmp_path / "run.py").write_text("import sys\nopen('out','w').write(sys.argv[1])\n")
    (tmp_path / "grade.py").write_text(
        "from pathlib import Path\nimport sys, json\n"
        "score=json.loads((Path(sys.argv[1])/'out').read_text())\n"
        "print(json.dumps(dict(schema='agilab.agent_experiment_acceptance.v1',checks={'valid':True},score=score)))\n"
    )
    score = dict(
        schema="agilab.eval_score.v1",
        status="pass",
        metric="objective",
        unit="points",
        direction=direction,
        sample_count=4,
        value=2,
    )
    variants = {
        "low": {},
        "tie": {},
        "high": {"value": 3.5},
        "invalid": {"value": True},
        "wrong": {"unit": "s"},
    }
    for action, changes in variants.items():
        relative = f"experiments/{action}"
        prepare_experiment(
            source_root=tmp_path,
            output_dir=store.path(relative),
            files=["run.py", "grade.py"],
            entrypoint="run.py",
            grader="grade.py",
            arguments=[json.dumps({**score, **changes})],
            outputs=["out"],
            checks=["valid"],
            metric=metric,
        )
        store.register(action, relative)
    c = Campaigns(store)
    args = ("scored", list(variants), 5, 600)
    report = c.submit(*args, c.plan(*args)["sha256"])
    for t in report["trials"]:
        run_trial(store, t)
    final = c.read("scored")
    assert final["ranking"] == expected
    assert final["leaders"] == (["low", "tie"] if direction == "minimize" else ["high"])
    assert [t["status"] for t in final["trials"][-2:]] == ["failed", "failed"]


def test_new_attempt_is_outside_the_campaign_and_never_automatically_started(demo):
    store, args = demo
    c = Campaigns(store)
    digest = c.plan(**args)["sha256"]
    report = c.submit(**args, plan_sha256=digest)
    first, second = report["trials"]
    for trial in (first, second):
        store.cancel(trial["task_id"], attempt=1)
    store.continue_attempt(first["task_id"], attempt=1, retry=True)
    recovered = c.submit(**args, plan_sha256=digest)
    assert recovered["complete"] and not recovered["leaders"]
    assert recovered["observed_command_seconds"] is None
    assert [t["status"] for t in recovered["trials"]] == ["superseded", "cancelled"]
    assert store.status(first["task_id"])["status"] == "awaiting_approval"
