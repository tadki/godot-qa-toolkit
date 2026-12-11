<div align="center">

# godot-qa-toolkit

**QA toolchain for Godot / GDScript — one machine-readable JSON verdict per command.**

[![ci-pytest](https://github.com/tadki/godot-qa-toolkit/actions/workflows/ci-pytest.yml/badge.svg)](https://github.com/tadki/godot-qa-toolkit/actions/workflows/ci-pytest.yml)
![python](https://img.shields.io/badge/python-3.10%2B-blue)

</div>

---

`gqt` is an independent CLI that answers *"does this project pass, and where is
the risk?"* with verdicts a machine can act on. It drives the **tested
project's own GUT suite** headlessly and emits exactly one JSON object per
command. An explicit `--project-root` wins; when omitted, mutation and
measurement commands discover the nearest `project.godot` by walking up from
the target path or CWD, and fail loudly if none exists.

## Why gqt

- **CRAP risk scoring, first class.** Rank functions by Change Risk
  Anti-Patterns — `CRAP = cc² × (1 − c)³ + cc`, with `c` the raw 0–1 line
  coverage (never pre-rounded). `score > 8.0` marks a function as high risk;
  no valid coverage denominator means no score, never a fake one.
  CRAP is a ranking and governance signal, not a hidden CI gate.
- **One JSON contract.** Every command prints `{"tool", "ok", "summary",
  "failures"}` on stdout; exit `0` = pass, `1` = fail, `2` = caller error.
  Unmeasured code is a fail signal, never a silent skip.
- **Gherkin acceptance pipeline.** `.feature` files compile to a versioned IR
  and generated GUT tests, then run and contract-mutate inside your project —
  full-matrix mutation proves the assertions actually bite. No steps registry;
  tests call your project's `addons/gqt_gherkin/harness.gd` adapter.
- **Mutation testing that picks the right tests.** Line-level runtime facts are
  the primary truth: each mutant uses the tests that executed its source line
  (a site on a continuation line counts as its statement's first line), and
  sites with identical test sets share one generated test glob and baseline.
  Explicit line ranges and stable-id reruns use the same line-level mapping —
  a line-range rerun reuses settled verdicts like the default path, while a
  stable-id rerun always executes fresh. Function/file views remain explicit
  calibration and fallback options. An unusable map fails loudly, while the
  full face runs only under `--select
  full`. Each project keeps exactly one attribution map at
  `.qa-cache/attribution-map.json`; preparation renews it whenever it is
  missing or stale, and `gqt measure map-update` refreshes it on demand. Mutants execute in disk shadow slots (your real repo is never written),
  differential resume re-runs only unproven verdicts, and kills are judged as
  newly-failing test sets, never by exit codes.
- **Measurement, one instrumentation pass.** `measure suite` builds
  the hashed suite definition; `measure run` executes the full GUT arm and
  the gherkin suite, and their line sets are **unioned, never averaged**.
  `GQT_MEASUREMENT_GHERKIN_DISABLED=1` pauses the gherkin arm; while it is
  paused, a valid ordinary GUT-only run exits `0` with
  `certification=uncertified`. With attribution enabled, the same run records
  per-test/per-script covered lines, derives file/function views, and lets
  mutation project the matching Coverage Store without a second
  instrumentation or GUT pass.
- **Guards and self-checks.** A Pure Core architecture guard, CC parity,
  registry snapshot diffs, and `gqt doctor`, which reports which checkout the
  editable install runs and its HEAD.
- **Scope rules, not guesses.** An optional `.gqt-scope.json` whitelists the
  production files and blacklists them with reasons; test discovery reuses
  `.gutconfig.json` and the gherkin features directory instead of a second
  configuration. `gqt measure scope` prints the resolved production /
  non-production / test / non-test classes, and the rules file is bound into
  the attribution map's freshness. CRAP risk (`measure risk`) scores production
  `.gd` targets only: a non-production target — test adapters such as a
  project's `addons/gqt_gherkin/` included — is rejected by name
  (`target_not_in_map_universe`) before any GUT run.

## The CLI

Five top-level entries — the whole surface fits on one screen:

```text
gqt
├─ gherkin compile / run / mutate          # Gherkin acceptance pipeline
├─ mutation                                # mutation testing (truth-map selection)
├─ measure suite / scope / run / diagnose / map-update
│           coverage / complexity / arch
│           parity / registry-diff / risk  # measurement & diagnostic lanes
├─ gut run                                 # run a GUT selection (sharded, unified entry)
└─ doctor                                  # editable-install self-check
```

## Quick start

Install from a release tag (no PyPI channel):

```bash
pip install "git+https://github.com/tadki/godot-qa-toolkit.git@v0.4.4"
gqt --help     # sanity-check the installed entry points
```

For a development checkout: `bash scripts/install.sh` installs that tree as the
system-wide editable install of `gqt`. Re-run it only to point the install at
a different checkout, or to refresh packaging metadata after a release or a
dependency / entry-point change — moving HEAD inside the same checkout needs no
reinstall, because the editable install imports the current source directly. In
that setup, `gqt doctor` reports which checkout the install runs and its HEAD,
and whether they match the checkout you are in (`ok`, `ok_multi_checkout`,
`mismatch`, `not_installed`, `skipped`; a standalone install with no toolkit
tree in sight is skipped gracefully, not reported as an error).

**Prerequisites for the GUT-driven commands** (`mutation`, `measure coverage`,
`measure run`, `gherkin run|mutate`, `gut run`):

- The project root contains `addons/gut/gut_cmdln.gd`. Pass `--project-root`
  explicitly for an unambiguous target; otherwise mutation and measurement
  commands discover the nearest `project.godot` from the target path or CWD.
  A fresh real Godot project with an incomplete `.godot` cache is automatically
  imported once; set `GQT_AUTO_IMPORT=0` to disable that bootstrap.
- A resolvable Godot binary: per-command `--godot-bin` wins, then
  `GQT_GODOT_BIN`, then the first `godot` on `PATH`.
- For the Gherkin pipeline: the strict addon root
  `res://addons/gqt_gherkin/` contains `features/*.feature`, `schema.json`,
  `validator.gd`, and `harness.gd` implementing
  [`docs/templates/testing_api.gd.md`](docs/templates/testing_api.gd.md).
  Alternate feature or harness roots are rejected. `compile` performs the pure
  schema handshake without launching Godot or resolving a Godot binary;
  `compile --write` and `--keys` additionally require the GUT runner file but
  not a Godot binary. The harness implementation is needed only when generated
  tests execute. `run` / `mutate` additionally run the addon validator before
  business GUT execution.

Typical calls:

```bash
# Gherkin acceptance: compile, run, contract-mutate
gqt gherkin compile addons/gqt_gherkin/features/foo.feature --project-root . --write
gqt gherkin run    --project-root . --key foo
gqt gherkin mutate --project-root . --key foo

# Run the project's GUT suite (full audit face by default, sharded parallel;
# --jobs 1 is a single serial shard)
gqt gut run --project-root .
gqt gut run --project-root . --jobs 1
gqt gut run --project-root . --tests res://tests/unit/

# Mutation testing (default: line-level truth-map selection)
gqt mutation src/save/save_manager.gd --project-root . --budget 50

# Changed .gd files from git diff HEAD, or compact line-level addressing
gqt mutation --project-root .
gqt mutation src/save/save_manager.gd#10-20,30 --project-root .

# Caliper rerun by line range / multi-segment range / stable mutant id
gqt mutation src/save/save_manager.gd --project-root . --lines 10-20,30,35-40
gqt mutation src/save/save_manager.gd --project-root . \
  --mutation "src/save/save_manager.gd#func:save#2"

# Single file across a worker pool (default pool = max(2, cpu//2))
gqt mutation <file> --project-root . --jobs 8

# Line coverage with a minimum gate (branch coverage is observational)
gqt measure coverage src/save/save_manager.gd --project-root . --min-percent 80

# Static complexity measurements and architecture guard
gqt measure complexity src/systems --warn 10 --max 15
gqt measure arch src/systems

# CRAP risk ranking for candidate files
gqt measure risk src/save/save_manager.gd --project-root . --report shadow-report.json

# Measurement (both arms by default) → CRAP records
gqt measure suite --project-root . --out recipe.json
gqt measure run autoload systems --project-root . --recipe recipe.json --out report.json

# Refresh the project's attribution map / print the scope classes it is built over
gqt measure map-update --project-root .
gqt measure scope --project-root .
```

## Output & exit codes

One JSON object on stdout per command (`doctor` is the documented exception:
its self-check JSON goes to stderr):

| exit | meaning | stdout |
|---|---|---|
| `0` | verdict pass (`ok=true`) | JSON |
| `1` | verdict fail (`ok=false`): target failed, unmeasured, or aborted run | JSON |
| `2` | **caller error**: bad arguments (argparse) / `doctor` install mismatch | none (stderr only) |

Non-positive mutation `--budget` / `--jobs` / `--timeout` values, a
non-positive `measure run --timeout`, and a malformed `--lines` specification
are caller errors: exit `2`, readable stderr, no stdout JSON. Runtime
failures — a malformed GDScript target, an output path that cannot be
written, or invalid external JSON input (a snapshot of the wrong shape, a
retired or mis-shaped key in a performance file) — instead return exit `1`
with one flat JSON envelope (`summary.error` plus a `failures[]` entry
naming the cause) and no traceback; some exits add named keys such as
`reason` / `reason_detail` / `suggested_action` or `measurement_error` (see
[`docs/contract.md`](docs/contract.md) §3).

Branch only on `0` vs `!= 0`, then parse stdout to distinguish failure shapes.
Missing JSON means the tool itself crashed — treat it as untrustworthy, not
as a verdict fail.

## Documentation

Start from the **[documentation index](docs/README.md)**: every doc, what it
is for, and which writing contract applies. To add or change a doc, follow
[`docs/doc-maintenance.md`](docs/doc-maintenance.md).

- **[Runbook](docs/runbook/README.md)** — per-face usage guides with typical
  examples and full command references (gherkin / mutation / gut / measure /
  CRAP / guards & doctor).
- **[`docs/contract.md`](docs/contract.md)** — machine contract source of
  truth: per-command flags, JSON fields, sentinel shapes, cache and write
  boundaries, schema versions.
- **[`docs/mutation-architecture.md`](docs/mutation-architecture.md)** —
  mutation design rationale: disk shadow slots, differential resume, worker
  channel, freshness proofs; §13 covers the shared GUT execution layer
  (`gutexec`): its entry points, test-face projection, the M8 `gqt gut run`
  command, and the removal of the old-location forwarding modules.
- **[`docs/templates/`](docs/templates/)** — adoption spec, Gherkin gauntlet
  script, `testing_api.gd` adapter and probe library templates.
- **[`docs/new-checker.md`](docs/new-checker.md)** — how to add a new checker
  to the toolchain.
- **[`docs/testing.md`](docs/testing.md)** — the toolkit's own test suite:
  fast lane vs. `real_godot` lane, strict markers, the static lint gate,
  read-only project templates with per-test real-copy clones, recorded
  replay backed by a real-machine re-record comparison, the standalone
  runtime isolation gate (one local command runs the real-Godot suite in
  parallel shards and aggregates), and the non-blocking real-machine CI
  gate (`ci-realmachine`) that is scheduled to run it twice a day and
  notifies on red.

Upgrading from v0.2.x? v0.3.0 collapsed the CLI into four entries
(gherkin / mutation / measure / doctor); a fifth, `gut`, was added later
(SEE-1706). Old top-level commands exit `2` with **no compatibility layer**.
The rename map is in [`docs/contract.md`](docs/contract.md) §2.

## Versioning

Consumers pin by **git tag**; `pyproject.toml` `version` is the single source
of truth and must equal the tag (currently `0.4.4` ↔ `v0.4.4`). Below `1.0` a
minor bump may carry breaking CLI/contract changes (`v0.2.0` and `v0.3.0`
both did); from `1.0` on, breaking changes require a major.

## Development

```bash
bash scripts/install.sh     # editable-install this tree (PEP 668 retry included); re-run only to repoint or to refresh metadata
pytest                      # fast lane only (PYTHONPATH=src for a pinned tree)
```

With several worktrees on one machine, run tests against the exact tree you
mean: `PYTHONPATH="$PWD/src" python -m pytest tests/ -q`. pytest is configured
with `--import-mode=importlib` so a stale editable egg-link cannot hijack the
suite's own imports.

The suite has two lanes. The default command runs the **fast lane** only: tests
marked `real_godot` are deselected, and every unmarked test gets a stub Godot
binary, so the result is the same whether or not Godot is installed. Tests that
launch a real engine must be selected explicitly, on a machine that has Godot
and a GUT addon. The command below is the quick developer path; it is not the
acceptance basis. The official path for the real-Godot lane is the standalone
runtime isolation gate, which runs every case in its own process and ends with
one aggregate verdict — locally one command runs all shards in parallel:

```bash
PYTHONPATH="$PWD/src" python3 -m pytest tests/ -m real_godot
```

Strict markers, the static lint gate, the read-only-template / real-copy-clone
pattern for real-Godot tests, the recorded-replay cases, the standalone runtime
isolation gate, and the non-blocking real-machine CI gate that runs it on a
schedule are covered in [`docs/testing.md`](docs/testing.md).

## Design principles

- **Machine-decidable outcomes** — no agent or heuristic scoring inside tool
  code; every verdict is reproducible from the inputs.
- **One JSON contract** — uniform `{tool, ok, summary, failures}` and
  `0`/`1`/`2` exits across the toolchain.
- **Unmeasured is a fail** — unconvertible code, unscanned targets and silent
  skips are structural failures, never swallowed.
- **Honest degradation** — caches, locks and resume stores degrade to safe,
  explicitly-disclosed behavior instead of wrong answers.
- **Bounded discovery** — an explicit `--project-root` wins; otherwise the
  nearest `project.godot` is discovered by walking up from the target/CWD.
  Invalid explicit roots and discovery failures are loud; unrelated directory
  or repository layouts are never guessed.
