"""Bounded sets of registered tasks with verified, independently graded rankings."""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

from agilab.agent_runtime.experiment import (
    check_seal,
    confined,
    file_record,
    read_json,
    seal,
)
from agilab.agent_runtime.tasks import TaskStore, _page, identifier, task_id_for
from agilab.evidence.evidence_contract import sha256_payload
from agilab.evidence.skill_evaluation import persist_evaluation

PLAN = "agilab.agent_campaign.v1"
REPORT = "agilab.agent_campaign_report.v1"
MAX_TRIALS = 16
MAX_SECONDS = 2 * 3600 * MAX_TRIALS
PRODUCER = "agilab.agent_runtime.campaign"


def _key(plan, trial):
    return sha256_payload({"campaign": plan["sha256"], "action": trial["action_id"]})


class CampaignError(ValueError):
    """Actionable campaign errors with no local paths or untrusted evidence."""


class Campaigns:
    """Only submission mutates the store. Approval and execution stay per task."""

    def __init__(self, store: TaskStore):
        self.store = store

    def _path(self, campaign_id):
        return self.store.path(f"campaigns/{identifier(campaign_id)}.json")

    def plan(
        self,
        campaign_id: str,
        action_ids: list[str],
        max_trials: int,
        budget_seconds: int,
    ):
        """Reserve both command timeouts for one attempt of each selected action."""
        identifier(campaign_id)
        if (
            type(max_trials) is not int
            or not 2 <= max_trials <= MAX_TRIALS
            or type(budget_seconds) is not int
            or not 1 <= budget_seconds <= MAX_SECONDS
            or not isinstance(action_ids, list)
            or not 2 <= len(action_ids) <= max_trials
            or len({identifier(name) for name in action_ids}) != len(action_ids)
        ):
            raise CampaignError(
                "Choose distinct action ids within the trial and time limits."
            )
        actions = [self.store.describe_action(name) for name in action_ids]
        first = actions[0]
        if not first.get("metric") or any(
            a["cohort_sha256"] != first["cohort_sha256"] for a in actions
        ):
            raise CampaignError(
                "Select scored actions with the same frozen cohort and metric."
            )
        if len({a["plan_sha256"] for a in actions}) != len(actions):
            raise CampaignError("Two action ids refer to the same plan.")
        reserved = 2 * sum(a["timeout_seconds"] for a in actions)
        if reserved > budget_seconds:
            raise CampaignError(
                f"These trials reserve {reserved} command seconds, exceeding the budget."
            )
        return seal(
            {
                "schema": PLAN,
                "producer": PRODUCER,
                "campaign_id": campaign_id,
                "max_trials": max_trials,
                "budget_seconds": budget_seconds,
                "reserved_command_seconds": reserved,
                "cohort_sha256": first["cohort_sha256"],
                "metric": first["metric"],
                "actions": [
                    {
                        key: a[key]
                        for key in ("action_id", "plan_sha256", "timeout_seconds")
                    }
                    for a in actions
                ],
            }
        )

    def _load(self, campaign_id):
        plan = read_json(self._path(campaign_id))
        check_seal(plan, PLAN)
        if plan["campaign_id"] != campaign_id:
            raise ValueError("Campaign identity mismatch")
        return plan

    def list(self, *, offset=0, limit=20):
        paths, page = _page(self.store.path("campaigns"), "*.json", offset, limit)
        campaigns = []
        for path in paths:
            plan = self._load(path.stem)
            campaigns.append({"campaign_id": path.stem, "plan_sha256": plan["sha256"]})
        return {
            "schema": "agilab.agent_campaign_list.v1",
            "campaigns": campaigns,
            **page,
        }

    def submit(
        self,
        campaign_id: str,
        action_ids: list[str],
        max_trials: int,
        budget_seconds: int,
        plan_sha256: str,
    ):
        plan = self.plan(campaign_id, action_ids, max_trials, budget_seconds)
        if plan_sha256 != plan["sha256"]:
            raise CampaignError("Preview the exact campaign again before submitting.")
        with self.store.locked():
            path = self._path(campaign_id)
            if path.exists():
                if self._load(campaign_id) != plan:
                    raise CampaignError("Campaign id already bound to another plan.")
            else:
                persist_evaluation(self.store.root, path, plan)
        # Persist intent first. A repeated request fills gaps after a disconnect.
        for trial in plan["actions"]:
            self.store.submit(
                trial["action_id"],
                _key(plan, trial),
                expected_plan_sha256=trial["plan_sha256"],
            )
        return self.read(campaign_id)

    def read(self, campaign_id: str):
        plan = self._load(campaign_id)
        action_ids = [t["action_id"] for t in plan["actions"]]
        if (
            self.plan(
                campaign_id, action_ids, plan["max_trials"], plan["budget_seconds"]
            )
            != plan
        ):
            raise ValueError("Registered campaign inputs changed")
        trials, runtimes, published = [], set(), {}
        for trial in plan["actions"]:
            task_id = task_id_for(_key(plan, trial))
            state = self.store._load(task_id, allow_unpublished=True)
            row = {
                **trial,
                "task_id": task_id,
                "attempt": 1,
                "score": None,
                "duration_seconds": None,
                "receipt_sha256": None,
                "status": "pending_submission",
                "next_action": "submit_agent_campaign",
            }
            trials.append(row)
            if state is None:
                continue
            if (
                state["action_id"] != trial["action_id"]
                or state["plan_sha256"] != trial["plan_sha256"]
            ):
                raise ValueError("Task does not belong to this campaign")
            published[task_id] = state["sha256"]
            # The budget covers only the first attempt. Never silently adopt a later retry.
            status = state["status"] if state["attempt"] == 1 else "superseded"
            row.update(
                status=status,
                next_action={
                    "awaiting_approval": "local_approval",
                    "queued": "start_agent_task",
                    "running": "read_agent_task",
                    "interrupted": "local_reconciliation",
                    "failed": None,
                    "completed": None,
                    "cancelled": None,
                    "denied": None,
                    "superseded": None,
                }[status],
            )
            if status not in {"completed", "failed"}:
                continue
            observation = self.store.observation(task_id, attempt=1)
            runtimes.add(observation.runtime_sha256)
            if len(runtimes) != 1 or observation.cohort_sha256 != plan["cohort_sha256"]:
                raise CampaignError(
                    "Campaign observations must share one cohort and interpreter."
                )
            result = observation.row
            elapsed = result["duration_seconds"]
            if not math.isfinite(elapsed) or elapsed < 0:
                raise ValueError("Invalid measured time")
            row.update(
                receipt_sha256=result["receipt_sha256"], duration_seconds=elapsed
            )
            if result["status"] == "passed":
                row["score"] = result["acceptance"]["score"]["value"]
        if any(
            self.store.status(key)["sha256"] != digest
            for key, digest in published.items()
        ):
            raise CampaignError(
                "Campaign changed during verification. Read the campaign again."
            )
        complete = all(t["next_action"] is None for t in trials)
        accepted = [t for t in trials if t["score"] is not None]
        accepted.sort(
            key=lambda t: t["score"], reverse=plan["metric"]["direction"] == "maximize"
        )
        measured = [
            t["duration_seconds"] for t in trials if t["duration_seconds"] is not None
        ]
        return seal(
            {
                "schema": REPORT,
                "producer": PRODUCER,
                "campaign_id": campaign_id,
                "plan_sha256": plan["sha256"],
                "cohort_sha256": plan["cohort_sha256"],
                "runtime_sha256": next(iter(runtimes), None),
                "metric": plan["metric"],
                "max_trials": plan["max_trials"],
                "budget_seconds": plan["budget_seconds"],
                "reserved_command_seconds": plan["reserved_command_seconds"],
                "observed_command_seconds": sum(measured) if measured else None,
                "measured_trials": len(measured),
                "complete": complete,
                "trials": trials,
                "ranking": [t["action_id"] for t in accepted] if complete else [],
                "leaders": [
                    t["action_id"]
                    for t in accepted
                    if t["score"] == accepted[0]["score"]
                ]
                if complete
                else [],
                "claim_scope": "Verified first attempts on the declared cohort. Times cover commands with receipts only.",
            }
        )

    def notebook(self, campaign_id: str):
        """Return a self-contained Python notebook without sharing raw artifacts."""
        from agilab.notebooks.notebook_cells import code_cell, markdown_cell

        report = self.read(campaign_id)
        if not report["complete"]:
            raise CampaignError("Wait for a complete campaign before exporting.")
        payload = json.dumps(report, sort_keys=True, allow_nan=False)
        cells = [
            markdown_cell(
                "# AGILAB experiment campaign\n\n"
                "Inspect verified observations and edit the analysis below. "
                "The embedded data identifies this snapshot. Recheck the retained evidence with the local verifier.",
                cell_id="campaign-introduction",
            ),
            code_cell(
                "import json, hashlib\n"
                f"report = json.loads({payload!r})\n"
                "data = {k: v for k, v in report.items() if k != 'sha256'}\n"
                "raw = json.dumps(data, sort_keys=True, separators=(',', ':')).encode()\n"
                "if hashlib.sha256(raw).hexdigest() != report['sha256']:\n"
                "    raise ValueError('The embedded campaign report has changed')\n"
                "print(report['campaign_id'], report['metric'])\n"
                "print(report['claim_scope'])\n",
                cell_id="campaign-evidence",
            ),
            code_cell(
                "trials = report['trials']\n"
                "accepted = [t for t in trials if t['score'] is not None]\n"
                "maximize = report['metric']['direction'] == 'maximize'\n"
                "ranked = sorted(accepted, key=lambda t: t['score'], reverse=maximize)\n"
                "assert [t['action_id'] for t in ranked] == report['ranking']\n"
                "for trial in trials:\n"
                "    print(trial['action_id'], trial['status'], trial['score'], trial['duration_seconds'])\n"
                "print('Leaders', report['leaders'])\n"
                "print('Observed command seconds', report['observed_command_seconds'])\n",
                cell_id="campaign-ranking",
            ),
            code_cell(
                "# Adjust this time limit to explore the quality and runtime trade-off.\n"
                "limit_seconds = None\n"
                "eligible = [t for t in ranked if limit_seconds is None or t['duration_seconds'] <= limit_seconds]\n"
                "[(t['action_id'], t['score'], t['duration_seconds']) for t in eligible]\n",
                cell_id="campaign-analysis",
            ),
        ]
        notebook = {
            "nbformat": 4,
            "nbformat_minor": 5,
            "cells": cells,
            "metadata": {
                "kernelspec": {
                    "display_name": "Python 3",
                    "language": "python",
                    "name": "python3",
                }
            },
        }
        return seal(
            {
                "schema": "agilab.agent_campaign_notebook.v1",
                "producer": PRODUCER,
                "campaign_id": campaign_id,
                "report_sha256": report["sha256"],
                "notebook_sha256": sha256_payload(notebook),
                "notebook": notebook,
            }
        )

    def export(self, campaign_id: str, output: Path, *, verify: bool):
        bundle = self.notebook(campaign_id)
        notebook = bundle.pop("notebook")
        stem = f"agilab-campaign-{campaign_id}"
        name, manifest = f"{stem}.ipynb", f"{stem}-manifest.json"
        if output.is_symlink():
            raise ValueError("The export directory cannot be a symbolic link")
        if verify:
            record = file_record(output, name)
            if read_json(confined(output, name), expected_file=record) != notebook:
                raise ValueError("Notebook does not match the verified campaign")
        else:
            record = persist_evaluation(output, name, notebook)
        evidence = seal(
            {
                "schema": "agilab.agent_campaign_export.v1",
                "producer": PRODUCER,
                "campaign_id": campaign_id,
                "report_sha256": bundle["report_sha256"],
                "bundle_sha256": bundle["sha256"],
                "file": record,
            }
        )
        if verify:
            if read_json(confined(output, manifest)) != evidence:
                raise ValueError("Notebook manifest or exported bytes changed")
        else:
            persist_evaluation(output, manifest, evidence)
        return evidence


def prepare_demo(root: Path):
    """Prepare a fresh local example without approving or executing either task."""
    from agilab.agent_runtime.experiment_demo import prepare_variant

    store = TaskStore(root)
    store.root.mkdir(parents=True, exist_ok=False)
    actions = ["baseline", "candidate"]
    for variant in actions:
        relative = f"experiments/{variant}"
        prepare_variant(
            store.path(relative),
            variant,
            metric={
                "name": "absolute_error",
                "unit": "value",
                "direction": "minimize",
                "sample_count": 1,
            },
        )
        store.register(variant, relative)
    return Campaigns(store).plan("mean", actions, 2, 240)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("prepare-demo", "read", "export", "verify"):
        command = commands.add_parser(name)
        command.add_argument("root", type=Path)
        if name != "prepare-demo":
            command.add_argument("campaign_id")
        if name in {"export", "verify"}:
            command.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command == "prepare-demo":
        result = prepare_demo(args.root)
    else:
        campaigns = Campaigns(TaskStore(args.root))
        if args.command == "read":
            result = campaigns.read(args.campaign_id)
        else:
            result = campaigns.export(
                args.campaign_id, args.output, verify=args.command == "verify"
            )
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
