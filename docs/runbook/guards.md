# Guards — arch / parity / registry-diff

## When to use

- `measure arch`: turn the Pure Core boundary into a machine gate (keep engine
  API / scene-tree access out of pure logic).
- `measure parity`: check whether the two CC collection pipelines (oracle
  registry vs radon) agree function by function, to locate measurement drift.
- `measure registry-diff`: compare two registry snapshots to govern net function
  add/remove/edit outcomes.

## Prerequisites

- arch / parity / registry-diff: only source paths; no Godot, no GUT.
- Cross-snapshot comparisons require both snapshots to come from the same
  collection toolchain (same gqt version).

## Typical examples

```bash
# Pure Core architecture guard (rules v1: extends whitelist /
# no engine API / no bare global random)
gqt measure arch src/core

# CC parity + registry snapshot (diagnostic-only)
gqt measure parity autoload systems --project-root . --report parity.json --registry-out reg.json

# Registry snapshot diff (governance net-benefit criterion)
gqt measure registry-diff old-reg.json new-reg.json --out diff.json
```

## Output & exit codes

- arch: `tool=measure.arch`; `summary.{files, violations, unparseable,
  scanned_files, empty_paths, by_rule}`; `failures` = violations
  (file/line/rule/message) + unparseable (+ `no_candidate_files` when the
  whole scan has zero candidate `.gd` files). `files` remains the number of
  files with violations; `scanned_files` is the number of candidate `.gd`
  files actually entered into the scan, so an empty scan and a clean measured
  face are distinguishable; a zero-candidate path among several is named in
  `empty_paths` without flipping `ok`. `core/extends-whitelist` covers both
  the two-line form, same-line `class_name X extends Y`, and inner-class
  `extends Y`. The extends rule owns the base-class token, so `no-engine-api`
  does not count that same base. `ok = no violations ∧ no unparseable ∧
  non-empty scan`; exit `0`/`1`.
- parity: a `parity/1` report plus `func-registry-snapshot/1`; seven lanes
  `match / lambda_gap / lambda_disclosed / missing_in_radon /
  identity_mismatch / mismatch / cc_unmeasured`; closure invariant = the seven
  lanes' row counts sum to `func_entries + lambda_entries + parse_error +
  read_error + convert_error` (`summary.closure_ok`) — each of the three
  error classes routes one `cc_unmeasured` pseudo-row and counts into the
  baseline (real syntax errors carry `parse="error"` and
  `summary.parse_error`; unreadable files `read_error`; conversion failures
  `convert_error`).
- **Scan surface**: arch / complexity / parity share one
  directory enumerator (`scanwalk.iter_files`). Below a directory root, hidden
  directories with a leading dot (including `.venv`, `.git`, `.godot`, and
  `.qa-cache`) and `node_modules` are not traversed. complexity also scans
  `.py` under the same rule; arch and parity scan only `.gd`. An explicitly
  supplied path inside a hidden directory is still scanned: pruning applies
  only to subdirectories discovered below the enumerated root. Dot-prefixed
  files are not filtered out, so parity includes them and the three
  commands return the same `.gd` set for the same tree.
- Directory symlinks are not followed. A suffix-matching file symlink
  (including a broken link, a symlink loop, or a target in an unreadable
  directory) is read and accounted as unreadable; suffix-mismatching symlinks
  are ignored. Unreadable directories and entries follow the unreadable-file
  discipline: one JSON envelope with no traceback. arch and complexity record
  them in `unparseable` and include them in the gate; parity records them in
  `read_error` / `cc_unmeasured`, and real syntax errors (`parse="error"`) in
  `summary.parse_error` / `cc_unmeasured`. gd2py conversion or converted-Python
  product validation failures are classified `convert_error` (complexity/arch
  failure reason prefix `convert_error:`, parity `parse="convert_error"` +
  `summary.convert_error`, risk `gap_lane="convert_error"`), with the GDScript
  path, stage, mappable GDScript line and actionable reason in the text — not
  a read error. Each of the three error classes routes one `cc_unmeasured`
  row and counts into the closure baseline, so `closure_ok` stays
  self-consistent when normal, syntax-error, read-error and conversion-error
  files coexist. A worker-side gd2py / lark parse exception is isolated to the
  offending file and accounted the same way (never `read_error` for conversion
  failures).
- registry-diff: `func-registry-diff/1`, statuses `unchanged / edited / added /
  removed / identity_changed_candidate / removed_identity_candidate`; scope
  escapes (`escape_dir / lambda_kind / moved_into_inner_class`) are counted
  separately and **never counted into governance net benefit** — the machine
  gate is `governance_net.countable_added == added - scope_escape`.

Field-level definitions: [measure-static contract](../contracts/measure-static.md).

## Failure semantics

- Unparseable files in arch are structural failures (unmeasured code = fail
  signal), never silently skipped.
- parity's `identity_mismatch` (same-name count mismatch or extra radon
  entries) is the fail-loud lane; `mismatch` (any other delta) means a
  second-layer conversion defect.
- registry-diff's `removed∩added` with identical body_hash is only a machine
  candidate (`human_final:true`), never auto-counted as benefit.
- An output path that cannot be written — parity's `--report` or
  `--registry-out`, registry-diff's `--out` (parent directory missing or not
  writable) — is a named failure: exit `1`, one `ok=false` JSON whose
  `summary.error` equals `failures[0].reason`, the target path and the OS
  reason in the text, no traceback, and no directory created for you. The
  text starts with `snapshot write failed: <path>: …` (both `--registry-out`
  and the diff's `--out`) or `parity report write failed: <path>: …`. When
  both parity outputs are requested the snapshot is written first: if the
  report then fails, the snapshot stays on disk and the envelope names the
  report — never a false `ok=true`.
- `registry-diff` validates both inputs against the `func-registry-snapshot/1`
  shape written by `parity --registry-out` before diffing: the document must
  be a JSON object with `snapshot_version = "func-registry-snapshot/1"` and a
  `files` object; each `files[<rel>]` must be an object whose `entries` (when
  present) is a list of objects, each carrying `fid` (a string), `body_hash`,
  `kind` and `lex_scope`. A parity report or `{}` fed as a snapshot is
  rejected with exit `1` and `failures[0].reason = "snapshot format invalid:
  …"` (`summary.error` holds the detail with the offending path and
  position); it is never diffed as an empty set. A missing or unparseable
  file fails with `snapshot load failed: …`. Files whose
  `entries` is empty (`parse: "error"`) pass.

## Boundaries

- parity / registry-diff are diagnostic-only: `ok` only means the command
  completed; lane anomalies are data, not exit codes — no CI wiring, no
  thresholds, no averaging.
- arch / complexity / parity use the same scan-surface and pruning rules;
  only complexity includes `.py`. Dot-prefixed files remain in scope, while
  hidden directories and `node_modules` below a scanned root are pruned.
  Explicitly supplied paths under hidden directories are not pruned.
- arch rule ids form an open set (three rules in v1, more may come); filter
  with tolerance for unknown rule names.

## Command reference

Aligned with the `--help` output of gqt 0.4.5.

### measure arch

`gqt measure arch <paths...>`

| Argument | Default | Meaning |
|---|---|---|
| `<paths...>` (positional) | required | One or more `.gd` files or directories to scan; under a directory, hidden and dependency directories (`.venv`, `node_modules`, `.git`, `.godot`, `.qa-cache`) are pruned. Explicitly supplied paths under a hidden directory remain in scope |

No other options; rules v1 = `core/extends-whitelist` / `no-engine-api` /
`no-bare-global-random`.

### measure parity

`gqt measure parity <paths...> [--project-root <root>] [--report parity.json] [--registry-out reg.json]`

| Argument | Default | Meaning |
|---|---|---|
| `<paths...>` (positional) | required | Directories or `.gd` files to scan (same roots and pruning rules as the complexity gate; `.py` files are scanned only by complexity) |
| `--project-root <root>` | discover from paths/CWD | Project root for relative fids; explicit value wins |
| `--report <path>` | `./parity.json` | Parity report output path; the parent directory is not created for you — a failed write is a named failure (see Failure semantics) |
| `--registry-out <path>` | omitted | Optional multi-file registry snapshot output path; the only input shape `registry-diff` accepts |

### measure registry-diff

`gqt measure registry-diff <old.json> <new.json> [--out diff.json]`

| Argument | Default | Meaning |
|---|---|---|
| `<old.json>` (positional) | required | Old registry snapshot path (a `func-registry-snapshot/1` file written by `parity --registry-out`) |
| `<new.json>` (positional) | required | New registry snapshot path (same shape) |
| `--out <path>` | omitted | Diff JSON output path; the parent directory is not created for you |
