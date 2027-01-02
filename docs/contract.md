# gqt 接口契约（入口）

> 权威来源：`src/godot_qa_toolkit/cli.py`。本文档化机器可判的输入/输出约定，消费方（agent、CI、其他脚本）以此为准。实现与本文冲突时以代码为准并回改本文档。
>
> 契约按域分册，放在 `docs/contracts/`；本页只给调用形态、分册导航，以及未接线模块与测试 seam 的登记。公共信封、退出码与写入边界只在 [contracts/envelope.md](contracts/envelope.md) 定义一次，各域分册只写本域的增量。

## 1. 调用形态

```
gqt <command> [args]           # console script（pyproject [project.scripts]）
python -m godot_qa_toolkit.cli <command> [args]      # 等价入口
```

**五个一级入口**：

```text
gqt
├─ gherkin compile / run / mutate
├─ mutation
├─ measure suite / scope / run / diagnose / map-update / coverage / complexity / arch / parity / registry-diff / risk
├─ gut run
└─ doctor
```

**无兼容层**：不保留别名、argv 重写、隐藏 parser 或弃用警告；不存在的子命令或旗标由 argparse 拒绝（exit `2`，stdout 无 JSON）。stdout `tool` 值为 `gherkin` / `mutation` / `measure.<leaf>` / `gut.run`。版本化标识为 `measurement-suite/3` 与 `measurement-report/3`；attribution 当前 schema 为 `test-attribution/7`；旧 schema 产物一次性失效，无迁移无脏合并。

## 2. 分册导航

| 命令 | 分册 | 管什么 |
|---|---|---|
| 全部命令共用 | [envelope.md](contracts/envelope.md) | 定位与边界、调用形态、统一输出 JSON 信封、退出码、`--project-root`、Godot 二进制定位、写入边界、等待上限 |
| `gqt gherkin compile` / `run` / `mutate` | [gherkin.md](contracts/gherkin.md) | 握手与预检、输出与失败语义、变异矩阵、私有目录管线（`--keys`、`--out-dir`、`--suite-dir`、`--gherkin-probe-keys`） |
| `gqt mutation` | [mutation.md](contracts/mutation.md) | 入口、前置、旗标、plan-first、不耐受声明、集成判据 harness |
| `gqt mutation` 的选面与判定基线 | [mutation-selection.md](contracts/mutation-selection.md) | 行级真值选面、卡尺寻址、prepare 续新、判定基线 |
| `gqt mutation` 的执行机制 | [mutation-execution.md](contracts/mutation-execution.md) | W 通道、磁盘影子槽、缓存身份、warm 池、prefilter、差分与 resume v2 |
| `gqt mutation` 的输出与披露 | [mutation-disclosures.md](contracts/mutation-disclosures.md) | 披露治理、测量仪表、进度面、中止契约、正常输出与 validity、耗时估算（ETA） |
| `gqt mutation` 的等价账本 | [mutation-equivalence.md](contracts/mutation-equivalence.md) | 系统条目、项目账本 `.gqt-equivalents.json` 的字段与生效规则、守护判定、`site_decisions` 取值、寻址与具名失败 |
| `gqt measure complexity` / `arch` / `parity` / `registry-diff` | [measure-static.md](contracts/measure-static.md) | 静态检查、CC parity、registry 快照与差分 |
| `gqt measure coverage` | [measure-coverage.md](contracts/measure-coverage.md) | 行级映射投影、evidence bundle、遗留 sink 清理 |
| `gqt measure suite` / `run` / `diagnose` | [measure-run.md](contracts/measure-run.md) | 套件定义、双臂编排、union 有效性、性能门、行级归属与增量 |
| `gqt measure scope` / `map-update` | [measure-map.md](contracts/measure-map.md) | 测试地图与范围规则契约、账本读门与账本路径的 `refresh`、`line_to_features`/`select_tests` 查询与账本 schema |
| 账本统一接口（Python 公开入口；CLI 侧只有 `gqt measure map-update`） | [ledger-interface.md](contracts/ledger-interface.md) | 判据单源 `records_state`、补跑计划、只读入口 `status`/`view`、`refresh` 的账本单轮与 `executor`/`scope_diff`、投影导出、三层环境子键、指针短锁、Gherkin 臂停用与退役开关 |
| `gqt measure risk` | [measure-risk.md](contracts/measure-risk.md) | `--performance-file` 校验、资格披露、地图宇宙预检、单次装载 |
| `gqt gut run` / `gqt doctor` | [gut-and-doctor.md](contracts/gut-and-doctor.md) | 选面、分片与通道路由、诊断透传、失败明细；editable 安装自检 |

源码注释、`--help` 文本与外部文档里有按旧节号引用契约的写法（如「contract §6」）。旧节号按下表找：

| 旧节号 | 现在在哪 |
|---|---|
| §1–§3、§5–§7 | `contracts/envelope.md` |
| §4.2（complexity、arch）、§9 | `contracts/measure-static.md` |
| §4.2a–§4.2c、§12 | `contracts/gherkin.md` |
| §4.3 | `contracts/mutation.md` 及 `mutation-selection.md`、`mutation-execution.md`、`mutation-disclosures.md`、`mutation-equivalence.md` |
| §4.4、§10 | `contracts/measure-coverage.md` |
| §4.5、§4.6 | `contracts/gut-and-doctor.md` |
| §8 | 本页「deferred 与测试 seam 登记」 |
| §11、§13.1–§13.6 | `contracts/measure-run.md` |
| §13.7 | `contracts/measure-map.md` |
| §13.8、§13.9 | `contracts/measure-risk.md` |
| §14 | `contracts/mutation.md` |

## 3. deferred 与测试 seam 登记（源码注释里的 `docs/contract.md §8` 即指本节）

本节登记有意保留、但不属于契约面的条目。登记在这里的模块与名字不是对消费方的承诺：消费方（agent、CI、脚本）不得依赖它们。条目随代码同一提交更新，登记格式见 [machine-contract.md](doc-specs/machine-contract.md)。

跨域依赖边界的维护约定（独立地图域 `attrmap`、共享事实 `map_facts` / `toolchain_face`、顶层决策与错误 `map_decision` / `map_plan` / `map_errors`、中立投影 `coverlink` 与 `mutation/prefilter`、公开 helper 单源、D3/D3-M1、D4、D5）见 [module-map.md](architecture/module-map.md) §3.4；地图维护正门为 `map_contract.status`/`refresh`、只读视图正门为 `map_read.view`（`map_contract` 门面再导出），新增公开只读查询 `line_to_features`/`select_tests` 由 `map_contract` 再导出（`map_read` 薄委托，契约见 [measure-map.md](contracts/measure-map.md) 第 4 节），续新唯一链走 `map_contract.refresh`。有账本时这些入口的判据、返回结构与失败出口见 [ledger-interface.md](contracts/ledger-interface.md)，模块边界见 [ledger.md](architecture/ledger.md)，原大图消费方的接入现状见 [ledger-consumers.md](architecture/ledger-consumers.md)。`measurement → mutation` 与 `measurement → attrmap` 均为 0，跨域 SCC=0 由 D4 全 AST 直查真实源码 AST 钉住（D3 白名单不豁免、单域非平凡分量只单列不判红不钉尺寸），D3-M1 是否扩入顶层共享模块为待 Owner 裁决未决项 D-003（现行未扩）。对应 lint 门逐条判定见 [testing-lint.md](engineering/testing-lint.md)「跨域依赖边界 lint 门」与「入口层边界 lint 门」两节。

### 3.1 未接线模块与设计稿（deferred）

以下条目生产零调用方，状态显式为 **deferred**——未接线进任何判据报告链，消费方不得预期其输出出现在任一子命令 `summary` 中：

| 登记对象 | 现状（唯一进入方式与守护测试） | 触发条件（接线或恢复方向） | 退出登记 |
|---|---|---|---|
| `fsprobe.py`（`FsBaselineStore` / `probe_environment` / `recommend_projection`） | 没有任何子命令调用它：`probe_environment` 只读零写入，`FsBaselineStore.record` 会写 `<project>/.qa-cache/gqt-fsprobe/`，两条路径都不被触达。保留裁决见 [ADR-0027](adr/0027-reset-gates-removal-and-g3-deferred.md)；行为由 `tests/unit/test_fsprobe_see1405.py` 钉住 | mutation 报告链决定采用 fs 启动税投影时接线：把 `recommend_projection` 的输出并入报告的 `summary.fs_projection`，在 cli/collector 层落地，配套基线 store 与运行期探测 | 接线后本条移除，`fs_projection` 键在对应分册登记 |
| `mutation/gdself_stats.py` | 只能经 `python -m godot_qa_toolkit.mutation.gdself_stats --project-root <KOL>` 主动执行的一次性诊断脚本；行为由 `tests/unit/test_gdself_stats_see1405.py` 钉住 | 无日常接线义务；gdself 正向索引立项且需要定期量化收益时重估为周期工具 | 接线为周期工具后本条移除 |
| G3 静态重放门（设计稿，非模块） | 无生产实现。判定语义、所需输入与未接线原因见 [ADR-0027](adr/0027-reset-gates-removal-and-g3-deferred.md)；其余重置门的生产钉子见 [mutation-pipeline.md](architecture/mutation-pipeline.md) 第 3 节 | 宿主 worker 协议新增逐成员静态值回报字段，且 Owner 批准把它升级为事前门（行为变更，另行立项） | 按设计稿实现后本条移除 |

`fs_projection` 键不属于任何子命令的 `summary`；该接口属后续演进，不属于当前契约。

### 3.2 测试 seam 登记

测试会引用 `src/` 的内部名。每类引用都要有登记，登记不构成契约。判定与扫描口径见 [testing-lint.md](engineering/testing-lint.md)「隐式状态与测试边界 lint 门」一节。

| 引用类型 | 规则 | 登记表或守卫它的 lint |
|---|---|---|
| 测试引用 `src` 的私有名 | 只减不增。先改走公开入口（`<域>_entry.py` 门面、公开函数、`tests/support/` 夹具）；确需直接引用时登记基线，在交付说明里逐条列出，经 Leader 复核 | `tests/unit/seam_baseline_see1773.json`（E4a；键 = 测试文件、src 模块、符号，值 = 引用处数） |
| unit 引用 integration 车道的驱动内部 | 只减不增，不得新增；跨文件共享的夹具放 `tests/support/` | `tests/unit/lint_rules_see1773_seam.py` 的 `_LANE_ISOLATION_ALLOW`（E4b） |
| pytest 收集面内插入 `sys.path` | 不得新增：`tests/conftest.py` 已全局插入 `tests/unit` | 同文件的 `_LANE_SYSPATH_ALLOW`（E4c，空集） |
| 公开门面的命名 | 放 `<域>_entry.py`，函数体运行时委托到定义模块（调用时才读模块属性），测试补丁的查找处与目标模块以 SEE-1831 §SPEC-007 补丁重绑门基线为准（只减不增；接缝登记表初值：`engine.py` 的 `spawn_godot`/`run_godot`/`spawn_resident_worker`/`spawn_worker_engine` 与 `cold.run_once`；登记名只在定义点免判）。现有 `mutation/runner_entry.py` | 入口层不得导入业务域私有名（L9，基线为空） |
| 旧位置的同名再导出 | 与定义模块是同一对象；补丁点迁走后再考虑删除 | `tests/unit/test_see1772_cli_split_pins.py`（`CLI_SPLIT_MAP`）与 L7 |

**接缝登记表与窄复核通道（§SPEC-007 补丁面门）。** 门判定 tests 对 src 模块名字的重绑（七档：private/reexported/defined_public/opaque/unattributed/instance/module_replace；实例成员档拦新增、存量不动、不进清零范围）。`sys.modules` 字面量写入按键形判：键恰为 src 模块路径是整模块替换，单列 module_replace 档（键形 `module_replace|测试文件|src 模块|(module)`；目标已解析到 src 模块，无登记通道、新键即红），单段尾径按其本档（私有尾段归 private，公有尾段按符号种类）；非 src 键与不存在的名字不判。整键删除（`del sys.modules[...]`）与调用写形态（`monkeypatch.setitem(sys.modules, ...)`、`patch.dict(sys.modules|'sys.modules', {...})`、`sys.modules.update({...})`）按同一键形判定；非字面量键落归属未明档（键形 `unattributed|测试文件|(unresolved)|(nonconst)`）。`sys` 的导入别名与 `from sys import modules` 同判；`import_module` 按导入绑定解析（含别名形态），字面量恰为 src 模块时到达绑定，绝对非 src 模块路径视为已解析、非 src（静默），相对或非字面量实参不绑定（后续私有写落归属未明档）。目标到达方式含模块别名、pkg 根点链、`import_module` 字面量、`sys.modules` 字面量与同文件形参特化（含 keyword-only 形参按关键字实参归属）；调用目标解析不到的返回值不作测试自建对象，其私有属性写落归属未明档。基线 `tests/unit/see1831_patch_gate_baseline.json` 只减不增（四向棘轮加总量硬顶），与 E4a/E2 并列且二者判定零改动。例外只有接缝登记表：登记名打在定义模块免判、打在转出口照判。准入三条同时满足——被换实现的是被测代码不拥有的外部依赖或生产承诺的域间/权威入口；所有调用方在调用时经定义模块取它；经 Leader 契约审定（处数只作排序，不作准入理由）。改表等于改架构承诺：同提交改 `tests/unit/lint_rules_see1831_src_side.py` 里的 `_SEAM_REGISTRY` 常量、补正反例、更新本节并知会 Owner。门首提交之后登记的接缝名不得被其他模块按值导入（src 侧小规则；既有按值导入处见 `tests/unit/see1831_src_seam_import_baseline.json` 只减不增）。窄复核通道仅对 opaque/unattributed 两档开放：按（测试文件, 档, 计数上限, reason）登记进 `tests/unit/see1831_narrow_review.json`，计数上涨须再复核；复核准则是核查调用点（含形参特化与构造器追踪），复核后仍不可归属才登记，还原与恢复形态不算新增补丁面；已证明目标是 src 的三档申请一律拒绝。起点清零范围按符号闭包（`tests/unit/see1831_zero_scope_names.json`）动态归集，核对脚本 `tools/lint/see1831_clearance_check.py` 与守恒脚本 `tools/lint/see1831_conservation_check.py` 供补丁面治理的改写各步使用。 不判边界：`__dict__` 字典项写入（如 `<src 模块>.__dict__['名字'] = …`、`vars(m)['名字'] = …`、`m.__dict__.update({...})`）以及 `sa = setattr` 后的别名调用不在补丁重绑门判定面内；这类写法由 Code Review 兜底。

**退役别名与墓碑的保留条件。** 退役别名同时满足四条才保留，最后一条不再成立时同一提交删除名字并摘登记：

1. 别名与真身是同一个对象，绑定后不重绑。
2. 在对应 lint 的登记表里有条目，名字消失即红。
3. 消费方只有既有测试和已登记的调用点；新代码一律走真身的显式接口。
4. 仍有消费者。

墓碑是另一种保留：退役的输入名（环境变量、JSON 键）不静默忽略，而是具名 fail-loud，文案由测试钉住。只要调用方环境里还可能出现旧名就保留；不再识别旧名属于契约变更，须 Owner 批准。子命令与旗标不设墓碑，不存在的名字由 argparse 拒绝（第 1 节）。

| 登记对象 | 真身或行为 | 所在登记表 | 保留原因 |
|---|---|---|---|
| `mutation/runner_support.py` 的 `_LAST_GUT_DIAGNOSTICS`（经 `mutation/runner.py` 再导出） | `gutexec/diagnostics_ledger.py` 的 `mutation` 桶 | `tests/unit/lint_rules_see1773.py` 的 `_GUT_LEDGER_REGISTRY`（E3） | 退役别名：既有测试直接对列表做追加、清空与等值断言 |
| `measurement/shadowio.py` 的 `GUT_DIAGNOSTICS_LEDGER` | 同上，`measurement` 桶 | 同上 | 同上 |
| `gherkin/mutate_runner.py` 的 `_LAST_GUT_DIAGNOSTICS` | 同上，`gherkin` 桶 | 同上 | 同上 |
| 环境变量 `GQT_MEASUREMENT_ACCEPTANCE_DISABLED` | 墓碑：只要被设置就抛 `MeasurementError`（测量入口）或 `MapContractError`（账本读门 `status`/`view`），不按新名判定；文案由 `tests/unit/test_gherkin_boundary_r5_see1624.py` 钉住 | [measure-run.md](contracts/measure-run.md)「measure 默认双臂」条 | 旧名若被静默忽略，「已恢复双臂」会被读成「仍暂停」 |

**仅测试消费的公开符号。** 模块级公开名在 `src/` 内没有读取点（定义与写入不算）、只被 `tests/` 读取时登记进下表；已写进分册或 runbook 的读侧入口不算。登记不改变它的公开性；是否降为私有或改名另行裁决。下表登记盘点 SEE-1768 点名的条目，与本 issue 内逐个核实过的扫描候选（含成员级）；此后新增或发现的同类名字按同一提交登记。

**以后严格执行（Owner 2026-12-21 裁决）**：新增或发现此类名字，须在同一提交里登记进本表，未登记不得合入。这是评审与文档纪律，不是机器门。

| 符号 | 测试拿它做什么 | 消费它的测试 |
|---|---|---|
| `measurement/acc_govern.py` 的 `ACCEPTANCE_FAILURE_CLASSES`、`acceptance_identity`、`classify_acceptance_failure`、`classify_red_quadrant`、`acceptance_evidence_block`、`intolerant_draft` | 只剩测试在调的辅助函数与常量（产品流程已不调用）：验收对等治理的失败分类表、场景身份、失败分类、红象限、证据块、不耐受声明草稿。同模块只有 `parse_gherkin_scenarios` 接进了生产 | `tests/unit/test_see1615_acc_govern.py` |
| `mutation/equivalent.py::disclose_summary` | 只剩测试在调的辅助函数（产品流程已不调用）：等价账本的报告面加法键（`equivalent_registered` / `equivalent_ineffective`） | `tests/unit/test_see1756_project_entries.py` |
| `measurement/increment_rerun.py::diff_artifacts`（经 `increment.py` 再导出） | 只剩测试在调的辅助函数（产品流程已不调用）：两张归属产物的逐边差分 | `tests/unit/test_canonical_increment_see1581.py` |
| `gutexec/engine.py::reset_binary_kind_cache` | 复位或隔离钩子：清空进程内的二进制类型判定缓存 | 多个单测，如 `tests/unit/test_godot_bin_unify_see1525.py` |
| `gutexec/engine.py::reset_warn_state` | 复位或隔离钩子：恢复「只告警一次」的状态 | `tests/unit/test_global_gate.py`、`tests/bdd/test_see1400_global_gate.py` |
| `mutation/hang_registry.py::reset_local` | 复位或隔离钩子：单元测试隔离——清空进程内存兜底表并解除存储根绑定，落盘表不动 | 多个单测，如 `tests/unit/test_see1738_hang_and_samples.py` |
| `mutation/hang_registry.py::rows_for_run` | 只剩测试在调的辅助函数（产品流程已不调用）：读取本运行号的卡住行 | `tests/unit/test_see1738_hang_and_samples.py` |
| `grammar_override.py::reset_materialized_parsers` | 复位或隔离钩子：删除单例上已实体化的解析器字段，下一次解析重建；供漂移与一致性钉使用 | `tests/unit/test_see1769_gd2py_gut_compat.py` |
| `arch/collector.py::collect_paths` | 只剩测试在调的辅助函数（产品流程已不调用）：arch 的目录/文件集收集，返回 (violations, unparseable)；生产已改用 `collect_paths_with_stats` | `tests/unit/test_arch_see1426.py`、`tests/unit/test_complexity_wp1a_see1546.py` |
| `complexity/collector.py::collect_paths` | 只剩测试在调的辅助函数（产品流程已不调用）：复杂度的目录/文件集收集；生产已改用 `collect_paths_with_stats` | 同左两个测试文件 |
| `complexity/gd_ast_oracle.py::iter_function_defs` | 只剩测试在调的辅助函数（产品流程已不调用）：原始 AST 的 func_def 枚举 | `tests/unit/test_complexity_wp1a_see1546.py` |
| `complexity/gd_ast_oracle.py::parity_report` | 只剩测试在调的辅助函数（产品流程已不调用）：原始 AST 与 radon 的 CC parity 报告 | `tests/bdd/test_see1546_wp1a.py`、`tests/unit/test_complexity_wp1a_see1546.py` 等 5 个 |
| `coverage/evidence.py::sink_name_for` | 只剩测试在调的辅助函数（产品流程已不调用）：由 run_uuid 推导 sink 文件名 | `tests/unit/test_evidence_see1546.py` |
| `measurement/gherkin_perf.py::merge_round_into_report` | 只剩测试在调的辅助函数（产品流程已不调用）：分批前台模式下把单轮记录合并进既有报告 | `tests/integration/run_see1619_gherkin_perf.py`、`tests/unit/test_see1619_gherkin_perf.py` |
| `measurement/orchestrator.py::resolve_arm_timeout` | 只剩测试在调的辅助函数（产品流程已不调用）：分片 GUT 超时来源的解析（显式 env 优先） | `tests/unit/test_see1615_timeout_adapt.py` |
| `mutation/channel_router.py::route_project_census` | 只剩测试在调的辅助函数（产品流程已不调用）：全量静态路由 census，纯源码读取、零引擎成本 | `tests/integration/run_see1589_e2e.py`、`tests/unit/test_see1550_channel_router.py` 等 4 个 |
| `coverlink.py（顶层共享基座）::load_projected_coverage` | 只剩测试在调的辅助函数（产品流程已不调用）：读回投影条目的 covered 行集 | `tests/unit/test_coverage_prefilter_reuse_see1420.py` 等 5 个 |
| `mutation/killbail.py::order_scripts_by_history` | 只剩测试在调的辅助函数（产品流程已不调用）：按历史击杀数降序排测试脚本，同分保持原序 | `tests/unit/test_see1615_perf_order.py` |
| `mutation/reporting_plan.py::validate_plan`（经 `reporting.py` 再导出） | 只剩测试在调的辅助函数（产品流程已不调用）：计划静态完整性 lint，运行路径不调用 | `tests/unit/test_see1615_plan_phase2.py` |
| `mutation/scopemanifest.py::scopes_map` | 只剩测试在调的辅助函数（产品流程已不调用）：全部 scope 的 hash 表，id 标定与诊断用 | `tests/unit/test_scope_manifest_see1420.py` |
| `mutation/testscan.py::scan_test_refs` | 只剩测试在调的辅助函数（产品流程已不调用）：引用目标文件的测试文件清单（退役诊断面，有意保留） | `tests/unit/test_see1594_semantic_retirement.py`、`tests/unit/test_testscan.py` |
| `attrmap/map_contract.py::prepare_map_for_baseline` | 只剩测试在调的辅助函数（产品流程已不调用）：map 源判定基线的 prepare 薄适配器，阶梯本体在 `map_contract.refresh` | `tests/integration/check_see1654_structure.py`、`tests/unit/test_c2r1_prepare_renewal_see1631.py` 等 5 个 |
| `risk/identity.py::collect_function_identities` | 只剩测试在调的辅助函数（产品流程已不调用）：从 registry 取 func_def 身份 | `tests/bdd/test_see1546_shadow.py`、`tests/unit/test_risk_crap_contract.py`、`tests/unit/test_risk_identity_shadow.py` |
| `risk/identity.py::t_census` | 只剩测试在调的辅助函数（产品流程已不调用）：身份集的行号并集 | 同左三个测试文件 |
| `risk/identity.py::build_probe_manifest` | 只剩测试在调的辅助函数（产品流程已不调用）：probe-manifest/2 的 M2 形态适配 | `tests/unit/test_risk_hardener_see1546.py`、`tests/bdd/test_see1546_shadow.py` |
| `risk/shadow.py::default_measure` | 只剩测试在调的辅助函数（产品流程已不调用）：测试专用测量适配器，生产路径为地图闭包 `map_scan_measure` | `tests/unit/test_risk_crap_contract.py`、`tests/unit/test_risk_hardener_see1546.py` 等 5 个 |
| `mutation/eta.py::ETA_ACTUAL_KEYS`、`ETA_ACTUAL_OPTIONAL_KEYS` | 键集常量：`eta_actual` 的键集与可选键清单，测试与实现共用同一份 | `tests/unit/test_see1770_eta_actual_schema.py` |
| `mutation/beacon.py::BEACON_RUN_ERROR_RC` | 键集或取值常量：beacon 宿主的 run_error 退出码 4 | `tests/unit/test_see1550_beacon.py` |
| `mutation/resume2.py::RESUME_V1_DIRNAME` | 键集或取值常量：退役 v1 续跑目录名 | `tests/unit/test_resume_v2_see1420.py` |
| `risk/contract.py::SCORE_STATUS_VALUES` | 键集常量：风险得分的合法状态取值集 | `tests/unit/test_risk_crap_contract.py`、`tests/unit/test_risk_identity_shadow.py` |
| `risk/shadow.py::PERFORMANCE_FIELDS` | 键集常量：性能块的字段名清单 | `tests/unit/test_risk_identity_shadow.py` |
| `gutexec/engine.py::GlobalGodotGate.held_slot` | 只剩测试在调的成员面（产品流程已不调用）：并发闸当前持有槽位的只读属性 | `tests/unit/test_global_gate.py` |
| `gherkin/compile.py::CompiledSuite.generated_gd` | 只剩测试在调的成员面：编译产物文本字段，src 只在构造时写入，读取只在测试 | `tests/unit/test_gherkin_see1426.py`、`tests/unit/test_gherkin_v2_stage2.py` 等 5 个 |
| `attrmap/ledger_store.py::file_identities_map`、`save_decl_deps` | `heads.file_identities` 映射副本读取与声明文件写盘：产品写回链读声明走 `load_decl_deps`，这两个公开函数在 `src/` 内无调用方，仅测试直调 | `tests/unit/test_see1794_ledger_store.py`（`save_decl_deps` 另见 `test_see1794_ledger_coverage_source.py`、`test_see1794_ledger_read_api.py`） |
| `attrmap/ledger_key.py` 的 `is_record_fresh`、`fresh_records`、`expired_records`、`expired_records_by_file` | 单记录新鲜判断与按新鲜/过期/文件过滤当前记录的便捷接口（组合读门走 `collect_ledger_record_mismatches`，这四个便捷入口在 `src/` 内无调用方） | `tests/unit/test_see1794_ledger_key.py` |
| `attrmap/ledger_key.py::remove_rel_data_from_records` | 从当前记录 `lines`/`input_files` 剔除指定文件键并按保留摘要重算 key 写回（供第 4 块删文件清理调用的公开原语，本期产品链未调用） | `tests/unit/test_see1794_ledger_key.py`、`tests/unit/test_see1813_harden_round.py` |

零读取预留原语（同属非契约承诺面）：`ledger_key.records_covering_file`、`ledger_projection.project_tables` 与 `exec_slot.write_slot_files` 在 `src/` 与 `tests/` 均无读取点，为预留公开原语，去留另行裁决。同一口径下另有四个无读取点的公开名：`attrmap/ledger_store.py::LEDGER_FALLBACK_REASON`（全量回退取消后不再有读取方）与 `gutexec/test_mark.py` 的 `MARK_META_SLOT` / `MARK_META_REGISTRY` / `MARK_META_PHASE`（三键名的说明性常量，钩子模板按字面量使用）。另：`gdself.query_targets` 已接入 `src/`（`ledger_key.py` 超集 BFS 调用），按「`src/` 无读取点」口径移出上表。
