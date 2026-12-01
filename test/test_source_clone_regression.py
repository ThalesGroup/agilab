from __future__ import annotations

import hashlib
import json
import importlib.util
import os
import re
import stat
import subprocess
import sys
import shutil
import tempfile
from contextlib import contextmanager
from collections.abc import Iterator, Mapping
from pathlib import Path

import pytest

from agilab.security.secret_uri import redact_text


ROOT = Path(__file__).resolve().parents[1]
RELEASE_PROOF_ENV = "AGILAB_RUN_RELEASE_PROOF_SLOW"
UV_PYTHON_SELECTOR = ("AGILAB_RELEASE_PROOF_PYTHON", "AGILAB_SOURCE_CLONE_PYTHON")
CLONE_PROOF_DIAGNOSTIC_TAIL_LINES = 40
CLONE_PROOF_DIAGNOSTIC_TAIL_CHARS = 4_000
CLONE_PROOF_FAILED_STEP_CHARS = 160
GIT_LFS_POINTER_VERSION = b"version https://git-lfs.github.com/spec/v1"
GIT_LFS_POINTER_MAX_BYTES = 1024
GIT_LFS_POINTER_PATTERN = re.compile(
    re.escape(GIT_LFS_POINTER_VERSION) + rb"\noid sha256:([0-9a-f]{64})\nsize (0|[1-9][0-9]*)\n"
)
GIT_LFS_PAYLOAD_BLOCK_BYTES = 1024 * 1024
CLONE_UV_ENV_RESET_KEYS = (
    "VIRTUAL_ENV", "UV_PROJECT_ENVIRONMENT", "UV_RUN_RECURSION_DEPTH",
    "UV_FIND_LINKS", "UV_NO_INDEX", "UV_OFFLINE", "UV_INDEX",
    "UV_DEFAULT_INDEX", "UV_INDEX_URL", "UV_EXTRA_INDEX_URL",
)


def _uv_python_args() -> tuple[str, ...]:
    for env_key in UV_PYTHON_SELECTOR:
        if explicit := os.environ.get(env_key):
            return ("--python", explicit)

    if sys.version_info[:2] <= (3, 13):
        return ("--python", str(sys.executable))

    for minor in (13, 12, 11):
        which_candidate = shutil.which(f"python3.{minor}")
        if which_candidate:
            return ("--python", which_candidate)

    return ("--python", str(sys.executable))


def _prepare_clone_proof_home(home_root: Path) -> Path:
    """Pin nested AGILAB installs to the interpreter running the proof."""

    python_version = f"{sys.version_info.major}.{sys.version_info.minor}"
    env_file = home_root / ".agilab" / ".env"
    env_file.parent.mkdir(parents=True, exist_ok=True)
    env_file.write_text(
        "AGI_PYTHON_VERSION=" + json.dumps(python_version) + "\n"
        "AGI_PYTHON_UV_SPEC=" + json.dumps(sys.executable) + "\n"
        # These release proofs download dependencies; offline qualification is separate.
        'AGI_INTERNET_ON="1"\n',
        encoding="utf-8",
    )
    return home_root


def _load_module(path: Path, name: str):
    sys.modules.pop(name, None)
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_clone_proof_online_home_preserves_the_callers_offline_home(
    tmp_path: Path, monkeypatch,
) -> None:
    import tomllib

    caller_home = tmp_path / "caller-home"
    caller_env = caller_home / ".agilab/.env"
    caller_env.parent.mkdir(parents=True)
    caller_env.write_text('AGI_INTERNET_ON="0"\n')
    monkeypatch.setenv("HOME", str(caller_home))
    proof_home = _prepare_clone_proof_home(tmp_path / "proof-home")
    proof_env = tomllib.loads((proof_home / ".agilab/.env").read_text())
    assert proof_env["AGI_INTERNET_ON"] == "1"
    assert os.environ["HOME"] == str(caller_home)
    assert caller_env.read_text() == 'AGI_INTERNET_ON="0"\n'


def _is_git_lfs_pointer_file(path: Path) -> bool:
    """Recognize the version prefix so malformed pointers remain unresolved."""
    try:
        with path.open("rb", buffering=0) as pointer:
            return pointer.read(len(GIT_LFS_POINTER_VERSION)) == GIT_LFS_POINTER_VERSION
    except OSError:
        return False


def _read_git_lfs_pointer(path: Path) -> tuple[str, int] | None:
    """Read the SHA-256 and byte count from a regular, extension-free v1 pointer."""
    if path.is_symlink():
        return None
    with path.open("rb", buffering=0) as pointer:
        contents = pointer.read(GIT_LFS_POINTER_MAX_BYTES + 1)
    if len(contents) >= GIT_LFS_POINTER_MAX_BYTES:
        return None
    match = GIT_LFS_POINTER_PATTERN.fullmatch(contents)
    if match is None:
        return None
    oid, size = match.groups()
    return oid.decode("ascii"), int(size)


def _clone_unresolved_dataset_pointers(clone_root: Path) -> list[Path]:
    """Return unresolved LFS pointer dataset payloads in the clone."""
    unresolved: list[Path] = []
    for candidate in sorted(clone_root.rglob("*_worker/dataset.7z")):
        if not candidate.is_file():
            continue
        if _is_git_lfs_pointer_file(candidate):
            unresolved.append(candidate)
    return unresolved


def _copy_materialized_dataset_payloads_from_parent(
    clone_root: Path,
    unresolved: list[Path],
) -> None:
    """Recover nested local clones when git-lfs leaves pointers behind."""
    for target in unresolved:
        source = ROOT / target.relative_to(clone_root)
        expected = _read_git_lfs_pointer(target)
        if expected is None or not source.is_file():
            continue
        expected_oid, expected_size = expected

        with source.open("rb") as payload:
            block = payload.read(GIT_LFS_PAYLOAD_BLOCK_BYTES)
            if block.startswith(GIT_LFS_POINTER_VERSION):
                continue

            digest = hashlib.sha256()
            size = 0
            with tempfile.TemporaryDirectory(prefix=".dataset-lfs-", dir=target.parent) as stage:
                staged_payload = Path(stage) / target.name
                with staged_payload.open("wb") as staged:
                    while block:
                        size += len(block)
                        if size > expected_size:
                            break
                        digest.update(block)
                        staged.write(block)
                        block = payload.read(GIT_LFS_PAYLOAD_BLOCK_BYTES)

                if size == expected_size and digest.hexdigest() == expected_oid:
                    source_stat = os.fstat(payload.fileno())
                    os.chmod(staged_payload, stat.S_IMODE(source_stat.st_mode))
                    os.utime(staged_payload, ns=(source_stat.st_atime_ns, source_stat.st_mtime_ns))
                    os.replace(staged_payload, target)


def _materialize_fresh_source_clone(tmp_path: Path) -> Path:
    clone_root = tmp_path / "source-clone"
    clone_root.mkdir()
    clone_proc = subprocess.run(
        ["git", "clone", "--no-local", "--depth", "1", str(ROOT), str(clone_root)],
        check=False,
        capture_output=True,
        text=True,
    )
    if clone_proc.returncode != 0:
        raise AssertionError(
            f"git clone failed while creating fresh source clone: {clone_proc.stderr}"
        )
    lfs_pull = subprocess.run(
        ["git", "-C", str(clone_root), "lfs", "pull"],
        capture_output=True,
        text=True,
    )
    unresolved_before = _clone_unresolved_dataset_pointers(clone_root)
    if unresolved_before:
        _copy_materialized_dataset_payloads_from_parent(clone_root, unresolved_before)
        unresolved_after = _clone_unresolved_dataset_pointers(clone_root)
        if unresolved_after:
            unresolved_report = "\n".join(
                str(path.relative_to(clone_root)) for path in unresolved_after
            )
            stderr = lfs_pull.stderr.strip() if lfs_pull.stderr else ""
            if lfs_pull.returncode == 0:
                stderr = "git lfs pull returned success but payloads are still pointers"
            raise AssertionError(
                "git lfs pull did not materialize packaged dataset payloads; this blocks "
                "full-repo proofs requiring packaged datasets. stderr="
                f"{stderr}\nunresolved_dataset_files:\n{unresolved_report}"
            )

    if lfs_pull.returncode != 0:
        if not (clone_root / ".gitattributes").exists():
            return clone_root

        raise AssertionError(
            "git lfs pull failed for fresh source clone; this blocks "
            "full-repo proofs requiring packaged datasets. stderr="
            f"{lfs_pull.stderr}"
        )
    return clone_root


def test_materialize_fresh_source_clone_keeps_only_the_source_tip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    source_root = tmp_path / "source"
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    subprocess.run(["git", "init", "--quiet", "--template=", str(source_root)], check=True)
    source_git = ["git", "-C", str(source_root)]
    for subject in ("parent", "tip"):
        subprocess.run(
            [*source_git, "-c", "user.name=Release proof fixture",
             "-c", "user.email=release-proof@example.invalid", "commit",
             "--quiet", "--allow-empty", "--no-gpg-sign", "-m", subject],
            check=True,
        )
    source_tip = subprocess.check_output([*source_git, "rev-parse", "HEAD"], text=True).strip()
    monkeypatch.setattr(sys.modules[__name__], "ROOT", source_root)

    clone_root = _materialize_fresh_source_clone(tmp_path)

    clone_state = subprocess.check_output(
        ["git", "-C", str(clone_root), "rev-parse", "--is-shallow-repository", "HEAD"],
        text=True,
    )
    assert clone_state.splitlines() == ["true", source_tip]


def test_materialize_fresh_source_clone_fails_when_lfs_pointer_remains(tmp_path: Path, monkeypatch):
    def _fake_run(cmd, **kwargs):
        if cmd[:2] == ["git", "clone"]:
            assert kwargs["check"] is False
            clone_root = Path(cmd[-1])
            (clone_root / ".gitattributes").write_text("*.7z filter=lfs diff=lfs merge=lfs -text\n", encoding="utf-8")
            dataset = clone_root / "src" / "demo_worker" / "dataset.7z"
            dataset.parent.mkdir(parents=True, exist_ok=True)
            dataset.write_text(
                "\n".join(
                    [
                        "version https://git-lfs.github.com/spec/v1",
                        "oid sha256:0000000000000000000000000000000000000000000000000000000000000000",
                        "size 1024",
                    ]
                ),
                encoding="utf-8",
            )
            return subprocess.CompletedProcess(cmd, returncode=0, stdout="", stderr="")

        if cmd[:3] == ["git", "-C", str(tmp_path / "source-clone")]:
            return subprocess.CompletedProcess(cmd, returncode=0, stdout="", stderr="")

        raise AssertionError(f"unexpected command: {cmd}")

    monkeypatch.setattr(subprocess, "run", _fake_run)

    with pytest.raises(AssertionError, match="payloads are still pointers"):
        _materialize_fresh_source_clone(tmp_path)


@pytest.mark.parametrize(
    "case", ["matching", "wrong-oid", "wrong-size-too-small", "wrong-size-too-large", "duplicate-size"],
)
def test_materialize_fresh_source_clone_recovers_from_parent_payload(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    case: str,
) -> None:
    relative = Path("src") / "demo_worker" / "dataset.7z"
    parent = tmp_path / "parent"
    payload = parent / relative
    payload.parent.mkdir(parents=True)
    payload_bytes = b"7z\xbc\xaf" + b"materialized" * (100 * 1024)
    payload.write_bytes(payload_bytes)
    oid = hashlib.sha256(payload_bytes).hexdigest()
    size = len(payload_bytes)
    if case == "wrong-oid":
        oid = hashlib.sha256(b"another object").hexdigest()
    elif case == "wrong-size-too-small":
        size -= 1
    elif case == "wrong-size-too-large":
        size += 1
    pointer = (
        f"version https://git-lfs.github.com/spec/v1\noid sha256:{oid}\nsize {size}\n"
    ).encode("ascii")
    if case == "duplicate-size":
        pointer += f"size {size}\n".encode("ascii")

    clone_root = tmp_path / "source-clone"
    dataset = clone_root / relative

    def _fake_run(cmd, **kwargs):
        if cmd[:2] == ["git", "clone"]:
            assert kwargs["check"] is False
            assert Path(cmd[-1]) == clone_root
            dataset.parent.mkdir(parents=True, exist_ok=True)
            dataset.write_bytes(pointer)
            return subprocess.CompletedProcess(cmd, returncode=0, stdout="", stderr="")

        if cmd[:3] == ["git", "-C", str(clone_root)]:
            return subprocess.CompletedProcess(cmd, returncode=0, stdout="", stderr="")

        raise AssertionError(f"unexpected command: {cmd}")

    monkeypatch.setattr(sys.modules[__name__], "ROOT", parent)
    monkeypatch.setattr(subprocess, "run", _fake_run)

    if case == "matching":
        assert _materialize_fresh_source_clone(tmp_path) == clone_root
        assert dataset.read_bytes() == payload_bytes
    else:
        with pytest.raises(AssertionError, match="unresolved_dataset_files:") as error:
            _materialize_fresh_source_clone(tmp_path)
        assert str(relative) in str(error.value)
        assert dataset.read_bytes() == pointer
    assert list(dataset.parent.iterdir()) == [dataset]


def _bounded_diagnostic_tail(value: str) -> tuple[str, int, int]:
    lines = redact_text(value).splitlines()
    omitted_lines = max(0, len(lines) - CLONE_PROOF_DIAGNOSTIC_TAIL_LINES)
    tail = "\n".join(lines[-CLONE_PROOF_DIAGNOSTIC_TAIL_LINES:])
    omitted_chars = max(0, len(tail) - CLONE_PROOF_DIAGNOSTIC_TAIL_CHARS)
    if omitted_chars:
        tail = tail[-CLONE_PROOF_DIAGNOSTIC_TAIL_CHARS:]
    return tail, omitted_lines, omitted_chars


def _bounded_failed_step(value: object) -> tuple[str, int]:
    if value is None:
        return "unknown", 0
    normalized = " ".join(redact_text(value).splitlines()).strip() or "unknown"
    omitted_chars = max(0, len(normalized) - CLONE_PROOF_FAILED_STEP_CHARS)
    if omitted_chars:
        normalized = normalized[: CLONE_PROOF_FAILED_STEP_CHARS - 3] + "..."
    return normalized, omitted_chars


def _clone_proof_failure_message(
    completed: subprocess.CompletedProcess[str],
) -> str:
    stdout = completed.stdout or ""
    stderr = completed.stderr or ""
    payload: dict[str, object] | None = None
    try:
        decoded = json.loads(stdout)
    except (json.JSONDecodeError, TypeError):
        decoded = None
    if isinstance(decoded, dict):
        payload = decoded

    failed_step = payload.get("failed_step") if payload else None
    failed_step_label, failed_step_omitted_chars = _bounded_failed_step(failed_step)
    diagnostic = ""
    if payload:
        steps = payload.get("steps")
        if isinstance(steps, list):
            failed_result = next(
                (
                    step
                    for step in steps
                    if isinstance(step, dict)
                    and (
                        step.get("label") == failed_step or step.get("status") == "fail"
                    )
                ),
                None,
            )
            if isinstance(failed_result, dict):
                raw_diagnostic = failed_result.get("diagnostic_tail")
                if isinstance(raw_diagnostic, list):
                    diagnostic = "\n".join(str(line) for line in raw_diagnostic)
                elif isinstance(raw_diagnostic, str):
                    diagnostic = raw_diagnostic

    if not diagnostic:
        diagnostic = stdout
    diagnostic_tail, diagnostic_omitted_lines, diagnostic_omitted_chars = (
        _bounded_diagnostic_tail(diagnostic)
    )
    stderr_tail, stderr_omitted_lines, stderr_omitted_chars = _bounded_diagnostic_tail(
        stderr
    )
    stdout_omitted_lines = max(
        0,
        len(stdout.splitlines()) - CLONE_PROOF_DIAGNOSTIC_TAIL_LINES,
    )
    return (
        "fresh source clone newcomer proof failed "
        f"(exit_code={completed.returncode}, failed_step={failed_step_label}, "
        f"failed_step_omitted_chars={failed_step_omitted_chars}).\n"
        "diagnostic_tail "
        f"(omitted_lines={diagnostic_omitted_lines}, "
        f"omitted_chars={diagnostic_omitted_chars}):\n"
        f"{diagnostic_tail or '<empty>'}\n"
        "stderr_tail "
        f"(omitted_lines={stderr_omitted_lines}, omitted_chars={stderr_omitted_chars}):\n"
        f"{stderr_tail or '<empty>'}\n"
        f"captured_stdout_omitted_lines={stdout_omitted_lines}"
    )


@contextmanager
def _clone_sdk_candidate_environment(
    clone_root: Path,
) -> Iterator[tuple[dict[str, str], dict[str, str]]]:
    """Keep the clone's unpublished SDK wheels alive for both release proofs."""
    builder = _load_module(ROOT / "tools/builtin_app_tests.py", "source_clone_sdk_builder")
    with tempfile.TemporaryDirectory(prefix="source-clone-sdk-") as directory:
        projects = {
            name: clone_root / "src/agilab/core" / name for name in builder.SDK_PACKAGES
        }
        projects["agi-web"] = clone_root / "src/agilab/lib/agi-web"
        build_environment = {
            key: value for key, value in os.environ.items()
            if key not in CLONE_UV_ENV_RESET_KEYS
        }
        build_environment.update(
            UV_INDEX_URL="https://pypi.org/simple", AGI_INTERNET_ON="1",
        )
        wheels, versions = builder.prepare_project_wheels(
            Path(directory), projects, build_environment=build_environment,
        )
        # An explicit registry keeps the SDK resolver online for third-party packages.
        # UV_FIND_LINKS alone intentionally selects its offline wheelhouse mode.
        yield {
            "UV_FIND_LINKS": str(wheels),
            "UV_INDEX_URL": "https://pypi.org/simple",
            "AGI_INTERNET_ON": "1",
        }, versions


@pytest.mark.parametrize("proof_fails", [False, True])
def test_clone_sdk_candidates_remain_alive_until_both_proofs_finish(
    tmp_path: Path, monkeypatch, proof_fails: bool,
) -> None:
    from types import SimpleNamespace

    clone = tmp_path / "fresh-clone"
    sdk_names = ("agi-env", "agi-node", "agi-cluster", "agi-core")
    expected = {"agi-core": "2026.10.10.1", "agi-web": "2026.10.10.1"}
    for key in CLONE_UV_ENV_RESET_KEYS:
        monkeypatch.setenv(key, "1")
    monkeypatch.setenv("AGI_INTERNET_ON", "0")

    def prepare(root: Path, projects: Mapping[str, Path], *, build_environment):
        assert projects == {
            **{name: clone / "src/agilab/core" / name for name in sdk_names},
            "agi-web": clone / "src/agilab/lib/agi-web",
        }
        assert not (set(CLONE_UV_ENV_RESET_KEYS) - {"UV_INDEX_URL"}) & build_environment.keys()
        assert build_environment["UV_INDEX_URL"] == "https://pypi.org/simple"
        assert build_environment["AGI_INTERNET_ON"] == "1"
        wheels = root / "wheels"
        wheels.mkdir()
        for name, version in expected.items():
            (wheels / f"{name.replace('-', '_')}-{version}-py3-none-any.whl").write_text("owned candidate")
        return wheels, expected

    monkeypatch.setattr(
        sys.modules[__name__], "_load_module",
        lambda path, name: SimpleNamespace(
            prepare_project_wheels=prepare, SDK_PACKAGES=sdk_names,
        ),
    )
    wheels = None
    try:
        with _clone_sdk_candidate_environment(clone) as (environment, versions):
            wheels = Path(environment["UV_FIND_LINKS"])
            assert wheels.is_dir()
            assert versions == expected
            assert environment["AGI_INTERNET_ON"] == "1"
            assert environment["UV_INDEX_URL"] == "https://pypi.org/simple"
            # The notebook proof shares this still-live directory after installation.
            assert len(list(wheels.glob("*.whl"))) == len(expected)
            if proof_fails:
                raise RuntimeError("proof failed")
    except RuntimeError:
        assert proof_fails
    assert wheels is not None and not wheels.exists()
    assert all(os.environ[key] == "1" for key in CLONE_UV_ENV_RESET_KEYS)
    assert os.environ["AGI_INTERNET_ON"] == "0"


def _run_clone_newcomer_proof(
    clone_root: Path, *, sdk_environment: Mapping[str, str] | None = None,
) -> dict[str, object]:
    active_app = (
        clone_root / "src" / "agilab" / "apps" / "builtin" / "flight_telemetry_project"
    )
    proof_home = _prepare_clone_proof_home(clone_root / "home")
    env = {
        **os.environ,
        "HOME": str(proof_home),
        "AGILAB_DISABLE_BACKGROUND_SERVICES": "1",
        "OPENAI_API_KEY": "sk-test-source-clone-proof-000000000000",
        "PYTHONUNBUFFERED": "1",
    }
    # A fresh source clone proof must not inherit the caller's active venv.
    # Nested uv commands intentionally choose the clone/app environments.
    for key in CLONE_UV_ENV_RESET_KEYS:
        env.pop(key, None)
    env.update(sdk_environment or {})
    completed = subprocess.run(
        [
            "uv",
            "--preview-features",
            "extra-build-dependencies",
            "run",
            *_uv_python_args(),
            "python",
            str(clone_root / "tools" / "newcomer_first_proof.py"),
            "--active-app",
            str(active_app),
            "--with-install",
            "--json",
            "--no-manifest",
        ],
        cwd=clone_root,
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )
    if completed.returncode != 0:
        raise AssertionError(_clone_proof_failure_message(completed))
    payload = json.loads(completed.stdout)
    assert isinstance(payload, dict)
    return payload


def test_run_clone_newcomer_proof_reports_structured_bounded_failure(
    tmp_path: Path,
    monkeypatch,
) -> None:
    secret = "sk-diagnostic-" + "0" * 14
    failed_step = f"flight install smoke {secret} " + ("x" * 50_000)
    diagnostic_lines = [
        "install setup",
        f"OPENAI_API_KEY={secret} " + ("y" * 6_000),
        "No virtual environment found for Python 3.13",
    ]
    stdout = json.dumps(
        {
            "failed_step": failed_step,
            "steps": [
                {
                    "label": failed_step,
                    "status": "fail",
                    "diagnostic_tail": diagnostic_lines,
                }
            ],
        },
        indent=2,
    )
    stderr = "\n".join(
        f"uv stderr {index} token={secret}" for index in range(60)
    )

    def _fake_run(cmd, **kwargs):
        assert kwargs["check"] is False
        assert kwargs["env"]["UV_FIND_LINKS"] == str(tmp_path / "candidate-wheels")
        assert kwargs["env"]["UV_INDEX_URL"] == "https://pypi.org/simple"
        return subprocess.CompletedProcess(
            cmd,
            returncode=1,
            stdout=stdout,
            stderr=stderr,
        )

    monkeypatch.setattr(subprocess, "run", _fake_run)

    with pytest.raises(AssertionError) as caught:
        _run_clone_newcomer_proof(
            tmp_path / "clone",
            sdk_environment={
                "UV_FIND_LINKS": str(tmp_path / "candidate-wheels"),
                "UV_INDEX_URL": "https://pypi.org/simple",
            },
        )

    message = str(caught.value)
    assert "failed_step=flight install smoke" in message
    assert "failed_step_omitted_chars=" in message
    assert "No virtual environment found for Python 3.13" in message
    assert "stderr_tail (omitted_lines=20" in message
    assert "uv stderr 59" in message
    assert "uv stderr 0" not in message
    assert "captured_stdout_omitted_lines=" in message
    assert secret not in message
    assert "<redacted>" in message
    assert len(message) < 10_000


def test_prepare_clone_proof_home_pins_active_python(tmp_path: Path) -> None:
    from dotenv import dotenv_values

    home_root = _prepare_clone_proof_home(tmp_path / "isolated-home")

    values = dotenv_values(home_root / ".agilab" / ".env")
    assert values["AGI_PYTHON_VERSION"] == (
        f"{sys.version_info.major}.{sys.version_info.minor}"
    )
    assert values["AGI_PYTHON_UV_SPEC"] == sys.executable


def _extract_marked_json(stdout: str, marker: str) -> dict[str, object]:
    prefix = f"{marker}="
    for line in reversed(stdout.splitlines()):
        if line.startswith(prefix):
            payload = json.loads(line[len(prefix) :])
            assert isinstance(payload, dict)
            return payload
    raise AssertionError(f"missing {marker} marker in output:\n{stdout[-4000:]}")


def _run_clone_notebook_import_proof(
    clone_root: Path, *, sdk_environment: Mapping[str, str] | None = None,
) -> dict[str, object]:
    notebook_home = _prepare_clone_proof_home(
        clone_root / "home-notebook-import"
    )
    env = {
        **os.environ,
        "HOME": str(notebook_home),
        "AGILAB_DISABLE_BACKGROUND_SERVICES": "1",
        "AGI_CLUSTER_SHARE": str(notebook_home / "clustershare" / "agi"),
        "AGI_LOCAL_SHARE": str(notebook_home / "localshare"),
        "OPENAI_API_KEY": "sk-test-source-clone-notebook-proof-000000000000",
        "PYTHONUNBUFFERED": "1",
    }
    for key in CLONE_UV_ENV_RESET_KEYS:
        env.pop(key, None)
    env.update(sdk_environment or {})
    proof_code = r"""
import importlib.util
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace

from agi_env import AgiEnv
from agi_web.python_view_session import ViewSession, use_session

# Keep the direct helper probes in an isolated native view context.
ui_context = use_session(ViewSession(lambda: None))
ui_context.__enter__()
os.environ["AGILAB_UI_ADDRESS"] = "127.0.0.1"

root = Path.cwd()
marker = "NOTEBOOK_IMPORT_RELEASE_SMOKE"
project_page = root / "src/agilab/pages/PROJECT_EDITOR.py"
spec = importlib.util.spec_from_file_location("agilab_project_notebook_release_smoke", project_page)
if spec is None or spec.loader is None:
    raise RuntimeError(f"unable to load PROJECT page from {project_page}")
project_module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = project_module
spec.loader.exec_module(project_module)

cluster_share = Path(os.environ["AGI_CLUSTER_SHARE"]).expanduser()
local_share = Path(os.environ["AGI_LOCAL_SHARE"]).expanduser()
cluster_share.mkdir(parents=True, exist_ok=True)
local_share.mkdir(parents=True, exist_ok=True)

env = AgiEnv(apps_path=root / "src/agilab/apps", app="flight_telemetry_project", verbose=1)
sample = project_module._notebook_import_sample_module.get_sample_notebook("flight_telemetry")
notebook_bytes = project_module._notebook_import_sample_module.read_sample_notebook_bytes("flight_telemetry")
uploaded = SimpleNamespace(
    name=sample.download_name,
    type=project_module._notebook_import_sample_module.SAMPLE_NOTEBOOK_MIME,
    getvalue=lambda: notebook_bytes,
)
create_result = project_module._create_project_from_notebook_action(
    env,
    template_source=sample.recommended_template,
    raw_project_name=sample.project_name_hint,
    uploaded_notebook=uploaded,
    clone_env_strategy="detach_venv",
)
if create_result.status != "success":
    print(marker + "=" + json.dumps({
        "status": "fail",
        "phase": "create",
        "title": create_result.title,
        "detail": create_result.detail,
    }, sort_keys=True))
    raise SystemExit(1)

project_name = str(create_result.data["new_name"])
active_app = root / "src/agilab/apps" / project_name
expected_files = [
    "lab_stages.toml",
    "notebook_import_contract.json",
    "notebook_import_pipeline_view.json",
    "notebook_import_view_plan.json",
    "notebooks/source/flight_telemetry_from_notebook.ipynb",
    "src/flight_telemetry_from_notebook/flight_telemetry_from_notebook.py",
    "src/flight_telemetry_from_notebook_worker/flight_telemetry_from_notebook_worker.py",
]
missing_files = [name for name in expected_files if not (active_app / name).is_file()]
contract = json.loads((active_app / "notebook_import_contract.json").read_text(encoding="utf-8"))
stages = contract.get("stages", [])
if missing_files:
    print(marker + "=" + json.dumps({
        "status": "fail",
        "phase": "project_files",
        "project_name": project_name,
        "missing_files": missing_files,
    }, sort_keys=True))
    raise SystemExit(1)

payload = {
    "status": "pass",
    "project_name": project_name,
    "source_notebook": str(create_result.data["source_notebook"]),
    "stage_count": int(create_result.data["notebook_import_cell_count"]),
    "contract_schema": str(contract.get("schema")),
    "contract_stage_count": len(stages) if isinstance(stages, list) else 0,
    "runtime_roles": [stage.get("runtime_role") for stage in stages] if isinstance(stages, list) else [],
}
print(marker + "=" + json.dumps(payload, sort_keys=True))
"""
    log_path = clone_root / ".notebook-import-release-smoke.log"
    with log_path.open("w", encoding="utf-8") as log_stream:
        completed = subprocess.run(
            [
                "uv",
                "--preview-features",
                "extra-build-dependencies",
                "run",
                "--extra",
                "ui",
                *_uv_python_args(),
                "python",
                "-c",
                proof_code,
            ],
            cwd=clone_root,
            check=False,
            stdout=log_stream,
            stderr=subprocess.STDOUT,
            text=True,
            env=env,
            timeout=8 * 60,
        )
    output = log_path.read_text(encoding="utf-8", errors="replace")
    if completed.returncode:
        tail = "\n".join(output.splitlines()[-80:])
        raise AssertionError(
            f"notebook import release smoke failed with {completed.returncode}; "
            f"log={log_path}\n{tail}"
        )
    payload = _extract_marked_json(output, "NOTEBOOK_IMPORT_RELEASE_SMOKE")
    project_name = str(payload["project_name"])
    active_app = clone_root / "src" / "agilab" / "apps" / project_name

    install_log = clone_root / ".notebook-import-release-install.log"
    with install_log.open("w", encoding="utf-8") as log_stream:
        install = subprocess.run(
            [
                "uv",
                "--preview-features",
                "extra-build-dependencies",
                "run",
                "--extra",
                "ui",
                *_uv_python_args(),
                "python",
                str(clone_root / "src" / "agilab" / "apps" / "install.py"),
                str(active_app),
                "--verbose",
                "1",
            ],
            cwd=clone_root,
            check=False,
            stdout=log_stream,
            stderr=subprocess.STDOUT,
            text=True,
            env=env,
            timeout=8 * 60,
        )
    payload["install_returncode"] = install.returncode
    if install.returncode:
        tail = "\n".join(
            install_log.read_text(encoding="utf-8", errors="replace").splitlines()[-80:]
        )
        raise AssertionError(
            f"notebook import install smoke failed with {install.returncode}; "
            f"log={install_log}\n{tail}"
        )

    execute_code = r"""
import asyncio
import json
import os
from pathlib import Path
import tomllib

from agi_cluster.agi_distributor import AGI, RunRequest
from agi_env import AgiEnv
from agi_web.testing import AppTest

# This subprocess exercises pages through AppTest without a server bootstrap.
os.environ["AGILAB_UI_ADDRESS"] = "127.0.0.1"

root = Path.cwd()
marker = "NOTEBOOK_IMPORT_EXECUTE_ANALYSIS_SMOKE"
project_name = os.environ["AGILAB_NOTEBOOK_IMPORT_PROJECT"]
apps_path = root / "src/agilab/apps"


def _resolve_shared_path(env: AgiEnv, raw_path: object) -> Path | None:
    if raw_path in (None, ""):
        return None
    path = Path(str(raw_path)).expanduser()
    if path.is_absolute():
        return path
    return env.resolve_share_path(path)


async def main() -> None:
    app_env = AgiEnv(apps_path=apps_path, app=project_name, verbose=1)
    app_env.init_done = True
    settings = tomllib.loads(Path(app_env.app_settings_file).read_text(encoding="utf-8"))
    run_args = dict(settings.get("args") or {})
    data_in = run_args.pop("data_in", None)
    data_out = run_args.pop("data_out", None)
    reset_target = run_args.pop("reset_target", None)

    request = RunRequest(
        params=run_args,
        data_in=data_in,
        data_out=data_out,
        reset_target=reset_target,
        mode=AGI.PYTHON_MODE,
        scheduler="127.0.0.1",
        workers={"127.0.0.1": 1},
    )
    result = await AGI.run(app_env, request=request)
    output_root = _resolve_shared_path(app_env, data_out)
    output_files = []
    if output_root is not None and output_root.exists():
        output_files = sorted(
            path.relative_to(output_root).as_posix()
            for path in output_root.rglob("*")
            if path.is_file()
        )

    analysis_env = AgiEnv(apps_path=apps_path, app=project_name, verbose=0)
    analysis_env.init_done = True
    analysis = AppTest.from_file(str(root / "src/agilab/pages/4_ANALYSIS.py"), default_timeout=90)
    analysis.query_params["current_page"] = "main"
    analysis.session_state["env"] = analysis_env
    analysis.run(timeout=90)
    analysis_exceptions = [str(item) for item in analysis.exception]
    sidebar_markdown = "\n".join(str(item.value) for item in analysis.sidebar.markdown)
    notebook_label = "source/flight_telemetry_from_notebook.ipynb"

    print(marker + "=" + json.dumps({
        "status": "pass" if not analysis_exceptions and output_files else "fail",
        "project_name": project_name,
        "run_result_type": type(result).__name__,
        "run_mode": int(request.mode),
        "data_in": str(data_in),
        "data_out": str(data_out),
        "output_root": str(output_root) if output_root is not None else "",
        "output_files": output_files,
        "analysis_exception_count": len(analysis_exceptions),
        "analysis_exceptions": analysis_exceptions,
        "analysis_has_notebook_link": (
            "current_notebook=" in sidebar_markdown and notebook_label in sidebar_markdown
        ),
        "analysis_has_view_links": "agilab-analysis-view-links" in sidebar_markdown,
    }, sort_keys=True))


asyncio.run(main())
"""
    execute_log = clone_root / ".notebook-import-release-execute-analysis.log"
    execute_env = {**env, "AGILAB_NOTEBOOK_IMPORT_PROJECT": project_name}
    with execute_log.open("w", encoding="utf-8") as log_stream:
        execute = subprocess.run(
            [
                "uv",
                "--preview-features",
                "extra-build-dependencies",
                "run",
                "--extra",
                "ui",
                *_uv_python_args(),
                "python",
                "-c",
                execute_code,
            ],
            cwd=clone_root,
            check=False,
            stdout=log_stream,
            stderr=subprocess.STDOUT,
            text=True,
            env=execute_env,
            timeout=8 * 60,
        )
    payload["execute_returncode"] = execute.returncode
    execute_output = execute_log.read_text(encoding="utf-8", errors="replace")
    if execute.returncode:
        tail = "\n".join(execute_output.splitlines()[-100:])
        raise AssertionError(
            f"notebook import execute/analysis smoke failed with {execute.returncode}; "
            f"log={execute_log}\n{tail}"
        )
    execute_payload = _extract_marked_json(
        execute_output,
        "NOTEBOOK_IMPORT_EXECUTE_ANALYSIS_SMOKE",
    )
    payload["execute_analysis"] = execute_payload
    if execute_payload.get("status") != "pass":
        tail = "\n".join(execute_output.splitlines()[-100:])
        raise AssertionError(
            "notebook import execute/analysis smoke did not pass; "
            f"payload={execute_payload!r}; log={execute_log}\n{tail}"
        )

    export_code = r"""
import json
import os
from pathlib import Path

from agi_env import AgiEnv
from agilab.notebooks.notebook_export_support import (
    build_notebook_export_context,
    notebook_export_manifest_path,
    verify_notebook_export_manifest,
)
from agilab.pipeline.pipeline_editor import refresh_notebook_export

root = Path.cwd()
marker = "NOTEBOOK_IMPORT_EXPORT_HANDOFF_SMOKE"
project_name = os.environ["AGILAB_NOTEBOOK_IMPORT_PROJECT"]
apps_path = root / "src/agilab/apps"
app_root = apps_path / project_name
stages_file = app_root / "lab_stages.toml"

app_env = AgiEnv(apps_path=apps_path, app=project_name, verbose=0)
app_env.init_done = True
export_context = build_notebook_export_context(
    app_env,
    project_name,
    stages_file,
    project_name=project_name,
)
notebook_path = refresh_notebook_export(stages_file, export_context=export_context)
if notebook_path is None:
    print(marker + "=" + json.dumps({"status": "fail", "phase": "refresh"}, sort_keys=True))
    raise SystemExit(1)

manifest_path = notebook_export_manifest_path(notebook_path)
manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
notebook = json.loads(Path(notebook_path).read_text(encoding="utf-8"))
verification = verify_notebook_export_manifest(notebook_path)
stage_records = [stage for stage in manifest.get("stages", []) if isinstance(stage, dict)]
stage_cells = [cell for cell in manifest.get("stage_cells", []) if isinstance(cell, dict)]
source_cells = [cell for cell in stage_cells if cell.get("kind") == "source"]
runner_cells = [cell for cell in stage_cells if cell.get("kind") == "runner"]
stage_imports = [
    stage.get("notebook_import", {})
    for stage in stage_records
    if isinstance(stage.get("notebook_import", {}), dict)
]
source_imports = [
    cell.get("notebook_import", {})
    for cell in source_cells
    if isinstance(cell.get("notebook_import", {}), dict)
]

compile_errors = []
for index, cell in enumerate(notebook.get("cells", [])):
    if not isinstance(cell, dict) or cell.get("cell_type") != "code":
        continue
    source = cell.get("source", [])
    source_text = source if isinstance(source, str) else "".join(str(line) for line in source)
    try:
        compile(source_text, f"{notebook_path}#cell-{index}", "exec")
    except SyntaxError as exc:
        compile_errors.append(f"cell-{index}: {exc}")

artifact_references = sorted(
    {
        str(artifact)
        for metadata in stage_imports
        for artifact in metadata.get("artifact_references", [])
        if str(artifact)
    }
)
env_hints = sorted(
    {
        str(hint)
        for metadata in stage_imports
        for hint in metadata.get("env_hints", [])
        if str(hint)
    }
)
source_cell_indexes = [
    metadata.get("source_cell_index")
    for metadata in stage_imports
    if metadata.get("source_cell_index") is not None
]
source_notebooks = sorted(
    {
        str(metadata.get("source_notebook"))
        for metadata in stage_imports
        if str(metadata.get("source_notebook", ""))
    }
)
runtime_roles = [str(stage.get("runtime_role", "")) for stage in stage_records]
mirror_path_text = str(manifest.get("mirror_path", "") or "")
mirror_exists = bool(mirror_path_text and Path(mirror_path_text).is_file())
handoff_path_text = str(manifest.get("handoff_path", "") or "")
handoff_text = Path(handoff_path_text).read_text(encoding="utf-8") if handoff_path_text else ""

checks = {
    "verification_ok": bool(verification.get("ok")),
    "stage_count": manifest.get("stage_count") == 2,
    "source_cell_count": len(source_cells) == 2,
    "runner_cell_count": len(runner_cells) == 2,
    "stage_import_count": len(stage_imports) == 2,
    "source_import_count": len(source_imports) == 2,
    "source_cell_indexes": source_cell_indexes == [2, 4],
    "artifact_references": {
        "data/flights.csv",
        "artifacts/summary.json",
    }.issubset(set(artifact_references)),
    "env_hints": {"pandas", "pathlib"}.issubset(set(env_hints)),
    "runtime_roles": runtime_roles == ["manager", "manager"],
    "source_notebook": source_notebooks == ["notebooks/source/flight_telemetry_from_notebook.ipynb"],
    "mirror_exists": mirror_exists,
    "handoff_has_validation": "validate_agilab_export()" in handoff_text,
    "compile": not compile_errors,
}
failed_checks = sorted(name for name, ok in checks.items() if not ok)
print(marker + "=" + json.dumps({
    "status": "pass" if not failed_checks else "fail",
    "project_name": project_name,
    "notebook_path": str(notebook_path),
    "manifest_path": str(manifest_path),
    "handoff_path": handoff_path_text,
    "mirror_path": mirror_path_text,
    "manifest_schema": str(manifest.get("schema", "")),
    "stage_count": manifest.get("stage_count"),
    "source_cell_count": len(source_cells),
    "runner_cell_count": len(runner_cells),
    "source_cell_indexes": source_cell_indexes,
    "artifact_references": artifact_references,
    "env_hints": env_hints,
    "runtime_roles": runtime_roles,
    "source_notebooks": source_notebooks,
    "verification_ok": bool(verification.get("ok")),
    "verification_failed_checks": [
        str(check.get("id", ""))
        for check in verification.get("checks", [])
        if isinstance(check, dict) and check.get("status") != "pass"
    ],
    "failed_checks": failed_checks,
    "compile_errors": compile_errors,
}, sort_keys=True))
"""
    export_log = clone_root / ".notebook-import-release-export-handoff.log"
    with export_log.open("w", encoding="utf-8") as log_stream:
        export = subprocess.run(
            [
                "uv",
                "--preview-features",
                "extra-build-dependencies",
                "run",
                "--extra",
                "ui",
                *_uv_python_args(),
                "python",
                "-c",
                export_code,
            ],
            cwd=clone_root,
            check=False,
            stdout=log_stream,
            stderr=subprocess.STDOUT,
            text=True,
            env=execute_env,
            timeout=4 * 60,
        )
    payload["export_returncode"] = export.returncode
    export_output = export_log.read_text(encoding="utf-8", errors="replace")
    if export.returncode:
        tail = "\n".join(export_output.splitlines()[-100:])
        raise AssertionError(
            f"notebook import export handoff smoke failed with {export.returncode}; "
            f"log={export_log}\n{tail}"
        )
    export_payload = _extract_marked_json(
        export_output,
        "NOTEBOOK_IMPORT_EXPORT_HANDOFF_SMOKE",
    )
    payload["export_handoff"] = export_payload
    if export_payload.get("status") != "pass":
        tail = "\n".join(export_output.splitlines()[-100:])
        raise AssertionError(
            "notebook import export handoff smoke did not pass; "
            f"payload={export_payload!r}; log={export_log}\n{tail}"
        )

    return payload


def test_full_regression_passes_from_a_fresh_source_clone(tmp_path: Path) -> None:
    original_sys_path = list(sys.path)
    clone_root = _materialize_fresh_source_clone(tmp_path)
    try:
        stray_project_src = clone_root / "temporary_demo_project" / "src"
        stray_project_src.mkdir(parents=True)

        release_module = _load_module(
            clone_root / "tools" / "release_proof_report.py",
            "agilab_release_proof_report_clone_test",
        )
        public_module = _load_module(
            clone_root / "tools" / "public_proof_scenarios.py",
            "agilab_public_proof_scenarios_clone_test",
        )
        compatibility_module = _load_module(
            clone_root / "tools" / "compatibility_report.py",
            "agilab_compatibility_report_clone_test",
        )
        conf_module = _load_module(
            clone_root / "docs" / "source" / "conf.py",
            "agilab_docs_conf_clone_test",
        )

        assert conf_module.project_root == clone_root
        assert conf_module._is_generated_root_project_src(stray_project_src) is True

        release_report = release_module.build_report(
            manifest_path=clone_root
            / "docs"
            / "source"
            / "data"
            / "release_proof.toml",
            output_path=clone_root / "docs" / "source" / "release-proof.rst",
            repo_root=clone_root,
            check_github_runs=False,
        )
        public_report = public_module.build_report(repo_root=clone_root)
        compatibility_report = compatibility_module.build_report(
            repo_root=clone_root,
            include_default_manifests=False,
        )

        assert release_report["status"] == "pass"
        assert release_report["summary"]["failed"] == 0
        assert release_report["checks"][-1]["id"] == "rendered_page"
        assert public_report["status"] == "pass"
        assert public_report["summary"]["failed"] == 0
        assert compatibility_report["status"] == "pass"
        assert compatibility_report["summary"]["failed"] == 0
        assert (
            compatibility_report["summary"]["manifest_evidence"]["load_failures"] == 0
        )
    finally:
        sys.path[:] = original_sys_path


@pytest.mark.release_proof
@pytest.mark.skipif(
    os.environ.get(RELEASE_PROOF_ENV) != "1",
    reason=f"set {RELEASE_PROOF_ENV}=1 to run the slow fresh-clone install proof",
)
def test_newcomer_first_proof_passes_from_fresh_source_clone(tmp_path: Path) -> None:
    clone_root = _materialize_fresh_source_clone(tmp_path)
    with _clone_sdk_candidate_environment(clone_root) as (sdk_environment, candidate_versions):
        proof_payload = _run_clone_newcomer_proof(
            clone_root, sdk_environment=sdk_environment,
        )
        active_app = Path(proof_payload["active_app"])
        manager_python = active_app / ".venv" / (
            "Scripts/python.exe" if os.name == "nt" else "bin/python"
        )
        version_probe = subprocess.run(
            [str(manager_python), "-c",
             "import importlib.metadata as m,json,sys; "
             "print(json.dumps({n:m.version(n) for n in json.loads(sys.argv[1])}))",
             json.dumps(candidate_versions)],
            cwd=clone_root, check=True, capture_output=True, text=True,
        )
        from packaging.version import Version

        assert {name: Version(version) for name, version in json.loads(version_probe.stdout).items()} == {
            name: Version(version) for name, version in candidate_versions.items()
        }
        notebook_payload = _run_clone_notebook_import_proof(
            clone_root, sdk_environment=sdk_environment,
        )

    assert proof_payload["active_app"] == str(
        clone_root / "src" / "agilab" / "apps" / "builtin" / "flight_telemetry_project"
    )
    assert proof_payload["with_install"] is True
    assert proof_payload["success"] is True
    expected_step_labels = [
        "preinit smoke",
        "python ui integrity check",
        "source ui smoke",
        "flight install smoke",
        "seeded script check",
        "install readiness check",
    ]
    assert (
        proof_payload["passed_steps"]
        == proof_payload["expected_steps"]
        == len(expected_step_labels)
    )
    assert [step["label"] for step in proof_payload["steps"]] == expected_step_labels
    assert notebook_payload["status"] == "pass"
    assert notebook_payload["project_name"] == "flight_telemetry_from_notebook_project"
    assert (
        notebook_payload["source_notebook"]
        == "notebooks/source/flight_telemetry_from_notebook.ipynb"
    )
    assert notebook_payload["stage_count"] == 2
    assert notebook_payload["install_returncode"] == 0
    assert notebook_payload["execute_returncode"] == 0
    assert notebook_payload["export_returncode"] == 0
    assert notebook_payload["contract_schema"] == "agilab.notebook_import_contract.v1"
    assert notebook_payload["contract_stage_count"] == 2
    assert notebook_payload["runtime_roles"] == ["manager", "manager"]
    execute_analysis = notebook_payload["execute_analysis"]
    assert execute_analysis["project_name"] == "flight_telemetry_from_notebook_project"
    assert execute_analysis["data_in"] == "flight_telemetry_from_notebook/dataset"
    assert execute_analysis["data_out"] == "flight_telemetry_from_notebook/dataframe"
    assert execute_analysis["run_mode"] == 1
    assert execute_analysis["analysis_exception_count"] == 0
    assert execute_analysis["analysis_has_notebook_link"] is True
    assert execute_analysis["analysis_has_view_links"] is True
    assert any(
        output_file.endswith((".parquet", ".csv", ".json"))
        for output_file in execute_analysis["output_files"]
    )
    export_handoff = notebook_payload["export_handoff"]
    assert export_handoff["status"] == "pass"
    assert export_handoff["project_name"] == "flight_telemetry_from_notebook_project"
    assert export_handoff["manifest_schema"] == "agilab.notebook_export_manifest.v1"
    assert export_handoff["stage_count"] == 2
    assert export_handoff["source_cell_count"] == 2
    assert export_handoff["runner_cell_count"] == 2
    assert export_handoff["source_cell_indexes"] == [2, 4]
    assert export_handoff["runtime_roles"] == ["manager", "manager"]
    assert export_handoff["source_notebooks"] == [
        "notebooks/source/flight_telemetry_from_notebook.ipynb"
    ]
    assert {"data/flights.csv", "artifacts/summary.json"}.issubset(
        set(export_handoff["artifact_references"])
    )
    assert {"pandas", "pathlib"}.issubset(set(export_handoff["env_hints"]))
    assert export_handoff["verification_ok"] is True
    assert export_handoff["verification_failed_checks"] == []
    assert export_handoff["failed_checks"] == []
    assert export_handoff["compile_errors"] == []
