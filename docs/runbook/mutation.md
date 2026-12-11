# mutation — mutation testing

## When to use

Verify that your test suite actually catches source defects: generate
source-level mutants for a `.gd` file, execute each in an isolated shadow slot,
and report every mutant the tests fail to kill as a survivor (an assertion
gap).

## Plan-first flow

`gqt mutation` runs in three stages on every invocation (including the
default non-dry-run path):

1. **plan** — a static, read-only sweep bounded by `PLAN_BUDGET_S=10s`. It
   inspects `project.godot` autoload targets, every `preload`/`load` call in
   the test surface, the Godot binary and the GUT addon, and the state of the
   attribution map. It enumerates missing `.gutconfig.json`,
   `addons/gqt_gherkin/features/`, and `.feature` prerequisites in one pass, and
   validates an explicit `--tests` glob before any GUT leg. A missing
   single-file target fails before map build/prepare — early map renewal is
   reserved for the `--select full` and explicit `--tests` entries, so on the
   default entry a mistyped target never triggers a map build first. Each finding
   is recorded as a problem entry `{severity, code, evidence, fix}` in
   `plan.problems[]`.
   Errors block the run; warnings disclose work the next stage will pay for.
   A read-only `estimated_costs` list previews expensive operations without
   executing them.
2. **prepare** — performs the work plan disclosed: import cache warm-up,
   attribution-map renewal, warm pool provisioning. A missing or stale
   attribution map is renewed here on its
   own; `--auto-prepare` is only needed for the other auto-preparable blocker
   (the import cache), and without it such a blocker stops the run as
   `prepare_required`. Anything that fails here is named (`route_drift`,
   `fail_on_red_baseline`, `suspected_instrumentation_intolerance`,
   `plan_blocked` if a plan error surfaced late, …) instead of collapsing
   into a generic `run_error`.
3. **run** — consumes the prepared assets. The static plan output is reused
   for both `--dry-run` (plan only, never enters prepare) and the real run.

`--dry-run` therefore does **not** require an attribution map. When a usable
target exists but no usable map exists, the response is `ok=true`,
`selection_mode=plan_only`, and the plan's `problems[]` contains an
`attribution_map_missing_or_stale` warning describing the work a real run will
pay for. That problem's `evidence` is the map's read-only status — `present`,
`fresh`, `reason` (the named stale factors, such as
`content: … target file drift — <file>` or
`report_recipe_hash: stored … != computed …`), `would_refresh`
(`create` / `increment` / `full` / `error`) and `last_cost` — and its `fix` names
`gqt measure map-update --project-root .`; nothing is renewed, imported, or
censused. Pass `--select full` or an explicit `--tests` to preview sites
without a map. Dry-run is read-only and is not poisoned by an earlier run's
route state; a spurious `route_drift` does not block it, while a genuine
authoritative route mismatch still fails loud. If the plan finds an
error-class problem the run aborts as `plan_blocked` with
`summary.error="plan_blocked"`, `summary.plan` echoing the static plan, and
one `failures[]` entry per error problem.

**`--check-baseline` is the only dry-run exception to zero GUT.** Both dry-run
forms — site preview with a fresh map and `plan_only` — run exactly one
uninstrumented baseline GUT when the flag is present and disclose
`summary.static_preconditions.baseline_health`. The fresh-map form also keeps
the existing same-valued nested key at
`summary.execution_plan_meta.static_preconditions.baseline_health`; `plan_only`
keeps its existing top-level disclosure. Without the flag both forms spend no
baseline leg and report `not_checked` with `check_baseline_not_requested`.

**Two dry-run forms stay isomorphic with a real run (SEE-1667):**

- A missing single-file explicit target is validated before the `plan_only`
  early return. Dry-run and real run both return the named
  `mutation target not found: <file> (anchored: <path>)` with exit `1`; a
  dry-run no longer emits a successful-looking plan for a missing target.
- When no positional files are given and git-diff target derivation finds no
  target, dry-run still returns the plan: `ok=false` / exit `1`,
  `summary.error="plan_blocked"`, `summary.plan` with `problems[]` (including
  `estimated_costs`); the `failures[]` entry for this cause has the form
  `<code>: {"reason": …}`. The code names the cause (`mutation_targets_missing`,
  `mutation_targets_not_git`, `git_diff_failed`, or `scope_rules_unreadable`).
  A non-dry-run keeps the bare error envelope without `summary.plan`.

Omitted positional files are filtered by the project's own scope universe
(`classify.gd_universe`), not by path heuristics: changed test and
non-production `.gd` files are skipped and disclosed on stderr as
`mutation: skipped non-production changed files (outside the scope universe):
[...]`. If only non-production files remain, a real run fails by name with the
skipped list; dry-run returns the same cause as `mutation_targets_missing`
inside `plan_blocked`. An explicit non-production target gets fix guidance
that does not suggest `refresh the map`, which cannot make that file eligible.

When the target file paths are not all under the project root (or are bare
top-level files), target derivation falls back to the project root and
discloses this on stderr as `measure: targets_root_fallback (<reason>) —
target face widened to the whole project root ...`. The fallback is named,
not silent.

## Prerequisites

- `<root>/addons/gut/gut_cmdln.gd` exists; a resolvable Godot binary
  (`--godot-bin` > `GQT_GODOT_BIN` > PATH).
- With `--tests` omitted, selection uses the line-primary runtime truth map
  (`test-attribution/7`): per-test/per-script covered line sets are the primary
  facts; file/function views are derived from them. Each project has exactly one
  map, at `.qa-cache/attribution-map.json`; its location is decided by code and
  no flag or environment variable selects another file. Preparation renews it
  when missing or stale — no `--auto-prepare` needed for that — and the run then
  reads it. `gqt measure map-update --project-root .` refreshes it explicitly.
  `GQT_ATTRIBUTION_MAP_MODE=off` suppresses that renewal for diagnostics: an
  existing fresh map is still consumed, a missing one is a named error instead
  of being built.

## Typical examples

```bash
# Default: line-level truth-map selection + differential resume +
# coverage prefilter (all automatic)
gqt mutation src/save/save_manager.gd --project-root . --budget 50

# Selection: line (default) / fn and file (explicit calibration/fallback) /
# full (explicit full-face audit, bypasses the mapping)
gqt mutation src/save/save_manager.gd --project-root . --select fn

# Explicit test subset (user takes over; disclosed as explicit_tests)
gqt mutation src/save/save_manager.gd --project-root . --tests res://tests/save/

# Count sites only. Calipers keep the coverage prefilter off: a stable-id
# caliper (--mutation) always executes fresh, a line caliper (--lines)
# reuses settled verdicts just like the default path.
# --lines accepts one line, a range, or comma-separated segments.
gqt mutation src/save/save_manager.gd --project-root . --dry-run
gqt mutation src/save/save_manager.gd --project-root . \
  --mutation "src/save/save_manager.gd#func:save#2"
gqt mutation src/save/save_manager.gd --project-root . --lines 10-20,30,35-40

# Parallelism (default jobs = max(2, cpu//2)); force serial with --jobs 1
gqt mutation <file> --project-root . --jobs 8

# Refresh the project's attribution map ahead of a run (optional; preparation
# renews it automatically when it is missing or stale)
gqt measure map-update --project-root .

# Opt-outs for troubleshooting
gqt mutation <file> --project-root . --no-reuse-coverage
GQT_MUTATION_WORKER=0 gqt mutation <file> --project-root .
```

## Selection semantics

- `line` (default): each mutant is associated with the tests that executed its
  source line — a site on a continuation line uses its statement's first line
  (see the next bullet). Sites whose `frozenset(line→tests)` signatures match
  share one materialized test glob and one baseline; grouping is by distinct
  test set, not mechanically by line. Sites with no mapped tests are disclosed
  as `uncovered` and do not execute on this default path.
- Continuation-line folding (SEE-1691): instrumentation records line facts at
  **statement start lines**, while a mutation site can sit inside a multi-line
  statement (a multi-line dict, a call's argument list, a boolean condition).
  The default line selection, the coverage prefilter and the caliper test face
  all fold the site's line to its statement's first line before reading line
  facts — without the fold those sites were permanently judged `uncovered` and
  never executed, and rebuilding the map cannot help because both build paths
  use the same instrumentation. The fold target is the same executable statement
  surface the instrumentation uses (innermost enclosing statement). Stable ids
  and the original line/column signature are unchanged, as are the map schema,
  the line facts and the CRAP coverage semantics. The default orchestration path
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
- Cold-channel in-group slicing (SEE-1691): line selection groups one chunk per
  test-set signature, so effective concurrency used to be capped by the number of
  signature groups. Cold-channel targets (`cold-shadow/1`; an unresolved identity
  counts as cold) now split each group by mutant into
  `min(effective jobs, sites in group)` slices that inherit the group's glob,
  allowlist, store key and identity, with non-overlapping site sets.
  `worker-reset/1` targets keep one chunk per group — the resident worker's
  per-leg scheduling is untouched, and autoload / scene-held routing and worker
  eligibility are unchanged. Verdicts are identical per id across `--jobs`
  values; the kill difference set, the verdict baseline and the reuse rules do
  not move. Calipers stay serial single-task runs and ignore `--jobs`.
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
- Calipers: `--lines` intersects requested lines with actual sites and reports
  `requested / hit / skipped_no_site`; an entirely site-less request fails loud.
  `--lines` and `--mutation` use the union of the selected lines' test sets
  (statement-start-line folding included). A selected site with no mapped tests
  still executes and discloses `no_mapped_tests`, preserving the fair rerun
  channel. Both calipers skip the coverage prefilter. They differ on diff
  reuse (SEE-1691): `--mutation <stable-id>` always executes its site fresh,
  even when `--lines` is passed alongside; `--lines` (and the compact
  `<file>.gd#<lines>` address) reuses settled v2 entries through the same
  `plan_diff` and killer-certificate validation as the default path whenever a
  v2 manifest exists and `--mutate-all` is not set — reused ids are listed in
  `diff_skipped` (present, possibly empty, whenever reuse is evaluated; absent
  without a manifest or with `--mutate-all`) and `executed` counts the sites
  actually rerun. A changed header, scope, full signature or killer certificate
  reruns that site. The dry-run preview applies the same addressing gate: it
  estimates a forced rerun for `--mutation` (never counting a reused entry,
  also when `--lines` is passed alongside) and the post-diff retry face for
  `--lines`.
- Freshness: the map must match the current recipe, target-file sha256 and test
  face, and contain execution-integrity evidence. Zero tests or no probe
  evidence is not a valid empty map. Preparation renews a missing, stale, or
  old-schema map once and re-judges it; a still-unusable map fails loud.
  Auto builds gate on new test failures only (§SPEC-060a): pre-existing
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
  slicing makes the site count the cap (SEE-1691).
- Concurrency disclosure (SEE-1717): `jobs` is always the effective
  concurrency. When an explicit `--jobs` is clamped below what you asked for,
  the report adds `requested_jobs` (the value you passed, before any clamp)
  and names the clamp in `jobs_limit_reason`: `jobs_cap` (the value exceeded
  the `max(2, cpu//2)` cap), `serial_fallback` (a single file on the `file` or
  `full` selection whose site total, capped at the budget, does not exceed
  the effective jobs falls back to the serial path), `cost_prior` (on the
  same selections, the cost prior preferred serial for a small target),
  `caliper_serial` (`--lines` / `--mutation` always run serial), or the unit
  clamps above (`selection_groups` / `mutation_sites`). The three serial
  reasons are disclosed only for an explicit `--jobs` above 1: `--jobs 1` is
  the request itself, and an omitted `--jobs` adds no key. `requested_jobs`
  is present for the cap clamp and the three serial reasons; a unit clamp on
  its own leaves it out. When a unit clamp and the cap clamp both apply, the
  reason is the unit clamp's (the smaller bound decides). The concurrency cap
  itself and every verdict are unchanged.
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
  collection; cold-channel configuration parsing and failure behavior are
  unchanged. An explicit `.gd` path runs exactly that script regardless of
  this setting. A genuinely empty face still makes any worker leg that ran
  zero tests a named `run_error`, not a survivor; fail-closed evidence,
  canary/parity and R-C reset semantics are unchanged.
- `--jobs 1`: the explicit serial path still uses a file-level union glob. It is
  a correct superset, but less converged than line-signature grouping.

## Intra-file sharding: support matrix

Sharding inside one file is built in and on by default. What gets sliced —
and what actually runs in parallel — depends on the selection, the target's
execution scheme and the serial gates:

| Form | How one file is divided | Runs in parallel? | Disclosed as |
|---|---|---|---|
| Default `line` selection, `cold-shadow/1` target | signature groups by line-test-set; each group with more than one site is split by mutant into `min(effective jobs, sites in group)` balanced slices | yes — `jobs = min(requested jobs, total slices)` | `chunk_slices` = total slices, `jobs`; `jobs_limit_reason` = `selection_groups` / `mutation_sites` when units < requested |
| Default `line` selection, `worker-reset/1` target | one chunk per signature group (the resident session schedules its own legs; no in-group split) | yes, up to the group count | `chunk_slices` = group count, `jobs`; `jobs_limit_reason=selection_groups` when groups < requested |
| `--select fn` | one chunk per enclosing-function group (no in-group split) | yes, up to the function-group count | `jobs`; `jobs_limit_reason=selection_groups` when groups < requested |
| Explicit `--tests`, `--select file`, `--select full` | no signature groups: the file's retry sites are split in order into contiguous chunks of `ceil(sites / min(jobs, sites))` sites each (a trailing empty chunk is dropped) | yes, on the parallel path | `jobs`; no `chunk_slices` |
| Calipers `--lines` / `--mutation` / `<file>.gd#<lines>` | never split: one serial task that ignores `--jobs` | no | `jobs=1`; `jobs_limit_reason=caliper_serial` when `--jobs > 1` was explicit |
| `--jobs 1` | never split: the explicit serial path | no | `jobs=1`, no reason key |
| Serial fallback gate (single file on the `file` / `full` selection, site total capped at the budget ≤ effective jobs) | never split: the serial path is chosen before any GUT | no | `jobs_limit_reason=serial_fallback` when `--jobs > 1` was explicit |
| Cost prior prefers serial (single file on the `file` / `full` selection, fewer jobs than sites but at most 8 sites, a prior on record) | never split | no | `jobs_limit_reason=cost_prior` when `--jobs > 1` was explicit |
| Baseline snapshot unavailable | the whole file falls back to one serial task | no | stderr `mutation: baseline snapshot failed for <file>: … — this file falls back to serial single-worker execution (continuing)` |
| Multi-file run | each file by the row above | envelope `jobs = min(requested jobs, total chunks)` | per-file summary as above |

An explicit `--jobs` above the effective concurrency adds `requested_jobs` and
a `jobs_limit_reason` (see the concurrency bullet under Selection semantics).
There is no built-in ETA and no per-file progress estimate (an ETA was ruled
out): a large file is slow because a serial form is multiplied by the per-leg
cost, not because sharding is missing. Per-mutant progress is still visible on
stderr (`[done/total] verdict L<line> <id> <elapsed>s`) and under
`.qa-cache/gqt-mutation-progress/`.

## Verdict baseline: the map is the single source of truth

- Default `GQT_MUTATION_BASELINE_SOURCE=map`: the mutation verdict baseline is
  the project's attribution map, not a fresh GUT run. After preparation renews
  the map, the run builds a baseline snapshot from its `test_verdicts` table
  with the same shape as a measured cold snapshot (`{rc, tail, elapsed: 0.0,
  source: "map", red_names, red_pairs}`), using only executable GUT
  identities; Gherkin identities stay disclosure-only. The failing-name set
  and the script-qualified red pairs feed the physical skip (`skip_red`) and
  the kill difference set unchanged, and are disclosed as `baseline_dirty` /
  `baseline_failures` / `baseline_failure_names`.
- Observable keys: stderr prints `mutation: verdict baseline sourced from
  attribution map (§SPEC-020; cold start skipped)`,
  `summary.baseline_reused=true`, `stage_timings.baseline=0.0`, and the
  adaptive timeout anchor falls back to `--timeout` because the snapshot's
  elapsed is `0.0`. Before synthesis the map must pass the freshness checks
  (schema, arm execution evidence, recipe pristine, report recipe hash, test
  face, target-file hashes, new universe files); a mismatch aborts by name
  (`BaselineSourceError`) rather than degrading to a full face.
- No uninstrumented full-face baseline or validation run happens before the
  mutants (§SPEC-022); on the cold lane no GUT run at all precedes the first
  mutant. The equivalence gates stay: R-C reset, the session's first parity
  leg (original source, whose direct-drive failing set must equal the expected
  failure set in what that leg observes), periodic re-canaries, and batch
  invalidation on mismatch. A baseline actually runs only under
  `GQT_MUTATION_BASELINE_SOURCE=cold` (stderr `mutation: verdict baseline via
  legacy cold start (…cold, disclosed)`, `stage_timings.baseline` measured);
  those runs, the parity leg and the canary cold legs always take the cold
  channel. `summary.baseline_reused` only says that the unit reused a ready
  snapshot: always `true` under the map source, and `true` or `false` under
  the cold source depending on whether a chunk reused the parent's shared cold
  snapshot — read "no baseline ran" from the stderr line plus
  `stage_timings.baseline=0.0`. The diagnostic switch
  `GQT_ATTRIBUTION_MAP_MODE=off` suppresses renewal only: a fresh map is still
  consumed, and a stale map fails by name instead of triggering a cold
  baseline (measured exception: the serial `--select full` path).
- This holds for all four selection entries (default line, `--select fn`,
  `--select full`, explicit `--tests`): an explicit face takes over the
  **selection** only, the verdict baseline still comes from the map, and
  preparation renews the map first (measured: with a stale map, both
  `--tests` and `--select full` renew before running). A project without
  `.gutconfig.json` or `addons/gqt_gherkin/features/` therefore cannot run
  under the map source on any entry (`prepare renewal failed (map build):
  attribution_generate_failed: recipe unavailable: …`); run it with
  `GQT_MUTATION_BASELINE_SOURCE=cold` plus an explicit `--tests`, which leaves
  the map alone entirely.
- Renewal failures are named and leave the map's bytes untouched, so nothing
  half-renewed is consumed: an unclassifiable change predicts
  `would_refresh="error"` and fails without starting a renewal
  (`refresh refused (unclassifiable changed paths, §SPEC-046d): …`); a GUT
  rerun script that did not run voids the renewal
  (`gut rerun script did not run (arm=gut_full) — incremental renewal voided
  (§SPEC-047: not-run is not red): …`); a rerun script that times out is
  excluded by name (`arms_state.gut_full.excluded_tests`) and the run
  continues. A renewal whose feature arm ends up `invalid` is not a failure
  here either: mutation consumes only the GUT arm's red set, so the run
  proceeds (only `map-update` reports that arm, see measure.md). Shapes and the
  timeout case are detailed in [measure.md](measure.md) → Failure semantics.
- Negative control (fixtures only): a parity mismatch under a map-sourced
  baseline is escalated to `BaselineSourceError` as
  `baseline_map_mismatch: attribution-map verdict baseline diverged from real
  execution (parity gate) — batch invalidated: …` — `ok=false`, exit `1`,
  `summary.error` only, and no mutant verdicts. The cold (legacy) path keeps
  its degrade-to-cold semantics. Cold-lane targets have no parity leg, so both
  directions are disclosed residuals there rather than named rejections
  (decision 22: no validation run before the first mutant, no extra
  pre-check): a map that calls a test red while it really passes gets that
  test physically skipped and its failures never count as kills
  (under-reporting kills); a map that calls a test green while it really fails
  lets that failure count toward every mutant's kill difference set (a false
  kill that inflates `killed` and deflates `survived`). The negative control
  therefore only holds on the worker channel's existing first-leg pre-check;
  do not read a clean cold-lane run as proof that the verdict table matched
  the real execution.

## Output & exit codes

- `tool` is always `mutation`.
  `ok = survived==0 ∧ timeout==0 ∧ run_errors==0 ∧ suspect==0`;
  `invalid_mutant`, `timeout_pinned` and `uncovered` never enter the ok gate.
- Core `summary` keys: `{file, mutants, killed, survived, timeout, run_errors,
  kill_rate, budget, jobs, suspect, invalid_mutants, adaptive_timeout_s}`.
- Diff / prefilter / selection keys: `retry_total`, `executed`,
  `untouched_ranges`, `diff_skipped`, `total_sites`, `attention`,
  `coverage_prefilter`, `lines_selection`, `selection_mode`, `selection_groups`,
  `jobs_limit_reason`, `test_selection`, `attribution`,
  `zero_ref_short_circuit`, `short_circuit_reason`, `site_fold`,
  `chunk_slices`.
- Disclosure keys (SEE-1717; each appears only when its condition is met —
  an unaffected run adds no key):
  - `budget_truncated: true` whenever the site count exceeds the budget, on
    dry-runs and real runs alike, in the same envelope as `total_sites`
    (pre-truncation count), `budget` (a dry-run puts it into `summary` too)
    and `executed_estimate` (dry-run) or `executed` (real run). Unexecuted
    sites never count as passed.
  - `timeout_below_default: true` when an explicit `--timeout` is below the
    600s default; stderr also prints
    `mutation: --timeout <N> is below the 600s default — timeouts are raised as their own verdict and block the ok gate (slow survivors surface as timeout, not killed)`.
  - `invalid_by_kind`: `invalid_mutant` aggregated by operator kind, summing
    to `invalid_mutants`; absent when there is no invalid mutant.
  - `operator_type_filter`: how many candidates the type-aware operators did
    not generate, per class — `aor_string_concat`, `aor_format_percent`,
    `ror_null_order`, `ror_stringname_order` (see Boundaries). A class with
    no hit leaves its key out; the sum equals the candidates not generated.
    Dry-run and real run disclose the same key.
  - `test_selection.explicit_tests_narrower` and `requested_jobs` /
    `jobs_limit_reason`: see Selection semantics.
- Scheduling and fold keys (SEE-1691): `jobs` is the effective concurrency —
  `min(requested jobs, chunk count)` for a file, `min(requested jobs, total
  chunks)` on the multi-file envelope — while `chunk_slices` is the file's
  total slice count after cold-channel in-group splitting (present on the
  default line orchestration path; it can exceed the pool size). `site_fold`
  carries `folded_lines` and `unattributable_lines` for continuation-line
  folding on the same path; caliper runs put the fold mapping under
  `test_selection.folded_lines` instead. In a `--lines` run, reused ids show up
  in the existing `diff_skipped` key.
- Differential-reuse certificate keys (SEE-1667 R-BUG-3): `resumed` is the
  number of reused entries; `killed_by_certificates` is a list of
  `{id, killed_by}` and includes certificates brought back by reused killed
  entries, on serial and worker-injection paths alike. Whenever reuse is
  evaluated (a v2 manifest is diffed, or `--mutate-all` on the default or
  serial path), `resumed`, `diff_skipped` and `killed_by_certificates` are
  always present — zero reuse shows `resumed: 0` with an empty list, so a
  `--mutate-all` run reports `executed == retry_total` with
  `diff_skipped == []`. When every site of a file ends up reused plus
  uncovered, the terminal record keeps those keys and its `note` reads
  `N covered site(s) diff-skipped (reused); M uncovered site(s) not executed
  (line-level selection)`. When killed records in
  this run (including reused ones) lack a certificate, the count is disclosed
  as `killed_cert_omitted`; the key is absent when it is zero. Reused killed
  records still do not re-enter `failures`. A missing certificate makes the
  next run conservatively rerun that entry (`cert_missing`).
- Kill-bail keys (SEE-1606 P3): `kill_bail`, `kill_bail_face`, `kill_bail_disabled_by`, `kill_bail_scripts` — always present on the normal path; killed details carry `kill_bail_info` (scripts_run / scripts_total / new_failure). No new `exec_scheme` token: early bail is internal behaviour of the existing schemes, cache identity unchanged.
- Baseline-skip keys (SEE-1606 P2-R1): `baseline_skip {applied, face, requested}`
  on the normal path when the baseline is dirty; `face` is the effective
  execution face. A worker-to-cold downgrade also discloses `planned_face`,
  `degraded`, and `degrade_reason`; `applied=true` only when that effective
  face actually skipped red tests. Mutant details carry
  `skip_red {marked, requested, names}`. Suspect is suppressed on skip-enabled
  batches (empty diff = genuine survive).
- Baseline-failure keys (SEE-1606 P2): `baseline_dirty`, `baseline_failures`,
  `baseline_failure_names`, `break_on_baseline_failure` — always present on the
  normal path; a dirty baseline adds its failing tests to this registry and
  they never count toward a kill.
- Mechanism keys: `worker_channel` (`requested` / `route` / `exec_scheme` /
  `decision` / `reason` / `route_reasons` / `reason_counts` / `closure_size` /
  `override_refused`; degraded adds `fatal_events` / `equivalence`), `farm`
  (`mode` / `decision` / `reason` / `proof_binding` / `proof_reason` /
  `validation` / `generated_dirs`), `prewarm` (`decision` / `reason` /
  `import_calls` / `probe_s` / `import_wall_s`), `stage_reconciliation`
  (`wall_s` / `attributed_s` / `unexplained_s` / `over_attributed_s`).
- Map keys: `test_selection.source=runtime_mapping` names the project's
  attribution map actually used in `test_selection.mapping` (`path` —
  `<root>/.qa-cache/attribution-map.json` — plus `file_sha256_bound` and
  `arms_valid`); `test_selection.reason` is `line_mapping_fresh` on a real
  run and `fresh_runtime_mapping` on a dry-run. Two test scripts with the same
  basename make selection refuse by name (`selection_error=true`,
  `selection_reason=ambiguous_test_names`, and the offending basenames in
  `error=ambiguous_test_names: … ambiguous=[…]`) instead of guessing.
- `execution_plan` is a read-only five-group view (`selection`, `route`,
  `budget`, `diff`, `preconditions`) on normal and dry-run reports. Dry-run also
  emits `execution_plan_meta`: derived/observed/runtime partitions, a `plan_id`
  hashed only from derived inputs, channel/reason/failure/reuse answers, and a
  read-only `map_state`. Missing or stale maps are disclosed there as
  `would_renew` plus `missing` and `cost`; no renewal/import/census is run, and
  this disclosure does not replace selection fail-loud behavior. When the
  dry-run returns the static plan only (no usable map), the top level carries
  `summary.plan` (the static plan, including `problems[]`) and
  `summary.selection_mode=plan_only`, and stops short of site enumeration.
- `equivalent_pruned` appears only when `GQT_MUTATION_EQUIV_PRUNE` opts in. It
  discloses rule counts, before/after denominators and every pruned stable id;
  kept ids and their order are unchanged. KOL samples with no provable matches
  report zero pruned items rather than a fabricated speedup.
- Single-file runs always use the flat `{tool, ok, summary, failures}`
  envelope, including `--jobs 1`; `{tool, ok, jobs, results[]}` exists only for
  multi-file runs. Planning outcomes (`plan_only` / `prepare_required` /
  `plan_blocked`) keep `plan` inside `summary` and always include `failures[]`,
  including multi-file planning failures (which may also retain `results[]`);
  the old top-level `plan` / `error` keys are not emitted. A no-target dry-run
  is `plan_blocked` with exit `1`, while an existing-target map-less dry-run is
  `plan_only` with exit `0`.
  `coverage_prefilter.source` distinguishes `projection_store` (persisted
  `see1420-coverage/2` derived cache bound to the current map's content and
  execution evidence) and `projection_live` (fresh line facts projected on
  demand). SEE-1594 S2 retired the manual `see1420-coverage/1` store layer;
  leftover `/1` files on disk are rejected by schema and never consulted.
- `failures` lists only non-killed records (each with an `id`), verdicts in
  survived / timeout / run_error / suspect / invalid_mutant / timeout_pinned /
  uncovered. Verdict and kind are open enums.
- exit `0` = pass; `1` = verdict fail / abort; `2` = argument error.

## Failure semantics

- **Abort shape (cold source)**: baseline timeout or untrustworthy →
  `summary.{file, run_error: true, error}` with no killed keys; check
  `summary.run_error` before reading metrics. A baseline timeout also carries
  `suggested_action` + `suggested_action_kind`: `raise_timeout` (below the
  600s cap) or `narrow_face` (at/over the cap — `--select full` runs the whole
  GUT suite, so switch to `--select line|fn` or a `--lines`/`--mutation`
  caliper face instead of re-running with the same timeout).
- **Abort shape (isolation provisioning, SEE-1674 §SPEC-019)**: when the
  one-off `user://` isolation directory for mutant legs cannot be created, the
  run aborts by name instead of falling back to the shared `user://`:
  `summary.{file, run_error: true, error}` with
  `error="user:// isolation provisioning failed — mutation data untrustworthy"`,
  `failures[0].reason` starting with `user:// isolation provisioning failed:`,
  exit `1`, and no mutant verdicts. Both call sites fail before the leg's
  engine is launched: nothing runs after the failure point and no cfg temp
  file is left behind. It is a different named cause from
  `shadow slot provisioning failed`. Only mutant legs (cold and resident) get
  the one-off directory; the uninstrumented baseline leg and the prepare chain
  (import, map build) keep using the caller's `user://`.
- **Worker directory-face host cap (SEE-1674 §SPEC-021)**: a directory-face
  worker leg that runs past the host cap is a `timeout` verdict — the same
  tier as a cold-channel leg timeout, counted by the ok gate and by
  `timeout_streak`. Its reason reads
  `worker leg directory-face wait exceeded the configured host cap (<N> ms, derived from the session leg timeout) …`.
  A worker leg with `gut_ran=false` and no cap evidence is still `run_error`
  (`worker leg: no GUT run stream …`).
- **Engine slot wait cap (SEE-1720)**: an engine leg that cannot take a slot
  within the wait cap is never launched — never a pass, never a kill. Cold
  channel: the mutant's verdict is `run_error` with
  `gate_wait_timeout — resource cap (named, not counted)`; a stopped baseline
  leg aborts the run with the same named text. Worker channel: the session
  turns fatal (`gate_wait_timeout: …`), the open window is re-run cold, and the
  worker disclosure reports `decision: "worker_degraded_cold"` with the event
  in `fatal_events`. The map lock and the map renewal budget are capped the
  same way — see [README.md](README.md) "Wait caps and `gate_wait_timeout`".
- **Kill = newly-failing test-name set relative to the baseline failure set**
  (taken from the map's `test_verdicts` by default, or from a measured cold
  baseline with `GQT_MUTATION_BASELINE_SOURCE=cold`), never the GUT
  exit code — a baseline with pre-existing failures would otherwise fake
  kills.
- `suspect` = dirty baseline with an empty difference set; `timeout_pinned` =
  timeout in 2+ consecutive runs (always re-run, visible, outside the gate);
  `uncovered` = the coverage prefilter judged the line uncovered (a quality
  signal: not executed, no budget consumed).
- Selection fail-loud (`MutationSelectionError`) → exit 1, stating why the
  mapping is unusable.
- The first parent identity/file-key route is authoritative. Core setup,
  pre-baseline, slot acquisition and worker injection only verify it. Any
  mismatch aborts before baseline/cache/engine work with
  `summary.{run_error:true,route_drift:true,authoritative_scheme,resolved_scheme,drift_site}`;
  never continue on the drifted channel.
- **Suspected instrumentation intolerance**: when an instrumented run
  produces failing `(script, test)` pairs that pass on the uninstrumented
  baseline, the run interrupts with
  `classification=suspected_instrumentation_intolerance (N pair(s); top-1: <first pair>)`,
  the wall clock and face of the uninstrumented baseline, and the options
  below. **The declaration draft is no longer inlined in stderr** (SEE-1717).
  Wherever the interruption can write under `<root>/.qa-cache/`, it saves the
  draft as `.qa-cache/gqt-intolerance-draft.json` and names that path in the
  message — the arms-side lazy-baseline path prints
  `measure: N failing pair(s) classified suspected_instrumentation_intolerance
  (pass uninstrumented baseline, fail instrumented) — routed out of
  new_failures; declaration draft written to <path> — rerun with
  --intolerant-tests <path>`; when the draft cannot be written (read-only
  tree), the line honestly says so without a path — `declaration draft not
  written (draft path unwritable) — rerun with --intolerant-tests once the
  draft path is writable` (SEE-1728 CR-L1) — and the full map-build and
  incremental-refresh
  interruptions append ` | declaration draft: <path>` to the error. The static
  gate message itself points to the programmatic form instead:
  `declaration draft: not inlined — build via
  truth_select.intolerance_declaration_draft(pairs) or the arms-side draft
  file`. Writing the draft first drops a self-ignoring `.gitignore` (`*`)
  into `.qa-cache`, so an interrupted first touch leaves `git status` clean.
  The draft is the loader-accepted object
  `{"tests":[{"script":...,"name":...,"reason":...}], "coverage_limitations":[]}`
  and passes `--intolerant-tests` unchanged. Options printed alongside:
  (a) save it and re-run with `--intolerant-tests <path>` to declare those
  tests as blind spots; (b) investigate the instrumentation itself; (c)
  explicitly continue with a partial map via
  `GQT_MEASUREMENT_EXPLICIT_PARTIAL_CONTINUE=1`.
  `GQT_MEASUREMENT_INTOLERANT_TESTS=<path>` lets the measurement-chain
  auto-build reuse the same declarations.

**`--intolerant-tests` entry wiring, validation, and disclosure (SEE-1667
§SPEC-016)**: the flag is wired before the plan gate, so default orchestration,
`--jobs 1`, and serial `--tests` calipers all deliver the declaration to the
map-build consumption point. The file is validated at entry in every form,
including dry-run: an unreadable or non-JSON file gives
`intolerant-tests load failed: <reason>`; a non-object document, a non-list
`tests` / `coverage_limitations`, or an invalid declaration row gives
`intolerant-tests malformed: <reason>`. Both return one `ok=false` JSON with
exit `1` and no traceback, before map build or GUT. The process environment
switch set by the entry is restored when the command ends.

Whenever the flag is passed, stdout carries
`summary.intolerant_tests = {declared, effective, reason}` and stderr repeats
`mutation: --intolerant-tests declared=<n> effective=<bool> (<reason>)`.
`declared` counts all declaration rows across `tests`, `gherkin_scenarios`,
and `coverage_limitations`.

| Form | `effective` | Reason disclosed |
|---|---|---|
| dry-run `plan_only` (default line / fn / file) | `false` | dry-run does not build the attribution map; declaration not consumed this run |
| dry-run `--select full` site preview | `false` | declaration is not consumed by the `--select full` site preview (no map build in dry-run) |
| real run whose preparation performs a full map build / rebuild | `true` | consumed by the attribution-map full-build leg (auto map-build) |
| real run that only reuses the map or renews it through increment legs | `false` | only the full map-build leg consumes the declaration |

Without the flag, `summary.intolerant_tests` and the stderr line are absent.

## Boundaries

- The real repo is never written: mutants land only in disk shadow slots.
  Linux and win64 share one persistent warm pool
  (`<root>/.qa-cache/mutation-pool/slots/`); a one-shot fresh ext4 farm is used
  only when the pool lock is unavailable, and the fallback is disclosed as
  `farm.reason_detail=pool_lock_unavailable`. Every reuse/rebuild carries a
  machine-readable `farm` reason (`warm_reused` / `freshness_ambiguity` /
  `generated_dirs_missing` / `proof_drift_rebuild` / …). A four-level beacon
  proves the engine actually executed the mutant.
- Cross-process slot gate (SEE-1400; SEE-1674 §SPEC-018): mutation's GUT legs
  (baseline, per-mutant cold legs, and every resident-worker leg) and
  coverage take a flock slot from `.qa-cache/gqt-godot-slots/` under their
  anchor root. Capacity is `GQT_GLOBAL_GODOT_SLOTS` (default `max(2, cpu//2)`),
  and waiting for a slot is not counted against `--timeout`. The resident
  worker session holds a slot only while a leg runs — spawn and boot included
  — and yields it when idle; before releasing it stops that leg's engine, so a
  timed-out or failed leg never keeps an engine running outside the gate.
  Cold mutant legs, canary cold legs and cold reruns anchor on the real
  project root, as does the worker session, so two gqt processes working on
  the same project share one capacity. One session holds at most one slot.
- Coverage prefilter resolves in order: persisted `/2` projection → live
  projection from the fresh `/7` map. The projection uses the scripts carried
  by the actual `tests_glob`; it adds no second instrumentation or GUT run.
  The retired manual `/1` layer is never read; source, test-face, recipe,
  schema, binary or identity drift invalidates the affected layer and is
  disclosed. If all layers are unusable, execution continues unfiltered rather
  than producing false coverage.
- `elif` condition lines participate in those coverage facts, so they are not
  falsely classified `uncovered` and skipped. Coverage means the condition was
  true and its branch body executed; a false-path evaluation alone is not
  counted. `else` header lines remain outside the instrumentable set.
- Differential resume is on by default: unchanged scopes with
  killed/suspect/invalid verdicts are reused; survived/timeout/run_error sites
  always re-run (red line); `--mutate-all` forces full execution. The
  content-addressed line-group glob participates in the resume key, so upgraded
  or changed groups naturally miss old entries and rerun once; no stale verdict
  is reused across different test sets. Stored killed entries issue
  `killed_by` certificates through the same ownership query as the live path,
  and both the serial rebuild and worker injection bring those certificates
  back into `killed_by_certificates`; file-level and per-group glob stores
  both participate, so multi-group targets reuse settled killed / invalid /
  suspect entries on later runs. `resumed` exposes the reused count and
  `killed_cert_omitted` exposes killed records still lacking a certificate.
- `# gqt: no-mutate` filters sites (on or directly above a top-level `func` =
  function-level, anywhere else = line-level).
- Caliper reruns (`--mutation` / `--lines`) bypass the coverage prefilter. They
  differ on diff reuse (SEE-1691): a stable-id rerun (`--mutation`) also
  bypasses it and always executes fresh — the fair spot-check channel against
  false negatives, even when `--lines` is passed alongside. A line rerun
  (`--lines`, or the compact `<file>.gd#<lines>` address) goes through the same
  differential resume as the default path and discloses reused ids as
  `diff_skipped`; `--mutate-all` still forces full execution there. Both still
  use the selected lines' runtime test sets unless `--tests` explicitly takes
  over.
- Type-aware operators (SEE-1717): when an operand's type is decidable, the
  operators no longer generate candidates that are certainly invalid or
  unscorable. String concatenation `+` drops its `-` / `*` / `/` variants, a
  format-string `%` with a string literal on the left drops `+` / `-` / `*`,
  and `==` / `!=` against `null` keep only the symmetric variant (`==` loses
  `<=` / `>=`, `!=` loses `<` / `>`). A comparison whose either side is a
  StringName literal (`&"x"` / `&'x'`, including a parenthesized one) also
  keeps only the symmetric variant: StringName ordering follows internal
  interning order rather than content order, so ordered mutants cannot be
  scored reliably. String literals and undecidable operand types keep their
  candidates. Each class's count is disclosed in `operator_type_filter`.
  Invalid mutants keep their own verdict and never count as kills.
- `.qa-cache/` is self-ignored for git (the tool writes `.qa-cache/.gitignore`
  as `*` before any slot is created), but it still sits inside the project
  tree: `.qa-cache/mutation-pool/slots/` holds shadow-slot copies of the
  project's `.gd` files. Prune `.qa-cache` from `find` / `grep` / gdlint file
  sets or those copies get linted and searched too. The pool stays in the
  project tree by design; relocating it to `$TMPDIR` was considered and
  ruled out.

## Opt-in acceleration and host waits

- History-killer ordering is **OFF by default**. Set
  `GQT_MUTATION_TEST_ORDER=history` to order scripts by historical kill counts;
  ties and missing history retain deterministic original order. The kill-bail
  chunk remains **C=32** by default (`GQT_MUTATION_BAIL_CHUNK` overrides).
  Interleaved measurements found no stable over-noise ordering gain; enabling it
  may change the first killer, not the stable-id verdict.
- Equivalent-mutant pruning is also **OFF by default**. Set
  `GQT_MUTATION_EQUIV_PRUNE=1` to prune only the three constructively proven
  forms: integer-literal `n+0` (`+→−`), `n−0` (`−→+`), and identical ternary
  arms. Dynamic/non-literal/asymmetric forms are retained. Pruning happens
  after stable-id assignment, so retained ids do not shift.
- Direct-drive and worker `end_run` waits use signals plus a one-shot timeout,
  with deferred coroutine resumption. On the script-list face (materialized
  selection dirs / single scripts, kill-bail active) both hosts bound the
  `end_run` wait with `host_wait_ms`: 120s by default, overridden by
  `GQT_MUTATION_HOST_WAIT_MS`.
  The worker's directory-face cap (`--select full`, an explicit
  `--tests <dir>`, and any other leg sent without a script list) is no longer
  a fixed 60s. It is derived from the session leg timeout
  (`max(60, adaptive_timeout_s)`) as `leg timeout − max(5s, 10% of it)` and
  sent to the host as `dir_wait_ms`: 540s at the default `--timeout 600`,
  54s at `--timeout 60`. No flag was added. The host cap sits strictly inside
  the Python leg deadline, so an over-cap leg is reported by the host as a
  named `timeout` instead of being taken by the session-fatal response
  timeout (see Failure semantics). Main-loop guards use one 100ms timeout.
  The only remaining host poll is the worker's 10ms req/STOP filesystem
  rendezvous, which has no one-shot filesystem event API.

## Command reference (aligned with the current `--help` output)

`gqt mutation [<files...>] [--project-root <root>] [all options]`

| Argument | Default | Meaning |
|---|---|---|
| `<files...>` (positional) | git diff HEAD when omitted | `.gd` files, or one compact `<file>.gd#<lines>` address; omitted = tracked changes plus untracked `.gd` files, excluding hidden/tool/vendor paths and then filtered by the project's production scope universe. Changed test / non-production `.gd` files are skipped and disclosed on stderr; only non-production files left is a named failure (dry-run: the same cause in `plan_blocked`) |
| `--project-root <root>` | discover from target/CWD | Project root containing `addons/gut/`; explicit value wins and invalid values fail loud |
| `--budget <n>` | 50 | Max mutants (must be ≥1); with diff reuse present, counted on the post-diff retry set (order-preserving truncation). Exceeding sites are disclosed as `summary.budget_truncated` with `total_sites`. Zero or negative values are usage errors: exit `2`, readable stderr, no stdout JSON |
| `--timeout <s>` | 600 | Single GUT wall-clock limit (must be ≥1); default equals the budget cap so autoload-scale file-union faces (~77s measured on KOL) no longer trip the cold-source baseline-snapshot timeout and its documented serial downgrade (the default map source runs no baseline). Values below the default are disclosed: one stderr line plus `summary.timeout_below_default`. Zero or negative values are usage errors: exit `2`, no stdout JSON. The value also sets the resident worker's directory-face host cap: cap = `leg timeout − max(5s, 10%)`, leg timeout = `max(60, adaptive_timeout_s)` (540s by default); a leg over that cap is a named `timeout` (SEE-1674 §SPEC-021) |
| `--dry-run` | off | Run the static plan only; zero GUT, map renewal, import or census unless `--check-baseline` explicitly requests the one read-only baseline leg. The plan response carries `problems[]` (severity/code/evidence/fix per finding) and `estimated_costs`, plus the diff-estimate, `execution_plan` / `execution_plan_meta` views. A missing or stale attribution map does not block the dry-run: the response is `ok=true` with `selection_mode=plan_only` and the plan's `problems[]` records `attribution_map_missing_or_stale` as a warning. A missing explicit single-file target is rejected before the plan-only early return with the same named `mutation target not found` and exit `1` as a real run. No derived target still returns the plan as `ok=false` / exit `1` with `summary.error="plan_blocked"` and the named cause in `summary.plan.problems[]` / `failures[]`. Error-class problems abort as `plan_blocked`. Existing selection fail-loud semantics still apply when a usable map is present and `--dry-run` is asked to enumerate sites. Caliper addressing is applied before estimation, so `mutants` equals the selected site count. The estimate follows the same addressing gate as a real run: for `--lines` it uses the same killer-certificate validation (`retry_estimate` equals the sites the shared diff rules would rerun, `executed_estimate` caps that count at the budget), and for `--mutation` it never counts reused entries — `diff_available: false`, one forced rerun estimated for its site, also when `--lines` is passed alongside. An entirely site-less `--lines` request or stale `--mutation` id fails with the same named error as a real run |
| `--check-baseline` | off (`not_checked`) | In either dry-run form, run one uninstrumented baseline GUT and disclose `summary.static_preconditions.baseline_health`; the fresh-map form also keeps the same value at `summary.execution_plan_meta.static_preconditions.baseline_health`. Without this flag no baseline leg runs and both locations that are present report `not_checked` |
| `--auto-prepare` | off | Automatically prepare the P1 prepare-blockers the tool can build itself (the import cache). The attribution map is renewed by preparation regardless of this flag; without it a remaining blocker stops the run as `prepare_required` |
| `--intolerant-tests <path>` | omitted | JSON declaring instrumentation-intolerant tests and coverage limitations; auto-build interruption reports provide a ready-to-save object-form draft. Also readable from `GQT_MEASUREMENT_INTOLERANT_TESTS`. Validated at entry in every form, including dry-run; stdout adds `summary.intolerant_tests={declared, effective, reason}` and stderr repeats the same disclosure |
| `--fail-on-red-baseline` | off | Fail fast on a red baseline; shares the same abort channel as `--break-on-baseline-failure`. Under the default map source the red set is the map's red entries and no baseline run is spent; only `GQT_MUTATION_BASELINE_SOURCE=cold` measures an uninstrumented baseline |
| `--tests <res://glob>` | omitted = line-primary truth-map selection | Explicit test subset; takes over from the mapping, discloses `explicit_tests`, and bypasses the P1 prepare gate. A face narrower than the target's attribution face is disclosed as `test_selection.explicit_tests_narrower`. Under the default map source the verdict baseline still comes from the map, so preparation renews it first; only `GQT_MUTATION_BASELINE_SOURCE=cold` leaves the map alone. A missing glob is rejected during plan as `tests_glob_target_missing`, before any GUT leg |
| `--jobs <n>` | `max(2, cpu//2)` | Worker pool size (must be ≥1) for per-file AND per-mutant slicing; `--jobs 1` forces the serial file-union boundary; sites ≤ jobs falls back to serial automatically (on the `file` / `full` selections). Cold-channel line groups are sliced by mutant (`min(effective jobs, sites in group)`), `worker-reset/1` targets keep one chunk per group (SEE-1691). The report's `jobs` is the effective concurrency and `chunk_slices` the total slice count; values above the effective concurrency are disclosed as `requested_jobs` + `jobs_limit_reason`. Single-file output stays flat for every `--jobs` value. Zero or negative values are usage errors: exit `2`, no stdout JSON |
| `--resume` | **retired** (SEE-1594 A13) | Removed: differential reuse is automatic whenever a v2 manifest exists |
| `--select {line,fn,file,full}` | `line` | line = test-set signature groups; fn/file = explicit calibration/fallback views; full = explicit full-face audit. The reported `selection_mode` also uses `lines` / `mutation` for calipers and `explicit_tests` when `--tests` takes over |
| `--attribution-map <path>` | **retired** | Removed: the map is unique per project at `.qa-cache/attribution-map.json` and no flag selects another file; passing it is an argparse usage error (exit `2`, no stdout JSON) |
| `--no-attribution-auto` | **retired** | Removed: renewal belongs to preparation; `GQT_ATTRIBUTION_MAP_MODE=off` is the diagnostic switch that suppresses it |
| `--mutation-warning <n>` | 50 | Warn on stderr + `summary.attention` when the pre-truncation site count exceeds N |
| `--timeout-factor <f>` | 2.0 | Adaptive per-mutant timeout = `max(timeout, baseline×f+1)`; only widened, never tightened. With a map-sourced baseline the snapshot's elapsed is `0.0`, so the anchor falls back to `--timeout` (`adaptive_timeout_s = timeout`) |
| `--no-kill-bail` | off (bail ON) | SEE-1606 P3, aligns with Stryker `disableBail`: with bail on, a mutant's selection face runs the selection face in script order inside ONE engine process in chunks of 32 scripts (cold one-shot direct-drive host for materialized selection dirs / single-script faces; in-session sequencing for the resident worker) and stops after the first chunk containing a failure NEW vs baseline — killing legs save the remaining chunks (≤31-script overshoot bound; chunking chosen by measurement: per-script calls made a 286-script survivor leg 2.69× slower, C=32 gives 0.81×) (`GQT_KILL_BAIL scripts=k/n new_fail=<test>`); verdicts unchanged (difference-set semantics). Unsupported faces (explicit `--tests` dir / `--select full`), missing real `gut.gd`, flag or env `GQT_MUTATION_KILL_BAIL=0` disable bail with named `kill_bail_face` / `kill_bail_disabled_by` disclosure — never a silent fallback |
| `--break-on-baseline-failure` | off | SEE-1606 P2 + P2-R1: when off (default) baseline-red tests are **physically skipped** from every mutant execution face at test granularity (removed from the GUT collector inside controlled hosts, matched by script identity + test name (same-named green tests in other scripts keep running and keep killing — no false survivors); marker `GQT_SKIP_RED marked=k requested=n names=…`, `summary.baseline_skip`, per-verdict `skip_red`; red names absent from the run stream = machine evidence of not-called). With skip active an empty diff is a genuine survive (suspect suppressed). Cold-legacy faces (explicit `--tests` dir / `--select full` / missing real `gut.gd`) cannot per-test filter: a dirty baseline aborts fail-loud (`baseline_skip_unsupported` + suggested action). When on, a dirty baseline aborts before any mutant GUT. Under the default map source the dirty baseline and its failing names come from the map's `test_verdicts` (red entries), so the abort spends no baseline run |
| `--mutate-all` | off | Force full execution of every selected site — the escape from diff reuse for a whole selection, on default, `--lines` and `file#lines` runs alike (`--mutation <id>` forces fresh execution for its single site by itself) |
| `--mutation <file>#<scope_id>#<n>` | omitted | Single-site caliper (single file): always fresh execution using that site's line-level tests; bypasses diff reuse and the prefilter, also when `--lines` is passed alongside — the dry-run estimate counts that forced rerun as well |
| `--lines <spec>` | omitted | Single line `42`, range `10-20`, or multi-segment `10-20,30,35-40`; intersects actual sites, discloses no-site lines, and uses the selected lines' test union (statement-start-line folding included). Reuses settled v2 entries through the same `plan_diff` and killer-certificate validation as the default path and lists them in `diff_skipped`; the coverage prefilter stays off; `--mutate-all` forces a full rerun. The compact `<file>.gd#<lines>` positional address is the same channel. A malformed spec is a usage error (exit `2`, no stdout JSON); a valid spec with zero sites fails with exit `1`, including dry-run |
| `--reuse-coverage` | **retired** (SEE-1594 A13) | Removed: prefilter is on by default; use `--no-reuse-coverage` to disable |
| `--no-reuse-coverage` | off | Explicitly disable the coverage prefilter, including store and live-projection layers |
| `--worker-channel` | on by routing | Force the resident worker; static routing sends autoload/GUT-domain/scene-held targets cold and the refusal is disclosed as `worker_channel.override_refused=true` with named route reasons; `GQT_MUTATION_WORKER=0` opts out everywhere |
| `--godot-bin <path>` | omitted | Per-command Godot binary override; priority flag > env > PATH |

## 击杀证书（killer-cert/2，SEE-1728 H/I）

证书按**击杀测试函数级**内容哈希（killer-cert/3：整脚本减其它测试函数体；动态调用形态 `Callable(`/`call(`/`callv(`/`call_deferred(`/`has_method(` 或裸词引用被剔除测试名 → 不签发、fail-safe 重跑）签发与校验：同脚本新增/修改其它测试函数不失效；击杀函数、其依赖或脚本级状态变了只重跑被它杀的位点。失败名先去 GUT 参数化 `<…>` 后缀再查归属（证书里记归一化后的函数名）；重名按运行流脚本头归属。签不出时逐名披露到 stderr（`mutation: killer certificate unsigned for <名>: <原因>`），仍按 fail-safe 重跑。OPS_VERSION see1550/4：升级后既有差分结果一次性失效。

## 报错差集击杀（§SPEC-018，SEE-1728 J / SEE-1733 ①f）

变异宿主导出 GUT error tracker 记录（含 `handled`，判定不看）；归一化（行号/地址/路径随机段/实例编号抹平）后与基线报错集差集——非空且可归属测试即 `killed`（`killed_by_error_diff`，证书以报错测试名签发、`ownership_source=runtime_error_diff` 可分辨），归属不到只披露 `handled_errors`。基线来源：cold 源基线腿实测（直驱宿主 marker）；地图源取图 `arms.gut_full.gut_errors`（建图腿钩子在 `end_run` 按 tracker `errors.items` 收集并写 sink——sink 在场即已知报错面，零报错写 `[]`，缺席/残缺才是不可得）；worker 通道取 parity 腿（原实现直驱）记录。「基线没有报错」与「拿不到基线」分得开：键缺席/残缺 → `error_diff: unavailable` + stderr 披露 + 退回现行判定；已知空集上任何可归属的新报错都算击杀。

## 宿主等待上限推导与不终止归类（§SPEC-019/§SPEC-020，SEE-1728 K）

**K-1 推导**：上限 = `min(120s, max(30s, 4 × P90))`，P90 = 该选面最近 8 次**正常跑完**耗时的九成分位；样本 < 5 次或拿不到样本沿用 120 秒缺省；优先级 = 显式参数 > `GQT_MUTATION_HOST_WAIT_MS` > 推导 > 缺省。两个直驱宿主都回报本组耗时（直驱 marker `GQT_GUTTIMING gut_ms=`、常驻 worker 腿响应 `timings.gut_ms`），按选面键记入进程内 timing history（不进 resume key、每次 run 清零）；挂起腿的耗时不入窗（毒 run 样本不采信）。报告 `summary.host_wait = {ms, source, samples}`。

**校准报告（KOL 实测 `gut_ms` 分布，SEE-1733 ①g 2026-12-11）**：样本 = 直驱宿主回报的 `GQT_GUTTIMING gut_ms`（与等待同一计时器、不含引擎启动），KOL 真副本（`3dc2c1d1`，vendor 面 16 脚本，`tests/unit/vendor/`，隔离 HOME/XDG/TMPDIR）。
- **跑完整选面的腿**：10 条，P50 = 4705ms、P90 = 5205ms、最大 5380ms（全部 16/16 跑完）。
- **早停腿（部分耗时）**：2 条（41 脚本多块面 + 注入失败置首，第一块 32/41 后 kill-bail），P50 = 2259ms、最大 2444ms。
- **挂起腿**：不采（毒样本不采信，SEE-1721 的挂起形态 135–138 秒不进样本）。

推导：4 × P90 = 4 × 5205ms ≈ 20.8 秒 → 落在下限 30 秒（`max(30s, 20.8s) = 30s`），cap 120 秒远未触及。早停腿 2.3–2.4 秒若入窗（K-R2 已禁止）4 倍也仅 ~10 秒——**30 秒下限正是防此类小样本/短腿过紧的兜底**，有实测依据。**系数 4、下限 30 秒、窗口 8、样本门槛 5 予以采用**；挂起分布不参与推导。另：KOL `affix` 面在隔离副本上有挂起形态（首脚本 120 秒未完成，`scripts_run=0`）——该样本按挂起口径排除，也印证「挂起不入窗」纪律的必要性。

**K-3 归类**：宿主不终止记 `timeout`（不再 `run_error`）→ 同轮复核一次 → 复核仍卡且同选面其它位点正常 → 确认「不终止」，归 `timeout_pinned` 档（不并入 killed、不计 kill_rate、不卡 ok 门禁、持续可见）；同轮大面积卡住（过半且 ≥5）算机器问题不归因。确认后的条目进复用集合（`diff_skipped` 带原因），选面/被测范围变了才重跑，`--mutate-all` 与单点寻址仍强制重跑。
