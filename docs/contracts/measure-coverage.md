# measure 契约：coverage

> **CLI 入口**：`gqt measure coverage`
>
> **源码入口**：`cli.py::cmd_measure_coverage`；实现在 `src/godot_qa_toolkit/coverage/`（`runner.py`、`mapping.py`、`evidence.py`）
>
> 公共信封、退出码总表与公共旗标见 [envelope.md](envelope.md)；本文只定义本域的增量。全部分册的导航见 [../contract.md](../contract.md)。
>
> 实现与本文冲突时以代码为准并回改本文。

## 1. `gqt measure coverage [file.gd] [--project-root <root>] [--min-percent 80] [--timeout 120] [--tests <res://dir-or-.gd>] [--evidence-out <dir>] [--prune-sinks] [--retain-days N] [--godot-bin <path>]`

- **行级映射唯一真源与 `prepare_fn` 注入**：`run_coverage` 经 `coverage/mapping.py::project_file_coverage` 消费账本统一接口（B07b：行事实取 `ledger_entry.select_face_covered_lines` 单源，新鲜取 `ledger_entry.freshness_state`，`map_path` 报告键为账本标识 `<root>/.qa-cache/ledger-v1`（P3），不读 `attribution-map.json`）。已有新鲜账本时覆盖投影零 GUT、零第二次插桩；目标解析后先判无可执行行 `vacuous` 短路返回（不触达续新），否则 `_mapping_ensure` 在需要续新时调外部显式透传的 `prepare_fn`。生产链由 `cli_measure_coverage` 注入 `attrmap.map_contract.refresh` 组合适配，`coverage/mapping.py` 不 import `map_contract`；`GQT_ATTRIBUTION_MAP_MODE=off` 时 `_mapping_ensure` 只读跳过。需续新而未传 `prepare_fn`（无全局默认回调）或 `prepare_fn` 失败均具名 `CoverageMappingError`（统一 JSON，exit `1`），不回退第二续新入口；正常 run 侧投影由结构保证只读不续新。
- `--project-root` 显式优先，缺省从目标文件/CWD 向上发现最近的 `project.godot`；显式非法或发现失败均 fail-loud。真实 Godot 项目导入缓存不全时默认自动导入一次（`GQT_AUTO_IMPORT=0` 可关断）；已有新鲜投影无需执行引擎。
- `--timeout` 作用于映射构建/增量刷新阶段，不是新鲜投影的 GUT 预算。`--tests` 以目录边界或单文件精确匹配过滤映射中的测试脚本，再按这些脚本的行事实投影；省略即使用完整映射测试面。**空选择面哨兵**：显式 glob 过滤后 0 脚本 → 具名 `CoverageMappingError`（`empty selection face`，走统一 JSON 失败信封 exit 1）——绝不静默产出权威外观的 0.0%；glob 命中脚本但覆盖 0 行 = 真实零覆盖，语义不变。
- **elif 条件行覆盖语义**：`elif_branch` 条件行纳入可插桩行集与归属事实。elif 头行前物理插桩语法非法——探针经 `elif_head_anchors` 锚定到分支体首语句行发射（块插桩并入体首块，零新增探针）；覆盖语义 = **条件为真**（体首语句执行即记 elif 行），false 路径求值不计——与 `if_branch` 头行「求值即点火」的保守差异在此显式披露。`else_branch` 头行仍排除（无求值语义、无变异位点）。
- **映射 universe 缺目标哨兵**：预存映射 universe 不含目标 → 零 GUT 具名失败 `target_not_in_map_universe`（附重建指引）；stale 错误信封为单前缀（detail 不重复 reason）。
- **执行证据**：`probes_fired` 取自账本 `execution_evidence`（`heads.meta.arms_state.gut_full`，P6 同源），`probes_source=map_arms_state`，不是本次伪造的探针计数。账本臂无效、缺 `probes_fired`、非 vacuous 面却零探针均 run_error；零可执行行才走 `vacuous=true` 终态。
- `--evidence-out` 由投影结果写 `coverage-evidence/2` bundle；hits_lines 来自映射，probes_fired 来自 arms_state，不新增第二次 GUT。写失败具名 fail-loud。
- `--prune-sinks` 只清理遗留 `qa-coverage-hits-*` 文件，不产生覆盖答案；`file` 仅在该模式下可省略。
- 正常输出：`summary: {file, total_lines, covered_lines, coverage_percent, min_percent, probes_fired, probes_source, branch_total, branch_covered, branch_coverage_percent, hits_lines, coverage_source, attribution_map, selection_scripts, vacuous}`；`coverage_source=line_mapping_projection`。分支覆盖仍为源码结构 + 命中行的 observational 推导，不进 ok 判定。
- `ok = coverage_percent >= min_percent`；映射/证据错误强制 `ok=false`。未达标 failure 附 `covered/total/uncovered_lines`（最多 20 行）。

## 2. `gqt measure coverage [file] [--project-root <root>] --evidence-out <dir>`

`--evidence-out` 由当前行级映射投影生成 `coverage-evidence/2` bundle，不重跑 GUT、不新增插桩：

- `hits_lines` 来自 `test-attribution/7` 行事实；`probes_fired` 来自映射 `arms_state.gut_full`，不得伪造本次执行证据。
- bundle 保留 `evidence_version`、target identity、T/I/C、census_gaps、sentinels、entry_states 与 file_state；无 score 字段，unknown/vacuous 不出分。
- 映射不可用或证据缺失时仍可写具名失败 bundle（run_error、空 hits），供 `measure risk` 降级披露；evidence 写失败本身也须具名失败。
- 不传 `--evidence-out` 时只输出既有 coverage JSON 契约。

## 3. `gqt measure coverage --prune-sinks [--retain-days N]`

显式清理旧 `qa-coverage-hits-*` sink：只处理 mtime 超保留期（默认 7 天）的文件；不产生覆盖答案，也不读取旧 sink 作为当前行事实。
