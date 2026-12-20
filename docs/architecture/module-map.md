# 模块依赖图与红线（架构现状）

> **源码边界**：`src/godot_qa_toolkit/`（全部顶层包与顶层模块）
> **关联契约**：[契约入口](../contract.md)；未接线模块的消费方语义见其中的「deferred 登记」
> **关联决策**：[ADR-0008](../adr/0008-unified-gutexec-execution-layer-and-gut-run.md)（统一执行层）、[ADR-0009](../adr/0009-command-surface-converges-to-top-level-entries.md)（命令面收敛）、[ADR-0010](../adr/0010-attribution-map-unique-per-project.md)（归属地图项目唯一）、[ADR-0026](../adr/0026-d003-runtime-grammar-override.md)（运行时语法覆盖层）；落点见[文档索引](../README.md)
> **核对基准**：2026-12-20，源码 `1523b0e7`（§SPEC-001 拆分与窄返修后）。本文只写此刻为真的依赖关系，取舍与沿革见关联决策。

## 1. 职责边界

- **负责**：给出实测得到的依赖矩阵、当前成立且可守卫的依赖红线、共享叶模块清单、延迟导入登记与未接线模块登记。
- **不负责**：分层为什么是这样（归关联决策）；制品读写权（归 [artifacts-and-cache.md](artifacts-and-cache.md)）；入口到源码包的映射（归 [overview.md](overview.md)）。

## 2. 结构与数据流

```mermaid
flowchart TB
    CLI["cli.py"] --> DOCTOR["doctor.py"]
    CLI --> GUTRUN["gutrun.py"]
    CLI --> CLIFAM["cli_* 域 handler（9 个：cli_support / cli_targets /
    cli_gherkin / cli_mutation / cli_mutation_serial /
    cli_measure / cli_measure_map / cli_measure_run / cli_measure_risk）"]
    CLIFAM -.-> GHERKIN["gherkin/"]
    CLIFAM -.-> MUTATION["mutation/"]
    CLIFAM -.-> MEASUREMENT["measurement/"]
    CLIFAM -.-> COVERAGE["coverage/"]
    CLIFAM -.-> RISK["risk/"]
    CLIFAM -.-> STATIC["complexity/ · registry/ · arch/"]
    CLIFAM -.-> GUTEXEC["gutexec/"]
    GUTRUN --> GUTEXEC["gutexec/"]
    GHERKIN --> GUTEXEC
    MUTATION --> GUTEXEC
    MEASUREMENT --> GUTEXEC
    COVERAGE --> GUTEXEC
    MEASUREMENT --> GHERKIN
    MEASUREMENT --> COVERAGE
    RISK --> MEASUREMENT
    COVERAGE --> MUTATION
    MEASUREMENT -.-> MUTATION
    MUTATION -.-> MEASUREMENT
    GUTEXEC --> DIGEST["digest.py"]
    MUTATION --> LEAF["中立叶模块"]
    MEASUREMENT --> LEAF
    CLIFAM -.-> PROOT["projectroot.py"]
    CLIFAM -.-> TIMING["timing.py"]
    MUTATION -.-> PROOT
    MUTATION --> TIMING
    COVERAGE --> TIMING
    PROOT -.-> GUTEXEC
    PROOT -.-> MUTATION
    TIMING -.-> GUTEXEC
    FSPROBE["fsprobe.py（未接线）"] -.-> GUTEXEC
```

读图：实线是模块级 import，虚线是只在函数内出现的延迟 import。`cli.py` 是入口层（参数解析与分发），命令的业务判定经 `cli_*` 域 handler 家族（SEE-1772 §SPEC-001）延迟触达各业务域。业务域之间有模块级的横向依赖（`measurement` 到 `gherkin` 与 `coverage`，`risk` 到 `measurement`，`coverage` 到 `mutation`）；`measurement` 与 `mutation` 互相依赖，但两个方向都只在函数内延迟 import。箭头只画到包，包内哪个文件发起 import 见下表的「出处」。`projectroot.py`、`timing.py`、`fsprobe.py` 是准叶模块：模块级不依赖包内任何模块，只有函数内的延迟 import，所以不进第 3.1 节的中立叶清单；`fsprobe.py` 没有任何 importer，是未接线模块（第 3.3 节）。

### 2.1 依赖矩阵

单元是顶层包或顶层模块。M 表示模块级 import，D 表示只在函数或方法内延迟 import。

| 单元 | M：依赖 | D：依赖 | 出处（M 的发起文件） |
|---|---|---|---|
| `cli.py` | `cli_gherkin`、`cli_measure`、`cli_measure_map`、`cli_measure_risk`、`cli_measure_run`、`cli_mutation`、`cli_mutation_serial`、`cli_support`、`cli_targets`、`doctor`、`grammar_override`、`gutrun` | `measurement` | `cli.py` 顶部 import 与 §SPEC-001 拆分再导出块 |
| `cli_support.py` | 无 | `gutexec`、`measurement`、`mutation`、`projectroot` | 契约门与信封辅助的函数内导入（GrammarDriftError 导入随 F401 清理移除） |
| `cli_targets.py` | `cli_support` | `measurement`、`mutation` | git 目标推导的函数内导入；共享契约面模块级晚绑定 |
| `cli_gherkin.py` | `cli_support` | `gherkin`、`gutexec` | `cmd_gherkin` 的函数内导入；共享契约面模块级晚绑定 |
| `cli_mutation.py` | `cli_mutation_serial`、`cli_support`、`cli_targets` | `gutexec`、`measurement`、`mutation`、`source_io` | 门控与 `cmd_mutation`；串行编排/目标推导/契约面模块级晚绑定 |
| `cli_mutation_serial.py` | 无 | `mutation`、`timing` | 串行编排的函数内导入（未用 `cli_support` 导入随 F401 清理移除） |
| `cli_measure.py` | `cli_support` | `arch`、`complexity`、`coverage`、`gutexec`、`measurement`、`projectroot`、`registry` | 各面板 handler；契约面模块级晚绑定 |
| `cli_measure_map.py` | `cli_support` | `measurement`、`mutation` | `cmd_measure_map_update`；契约面模块级晚绑定 |
| `cli_measure_run.py` | `cli_support` | `measurement`、`mutation` | measure run 判定与执行；契约面模块级晚绑定 |
| `cli_measure_risk.py` | `cli_support` | `measurement`、`mutation`、`risk` | `cmd_measure_risk`；契约面模块级晚绑定 |
| `gutrun.py` | `gutexec` | `cli_support`、`gutexec`、`measurement` | `gutrun.py`；SEE-1772 拆分后懒导入经 `cli_support` 定义模块 |
| `doctor.py` | 无 | 无 | — |
| `gherkin/` | `digest`、`gutexec` | `fileops` | `suite.py`；`addon`、`run`、`suite`、`mutate_runner` |
| `mutation/` | `digest`、`gd_ast_utils`、`grammar_override`、`gutexec`、`registry`、`source_io`、`timing` | `measurement`、`projectroot` | `truth_select`、`coverlink`、`runner`、`executor` 等；`executor_impl`、`ops`、`planning`、`runner_dryrun` 到 `grammar_override` |
| `measurement/` | `coverage`、`digest`、`fileops`、`gherkin`、`grammar_override`、`gutexec` | `mutation`、`registry`、`risk` | `arms`、`orchestrator`、`increment`、`instrument`、`shadowio`；`arms_stage`、`instrument` 到 `grammar_override` |
| `coverage/` | `digest`、`gd_ast_utils`、`gutexec`、`mutation`、`registry`、`timing` | `source_io` | `mapping`、`runner`、`evidence`、`instrument` |
| `risk/` | `complexity`、`digest`、`measurement`、`registry` | `coverage`、`grammar_override`、`mutation`、`source_io` | `identity`、`shadow`、`map_measure` |
| `complexity/` | `grammar_override`、`registry` | `grammar_override`、`scanwalk`、`source_io` | `parity.py` 到 `registry.functions` 与 `grammar_override` |
| `registry/` | `complexity`、`digest`、`gd_ast_utils`、`grammar_override` | 无 | `functions.py` 到 `complexity.gd_ast_oracle` 与 `grammar_override` |
| `arch/` | `complexity` | `scanwalk` | `collector.py` 到 `complexity.convert_errors` |
| `gutexec/` | `digest` | 无 | `_prewarm.py` |
| `__init__.py`（包 init） | `grammar_override` | 无 | 包导入即安装运行时语法覆盖层（`grammar_override.install()`，gdtoolkit 缺席即跳过） |
| `grammar_override.py` | 无 | 无 | — |
| `projectroot.py` | 无 | `gutexec`、`mutation` | 延迟到 `gutexec.engine` 与 `mutation.shadow` |
| `timing.py` | 无 | `gutexec` | 延迟到 `gutexec.engine` |
| `fsprobe.py` | 无 | `gutexec` | 延迟到 `gutexec.engine`（模块未接线） |

矩阵里没有出现的 `digest.py`、`fileops.py`、`gd_ast_utils.py`、`scanwalk.py`、`source_io.py` 五个模块，M 与 D 都是空。依据：AST import 扫描，2026-12-20，`1523b0e7`（§SPEC-001 拆分与 F401 清理后复扫；解析每个 `.py` 的 `import` 与 `from … import`，相对 import 解析到单元；不引入业务代码）。

`complexity` 与 `registry` 互相依赖，但发生在不同文件上：`complexity/parity.py` 在模块级导入 `registry.functions`，`registry/functions.py` 在模块级导入 `complexity.gd_ast_oracle`；两个文件之间没有直接的循环。

`arch` 模块级依赖 `complexity`：`arch/collector.py` 只取 `complexity.convert_errors` 的转换失败分类，`complexity` 不反向依赖 `arch`。包内各域对 `grammar_override` 的依赖都只是取 `GrammarDriftError` 这一个异常类，机制见 [ADR-0026](../adr/0026-d003-runtime-grammar-override.md)。

## 3. 依赖与红线

红线只列当前代码里成立的三条。守卫它的测试写测试文件；没有测试的标「未守卫」。

| 红线 | 允许依赖 | 严禁依赖 | 依据 |
|---|---|---|---|
| Godot 进程只由 `gutexec/engine.py` 创建 | 标准库 | 任何其它文件里的进程创建 | `tests/unit/lint_rules_see1658_s8.py`（S8）：放行文件只有 `src/godot_qa_toolkit/gutexec/engine.py`，具名豁免清单为空；由 `tests/unit/test_atomization_lint_s8_see1704.py` 执行 |
| `gutexec` 不 import 业务包 | 标准库与 `digest` | `mutation`、`measurement`、`gherkin`、`coverage`、`risk`、`registry`、`complexity`、`arch`、`cli` | 未守卫；实测 `gutexec/` 内唯一的包内 import 是 `_prewarm.py` 的 `from ..digest import sha256_file` |
| 中立叶模块零内部依赖 | 标准库 | 包内任何其它模块 | 未守卫；实测六个模块没有任何包内 import |

没有被测试守卫的两条靠例行维护里的手工自检维持：改完 import 之后重跑一次 AST import 扫描，对照第 2.1 节的矩阵。

另有三条 lint 守卫的约定门（非依赖红线）：`__all__` 不含下划线私有名（src/ 全树扫描）；mutation 包内静态扫描原语只在 `mutation/gdscan.py` 定义（扫描域限 mutation 包，`plancheck` 三条具名豁免；跨域同义面——scanwalk、coverage/instrument、measurement/classify、gutexec 槽克隆排除集——不在本门，跨域收敛归 SEE-1771）；src/ 与 tests/ 全树 Python 单文件 <800 行（§SPEC-005，存量超线以 (file, 行数) 基线登记于 `lint_rules_see1772.py`，新增超线、基线内变长、文件降回线内或删除后条目未摘各即红；基线只摘不增）。守卫：`tests/unit/lint_rules_see1772.py`（L1/L2/L3），由 `tests/unit/test_atomization_lint_see1772.py` 执行；豁免与基线条目增删须与代码同一提交。函数长度不做 lint、不以行数为由硬拆函数——函数复杂度由既有 CRAP 检查承担（Owner 2026-12-20 裁决）。

业务域之间没有「不得互调」的红线：当前代码里业务域互相依赖（见矩阵），这是事实而不是违规。

### 3.1 共享叶模块清单

| 模块 | 提供什么 | 被谁 import |
|---|---|---|
| `digest.py` | 规范化 JSON、文本与文件的 sha256 摘要 | `gutexec`、`gherkin`、`mutation`、`measurement`、`coverage`、`registry`、`risk` |
| `gd_ast_utils.py` | 子树内最后一个叶子 token 的行号 | `mutation`、`coverage`、`registry` |
| `scanwalk.py` | 静态扫描命令共用的目录枚举与剪枝 | `complexity`（延迟）、`arch`（延迟） |
| `source_io.py` | 源码路径锚定与读文件，读失败按文件隔离 | `mutation`、`complexity`、`coverage`、`risk`（后三者延迟） |
| `fileops.py` | 临时目录的统一删除阶梯 | `measurement`、`gherkin`（延迟） |
| `grammar_override.py` | 运行时语法覆盖层：包 init 幂等挂 `gdtoolkit.parser.parser.Parser._get_parser` 类级 wrap，只对 `gdscript.lark` 注入字符串键 Lua 字典规则，锚点漂移抛 `GrammarDriftError` | `__init__.py`（包 init）、`cli.py`、`complexity`、`mutation`、`measurement`、`registry`（以上模块级）；`complexity.convert_errors`、`risk`（延迟）。模块级不依赖包内任何模块，`gdtoolkit` 与 `lark` 只在函数内导入；落盘的补丁语法文件登记在 [artifacts-and-cache.md](artifacts-and-cache.md) |

新增一个零内部依赖的模块时，把它加进本表与第 2.1 节的矩阵。

### 3.2 延迟导入与延迟依赖登记

延迟 import 决定加载期的依赖方向，也是最小安装环境能否启动 CLI 的前提。

| 延迟方 | 延迟导入 | 作用 |
|---|---|---|
| `cli.py` 及 `cli_*` 域 handler（9 个） | 各业务域（`gherkin`、`mutation`、`measurement`、`coverage`、`risk`、`complexity`、`registry`、`arch`、`gutexec`、`timing`、`projectroot`、`source_io`） | `cli.py` 模块级只导入 handler 家族与 `doctor`/`grammar_override`/`gutrun`；域判定在 handler 被调用时才加载对应业务包——没有 gdtoolkit 的最小环境也能启动 CLI |
| `__init__.py`（包 init） | `grammar_override`（安装只吞 `ImportError`） | 任何 gqt 模块被导入都先装上运行时语法覆盖层；gdtoolkit 缺席即跳过，CLI 照常启动 |
| `complexity`（`convert_errors.py`）、`risk`（`identity.py`） | `grammar_override` | 取 `GrammarDriftError`，放在兜底的 `except` 之前具名上抛 |
| `measurement` ↔ `mutation` | 互相都只在函数内导入 | 避免两个包在加载期形成循环 |
| `gutrun.py` | `cli_support`（`_emit` 等输出辅助，经定义模块晚绑定）、`measurement.classify` | 处理器只在执行时取用 |
| `projectroot.py` | `mutation.shadow`（取导入缓存判据）、`gutexec.engine` | 首次导入引导只在需要时拉引擎 |
| `timing.py` | `gutexec.engine`（二进制类型探测） | 生成二进制类型标签时才用 |
| `coverage` | `source_io`、`mutation.map_contract`、`mutation.coverlink` | 续新与投影在选面解析后才发生 |
| `risk` | `coverage`、`mutation`、`source_io` | 风险测量按需调用覆盖投影 |
| `arch`、`complexity` | `scanwalk`、`source_io` | 枚举与读文件在扫描时才加载 |

`cli.py` 的延迟导入目前没有测试守卫（未守卫）。依据：AST import 扫描，2026-12-20，`1523b0e7`。

### 3.3 未接线模块登记表

下面的模块在 `src/` 内没有任何 importer。消费方不得预期它们的输出出现在任一子命令的 `summary` 里，语义以[契约入口](../contract.md)的「deferred 登记」为准。

| 模块 | 当前状态 | 接线触发条件 | 依据 |
|---|---|---|---|
| `fsprobe.py` | 未接线；文件系统探测与启动基线建议，自带一个基线存储路径 `.qa-cache/gqt-fsprobe/`，生产命令不会调用 | mutation 报告链决定采用启动税投影时，把建议值并入报告并在 CLI 层接线 | AST import 扫描：零 importer |
| `mutation/gdself_stats.py` | 未接线；一次性只读统计脚本，只能经 `python -m godot_qa_toolkit.mutation.gdself_stats` 主动执行 | 没有日常接线义务；需要定期量化收益时再评估 | AST import 扫描：零 importer |

新增未接线模块，或者把这里的模块接线、删除，同一提交更新本表。

## 4. 关键状态与副作用

本文登记的是结构，本身不产生读写。各登记表是活页，变化时机如下。

| 登记表 | 什么时候变 | 变了要做什么 |
|---|---|---|
| 依赖矩阵（第 2.1 节） | 新增、删除顶层包或顶层模块；import 方向变化 | 重跑 AST import 扫描，更新矩阵与图 |
| 共享叶模块清单（第 3.1 节） | 新增零内部依赖的模块，或给叶模块加了包内 import | 加进或移出清单；移出后它不再是中立叶模块 |
| 延迟导入登记（第 3.2 节） | 延迟 import 改成模块级，或反过来 | 更新登记；改成模块级前先确认不形成加载期循环 |
| 未接线模块登记表（第 3.3 节） | 引入未接线模块，或接线、删除 | 更新登记表，并同步契约入口的「deferred 登记」 |
| 环境变量开关通道（第 4.1 节） | 新增或删除一个经环境变量传给域模块的旗标，或改了域读点 | 更新第 4.1 节，并核对 `cli.py` 的 `_CLI_PROC_ENV_KEYS` |

### 4.1 旗标经进程环境变量传给域模块（SEE-1768 A3）

入口层（`cli_mutation`/`cli_mutation_serial` 域 handler）的几个旗标不作为参数传给域模块，而是写进进程环境变量，由域模块自己读；`main()` 在一次调用结束时按 `_CLI_PROC_ENV_KEYS` 这份固定清单把环境恢复到调用前。新增这类开关时，写点、域读点与恢复清单三处要一起改；漏登记恢复清单，开关就会泄漏到同进程的下一次调用。

| 开关 | 写点 | 域读点 | 恢复 |
|---|---|---|---|
| `GQT_MUTATION_CHECK_BASELINE`（`--check-baseline`） | `cli_mutation.py::_mutation_entry_gates`、`cli_mutation_serial.py::_run_mutation_serial` | `mutation/runner_dryrun.py::_check_baseline_requested` | `_CLI_PROC_ENV_KEYS`；`_run_mutation_serial` 结束时另恢复一次 |
| `GQT_MEASUREMENT_INTOLERANT_TESTS`（`--intolerant-tests`） | 同上两处 | `mutation/truth_select.py::_intolerant_tests_config` | 同上 |
| `GQT_MEASUREMENT_FAIL_ON_RED_BASELINE`（`--fail-on-red-baseline`） | `cli_mutation_serial.py::_run_mutation_serial` | `measurement/orchestrator.py::fail_on_red_baseline` | 只在 `_run_mutation_serial` 结束时恢复，不在 `_CLI_PROC_ENV_KEYS` 里 |
| `GQT_GODOT_BIN`（`--godot-bin`） | `gutexec/engine.py::apply_godot_bin_override` 与 `resolve_env_godot_bin_relative`，由 `cli_support.py::_apply_godot_bin_or_contract` 调用 | `gutexec/engine.py` 的二进制解析链、`measurement/recipe.py`、`mutation/truth_select.py` 的新鲜度缓存键 | `_CLI_PROC_ENV_KEYS` |
| `GQT_ATTRIBUTION_MAP_MODE` | `cli.py` 不写，只来自调用方的环境 | `mutation/truth_select.py::mode` | 列在 `_CLI_PROC_ENV_KEYS` 里 |

依据：`grep -rn` 各开关名在 `src/` 的命中（2026-12-19，`371fd597`）。开关对消费方的语义（取值与优先级）归 [mutation.md](../contracts/mutation.md) 与 [measure-run.md](../contracts/measure-run.md)，本文只登记进程内的传递路径。

## 5. 已知限制

- 三条红线里有两条没有测试守卫；违反它们不会让任何测试变红。
- 依赖矩阵是按单元统计的，单元内部的循环（例如 `mutation` 包内 `truth_select` 与 `truth_lines` 的互相引用）不在本文范围内；`truth_lines.py` 的模块注释说明了它用函数内导入避免加载期循环。
- `measurement/recipe.py` 会尝试从包根导入 `__version__`，包根没有定义这个属性，取不到时回落为文件内容哈希；这不是一个真实的依赖单元，所以没有进矩阵。
