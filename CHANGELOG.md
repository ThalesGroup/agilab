# Changelog

All notable public AGILAB changes are summarized here. GitHub Releases remain
the publication surface for tagged release artifacts; this file gives reviewers
and adopters a versioned, repository-local upgrade trail.

## Release Cadence Note

AGILAB uses date-based public versions. During the April-May 2026 public-beta
packaging hardening, several `.postN` releases were published in short
succession to refresh package metadata, supply-chain evidence, provenance, and
multi-package dependency pins from committed release snapshots. Those post
releases are preserved for auditability; they are not the intended steady-state
delivery rhythm. Normal feature or behavior changes should use a deliberate new
date-based release. Same-day fixes use `YYYY.MM.DD.N` package versions and a
`vYYYY.MM.DD_N` tag; `.postN` is no longer accepted by the release policy.
If that tag is already occupied by an unpublished attempt, the publisher selects
a new immutable attempt tag such as `vYYYY.MM.DD_N-2` while retaining the
unpublished package versions. Earlier tags keep their original source commits.

## Release Link Note

GitHub release links are kept only when the matching public tag still exists.
Older package entries remain listed for auditability after the public history
cleanup, but retired GitHub release pages are not advertised as live evidence.

## Unreleased

## [2026.12.15.1] - 2026-12-15

GitHub Release: https://github.com/ThalesGroup/agilab/releases/tag/v2026.12.15_1-2

- Inspect registered experiments, recover task ids after reconnecting and compare verified outcomes through the opt-in MCP task store.
- Plan and resume scored campaigns of up to 16 registered actions, reserve command time and rank independently accepted results with ties. Each attempt still requires local approval.
- Export a self-contained, editable Python notebook for a completed campaign and verify the exported file against retained evidence. No additional runtime packages are required for export.

### Changed

- Published AGILAB `2026.12.15.1` to PyPI for `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release follow-up available through the explicit workflow_dispatch release workflow; pushing a tag does not trigger it.

## [2026.12.15] - 2026-12-15

GitHub Release: https://github.com/ThalesGroup/agilab/releases/tag/v2026.12.15

- Reload Python and Cython worker helpers when switching deployments so persistent workers use the selected revision.
- Verify and export each proof pack from one run manifest snapshot so its digest matches the validated content.
- Allow Chronos Forecasting 3.0 in the optional notebook agent while retaining support for 2.3.2.

### Changed

- Published AGILAB `2026.12.15` to PyPI for `agi-node`, `agi-cluster`, `agi-core`, `agi-apps`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release follow-up available through the explicit workflow_dispatch release workflow; pushing a tag does not trigger it.

## [2026.12.14] - 2026-12-14

GitHub Release: https://github.com/ThalesGroup/agilab/releases/tag/v2026.12.14

- Share the text corpus and forecast notebook across demo variants in the wheel. Offline downloads still include the complete files and verification receipts.
- Train the opt-in Python 3.12 latent-space playground with PyTorch. The source checkout includes the page and its training loop.
- Share the Plotly barycentric projection between the simplex map and the latent-space page. Install the matching agi-pages version with these pages.
- Use PyArrow for Parquet validation, native FAISS for local document search and fg-data-profiling for statistics reports. Refresh notebook sanitization and dependency license inventories.

### 2026.11.26 - 2026-11-26

#### Added

- Add app-owned evaluation receipts, optional SQLite metadata history, and declarative serving-handoff export and verification.
- Add opt-in OpenTelemetry and OpenLineage observers for saved agent traces, with delivery receipts separate from run validation.
- Add confined, source-linked repository knowledge search.

#### Fixed

- Keep installed software development kit (SDK) imports, worker roots and explicit remote configuration bound to the selected runtime. Resolve SDK and app dependency constraints together during deployment.
- Use the active workflow data root for archive extraction and demo seeding, while preserving existing data during later initialization.
- Make flight input work items portable across manager and worker data roots. Correct DAG preview identities and malformed data connector rows.
- Package checksum-verified pydeck assets for offline rendering and restore saved data selection in the 3D geospatial and network maps.
- Record the digest of the final R bridge summary artifact.
- Preserve a cleared share recovery field in ABOUT and declare English in native Python web documents.
- Preserve concurrent edits during release failure recovery, keep generated validation reports outside source inventories, and retain failure diagnostics when a test report is missing.

#### Dependencies

- Require pypdf >=7.0.1,<8 for local PDF ingestion and allow HiGHS 1.16 through highspy >=1.15.1,<1.17, retaining the existing one-thread solver setting.

### Changed

- Published AGILAB `2026.12.14` to PyPI for `agi-env`, `agi-gui`, `agi-web`, `agi-page-simplex-map`, `agi-page-geospatial-3d`, `agi-page-network-map`, `agi-pages`, `agi-node`, `agi-cluster`, `agi-core`, `agi-app-polars-execution`, `agi-app-flight-telemetry`, `agi-app-multi-dag`, `agi-app-weather-forecast`, `agi-app-pytorch-playground`, `agi-app-learning-assessment`, `agi-app-uav-relay-queue`, `agi-apps`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release follow-up available through the explicit workflow_dispatch release workflow; pushing a tag does not trigger it.

## [2026.12.08] - 2026-12-11

GitHub Release: https://github.com/ThalesGroup/agilab/releases/tag/v2026.12.08-4

- Published the DOMPurify maintenance update for `agilab`, `agi-web`,
  `agi-gui` and `agi-pages`. The core and apps bundles remain at `2026.11.02`.
- [Publication attempt 5](https://github.com/ThalesGroup/agilab/actions/runs/48046273330/attempts/5)
  published the packages and release assets. The hosted demo sync failed and
  the release proof job was skipped. The previous proof remains in effect.

## [2026.11.02] - 2026-11-02

GitHub Release: https://github.com/ThalesGroup/agilab/releases/tag/v2026.11.02

### Notebook authoring and recovery

- Preserve notebook documents, cell state, and explicit Manager or Worker roles through project and workflow import. Review supported setup conversion without installing dependencies or executing the notebook.
- Retry verification from saved notebook-build evidence without another provider call; retain project import confirmation, transfer progress, and current workflow run logs.

### Distributed execution and saved parameters

- Execute authored DAG stages through SDK-selected workers, preserve upstream artifact identities and complete child consumption receipts, and reject changed caches or outputs from another workflow.
- Keep workflow resource and data roots isolated across manager and worker reconstruction.
- Preserve valid saved numeric zeros in built-in app forms, including random seeds and queue, mission, data quality, and assessment parameters.

### Public evidence

- Keep public documentation independently owned by the public checkout and preserve existing public evidence when refreshing its integrity stamp.

### Changed

- Published AGILAB `2026.11.02` to PyPI for `agi-env`, `agi-gui`, `agi-web`, `agi-page-live-artifacts`, `agi-page-network-map`, `agi-page-queue-health`, `agi-page-relay-health`, `agi-page-scenario-cockpit`, `agi-page-feature-attribution`, `agi-pages`, `agi-node`, `agi-cluster`, `agi-core`, `agi-app-mission-decision`, `agi-app-pandas-execution`, `agi-app-polars-execution`, `agi-app-flight-telemetry`, `agi-app-weather-forecast`, `agi-app-sklearn-pipeline`, `agi-app-data-quality-gate`, `agi-app-learning-assessment`, `agi-app-uav-relay-queue`, `agi-apps`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.10.13] - 2026-10-13

GitHub Release: https://github.com/ThalesGroup/agilab/releases/tag/v2026.10.13

### Notebook import review and cancellation

- Show the notebook import preview, role and worker readiness messages, and
  confirmation controls in the Notebook section while Tools is collapsed.
- Cancel an import without retaining its preview or confirmation controls;
  allow the same notebook file to be selected again while preserving pipeline
  plans and drafts.
- Align native browser coverage with Tools initially closed, opened explicitly
  for sidebar actions, and closed again after those actions.
- Prepare the AGILAB and SDK compatibility release for validated Pydantic 2.14
  and Polars 2 runtimes; update the affected SDK versions and exact dependency
  pins while preserving existing builtin app and template constraints.

### Changed

- Published AGILAB `2026.10.13` to PyPI for `agi-env`, `agi-gui`, `agi-pages`, `agi-node`, `agi-cluster`, `agi-core`, `agi-apps`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.10.12] - 2026-10-12

GitHub Release: https://github.com/ThalesGroup/agilab/releases/tag/v2026.10.12

### Operator workbench and shared React interface

- Add seven operator profiles, four context panes, and a searchable Cmd/Ctrl+K
  palette; preserve the selected project and pane layout between browser visits.
- Render each exported notebook map and curve once, retaining the returned
  view for inspection and preserving authored Python stages and result variables.
- Keep verified demo evidence and downloads available in minimal UI installations;
  explain the optional scientific dependencies before starting a demo.
- Keep installation, execution, and project switching behind explicit review,
  reject stale targets, and consume each approved action once.
- Include the updated shared React interface assets in the package release while
  retaining editable, executable notebook exports and SDK-selected app workers.
- Repair the web coverage environment and the general GUI test deadline, cover
  notebook and execution recovery contracts, and measure the current GUI package
  paths instead of retired flat module locations.
- Prepare a coordinated `2026.10.12` release of `agilab`, `agi-web`, `agi-gui`,
  and `agi-pages`; preserve the existing SDK and scientific app package versions.

### Changed

- Published AGILAB `2026.10.12` to PyPI for `agi-gui`, `agi-web`, `agi-pages`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.10.11] - 2026-10-11

GitHub Release: https://github.com/ThalesGroup/agilab/releases/tag/v2026.10.11

### Changed

- Published AGILAB `2026.10.11` to PyPI for `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.


## [2026.10.10.1] - 2026-10-11

GitHub Release: https://github.com/ThalesGroup/agilab/releases/tag/v2026.10.10_1-3

### Dynamic worker loading and installed app contracts

- Require the SDK's dynamic loader for app-worker entrypoints. The PyTorch
  playground refresh action now follows that loader instead of importing its
  worker class directly.
- Include agi-core in the 14 builtin manager manifests and five creation
  templates. Remove development-only SDK source paths from packaged apps so
  installed managers resolve their SDK dependencies from packages.
- Reject direct worker imports in the mandatory public app-contract checks;
  the private apps reuse the same guard from their pinned AGILAB source.
- Use the SDK local-Python mode in new workflow templates and translate the
  former `local` label when replaying shorthand notebook stages. Preserve the
  execution of edited Python cells, including CSV transformations.
- Require a deployed worker for every AGI.run mode, including local-Python
  mode 0. Explain this SDK prerequisite in exported notebooks and handoffs
  without adding installation stages to the authored plan.
- Support the native file-picker popover in workflow pages, including inside
  containers, so CSV selection no longer interrupts notebook export. Consume
  completed upload events once to preserve selection without repeated reruns.
- Keep installed SDK deployments on package dependencies when a source
  checkout is present. Only explicit source environments may select the
  checkout SDK projects; retain protection against rewriting local projects.
- Prepare the affected app, web, page, umbrella, agi-cluster and agi-core
  packages at 2026.10.10.1. Unchanged agi-env and agi-node retain their versions.
- Give the GUI general coverage group 25 minutes for its more than 260
  isolated test processes. Both publication preflights for the unpublished
  2026.10.10 candidate reached the former 16-minute limit. Preserve its tag
  and prepare the hotfix under the new v2026.10.10_1 tag.
- Build the candidate SDK wheels once for the builtin test preflight and make
  them available to the isolated app resolvers before publication. Check the
  resolved SDK versions before running each suite, preserve authored app
  manifests, and keep actual PyPI installation qualification separate.
- Reuse that SDK wheel builder for the fresh-clone newcomer release proof.
  Build the clone's four SDK packages and agi-web, keep their wheels available
  through installation and notebook import, and verify the versions installed
  in its manager environment. Declare these dependency-downloading source
  proofs as online with explicit PyPI plus candidate wheels; preserve the SDK's
  offline wheelhouse policy and qualify offline installation separately.
  Isolate inherited resolver settings before building those candidates as well
  as before running the proofs, without changing the caller's environment.

### Changed

- Published AGILAB `2026.10.10.1` to PyPI for `agi-gui`, `agi-web`, `agi-pages`, `agi-cluster`, `agi-core`, `agi-app-mission-decision`, `agi-app-pandas-execution`, `agi-app-polars-execution`, `agi-app-flight-telemetry`, `agi-app-multi-dag`, `agi-app-weather-forecast`, `agi-app-sklearn-pipeline`, `agi-app-data-quality-gate`, `agi-app-pytorch-playground`, `agi-app-learning-assessment`, `agi-app-uav-relay-queue`, `agi-apps`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.10.08] - 2026-10-08

GitHub Release: https://github.com/ThalesGroup/agilab/releases/tag/v2026.10.08

Prepared for the 2026.10.08 release.

### Native web and notebook responsiveness

- Paginate native tables at 100 rows while preserving access to all supplied
  rows and selections across pages. Reuse unchanged cells during busy updates,
  keep page navigation inside forms safe, and clamp the page when results shrink.
- On a 1,000-row frontend fixture under Chromium CPU slowdown ×4, median
  selection time falls from 445.15 to 133.05 ms. This is a browser measurement;
  physical low-power hardware and scientific workloads are not qualified.

### Offline qualification and release evidence

- Add source-pinned offline qualification with manifest integrity, executable
  bytecode binding, isolated network policies and owned-descendant cleanup.
  Document the builtin/private science, native web and fresh-kernel notebook
  qualification boundaries; actual Linux dataplane execution remains to qualify.
- Sign generated release-proof commits through the GitHub API with expected-head
  protection, and separate manual dispatch concurrency from pull-request checks.
- Update agi-web, agi-gui, agi-pages and agilab together; retain other package
  versions and their exact dependency pins. Publication evidence is added after
  the protected release workflow succeeds.

### Changed

- Published AGILAB `2026.10.08` to PyPI for `agi-gui`, `agi-web`, `agi-pages`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.10.07.1] - 2026-10-08

GitHub Release: https://github.com/ThalesGroup/agilab/releases/tag/v2026.10.07_1

- Fix Plotly charts in native Jupyter widgets: apply SVG and modebar styles
  inside each shadow root, preserve the figure height, and resize only when
  the available width changes. This prevents the growing-chart layout loop.

### Changed

- Published AGILAB `2026.10.07.1` to PyPI for `agi-gui`, `agi-web`, `agi-pages`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.10.07] - 2026-10-07

GitHub Release: https://github.com/ThalesGroup/agilab/releases/tag/v2026.10.07

### Published packages

This release publishes `agi-web`, `agi-gui`, `agi-pages`,
`agi-app-learning-assessment`, `agi-apps`, and `agilab` at `2026.10.07`
(`2026.10.7` on PyPI). Their exact dependency pins are updated together.
Unchanged core, environment, node, cluster, and other app packages retain their
current versions. Publication completed in the
[release workflow](https://github.com/ThalesGroup/agilab/actions/runs/37613918980).
The [hosted demo](https://jpmorard-agilab.hf.space/) runs this release, and its
publication attempt and deployed commit are recorded in the
[release proof](docs/source/release-proof.rst).

### Web layout, accessibility, and responsiveness

- Wrap long project names and native option labels on narrow screens; keep
  analysis and settings content within the viewport.
- Bring the project actions into the mobile workspace and preserve a visible
  workspace loading state while Python views update.
- Give radio options distinct accessible names, add keyboard navigation and
  tab/panel associations, and return focus when dialogs and contextual tools close.
- Mask newly entered sensitive settings values and describe the Iris demo plots
  with meaningful alternative text.
- Select a headless Matplotlib backend for the threaded native HTTP host so
  opening a plot does not start the macOS GUI from a worker thread.
- Reuse unchanged native-host nodes and map/curve geometry during local
  interactions. The synthetic CPU-throttled browser measurements cover retained
  controls, all plotted points, and notebook assets; they do not establish timings
  on a particular low-power machine or include Python/network execution.

### Builtin application robustness

- Reject malformed Learning Assessment dossier collections before restoring a
  session. Attempts, reviews, practical reviews, and source checks must contain
  objects, so invalid imported data fails with a clear validation error.

### Security

- Reject embedded credentials in connector URI user information, query fields,
  and raw authentication references. Persist and print safe catalog evidence for
  invalid definitions while retaining validation failures and secret counts.
  Credential references remain unresolved during contract-only validation.

### GitHub maintenance

- Enable weekly CodeQL default setup for Actions, JavaScript/TypeScript, and Python.
- Align workflows and the locked-tools composite action on the verified
  `setup-uv` 10.2.0 commit and preserve cache pruning.
- Select the existing `test-ui` dependency group for GUI coverage chunks.

### Release publication

- Require a pre-existing release tag bound to the exact publication commit before
  PyPI publishing and GitHub release-asset attachment. Missing or mismatched tags
  stop the workflow before uploads; release creation verifies the existing tag.

### Changed

- Published AGILAB `2026.10.07` to PyPI for `agi-gui`, `agi-web`, `agi-pages`, `agi-app-learning-assessment`, `agi-apps`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.10.05.1] - 2026-10-06

GitHub Release: https://github.com/ThalesGroup/agilab/releases/tag/v2026.10.05_1

### Contextual tools — hotfix `2026.10.05.1`

- Start the Python tools panel closed on desktop and mobile. Open it from the
  React header's Tools menu, or the Tools button on a standalone Python page.
- Keep controls mounted when the panel closes, preserving drafts, forms and
  selected tabs. Escape and Close tools return focus to the opening control.
- Retain project, dataframe, workflow and environment tools alongside native
  React navigation, analysis views and executable notebook exports.
- Update `agi-web`, `agi-gui`, `agi-pages` and `agilab` together; retain the
  existing versions of the other framework packages.

### Changed

- Published AGILAB `2026.10.05.1` to PyPI for `agi-gui`, `agi-web`, `agi-pages`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.10.05] - 2026-10-05

GitHub Release: https://github.com/ThalesGroup/agilab/releases/tag/v2026.10.05

### Changed

- Published AGILAB `2026.10.05` to PyPI for `agi-node`, `agi-cluster`, `agi-core`, `agi-apps`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.
- Simplify the native home journey and retain notebook entry points in secondary sections. Edit Workflow template parameters through labelled fields, with lossless draft state and an explicit advanced JSON editor.
- Add explicit versioned pipeline templates, visible drift, guarded execution and notebook export, and reviewed legacy conversion with source backups.
- Prepare targeted retry and partial rerun of multi-app DAG branches through the durable runner, preserving unrelated results and recovery controls.
- Preserve complete imported notebook sources and expose original or reviewed edited re-exports, with cumulative explicit setup conversion and recoverable runtime diagnostics.

- Keep native hosted demo profiles installable after source pruning: exclude the source-only UI test group and resolve excluded view/app providers from their complete release wheels. Refresh the capability catalog and the two new app license inventories.

- Use the native React interface and Python view adapter throughout the UI,
  without a Streamlit runtime dependency. Keep Python application authoring
  and notebook exports with the shared React/AnyWidget views.
- Coordinate the affected package versions at 2026.10.4. Preserve the
  publication routes: 11 built-in app payloads through PyPI and three through
  GitHub Release archives, covering all 14 built-in applications.
- Document installation and notebook use outside the source checkout,
  including the separate private application distribution channel.

### Fixed

- Add the Minimal and R Runtime Bridge payloads and their catalog entries.
  Make Minimal execute CSV/Parquet pass-through jobs with persisted output.
- Keep Python container state isolated between native UI sessions.
- Execute retained Python views and callbacks safely under Jupyter's active
  event loop, preserving session context and script state.
- Rebase both core and native UI library source paths when copying a built-in
  application into the user apps directory, including notebook-created apps.
- Install explicit optional view dependencies for the isolated GUI release
  validation profile.


### Planned corrective release 2026.10.5

Planned tag: `v2026.10.05`. Publication evidence remains bound to the last
successful release until the new publishing workflow completes.

Fixes:

- Format prospective Windows dataset share mappings without probing the SMB
  share, avoiding stalls before the guarded mapping operation.
- Install the declared dependencies of the hosted notebook demos before their
  startup and notebook checks, including Altair for the analysis views.
- Preserve existing Hugging Face storage rules while registering the bundled
  Graphviz JavaScript asset for Git LFS before uploading a fresh Space.

Release scope:

- Update only `agi-node`, `agi-cluster`, `agi-core`, `agi-apps` and
  `agilab` to `2026.10.5`; retain the other 30 published packages at
  `2026.10.4` and preserve all earlier release versions and tags.
- Keep the native React interface, Python views and notebook exports on their
  existing application contracts.

## [2026.09.21.2] - 2026-09-23

GitHub Release: https://github.com/ThalesGroup/agilab/releases/tag/v2026.09.21_2

### Fixed

- Include the five RTX Agent Demo variants and their verified resources in
  built distributions, so packaged demo loaders work outside the source checkout.
- Preserve worker identity in sparse Dask and service plans, including service
  result routing back to the initialized worker slot.
- Bind connector HTTP probes to validated destinations, preserve TLS hostname
  checks, and reject unsupported proxies and unsafe credential headers.
- Open SQLite probe files read-only and reject invalid connector catalogs before
  execution; report actual network attempts without persisting credentials.
- Deliver the Qwen RTX demo flavour and build metrics added since 2026.09.21.1.
- Refresh coverage badges from the audited source measurements.

### Changed

- Published AGILAB `2026.09.21.2` to PyPI for `agi-env`, `agi-gui`, `agi-pages`, `agi-node`, `agi-cluster`, `agi-core`, `agi-apps`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.09.21.1] - 2026-09-22

GitHub Release: https://github.com/ThalesGroup/agilab/releases/tag/v2026.09.21_1

Publication evidence: [successful publishing workflow, attempt 1](https://github.com/ThalesGroup/agilab/actions/runs/35701961797/attempts/1).

### Fixed

- Updated the standalone Qwen forecast replay recipe to Transformers 5.17.0
  to address four dependency advisories. Preserved the original build receipt
  and added fresh real-model replay checks with the patched environment.
- Added guarded replay export so dependency updates retain the original
  generated application, model identity, build timing, and verification history.

### Changed

- Published AGILAB `2026.09.21.1` to PyPI for `agilab`.

## [2026.09.21] - 2026-09-21

GitHub Release: https://github.com/ThalesGroup/agilab/releases/tag/v2026.09.21

Publication evidence: [successful recovery workflow, attempt 2](https://github.com/ThalesGroup/agilab/actions/runs/35589025870/attempts/2).

### Added

- Packaged Agent Demo gallery with five original Astra demos and five verified
  local Qwen builds: Iris, Demand Forecast, Text Atlas, Free-threading, and
  MILP Energy Lab, including their notebooks, data, build receipts, and replay
  resources.
- Added the `agilab-notebook-demo` and `agilab-notebook-adoption` commands.
- Added stateful notebook import, prerequisite checks, and fresh-process
  workflow verification.
- Added bounded agent experiment execution, persisted approval and attempt
  state, and independent evidence verification.

### Fixed

- Isolated notebook-demo execution and verified replay-bundle provenance.
- Recovered lazy UI imports after hosted-demo module cleanup.

### Changed

- Published AGILAB `2026.09.21` to PyPI for `agi-env`, `agi-gui`, `agi-pages`, `agi-node`, `agi-cluster`, `agi-core`, `agi-apps`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.09.09] - 2026-09-11

GitHub Release: https://github.com/ThalesGroup/agilab/releases/tag/v2026.09.09-1

Publication evidence: [successful recovery workflow](https://github.com/ThalesGroup/agilab/actions/runs/34578309790).

### Changed

- Published AGILAB `2026.09.09` to PyPI for `agi-env`, `agi-gui`, `agi-page-timeseries-forecast`, `agi-page-live-artifacts`, `agi-page-geospatial-map`, `agi-page-network-map`, `agi-page-feature-attribution`, `agi-page-training-report`, `agi-pages`, `agi-node`, `agi-cluster`, `agi-core`, `agi-app-data-quality-gate`, `agi-app-learning-assessment`, `agi-apps`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.
- Added an offline first-proof execution tour and a replayable guided drift
  lesson in Learning & Assessment.
- Added frozen skill receipts, source-linked evidence graph explanations, and
  replayable telemetry feature analysis.
- Added declarative data-quality rules with hashed evaluation evidence.
- Added read-only MCP and CLI artifact previews linked to saved manifests and
  verified against the recorded artifact hash.
- Corrected agent commit signing attribution and recorded the confirmed
  operator separately from agent/runtime metadata.
- Improved DAG execution selection, stage navigation, and inspection of run
  evidence and neighboring stages.
- Kept analysis artifacts consistent and fresh across forecast, live-artifact,
  geospatial, network, feature-attribution, and training-report pages.
- Aligned worker-pool deadlines and capacity with the selected executor's
  execution contract.
- Added the `Free Threading :: 1 - Unstable` classifier to the five framework
  distributions and an isolated installed-wheel compatibility probe. The probe
  records build, dependency-installation, import/GIL, and worker-result evidence;
  free-threaded runtime compatibility remains unverified where dependency wheels
  are unavailable.
- Bound release proof to exact publication attempts and clarified public
  package routes and publication status.

## [2026.09.07] - 2026-09-07

GitHub Release: https://github.com/ThalesGroup/agilab/releases/tag/v2026.09.07

- Renamed the app to **Learning & Assessment**, with project identifier
  `learning_assessment_project` and standalone package
  `agi-app-learning-assessment`. The former `agi-app-tescia-diagnostic`
  distribution installs the new package, and its project discovery aliases
  remain available. TeSciA names the original diagnostic collection; existing
  user data and the diagnostic evidence schemas are preserved.

### Changed

- Published AGILAB `2026.09.07` to PyPI for `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.07.31] - 2026-07-31

GitHub Release: https://github.com/ThalesGroup/agilab/releases/tag/v2026.07.31

Release target: **2026.07.31 (Guillaume-Demets)**

### Security

- Confined external app resources, generated runtime commands, public UI binds,
  and PyPI-installed app payloads to explicit trust boundaries.
- Redacted secrets from MCP-derived evidence, exposed the effective MCP read
  boundary, and standardized JSON-RPC error reporting.
- Locked privileged CI tools and required supply-chain evidence before release.

### Added

- Registered FCAS worker handoffs in manager-side MLflow tracking.
- Added routing decision timing by demand load and Parquet-backed allocation
  step analysis.
- Exposed shipped CLI subcommands directly through `agilab --help`.

### Fixed

- Made Streamlit app and page imports recover from concurrent renders, stale
  runtime symbols, and unavailable persisted cluster shares without a restart.
- Restored safe ORCHESTRATE manager dependency loading, declared installer
  dependency enforcement, deterministic remote-worker Python selection,
  timed-out worker cleanup, and proven cluster shutdown handling.
- Unified built-in `lab_stages.toml` renderability checks and stage keys,
  repaired multi-app DAG WORKFLOW rendering, and pinned its real two-app
  execution contract.
- Recovered notebook sidecars across Python ABI changes and gave app-owned
  analysis pages priority in notebook exports.
- Corrected distribution-cache invalidation, app-provided distribution inputs,
  and manager registration when MLflow tracking is disabled.
- Restored deterministic release and CI gates, the root test suite, exact
  release-proof evidence, and generated coverage badge geometry.

### Changed

- Published AGILAB `2026.07.31` to PyPI for `agi-env`, `agi-gui`, `agi-page-app-ui`, `agi-page-decision-evidence`, `agi-page-geospatial-map`, `agi-page-geospatial-3d`, `agi-page-network-map`, `agi-page-routing-model-comparison`, `agi-page-queue-health`, `agi-page-relay-health`, `agi-page-promotion-gate`, `agi-pages`, `agi-node`, `agi-cluster`, `agi-core`, `agi-app-mission-decision`, `agi-app-pandas-execution`, `agi-app-polars-execution`, `agi-app-flight-telemetry`, `agi-app-weather-forecast`, `agi-app-sklearn-pipeline`, `agi-app-data-quality-gate`, `agi-app-pytorch-playground`, `agi-app-tescia-diagnostic`, `agi-app-uav-relay-queue`, `agi-apps`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.
- Aligned PROJECT page filenames and visible naming contracts while preserving
  bounded compatibility aliases.
- Folded the source-only `weather_forecast_legacy_project` clone into
  `weather_forecast_project`, while preserving the retired project ID and
  Python import paths as compatibility aliases and moving the multi-app DAG
  example to the maintained weather app.
- Replaced stale generated package diagrams with curated, freshness-checked
  architecture maps and synchronized the canonical documentation mirror.

## [2026.07.17.1] - 2026-07-23

GitHub Release: https://github.com/ThalesGroup/agilab/releases/tag/v2026.07.17_1

### Changed

- Published AGILAB `2026.07.17.1` to PyPI for `agi-page-queue-health`, `agi-page-relay-health`, `agi-pages`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.
- Aligned clean and source installers with the repository Python pin and
  validated standard-GIL interpreter selections before replacing an existing
  environment.
- Expanded Apple-silicon local/offline model compatibility to MLX 0.32.
- Hardened post-publish recovery against stale PyPI index data and made
  Hugging Face Space publication independent of the `hf` CLI.

### Fixed

- Isolated queue and relay resilience runtime sessions by app scope, revalidated
  live environment identity after page transitions, and centralized their
  shared presentation helpers in `agi-pages` so stale state cannot leak across
  analysis pages (#833).
- Fixed ORCHESTRATE custom argument forms so they import within the selected
  app source scope, including LinkSim forms.

## [2026.07.17] - 2026-07-17

GitHub Release: https://github.com/ThalesGroup/agilab/releases/tag/v2026.07.17

### Security

- Hardened shared-path resolution and artifact path joins so shared datasets,
  outputs, and evidence stay confined to the resolved cluster-share root and
  reject traversal outside it (#802).
- Made project/archive replacement transactional and tightened generated-code,
  connector, SSH transport, and model-loading trust checks so invalid inputs
  fail closed without replacing live state.

### Added

- Added workflow cockpit/autopilot preflight and machine-readable workflow
  automation evidence for reviewing dependency-aware execution before a run.
- Added routing demand-matrix analysis and improved notebook import/export
  round-trip evidence and safety checks.

### Changed

- Published AGILAB `2026.07.17` to PyPI for `agi-env`, `agi-gui`, `agi-web`, `agi-page-app-ui`, `agi-page-simplex-map`, `agi-page-decision-evidence`, `agi-page-timeseries-forecast`, `agi-page-live-artifacts`, `agi-page-geospatial-map`, `agi-page-geospatial-3d`, `agi-page-network-map`, `agi-page-routing-model-comparison`, `agi-page-queue-health`, `agi-page-relay-health`, `agi-page-scenario-cockpit`, `agi-page-promotion-gate`, `agi-page-feature-attribution`, `agi-page-training-report`, `agi-pages`, `agi-node`, `agi-cluster`, `agi-core`, `agi-app-mission-decision`, `agi-app-pandas-execution`, `agi-app-polars-execution`, `agi-app-flight-telemetry`, `agi-app-multi-dag`, `agi-app-weather-forecast`, `agi-app-sklearn-pipeline`, `agi-app-data-quality-gate`, `agi-app-pytorch-playground`, `agi-app-uav-relay-queue`, `agi-apps`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.
- Built default Dask scheduler and worker port ranges into the code and moved
  scheduler/worker port selection to a bounded port range so firewalled cluster
  nodes can be provisioned without ad hoc port edits.
- Defaulted new installs to Python 3.14 and forced a GIL (non-free-threaded)
  Python interpreter for end-user installs so the packaged runtime matches the
  supported worker build path.
- Routed generated artifacts through the configured output roots so exports
  honor explicit export directories and active workflow data roots before any
  local fallback path (#798).
- Prepared cluster environments concurrently and exposed bounded live
  deployment and worker logs through ORCHESTRATE.
- Updated Streamlit launchers, page templates, and page-config ownership for
  the current supported Streamlit contract.

### Fixed

- Hardened concurrent distributed-runtime lifecycle access and durable service
  state publication across start, restart, cleanup, transport, and background
  job flows, preventing stale ownership and leaked replacement processes
  (#815).
- Restored Windows core validation and preserved compatibility-shim module
  metadata across synchronized runtime namespaces.
- Corrected workflow run reattachment, app dependency synchronization, and
  shared-root input/output resolution across built-in projects.

### Removed

- Removed the obsolete inference-analysis page and its public bundle surface
  (#814).

## [2026.07.04] - 2026-07-04

GitHub Release: https://github.com/ThalesGroup/agilab/releases/tag/v2026.07.04

### Changed

- Published AGILAB `2026.07.04` to PyPI for `agi-env`, `agi-gui`, `agi-page-app-ui`, `agi-page-simplex-map`, `agi-page-inference-report`, `agi-page-live-artifacts`, `agi-page-geospatial-map`, `agi-page-geospatial-3d`, `agi-page-network-map`, `agi-pages`, `agi-node`, `agi-cluster`, `agi-core`, `agi-app-pytorch-playground`, `agi-apps`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.06.24] - 2026-06-24

GitHub Release: https://github.com/ThalesGroup/agilab/releases/tag/v2026.06.24

### Security

- Hardened data-connector live endpoint smoke checks so bearer-token probes
  refuse unsafe schemes, metadata/loopback/private targets, and cross-origin
  redirects before credentials are attached.

### Changed

- Published AGILAB `2026.06.24` to PyPI for `agi-env`, `agi-gui`, `agi-pages`, `agi-node`, `agi-cluster`, `agi-core`, `agi-app-mission-decision`, `agi-app-flight-telemetry`, `agi-app-weather-forecast`, `agi-app-pytorch-playground`, `agi-app-uav-relay-queue`, `agi-apps`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.
- Centralized built-in worker artifact directory resolution through the shared
  `agi-node` worker path contract so evidence exports honor explicit export
  roots, runtime share resolvers, and active workflow data roots before local
  fallback paths.
- Tightened public README production-boundary wording around the stable
  `agi-core` handoff surface.

### Fixed

- Corrected the data-quality built-in example README so it points readers to
  emitted artifacts instead of a nonexistent quality-gate report file.

## [2026.06.23] - 2026-06-23

GitHub Release: https://github.com/ThalesGroup/agilab/releases/tag/v2026.06.23

### Changed

- Published AGILAB `2026.06.23` to PyPI for `agi-env`, `agi-gui`, `agi-web`, `agi-page-app-ui`, `agi-page-simplex-map`, `agi-page-decision-evidence`, `agi-page-timeseries-forecast`, `agi-page-inference-report`, `agi-page-live-artifacts`, `agi-page-geospatial-map`, `agi-page-geospatial-3d`, `agi-page-network-map`, `agi-page-routing-model-comparison`, `agi-page-queue-health`, `agi-page-relay-health`, `agi-page-scenario-cockpit`, `agi-page-promotion-gate`, `agi-page-feature-attribution`, `agi-page-training-report`, `agi-pages`, `agi-node`, `agi-cluster`, `agi-core`, `agi-app-mission-decision`, `agi-app-pandas-execution`, `agi-app-polars-execution`, `agi-app-flight-telemetry`, `agi-app-multi-dag`, `agi-app-weather-forecast`, `agi-app-sklearn-pipeline`, `agi-app-pytorch-playground`, `agi-app-tescia-diagnostic`, `agi-app-uav-relay-queue`, `agi-apps`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.06.20] - 2026-06-20

GitHub Release: https://github.com/ThalesGroup/agilab/releases/tag/v2026.06.20

### Changed

- Published AGILAB `2026.06.20` to PyPI for `agi-env`, `agi-gui`, `agi-web`, `agi-page-app-ui`, `agi-page-simplex-map`, `agi-page-decision-evidence`, `agi-page-timeseries-forecast`, `agi-page-inference-report`, `agi-page-live-artifacts`, `agi-page-geospatial-map`, `agi-page-geospatial-3d`, `agi-page-network-map`, `agi-page-routing-model-comparison`, `agi-page-queue-health`, `agi-page-relay-health`, `agi-page-scenario-cockpit`, `agi-page-promotion-gate`, `agi-page-feature-attribution`, `agi-page-training-report`, `agi-pages`, `agi-node`, `agi-cluster`, `agi-core`, `agi-app-mission-decision`, `agi-app-pandas-execution`, `agi-app-polars-execution`, `agi-app-flight-telemetry`, `agi-app-multi-dag`, `agi-app-weather-forecast`, `agi-app-sklearn-pipeline`, `agi-app-data-quality-gate`, `agi-app-pytorch-playground`, `agi-app-tescia-diagnostic`, `agi-app-uav-queue`, `agi-app-uav-relay-queue`, `agi-apps`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.06.19] - 2026-06-19

GitHub Release: https://github.com/ThalesGroup/agilab/releases/tag/v2026.06.19

### Changed

- Published AGILAB `2026.06.19` to PyPI for `agi-env`, `agi-gui`, `agi-pages`, `agi-node`, `agi-cluster`, `agi-core`, `agi-apps`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.06.18] - 2026-06-18

GitHub Release: https://github.com/ThalesGroup/agilab/releases/tag/v2026.06.18

### Changed

- Published AGILAB `2026.06.18` to PyPI for `agi-node`, `agi-cluster`, `agi-core`, `agi-apps`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.06.17] - 2026-06-17

GitHub Release: https://github.com/ThalesGroup/agilab/releases/tag/v2026.06.17

### Changed

- Published AGILAB `2026.06.17` to PyPI for `agi-cluster`, `agi-core`, `agi-apps`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.06.16] - 2026-06-16

GitHub Release: https://github.com/ThalesGroup/agilab/releases/tag/v2026.06.16

### Changed

- Published AGILAB `2026.06.16` to PyPI for `agi-page-geospatial-map`, `agi-page-geospatial-3d`, `agi-page-routing-model-comparison`, `agi-app-flight-telemetry`, `agi-apps`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.06.14.1] - 2026-06-14

GitHub Release: https://github.com/ThalesGroup/agilab/releases/tag/v2026.06.14.1

### Changed

- Published AGILAB `2026.06.14.1` to PyPI for `agi-env`, `agi-gui`, `agi-web`, `agi-page-simplex-map`, `agi-page-live-artifacts`, `agi-page-geospatial-3d`, `agi-page-network-map`, `agi-page-routing-model-comparison`, `agi-page-training-report`, `agi-pages`, `agi-node`, `agi-cluster`, `agi-core`, `agi-app-mission-decision`, `agi-app-flight-telemetry`, `agi-app-weather-forecast`, `agi-app-pytorch-playground`, `agi-app-uav-relay-queue`, `agi-apps`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.06.12] - 2026-06-12

GitHub Release: https://github.com/ThalesGroup/agilab/releases/tag/v2026.06.12

### Changed

- Published AGILAB `2026.06.12` to PyPI for `agi-env`, `agi-gui`, `agi-web`, `agi-page-simplex-map`, `agi-page-live-artifacts`, `agi-page-geospatial-3d`, `agi-page-network-map`, `agi-page-routing-model-comparison`, `agi-page-training-report`, `agi-pages`, `agi-node`, `agi-cluster`, `agi-core`, `agi-app-mission-decision`, `agi-app-flight-telemetry`, `agi-app-weather-forecast`, `agi-app-pytorch-playground`, `agi-app-uav-relay-queue`, `agi-apps`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.06.08] - 2026-06-08

GitHub Release: https://github.com/ThalesGroup/agilab/releases/tag/v2026.06.08

### Changed

- Published AGILAB `2026.06.08` to PyPI for `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.06.05] - 2026-06-05

GitHub Release: https://github.com/ThalesGroup/agilab/releases/tag/v2026.06.05

### Changed

- Published AGILAB `2026.06.05` to PyPI for `agi-cluster`, `agi-core`, `agi-app-pytorch-playground`, `agi-app-tescia-diagnostic`, `agi-apps`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.06.04.2] - 2026-06-04

GitHub Release: https://github.com/ThalesGroup/agilab/releases/tag/v2026.06.04.2

### Changed

- Published AGILAB `2026.06.04.2` to PyPI for `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.06.04.1] - 2026-06-04

GitHub Release: https://github.com/ThalesGroup/agilab/releases/tag/v2026.06.04.1

### Changed

- Published AGILAB `2026.06.04.1` to PyPI for `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.06.04] - 2026-06-04

GitHub Release: https://github.com/ThalesGroup/agilab/releases/tag/v2026.06.04

### Changed

- Published AGILAB `2026.06.04` to PyPI for `agi-env`, `agi-gui`, `agi-page-promotion-gate`, `agi-pages`, `agi-node`, `agi-cluster`, `agi-core`, `agi-app-mission-decision`, `agi-app-pandas-execution`, `agi-app-polars-execution`, `agi-app-flight-telemetry`, `agi-app-multi-dag`, `agi-app-weather-forecast`, `agi-app-sklearn-pipeline`, `agi-app-pytorch-playground`, `agi-app-tescia-diagnostic`, `agi-app-uav-relay-queue`, `agi-apps`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.06.02] - 2026-06-02

### Changed

- Published AGILAB `2026.06.02` to PyPI for `agi-env`, `agi-gui`, `agi-pages`, `agi-node`, `agi-cluster`, `agi-core`, `agi-apps`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.06.01] - 2026-06-01

### Changed

- Published AGILAB `2026.06.01` to PyPI for `agi-env`, `agi-gui`, `agi-web`, `agi-page-geospatial-map`, `agi-page-network-map`, `agi-pages`, `agi-node`, `agi-cluster`, `agi-core`, `agi-app-mission-decision`, `agi-app-flight-telemetry`, `agi-app-weather-forecast`, `agi-app-pytorch-playground`, `agi-app-uav-relay-queue`, `agi-apps`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.05.31.post1] - 2026-05-31

### Changed

- Published AGILAB `2026.05.31.post1` to PyPI for `agi-env`, `agi-gui`, `agi-web`, `agi-pages`, `agi-node`, `agi-cluster`, `agi-core`, `agi-app-pytorch-playground`, `agi-apps`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.05.31] - 2026-05-31

### Changed

- Published AGILAB `2026.05.31` to PyPI for `agi-env`, `agi-gui`, `agi-page-app-ui`, `agi-page-simplex-map`, `agi-page-decision-evidence`, `agi-page-timeseries-forecast`, `agi-page-inference-report`, `agi-page-live-artifacts`, `agi-page-geospatial-map`, `agi-page-geospatial-3d`, `agi-page-network-map`, `agi-page-routing-model-comparison`, `agi-page-queue-health`, `agi-page-relay-health`, `agi-page-scenario-cockpit`, `agi-page-promotion-gate`, `agi-page-feature-attribution`, `agi-page-training-report`, `agi-pages`, `agi-node`, `agi-cluster`, `agi-core`, `agi-app-mission-decision`, `agi-app-pandas-execution`, `agi-app-polars-execution`, `agi-app-flight-telemetry`, `agi-app-multi-dag`, `agi-app-weather-forecast`, `agi-app-sklearn-pipeline`, `agi-app-pytorch-playground`, `agi-app-tescia-diagnostic`, `agi-app-uav-relay-queue`, `agi-apps`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.05.30.post1] - 2026-05-30

### Changed

- Published AGILAB `2026.05.30.post1` to PyPI for `agi-env`, `agi-gui`, `agi-page-app-ui`, `agi-page-simplex-map`, `agi-page-decision-evidence`, `agi-page-timeseries-forecast`, `agi-page-inference-report`, `agi-page-live-artifacts`, `agi-page-geospatial-map`, `agi-page-geospatial-3d`, `agi-page-network-map`, `agi-page-routing-model-comparison`, `agi-page-queue-health`, `agi-page-relay-health`, `agi-page-scenario-cockpit`, `agi-page-promotion-gate`, `agi-page-feature-attribution`, `agi-page-training-report`, `agi-pages`, `agi-node`, `agi-cluster`, `agi-core`, `agi-app-mission-decision`, `agi-app-pandas-execution`, `agi-app-polars-execution`, `agi-app-flight-telemetry`, `agi-app-multi-dag`, `agi-app-weather-forecast`, `agi-app-sklearn-pipeline`, `agi-app-pytorch-playground`, `agi-app-tescia-diagnostic`, `agi-app-uav-relay-queue`, `agi-apps`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.05.30] - 2026-05-30

### Changed

- Published AGILAB `2026.05.30` to PyPI for `agi-env`, `agi-gui`, `agi-page-app-ui`, `agi-page-simplex-map`, `agi-page-decision-evidence`, `agi-page-timeseries-forecast`, `agi-page-inference-report`, `agi-page-live-artifacts`, `agi-page-geospatial-map`, `agi-page-geospatial-3d`, `agi-page-network-map`, `agi-page-routing-model-comparison`, `agi-page-queue-health`, `agi-page-relay-health`, `agi-page-scenario-cockpit`, `agi-page-promotion-gate`, `agi-page-feature-attribution`, `agi-page-training-report`, `agi-pages`, `agi-node`, `agi-cluster`, `agi-core`, `agi-app-mission-decision`, `agi-app-pandas-execution`, `agi-app-polars-execution`, `agi-app-flight-telemetry`, `agi-app-multi-dag`, `agi-app-weather-forecast`, `agi-app-sklearn-pipeline`, `agi-app-pytorch-playground`, `agi-app-tescia-diagnostic`, `agi-app-uav-relay-queue`, `agi-apps`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.05.29] - 2026-05-29

### Changed

- Published AGILAB `2026.05.29` to PyPI for `agi-env`, `agi-gui`, `agi-page-app-ui`, `agi-page-simplex-map`, `agi-page-decision-evidence`, `agi-page-timeseries-forecast`, `agi-page-inference-report`, `agi-page-live-artifacts`, `agi-page-geospatial-map`, `agi-page-geospatial-3d`, `agi-page-network-map`, `agi-page-queue-health`, `agi-page-relay-health`, `agi-page-scenario-cockpit`, `agi-page-promotion-gate`, `agi-page-feature-attribution`, `agi-page-training-report`, `agi-pages`, `agi-node`, `agi-cluster`, `agi-core`, `agi-app-mission-decision`, `agi-app-pandas-execution`, `agi-app-polars-execution`, `agi-app-flight-telemetry`, `agi-app-global-dag`, `agi-app-weather-forecast`, `agi-app-sklearn-pipeline`, `agi-app-pytorch-playground`, `agi-app-tescia-diagnostic`, `agi-app-uav-relay-queue`, `agi-apps`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.05.28] - 2026-05-28

### Changed

- Published AGILAB `2026.05.28` to PyPI for `agi-env`, `agi-gui`, `agi-page-app-ui`, `agi-page-simplex-map`, `agi-page-decision-evidence`, `agi-page-timeseries-forecast`, `agi-page-inference-report`, `agi-page-live-artifacts`, `agi-page-geospatial-map`, `agi-page-geospatial-3d`, `agi-page-network-map`, `agi-page-queue-health`, `agi-page-relay-health`, `agi-page-scenario-cockpit`, `agi-page-promotion-gate`, `agi-page-feature-attribution`, `agi-page-training-report`, `agi-pages`, `agi-node`, `agi-cluster`, `agi-core`, `agi-app-mission-decision`, `agi-app-pandas-execution`, `agi-app-polars-execution`, `agi-app-flight-telemetry`, `agi-app-global-dag`, `agi-app-weather-forecast`, `agi-app-sklearn-pipeline`, `agi-app-pytorch-playground`, `agi-app-tescia-diagnostic`, `agi-app-uav-relay-queue`, `agi-apps`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.05.26] - 2026-05-26

### Added

- Added the promoted sklearn pipeline proof example and packaged app path.
- Added a notebook sandbox bridge and notebook demo helpers for safer
  notebook-to-AGILAB handoff flows.
- Added audience bridge MVPs and roadmap documentation for Quarto/R, Excel,
  notebook, and evidence-oriented adopter paths.
- Added an R stage smoke app to validate R as an external stage runtime rather
  than a separate worker architecture.
- Added environment health diagnostics and clearer first-run security intake
  guidance.

### Changed

- Published AGILAB `2026.05.26` to PyPI for `agi-env`, `agi-gui`, `agi-page-app-ui`, `agi-page-simplex-map`, `agi-page-decision-evidence`, `agi-page-timeseries-forecast`, `agi-page-inference-report`, `agi-page-live-artifacts`, `agi-page-geospatial-map`, `agi-page-geospatial-3d`, `agi-page-network-map`, `agi-page-queue-health`, `agi-page-relay-health`, `agi-page-scenario-cockpit`, `agi-page-promotion-gate`, `agi-page-feature-attribution`, `agi-page-training-report`, `agi-pages`, `agi-node`, `agi-cluster`, `agi-core`, `agi-app-mission-decision`, `agi-app-pandas-execution`, `agi-app-polars-execution`, `agi-app-flight-telemetry`, `agi-app-global-dag`, `agi-app-weather-forecast`, `agi-app-sklearn-pipeline`, `agi-app-pytorch-playground`, `agi-app-tescia-diagnostic`, `agi-app-uav-relay-queue`, `agi-apps`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.
- Hardened static audit boundaries, dependency policy release gates, and
  release-readiness checks around PyPI retention and stale release metadata.

## [2026.05.25] - 2026-05-25

### Added

- Added a Kubernetes Job preview command (`agilab kubernetes-job`) that
  generates deterministic `batch/v1` Job manifests for running packaged AGILAB
  commands in an existing Kubernetes cluster.
- Added proof-capsule archive and signing contract support for stronger
  evidence handoff experiments.
- Added Voila notebook and Excel workbook proof bridges for notebook-first and
  spreadsheet-first adopters.
- Added a SQLite connector proof example and public demo route clarification.
- Added TeSciA classroom intake/progress flows and live-mode coverage.
- Added a pandas Cython speedup reference for execution-mode comparison docs.

### Changed

- Published AGILAB `2026.05.25` to PyPI for `agi-env`, `agi-gui`, `agi-page-app-ui`, `agi-page-simplex-map`, `agi-page-decision-evidence`, `agi-page-timeseries-forecast`, `agi-page-inference-report`, `agi-page-live-artifacts`, `agi-page-geospatial-map`, `agi-page-geospatial-3d`, `agi-page-network-map`, `agi-page-queue-health`, `agi-page-relay-health`, `agi-page-scenario-cockpit`, `agi-page-promotion-gate`, `agi-page-feature-attribution`, `agi-page-training-report`, `agi-pages`, `agi-node`, `agi-cluster`, `agi-core`, `agi-app-mission-decision`, `agi-app-pandas-execution`, `agi-app-polars-execution`, `agi-app-flight-telemetry`, `agi-app-global-dag`, `agi-app-weather-forecast`, `agi-app-pytorch-playground`, `agi-app-tescia-diagnostic`, `agi-app-uav-relay-queue`, `agi-apps`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.
- Hardened apps/pages runtime validation, agent capability boundaries, evidence
  safety, payload dependency bounds, robot UI coverage, and stale trace-lock
  cleanup.

## [2026.05.23] - 2026-05-23

### Changed

- Published AGILAB `2026.05.23` to PyPI for `agi-env`, `agi-gui`, `agi-page-app-ui`, `agi-page-simplex-map`, `agi-page-decision-evidence`, `agi-page-timeseries-forecast`, `agi-page-inference-report`, `agi-page-geospatial-map`, `agi-page-geospatial-3d`, `agi-page-network-map`, `agi-page-queue-health`, `agi-page-relay-health`, `agi-page-scenario-cockpit`, `agi-page-promotion-gate`, `agi-page-feature-attribution`, `agi-page-training-report`, `agi-pages`, `agi-node`, `agi-cluster`, `agi-core`, `agi-app-mission-decision`, `agi-app-pandas-execution`, `agi-app-polars-execution`, `agi-app-flight-telemetry`, `agi-app-global-dag`, `agi-app-weather-forecast`, `agi-app-pytorch-playground`, `agi-app-tescia-diagnostic`, `agi-app-uav-relay-queue`, `agi-apps`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.05.22] - 2026-05-22

### Changed

- Published AGILAB `2026.05.22` to PyPI for `agi-env`, `agi-gui`, `agi-page-app-ui`, `agi-page-simplex-map`, `agi-page-decision-evidence`, `agi-page-timeseries-forecast`, `agi-page-inference-report`, `agi-page-geospatial-map`, `agi-page-geospatial-3d`, `agi-page-network-map`, `agi-page-queue-health`, `agi-page-relay-health`, `agi-page-scenario-cockpit`, `agi-page-promotion-gate`, `agi-page-feature-attribution`, `agi-page-training-report`, `agi-pages`, `agi-node`, `agi-cluster`, `agi-core`, `agi-app-mission-decision`, `agi-app-pandas-execution`, `agi-app-polars-execution`, `agi-app-flight-telemetry`, `agi-app-global-dag`, `agi-app-weather-forecast`, `agi-app-pytorch-playground`, `agi-app-tescia-diagnostic`, `agi-app-uav-relay-queue`, `agi-apps`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.05.20] - 2026-05-19

### Changed

- Published AGILAB `2026.05.20` to PyPI for `agi-env`, `agi-gui`, `agi-page-simplex-map`, `agi-page-decision-evidence`, `agi-page-timeseries-forecast`, `agi-page-inference-report`, `agi-page-geospatial-map`, `agi-page-geospatial-3d`, `agi-page-network-map`, `agi-page-queue-health`, `agi-page-relay-health`, `agi-page-scenario-cockpit`, `agi-page-promotion-gate`, `agi-page-feature-attribution`, `agi-page-training-report`, `agi-page-pytorch-playground`, `agi-pages`, `agi-node`, `agi-cluster`, `agi-core`, `agi-app-mission-decision`, `agi-app-pandas-execution`, `agi-app-polars-execution`, `agi-app-flight-telemetry`, `agi-app-global-dag`, `agi-app-weather-forecast`, `agi-app-uav-relay-queue`, `agi-apps`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.05.18] - 2026-05-18

### Changed

- Published AGILAB `2026.05.18` to PyPI for `agi-env`, `agi-gui`, `agi-page-simplex-map`, `agi-page-decision-evidence`, `agi-page-timeseries-forecast`, `agi-page-inference-report`, `agi-page-geospatial-map`, `agi-page-geospatial-3d`, `agi-page-network-map`, `agi-page-queue-health`, `agi-page-relay-health`, `agi-page-scenario-cockpit`, `agi-page-promotion-gate`, `agi-page-feature-attribution`, `agi-page-training-report`, `agi-pages`, `agi-node`, `agi-cluster`, `agi-core`, `agi-app-mission-decision`, `agi-app-pandas-execution`, `agi-app-polars-execution`, `agi-app-flight-telemetry`, `agi-app-global-dag`, `agi-app-weather-forecast`, `agi-app-tescia-diagnostic`, `agi-app-uav-queue-project`, `agi-app-uav-relay-queue`, `agi-apps`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.05.17.post2] - 2026-05-17

### Fixed

- Republished the public AGILAB package set as `2026.05.17.post2` with all
  internal dependency pins aligned to the post-release package version.
- Restored clean package installability after PyPI retention removed the
  superseded `2026.5.17` releases.
- Kept the release proof and hosted Hugging Face Space evidence aligned with
  the corrective release tag.

## [2026.05.17.post1] - 2026-05-17

### Changed

- Published AGILAB `2026.05.17.post1` to PyPI for the public AGILAB package set.
- Updated GitHub release evidence under `v2026.05.17-5` so the release proof records the full public package publish and Hugging Face Space sync source snapshot.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.05.17] - 2026-05-17

### Changed

- Published AGILAB `2026.05.17` to PyPI for `agi-env`, `agi-gui`, `agi-page-simplex-map`, `agi-page-decision-evidence`, `agi-page-timeseries-forecast`, `agi-page-inference-report`, `agi-page-geospatial-map`, `agi-page-geospatial-3d`, `agi-page-network-map`, `agi-page-queue-health`, `agi-page-relay-health`, `agi-page-promotion-gate`, `agi-page-feature-attribution`, `agi-page-training-report`, `agi-pages`, `agi-node`, `agi-cluster`, `agi-core`, `agi-app-mission-decision`, `agi-app-pandas-execution`, `agi-app-polars-execution`, `agi-app-flight-telemetry`, `agi-app-global-dag`, `agi-app-weather-forecast`, `agi-app-tescia-diagnostic`, `agi-app-uav-queue-project`, `agi-app-uav-relay-queue`, `agi-apps`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.05.16] - 2026-05-16

### Changed

- Published AGILAB `2026.05.16` to PyPI for `agi-env`, `agi-gui`, `agi-page-simplex-map`, `agi-page-decision-evidence`, `agi-page-timeseries-forecast`, `agi-page-inference-report`, `agi-page-geospatial-map`, `agi-page-geospatial-3d`, `agi-page-network-map`, `agi-page-queue-health`, `agi-page-relay-health`, `agi-page-promotion-gate`, `agi-page-feature-attribution`, `agi-page-training-report`, `agi-pages`, `agi-node`, `agi-cluster`, `agi-core`, `agi-app-mission-decision`, `agi-app-pandas-execution`, `agi-app-polars-execution`, `agi-app-flight-telemetry`, `agi-app-global-dag`, `agi-app-weather-forecast`, `agi-app-tescia-diagnostic`, `agi-app-uav-queue-project`, `agi-app-uav-relay-queue`, `agi-apps`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.05.15.post1] - 2026-05-15

### Changed

- Published AGILAB `2026.05.15.post1` to PyPI for `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.05.15] - 2026-05-15

### Changed

- Published AGILAB `2026.05.15` to PyPI for `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.05.14] - 2026-05-14

### Changed

- Published AGILAB `2026.05.14` to PyPI for `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.05.12.post3] - 2026-05-12

### Changed

- Published AGILAB `2026.05.12.post3` to PyPI for `agi-env`, `agi-gui`, `agi-pages`, `agi-node`, `agi-cluster`, `agi-core`, `agi-apps`, and `agilab`.
- Kept the Trusted Publishing contract visible in the release workflow so each PyPI project/environment claim is auditable before upload.
- Used this corrective post release to prove fresh GitHub OIDC uploads instead of relying on skipped existing distributions.

## [2026.05.12.post2] - 2026-05-12

### Changed

- Published AGILAB `2026.05.12.post2` to PyPI for `agi-env`, `agi-gui`, `agi-pages`, `agi-node`, `agi-cluster`, `agi-core`, `agi-apps`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.05.12.post1] - 2026-05-12

### Changed

- Published AGILAB `2026.05.12.post1` to PyPI for `agi-env`, `agi-gui`, `agi-pages`, `agi-node`, `agi-cluster`, `agi-core`, `agi-apps`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.05.11] - 2026-05-11

### Changed

- Published AGILAB `2026.05.11` to PyPI for `agi-env`, `agi-gui`, `agi-node`, `agi-cluster`, `agi-core`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.05.09] - 2026-05-09

### Changed

- Published AGILAB `2026.05.09` to PyPI for `agi-env`, `agi-gui`, `agi-node`, `agi-cluster`, `agi-core`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.05.08] - 2026-05-08

### Changed

- Published AGILAB `2026.05.08` to PyPI for `agi-env`, `agi-gui`, `agi-node`, `agi-cluster`, `agi-core`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.05.07] - 2026-05-07

### Changed

- Published AGILAB `2026.05.07` to PyPI for `agi-env`, `agi-gui`, `agi-node`, `agi-cluster`, `agi-core`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.05.06] - 2026-05-06

### Changed

- Published AGILAB `2026.05.06` to PyPI for `agi-env`, `agi-gui`, `agi-node`, `agi-cluster`, `agi-core`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.05.05.post2] - 2026-05-06

### Changed

- Published AGILAB `2026.05.05.post2` to PyPI for `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.05.05.post1] - 2026-05-05

### Changed

- Published AGILAB `2026.05.05.post1` to PyPI for `agi-env`, `agi-gui`, `agi-node`, `agi-cluster`, `agi-core`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.05.05] - 2026-05-05

### Changed

- Published AGILAB `2026.05.05` to PyPI for `agi-env`, `agi-gui`, `agi-node`, `agi-cluster`, `agi-core`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.05.01.post4] - 2026-05-01

### Changed

- Published AGILAB `2026.05.01.post4` to PyPI for `agi-env`, `agi-gui`, `agi-node`, `agi-cluster`, `agi-core`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.05.01.post2] - 2026-05-01

### Changed

- Published AGILAB `2026.05.01.post2` to PyPI for `agi-env`, `agi-gui`, `agi-node`, `agi-cluster`, `agi-core`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.05.01.post1] - 2026-05-01

### Changed

- Published AGILAB `2026.05.01.post1` to PyPI for `agi-env`, `agi-gui`, `agi-node`, `agi-cluster`, `agi-core`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.05.01] - 2026-05-01

### Changed

- Published AGILAB `2026.05.01` to PyPI for `agi-env`, `agi-gui`, `agi-node`, `agi-cluster`, `agi-core`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.04.30.post4] - 2026-04-30

### Changed

- Published AGILAB `2026.04.30.post4` to PyPI for `agi-env`, `agi-gui`, `agi-node`, `agi-cluster`, `agi-core`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.04.30.post3] - 2026-04-30

### Changed

- Published AGILAB `2026.04.30.post3` to PyPI for `agi-env`, `agi-gui`, `agi-node`, `agi-cluster`, `agi-core`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.04.30.post2] - 2026-04-30

### Changed

- Published AGILAB `2026.04.30.post2` to PyPI for `agi-env`, `agi-gui`, `agi-node`, `agi-cluster`, `agi-core`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.04.30.post1] - 2026-04-30

### Changed

- Published AGILAB `2026.04.30.post1` to PyPI for `agi-env`, `agi-gui`, `agi-node`, `agi-cluster`, `agi-core`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.04.30] - 2026-04-30

### Changed

- Published AGILAB `2026.04.30` to PyPI for `agi-env`, `agi-gui`, `agi-node`, `agi-cluster`, `agi-core`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.04.29.post7] - 2026-04-29

### Changed

- Published AGILAB `2026.04.29.post7` to PyPI for `agi-env`, `agi-gui`, `agi-node`, `agi-cluster`, `agi-core`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.04.29.post6] - 2026-04-29

### Changed

- Published AGILAB `2026.04.29.post6` to PyPI for `agi-env`, `agi-gui`, `agi-node`, `agi-cluster`, `agi-core`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.04.29.post5] - 2026-04-29

### Changed

- Published AGILAB `2026.04.29.post5` to PyPI for `agi-env`, `agi-gui`, `agi-node`, `agi-cluster`, `agi-core`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.04.29.post4] - 2026-04-29

### Changed

- Published AGILAB `2026.04.29.post4` to PyPI for `agi-env`, `agi-gui`, `agi-node`, `agi-cluster`, `agi-core`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.04.29.post3] - 2026-04-29

### Changed

- Published AGILAB `2026.04.29.post3` to PyPI for `agi-env`, `agi-gui`, `agi-node`, `agi-cluster`, `agi-core`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.04.29.post2] - 2026-04-29

### Changed

- Published AGILAB `2026.04.29.post2` to PyPI for `agi-env`, `agi-gui`, `agi-node`, `agi-cluster`, `agi-core`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.04.29.post1] - 2026-04-29

### Changed

- Published AGILAB `2026.04.29.post1` to PyPI for `agi-env`, `agi-gui`, `agi-node`, `agi-cluster`, `agi-core`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.04.28.post5] - 2026-04-28

### Changed

- Published AGILAB `2026.04.28.post5` to PyPI for `agi-env`, `agi-gui`, `agi-node`, `agi-cluster`, `agi-core`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.04.28.post4] - 2026-04-28

### Changed

- Published AGILAB `2026.04.28.post4` to PyPI for `agi-env`, `agi-gui`, `agi-node`, `agi-cluster`, `agi-core`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.04.28.post3] - 2026-04-28

### Changed

- Published AGILAB `2026.04.28.post3` to PyPI for `agi-env`, `agi-gui`, `agi-node`, `agi-cluster`, `agi-core`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.04.28.post2] - 2026-04-28

### Changed

- Published AGILAB `2026.04.28.post2` to PyPI for `agi-env`, `agi-gui`, `agi-node`, `agi-cluster`, `agi-core`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.04.28.post1] - 2026-04-28

### Changed

- Published AGILAB `2026.04.28.post1` to PyPI for `agi-env`, `agi-gui`, `agi-node`, `agi-cluster`, `agi-core`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.4.27.post9] - 2026-04-27

### Changed

- Published AGILAB `2026.4.27.post9` to PyPI for `agi-env`, `agi-gui`, `agi-node`, `agi-cluster`, `agi-core`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.4.27.post8] - 2026-04-27

### Changed

- Published AGILAB `2026.4.27.post8` to PyPI for `agi-env`, `agi-gui`, `agi-node`, `agi-cluster`, `agi-core`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.4.27.post7] - 2026-04-27

### Changed

- Published AGILAB `2026.4.27.post7` to PyPI for `agi-env`, `agi-gui`, `agi-node`, `agi-cluster`, `agi-core`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.4.27.post6] - 2026-04-27

### Changed

- Published AGILAB `2026.4.27.post6` to PyPI for `agi-env`, `agi-gui`, `agi-node`, `agi-cluster`, `agi-core`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.4.27.post5] - 2026-04-27

### Changed

- Published AGILAB `2026.4.27.post5` to PyPI for `agi-env`, `agi-node`, `agi-cluster`, `agi-core`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.4.27.post4] - 2026-04-27

### Changed

- Published AGILAB `2026.4.27.post4` to PyPI for `agi-env`, `agi-node`, `agi-cluster`, `agi-core`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.4.27.post3] - 2026-04-27

### Changed

- Published AGILAB `2026.4.27.post3` to PyPI for `agi-env`, `agi-node`, `agi-cluster`, `agi-core`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.4.27.post2] - 2026-04-26

### Changed

- Published AGILAB `2026.4.27.post2` to PyPI for `agi-env`, `agi-node`, `agi-cluster`, `agi-core`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.4.27.post1] - 2026-04-26

### Changed

- Published AGILAB `2026.4.27.post1` to PyPI for `agi-env`, `agi-node`, `agi-cluster`, `agi-core`, and `agilab`.
- Updated release metadata so public docs, changelog, PyPI, and GitHub Releases point to the same source tag.
- Kept release automation active so future PyPI publishes create or update the matching GitHub Release after pushing the tag.

## [2026.4.27] - 2026-04-24

### Changed

- Published AGILAB `2026.4.27` to PyPI for `agilab`, `agi-core`,
  `agi-env`, `agi-node`, and `agi-cluster`.
- Aligned the latest GitHub Release page with the PyPI-published code.
- Added release automation so future PyPI publishes create or update the
  matching GitHub Release after pushing the tag.

## [2026.04.25] - 2026-04-24

### Added

- Added `tools/kpi_evidence_bundle.py`, a machine-readable cross-KPI evidence
  bundle for overall public evaluation.
- Added `tools/production_readiness_report.py` evidence reporting for the
  bounded production-readiness pilot scope.
- Added public Hugging Face Space smoke checks covering Streamlit health, base
  app, `flight_telemetry_project`, `view_maps`, `view_maps_network`, and public app-tree
  guardrails.
- Added public KPI evidence in README/docs for ease of adoption, research
  experimentation, engineering prototyping, strategic potential, and production
  readiness.

### Changed

- Promoted the public AGILAB Hugging Face demo compatibility slice from
  `documented` to `validated` after smoke coverage and private-app guardrails.
- Published the first GitHub Release page for AGILAB so external reviewers can
  inspect release notes without relying only on tags or PyPI metadata.
- Made benchmark mode selection explicit in the public runtime flow.
- Clarified MLOps positioning: AGILAB is a research/prototyping workbench and
  controlled pilot surface, not a production MLOps replacement.

### Fixed

- Fixed hosted analysis-page routing so public demo views do not fall back to
  `127.0.0.1`.
- Fixed missing Flight seed dataset handling on Hugging Face Spaces.
- Fixed notebook export/app-root handling for public first-run snippets.
- Fixed view-map network settings persistence and related public analysis-page
  behavior.

### Validation

- `tools/kpi_evidence_bundle.py --compact --run-hf-smoke`: pass, including live
  Hugging Face route checks and no non-public app entries.
- `tools/sync_docs_source.py --verify-stamp`: pass.
- Pull request checks for the evidence bundle and release-readiness changes:
  pass.

### Scope Limits

- AGILAB is still alpha-stage public software.
- This release improves release ergonomics, public evidence, and demo
  reliability; it does not add production model serving, feature stores, online
  monitoring, drift detection, enterprise governance, or broad remote-topology
  certification.

[2026.06.04]: https://github.com/ThalesGroup/agilab/releases/tag/v2026.06.04
[2026.06.04.1]: https://github.com/ThalesGroup/agilab/releases/tag/v2026.06.04.1
[2026.06.04.2]: https://github.com/ThalesGroup/agilab/releases/tag/v2026.06.04.2
[2026.06.05]: https://github.com/ThalesGroup/agilab/releases/tag/v2026.06.05
[2026.06.08]: https://github.com/ThalesGroup/agilab/releases/tag/v2026.06.08
[2026.06.12]: https://github.com/ThalesGroup/agilab/releases/tag/v2026.06.12
[2026.06.13.1]: https://github.com/ThalesGroup/agilab/releases/tag/v2026.06.13.1
[2026.06.14.1]: https://github.com/ThalesGroup/agilab/releases/tag/v2026.06.14.1
[2026.06.16]: https://github.com/ThalesGroup/agilab/releases/tag/v2026.06.16
[2026.06.17]: https://github.com/ThalesGroup/agilab/releases/tag/v2026.06.17
[2026.06.18]: https://github.com/ThalesGroup/agilab/releases/tag/v2026.06.18
[2026.06.19]: https://github.com/ThalesGroup/agilab/releases/tag/v2026.06.19
[2026.06.20]: https://github.com/ThalesGroup/agilab/releases/tag/v2026.06.20
[2026.06.23]: https://github.com/ThalesGroup/agilab/releases/tag/v2026.06.23
[2026.06.24]: https://github.com/ThalesGroup/agilab/releases/tag/v2026.06.24
[2026.07.04]: https://github.com/ThalesGroup/agilab/releases/tag/v2026.07.04
[2026.07.17]: https://github.com/ThalesGroup/agilab/releases/tag/v2026.07.17
[2026.07.17.1]: https://github.com/ThalesGroup/agilab/releases/tag/v2026.07.17_1
[2026.07.31]: https://github.com/ThalesGroup/agilab/releases/tag/v2026.07.31
[2026.09.07]: https://github.com/ThalesGroup/agilab/releases/tag/v2026.09.07
[2026.09.09]: https://github.com/ThalesGroup/agilab/releases/tag/v2026.09.09-1
[2026.09.21]: https://github.com/ThalesGroup/agilab/releases/tag/v2026.09.21
[2026.09.21.1]: https://github.com/ThalesGroup/agilab/releases/tag/v2026.09.21_1
[2026.09.21.2]: https://github.com/ThalesGroup/agilab/releases/tag/v2026.09.21_2
[2026.10.05]: https://github.com/ThalesGroup/agilab/releases/tag/v2026.10.05
[2026.10.05.1]: https://github.com/ThalesGroup/agilab/releases/tag/v2026.10.05_1
[2026.10.07]: https://github.com/ThalesGroup/agilab/releases/tag/v2026.10.07
[2026.10.07.1]: https://github.com/ThalesGroup/agilab/releases/tag/v2026.10.07_1
[2026.10.08]: https://github.com/ThalesGroup/agilab/releases/tag/v2026.10.08
[2026.10.10.1]: https://github.com/ThalesGroup/agilab/releases/tag/v2026.10.10_1-3
[2026.10.11]: https://github.com/ThalesGroup/agilab/releases/tag/v2026.10.11
[2026.10.12]: https://github.com/ThalesGroup/agilab/releases/tag/v2026.10.12
[2026.10.13]: https://github.com/ThalesGroup/agilab/releases/tag/v2026.10.13
[2026.11.02]: https://github.com/ThalesGroup/agilab/releases/tag/v2026.11.02
[2026.12.14]: https://github.com/ThalesGroup/agilab/releases/tag/v2026.12.14
[2026.12.15]: https://github.com/ThalesGroup/agilab/releases/tag/v2026.12.15
[2026.12.15.1]: https://github.com/ThalesGroup/agilab/releases/tag/v2026.12.15_1-2
