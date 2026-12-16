"""Local replacements for AGILAB jobs. No dispatch or package upload."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import xml.etree.ElementTree as ET

from tools import workflow_parity as parity

UV = ["uv", "--preview-features", "extra-build-dependencies", "run"]
PY = [sys.executable]
PROFILES = {
    "ci": [
        "local-guardrails",
        "guardrails-extended",
        "base-python-compat",
        "public-install",
    ],
    "coverage": ["coverage"],
    "docs-source-guard": ["docs-guard"],
    "root-test-suite": ["root-tests", "setuptools-native"],
    "ui-robot-matrix": ["ui-robot-matrix"],
    "ci-tool-lock-integrity": ["ci-tool-lock-integrity"],
}
PACKAGES = ("pypi-publish", "test-pypi-publish")
POLARS = "agilab-polars-2-runtime-qualification"
WINDOWS = "windows-core-tests"
LABEL = "ensure-roadmap-label"
PENDING = "pypi-pending-trusted-publisher"
RETENTION = "pypi-release-retention"
ACTIONS = (
    "docs-publish",
    *PROFILES,
    *PACKAGES,
    POLARS,
    WINDOWS,
    LABEL,
    PENDING,
    RETENTION,
)
JUNCTION = "test_cached_dataset_rejects_junction_before_target_reads"
TOOL_SMOKES = {
    "ci-publish": "import packaging, tomlkit, twine, yaml, tools.pypi_publish",
    "ci-pypi-web": "import packaging, requests, tools.pypi_pending_trusted_publisher, tools.pypi_release_retention",
    "ci-hf-release": "import click, huggingface_hub, packaging, tomlkit, tools.hf_space_release_sync, tools.pypi_publish",
    "ci-free-threaded-coverage": "import coverage; assert coverage.__version__ == '7.16.1'",
}


def locked_smokes() -> list[list[str]]:
    commands = []
    for lock, smoke in TOOL_SMOKES.items():
        version = "3.14t" if lock == "ci-free-threaded-coverage" else "3.13"
        script = "import os; os.environ['PIP_NO_INDEX']='1'; " + smoke
        if lock == "ci-publish":
            script += "; import runpy; runpy.run_module('tools.testing.pypi_metadata_smoke', run_name='__main__')"
        elif lock == "ci-pypi-web":
            script += (
                "; import subprocess,sys; subprocess.run([sys.executable,"
                "'tools/pypi_release_retention.py','--help'],check=True)"
            )
        commands.append(
            [
                *UV,
                "--no-project",
                "--python",
                version,
                "--with",
                "uv==0.10.7",
                "python",
                "tools/setup_locked_python_tools.py",
                "--requirements",
                f".github/requirements/{lock}.txt",
                "--run",
                "python",
                "-c",
                script,
            ]
        )
    return commands


def windows_core() -> int:
    if platform.system() != "Windows" or sys.version_info[:2] != (3, 13):
        raise SystemExit(
            "Windows core qualification requires native Windows and Python 3.13."
        )
    results = Path("test-results")
    results.mkdir(exist_ok=True)
    log = results / "windows-core-tests.txt"
    junit = results / "windows-core-tests.xml"
    junit.unlink(missing_ok=True)
    command = parity._core_tests_profile()[0].argv
    command = [
        *command,
        "--junitxml",
        str(junit),
        "test/test_dag_artifact_execution_contracts.py::" + JUNCTION,
    ]
    start = command.index("run") + 1
    command[start:start] = ["--python", sys.executable, "--with", "pytest-cov"]
    with log.open("wb") as stream:
        tests = subprocess.run(
            command,
            stdout=stream,
            stderr=subprocess.STDOUT,
            env={
                **os.environ,
                "AGILAB_DISABLE_BACKGROUND_SERVICES": "1",
                "OPENAI_API_KEY": "sk-test-windows-core-000000000000",
            },
        )
    audit = subprocess.run(
        [
            *PY,
            "tools/validation_warning_report.py",
            str(log),
            "--strict",
            "--output",
            str(results / "windows-core-warning-report.json"),
        ]
    )
    if tests.returncode or audit.returncode:
        return tests.returncode or audit.returncode
    cases = [
        case
        for case in ET.parse(junit).iter("testcase")
        if case.get("name") == JUNCTION
    ]
    if len(cases) != 1 or any(
        cases[0].find(tag) is not None for tag in ("skipped", "failure", "error")
    ):
        raise SystemExit("Windows junction regression did not pass.")
    return 0


def plan(action: str, tokens: list[str]) -> list[list[str]]:
    parser = argparse.ArgumentParser(prog=f"./dev actions {action}", allow_abbrev=False)
    if action == "docs-publish":
        return [[*PY, "-m", "tools.release.local_pages", *tokens]]
    if action in PACKAGES:
        from tools.release.local_packages import parse_args

        parse_args(tokens)
        return [[*PY, "-m", "tools.release.local_packages", *tokens]]
    if action == RETENTION:
        parser.add_argument("--delete-release", action="append", required=True)
        args = parser.parse_args(tokens)
        return [
            [
                *PY,
                "tools/pypi_release_retention.py",
                "--dry-run",
                "--json",
                *("--delete-release=" + item for item in args.delete_release),
            ]
        ]
    if action == PENDING:
        parser.add_argument("--project-name", required=True)
        parser.add_argument("--environment", required=True)
        args = parser.parse_args(tokens)
        if any(
            not re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9._-]*[a-zA-Z0-9])?", value)
            for value in (args.project_name, args.environment)
        ):
            parser.error("Invalid project name or environment")
        return [
            [
                *PY,
                "tools/pypi_pending_trusted_publisher.py",
                "--repo",
                "pypi",
                "--project-name",
                args.project_name,
                "--environment",
                args.environment,
                "--dry-run",
                "--json",
            ]
        ]
    if action == LABEL:
        parser.add_argument("--apply", action="store_true")
        if not parser.parse_args(tokens).apply:
            return [
                [
                    "gh",
                    "label",
                    "list",
                    "--repo",
                    "ThalesGroup/agilab",
                    "--search",
                    "roadmap",
                ]
            ]
        return [
            [
                "gh",
                "label",
                "create",
                "roadmap",
                "--force",
                "--repo",
                "ThalesGroup/agilab",
                "--color",
                "0E8A16",
                "--description",
                "Roadmap votes and roadmap-planning issues",
            ]
        ]
    if action == POLARS:
        parser.parse_args(tokens)
        return [
            [
                *UV,
                "--isolated",
                "--no-project",
                "--python",
                minor,
                "python",
                "-m",
                "tools.workflow_parity",
                "--profile",
                "polars-2-runtime",
            ]
            for minor in ("3.12", "3.13", "3.14")
        ]
    parser.add_argument("--receipt")
    if action == "ci-tool-lock-integrity":
        parser.add_argument(
            "--audit",
            action="store_true",
            help="Include Linux x86_64 audit and locked installs.",
        )
    args = parser.parse_args(tokens)
    profiles = list(PROFILES[action])
    if getattr(args, "audit", False):
        profiles.append("ci-tool-lock-audit")
    commands = [
        [
            *PY,
            "-m",
            "tools.workflow_parity",
            *(part for profile in profiles for part in ("--profile", profile)),
            *(["--receipt", args.receipt] if args.receipt else []),
        ]
    ]
    if action == "ci":
        commands.append([*PY, "tools/hf_space_smoke.py", "--json"])
    if "ci-tool-lock-audit" in profiles:
        commands.extend(locked_smokes())
    return commands


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("action", choices=ACTIONS, nargs="?")
    parser.add_argument("options", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    if not args.action:
        parser.print_help()
        return 0
    if args.action == WINDOWS:
        if args.options:
            parser.error("Windows qualification does not accept additional arguments")
        return windows_core()
    for command in plan(args.action, args.options):
        result = subprocess.run(command, cwd=parity.REPO_ROOT)
        if result.returncode:
            return result.returncode
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
