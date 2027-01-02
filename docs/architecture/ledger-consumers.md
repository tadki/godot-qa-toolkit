# 原大图消费方盘点与第 4 块接入映射（架构现状）

> **源码边界**：`src/godot_qa_toolkit/` 中读取归属地图（账本投影或兼容图文件 `.qa-cache/attribution-map.json`）的模块
> **关联契约**：[ledger-interface.md](../contracts/ledger-interface.md)（统一接口）、[measure-map.md](../contracts/measure-map.md)、[measure-risk.md](../contracts/measure-risk.md)、[mutation-selection.md](../contracts/mutation-selection.md)
> **关联决策**：[ADR-0029](../adr/0029-ledger-key-immutable-objects-and-transition-gates.md)、[ADR-0031](../adr/0031-ledger-single-source-read-gate-and-no-full-fallback.md)；终态要求见 SEE-1794《定案总计划》D18（Owner 裁决 2026-12-25）
> **核对基准**：2026-12-27，源码 `27b3de24`。本文只写此刻为真的接入现状；第 5 节的接法是建议，不是已实现的行为。

## 1. 职责边界

- **负责**：登记仓内每个原大图消费方读什么、经哪个入口读、是否已在账本事实源上；给出原读取字段到账本来源的映射，以及第 4 块（SEE-1807）接入时每个消费方的落点与注意事项。
- **不负责**：接口的定义（[ledger-interface.md](../contracts/ledger-interface.md)）；账本链路自身的结构（[ledger.md](ledger.md)）；接入的实施与选测规则（SEE-1807）。

## 2. 结构与数据流

```mermaid
flowchart LR
    OBJ[("ledger-v1：记录与指针")]
    PROJ["ledger_projection：投影"]
    MAP[("attribution-map.json：兼容导出")]
    VIEW["map_read.view / map_status.status"]
    A["A 类：经统一入口"]
    B["B 类：直读文件或沿用整图判据"]
    C["C 类：文件只作展示或在场探测"]

    OBJ --> PROJ
    PROJ -->|记录全 fresh| MAP
    PROJ --> VIEW
    VIEW --> A
    MAP --> B
    MAP -.-> C
```

读图：账本是事实源，兼容图文件是全 fresh 时导出的快照。A 类消费方只拿 `view()` / `status()` 返回的投影视图，不碰文件；B 类消费方直接读文件或用整图判据判新鲜；C 类消费方读文件只为展示或探测在场，新鲜度仍走账本判据。第 4 块的终点是运行期不再生成、读取、自检 `attribution-map.json`，届时 B、C 两类都要改接。

盘点方法：对 `src/` 全量做 AST 扫描找出引用 `project_legacy_doc` / `export_legacy_map` / `_load_map_doc` / `load_map` / `map_path` / `read_map_doc_soft` / `view` / `status` 的函数，再对 `attrmap` 之外的模块 grep `from ..attrmap` 取 import 行，逐条读函数体核实。

## 3. 盘点：三类消费方

### 3.1 A 类：已经经统一入口（账本事实源 + 投影视图）

| 消费方 | CLI 入口 | 入口与读取内容 |
|---|---|---|
| `coverage/mapping.py::_mapping_doc`、`coverage/runner.py::_cov_probes_evidence` | `gqt measure coverage`、`gqt measure risk` | `map_read.view()`：`MapView.doc` 的行表与快照面（经 `coverlink.project_coverage_from_map` 投影）与 `map_path`；不新鲜抛 `MapContractError`，转具名 `CoverageMappingError` |
| `mutation/prefilter.py::prefilter_resolve_map` | `gqt mutation` | `map_read.view()`：`doc` 与 `map_path`；不可用即下沉披露、回退不过滤 |
| `mutation/truth_lines.py::ownership_for`、`mutation/planning_lines.py::_line_map_sets`、`mutation/planner.py::site_granularity` | `gqt mutation` | `map_read.view()`：行级真值所需的投影视图（`doc` 或 `projection_inputs`） |
| `mutation/equivalent.py::_fresh_verdict_table` | `gqt mutation` | `map_read.view()` 取判定表；同函数另调 `verdict_source.map_baseline_snapshots`（属 B 类，见 3.2） |
| `cli_measure_risk.py::_risk_targets_outside_map_universe` | `gqt measure risk` | `map_read.view()`：地图宇宙预检 |
| `mutation/plancheck.py::_map_problem` | `gqt mutation`（plan 检查） | `map_contract.status`：`present` / `fresh` / `factors` / `would_refresh` / `last_cost` |
| `cli_measure_map.py::cmd_measure_map_update` | `gqt measure map-update` | `map_contract.status` 与 `refresh` |
| `cli_measure_coverage.py::cmd_measure_coverage` | `gqt measure coverage` | `map_contract.refresh`（prepare 适配） |

### 3.2 B 类：仍直读兼容图文件或沿用整图判据

| 消费方 | CLI 入口 | 现在怎么读、读什么 |
|---|---|---|
| `risk/map_measure.py::map_scan_measure`（`risk/shadow.py::run_shadow_from_paths` 调用） | `gqt measure risk` | 直接 `json.loads` 读 `<root>/.qa-cache/attribution-map.json`，不判新鲜。字段：`arms.gut_full.line_to_tests`、`arms.gherkin`、`tests_face`、`arms_state`（`gut_full.probes_fired` 与 `gherkin`）、`instrumentable_lines`、`recipe_hash_pristine`、`file_sha256`。读不到即具名 `run_error`，不伪造覆盖 |
| `mutation/testscan.py::_attribution_scripts_from_map`（同模块 `explicit_face_warning` 调用） | `gqt mutation`（显式 `--tests` 的选面警示） | 直接 `json.loads` 读同一路径，取 `arms.gut_full.line_to_tests[rel]`；读不到返回 `None`，不警示 |
| `mutation/truth_select.py::resolve_selection`（含 `_resolve_entry_doc`、`_evaluate`、`_line_group_load`、`_fn_group_load`） | `gqt mutation`（文件级选面） | `map_source.map_path` 加 `load_map` 直读文件；新鲜度用整图判据 `map_fresh.assert_map_fresh`，另查 `file_sha256[rel]` 与文件的绑定和 `arms_valid`；行事实取 `arms.gut_full`。选面元数据带 `mapping.path`，行级与函数级选面按该路径二次装载 |
| `attrmap/verdict_source.py::map_baseline_snapshots`、`_verify_prepared` | `gqt mutation`（判定基线快照）、prepare 链尾 | `_load_map_doc` / `load_map` 直读加整图判据 `_assert_fresh`；`map_baseline_snapshots` 从判定表取红测条目合成基线，直接调用方是 `mutation/executor_impl.py::_build_chunks`、`mutation/equivalent.py::_fresh_verdict_table` 与 `mutation/runner_plan.py`；`_verify_prepared` 的调用方是 `map_contract.prepare_map_for_baseline` 与 `verdict_source._prepare_build_missing` |
| `attrmap/ledger_query.py::_load_usable_map` | `line_to_features`（无账本时） | 无 heads 时回退 `map_source.read_map_doc_soft` 加 `assert_map_fresh`；有账本不走此分支 |

### 3.3 C 类：文件只作展示或在场探测，判据走账本

| 消费方 | 入口 | 文件的用途 |
|---|---|---|
| `attrmap/map_status.py::_evaluate_fresh` | `status` / `view` | 导出图可读时只为取 `last_cost`；读不到改用投影。新鲜度只看 `ledger_gate.records_state` |
| `attrmap/map_status.py::map_preview_state`（`mutation/runner_dryrun.py::_dry_run_plan_facts` 调用） | `gqt mutation --dry-run` | `load_map` 只探测文件在场与可解析；新鲜度经 `status` |
| `attrmap/ledger_renew.py::_ledger_baseline` | `refresh` 的账本单轮 | 优先取账本投影；投影不可用时回退读默认导出文件作增量基线 |

不在本盘点内的相关读写：兼容图的生成与整图续新（`map_build.py`、`verdict_source._prepare_*`）是写入方；`map_source.ledger()` 是自动建图事件台账，不是图内容；`cli_measure_risk.py` 与 `mutation/runner_plan.py` 读 `map_source.mode()` 只取开关。

## 4. 字段映射：原大图字段到账本来源

投影（`ledger_projection.project_legacy_doc`）按下表把账本内容还原成兼容图的同名键；消费方读兼容图的某个键时，账本侧的来源是：

| 兼容图字段 | 账本来源 | 现有公开读法 |
|---|---|---|
| `arms.gut_full.line_to_tests`、`test_to_lines`、`script_to_lines`、`test_to_functions`、`script_to_functions` | 当前指针记录（`arm="gut_full"`）的 `lines` 与 `functions`，`lane` 为 `test` 或 `script` | `map_read.line_to_features(root, rel, line)`（按行查，带过期标注）；整表只能取投影视图 |
| `arms.gherkin` 的 `feature_to_lines`、`line_to_features` | 当前指针记录（`arm="gherkin"`）的 `lines`，按 feature 键反查 | `map_read.line_to_features` 的 `features` 列 |
| `test_verdicts` | `lane="test"` 记录的 `verdict` / `classification` / `verdict_script` | `MapView` 的 `executable_reds()`；整表取投影视图 |
| `arms_state` | `heads.meta.arms_state`（Gherkin 臂停用时投影成 `disabled`） | 投影视图；读门看运行时开关 |
| `tests_face` | `heads.meta.tests_face` | 投影视图 |
| `file_sha256`、`production_content_sha256`、`feature_sha256` | `heads.meta` 同名键 | 投影视图 |
| `target_files`、`instrumentable_lines` | `heads` 顶层同名键 | 投影视图 |
| `report_recipe_hash`、`recipe_hash_pristine`、`recipe_buildable` | `heads.meta` 同名键，导出时按当前现值对齐 | 投影视图 |
| `increment`、`increments_since_full` | `heads.meta.increment` 与 `heads.calibration.increments_since_full` | 投影视图；`status` 的 `last_cost` |
| 新鲜度（整图判据 `assert_map_fresh`） | `ledger_gate.records_state`：记录失配、缺记录、目标差集 | `map_status.status`、`map_read.view`（不新鲜抛 `MapContractError`） |

逐条取记录的公开入口现有 `ledger_store.current_records(root, lane=None, arm=None)` 与 `ledger_key` 的 `records_covering_file(root, rel)`、`expired_records_by_file(root, rel)`（后两个在入口 [contract.md](../contract.md) 的测试 seam 登记里属非契约承诺面，接入前要先定去留）；按文件整表反查目前没有独立公开查询，只有投影。

## 5. 第 4 块接入映射（历史建议与 B08-3a 终态口径）

> **口径更新（B08-3a，2027-01-02）**：本节下方 2026-12-27 版表格中「经 `view()` 取一次整图投影（`MapView.doc` 同键）」的建议**已被取代**。依据 Owner 2026-12-27 裁决（终态消费方不依赖 `MapView.doc` 旧表结构、只读账本统一查询接口，见 §SPEC-020）与 SEE-1807 B08 切源：B08-3a 起 `MapView` 实例已去除 `doc` 字段（`vars(v)` 仅 `project_root`/`map_path`），`map_read.view`/`map_status.status`/`map_contract.status`/`map_contract.view` 返回的 `MapView` 不再承载整图 JSON 投影；`map_contract.refresh` 薄委托 `ledger_entry.refresh_ledger` 原生闭环，不再导出 `attribution-map.json` 或调用 `project_legacy_doc`/`project_tables`/`export_legacy_map`。

下表为本批完成切换的门面终态口径与后续移交项（取代旧「经 `view()` 取整图投影」建议）：

| 门面 / 消费入口 | 终态读取来源与返回契约 | 批次状态 |
|---|---|---|
| `map_read.view(root)` / `map_contract.view(root)` | 读 `ledger_entry.freshness_state` 判在场与新鲜；不新鲜/无账本抛 `MapContractError`（附 `.mismatches`/`.stale_records`），fresh 返回账本后端 `MapView`（无 `doc`，`map_path` 为 `<root>/.qa-cache/ledger-v1` 展示串） | B08-3a 已切 |
| `MapView` 公开方法（`tests_for`/`executable_reds`/`gherkin_gate`/`projection_inputs`/`line_to_features`） | 全部薄委托 `ledger_entry` 公开查询（`target_selection_facts`+`verdict_facts`/`verdict_facts`/`gherkin_face_for`/`instrumentable_lines_of`/`line_to_features`），按旧返回结构薄适配 | B08-3a 已切 |
| `map_status.status`（`map_contract.status`） | 薄委托 `ledger_entry.freshness_state`，返回 `{present, fresh, factors, would_refresh, scope, reason, last_cost, mismatches, stale_records, missing, targets}`，fresh 附 `view`；不再读旧图或导出快照 | B08-3a 已切 |
| `map_status.map_preview_state` | 薄适配统一状态查询（目标经 `anchor_to_project_root` 锚定），三键 `{present, fresh, reason}`，词表 `map_missing`/`map_unusable`/`map_fresh`/`map_stale:<detail>` | B08-3a 已切 |
| `map_contract.refresh` | 薄委托 `ledger_entry.refresh_ledger` 原生闭环；预算异常最先原样上抛、契约族透传、非契约异常转 `MapContractError("renewal pipeline failed (...)")`；成功 fresh 返回带账本 `MapView` | B08-3a 已切（D-003 `intolerant_config` 参数归 B08-3b） |
| `cli_measure_map.cmd_measure_map_update` | 经 `map_contract.status`/`refresh` 取态与续新；Gherkin 臂状态从 `ledger_entry.execution_evidence` 的 `gherkin_state` 取 `state`/`invalid_reason`，`reason` 取刷新前 `status.reason`（`already_fresh=True` 零新键）；不读 `MapView.doc` | B08-3a 已切 |
| `map_disclosure.warm_map_if_enabled` | 直接调 `ledger_entry.refresh_ledger` 原生入口；预算计划/perf 披露与 `refresh` 共用 `_run_refresh_with_map_perf` 单源 | B08-3a 已切 |
| `verdict_source._prepare_*`/`_verify_prepared`、`ledger_renew` 旧环、`map_contract.prepare_map_for_baseline` | 本批未改 `verdict_source`/`ledger_renew` 旧模块；`prepare_map_for_baseline` 保留薄调 `refresh` 适配（S7 结构钉与测试引用），随旧续新死代码与 D-003 分类接线一并处理 | 移交 B08-3b |
| `map_view._red_entries`/`check_view_contract`/`view_from_doc` 兼容壳 | 仍被旧模块引用或为兼容壳（`_red_entries` 当前 `src/` 外部调用 0；`check_view_contract` 被 `verdict_source`/`ledger_renew`/`ledger_projection` 引用；`view_from_doc` 被 `ledger_renew` 调用）；本批保留 def 不制造半删 import | 移交 B08-3b / B09 / B10 |

以下为 2026-12-27 版原始建议表，仅作历史对照保留；凡写「经 `view()` 取投影」「投影视图 `MapView.doc`」的建议均已由上方终态口径取代，不再作为实施依据：

| 原消费方 / 读取字段（历史建议） | 对应入口与字段映射（历史建议） | 建议接法与注意事项（历史） |
|---|---|---|
| `risk/map_measure.py::map_scan_measure`：整图 doc 与 `arms`、`tests_face`、`arms_state`、`instrumentable_lines` | `map_read.view()` 的 `MapView.doc`（投影同键） | 改为经 `view()` 取一次投影。保持单次装载（契约的装载计数锚）；不新鲜时的 `MapContractError` 转成现有具名 `run_error`。`arms_state.gut_full.probes_fired` 来自 `heads.meta.arms_state`，需确认写回链仍写入该键。`measure-risk.md`「单次装载」条须同 PR 改写 |
| `mutation/testscan.py::_attribution_scripts_from_map`：`arms.gut_full.line_to_tests[rel]` | 按行查询 `map_read.line_to_features`，或投影的 `line_to_tests` | 改经 `view()`；现有语义是「映射不可读就不警示」，接入后要把 `MapContractError` 映射回 `None`，不能变成硬失败 |
| `mutation/truth_select.py::resolve_selection`：`assert_map_fresh` 整图判据、`file_sha256[rel]`、`arms.gut_full` | `map_read.view()` 或 `map_status.status`；文件绑定改看 `target_files` 与记录的 `lines` | 新鲜度改走统一入口。选面的具名原因现在靠匹配 `assert_map_fresh` 的消息文本得出（`tests_face_drift`、`recipe_hash_stale` 等），要改成由 `status.mismatches` 的 `kind` 与 `reason` 映射。`mapping.path` 元数据与行级、函数级选面按路径二次装载的做法在文件停用后不成立，需换成不依赖文件的凭据（待裁）。`mutation-selection.md` 的相关条须同 PR 改 |
| `verdict_source.map_baseline_snapshots`、`_verify_prepared`：`_load_map_doc` 加 `_assert_fresh` | 红集取 `lane="test"` 记录的 `verdict`（经 `MapView.executable_reds()`）；新鲜度取 `records_state` | 判定基线的来源不变（仍是地图红集），只换读取入口。`_verify_prepared` 是 prepare 链尾的一致性复检，可直接复用 `refresh` 的复检结果，避免第二套判据 |
| `ledger_query._load_usable_map`（原无账本回退，SEE-1807 B02 已删） | `line_to_features` 无 heads 返回全空集、`stale=true`、`details.kind=map_missing` | 已按 P2/D18 完成退役：回退函数 `_legacy_fallback`/`_load_usable_map` 已删除，不再读旧图 |
| `map_status._evaluate_fresh` 的 `last_cost`、`map_preview_state` 的在场探测、`ledger_renew._ledger_baseline` 的回退 | `last_cost` 取 `heads.meta.increment`；在场探测改 `ledger_store.read_heads` 是否为 `None`；增量基线只取投影 | 三处都是小改：去掉对文件的读取即可，判据与数据流不变 |

接入顺序建议先改 C 类（无契约变化），再改 B 类中只读不判新鲜的两处（`risk/map_measure.py`、`mutation/testscan.py`），最后改带整图判据与选面元数据的 `mutation/truth_select.py` 与 `verdict_source`。每改一处，同步该域契约分册与对应测试的钉扎。

## 6. 已知限制

- **两套判据并存**：B 类的 `mutation/truth_select.py` 与 `verdict_source` 仍用整图判据判新鲜，与账本路径的 `records_state` 不同源；兼容图只在记录全 fresh 时导出，所以文件被读到的时刻两者结论一致，但 `truth_select` 报出的具名原因来自整图判据的消息文本（SEE-1818 代码审查与 ADR-0031 已知限制条）。
- **直读文件的三处没有新鲜度保护**：`risk/map_measure.py` 与 `mutation/testscan.py` 不判新鲜，读到什么用什么；`measure risk` 的新鲜度由命令前置的预温与预检保证，`testscan` 的结果只用于警示。
- **按文件整表反查缺公开查询**：现有公开入口只有按行的 `line_to_features` 与逐记录装载，B 类接入时若需要整表只能取投影视图，接口是否补一个按文件查询待 SEE-1807 定（待裁）。

## 7. B08-3b 收口状态

- 测试夹具 `legacy_compat` 过渡参数与旧图写出单点已清零：`attribution_fixtures.write_map`/`line_facts_map`/`seed_projection` 唯一走原生账本种子，全仓 `legacy_compat=True` 文本出现数 0；12 个外部测试目标与 2 个 ETA 目标原断言不动全绿。
- `verdict_source` 精简壳已删 `_prepare_build_missing`/`_prepare_full_rebuild`；`map_baseline_snapshots` 仍单行薄委托 `ledger_entry.verdict_baseline_snapshots`，`_prepare_increment_renewal` 过渡保留至 B09/B10 随 `ledger_renew` 退役。
- D-003 `intolerant_config` 显式参数由 `cli_mutation` 装载校验后经 `_prepare_map_fresh` → `warm_map_if_enabled` → `ledger_entry.refresh_ledger` 透传至 `ledger_cycle` 写回分类（命中红记录标 `suspected_intolerant`、`verdict` 保持 `red`）。
