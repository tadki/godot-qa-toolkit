# mutation — output and disclosures

## When to use

Read this to parse a `gqt mutation` report: the envelope shapes, the core
`summary` keys, and the disclosure keys that appear only when their condition
is met.

## Prerequisites

Same as the main volume: [mutation.md](mutation.md) "Prerequisites".

## Typical examples

```bash
# Default: line-level truth-map selection + differential resume +
# coverage prefilter (all automatic)
gqt mutation src/save/save_manager.gd --project-root . --budget 50
# Dry-run: the static plan, the site estimate and the static ETA, zero GUT
gqt mutation src/save/save_manager.gd --project-root . --dry-run
```

## Output & exit codes

- `tool` is always `mutation`.
  `ok = survived==0 ∧ timeout==0 ∧ run_errors==0 ∧ suspect==0`;
  `invalid_mutant` and `uncovered` never enter the ok gate; non-termination
  kills count as kills.
- Core `summary` keys: `{file, mutants, killed, survived, timeout, run_errors,
  kill_rate, budget, jobs, suspect, invalid_mutants, adaptive_timeout_s}`.
- Diff / prefilter / selection keys: `retry_total`, `executed`,
  `untouched_ranges`, `diff_skipped`, `total_sites`, `attention`,
  `coverage_prefilter`, `lines_selection`, `selection_mode`, `selection_groups`,
  `jobs_limit_reason`, `test_selection`, `attribution`, `site_fold`,
  `chunk_slices`, `site_decisions`, `registration_stubs`,
  `reused_nontermination_killed`, `zero_ref_short_circuit`,
  `short_circuit_reason`.
  `load_time` (`{count, sites}`) appears when sites sit on non-instrumentable
  module-scope or declaration lines with no mapped tests: they are listed in
  `site_decisions` as `load_time`, are not executed and do not count as `uncovered`.
- Disclosure keys (each appears only when its condition is met —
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
  - `operator_type_filter`: how many candidates the equivalence ledger pruned,
    per system entry id — `EQ_AOR_STRING_CONCAT`, `EQ_AOR_FORMAT_PERCENT`,
    `EQ_ROR_NULL_ORDER`, `EQ_ROR_STRINGNAME_ORDER`, `EQ_ROR_OBJECT_ORDER`,
    `EQ_ARITH_ZERO_ADD`, `EQ_ARITH_ZERO_SUB`, `EQ_ARMSWAP_SYMMETRIC`,
    `EQ_EMPTY_STRING_ORDER`. An entry with
    no hit leaves its key out; the sum equals the pruned candidates. Dry-run
    and real run disclose the same key, on serial, parallel-parent and caliper
    paths alike.
  - `test_selection.explicit_tests_narrower` and `requested_jobs` /
    `jobs_limit_reason`: see [mutation-selection.md](mutation-selection.md).
- Scheduling and fold keys: `jobs` is the effective concurrency —
  `min(requested jobs, chunk count)` for a file, `min(requested jobs, total
  chunks)` on the multi-file envelope — while `chunk_slices` is the file's
  total slice count after cold-channel in-group splitting or parallel
  `--lines` retry-site splitting. Parallel `--lines` reports `requested_jobs`
  whenever `--jobs > 1` is explicit, adds `jobs_limit_reason` only for `jobs_cap` / `memory_budget` / `load_budget` or
  `mutation_sites`, and lists reused ids in `diff_skipped`; a caliper that
  remains serial uses `caliper_serial`. `site_fold` carries `folded_lines` and
  `unattributable_lines` for continuation-line folding on the default line
  orchestration path; caliper runs put the fold mapping under
  `test_selection.folded_lines` instead.
- Differential-reuse certificate keys: `resumed` is the
  number of reused entries; `killed_by_certificates` is a list of
  `{id, killed_by}` and includes certificates brought back by reused killed
  entries, on serial and worker-injection paths alike. Whenever reuse is
  evaluated (a v2 manifest is diffed on the default, serial, or parallel
  `--lines` path, or `--mutate-all` is used), `resumed`, `diff_skipped` and
  `killed_by_certificates` are always present — zero reuse shows `resumed: 0` with an empty list, so a
  `--mutate-all` run reports `executed == retry_total` with
  `diff_skipped == []`. When every site of a file ends up reused plus
  uncovered, the terminal record keeps those keys and its `note` reads
  `N covered site(s) diff-skipped (reused); M uncovered site(s) not executed
  (line-level selection)`. When killed records in
  this run (including reused ones) lack a certificate, the count is disclosed
  as `killed_cert_omitted`; the key is absent when it is zero. Reused killed
  records still do not re-enter `failures`. A missing certificate makes the
  next run conservatively rerun that entry (`cert_missing`).
- Non-termination keys: a site killed by two non-transient hangs sets `nontermination_killed` (count), `nontermination_sites` (sorted stable ids) and `nontermination_reason` (named reason); all three are absent when no such kill occurred. `hang_events` carries this run's hang-registry rows; `diff_skipped_reasons` maps a reused non-termination site id to `reused:nontermination_killed`, is emitted on serial paths only and is absent when empty; `reused_nontermination_killed` lists those ids on every path and is absent when empty. `host_wait {ms, source, samples}` reports the last resolution's wait-limit source (`explicit` / `env` / `derived` / `default`) and sample count; the source face follows the request face.
- Kill-bail keys: `kill_bail`, `kill_bail_face`, `kill_bail_disabled_by`, `kill_bail_scripts` — always present on the normal path; killed details carry `kill_bail_info` (scripts_run / scripts_total / new_failure). Early bail is internal behaviour of the existing schemes: no `exec_scheme` token is added and the cache identity is unchanged.
- Baseline-skip keys: `baseline_skip {applied, face, requested}`
  on the normal path when the baseline is dirty; `face` is the effective
  execution face. A worker-to-cold downgrade also discloses `planned_face`,
  `degraded`, and `degrade_reason`; `applied=true` only when that effective
  face actually skipped red tests. Mutant details carry
  `skip_red {marked, requested, names}`. Suspect is suppressed on skip-enabled
  batches (empty diff = genuine survive). A dirty baseline whose red tests
  were not physically skipped aborts the run instead of reporting verdicts:
  `ok=false`, `summary.run_error=true`, `baseline_dirty`, `baseline_failures`,
  `baseline_failure_names`, `error`, `suggested_action`, and `failures[0].reason`
  starting with `run aborted: baseline red tests were not physically skipped
  while failures ⊆ baseline reds:`. No site verdict is persisted and this
  file's entries for this run are purged. Fix the baseline first.
- Baseline-failure keys: `baseline_dirty`, `baseline_failures`,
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
  Dry-run with a usable map additionally carries `stage_timings.selection`
  (counted in `stage_reconciliation`; `baseline` / `per_mutant` remain `0.0`)
  and `selection_scale` (`map_path`, `map_bytes`, `selected_test_scripts`).
- ETA keys (observation only; never changes execution, verdicts, `ok` or
  `plan_id`; field definitions: [mutation-disclosures.md](../contracts/mutation-disclosures.md) "耗时估算（ETA）"):
  - `summary.plan.eta` on every dry-run (`plan_only` included): the static
    estimate (`status`, `estimate_s`, `range_s`, `channel`, `calibration_source`,
    `sample_count`, `dominant_factors[]`, `assumptions[]`, `reasons[]`),
    repeated on stderr as exactly one `mutation ETA: ...` line. A numeric
    estimate needs this file's own history for the same channel.
  - `summary.eta_actual` on a real run: `scope` (`command_wall`), `wall_s` and
    `dynamic` (the `n12` / `p50` / `p75` checkpoint snapshots and the final
    online snapshot). `wall_s` covers the run body only, not the CLI start-up
    and plan phase before it — time the command externally for the full wall
    clock. Every path carries `scope`, `wall_s`, `channel`, `jobs`, `executed`,
    `baseline_source` and `calibration_recorded` with real run values, plus
    `dynamic`. Same object: `summary.eta_dynamic`.
  - Progress shards of a real run carry an online `eta`: `learning` until 12
    valid completions, then `estimated` with `elapsed_s`, `remaining_s`,
    `total_estimate_s` and `range_s`, counted from the command start;
    progress lines end with `eta=~<total>s [<lo>~<hi>]`, and
    `godot_qa_toolkit.mutation.progress.read_progress(root)` folds the shards
    into one run-level `eta`.
  - Real runs store timing samples in `<root>/.qa-cache/gqt-mutation-file-timing.json`;
    the next dry-run reads them as `calibration_source=project_history`.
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
- `equivalent_pruned` appears whenever a system entry of the equivalence ledger
  hits, with `{enabled, rules, sites_before, sites_after, items,
  execution_cost_saved}`: rule counts, before/after denominators and every
  pruned stable id with its rule and proof; kept ids and their order are
  unchanged. Dry-run does not emit this key — read `site_decisions` instead.
  Effective project entries are listed in `equivalent_registered`, ineffective
  ones in `equivalent_ineffective` with `why`; see
  [mutation-equivalence.md](mutation-equivalence.md).
- Single-file runs always use the flat `{tool, ok, summary, failures}`
  envelope, including `--jobs 1`; `{tool, ok, jobs, results[]}` exists only for
  multi-file runs. Planning outcomes (`plan_only` / `prepare_required` /
  `plan_blocked`) keep `plan` inside `summary` and always include `failures[]`,
  including multi-file planning failures (which may also retain `results[]`).
  A no-target dry-run
  is `plan_blocked` with exit `1`, while an existing-target map-less dry-run is
  `plan_only` with exit `0`.
  `coverage_prefilter.source` distinguishes `projection_store` (persisted
  `see1420-coverage/2` derived cache bound to the current map's content and
  execution evidence) and `projection_live` (fresh line facts projected on
  demand).
- `failures` lists only non-killed records (each with an `id`), verdicts in
  survived / timeout / run_error / suspect / invalid_mutant / uncovered.
  Verdict and kind are open enums.
- exit `0` = pass; `1` = verdict fail / abort; `2` = argument error.

## Failure semantics

The verdicts that can appear in `failures` and their abort shapes are listed
in [mutation-failures.md](mutation-failures.md).

| Symptom | Cause | What to do |
|---|---|---|
| `mutation ETA: unavailable reason=missing_executed_estimate` | `plan_only` dry-run: no usable attribution map, so no site count | Preview with `--select full` or an explicit `--tests`, or build the map: `gqt measure map-update --project-root .` |
| `mutation ETA: unavailable reason=no same-channel (...) per-file history for this face ...` | No earlier run of this file on that channel left timing samples | Run the file once (`gqt mutation <file> --project-root .`); the next dry-run gives a numeric estimate |
| `eta` stays `learning` | Fewer than 12 valid completions so far; a short shard may never get there | Wait for more progress; run-level `eta` needs 12 completions across all parallel shards |

## Boundaries

See [mutation-failures.md](mutation-failures.md) "Boundaries".

## Command reference

See [mutation.md](mutation.md) "Command reference".
