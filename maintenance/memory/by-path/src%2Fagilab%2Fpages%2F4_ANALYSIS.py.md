---
schema: agilab.maintenance_memory.v1
source: src/agilab/pages/4_ANALYSIS.py
source_sha256: 98b25c797d1995bd9b64efb0044a0dc0c7ea3af5bf507e489d9b786378a8b3e3
title: ANALYSIS page session environment and sidecar ownership contract
previous_verified_commit: 8cea0c3bb23f1b603cacfa967fb7f21fb3909da7
verified_worktree_base: 040365f429de8608b161b7f9ee98e9a76981b57f
---

# ANALYSIS page session environment and sidecar ownership contract

Hidden invariant: ANALYSIS can be opened before the main navigation bootstrap
has created `st.session_state["env"]`. It must therefore initialize the runtime
through `AgiEnv.session_for_app(...)`, never `AgiEnv.for_app(...)`, direct
`AgiEnv(...)` construction, or a borrowed `AgiEnv.current()` singleton. Each
Native Python UI session owns an independently mutable environment, while the legacy
process singleton remains available to CLI callers only.

When ANALYSIS creates the environment, it must also set
`st.session_state["first_run"] = False`. Otherwise a later navigation page can
treat the warm session as cold and re-enter bootstrap.

Local notebook and view servers must be launched or reused only through the
signed process-level sidecar registry. A listening port alone is not ownership
proof: reuse requires the registered PID/start identity, stable command digest,
and listener ownership by that process tree. Hosted inline views are the one
compatibility exception; they must acquire the nonblocking process-state lease
before changing `sys.argv`, `sys.path`, or `sys.modules`, restore all three in a
`finally` block, and fail fast when another session owns the lease.

Environment preparation subprocesses are another process-owned boundary. The
page must retain the exact launch token, process-group identity, launch time,
and owner until cleanup proves both that the parent was reaped and that no
owned group or token-matched descendant remains. A wrapper exit is not cleanup
proof. TERM/KILL and waits must stay bounded, and an inaccessible recent
same-user process candidate or an unreaped parent must fail closed before the
preparation guard is released.

Regression expectation: cover built-in/default project selection,
`AgiEnv.session_for_app(...)`, `first_run=False`, cross-session inline-render
exclusion and global restoration, sidecar single-launch reuse, stale PID/port
collision rejection, a fast-exiting preparation wrapper with a surviving child,
an unreaped parent after bounded kill/wait, inaccessible owned-process evidence,
and one matching ANALYSIS browser robot scenario.

2026-07-16 re-verification: concurrent-access hardening replaced singleton
borrowing with session environments, added verified sidecar ownership, and
contained hosted inline process globals behind a fail-fast lease.

2026-07-17 re-verification: preparation ownership now survives wrapper exit,
uses bounded process-group/tree termination, and releases the cross-session
guard only after parent and descendant absence are both proven.

2026-07-28 re-verification: notebook discovery and clone rename traversal were
optimized without changing session-environment, sidecar-ownership, or bounded
preparation-cleanup behavior. Focused helpers, the AGI GUI parity profile, and
the isolated PyTorch Playground ANALYSIS browser scenario passed.

2026-07-28 re-verification: user-facing empty-evidence guidance now names the
current ORCHESTRATE `RUN` action; session environment and sidecar ownership
behavior is unchanged.

2026-07-29 re-verification: project notebook sidecars now pass the configured
AGILAB Python selector explicitly to `uv run`, so an ignored project `.venv`
with a stale free-threaded ABI is replaced instead of silently reused. Analysis
view sidecars retain their per-project interpreter selection. The polluted-venv
regression, focused ANALYSIS/UI tests, AGI GUI parity profile, and an isolated
browser launch of `lab_stages.ipynb` passed.

2026-07-30 re-verification: hosted inline views now prepend the active app and
safe editable manager dependency source roots while applying the same roots to
module eviction and restoration. Manager `site-packages`, foreign hosted
runtime packages, native extensions, and source-tree escapes remain excluded.
Focused ANALYSIS/UI and import-isolation tests, the AGI GUI parity profile, the
real routing-training form import, and an isolated ORCHESTRATE browser robot
scenario passed.

2026-10-03 re-verification: the page now imports `agi_web.python_ui`, and view
sidecars launch `agi_web.react_python_host` with an explicit loopback address.
The source diff preserves session initialization, the signed sidecar registry,
the inline process-state lease, and bounded preparation cleanup. Nineteen
focused ANALYSIS tests passed for project selection, concurrent sidecar launch,
preparation cleanup, and inline execution/restoration (receipt
`fe5c35000525ffa6`). The source hash identifies the reviewed working-tree file;
`verified_worktree_base` identifies its base commit, not a published release.

2026-12-14 re-verification of notebook status display. A portable export can
pass integrity checks while a linked source is unavailable. ANALYSIS must warn
about partial verification and preserve access to the notebook. The notebook
evidence, ANALYSIS page and workflow tests passed.
