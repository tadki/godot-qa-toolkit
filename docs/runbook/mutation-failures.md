# mutation — failure semantics and boundaries

## When to use

Read this when a `gqt mutation` run aborted, reported `run_error` / `timeout`
/ `suspect`, interrupted for suspected instrumentation intolerance, or when
you need the write and cache boundaries.

## Prerequisites

Same as the main volume: [mutation.md](mutation.md) "Prerequisites".

## Typical examples

```bash
# Opt-outs for troubleshooting
gqt mutation <file> --project-root . --no-reuse-coverage
GQT_MUTATION_WORKER=0 gqt mutation <file> --project-root .

# Count sites only: the static plan, zero GUT
gqt mutation src/save/save_manager.gd --project-root . --dry-run
```

## Output & exit codes

An aborted run has `summary.run_error: true` and no killed keys; see
[mutation-output.md](mutation-output.md).

## Failure semantics

- **Baseline snapshot fallback warning**: stderr `mutation: baseline snapshot failed for <file>: <reason> — this file falls back to serial single-worker execution (continuing)` with progress `worker=serial` → parallel planning found no shared baseline snapshot for a non-`None` selection `glob` (typically a failed cold-source pre-run of that glob; `<reason>` is `no baseline snapshot returned` when no failure reason was recorded) → not an abort by itself: the file runs as one serial task and its verdicts count normally; check the cold baseline failure cause or run under the default map source (a fresh map shares its snapshot with scoped selections and does not emit this warning). A `None` (full-face) `glob` serial fallback prints no such warning line. See [mutation-disclosures.md](../contracts/mutation-disclosures.md) and [mutation-parallelism.md](mutation-parallelism.md).
- **Abort shape (cold source)**: baseline timeout or untrustworthy →
  `summary.{file, run_error: true, error}` with no killed keys; check
  `summary.run_error` before reading metrics. A baseline timeout also carries
  `suggested_action` + `suggested_action_kind`: `raise_timeout` (below the
  600s cap) or `narrow_face` (at/over the cap — `--select full` runs the whole
  GUT suite, so switch to `--select line|fn` or a `--lines`/`--mutation`
  caliper face instead of re-running with the same timeout).
- **Abort shape (isolation provisioning)**: when the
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
- **Dirty baseline, red tests not skipped**: when a leg shows the baseline
  reds were not physically skipped and every failure is a baseline red, the
  run aborts instead of reporting verdicts:
  `summary.{file, run_error: true, baseline_dirty: true, baseline_failures,
  baseline_failure_names, error, suggested_action}` with `failures[0].reason`
  starting with `run aborted: baseline red tests were not physically skipped
  while failures ⊆ baseline reds:`. No mutant verdicts, and this file's
  entries for this run are purged. Fix the baseline first.
- **Malformed project ledger**: when `.gqt-equivalents.json` is unreadable,
  not JSON, has the wrong schema, or an entry lacks a required field, the run
  returns `ok=false` with zero sites executed; `summary.error` starts with
  `equivalence ledger invalid — zero sites executed` and names the entry and
  field (`.gqt-equivalents.json#entries[i]: …`).
- **Caliper targeting an equivalent site**: `--mutation` on an equivalent site
  returns `ok=false` with `summary.error` = `--mutation targets an equivalent
  site (<label> at line <n>): the site is pruned by the equivalence ledger —
  rerun with GQT_MUTATION_EQUIVALENCE=0 to force execution`, the same text in
  `failures[0].reason`, on real runs and dry-run alike.
- **Worker directory-face host cap**: a directory-face
  worker leg that runs past the host cap is a `timeout` verdict — the same
  tier as a cold-channel leg timeout, counted by the ok gate. Its reason reads
  `worker leg directory-face wait exceeded the configured host cap (<N> ms, derived from the session leg timeout) …`.
  A worker leg with `gut_ran=false` and no cap evidence is still `run_error`
  (`worker leg: no GUT run stream …`).
- **Engine slot wait cap**: an engine leg that cannot take a slot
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
- `suspect` = dirty baseline with an empty difference set and no physical skip
  evidence; a site that hangs
  twice without being transient is **killed** (`killed_by_nontermination`,
  counted and reported as `nontermination_killed` / `nontermination_sites` with
  a named reason `mutation-induced non-termination: …`); `uncovered` = the
  coverage prefilter judged the line uncovered, or the mapping has no test for
  it (a quality signal: not executed, no budget consumed, named
  `uncovered:not_covered` / `uncovered:no_mapped_tests` in
  `summary.site_decisions`).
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
  below. **The declaration draft is not inlined in stderr**.
  Wherever the interruption can write under `<root>/.qa-cache/`, it saves the
  draft as `.qa-cache/gqt-intolerance-draft.json` and names that path in the
  message — the arms-side lazy-baseline path prints
  `measure: N failing pair(s) classified suspected_instrumentation_intolerance
  (pass uninstrumented baseline, fail instrumented) — routed out of
  new_failures; declaration draft written to <path> — rerun with
  --intolerant-tests <path>`, and the full map-build and incremental-refresh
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

**`--intolerant-tests` entry wiring, validation, and disclosure**: the flag
is wired before the plan gate, so default orchestration,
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
- Coverage prefilter resolves in order: persisted `/2` projection → live
  projection from the fresh `/7` map. The projection uses the scripts carried
  by the actual `tests_glob`; it adds no second instrumentation or GUT run.
  Source, test-face, recipe, schema, binary or identity drift invalidates the
  affected layer and is disclosed. If all layers are unusable, execution
  continues unfiltered rather than producing false coverage.
- `elif` condition lines participate in those coverage facts, so they are not
  falsely classified `uncovered` and skipped. Coverage means the condition was
  true and its branch body executed; a false-path evaluation alone is not
  counted. `else` header lines remain outside the instrumentable set; sites on
  non-instrumentable lines are classified `load_time` on the default line path
  ([mutation-selection.md](mutation-selection.md)).
- The equivalence ledger prunes variants that are certainly invalid or
  unscorable; the operators themselves only generate. String concatenation `+`
  (either side a string literal or statically `String`) drops `-` / `*` / `/`,
  a format-string `%` with a string literal on the left drops `+` / `-` / `*`,
  and `==` / `!=` against `null`, against a StringName operand (literal or
  statically typed) or against an Object-derived operand keep only the
  symmetric variant; built-in value types, enums and undecidable operand
  types keep every candidate. Each entry's count is disclosed in
  `operator_type_filter` under the system entry ids. Invalid mutants keep
  their own verdict and never count as kills. Rules and conditions:
  [mutation-equivalence.md](mutation-equivalence.md).
- gqt only reads `.gqt-equivalents.json` at the project root, never rewrites
  it. Keep it in git and review entries like source. Entries for other files
  are not evaluated and never appear in this file's report.

## Command reference

See [mutation.md](mutation.md) "Command reference".
