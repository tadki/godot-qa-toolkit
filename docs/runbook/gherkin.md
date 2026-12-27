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
- **`--key` selection and disclosure**: when the generated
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

## Error-level diagnostics

`gherkin run` passes error-level diagnostics through `gut_diagnostics` at the
output top level; `gherkin mutate` puts them in `summary.gut_diagnostics`. Each
entry is `{source, level, text, script?}` (same shape as `gut run`) and the key
is absent when there are no diagnostics. A bad script is named (Parse Error +
path) without changing the verdict or exit code. Details:
[gherkin contract](../contracts/gherkin.md).

## Failure semantics

Failures, aborts and wait-cap timeouts are listed in
[gherkin-failures.md](gherkin-failures.md) "Failure semantics". Field-level
definitions: [gherkin contract](../contracts/gherkin.md).

## Boundaries

Write, cleanup, isolation and scratch-directory rules are listed in
[gherkin-failures.md](gherkin-failures.md) "Boundaries".

- **`--gherkin-probe-keys` keeps a nested diagnostics copy**: with that flag,
  `summary.reconciliation.gut_diagnostics` still carries one nested copy of the
  diagnostics (the top-level key is unaffected; only the top level is stripped).
- **Do not compile several features with `--write` and then `run --key` each**:
  the default cleanup of `compile --write` deletes other keys' top-level
  products under `gherkin/ir` and `gherkin/generated`, so only the last compiled
  key's products survive. Compile several features together with `--keys` (a
  private suite dir), or recompile each key immediately before running it.
- **`run` carries a current-test mark**: `gherkin run` and `--suite-dir` runs
  write one temporary hook file `addons/gqt_test_mark_<run_id>.gd` in the real
  project tree and remove it when the run ends; `mutate` and the validator
  do not. Contract: [gut-and-doctor.md](../contracts/gut-and-doctor.md) §3.

## Command reference (aligned with v0.4.5 `--help`)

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

Positional `feature` and `--keys` are mutually exclusive selectors: passing
both fails before any write or directory creation with exit `1`, one
`ok=false` JSON, `summary.error == failures[0].reason` containing `--keys`
(`gherkin compile accepts either <feature> or --keys, not both — pass exactly
one selector`); `--write` and `--out-dir` stay untouched. Unknown-key
combinations keep the existing `addon_error` / `suite_error` named failure.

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
