from __future__ import annotations

import importlib.util
import sys
import tomllib
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
CONF_PATH = ROOT / "docs/source/conf.py"
RELEASE_PROOF = ROOT / "docs/source/data/release_proof.toml"
LAYOUT_TEMPLATE = ROOT / "docs/source/_templates/layout.html"


def _load_conf_module():
    sys.modules.pop("agilab_docs_conf_test_module", None)
    spec = importlib.util.spec_from_file_location("agilab_docs_conf_test_module", CONF_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_docs_visible_release_uses_github_release_tag() -> None:
    release_proof = tomllib.loads(RELEASE_PROOF.read_text(encoding="utf-8"))
    published = release_proof.get("maintenance_publication", release_proof["release"])
    release_tag = published["github_release_tag"]

    conf = _load_conf_module()

    assert release_tag.startswith("v")
    assert conf.release == release_tag
    assert conf.version == release_tag
    assert conf.html_context["docs_version"] == release_tag


def test_docs_version_label_prefers_maintenance_only_when_present(tmp_path):
    conf = _load_conf_module()
    data = tmp_path / "data"
    data.mkdir()
    manifest = data / "release_proof.toml"
    proof = '[release]\ngithub_release_tag = "v2026.11.02"\n'
    manifest.write_text(proof)
    assert conf._read_release_tag_from_proof(tmp_path) == "v2026.11.02"
    manifest.write_text(proof + '[maintenance_publication]\ngithub_release_tag = "v2026.12.08-4"\n')
    assert conf._read_release_tag_from_proof(tmp_path) == "v2026.12.08-4"


def test_docs_template_keeps_release_and_build_revision_separate() -> None:
    template = LAYOUT_TEMPLATE.read_text(encoding="utf-8")

    assert "Current release {{ docs_version }}" in template
    assert "Docs build {{ docs_build_revision }}" in template


def test_docs_conf_skips_generated_root_project_workspaces() -> None:
    conf = _load_conf_module()

    assert conf._is_generated_root_project_src(ROOT / "temporary_demo_project" / "src") is True
    assert (
        conf._is_generated_root_project_src(
            ROOT / "src" / "agilab" / "apps" / "builtin" / "flight_telemetry_project" / "src"
        )
        is False
    )



def test_docs_conf_does_not_import_staged_frameworks_from_reports(monkeypatch) -> None:
    before = set(sys.path)
    reports = ROOT / "reports"
    reports.mkdir(exist_ok=True)
    monkeypatch.setattr(sys, "path", list(sys.path))
    with tempfile.TemporaryDirectory(
        prefix="agilab_docs_staged_framework_source_path_regression_", dir=reports
    ) as directory:
        staged_src = (
            Path(directory) / "src/agilab/apps/builtin/staged_demo_project/src"
        )
        staged_src.mkdir(parents=True)
        conf = _load_conf_module()
        assert str(staged_src) not in sys.path
        assert conf._is_generated_root_project_src(staged_src) is True
        for generated in (".tokki", "test-results"):
            nested = ROOT / generated / "copy/src/agilab/apps/builtin/staged_demo_project/src"
            assert conf._is_generated_root_project_src(nested)
            assert not any(str(path).startswith(str(ROOT / generated) + "/") for path in set(sys.path) - before)
        builtin_src = ROOT / "src/agilab/apps/builtin/flight_telemetry_project/src"
        assert str(builtin_src) in sys.path


def test_docs_conf_ignores_installed_agilab_path_fallback() -> None:
    conf = _load_conf_module()

    installed_agilab = (
        Path("/tmp/uv-cache/archive/lib/python3.14/site-packages/agilab")
    )
    source_agilab = Path("/tmp/agilab/src/agilab")

    assert conf._is_site_packages_path(installed_agilab) is True
    assert conf._should_use_agilab_path_fallback(installed_agilab) is False
    assert conf._should_use_agilab_path_fallback(source_agilab) is True
    assert (
        conf._should_use_agilab_path_fallback(
            source_agilab,
            current_source_available=True,
        )
        is False
    )
