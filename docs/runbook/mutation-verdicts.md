# mutation — verdict baseline and differential resume

## When to use

Read this to know where the kill verdict baseline comes from (the project's
attribution map or a measured cold baseline) and which settled verdicts a
rerun reuses.

## Prerequisites

Same as the main volume: [mutation.md](mutation.md) "Prerequisites".

## Typical examples

```bash
# Count sites only. Calipers keep the coverage prefilter off: a stable-id
# caliper (--mutation) always executes fresh, a line caliper (--lines)
# reuses settled verdicts just like the default path.
# --lines accepts one line, a range, or comma-separated segments.
gqt mutation src/save/save_manager.gd --project-root . --dry-run
gqt mutation src/save/save_manager.gd --project-root . \
  --mutation "src/save/save_manager.gd#func:save#2"
gqt mutation src/save/save_manager.gd --project-root . --lines 10-20,30,35-40
```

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
  mutants; on the cold lane no GUT run at all precedes the first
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
  baseline (exception: the serial `--select full` path).
- This holds for all four selection entries (default line, `--select fn`,
  `--select full`, explicit `--tests`): an explicit face takes over the
  **selection** only, the verdict baseline still comes from the map, and
  preparation renews the map first (with a stale map, both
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
  proceeds (only `map-update` reports that arm). Shapes and the
  timeout case are detailed in
  [measure-map-failures.md](measure-map-failures.md) "Failure semantics".
- Negative control (fixtures only): a parity mismatch under a map-sourced
  baseline is escalated to `BaselineSourceError` as
  `baseline_map_mismatch: attribution-map verdict baseline diverged from real
  execution (parity gate) — batch invalidated: …` — `ok=false`, exit `1`,
  `summary.error` only, and no mutant verdicts. The cold path has
  its degrade-to-cold semantics. Cold-lane targets have no parity leg, so both
  directions are disclosed residuals there rather than named rejections
  (no validation run before the first mutant, no extra
  pre-check): a map that calls a test red while it really passes gets that
  test physically skipped and its failures never count as kills
  (under-reporting kills); a map that calls a test green while it really fails
  lets that failure count toward every mutant's kill difference set (a false
  kill that inflates `killed` and deflates `survived`). The negative control
  therefore only holds on the worker channel's first-leg pre-check;
  do not read a clean cold-lane run as proof that the verdict table matched
  the real execution.

## Differential resume and caliper reruns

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
  differ on diff reuse: a stable-id rerun (`--mutation`) also
  bypasses it and always executes fresh — the fair spot-check channel against
  false negatives, even when `--lines` is passed alongside. A line rerun
  (`--lines`, or the compact `<file>.gd#<lines>` address) goes through the same
  differential resume as the default path and discloses reused ids as
  `diff_skipped`; `--mutate-all` still forces full execution there. Both still
  use the selected lines' runtime test sets unless `--tests` explicitly takes
  over.

## Hangs and non-termination

- A site whose baseline test passes but whose mutant hangs is rechecked once in
  the same run. If the recheck completes, its verdict stands and the first hang
  is recorded as `transient` (not a kill). If it hangs again, the shared hang
  registry counts a non-transient hang; once a site reaches **two non-transient
  hangs** (any channel combination, same or later run — the registry persists in
  `<root>/.qa-cache/hang-registry.json` under a file lock) the site is
  **killed**, counted in `killed` / `kill_rate` / the ok gate, and reported
  separately as `nontermination_killed` / `nontermination_sites` /
  `nontermination_reason`. A non-termination kill reuses on the next run
  (`diff_skipped_reasons[sid] = reused:nontermination_killed`) until the
  selection face or the target changes. Hang count never changes the verdict on
  its own. D5 cross-run `timeout_pinned` is a separate track; unconfirmed
  entries rerun each run.
- Killed certificates use schema `killer-cert/4`: they bind the killer test
  function body plus its in-script helpers, script-level state and the
  dependency closure. Adding or editing an unrelated test in the same script
  does not invalidate them. `OPS_VERSION` is the current `see1550/6`; an upgrade
  invalidates prior differential results once (full rerun).

## Output & exit codes

`baseline_reused`, `resumed`, `diff_skipped` and `killed_by_certificates` are
listed in [mutation-output.md](mutation-output.md). Field-level definitions:
[mutation-execution contract](../contracts/mutation-execution.md).

## Failure semantics

A stale map that cannot be renewed and a parity mismatch under a map-sourced
baseline are described above; the other failures are listed in
[mutation-failures.md](mutation-failures.md).

## Boundaries

See [mutation-failures.md](mutation-failures.md) "Boundaries".

## Command reference

`--mutate-all`, `--lines`, `--mutation`, `--fail-on-red-baseline` and
`--break-on-baseline-failure` are listed in
[mutation.md](mutation.md) "Command reference".
