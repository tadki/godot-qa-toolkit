# gqt runbook

Per-face usage guides for the `gqt` CLI. Each volume keeps typical examples up
front and a full command reference at the end.

| Face | When to enter | File |
|---|---|---|
| `gherkin` | `.feature` → versioned IR → generated GUT tests → run / contract-mutate | [gherkin.md](gherkin.md) |
| gherkin failures | A gherkin command failed, aborted or timed out; write and cleanup rules | [gherkin-failures.md](gherkin-failures.md) |
| `mutation` | Mutation-test `.gd` files: plan-first flow, examples, command reference | [mutation.md](mutation.md) |
| mutation selection | Which tests run for each mutant; calipers; continuation-line folding | [mutation-selection.md](mutation-selection.md) |
| mutation verdicts | Where the verdict baseline comes from; differential resume | [mutation-verdicts.md](mutation-verdicts.md) |
| mutation parallelism | Sharding, effective `jobs`, opt-in acceleration | [mutation-parallelism.md](mutation-parallelism.md) |
| mutation output | `summary` keys, conditional disclosure keys and ETA keys | [mutation-output.md](mutation-output.md) |
| mutation failures | Abort shapes, named failures, write boundaries | [mutation-failures.md](mutation-failures.md) |
| mutation equivalence | Equivalent mutants: built-in rules, the project ledger `.gqt-equivalents.json`, the `GQT_MUTATION_EQUIVALENCE` switch | [mutation-equivalence.md](mutation-equivalence.md) |
| `measure` chain | Overview, `measure suite`, `measure scope` | [measure.md](measure.md) |
| `measure run` | Dual-arm coverage measurement | [measure-run.md](measure-run.md) |
| measure failures | Named failures and boundaries of the measurement chain | [measure-run-failures.md](measure-run-failures.md) |
| `measure map-update` | Create, increment or rebuild the attribution map | [measure-map.md](measure-map.md) |
| map failures | Interrupted instrumentation; renewal failure shapes | [measure-map-failures.md](measure-map-failures.md) |
| map increments | What an incremental renewal reruns; status factors; caps | [measure-map-increment.md](measure-map-increment.md) |
| `measure diagnose` | Per-feature timing diagnostics; acceptance performance harness | [measure-diagnose.md](measure-diagnose.md) |
| CRAP risk | Formula, thresholds, `measure risk` and its inputs | [crap.md](crap.md) |
| CRAP failures | Not-scored records; `--performance-file` rules | [crap-failures.md](crap-failures.md) |
| Guards | `measure arch` / `parity` / `registry-diff` | [guards.md](guards.md) |
| `doctor` | Install consistency self-check | [doctor.md](doctor.md) |
| `gut` | Run a GUT test selection through the unified execution entry | [gut.md](gut.md) |
| Performance budget | How gqt caps workers and engines by free memory and CPU load; budget failures; host-level backstop | [perf-budget.md](perf-budget.md) |

## Command tree

```text
gqt
├─ gherkin compile / run / mutate
├─ mutation
├─ measure suite / scope / run / diagnose / map-update / coverage / complexity / arch / parity / registry-diff / risk
├─ gut run
└─ doctor
```

Unknown top-level commands exit `2`: there are no aliases and no deprecation
warnings.

## Global invocation

```bash
gqt <command> [args]    # equivalent entry point: python3 -m godot_qa_toolkit.cli <command> [args]
```

**`--project-root`** is the entry point for the target project; the tool never
guesses alternate project layouts. What each command needs under that root
(`addons/gut/gut_cmdln.gd`, `.gutconfig.json`, the strict
`addons/gqt_gherkin/` addon root) is stated in each face's Prerequisites.

Every command prints one JSON object on stdout. The envelope, the exit-code
table and the `gqt doctor` exception are defined in the contract:
[contract.md](../contract.md) is the entry, and
[envelope.md](../contracts/envelope.md) has the details. Commands that launch
Godot resolve the binary as `--godot-bin` > `GQT_GODOT_BIN` > PATH, and every
engine gqt launches runs in a fresh disposable `HOME` / `XDG_*` / `TMPDIR`,
destroyed on exit — a gqt run never reads or writes the real `user://`
(same contract). Branch on `0` vs non-zero, then parse stdout; missing JSON
means the tool crashed — treat it as untrustworthy, not as a verdict fail.

## Engines started by hand: isolate `HOME`

Applies to any Godot you start yourself — the acceptance directory, the full
GUT suite, a validator probe, an ad-hoc `-s` script. It does not apply to gqt
commands, which isolate every engine.

**A manual launch must use an isolated `HOME`.** Without it the engine resolves
`user://` to the real user directory
(`~/.local/share/godot/app_userdata/<Project>` on Linux,
`%APPDATA%\Godot\app_userdata\<Project>` for a win64 engine), where tests write
next to — and over — real saves, and any harness that walks `user://` walks
everything ever accumulated there. Prefer the project's own test entry or the
gqt commands; when a manual launch is unavoidable, wrap it:

```bash
ISO=$(mktemp -d /tmp/godot-iso-XXXXXX)
mkdir -p "$ISO"/{home,xdg-data,xdg-config,xdg-cache,tmp}
env HOME="$ISO/home" XDG_DATA_HOME="$ISO/xdg-data" XDG_CONFIG_HOME="$ISO/xdg-config" \
    XDG_CACHE_HOME="$ISO/xdg-cache" TMPDIR="$ISO/tmp" TMP="$ISO/tmp" TEMP="$ISO/tmp" \
    timeout 600 godot --headless --path . \
    -s res://addons/gut/gut_cmdln.gd -gdir=res://gherkin/generated -gexit
rm -rf "$ISO"
```

The wrapper is for a Linux-native Godot. A win64 engine started through WSL
keeps `user://` under `APPDATA`, so it also needs `APPDATA`, `LOCALAPPDATA`,
`TMP` and `TEMP` pointed at directories under `$ISO` (Windows-side UNC paths)
and shared through `WSLENV`; `isolated_godot_env()` in
`src/godot_qa_toolkit/gutexec/engine.py` is the reference for that split.
To check a wrapper: the real user directory's file count must not change
across the run.

## Wait caps and `gate_wait_timeout`

Every wait below is capped at `max(60, 4 × <leg timeout>)` seconds unless you
set it explicitly — the same explicit-over-derived rule as the measurement arm
timeout, so the cap follows each project's scale instead of a fixed constant.
There is no engine memory cap.

| Wait | Explicit override | When the cap is hit |
|---|---|---|
| Engine slot — every engine launch that takes a slot waits on the cross-process gate (capacity `GQT_GLOBAL_GODOT_SLOTS`, default `max(2, cpu//2)`) | `GQT_GATE_WAIT_TIMEOUT_S` | the engine is not started; reported as `gate_wait_timeout` |
| Budget — a command asks the performance budget for workers and engines before it runs; it queues when the machine is short of memory or CPU headroom | none (capped at `min(gate wait, 180s)`) | the command does not start; `failures[].reason` is `budget_wait_timeout`, or `budget_unavailable` when the ledger root is unusable; see [perf-budget.md](perf-budget.md) |
| Map lock — `.qa-cache/attribution-map.json.lock`, taken by every map renewal | `GQT_MAP_LOCK_WAIT_TIMEOUT_S` | `MapLockWaitTimeoutError` → `ok=false`, exit `1`; never continues without the lock |
| Map renewal, total — `measure map-update`, and the renewal run by `mutation` / `measure` preparation | `map-update --renew-budget <s>`, else `GQT_MAP_RENEW_BUDGET_S` | already spent at entry → `renewal budget exceeded`, nothing started; otherwise each leg's timeout is clamped to what remains. A renewal that completed is never turned into a failure |

`gate_wait_timeout` is a verdict of its own: never a pass, never a kill, never
a plain test failure.

| Command | How it shows up |
|---|---|
| `gut run` | a cold shard reports `summary.shards[].status` and `.reason` = `gate_wait_timeout`, with a `{shard, reason, detail}` entry in `failures[]`; exit `1` |
| `mutation` | cold channel: the mutant is `run_error` with `gate_wait_timeout — resource cap (named, not counted)`; a stopped baseline aborts the run with the same text. Worker channel: the session turns fatal (`gate_wait_timeout: …`), the open window is re-run cold, and the worker disclosure reports `decision: "worker_degraded_cold"` with the event in `fatal_events` |
| `gherkin run`, `gherkin mutate` | `failures[].reason` starts with `run_error: gate_wait_timeout:`, the same text in `summary.error`; exit `1` |
| `measure` | the leg's record carries `gqt_status: "gate_wait_timeout"`; whole-arm shards are also classified `resource_capped` and listed in `evidence.resource_capped_shards` |

Caps, overrides and the failure shapes are defined in
[envelope.md](../contracts/envelope.md).
