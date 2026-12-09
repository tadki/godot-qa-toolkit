# gqt runbook

Per-face usage guides for the `gqt` CLI. Each face keeps typical examples up
front and a full command reference at the end.

| Face | When to enter | File |
|---|---|---|
| `gherkin` | `.feature` → versioned IR → generated GUT tests → run / contract-mutate | [gherkin.md](gherkin.md) |
| `mutation` | Mutation-test `.gd` files (selection, kill verdicts, diff resume, single-site reruns) | [mutation.md](mutation.md) |
| `gut` | Run a GUT test selection through the unified execution entry — full audit face by default, sharded parallel; cold vs resident routing | [gut.md](gut.md) |
| `measure` chain | Build a measurement suite, print scope classes, run dual-arm coverage (GUT + gherkin by default), diagnose features, refresh the attribution map | [measure.md](measure.md) |
| CRAP risk | Rank functions by CRAP score; coverage and complexity as inputs | [crap.md](crap.md) |
| Guards & doctor | Architecture guard, CC parity, registry diffs, install self-check | [guards.md](guards.md) |

## Command tree

```text
gqt
├─ gherkin compile / run / mutate
├─ mutation
├─ measure suite / scope / run / diagnose / map-update / coverage / complexity / arch / parity / registry-diff / risk
├─ gut run
└─ doctor
```

Old top-level commands (`accept`, `arch`, `attr-update`, `canonical`,
`canonical-diagnose`, `complexity`, `coverage`, `parity`, `recipe`,
`registry diff`, `risk`) are gone with no compatibility layer — calling one
exits `2`, with no aliases or deprecation warnings.

## Global invocation

```bash
gqt <command> [args]    # equivalent entry point: python3 -m godot_qa_toolkit.cli <command> [args]
```

Every command prints exactly one JSON object on **stdout**
(`ensure_ascii=False`, indent 2):

```json
{"tool": "<gherkin|mutation|measure.<leaf>|gut.run>", "ok": true, "summary": {}, "failures": []}
```

| exit | meaning | trigger |
|---|---|---|
| `0` | verdict pass (`ok=true`) | any command |
| `1` | verdict fail (`ok=false`, stdout has JSON) | verdict fail / run_error abort / missing target or GUT runner / output path that cannot be written / invalid external JSON input |
| `2` | usage/loading error, **no stdout JSON** | argparse argument error; `doctor` install mismatch |

Automation should branch only on `0` vs non-zero, then parse the stdout JSON
to distinguish failure shapes. Missing JSON means the tool crashed — treat it
as untrustworthy, not as a verdict fail. `gqt doctor` is the exception: its
self-check JSON goes to **stderr** and stdout stays empty.

**`--project-root`** is the only entry point for the target project; the tool
never guesses alternate project layouts. GUT-driven commands require
`<root>/addons/gut/gut_cmdln.gd`; the measurement chain requires
`.gutconfig.json` and `addons/gqt_gherkin/features/`. Gherkin reads only the
strict `addons/gqt_gherkin/` addon root, including its schema, harness, and
validator; other feature or harness roots are not fallback candidates.

**Godot binary**: commands that launch Godot resolve it as
**`--godot-bin` > `GQT_GODOT_BIN` > PATH**. An unusable explicit path becomes a
`BinaryConfigError` (`ok=false` JSON, exit 1, no traceback).
`gherkin compile`, `measure suite/scope/arch/complexity/parity/registry-diff` and
`doctor` never launch Godot.

**Isolation**: every engine gqt launches runs with a fresh disposable `HOME` /
`XDG_*` / `TMPDIR`, destroyed on exit — a gqt run never reads or writes the real
`user://`.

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
