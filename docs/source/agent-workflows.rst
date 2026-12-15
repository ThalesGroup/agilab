Agent Workflows
===============

This page is for developers and contributors working inside the AGILAB
repository. It is not the newcomer path.

If you are new to AGILAB, stay on :doc:`quick-start` first. Use this page only
when you intentionally want a CLI coding-agent workflow against the repository
itself.

What "repo-ready" means
-----------------------

The repository already ships the configuration, wrappers, and conventions
needed to work with these executable agent paths against the same repo contract:

- Codex
- Claude
- Aider
- OpenCode
- Mistral Vibe
- Tokki

That does not mean the six tools behave identically. It means the repo now
contains a prepared entry path for each of them instead of relying on ad hoc
local setup.

Continue can consume the same public catalog through ``AGENT_SKILLS.md`` and
``llms.txt``, but AGILAB does not ship a Continue wrapper or project config yet.
Agents and external tools can also consume ``agilab-capabilities.json`` from
the repository root when they need a machine-readable inventory of shipped
commands, pages, apps, packages, schemas, and catalog files. The paired
``agilab-capabilities.schema.json`` file defines the manifest shape, and
``python3 tools/agilab_capabilities_lint.py --check`` validates the schema
contract plus cross-object discovery rules. The semantic rule metadata is
declared in ``agilab-capability-rules.yml`` so categories, severities, and
rationales are inspectable by humans and agents.
The generated ``agenticweb.md`` file is the compact agentic-web front door for
external discovery. It is generated from the capability manifest with
``python3 tools/agenticweb_manifest.py --apply`` and checked with
``python3 tools/agenticweb_manifest.py --check``.

Root agent instructions are checked as their own contract::

   python3 tools/agent_instruction_contract.py --check

The output uses schema ``agilab.agent_instruction_contract.v1`` and verifies
that ``AGENTS.md``, ``AGENT_CONVENTIONS.md``, ``AGENT_LEARNINGS.md``,
``tools/agent_workflows.md``, this public page, ``agilab-capabilities.json``,
and ``agenticweb.md`` still describe the same executable agent-facing contract.
The report also includes a deterministic file evidence snapshot with line
counts, heading counts, required marker coverage, and SHA-256 hashes for the
checked runbook files. This guards the runbook and discovery layer only; it does
not execute agents, generate instructions with an LLM, or replace skill quality,
security, or
capability-manifest checks.

Agent commit provenance is checked separately::

   python3 tools/agent_commit_provenance_guard.py --check-config
   python3 tools/agent_commit_provenance_guard.py --inventory-github --repo ThalesGroup/agilab --json

The output uses schema ``agilab.agent_commit_provenance.v1``. On
agent-prefixed branches such as ``codex/*``, ``codex-*``, ``claude/*``,
``aider/*``, ``opencode/*``, and ``agent/*``, the guard rejects human Git
author or committer display names and requires explicit agent or bot names.
Those names may use the confirmed operator's verified email and matching
signing key. Do not invent a bot noreply address: it may belong to another
GitHub account. The offline guard checks attribution conventions; verify email
ownership and new commit signatures separately on GitHub. The config check
reads effective identities, including author/committer config and environment
overrides.
The repo hooks run the config check before commits and the pushed-commit check
before pushes, so agent-authored PRs cannot silently appear as human-authored
work.

.. figure:: diagrams/agent_commit_provenance_guard.svg
   :alt: Diagram of the AGILAB agent commit provenance guard

   Agent-prefixed branches preserve explicit agent display names while the
   confirmed operator owns the signing account.

PR Agent Metadata records the confirmed operator/approver separately from the
agent and its technical settings. In Jean-Pierre MORARD's confirmed sessions,
the operator is ``jpmorard``; verify the publishing GitHub actor. Other operators
must supply their own identity. For unavailable model/runtime details, write
``not exposed by the runtime``. A person's name does not fill those fields.

Shared repo contract
--------------------

Before a non-trivial change, start with::

   uv --preview-features extra-build-dependencies run python tools/impact_validate.py --staged

For fast local feedback before a larger parity profile, use the repo-owned
genetic regression selector::

   ./dev regress

This runs ``tools/ga_regression_selector.py --staged --run``. It optimizes a
small pytest subset from the changed files and available JUnit timings. Treat it
as an accelerator for the first local loop, not as a replacement for the
required gates reported by ``impact_validate.py``.

Then follow the repo rules in:

- ``AGENT_CONVENTIONS.md`` for the short local-agent contract
- ``AGENT_LEARNINGS.md`` for reusable corrections after user, reviewer, or
  validation feedback
- ``AGENTS.md`` for the full AGILAB runbook and validation rules

When coding through a terminal agent, AGILAB can be used with a local agent
wrapper such as Tokki when it is available. Keep the AGILAB-facing contract at
the wrapper boundary: request bounded context, keep terminal evidence concise,
and do not document wrapper-specific behavior. The AGILAB validation source of
truth remains ``tools/impact_validate.py``, ``./dev``, and the workflow-parity
profiles.
For ad-hoc terminal checks inside an already routed local wrapper session, use
``tokki run -- <command>`` when it can execute the command faithfully.

The main contributor rule is simple: run the narrowest local proof first, then
reproduce the real AGILAB path before broader validation. Close-out summaries
should stay compact when everything is green: write ``Validation passed.`` and
reserve command-by-command detail for failures, skipped checks, release or audit
evidence, PR proof, or explicit reviewer requests.

Use ``AGENT_LEARNINGS.md`` sparingly: add one concrete rule only when the
correction is reusable and not already covered by the runbooks. Do not use it
as a session transcript, brainstorming log, or replacement for code and tests.

Skill catalog and security checks are local-first. Use ``./dev skills`` or the
``skills`` workflow-parity profile; AGILAB no longer relies on a dedicated
GitHub Actions workflow for this agent-skill scan.

Shared skills are canonical under ``.claude/skills`` and mirrored into
``.codex/skills``. Tokki reads the canonical tree directly
(``tokki skills list --skills-dir .claude/skills``), so no third repo mirror
exists; ``python3 tools/sync_agent_skills.py --check`` verifies tree drift and
Tokki skill visibility as a read-only, model-free validation route.

Context routing
---------------

When the task is ambiguous, route the prompt and changed files through the
local context router before loading a large skill set::

   python3 tools/agent_context_router.py \
     --files docs/source/agent-workflows.rst src/agilab/agent_run.py \
     --prompt "update agent evidence docs" \
     --json

The output uses schema ``agilab.agent_context_recommendation.v1``. It lists the
baseline runbooks, matched rules, and recommended repo-managed skills from
``agent-context-rules.json``. This is a contract proof for context selection
only: it does not execute agents, run tests, or replace
``tools/impact_validate.py``.

For a scoped AGILAB context pack that starts from the current project and framework files,
pass ``--profile agilab``::

   python3 tools/agent_context_router.py \
     --profile agilab \
     --files docs/source/agent-workflows.rst src/agilab/agent_run.py \
     --prompt "update agent evidence docs" \
     --json

For a smaller local wrapper that expects the bounded token-saving profile,
pass ``--profile tokki``::

   python3 tools/agent_context_router.py \
     --profile tokki \
     --files src/agilab/pages/4_ANALYSIS.py src/agilab/notebooks/notebook_export_support.py \
     --prompt "fix notebook sync in the analysis page" \
     --json

The ``context_profile`` block returns bounded baseline files, matched context
packs, estimated token budget, and follow-up validation commands. The profile
narrows context selection only; AGILAB validation remains anchored in
``tools/impact_validate.py``, ``./dev``, and workflow-parity profiles.

Validate the rules with::

   python3 tools/agent_context_router.py --check

Demo an agentic workflow
------------------------

For a live demo, run the provider-neutral helper from the repository root::

   tools/demo_agentic_agilab_workflow.sh --agent codex

The demo is local-first. It does not need to call a hosted LLM to prove the
workflow. It shows an agentic coding use case where an agent captures the repo
scope, routes the task through AGILAB's context router, computes the
impact-validation plan, records the validation as an ``agilab.agent_run.v1``
evidence manifest, then renders handoff, next-action, validation, and context
cards that another agent can consume.

Use a custom prompt or another agent label when presenting another path::

   tools/demo_agentic_agilab_workflow.sh \
      --agent claude \
      --prompt "review the current app changes and route the proof"

Generated evidence is written under
``artifacts/demo_media/agentic-workflow/evidence/``, which is ignored by Git.
The command uses staged, unstaged, and untracked working-tree changes when
there are local changes; if the tree is clean, it falls back to the diff
against ``origin/main`` for impact validation and uses the agent workflow docs
as the context-routing example.

Agent run evidence
------------------

Use ``agilab agent-run`` when a coding-agent action should leave AGILAB
evidence instead of only a tool-specific log::

   agilab agent-run --agent codex --permission-level standard --label "Review current diff" --tag review --metadata branch=main -- codex review

The command writes a redacted ``agilab.agent_run.v1`` manifest, local
``stdout.txt`` / ``stderr.txt`` artifacts, and an append-only
``agilab.agent_trace.v1`` event log under
``~/log/agents/<agent>/<run-id>/``. Environment override values passed with
``--env KEY=VALUE`` are redacted from the manifest. Command arguments are
redacted by default and represented by an argv hash; pass
``--include-command-args`` only when the prompt/arguments are safe to store.
The stdout/stderr files stay local artifacts so tool output is not embedded in
public JSON by default. Those output artifacts redact obvious secret
assignments, supported secret refs, and common standalone API-token patterns by
default. Pass ``--include-raw-output`` only for safe local diagnostics.

Use ``--tag`` and ``--metadata KEY=VALUE`` for structured, non-secret context
that other tools can query later. Read previous run evidence from the CLI::

   agilab agent-run list --agent codex --json
   agilab agent-run list --tag review --metadata branch=main --protocol-adapter mcp --capability evidence-review --json
   agilab agent-run handoff ~/log/agents/codex/<run-id>
   agilab agent-run next ~/log/agents/codex/<run-id> --json
   agilab agent-run context --tag review --metadata branch=main --limit 5 --json
   agilab agent-run lineage <run-id> --json
   agilab agent-run compare ~/log/agents/codex/<failed-run> ~/log/agents/codex/<follow-up-run> --json
   agilab agent-run validate ~/log/agents/codex/<run-id> --json

or from Python::

   from agilab.agent_run import list_agent_runs

   runs = list_agent_runs(agent="codex", limit=5)

Agent evidence contract
-----------------------

AGILAB keeps the agent evidence layer deliberately small and provider-neutral:

- ``agent_run_manifest.json`` records command identity, redacted arguments,
  environment metadata, metadata-only protocol labels, provider/model
  capability metadata when configured, and pointers to local artifacts.
- ``agent_trace_meta.json`` describes the trace directory.
- ``agent_events.ndjson`` is an append-only typed event stream. Current event
  types include ``session_start``, ``command_start``, ``tool_start``,
  ``tool_output``, ``tool_done``, ``permission_request``,
  ``permission_resolved``, ``compact``, ``rewind``, and ``session_end``.
- ``tool-output/`` is reserved for large or structured tool payloads that
  should stay out of public JSON.
- The read side can produce redacted continuation cards, deterministic
  next-action cards, filtered context packs, follow-up lineage graphs, and
  pairwise run comparisons. Validation checks manifest structure, trace
  sequence, terminal status/return-code consistency, and recorded stdout/stderr
  and ownership-claim hashes and sizes. A late runner publication failure keeps
  the command's earlier outcome separate from the final infrastructure failure.
  Inspect ``content_integrity.status`` separately from the command outcome:
  legacy records without hashes remain readable with ``unverified`` integrity.
  Matching recorded bytes does not establish producer authenticity, exact
  executed source, or task quality. These surfaces do not embed stdout/stderr
  contents.

The base package records protocol bridges as evidence labels only. Add
``--protocol-adapter mcp`` or ``--capability app-as-tool`` when experimenting
with agent protocol bridges without adding protocol-stack dependencies to the
base runtime.

The tool safety helpers expose the same control points for agent commands and
future agent tools:

- permission tiers: ``readonly``, ``safe``, ``standard``, and ``operator``;
  actual command execution is a ``standard`` action, while destructive
  executable names and obvious destructive shell, Python, Git, Docker,
  Kubernetes, or package-manager command content are operator-gated
- deterministic confirmation tokens for operator-gated/destructive actions
- before/after hooks that can approve, deny, redact, audit, or replace a tool
  result before it is written back into evidence

The permission layer is an evidence and operator-confirmation guard. It is not a
process sandbox; use OS/container isolation for untrusted commands.

Agent configuration is layered from ``~/.agilab/agents/agents.json`` and then
``.agilab/agents.json`` files from the project root to the current working
directory. A minimal project-local file can stamp provider capability and
permission context into future agent-run manifests::

   {
     "default": {"provider": "local-code"},
     "permission": {"level": "standard"},
     "providers": {
       "local-code": {
         "type": "ollama",
         "model": "qwen2.5-coder:latest",
         "capability": {"context_window": 32768}
       }
     }
   }

Use explicit CLI overrides when a run should carry a one-off provider or model
label without changing project config::

   agilab agent-run --provider openai --model gpt-5 --permission-level standard -- codex review

Supported agent paths
---------------------

Codex and Claude
^^^^^^^^^^^^^^^^

- Repo-managed skills live under ``.codex/skills`` and ``.claude/skills``.
- ``AGENTS.md`` remains the source of truth for repo policy, validation, and
  launch rules.

Aider
^^^^^

Use the wrapper from the repository root::

   ./tools/aider_workflow.sh chat

For a one-off task::

   ./tools/aider_workflow.sh exec "Refactor only ... keeping behavior unchanged"

What the repo already provides:

- ``.aider.conf.yml`` for repo-local defaults
- ``tools/aider_workflow.sh`` for the standard entry path
- ``tools/aider_workflow.md`` for usage details

Default local model path:

- ``qwen-local`` -> ``ollama_chat/qwen2.5-coder:latest``

Additional local aliases:

- ``gpt-oss-local`` -> ``ollama_chat/gpt-oss:20b``
- ``qwen3-local`` -> ``ollama_chat/qwen3:30b-a3b-instruct-2507-q4_K_M``
- ``qwen3-coder-local`` -> ``ollama_chat/qwen3-coder:30b-a3b-q4_K_M``
- ``devstral-local`` -> ``ollama_chat/devstral:latest``
- ``ministral-local`` -> ``ollama_chat/ministral-3:14b-instruct-2512-q4_K_M``
- ``phi4-mini-local`` -> ``ollama_chat/phi4-mini:3.8b-q4_K_M``

OpenCode
^^^^^^^^

Use the wrapper from the repository root::

   ./tools/opencode_workflow.sh chat

For a one-off task::

   ./tools/opencode_workflow.sh exec "Add a regression test for ..."

What the repo already provides:

- ``opencode.json`` for project configuration
- ``.opencode/agents/`` for project-scoped agents
- ``tools/opencode_workflow.sh`` for the standard entry path
- ``tools/opencode_workflow.md`` for usage details

Default local model path:

- ``ollama/qwen2.5-coder:latest``

Useful efficient local overrides include ``ollama/gpt-oss:20b``,
``ollama/qwen3-coder:30b-a3b-q4_K_M``,
``ollama/qwen3:30b-a3b-instruct-2507-q4_K_M``,
``ollama/devstral:latest``,
``ollama/ministral-3:14b-instruct-2512-q4_K_M``, and
``ollama/phi4-mini:3.8b-q4_K_M``.

Mistral Vibe
^^^^^^^^^^^^

Use the wrapper from the repository root::

   ./tools/vibe_workflow.sh chat

For a one-off task::

   ./tools/vibe_workflow.sh exec "Refactor only ... keeping behavior unchanged"

What the repo already provides:

- ``tools/vibe_workflow.sh`` for the standard entry path
- ``tools/vibe_workflow.md`` for usage details

Vibe provider and model selection stays in Vibe's own configuration. For local
Devstral, serve the model behind an OpenAI-compatible endpoint and select the
corresponding Vibe model alias. AGILAB's installer can separately prepare the
Ollama ``devstral:latest`` family for WORKFLOW with
``./install.sh --install-local-models devstral``.

Local model prerequisite
------------------------

Aider and OpenCode in this repo are prepared for local Ollama-backed models.
Mistral Vibe can use its own local OpenAI-compatible provider configuration.
In practice this means:

- keep a local Ollama server running
- use the repo defaults or override them with the documented environment
  variables

The prepared local families are the same ones already documented elsewhere in
AGILAB: ``gpt-oss``, ``qwen``, ``deepseek``, ``qwen3``, ``qwen3-coder``,
``devstral``, ``ministral``, and ``phi4-mini``. If a model is served through
vLLM or another OpenAI-compatible gateway instead of Ollama, configure the
AGILAB assistant with ``AGILAB_LLM_BASE_URL`` and ``AGILAB_LLM_MODEL``.

Bounded evidence for agent clients
----------------------------------

``agent_handoff`` includes the latest 20 trace messages, bounded by encoded size,
with total and omitted event counts. Use the read-only ``read_agent_trace`` MCP
tool for earlier details: supply ``manifest_path``, then follow ``next_cursor``.
Pages default to 50 events and 32 KiB of JSON, with configurable limits of 100
events and 64 KiB. Oversized events are marked as truncated. An incomplete crash
tail stops pagination and supplies a ``resume_cursor`` for a later read; it is
not an endless next page. Records larger than 1 MiB are rejected explicitly.
``list_agent_runs`` supports ``offset`` and ``next_offset`` with stable timestamp
and path ordering; the inventory can change between requests.

Real command output is captured incrementally. Each stdout/stderr artifact holds
at most 8 MiB of complete redacted lines; lines exceeding 64 KiB are omitted.
``output_capture`` records observed/stored bytes, oversized lines and incomplete
streams. Tokens split across read chunks and multiline Bearer credentials retain
redaction. A failed capture or a timeout with open inherited pipes cannot count
as successful evidence. Cancellation signals only the process/group launched by
the active capture; Windows cleanup covers the direct child. Detached descendants
and external side effects are outside this lifetime guarantee.

The MCP stdio server negotiates supported protocol versions per connection.
Clients using 2025-06-18 or 2025-11-25 receive ``structuredContent`` and output
schemas alongside compatible text content. Older clients retain text results.
Input schemas are checked before execution; malformed parameters, tool failures
and evidence-integrity failures remain distinct. Error text is redacted and
bounded. Read-only annotations describe behavior; configured read roots remain
the access boundary. The server does not advertise experimental MCP Tasks.

Frozen experiments and independent acceptance
---------------------------------------------

The packaged pilot compares a baseline that treats missing measurements as zero
with a candidate that excludes them. Both commands exit successfully; a separate
grader accepts only the correct result. Run it without a model service or apps
workspace:

.. code-block:: bash

   uv --preview-features extra-build-dependencies run python -m agilab.agent_runtime.experiment_demo --output /tmp/agilab-agent-pilot
   uv --preview-features extra-build-dependencies run python -m agilab.agent_runtime.experiment verify /tmp/agilab-agent-pilot/candidate attempts/pilot/receipt.json

Use a new output directory. ``comparison.json`` retains both attempts and their
acceptance outcomes. Unobserved model usage stays null. The comparison API can
observe a single complete terminal Codex usage report from a registered output
artifact; malformed, repeated or incomplete reports remain unmeasured. Missing
cache breakdowns stay unknown. These are local provider reports, not billing
attestation, and this deterministic pilot is not a model-quality benchmark.

For your own trusted Python experiment, use ``python -m
agilab.agent_runtime.experiment prepare --help`` to select source and input files,
a separate grader, declared outputs and acceptance check identifiers. Preparation
freezes the selected bytes in ``snapshot/`` and seals ``plan.json``. Execution
rejects changed original inputs, copies the snapshot, records the interpreter and
actual command, and launches the grader from a separate frozen copy. Run with
``run <root> --attempt-id <id>``; ``--resume`` reuses only matching completed
checkpoints. An ambiguous native command claim cannot be replayed under that id.

Each attempt retains native command evidence, launch and grader-input checkpoints,
output hashes and an ``agilab.agent_experiment_receipt.v1`` receipt. Verification
checks content and execution binding independently of whether acceptance passed.
Failed evaluations can have valid receipts. Complete bundles can move on the same
operating system; cross-OS path translation is not supported. Original source
availability is reported separately from retained receipt verification.

This local executor runs trusted code with the operator's permissions. It does
not sandbox code, isolate networking, freeze installed dependencies or attest
producer identity. Selected source/input snapshots may contain private data and
stay in the operator's local evidence store.

Durable selected experiment tasks
---------------------------------

Use the local task store when an agent experiment needs persistent approval,
background execution or interruption recovery. First prepare an experiment under
``<store>/experiments/<name>`` with the preparation command above. Register that
relative directory and submit a stable request key:

.. code-block:: bash

   uv --preview-features extra-build-dependencies run python -m agilab.agent_runtime.tasks register /tmp/agilab-tasks demo experiments/demo
   uv --preview-features extra-build-dependencies run python -m agilab.agent_runtime.tasks submit /tmp/agilab-tasks demo request-1

Registration fixes the selected plan digest. Submission returns a task id,
attempt number and ``awaiting_approval`` status. Reusing that request key returns
the same task; using it for another action fails. Review the registered plan and
record the exact digest and observed attempt with the local operator CLI:

.. code-block:: bash

   uv --preview-features extra-build-dependencies run python -m agilab.agent_runtime.tasks approve /tmp/agilab-tasks <task-id> --plan-sha256 <digest> --attempt 1
   uv --preview-features extra-build-dependencies run python -m agilab.agent_runtime.tasks start /tmp/agilab-tasks <task-id> --attempt 1
   uv --preview-features extra-build-dependencies run python -m agilab.agent_runtime.tasks status /tmp/agilab-tasks <task-id>

``deny`` uses the same digest and attempt arguments. ``cancel`` also requires
``--attempt`` and persists cancellation intent. A live worker stops only its own
command; cancellation is terminal only with observed direct-command termination
or before execution starts. Detached descendants and external side effects remain
outside this guarantee. A dead worker's released lease alone cannot prove its
child stopped; such cases remain interrupted with termination unverified.

``reconcile <store> <task-id>`` verifies a retained receipt after worker death
without executing code. If evidence is incomplete, inspect the command's side
effects before using ``resume ... --attempt <n>`` or ``retry ... --attempt <n>``.
Resume reuses only matching checkpoints and respects permanent native claims.
Retry retains old evidence, creates a new attempt and requires new local approval.
Old approval, start and cancellation requests cannot affect that new attempt.
No exactly-once guarantee is made for arbitrary external side effects.

Task states are immutable versioned JSON under ``tasks/<id>/states/``; approval,
request binding and receipt references survive server restarts. Kernel locks
serialize state publication and active workers without deleting lock files or
using remembered PIDs to take over another process. Stores are bounded to 32
attempts and 512 revisions per task and require local filesystems supporting
advisory locks and atomic hard-link publication. The store is operator-owned;
its hashes and approval records do not authenticate the operator.

MCP remains read-only by default. To explicitly enable selected tasks, launch:

.. code-block:: bash

   agilab-mcp serve --task-root /tmp/agilab-tasks

Start with ``agent_quickstart`` on each connection. It reports the tools and
the boundary for the selected store. Use a separate store for each group of
clients allowed to see the same tasks and check names.

#. Call ``list_task_actions``, then ``describe_task_action`` with an
   ``action_id``. Inspect the plan digest, input size, output count, check names
   and timeout per command. Matching ``cohort_sha256`` values help select two
   comparable actions before spending time running them.
#. Call ``submit_agent_task`` with that id and a stable ``idempotency_key``.
   Wait for local approval of the exact plan and attempt. Use
   ``start_agent_task`` and poll ``read_agent_task``. Both start and
   ``cancel_agent_task`` require the observed ``attempt``.
#. After reconnecting, use ``list_agent_tasks`` to find task ids, attempts,
   revisions and status. Follow ``next_offset`` until it is null. Pages reflect
   the live store in task id order. Refresh ``read_agent_task`` before acting.
#. Call ``read_agent_task_result`` with ``task_id`` and ``attempt`` for a completed
   or failed task. Check ``result.acceptance.checks`` even if the command
   succeeded. A missing check verdict is reported as null.
#. Call ``compare_agent_tasks`` with the observed ids and attempts. For example,
   replace both ids in these tool arguments with values from the same store.

   .. code-block:: json

      {
        "baseline_task_id": "replace_with_baseline_id",
        "baseline_attempt": 1,
        "candidate_task_id": "replace_with_candidate_id",
        "candidate_attempt": 1
      }

Both result tools verify retained evidence against the approved plan, attempt
and recorded receipt bytes. They work after the original source directory is
removed. A retry invalidates the previous attempt for these tools. Comparison
requires distinct receipts, matching frozen inputs apart from the entrypoint,
the same grader, checks, declared outputs and interpreter. An improvement means
the baseline failed and the candidate passed. Duration covers the two commands
in each experiment. Token usage remains unknown in these task results.

Inspection and comparison never run commands or reconcile tasks. The adapter
accepts registered ids and bounded arguments. Registration, approval, resume
and retry remain local operator actions. Prepared trusted Python runs with
operator permissions and can access external resources. This adapter does
not implement or advertise the experimental MCP Tasks protocol.

Scored experiment campaigns
----------------------------

Use a campaign to compare two to sixteen registered actions with the same
frozen evaluation data, grader, checks, outputs and metric. Only the local
operator prepares and registers an action. For a first example, prepare the
bundled mean calculation in a new directory and connect a client to its store.

.. code-block:: bash

   python -m agilab.agent_runtime.campaign prepare-demo /tmp/agilab-mean-tasks
   agilab-mcp serve --task-root /tmp/agilab-mean-tasks

Call ``agent_quickstart`` first. Preview ``plan_agent_campaign`` with these
arguments.

.. code-block:: json

   {
     "campaign_id": "mean",
     "action_ids": ["baseline", "candidate"],
     "max_trials": 2,
     "budget_seconds": 240
   }

The plan reserves one entrypoint timeout and one grader timeout per action.
This bounds the configured command time for those attempts. It excludes
queuing, setup, termination overhead and external side effects. The report
separately totals observed command durations for trials with verified receipts.
A null total means there were no such observations.

#. Call ``submit_agent_campaign`` with the same arguments plus
   ``plan_sha256`` set to the preview's ``sha256``. Submission saves the plan
   and requests approval for each task. It never approves or starts a command.
#. Review and approve each task locally with its own ``plan_sha256`` and
   ``attempt`` as described above. Use ``start_agent_task`` for each approved
   trial. An agent can start independent trials concurrently.
#. Recover the id with ``list_agent_campaigns``. Call ``read_agent_campaign``
   with ``campaign_id`` and follow each trial's ``next_action``. Repeat the
   original submission to finish a partial request. Existing task ids stay
   unchanged. A local retry supersedes the first attempt and falls outside
   the campaign budget. Use a fresh campaign id for a new series.
#. Once all trials are terminal, inspect ``ranking`` and ``leaders``. Only
   independently accepted scores qualify. Equal scores share first place.
   An empty ranking means no trial qualified. The demo excludes the baseline
   that counts missing values as zeros. The candidate's absolute error is zero.

For a custom action, declare the objective with the local experiment
preparation option ``--metric absolute_error value minimize 1``. The fields
are name, unit, direction (``minimize`` or ``maximize``) and sample count.
Use ``--timeout-seconds`` to set each command timeout and repeat
``--argument`` to freeze entrypoint arguments. The trusted grader must add
a ``score`` object to its ordinary acceptance response. The example below
reports the absolute error of one estimated mean.

.. code-block:: json

   {
     "schema": "agilab.agent_experiment_acceptance.v1",
     "checks": {"finite_mean": true, "missing_values_excluded": true},
     "score": {
       "schema": "agilab.eval_score.v1", "status": "pass",
       "metric": "absolute_error", "value": 0.0, "unit": "value",
       "direction": "minimize", "sample_count": 1
     }
   }

Missing, nonfinite or incompatible scores fail acceptance for scored plans.
Plans without a metric keep their original check-based behavior.

Call ``export_agent_campaign_notebook`` with ``campaign_id`` to receive
the notebook as JSON without writing to the server. Alternatively, export the
notebook and its file manifest into a fresh local directory and verify both
against the store.

.. code-block:: bash

   python -m agilab.agent_runtime.campaign export /tmp/agilab-mean-tasks mean --output /tmp/agilab-mean-review
   python -m agilab.agent_runtime.campaign verify /tmp/agilab-mean-tasks mean --output /tmp/agilab-mean-review

Open ``agilab-campaign-mean.ipynb`` in a fresh Python kernel. Its editable
cells check the embedded report digest, recompute the ranking and explore a
runtime limit. These cells analyze the recorded observations without running
the original programs. Editing the exported file changes its digest. Verify
the original before editing a working copy. Review action ids and metrics
before sharing the notebook.

Where to read the repo-local files
----------------------------------

The public docs page gives the high-level entry points. The operational details
stay in the repository itself:

- `AGENTS.md <https://github.com/ThalesGroup/agilab/blob/main/AGENTS.md>`_
- `AGENT_CONVENTIONS.md <https://github.com/ThalesGroup/agilab/blob/main/AGENT_CONVENTIONS.md>`_
- `tools/agent_workflows.md <https://github.com/ThalesGroup/agilab/blob/main/tools/agent_workflows.md>`_
- `docs/CLI_FIRST_WORKFLOW.md <https://github.com/ThalesGroup/agilab/blob/main/docs/CLI_FIRST_WORKFLOW.md>`_
- `tools/aider_workflow.md <https://github.com/ThalesGroup/agilab/blob/main/tools/aider_workflow.md>`_
- `tools/opencode_workflow.md <https://github.com/ThalesGroup/agilab/blob/main/tools/opencode_workflow.md>`_
- `tools/vibe_workflow.md <https://github.com/ThalesGroup/agilab/blob/main/tools/vibe_workflow.md>`_

When not to use this page
-------------------------

- If you are doing your first real AGILAB run, use :doc:`quick-start`.
- If you want the notebook-first runtime path, use :doc:`notebook-quickstart`.
- If you want a public demo route instead of repo work, use :doc:`demos`.
