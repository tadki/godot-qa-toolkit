# CRAP — failure semantics and input faces

## When to use

Read this when a `measure risk` run failed, a file was not scored, or you
need the input faces of `--performance-file`, coverage and complexity.

## Prerequisites

Same as the main volume: [crap.md](crap.md) "Prerequisites".

## Typical examples

```bash
# CRAP-Line shadow over a few candidate files (no whole-repo extrapolation)
gqt measure risk src/systems/example.gd --project-root . --report shadow-report.json

# Static dry run: complexity side only, no GUT rounds
gqt measure risk src/systems/example.gd --project-root . --skip-measure --report shadow-report.json
```

## Output & exit codes

`score_status` and the report keys are listed in
[crap.md](crap.md) "Output & exit codes".

## Failure semantics

- `score_status` other than `scored` (no denominator / unmeasured / the
  score lane produced no union) → `score=None`: excluded from ranking,
  never back-filled with 0.
- Union validity follows `measure run`: when either arm is invalid or
  missing (a disabled placeholder arm), the score lane names
  `union_invalid: arm_invalid:<arm>:<reason>` in its own `summary.error`
  and the file is not scored. Projection refusals (`projection_failed: …`,
  e.g. `attribution map file binding stale (target changed since
  measurement)`) and an unreadable map (`attribution map unavailable`)
  abort that file's scoring the same way. **The named reasons surface in the
  report**: `unknown.reasons[]` entries carry the lane-level reason verbatim in
  a `detail` key (e.g. `projection_failed: attribution map file binding stale
  (target changed since measurement)`; absent when the lane produced no named
  error), while records still show `score_status="run_error"` with `covered` /
  `total` / `coverage` / `score` all `null`. In that file's
  `coverage_diagnostic` row the GUT-arm / Gherkin-arm / union groups read 0
  and `union_wall_s` is `null` — "not computed", not zero coverage.
- Unmeasurable files (lambda / inner-class shapes, renamed function/class
  declaration names (`sanitized_ir_projection` — narrowed by SEE-1769
  §SPEC-003: local-variable renames like `var from = …` stay eligible),
  property accessors, signal-only and pure-data files) route to
  measurement-gap lanes, disclosed as such, with no fabricated scores. Every
  negative row carries a non-empty `gap_lane` and `reason`; the fallback also
  keeps both non-empty.
- **No eligible files in measurement mode**: when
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
- **Target outside the map universe**: in measurement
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
  `AttributeError`. risk / coverage then follow the unreadable-map
  path: a named atomic rebuild, with stderr disclosure and exit `0` only when
  that rebuild succeeds. mutation with renewal off returns the named failure
  envelope with exit `1`. Every form keeps stdout to one JSON with no
  traceback; valid maps and snapshots are unaffected.
- A risk `--performance-file` that is valid JSON but not usable input takes
  the uniform brief envelope instead: `summary.error` equals
  `failures[0].reason` and `summary` carries nothing else. This covers a
  document that is not a JSON object, the key `acceptance_cost`, and
  a consumed field of the wrong shape (rules under Boundaries and input
  faces). Both performance-file envelopes are decided after the file is read
  and before the map warm-up and any measurement lane, with or without
  `--skip-measure`; nothing is written to `--report`.

## Boundaries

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
- `measure risk` measures dynamically from a **single map load**: the
  attribution map is read once per command and its map-level fingerprints
  (content / execution evidence / test face) are computed once, however many
  targets you pass — only the target-file sha and its instrumentable-line
  face are checked per file. Each
  eligible file costs exactly two map queries: the unit face (diagnostic
  only) and the score lane; there is no same-recipe re-run. The score is the
  same two-arm union as `measure run`: the GUT arm and Gherkin arm line
  facts (each intersected with the instrumentable lines) are unioned by
  `coverage/union.py::union_file`. A non-default `--full-tests` filters the
  GUT arm to that directory instead of falling back to the whole arm; the
  Gherkin arm has no GUT-directory dimension and always joins whole.
  Projection pre-checks stay on (schema / arm validity / target sha / recipe
  pristine / toolchain / test face / probe face) — they refuse a stored map
  that no longer matches the current code. `measure run` does not need them:
  it measures both arms itself, and its checks guard the two arms not being
  the same measurement; the two do not substitute for each other.
  `measure risk` writes no coverage-cache entries under
  `.qa-cache/gqt-coverage` (`mutation`'s prefilter still writes its entries
  with a full identity pack and `measure coverage` keeps its own write path),
  so the prefilter's cache entries stay untouched. Renewing a missing
  or stale map during preparation is where the GUT cost sits; the per-file
  queries after a fresh map exists start no engine.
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
  - Missing keys and `null` numeric leaves are accepted (numeric
    leaves as `0.0`, `gherkin_cost: null` as absent); a legal block leaves the
    success output unchanged.
  - An `acceptance_cost` key is a named failure — exact messages are in
    [measure-risk.md](../contracts/measure-risk.md) — never dropped silently.

## Command reference

See [crap.md](crap.md) "Command reference".
