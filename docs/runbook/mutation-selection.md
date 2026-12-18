# mutation — selection semantics

## When to use

Read this to know which tests run for each mutant under
`--select line|fn|file|full` or an explicit `--tests`, how continuation lines
and calipers are addressed, and why a site is `uncovered` or short-circuited.

## Prerequisites

Same as the main volume: [mutation.md](mutation.md) "Prerequisites".

## Typical examples

```bash
# Selection: line (default) / fn and file (explicit calibration/fallback) /
# full (explicit full-face audit, bypasses the mapping)
gqt mutation src/save/save_manager.gd --project-root . --select fn

# Explicit test subset (user takes over; disclosed as explicit_tests)
gqt mutation src/save/save_manager.gd --project-root . --tests res://tests/save/
```

## Selection semantics

- `line` (default): each mutant is associated with the tests that executed its
  source line — a site on a continuation line uses its statement's first line
  (see the next bullet). Sites whose `frozenset(line→tests)` signatures match
  share one materialized test glob and one baseline; grouping is by distinct
  test set, not mechanically by line. Sites with no mapped tests are disclosed
  as `uncovered` and do not execute on this default path (`uncovered:no_mapped_tests` in
  `summary.site_decisions`); non-instrumentable module-scope / declaration sites go to `load_time`.
- Continuation-line folding: instrumentation records line facts at
  **statement start lines**, while a mutation site can sit inside a multi-line
  statement (a multi-line dict, a call's argument list, a boolean condition).
  The default line selection, the coverage prefilter and the caliper test face
  all fold the site's line to its statement's first line before reading line
  facts. The fold target is the same executable statement
  surface the instrumentation uses (innermost enclosing statement). The fold leaves stable ids,
  the original line/column signature, the map schema, the line facts and the
  CRAP coverage semantics untouched. The default orchestration path
  discloses `summary.site_fold = {folded_lines, unattributable_lines}`:
  `folded_lines` maps the site's own line to the statement start line and lists
  only non-identity entries, `unattributable_lines` names lines inside no
  executable statement. Such lines keep the no-mapped semantics (`uncovered` on
  the default path, executed and disclosed as `no_mapped_tests` on calipers) —
  never silently treated as covered, never silently dropped. An unreadable
  source file degrades the fold to identity with a named stderr note. Caliper
  reports (`--lines`, `--mutation`, `file#lines`) expose the same mapping as
  `summary.test_selection.folded_lines`, on real runs and dry-run previews
  alike; they never carry `site_fold`. A requested line that cannot be
  attributed stays out of the mapping and is looked up by its own line,
  landing in `no_mapped_tests` when that line has no facts.
- Cold-channel in-group slicing: line selection groups one chunk per
  test-set signature. Cold-channel targets (`cold-shadow/1`; an unresolved identity
  counts as cold) split each group by mutant into
  `min(effective jobs, sites in group)` slices that inherit the group's glob,
  allowlist, store key and identity, with non-overlapping site sets.
  `worker-reset/1` targets keep one chunk per group — the resident worker's
  per-leg scheduling is untouched, and autoload / scene-held routing and worker
  eligibility are not affected. Verdicts are identical per id across `--jobs`
  values; the kill difference set, the verdict baseline and the reuse rules are
  the same. Multi-site `--lines` can instead shard its post-diff retry sites when
  `--jobs > 1` is explicit; single-site `--mutation` stays serial. See
  [mutation-parallelism.md](mutation-parallelism.md) for the caliper gates.
  Disclosure: `chunk_slices` is the file's total slice count (slices may exceed
  the pool size and queue), `jobs` is the effective concurrency
  (`min(requested jobs, chunk count)`); the unit clamp is named in
  `jobs_limit_reason` when the schedulable unit count is below the requested
  jobs — `selection_groups` when that count equals the signature groups,
  `mutation_sites` when in-group slicing makes the site count the cap (the
  other values `jobs_limit_reason` can take are listed in the concurrency
  disclosure bullet below).
- Test-level filtering is ON by default for controlled line faces: `tests_allow`
  contains only exact `line_to_tests` identities plus whole-script entries for
  `script_to_lines` lanes. Sparse lines do **not** widen to function/file test
  sets, and `unattributed_files` never changes selection. When an allowlist is
  applied, `summary.test_filter.scope` is always `line`; disable the filter for
  troubleshooting with `GQT_MUTATION_TEST_FILTER=0`.
- `fn` / `file`: explicit calibration and fallback views, not parallel primary
  semantics. `fn` groups by enclosing function and discloses a bounded file
  fallback when the function is absent; `file` uses the file's derived test set.
- Reuse is judged per site, from the test group that site actually runs: its
  line group in `line`, its enclosing function group in `fn`, the whole face
  in `file`/`full`.
- Calipers: `--lines` intersects requested lines with actual sites and reports
  `requested / hit / skipped_no_site`; an entirely site-less request fails loud.
  `--lines` and `--mutation` use the union of the selected lines' test sets
  (statement-start-line folding included). A selected site with no mapped tests
  still executes and discloses `no_mapped_tests`, preserving the fair rerun
  channel. Both calipers skip the coverage prefilter. They differ on diff
  reuse: `--mutation <stable-id>` always executes its site fresh,
  even when `--lines` is passed alongside, and fails by name when it targets
  an equivalent site. `--lines` (and the compact `<file>.gd#<lines>` address)
  goes through the same decision function as the default path — also without
  a manifest or with `--mutate-all`: equivalent sites are not executed and
  are listed in `site_decisions`, reused ids are listed in `diff_skipped`
  (present, possibly empty) and `executed` counts the sites actually rerun.
  The dry-run preview applies the same addressing gate: it estimates a forced
  rerun for `--mutation` (never counting a reused entry, also when `--lines`
  is passed alongside) and the post-diff retry face for `--lines`. Absolute
  and relative stable ids address the same site. What makes a site rerun is
  listed in [mutation-verdicts.md](mutation-verdicts.md).
  Across follow-up rounds the resume ledger does not rotate when the test
  face changes: its key is the production file plus `OPS_VERSION`, the engine
  binary kind and the identity pack. Keep the default line selection and
  update `--lines` to the current diff; a different selection only changes
  which entries can be reused. A plain `--tests` directory is enumerated
  with GUT's collection rules, so kills are reused there as well
  ([mutation-verdicts.md](mutation-verdicts.md)).
- Freshness: the map must match the current recipe, target-file sha256 and test
  face, and contain execution-integrity evidence. Zero tests or no probe
  evidence is not a valid empty map. Preparation renews a missing, stale, or
  old-schema map once and re-judges it; a still-unusable map fails loud.
  Auto builds gate on new test failures only: pre-existing
  failures are absorbed by a lazily acquired uninstrumented baseline (one
  extra same-face GUT run, triggered only when the instrumented arm observed
  failures; disclosed as `baseline_failures_meta` on the map), while any
  new failure keeps the build fail-loud.
- Explicit `--tests`: the caller takes over test selection; the report uses
  `test_selection.source=explicit_tests` to disclose that line-level selection
  was not used (`test_selection.mapping=null`). This face bypasses the P1
  prepare gate, but under the default map source the verdict baseline still
  comes from the map and preparation renews it first; only
  `GQT_MUTATION_BASELINE_SOURCE=cold` leaves the map alone entirely. A missing
  explicit glob is a plan error (`tests_glob_target_missing`) before any GUT
  leg. When the explicit face is narrower than the target's attribution face
  — compared only under the `line` and `fn` selections — the report adds
  `test_selection.explicit_tests_narrower={attribution_scripts, selected_scripts}`
  and stderr prints one advisory line: `mutation: explicit --tests face is
  narrower than the target's attribution face (<selected>/<attribution>
  scripts) — verdicts may under-report kills`. A face that covers every
  attributed script, or a target with no mapping, adds no key and prints
  nothing. The explicit selection itself is never widened; the verdicts stay
  those of the face you passed.
- `summary.selection_mode` is the **effective** face, one of `line` / `fn` /
  `file` / `full` / `lines` / `mutation` / `explicit_tests` (caliper beats
  explicit `--tests`, which beats `--select`). When the schedulable unit count
  of line/fn slicing is below the requested jobs, the report sets
  `jobs_limit_reason` and `jobs` to that count: `selection_groups` when the
  units are the signature groups, `mutation_sites` when cold-channel in-group
  slicing makes the site count the cap.
- Concurrency disclosure: `jobs` is always the effective
  concurrency. General clamp reasons are `jobs_cap`, `serial_fallback`,
  `cost_prior`, and the unit clamps above. `caliper_serial` means an explicit
  `--jobs > 1` caliper did not enter parallel execution: always true for
  `--mutation`, and also for `--lines` forms that remain serial.
  Parallel `--lines` reports `requested_jobs` whenever explicit jobs > 1,
  together with `jobs` and `chunk_slices`; it adds `jobs_cap` when the cap
  clamps effective jobs, otherwise `mutation_sites` when slices are fewer
  than requested, and no reason when unclamped.
  On other selections `requested_jobs` is present for the cap clamp and the
  three serial reasons; a unit clamp on its own leaves it out. The three serial
  reasons are disclosed only for explicit jobs above 1: `--jobs 1` is the
  request itself, and an omitted `--jobs` adds no key. When a unit clamp and
  the cap clamp both apply outside parallel calipers, the unit clamp wins.
  The disclosure does not change the concurrency cap or any verdict.
- Zero references: a fresh mapping that says no test touches the target is a
  terminal short-circuit (`summary.zero_ref_short_circuit=true`, zero
  execution, `ok=true` disclosure) — not a full-suite fallback. The no-sites
  path (zero tests and zero mutation sites) carries the same key plus
  `summary.short_circuit_reason=no_mutation_sites`.
- `full`: the only explicit audit face (`tests_glob=None`); use only when you
  deliberately want the whole suite. Both cold and resident-worker channels
  collect test subdirectories recursively on this face (cold uses
  `-ginclude_subdirs`; worker uses the equivalent GUT `include_subdirectories`
  setting), so tests in layouts such as `tests/unit/` actually run on the
  worker channel even when the project sets `include_subdirs:false`.
  For an explicit `--tests <dir>`, worker recursion follows `include_subdirs`
  in the project `.gutconfig.json`: `true` enables recursion; `false` or a
  missing, unreadable, or malformed file, a missing key, or non-object JSON
  disables recursion (the worker fallback). This fallback affects only worker
  collection; cold-channel configuration parsing and failure behavior do not
  depend on it. An explicit `.gd` path runs exactly that script regardless of
  this setting. A genuinely empty face still makes any worker leg that ran
  zero tests a named `run_error`, not a survivor; fail-closed evidence,
  canary/parity and R-C reset semantics are unchanged.
- `--jobs 1`: the explicit serial path still uses a file-level union glob. It is
  a correct superset, but less converged than line-signature grouping.

## Output & exit codes

`selection_mode`, `test_selection`, `test_filter`, `requested_jobs` and
`jobs_limit_reason` are listed in [mutation-output.md](mutation-output.md).
Field-level definitions:
[mutation-selection contract](../contracts/mutation-selection.md).

## Failure semantics

An unusable mapping fails loud (`MutationSelectionError`, exit `1`, stating
why). Other failures: [mutation-failures.md](mutation-failures.md).

## Boundaries

See [mutation-failures.md](mutation-failures.md) "Boundaries".

## Command reference

`--select`, `--tests`, `--jobs`, `--lines` and `--mutation` are listed in
[mutation.md](mutation.md) "Command reference".
