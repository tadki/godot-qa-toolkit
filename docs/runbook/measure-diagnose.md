# measure diagnose — per-feature timing diagnostics

## When to use

Diagnose per-feature acceptance timing under flag instrumentation, and compare
the shared-shard and per-feature process shapes with the acceptance
performance harness.

## Prerequisites

Same as the overview: [measure.md](measure.md) "Prerequisites". `measure
diagnose` needs GUT plus a resolvable Godot binary and a recipe from
`gqt measure suite`.

## Typical examples

```bash
# Per-feature timing diagnostics
gqt measure diagnose autoload systems --project-root . --recipe recipe.json \
  --features feature_a,feature_b --out diagnose.json
```

## Output & exit codes

- `tool` is `measure.diagnose`. The report is written to `--out` as the run
  proceeds (progress is written after each feature).
- Field-level definitions: [measure-run contract](../contracts/measure-run.md).

## Acceptance performance harness

`tests/integration/run_see1619_gherkin_perf.py` compares the **shared-shard
and per-feature process shapes within the same gqt branch** (not a cross-version
master comparison) on the same KOL input, reps, concurrency and an isolated
store, never extrapolating wall clock from process counts:

```bash
GQT_MEASUREMENT_GHERKIN_DISABLED=0 PYTHONPATH=src python3 -I tests/integration/run_see1619_gherkin_perf.py \
  --project-root <kol-copy> --godot "$GODOT" --aa 3 --rounds 3 \
  --report <work>/acceptance-perf.json
```

The environment prefix keeps the Gherkin arm on explicitly (`0` means the
same as the default, which already runs both arms). Reports use
`doc="see1619-gherkin-perf/1"` and per-round
`gherkin_wall_s`; resume rejects a `see1619-acceptance-perf/1`
document instead of mixing rounds.

- A/A noise samples come only from the independent shared-A block before the
  first B (`baseline_samples ≥ 3`); interleaved A/B pairs (`interleaved_pairs
  ≥ 3`) must follow that block, and starting interleaving with an insufficient
  baseline is a named batch failure.
- `speed_gate.ok` requires `median_ratio > threshold` **strictly** — equality
  is not a pass; reports carry absolute seconds, ratios and per-round
  process/shard accounts, and INCONCLUSIVE is never written as PASS.
- Batch rounds (`--mode A/B --round-index`) cannot bypass the merged summary:
  once `rounds_complete=true`, the exit code follows that summary (MEASURED →
  0, otherwise 1); incomplete reports resume under the same semantics.
- Disclosure limit: the summary does not carry the underlying
  `rc/exit_semantics` or gut-arm health; a single round's `rc=1/ok=false` is
  uncertified-by-design, and MEASURED only proves acceptance-arm validity plus
  round completeness plus the speed gate.

## Failure semantics

- Output paths that cannot be written are named failures with the same
  single-JSON shape as `measure run`: exit `1`, no traceback.
  - `measure diagnose --out` → progress file `diagnostic progress write
    failed: <path>: <reason>`, leg logs `diagnostic baseline log write
    failed: <path>: <reason>` / `diagnostic instrumented log write failed:
    <path>: <reason>`, final report `diagnostic report write failed: <path>:
    <reason>` (`summary.error` equals `failures[0].reason`).

## Boundaries

The instrumented leg of `measure diagnose` rewrites production files in place
and is covered by the same restore corridor as `measure run`:
[measure-run-failures.md](measure-run-failures.md) "Boundaries". The whole
diagnose run holds `<project_root>/.qa-cache/probe-rw.lock` — the same flock
used by `measure run`, incremental renewal and map building — so it waits
before any instrumentation write or backup record and never recovers another
holder's in-flight backup; a dead holder's leftover instrumentation is
recovered only after the lock is acquired.

## Command reference

### measure diagnose

`gqt measure diagnose <roots...> [--project-root <root>] --recipe <recipe.json> --features <k1,k2> --out <diagnose.json> [--timeout 480] [--godot-bin <path>]`

| Argument | Default | Meaning |
|---|---|---|
| `<roots...>` (positional) | required | Directories whose `.gd` files are instrumented |
| `--project-root <root>` | discover from roots/CWD | Target Godot project root; explicit value wins and invalid values fail loud |
| `--recipe <path>` | required | Measurement suite JSON (verify + feature lookup) |
| `--features <k1,k2>` | required | Comma-separated acceptance feature keys; recipe keys and requested keys (including `a+b` members) normalize non-`[A-Za-z0-9_]` characters to `_`, so `my-demo` and `my_demo` resolve identically |
| `--out <path>` | required | Diagnostic report JSON path (progress written after each feature); the parent directory must already exist — a failed write is a named failure |
| `--timeout <s>` | 480 | Per-leg GUT timeout seconds |
| `--godot-bin <path>` | omitted | Per-command Godot binary override |
