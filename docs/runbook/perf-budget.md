# Performance budget — how gqt decides how many workers and engines to run

## When to use

Read this page when a gqt command waits before starting, reports `budget_wait_timeout` or `budget_unavailable`, runs with fewer workers than you asked for, or when several gqt processes share one machine. For what a single command's flags mean, read that command's page; for the module itself read `docs/architecture/perf.md`.

## Prerequisites

- A writable directory for the machine-level ledger. By default `/var/tmp/gqt-perf-<uid>/`; override with `GQT_PERF_BUDGET_DIR`.
- Linux `/proc` (memory, load average, optional cgroup v2 files). gqt reads it; it never changes host systemd units, cgroup limits, or kernel parameters.

## Typical examples

```bash
# Run a command against an isolated ledger root (for example in CI or a container)
GQT_PERF_BUDGET_DIR=/tmp/gqt-perf-ci gqt measure complexity /path/to/scripts

# Inspect what the budget granted: plan.effective holds granted / requested / clamped / reason
gqt measure complexity /path/to/scripts | jq '.summary.perf.plan.effective'

# Force serial execution: --jobs 1 is never scaled up by the budget
gqt mutation player.gd --project-root . --jobs 1

# Emergency fallback: the old CPU-only formula, no ledger participation (stderr warning is printed)
GQT_PERF_SCHEDULER=legacy_cpu_only gqt measure complexity /path/to/scripts
```

## How the budget is computed

- The cap is the smaller of what memory allows and what CPU allows; it is computed from `MemAvailable` (narrowed by cgroup v2 limits when present) and from the 1-minute load average minus the CPU weight gqt already holds.
- Memory keeps a reserve of `max(2048, 12%)` MiB. CPU keeps a 25% headroom and always allows at least 1 lane; memory can allow 0, in which case the command queues.
- The default worker count, an explicit `--jobs`, `GQT_MUTATION_JOBS_CAP`, and the map shard widths (`--shard-width`, `--gherkin-shards`, and their `GQT_MAP_*` variables) are all capped by it. `--jobs 1` stays 1.
- When an explicit value is reduced, the output names the reason: `jobs_limit_reason` is `memory_budget` or `load_budget` (`jobs_cap` when the env cap is the tightest limit).
- Single-process static commands (`measure suite / scope / complexity / arch / registry-diff`) register weight 1 and never wait.
- `--dry-run` only previews: it never queues, never takes a lease, and writes nothing to the ledger.

## Host-level safety net (operator task)

The budget is cooperative: it only constrains gqt processes that use the ledger. Put a hard backstop on the host so that a miscalculation, a process without the ledger, or the `legacy_cpu_only` fallback cannot take the machine down. gqt never modifies host systemd units, cgroup settings, or kernel parameters; apply these yourself.

| Setting | Where | What it does |
|---|---|---|
| `MemoryMax=` | systemd unit that runs gqt (a service, a `systemd-run --scope -p MemoryMax=8G …`, or a user slice) | Hard memory ceiling for the whole gqt process tree; the kernel reclaims or kills what exceeds it |
| `MemoryHigh=` | same unit | Softer throttle point below `MemoryMax`, to shed load before the hard limit |
| `OOMPolicy=` | same unit | What happens to the unit when the kernel OOM-kills a member: `stop`, `continue`, or `kill` (the whole unit) |
| `OOMScoreAdjust=` | same unit | Makes gqt workers the preferred OOM victims (`OOMScoreAdjust=500`), ahead of databases, editors, and the daemon |
| `memory=` / `swap=` | `.wslconfig` (`[wsl2]` section) on the Windows host | Bounds the memory and swap of the whole WSL 2 VM; `MemAvailable` inside gqt is measured against this |

Notes: a transient scope takes the same properties, for example `systemd-run --scope -p MemoryMax=8G -p OOMScoreAdjust=500 <command>`. On WSL, `.wslconfig` needs `wsl --shutdown` to take effect. gqt's own `oom_score_adj` handling (default `+500` on pool workers, `GQT_PERF_OOM_SCORE_ADJ=0` to turn it off) writes only the gqt worker processes' own setting.

## Output & exit codes

- On success, commands that asked the budget add `summary.perf` to the JSON envelope: `schema` (`gqt-perf-plan/1`), `plan` (the granted plan: `decision`, `entry`, `mode`, `run`, `effective`, `limits`, `replan`, `quota`, `telemetry`) and `actual` (what really happened: `granted`, `peak_inflight`, `waited_ms`, `replans`, `downgrades`, `upgrades`, `engine_peak`). Existing keys keep their meaning.
- Exit `0`: the command ran (possibly with fewer workers than requested). Exit `1`: verdict failed or a named budget failure (JSON on stdout). Exit `2`: usage error (no JSON on stdout).

## Failure semantics

| Symptom | Cause | What to do |
|---|---|---|
| `failures[].reason` = `budget_wait_timeout`, exit `1` | The machine stayed too busy to grant the minimum unit within the wait cap (`min(gate wait, 180s)`) | Wait for the load to drop, run fewer gqt processes at once, or lower the request (`--jobs`, shard widths); do not retry in a loop |
| `failures[].reason` = `budget_unavailable`, exit `1` | The ledger root cannot be created, is not a directory, or is not owned by the current uid | Fix or point `GQT_PERF_BUDGET_DIR` at a writable directory owned by you |
| `jobs_limit_reason` = `memory_budget` or `load_budget` | An explicit `--jobs` was reduced by the dynamic cap | Nothing is wrong; read `summary.perf.plan.effective` for granted versus requested |
| `jobs_limit_reason` = `jobs_cap` | `GQT_MUTATION_JOBS_CAP` is the tightest limit | Raise or unset the variable |
| stderr `perf: GQT_PERF_SCHEDULER=legacy_cpu_only — …` | The fallback is active: no ledger, no memory view | Use it only for emergencies; remove the variable afterwards |
| stderr `perf: invalid GQT_PERF_OOM_SCORE_ADJ=…` | The variable is not an integer | Set an integer (`0` disables) or unset it |
| Fewer shards than `--shard-width` / `--gherkin-shards` | The resolved width was clamped to the effective plan width | Expected under load; the source strings still show the original resolution |

## Boundaries

- Commands called programmatically (a handler invoked directly, without `cli.main`) do not get a command-level `summary.perf`; core modules return their block in the return value. Open a scope explicitly with `perf.open_command_scope()` when the projection is needed.
- Non-gqt load and gqt processes running an older build do not register in the ledger; they only enter the budget through free memory and the load average.
- The budget does not change `--timeout` or renewal time limits, and it never silently falls back to serial without a ledger entry.

## Command reference

Aligned with gqt 0.4.5 (`--jobs`, `--shard-width`, and `--gherkin-shards` are listed on each command's page).

| Variable | Default | Meaning |
|---|---|---|
| `GQT_PERF_BUDGET_DIR` | `/var/tmp/gqt-perf-<uid>` | Machine-level ledger root; the only override |
| `GQT_PERF_SCHEDULER` | unset (`dynamic`) | `legacy_cpu_only` restores the CPU-only formula and leaves the ledger |
| `GQT_PERF_OOM_SCORE_ADJ` | `500` in dynamic mode; not written in fallback mode | `oom_score_adj` for pool workers; `0` disables; an invalid value warns and falls back |
| `GQT_MUTATION_JOBS_CAP` | unset | Lower the mutation job cap; still capped by the dynamic cap |
