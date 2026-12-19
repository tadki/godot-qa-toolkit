# CRAP — code risk scoring

## When to use

Use CRAP (Change Risk Anti-Patterns) to decide **which functions to refactor
first**: highly complex and under-tested functions carry the most risk. CRAP is
a **risk-ranking and governance signal**, not a new silent CI gate — do not bury
it as a pass/fail judgment inside a pipeline.

## Prerequisites

`measure risk` needs an attribution map (preparation renews it when it is
missing or stale) and a resolvable Godot binary; `--skip-measure` runs
statically. `measure run` needs a recipe from `gqt measure suite`.

## Typical examples

```bash
# Function-level CRAP from a measurement report (both arms run by default;
# their line sets are unioned into the report's coverage)
gqt measure run autoload systems --project-root . --recipe recipe.json --out report.json
jq '.crap.summary' report.json
jq '.crap.records[] | {function_id, cc, coverage, score: .crap_line.score, score_status}' report.json

# CRAP-Line shadow over a few candidate files (no whole-repo extrapolation)
gqt measure risk src/systems/example.gd --project-root . --report shadow-report.json

# Static dry run: complexity side only, no GUT rounds
gqt measure risk src/systems/example.gd --project-root . --skip-measure --report shadow-report.json
```

## Formula (Savoia, 2007)

```text
CRAP(cc, c) = cc² × (1 − c)³ + cc
```

- `cc`: the function's cyclomatic complexity.
- `c`: the function's line coverage as a **raw 0–1 ratio** — never pre-rounded
  to a percentage, because a rounded 100% would silently zero the penalty term.
- `c = 1` (100% coverage) → `score = cc` (only the complexity term remains).
- No valid coverage denominator (`coverage=None` / vacuous file) → **no score**
  (`None`); never substitute 0 or any default to fabricate a score.
- Out-of-range or NaN coverage → explicit error (`ValueError`), never clamped
  into a legal-looking score.

## Risk thresholds

| Criterion | Meaning |
|---|---|
| `score > 8.0` | CRAP / high risk: refactor this function first (add tests to lower `c`, then split to lower `cc`) |
| everything else | Sort descending by score; higher scores come first |

The `score > 8.0` threshold is Uncle Bob's: `unclebob/crap4java` applies this
formula and fails when the highest numeric CRAP is above 8.0. The formula and
its original `30` threshold come from CRAP's author, Alberto Savoia (2007). Do
not invent other thresholds.

## Output & exit codes

- run report: each `crap.records[]` entry carries `function_id`, `cc`,
  `covered`, `total`, `coverage`, `score_status`, `coverage_semantics`,
  `crap_line{score, …}`; `crap.summary` carries `functions`, `scored`, `lanes`.
- risk report: `shadow/2` + `crap-line/1`, a score-descending ranking signal.
  Negative rows disclose `eligible`, `gap_lane`, and `reason`; the reason is
  never null when a file is routed to a gap lane. Each negative row also
  carries `affected_functions` (how many functions lose their score to the
  whole-file gap lane) and `lambda_host_functions` (how many of those host a
  lambda); a report with no gap-lane file adds neither key.
- The report discloses its coverage caliber as `coverage_caliber`
  (`source: "two_arm_union"`, `arms: ["gut_full", "gherkin"]`,
  `verdict: "coverage-union/1"`, `invalid_semantics`, `unit_face`), and a
  per-file `coverage_diagnostic` block with four coverage line counts:
  `unit_covered_lines` (the `--core-tests` face), `gut_full_covered_lines`
  (the GUT arm), `gherkin_covered_lines` (the Gherkin arm), and
  `union_covered_lines` (the two-arm union — the only group that feeds
  CRAP). It also carries `unit_wall_s` / `union_wall_s` (both hold the single
  map-load wall clock, not per-query timings; `union_wall_s` is `null` when
  the score lane produced no union) and a `per_function` array with the same
  four counts per function (`function_id` plus `unit_covered` /
  `gut_full_covered` / `gherkin_covered` / `union_covered`). Each arm's line
  set rides along the score lane's `union.arms[].lines`, so the four counts
  can be recomputed. Under the default faces `unit ⊆ gut_full ⊆ union`
  always holds; non-default `--core-tests` / `--full-tests` faces take their
  own directories and do not promise that subset relation. Records label
  their coverage `cov_source: "two_arm_union"`. The report has no `noise`
  block.
- `coverage_semantics`: `statement_start_line` = exact per-statement start
  lines; `block_entry_approximation` = block-entry hits expanded to in-block
  statements — never treat the approximation as exact per-statement data.
- exit `0` = command completed; `1` = verdict/execution failure; `2` = CLI
  usage error. On diagnostic lanes `ok` does not mean "risk-free"; conclusions
  come from scores and ranking only. Measurement mode with no eligible files
  and at least one negative file is a failure (`no_eligible_files`, exit `1`),
  not a silent pass.

Field-level definitions: [measure-risk contract](../contracts/measure-risk.md).

## Failure semantics

Not-scored records, measurement-gap lanes and the `--performance-file`
failures are listed in [crap-failures.md](crap-failures.md).

## Boundaries

The CRAP input faces (coverage and complexity) are listed in
[crap-failures.md](crap-failures.md) "Boundaries".

## Command reference

Aligned with the `--help` output of gqt 0.4.5.

### measure risk

`gqt measure risk <files...> [--project-root <root>] [--core-tests D] [--full-tests D] [--report shadow-report.json] [--performance-file F] [--skip-measure] [--godot-bin <path>]`

| Argument | Default | Meaning |
|---|---|---|
| `<files...>` (positional) | required | Candidate `.gd` files (eligible ones are measured; lambda / inner-class / renamed function-or-class declaration (`sanitized_ir_projection`, narrowed by SEE-1769 §SPEC-003 — local-variable renames stay eligible) / property-accessor / signal-only / pure-data files route to measurement-gap lanes with a non-empty `gap_lane` and `reason`) |
| `--project-root <root>` | discover from candidate files/CWD | Target Godot project root; explicit value wins and invalid values fail loud |
| `--core-tests <dir>` | `res://tests/unit/` | GUT dir for the unit face, which feeds only the `coverage_diagnostic` block (never the score); when not `--skip-measure` the effective path must exist as a project directory, otherwise exit `1` with one JSON (`summary.error == failures[0].reason`, names the path and `--core-tests` fix) before map/warm-up/lanes and without a report or zero-coverage row |
| `--full-tests <dir>` | whole `gut_full` arm | GUT dir the score lane's GUT arm is filtered to (it never falls back to the whole arm); the score is the two-arm union (gut_full + gherkin, `union_file` verdict) either way |
| `--report <path>` | `./shadow-report.json` | Shadow JSON output path |
| `--performance-file <path>` | omitted | Optional JSON carrying the `performance` block of a prior **`measure risk`** report (complexity/coverage medians); Gherkin timing uses `gherkin_cost`, while an `acceptance_cost` key is rejected rather than silently dropped. Validated before any measurement lane — see Failure semantics |
| `--skip-measure` | off | Static-only dry run: no GUT rounds executed; keeps its disclosure and exit code even when every candidate is ineligible, and bypasses the map-universe precheck |
| `--godot-bin <path>` | omitted | Per-command Godot binary override |

### measure coverage (CRAP coverage input)

`gqt measure coverage [file] [--project-root <root>] [--min-percent 80] [--timeout 120] [--tests D] [--evidence-out D] [--prune-sinks] [--retain-days 7] [--godot-bin <path>]`

| Argument | Default | Meaning |
|---|---|---|
| `file` (positional) | required except `--prune-sinks` | The `.gd` file to measure from the line-level map |
| `--project-root <root>` | discover from target/CWD | Project root containing `addons/gut/`; explicit value wins |
| `--min-percent <p>` | 80 | Minimum line coverage percent |
| `--timeout <s>` | 120 | Timeout for map build / incremental refresh; a fresh projection starts no process |
| `--tests <res://dir-or-.gd>` | omitted = full mapped test face | Restrict mapped test scripts by directory boundary or exact file; zero matching scripts fail as `empty selection face`, never as a silent `0.0%` |
| `--evidence-out <dir>` | omitted | Write a `coverage-evidence/2` bundle from the line map; no second GUT run |
| `--prune-sinks` | off | Delete `qa-coverage-hits-*` sinks older than `--retain-days` under `user://` and project root |
| `--retain-days <n>` | 7 | Retention period for `--prune-sinks` |
| `--godot-bin <path>` | omitted | Per-command Godot binary override |

### measure complexity (CRAP complexity input)

`gqt measure complexity <paths...> [--warn 10] [--max 15]`

| Argument | Default | Meaning |
|---|---|---|
| `<paths...>` (positional) | required | One or more `.gd`/`.py` files or directories to scan; under a directory, hidden and dependency directories (`.venv`, `node_modules`, `.git`, `.godot`, `.qa-cache`) are pruned |
| `--warn <n>` | 10 | Warn threshold (`warn < cc ≤ max` records a warning, not a failure) |
| `--max <n>` | 15 | Fail threshold (`cc > max` records a violation); with `--max < --warn`, warn merges into max |
