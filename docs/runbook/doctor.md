# doctor — install consistency self-check

## When to use

- `doctor`: confirm which checkout your global `gqt` actually runs (its
  editable install source) and whether that source tree's HEAD matches the
  checkout you are standing in.

## Prerequisites

- doctor: the editable install source is read from `pip show godot-qa-toolkit`
  (its `Editable project location`); the toolkit root comes from
  `GQT_TOOLKIT_ROOT` if set, otherwise from the nearest gqt checkout above the
  current directory (`pyproject.toml` plus `src/godot_qa_toolkit`; a
  `.dev/qa-toolkit` layout is also recognized). An explicitly set
  environment variable never falls back to cwd discovery: a non-existent path
  or non-directory is `skipped`, and an existing directory that is not a gqt
  checkout is `toolkit_root_not_gqt_checkout`. Standalone usage with no toolkit
  tree resolved is skipped gracefully (no false reports); a tag-installed,
  non-editable `gqt` has no editable location to compare and reports
  `not_installed` once a checkout is resolved.

## Typical examples

```bash
# Install consistency self-check (self-check JSON goes to stderr; stdout empty)
gqt doctor
GQT_TOOLKIT_ROOT=~/tools/godot-qa-toolkit gqt doctor
```

## Output & exit codes

- doctor: one JSON on **stderr** whose keys depend on `status`, and an empty
  stdout. `gitlink_head` always means **the toolkit root's current HEAD** (its
  `git rev-parse HEAD`). `installed_head`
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

Field-level definitions: [gut-and-doctor contract](../contracts/gut-and-doctor.md).

## Failure semantics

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

- doctor judges install consistency, not project quality; it never emits a
  verdict JSON.

## Command reference

Aligned with the `--help` output of gqt 0.4.4.

### doctor

`gqt doctor` (no arguments)

Self-checks that the global `gqt`'s editable install source is the checkout you
expect, and reports that source and its HEAD. The self-check JSON goes to
**stderr** and stdout stays empty. `status` is one of `ok` /
`ok_multi_checkout` / `mismatch` / `not_installed` /
`toolkit_root_not_gqt_checkout` / `skipped` (see Output & exit codes); exit
`0` = ok / ok_multi_checkout / skipped, `2` = mismatch / not_installed /
toolkit_root_not_gqt_checkout (with a `fix_hint`). `gitlink_head` is the
toolkit root's current HEAD;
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
