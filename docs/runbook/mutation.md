# mutation — mutation testing

## When to use

Verify that your test suite actually catches source defects: generate
source-level mutants for a `.gd` file, execute each in an isolated shadow slot,
and report every mutant the tests fail to kill as a survivor (an assertion
gap).

## Prerequisites

- `<root>/addons/gut/gut_cmdln.gd` exists; a resolvable Godot binary
  (`--godot-bin` > `GQT_GODOT_BIN` > PATH).
- With `--tests` omitted, selection uses the line-primary runtime truth map
  (`test-attribution/7`): per-test/per-script covered line sets are the primary
  facts; file/function views are derived from them. Each project has exactly one
  map, at `.qa-cache/attribution-map.json`; its location is decided by code and
  no flag or environment variable selects another file. Preparation renews it
  when missing or stale — no `--auto-prepare` needed for that — and the run then
  reads it. `gqt measure map-update --project-root .` refreshes it explicitly.
  `GQT_ATTRIBUTION_MAP_MODE=off` suppresses that renewal for diagnostics: an
  existing fresh map is still consumed, a missing one is a named error instead
  of being built.

## Typical examples

```bash
# Default: line-level truth-map selection + differential resume +
# coverage prefilter (all automatic)
gqt mutation src/save/save_manager.gd --project-root . --budget 50

# Selection: line (default) / fn and file (explicit calibration/fallback) /
# full (explicit full-face audit, bypasses the mapping)
gqt mutation src/save/save_manager.gd --project-root . --select fn

# Explicit test subset (user takes over; disclosed as explicit_tests)
gqt mutation src/save/save_manager.gd --project-root . --tests res://tests/save/

# Count sites only. Calipers keep the coverage prefilter off: a stable-id
# caliper (--mutation) always executes fresh, a line caliper (--lines)
# reuses settled verdicts just like the default path.
# --lines accepts one line, a range, or comma-separated segments.
gqt mutation src/save/save_manager.gd --project-root . --dry-run
gqt mutation src/save/save_manager.gd --project-root . \
  --mutation "src/save/save_manager.gd#func:save#2"
gqt mutation src/save/save_manager.gd --project-root . --lines 10-20,30,35-40

# Parallelism (default jobs = max(2, cpu//2)); force serial with --jobs 1
gqt mutation <file> --project-root . --jobs 8

# Refresh the project's attribution map ahead of a run (optional; preparation
# renews it automatically when it is missing or stale)
gqt measure map-update --project-root .

```

## Plan-first flow

`gqt mutation` runs in three stages on every invocation (including the
default non-dry-run path):

1. **plan** — a static, read-only sweep bounded by `PLAN_BUDGET_S=10s`. It
   inspects `project.godot` autoload targets, every `preload`/`load` call in
   the test surface, the Godot binary and the GUT addon, and the state of the
   attribution map. It enumerates missing `.gutconfig.json`,
   `addons/gqt_gherkin/features/`, and `.feature` prerequisites in one pass, and
   validates an explicit `--tests` glob before any GUT leg. A missing
   single-file target fails before map build/prepare — early map renewal is
   reserved for the `--select full` and explicit `--tests` entries, so on the
   default entry a mistyped target never triggers a map build first. Each finding
   is recorded as a problem entry `{severity, code, evidence, fix}` in
   `plan.problems[]`.
   Errors block the run; warnings disclose work the next stage will pay for.
   A read-only `estimated_costs` list previews expensive operations without
   executing them.
2. **prepare** — performs the work plan disclosed: import cache warm-up,
   attribution-map renewal, warm pool provisioning. A missing or stale
   attribution map is renewed here on its
   own; `--auto-prepare` is only needed for the other auto-preparable blocker
   (the import cache), and without it such a blocker stops the run as
   `prepare_required`. Anything that fails here is named (`route_drift`,
   `fail_on_red_baseline`, `suspected_instrumentation_intolerance`,
   `plan_blocked` if a plan error surfaced late, …) instead of collapsing
   into a generic `run_error`.
3. **run** — consumes the prepared assets. The static plan output is reused
   for both `--dry-run` (plan only, never enters prepare) and the real run.

`--dry-run` therefore does **not** require an attribution map. When a usable
target exists but no usable map exists, the response is `ok=true`,
`selection_mode=plan_only`, and the plan's `problems[]` contains an
`attribution_map_missing_or_stale` warning describing the work a real run will
pay for. That problem's `evidence` is the map's read-only status — `present`,
`fresh`, `reason` (the named stale factors, such as
`content: … target file drift — <file>` or
`report_recipe_hash: stored … != computed …`), `would_refresh`
(`create` / `increment` / `full` / `error`) and `last_cost` — and its `fix` names
`gqt measure map-update --project-root .`; nothing is renewed, imported, or
censused. Pass `--select full` or an explicit `--tests` to preview sites
without a map. Dry-run is read-only and is not poisoned by an earlier run's
route state; a spurious `route_drift` does not block it, while a genuine
authoritative route mismatch still fails loud. If the plan finds an
error-class problem the run aborts as `plan_blocked` with
`summary.error="plan_blocked"`, `summary.plan` echoing the static plan, and
one `failures[]` entry per error problem.

**`--check-baseline` is the only dry-run exception to zero GUT.** Both dry-run
forms — site preview with a fresh map and `plan_only` — run exactly one
uninstrumented baseline GUT when the flag is present and disclose
`summary.static_preconditions.baseline_health`. The fresh-map form also reports
the same value at the nested key
`summary.execution_plan_meta.static_preconditions.baseline_health`; `plan_only`
reports it at the top level. Without the flag both forms spend no
baseline leg and report `not_checked` with `check_baseline_not_requested`.

**Two dry-run forms stay isomorphic with a real run:**

- A missing single-file explicit target is validated before the `plan_only`
  early return. Dry-run and real run both return the named
  `mutation target not found: <file> (anchored: <path>)` with exit `1`; a
  dry-run does not emit a successful-looking plan for a missing target.
- When no positional files are given and git-diff target derivation finds no
  target, dry-run still returns the plan: `ok=false` / exit `1`,
  `summary.error="plan_blocked"`, `summary.plan` with `problems[]` (including
  `estimated_costs`); the `failures[]` entry for this cause has the form
  `<code>: {"reason": …}`. The code names the cause (`mutation_targets_missing`,
  `mutation_targets_not_git`, `git_diff_failed`, or `scope_rules_unreadable`).
  A non-dry-run returns the bare error envelope without `summary.plan`.

Omitted positional files are filtered by the project's own scope universe
(`classify.gd_universe`), not by path heuristics: changed test and
non-production `.gd` files are skipped and disclosed on stderr as
`mutation: skipped non-production changed files (outside the scope universe):
[...]`. If only non-production files remain, a real run fails by name with the
skipped list; dry-run returns the same cause as `mutation_targets_missing`
inside `plan_blocked`. An explicit non-production target gets fix guidance
that does not suggest `refresh the map`, which cannot make that file eligible.

When the target file paths are not all under the project root (or are bare
top-level files), target derivation falls back to the project root and
discloses this on stderr as `measure: targets_root_fallback (<reason>) —
target face widened to the whole project root ...`. The fallback is named,
not silent.

## Output & exit codes

`summary` keys, disclosure keys and the envelope shapes are listed in
[mutation-output.md](mutation-output.md). Field-level definitions:
[mutation contract](../contracts/mutation.md) and
[mutation-disclosures.md](../contracts/mutation-disclosures.md).

## Failure semantics

Abort shapes, named failures and the interruption for suspected
instrumentation intolerance are listed in
[mutation-failures.md](mutation-failures.md).

## Boundaries

See [mutation-failures.md](mutation-failures.md) "Boundaries",
[mutation-verdicts.md](mutation-verdicts.md) for the reuse rules and
[mutation-parallelism.md](mutation-parallelism.md) for the slot gate and pool.

## Command reference (aligned with the current `--help` output)
`gqt mutation [<files...>] [--project-root <root>] [all options]`

| Argument | Default | Meaning |
|---|---|---|
| `<files...>` (positional) | git diff HEAD when omitted | `.gd` files, or one compact `<file>.gd#<lines>` address; omitted = tracked changes plus untracked `.gd` files, excluding hidden/tool/vendor paths and then filtered by the project's production scope universe. Changed test / non-production `.gd` files are skipped and disclosed on stderr; only non-production files left is a named failure (dry-run: the same cause in `plan_blocked`) |
| `--project-root <root>` | discover from target/CWD | Project root containing `addons/gut/`; explicit value wins and invalid values fail loud |
| `--budget <n>` | 50 | Max mutants (must be ≥1); with diff reuse present, counted on the post-diff retry set (order-preserving truncation). Exceeding sites are disclosed as `summary.budget_truncated` with `total_sites`. Zero or negative values are usage errors: exit `2`, readable stderr, no stdout JSON |
| `--timeout <s>` | 600 | Single GUT wall-clock limit (must be ≥1); default equals the budget cap so autoload-scale file-union faces (~77s measured on KOL) do not trip the cold-source baseline-snapshot timeout and its documented serial downgrade (the default map source runs no baseline). Values below the default are disclosed: one stderr line plus `summary.timeout_below_default`. Zero or negative values are usage errors: exit `2`, no stdout JSON. The value also sets the resident worker's directory-face host cap: cap = `leg timeout − max(5s, 10%)`, leg timeout = `max(60, adaptive_timeout_s)` (540s by default); a leg over that cap is a named `timeout` |
| `--dry-run` | off | Run the static plan only; zero GUT, map renewal, import or census unless `--check-baseline` explicitly requests the one read-only baseline leg. The plan response carries `problems[]` (severity/code/evidence/fix per finding) and `estimated_costs`, plus the diff-estimate, `execution_plan` / `execution_plan_meta` views. A missing or stale attribution map does not block the dry-run: the response is `ok=true` with `selection_mode=plan_only` and the plan's `problems[]` records `attribution_map_missing_or_stale` as a warning. A missing explicit single-file target is rejected before the plan-only early return with the same named `mutation target not found` and exit `1` as a real run. No derived target still returns the plan as `ok=false` / exit `1` with `summary.error="plan_blocked"` and the named cause in `summary.plan.problems[]` / `failures[]`. Error-class problems abort as `plan_blocked`. Selection fail-loud semantics still apply when a usable map is present and `--dry-run` is asked to enumerate sites. Caliper addressing is applied before estimation, so `mutants` equals the selected site count. The estimate follows the same addressing gate as a real run: for `--lines` it uses the same killer-certificate validation (`retry_estimate` equals the sites the shared diff rules would rerun, `executed_estimate` caps that count at the budget), and for `--mutation` it never counts reused entries — `diff_available: false`, one forced rerun estimated for its site, also when `--lines` is passed alongside. An entirely site-less `--lines` request or stale `--mutation` id fails with the same named error as a real run |
| `--check-baseline` | off (`not_checked`) | In either dry-run form, run one uninstrumented baseline GUT and disclose `summary.static_preconditions.baseline_health`; the fresh-map form also keeps the same value at `summary.execution_plan_meta.static_preconditions.baseline_health`. Without this flag no baseline leg runs and both locations that are present report `not_checked` |
| `--auto-prepare` | off | Automatically prepare the P1 prepare-blockers the tool can build itself (the import cache). The attribution map is renewed by preparation regardless of this flag; without it a remaining blocker stops the run as `prepare_required` |
| `--intolerant-tests <path>` | omitted | JSON declaring instrumentation-intolerant tests and coverage limitations; auto-build interruption reports provide a ready-to-save object-form draft. Also readable from `GQT_MEASUREMENT_INTOLERANT_TESTS`. Validated at entry in every form, including dry-run; stdout adds `summary.intolerant_tests={declared, effective, reason}` and stderr repeats the same disclosure |
| `--fail-on-red-baseline` | off | Fail fast on a red baseline; shares the same abort channel as `--break-on-baseline-failure`. Under the default map source the red set is the map's red entries and no baseline run is spent; only `GQT_MUTATION_BASELINE_SOURCE=cold` measures an uninstrumented baseline |
| `--tests <res://glob>` | omitted = line-primary truth-map selection | Explicit test subset; takes over from the mapping, discloses `explicit_tests`, and bypasses the P1 prepare gate. A face narrower than the target's attribution face is disclosed as `test_selection.explicit_tests_narrower`. Under the default map source the verdict baseline still comes from the map, so preparation renews it first; only `GQT_MUTATION_BASELINE_SOURCE=cold` leaves the map alone. A missing glob is rejected during plan as `tests_glob_target_missing`, before any GUT leg |
| `--jobs <n>` | `max(2, cpu//2)` | Worker pool size (must be ≥1) for per-file AND per-mutant slicing; `--jobs 1` forces the serial file-union boundary; sites ≤ jobs falls back to serial automatically (on the `file` / `full` selections). Cold-channel line groups are sliced by mutant (`min(effective jobs, sites in group)`), `worker-reset/1` targets keep one chunk per group. The report's `jobs` is the effective concurrency and `chunk_slices` the total slice count; values above the effective concurrency are disclosed as `requested_jobs` + `jobs_limit_reason`. Single-file output stays flat for every `--jobs` value. Zero or negative values are usage errors: exit `2`, no stdout JSON |
| `--select {line,fn,file,full}` | `line` | line = test-set signature groups; fn/file = explicit calibration/fallback views; full = explicit full-face audit. The reported `selection_mode` also uses `lines` / `mutation` for calipers and `explicit_tests` when `--tests` takes over |
| `--mutation-warning <n>` | 50 | Warn on stderr + `summary.attention` when the pre-truncation site count exceeds N |
| `--timeout-factor <f>` | 2.0 | Adaptive per-mutant timeout = `max(timeout, baseline×f+1)`; only widened, never tightened. With a map-sourced baseline the snapshot's elapsed is `0.0`, so the anchor falls back to `--timeout` (`adaptive_timeout_s = timeout`) |
| `--no-kill-bail` | off (bail ON) | With bail on, a mutant's selection face runs the selection face in script order inside ONE engine process in chunks of 32 scripts (cold one-shot direct-drive host for materialized selection dirs / single-script faces; in-session sequencing for the resident worker) and stops after the first chunk containing a failure NEW vs baseline — killing legs save the remaining chunks (≤31-script overshoot bound) (`GQT_KILL_BAIL scripts=k/n new_fail=<test>`); bail does not change verdicts (difference-set semantics). Unsupported faces (explicit `--tests` dir / `--select full`), missing real `gut.gd`, flag or env `GQT_MUTATION_KILL_BAIL=0` disable bail with named `kill_bail_face` / `kill_bail_disabled_by` disclosure — never a silent fallback |
| `--break-on-baseline-failure` | off | When off (default) baseline-red tests are **physically skipped** from every mutant execution face at test granularity (removed from the GUT collector inside controlled hosts, matched by script identity + test name (same-named green tests in other scripts keep running and keep killing — no false survivors); marker `GQT_SKIP_RED marked=k requested=n names=…`, `summary.baseline_skip`, per-verdict `skip_red`; red names absent from the run stream = machine evidence of not-called). With skip active an empty diff is a genuine survive (suspect suppressed). Faces without per-test filtering (explicit `--tests` dir / `--select full` / missing real `gut.gd`): a dirty baseline aborts fail-loud (`baseline_skip_unsupported` + suggested action). When on, a dirty baseline aborts before any mutant GUT. Under the default map source the dirty baseline and its failing names come from the map's `test_verdicts` (red entries), so the abort spends no baseline run |
| `--mutate-all` | off | Force full execution of every selected site — the escape from diff reuse for a whole selection, on default, `--lines` and `file#lines` runs alike (`--mutation <id>` forces fresh execution for its single site by itself) |
| `--mutation <file>#<scope_id>#<n>` | omitted | Single-site caliper (single file): always fresh execution using that site's line-level tests; bypasses diff reuse and the prefilter, also when `--lines` is passed alongside — the dry-run estimate counts that forced rerun as well |
| `--lines <spec>` | omitted | Single line `42`, range `10-20`, or multi-segment `10-20,30,35-40`; intersects actual sites, discloses no-site lines, and uses the selected lines' test union (statement-start-line folding included). Reuses settled v2 entries through the same `plan_diff` and killer-certificate validation as the default path and lists them in `diff_skipped`; the coverage prefilter stays off; `--mutate-all` forces a full rerun. The compact `<file>.gd#<lines>` positional address is the same channel. A malformed spec is a usage error (exit `2`, no stdout JSON); a valid spec with zero sites fails with exit `1`, including dry-run |
| `--no-reuse-coverage` | off | Explicitly disable the coverage prefilter, including store and live-projection layers |
| `--worker-channel` | on by routing | Force the resident worker; static routing sends autoload/GUT-domain/scene-held targets cold and the refusal is disclosed as `worker_channel.override_refused=true` with named route reasons; `GQT_MUTATION_WORKER=0` opts out everywhere |
| `--godot-bin <path>` | omitted | Per-command Godot binary override; priority flag > env > PATH |

## 击杀证书（killer-cert/2，SEE-1728 H/I）

证书按**击杀测试函数级**内容哈希（killer-cert/3：整脚本减其它测试函数体；动态调用形态 `Callable(`/`call(`/`callv(`/`call_deferred(`/`has_method(` 或裸词引用被剔除测试名 → 不签发、fail-safe 重跑）签发与校验：同脚本新增/修改其它测试函数不失效；击杀函数、其依赖或脚本级状态变了只重跑被它杀的位点。失败名先去 GUT 参数化 `<…>` 后缀再查归属（证书里记归一化后的函数名）；重名按运行流脚本头归属。签不出时逐名披露到 stderr（`mutation: killer certificate unsigned for <名>: <原因>`），仍按 fail-safe 重跑。OPS_VERSION see1550/4：升级后既有差分结果一次性失效。

## 报错差集击杀（§SPEC-018，SEE-1728 J / SEE-1733 ①f）

变异宿主导出 GUT error tracker 记录（含 `handled`，判定不看）；归一化（行号/地址/路径随机段/实例编号抹平）后与基线报错集差集——非空且可归属测试即 `killed`（`killed_by_error_diff`，证书以报错测试名签发、`ownership_source=runtime_error_diff` 可分辨），归属不到只披露 `handled_errors`。基线来源：cold 源基线腿实测（直驱宿主 marker）；地图源取图 `arms.gut_full.gut_errors`（建图腿钩子在 `end_run` 按 tracker `errors.items` 收集并写 sink——sink 在场即已知报错面，零报错写 `[]`，缺席/残缺才是不可得）；worker 通道取 parity 腿（原实现直驱）记录。「基线没有报错」与「拿不到基线」分得开：键缺席/残缺 → `error_diff: unavailable` + stderr 披露 + 退回现行判定；已知空集上任何可归属的新报错都算击杀。

## 宿主等待上限推导与不终止归类（§SPEC-019/§SPEC-020，SEE-1728 K）

**K-1 推导**：上限 = `min(120s, max(30s, 4 × P90))`，P90 = 该选面最近 8 次**正常跑完**耗时的九成分位；样本 < 5 次或拿不到样本沿用 120 秒缺省；优先级 = 显式参数 > `GQT_MUTATION_HOST_WAIT_MS` > 推导 > 缺省。两个直驱宿主都回报本组耗时（直驱 marker `GQT_GUTTIMING gut_ms=`、常驻 worker 腿响应 `timings.gut_ms`），按选面键记入进程内 timing history（不进 resume key、每次 run 清零）；挂起腿的耗时不入窗（毒 run 样本不采信）。报告 `summary.host_wait = {ms, source, samples}`。

**校准报告（KOL 实测 `gut_ms` 分布，SEE-1733 ①g 2026-12-11）**：样本 = 直驱宿主回报的 `GQT_GUTTIMING gut_ms`（与等待同一计时器、不含引擎启动），KOL 真副本（`3dc2c1d1`，vendor 面 16 脚本，`tests/unit/vendor/`，隔离 HOME/XDG/TMPDIR）。
- **跑完整选面的腿**：10 条，P50 = 4705ms、P90 = 5205ms、最大 5380ms（全部 16/16 跑完）。
- **早停腿（部分耗时）**：2 条（41 脚本多块面 + 注入失败置首，第一块 32/41 后 kill-bail），P50 = 2259ms、最大 2444ms。
- **挂起腿**：不采（毒样本不采信，SEE-1721 的挂起形态 135–138 秒不进样本）。

推导：4 × P90 = 4 × 5205ms ≈ 20.8 秒 → 落在下限 30 秒（`max(30s, 20.8s) = 30s`），cap 120 秒远未触及。早停腿 2.3–2.4 秒若入窗（K-R2 已禁止）4 倍也仅 ~10 秒——**30 秒下限正是防此类小样本/短腿过紧的兜底**，有实测依据。**系数 4、下限 30 秒、窗口 8、样本门槛 5 予以采用**；挂起分布不参与推导。另：KOL `affix` 面在隔离副本上有挂起形态（首脚本 120 秒未完成，`scripts_run=0`）——该样本按挂起口径排除，也印证「挂起不入窗」纪律的必要性。

**K-3 归类**：宿主不终止记 `timeout`（不再 `run_error`）→ 同轮复核一次 → 复核仍卡且同选面其它位点正常 → 确认「不终止」，归 `timeout_pinned` 档（不并入 killed、不计 kill_rate、不卡 ok 门禁、持续可见）；同轮大面积卡住（过半且 ≥5）算机器问题不归因。确认后的条目进复用集合（`diff_skipped` 带原因），选面/被测范围变了才重跑，`--mutate-all` 与单点寻址仍强制重跑。
