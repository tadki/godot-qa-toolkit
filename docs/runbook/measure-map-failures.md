# measure map-update — failure semantics

## When to use

Read this when `measure map-update` — or the automatic map renewal of
`mutation`, `measure coverage` or `measure risk` — failed, reported a lock
wait or renewal budget problem, or refused to instrument on top of residue.

## Prerequisites

Same as the overview: [measure.md](measure.md) "Prerequisites".

## Typical examples

```bash
# Refresh the project's unique attribution map. No map paths are passed:
# the map lives at .qa-cache/attribution-map.json and the tool decides whether
# to create, increment, or fully rebuild it (or reports it already fresh).
gqt measure map-update --project-root .
```

## Output & exit codes

`summary.mode` and `summary.error` on failure are described in
[measure-map.md](measure-map.md) "Output & exit codes". Every failure below
is a single `ok=false` JSON with exit `1` that leaves the old map's bytes
untouched.

## Failure semantics

- **Interrupted instrumentation** — a previous `measure run`, `measure
  diagnose`, or `map-update` was killed mid-instrumentation. Every entry
  that rewrites production files in place starts with recovery, then a
  residue guard:
  - *Recoverable*: a trusted backup record exists at
    `.qa-cache/gqt-canonical-backups-<uid>/<run_uuid>/started.json` → the
    originals are written back, the hook files it created are removed, the
    record is deleted, and the command continues as normal (`measure run`
    reports the count in `summary.recovered_stale_backups`). This works from
    any shell: the record lives in the project tree, not under the killed
    process's `TMPDIR` / `HOME` / `XDG_*`. Rerun the same command; do not
    delete that directory first — it is the only way back.
  - *Not recoverable*: residue is still present after recovery (no trusted
    record, e.g. it was deleted or the tree was edited by hand) →
    `ok=false`, exit `1`, one JSON, no traceback, nothing instrumented.
    `measure run` returns `summary.measurement_error: true` with
    `failures[0].reason = "measurement_error: instrumentation residue
    detected in the project tree — refusing to instrument on top of it …"`;
    `measure diagnose` reports the same text in `summary.error`; `map-update`
    reports it as `summary.error` behind one of three wrappers, chosen by the
    renewal step it had entered (the guard text itself is identical):
    - map build — the map is missing or cannot be loaded:
      `prepare renewal failed (map build): attribution_generate_failed: …`
    - increment pipeline — every other staleness, including the GUT-side
      fallback full face: `renewal pipeline failed (MeasurementError): …`.
      This is not the `prepare renewal failed (increment)` shape, which is
      reserved for `IncrementError`.
    - structural full rebuild — a structure- or recipe-level change, such as
      an edited `.gqt-scope.json` or a different Godot version:
      `prepare renewal failed (rebuild): attribution_generate_failed: …`
    On all three `summary.mode` is present (`create`, `increment` or `full`,
    and `full`), the old map's bytes are unchanged, and stderr carries at most
    the usual named progress lines — never a traceback. The text ends with the
    startup recovery count and the affected files (project-root-relative).
    Restore the listed files (for example `git checkout -- <file>`), remove
    leftover hook files, then rerun.
  - *Backup root not trusted*: `.qa-cache` is a symlink, the backup root
    resolves outside the project, or it is not private to your uid (owner
    mismatch, or group/other permission bits) → named failure with the same
    shapes. gqt never falls back to another location.
  The guard scans the production face plus every file this call is about to
  rewrite (for `measure run` that is all `.gd` under the roots, regardless of
  scope rules), the root-tree hook files (`addons/gqt_cov_flusher.gd`,
  `gqt_cov_pre_hook.gd`, `gqt_cov_ctx.gd` as applicable per entry), and —
  for `measure diagnose` — a leftover flusher autoload in `project.godot`.
  It runs before any instrumentation face is built, so a residue tree fails
  fast instead of spinning.
- **Renewal failure shapes** (map contract `refresh`; `map-update` and the
  automatic preparation of `mutation` / `measure coverage` / `measure risk`
  share them):
  - *Unclassifiable change*: `status` predicts `would_refresh="error"` with the
    `increment_not_eligible: …` factor, and every entry fails with `ok=false` /
    exit `1` (`refresh refused (unclassifiable changed paths, §SPEC-046d): …`)
    without starting any renewal or test-execution engine process. The map's
    bytes are unchanged. Scope or classify the path, then rerun.
  - *A GUT rerun script that did not run*: the whole renewal is voided
    (`prepare renewal failed (increment): gut rerun script did not run
    (arm=gut_full) — incremental renewal voided (§SPEC-047: not-run is not
    red): script=… shape=… detail=…`), `ok=false` /
    exit `1`, map bytes unchanged, and no verdict row is added or rewritten for
    it. Shapes are launch failure / missing rc (`launch_or_rc_missing`),
    non-zero rc with no parsable failing names
    (`rc_nonzero_no_failing_names`), and rc `0` with zero execution evidence
    (`zero_execution_evidence`). Real GUT 9.6 reports a parse error
    (`Failed to load script … Parse error`) as the third shape — engine rc `0`
    with nothing executed — not the second; the semantics are the same: "did not
    run" is not "ran and failed". Fix the script and the next command redoes
    the renewal on its own. A rerun that ran and failed still records red per
    name with the baseline classification carried over.
  - *A rerun script that times out*: excluded by name instead of failing —
    `arms_state.gut_full.excluded_tests=[…]` plus `partial=true`, its previous
    line facts and verdicts are inherited unchanged, and the command succeeds.
    `increment.rerun_execution_errors` lists such accounts as execution
    evidence only, never as verdict semantics.
  - *Recipe not buildable* (config face deleted/corrupted, or zero `.feature`
    files left on disk): `status` predicts `full`, but the renewal fails by
    name in the rebuild stage — `prepare renewal failed (rebuild):
    attribution_generate_failed: recipe unavailable: …` (for example
    `addons/gqt_gherkin/features has no .feature files`) — and the old map's
    bytes are unchanged, so it stays stale until the recipe builds again.
  - *Ledger records still stale after renewal (no fallback)*: the ledger path
    never falls back to a full rebuild. When records are still stale after
    the renewal round, `map-update` fails with `ok=false` / exit `1` and
    `summary.error`:
    `refresh still stale after ledger renewal (ledger_records_stale): <factors>`.
    The previous `attribution-map.json` bytes are kept; ledger records and
    pointers already written stay. A Gherkin rerun leg that fails keeps the
    valid GUT records and leaves the Gherkin pointers and arm state untouched,
    then fails the same way. The first write-back on a project without a
    ledger fails the same way when its check is still stale. Ledger factors
    read `ledger_record:<identity>:<reason>:<target>`. Inspect Python
    `status(root, [])` (`factors`, `mismatches`, `stale_records`), fix the
    named input or drift factors, then rerun
    `gqt measure map-update --project-root .`.
  - *Retired switch `GQT_MEASUREMENT_ACCEPTANCE_DISABLED` is set*: fail-loud,
    never silently ignored. `map-update` exits `1` with `summary.error`
    `GQT_MEASUREMENT_ACCEPTANCE_DISABLED is retired — use GQT_MEASUREMENT_GHERKIN_DISABLED=1 to pause the gherkin arm (fail-loud: the retired name is never ignored silently)`;
    measurement commands raise the same text as `MeasurementError`. Unset
    the retired name.
  - *Gherkin arm paused*: with `GQT_MEASUREMENT_GHERKIN_DISABLED` set to any
    value other than `""`, `0` or `false`, Gherkin ledger records are frozen:
    their mismatches are ignored by the read gate, write-back skips the arm
    and keeps its old pointers and arm state, and the exported map carries
    `arms_state.gherkin.state="disabled"`. The switch is read at run time; the
    stored arm state does not pause anything.
  - *Execution slot wait timeout or slot sync failure*: map arm legs run in fixed
    slots under `.qa-cache/gqt-exec-slots/`. Waiting longer than the 600s default
    for a slot lease raises `GateWaitTimeoutError`: map arm legs record a
    `gqt_status="gate_wait_timeout"` result (classified into capped shards),
    incremental GUT legs fail with `MeasurementError` carrying
    `gate_wait_timeout: ...`, and incremental Gherkin legs with
    `GherkinRunError` carrying `gate_wait_timeout: ...` (surfaced through
    `refresh` as `renewal pipeline failed (...)`). Slot sync failures (for
    example `dangling symlink cannot be removed: ...` under a read-only source
    directory) raise `SlotSyncError` and surface as `MeasurementError` (map arm /
    incremental GUT) or `GherkinRunError` (incremental Gherkin). Wait for
    concurrent runs to release slots, rerun the same command, and fix dangling
    links in read-only directories in the source tree first.
- Attribution usability requires real execution evidence: no bundle, zero tests,
  or zero probes without `vacuous` is invalid. A legitimate empty face remains
  usable when probes fired or the measured surface is genuinely vacuous. An
  invalid map fails loud; the next preparation renews it instead of consuming
  a false empty truth.

## Boundaries

The restore corridor that the recovery above relies on is described in
[measure-run-failures.md](measure-run-failures.md) "Boundaries".

## Command reference

See [measure-map.md](measure-map.md) "Command reference".
