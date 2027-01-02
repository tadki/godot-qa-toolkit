# measure map-update — refresh the attribution map

## When to use

Run `gqt measure map-update` to refresh the project's single test-attribution
map (`test-attribution/7`), the line-primary fact store behind mutation
verdicts, selection and the Coverage Store projection. `measure map-update`
creates, increments, or fully rebuilds it, or reports that it is already
fresh. Read this to interpret `summary.mode`, `summary.reason` and the
increment ledger.

## Prerequisites

Same as the overview: [measure.md](measure.md) "Prerequisites". `map-update`
needs GUT plus a resolvable Godot binary.

## Typical examples

```bash
# Refresh the project's unique attribution map. No map paths are passed:
# the map lives at .qa-cache/attribution-map.json and the tool decides whether
# to create, increment, or fully rebuild it (or reports it already fresh).
gqt measure map-update --project-root .

# Force serial renewal for both map-building arms.
gqt measure map-update --project-root . --shard-width 1 --gherkin-shards 1

# Apply the same serial settings to mutation's automatic prepare renewal.
GQT_MAP_SHARD_WIDTH=1 GQT_MAP_GHERKIN_SHARDS=1 \
  gqt mutation <file> --project-root .
```

## Output & exit codes

- `gut_diagnostics`: error-level diagnostics from the map build/renewal legs ride the command's `summary.gut_diagnostics[]` (`{source, level, text, script?}`); the key is absent when empty, and an `already_fresh` response does not add it (see [measure.md](measure.md)).
- map-update: on success (`ok=true`, exit `0`) `summary.mode` is what the map's
  status predicted before the refresh — `create` / `increment` / `full` /
  `fresh` — with `map_path`, `already_fresh` and `fresh` alongside. `reason`
  appears only when this call involved a rebuild, and never on a `fresh`
  response: for a two-arm rebuild it is the structural or recipe-level factor
  text (e.g. `recipe: … recipe_hash_pristine stale vs current tree — rebuild
  the map`, or `report_recipe_hash: stored … != computed …` for toolchain
  drift) or the GUT-side fallback code recorded in the map ledger's
  `increment.reason` (`hash_mismatch_fallback`, `new_prod_file_fallback`,
  `calibration_due_fallback`, `rerun_surface_too_large_fallback`); when only
  the feature arm is rebuilt it is `gherkin_arm_full: <code>` (a missing
  feature fingerprint reports the `feature_sha256_missing: …` factor text).
  If this refresh produced a map whose feature arm is `invalid`
  (`arms_state.gherkin.state == invalid`), the command instead reports
  `ok=false` with exit `1` **while still installing the map**: `summary` adds
  `map_updated=true`, `invalid_arm="gherkin"`,
  `invalid_step=<arms_state.gherkin.invalid_reason>`, and `detail` (the map was
  updated and the GUT arm's results were kept). This is a fail-loud signal,
  not a crash (a failed feature leg and a project-owned validator check both
  land here): the map is fresh again, and the next feature-surface change that
  needs a rebuild restores the arm to `valid`. An `already_fresh` response is still a success even when the map already
  carries an invalid feature arm.
  Other failures return `ok=false` with `summary.mode` plus `summary.error`
  (exit `1`) and leave the old map's bytes untouched — that includes the
  `error` mode predicted for unclassifiable changes.
- A call that actually renewed the map (any mode but `fresh`) also carries
  `summary.renewal_budget_s` and `summary.renewal_budget_source`
  (`parameter renew_budget_s=<s>`, `explicit env GQT_MAP_RENEW_BUDGET_S=<s>`,
  or `derived: max(60, 4×timeout_s=<s>)`); an `already_fresh` response carries
  neither key. The renewal budget covers the preflight, every
  execution leg's clamped timeout, and the CPU/IO instrumentation-preparation
  stage: before preparing each target file, the stage checks the remaining
  budget and, once exhausted, returns `ok=false` / exit `1` without starting
  another file. A completed renewal is never turned into a failure.
- Successful responses disclose `shard_width`, `shard_width_source`,
  `gherkin_shards`, `gherkin_shards_source`, `global_godot_slots`, and
  `global_godot_slots_source`, including when `already_fresh=true`. The CLI
  flag beats its `GQT_MAP_*` environment variable, which beats the default;
  `1` means sequential. Shard width is the requested per-arm fan-out: the
  performance budget clamps the effective width to what the machine can grant
  ([perf-budget.md](perf-budget.md)), while
  `GQT_GLOBAL_GODOT_SLOTS` remains the independent cross-process engine cap;
  the smaller side limits actual parallelism. See the
  [measure-map contract](../contracts/measure-map.md) for source strings and
  invalid-value handling.
- Three bounded-wait failures leave the old map's bytes untouched and return
  `ok=false` / exit `1`: the map lock was not obtained within its wait cap
  (`map lock wait exceeded <s>s on <lock file> — another renewal holds the
  lock …`); the renewal budget was already spent at entry (`renewal budget
  exceeded after stage 'preflight': budget=<s>s (source: …) — refusing to
  continue; old map bytes unchanged`); or instrumentation preparation exhausted
  it (`renewal budget exceeded during stage 'instrument prepare' (boundary:
  before next target file): budget=<s>s (source: …) — refusing to start the
  next target file's preparation; old map bytes unchanged`). Caps and overrides:
  [README.md](README.md) "Wait caps and `gate_wait_timeout`".
- The refreshed artifact is `test-attribution/7`. Its `test_verdicts` table
  holds one entry per test identity — green entries are `{"verdict": "green"}`,
  red entries are `{"verdict": "red", "classification":
  "pre_existing" | "suspected_intolerant" | "new", "script": …}` — and
  `identity_collisions` discloses, per `basename_key`, how a red key that
  arrived under a bare script basename or without a script was handled:
  `same_basename_resolved_by_path` (one of the `candidates` matched the full
  script path and became `resolved`), `same_basename_no_path_match` (no path
  match — every candidate is written red), or
  `empty_script_red_key_disclosed_not_emitted` (a bare test-name echo with an
  empty script is disclosed only and never enters the table). Test identities
  are full `res://` script paths
  (`res://tests/unit/affix/test_affix_factory.gd::test_q3…`), never bare
  basenames; Gherkin identities read
  `gherkin://feature/<feature key>::<compiled test name>`, where the second
  segment is the compiled test name (`_ident(scenario, index)` plus the
  zero-padded case ordinal) — not the scenario name.
- After a create, increment, or full refresh the map is current and usable, so
  `measure map-update`, `measure coverage`, `measure risk`, and `mutation`
  consume it directly. An increment ledger (`increment`) records `mode`,
  `reason`, `base_recipe_hash`, `changed_files` (all fifteen change classes,
  listed below), `rerun_scripts` / `dropped_scripts` / `rerun_sources`,
  `gherkin_rerun_features` / `gherkin_dropped_features`,
  `increments_since_full`, `calibration_policy`, `event_counts_stale`
  (the hit-event counters were not re-measured), `arm_exec_s`,
  `gherkin_leg_exec_s`, `rerun_executions`, `gherkin_leg_executions`,
  `rerun_execution_errors`, and — when an uninstrumented comparison ran —
  `gherkin_uninstrumented` / `gut_uninstrumented`. A normal increment has
  `mode="incremental"` with `reason=null` and bumps `increments_since_full` by
  one; an arm-level feature rebuild writes its own code into both
  (`gherkin_face_missing_fingerprint_full` /
  `gherkin_rerun_surface_too_large_fallback` /
  `gherkin_arm_not_inheritable_full`) and still bumps the counter by one; a
  GUT-side full-face fallback writes `mode="full"` and puts the fallback code
  only in `reason` (`hash_mismatch_fallback` / `new_prod_file_fallback` /
  `calibration_due_fallback` / `rerun_surface_too_large_fallback`), resetting
  the counter to zero (its ledger then carries only `mode` /
  `base_recipe_hash` / `changed_files` / `increments_since_full` / `reason`).
  `mode` therefore takes `incremental`, `full`, or one of the three
  arm-level codes. The `increment` event
  that `gqt mutation` reports in `summary.attribution.events[]` follows the
  same contract: `mode` is the pipeline's return value and `reason` is
  present only when the pipeline produced one (a GUT-side fallback gives
  `mode="full"` plus its code); a normal increment has no `reason` key.
- The fifteen `changed_files` classes are `test_changed` / `test_new` /
  `test_removed` / `test_face_changed` / `prod_changed` / `prod_new` /
  `prod_removed` / `content_changed` / `content_new` / `content_removed` /
  `feature_changed` / `feature_new` / `feature_removed` / `untracked_removed` /
  `unknown`. Membership of the test lane is "scripts GUT actually executes"
  (gutconfig `dirs` × `prefix`; without a gutconfig the zero-config default is
  `tests/**/test_*.gd`). Helper, mock, probe, and CI scripts under `tests/`
  that GUT does not execute only refresh their `tests_face` binding on modify /
  add (`test_face_changed`, no rerun), and are purged by full path on delete
  (`test_removed`, no rerun). `prod_removed` also covers deleting a production
  `.gd` that has no baseline edges but is registered in `file_sha256`;
  deleting a path neither arm knows is the zero side-effect lane
  `untracked_removed` (nothing is rerun, removed, or reported), and truly
  unclassifiable changes abort by name instead of falling back.

Field-level definitions: [measure-map contract](../contracts/measure-map.md).

## Ledger records and read queries

With `.qa-cache/ledger-v1/heads.json` present, records in the ledger are the attribution fact source: freshness is decided per record by `ledger_gate.records_state` (stale records, missing records and the build-scope diff are the only criteria) and `attribution-map.json` is exported from them only when every record is fresh. `increment.mode` and `increment.reason` enums are unchanged. If only ledger records are stale, a successful renewal reports `summary.mode="increment"` with `summary.reason="ledger_records_stale"`. A renewal that still leaves records stale fails by name — there is no full-rebuild fallback (see "Failure semantics"). Python `refresh()` returns an `executor` block (`channel` is `scope_diff`, `full_measurement` or `incremental`) and, when the build scope changed, a `scope_diff` block (`removed` / `added` / `recheck`); neither block is added to CLI `summary`. Key tables: [ledger-interface contract](../contracts/ledger-interface.md).

Python consumers also get `map_contract.line_to_features(root, rel, line)` (returns tests and features plus separate fixture `script_windows`, marking stale hits in `expired_*` and `gherkin_stale` without dropping data; `MapView.line_to_features` delegates to it) and `map_contract.select_tests(root, changed_files)` (returns `scripts`, `expired_unfilled`, and `sources` from `record` / `declared` / `static`). `view(root)` still raises `MapContractError` when stale, with `.mismatches` and `.stale_records` attached. `status(root)` adds `mismatches` and `stale_records` keys when a ledger exists and omits them without one. **B08-3a update (supersedes the preceding paragraph's legacy-ladder notes)**: `status` now delegates solely to `ledger_entry.freshness_state` and always returns `mismatches`/`stale_records` (plus `missing`/`targets`, with `reason` from `plan_brief`); `map_contract.refresh` delegates to `ledger_entry.refresh_ledger` native cycle and no longer exports `attribution-map.json` or runs the legacy `ledger_renew` ladder (`executor`/`scope_diff` blocks belong to that retired ladder); `MapView` carries no `doc` field and `map-update` reads Gherkin arm state from `ledger_entry.execution_evidence`.

## Failure semantics

Interrupted instrumentation, renewal failure shapes and the bounded waits are
listed in [measure-map-failures.md](measure-map-failures.md).

## Boundaries

- One map per project, at `.qa-cache/attribution-map.json`. Its location is
  decided by code: no flag or environment variable points the tool at another
  file, and `map-update` takes no map path and no change list — such
  arguments are argparse usage errors (exit `2`, no stdout JSON). `mutation`,
  `measure coverage`, `measure risk`, and `measure map-update` renew the map
  during preparation and only read it while running.

What an incremental renewal reruns, the map's status factors and the rerun
surface caps are described in
[measure-map-increment.md](measure-map-increment.md).

## Command reference

### measure map-update

`gqt measure map-update [--project-root <root>] [--timeout 600] [--renew-budget N] [--shard-width N] [--gherkin-shards N] [--godot-bin <path>]`

| Argument | Default | Meaning |
|---|---|---|
| `--project-root <root>` | discover from CWD | Target Godot project root; explicit value wins |
| `--timeout <s>` | 600 | Per-leg GUT timeout in seconds; also derives the total renewal budget when `--renew-budget` and `GQT_MAP_RENEW_BUDGET_S` are absent |
| `--renew-budget <s>` | derived: `max(60, 4×--timeout)` | Total renewal wall-clock budget in seconds. It is checked at preflight and before each target file's instrumentation preparation, and each execution leg's timeout is clamped to the remaining budget. Exhaustion returns a named `ok=false` / exit `1` without changing the old map's bytes; a completed renewal is not turned into a failure. This flag wins over `GQT_MAP_RENEW_BUDGET_S`; either beats the derived value |
| `--shard-width <n>` | `GQT_MAP_SHARD_WIDTH`, then 6 | GUT-arm map-renewal shard count; `1` = sequential. Flag > env > default. Invalid CLI values fail by name; invalid env values fall back to 6 with the fallback disclosed in `shard_width_source` |
| `--gherkin-shards <n>` | `GQT_MAP_GHERKIN_SHARDS`, then 4 | Gherkin-arm map-renewal shard count; `1` = sequential. Flag > env > default. Invalid CLI values fail by name; invalid env values fall back to 4 with the fallback disclosed in `gherkin_shards_source` |
| `--godot-bin <path>` | omitted | Godot binary for the toolchain probe |

A thin adapter over the map contract's refresh: one call creates, increments,
or fully rebuilds the project's unique map, or reports it already fresh. No
map paths are taken and no change list is supplied — the refresh derives the
invalidation surface from the map's own bindings (recipe and toolchain hash,
test face, production and feature content). The `summary` keys and the
increment ledger are described under [Output & exit codes](#output--exit-codes).
