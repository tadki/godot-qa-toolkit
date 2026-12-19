# measure — measurement chain (overview, suite, scope)

## When to use

- Build a reproducible **measurement suite definition** (which GUT face and
  which acceptance features participate in measurement).
- Run coverage measurement over the full GUT face and the gherkin suite,
  yielding per-function line coverage and CRAP data. Both arms run by default
  and their line sets are unioned into the same report;
  `GQT_MEASUREMENT_GHERKIN_DISABLED=1` pauses the gherkin arm. With
  `--test-attribution`, the run also records per-test/per-script covered lines
  as the primary attribution facts.
- Print the project's scope resolution — which files count as production,
  non-production, tests, and non-tests under the `.gqt-scope.json` rules
  (`measure scope`, read-only, no GUT).
- Diagnose per-feature acceptance timing.
- Refresh the project's single test-attribution map (`test-attribution/7`),
  the line-primary fact store behind mutation verdicts, selection and the
  Coverage Store projection. `measure map-update` creates, increments, or
  fully rebuilds it, or reports that it is already fresh.

The chain has its own volumes: [measure-run.md](measure-run.md) runs the
measurement, [measure-map.md](measure-map.md) refreshes the attribution map,
[measure-diagnose.md](measure-diagnose.md) times features, and
[measure-run-failures.md](measure-run-failures.md) lists the named failures
and boundaries. Coverage, complexity, arch, parity, registry-diff and risk
are covered in [crap.md](crap.md) and [guards.md](guards.md).

## Prerequisites

- `.gutconfig.json` and `addons/gqt_gherkin/features/*.feature` exist (suite); GUT
  plus a Godot binary for `run` / `diagnose` / `map-update`. `measure suite`
  also requires the strict-root `harness.gd` and a nonempty addon
  `.gd`/`.feature` source set for its adapter fingerprint.
- Measurement artifacts are exploratory / diagnostic-only (`not_certified`),
  not a certification gate or CI KPI.

## Typical examples

```bash
# 1) Build the suite definition (read-only, measurement-suite/3;
#    default output ./recipe.json)
gqt measure suite --project-root . --out recipe.json
# Exclusions require a reason (an empty reason is an invalid recipe)
gqt measure suite --project-root . --out recipe.json \
  --exclude 'gherkin_feature:some_feature:reason here'

# 2) Measurement report (both arms by default)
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

# 3) Per-feature timing diagnostics
gqt measure diagnose autoload systems --project-root . --recipe recipe.json \
  --features feature_a,feature_b --out diagnose.json

# Refresh the project's unique attribution map. No map paths are passed:
# the map lives at .qa-cache/attribution-map.json and the tool decides whether
# to create, increment, or fully rebuild it (or reports it already fresh).
gqt measure map-update --project-root .

# Print the scope resolution the map universe is built over (read-only)
gqt measure scope --project-root .
```

## Plan-first flow

`gqt measure run` follows a `plan → prepare → run` shape on every invocation:
plan builds the recipe and enumerates the target universe, prepare instruments
the tree and renews the attribution map, run consumes the prepared map. The
full description is in [measure-run.md](measure-run.md) "Plan-first flow".

## Output & exit codes

- `tool` is `measure.suite` / `measure.scope` / `measure.run` /
  `measure.diagnose` / `measure.map-update` respectively.
- suite: `measurement-suite/3`, with `gut_face`, `gherkin_face`,
  `toolchain`, `exclusions`, `recipe_hash` (identical content hashes
  identically across paths). `gherkin_face` requires `features`, `count`,
  `excluded`, `harness`, `adapter_source_sha256`, and `adapter_source_files`;
  `harness` requires `worker="generated/gherkin_worker.gd"`, `ops_version`, and
  `wiring_sha256`. The adapter fingerprint recursively covers addon `.gd`
  sources (no-follow; `.feature` content, `.uid`, README, and `.json` are
  excluded) — feature content is tracked by `gherkin_face.feature_sha256`
  instead, and `recipe_hash` excludes both that map and the feature list
  (`features` / `count`), so feature edits, additions, and removals renew the
  feature arm incrementally instead of invalidating the recipe.
  Inputs carrying `/2`, `acceptance_face`, or `acceptance_feature` fail loud;
  the exclusion scope is `gherkin_feature`.
- scope: `summary` carries `rules_file_present`, `rules_sha256`,
  `defaults_used`, `unconfigured_hint`, `counts` (per class: `production`,
  `non_production`, `test`, `non_test`), `universe_count`, `gd_count`, the four
  full class lists (`production`, `non_production`, `test`, `non_test`), plus
  `per_dir_counts`, `gut_dirs_effective`, `gut_dirs_excluded`,
  `features_excluded`, `excluded_production`, `excluded_production_stats`, and
  `excluded_reference_warnings`. Without `.gqt-scope.json` the generic default
  applies (`defaults_used=true`) and `unconfigured_hint` names it. Without
  `--project-root`, discovery walks up from the process CWD to the nearest
  `project.godot`; a project subdirectory therefore resolves to the project
  root rather than becoming the root itself. If no `project.godot` exists on
  that path, scope fails by name with exit `1`:
  `could not discover a Godot project root (no project.godot found walking up
  from: <start>); pass --project-root explicitly` — it never silently treats a
  non-project CWD as the root. An explicit root that does not exist fails with the
  named `project root not found` and carries `summary.project_root`.
  Every scope envelope carries `failures`: `[]` on success, the detail in
  `failures[0].reason` on failure (same text as `summary.error`).
- exit `0` = complete execution (including a usable attribution map whose
  union is uncertified, the ordinary dual-arm
  `artifacts_usable_union_uncertified_dual_arm` form, or a valid ordinary
  GUT-only run while the gherkin arm is paused); `1` = verdict/validation
  failure; `2` = argument error. On diagnostic lanes `ok` only means the
  command completed; lane anomalies are data, not exit codes.

Field-level definitions: [measure-run contract](../contracts/measure-run.md)
(suite) and [measure-map contract](../contracts/measure-map.md) (scope).

## Error-level diagnostics

`measure run` puts error-level diagnostics at the report top level and `measure map-update` in `summary.gut_diagnostics` (`{source, level, text, script?}`, absent when empty); bad scripts are named without changing `ok`, the exit code or any verdict. `measure coverage` and `measure risk` are map projections (zero GUT) and carry no key.

## Failure semantics

- Exclusion without a reason → invalid recipe (`ok=false`).
- `--exclude gut_dir` applies to the lazy baseline face and to every
  instrumented GUT shard. Entries and face dirs normalize by stripping
  `res://`, leading `./`/`/` and trailing `/` and compare by directory
  boundary (`tests/old`, `res://tests/old`, `./tests/old`, `/tests/old` are
  equivalent). Excluding a whole face dir or an ancestor drops it; excluding
  a subdirectory inside a kept face dir (with `include_subdirs`) keeps the
  parent dir and narrows its GUT face to `-gtest=<kept scripts>` so the
  subdirectory's scripts do not run while the rest do. The `-gtest` list
  carries every kept script path in one argument — its length is bounded by
  the process command-line limit (Linux ARG_MAX / per-arg cap, megabytes);
  very large kept faces may exceed it, and the actual failure shape is
  **untested** — prefer a whole-directory exclusion (which stays on the
  `-gdir` path) or a narrower gutconfig face to avoid it. Entries that match no
  face dir are listed in `summary.unmatched_exclusions` with one stderr line
  (`ok` unchanged). Excluded tests are absent from both faces, so a red test
  in an excluded directory cannot become `new_failures`. The recipe JSON and
  `recipe_hash` are unchanged. If exclusions remove every `gut_face.dirs`
  entry, `measure run` fails before any arm starts GUT, in serial and
  `--arms-parallel` modes alike: `ok=false`, exit `1`,
  `summary.measurement_error: true`, and
  `failures[0].reason = "measurement_error: gut_dir exclusions remove every
  gut_face dir — nothing left to run (face=[...], exclusions=[...]); adjust
  --exclude so at least one gut dir remains"`.
- An explicit `--project-root` that does not exist, a rules file that cannot
  be parsed, and a recipe or scope that is invalid are named failures with
  exit `1` (see Output & exit codes).
- Output paths that cannot be written and the other failures of the chain are
  listed in [measure-run-failures.md](measure-run-failures.md).

## Boundaries

- Scope rules live in `<root>/.gqt-scope.json`. `production.include` is a
  whitelist of `{kind: dir|file|ext, value}` entries; `production.exclude` is
  a blacklist whose every entry carries a `reason`; the test whitelist is read
  from `.gutconfig.json` and the gherkin features directory, never configured
  twice. `tests.exclude` (`dir` or `feature` kinds, each with a `reason`)
  really removes those tests from the face — `measure scope` reports them under
  `gut_dirs_excluded` / `features_excluded` and lists the files as `non_test`.
  An absent rules file is legal: the generic default applies (everything
  non-hidden is production; gutconfig dirs and features are tests) and
  `measure scope` says so in `unconfigured_hint`. A misspelled path, an empty
  whitelist, an exclude without a reason, or an unreadable file is a named
  failure (exit `1`). The rules file is bound into the recipe, so changing it
  makes the map stale (`recipe:` plus `report_recipe_hash:` factors, full
  rebuild). The map universe is the full set these rules resolve.

The instrumentation and restore boundaries of `measure run` are listed in
[measure-run-failures.md](measure-run-failures.md) "Boundaries".

## Command reference

Aligned with the `--help` output of gqt 0.4.5.

### measure suite

`gqt measure suite [--project-root <root>] [--out recipe.json] [--exclude scope:entry:reason ...]`

| Argument | Default | Meaning |
|---|---|---|
| `--project-root <root>` | discover from CWD | Target Godot project root; explicit value wins and invalid values fail loud |
| `--out <path>` | `./recipe.json` | Recipe JSON output path; the parent directory must already exist — a failed write is a named failure |
| `--exclude <scope:entry:reason>` | repeatable | Exclude a GUT dir or gherkin feature; an empty reason fails loud. `gut_dir` exclusions are consumed by both the lazy baseline and the instrumented GUT shards at run time, without changing the recipe JSON or hash; removing the whole GUT face is a named failure before GUT |

### measure scope

`gqt measure scope [--project-root <root>]`

| Argument | Default | Meaning |
|---|---|---|
| `--project-root <root>` | discover from CWD upward (nearest `project.godot`) | Target Godot project root; discovery failure fails loudly (`could not discover a Godot project root …; pass --project-root explicitly`). An explicit value that does not exist is a named failure (exit `1`) |

Read-only and zero-write: prints the four class lists and counts produced by
`.gqt-scope.json`, the per-directory counts, the excluded entries with their
reasons, and any reference warnings. Output keys are listed under
[Output & exit codes](#output--exit-codes).
