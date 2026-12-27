# gut — run a GUT test selection

## When to use

Run a project's GUT suite through the unified execution entry: the full audit
face by default, sharded in parallel, with a cold or resident channel routed
per shard and one JSON envelope as the result. `gut run` is the entry for
running a project's real Godot tests. Machine contract:
[gut-and-doctor contract](../contracts/gut-and-doctor.md).

## Prerequisites

- `--project-root` is required; the root must contain `addons/gut/gut_cmdln.gd`.
- The Godot binary is resolved as `--godot-bin` > `GQT_GODOT_BIN` > PATH.
- An incomplete import cache (`.godot`) is bootstrapped once.

## Typical examples

```bash
# Full audit face (res://tests/, recursive), sharded parallel by default
# (requested jobs = max(2, cpu//2); the effective shard count is capped by the budget)
gqt gut run --project-root .

# Single serial shard (the cold channel, same shape as a manual gut_cmdln run)
gqt gut run --project-root . --jobs 1

# One directory face
gqt gut run --project-root . --tests res://tests/unit/

# Selected scripts (repeatable, comma-separated; a multi-script face runs on
# the resident channel)
gqt gut run --project-root . --tests res://tests/unit/test_a.gd,res://tests/unit/test_b.gd

# Per-shard timeout 300s and an explicit engine
gqt gut run --project-root . --timeout 300 --godot-bin /path/to/godot
```

In a development checkout where the `gqt` on `PATH` points at another tree,
use the module entry to test the current tree:

```bash
PYTHONPATH="$PWD/src" python3 -m godot_qa_toolkit.cli gut run --project-root .
```

## Error-level diagnostics

`gqt gut run` passes **error-level** diagnostics through verbatim to
`gut_diagnostics`: the per-shard `summary.shards[].gut_diagnostics[]` and the
flattened `summary.gut_diagnostics[]` (each entry carries its `shard` number)
share one shape, each entry `{source, level: "error", text, script?}`. When
there are no diagnostics, both keys are absent.

- **Sources**: GUT's own `[ERROR]:` lines → `source=GUT`; the Godot engine's
  error lines (`ERROR:` / `SCRIPT ERROR:` / `USER ERROR:` /
  `USER SCRIPT ERROR:`) and the `at: … (res://…:line)` location line that
  follows → `source=godot`. The level is always `error`: gqt neither re-levels
  nor interrupts on its own — `ok` and the exit code follow GUT.
- **Not passed through**: GUT's `[WARNING]:` / `[INFO]:` and other lines below
  the error level; test-result lines (`Failed` etc., which go to `failures[]`);
  the frame lines of a GDScript backtrace (only the error text and the
  location line are kept). A single line is truncated to 400 characters; the
  same text appears once per shard (the flattened
  `summary.gut_diagnostics[]` is kept per shard, with no cross-shard
  de-duplication).
- **Attribution rule**: an engine error block whose backtrace frames fall
  under `res://tests/` and whose function name starts with `test` is not
  listed again — when a test fails because of it, the engine fragment is
  already in `failures[].detail`; when the test passes, it is a `push_error`
  that the test asserts as expected. Frames in a test file whose function
  name does not start with `test` (`_init` / `_static_init` / helpers at load
  time), or blocks attributable to no test, must be passed through.

## Output & exit codes

stdout is exactly one JSON object: `tool` is always `gut.run`, with the four
keys `{tool, ok, summary, failures}`. `summary` keys: `selection` / `plan` /
`concurrency` / `totals` / `shards` / `spawns`, plus `gut_diagnostics` when
error-level diagnostics exist. Key-by-key definitions:
[gut-and-doctor contract](../contracts/gut-and-doctor.md).

| exit | meaning | trigger |
|---|---|---|
| `0` | every shard `passed` (`ok=true`) | — |
| `1` | verdict fail (`ok=false`, stdout has JSON) | any test failure / timeout / launch failure / zero-test shard (`not_run`) / wait cap exceeded (`gate_wait_timeout`, the engine is never started) / empty selection / invalid or out-of-project selection entry / engine, GUT or project root unavailable / interrupted by SIGINT |
| `2` | usage error (no stdout JSON) | `--jobs < 1`, `gqt gut` without a subcommand, missing `--project-root`, unknown flag |

Each shard's status and reason are disclosed in `summary.shards[].status` /
`.reason`; failure details are in `failures[]`, each carrying its shard
number. A failed-test entry is `{shard, script, test, detail?}`: `detail` is
a bounded 400-character failure detail (the `[Failed]:` assertion message,
`at line N`, the engine continuation lines of `Unexpected Errors`, and the
first engine `ERROR:` line attributed to that test); an entry without a
detail omits the key.

## Failure semantics

- **Cold-channel launch failures are `launch_error`**: a cold shard whose
  engine exits non-zero without any GUT run evidence (`* test_…` or a
  `[Passed|Failed|Pending|Risky]` token) is reported as
  `status="launch_error"` / `reason="launch_error"` — binary cannot start,
  immediate non-zero exit, wrapper failure and load failure all take this
  state; a real test failure that produced run evidence stays
  `status="failed"` / `reason="tests_failed"`. In a multi-shard summary the
  same token appears in `shards[].status` and `failures[].reason`.
- **Load failures are consistent across both channels** (a test script with a
  syntax error, for example): the script that cannot be loaded is dropped from
  the execution list and named via `gut_diagnostics` (the `SCRIPT ERROR: Parse
  Error: …` text with its location line, `ERROR: Failed to load script …`,
  `source=godot` — the cold channel reads it from stderr, the resident channel
  from the merged leg log, since a resident shard's stderr is always empty);
  the remaining scripts run and are counted. `ok`, the exit code and
  `summary.totals` match the equivalent case where those scripts were never in
  the selection — the same selection under a different channel or shard count
  gives the same three. The dropped scripts are named in `shards[].scripts_dropped`
  (resident shards, absent when nothing was dropped) and are absent from
  `executed_scripts`. A shard whose whole selection is dropped does not affect
  `ok` and produces no `failures[]` entry; a run that executes zero tests in
  total is `not_run` (`ok=false`, exit 1) with a `{shard, reason:
  "no_tests_ran"}` entry per dropped shard. A wrapper script whose `load()` is
  non-null but `can_instantiate()==false` is dropped the same way.
- **Named host fatal exit**: a resident leg whose host exits without writing a
  response (precheck `quit(5)`, session fatal, …) ends as `status=run_error`
  with `shards[].reason` and the matching `failures[].reason` both the named
  `host_exit_no_response` (the `detail` is the host log tail), and `elapsed_s`
  is the real wait (< the wait cap) — it is not projected as `timeout`. A leg
  that really waits the full cap, and a cold-channel `--timeout` expiry, stay
  `timeout`.
- **Shell-side failures do not enter `gut_diagnostics`**: shard, slot wait,
  engine launch, gqt timeout and aggregation failures go through gqt's own
  named reasons in `failures[]`; the two kinds are distinguishable in the
  output. The engine slot wait cap and its overrides:
  [README.md](README.md) "Wait caps and `gate_wait_timeout`".

## Boundaries

1. **The selection criteria do not read `suffix`**: script enumeration reads
   only `.gutconfig.json`'s `dirs` / `prefix` / `include_subdirs` and
   `tests.exclude` (the same criteria as `measurement.classify`); a file-name
   suffix is not a criterion; the full face is always recursive. The
   equivalence between the enumeration and what the engine actually collects
   is backed by a real-engine comparison, not asserted by the criteria alone.
2. **The KOL full face is not a single-process lane**: the KingOfLikes full
   face mixes e2e / performance lanes that are not designed for a single
   process, so it does not suit a direct `gut run` default comparison; the
   comparison anchor is the **unit face**. To run the full face, confirm the
   lane shapes yourself.
3. **`executed_scripts` counts scripts GUT marks `Risky` as executed**:
   `executed_scripts` is the authoritative source of "scripts the engine
   actually executed", parsed from the script-header set in the GUT run
   stream; scripts GUT marks `[Risky]` are counted too (the same criterion
   as the comparison).
4. **A timed-out shard keeps only a narrow slice of output** (known
   limitation): a shard that really times out (waits the full `--timeout`)
   records no captured output in `summary.shards[]`; its `failures[]` entry's
   `detail` is only the last 400 characters of the captured tail. The cold
   channel's tail is "run stream + `--- gqt: stderr ---` + stderr", a resident
   shard's is the merged leg log; when stderr is not empty, those 400
   characters often hold only the end of stderr (for example the backtrace
   frame lines of an earlier engine error), so non-error progress lines in the
   run stream — which test is hanging — cannot be seen. Error-level lines
   printed before the timeout are still passed through via `gut_diagnostics`
   (when present). To locate a hang, reproduce it locally with that shard's
   scripts (isolated HOME, reusing or widening `--timeout`).
5. **Runs carry a current-test mark**: `gut run` (cold and resident shards)
   marks the running test through three engine metas — `gqt_cov_slot` is > 0
   only inside a test body — and there is no flag to turn it off. A cold
   shard writes one temporary hook file at `addons/gqt_test_mark_<run_id>.gd`
   in the real project tree and removes it (and its `.uid` sidecar) when the
   run ends. Field-level contract:
   [gut-and-doctor.md](../contracts/gut-and-doctor.md) §3.

A resident unresponsive leg (host exit or leg-level timeout) writes back its
actual wait as `elapsed_s`.

- The execution layer's interface (`run_once` / `open_session` / `run_legs`,
  the `Selection` projection and the routing rules) is architecture material:
  [gutexec.md](../architecture/gutexec.md).
- The static lint rules that keep engine launches inside the execution layer
  (rule S8), and the real-Godot runtime gate, are described in
  [`docs/engineering/README.md`](../engineering/README.md).

## Command reference

Aligned with the `--help` output of gqt 0.4.5.

### gut run

`gqt gut run --project-root <root> [--tests DIR_OR_GD ...] [--jobs N] [--timeout S] [--godot-bin <path>]`

| Argument | Default | Meaning |
|---|---|---|
| `--project-root <root>` | required | Target Godot project root containing `addons/gut/` (no upward discovery) |
| `--tests <DIR_OR_GD>` | full audit face (`res://tests/`, recursive) | Selection entries: a `res://` path or an in-project filesystem path, a directory or a `.gd` script; repeatable and comma-separated; paths outside the project root are rejected by name |
| `--jobs <n>` | `max(2, cpu//2)` requested (the engine concurrency gate's formula); the effective shard count is capped by the budget ([perf-budget.md](perf-budget.md)) | Shard count upper bound; `--jobs 1` is a single serial shard; values below 1 are a usage error |
| `--timeout <s>` | 600 (same as `gqt mutation`) | Per-shard GUT timeout seconds |
| `--godot-bin <path>` | omitted | Per-command Godot binary override; priority flag > env > PATH |
