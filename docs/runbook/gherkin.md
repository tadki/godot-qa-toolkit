# gherkin — acceptance pipeline

## When to use

Turn `.feature` scenarios into executable acceptance verdicts: compile them to
a versioned IR and data-driven GUT tests, run them, then run a full-matrix
contract mutation over the IR to prove the assertions actually bite.

## Prerequisites

- The target project root contains `addons/gut/gut_cmdln.gd` for every write
  path (`compile --write` or `--keys`) and for `run` / `mutate` (a dry
  positional `compile` does not need it).
- For `run` / `mutate`, `directory` is the actual project root when supplied;
  otherwise the command uses `--project-root`. After domain prechecks and binary
  configuration, an incomplete Godot import cache is bootstrapped once on that
  same root with `godot --headless --import --path <root>` before the validator
  and business GUT legs. Bootstrap failures return `ok=false` / exit `1`.
  `GQT_AUTO_IMPORT=0` disables the bootstrap; a still-incomplete cache then
  fails by naming the cache and the manual import command, rather than
  surfacing only a harness `smoke_check` failure. `compile` never launches Godot
  and never bootstraps imports.
- Strict single root: `.feature` sources must be direct children of
  `addons/gqt_gherkin/features/`, and the harness loads only from
  `res://addons/gqt_gherkin/harness.gd`. Implement the interface in
  `docs/templates/testing_api.gd.md` (required methods: `smoke_check`,
  `init_case`, `run_step`, `query_state`, `check_expectations`, and `reset`). Missing
  harness bindings fail explicitly (`gherkin harness unavailable`), never
  silently skip. Other roots and symlink escapes are rejected.
- `schema.json` declares `gqt-gherkin-addon/1`, `requires_gqt`, and
  `testing_api`. `compile` performs this pure schema handshake without
  launching Godot or the validator; it does not require the harness
  implementation to run. `run` / `mutate` perform replay/domain checks first,
  then execute `addons/gqt_gherkin/validator.gd` before business GUT
  execution and require `supported_majors=[1]`.

## Typical examples

```bash
# Compile: .feature → IR + generated tests + manifest (--write is opt-in)
gqt gherkin compile addons/gqt_gherkin/features/foo.feature --project-root . --write

# Run: replay-check (three-artifact hash binding + recompile of the source
# .feature), then execute the generated suite
gqt gherkin run --project-root . --key foo

# Contract mutation: full-matrix IR mutants; survived = assertion gap
gqt gherkin mutate --project-root . --key foo

# Compile only selected features into a project-internal, empty caller-owned dir
# (dir = selection set; project-external suite dirs are rejected)
gqt gherkin compile --project-root . --keys save,load --out-dir .gqt-suite
gqt gherkin run --project-root . --suite-dir .gqt-suite

# W4 acceptance cost probe (compile+run wall clock)
gqt gherkin run --project-root . --gherkin-probe-keys save
```

## Output & exit codes

- `tool` is always `gherkin`; `ok` means this round passed.
- `compile`: positional single-feature `summary.wrote` lists all four files;
  `--keys` reports `suite_dir` plus `generated/test_<key>.gd` for each selected
  key. Default single-feature artifacts are
  `gherkin/ir/<key>.json`, `gherkin/generated/test_<key>.gd`,
  `gherkin/generated/gherkin_worker.gd`, and
  `gherkin/generated/<key>.manifest.json`; a private suite uses the same shape
  under `<suite-dir>/{ir,generated}`. The manifest binds the IR, generated
  test, and worker hashes. Feature keys normalize non-`[A-Za-z0-9_]`
  characters to `_` (`my-demo.feature` → `my_demo`).
- `compile --write` to the main tree also reports `summary.clean` with three
  project-root-relative lists: `removed` (stale tool products deleted after
  this write succeeded), `kept_unowned` (files and nested dirs gqt could not
  confirm as its own), and `kept_owned_suites` (pending tool-owned
  `.gqt-run-*` suites, kept rather than silently cleared). The lists are
  empty with `--no-clean`; dry compiles, `--keys`, and `--out-dir` carry no
  `summary.clean`.
- `run`: `summary.{replay_checked, ir_hash, exit_code, tests_executed, wrote}`;
  failing test names are attributed back to scenario/line through the
  manifest, and unattributable failures report `scenario: null` explicitly.
- **`--key` selection and disclosure (SEE-1667 A-BUG-07)**: when the generated
  directory contains only this key's suite, `run --key` keeps `-gdir`
  whole-directory execution; the project's `.gutconfig.json` options still
  apply and no `key_selection` key is added. With several keys present, GUT
  receives `-gtest` for only this key's generated script and `-gconfig=` so
  the project's `.gutconfig.json` is bypassed as a whole. stderr prints
  `gherkin: precise key selection — running only <script> (-gtest); the
  project's .gutconfig.json is bypassed (-gconfig=)` and
  `summary.key_selection = {mode: "precise", script: "<res:// script path>",
  project_gutconfig_bypassed: true}` discloses the same facts. The precise
  form reconciles fail-closed: the executed script set parsed from the GUT run
  stream must equal this key's script.
- `mutate`: `summary.{feature, feature_key, mutants, killed, survived,
  run_errors, full_matrix, worker, exempt_cases, exempt_results}`. `--key`
  uses the same selection mechanism, fail-closed reconciliation, and
  `summary.key_selection` disclosure as `run --key`; the single-key
  `whole_dir` form adds no such key.
- exit `0` = pass; `1` = verdict fail / abort; `2` = argument error.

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

- Only a strict Gherkin subset is accepted; the old Python steps runner and
  the `--steps` flag do not exist.
- Generated GUT tests have a **symmetric before/after lifecycle** (SEE-1619):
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

## Command reference (aligned with v0.4.4 `--help`)

### gherkin compile

`gqt gherkin compile [feature] --project-root <root> [--write] [--no-clean] [--keys k1,k2] [--out-dir D]`

| Argument | Default | Meaning |
|---|---|---|
| `feature` (positional, optional) | — | Path to the `.feature` file; omit when `--keys` selects the private suite set |
| `--project-root <root>` | required | Target Godot project root (writes `gherkin/ir` + `gherkin/generated`) |
| `--write` | off | Opt-in artifact write for positional single-feature compilation; omitted = dry compile, summary only. `--keys` always writes its selected private suite and does not use this flag |
| `--no-clean` | off | Skip the post-write cleanup of stale tool products in `gherkin/ir|generated`; stale files from other keys stay (positional single-feature compilation) |
| `--keys <k1,k2>` | omitted | Comma-separated feature keys compiled into a private suite dir (dir = selection set); pairs with `--out-dir` or creates a fresh `.gqt-run-<uuid>` dir |
| `--out-dir <dir>` | omitted | Project-internal private suite dir to write into instead of `gherkin/ir|generated`; an explicit non-empty caller-owned dir is rejected |

### gherkin run

`gqt gherkin run [directory] --project-root <root> [--key K] [--suite-dir D] [--gherkin-probe-keys [k1,k2]] [--timeout 120] [--godot-bin <path>]`

| Argument | Default | Meaning |
|---|---|---|
| `directory` (positional, optional) | `--project-root` | Alternative project root used for both import bootstrap and engine execution (another checkout containing `addons/gut/`) |
| `--project-root <root>` | required | Project root containing `addons/gut/` |
| `--key <feature-key>` | see note | Feature key the suite was compiled under; required without `--suite-dir` / `--gherkin-probe-keys`. With several keys present, precisely selects this key's script, bypasses the project `.gutconfig.json` as a whole, and discloses `summary.key_selection`; a single-key directory keeps whole-directory execution and adds no such key |
| `--suite-dir <dir>` | omitted | Run the whole project-internal private suite dir (gherkin-suite/1 reconciliation); external paths fail before replay/validator/Godot |
| `--gherkin-probe-keys [k1,k2]` | `aidomain_integration` | W4 cost probe: compile+run these keys via the private-dir pipeline and emit a `performance.gherkin_probe` record |
| `--timeout <s>` | 120 | GUT timeout seconds |
| `--godot-bin <path>` | omitted | Per-command Godot binary override; priority flag > env > PATH |

### gherkin mutate

`gqt gherkin mutate [directory] --project-root <root> --key <feature-key> [--timeout 120] [--worker] [--godot-bin <path>]`

| Argument | Default | Meaning |
|---|---|---|
| `directory` (positional, optional) | `--project-root` | Alternative project root used for both import bootstrap and engine execution |
| `--project-root <root>` | required | Project root containing `addons/gut/` |
| `--key <feature-key>` | required | Feature key the suite was compiled under; uses the same precise-selection and `summary.key_selection` disclosure as `run --key`, and the single-key `whole_dir` form adds no such key |
| `--timeout <s>` | 120 | GUT timeout seconds per mutant round |
| `--worker` | off | Opt-in resident-worker channel: one godot process serves the whole matrix (stdin NDJSON + ir_file transfer; per-mutant release+rebuild+smoke probe, failure = run_error) |
| `--godot-bin <path>` | omitted | Per-command Godot binary override |
