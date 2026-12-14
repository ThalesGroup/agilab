Release Proof
=============

.. This page is generated from docs/source/data/release_proof.toml by
   tools/release_proof_report.py. Edit the TOML and rerender.

This page distinguishes published packages from the release with complete
installation, continuous integration and demo evidence.

Maintenance publication
-----------------------

`PyPI 2026.12.08 <https://pypi.org/project/agilab/2026.12.8/>`__ and `v2026.12.08-4 <https://github.com/ThalesGroup/agilab/releases/tag/v2026.12.08-4>`__ cover ``agilab``, ``agi-web``, ``agi-gui``, ``agi-pages``.

`Publication attempt 5 <https://github.com/ThalesGroup/agilab/actions/runs/48046273330/attempts/5>`__ published the packages and release assets. The hosted demo sync failed and the release proof job was skipped. The evidence below applies to the earlier release.


.. note::

   The source checkout is intentionally ahead of the recorded release
   ``2026.11.02``. The package and links below still describe that exact
   published release.

Recorded release proof
----------------------

.. list-table::
   :header-rows: 1
   :widths: 24 76

   * - Item
     - Public evidence
   * - Package version
     - ``agilab[examples]==2026.11.02`` on `PyPI <https://pypi.org/project/agilab/>`__
   * - GitHub release
     - `v2026.11.02 <https://github.com/ThalesGroup/agilab/releases/tag/v2026.11.02>`__
   * - Dataset release
     - `datasets-82d4b1accb144409 <https://github.com/ThalesGroup/agilab/releases/tag/datasets-82d4b1accb144409>`__ for ``13`` tracked dataset files; manifest ``82d4b1accb144409af883b3600dab54400aa30cb65034e2c122307020b070d75``
   * - Hosted demo
     - `jpmorard/agilab <https://huggingface.co/spaces/jpmorard/agilab>`__ at Space commit ``f3961cad08e5332e77dfab3a6cdda1c8308f70cb``
   * - Public guardrails
     - `repo-guardrails run 42046199451 <https://github.com/ThalesGroup/agilab/actions/runs/42046199451>`__ at commit ``d9a7d853dd8f`` successful historical public guardrails run on the linked main revision; skipped jobs remain out of scope
   * - Docs source guard
     - `docs-source-guard run 41897797529 <https://github.com/ThalesGroup/agilab/actions/runs/41897797529>`__ at commit ``7fa4e7be75c8`` successful historical docs source guard on the linked main revision; public target integrity only
   * - Docs publish
     - `docs-publish run 43579939959 <https://github.com/ThalesGroup/agilab/actions/runs/43579939959>`__ at commit ``559484486539`` successful Pages deployment of the linked November 14 documentation build
   * - Coverage
     - `coverage run 42034249564 <https://github.com/ThalesGroup/agilab/actions/runs/42034249564>`__ at commit ``81d43cf6d163`` successful historical coverage workflow on the linked main revision; no coverage claim for the current source or release
   * - PyPI publish
     - `pypi-publish run 41460902153 <https://github.com/ThalesGroup/agilab/actions/runs/41460902153/attempts/1>`__ at commit ``d13af54e2d41`` publication workflow for the recorded release commit; see the linked attempt for its final result

What was proved
---------------

- A clean package install can run the public first proof:

  .. code-block:: bash

     python -m pip install "agilab[examples]==2026.11.02"
     python -m agilab.lab_run first-proof --json --max-seconds 60

- The pinned GitHub Actions rows record successful repository, documentation,
  coverage, and release-publication workflows at their exact commits. A
  successful workflow is not presented as proof for jobs that the workflow
  skipped.
- The repository, documentation, and coverage rows retain historical baselines
  at their displayed commits. The publication row identifies the exact commit
  and attempt for the recorded proof.
- The release proof records the hosted Hugging Face Space URL and commit. Live
  public-demo availability is checked only when a public-demo-smoke run is
  pinned or supplied separately.
- The checked-in ``docs/source/data/ui_robot_evidence.json`` records a
  successful historical UI robot baseline. It is not release-bound UI proof for
  this release because its commit is not the release tag commit, even when its
  exact app inventory matches the 14-app release inventory. Use
  ``tools/ui_robot_coverage_contract.py --json`` and the local
  ``ui-robot-matrix`` profile to verify the current checkout. Historical UI
  robot baseline: run ``30646957592``, commit ``adf8c597b5e4``, generated
  ``2026-07-31T17:20:14Z``. It records ``14`` apps while this release expects
  ``14``; it is not UI proof for this release.
- The public demo scope includes the lightweight ``flight_telemetry_project``
  and ``weather_forecast_project`` routes documented in :doc:`agilab-demo` and
  aligned with the packaged examples catalog.
- The release tag, PyPI package, public documentation, and hosted demo point to
  the same public product story: browser preview, local first proof, then
  source-checkout expansion.

How to verify it again
----------------------

Use the package route when you want to prove the released artifact rather than
the current source checkout:

.. code-block:: bash

   python -m venv .venv
   . .venv/bin/activate
   python -m pip install --upgrade pip
   python -m pip install "agilab[examples]==2026.11.02"
   python -m agilab.lab_run first-proof --json --max-seconds 60

Use :doc:`quick-start` when you want the fuller source-checkout path with the
built-in app installation and React UI.

Maintainer refresh
------------------

Maintainers can refresh the manifest from local release evidence and GitHub
Actions evidence, render the page, and run the same consistency checks with one
command:

.. code-block:: bash

   uv --preview-features extra-build-dependencies run python tools/ui_robot_evidence.py --compact
   uv --preview-features extra-build-dependencies run python tools/release_proof_report.py --refresh-from-local --refresh-from-github --render --check --check-github-runs --compact

Pass ``--github-release-tag``, ``--github-release-url``, ``--hf-space-commit``,
or ``--github-head-sha`` only when public evidence changes outside the default
local repository and latest successful ``main`` workflow state. Set
``ui_robot.mode = "release"`` only when the evidence head commit and app count
match the represented release; otherwise keep the artifact labeled as a
historical baseline.

Scope and limits
----------------

This evidence proves the public package smoke, hosted demo identity, and
documented first-proof routes. It proves live hosted-demo availability only
when a public-demo-smoke run is pinned or supplied separately. The checked-in
UI robot artifact is a historical baseline and does not prove the current
release UI matrix. This page does not certify every remote cluster topology,
every GPU stack, private app repositories, cloud accounts, security posture, or
long-running production operations. Those areas remain environment-dependent
and are tracked in :doc:`compatibility-matrix`.

Related pages
-------------

- :doc:`quick-start`
- :doc:`demos`
- :doc:`agilab-demo`
- :doc:`compatibility-matrix`
- :doc:`agilab-mlops-positioning`
