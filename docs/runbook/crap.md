# CRAP — code risk scoring

## When to use

Use CRAP (Change Risk Anti-Patterns) to decide **which functions to refactor
first**: highly complex and under-tested functions carry the most risk. CRAP is
a **risk-ranking and governance signal**, not a new silent CI gate — do not bury
it as a pass/fail judgment inside a pipeline.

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

## Output & exit codes

- run report: each `crap.records[]` entry carries `function_id`, `cc`,
  `covered`, `total`, `coverage`, `score_status`, `coverage_semantics`,
  `crap_line{score, …}`; `crap.summary` carries `functions`, `scored`, `lanes`.
- risk report: `shadow/2` + `crap-line/1`, a score-descending ranking signal.
  Negative rows disclose `eligible`, `gap_lane`, and `reason`; the reason is
  never null when a file is routed to a gap lane.
- `coverage_semantics`: `statement_start_line` = exact per-statement start
  lines; `block_entry_approximation` = block-entry hits expanded to in-block
  statements — never treat the approximation as exact per-statement data.
- exit `0` = command completed; `1` = verdict/execution failure; `2` = CLI
  usage error. On diagnostic lanes `ok` does not mean "risk-free"; conclusions
  come from scores and ranking only. Measurement mode with no eligible files
  and at least one negative file is a failure (`no_eligible_files`, exit `1`),
  not a silent pass.

## Failure semantics

- `score_status` other than `scored` (no denominator / unstable lane /
  unmeasured) → `score=None`: excluded from ranking, never back-filled with 0.
- Unmeasurable files (lambda / inner-class / var-def shapes, property
  accessors, signal-only and pure-data files) route to measurement-gap lanes,
  disclosed as such, with no fabricated scores. Every negative row carries a
  non-empty `gap_lane` and `reason`; the fallback also keeps both non-empty.
- **No eligible files in measurement mode (SEE-1667 D-002)**: when
  `eligible_files == 0` and `negative_files > 0` without `--skip-measure`, the
  command returns `ok=false` / exit `1` with `summary.reason="no_eligible_files"`,
  `summary.error`, `eligible_files`, and `negative_files`; the shadow report is
  still written and stderr repeats the reason. `--skip-measure` keeps its
  static-only disclosure and exit code.
- Illegal coverage (out of range / NaN) → explicit error, no fabricated score.
- An explicit coverage `--tests` glob that selects zero scripts fails with
  `empty selection face` and exit `1`; it never emits an authoritative-looking
  `0.0%`. A glob that matches scripts whose covered-line set is empty remains
  a genuine zero-coverage result.
- **Target outside the map universe (SEE-1667 B-BUG-013)**: in measurement
  mode the precheck runs after the map is ready and before every lane and
  warm-up. Any outside target fails the whole command before GUT with
  `ok=false` / exit `1`, `summary.reason="target_not_in_map_universe"`,
  `summary.error`, `reason_detail`, `suggested_action`, and
  `targets_outside_universe`; `targets_non_production` is present when scope
  classifies an outside target as non-production. stderr repeats the same
  reason. With several targets, all outside files are listed even when only
  some are outside. Production targets get rebuild guidance
  (`gqt measure map-update`); if every outside target is non-production, the
  guidance says to pass production `.gd` targets instead, because rebuilding
  cannot include them. No shadow report is written. `--skip-measure` and
  `GQT_ATTRIBUTION_MAP_MODE=off` bypass this precheck; `--skip-measure` keeps
  its static behavior.
- A non-`.gd` or malformed GDScript coverage target and an unparseable risk
  `--performance-file` return `ok=false` with exit `1`. The flat JSON envelope
  keeps `failures[]` present and names `error` / `reason` / `reason_detail` /
  `suggested_action` in `summary`; no Python traceback leaks to stdout or
  stderr.
- A map whose top level is not a JSON object (for example a JSON array) is
  rejected by `truth_select.load_map` as a named load failure, never a bare
  `AttributeError`. risk / coverage then follow the existing unreadable-map
  path: a named atomic rebuild, with stderr disclosure and exit `0` only when
  that rebuild succeeds. mutation with renewal off returns the named failure
  envelope with exit `1`. Every form keeps stdout to one JSON with no
  traceback; valid maps and snapshots are unaffected.
- A risk `--performance-file` that is valid JSON but not usable input takes
  the uniform brief envelope instead: `summary.error` equals
  `failures[0].reason` and `summary` carries nothing else. This covers a
  document that is not a JSON object, the retired key `acceptance_cost`, and
  a consumed field of the wrong shape (rules under Boundaries and input
  faces). Both performance-file envelopes are decided after the file is read
  and before the map warm-up and any measurement lane, with or without
  `--skip-measure`; nothing is written to `--report`.

## Boundaries and input faces

- **CRAP inputs are not standalone quality verdicts**:
  - `gqt measure coverage <file>` supplies the line-coverage facts behind `c`,
    with sentinel semantics preserved — `probes_fired: 0` (probes never fired)
    and `vacuous` (zero executable lines) are **not** "true 0% coverage"; treat
    them as run_error / vacuous, not as a coverage conclusion. `elif`
    condition lines belong to the coverage and attribution surface: executing
    the branch body records the condition as covered (the true path), while a
    false-path evaluation alone does not count it. `else` header lines remain
    excluded because they have no condition-evaluation semantics.
  - `gqt measure complexity <paths>` supplies function-level `cc` (its
    `--warn`/`--max` flags are that command's own threshold surface); for CRAP,
    consume the measured `cc` directly instead of setting a separate verdict.
    It scans `.gd` and `.py`; below a directory root, hidden directories
    (including `.venv`, `.git`, `.godot`, `.qa-cache`) and `node_modules` are
    pruned. An explicitly supplied path inside a hidden directory is still
    scanned, and dot-prefixed files are not filtered out.
- Results from 2–3 files must not be extrapolated into whole-repo conclusions;
  CRAP ranks candidates, and the final refactor decision stays with a human.
- `measure risk --performance-file` takes the `performance` block from a prior
  **`measure risk`** report. Its optional `complexity` / `coverage` /
  `gherkin_cost` fields feed the shadow report.
  Everything consumed is validated up front, and any JSON value gets a named
  result:
  - `complexity`, when present, must be an object; `coverage`, when present,
    an array of objects; `gherkin_cost`, when present and not `null`, an
    object. `null` is a shape mismatch for the first two (the risk report's
    own `performance` block always writes an object and an array there) and
    is rejected.
  - `baseline_median_s` / `head_median_s` inside `complexity` and inside each
    `coverage` row must be numbers when present and not `null`; a boolean is
    not a number here.
  - Missing keys and `null` numeric leaves are consumed as before (numeric
    leaves as `0.0`, `gherkin_cost: null` as absent); a legal block leaves the
    success output unchanged.
  - The retired `acceptance_cost` key is a named failure — exact messages are
    in `docs/contract.md` §13.8 — never dropped silently.

## Command reference (aligned with v0.4.4 `--help`)

### measure risk

`gqt measure risk <files...> [--project-root <root>] [--core-tests D] [--full-tests D] [--report shadow-report.json] [--performance-file F] [--skip-measure] [--godot-bin <path>]`

| Argument | Default | Meaning |
|---|---|---|
| `<files...>` (positional) | required | Candidate `.gd` files (eligible ones are measured; lambda / inner-class / var-def / property-accessor / signal-only / pure-data files route to measurement-gap lanes with a non-empty `gap_lane` and `reason`) |
| `--project-root <root>` | discover from candidate files/CWD | Target Godot project root; explicit value wins and invalid values fail loud |
| `--core-tests <dir>` | `res://tests/unit/` | GUT dir for the core recipe |
| `--full-tests <dir>` | `res://tests/` (via `.gutconfig` dirs) | GUT dir for the full recipe |
| `--report <path>` | `./shadow-report.json` | Shadow JSON output path |
| `--performance-file <path>` | omitted | Optional JSON carrying the `performance` block of a prior **`measure risk`** report (complexity/coverage medians); Gherkin timing uses `gherkin_cost`, while retired `acceptance_cost` is rejected rather than silently dropped. Validated before any measurement lane — see Failure semantics |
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
