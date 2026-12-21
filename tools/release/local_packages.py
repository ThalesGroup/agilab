"""Build the release plan from tracked files into a fresh, private local directory."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import tomllib

from packaging.version import Version

from tools.release_artifact_manifest import build_manifest, write_manifests
from tools.release_plan import _split_filter_values, release_plan
from tools.release.release_tag_guard import validate_release_tag

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUTPUT = ROOT / "reports" / "agilab-local-distributions"


def copy_sources(root: Path, destination: Path) -> None:
    """Include current tracked edits, never ambient apps, build products or credentials."""
    paths = subprocess.check_output(["git", "ls-files", "-z", "--cached"], cwd=root)
    deleted = set(
        subprocess.check_output(["git", "ls-files", "-z", "--deleted"], cwd=root).split(
            b"\0"
        )
    )
    for raw in paths.split(b"\0"):
        if not raw or raw in deleted:
            continue
        path = root / os.fsdecode(raw)
        if path.resolve() != path or not path.is_file():
            raise ValueError(f"Missing or redirected tracked source: {path}")
        target = destination / path.relative_to(root)
        target.parent.mkdir(parents=True, exist_ok=True)
        with path.open("rb") as stream:
            if stream.read(80).startswith(
                b"version https://git-lfs.github.com/spec/v1\n"
            ):
                raise ValueError(
                    f"Materialize the tracked Git LFS file before building: {path}"
                )
            stream.seek(0)
            with target.open("xb") as destination_stream:
                shutil.copyfileobj(stream, destination_stream)
        shutil.copymode(path, target)


def verify(project: Path, output: Path, entry: dict[str, str]) -> None:
    package = entry["package"]
    artifacts = build_manifest(
        output, package=package, artifact_policy=entry["artifact_policy"]
    )
    version = Version(
        tomllib.loads((project / "pyproject.toml").read_text())["project"]["version"]
    )
    expected = (
        ["wheel"] if entry["artifact_policy"] == "wheel-only" else ["sdist", "wheel"]
    )
    if sorted(item.kind for item in artifacts) != expected or any(
        Version(item.version) != version for item in artifacts
    ):
        raise ValueError(f"Unexpected distributions for {package} {version}")
    subprocess.run(
        [
            sys.executable,
            "-m",
            "twine",
            "check",
            "--strict",
            *(str(output / item.filename) for item in artifacts),
        ],
        check=True,
    )
    write_manifests(artifacts, output_dir=output, output_prefix=package)


def prepare(
    packages: list[str] | None,
    output: Path,
    *,
    root: Path = ROOT,
    roles: list[str] | None = None,
    impact_base_ref: str | None = None,
    tag: str | None = None,
) -> None:
    def checked_head(work: Path | None = None) -> str:
        # Expand untracked directories so a new output parent cannot hide a
        # sibling. Only untracked descendants of this exact build are ours.
        owned = None
        if work is not None and work.is_relative_to(root.resolve()):
            relative = work.relative_to(root.resolve()).as_posix()
            owned = b"?? " + os.fsencode(relative) + b"/"
        status = subprocess.check_output(
            ["git", "status", "--porcelain", "-z", "--untracked-files=all"], cwd=root
        )
        for entry in status.split(b"\0"):
            if entry and (owned is None or not entry.startswith(owned)):
                raise ValueError("Tagged builds require a clean checkout.")
        return subprocess.check_output(
            ["git", "rev-parse", "--verify", "HEAD^{commit}"], cwd=root, text=True
        ).strip()

    if tag:
        head = checked_head()
        validate_release_tag(root, tag, head)
    plan = release_plan(
        package_names=packages,
        roles=roles,
        impact_base_ref=impact_base_ref,
        repo_root=root,
    )
    entries = list(plan["library_matrix"])
    if plan["umbrella_selected"] == "true":
        entries.append(plan["umbrella_package"])
    if not entries:
        raise ValueError("No packages selected")
    output = output.absolute()
    if output.exists() or output.is_symlink():
        raise FileExistsError(f"Choose an unused output directory: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        dir=output.parent, prefix=".agilab-build-"
    ) as work:
        workspace = Path(work).resolve()
        source, staging = workspace / "source", workspace / "verified"
        copy_sources(root, source)
        for entry in entries:
            project = source / entry["project"]
            target = staging / entry["package"]
            command = [
                "uv",
                "--preview-features",
                "extra-build-dependencies",
                "build",
                "--project",
                str(project),
                "--out-dir",
                str(target),
            ]
            if entry["artifact_policy"] == "wheel-only":
                command.append("--wheel")
            subprocess.run(command, cwd=project, check=True)
            verify(project, target, entry)
        if tag:
            if checked_head(workspace) != head:
                raise ValueError("The release source changed during the build.")
            validate_release_tag(root, tag, head)
        staging.rename(output)
    print(
        f"Built and checked {len(entries)} local packages in {output}. Nothing was uploaded."
    )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument(
        "--package",
        "--packages",
        action="append",
        default=[],
        help="Repeat to limit the release plan.",
    )
    parser.add_argument("--roles", action="append", default=[])
    parser.add_argument("--impact-base-ref")
    parser.add_argument(
        "--tag", help="Require an existing tag on the current clean commit."
    )
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    return parser.parse_args(argv)


def main() -> None:
    args = parse_args()
    prepare(
        _split_filter_values(args.package),
        args.output,
        roles=_split_filter_values(args.roles),
        impact_base_ref=args.impact_base_ref,
        tag=args.tag,
    )


if __name__ == "__main__":
    main()
