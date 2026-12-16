"""Package the verified public Sphinx build for a separately approved Pages deployment."""

from pathlib import Path
import subprocess
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[2]
SITE = ROOT / "docs/html"
OUTPUT = ROOT / "reports/agilab-pages.zip"


def clean_source() -> str:
    def git(*args: str) -> str:
        return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()

    if git("status", "--porcelain", "--untracked-files=normal"):
        raise ValueError(
            "Build Pages from a clean checkout of the intended main commit."
        )
    return git("rev-parse", "--verify", "HEAD^{commit}")


def package_site(source: Path, output: Path, commit: str) -> str:
    import hashlib

    if source.resolve() != source or not (source / "index.html").is_file():
        raise ValueError("Expected a local Sphinx build with index.html")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        target = Path(temp) / output.name
        with ZipFile(target, "x", ZIP_DEFLATED) as archive:
            archive.comment = commit.encode("ascii")
            for path in sorted(source.rglob("*")):
                relative = path.relative_to(source)
                if path.is_symlink() or path.resolve() != path:
                    raise ValueError(f"Redirected site entry: {relative}")
                if path.is_dir() or any(
                    name.startswith(".") for name in relative.parts
                ):
                    continue
                if not path.is_file() or "\\" in relative.as_posix():
                    raise ValueError(f"Invalid site entry: {relative}")
                archive.write(path, relative.as_posix())
        with ZipFile(target) as archive:
            if archive.testzip() is not None or not archive.read("index.html").strip():
                raise ValueError("Invalid Pages archive")
        with target.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        target.replace(output)
    return digest


def main() -> None:
    import argparse
    import sys

    from tools.workflow_parity import main as run_profiles

    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--receipt", action="append", default=[])
    args = parser.parse_args()
    evidence = [f"--local-validation-receipt={path}" for path in args.receipt]
    commit = clean_source()
    rc = run_profiles(
        ["--profile", "docs-guard", "--profile", "docs", "--no-result-cache"]
    )
    if rc:
        raise SystemExit(rc)
    subprocess.run(
        [
            sys.executable,
            "tools/release_proof_report.py",
            "--check",
            "--check-github-runs",
            "--compact",
            *evidence,
        ],
        cwd=ROOT,
        check=True,
    )
    if clean_source() != commit:
        raise ValueError("The source changed during the Pages build")
    digest = package_site(SITE, OUTPUT, commit)
    print(
        f"Prepared {OUTPUT} for {commit} with SHA-256 {digest}. Nothing was uploaded."
    )


if __name__ == "__main__":
    main()
