#!/usr/bin/env python3
"""Shortcuts for the most common AGILAB developer commands."""

from __future__ import annotations

import gzip
import os
import shlex
import subprocess
import sys
import tempfile
from collections import deque
from collections.abc import Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
# Planning imports this module while measuring the verifier environment.
# Leaving src on sys.path would expose newly built .egg-info to that verifier.
_SOURCE = str(ROOT / "src")
_ADDED_SOURCE = _SOURCE not in sys.path
if _ADDED_SOURCE:
    sys.path.insert(0, _SOURCE)
try:
    from agilab.environment.log_storage import (
        LOG_CHUNK_BYTES,
        LOG_COMPRESSION_LEVEL,
        iter_log_lines,
    )
finally:
    if _ADDED_SOURCE:
        sys.path.remove(_SOURCE)

UV_RUN = ("uv", "--preview-features", "extra-build-dependencies", "run")
DEFAULT_DEV_UV_PROJECT_ENVIRONMENT = ROOT / ".venv-dev"
DEV_UV_PROJECT_ENVIRONMENT_ENV = "AGILAB_DEV_UV_PROJECT_ENVIRONMENT"
DEV_LOG_DIR = ROOT / "reports" / "dev-logs"
DEFAULT_SUMMARY_LINES = 40
SIGNAL_WORDS = (
    "error",
    "failed",
    "failure",
    "traceback",
    "exception",
    "fatal",
    "panic",
    "denied",
    "missing",
    "not found",
    "timeout",
    "warning",
    "assert",
)
DEFAULT_LINT_TARGETS = (
    "src/agilab/security",
    "src/agilab/evidence",
    "src/agilab/agent_runtime",
    "src/agilab/compat",
    "src/agilab/core/agi-env/src/agi_env/ui/pagelib_selection_support.py",
    "tools/agilab_audit.py",
    "tools/agilab_dev.py",
    "src/agilab/core/agi-env/test/test_pagelib_selection_support.py",
    "test/test_agilab_audit.py",
    "test/test_agilab_dev_shortcuts.py",
    "test/test_agilab_module_layout.py",
)
DEFAULT_UNDEFINED_NAME_LINT_TARGETS = (
    "src/agilab/core/agi-env/src/agi_env/ui/pagelib.py",
    "src/agilab/core/agi-env/test/test_pagelib.py",
)
ROOT_TEST_EXTRAS = ("dev", "ui", "viz", "notebook", "observability")
PYTEST_PATH_GROUPS: tuple[tuple[tuple[str, ...], str], ...] = (
    ((), "src/agilab/core/test"),
    ((), "src/agilab/core/agi-cluster/test"),
    ((), "src/agilab/core/agi-env/test"),
    (("ui",), "src/agilab/lib/agi-gui/test"),
    ((), "src/agilab/lib/agi-web/test"),
)


def _uv_python(*args: str) -> list[str]:
    return [*UV_RUN, "python", *args]


def _uv_dev(*args: str) -> list[str]:
    return [*UV_RUN, "--extra", "dev", *args]


def _pytest_command(*args: str, extras: Sequence[str] = ()) -> list[str]:
    extra_args = [item for extra in extras for item in ("--extra", extra)]
    test_group_args = ["--group", "test-ui"] if "ui" in extras else []
    return [
        *UV_RUN,
        *extra_args,
        *test_group_args,
        "python",
        "-m",
        "tools.testing.pytest_entrypoint",
        "-q",
        "-o",
        "addopts=",
        "--import-mode=importlib",
        *args,
    ]


def _root_test_command() -> list[str]:
    extra_args = [item for extra in ROOT_TEST_EXTRAS for item in ("--extra", extra)]
    return [
        *UV_RUN,
        *extra_args,
        "--group",
        "test-ui",
        "python",
        "-m",
        "tools.testing.root_test_runner",
    ]


def _subprocess_env() -> dict[str, str]:
    env = dict(os.environ)
    env.pop("VIRTUAL_ENV", None)
    env.pop("UV_RUN_RECURSION_DEPTH", None)
    env.setdefault(
        "UV_PROJECT_ENVIRONMENT",
        env.get(DEV_UV_PROJECT_ENVIRONMENT_ENV, str(DEFAULT_DEV_UV_PROJECT_ENVIRONMENT)),
    )
    return env


@contextmanager
def _execution_env(shortcut: str):
    """Yield an isolated environment for collection-sensitive repository tests."""

    if shortcut != "test":
        yield _subprocess_env()
        return

    with tempfile.TemporaryDirectory(prefix="agilab-dev-test-home-") as raw_home:
        test_home = Path(raw_home)
        state_root = test_home / ".local" / "share" / "agilab"
        config_root = test_home / ".agilab"
        state_root.mkdir(parents=True)
        config_root.mkdir(parents=True)
        (state_root / ".agilab-path").write_text(
            str(ROOT / "src" / "agilab") + "\n", encoding="utf-8"
        )
        (config_root / ".env").write_text(
            "AGI_CLUSTER_SHARE=\nAGI_LOCAL_SHARE=\nAPPS_REPOSITORY=\nOPENAI_API_KEY=\n",
            encoding="utf-8",
        )
        env = _subprocess_env()
        for sensitive_name in (
            "APPS_REPOSITORY",
            "AZURE_OPENAI_API_KEY",
            "CLUSTER_CREDENTIALS",
            "OPENAI_API_KEY",
        ):
            env.pop(sensitive_name, None)
        home_drive = test_home.drive
        home_path = (
            str(test_home)[len(home_drive) :] if home_drive else str(test_home)
        )
        env.update(
            {
                "AGILAB_DISABLE_BACKGROUND_SERVICES": "1",
                "HOME": str(test_home),
                "USERPROFILE": str(test_home),
                "HOMEDRIVE": home_drive,
                "HOMEPATH": home_path,
                "XDG_DATA_HOME": str(test_home / ".local" / "share"),
                "LOCALAPPDATA": str(test_home / "AppData" / "Local"),
                "APPDATA": str(test_home / "AppData" / "Roaming"),
            }
        )
        yield env


def _split_leading_values(
    args: Sequence[str], *, command_name: str
) -> tuple[list[str], list[str]]:
    values: list[str] = []
    rest: list[str] = []
    for index, item in enumerate(args):
        if item.startswith("-"):
            rest = list(args[index:])
            break
        values.append(item)
    else:
        rest = []
    if not values:
        raise SystemExit(f"{command_name}: at least one value is required")
    return values, rest


def _pop_option_value(args: Sequence[str], index: int, option: str) -> tuple[str, int]:
    item = args[index]
    if item.startswith(f"{option}="):
        return item.split("=", 1)[1], index + 1
    if index + 1 >= len(args):
        raise SystemExit(f"{option}: value is required")
    return args[index + 1], index + 2


def _split_release_args(
    args: Sequence[str],
) -> tuple[list[str], list[str], list[str], list[str]]:
    """Split local release shortcut options from impact-validation options."""

    impact_args: list[str] = []
    release_plan_args: list[str] = []
    release_policy_args: list[str] = []
    preflight_args: list[str] = []
    index = 0
    while index < len(args):
        item = args[index]
        if item == "--release-mode" or item.startswith("--release-mode="):
            value, index = _pop_option_value(args, index, "--release-mode")
            release_policy_args.extend(["--release-mode", value])
            continue
        if item == "--impact-base-ref" or item.startswith("--impact-base-ref="):
            value, index = _pop_option_value(args, index, "--impact-base-ref")
            release_plan_args.extend(
                ["--skip-existing-pypi", "--impact-base-ref", value]
            )
            release_policy_args.extend(["--impact-base-ref", value])
            continue
        if item == "--packages" or item.startswith("--packages="):
            value, index = _pop_option_value(args, index, "--packages")
            release_plan_args.extend(["--packages", value])
            release_policy_args.extend(["--packages", value])
            preflight_args.extend(["--package", value])
            continue
        if item == "--roles" or item.startswith("--roles="):
            value, index = _pop_option_value(args, index, "--roles")
            release_plan_args.extend(["--roles", value])
            release_policy_args.extend(["--roles", value])
            preflight_args.extend(["--role", value])
            continue
        impact_args.append(item)
        index += 1
    if not impact_args:
        impact_args = ["--staged"]
    return impact_args, release_plan_args, release_policy_args, preflight_args


def _parse_positive_int(value: str, *, option: str) -> int:
    try:
        parsed = int(value)
    except ValueError as exc:
        raise SystemExit(f"{option}: value must be an integer") from exc
    if parsed <= 0:
        raise SystemExit(f"{option}: value must be greater than zero")
    return parsed


def _pop_global_option(args: list[str], option: str) -> str:
    for index, item in enumerate(args):
        if item == option:
            if index + 1 >= len(args):
                raise SystemExit(f"{option}: value is required")
            value = args[index + 1]
            del args[index : index + 2]
            return value
        if item.startswith(f"{option}="):
            args.pop(index)
            return item.split("=", 1)[1]
    raise SystemExit(f"{option}: value is required")


def _is_signal_line(line: str) -> bool:
    lower = line.lower()
    if line.startswith(("Prepared ", "Built and checked ")) and line.endswith(
        ". Nothing was uploaded."
    ):
        return True
    if any(word in lower for word in SIGNAL_WORDS):
        return True
    stripped = line.lstrip()
    return stripped.startswith(("E   ", "E\t", "FAILED ", "ERROR "))


def _dedupe_keep_order(lines: Sequence[str]) -> list[str]:
    seen: set[str] = set()
    kept: list[str] = []
    for line in lines:
        if line in seen:
            continue
        seen.add(line)
        kept.append(line)
    return kept


def _compact_log_path(command: Sequence[str]) -> Path:
    DEV_LOG_DIR.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    family = Path(command[0]).name if command else "command"
    digest = sha256("\0".join(command).encode("utf-8", "replace")).hexdigest()[:12]
    return (
        DEV_LOG_DIR
        / f"agilab-dev-{family}-{timestamp}-{digest}-{uuid4().hex[:8]}.log.gz"
    )


class _CompactLogSummary:
    """Retain bounded signal and tail samples, independently of archive size."""

    def __init__(self, max_lines: int) -> None:
        self.max_lines = max_lines
        self.line_count = 0
        self.signal_count = 0
        self.signal_budget = max(1, max_lines * 3 // 4)
        self.first_signal: tuple[int, str] | None = None
        self.signals: deque[tuple[int, str]] = deque(maxlen=self.signal_budget)
        self.tail: deque[str] = deque(maxlen=max_lines)

    def add(self, line: str) -> None:
        self.line_count += 1
        self.tail.append(line)
        if _is_signal_line(line):
            signal = (self.line_count, line)
            self.signal_count += 1
            if self.first_signal is None:
                self.first_signal = signal
            self.signals.append(signal)

    def render(self, returncode: int) -> tuple[list[str], int, int]:
        sample = list(self.signals)
        if self.signal_count > self.signal_budget > 1:
            sample = [self.first_signal, *sample[-(self.signal_budget - 1) :]]
        selected = [f"{number}: {line}" for number, line in sample]
        tail_budget = max(
            1, self.max_lines - min(self.signal_count, self.signal_budget)
        )
        if returncode != 0:
            tail = [line for line in list(self.tail)[-tail_budget:] if line.strip()]
            if tail:
                if selected:
                    selected.append("-- tail --")
                selected.extend(tail)
        selected = _dedupe_keep_order(selected)[: self.max_lines]
        return selected, self.signal_count, max(self.line_count - len(selected), 0)


def _summary_lines(
    output: str,
    *,
    max_lines: int,
    returncode: int,
) -> tuple[list[str], int, int]:
    summary = _CompactLogSummary(max_lines)
    for line in output.splitlines():
        summary.add(line)
    return summary.render(returncode)


def _print_compact_result(
    command: Sequence[str],
    *,
    returncode: int,
    log_path: Path,
    max_lines: int,
) -> None:
    summary = _CompactLogSummary(max_lines)
    for line in iter_log_lines(log_path, max_line_chars=1024):
        summary.add(line)
    selected, signal_count, omitted = summary.render(returncode)
    rel_log = log_path.relative_to(ROOT) if log_path.is_relative_to(ROOT) else log_path
    status = "ok" if returncode == 0 else "failed"
    print(
        f"./dev compact-output: {status} exit={returncode} lines={summary.line_count} "
        f"signals={signal_count} omitted={omitted} log={rel_log}",
        file=sys.stderr,
        flush=True,
    )
    for line in selected:
        print(line, file=sys.stderr)
    if omitted > 0 and selected:
        print(
            f"... omitted {omitted} line(s); inspect {rel_log} for full output",
            file=sys.stderr,
        )


def _run_compact(
    command: Sequence[str],
    *,
    max_lines: int,
    env: dict[str, str] | None = None,
) -> int:
    log_path = _compact_log_path(command)
    try:
        with gzip.open(log_path, "xb", compresslevel=LOG_COMPRESSION_LEVEL) as archive:
            with subprocess.Popen(
                command,
                cwd=ROOT,
                env=env or _subprocess_env(),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
            ) as process:
                try:
                    assert process.stdout is not None
                    while chunk := process.stdout.read1(LOG_CHUNK_BYTES):
                        archive.write(chunk)
                        # Publish a live prefix without resetting the compression dictionary.
                        archive.flush()
                    returncode = process.wait()
                except BaseException:
                    if process.poll() is None:
                        try:
                            process.terminate()
                        except ProcessLookupError:
                            pass
                        try:
                            process.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            process.kill()
                            process.wait()
                    raise
    except BaseException:
        print(
            f"./dev interrupted capture; retained log={log_path}",
            file=sys.stderr,
            flush=True,
        )
        raise
    _print_compact_result(
        command,
        returncode=returncode,
        log_path=log_path,
        max_lines=max_lines,
    )
    return returncode


def planned_commands(argv: Sequence[str]) -> list[list[str]]:
    if not argv or argv[0] in {"help", "-h", "--help"}:
        return [["./dev", "help"]]

    command = argv[0]
    args = list(argv[1:])

    if command == "impact":
        forwarded = args or ["--staged"]
        return [_uv_python("tools/impact_validate.py", *forwarded)]

    if command in {"bugfix", "fix"}:
        forwarded = args or ["--staged"]
        helper_args = list(forwarded)
        if "--run" not in helper_args:
            helper_args.append("--run")
        return [_uv_python("tools/bugfix_validate.py", *helper_args)]

    if command == "test":
        if args:
            root_tests_selected = any(
                item == "test" or item.startswith("test/") for item in args
            )
            extras = ("ui", "notebook", "observability") if root_tests_selected else ()
            return [_pytest_command(*args, extras=extras)]
        return [
            _root_test_command(),
            *(
            _pytest_command(path, extras=extras)
            for extras, path in PYTEST_PATH_GROUPS
            ),
        ]

    if command == "lint":
        if args:
            return [_uv_dev("ruff", "check", *args)]
        return [
            _uv_dev("ruff", "check", *DEFAULT_LINT_TARGETS),
            _uv_dev(
                "ruff",
                "check",
                "--select",
                "F821,E9",
                *DEFAULT_UNDEFINED_NAME_LINT_TARGETS,
            ),
        ]

    if command == "ruff":
        return [_uv_dev("ruff", *(args or ["check"]))]

    if command in {"regress", "ga-regress"}:
        forwarded = args or ["--staged", "--run"]
        return [_uv_python("tools/ga_regression_selector.py", *forwarded)]

    if command in {"robust", "robustness"}:
        return [_uv_python("tools/robustness_matrix.py", *args)]

    if command in {"parallel-stage", "parallel"}:
        return [_uv_python("tools/parallel_stage.py", *args)]

    if command in {"app-contracts", "apps-contracts"}:
        return [_uv_python("tools/app_contract_matrix.py", *args)]

    if command in {"builtin-app-tests", "built-in-app-tests"}:
        return [_uv_python("tools/builtin_app_tests.py", *args)]

    if command in {"maintenance", "maintain"}:
        return [_uv_python("tools/maintenance_dashboard.py", *args)]

    if command in {"warnings", "warning-report"}:
        return [_uv_python("tools/validation_warning_report.py", *args)]

    if command in {"memory", "maint-memory"}:
        return [_uv_python("tools/maintenance_memory.py", *args)]

    if command == "audit":
        return [_uv_python("tools/agilab_audit.py", *args)]

    if command in {"audit-quality", "audit-preflight"}:
        forwarded = (
            ["--preflight"] if command == "audit-preflight" and not args else args
        )
        if command == "audit-quality" and not forwarded:
            forwarded = ["--preflight"]
        return [_uv_python("tools/audit_quality_evaluator.py", *forwarded)]

    if command == "actions":
        return [[*UV_RUN, "--group", "dev", "python", "-m", "tools.local_actions", *args]]

    if command in {"ci", "local-ci", "local"}:
        # --no-sync belongs to this driver only. Nested isolated qualifiers
        # retain their own dependency-resolution contract.
        no_sync = "--no-sync" in args
        forwarded = [arg for arg in args if arg != "--no-sync"]
        return [
            [
                *UV_RUN,
                *(["--no-sync"] if no_sync else []),
                "python",
                "tools/workflow_parity.py",
                "--profile",
                "local",
                *forwarded,
            ]
        ]

    if command in {"flow", "profile"}:
        profiles, extras = _split_leading_values(args, command_name=command)
        profile_args: list[str] = []
        for profile in profiles:
            profile_args.extend(["--profile", profile])
        return [_uv_python("tools/workflow_parity.py", *profile_args, *extras)]

    if command in {"ui-flow", "ui-impact", "ui-robots"}:
        return [
            _uv_python("tools/workflow_parity.py", "--select-ui-robot-profiles", *args)
        ]

    if command in {"perf-startup", "startup-perf"}:
        defaults = [
            "--scenario",
            "orchestrate-execute-import",
            "--scenario",
            "pipeline-ai-import",
            "--scenario",
            "runtime-distribution-import",
            "--scenario",
            "base-worker-import",
            "--repeats",
            "1",
            "--warmups",
            "0",
        ]
        return [_uv_python("tools/perf_smoke.py", *(args or defaults))]

    if command in {"worker-reuse", "worker-env-reuse"}:
        return [_uv_python("tools/worker_env_reuse.py", *args)]

    if command in {"typing", "ty"}:
        return [_uv_python("tools/workflow_parity.py", "--profile", "ty-typing", *args)]

    if command == "release-tag":
        # Nested uv commands change project extras during the suite. Keep the
        # receipt verifier in a stable driver independent of that environment.
        return [
            [
                *UV_RUN,
                "--no-project",
                "--python",
                "3.13",
                "python",
                "-m",
                "tools.release.local_preflight",
                "prepare",
                *args,
            ]
        ]

    if command in {"release", "pre-release"}:
        impact_args, release_plan_args, release_policy_args, preflight_args = (
            _split_release_args(args)
        )
        return [
            _uv_python("tools/release/github_platform_policy.py", "--check-workflow-cost"),
            _uv_python("tools/agilab_audit.py", "--strict"),
            _uv_python("tools/impact_validate.py", *impact_args),
            _uv_python(
                "tools/release_plan.py",
                *release_plan_args,
            ),
            _uv_python(
                "tools/pypi_release_version_policy.py",
                "--skip-existing-pypi",
                *release_policy_args,
            ),
            _pytest_command("test/test_coverage_shard_plan.py"),
            _uv_python("tools/pypi_project_preflight.py", *preflight_args),
            _uv_python(
                "tools/pypi_trusted_publisher_contract.py",
            ),
            _uv_python("tools/release/dependency_review.py"),
            _uv_dev("ruff", "--version"),
            _uv_python("tools/app_contract_matrix.py", "--quiet"),
            _uv_python("tools/agilab_capabilities_manifest.py", "--check"),
            _uv_python("tools/agenticweb_manifest.py", "--check"),
            _uv_python("tools/builtin_app_tests.py"),
            _uv_python(
                "tools/workflow_parity.py",
                "--profile",
                "dependency-policy",
                "--profile",
                "shared-core-typing",
                "--profile",
                "ui-frontend-smoke",
                "--profile",
                "release-proof",
                "--profile",
                "docs",
            ),
            _uv_python(
                "tools/coverage_badge_guard.py",
                "--changed-only",
                "--require-fresh-xml",
            ),
        ]

    if command in {"publish-testpypi", "test-pypi-publish"}:
        if any(arg == "--repo" or arg.startswith("--repo=") for arg in args):
            raise SystemExit(
                "publish-testpypi always targets testpypi; run tools/pypi_publish.py "
                "directly to publish to another repository"
            )
        return [
            _uv_python(
                "tools/pypi_publish.py",
                "--repo",
                "testpypi",
                "--dist",
                "both",
                "--verbose",
                "--git-reset-on-failure",
                "--no-pypirc-check",
                "--build-only",
                *args,
            )
        ]

    if command in {"badge", "guard"}:
        defaults = ["--changed-only", "--require-fresh-xml"]
        return [_uv_python("tools/coverage_badge_guard.py", *defaults, *args)]

    if command == "docs":
        return [
            _uv_python("tools/sync_docs_source.py", "--apply", "--delete"),
            _uv_python("tools/sync_docs_source.py", "--verify-target-integrity"),
        ]

    if command == "clean":
        return [_uv_python("tools/clean_local_artifacts.py", *args)]

    if command in {"scope", "scope-guard"}:
        # Scope inspection must work with broken project metadata and must not
        # synchronize an environment another validation session may be using.
        return [
            [
                *UV_RUN,
                "--no-project",
                "--no-sync",
                "python",
                "tools/worktree_scope_guard.py",
                *args,
            ]
        ]

    if command in {"task-worktree", "worktree"}:
        if not args:
            raise SystemExit(f"{command}: branch name is required")
        return [_uv_python("tools/task_worktree.py", *args)]

    if command == "skills":
        skills, extras = _split_leading_values(args, command_name=command)
        return [
            ["python3", "tools/sync_agent_skills.py", "--skills", *skills, *extras],
            [
                "python3",
                "tools/codex_skills.py",
                "--root",
                ".codex/skills",
                "validate",
                "--strict",
            ],
            ["python3", "tools/codex_skills.py", "--root", ".codex/skills", "generate"],
            ["python3", "tools/agent_skill_catalog.py", "--apply"],
            ["python3", "tools/generate_skill_badges.py"],
            [
                "python3",
                "tools/agent_skill_quality_guard.py",
                "--roots",
                ".claude/skills",
                ".codex/skills",
                "--fail-on",
                "high",
            ],
            [
                "python3",
                "tools/skill_security_scan.py",
                "--roots",
                ".claude/skills",
                ".codex/skills",
                "--fail-on",
                "critical",
            ],
        ]

    raise SystemExit(f"unknown shortcut: {command}")


def _usage() -> str:
    return """Usage:
  ./dev [--print-only] [--raw-output|--compact-output] [--summary-lines N] impact [impact_validate args]
  ./dev [--print-only] [--raw-output|--compact-output] [--summary-lines N] bugfix [changed-file args]
  ./dev [--print-only] [--raw-output|--compact-output] [--summary-lines N] test [pytest args]
  ./dev [--print-only] [--raw-output|--compact-output] [--summary-lines N] lint|ruff [ruff args]
  ./dev [--print-only] [--raw-output|--compact-output] [--summary-lines N] regress [ga_regression_selector args]
  ./dev [--print-only] [--raw-output|--compact-output] [--summary-lines N] robust [robustness_matrix args]
  ./dev [--print-only] [--raw-output|--compact-output] [--summary-lines N] parallel-stage [parallel_stage args]
  ./dev [--print-only] [--raw-output|--compact-output] [--summary-lines N] app-contracts [app_contract_matrix args]
  ./dev [--print-only] [--raw-output|--compact-output] [--summary-lines N] builtin-app-tests [builtin_app_tests args]
  ./dev [--print-only] [--raw-output|--compact-output] [--summary-lines N] maintenance [maintenance_dashboard args]
  ./dev [--print-only] [--raw-output|--compact-output] [--summary-lines N] warnings [validation_warning_report args]
  ./dev [--print-only] [--raw-output|--compact-output] [--summary-lines N] memory [maintenance_memory args]
  ./dev [--print-only] [--raw-output|--compact-output] [--summary-lines N] audit [agilab_audit args]
  ./dev [--print-only] [--raw-output|--compact-output] [--summary-lines N] audit-quality [audit_quality_evaluator args|audit.md]
  ./dev [--print-only] [--raw-output|--compact-output] [--summary-lines N] audit-preflight
  ./dev actions [name] [options]   List local jobs or run one. Package jobs build and verify only.
  ./dev [--print-only] ci [--no-sync] [workflow args]
  ./dev [--print-only] [--raw-output|--compact-output] [--summary-lines N] flow|profile <profile> [profile...] [workflow args]
  ./dev [--print-only] [--raw-output|--compact-output] [--summary-lines N] ui-flow [workflow-parity changed-file args]
  ./dev [--print-only] [--raw-output|--compact-output] [--summary-lines N] perf-startup [perf_smoke args]
  ./dev [--print-only] [--raw-output|--compact-output] [--summary-lines N] worker-reuse [worker_env_reuse args]
  ./dev [--print-only] [--raw-output|--compact-output] [--summary-lines N] typing [workflow-parity options]
  ./dev [--print-only] [--raw-output|--compact-output] [--summary-lines N] release [--release-mode MODE] [--impact-base-ref REF] [impact_validate args]
  ./dev [--print-only] [--raw-output|--compact-output] [--summary-lines N] publish-testpypi [pypi_publish args]
  ./dev [--print-only] [--raw-output|--compact-output] [--summary-lines N] badge|guard [coverage_badge_guard args]
  ./dev [--print-only] [--raw-output|--compact-output] [--summary-lines N] docs
  ./dev [--print-only] [--raw-output|--compact-output] [--summary-lines N] clean [--apply]
  ./dev [--print-only] [--raw-output|--compact-output] [--summary-lines N] scope [worktree_scope_guard args]
  ./dev [--print-only] [--raw-output|--compact-output] [--summary-lines N] task-worktree <branch> [task_worktree args]
  ./dev [--print-only] [--raw-output|--compact-output] [--summary-lines N] skills <skill> [skill...]

Output:
  Default execution captures stdout/stderr, writes the full stream under reports/dev-logs/,
  and prints a bounded signal summary to stderr. Use --raw-output, or set
  AGILAB_DEV_OUTPUT=raw, for the old streaming behavior.

High-frequency mappings:
  impact    -> Analyze changed files and list the required local validations; defaults to --staged.
  bugfix    -> Run impact triage, then run the GA-selected fast regression subset; defaults to --staged.
  test      -> Run targeted pytest with -q and repo-wide coverage disabled, while keeping all extra pytest arguments.
  lint      -> Run Ruff through the repo dev extra on the default clean guardrail slice; pass paths for custom scope.
  regress   -> Use the GA regression selector on staged files and run the selected pytest subset.
  robust    -> Run P0 fail-closed scenarios; use --profile p1-recovery or all for recovery evidence.
  parallel-stage -> Create or validate a function + split rule + reducer contract for parallel execution.
  app-contracts -> Check built-in app, PyPI package, app catalog, and public-doc alignment.
  builtin-app-tests -> Run built-in app tests inside each app's own uv project environment.
  maintenance -> Report extension contracts, ADRs, docs drift, app/package contracts, evidence docs, release friction, TODO hotspots, generated artifacts, and coverage signals.
  warnings  -> Summarize warning signals from local validation logs and robot artifacts; pass --strict to fail on unapproved warnings.
  memory    -> Check path-scoped maintenance memory notes for source drift.
  audit     -> Audit local AGILAB worktrees, release proof, docs mirror, PyPI projects, and latest release truth.
  audit-quality -> Score a Markdown AGILAB audit, or print the deep-audit preflight when no file is provided.
  audit-preflight -> Print the mandatory architecture-foundation preflight for deep AGILAB audits.
  ci        -> Run current-host portable guards, including public docs integrity; heavy qualification is opt-in.
  flow      -> Run one or more workflow_parity profiles with repeated --profile flags. Cache-safe profiles reuse successful local results automatically.
  ui-flow   -> Select the minimal UI robot workflow profiles from changed files.
  perf-startup -> Measure startup-sensitive AGILAB import paths with perf_smoke.
  worker-reuse -> Compare worker manifest fingerprints against a deployed-env reuse marker.
  typing    -> Run the forward shared-core ty typing profile. Mypy remains the curated temporary release guard under shared-core-typing.
  release-tag -> Validate portable coverage with --check-only or sign a local <tag>. Recheck existing results with --receipt PATH.
  release   -> Run local release guards: AGILAB audit/review, impact, generated PyPI plan, release cadence, PyPI project preflight, trusted publisher contract, Ruff availability, built-in app tests, docs, dependency policy, typing, and badge freshness. Pass --release-mode hotfix and --impact-base-ref <tag> for same-day hotfixes.
  publish-testpypi -> Rehearse a unified TestPyPI version locally with --build-only. No uploads.
  badge     -> Run the explicit release/pre-release coverage badge freshness guard.
  docs      -> Refresh and verify this checkout's public documentation integrity stamp.
  clean     -> Dry-run cleanup of ignored local build/lib duplicate-source trees; pass --apply to remove them.
  scope     -> Group dirty tracked and untracked files by review scope and fail when unrelated scopes are mixed.
  task-worktree -> Create a clean sibling git worktree for an isolated task branch.
  skills    -> Sync repo skills from Claude to Codex, validate, regenerate indexes/catalog/badges, and scan skill quality/security risk.
"""


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    print_only = False
    raw_output = os.environ.get("AGILAB_DEV_OUTPUT", "").strip().lower() == "raw"
    summary_lines = _parse_positive_int(
        os.environ.get("AGILAB_DEV_SUMMARY_LINES", str(DEFAULT_SUMMARY_LINES)),
        option="AGILAB_DEV_SUMMARY_LINES",
    )
    if "--print-only" in args:
        print_only = True
        args = [item for item in args if item != "--print-only"]
    if "--raw-output" in args:
        raw_output = True
        args = [item for item in args if item != "--raw-output"]
    if "--compact-output" in args:
        raw_output = False
        args = [item for item in args if item != "--compact-output"]
    if "--summary-lines" in args or any(
        item.startswith("--summary-lines=") for item in args
    ):
        summary_lines = _parse_positive_int(
            _pop_global_option(args, "--summary-lines"),
            option="--summary-lines",
        )

    if not args or args[0] in {"help", "-h", "--help"}:
        print(_usage())
        return 0

    # A successful help screen contains no log signals for the compact renderer.
    if args[0] == "actions" and (len(args) == 1 or {"-h", "--help"}.intersection(args)):
        raw_output = True
    commands = planned_commands(args)
    aggregate_returncode = 0
    keep_going = args[0] == "test" and len(commands) > 1
    with _execution_env(args[0]) as execution_env:
        for command in commands:
            output = sys.stdout if print_only else sys.stderr
            print(shlex.join(command), file=output, flush=True)
            if print_only:
                continue
            if raw_output:
                completed = subprocess.run(
                    command, cwd=ROOT, env=execution_env, check=False
                )
                returncode = completed.returncode
            else:
                returncode = _run_compact(
                    command,
                    max_lines=summary_lines,
                    env=execution_env,
                )
            if returncode:
                if not keep_going:
                    return returncode
                aggregate_returncode = returncode
    return aggregate_returncode


if __name__ == "__main__":
    raise SystemExit(main())
