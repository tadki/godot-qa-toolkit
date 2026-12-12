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
# (jobs = max(2, cpu//2))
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

- **Load failures on both channels** (a test script with a syntax error, for
  example): GUT itself prints one `[WARNING]: Ignoring script …` line, skips
  that script, does not interrupt, and returns rc=0. That warning is not
  passed through; the cause (`SCRIPT ERROR: Parse Error: …` with its location
  line, `ERROR: Failed to load script …`) is in Godot's error lines and is
  passed through via `gut_diagnostics` on both channels — the cold channel
  reads it from stderr, the resident channel from the merged leg log (a
  resident shard's stderr is always empty).
  - **Cold channel** (one shard and the cold channel can express the
    selection, for example `--jobs 1`, or a selection that forms a single
    shard by itself): as with GUT, `ok=true`, exit 0; the script is not
    executed and is absent from `executed_scripts`.
  - **Resident channel** (two or more shards, or a single shard whose
    selection the cold channel cannot express): a script that cannot be
    loaded is rejected by the host precheck — `ok=false`, exit 1; the shard
    has `status=timeout`, `reason=timeout` and `elapsed_s≈0` (it ends
    immediately, it does not wait for the timeout), `failures[]` carries that
    shard's entry, and the `detail` tail contains
    `GQT_DIRECT_SCRIPTS_FAIL path=<script>`.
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

Known limitation: a resident timed-out shard reports `elapsed_s=0.0` (the
timed-out leg's elapsed time is not written back).

- The execution layer's interface (`run_once` / `open_session` / `run_legs`,
  the `Selection` projection and the routing rules) is architecture material:
  [gutexec.md](../architecture/gutexec.md).
- The static lint rules that keep engine launches inside the execution layer
  (rule S8), and the real-Godot runtime gate, are described in
  [`docs/engineering/README.md`](../engineering/README.md).

## Command reference

Aligned with the `--help` output of gqt 0.4.4.

### gut run

`gqt gut run --project-root <root> [--tests DIR_OR_GD ...] [--jobs N] [--timeout S] [--godot-bin <path>]`

| Argument | Default | Meaning |
|---|---|---|
| `--project-root <root>` | required | Target Godot project root containing `addons/gut/` (no upward discovery) |
| `--tests <DIR_OR_GD>` | full audit face (`res://tests/`, recursive) | Selection entries: a `res://` path or an in-project filesystem path, a directory or a `.gd` script; repeatable and comma-separated; paths outside the project root are rejected by name |
| `--jobs <n>` | `max(2, cpu//2)` (the engine concurrency gate's formula) | Shard count upper bound; `--jobs 1` is a single serial shard; values below 1 are a usage error |
| `--timeout <s>` | 600 (same as `gqt mutation`) | Per-shard GUT timeout seconds |
| `--godot-bin <path>` | omitted | Per-command Godot binary override; priority flag > env > PATH |
