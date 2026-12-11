# measure run — failure semantics and boundaries

## When to use

Read this when `measure run`, `measure diagnose` or `map-update` failed,
reported an invalid arm, or you need the write and restore boundaries of the
measurement chain.

## Prerequisites

Same as the overview: [measure.md](measure.md) "Prerequisites".

## Typical examples

```bash
# Common increments: parallel shards / stability baseline / evidence bundles
gqt measure run autoload systems --project-root . --recipe recipe.json --out report.json \
  --shard-width 6 --stability-baseline previous-report.json --evidence-dir coverage-evidence
```

## Output & exit codes

Exit semantics: [measure-run.md](measure-run.md) "Output & exit codes". An
output-path failure is a single `ok=false` JSON with exit `1`.

## Watching progress (`measure run`)

`measure run` writes progress lines to **stderr** only (stdout stays exactly one
JSON object); they are disclosure-only and never affect arm validity or the
`ok` gate:

```text
measure: arm=gut_full start shards=6 reps=1
measure: arm=gut_full shard=3/6 rep=0/1 start
measure: arm=gut_full shard=3/6 done s=42.1
measure: arm=gut_full done state=valid wall_s=180.3
measure: arm=gherkin start shards=4 reps=1
measure: lazy baseline 2 failing pairs acquired uninstrumented (75.7s) — only NEW failures gate the arm
```

For per-shard raw GUT logs, pass `--shard-log-dir <dir>` and follow the files:
`tail -f <dir>/gut_full-shard<i>-rep<r>.log` (one file per shard/repetition).

## Failure semantics

- **Output paths that cannot be written** are named failures, never a bare
  traceback or a silent skip: exit `1`, one `ok=false` JSON, the target path
  and the OS reason in the text, no traceback, and instrumentation restored
  as on any failure path. `measure suite --out` and `measure diagnose --out`
  write to the path as given — the parent directory is not created for you;
  `measure run --out` and `<--out>.attribution.json` keep creating parent
  directories, and a mkdir that fails is named the same way.
  - `measure suite --out` → `recipe write failed: <path>: <reason>`
    (`summary.error` equals `failures[0].reason`).
  - `measure run --out` → `measurement report write failed: <path>: <reason>`
    in the same flat shape.
  - `measure run`'s other five touchpoints are raised in the measurement
    domain and surface with `summary.measurement_error: true` and
    `failures[0].reason = "measurement_error: <text>"`: an `--evidence-dir`
    that cannot be created (before any measurement) → `evidence dir create
    failed: <dir>: <reason>`; its run record and bundles → `evidence record
    write failed: <dir>: <reason>`; `--shard-log-dir` logs → `shard log write
    failed: <log>: <reason>`; the retained sink copies under it
    (`<dir>/<arm>-sinks`) → `sink retention write failed: <dir>: <reason>`;
    the `--test-attribution` artifact (written after the whole measurement,
    before the report) → `attribution artifact write failed: <path>:
    <reason>`.
  - `measure diagnose --out` → progress file `diagnostic progress write
    failed: <path>: <reason>`, leg logs `diagnostic baseline log write
    failed: <path>: <reason>` / `diagnostic instrumented log write failed:
    <path>: <reason>`, final report `diagnostic report write failed: <path>:
    <reason>` (`summary.error` equals `failures[0].reason`).
- Union validity on a dual-arm run: both arms must share source
  sha256, probe manifest and recipe_hash, differ in `run_uuid`, both be valid,
  and have different arm names; any violation → `valid=false` and
  `union=null`, so that file gets no score.
- Coverage across active arms is a **line-set union, never an average**
  (`coverage = |C_gut ∪ C_acceptance| / total` when both arms are active).
- Incremental map rebuilds must pass a conservation check (dropped identities
  outside the declared rerun/delete surface are rejected); unstable lanes
  produce no scores.
- **Empty test face / zero execution evidence**: each `gut_full` arm discloses
  `collected_scripts` and `execution_stream`. Zero collected scripts →
  `invalid_reason=empty_test_face`; scripts were collected but no GUT test
  stream was observed → `invalid_reason=no_execution_evidence`. Both are
  invalid arms and cannot take the paused single-arm exit-`0` path.
- **Arm `invalid_reason` classification** (execution/failure classes use
  priority order `launch_failure > shard_timeout > unattributed_failures >
  new_failures > reconciliation_failed`; an invalid arm carries the first
  matching class and the corresponding `invalid_evidence` block):
  - `launch_failure` — the Godot subprocess never reached GUT (looked like a
    binary / project-load failure). Evidence: `launch_failures=[shard ids]`.
  - `shard_timeout` — a shard exceeded its wall-clock budget. Evidence:
    `shard_timeouts=[shard ids]`.
  - `unattributed_failures` — failing tests whose `(script, test)` identity
    could not be attributed to a recorded baseline pair. Evidence:
    `unattributed=[(script, test), ...]` (top-N of total).
  - `new_failures` — failing tests not present in the baseline and not routed
    to suspected instrumentation intolerance. Evidence:
    `new_failures=[(script, test), ...]`.
  - `reconciliation_failed` — the run produced verdicts but the reconciliation
    pass disagreed (e.g. reported ok vs. observed line coverage diverged).
    Evidence: `reconciliation_failed=true`.
  The evidence block is disclosure-only and never overrides the priority
  ordering. An invalid arm never contributes to the union and is not scored.
- **Failure identity normalization**: an attributed `(script, test)` pair and
  its bare-name echo count once in baseline counts and disclosures; the
  attributed form is retained. Same-named tests in different scripts remain
  distinct identities.
- **Lazy baseline absorption disclosure**: when lazy acquisition absorbs one or
  more pre-existing red pairs, `baseline_failures_meta` carries
  `status=partial` plus the named `excluded_tests`, and stderr discloses
  `EXCLUDED by name`, matching the preflight path. Zero absorbed pairs do not
  add a partial marker.
- **Suspected instrumentation intolerance**: on the attribution auto-build
  path, an instrumented failure that passed on the uninstrumented baseline
  interrupts with `suspected_instrumentation_intolerance` and a ready-to-save
  `--intolerant-tests` draft. On the `measure run` lazy-baseline path, those
  proven pairs move out of `new_failures` into
  `instrumentation_intolerant.observed`, with `suspected_draft` in the report
  and the same classification/draft on stderr, so they do not invalidate the
  arm. Lazy acquisition failure has no such proof and stays fail-loud with an
  invalid arm; acceptance-arm failures remain visible and never enter this
  lane. Save the draft and pass it via `--intolerant-tests <path>` (or
  `GQT_MEASUREMENT_INTOLERANT_TESTS=<path>` for auto-build) to declare the
  tests as coverage blind spots. The increment legs use the same idea in a
  lighter shape: instead of interrupting anything, those rows stay red as
  `classification=suspected_intolerant` and the map's top-level
  `suspected_intolerance_draft` carries the draft rows (see
  [measure-map-increment.md](measure-map-increment.md) "Output & exit codes"),
  one key shared by both legs.
- **Intolerant declaration schema and entry validation**: the document is a
  JSON object with optional `tests[]`, `coverage_limitations[]`, and
  `gherkin_scenarios[]`. A `tests[]` row requires non-empty `name` and
  `reason`; `script` may be omitted, but when present (including explicit
  null) it must be a non-empty string. A `coverage_limitations[]` row requires
  non-empty `file` and `reason`. A `gherkin_scenarios[]` entry requires
  non-empty `feature`, `scenario`, and `reason`, with optional `scenario_line`
  and `example_row_line`. An `acceptance_scenarios` key fails loudly
  instead of being ignored. The same loader as `mutation --intolerant-tests`
  validates the file at entry: an unreadable or non-JSON file gives
  `intolerant-tests load failed: <reason>`; a non-object document, non-list
  arrays, or invalid rows give `intolerant-tests malformed: <reason>`. Both
  return one `ok=false` JSON with exit `1` and no traceback, before
  instrumentation. The interruption draft
  `{"tests":[{"script":...,"name":...,"reason":...}], "coverage_limitations":[]}`
  is accepted by this loader unchanged after being saved.

## Boundaries

- `measure run` temporarily instruments the target tree and restores it
  atomically in `finally`; no residue on production trees. The same corridor
  covers every path that rewrites production files in place: the measurement
  arms (`measure run` and map builds), the instrumented leg of
  `measure diagnose`, and the gut / gherkin increment legs of `map-update`.
  Before the first write each path drops a backup record at
  `.qa-cache/gqt-canonical-backups-<uid>/<run_uuid>/started.json` holding
  the original text of every file it is about to rewrite plus the list of
  hook files it will create; it is deleted on success and is what the next
  call restores from if the process is killed.
- The Gherkin arm uses the same addon preflight as `gherkin run`:
  `compile_preflight` and per-key replay run before one `validator.gd` launch,
  which in turn precedes shared GUT fan-out. A failed validator marks the arm
  invalid and leaves no tool-owned private-suite residue. This addon handshake
  is distinct from the uninstrumented `baseline_preflight` of the run's
  plan-first flow ([measure-run.md](measure-run.md)).
- The acceptance arm runs **shared shards**: features are grouped
  into private suites so several keys share one GUT process, with real fan-out
  `len(groups) × reps` instead of one process per feature per rep. A feature
  only falls back to a singleton process when it fails shared validation this
  run; such downgrades are disclosed by name in `process_fallbacks:[{key,reason}]`
  (sorted by key, present on every return path, empty when fully atomic), never
  packaged as valid when both shared and isolated runs are red, and their
  concurrency is still capped by `--gherkin-shards`. Only tool-owned private
  suites are deleted; caller-owned directories are preserved. Cleanup failure
  marks the arm invalid and discloses the residue path.
- The W4 probe (default `aidomain_integration`) records measured wall clock
  into `performance.gherkin_probe`; `measure risk --performance-file`
  accepts externally fed measurements (validated before any measurement
  lane — see [crap-failures.md](crap-failures.md)).
- Each arm carries `unattributed_files`: production files with unattributed
  hits, for which test-window attribution is lossy. Incremental artifacts carry
  the union of the baseline list and this round's changed/new production files.
  This is measurement-completeness disclosure only: mutation's strict per-test
  filter does not consume the list or widen selection to function/file faces.

## Command reference

See [measure-run.md](measure-run.md), [measure-diagnose.md](measure-diagnose.md)
and [measure-map.md](measure-map.md).
