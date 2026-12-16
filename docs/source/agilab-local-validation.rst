AGILAB local validation
=======================

Portable validation runs on the current host, with macOS as the usual maintainer
entry point. Use the existing ``./dev`` and ``tools/workflow_parity.py`` commands::

   ./dev --print-only ci
   ./dev ci
   ./dev ci --receipt reports/local-validation/agilab-local-validation.json
   ./dev flow root-tests core-tests

``./dev ci`` checks tracked-source policy, entrypoint syntax, release and app
contracts, skill integrity, lint, fast repository contracts and public docs
source guards. Browsers, native compilation, dependency boundary installs,
coverage and hosted services require explicit profiles. Use ``--no-sync`` only
with an already prepared developer environment. Do not export ``UV_NO_SYNC``
over nested isolated qualification commands.

Local jobs
----------

Run ``./dev actions`` to list the names. The commands below run on the
current host. Each qualification is explicit. Keep the results for each
operating system separate.

.. list-table::
   :header-rows: 1
   :widths: 37 63

   * - Command
     - Scope
   * - ``./dev actions ci``
     - Extended guardrails, Python compatibility, clean public installation
       and the public demo smoke test. Requires network, Node and browsers.
   * - ``./dev actions root-test-suite``
     - Isolated tests and native worker compilation at both setuptools bounds.
   * - ``./dev actions windows-core-tests``
     - Native Windows with Python 3.13, the junction regression and strict
       warning audit. Run ``uv run python -m tools.local_actions windows-core-tests``
       in a native shell without the Unix launcher.
   * - ``./dev actions coverage``
     - Component XML, GUI observations of core, aggregate and badge drift.
       Use ``./dev badge`` to check existing results. No Codecov uploads.
   * - ``./dev actions docs-source-guard``
     - Read-only source integrity, release proof and regression tests.
   * - ``./dev actions docs-publish``
     - Verify public sources and build a ZIP for Pages with local Sphinx
       and Graphviz. No site is published by this command.
   * - ``./dev actions ui-robot-matrix``
     - UI scenarios, strict trends, manifests and failure-bundle replay.
   * - ``./dev actions ci-tool-lock-integrity``
     - Portable integrity checks. Add ``--audit`` on Linux x86_64 for
       advisory checks and isolated, hash-locked tool imports.
   * - ``./dev actions agilab-polars-2-runtime-qualification``
     - Python 3.12, 3.13 and 3.14 on this host. Run separately on Linux
       and Windows to qualify both.
   * - ``./dev actions ensure-roadmap-label``
     - Inspect the roadmap label using the GitHub CLI. Only ``--apply``
       creates or updates it in ThalesGroup/agilab.
   * - ``./dev actions pypi-pending-trusted-publisher``
     - Pass ``--project-name NAME --environment NAME`` to preview a claim.
       This does not register a publisher.
   * - ``./dev actions pypi-release-retention``
     - Repeat ``--delete-release NAME==VERSION`` to preview exact targets.
       This command can only plan cleanup.
   * - ``./dev actions pypi-publish`` and ``./dev actions test-pypi-publish``
     - Both commands prepare and check the same local distributions.
       Neither uses a publishing credential or uploads files.

Preparing packages
------------------

Use a clean checkout for release candidates. Run ``./dev release`` for
release checks. Run ``./dev actions pypi-publish`` to build the full release
plan or select specific packages with repeated ``--package NAME`` arguments.
The builder copies tracked working files into a temporary directory, including
tracked edits. Untracked files are excluded. It checks package identity,
version, artifact types and metadata with Twine and writes SHA-256 manifests
alongside the verified files in ``reports/agilab-local-distributions/``.
Use ``--output DIR`` for a different unused directory. Existing outputs are
never overwritten.

A local build does not attest or release a package. Public distribution,
account changes, external artifact publication and deployment to Hugging Face
require separate authorization and an approved identity. The retired PyPI
workflow under ``test/fixtures/`` only supports regression tests for historical
release contracts.

GitHub Pages
------------

The offline policy and pre-push check allow one manually dispatched Pages
deployment. No portable checks run on GitHub. From a clean checkout of the
approved main commit, run ``./dev actions docs-publish``. Pass repeated
``--receipt PATH`` arguments when local evidence is used for the release
proof. The build verifies public sources, requires a valid index and excludes
hidden build state. Review ``reports/agilab-pages.zip`` and keep the SHA-256
printed by the builder.

For an explicitly approved publication, attach the ZIP to the intended
GitHub Release in ThalesGroup/agilab. Use the numeric release asset ID and
the local SHA-256 as ``asset_id`` and ``sha256`` when dispatching
``docs-publish.yaml`` on main. The deployment uses the ``github-pages``
environment. It fetches the asset from this repository, verifies the digest,
source commit and archive paths, and uploads the static site. If main has
moved, rebuild locally. The public URL stays https://thalesgroup.github.io/agilab/.

Local evidence
--------------

Use ``--receipt`` for a fresh execution with the source inventory, input hashes,
verifier hash, Python identity, configuration, terminal results and declared
artifacts. Receipt runs and artifact-producing profiles never reuse result
caches. Plan-only commands cannot write a success receipt::

   ./dev ci --receipt reports/local-validation/agilab-local-validation.json
   uv run python tools/workflow_parity.py --verify-receipt reports/local-validation/agilab-local-validation.json
   uv run python tools/release_proof_report.py --check --check-github-runs --local-validation-receipt reports/local-validation/agilab-local-validation.json

Release proof accepts repeated verified local receipts for portable workflow
checks. Incomplete sets remain missing or failed: repo guardrails also need
extended, compatibility and public-install qualification; coverage needs all
components and badge verification. Pages/publication still use real GitHub
evidence. Historical release evidence remains until its owner refreshes it;
a new local source check is not a new public release.

A receipt hash proves byte identity and detects stale source or artifacts. It
does not authenticate the producer or provide independent attestation. Required
artifacts, executed JUnit cases and current driver dependencies/configuration are
verified; isolated child binary verification limits remain explicit in the receipt. Retain
raw logs and failure diagnostics, and report unrun profiles explicitly.
