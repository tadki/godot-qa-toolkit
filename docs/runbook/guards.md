# Guards & diagnostics — arch / parity / registry-diff / doctor

## When to use

- `measure arch`: turn the Pure Core boundary into a machine gate (keep engine
  API / scene-tree access out of pure logic).
- `measure parity`: check whether the two CC collection pipelines (oracle
  registry vs radon) agree function by function, to locate measurement drift.
- `measure registry-diff`: compare two registry snapshots to govern net function
  add/remove/edit outcomes.
- `doctor`: confirm which checkout your global `gqt` actually runs (its
  editable install source) and whether that source tree's HEAD matches the
  checkout you are standing in.

## Prerequisites

- arch / parity / registry-diff: only source paths; no Godot, no GUT.
- Cross-snapshot comparisons require both snapshots to come from the same
  collection toolchain (same gqt version).
- doctor: the editable install source is read from `pip show godot-qa-toolkit`
  (its `Editable project location`); the toolkit root comes from
  `GQT_TOOLKIT_ROOT` if set, otherwise from the nearest gqt checkout above the
  current directory (`pyproject.toml` plus `src/godot_qa_toolkit`; the
  historical `.dev/qa-toolkit` layout is still recognized). An explicitly set
  environment variable never falls back to cwd discovery: a non-existent path
  or non-directory is `skipped`, and an existing directory that is not a gqt
  checkout is `toolkit_root_not_gqt_checkout`. Standalone usage with no toolkit
  tree resolved is skipped gracefully (no false reports); a tag-installed,
  non-editable `gqt` has no editable location to compare and reports
  `not_installed` once a checkout is resolved.

## Typical examples

```bash
# Pure Core architecture guard (rules v1: extends whitelist /
# no engine API / no bare global random)
gqt measure arch src/core

# CC parity + registry snapshot (diagnostic-only)
gqt measure parity autoload systems --project-root . --report parity.json --registry-out reg.json

# Registry snapshot diff (governance net-benefit criterion)
gqt measure registry-diff old-reg.json new-reg.json --out diff.json

# Install consistency self-check (self-check JSON goes to stderr; stdout empty)
gqt doctor
GQT_TOOLKIT_ROOT=~/tools/godot-qa-toolkit gqt doctor
```

## Output & exit codes

- arch: `tool=measure.arch`; `summary.{files, violations, unparseable, by_rule}`;
  `failures` = violations (file/line/rule/message) + unparseable.
  `core/extends-whitelist` covers both the two-line form, same-line
  `class_name X extends Y`, and inner-class `extends Y`. The extends rule owns
  the base-class token, so `no-engine-api` does not count that same base again;
  the exit code for the existing two-line form is unchanged.
  `ok = no violations ∧ no unparseable`; exit `0`/`1`.
- parity: a `parity/1` report plus `func-registry-snapshot/1`; seven lanes
  `match / lambda_gap / lambda_disclosed / missing_in_radon /
  identity_mismatch / mismatch / cc_unmeasured`; closure invariant = the seven
  lanes' row counts sum to `func_entries + lambda_entries`
  (`summary.closure_ok`).
- **Scan surface (SEE-1667 A-BUG-09)**: arch / complexity / parity share one
  directory enumerator (`scanwalk.iter_files`). Below a directory root, hidden
  directories with a leading dot (including `.venv`, `.git`, `.godot`, and
  `.qa-cache`) and `node_modules` are not traversed. complexity also scans
  `.py` under the same rule; arch and parity scan only `.gd`. An explicitly
  supplied path inside a hidden directory is still scanned: pruning applies
  only to subdirectories discovered below the enumerated root. Dot-prefixed
  files are not filtered out, so parity now includes them and the three
  commands return the same `.gd` set for the same tree.
- Directory symlinks are not followed. A suffix-matching file symlink
  (including a broken link, a symlink loop, or a target in an unreadable
  directory) is read and accounted as unreadable; suffix-mismatching symlinks
  are ignored. Unreadable directories and entries follow the unreadable-file
  discipline: one JSON envelope with no traceback. arch and complexity record
  them in `unparseable` and include them in the gate; parity records them in
  `read_error` / `cc_unmeasured`. A worker-side gd2py parse exception is
  isolated to the offending file and accounted the same way.
- registry-diff: `func-registry-diff/1`, statuses `unchanged / edited / added /
  removed / identity_changed_candidate / removed_identity_candidate`; scope
  escapes (`escape_dir / lambda_kind / moved_into_inner_class`) are counted
  separately and **never counted into governance net benefit** — the machine
  gate is `governance_net.countable_added == added - scope_escape`.
- doctor: one JSON on **stderr** whose keys depend on `status`, and an empty
  stdout. `gitlink_head` always means **the toolkit root's current HEAD** (its
  `git rev-parse HEAD`; the field name is historical and unchanged). `installed_head`
  (only on `mismatch`) is the HEAD of the editable install source.
  - `ok`: `{status, toolkit_root, gitlink_head}` — the editable install source
    is the checkout you are in. Exit `0`.
  - `ok_multi_checkout`: `{status, editable_location, toolkit_root,
    gitlink_head, note}` — the editable install points at a *different* gqt
    checkout of the **same HEAD** (a legal multi-checkout shape; the `note`
    says no action is required). Exit `0`.
  - `mismatch`: `{status, editable_location, toolkit_root, installed_head,
    gitlink_head, fix_hint}` — the source checkout and your checkout differ and
    their HEADs differ (or a HEAD could not be read). Exit `2`, with an extra
    `gqt doctor: install mismatch (mismatch)` line on stderr.
  - `not_installed`: `{status, toolkit_root, fix_hint}` — a checkout is
    resolved but no editable install exists (not installed, or a non-editable
    tag install). Exit `2`, with `gqt doctor: install mismatch (not_installed)`.
  - `toolkit_root_not_gqt_checkout`: `{status, toolkit_root, reason, fix_hint}`
    — `GQT_TOOLKIT_ROOT` points to an existing directory without
    `pyproject.toml` + `src/godot_qa_toolkit`. No `gitlink_head` is read from
    that directory and `fix_hint` tells you to correct the variable, not to
    reinstall. Exit `2`, with
    `gqt doctor: GQT_TOOLKIT_ROOT points to a directory that is not a gqt checkout (toolkit_root_not_gqt_checkout)`.
  - `skipped`: `{status, reason}` when neither an editable install nor a
    toolkit root resolves; `{status, reason, fix_hint}` when the cwd is outside
    every toolkit tree (standalone usage is a legal shape), or when
    `GQT_TOOLKIT_ROOT` points to a non-existent path or a non-directory. In the
    environment-variable case the reason names the variable and its path, and
    the fix hint says to use an existing gqt checkout root or unset the
    variable; cwd discovery is not used as a fallback. Exit `0`.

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
  file keeps the existing `snapshot load failed: …` shape. Files whose
  `entries` is empty (`parse: "error"`) pass as before.
- On `toolkit_root_not_gqt_checkout`, correct `GQT_TOOLKIT_ROOT` to a gqt
  checkout root and rerun; reinstalling does not address it. When the variable
  names a non-existent path or a non-directory, the `skipped` result's
  `fix_hint` says to use an existing gqt checkout root or unset it. Neither case
  silently falls back to cwd discovery.
- On doctor mismatch, re-run `scripts/install.sh` per `fix_hint` **from the
  checkout you want `gqt` to run**; do not edit site-packages by hand. Re-run it
  to repoint the editable install at another checkout (including first-time
  setup), or to refresh packaging metadata after a release or a dependency /
  entry-point change. You do **not** need it for ordinary commits inside the
  same checkout (commits, pulls, merges, repo-sync keeping a main checkout at
  remote master): an editable install imports the current source directly, so
  code changes take effect immediately while `pip show` / `importlib.metadata`
  versions only move on reinstall.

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
- doctor judges install consistency, not project quality; it never emits a
  verdict JSON.

## Command reference (aligned with v0.4.4 `--help`)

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

### doctor

`gqt doctor` (no arguments)

Self-checks that the global `gqt`'s editable install source is the checkout you
expect, and reports that source and its HEAD. The self-check JSON goes to
**stderr** and stdout stays empty. `status` is one of `ok` /
`ok_multi_checkout` / `mismatch` / `not_installed` /
`toolkit_root_not_gqt_checkout` / `skipped` (see Output & exit codes); exit
`0` = ok / ok_multi_checkout / skipped, `2` = mismatch / not_installed /
toolkit_root_not_gqt_checkout (with a `fix_hint`). `gitlink_head` is the
toolkit root's current HEAD (the field name is historical and unchanged);
`installed_head` (only on `mismatch`) is the editable source's HEAD. The
toolkit root is resolved from `GQT_TOOLKIT_ROOT`, else by walking up from cwd
to the nearest gqt checkout; running inside a gqt source checkout (pyproject +
`src/godot_qa_toolkit`) is a valid self-check context, not a skip. An explicit
environment variable never falls back to cwd discovery: missing paths and
non-directories are `skipped`, and existing non-checkout directories are
`toolkit_root_not_gqt_checkout`. When cwd is outside any toolkit tree, the
skipped output carries a fix hint: run from the checkout root or set
`GQT_TOOLKIT_ROOT`. Re-run `scripts/install.sh` from the checkout you want
`gqt` to run only for an install mismatch, to repoint the editable install, or
to refresh packaging metadata after a release; plain HEAD movement inside one
checkout and the two environment-variable cases do not require it.
