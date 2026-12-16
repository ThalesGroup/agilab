import ast
import sys
import shutil
import subprocess

import pytest
import yaml
import tomllib
from pathlib import Path
from types import SimpleNamespace

from tools import workflow_parity

DOCS_PUBLISH_WORKFLOW_PATH = Path(".github/workflows/docs-publish.yaml")
ROOT_CONFTEST_PATH = Path("test/conftest.py")
WORKFLOW_PARITY_PATH = Path("tools/workflow_parity.py")
PYPROJECT_PATH = Path("pyproject.toml")


def test_extended_ci_keeps_the_native_checks_in_order():
    commands = workflow_parity._guardrails_extended_profile()
    labels = [command.label for command in commands]
    assert labels.index("materialized first-launch dataset") < labels.index("first launch robot")
    assert labels.index("native React controls") < labels.index("native React interaction contracts")
    assert any("tools/security_hygiene_report.py" in cmd.argv for cmd in commands)
    assert any("tools/profile_supply_chain_scan.py" in cmd.argv for cmd in commands)


@pytest.mark.parametrize("case,message", [("missing", "not available"), ("pointer", "Git LFS pointer"),
                                         ("short", "size mismatch"), ("wrong_hash", "SHA256 mismatch"),
                                         ("valid", None)])
def test_first_launch_flight_dataset_guard_rejects_unavailable_or_unreviewed_bytes(tmp_path, monkeypatch, case, message):
    import hashlib

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from tools.dataset_release_assets import LFS_POINTER_PREFIX

    from tools.testing.local_source_guard import verify_first_launch_dataset as verify
    dataset = tmp_path / "owned_first_launch_flight_dataset_fixture.7z"
    approved = b"owned reviewed dataset bytes"
    candidate = {"pointer": LFS_POINTER_PREFIX + b"oid sha256:unmaterialized\n",
                 "short": b"short", "wrong_hash": b"X" * len(approved), "valid": approved}
    if case != "missing":
        dataset.write_bytes(candidate[case])
    expected_sha256 = hashlib.sha256(approved).hexdigest()
    if message:
        with pytest.raises(ValueError, match=message):
            verify(dataset, expected_sha256, len(approved))
    else:
        verify(dataset, expected_sha256, len(approved))
    if case != "missing":
        assert dataset.read_bytes() == candidate[case]


def test_root_pytest_discovers_all_existing_core_package_tests() -> None:
    config = tomllib.loads(PYPROJECT_PATH.read_text(encoding="utf-8"))
    pytest_options = config["tool"]["pytest"]["ini_options"]
    testpaths = set(pytest_options["testpaths"])
    existing_core_test_dirs = {
        path.as_posix()
        for path in Path("src/agilab/core").glob("*/test")
        if path.is_dir()
    }
    expected = {"src/agilab/core/test", *existing_core_test_dirs}

    assert expected <= testpaths


def test_pages_is_the_only_workflow_and_uses_an_approved_local_archive():
    assert list(Path(".github/workflows").glob("*.y*ml")) == [DOCS_PUBLISH_WORKFLOW_PATH]
    workflow = yaml.load(DOCS_PUBLISH_WORKFLOW_PATH.read_text(), Loader=yaml.BaseLoader)
    assert set(workflow["on"]) == {"workflow_dispatch"}
    assert workflow["permissions"] == {"contents": "read"}
    assert set(workflow["jobs"]) == {"deploy"}
    job = workflow["jobs"]["deploy"]
    assert job["environment"]["name"] == "github-pages"
    assert "refs/heads/main" in job["if"]
    assert [step["uses"].split("@")[0] for step in job["steps"] if "uses" in step] == [
        "actions/upload-pages-artifact", "actions/deploy-pages"
    ]
    script = job["steps"][0]["run"]
    assert "sha256sum --check" in script and "GITHUB_SHA" in script
    assert "pip install" not in script and "sphinx" not in script


def test_agent_skills_security_is_local_only() -> None:
    assert not Path(".github/workflows/agent-skills-security.yaml").exists()
    workflow_parity = WORKFLOW_PARITY_PATH.read_text(encoding="utf-8")
    dev_shortcuts = Path("tools/agilab_dev.py").read_text(encoding="utf-8")
    agent_workflows = Path("tools/agent_workflows.md").read_text(encoding="utf-8")

    for text in (workflow_parity, dev_shortcuts, agent_workflows):
        assert "tools/skill_security_scan.py" in text
        assert "--fail-on" in text
        assert "critical" in text


def test_root_conftest_keeps_streamlit_testing_import_lazy() -> None:
    tree = ast.parse(ROOT_CONFTEST_PATH.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.If) and isinstance(node.test, ast.Name) and node.test.id == "TYPE_CHECKING":
            continue
        if isinstance(node, ast.ImportFrom):
            assert node.module != "streamlit.testing.v1"


def test_dev_extra_installs_ruff_for_local_linting() -> None:
    pyproject = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))
    dev_dependencies = pyproject["project"]["optional-dependencies"]["dev"]

    ruff_dependencies = [
        dependency
        for dependency in dev_dependencies
        if dependency.startswith("ruff>=")
    ]

    # Exact version bounds belong to dependency-policy tests. This contract only
    # requires the local lint tool to remain present exactly once.
    assert len(ruff_dependencies) == 1


UBUNTU_APT_ACTION = Path('.github/actions/configure-ubuntu-apt')


def _ubuntu_apt_fixture(tmp_path: Path) -> Path:
    apt_dir = tmp_path / 'apt'
    sources = apt_dir / 'sources.list.d'
    sources.mkdir(parents=True)
    (sources / 'ubuntu.sources').write_text(
        'Types: deb\nURIs: http://archive.ubuntu.com/ubuntu\n'
        'Suites: noble noble-updates\nComponents: main universe\n'
        'Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg\n',
        encoding='utf-8',
    )
    (sources / 'google-chrome.list').write_text('malformed third-party source\n', encoding='utf-8')
    return apt_dir


def _configure_ubuntu_apt(apt_dir: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ['bash', str(UBUNTU_APT_ACTION / 'configure.sh'), str(apt_dir)],
        text=True, capture_output=True, check=False,
    )


def test_ubuntu_apt_configuration_preserves_sources_and_verification(tmp_path: Path) -> None:
    apt_dir = _ubuntu_apt_fixture(tmp_path)
    sources = {path: path.read_bytes() for path in sorted((apt_dir / 'sources.list.d').iterdir())}
    result = _configure_ubuntu_apt(apt_dir)
    assert result.returncode == 0, result.stderr
    assert all(path.read_bytes() == content for path, content in sources.items())
    config = (apt_dir / 'apt.conf.d/99-agilab-ubuntu-sources').read_text(encoding='utf-8')
    assert f'Dir::Etc::sourcelist "{apt_dir}/sources.list.d/ubuntu.sources";' in config
    assert 'Dir::Etc::sourceparts "-";' in config
    assert 'APT::Update::Error-Mode "any";' in config
    assert 'AllowInsecure' not in config
    assert 'AllowUnauthenticated' not in config


@pytest.mark.parametrize("source_content", [None, ""])
def test_ubuntu_apt_missing_source_fails_without_changing_configuration(tmp_path: Path, source_content) -> None:
    apt_dir = tmp_path / 'apt'
    config = apt_dir / 'apt.conf.d/99-agilab-ubuntu-sources'
    config.parent.mkdir(parents=True)
    config.write_text('existing config\n', encoding='utf-8')
    if source_content is not None:
        source = apt_dir / 'sources.list.d/ubuntu.sources'
        source.parent.mkdir()
        source.write_text(source_content, encoding='utf-8')
    result = _configure_ubuntu_apt(apt_dir)
    assert result.returncode != 0
    assert 'Expected Ubuntu runner source file' in result.stderr
    assert config.read_text(encoding='utf-8') == 'existing config\n'


def test_ubuntu_apt_ignores_malformed_third_party_source_with_real_apt(tmp_path: Path) -> None:
    apt_get = shutil.which('apt-get')
    if apt_get is None:
        pytest.skip('Real APT source selection is validated on Ubuntu CI runners')
    apt_dir = _ubuntu_apt_fixture(tmp_path)
    before_config = tmp_path / 'before.conf'
    before_config.write_text(
        f'Dir::Etc::sourcelist "/dev/null";\nDir::Etc::sourceparts "{apt_dir}/sources.list.d";\n',
        encoding='utf-8',
    )
    lists = tmp_path / 'lists'
    (lists / 'partial').mkdir(parents=True)

    def planned_downloads(config: Path) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [apt_get, '-c', str(config), '-o', f'Dir::State::lists={lists}',
             '--print-uris', 'update'],
            text=True, capture_output=True, check=False,
        )

    before = planned_downloads(before_config)
    assert before.returncode != 0
    assert 'google-chrome.list' in before.stderr
    assert _configure_ubuntu_apt(apt_dir).returncode == 0
    after = planned_downloads(apt_dir / 'apt.conf.d/99-agilab-ubuntu-sources')
    assert after.returncode == 0, after.stderr
    import shlex
    from urllib.parse import urlsplit

    planned_uris = [
        urlsplit(shlex.split(line)[0])
        for line in after.stdout.splitlines()
        if line.startswith("'")
    ]
    assert planned_uris
    assert {uri.hostname for uri in planned_uris} == {'archive.ubuntu.com'}
    assert all(uri.scheme == 'http' and uri.path.startswith('/ubuntu/') for uri in planned_uris)
    assert 'google-chrome' not in after.stdout + after.stderr

    # Isolating vendor sources must still reject a broken Ubuntu source.
    (apt_dir / 'sources.list.d/ubuntu.sources').write_text('invalid deb822 source\n', encoding='utf-8')
    broken = planned_downloads(apt_dir / 'apt.conf.d/99-agilab-ubuntu-sources')
    assert broken.returncode != 0
    assert 'ubuntu.sources' in broken.stderr


def test_pytest_requirements_retain_the_qualified_lazy_proxy_boundary() -> None:
    from packaging.requirements import Requirement

    project = tomllib.loads(PYPROJECT_PATH.read_text(encoding="utf-8"))
    groups = (
        project["project"]["optional-dependencies"]["dev"],
        project["dependency-groups"]["dev"],
    )
    for entries in groups:
        requirements = [Requirement(entry) for entry in entries]
        pytest_requirements = [
            requirement for requirement in requirements
            if requirement.name == "pytest"
        ]
        assert len(pytest_requirements) == 1
        assert "9.1.1" in pytest_requirements[0].specifier
        assert "9.2.0" not in pytest_requirements[0].specifier

    for spec in (workflow_parity._core_tests_profile()[0],
                 workflow_parity._polars_2_runtime_profile(SimpleNamespace())[0]):
        requirements = [Requirement(arg) for arg in spec.argv if arg.startswith("pytest=")]
        assert len(requirements) == 1
        assert "9.1.1" in requirements[0].specifier
        assert "9.2.0" not in requirements[0].specifier


@pytest.mark.parametrize(
    ("pytest_version", "expected_restored"),
    [("9.1.1", True), ("9.2.0", True)],
)
def test_pytest_lazy_proxy_restore_boundary_uses_real_worker_cli(
    pytest_version: str, expected_restored: bool
) -> None:
    import json
    import textwrap

    uv = shutil.which("uv")
    if uv is None:
        pytest.skip("uv is required for the isolated pytest compatibility probe")
    worker_cli = Path(
        "src/agilab/core/agi-node/src/agi_node/agi_dispatcher/cli.py"
    ).resolve()
    probe = textwrap.dedent(
        """
        import importlib.util
        import json
        import sys
        from types import SimpleNamespace

        import pytest

        spec = importlib.util.spec_from_file_location("pytest_proxy_probe", sys.argv[1])
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        target = SimpleNamespace(Process=object())
        original = target.Process
        proxy = module._LazyPsutil()
        proxy._module = target
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(proxy, "Process", object())
            local_override = target.Process is original
        print(json.dumps({
            "pytest_version": pytest.__version__,
            "restored": proxy.Process is original and target.Process is original,
            "local_override": local_override,
        }))
        """
    )
    result = subprocess.run(
        [
            uv,
            "--preview-features",
            "extra-build-dependencies",
            "run",
            "--no-project",
            "--python",
            sys.executable,
            "--with",
            f"pytest=={pytest_version}",
            "python",
            "-c",
            probe,
            str(worker_cli),
        ],
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr[-2000:]
    receipt = json.loads(result.stdout)
    assert receipt == {
        "pytest_version": pytest_version,
        "restored": expected_restored,
        "local_override": True,
    }
