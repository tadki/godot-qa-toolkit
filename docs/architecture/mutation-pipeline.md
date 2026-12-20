# 变异流水线 `mutation`（架构现状）

> **源码边界**：`src/godot_qa_toolkit/mutation/`；执行经 `src/godot_qa_toolkit/gutexec/`
> **关联契约**：[mutation.md](../contracts/mutation.md)、[mutation-selection.md](../contracts/mutation-selection.md)、[mutation-execution.md](../contracts/mutation-execution.md)、[mutation-disclosures.md](../contracts/mutation-disclosures.md)；归属地图见 [measure-map.md](../contracts/measure-map.md)；耗时估算见 [mutation-eta.md](mutation-eta.md)
> **关联决策**：[ADR-0003](../adr/0003-differential-reuse-trusts-proven-kills.md)、[ADR-0004](../adr/0004-stable-id-and-scope-granularity.md)、[ADR-0019](../adr/0019-hangs-count-as-kills.md)、[ADR-0021](../adr/0021-differential-reuse-convergence-and-equivalence-ledger.md)、[ADR-0022](../adr/0022-site-identity-content-signature-and-scope-hash.md)；其余各篇见[文档索引](../README.md)
> **核对基准**：2026-12-21，源码 `967e1781`。本文只写此刻为真的结构，取舍与沿革见关联决策。

## 1. 职责边界

- **负责**：对 GDScript 源码做源码级变异：收集变异点、决定哪些位点要重跑、为每个位点选测试集、在影子槽里执行并判定 killed、survived 或 timeout，最后汇总成报告并持久化续跑状态。
- **不负责**：拉起 Godot 进程（在 `gutexec`，见 [gutexec.md](gutexec.md)）；建图（在 `measurement`，地图契约在 `mutation/map_contract.py` 与 `map_plan.py`）；输出键的精确定义（归关联契约）。

## 2. 结构与数据流

```mermaid
flowchart LR
    SRC["目标 .gd 文件"] --> S1["① 位点收集与 scope manifest"]
    S1 --> S2["② 等价账本询问与位点选面"]
    S2 --> S3["③ 逐位点判定：覆盖、差分复用、预算"]
    MAP[("归属地图")] --> S2
    S3 --> S4["④ 执行：冷通道或常驻通道"]
    S4 --> GUTEXEC["gutexec"]
    S4 --> S5["⑤ 持久化与汇总"]
    S5 --> STORE[("续跑存储与覆盖投影缓存")]
    STORE -. 下一轮复用 .-> S3
```

读图：五个阶段顺序执行，归属地图与等价账本在第 ② 阶段进入，续跑存储在第 ③ 阶段被读、第 ⑤ 阶段被写，形成跨轮的复用环；第 ③ 阶段每个位点只经一个判定函数（第 6 节）。第 ④ 阶段是唯一接触引擎的阶段。

| 阶段 | 做什么 | 主要模块 |
|---|---|---|
| ① 位点收集与 scope manifest | 用 AST 定位变异点（全量生成，不做算子过滤）；提取 scope 集与稳定 id；过滤 `# gqt: no-mutate` 标记；把续行位点折叠到所在语句的起始行 | `ops.py`、`scopemanifest.py`、`sitefold.py`、`identity.py` |
| ② 等价账本询问与位点选面 | 每文件问一次等价账本（系统条目 + 项目条目）；从归属地图取位点所在行的测试集并按测试集签名分组 | `equivalent.py`、`gdstatic.py`、`truth_select.py`、`truth_lines.py`、`planner.py` |
| ③ 逐位点判定：覆盖、差分复用、预算 | 读续跑存储的 manifest 与逐位点条目；按第 6 节的固定顺序逐位点判一次，预算按差分后的重跑数计并截断；把位点切成分片 | `sitegate.py`、`diffengine.py`、`coverlink.py`、`verdict_source.py`、`timing.py`、`planning.py` |
| ④ 执行 | 把目标路由到冷通道或常驻通道；在影子槽里写入 mutant、跑 GUT、判定 | `executor.py`、`runner.py`、`caliper_parallel.py`、`caliperchunks.py`、`runhelp.py`、`worker_channel.py`、`channel_router.py`、`beacon.py`、`directdrive.py`、`killbail.py`、`shadow.py`、`shadowpool.py` |
| ⑤ 持久化与汇总 | 写续跑条目与 manifest、覆盖投影缓存、进度分片与成本先验；汇总成报告 | `resume2.py`、`coverlink.py`、`progress.py`、`cost_priors.py`、`merging.py`、`reporting.py`、`stagetiming.py` |

依据：`sitegate.decide` 的固定顺序与 `planning._plan_file_chunks` 的编排。

### 2.1 一次运行的三段式

```mermaid
sequenceDiagram
    participant CLI as cli.cmd_mutation
    participant PLAN as plancheck
    participant PREP as map_contract 与 executor
    participant RUN as executor 与 runner
    CLI->>PLAN: static_plan（只读静态穷查）
    PLAN-->>CLI: problems（按严重度分级）
    CLI->>PREP: prepare（导入缓存、地图续新、基线快照、warm 槽）
    PREP-->>CLI: 就绪，或具名失败且旧图字节不变
    CLI->>RUN: run（逐文件规划、分片执行）
    RUN-->>CLI: 逐文件的 verdict 记录
```

- **plan**：`plancheck.static_plan` 在硬预算内做只读检查，问题以 `problems[]` 列出；error 级问题阻断，warning 只披露。
- **prepare**：执行 plan 报出的准备工作。地图缺失或过期时经 `map_contract.refresh` 续新；续新总时限在开工前生效。续新前由 `face_events.py` 对旧地图 `tests_face` 与当前树取差，只把含 `func test_` 的新增/变更 `.gd` 脚本记为优先调度证据；helper/mock 与删除事件不进入优先组。证据仅在本次 run 的进程内传递，并行时随 payload 显式装载和清理，不写入 manifest、resume 或 coverage cache。
- **run**：单文件规划后，`executor.run_mutation_files` 用进程池把分片 map 到各 worker，每个 worker 调 `runner.run_mutation`。多位点 `--lines` 在显式 `--jobs > 1` 且差分后至少有两个 retry 位点时，由 `caliper_parallel.py` 把 retry 位点保序、不相交分片；各片继承同一测试面与冷/热路由，父层汇总并单点写 manifest。单点 `--mutation`、未显式请求并发、`--jobs 1` 或并行安全门不通过时走 `runner.py` 的串行面。

### 2.2 两条执行通道

| 维度 | 冷通道 `cold-shadow/1` | 常驻通道 `worker-reset/1` |
|---|---|---|
| 进程 | 每个 mutant 一个新进程 | 每个影子槽一个常驻进程，逐腿执行 |
| 可达性核验 | beacon 宿主四级核验：磁盘读回哈希、load 编译、autoload 同源、GUT 运行证据；direct-drive 宿主在进程内按脚本 chunk 顺序执行，在 chunk 末发现新增失败后不再执行后续 chunk | 每腿固定顺序：读回哈希、强制读盘刷码、落缓存、逐闭包 reload、autoload 交叠防御、直驱 GUT |
| 路由条件 | 目标或 reload 闭包的成员在 autoload 表里、落在 GUT 域，或闭包里有被场景缓存的成员；任一命中即冷。常驻通道被关断时也走冷 | 其余目标；`GQT_MUTATION_WORKER` 缺省启用 |
| 致命时 | 单腿按具名原因记 `run_error` | 会话致命后 respawn，自上次 canary 窗口整批作废并冷重跑 |

路由在规划期静态判定，先于任何引擎调用（`channel_router.py::route_target`）。依据：`channel_router.py`、`worker_channel.py`、`beacon.py`、`directdrive.py` 的文件注释。

### 2.3 判定

- **kill 判定**：mutant 腿的失败测试名集合相对判定基线失败集的差集非空即 killed；不看退出码。
- **判定基线**：缺省取归属地图的逐测试 verdict 表，由 `verdict_source.py` 合成与冷基线同形的快照；`GQT_MUTATION_BASELINE_SOURCE=cold` 切到实测的冷基线。
- **卡住判定**：同轮复核一次；同一位点在冷热共用的卡住登记表里累计两次未被判成瞬时的卡住即判 `killed`（`killed_by_nontermination`，单列 `nontermination_*`），瞬时的取复核结果。见 [mutation-execution.md](../contracts/mutation-execution.md)。
- **等价证明**：常驻通道靠会话首腿的 parity 门、周期 re-canary 与失配整批作废来证明与冷通道等价；冷通道没有 parity 腿，见第 5 节。

## 3. 依赖与红线

| 红线 | 约束 | 依据 |
|---|---|---|
| 引擎调用只经 `gutexec` | `mutation/` 里没有直接创建 Godot 进程的代码 | `tests/unit/lint_rules_see1658_s8.py`（S8） |
| 选面的唯一真源是归属地图 | 静态选面链不存在于源码树 | `tests/unit/test_see1594_semantic_retirement.py`（`test_symbols_absent_from_src_tree`、`test_testscan_trio_absent`） |
| 地图只经 `map_contract` 维护 | `status` 只读；`refresh` 失败不装半成品 | `tests/unit/test_c3_map_contract_see1631.py` |
| 差分只复用已证明的结论 | killed 要证书有效且击杀测试在该位点本次选面里才可跳过；两次卡住的击杀与 `suspect` 要测试面摘要相同才可跳过；survived、timeout、run_error 永远重跑；只缩小失效范围，不扩大复用 | `tests/unit/test_diff_matrix_see1420.py`、`tests/unit/test_see1756_resume_key.py` |
| 通道路由的排除语义 | autoload、GUT 域与场景缓存持有的目标必判冷，原因码全量披露 | `tests/unit/test_see1550_channel_router.py` |
| 常驻通道的重置门与致命处置 | 任一污染向量对应门必须触发；致命后整批作废 | `tests/unit/test_see1550_worker_channel.py`、`tests/unit/test_gutexec_resident_session_see1679.py`（hash 门致命）、`tests/unit/test_see1550_dw2_residual.py`（连接指纹/user:// 树漂移致命）；重置门模型模块已删，G3 设计稿见 ADR-0027 |
| 冷通道同组内分片不改判定 | 同一批位点串行与并行的 verdict 逐 id 一致 | `tests/unit/test_see1691_cold_group_parallel.py` |
| 续行位点折叠后取行事实 | 选面、预筛与 uncovered 判定用同一个折叠后的行 | `tests/unit/test_see1691_continuation_attribution.py` |
| 地图消费链单点实现 | coverage、risk 与 mutation prefilter 经同一实现取覆盖 | `tests/integration/check_see1594_governance.py`（semantics 模式；经 `tests/unit/test_see1594_governance_semantics_gate.py` 的包装测试随 pytest 快车道运行） |
| 静态扫描原语单源 | 项目源枚举与排除集、autoload 解析、preload/load 与 class_name 判定、注释/串剥除只在 `mutation/gdscan.py` 定义（`gdstatic`/`gdself`/`channel_router`/`testscan`/`beacon`/`identity` 是调用方；`plancheck` 三条轻量预查正则具名豁免，保留既有判定口径） | `tests/unit/lint_rules_see1772.py`（L2） |

`mutation` 对 `measurement` 的依赖（建图、续新管线、recipe）全部是函数内延迟 import，`measurement` 对 `mutation` 也是；两个包在加载期不形成循环（见 [module-map.md](module-map.md)）。

## 4. 关键状态与副作用

| 状态或副作用 | 持有者 | 作用与生命周期 |
|---|---|---|
| 身份包（注入机制标签、算子版本、Godot 版本、wiring 哈希、GUT 哈希） | `identity.py` | 进续跑 file-key；任一成分漂移，续跑与覆盖复用全部失效 |
| 执行方案 `exec_scheme` | 身份包 | 冷通道或常驻通道；父层首次解析后是唯一权威，漂移在执行前中止 |
| killed 证书 | 续跑条目 | killer 测试及其依赖哈希都还在（`identity.certificate_valid`），且每个击杀测试都在该位点本次的选面里（`diffengine._killer_selected`），才允许复用 |
| 卡住登记表 | `hang_registry.py` | `<root>/.qa-cache/hang-registry.json`（带 `hang-registry.lock` 文件锁，冷热共用、跨进程跨次运行）：一行一次卡住；同一位点累计两次未被判成瞬时的卡住即判击杀（报告单列 `nontermination_killed` / `nontermination_sites` / `nontermination_reason`）；测试选法或被测范围变化即作废 |
| 等待上限样本 | `host_wait.py` | `<root>/.qa-cache/host-wait-samples.json`：按腿的选面键累积正常跑完耗时，推导宿主等待上限（`min(120s, max(30s, 4×P90))`）——冷直驱脚本清单面用 `scripts:` 键、目录面用 `glob:` 键，常驻脚本清单面按会话目录键 `glob:` 推导；跨进程跨次运行共享，不进 resume key |
| 挂载场景哈希 `scene_hash` 与位点测试面摘要 `face_digest` | `identity.py`、`planner.py`；存进 manifest 与续跑条目 | 场景内容变了，该脚本全部位点重跑一次；摘要按位点真正会跑的测试组记，无证书沿用逐位点比它 |
| 判定基线快照 | `verdict_source.py` | 地图新鲜度与当前树一致才可用，否则具名失败 |
| 影子槽 | `shadowpool.py` | 取槽、写入 mutant、归还时还原并断言等于原码 |

续跑存储、覆盖投影缓存、进度分片与成本先验的读写方、失效锚点与清理方式登记在 [artifacts-and-cache.md](artifacts-and-cache.md)；项目等价账本 `.gqt-equivalents.json` 见 [mutation-equivalence.md](../contracts/mutation-equivalence.md)。

## 5. 已知限制

- 冷通道没有 parity 腿：地图说红而实跑绿时只会少杀，地图说绿而实跑红时会假杀；两种情况都不具名拒绝。为什么接受这个残余见 [ADR-0015](../adr/0015-verdict-baseline-from-map-zero-validation-run.md)。
- 自适应超时在地图基线下没有实测锚，回落到 `--timeout`。
- 显式 `--jobs 1` 的串行路径使用文件级并集 glob；它是行级所选测试的正确超集，但收敛弱于默认的行级分组。
- 卡尺并发边界：多位点 `--lines` 只有显式 `--jobs > 1`、差分后至少两个 retry 位点且共享基线安全时才并行；未显式传 jobs、`--jobs 1`、单 retry 或安全门回退保持串行。单点 `--mutation` 恒为串行单任务并强制 fresh；`--lines` 的差分与 killer 证书复用规则不变，见 [mutation-selection.md](../contracts/mutation-selection.md) 与 [mutation-execution.md](../contracts/mutation-execution.md)。
- 槽是硬链接克隆，原地改写真实仓已有的文件会穿透；常驻会话的私有 `user://` 目录没有显式删除。两条都见 [artifacts-and-cache.md](artifacts-and-cache.md) 与 [gutexec.md](gutexec.md)。
- 多文件并行时各文件 `summary.host_wait` 携带同一份读数（首个分片解析的结果），不是各文件自己选面的；行级选面下各文件的选面可能不同（K-R22）。
- 等待上限推导覆盖冷直驱的两种选面（脚本清单面用脚本键、目录面用目录键）与常驻腿的脚本清单面（推导窗口按会话目录键）；常驻目录面腿的宿主上限是会话超时派生的 `dir_wait_ms`，不走 `host_wait_ms`（K-R8 / K-R13 的通道范围）。

## 6. 「执行还是跳过」固定判定顺序（SEE-1756 A7）

一个位点在一次运行里只经过一个判定函数（`sitegate.decide`），顺序固定、
判过即停：**不可变异（扫描期，`scopemanifest.filter_no_mutate`）→ 等价
（等价账本 `equivalent.query_file`，每文件恰一次）→ 无测试覆盖
（覆盖段回调 `planner.coverage_gate_callback` 单源构造，投影
`coverlink.apply_coverage_prefilter`）→ 上次结论可沿用
（`diffengine.plan_diff`：header → scene → scope → 内容签名（column/kind/
original/mutated，不含行号）→ scope hash → verdict/证书选面门/测试面摘要）
→ 执行（预算截断 `diffengine.budget_on_retry`）**。串行自规划、并发父层、
卡尺寻址、dry-run 预估都调用它，各自不再单独判。

### 6.1 每个因素对应唯一判定处（§SPEC-010 对照表，按 `34c430f` 同步）

判定处写「模块.函数」，括注触发器。

| 因素 | 唯一判定处（模块.函数与触发器） | 证明用例（nodeid） |
|---|---|---|
| 不可变异（扫描期） | `scopemanifest.filter_no_mutate` → 位点不生成 | `tests/unit/test_no_mutate_see1420.py::TestNoMutateFuncLevel`、`::TestNoMutateLineLevel` |
| 等价——系统条目·AOR 档 | `equivalent._match_system` → `_match_aor_system`（`+` 分支再交 `_match_aor_plus`）：字符串拼接、格式串 `%`、`n±0` | `tests/unit/test_see1756_system_entries.py::TestLegacyRules::test_string_concat_and_format_pruned`、`::test_zero_add_sub_pruned`、`tests/unit/test_see1756_system_entries.py::TestStringConstConcatB9` |
| 等价——系统条目·ROR 有序档 | `equivalent._match_ror_order`：null 序 → StringName 序 → Object 派生序 | `tests/unit/test_see1717_operator_and_lane.py::test_null_equality_ordered_variants_filtered`、`::test_null_inequality_ordered_variants_filtered`、`tests/unit/test_see1756_system_entries.py::TestStringNameOrderB8`、`::TestObjectOrderB9` |
| 等价——系统条目·ROR 空串序档 | `equivalent._match_empty_string_order`：与空串字面量比较、另一边静态确定为 String 时剪 `==`→`<=`、`!=`→`>` | `tests/unit/test_see1756_system_entries.py::TestEmptyStringOrder`、`tests/unit/test_see1756_equivalence_ledger.py::TestConstEmptyString`、`tests/unit/test_see1756_system_entries.py::TestInferredStringType` |
| 等价——系统条目·三元同臂 | `equivalent._match_system` 的 TERNARY 分支（两臂文本相同）→ `EQ_ARMSWAP_SYMMETRIC` | `tests/unit/test_see1756_system_entries.py::TestLegacyRules::test_armswap_symmetric_pruned` |
| 操作数静态类型解析（供上述各档） | `equivalent._operand_info`（`_unwrap_par_expr` / `_subscr_operand_info` / `_operand_expr_text` / `_typed_operand_kind`）+ `gdstatic.static_expr_type` | `tests/unit/test_see1756_system_entries.py::TestStringNameOrderB8`、`::TestObjectOrderB9`、`::TestInferredStringType` |
| 等价——项目条目·位点匹配 | `equivalent._match_project_site`：有 `site_index` 走 `_match_site_by_index`（`scope_id` + `site_index` + 内容签名，行号只展示），否则走 `_match_site_by_six`（含行号六项全等）；签名比较共用 `ops.site_fields_equal` | `tests/unit/test_see1756_project_entries.py::TestProjectEntryLifecycle`、`::TestEffectiveness`、`tests/unit/test_see1756_r8_guards.py::TestSteerSiteIndexMatch` |
| 等价——项目条目·守护判定 | `equivalent._data_convention_guard_fail`（红 → 缺失 → 绿；非 `data_convention` 不设防） | `tests/unit/test_see1756_project_entries.py::TestGuardVerdictsEndToEnd` |
| 守护判定表的组装 | `equivalent._build_guard_verdicts`：红集 = map 基线快照 `red_pairs`；身份集 = `arms.gut_full.test_to_files` ∪ `test_verdicts` 键 | `tests/unit/test_see1756_project_entries.py::TestGuardVerdictsEndToEnd::test_verdict_table_built_from_real_map`、`::test_guard_green_without_attribution_files_effective` |
| 项目条目的复核状态 | `equivalent._project_effectiveness` 的前置拒：`rejected` → `review_status_rejected`；`pending` / `accepted` 生效 | `tests/unit/test_see1756_project_entries.py::TestGuardVerdictsEndToEnd::test_review_status_rejected_never_effective` |
| 等价总开关 | `equivalent.resolve_enabled`（`0` / `false` / `no` 整体关，审计通道） | `tests/unit/test_see1756_system_entries.py::TestStableIdsAndSwitch::test_env_switch_gqt_mutation_equivalence` |
| 项目账本 schema 具名失败 | `equivalent.load_project_ledger` → `_validate_project_entry`（`_validate_entry_payload`）：schema 不合法即具名失败、零位点执行 | `tests/unit/test_see1756_project_entries.py::TestSchemaFailLoud`、`tests/unit/test_see1756_equivalent_helpers.py::TestValidateEntryPayload` |
| 无测试覆盖 | `sitegate._apply_coverage_gate`（回调由 `planner.coverage_gate_callback` 单源构造：映射层无映射行 + 覆盖投影 `coverlink.apply_coverage_prefilter`）→ `uncovered:no_mapped_tests` / `uncovered:not_covered`；不可插桩行归 `load_time`（[ADR-0024](../adr/0024-load-time-site-class.md)） | `tests/unit/test_see1756_decision_order.py::TestUncoveredSingleStep`、`tests/unit/test_see1564_d2_worker_prefilter.py::test_worker_route_prefilter_hits_cold_coverage` |
| 位点测试组解析——行级 | `planner._site_line_granularity`（折叠行 → 组脚本；D3 锚 = instrumentable，不可插桩行归 `load_time`） | `tests/unit/test_see1756_harden_gappins.py::TestLineGranularityConstructionPin` |
| 位点测试组解析——函数级 | `planner._site_fn_granularity`（`_fn_group_of` 定位函数 fid，与 `_fn_group_chunks` 同源） | `tests/unit/test_see1756_fn_granularity.py::TestSiteFnGranularity`、`::TestFnGroupOf` |
| invalid_mutant 预检 | `ops._split_invalid_mutants` → `invalid_mutant`（不执行，计入但非 killed/survived） | `tests/unit/test_see1756_harden_gappins.py::TestSplitInvalidMutantsPin` |
| header 变更 | `diffengine._classify_site` → `header_changed` | `tests/unit/test_diff_matrix_see1420.py::TestDiffMatrix::test_header_change_runs_whole_file` |
| 挂载场景变更 | `identity.scene_mount_hash` + `diffengine.plan_diff`（`scene_hash` 对比；旧 manifest 无该键也判漂移）→ `scene_changed` | `tests/unit/test_see1756_scene_identity.py::TestSceneChangedTrigger`、`::TestSceneMountHash` |
| scope 变更/新增 | `diffengine._classify_site` → `scope_changed` / `scope_new` | `tests/unit/test_diff_matrix_see1420.py::TestDiffMatrix::test_scope_change_runs_whole_scope`、`::test_new_scope_runs` |
| 位点内容签名漂移（不含绝对行号） | `diffengine._classify_site` + `ops.site_fields_equal`（`FULL_SIGNATURE_KEYS` = column / kind / original / mutated）+ scope 哈希为唯一内容锚 → `signature_drift`；行号位移不触发 | `tests/unit/test_diff_matrix_see1420.py::TestSignatureDrift`、`tests/unit/test_hardener_see1420.py::TestStableIdCounterexamples` |
| scope hash 漂移 | `diffengine._classify_site` → `scope_hash_drift` | `tests/unit/test_diff_matrix_see1420.py::TestSignatureDrift::test_scope_hash_drift_refuses_reuse` |
| killed 证书失效 | `identity.certificate_valid`（`diffengine._cert_check`）→ `killer_changed` / `cert_missing`；指纹取 `identity._killer_closure_text`（脚本减其它测试体、再减够不着的非测试函数） | `tests/unit/test_see1550_identity.py::TestKillCertificate::test_cert_dep_change_only_invalidates`、`tests/unit/test_see1756_harden_gappins.py::TestCertValidReusePathPin` |
| 动态调用默认拒签 | `identity._dynamic_call_verdict`（每处动态调用都要正面归类；唯一放行 = 纯标识符接收者、非 `self`、同文件唯一显式类型注解、字面量目标名） | `tests/unit/test_see1756_cert_scope.py::TestDynamicCallRefusal`、`::TestDynamicCallShapesR2` |
| 击杀测试不在位点测试组 | `diffengine._killer_selected`（位点组解析单源 `planner.site_granularity` / `selection_scripts_for_gate`）→ `killer_not_selected`（普通 `res://` 目录可枚举，[ADR-0025](../adr/0025-enumerable-tests-directory.md)） | `tests/unit/test_see1756_resume_key.py::TestPerSiteSelectionGate::test_killer_in_union_but_not_in_site_group_reruns`、`::TestKillerSelectionGate` |
| 选面枚举不出来时的一次性披露 | `sitegate._warn_killer_selection`（选面枚举不出且存在该触发时 stderr 一次：证明不了击杀测试在本次选面，已杀位点保守重跑） | `tests/unit/test_see1756_r8_guards.py::TestSteer7DisclosureThroughGate` |
| 测试面摘要漂移 | `diffengine._face_matches`（位点组摘要 `planner.store_face_digest` + `site_granularity`）→ `face_changed` | `tests/unit/test_see1756_resume_key.py::TestFaceDigestReuse` |
| 不终止击杀（两次卡住）沿用 | `diffengine._classify_by_verdict` 的不终止分支：摘要相同 → `reused:nontermination_killed`，不同 → `face_changed` | `tests/unit/test_see1756_resume_key.py::TestFaceDigestReuse::test_matching_face_reuses_nontermination_kill`、`::test_changed_face_reruns`、`tests/unit/test_see1756_hang_merge.py::TestLegacyEntriesExecuteOnce::test_nontermination_reuse_survives_merge` |
| 幸存 / 超时 / run_error 永远重跑 | `diffengine._classify_by_verdict` 的 RETRY 档 → `retry:survived` / `retry:timeout` / `retry:run_error` / `retry:unknown_verdict:<旧值>` | `tests/unit/test_diff_matrix_see1420.py::TestDiffMatrix::test_unchanged_survived_always_retries`、`::test_timeout_always_retries`、`tests/unit/test_hardener_see1420.py::TestMatrixCompletion::test_run_error_retried`、`::test_unknown_verdict_retried` |
| 基线脏且红测试未被剔除（run 级中止，不在位点顺序内） | `reporting._classify_mutant_run` 抛 `BaselineRedUnskipped` → `_baseline_dirty_unskipped_result`（`ok=false`、`summary.run_error=true`）+ `resume2.purge_file_entries`（该文件本轮判定全撤） | `tests/unit/test_see1756_baseline_dirty.py::TestPreExistingBranchRemoved`、`::TestFileLevelPurge`；真机 `tests/unit/test_see1756_baseline_dirty_real.py::test_dirty_baseline_unsupported_face_aborts_named`（`real_godot`） |
| 强制寻址（`--mutation` 卡尺单 id） | `planner._plan_selection` → `sitegate.decide_forced`（等价位点具名失败并提示 `GQT_MUTATION_EQUIVALENCE=0`） | `tests/unit/test_see1756_decision_order.py::TestAddressing::test_mutation_targeting_equivalent_site_fails_named` |
| 行寻址（`--lines` 卡尺） | `planner._plan_selection` → `sitegate.decide`（无 manifest / `--mutate-all` 也过判定函数；等价位点不执行并在 `site_decisions` 单列） | `tests/unit/test_see1756_r8_guards.py::TestSteer1LinesNoManifestThroughGate` |
| dry-run 预估与静态前置探测 | `planner.dry_run_estimate`（同样过判定函数与等价账本，等价位点单列、不计入 `retry_estimate`）+ `runner._dry_run_static_preconditions`；`--mutation` 指向等价位点同具名失败 | `tests/unit/test_see1756_equivalence_ledger.py::test_dry_run_equivalent_sites_excluded_from_retry`、`tests/unit/test_see1756_r8_guards.py::TestSteer5DryRunMutationEquivalentNamed`、`tests/unit/test_see1756_harden_gappins.py::TestStaticPreconditionsDirectPin` |
| 换键 / 身份变更的一次性披露 | `resume2.load_manifest` 缺失时 `_warn_stale_key_ledger_once`（同 rel 有其它键的旧账本 → stderr 一次性 full rerun 披露） | `tests/unit/test_see1756_r8_guards.py::TestSteer3StaleKeyDisclosure::test_key_change_discloses_one_time` |
| 续跑键（不含测试面） | `resume2.file_key`（项目内相对路径 \| `OPS_VERSION` \| `binary_kind` \| `identity_sha`） | `tests/unit/test_see1756_resume_key.py::TestFileKeyExcludesTestFace` |
| 身份包（不含 tests 树） | `identity.boot_wiring_hash`（规范化 `project.godot` + `autoload/**/*.gd` 相对路径排序集，不含内容、不读 tests 树） | `tests/unit/test_see1756_identity_pack.py::TestTscnListOutOfIdentityPack`、`tests/unit/test_see1756_harden_gappins.py::TestBootWiringExcludesTestsTreePin` |
| `--mutate-all` | `diffengine._fresh_plan` → `mutate_all`（全位点执行，零复用；等价账本不受影响） | `tests/unit/test_diff_matrix_see1420.py::TestDiffMatrix::test_mutate_all_executes_everything` |
| 预算截断 | `sitegate._apply_budget_gate`（`diffengine.budget_on_retry`，父层经 `_x("budget_on_retry")` 缝）→ `budget_untouched` | `tests/unit/test_see1756_decision_order.py::TestFixedOrder::test_budget_untouched_is_last_stage` |
| 执行 | 末段：位点带着具体触发器进执行面。兜底值 `executed` 按构造不出现（首跑是 `no_prior_manifest`） | `tests/unit/test_see1756_decision_order.py::TestFixedOrder` |
| Tidy 拆出的 helper | `gdstatic._resolve_decl_type` / `_member_type` / `_iterable_element_type` / `_script_intros`、`equivalent._operand_expr_text`（`_validate_entry_payload` 见 schema 行）、`identity._minus_boundaries_binary` / `_call_targets` | `tests/unit/test_see1756_static_type_pins.py::TestResolveDeclType`、`::TestMemberType`、`::TestIterableElementType`、`::TestScriptIntros`、`tests/unit/test_see1756_equivalent_helpers.py::TestOperandExprText`、`tests/unit/test_see1756_identity_cert_pins.py::TestMinusBoundariesBinary`、`::TestCallTargets` |

证明用例的口径：去掉该行的判定处，所列用例必须变红。标 `real_godot` 的用例要起引擎，快车道默认不选。

### 6.2 逐调用点形态清单（R3 硬要求：gate_decide 每个调用点 × 入口 × 选面模式）

| 入口 | 调用点（模块.函数） | 选面模式 | face_digest | selection_scripts | site_faces / site_selections | mapped_lines（覆盖段映射层） | 位点落盘摘要 |
|---|---|---|---|---|---|---|---|
| 串行自规划 | `runner._core_plan` → `planner.plan_execution` → `_plan_serial` → `sitegate.decide`（覆盖段回调同出处 `planner.coverage_gate_callback`，串行不折行） | line / fn（`select_mode`） | `store_face_digest(tests_glob, tests_scripts)`（文件级回退） | `selection_scripts_for_gate(...)`（文件并集回退） | `planner.site_granularity` 产物（`_core_setup` 每文件一次） | 同左 `mapped`（行组；fn 模式 None——fn 无映射层行判定） | `make_entry(face_digest=site_faces[sid] or store2.face_digest)`（`_run_cold_legs`） |
| 卡尺寻址 | `runner._core_plan` → `planner.plan_execution` → `_plan_selection` → `sitegate.decide`（一律过判定函数，无 manifest / `--mutate-all` 也不例外；`--mutation` 单 id 走 `sitegate.decide_forced`，等价位点具名失败） | line / fn | 同上（文件级回退） | 同上（文件并集回退） | 同上（`_core_setup` 单源） | None（卡尺绕过覆盖过滤——既有契约） | 同串行（`site_faces[sid]` 优先） |
| dry-run 预估 | `runner_dryrun._core_dry_run` → `planner.dry_run_estimate` → `sitegate.decide` | line / fn / full | `store_face_digest(tests_glob, None)` | 同上 | 同上（`_core_setup` 单源） | None（零落盘，覆盖段不判） | 不落盘；dry-run 也过等价账本：等价位点在 `site_decisions` 单列、不计入 `retry_estimate`；`--mutation` 指向等价位点与实跑同具名失败（`sitegate.decide_forced`） |
| 并发父层 | `planning._plan_diff_phase` → `sitegate.decide` | line / fn / full | `store_face_digest(glob, tests_scripts)` | `selection_scripts_for_gate(...)` | `planner.site_granularity` 产物（同出处） | 行组 `mapped`（覆盖段） | 分片 `store_face_digest`：行组 = `store_face_digest(None, 组脚本)`；fn 组 = `store_face_digest(None, sel.tests)`（与父层位点级同值）。覆盖段回调同出处 `planner.coverage_gate_callback`；`operator_type_filter` = `ledger.system_counts`（与串行同口径） |
| worker 注入 | `planning._plan_file_chunks` → executor 重规划 | ——（父层已判定，worker 只执行 retry_ids） | —— | —— | —— | —— | 条目落盘 face = 分片 `store_face_digest`（= 组摘要） |

位点落盘摘要的每一个来源：① 串行冷腿 `_run_cold_legs`（位点级 `site_faces[sid]` 回退 `store2.face_digest`）；② 常驻 worker `_wb_record_factory`（分片组摘要）；③ 冷通道回退 `_run_cold_legs`（同 ①）。三者都以 `site_faces[sid]` 优先、文件级回退兜底——同一站点在任何入口/选面模式下落盘的摘要同值。
