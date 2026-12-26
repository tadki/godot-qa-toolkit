# mutation — sharding, parallelism and opt-in acceleration

## When to use

Read this to know how one file is sliced across the worker pool, what the
disclosed `jobs` / `chunk_slices` / `jobs_limit_reason` values mean, and which
opt-in switches change scheduling.

## Prerequisites

Same as the main volume: [mutation.md](mutation.md) "Prerequisites".

## Typical examples

```bash
# Parallelism (default jobs = dynamic budget cap); force serial with --jobs 1
gqt mutation <file> --project-root . --jobs 8
```

## Intra-file sharding: support matrix

Sharding inside one file is built in and on by default. What gets sliced —
and what actually runs in parallel — depends on the selection, the target's
execution scheme and the serial gates:

| Form | How one file is divided | Runs in parallel? | Disclosed as |
|---|---|---|---|
| Default `line` selection, `cold-shadow/1` target | signature groups by line-test-set; each group with more than one site is split by mutant into `min(effective jobs, sites in group)` balanced slices | yes — `jobs = min(requested jobs, total slices)` | `chunk_slices` = total slices, `jobs`; `jobs_limit_reason` = `selection_groups` / `mutation_sites` when units < requested |
| Default `line` selection, `worker-reset/1` target | one chunk per signature group (the resident session schedules its own legs; no in-group split) | yes, up to the group count | `chunk_slices` = group count, `jobs`; `jobs_limit_reason=selection_groups` when groups < requested |
| `--select fn` | one chunk per enclosing-function group (no in-group split) | yes, up to the function-group count | `jobs`; `jobs_limit_reason=selection_groups` when groups < requested |
| Explicit `--tests`, `--select file`, `--select full` | no signature groups: the file's retry sites are split in order into contiguous chunks of `ceil(sites / min(jobs, sites))` sites each (a trailing empty chunk is dropped) | yes, on the parallel path | `jobs`; no `chunk_slices` |
| Multi-site `--lines` (including `<file>.gd#<lines>`), explicit `--jobs > 1`, at least two post-diff retry sites, safe shared baseline | balanced, non-overlapping slices of retry stable ids; reused entries do not execute and every slice keeps the same test face and cold/worker route | yes, up to `min(effective jobs, retry sites)` | `jobs`, `chunk_slices`; `requested_jobs` whenever explicit jobs > 1; `jobs_limit_reason=jobs_cap` / `mutation_sites` only for the corresponding clamp |
| Serial calipers: `--mutation`; `--lines` without explicit `--jobs > 1`, with at most one retry site, or when the parallel baseline safety gate declines | one serial task; `--mutation` also forces fresh execution | no | `jobs=1`; `requested_jobs` + `jobs_limit_reason=caliper_serial` when `--jobs > 1` was explicit |
| `--jobs 1` | never split: the explicit serial path | no | `jobs=1`, no reason key |
| Serial fallback gate (single file on the `file` / `full` selection, site total capped at the budget ≤ effective jobs) | never split: the serial path is chosen before any GUT | no | `jobs_limit_reason=serial_fallback` when `--jobs > 1` was explicit |
| Cost prior prefers serial (single file on the `file` / `full` selection, fewer jobs than sites but at most 8 sites, a prior on record) | never split | no | `jobs_limit_reason=cost_prior` when `--jobs > 1` was explicit |
| Shared baseline unavailable for a non-`None` `glob` during parallel planning | the whole file becomes one serial task (`worker=serial`, `summary.jobs=1`, no `chunk_slices`) | no | stderr `mutation: baseline snapshot failed for <file>: … — this file falls back to serial single-worker execution (continuing)`; `<reason>` is the recorded pre-run failure reason or `no baseline snapshot returned` |
| Multi-file run | each file by the row above | envelope `jobs = min(requested jobs, total chunks)` | per-file summary as above |

Shared baseline lookup checks the file's selection `glob` key first and falls back
to the `None` key. Under the default `map` source without `--tests`, a scoped
`line` / `fn` / `file` selection therefore reuses the parent's single
`None`-keyed map snapshot and stays on the sharded path. When `glob` itself is
`None` (full face) and no shared snapshot exists, the file still falls back to
one serial task, but the stderr warning above is not printed. The cold source
fills the pool only for pre-run non-`None` globs, so a failed pre-run snapshot
is the usual trigger. Full rules: [mutation-selection contract](../contracts/mutation-selection.md)
and [mutation-disclosures contract](../contracts/mutation-disclosures.md).

For parallel `--lines`, `requested_jobs` is present whenever explicit jobs > 1,
even without a clamp. On other forms an explicit `--jobs` above the effective
concurrency adds `requested_jobs` and a `jobs_limit_reason` (see the concurrency
bullet in [mutation-selection.md](mutation-selection.md)). When the budget
reduces an explicit `--jobs`, the reason is `memory_budget` or `load_budget`
(`jobs_cap` when `GQT_MUTATION_JOBS_CAP` is the tightest limit); see
[perf-budget.md](perf-budget.md).
A slow file is usually a serial form multiplied by the per-leg cost, not
missing sharding. `gqt mutation` reports an ETA: `--dry-run` prints a static
estimate (`summary.plan.eta` plus one stderr line), and a real run prints an
online ETA at the end of each progress line
(`[done/total] verdict L<line> <id> <elapsed>s worker=wN eta=~<total>s [<lo>~<hi>]`)
once that shard has 12 valid completions. Per-mutant progress stays visible on
stderr and under `.qa-cache/gqt-mutation-progress/`. How to read the ETA keys:
[mutation-output.md](mutation-output.md).

## Scheduling and opt-in acceleration

- New/changed GUT test scripts run first by default. Before map renewal,
  preparation compares the old map's `tests_face` with the current tree. Only
  `.gd` scripts containing `func test_` enter `test_new` / `test_changed`;
  helper/mock drift and deletions do not. Missing or corrupt evidence yields
  no priority group rather than guessing. Priority scripts keep their original
  relative order, and functions inside each script are not reordered. These
  events are run-local, are explicitly passed to parallel workers, and never
  enter manifest/resume/cache state.
- History-killer ordering is **OFF by default**. Set
  `GQT_MUTATION_TEST_ORDER=history` to order the remaining scripts after the
  changed-first group by per-test `killer-cert/5` counts aggregated per script;
  ties and missing history retain deterministic original order. The kill-bail
  chunk remains **C=32** by default (`GQT_MUTATION_BAIL_CHUNK` overrides).
  In the synthetic real-Godot/GUT A/A and interleaved A/B matrix, C≤16 killer
  gains came with survivor-leg regressions, while C=32 ordering gains were not
  stably above noise; the defaults therefore remain C=32 and history opt-in.
  Scheduling may change the first killer, not the stable-id verdict.
- The equivalence ledger is **ON by default**: its system entries prune the
  constructively proven equivalent variants, and project entries can be
  registered in `.gqt-equivalents.json` — see
  [mutation-equivalence.md](mutation-equivalence.md). Pruning happens after
  stable-id assignment, so retained ids do not shift. Set
  `GQT_MUTATION_EQUIVALENCE=0` (or `false` / `no`) to disable both entry kinds
  for an audit; the old `GQT_MUTATION_EQUIV_PRUNE` variable is not read.
- Direct-drive and worker `end_run` waits use signals plus a one-shot timeout,
  with deferred coroutine resumption. On the script-list face (materialized
  selection dirs / single scripts, kill-bail active) both hosts bound the
  `end_run` wait with a per-selection `host_wait_ms`: explicit value >
  `GQT_MUTATION_HOST_WAIT_MS` > a derived value > the 120s default. The derived
  value is `min(120s, max(30s, 4 × P90))`, where P90 is the 90th percentile of
  that selection face's last 8 normal-completion GUT times; with fewer than 5
  samples (or none) the 120s default stands. Both hosts report each group's GUT
  time (`GQT_GUTTIMING gut_ms=` marker for direct-drive, `timings.gut_ms` in the
  worker leg response); samples are keyed per selection face and persisted in
  `<root>/.qa-cache/host-wait-samples.json`, shared across processes and runs
  (missing or corrupt → 120s default; not part of any resume key). Early-stopped
  legs (a partial face) are not sampled. `summary.host_wait = {ms, source,
  samples}` reports the source (`explicit` / `env` / `derived` / `default`) and
  the sample count.
- Calibration (KOL, 2026-12-11): the vendor face (16 scripts) gave 10
  full-completion legs with `gut_ms` P50 4705, P90 5205, max 5380 ms, so
  `4 × P90 ≈ 20.8s` lands on the 30s floor; two early-stop legs (2259 / 2444 ms)
  are excluded by the partial-face rule, and hang legs are excluded. The 30s
  floor is the guard against small-sample under-tightening; the 120s cap is not
  reached. Coefficient 4, floor 30s, window 8 and sample threshold 5 are
  adopted.
  The worker's directory-face cap (`--select full`, an explicit
  `--tests <dir>`, and any other leg sent without a script list) is derived
  from the session leg timeout (`max(60, adaptive_timeout_s)`) as
  `leg timeout − max(5s, 10% of it)` and sent to the host as `dir_wait_ms`:
  540s at the default `--timeout 600`, 54s at `--timeout 60`. The host cap
  sits strictly inside
  the Python leg deadline, so an over-cap leg is reported by the host as a
  named `timeout` instead of being taken by the session-fatal response
  timeout (see [mutation-failures.md](mutation-failures.md)). Main-loop
  guards use one 100ms timeout. The worker's 10ms req/STOP filesystem
  rendezvous is the one host poll; it has no one-shot filesystem event API.

## Output & exit codes

`jobs`, `chunk_slices`, `requested_jobs`, `jobs_limit_reason`,
`operator_type_filter` and `equivalent_pruned` are listed in
[mutation-output.md](mutation-output.md).

## Failure semantics

The worker directory-face host cap and the engine slot wait cap are listed in
[mutation-failures.md](mutation-failures.md) "Failure semantics".

## Boundaries

- Cross-process slot gate: mutation's GUT legs
  (baseline, per-mutant cold legs, and every resident-worker leg) and
  coverage take a flock slot from `.qa-cache/gqt-godot-slots/` under their
  anchor root. Capacity is `GQT_GLOBAL_GODOT_SLOTS` (default `max(2, cpu//2)`),
  and waiting for a slot is not counted against `--timeout`. The resident
  worker session holds a slot only while a leg runs — spawn and boot included
  — and yields it when idle; before releasing it stops that leg's engine, so a
  timed-out or failed leg never keeps an engine running outside the gate.
  Cold mutant legs, canary cold legs and cold reruns anchor on the real
  project root, as does the worker session, so two gqt processes working on
  the same project share one capacity. One session holds at most one slot.
- `.qa-cache/` is self-ignored for git (the tool writes `.qa-cache/.gitignore`
  as `*` before any slot is created), but it still sits inside the project
  tree: `.qa-cache/mutation-pool/slots/` holds shadow-slot copies of the
  project's `.gd` files. Prune `.qa-cache` from `find` / `grep` / gdlint file
  sets or those copies get linted and searched too. The pool stays in the
  project tree by design.

## Command reference

`--jobs`, `--no-kill-bail`, `--worker-channel` and `--timeout` are listed in
[mutation.md](mutation.md) "Command reference".
