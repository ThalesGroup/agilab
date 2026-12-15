"""Run portable release suites locally and bind the result to a signed tag.

Only the maintainer's compact declaration is public. The full receipt, which
includes local paths, command arguments and environment details, stays local.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from tools.release.release_tag_guard import is_release_version_tag, validate_release_tag

ROOT = Path(__file__).resolve().parents[2]
PROFILES = ("agi-env", "agi-gui", "agi-core-combined")
MARKER = "AGILAB-Local-Validation:"
RECEIPT = Path("reports/local-validation/agilab-release-coverage.json")


def git(*args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()


def clean_head() -> str:
    if git(
        "status", "--porcelain", "--untracked-files=normal", "--ignore-submodules=none"
    ):
        raise ValueError(
            "Run local release validation in a clean checkout of the candidate."
        )
    return git("rev-parse", "--verify", "HEAD^{commit}")


def declaration(commit: str, receipt_digest: str) -> str:
    return f"{MARKER} v1 {commit} {','.join(PROFILES)} passed sha256={receipt_digest}"


def prepare(tag: str | None, receipt: Path | None) -> None:
    """Sign the tested commit, without publishing or replacing any tag."""
    from tools.testing.local_validation_receipt import verify_receipt

    if tag is not None and not is_release_version_tag(tag):
        raise ValueError("Expected a release tag such as v2026.12.15_1.")
    head = clean_head()
    if tag and git("tag", "--list", tag):
        raise ValueError("Tag already exists. Use the next unused release attempt.")
    if receipt is None:
        receipt = ROOT / RECEIPT
        subprocess.run(
            [
                sys.executable,
                "-m",
                "tools.workflow_parity",
                *(value for profile in PROFILES for value in ("--profile", profile)),
                "--receipt",
                str(receipt),
            ],
            cwd=ROOT,
            check=True,
        )
    if receipt.is_symlink() or not receipt.is_file():
        raise ValueError("Expected a local validation receipt file.")
    data = receipt.read_bytes()
    receipt_digest = hashlib.sha256(data).hexdigest()
    report = verify_receipt(receipt, root=ROOT, expected_sha256=receipt_digest)
    if report["status"] != "passed":
        raise ValueError("Local verification failed: " + ", ".join(report["failures"]))
    if json.loads(data)["source"]["head"] != head or clean_head() != head:
        raise ValueError("The tested commit must match the clean checkout.")
    if any(report["profiles"].get(name) != "passed" for name in PROFILES):
        raise ValueError(f"Local validation requires all of {', '.join(PROFILES)}.")
    if tag is None:
        print(
            f"Verified the portable suites for {head}. No tag created. Receipt: {receipt}"
        )
        return
    message = f"AGILAB {tag}\n\n{declaration(head, receipt_digest)}"
    subprocess.run(["git", "tag", "-s", "-m", message, tag, head], cwd=ROOT, check=True)
    print(f"Signed {tag} locally at {head}. No tag was pushed.")


def verified_local_tag(tag: str, commit: str) -> bool:
    """Only a GitHub-verified declaration on this exact tag can replace these suites."""
    tag = validate_release_tag(ROOT, tag, commit)["release_tag"]
    oid = git("rev-parse", "--verify", f"refs/tags/{tag}")
    if oid == commit:  # Existing lightweight release tag.
        return False
    raw = subprocess.check_output(["git", "cat-file", "tag", oid], cwd=ROOT, text=True)
    if MARKER not in raw:
        return False
    if not is_release_version_tag(tag):
        raise ValueError("Local validation requires a protected release tag.")
    # Only a dispatch on the protected release tag can use the declaration.
    # A branch dispatch targeting the same commit still runs hosted coverage.
    if (
        os.getenv("GITHUB_REF") != f"refs/tags/{tag}"
        or os.getenv("GITHUB_REF_PROTECTED") != "true"
    ):
        return False

    def github(path: str) -> dict:
        return json.loads(
            subprocess.check_output(
                ["gh", "api", f"repos/ThalesGroup/agilab/git/{path}"],
                cwd=ROOT,
            )
        )

    ref = github(f"ref/tags/{tag}")
    if ref["ref"] != f"refs/tags/{tag}" or ref["object"]["sha"] != oid:
        raise ValueError("The protected tag object changed after checkout.")
    info = github(f"tags/{oid}")
    verification = info["verification"]
    signed = verification.get("payload") or ""
    if (
        info["sha"] != oid
        or info["tag"] != tag
        or info["object"]["sha"] != commit
        or info["object"]["type"] != "commit"
        or verification["verified"] is not True
        or verification["reason"] != "valid"
        or not signed.startswith(f"object {commit}\ntype commit\ntag {tag}\n")
        or not verification.get("signature")
        or raw != signed + verification["signature"]
    ):
        raise ValueError(
            "Local validation requires a verified signature on this release tag."
        )
    prefix = declaration(commit, "")
    claims = [line for line in signed.splitlines() if MARKER in line]
    if len(claims) != 1 or not re.fullmatch(
        re.escape(prefix) + "[0-9a-f]{64}", claims[0]
    ):
        raise ValueError("Invalid signed local release validation declaration.")
    print(claims[0])
    return True


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    start = commands.add_parser(
        "prepare", help="Run local suites and sign a local release tag."
    )
    target = start.add_mutually_exclusive_group(required=True)
    target.add_argument("tag", nargs="?")
    target.add_argument(
        "--check-only", action="store_true", help="Validate without creating a tag."
    )
    start.add_argument(
        "--receipt",
        type=Path,
        help="Recheck an existing receipt instead of running the suites.",
    )
    check = commands.add_parser(
        "verify", help="Verify the signed declaration during publication."
    )
    check.add_argument("--tag", required=True)
    check.add_argument("--expected-commit", required=True)
    check.add_argument("--github-output", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.command == "prepare":
            prepare(args.tag, args.receipt)
        else:
            local = verified_local_tag(args.tag, args.expected_commit)
            with args.github_output.open("a", encoding="utf-8") as output:
                print(
                    "portable_validated=" + ("true" if local else "false"), file=output
                )
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        subprocess.CalledProcessError,
    ) as exc:
        parser.exit(1, f"Release validation failed: {exc}\n")


if __name__ == "__main__":
    main()
