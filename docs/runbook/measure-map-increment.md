# measure map-update — incremental renewal

## When to use

Read this to know what an incremental renewal reruns and what it inherits:
the Gherkin increment leg, feature-change handling, uninstrumented
comparisons, the map's read-only status factors, and the rerun-surface caps.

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

- A Gherkin increment leg's execution account carries `rc`, `shard`,
  `executed_scripts`, `failing_tests`, `failing_scenarios`, `out` and `error`.
  When the leg ran and has red scenarios, verdicts are written back per identity
  from `failing_tests`, which lives in the same namespace as the identity's
  second segment (compiled test names): a scenario that ran and failed stays
  red, one that passed goes green, new feature identities are added to the
  table, and the baseline classification is carried over. `failing_scenarios`
  holds scenario names and is execution-account disclosure only — it is never
  compared against identities. When no failing name can be attributed
  (`failing_tests` absent or empty), every identity of that feature key is
  written red. A leg that itself fails (preflight / compile / adapter /
  `SuiteError` family) is a different shape: the feature arm becomes
  `state=invalid` with a named reason (nine-key `arms_state.gherkin`), its edges
  and `gherkin://` verdict rows stay out of the artifact, the GUT arm is
  inherited untouched, the map returns to fresh, and the ledger still records
  the planned rerun / dropped keys (`gherkin_leg_executions` is empty).
  `map-update` reports that invalid arm as a failure (see
  [measure-map.md](measure-map.md) "Output & exit codes"). On the ledger
  path a failed leg fails `refresh` by name instead: valid GUT records are
  written, the Gherkin pointers and arm state stay untouched (see
  [measure-map-failures.md](measure-map-failures.md)).
- Feature changes: editing or adding a feature reruns just
  that feature (`feature_sha256: changed=[…]` / `new=[…]`, `would_refresh` is
  `increment`); deleting one only purges its scenario identities and edges with
  no engine process (`removed=[…]`, also an increment). A feature-side full
  rebuild never rebuilds the GUT arm: rerun surface above the 0.05 ratio cap
  (`gherkin_arm_full: gherkin_rerun_surface_too_large_fallback`), a missing
  `feature_sha256` key, a feature-scope view defect, or a non-inheritable
  feature arm with a non-empty rerun surface
  (`gherkin_arm_full: gherkin_arm_not_inheritable_full`). All of these predict
  `would_refresh` = `full` with zero GUT processes. Only GUT-side or recipe-level
  factors rebuild both arms (toolchain drift is included directly), and the
  periodic calibration stays two-armed. Note that the cap is relative: on small
  projects (fewer than 20 known features) any single-feature change already
  exceeds 5% and takes the arm-level full rebuild.
- Uninstrumented comparisons: after an increment leg observes a red scenario or
  a newly red GUT test, the affected feature keys (resp. GUT scripts) run once
  more **without** instrumentation. A green comparison marks those rows
  `suspected_intolerant` instead of a real regression and contributes rows to
  the top-level `suspected_intolerance_draft`; a red comparison keeps the
  baseline classification (`new` when the baseline was green); no comparison
  evidence keeps the row red and discloses `no_evidence`. GUT comparisons only
  cover `res://` scripts in this round's GUT rerun surface, and a comparison
  counts as green only if that script actually executed (`executed`) — a
  zero-execution `rc=0` keeps the row red and is disclosed as
  `no_execution_evidence`. Ledger shape: `gherkin_uninstrumented =
  {green, red, no_evidence, executions[{key, rc, pairs, error}]}`,
  `gut_uninstrumented = {<script>: {rc, failing, executed, error},
  suspected, no_execution_evidence}`. Draft rows use the canonical
  `gherkin://feature/<key>` script identity on the increment leg (full-map
  builds use the raw generated path or an empty script, and one red scenario
  can yield two rows there) — do not expect both paths to be row-identical.
  Comparison suites are created with an ownership marker and removed on both
  success and failure paths (zero `.gqt-run-*` residue), and each key's XDG
  scratch directory is deleted through the shared forced-removal ladder.

The increment ledger's `mode`, `reason` and `changed_files` keys are described
in [measure-map.md](measure-map.md) "Output & exit codes".

## Failure semantics

See [measure-map-failures.md](measure-map-failures.md).

## Boundaries

- The map's status is a read-only probe inside the tool (zero renewal, zero
  GUT, zero import, zero writes), not a CLI command. It returns `present`,
  `fresh`, `factors`, `would_refresh`, `scope`, `reason`, and `last_cost`
  (plus `view` when fresh, and `error` / `missing` when the map is absent),
  and `would_refresh` always equals what the refresh then does (`create` /
  `increment` / `full` / `error`). Every stale factor is named by prefix —
  `schema:`, `arms:`, `recipe:`, `tests_face:`, `content:`, `test_verdicts:`,
  `feature_sha256:`, `feature_sha256_missing:`, `report_recipe_hash:`,
  `view:`, `increment_not_eligible:` — plus the GUT-side fallback codes
  (`fallback: new_prod_file_fallback`, `calibration_due_fallback`,
  `rerun_surface_too_large_fallback`, `hash_mismatch_fallback`) and the
  arm-level flag `gherkin_arm_full: <code>` (which means only the feature arm
  is rebuilt and the GUT arm never spawns a process). `reason` is taken from
  the same plan object rather than parsed out of the factor strings. Users
  meet these through `mutation --dry-run`: the
  `attribution_map_missing_or_stale` plan problem carries them as
  `evidence.reason`, with `evidence.would_refresh` and `evidence.last_cost`.
- With a ledger present, `status` additionally returns `mismatches` (structured
  record-mismatch entries — stale, missing and scope-diff — not truncated) and `stale_records`
  (`{identity, lane, key, reasons}`), appends `ledger_record:...` strings to
  `factors`, and reports `reason="ledger_records_stale"` when only ledger records
  are stale (`would_refresh` is `"increment"` in that case; without a ledger the
  keys and behavior above are unchanged). On write-back, incremental renewal
  updates only identities that actually ran plus zero-hit clearing and explicit
  drops, and inherits un-rerun records from the pre-renewal snapshot digests
  rather than current disk hashes; full-arm write-backs prune vanished
  identities (a GUT-only `gut_fallback` leaves Gherkin pointers untouched).
  Python `select_tests` consumes this to return `scripts`, `expired_unfilled`
  and `sources`.
- `GQT_ATTRIBUTION_MAP_MODE=off` is the diagnostic switch that suppresses
  automatic map renewal: an existing fresh map is still consumed, but a
  missing map is a named error (`no_attribution_map`, or
  `prepare renewal produced no map at the default path` from
  `measure map-update`) instead of being built.
- The `/7` attribution map stores `test_to_lines`, `script_to_lines`,
  `line_to_tests`, and the instrumentable line surface. File/function views are
  derived from those lines plus the source registry, not independently measured.
- Mutation projects the scripts in its actual `tests_glob` into a
  `see1420-coverage/2` entry from the same `/7` facts. A persisted projection —
  bound to the current map's content and execution evidence —
  or a fresh map can serve the prefilter without another instrumentation pass;
  binding drift invalidates the projection and is disclosed.
- Schema upgrades are fail-loud: an old-schema or otherwise unusable map is
  judged not fresh and rebuilt by the next preparation. An **unreadable** map
  (bad JSON, an old schema, a parse failure) is rebuilt atomically as
  `create`, with no `.bad-*` backup left behind; if the rebuild itself fails,
  the command fails by name and the old file's bytes stay untouched.
- The internal `DEFAULT_RERUN_FULL_FACE_RATIO` is `0.05`: if the candidate
  rerun scripts exceed 5% of the baseline script face, the refresh falls back
  to a full rebuild, reported as `reason: rerun_surface_too_large_fallback`.
  This was calibrated on a warm KOL copy (824 files / 285
  scripts): incremental cost was approximately `16.16s + 8.878s × rerun
  scripts`, full-face cost was `223–227s`, and the crossover was about 23.6
  scripts (8.3%). The 5% cap estimates about 140.5s at the boundary, below the
  225.25s full-face midpoint and with noise-band headroom.
- The Gherkin leg has its own `0.05` cap: too many features to rerun rebuilds
  **only the feature arm** (`gherkin_arm_full:
  gherkin_rerun_surface_too_large_fallback`, GUT arm untouched), and a two-armed
  full calibration rebuild is due once `increments_since_full` reaches 5
  (`calibration_due_fallback`).

## Command reference

See [measure-map.md](measure-map.md) "Command reference".
