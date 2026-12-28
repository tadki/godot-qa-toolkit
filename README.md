<div align="center">

# godot-qa-toolkit

**QA toolchain for Godot / GDScript — one machine-readable JSON verdict per command.**

[![ci-bazel](https://github.com/tadki/godot-qa-toolkit/actions/workflows/ci-bazel.yml/badge.svg)](https://github.com/tadki/godot-qa-toolkit/actions/workflows/ci-bazel.yml)
![python](https://img.shields.io/badge/python-3.12%2B-blue)

</div>

---

`gqt` is an independent CLI that answers *"does this project pass, and where is
the risk?"* with verdicts a machine can act on. It drives the **tested
project's own GUT suite** headlessly and emits exactly one JSON object per
command.

## Why gqt

- **CRAP risk scoring, first class.** `CRAP = cc² × (1 − c)³ + cc` ranks
  functions by complexity and raw line coverage; `score > 8.0` is high risk,
  and no valid coverage denominator means no score.
- **One JSON contract.** Every command prints `{"tool", "ok", "summary",
  "failures"}` on stdout. Unmeasured code is a fail signal, never a silent skip.
- **Gherkin acceptance pipeline.** `.feature` files compile to a versioned IR
  and generated GUT tests, then run and contract-mutate inside your project.
- **Mutation testing that picks the right tests.** Each mutant runs the tests
  that executed its source line, in disk shadow slots, with differential resume.
- **Measurement in one instrumentation pass.** `measure run` unions the line
  sets of the full GUT arm and the gherkin arm, and records the attribution
  that mutation and CRAP reuse.
- **Guards and self-checks.** A Pure Core architecture guard, CC parity,
  registry snapshot diffs, and `gqt doctor`.

## The CLI

Five top-level entries:

```text
gqt
├─ gherkin compile / run / mutate          # Gherkin acceptance pipeline
├─ mutation                                # mutation testing
├─ measure suite / scope / run / diagnose / map-update
│           coverage / complexity / arch
│           parity / registry-diff / risk  # measurement & diagnostic lanes
├─ gut run                                 # run a GUT selection (sharded, unified entry)
└─ doctor                                  # editable-install self-check
```

Old top-level commands are gone without a compatibility layer: calling one
exits `2`.

## Quick start

```bash
pip install "git+https://github.com/tadki/godot-qa-toolkit.git@v0.4.5"
gqt --help     # sanity-check the installed entry points

# Run the project's GUT suite (full audit face, sharded parallel)
gqt gut run --project-root .

# Mutation testing (default: line-level truth-map selection)
gqt mutation src/save/save_manager.gd --project-root . --budget 50

# Single file across a worker pool (default pool = max(2, cpu//2))
gqt mutation <file> --project-root . --jobs 8

# CRAP risk ranking for candidate files
gqt measure risk src/save/save_manager.gd --project-root . --report shadow-report.json
```

GUT-driven commands (`mutation`, `measure coverage`, `measure run`,
`gherkin run|mutate`, `gut run`) need:

- A Godot project root with `addons/gut/gut_cmdln.gd`. Pass `--project-root`
  explicitly, or let mutation and measurement discover the nearest
  `project.godot` from the target path or CWD.
- A resolvable Godot binary: `--godot-bin`, then `GQT_GODOT_BIN`, then `PATH`.
- For the Gherkin pipeline: the addon root `res://addons/gqt_gherkin/` with its
  `schema.json`, `validator.gd`, `harness.gd` and `features/`.

More commands and per-face workflows: [Runbook](docs/runbook/README.md).

## Output & exit codes

One JSON object on stdout per command; `gqt doctor` is the documented
exception and writes its self-check JSON to stderr.

| exit | meaning |
|---|---|
| `0` | verdict pass (`ok=true`) |
| `1` | verdict fail (`ok=false`): target failed, unmeasured, or aborted run |
| `2` | caller error (bad arguments, or a `doctor` install mismatch) |

Branch on `0` vs `!= 0`, then parse stdout. Missing JSON means the tool itself
crashed: treat it as untrustworthy, not as a verdict fail. Field-level
definitions: [contract](docs/contract.md).

## Documentation

Start from the **[documentation index](docs/README.md)**: every doc, what it is
for, and which writing contract applies.

- [Runbook](docs/runbook/README.md) — per-face usage guides.
- [Contract](docs/contract.md) — the machine contract: flags, JSON fields,
  exit codes, write boundaries.
- [Architecture](docs/architecture/overview.md) — module layering, dependency
  red lines, artifact ownership.
- [Decision records](docs/adr/) — why the design is what it is.
- [Adoption templates](docs/templates/) — `testing_api.gd` adapter, probe
  library, Pure Core skeleton.

To add or change a doc, follow [`docs/doc-maintenance.md`](docs/doc-maintenance.md).

## Versioning

Consumers pin by **git tag**; `pyproject.toml` `version` must equal the tag
(currently `0.4.5` ↔ `v0.4.5`). Below `1.0` a minor bump may carry breaking
CLI or contract changes.

## Development

```bash
bash scripts/install.sh     # editable-install this tree
bazel test --test_tag_filters=-real_godot //...   # daily fast lane (Bazel selection + cache)
bazel test //...            # local full selection: fast lane + real-Godot lane
bazel test --test_tag_filters=real_godot //... --local_test_jobs=4   # real-Godot lane only
PYTHONPATH="$PWD/src" python3 -m pytest tests/    # native pytest, kept as control
```

Required CI checks are `Fast pytest (affected)` (fast lane, selected by
`--test_tag_filters=-real_godot`) and `Real-Godot tests (affected)` (real-Godot
lane, `--test_tag_filters=real_godot` with `--local_test_jobs=4`), both run by
Bazel on non-Draft PRs (Draft PRs skip; `ready_for_review` triggers). Never run
Bazel in the main checkout (`/home/jerry/tools/godot-qa-toolkit`); run Bazel
only in a managed worktree or an isolated copy. With several worktrees on one
machine, run native pytest against the exact tree you mean:
`PYTHONPATH="$PWD/src" python3 -m pytest tests/`. Lanes, lint gates and the
real-Godot runtime gate: [`docs/engineering/README.md`](docs/engineering/README.md).
