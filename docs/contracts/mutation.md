# mutation 契约（入口）

> **CLI 入口**：`gqt mutation`
>
> **源码入口**：`cli.py::cmd_mutation`；实现在 `src/godot_qa_toolkit/mutation/`（`runner.py`、`executor.py`、`plancheck.py`）
>
> 本文是 mutation 域的枢纽：入口、前置、旗标、plan-first、不耐受声明、契约示例与集成判据 harness。其余内容按子链路分在三册：选面与判定基线见 [mutation-selection.md](mutation-selection.md)，执行机制见 [mutation-execution.md](mutation-execution.md)，输出与披露见 [mutation-disclosures.md](mutation-disclosures.md)。
>
> 公共信封、退出码总表与公共旗标见 [envelope.md](envelope.md)；本文只定义本域的增量。全部分册的导航见 [../contract.md](../contract.md)。
>
> 实现与本文冲突时以代码为准并回改本文。

## 1. `gqt mutation [<files...>] [--project-root <root>] [--budget 50] [--timeout 600] [--dry-run] [--check-baseline] [--auto-prepare] [--intolerant-tests <path>] [--fail-on-red-baseline] [--tests <res://glob>] [--jobs N] [--select {line,fn,file,full}] [--mutation-warning N] [--timeout-factor F] [--mutate-all] [--break-on-baseline-failure] [--no-kill-bail] [--mutation <id>] [--lines SPEC] [--no-reuse-coverage] [--worker-channel] [--godot-bin <path>]`

- **目标入口**：显式文件可为普通 `.gd` 路径或单个 `<file>.gd#<lines>` 紧凑卡尺（与不同值的 `--lines` 冲突即 fail-loud，不与其他目标混用）；位置参数全省略时按 `git diff HEAD` 的已跟踪改动并上未跟踪 `.gd` 文件推导目标，排除子模块、隐藏/工具产物与 vendored `addons/`，再按项目自己的 `classify.gd_universe` 生产宇宙过滤（Zero discovery——不做路径推断）：测试类 / 非生产 `.gd` 跳过并在 stderr 列出 `mutation: skipped non-production changed files (outside the scope universe): [...]`；只剩非生产文件时具名失败并列出被跳过文件，dry-run 以同一具名原因走 `plan_blocked`。显式传入的 scope 非生产目标，fix 文案不建议按构造不可能成功的 `refresh the map`。非 Git、git 失败、scope 规则不可读或无匹配目标均 fail-loud；其中 dry-run 的 `plan_blocked` 形态见下方「两个同构点」。`--project-root` 显式优先，缺省从目标路径/CWD 向上发现最近的 `project.godot`，发现失败同样 fail-loud。

- **数值参数下限前置**：`--budget`/`--jobs`/`--timeout` ≥1 与 `--lines` 形态在 CLI 用法层校验（exit `2` 档：stderr 可读提示、stdout 无 JSON）——0/负 budget 不假绿；dry-run 同拒。measure 面 `--timeout` 同拒。

- **异常形态信封归一**：plan_only / prepare_required / plan_blocked（含 executor 多文件形态）恒为 `{tool, ok, summary, failures}`——plan 只在 summary，顶层无 `plan`/`error` 键；`failures` 恒在场（ok=true 空 list，error 级问题逐条 reason）。
- **输入前置校验**：显式 res:// `--tests` glob 不存在 → plan error 级 `tests_glob_target_missing`（plan_blocked，附锚定路径，先于任何 GUT）；地图缺失/过期的 prepare 提示（plan 问题 `attribution_map_missing_or_stale` 的 `fix`）指向 `gqt measure map-update --project-root .`，该阻断项由 prepare 自动续新接管（不要求 `--auto-prepare`；`--auto-prepare` 只补 import 缓存等其余 P1 项）。

- 前置：`<root>/addons/gut/gut_cmdln.gd` 必须存在；目标 godot 二进制必须可解析（见 [envelope.md](envelope.md)「Godot 二进制定位」）。缺失任一 → 统一 JSON failure（exit 1，`failures[0].reason` 含 `not found`）。
- **目标路径解析**：`<file.gd>` 相对路径统一锚定 `--project-root`（绝对路径直过），路径解析不依赖调用方 CWD——与文档示例形态（`gqt mutation src/... --project-root .`）一致。mutation 多文件检查点 / `run_mutation` / coverage `run_coverage` 三处同形态检查点同口径；找不到时错误消息附锚定后路径。

## 2. 旗标

- 可选 flag（省略即默认行为）：
  - `--tests <res://glob>`：受影响测试子集。普通目录按 GUT 语义枚举成脚本清单，与含同一批脚本的显式清单是同一个测试面摘要，击杀测试在目录内的已杀位点可以沿用，见 [mutation-selection.md](mutation-selection.md)「普通目录 `--tests` 的枚举选面」条。
  - `--dry-run`：只清点不跑 GUT，且不触发 map 续新、项目 import 或全项目 census。manifest 在场时输出差分计数预估 `summary.{diff_available,retry_estimate,executed_estimate}`。**可观测性**：可用 map 路径的 dry-run 披露 `summary.stage_timings`（`selection` 阶段实测并计入 `stage_reconciliation` 归因和，`baseline`/`per_mutant` 恒 `0.0`）、`summary.selection_scale={map_path, map_bytes, selected_test_scripts}` 并保持零 GUT；`unexplained_s` 不得吞掉选择面耗时。**只读计划聚合**：`summary.execution_plan` 以固定 `selection/route/budget/diff/preconditions` 五组聚合；`summary.execution_plan_meta` 增加 `partitions={derived,observed,runtime}`、`plan_id`（仅 hash derived）、`answers={channel,reasons,failure_paths,reuse_surface}`、`map_state` 与 `assumptions`。缺/旧 map 只在 `map_state` 披露 `would_renew=true`、`missing` 与 `cost`，不实际续新，也不覆盖上述选面 fail-loud；`validate_plan` 对无 handler assumption/未分类字段的 lint 仅供消费侧，不作运行门。**plan_only**：`--dry-run` 永不要求 map——无/旧映射且未 `--select full` 时返回 `ok=true`、`summary.selection_mode=plan_only`、`summary.plan`（含 `problems[]` 全量静态穷查结果与 `estimated_costs`）；dry-run 不触发选面 fail-loud，仅以 warning `attribution_map_missing_or_stale` 披露续新成本，其 `evidence` 即地图 `status` 的只读结论（`present` / `fresh` / `reason`（具名过期因素）/ `would_refresh` / `last_cost`，`reason` 取因素前缀串，截断 200 字符）。error 级 problems 于默认 run 与 dry-run 一律以 `plan_blocked` 中止：`ok=false`、`summary.error="plan_blocked"`、`summary.plan` 回显完整 plan，`failures[]` 每条对应一个 error problem 的 `code`+`evidence`。每个单文件 dry-run 另给静态耗时估算 `summary.plan.eta` 与恰一行 stderr 摘要（`plan_only` 形态为 `status=unavailable`），定义见 [mutation-disclosures.md](mutation-disclosures.md)「耗时估算（ETA）」条。
  - **dry-run 的两个同构点**：显式单文件目标不存在时，存在性校验先于 `plan_only` 早退，dry-run 与实跑同为 `mutation target not found: <目标> (anchored: <锚定路径>)`、exit `1`。无位置参数且 git-diff 派生没有目标时，dry-run 仍输出 plan：`ok=false` / exit `1`、`summary.error="plan_blocked"`、`summary.plan`（含 `problems[]` 与 `estimated_costs`），`failures[]` 为 `<code>: {"reason": …}`；code 具名区分 `mutation_targets_missing` / `mutation_targets_not_git` / `git_diff_failed` / `scope_rules_unreadable`，fix 文案随原因走。非 dry-run 的派生失败保持既有裸错误信封（无 `summary.plan`）。
  - `--mutation-warning N`（默认 50）：按**截断前**全量位点数判定，超阈值 stderr 告警 + `summary.attention`（建议拆分字符串）。不进任何 resume key。

其余旗标随机制分册：`--timeout-factor`、`--no-kill-bail`、历史杀手排序、宿主等待、`--break-on-baseline-failure` 见 [mutation-execution.md](mutation-execution.md)；`--check-baseline`、`--fail-on-red-baseline` 的接线与 `--mutation` / `--lines` 见 [mutation-selection.md](mutation-selection.md)。

## 3. plan-first 三段式与不耐受声明

- **plan-first 三段式**：mutation 与 measure run 共用 `plan → prepare → run` 流。plan 段（`mutation/plancheck.py::static_plan`）为只读静态穷查，硬预算 `PLAN_BUDGET_S=10s`；覆盖 autoload 目标、tests preload/load、Godot 二进制、GUT addon、import 缓存与映射状态；problems 以 `{severity ∈ {error,warning}, code, evidence, fix}` 形态落 `plan.problems[]`，`estimated_costs` 披露贵操作清单（同源 `runner._expensive_operations()`）。error 级 problems 触发 `plan_blocked` 中止；warning 级仅披露不阻断。prepare 段执行 import 缓存、映射构建/增量刷新与 warm pool 准备，分段计时披露于 `summary.stage_timings` 的 `instrument_prepare` / `baseline_preflight` / `gut_full_arm` / `gherkin_arm` / `planning` / `total`。run 段消费 prepare 产物。整条流以「盲跑 10-20 分钟后弹 run_error」为反面目标：plan 在 ≤10s 内把可静态发现的问题暴露，中断具名（`plan_blocked` / `route_drift` / `fail_on_red_baseline` / `suspected_instrumentation_intolerance` / 五类 `invalid_reason`）。

- **不耐受中断 + `--intolerant-tests` 声明草稿**：插桩臂观测到未插桩基线通过的 `(script, test)` 对失败时，以 `classification=suspected_instrumentation_intolerance` 中断 attribution map 构建路径。中断消息含：具名失败对、未插桩基线 face 与 wall_s、`instrumented run` 证据、恰一份可直接保存的声明草稿 `{"tests":[{"script","name","reason"}...], "coverage_limitations":[]}`（装载器接受的对象形态，保存后经 `--intolerant-tests` 原样传回即通过），以及三条处置选项：(a) 保存草稿并以 `--intolerant-tests <path>` 重跑；(b) 排查插桩缺陷；(c) `GQT_MEASUREMENT_EXPLICIT_PARTIAL_CONTINUE=1` 显式 partial 继续。全量建图中断与增量刷新中断两条路径各带恰一份草稿。`GQT_MEASUREMENT_INTOLERANT_TESTS=<path>` 供测量链 auto-build 路径复用同一组声明。测量侧 arm 在观测到 intolerance 时同步写入 `instrumentation_intolerant=[(script, test), ...]`，仅作披露不替代 `--intolerant-tests` 声明。声明按 `(script, test)` 身份精确旁路失败门控，并披露为 coverage 盲点。
  - **插桩不耐受草稿**：中断消息首行精简（计数 + top-1 对），声明草稿不内联 stderr；arms 懒基线路径与 gherkin 对照车道把草稿写入 `<root>/.qa-cache/gqt-intolerance-draft.json`（写前补自含忽略 `.gitignore=\*`，首次触达项目中断后 `git status` 保持空；装载器可原样 `--intolerant-tests` 传回），文档形态声明草稿经 `attrmap/map_source.py::intolerance_declaration_draft(pairs)` 程序化构造（建图/续新门路径共用；下文 annex 提示串内嵌的模块字样为运行时输出原文），续新/建图中断在可落盘时同样写该文件并在错误信息附路径。**三处文案形态**：建图/续新中断的 annex 后缀为 ` | classification=suspected_instrumentation_intolerance (N pair(s); top-1: <首对>) | evidence: … | declaration draft: not inlined — build via truth_select.intolerance_declaration_draft(pairs) or the arms-side draft file | options: (a)…(b)…(c)…`（可落盘时另附 ` | declaration draft: <草稿路径>`）；arms 懒基线通道的 stderr 为 `measure: N failing pair(s) classified suspected_instrumentation_intolerance (pass uninstrumented baseline, fail instrumented) — routed out of new_failures; declaration draft written to <草稿路径> — rerun with --intolerant-tests <草稿路径>`。
- **mutation 的旗标接线、入口校验与三形态披露**：`mutation --intolerant-tests` 在 plan 门之前把声明路径注入会话槽（`run_switches`，不写进程环境变量；`GQT_MEASUREMENT_INTOLERANT_TESTS` 仍是等价的环境变量入口），默认编排、`--jobs 1`、卡尺串行 `--tests` 三种会建图的形态都到达消费点，开关随分片下发（当前没有生产路径在 worker 里读取）；命令出口复位会话槽，进程环境保持不变。入口校验与 `measure run` 同名旗标共用装载器，dry-run 同样执行：读不出 / 非 JSON → `intolerant-tests load failed: <原因>`；非对象、`tests` / `coverage_limitations` 非 list、声明行字段不合法 → `intolerant-tests malformed: <原因>`，均为 `tool="mutation"` 的单个 `ok=false` JSON、exit `1`、零 traceback，先于建图与 GUT。带旗标时 stdout 恒带 `summary.intolerant_tests={declared, effective, reason}`，stderr 同步 `mutation: --intolerant-tests declared=<n> effective=<bool> (<reason>)`；`declared` 为 `tests` + `gherkin_scenarios` + `coverage_limitations` 的全部声明行数。dry-run plan_only：`effective=false`，reason=`dry-run does not build the attribution map — declaration not consumed this run`；dry-run `--select full`：`effective=false`，reason 明写 site preview 不消费声明；实跑且 prepare 执行全量建图 / 重建：`effective=true`，reason=`consumed by the attribution map full-build leg (auto map-build)`；实跑只复用地图或走增量腿：`effective=false`，reason 明写只有全量建图腿消费声明。不带旗标时 `summary.intolerant_tests` 与 stderr 行均缺席。

## 4. 契约示例

- **契约示例（判据命令，可执行）**：

```bash
PYTHONPATH=src python -m godot_qa_toolkit.cli mutation <file>.gd --project-root <root> \
  --mutation-warning 2 --budget 2 --tests res://tests/ --dry-run
# → summary.attention + summary.total_sites（截断前全量）+ retry_estimate

PYTHONPATH=src python -m godot_qa_toolkit.cli mutation <file>.gd --project-root <root> \
  --timeout-factor 3.0 --tests res://tests/
# → cold 源：summary.adaptive_timeout_s = max(timeout, baseline×3.0+1)
# → map 源（默认）：基线快照 elapsed=0，summary.adaptive_timeout_s = timeout

PYTHONPATH=src python -m godot_qa_toolkit.cli mutation <file>.gd --project-root <root> \
  --mutation "<file>#<scope_id>#<n>" --tests res://tests/
# → map 源（默认）：0 次基线 GUT + 1 mutant；cold 源：1 baseline + 1 mutant；ok/verdict 秒级确认
```

## 5. 集成判据 harness 契约

以下语义属于 `tests/integration/run_see1587_e2e.py` 与 `run_see1587_line_benchmark.py`，不是 gqt 的一级命令：

- **E2E 新产物证明**：测量前失效既有映射，测量后以内容哈希证明新 `/6` map；空测量或执行完整性不足不得靠旧产物/零引用假绿。默认 mutation 必须披露行级选面与实际 prefilter 来源。
- **行级基准门**：S0=显式 fn、S1=行范围并集、S2=默认 line、S3=oracle。当前孤立副本协议将 S3 披露为 file 级超集 oracle。性能门为 `S2/S0 ≤ 1 + A/A noise band`；合并面带宽取各面最大值，字面 ≤1.0× 清单仅作信息性保留。
- **对账完整性**：每个面 S0/S1/S2 均须 `compared>0` 且无 selection_error；只有 `killed` / `survived` 是可判定 verdict。`run_error` / `timeout` / `suspect` / `uncovered` 等不计 compared、不掩盖 mismatch，计入 `undecidable_excluded`；全不可判定轮必须 `ok=false` / RC=1。
- **pending 不是通过**：`--max-wall-seconds` 截止或 `--analyze-only` 缺轮次时输出 `status="pending"`、`ok=false`、completed/required 计数并 **RC=1**；续跑落盘全部必需轮次且通过 gate 后才给终判。
- **ETA 准确率验收 harness**：`tests/integration/eta_dynamic_acceptance.py`（`run-all` / `score`）同样不是 gqt 的一级命令；它在真机上采集 calibration 与 hold-out run，按 [mutation-disclosures.md](mutation-disclosures.md)「耗时估算（ETA）」条的准确率口径评分，做法见 [testing-eta-acceptance.md](../engineering/testing-eta-acceptance.md)。
