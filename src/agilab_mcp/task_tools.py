"""Opt-in selected-action tools. Approval authority stays outside MCP."""

from agilab.agent_runtime.campaign import (
    MAX_SECONDS,
    MAX_TRIALS,
    CampaignError,
    Campaigns,
)
from agilab.agent_runtime.experiment_comparison import compare_observations
from agilab.agent_runtime.tasks import TaskStateError, TaskStore, summary


BOUNDARY = {
    "mode": "registered-experiments",
    "execution_tools_enabled": True,
    "arbitrary_shell_enabled": False,
    "approval_tools_enabled": False,
    "authority": "Local operator registers experiments and approves the exact plan and attempt via CLI/API",
    "scope": "Trusted Python executes with operator permissions; no sandbox or restriction on code side effects",
    "recovery": "Status is read-only; reconcile, resume and fresh approved retries are local operator actions",
}


def _review(operation, *args, **kwargs):
    """Keep local paths and raw evidence failures out of review responses."""
    try:
        return operation(*args, **kwargs)
    except CampaignError:
        raise
    except TaskStateError as exc:
        raise ValueError(
            f"{exc} Use read_agent_task to refresh the status and attempt."
        ) from exc
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise ValueError(
            "Cannot verify the requested record. Check the registered id, current "
            "attempt and retained evidence with the local operator."
        ) from exc


class TaskTools:
    def __init__(self, store: TaskStore):
        self.store = store
        self.campaigns = Campaigns(store)
        self.tools = {
            "plan_agent_campaign": self.plan_campaign,
            "submit_agent_campaign": self.submit_campaign,
            "list_agent_campaigns": self.list_campaigns,
            "read_agent_campaign": self.read_campaign,
            "export_agent_campaign_notebook": self.export_notebook,
            "list_task_actions": self.list_actions,
            "describe_task_action": self.describe_action,
            "list_agent_tasks": self.list_tasks,
            "read_agent_task_result": self.result,
            "compare_agent_tasks": self.compare,
            "submit_agent_task": self.submit,
            "read_agent_task": self.status,
            "start_agent_task": self.start,
            "cancel_agent_task": self.cancel,
        }

    def plan_campaign(self, campaign_id, action_ids, max_trials, budget_seconds):
        return _review(
            self.campaigns.plan, campaign_id, action_ids, max_trials, budget_seconds
        )

    def submit_campaign(
        self, campaign_id, action_ids, max_trials, budget_seconds, plan_sha256
    ):
        return _review(
            self.campaigns.submit,
            campaign_id,
            action_ids,
            max_trials,
            budget_seconds,
            plan_sha256,
        )

    def list_campaigns(self, *, offset=0, limit=20):
        return _review(self.campaigns.list, offset=offset, limit=limit)

    def read_campaign(self, campaign_id):
        return _review(self.campaigns.read, campaign_id)

    def export_notebook(self, campaign_id):
        return _review(self.campaigns.notebook, campaign_id)

    def list_actions(self, *, offset: int = 0, limit: int = 20):
        return self.store.actions(offset=offset, limit=limit)

    def describe_action(self, action_id: str):
        return _review(self.store.describe_action, action_id)

    def list_tasks(self, *, offset: int = 0, limit: int = 20):
        return _review(self.store.tasks, offset=offset, limit=limit)

    def result(self, task_id: str, attempt: int):
        observed = _review(self.store.observation, task_id, attempt=attempt)
        return {
            "schema": "agilab.agent_task_result.v1",
            "task_id": task_id,
            "attempt": attempt,
            "plan_sha256": observed.plan_sha256,
            "cohort_sha256": observed.cohort_sha256,
            "result": observed.row,
        }

    def compare(
        self,
        baseline_task_id: str,
        baseline_attempt: int,
        candidate_task_id: str,
        candidate_attempt: int,
    ):
        baseline = _review(
            self.store.observation, baseline_task_id, attempt=baseline_attempt
        )
        candidate = _review(
            self.store.observation, candidate_task_id, attempt=candidate_attempt
        )
        # A local operator may have retried the baseline while we verified the candidate.
        if _review(self.store.status, baseline_task_id)["attempt"] != baseline_attempt:
            raise ValueError("The baseline attempt changed. Refresh list_agent_tasks.")
        return compare_observations(baseline, candidate)

    def submit(self, action_id: str, idempotency_key: str):
        return summary(self.store.submit(action_id, idempotency_key))

    def status(self, task_id: str):
        return summary(self.store.status(task_id))

    def start(self, task_id: str, attempt: int):
        return summary(self.store.start(task_id, attempt=attempt))

    def cancel(self, task_id: str, attempt: int):
        return summary(self.store.cancel(task_id, attempt=attempt))


def descriptors():
    identifier = {"type": "string", "minLength": 1, "maxLength": 80}
    digest = {"type": "string", "minLength": 64, "maxLength": 64}
    attempt = {"type": "integer", "minimum": 1, "maximum": 32}
    current = {"task_id": identifier, "attempt": attempt}
    pair = {
        "baseline_task_id": identifier,
        "baseline_attempt": attempt,
        "candidate_task_id": identifier,
        "candidate_attempt": attempt,
    }
    page = {
        "offset": {"type": "integer", "minimum": 0, "maximum": 100000},
        "limit": {"type": "integer", "minimum": 1, "maximum": 100},
    }
    campaign = {"campaign_id": identifier}
    limits = {
        "max_trials": {"type": "integer", "minimum": 2, "maximum": MAX_TRIALS},
        "budget_seconds": {"type": "integer", "minimum": 1, "maximum": MAX_SECONDS},
    }
    preview = {
        **campaign,
        **limits,
        "action_ids": {
            "type": "array",
            "maxItems": MAX_TRIALS,
            "minItems": 2,
            "items": identifier,
        },
    }
    submission = {**preview, "plan_sha256": digest}
    definitions = [
        (
            "plan_agent_campaign",
            "Preview distinct, scored registered actions. Reserve both per-command timeouts for one attempt of each action.",
            preview,
            list(preview),
            True,
        ),
        (
            "submit_agent_campaign",
            "Persist the previewed plan and submit its tasks for individual local approval. Repeat the same request to finish interrupted submission.",
            submission,
            list(submission),
            False,
        ),
        (
            "list_agent_campaigns",
            "Recover campaign ids and plan digests after reconnecting.",
            page,
            [],
            True,
        ),
        (
            "read_agent_campaign",
            "Verify observed results, remaining actions, measured time and the final ranking of accepted trials.",
            campaign,
            list(campaign),
            True,
        ),
        (
            "export_agent_campaign_notebook",
            "Return a self-contained, editable analysis notebook for a complete campaign without writing files.",
            campaign,
            list(campaign),
            True,
        ),
        (
            "list_task_actions",
            "List operator-registered experiment ids and plan digests.",
            page,
            [],
            True,
        ),
        (
            "describe_task_action",
            "Inspect frozen input size, output count, grader checks, cohort and per-command timeout before submission.",
            {"action_id": identifier},
            ["action_id"],
            True,
        ),
        (
            "list_agent_tasks",
            "Recover task ids and observed attempts in task id order. Follow next_offset until null.",
            page,
            [],
            True,
        ),
        (
            "submit_agent_task",
            "Persist a selected task awaiting local approval. Reuse the same request key after transport failure.",
            {"action_id": identifier, "idempotency_key": identifier},
            ["action_id", "idempotency_key"],
            False,
        ),
        (
            "read_agent_task",
            "Read compact durable task state without execution or reconciliation.",
            {"task_id": identifier},
            ["task_id"],
            True,
        ),
        (
            "read_agent_task_result",
            "Verify a completed or failed attempt. Inspect separate process and grader outcomes, checks and elapsed command time.",
            current,
            list(current),
            True,
        ),
        (
            "compare_agent_tasks",
            "Verify and compare two completed or failed attempts on the same frozen cohort and interpreter.",
            pair,
            list(pair),
            True,
        ),
        (
            "start_agent_task",
            "Start an already locally approved attempt in an owned background worker and poll read_agent_task.",
            current,
            list(current),
            False,
        ),
        (
            "cancel_agent_task",
            "Persist cancellation for this attempt. The owned worker cooperatively stops its command.",
            current,
            list(current),
            False,
        ),
    ]
    task_schema = {
        "type": "object",
        "required": ["schema", "task_id", "status", "attempt", "revision"],
        "properties": {
            "schema": {"type": "string"},
            "task_id": identifier,
            "status": {
                "type": "string",
                "enum": [
                    "awaiting_approval",
                    "queued",
                    "running",
                    "interrupted",
                    "completed",
                    "failed",
                    "cancelled",
                    "denied",
                ],
            },
            "attempt": {"type": "integer", "minimum": 1},
            "revision": {"type": "integer", "minimum": 0},
        },
    }

    def output(**properties):
        fields = {"schema": {"type": "string"}, **properties}
        return {"type": "object", "required": list(fields), "properties": fields}

    def listing(key, item):
        return output(
            **{key: {"type": "array", "maxItems": 100, "items": item}},
            next_offset={"type": ["integer", "null"]},
            truncated={"type": "boolean"},
        )

    action = {"action_id": identifier, "plan_sha256": digest}
    task = {
        **action,
        **current,
        "status": task_schema["properties"]["status"],
        "revision": {"type": "integer", "minimum": 0},
        "updated_at": {"type": "string", "maxLength": 64},
        "cancel_requested": {"type": "boolean"},
    }
    observation = {
        "type": "object",
        "required": [
            "receipt_sha256",
            "status",
            "process_status",
            "acceptance",
            "duration_seconds",
        ],
        "properties": {
            "receipt_sha256": digest,
            "status": {"type": "string", "enum": ["passed", "failed"]},
            "process_status": {"type": "string"},
            "acceptance": {
                "type": "object",
                "required": ["status", "checks"],
                "properties": {
                    "status": {
                        "type": "string",
                        "enum": ["passed", "failed", "insufficient_evidence"],
                    },
                    "checks": {
                        "type": "object",
                        "additionalProperties": {"type": ["boolean", "null"]},
                    },
                },
            },
        },
    }
    shared = {
        **campaign,
        **limits,
        "sha256": digest,
        "cohort_sha256": digest,
        "reserved_command_seconds": {"type": "integer"},
        "metric": {
            "type": "object",
            "required": ["name", "unit", "direction", "sample_count"],
        },
    }
    trials = {
        "type": "array",
        "maxItems": MAX_TRIALS,
        "items": {
            "type": "object",
            "required": ["action_id", "plan_sha256", "timeout_seconds"],
        },
    }
    ranked = {"type": "array", "maxItems": MAX_TRIALS, "items": identifier}
    trial_status = {
        **trials["items"],
        "required": [
            *trials["items"]["required"],
            "status",
            "attempt",
            "task_id",
            "next_action",
            "score",
            "duration_seconds",
            "receipt_sha256",
        ],
        "properties": {
            **action,
            **current,
            "status": {"type": "string"},
            "next_action": {"type": ["string", "null"]},
            "score": {"type": ["number", "null"]},
            "duration_seconds": {"type": ["number", "null"]},
            "receipt_sha256": {"type": ["string", "null"]},
        },
    }
    report = output(
        **shared,
        plan_sha256=digest,
        trials={**trials, "items": trial_status},
        complete={"type": "boolean"},
        ranking=ranked,
        leaders=ranked,
        measured_trials={"type": "integer"},
        observed_command_seconds={"type": ["number", "null"]},
    )
    outputs = {
        "plan_agent_campaign": output(**shared, actions=trials),
        "submit_agent_campaign": report,
        "read_agent_campaign": report,
        "list_agent_campaigns": listing(
            "campaigns",
            {
                "type": "object",
                "required": ["campaign_id", "plan_sha256"],
                "properties": {**campaign, "plan_sha256": digest},
            },
        ),
        "export_agent_campaign_notebook": output(
            **campaign,
            sha256=digest,
            report_sha256=digest,
            notebook_sha256=digest,
            notebook={"type": "object", "required": ["nbformat", "metadata", "cells"]},
        ),
        "list_task_actions": listing(
            "actions",
            {"type": "object", "properties": action, "required": list(action)},
        ),
        "list_agent_tasks": listing(
            "tasks",
            {
                "type": "object",
                "properties": task,
                "required": list(task),
                "additionalProperties": False,
            },
        ),
        "describe_task_action": output(
            **action,
            cohort_sha256=digest,
            input_files={"type": "integer"},
            input_bytes={"type": "integer"},
            output_count={"type": "integer"},
            timeout_seconds={"type": "integer"},
            checks={"type": "array", "maxItems": 100, "items": identifier},
        ),
        "read_agent_task_result": output(
            **current,
            plan_sha256=digest,
            cohort_sha256=digest,
            result=observation,
        ),
        "compare_agent_tasks": output(
            cohort_sha256=digest,
            baseline=observation,
            candidate=observation,
            improved_acceptance={"type": "boolean"},
            claim_scope={"type": "string"},
            sha256=digest,
        ),
    }
    result = []
    for name, description, properties, required, read_only in definitions:
        result.append(
            {
                "name": name,
                "description": description,
                "inputSchema": {
                    "type": "object",
                    "properties": properties,
                    "required": required,
                    "additionalProperties": False,
                },
                "outputSchema": outputs.get(name, task_schema),
                "annotations": {
                    "readOnlyHint": read_only,
                    "destructiveHint": not read_only,
                    "idempotentHint": True,
                    "openWorldHint": name == "start_agent_task",
                },
            }
        )
    return result
