# measure run — dual-arm coverage measurement

## When to use

Run `gqt measure run` for line coverage over the full GUT face and the
gherkin suite (both arms by default, line sets unioned) and for the
per-function coverage and CRAP data of a measurement report.
`--test-attribution` adds per-test/per-script covered lines.

## Prerequisites

Same as the overview: [measure.md](measure.md) "Prerequisites". `measure run`
needs GUT plus a resolvable Godot binary and a recipe from `gqt measure suite`.

## Typical examples

```bash
# Measurement report (both arms by default)
gqt measure run autoload systems --project-root . --recipe recipe.json --out report.json

# Common increments: parallel shards / stability baseline / evidence bundles
gqt measure run autoload systems --project-root . --recipe recipe.json --out report.json \
  --shard-width 6 --stability-baseline previous-report.json --evidence-dir coverage-evidence

# Produce the line-primary attribution map (the truth source behind mutation).
# The same measured line facts later project mutation's Coverage Store without
# another instrumentation or GUT pass. The artifact lands next to the report
# as <out>.attribution.json; its path is disclosed as summary.attribution_map.
gqt measure run autoload systems --project-root . --recipe recipe.json --out report.json \
  --test-attribution
```

## Plan-first flow

`gqt measure run` follows the same `plan → prepare → run` shape as
`gqt mutation`:

1. **plan** — recipe build, target universe enumeration, exclusion
   validation. Output is the in-memory suite, no execution. At run time,
   `--exclude gut_dir` is applied by one consumer-side filter to both the lazy
   baseline face and the instrumented GUT shards; recipe JSON and
   `recipe_hash` stay unchanged, and the two faces stay symmetric.
2. **prepare** — attribution instrumentation of the target tree, attribution
   map build/refresh, warm pool provisioning. Stage
   timings are disclosed on the report as
   `stage_timings.{instrument_prepare, baseline_preflight, gut_full_arm,
   gherkin_arm, planning, total}` (seconds, summed across the matching
   stage if it fires more than once). Each stage carries its own wall clock;
   a missing stage means it did not run.
3. **run** — the active instrumented arm or arms consume the prepared map.
   The report is written only after every named failure has been classified.

**No front-loaded baseline**: the instrumented
`gut_full` arm runs directly — no uninstrumented baseline GUT precedes it, so
`stage_timings.baseline_preflight` is `0.0`. When the arm observes failing
`(script, test)` pairs, one same-face uninstrumented baseline is acquired
lazily and only the failures that are **new** against it gate the arm:

- pre-existing red tests are **absorbed**: they are excluded by name and
  disclosed on the map as `arms_state.gut_full.partial=true` plus
  `excluded_tests=[…]`; `baseline_failures_meta` carries `method` / `lazy` /
  `face` / `pairs` / `count` / `sha256` / `wall_s` / `status` /
  `excluded_tests` (`method="uninstrumented_run"`, `lazy=true`,
  `status="partial"`), and the run continues. Print lines:
  `measure: lazy baseline ABSORBED N pre-existing failing pair(s) EXCLUDED by
  name (top-1: <script>::<test>); baseline marked partial` and
  `measure: lazy baseline N failing pairs acquired uninstrumented (<s>s) —
  only NEW failures gate the arm`. A green arm pays no extra GUT.
- `GQT_MEASUREMENT_FAIL_ON_RED_BASELINE=1` (or any non-empty / non-`0` /
  non-`false` value) does not stop the arms: after an automatic map build it
  refuses to install a map that carries red evidence, failing loud with
  `fail_on_red_baseline: refusing to install auto-built attribution map —
  red evidence: [...]` (exit `1`, no map installed). Its effective scope is
  that install check only (the create / full-rebuild leg of the automatic
  map build; red evidence = an invalid arm, a partial arm, or a partial
  baseline). The arm execution of `measure run`, incremental renewals and
  the full rebuild taken inside an increment leg never read this switch:
  pre-existing failures are still absorbed by name and marked `partial`, and
  the map is installed as usual.

**Both arms run by default**. Set
`GQT_MEASUREMENT_GHERKIN_DISABLED=1` (or any value other than `""`, `0`,
`false`) to pause the gherkin arm explicitly, with or without
`--test-attribution`: the arm entry has `state=disabled`,
`stage_timings.gherkin_arm` is `0.0`, and both `summary.gherkin_arm` and
`report.gherkin_arm` carry
`"disabled_pending_atomization — restored after SEE-1619 (shared-process
shards); env override GQT_MEASUREMENT_GHERKIN_DISABLED=0"`.

While paused, an ordinary run without `--test-attribution` uses single-arm
exit semantics: a valid, passing `gut_full` arm returns `ok=true` / exit `0`
with `certification=uncertified` and
`exit_semantics=single_arm_usable_gherkin_paused`; an invalid or failing
arm returns `ok=false` / exit `1`. Attribution runs retain their
`attribution_usable` semantics, and a dual-arm run keeps the union
semantics. Any presence of `GQT_MEASUREMENT_ACCEPTANCE_DISABLED` —
including `""`, whitespace, `0`, or `false` — is a named error, never a silent
alias.

**Roots resolve against the process CWD**: the positional roots of
`measure run` and `measure diagnose` are ordinary paths, globbed relative to
the directory the process runs in; they are not re-anchored to
`--project-root`. The examples above work because they run from the project
root. From another directory, pass absolute paths. A relative root that does
not exist under the CWD fails with `no .gd targets under roots`, and one that
resolves outside the project is rejected by name with
`target outside project root: <path> (root=<project root>)` — neither widens
the target universe to the project root. Anchoring a relative path to
`--project-root` applies to the target files of `mutation` and
`measure coverage` / `measure risk`; the `measure: targets_root_fallback`
disclosure belongs to mutation's git-diff target scoping (see
[mutation.md](mutation.md)), not to `measure run`.

## Output & exit codes

- `gut_diagnostics`: error-level GUT/engine diagnostics from the arms and map legs ride the report top level (`{source, level, text, script?}`); the key is absent when empty and diagnostics never change `ok`, exit codes or any verdict (see [measure.md](measure.md)).
- run: `measurement-report/3`, with `crap` records (see crap.md) and
  active-arm coverage data; a dual-arm run carries the two-arm
  coverage union. Every report remains
  `certification.status="not_certified"`, `evidence_level="exploratory"`,
  `diagnostic_only=true`.
- run: `summary.recovered_stale_backups` is the number of stale backup
  records that startup recovery restored before this run instrumented
  anything (`0` on a clean tree). `measure map-update`, `measure diagnose`,
  and the increment legs restore the tree the same way but carry no recovery
  count in their JSON.
- run exit semantics: `summary` adds `certification` (`certified` /
  `uncertified` / `unusable`), `union_certified`, `attribution_usable`,
  `exit_semantics` (`certified` / `artifacts_usable_union_uncertified` /
  `artifacts_usable_union_uncertified_dual_arm` /
  `single_arm_usable_gherkin_paused` / `failed`) and `attribution_map`
  when an attribution artifact exists. A fresh, execution-backed attribution
  map with an uncertified union exits **0** as
  `artifacts_usable_union_uncertified`. On an ordinary run without
  `--test-attribution`, both arms valid, a non-empty measurable subset whose
  files are all valid, and a non-empty `union.unmeasurable` list exits **0**
  with `certification=uncertified` and
  `exit_semantics=artifacts_usable_union_uncertified_dual_arm`; stderr lists
  each unmeasurable file as `measure: unmeasurable file <file>: <reason>`.
  This value is not reused for attribution runs or the paused single-arm path.
  With the gherkin arm paused (`GQT_MEASUREMENT_GHERKIN_DISABLED=1`), an ordinary
  run without attribution instead exits **0** when `gut_full` is valid,
  disclosed as `single_arm_usable_gherkin_paused`. Outside those usable
  forms, an invalid union or arm exits **1** with
  `reason="union invalid or arms invalid"`; a missing `union` block, an empty
  arms block, an invalid measurable subset, or an ordinary union failure with
  no unmeasurable files also stays `failed`. Stale map files alone do not make
  an attribution run usable.

Field-level definitions: [measure-run contract](../contracts/measure-run.md).

## Failure semantics

The named failures of `measure run` are listed in
[measure-run-failures.md](measure-run-failures.md).

## Boundaries

Write and restore boundaries:
[measure-run-failures.md](measure-run-failures.md) "Boundaries".

## Command reference

### measure run

`gqt measure run <roots...> [--project-root <root>] --recipe <recipe.json> --out <report.json> [all options]`

Acceptance-specific repeat/shard/adaptive/parallel knobs apply only when the
gherkin arm runs (the default); with `GQT_MEASUREMENT_GHERKIN_DISABLED=1`
that arm stays disabled. Only the `--gherkin-*` spellings exist; other
spellings are argparse usage errors (exit `2`, no stdout JSON).

| Argument | Default | Meaning |
|---|---|---|
| `<roots...>` (positional) | required | Target `.gd` roots (recursive glob); `gut_full` runs the full gutconfig face and the gherkin suite also runs, unless paused with `GQT_MEASUREMENT_GHERKIN_DISABLED=1` |
| `--project-root <root>` | discover from roots/CWD | Project root containing `addons/gut` + `.gutconfig.json`; explicit value wins |
| `--recipe <path>` | required | `measurement-suite/3` JSON from `gqt measure suite` |
| `--out <path>` | required | `measurement-report/3` output JSON path (parent directories are created; a failed write is a named failure) |
| `--baseline-failures <path>` | omitted | JSON of pre-existing un-instrumented failing `(script, test)` pairs; new failing pairs gate the arm; bare names are rejected as ambiguous |
|  |  | Without it, the gut_full arm **lazily** acquires the baseline only when the instrumented arm observed failures (one same-face uninstrumented GUT run; green arms pay zero extra GUT); acquisition failure is fail-loud and the arm stays invalid. With `--test-attribution`, the emitted attribution map records a `baseline_failures_meta` disclosure key (`method` / `face` / `count` / `sha256` / `wall_s`) describing how that baseline was acquired; the key is carried across `measure map-update` increments and is disclosure-only (consumers do not read it). The acceptance arm is never baselined — its failures stay visible |
| `--intolerant-tests <path>` | omitted | JSON declaring instrumentation-intolerant tests and coverage limitations; declared tests bypass failure gating by name and are disclosed as coverage blind spots. Validated at entry with the same loader as `mutation`; malformed input fails before instrumentation. Auto-build interruptions provide a ready-to-save object-form draft (`tests[]` + `coverage_limitations[]`) that this loader accepts unchanged. Also readable from `GQT_MEASUREMENT_INTOLERANT_TESTS` |
| `--gherkin-probe-keys [keys]` | `aidomain_integration` | W4 gherkin cost-probe keys |
| `--timeout <s>` | 180 | GUT timeout seconds per arm (must be ≥1); zero or negative values are usage errors: exit `2`, readable stderr, no stdout JSON |
| `--stability-baseline <path>` | omitted | Prior measurement report; fids whose covered lines differ route to the unstable lane (no score) |
| `--shard-width <n>` | 6 | gut_full parallel shard count (1 = sequential) |
| `--gherkin-repeats <n>` | 3 | Repetition cap for the gherkin arm, used only together with `--gherkin-adaptive` (floor 1); without it the arm runs one round per shard group |
| `--gherkin-shards <n>` | 4 | Acceptance parallel shard count |
| `--shard-log-dir <dir>` | omitted | Retain per-shard full logs and raw sink copies; a dir that cannot be written fails the run by name |
| `--evidence-dir <dir>` | omitted | Per-arm `coverage-evidence/2` bundle + run record output dir; a dir that cannot be created or written fails the run by name |
| `--test-attribution` | off | Emit a line-primary `test-attribution/7` artifact with per-test/per-script covered lines, reverse lookup, derived file/function views, a `test_verdicts` table, `identity_collisions` disclosure and execution evidence. When off, no attribution artifact is written; while acceptance is paused the ordinary run uses the documented single-arm exit semantics. The artifact path is `<--out>.attribution.json`, decided by the tool and disclosed as `summary.attribution_map`; a failed artifact write fails the run by name |
| `--attribution-causal` | off | Also wrap `call_deferred/create_timer` creation sites so their callbacks are attributed to the creating test; requires `--test-attribution` — passing it alone fails before any engine launch or measurement with exit `1`, one JSON whose `summary.error == failures[0].reason` contains `--attribution-causal requires --test-attribution` and the fix |
| `--gherkin-adaptive` | off | Repeat gherkin rounds until two consecutive rounds add no new lines to the line-set union, capped at `--gherkin-repeats`; off = one round per shard group (the `gut_full` arm is always single-round) |
| `--arms-parallel` | off | Run gut_full and acceptance arms concurrently; the timing baseline must be redefined when enabled |
| `--godot-bin <path>` | omitted | Per-command Godot binary override |

Progress lines: [measure-run-failures.md](measure-run-failures.md).
