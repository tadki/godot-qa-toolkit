# gqt 整体架构（架构现状）

> **源码边界**：`src/godot_qa_toolkit/`
> **关联契约**：[契约入口](../contract.md)；公共信封与边界见 [envelope.md](../contracts/envelope.md)
> **关联决策**：[ADR-0008](../adr/0008-unified-gutexec-execution-layer-and-gut-run.md)（统一执行层）、[ADR-0009](../adr/0009-command-surface-converges-to-top-level-entries.md)（命令面收敛）、[ADR-0010](../adr/0010-attribution-map-unique-per-project.md)（归属地图项目唯一）；其余决策记录见[文档索引](../README.md)
> **核对基准**：第 2.3 节为 2027-01-01，源码 `f33bd1a4`；其余节为 2026-12-23，源码 `8330e037`。本文只写此刻为真的结构，取舍与沿革见关联决策。

## 1. 职责边界

- **负责**：把 Gherkin 验收、GUT 执行、覆盖与复杂度测量、CRAP 风险、变异测试和安装自检收敛到同一套 CLI、同一个 JSON 信封和同一组退出码；给出一眼可见的分层与数据流向；登记业务包内按职责拆出的模块（第 2.3 节）。
- **不负责**：旗标、JSON 字段与退出码的精确定义（归[契约](../contract.md)）；模块级依赖矩阵与红线（归 [module-map.md](module-map.md)）；制品读写权（归 [artifacts-and-cache.md](artifacts-and-cache.md)）；执行层接口（归 [gutexec.md](gutexec.md)）；变异流水线内部（归 [mutation-pipeline.md](mutation-pipeline.md)）。

## 2. 结构与数据流

```mermaid
flowchart TB
    subgraph L0["入口层"]
        CLI["cli.py：一级入口注册与分发"]
        CLIFAM["cli_* 域 handler 与共享底座（11 个模块）"]
        GUTRUN["gutrun.py：gut run 处理器"]
        DOCTOR["doctor.py：doctor 处理器"]
    end
    subgraph L1["业务域"]
        GHERKIN["gherkin/"]
        MUTATION["mutation/"]
        MEASUREMENT["measurement/"]
        ATTRMAP["attrmap/：归属地图共享域"]
        COVERAGE["coverage/"]
        RISK["risk/"]
        STATIC["complexity/ · registry/ · arch/"]
    end
    subgraph SHARED["共享地图事实与投影"]
        COVERLINK["coverlink.py：中立投影与缓存"]
        MAPFACTS["map_facts.py：地图纯事实"]
        TOOLCHAIN["toolchain_face.py：recipe 与工具链新鲜度"]
    end
    subgraph L2["共享执行引擎"]
        GUTEXEC["gutexec/：唯一创建 Godot 进程的包"]
    end
    subgraph L3["中立叶模块：零内部依赖"]
        LEAF["digest.py · fileops.py · gd_ast_utils.py · scanwalk.py · source_io.py · grammar_override.py · gdtoolkit_compat.py · stagetiming.py"]
        SWITCHES["run_switches.py：旗标开关会话槽"]
    end
    subgraph L4["准叶模块：模块级零内部依赖，只有延迟 import"]
        PROOT["projectroot.py"]
        TIMING["timing.py"]
        FSPROBE["fsprobe.py（未接线）"]
    end
    CLI --> CLIFAM
    CLI --> GUTRUN
    CLI --> DOCTOR
    CLIFAM -.-> GHERKIN
    CLIFAM -.-> MUTATION
    CLIFAM -.-> MEASUREMENT
    CLIFAM -.-> ATTRMAP
    CLIFAM -.-> COVERAGE
    CLIFAM -.-> RISK
    CLIFAM -.-> STATIC
    CLIFAM -.-> GUTEXEC
    GUTRUN --> GUTEXEC
    GHERKIN --> GUTEXEC
    MUTATION --> GUTEXEC
    MEASUREMENT --> GUTEXEC
    COVERAGE --> GUTEXEC
    ATTRMAP -.-> GUTEXEC
    MEASUREMENT --> GHERKIN
    MEASUREMENT --> COVERAGE
    MUTATION --> ATTRMAP
    MUTATION -.-> MEASUREMENT
    ATTRMAP -.-> MEASUREMENT
    COVERAGE --> MUTATION
    COVERAGE -.-> ATTRMAP
    MUTATION --> COVERLINK
    ATTRMAP -.-> COVERLINK
    COVERAGE -.-> COVERLINK
    RISK -.-> COVERLINK
    ATTRMAP --> MAPFACTS
    MEASUREMENT --> MAPFACTS
    COVERLINK --> MAPFACTS
    ATTRMAP -.-> TOOLCHAIN
    MEASUREMENT -.-> TOOLCHAIN
    COVERLINK -.-> TOOLCHAIN
    TOOLCHAIN -.-> MEASUREMENT
    RISK --> STATIC
    GUTEXEC --> LEAF
    MUTATION --> LEAF
    MEASUREMENT --> LEAF
    CLIFAM -.-> SWITCHES
    MUTATION -.-> SWITCHES
    MEASUREMENT -.-> SWITCHES
    CLIFAM -.-> PROOT
    CLIFAM -.-> TIMING
    MUTATION -.-> PROOT
    MUTATION --> TIMING
    COVERAGE --> TIMING
    PROOT -.-> GUTEXEC
    TIMING -.-> GUTEXEC
    FSPROBE -.-> GUTEXEC
```

读图：入口层共 12 个模块——`cli.py` 加 11 个 `cli_*`（共享底座 `cli_envelope`、`cli_preflight` 与 9 个命令 handler，逐个契约见 [module-map.md](module-map.md) 第 2.2 节）——只做参数解析与信封组装；业务域各自实现判定；凡是需要拉起 Godot 的业务域都经 `gutexec`；`gutexec` 只依赖标准库与 `digest`。图中的实线是模块级 import（除 `cli_mutation_targets` 对 `mutation`、`cli_preflight` 对 `gutexec` 两处外，入口层对业务域与 `gutexec` 的依赖是函数内延迟 import，用虚线表示）。`attrmap` 是独立地图共享域，维护编排调用 `measurement` 的公开测量接口；`measurement → mutation` 与 `measurement → attrmap` 均为 0。`coverlink` 只保留中立投影与缓存，`map_facts` 与 `toolchain_face` 承载共享事实和新鲜度；它们不属于 [module-map.md](module-map.md) 第 3.1 节的零内部依赖叶。完整依赖矩阵见 [module-map.md](module-map.md)。`projectroot.py`、`timing.py`、`fsprobe.py` 是准叶模块；`run_switches.py` 是带进程内旗标开关会话槽的中立叶，入口层、`mutation` 与 `measurement` 都在函数内延迟导入它（通道见 [module-map.md](module-map.md) 第 4.1 节）。

### 2.1 一级入口到源码包

| 入口 | 处理器 | 实现落点 |
|---|---|---|
| `gqt gherkin compile`、`run`、`mutate` | `cli_gherkin.cmd_gherkin` | `gherkin/`：`addon`、`compile`、`suite`、`run`、`mutate_runner` |
| `gqt mutation` | `cli_mutation.cmd_mutation`（门控同模块） | `mutation/`：`executor`、`runner`、`planning`、`truth_select`、`prefilter`；地图接口在 `attrmap/` |
| `gqt measure suite` | `cli_measure_run.cmd_measure_suite` | `measurement/recipe.py` |
| `gqt measure scope` | `cli_measure_static.cmd_measure_scope` | `measurement/classify.py` |
| `gqt measure run` | `cli_measure_run.cmd_measure_run` | `measurement/orchestrator.py`，配 `arms`、`increment`、`attribution` |
| `gqt measure diagnose` | `cli_measure_run.cmd_measure_diagnose` | `measurement/diagnose.py` |
| `gqt measure map-update` | `cli_measure_map.cmd_measure_map_update` | `attrmap/map_contract.py` |
| `gqt measure coverage` | `cli_measure_coverage.cmd_measure_coverage` | `coverage/runner.py` 与 `coverage/mapping.py`（行级映射投影，读视图经 `attrmap.map_read.view`） |
| `gqt measure complexity` | `cli_measure_static.cmd_measure_complexity` | `complexity/gate.py` |
| `gqt measure arch` | `cli_measure_static.cmd_measure_arch` | `arch/gate.py` |
| `gqt measure parity` | `cli_measure_static.cmd_measure_parity` | `complexity/parity.py`，快照经 `registry/snapshot.py` |
| `gqt measure registry-diff` | `cli_measure_static.cmd_measure_registry_diff` | `registry/snapshot.py` |
| `gqt measure risk` | `cli_measure_risk.cmd_measure_risk` | `risk/shadow.py` |
| `gqt gut run` | `gutrun.cmd_gut_run` | `gutrun.py`，执行经 `gutexec/` |
| `gqt doctor` | `doctor.cmd_doctor` | `doctor.py` |

依据：`grep -nE 'set_defaults\(func=' src/godot_qa_toolkit/cli.py` 与各 `cmd_*` 的定义位置（`grep -nE '^def cmd_' src/godot_qa_toolkit/cli*.py`，核对基准 2026-12-23，`8330e037`），以及各 `cmd_*` 内的延迟 import。

### 2.2 归属地图连接的主数据流

归属地图（`.qa-cache/attribution-map.json`）是测量、变异与风险等域的连接点：`attrmap` 负责地图维护编排，`measurement` 提供测量执行，消费方经公开只读接口取数。

```mermaid
flowchart LR
    REFRESH["attrmap/map_contract：status 与 refresh"] --> BUILD["attrmap/map_generate → measurement：测量执行"]
    BUILD --> MAP[(".qa-cache/attribution-map.json")]
    BUILD --> LEDGER[(".qa-cache/ledger-v1：账本（有账本时的事实源）")]
    LEDGER -->|记录全 fresh| MAP
    MAP --> VIEW["attrmap：只读视图与查询面"]
    VIEW --> SELECT["mutation 选面：按位点行取测试集"]
    VIEW --> BASE["mutation 判定基线：逐测试 verdict 表"]
    VIEW --> PREFILTER["mutation/prefilter：coverage 前置过滤"]
    VIEW --> COVPROJ["coverage 投影：measure coverage"]
    VIEW --> RISKIN["risk：CRAP 的覆盖输入"]
```

读图：`attrmap/map_contract.py` 的 `refresh` 串行化地图写入，`attrmap/map_generate.py` 经公开接口调用 `measurement` 完成测量执行；各消费面从地图域的只读视图或查询面取数，不自行解析地图 JSON。有账本时测量产物先逐记录写入 `.qa-cache/ledger-v1/`，兼容图是记录全 fresh 时导出的投影，读门只看逐记录判据；账本链路见 [ledger.md](ledger.md)。各制品的写入方、读取方与失效锚点见 [artifacts-and-cache.md](artifacts-and-cache.md)。

### 2.3 业务包内按职责拆出的模块

原模块保留公开入口；搬走的名字经模块级静态再导出，或经模块级 `__getattr__` 转发（`measurement/arms.py`、`mutation/runner.py`、`gutexec/engine.py` 三个原模块），仍可从原模块取到。定义处如下（2027-01-01 源码 `f33bd1a4`）：

| 新模块 | 职责 |
|---|---|
| `measurement/increment_baseline.py` | 增量基线读取、两臂与行事实归并、身份规范化与删除面家族态（原模块 `increment.py`） |
| `measurement/increment_verdict.py` | 重跑执行分桶、逐脚本与 gherkin 的 verdict 重算、计划 verdict 归并（原模块 `increment.py`） |
| `measurement/increment_rerun.py` | 续跑面裁剪、gherkin 腿执行与续跑节、产物差分 `diff_artifacts`（原模块 `increment.py`） |
| `measurement/arms_exec.py` | 臂执行链（`_arm_stage`、`_arm_fanout`、`_arm_execute`、`_arm_readback`）与分片扫描（原模块 `arms.py`） |
| `measurement/arms_gate.py` | 臂门控判定、对账、懒基线并入与证据、结果装配（原模块 `arms.py`） |
| `measurement/attribution_map.py` | 行事实与派生视图、lane 计数、臂级 payload 与 `build_attribution_map`（原模块 `attribution.py`） |
| `measurement/attribution_verdict.py` | 两臂 red 收集、身份碰撞与唯一判定、`_test_verdict_table`（原模块 `attribution.py`） |
| `measurement/orchestrator_report.py` | failures、intolerant、union、crap、coverage-semantics 各报告节与 `_assemble_report`（原模块 `orchestrator.py`） |
| `mutation/runner_plan.py` | 执行计划、卡尺提前、基线循环与逐 mutant 循环（原模块 `runner.py`） |
| `mutation/runner_batch.py` | 批次编排、`run_mutation`、基线健康前置与 `_record_eta_actual`（原模块 `runner.py`） |
| `mutation/planning_baseline.py` | 共享基线、farm 槽位预备与基线预跑（原模块 `planning.py`） |
| `mutation/planning_lines.py` | 行映射集、分区、行级与函数级分片（原模块 `planning.py`） |
| `mutation/reporting_plan.py` | 执行计划与计划元数据披露、`validate_plan`（原模块 `reporting.py`） |
| `mutation/reporting_worker.py` | worker 腿分类 `classify_worker_leg`（原模块 `reporting.py`） |
| `mutation/equivalent_ledger.py` | 项目等价账本的加载、条目校验、位点匹配与有效性判定（原模块 `equivalent.py`） |
| `mutation/identity_certificate.py` | 击杀证书的构建与校验、killer 闭包与依赖闭包哈希、动态调用判定（原模块 `identity.py`） |
| `gherkin/mutate_ir.py` | 变异 IR、mutant 轮执行链失真与 kill 归因判定、测试流计数、豁免记账、豁免收口与基线失败两类合同（原模块 `mutate_runner.py`） |
| `gherkin/mutate_worker.py` | worker 逐轮细节：读行超时、verdict 归一、轮异常归类（原模块 `mutate_runner.py`） |
| `gutexec/paths.py` | 二进制定位与可执行性校验：`GQT_GODOT_BIN` 常量与入槽解析、shebang 与 ELF 探测、`godot_project_path`（原模块 `engine.py`，见 [gutexec.md](gutexec.md) 第 2 节） |
| `gutexec/godot_bin_slot.py` | Godot 二进制覆盖值的进程内会话槽：注入、取值、子进程环境并入与分片装载恢复，不写进程环境变量；所有权与读写者见 [module-map.md](module-map.md) 第 4.1 节 |
| `gutexec/isolation.py` | 临时文件登记表、`make_user_dir` 与 pid 标记目录清扫（原模块 `engine.py`，见 [gutexec.md](gutexec.md) 第 2 节） |

## 3. 依赖与红线

全局成立五条，展开与逐条依据见 [module-map.md](module-map.md) 第 3 节；入口层与跨域边界的 L1–L10、D1–D5 约定门逐条判定统一见 [testing-lint.md](../engineering/testing-lint.md)。

| 红线 | 守卫它的测试 | 依据 |
|---|---|---|
| Godot 进程只由 `gutexec/engine.py` 创建 | `tests/unit/lint_rules_see1658_s8.py`（S8） | `S8_ALLOWED_FILE`；豁免清单为空 |
| `gutexec` 不 import 任何业务包 | `tests/unit/lint_rules_see1771.py`（D1），由 `tests/unit/test_atomization_lint_see1771.py` 执行 | 模块级与函数内延迟 import 同查；只允许标准库、包内子模块与 `digest` |
| 中立叶模块不依赖包内任何其它模块 | `tests/unit/lint_rules_see1771.py`（D2），由 `tests/unit/test_atomization_lint_see1771.py` 执行 | 九个零内部依赖叶，含 `gdtoolkit_compat.py`、`run_switches.py`、`stagetiming.py` |
| 入口层只做参数解析与信封组装，业务判定归业务域 | `tests/unit/lint_rules_see1772.py`（L4–L10；语义残余保持文档约束） | 入口层 12 个模块的一句话契约见 [module-map.md](module-map.md) 第 2.2 节 |
| 业务域不得导入入口层（`cli` 与 `cli_*` 家族） | `tests/unit/lint_rules_see1772.py`（L10） | 扫描域为八个业务域包的全部模块，含函数内延迟导入 |

## 4. 关键状态与副作用

gqt 在被测项目里只写 `.qa-cache/` 与少数几个具名位置，真实源码树在变异与测量期间不落任何改动。全部读写目标、生命周期与清理方式登记在 [artifacts-and-cache.md](artifacts-and-cache.md)，对消费方的承诺写在[契约入口](../contract.md)的写入边界一节。

## 5. 设计原则

- **结论机器可判**：工具内不做启发式打分，每个判定都能由输入复现。
- **一个 JSON 契约**：每条命令在 stdout 输出恰好一个 JSON，退出码只有 `0`、`1`、`2` 三种含义。
- **未测量即失败**：不可转换、未扫描、被静默跳过的目标按失败处理。
- **诚实降级**：缓存、锁与续跑存储失效时，降级成显式披露的行为，不给错误答案。
- **有界发现**：显式 `--project-root` 优先；缺省时向上找最近的 `project.godot`，找不到就具名失败，不猜目录布局。
- **具名失败优于静默兜底**：降级、回退、跳过都带具名原因；证明不了的不判为通过。
- **加速不得产生假绿**：复用只加速已证明的结论，未证明的存活结论不进缓存。
- **信息不披露，优化不合法**：每一次跳过、截断、换面都留下机器可查的痕迹。

## 6. 已知限制

- 「入口层只做参数解析与信封组装」的可枚举形态由 L4–L10 守卫，业务判定的语义边界仍靠模块契约与依赖矩阵核对；`gutexec` 零业务依赖与九个中立叶零内部依赖已由 D1/D2 守卫。
- 跨域 SCC=0，由 D4 全 AST 文件级跨域 SCC 零容忍直接扫真实源码守卫（D3 白名单不豁免）；现行口径见 [module-map.md](module-map.md) 第 3.4、5 节。**不得把「跨域无环」误读成全树无环**——单域非平凡分量只单列不判红不钉尺寸。
