# gherkin — failure semantics and boundaries

## When to use

Read this when a `gqt gherkin` command failed, aborted or timed out waiting
for an engine slot, or when you need the write, cleanup and isolation rules
of `compile --write`, private suites and `mutate`.

## Prerequisites

Same as the main volume: [gherkin.md](gherkin.md) "Prerequisites".

## Typical examples

```bash
# Run: replay-check (three-artifact hash binding + recompile of the source
# .feature), then execute the generated suite
gqt gherkin run --project-root . --key foo
```

## Output & exit codes

Exit codes and the `summary` keys are listed in
[gherkin.md](gherkin.md) "Output & exit codes". Every failure below is a
single `ok=false` JSON with exit `1`; argument errors exit `2` without stdout
JSON.

## Failure semantics

- Hash-binding mismatch, missing or drifted source `.feature`, and a missing
  `gherkin_worker.gd` / `worker_hash` → `run_error` (no leniency), including
  runs that do not pass `--worker`.
- Zero GUT test stream with exit 0 = verdict fail
  (`summary.tests_executed: 0` plus an explicit failure).
- `run --key` / `mutate --key` precise selection is fail-closed: if the
  executed script set contains another key's script or omits this key's
  script, the run is rejected by name with
  `key selection not honored: executed scripts … != [<this key's script>] —
  refusing to attribute this run to the requested key alone` and produces no
  verdict. A Godot launch failure is classified before this reconciliation.
- Engine slots stay full longer than the wait cap (`run`, and `mutate` on both
  channels): the engine is never started; `ok=false`, exit `1`,
  `failures[].reason` starts with `run_error: gate_wait_timeout:` and
  `summary.error` carries the same text. The cap is derived from `--timeout`
  unless `GQT_GATE_WAIT_TIMEOUT_S` is set — see
  [README.md](README.md) "Wait caps and `gate_wait_timeout`".
- `mutate`: any survived mutant rejects the run; zero Then bindings with zero
  unchanged slots and zero exemptions → `run_error`; any failing unmutated
  baseline case → fail-fast skip of the mutant round
  (`summary.exempt_baseline_failed: true`).
- Import bootstrap failure, or an incomplete import cache after bootstrap has
  been disabled with `GQT_AUTO_IMPORT=0` → `ok=false`, exit `1`, one JSON whose
  `summary.error` and `failures[0].reason` name the target's import cache and
  the manual `godot --headless --import --path <root>` command. This is an
  import-cache failure, not a harness verdict.
- Missing harness or failed `smoke_check` → explicit failure, no silent skip.
- `compile --write` write-stage failure (an output dir that cannot be created
  or written, an artifact that cannot be read for the pre-write snapshot, a
  mid-write error): exit `1`, exactly one `ok=false` JSON whose
  `summary.error` names the failed step, no traceback, and **nothing
  deleted** — the previous artifacts are byte-identical to before the call
  and no `*.gqt-tmp-*` file is left behind. Fix the cause (permissions,
  disk space) and rerun.
- Recompiling a key whose existing main-tree manifest
  (`gherkin/generated/<key>.manifest.json`) is corrupt or unreadable fails
  before the write stage with the same single-JSON shape (`existing manifest
  for key '<key>' is corrupt or unreadable (<exception>: <reason>) —
  recompile with gqt gherkin compile --write to regenerate`); nothing is
  written.
- A private suite that cannot be created or written (project root not
  writable, `--out-dir` read-only) is a named failure, never a bare
  traceback: exit `1`, one `ok=false` JSON. A positional compile with
  `--out-dir` reports `private suite dir write failed: <dir>: <reason>`. In
  `--keys` mode the envelope carries `summary.suite_error: true` and
  `failures[0].reason = "suite_error: <text>"` — `private suite dir create
  failed: <dir>: <reason>` when the automatic `.gqt-run-<uuid>` directory
  cannot be created (the half-built directory is removed first), or
  `compile failed for <key>: …` when writing into the suite fails. Fix the
  permissions and rerun.
- `mutate` terminated from outside (SIGTERM / SIGKILL) mid-matrix: the
  on-disk IR is never rewritten, so it still matches the manifest's
  `ir_hash` and the next `gherkin run --key …` passes replay-check. Just
  rerun; do not recompile to "repair" the IR.

## Boundaries

- Only a strict Gherkin subset is accepted; there is no Python steps runner
  and no `--steps` flag.
- Generated GUT tests have a **symmetric before/after lifecycle**:
  once the harness is created, `after_each` restores state even on init
  failure, red assertions, early return, and for subsequent scenarios.
  Crash/timeout cleanup stays with the outer arm and is never reported as a
  successful reset.
- Default `--write` output goes only to `gherkin/ir|generated`, written as
  one atomic batch of four artifacts. Unless `--no-clean` is passed, a
  successful write is followed by a cleanup of stale tool products at the
  **top level** of those two dirs only. Ownership is decided by content, not
  by file name:
  - removed — `gherkin/ir` files that parse as a JSON object with a string
    `ops_version`; `gherkin/generated` files whose head is
    `# generated by gqt gherkin compile …` (the `test_<key>.gd` /
    `gherkin_worker.gd` products); parseable manifests. A caller file that
    carries the same marker is treated as a tool product: it is removed and
    named in `summary.clean.removed`.
  - kept and disclosed — everything else at the top level
    (`kept_unowned`), tool-owned pending suites `.gqt-run-<token>`
    (`kept_owned_suites`), and every nested directory, which is never
    entered.
  Keep caller material in nested dirs (for example
  `gherkin/generated/my-suite/notes.txt`), which survives every
  `compile --write`. The stale products of the key being recompiled are
  replaced, not listed in `removed`. `--keys` / `--out-dir` instead writes a
  project-internal private suite and never touches the main dirs; an
  explicit non-empty caller-owned out-dir is rejected and is never cleared.
- `--suite-dir` must also stay inside the project. Containment and symlink-loop
  checks run before manifest reads, replay, validator, or Godot, and failures
  retain the single-JSON / no-traceback contract.
- Successful cleanup deletes only a tool-owned `.gqt-run-<token>` whose
  `.gqt-owner` is a regular UTF-8 file containing that same directory name and
  whose physical parent is exactly `<project>/gherkin/generated`. Copied,
  mismatched, symlinked, or non-UTF-8 markers are caller-owned and preserved;
  caller directories are never recursively deleted.
- Every validator, generated-GUT, and resident-worker Godot launch uses a fresh
  disposable HOME / XDG / TMPDIR environment, destroyed on exit. Under WSL,
  Linux-side variables remain absolute Linux paths; only Windows-side
  APPDATA / LOCALAPPDATA / TMP / TEMP use isolated UNC paths appended to WSLENV.
- `mutate` (default batch channel) feeds each mutant through a temp copy
  under `.qa-cache/gqt-gherkin-mutate-<pid>-<token>/`, never by rewriting the
  on-disk IR. Residue from a killed process is swept by name at the next
  start: a dead-pid `gqt-gherkin-mutate-*` scratch is removed by the next
  `gherkin mutate` on the same project, and a dead-pid `gqt-godot-iso-*`
  isolation root by the next gherkin Godot launch that shares the same
  system temp dir. Entries whose pid is still alive (concurrent runs) are
  left alone. The opt-in `--worker` channel's
  `.qa-cache/gqt-gherkin-worker-<uuid>/` scratch is not pid-tagged and is
  not swept: if that process is killed from outside, the directory stays
  and you delete it by hand.
- Mutation here is **contract-level** (IR cell semantics), not source-level;
  source-level mutation uses `gqt mutation`.

## Command reference

See [gherkin.md](gherkin.md) "Command reference".
