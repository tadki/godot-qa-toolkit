# 模块依赖图与红线（架构现状）

> **源码边界**：`src/godot_qa_toolkit/`（全部顶层包与顶层模块）
> **关联契约**：[契约入口](../contract.md)；未接线模块的消费方语义与测试 seam 登记见其中第 3 节
> **关联决策**：[ADR-0008](../adr/0008-unified-gutexec-execution-layer-and-gut-run.md)（统一执行层）、[ADR-0009](../adr/0009-command-surface-converges-to-top-level-entries.md)（命令面收敛）、[ADR-0010](../adr/0010-attribution-map-unique-per-project.md)（归属地图项目唯一）、[ADR-0026](../adr/0026-d003-runtime-grammar-override.md)（运行时语法覆盖层）、[ADR-0036](../adr/0036-env-readonly-and-godot-bin-override-via-session-slot.md)（环境变量只读与会话槽）；落点见[文档索引](../README.md)
> **核对基准**：2027-01-02，源码 `67a6afdd`。本文只写此刻为真的依赖关系，取舍与沿革见关联决策。

## 1. 职责边界

- **负责**：给出实测得到的依赖矩阵、入口层 12 个模块的划分与一句话契约、当前成立且可守卫的依赖红线、共享叶模块清单、延迟导入登记与未接线模块登记。
- **不负责**：分层为什么是这样（归关联决策）；制品读写权（归 [artifacts-and-cache.md](artifacts-and-cache.md)）；入口到源码包的映射（归 [overview.md](overview.md)）。

## 2. 结构与数据流

```mermaid
flowchart TB
CLI["cli.py"] --> DOCTOR["doctor.py"]; CLI --> GUTRUN["gutrun.py"]; CLI --> ENVELOPE["cli_envelope.py"]
CLI --> PREFLIGHT["cli_preflight.py"]; CLI --> H7["7 个命令 handler：cli_gherkin · cli_mutation ·<br/>cli_measure_static · cli_measure_run ·<br/>cli_measure_coverage · cli_measure_map · cli_measure_risk"]; CLI --> TARGETS["cli_mutation_targets.py"]
CLI --> MRUN["cli_mutation_run.py"]; H7 --> ENVELOPE; H7 --> PREFLIGHT
TARGETS --> ENVELOPE; PREFLIGHT --> ENVELOPE; PREFLIGHT --> GUTEXEC["gutexec/"]
TARGETS --> MUTATION["mutation/"]; H7 -.-> GHERKIN["gherkin/"]; H7 -.-> MUTATION
H7 -.-> MEASUREMENT["measurement/"]; H7 -.-> ATTRMAP["attrmap/"]; H7 -.-> COVERAGE["coverage/"]
H7 -.-> RISK["risk/"]; H7 -.-> STATIC["complexity/ · registry/ · arch/"]; H7 -.-> GUTEXEC
H7 -.-> PROOT["projectroot.py"]; TARGETS -.-> MEASUREMENT; MRUN -.-> MUTATION
MRUN -.-> TIMING["timing.py"]; H7 -.-> SWITCHES["run_switches.py"]; MUTATION -.-> SWITCHES
MEASUREMENT -.-> SWITCHES; GUTRUN --> GUTEXEC; GUTRUN -.-> ENVELOPE
GUTRUN -.-> PREFLIGHT; GUTRUN -.-> MEASUREMENT; GHERKIN --> GUTEXEC
MUTATION --> GUTEXEC; MEASUREMENT --> GUTEXEC; COVERAGE --> GUTEXEC
ATTRMAP -.-> GUTEXEC; MEASUREMENT --> GHERKIN; MEASUREMENT --> COVERAGE
COVERAGE --> MUTATION; MUTATION --> ATTRMAP; MUTATION -.-> MEASUREMENT
ATTRMAP -.-> MEASUREMENT; COVERAGE -.-> ATTRMAP; MUTATION --> COVERLINK["coverlink.py"]
ATTRMAP -.-> COVERLINK; COVERAGE -.-> COVERLINK; RISK -.-> COVERLINK
ATTRMAP --> MAPFACTS["map_facts.py"]; MEASUREMENT --> MAPFACTS; COVERLINK --> MAPFACTS
ATTRMAP -.-> TOOLCHAIN["toolchain_face.py"]; MEASUREMENT -.-> TOOLCHAIN; COVERLINK -.-> TOOLCHAIN
TOOLCHAIN -.-> MEASUREMENT; MUTATION --> TIMING; RISK --> STATIC
COVERAGE --> STATIC; MUTATION --> STATIC; COMPLEXITY["complexity/"] --> REGISTRY["registry/"]
ARCH["arch/"] --> COMPLEXITY; GUTEXEC --> DIGEST["digest.py"]; MUTATION --> LEAF["其余中立叶模块"]
MEASUREMENT --> LEAF; COVERAGE --> LEAF; PROOT -.-> GUTEXEC
TIMING -.-> GUTEXEC; FSPROBE["fsprobe.py（未接线）"] -.-> GUTEXEC; MUTATION --> GDSELF; GDSELF["gdself.py"] -.-> GUTEXEC; GDSELF -.-> MEASUREMENT; ATTRMAP -.-> GDSELF
RUNPLAN["runplan/（U1 未接线）"] --> GUTEXEC
```

读图：实线为模块级 import，虚线为仅函数内延迟 import；分组节点（H7、STATIC、LEAF）内部逐模块归属以 §2.1 矩阵为准。`run_switches.py` 为跨单元边全部延迟的中立叶（§3.1、§4.1）；`map_facts`/`toolchain_face`/`coverlink` 不属于 §3.1 中立叶；`projectroot.py`/`timing.py`/`fsprobe.py` 为准叶，其中 `fsprobe.py` 零 importer（§3.3）；`gutexec/diagnostics_ledger.py` 的读写边并入 `gutexec/`。包内子模块不进本图；业务包内按职责拆出的模块登记在 [overview.md](overview.md) 第 2.3 节。

### 2.1 依赖矩阵

单元为顶层包或顶层模块；M、D 只记**跨单元**目标（包内子模块与包 `__init__.py` 属性导入如 `COMMAND_STARTED_MONOTONIC`/`__version__` 回退不单列）。M = 模块级（含函数内重复导入与类体 import），D = 仅函数内延迟。解析与 D4/`graph_scan` 同源（`_from_targets`/`_import_names_targets`）。

| 单元 | M：依赖 | D：依赖 | 出处（M 的发起文件与职责） |
|---|---|---|---|
| `cli.py` | `cli_envelope`、`cli_gherkin`、`cli_measure_coverage`、`cli_measure_map`、`cli_measure_risk`、`cli_measure_run`、`cli_measure_static`、`cli_mutation`、`cli_mutation_run`、`cli_mutation_targets`、`cli_preflight`、`doctor`、`grammar_override`、`gutrun` | `gdtoolkit_compat` | `cli.py` 顶部 import 与再导出块 |
| `cli_envelope.py` | 无 | 无 | 只依赖标准库 |
| `cli_preflight.py` | `cli_envelope`、`gutexec` | `projectroot` | 顶部 M 与 `projectroot` 延迟（`cli_preflight.py`） |
| `cli_gherkin.py` | `cli_envelope`、`cli_preflight` | `gherkin`、`gutexec` | 顶部共享底座；命令分支延迟 |
| `cli_mutation_targets.py` | `cli_envelope`、`mutation` | `measurement` | 顶部 `target_derivation`；`_scope_universe_or_fail` 内延迟 `classify` |
| `cli_mutation.py` | `cli_envelope`、`cli_mutation_run`、`cli_mutation_targets`、`cli_preflight` | `attrmap`、`gutexec`、`map_errors`、`measurement`、`mutation`、`run_switches`、`source_io` | 顶部四入口模块；业务域函数内导入 |
| `cli_mutation_run.py` | 无 | `mutation`、`timing` | 分派函数内导入 |
| `cli_measure_static.py` | `cli_envelope`、`cli_preflight` | `arch`、`complexity`、`measurement`、`projectroot`、`registry` | 顶部共享底座；只读命令函数内导入 |
| `cli_measure_run.py` | `cli_envelope`、`cli_preflight` | `measurement`、`source_io` | 顶部共享底座；`measurement` 函数内导入 |
| `cli_measure_coverage.py` | `cli_envelope`、`cli_preflight` | `attrmap`、`coverage`、`gutexec` | 函数内注入 `attrmap.map_contract.refresh` 作 `prepare_fn` |
| `cli_measure_map.py` | `cli_envelope`、`cli_preflight` | `attrmap`、`gutexec`、`map_errors` | 顶部共享底座；`attrmap` 函数内导入 |
| `cli_measure_risk.py` | `cli_envelope`、`cli_preflight`、`source_io` | `attrmap`、`map_errors`、`measurement`、`mutation`、`risk` | 顶部 `source_io` 与共享底座；余者函数内导入 |
| `gutrun.py` | `gutexec` | `cli_envelope`、`cli_preflight`、`measurement` | `gutexec` 模块级为主，余者函数内导入 |
| `doctor.py` | 无 | 无 | — |
| `gherkin/` | `digest`、`gutexec` | `fileops` | `suite`/`addon`/`run`/`mutate_runner`/`compile`（孤儿清理算法单出处 `compile_clean`，§SPEC-031）等发起 |
| `mutation/` | `attrmap`、`coverlink`、`gd_ast_utils`、`gdscan`、`gdself`、`grammar_override`、`gutexec`、`registry`、`source_io`、`stagetiming`、`timing` | `map_errors`、`measurement`、`run_switches`、`test_identity`、`toolchain_face` | `truth_select`/`prefilter` 等发起；对 `measurement.orchestrator` import 为 0 |
| `measurement/` | `coverage`、`digest`、`fileops`、`gherkin`、`grammar_override`、`gutexec`、`map_decision`、`map_facts`、`runplan` | `gdtoolkit_compat`、`map_errors`、`map_plan`、`registry`、`risk`、`run_switches`、`source_io`、`stagetiming`、`toolchain_face` | `increment` 等 M 取 `map_decision`；对 `mutation`/`attrmap` import 为 0（账本闭环腿 `ledger_gut_leg`/`ledger_gherkin_leg` 薄适配 `runplan`） |
| `attrmap/`（归属地图共享域） | `digest`、`map_errors`、`map_facts`、`map_plan` | `coverlink`、`gdself`、`gutexec`、`map_decision`、`measurement`、`projectroot`、`run_switches`、`source_io`、`test_identity`、`toolchain_face` | 包内边见表下；跨域 D 取 `measurement`、`gdself` 等；`ledger_identity_refresh` 为身份随事实更新单出处（§SPEC-064） |
| `map_decision.py` | `gutexec`、`map_facts`、`measurement` | `gdself`、`gherkin`、`map_plan` | 顶部取 `gutexec.face`/`map_facts`/`classify`，余者延迟（见 §3.4） |
| `coverlink.py` | `digest`、`map_facts`、`timing` | `toolchain_face` | 顶层中立投影与缓存基座；零业务域出边 |
| `map_facts.py` | `digest` | 无 | 地图纯事实单源（职责见 §3.4） |
| `toolchain_face.py` | 无 | `measurement` | 无缓存 recipe hash 纯实现（见 §3.4） |
| `gdself.py` | `gdscan` | `gutexec`、`measurement` | [gdself.md](gdself.md) |
| `map_plan.py` | 无 | 无 | `RefreshPlan`/`decide` 纯决策表 |
| `coverage/` | `digest`、`gd_ast_utils`、`gutexec`、`registry`、`timing` | `attrmap`、`map_errors`、`source_io` | 包内 `model`/`probe` 同域共享；续新只调 `prepare_fn`（见 §3.4）；B07a 起覆盖行事实经 `attrmap.ledger_entry`（B07b 起 `mutation` 静态出边随 `mapping.py` 选面切账本移除——惰性 importlib 形态不计静态边） |
| `risk/` | `complexity`、`digest`、`gdtoolkit_compat`、`registry` | `coverage`、`grammar_override`、`source_io`、`attrmap` | `identity`/`map_measure`/`shadow` 发起；B07a 起 `map_measure` 行事实经 `attrmap.ledger_entry` 批量接口（`coverlink` 出边随切源移除） |
| `complexity/` | `grammar_override`、`registry` | `scanwalk`、`source_io` | `parity.py` 等发起 |
| `registry/` | `complexity`、`digest`、`gd_ast_utils`、`grammar_override` | 无 | `functions.py` 等发起 |
| `arch/` | `complexity` | `scanwalk` | `collector.py` 发起 |
| `gutexec/` | `digest` | 无 | `_prewarm.py` |
| `gutexec/diagnostics_ledger.py` | 无 | 无 | 包内子模块，跨域累积面持有者；只依赖标准库，读写方见 [gutexec.md](gutexec.md) §5.1 |
| `runplan/` | `gutexec` | 无 | U1 统一跑法决策、预算与观测内核（未接线，§3.3）；M 仅引 `gutexec` 与标准库 |
| `__init__.py`（包 init） | `grammar_override` | 无 | 顶部 `from . import grammar_override as _grammar_override` 后 `.install()`（gdtoolkit 缺席跳过）；`attrmap/__init__.py` 另有 `try: import grammar_override` 裸名兜底（不计边） |
| `grammar_override.py` | 无 | 无 | — |
| `gdtoolkit_compat.py` | 无 | 无 | 只依赖标准库与第三方 |
| `projectroot.py` | 无 | `gutexec` | `gutexec`/`engine` 延迟（导入缓存判据） |
| `timing.py` | 无 | `gutexec` | `gutexec.engine` 延迟（二进制类型探测） |
| `run_switches.py` | 无 | 无 | 只依赖标准库；持有旗标开关的会话槽（第 4.1 节） |
| `fsprobe.py` | 无 | `gutexec` | `gutexec.engine` 延迟（未接线） |

`attrmap/` 包内边（`源:目标`；M=模块级，D=仅延迟）：

- M（37 对）：`ledger_csv:ledger_store;ledger_cycle:ledger_key,ledger_select,ledger_store,ledger_writeback;ledger_facts:ledger_store;ledger_gate:ledger_key,ledger_store;ledger_ingest:ledger_evidence,ledger_key,ledger_store;ledger_key:ledger_store;ledger_perturb:ledger_replay;ledger_projection:ledger_store;ledger_query:ledger_key,ledger_store;ledger_replay:ledger_store;ledger_scope:ledger_key,ledger_store;ledger_select:ledger_csv,ledger_key,ledger_store;ledger_writeback:ledger_csv,ledger_identity_refresh,ledger_key,ledger_store;map_build:map_source;map_contract:ledger_query,map_read,map_status,map_view;map_disclosure:map_contract;map_read:map_view;map_status:map_view;verdict_source:map_fresh,map_source,map_view`
- D（57 对）：`face_events:map_source;ledger_cache:ledger_store;ledger_cycle:ledger_gate,ledger_renew,map_contract,measured_plan;ledger_entry:ledger_cycle,ledger_facts,ledger_gate,ledger_query,ledger_select;ledger_facts:ledger_gate,ledger_key,ledger_query;ledger_gate:ledger_cycle,ledger_scope;ledger_key:ledger_csv;ledger_perturb:ledger_entry;ledger_projection:ledger_evidence,ledger_gate,map_source,map_view;ledger_query:ledger_gate,ledger_select;ledger_renew:ledger_evidence,ledger_gate,ledger_ingest,ledger_projection,ledger_scope,ledger_store,map_generate,map_read,map_source,map_view,verdict_source;ledger_replay:ledger_cache,ledger_entry,ledger_select;ledger_select:ledger_cache;ledger_store:ledger_key;map_build:map_generate,map_status;map_contract:face_events,ledger_entry,ledger_facts,ledger_store,map_disclosure,map_source;map_disclosure:ledger_entry,map_source;map_read:ledger_entry,ledger_store;map_status:ledger_entry,ledger_store;map_view:ledger_entry;verdict_source:ledger_entry,map_build`

M、D 皆空的 4 个顶层模块：`ledger_evidence.py`、`map_fresh.py`、`map_generate.py`、`map_source.py`。单元级 M 互指不等于文件级成环：`complexity`/`registry` 与 `map_decision`/`measurement` 互指在不同文件，文件级图无环、跨域 SCC=0。`arch` 仅 M→`complexity`（`convert_errors`）。

### 2.2 入口层模块划分（12 个）

入口层 = `cli.py` + 11 个 `cli_*` 模块；`gutrun.py` 属入口层但不在家族内。每个模块按职责划分并有一句可检查契约（会拉 Godot 的不叫 static，串并都管的叫 run 不叫 serial）。

| 模块 | 一句话契约 | 边界要点 |
|---|---|---|
| `cli.py` | 一级入口注册与分发：`build_parser`、`main`、`_add_godot_bin_arg`、`_drift_tool_name` | 只定义这 4 个名，其余同名再导出同一对象（L7） |
| `cli_envelope.py` | 家族唯一 stdout JSON 写出口与规范失败信封；兼 JSON 输入装载与报告落盘、未命中排除提示 | 顶层名字 8 个被 L8 钉死：`_emit`、`emit_error`、`_error_envelope`、`_usage_exit`、`_emit_godot_unavailable`、`read_json_document`、`write_json_report`、`print_unmatched_exclusions` |
| `cli_preflight.py` | 四道运行环境门：godot-bin 覆盖、启动校验、项目根解析、导入引导 | 顶层名字 4 个被 L8 钉死：`_godot_bin_ready`、`_apply_godot_bin_or_contract`、`_resolve_project_root_or_contract`、`_bootstrap_import_or_contract` |
| `cli_gherkin.py` | `gherkin` 的 compile/run/mutate 三分支入口 | `_gherkin_import_cache_gate` 住本模块，不上收共享底座 |
| `cli_mutation_targets.py` | mutation 目标推导壳：`<file>#<lines>` 卡尺解析、positionals 归一、零目标 dry-run plan、target hint | git 派生委托 `mutation.target_derivation`；`measurement.classify` 延迟 provider 取用 |
| `cli_mutation.py` | `mutation` 命令流：P1 准备门、plan 门、入口门控、mapping face、失败信封与披露、`cmd_mutation` | 推导经 `cli_mutation_targets`、执行经 `cli_mutation_run`，门梯文案不重复 |
| `cli_mutation_run.py` | `mutation` 的路由判定与实参组装、旗标归一 | 无包内模块级 import；函数内导入 `mutation` 与 `timing` |
| `cli_measure_static.py` | 五条不拉 Godot 只读命令：`arch`、`complexity`、`parity`、`registry-diff`、`scope` | 禁入 `gutexec`/`coverage`/`mutation`，白名单由 L5 钉住 |
| `cli_measure_run.py` | 测量配方族：`suite` 生成配方（含 `godot --version` 探测），`run`/`diagnose` 消费配方 | `_gd_targets_under_roots` 归此；run/diagnose 门序各自保留 |
| `cli_measure_coverage.py` | `measure coverage` 单命令 | 门梯先 godot-bin、就绪才导入引导；`_lark_unexpected_input` 归此 |
| `cli_measure_map.py` | `measure map-update` 单命令 | 契约 `refresh` 的薄适配，不带路径参数 |
| `cli_measure_risk.py` | `measure risk` 单命令 | 目标路径与全集预检、性能输入装载、地图预热、报告持久化与错误门 |

分组规则：输入契约相同的命令同模块、门梯独有的单独成模块；专用助手不上收；共享底座仅 `cli_envelope`/`cli_preflight`（加顶层名先改 L8 钉点）；对外契约（旗标、JSON 键、退出码、门序文案）优先于去重；入口层只调领域公开入口、不复制判定（增删入口模块须同 commit 更新本表、流程图与矩阵）。

## 3. 依赖与红线

红线只列当前代码里成立的条目。守卫它的测试写测试文件；没有测试的标「未守卫」。

| 红线 | 允许依赖 | 严禁依赖 | 依据 |
|---|---|---|---|
| Godot 进程只由 `gutexec/engine.py` 创建 | 标准库 | 任何其它文件里的进程创建 | `lint_rules_see1658_s8.py`（S8，豁免为空）+ `test_atomization_lint_s8_see1704.py`（均在 `tests/unit/`） |
| `gutexec` 不 import 业务包 | 标准库、包内子模块互引与 `digest` | `mutation`、`measurement`、`gherkin`、`coverage`、`risk`、`registry`、`complexity`、`arch` 与入口层 | `lint_rules_see1771.py`（D1）+ `test_atomization_lint_see1771.py`（`test_d1_real_tree_gutexec_boundary`，模块级与延迟同查） |
| 中立叶模块零内部依赖 | 标准库与第三方 | 包内任何其它模块 | `lint_rules_see1771.py`（D2，§3.1 九叶）+ `test_atomization_lint_see1771.py`（`test_d2_real_tree_neutral_leaves`） |
| 入口层只做参数解析与信封组装，业务判定归业务域 | 业务域公开入口、两个共享底座 | 入口层定义业务判定、复制领域逻辑 | L4–L10 约束可枚举形态（见 [testing-lint.md](../engineering/testing-lint.md)），语义残余见第 5 节 |
| 业务域不得导入入口层 | 业务域公开名、共享叶、标准库 | `cli` 与 `cli_*` 家族（模块级与函数内延迟导入都禁） | `lint_rules_see1772.py`（L10，八域 `mutation`/`measurement`/`gherkin`/`coverage`/`risk`/`registry`/`complexity`/`arch`，不含 `attrmap`）+ `test_atomization_lint_see1772.py` |

L1–L10、D1–D5、E1–E4、S1–S8 判定与守卫测试统一见 [testing-lint.md](../engineering/testing-lint.md)（唯一事实来源）；seam 与退役别名见[契约入口](../contract.md)第 3 节。豁免与基线随代码同提交改；函数长度不 lint。

图工具现扫与重放（命令与实测尺寸见 [testing-lint.md](../engineering/testing-lint.md) D4）。

### 3.1 共享叶模块清单

| 模块 | 提供什么 | 被谁 import（跨单元实测；「仅延迟」指只在函数内导入） |
|---|---|---|
| `digest.py` | 规范化 JSON、文本与文件的 sha256 摘要 | 模块级：`gutexec`、`gherkin`、`measurement`、`coverage`、`registry`、`risk`、`attrmap`、`coverlink`、`map_facts` |
| `gd_ast_utils.py` | 子树内最后一个叶子 token 的行号 | 模块级：`mutation`、`coverage`、`registry` |
| `scanwalk.py` | 静态扫描命令共用的目录枚举与剪枝 | 仅延迟：`complexity`、`arch` |
| `source_io.py` | 源码路径锚定与读文件，读失败按文件隔离 | 模块级：`mutation`、`cli_measure_risk`；仅延迟：`complexity`、`coverage`、`risk`、`measurement`、`cli_measure_run`、`cli_mutation`、`attrmap` |
| `fileops.py` | 临时目录的统一删除阶梯 | 模块级：`measurement`；仅延迟：`gherkin` |
| `grammar_override.py` | 运行时语法覆盖层，锚点漂移抛 `GrammarDriftError`（[ADR-0026](../adr/0026-d003-runtime-grammar-override.md)） | 模块级：`__init__.py`（包 init）、`cli.py`、`complexity`、`mutation`、`measurement`、`registry`；仅延迟：`risk`。自身模块级零包内依赖；补丁文件见 [artifacts-and-cache.md](artifacts-and-cache.md) |
| `gdtoolkit_compat.py` | gdtoolkit 语法缓存目录的并发预热（`ensure_parser_cache_dir`） | 模块级：`risk`；仅延迟：`measurement`、`cli.py`（模块级零包内依赖，`gdtoolkit` 只在函数内导入） |
| `run_switches.py` | mutation 旗标开关的进程内会话槽：`RunSwitches` 与注入、装载、取值接口（第 4.1 节） | 仅延迟：`cli_mutation.py`、`mutation`、`measurement`、`attrmap`（`map_build.py` 延迟取 `session_intolerant_tests`） |
| `stagetiming.py` | 通用阶段计时、stage 键与归因 | 模块级：`mutation`；仅延迟：`measurement` |

### 3.2 延迟导入与延迟依赖登记

逐单元 D 目标全集以 §2.1 D 列为准（不在此重复列表）；本节只登记特殊延迟机制与顺序约束：

| 延迟方 | 延迟机制 / 约束 | 作用 |
|---|---|---|
| 入口层（`cli.py` + `cli_*`） | 业务域全部函数内导入（例外仅 `cli_mutation_targets`→`mutation`） | 无 gdtoolkit 的最小环境也能启动 CLI；`cli_envelope`/`cli_preflight` 为共享底座 |
| `__init__.py`（包 init） | 模块级装 `grammar_override`（`install()` 内部容错 gdtoolkit 缺席，不抛 `ImportError`） | 任何 gqt 模块导入前先装语法覆盖层，最小 CLI 环境可用 |
| `complexity`/`risk` 兜底分支 | 函数内取 `GrammarDriftError`（`complexity` 顶部另已导入） | 放在兜底 `except` 前具名上抛 |
| `measurement` → `mutation` / `attrmap` | 两向 import 均为 0；只经 `map_facts`/`map_plan`/`map_errors`/`map_decision` 等顶层模块 | 跨域边由 D3/D3-M1 封口（D3-M1 范围见 §3.4），跨域 SCC=0 由 D4 钉住 |
| `coverage` → 地图维护 | `coverage` 不 import `map_contract`；`prepare_fn` 由 `cli_measure_coverage` 注入 | 目标预检与 `vacuous` 短路先于 `_mapping_ensure`，再调 `prepare_fn` |

### 3.3 未接线模块登记表

下面的模块在 `src/` 内没有任何 importer。消费方不得预期它们的输出出现在任一子命令的 `summary` 里，语义以[契约入口](../contract.md)的「deferred 与测试 seam 登记」为准。

| 模块 | 当前状态 | 接线触发条件 | 依据 |
|---|---|---|---|
| `fsprobe.py` | 未接线；文件系统探测，生产命令不调用 | mutation 报告链采用启动税投影时在 CLI 层接线 | AST 扫描零 importer |
| `mutation/gdself_stats.py` | 未接线；一次性只读统计脚本（`python -m` 主动执行） | 无日常接线义务，需周期量化时重估 | AST 扫描零 importer |
| `runplan/` | 未接线；U1 跑法决策与冷批调度内核（`plan_run`/`execute_run`），`src/` 内零 importer | B06d(U2) 起账本闭环接入，后续 U3/U4 接 GUT/Gherkin/mutation 入口 | AST 扫描零 src importer；契约见 [gut-and-doctor.md](../contracts/gut-and-doctor.md) §4 |

### 3.4 功能归属、公开核心接口与跨域边界（SEE-1771，Owner 2026-12-21 边界规则）

**边界规则**（Owner 2026-12-21 裁决）：跨域调用只调目标功能核心的公开接口/输出，不伸入内部子模块或私有名；多域共用的子模块中立化为共用基座。

- **功能归属与 `attrmap` 分层**：`mutation` 管变异，`measurement` 管双臂测量，`attrmap/` 为地图共享域（§2.1）。公开核心接口 = `map_contract`（`status`/`view`/`refresh` 与读查询）及 `map_source` 查询面（[ADR-0010](../adr/0010-attribution-map-unique-per-project.md)）。只读层：`map_read`、`map_status`、`map_view`（`MapView`）、`map_fresh`（`assert_map_fresh`）、`map_source`（装载/锁与 `read_map_doc_soft`）；维护侧：`map_contract`（`refresh` 与门面再导出）、`map_build`（`ensure_map`）、`map_generate`（`measure_map_doc`）、`verdict_source`（`baseline_source` 基线与续新）、`map_disclosure`、`face_events`。账本模块（[ADR-0029](../adr/0029-ledger-key-immutable-objects-and-transition-gates.md)）：`ledger_store`（存储）、`ledger_key`（key/超集/失配）、`ledger_ingest`（写回）、`ledger_projection`（投影/导出）、`ledger_query`（`line_to_features`/`select_tests`/`file_probe_coverage(_batch)`/`select_face_covered_lines`/`target_selection_facts` 单源——B08-1 `target_selection_facts` 自 `ledger_facts.py`）、`ledger_select`（选测单源 §SPEC-077）、`ledger_cycle`（续新闭环）、`ledger_entry`（D18 对外门面 19 函数）、`ledger_writeback`（增量写回）、`ledger_csv`（CSV 读表记录）、`ledger_replay`（回放）；`map_read` 薄委托、`map_contract` 再导出，`MapView` 加 `line_to_features`；`exec_slot.py` 见 [gutexec.md](gutexec.md)。
- **顶层共享基座与单源**：`map_decision.py`（`classify_changes`/`compute_invalidation`/`baseline_gherkin_feature_keys`/`fid_file_of`/`script_name_of` 与 `DEFAULT_RERUN_FULL_FACE_RATIO`/`DEFAULT_GHERKIN_RERUN_FULL_FACE_RATIO` 两个 0.05 常量；不 import `attrmap` 或 `measurement` 执行模块）；`map_facts.py`（`ATTRIBUTION_SCHEMA`/`FEATURES_REL_PREFIX`/`LEDGER_IDENTITY_REL`/`current_tests_face`/`feature_disk_key`/`features_disk_sha256`/`gherkin_feature_of`/`arms_valid`/`in_selection_face`/`empty_selection_face_message`，只依赖 `digest`）；`map_plan.py`（`RefreshPlan`/`decide` 纯决策表，外部不拿它直接驱动续新）；`map_errors.py`（`MapContractError`/`MapLockWaitTimeoutError`/`BaselineSourceError`）；`toolchain_face.py`（无缓存 `fresh_recipe_hash`/`current_report_recipe_hash`/`current_report_recipe_hash_cached` 纯实现，缓存唯一在 `map_source` lru 包装）；`coverlink.py`（中立投影/缓存，零业务域出边）；`gdscan`/`gdself`/`test_identity`/`stagetiming`/`gutexec/version_probe`。mutation 预筛 `apply_coverage_prefilter`/`resolve_coverage_for_prefilter`/`prefilter_resolve_map` 在 `mutation/prefilter.py`（B08-1 起行事实与选面推导经 `ledger_entry.target_selection_facts`/`file_probe_coverage` 账本接口惰性读取，`select_face_covered_lines` 单源；零旧图读取）；fn/行/文件级选面组装单源在 `mutation/truth_select.py::resolve_function_selection`（B08-1 窄修收敛），`planning_lines.py`/`planner.py` 循环外装载 `target_selection_facts` 事实包、循环内逐 fid 调单源。
- **measurement / coverage 基座与跨层单源**：`measurement/toolchain.py::inject_toolchain` 与 `measurement/baseline.py` 的 `acquire_lazy_baseline`/`gutconfig_face_args` 唯一定义（`orchestrator` 仅再导出 `acquire_lazy_baseline`；`mutation/runner_batch.py` 与 `measurement/arms_gate.py` 走公共家）；`measurement/errors.py`（`MeasurementError`/`GutTimeoutError`）、`intolerance.py`（`_parse_intolerant_config` 定义处，`orchestrator` 再导出）、`arms_stage.py`、`shadowio.py` 与 `coverage/model.py`/`probe.py`（同域共享、零跨域依赖）。跨层复用公共名、不另写第二实现：`map_facts`/`map_decision` 上述入口、`measurement.increment.fallback_full_face`；`map_contract.MapView` 与 `map_view.MapView` 同一类，`verdict_source` 的 `_red_entries` 也是 `map_view` 同一函数。
- **续新单链、run 零续新与 D4/D5**：续新正门 = `map_contract.refresh` 薄委托 `ledger_entry.refresh_ledger`（`ledger_cycle.refresh_cycle` 原生闭环，内部选腿/预算/写回单链完成；`map_contract` 旧阶梯 `_renewal_ladder`/`_refresh_locked` 等 5 个死函数已删，`ledger_renew` 模块旧环属 B08-3b 清理）；`resolve_selection` 无 `renew` 形参，run 侧结构零续新。`coverage` 由 CLI 显式透传 `prepare_fn`（`cli_measure_coverage` 注 `refresh` 组合适配；缺 `prepare_fn` 且需续新即具名 `CoverageMappingError`，无全局默认回调；预检与 `vacuous` 短路先行）。`measurement → mutation` 与 `measurement → attrmap` 均为 0；D5 `run_measurement` 只许 `attrmap/map_generate.py` 绑定、测量腿唯一经 `measure_map_doc`（G-R9 诊断吸收同点经 `diagnostics_ledger.merge_scope`）；D4 为模块级/类体无环 + 全 AST 文件级跨域 SCC 零容忍（域标签 ≥2 判红、D3 白名单不豁免、单域只单列不判红不钉尺寸，直查真实源码 AST）。
- **mutation 串行与披露入口**：executor 串行公开入口为 `run_mutation_serial`（单文件串行命令入口）与 `serial_request`（`mutation_serial` 请求字面单点），均在 `executor_impl.py` 定义、`executor.py` 重导出。`runner_dryrun.py` 三 helper 职责：`_dry_run_envelope_with_perf`（dry-run 信封与预览 perf 块）、`_parallel_perf_block`（并行披露块与细化快照）、`_parallel_perf_disclosure`（写各文件与顶层 `summary.perf` 并细化 `jobs_limit_reason`）。`executor.py` 模块级导入并薄调用（`executor → runner_dryrun`）；helper 内函数级 `from . import executor` 活绑定回引（保住 `executor.*` 桩点，不成模块级环）。
- **B08-2 判定基线与调度簇切源**：`equivalent._fresh_verdict_table`、`executor_impl._build_chunks`、`runner_plan._synthesized_map_baseline` 统一改调 `ledger_entry.verdict_facts`/`verdict_baseline_snapshots`（`verdict_source.map_baseline_snapshots` 签名不变作单向薄委托，`baseline_source()` `"map"` 保留为单源兼容字面量；`files`/`select_mode` 为兼容参数不缩窄账本全局新鲜度闸）；`coverlink.selection_map_path` 在 `src/` 生产调用方归零后退役，`runner_plan`/`planning` 本地派生 `mapping.path` 与 `MAP_PATH_METADATA_INCONSISTENT` 哨兵；`runner_dryrun` 预览走 `ledger_entry.freshness_state`、`map_bytes` 取 `record_query` 当前指针记录序列化字节量（非路径 stat）；`plancheck._map_problem` 走 `freshness_state` 且 `source=".qa-cache/ledger-v1 (ledger)"`；`map_disclosure.warm_map_if_enabled` 刷新走 `ledger_entry.refresh_ledger` 并将前置 `SlotProvisionError` 定点转 `MapContractError`（`gutexec.workspace` 归 D1 边界、`map_errors` 为顶层中立错误模块，二者不在 D3 `DOMAINS`，故 D3 跨域基线条目无新增；D3 9 键精确变动与 E4a 30 条封闭集不增见批附件）。
- **B08-3a 门面与 `MapView` 切原生账本**：`MapView` 仅保留 `project_root`/`map_path`（展示披露串，P3 禁 open/stat）两字段、实例零 `doc`，构造期校验 `ledger_entry.freshness_state`（无账本/不新鲜抛 `MapContractError` 并附 `.mismatches`/`.stale_records`）；`MapView` 五个公开查询方法薄委托 `ledger_entry` 公开接口（`target_selection_facts`+`verdict_facts`/`verdict_facts`/`gherkin_face_for`/`instrumentable_lines_of`/`line_to_features`）。`map_read.view`、`map_status.status`（附 fresh `view`）、`map_contract.status`/`view` 与 `map_read`/`map_contract` 的 `line_to_features`/`select_tests` 均薄委托 `ledger_entry`/统一单源；`map_status` 仅余 `status` 与 `map_preview_state`（三键 `present`/`fresh`/`reason` 词表不变，目标经 `source_io.anchor_to_project_root` 锚定），旧六面私有函数与 `map_fresh`/`map_decision`/`map_source` 装载 import 全删。`map_contract.refresh` 薄委托 `ledger_entry.refresh_ledger`（保留 fresh 预检 `{fresh, already_fresh: True, parallelism, view}` 与非 `already_fresh` 的 `renewal`/`perf` 门面补齐、`BudgetUnavailableError`/`BudgetWaitTimeoutError` 先于宽泛 `except` 原样上抛、非契约异常包为 `MapContractError("renewal pipeline failed (...)")`）；已删 `_renewal_ladder`/`_refresh_locked`/`_verify_loaded_doc`/`_settle_ledger_for_refresh`/`_load_map_doc_quiet`（`src/` AST 外部引用 0），`prepare_map_for_baseline` 因 `tests/integration/check_see1654_structure.py`（S7）与多处测试调用保留薄调 `refresh` 的适配并移交 B08-3b。白名单纯参数解析 helper 原位保留：`resolve_global_godot_slots`/`resolve_map_shard_width`/`resolve_map_gherkin_shards`/`resolve_renew_budget_s`（`ledger_cycle`/`map_disclosure`/CLI 复用，纯解析不装载图）。`map_disclosure` 新增共享 `_run_refresh_with_map_perf` 供 `warm_map_if_enabled` 与 `refresh` 共用预算计划/perf 披露单源；`ledger_entry.__all__` 保持 19 项不变；D3 `_CROSS_DOMAIN_BASELINE` 相对 `d7802b0b` 仅减 2 键（`map_status.py|measurement.recipe`、`map_status.py|measurement.toolchain` 各 1→0）。`cli_measure_map` 去 `doc`：Gherkin 臂状态读 `ledger_entry.execution_evidence` 的 `gherkin_state`，`reason` 取刷新前 `status.reason`（`already_fresh=True` 不加键不回显）；`view_from_doc`/`check_view_contract`/`_red_entries` def 保留移交 B08-3b/B10（剩余 `src/` 引用见批附件移交表）。
- **D3-M1 私有名边界**：业务域与根目录业务共用顶层 `.py` 之间的跨单元私有名 import 判红（排除 `gutexec` 与入口层文件，见 [testing-lint.md](../engineering/testing-lint.md) D3/D3-M1 行）。GUT 诊断账本唯一持有者与注入约定见 [gutexec.md](gutexec.md) §5.1。

## 4. 关键状态与副作用

各登记表随代码同一提交维护：

| 登记表 | 什么时候变 | 变了要做什么 |
|---|---|---|
| §2.1 矩阵 | 顶层包/模块增删或 import 方向变化 | 重跑 AST 扫描，同步矩阵与图 |
| §2.2 契约表 | 入口模块增删改或共享底座顶层名变化 | 更新契约表/分组规则；共享底座加名先改 L8 |
| §3.1 叶清单 | 新增零内部依赖模块或叶加包内 import | 同步清单与 §2.1 矩阵并改 `NEUTRAL_LEAVES` |
| §3.2 延迟登记 | 延迟与模块级 import 互转 | 更新登记；改模块级前查无加载期循环 |
| §3.3 未接线表 | 引入未接线模块或接线/删除 | 同步本表与契约入口 deferred 登记 |
| §4.1 开关通道 | 旗标开关或域读点/env 键/会话槽增删 | 改 `RunSwitches`/消费点；新增会话槽状态须 Owner 裁决（E2-F 只减不增） |
| E2/E3 状态与账本 | 模块级可变状态/账本别名变化 | 改 `lint_rules_see1773.py` 的 `_MUTABLE_STATE_REGISTRY`/`_GUT_LEDGER_REGISTRY`（测试补丁缝记 `_PATCH_SEAM_NOTES`）；登记表只减不增，冻结允许集与更新规则见 [testing-lint.md](../engineering/testing-lint.md) E2-F |
| D3–D5 跨域门 | 跨域边/私有名/顶层模块归属/`run_measurement` 点变化 | 同步 `_CROSS_DOMAIN_BASELINE` 与 §2.1；私有名转正；保持 D4/D5 守卫绿并同步 §3.4 |

### 4.1 旗标开关通道：会话槽与进程环境变量

`--check-baseline`/`--intolerant-tests`/`--fail-on-red-baseline` 不写 env：`cmd_mutation` 注入 `RunSwitches` 到会话槽、出口 `finally` 复位；消费点先读槽、`None` 回退 env（见 [mutation.md](../contracts/mutation.md)、[measure-run.md](../contracts/measure-run.md)）。

| 旗标 | `RunSwitches` 字段 | 环境变量回退键 | 域消费点 |
|---|---|---|---|
| `--check-baseline` | `check_baseline` | `GQT_MUTATION_CHECK_BASELINE`（常量在 `runner_support.py`） | `runner_dryrun._check_baseline_requested` |
| `--intolerant-tests <path>` | `intolerant_tests` | `GQT_MEASUREMENT_INTOLERANT_TESTS` | `attrmap/map_build._intolerant_tests_config` |
| `--fail-on-red-baseline` | `fail_on_red_baseline` | `GQT_MEASUREMENT_FAIL_ON_RED_BASELINE` | `orchestrator.fail_on_red_baseline`（`measurement/`） |

会话槽经 `executor_impl._stamp_worker_switches` 与 `caliper_parallel.run_parallel` 盖进分片 payload，`merging._chunk_worker` 用 `use_active_switches` 装载并恢复（不靠 fork；当前生产不在 worker 里读这三开关）。`src/` 不写进程环境变量（E1 零容忍），下表 env 键只有读点，也不做进程级保存恢复：

| 环境变量键 | src 写点 | 域读点 | 恢复 |
|---|---|---|---|
| `GQT_GODOT_BIN`（`--godot-bin`） | 无写点。`--godot-bin` 与相对路径 env 值由 `gutexec/paths.py` 的 `apply_godot_bin_override`/`resolve_env_godot_bin_relative` 解析后 `set_godot_bin` 放进会话槽 `gutexec/godot_bin_slot.py::_ACTIVE_GODOT_BIN`（唯一真身，经 `cli_preflight._apply_godot_bin_or_contract`） | 会话槽优先、回退 env：`gutexec/engine.py`、`measurement/recipe.py`、`toolchain_face.py`（作 `_godot_sel` 缓存键）；子进程 env 经 `merge_into_env` 并入 | 无进程级恢复。`main()` 出口恢复调用前的槽值；分片 worker 经 `use_godot_bin` 装载 payload 的槽快照并恢复 |
| `GQT_ATTRIBUTION_MAP_MODE` | 无（仅外部传入） | `attrmap/map_source.py::mode` | 不做进程级保存恢复 |

## 5. 已知限制

- 「入口层只做参数解析」语义残余靠 §2.2、§2.1 与 §3.2 人工核对（无静态 AST 谓词）；L10 域集（`_LAYERING_DOMAIN_DIRS`）与 D3/D3-M1 域清单不同，改域集须同步 lint。
- 矩阵按顶层单元统计，不含单元内文件互引（如 `truth_select` M 引 `truth_lines`）。跨域 SCC=0 口径见 §3.4 D4，由 `replay_scc.py --require-clean` 核对；单域内部环不属跨域判红、不等于全树无环。
- **B08-3b `verdict_source` 精简壳**：已删 `_prepare_build_missing`/`_prepare_full_rebuild` 与无引用旧 `_synthesize_tail`/`sys`/`_production_universe`/`_load_map_doc`，硬保留 `baseline_source`、`map_baseline_snapshots`、`BaselineSourceError` 及从 `map_facts` 再导出的 `ATTRIBUTION_SCHEMA`/`features_disk_sha256`；`_prepare_increment_renewal` 与 `_verify_prepared` 过渡保留（仍供 `ledger_renew` 旧单轮与旧复检桩，移交 B09/B10）。`ledger_entry.refresh_ledger` 新增 keyword-only `intolerant_config=None`，经 `ledger_cycle.refresh_cycle` 显式透传至写回分类；`map_disclosure.warm_map_if_enabled` 与 `cli_mutation` 显式传参，底层不读会话全局/环境变量。
