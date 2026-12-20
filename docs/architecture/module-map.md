# 模块依赖图与红线（架构现状）

> **源码边界**：`src/godot_qa_toolkit/`（全部顶层包与顶层模块）
> **关联契约**：[契约入口](../contract.md)；未接线模块的消费方语义见其中的「deferred 登记」
> **关联决策**：[ADR-0008](../adr/0008-unified-gutexec-execution-layer-and-gut-run.md)（统一执行层）、[ADR-0009](../adr/0009-command-surface-converges-to-top-level-entries.md)（命令面收敛）、[ADR-0010](../adr/0010-attribution-map-unique-per-project.md)（归属地图项目唯一）、[ADR-0026](../adr/0026-d003-runtime-grammar-override.md)（运行时语法覆盖层）；落点见[文档索引](../README.md)
> **核对基准**：2026-12-21，源码 `967e1781`。本文只写此刻为真的依赖关系，取舍与沿革见关联决策。

## 1. 职责边界

- **负责**：给出实测得到的依赖矩阵、入口层 12 个模块的划分与一句话契约、当前成立且可守卫的依赖红线、共享叶模块清单、延迟导入登记与未接线模块登记。
- **不负责**：分层为什么是这样（归关联决策）；制品读写权（归 [artifacts-and-cache.md](artifacts-and-cache.md)）；入口到源码包的映射（归 [overview.md](overview.md)）。

## 2. 结构与数据流

```mermaid
flowchart TB
    CLI["cli.py"] --> DOCTOR["doctor.py"]
    CLI --> GUTRUN["gutrun.py"]
    CLI --> ENVELOPE["cli_envelope.py"]
    CLI --> PREFLIGHT["cli_preflight.py"]
    CLI --> H7["7 个命令 handler：cli_gherkin · cli_mutation ·<br/>cli_measure_static · cli_measure_run ·<br/>cli_measure_coverage · cli_measure_map · cli_measure_risk"]
    CLI --> TARGETS["cli_mutation_targets.py"]
    CLI --> MRUN["cli_mutation_run.py"]
    H7 --> ENVELOPE
    H7 --> PREFLIGHT
    TARGETS --> ENVELOPE
    PREFLIGHT --> ENVELOPE
    PREFLIGHT --> GUTEXEC["gutexec/"]
    TARGETS --> MUTATION["mutation/"]
    H7 -.-> GHERKIN["gherkin/"]
    H7 -.-> MUTATION
    H7 -.-> MEASUREMENT["measurement/"]
    H7 -.-> COVERAGE["coverage/"]
    H7 -.-> RISK["risk/"]
    H7 -.-> STATIC["complexity/ · registry/ · arch/"]
    H7 -.-> GUTEXEC
    H7 -.-> PROOT["projectroot.py"]
    TARGETS -.-> MEASUREMENT
    MRUN -.-> MUTATION
    MRUN -.-> TIMING["timing.py"]
    GUTRUN --> GUTEXEC
    GUTRUN -.-> ENVELOPE
    GUTRUN -.-> PREFLIGHT
    GUTRUN -.-> MEASUREMENT
    GHERKIN --> GUTEXEC
    MUTATION --> GUTEXEC
    MEASUREMENT --> GUTEXEC
    COVERAGE --> GUTEXEC
    MEASUREMENT --> GHERKIN
    MEASUREMENT --> COVERAGE
    COVERAGE --> MUTATION
    MEASUREMENT -.-> MUTATION
    MUTATION -.-> MEASUREMENT
    MUTATION --> TIMING
    RISK --> STATIC
    COVERAGE --> STATIC
    MUTATION --> STATIC
    COMPLEXITY["complexity/"] --> REGISTRY["registry/"]
    ARCH["arch/"] --> COMPLEXITY
    GUTEXEC --> DIGEST["digest.py"]
    MUTATION --> LEAF["其余中立叶模块"]
    MEASUREMENT --> LEAF
    COVERAGE --> LEAF
    PROOT -.-> GUTEXEC
    TIMING -.-> GUTEXEC
    FSPROBE["fsprobe.py（未接线）"] -.-> GUTEXEC
```

读图：实线是模块级 import，虚线是只在函数内出现的延迟 import。`cli.py` 与 11 个 `cli_*` 模块构成入口层：`cli_envelope`（唯一 stdout JSON 写出口）与 `cli_preflight`（四道运行环境门）是仅有的两个共享底座，7 个命令 handler 在模块级导入这两个底座；`cli_mutation_targets` 只导入 `cli_envelope`，并额外在模块级导入 `mutation.target_derivation` 的公开名；`cli_mutation_run` 没有任何包内模块级 import。除这两处模块级导入外，入口层对业务域的依赖全部在函数内延迟 import。`gutrun.py` 模块级依赖 `gutexec`，对两个共享底座与 `measurement.classify` 的取用是延迟导入。

分组节点（H7、STATIC、LEAF）只画到组，组内哪条边属于哪个模块以第 2.1 节矩阵为准。LEAF 是 `digest.py` 之外的中立叶模块（`fileops`、`gd_ast_utils`、`scanwalk`、`source_io`、`grammar_override`、`gdtoolkit_compat`），「谁 import 谁」见第 3.1 节；`cli.py` 与包 init 对 `grammar_override`、`risk` 对 `gdtoolkit_compat` 是模块级导入，其余取用为延迟导入。业务域之间的横向依赖与 `measurement` ↔ `mutation` 的双向延迟导入见矩阵。`projectroot.py`、`timing.py`、`fsprobe.py` 是准叶模块：只有函数内延迟 import，不进第 3.1 节清单；`fsprobe.py` 没有任何 importer，是未接线模块（第 3.3 节）。

### 2.1 依赖矩阵

单元是顶层包或顶层模块。M 表示模块级 import（含也在函数内重复导入的），D 表示只在函数或方法内延迟 import。

| 单元 | M：依赖 | D：依赖 | 出处（M 的发起文件） |
|---|---|---|---|
| `cli.py` | `cli_envelope`、`cli_gherkin`、`cli_measure_coverage`、`cli_measure_map`、`cli_measure_risk`、`cli_measure_run`、`cli_measure_static`、`cli_mutation`、`cli_mutation_run`、`cli_mutation_targets`、`cli_preflight`、`doctor`、`grammar_override`、`gutrun` | `gdtoolkit_compat` | `cli.py` 顶部 import 与再导出块 |
| `cli_envelope.py` | 无 | 无 | 只依赖标准库 |
| `cli_preflight.py` | `cli_envelope`、`gutexec` | `projectroot` | `cli_preflight.py` 顶部的 `from . import cli_envelope` 与 `from .gutexec.engine import detect_binary_kind` |
| `cli_gherkin.py` | `cli_envelope`、`cli_preflight` | `gherkin`、`gutexec` | 顶部 `from . import cli_envelope, cli_preflight`；命令分支的函数内导入 |
| `cli_mutation_targets.py` | `cli_envelope`、`mutation` | `measurement` | 顶部 `from . import cli_envelope` 与 `from .mutation.target_derivation import …`；`measurement.classify` 在 `_scope_universe_or_fail` 内延迟导入 |
| `cli_mutation.py` | `cli_envelope`、`cli_mutation_run`、`cli_mutation_targets`、`cli_preflight` | `gutexec`、`measurement`、`mutation`、`source_io` | 顶部 `from . import cli_preflight, cli_mutation_run, cli_mutation_targets, cli_envelope` |
| `cli_mutation_run.py` | 无 | `mutation`、`timing` | 串行编排与分派的函数内导入 |
| `cli_measure_static.py` | `cli_envelope`、`cli_preflight` | `arch`、`complexity`、`measurement`、`projectroot`、`registry` | 顶部 `from . import cli_envelope, cli_preflight`；五条只读命令的函数内导入 |
| `cli_measure_run.py` | `cli_envelope`、`cli_preflight` | `measurement`、`source_io` | 顶部 `from . import cli_envelope, cli_preflight` |
| `cli_measure_coverage.py` | `cli_envelope`、`cli_preflight` | `coverage`、`gutexec` | 顶部 `from . import cli_envelope, cli_preflight` |
| `cli_measure_map.py` | `cli_envelope`、`cli_preflight` | `measurement`、`mutation` | 顶部 `from . import cli_envelope, cli_preflight` |
| `cli_measure_risk.py` | `cli_envelope`、`cli_preflight`、`source_io` | `measurement`、`mutation`、`risk` | 顶部 `from .source_io import anchor_targets_to_project_root` 与 `from . import cli_envelope, cli_preflight` |
| `gutrun.py` | `gutexec` | `cli_envelope`、`cli_preflight`、`measurement` | `gutrun.py`；`gutexec` 在函数内也重复导入 |
| `doctor.py` | 无 | 无 | — |
| `gherkin/` | `digest`、`gutexec` | `fileops` | `suite.py`（digest）；`addon`、`run`、`suite`、`mutate_runner`（gutexec） |
| `mutation/` | `digest`、`gd_ast_utils`、`grammar_override`、`gutexec`、`registry`、`source_io`、`timing` | `measurement`、`projectroot` | `coverlink`、`truth_select`（digest）；`scopemanifest`（gd_ast_utils）；`executor_impl`、`ops`、`planning`、`runner_dryrun`（grammar_override）；`directdrive`、`host_wait`、`identity`、`killbail`、`reporting`、`runhelp`、`runner`、`runner_dryrun`、`runner_support`、`shadow`、`worker_channel`（gutexec）；`sitefold`（registry）；`executor`、`executor_impl`、`runner`、`runner_dryrun`、`runner_support`（source_io）；`coverlink`、`reporting`、`resume2`、`runhelp`、`runner`（timing） |
| `measurement/` | `coverage`、`digest`、`fileops`、`gherkin`、`grammar_override`、`gutexec` | `gdtoolkit_compat`、`mutation`、`registry`、`risk`、`source_io` | `arms`、`backup`、`diagnose`、`instrument`、`orchestrator`（coverage）；`increment`、`increment_runner`、`instrument`、`orchestrator`、`prepcache`、`recipe`（digest）；`shadowio`（fileops）；`arms`、`diagnose`、`orchestrator`、`recipe`（gherkin）；`arms_stage`、`instrument`（grammar_override）；`classify`、`exclusion_face`、`instrument`、`orchestrator`、`shadowio`（gutexec） |
| `coverage/` | `digest`、`gd_ast_utils`、`gutexec`、`mutation`、`registry`、`timing` | `source_io` | `evidence`、`union`（digest）；`instrument`（gd_ast_utils）；`runner`（gutexec、registry、timing）；`mapping`（mutation） |
| `risk/` | `complexity`、`digest`、`gdtoolkit_compat`、`registry` | `coverage`、`grammar_override`、`mutation`、`source_io` | `identity`（complexity、gdtoolkit_compat、registry）；`map_measure`、`shadow`（digest） |
| `complexity/` | `grammar_override`、`registry` | `scanwalk`、`source_io` | `parity.py` 到 `registry.functions` 与 `grammar_override` |
| `registry/` | `complexity`、`digest`、`gd_ast_utils`、`grammar_override` | 无 | `functions.py` 到 `complexity.gd_ast_oracle` 与 `grammar_override` |
| `arch/` | `complexity` | `scanwalk` | `collector.py` 到 `complexity.convert_errors` |
| `gutexec/` | `digest` | 无 | `_prewarm.py` |
| `__init__.py`（包 init） | `grammar_override` | 无 | 包导入即安装运行时语法覆盖层（`grammar_override.install()`，gdtoolkit 缺席即跳过） |
| `grammar_override.py` | 无 | 无 | — |
| `gdtoolkit_compat.py` | 无 | 无 | 只依赖标准库与第三方 |
| `projectroot.py` | 无 | `gutexec` | 延迟到 `gutexec`（`require_import_cache`）与 `gutexec.engine` |
| `timing.py` | 无 | `gutexec` | 延迟到 `gutexec.engine` |
| `fsprobe.py` | 无 | `gutexec` | 延迟到 `gutexec.engine`（模块未接线） |

矩阵里没有出现的 `digest.py`、`fileops.py`、`gd_ast_utils.py`、`scanwalk.py`、`source_io.py` 五个模块，M 与 D 都是空；矩阵内的 `cli_envelope.py`、`doctor.py`、`grammar_override.py`、`gdtoolkit_compat.py` 同样 M 与 D 皆空（只依赖标准库与第三方）。依据：AST import 扫描，2026-12-21，`967e1781`（解析每个 `.py` 的 `import` 与 `from … import`，相对 import 解析到单元，标准库与第三方不计入，不引入业务代码）。

`complexity` 与 `registry` 互相依赖，但发生在不同文件上：`complexity/parity.py` 在模块级导入 `registry.functions`，`registry/functions.py` 在模块级导入 `complexity.gd_ast_oracle`；两个文件之间没有直接的循环。

`arch` 模块级依赖 `complexity`：`arch/collector.py` 只取 `complexity.convert_errors` 的转换失败分类，`complexity` 不反向依赖 `arch`。包内各域对 `grammar_override` 的依赖都只是取 `GrammarDriftError` 这一个异常类，机制见 [ADR-0026](../adr/0026-d003-runtime-grammar-override.md)。

### 2.2 入口层模块划分（12 个）

入口层 = `cli.py` + 11 个 `cli_*` 模块；`gutrun.py` 同属入口层但不在家族内。拆分按职责而不是按行数：每个模块有一句能被 lint 或钉点检查的契约，模块名与实际行为一致（会拉起 Godot 的不叫 static，同时管串行与并行的叫 run 而不是 serial）。

| 模块 | 一句话契约 | 边界要点 |
|---|---|---|
| `cli.py` | 一级入口注册与分发：`build_parser`、`main`、`_add_godot_bin_arg`、`_drift_tool_name`、`_CLI_PROC_ENV_KEYS` | 只定义这 5 个入口名，其余一律同名再导出且与定义模块同一对象（L7）；给既有测试 patch 点留的再导出面是过渡 seam |
| `cli_envelope.py` | 家族唯一 stdout JSON 写出口与规范失败信封；兼 JSON 输入装载与报告落盘、未命中排除提示 | 顶层名字 8 个被 L8 钉死：`_emit`、`emit_error`、`_error_envelope`、`_usage_exit`、`_emit_godot_unavailable`、`read_json_document`、`write_json_report`、`print_unmatched_exclusions` |
| `cli_preflight.py` | 四道运行环境门：godot-bin 覆盖、启动校验、项目根解析、导入引导 | 顶层名字 4 个被 L8 钉死：`_godot_bin_ready`、`_apply_godot_bin_or_contract`、`_resolve_project_root_or_contract`、`_bootstrap_import_or_contract` |
| `cli_gherkin.py` | `gherkin` 的 compile/run/mutate 三分支入口 | 单消费者辅助 `_gherkin_import_cache_gate` 住本模块，不上收到共享底座 |
| `cli_mutation_targets.py` | mutation 目标集推导入口壳：`<file>#<lines>` 卡尺解析、positionals 归一、零目标 dry-run plan、target hint | git 目标派生委托 `mutation.target_derivation` 公开名；`measurement.classify` 经注入的 provider 延迟取用 |
| `cli_mutation.py` | `mutation` 命令流：P1 准备门、plan 门、入口门控、mapping face、失败信封与披露、`cmd_mutation` | 目标推导经 `cli_mutation_targets`、执行经 `cli_mutation_run`，门梯文案不另写一份 |
| `cli_mutation_run.py` | `mutation` 的执行：串行与并行分派、串行编排、旗标归一 | 无包内模块级 import；`mutation` 与 `timing` 全部延迟导入 |
| `cli_measure_static.py` | 不拉起 Godot 的五条只读命令：`arch`、`complexity`、`parity`、`registry-diff`、`scope` | 禁入 `gutexec`/`coverage`/`mutation`，域与装载白名单由 L5 钉住 |
| `cli_measure_run.py` | 测量配方一族：`suite` 生成配方（含一次 `godot --version` 探测），`run` 与 `diagnose` 消费配方并拉起测量 | 目标枚举 `_gd_targets_under_roots` 归此；run 与 diagnose 门序各自保留，不抽公共前置段 |
| `cli_measure_coverage.py` | `measure coverage` 单命令 | 门梯独有（先 godot-bin，Godot 就绪才做导入引导，单文件目标）；`_lark_unexpected_input` 归此 |
| `cli_measure_map.py` | `measure map-update` 单命令 | 契约 `refresh` 的薄适配，不带路径参数 |
| `cli_measure_risk.py` | `measure risk` 单命令 | 目标路径与全集预检、性能输入装载、地图预热、报告持久化与错误门 |

分组规则（新增、改名或删除入口模块时照此归位，并同一提交更新本表、流程图与依赖矩阵）：

1. 输入契约相同的命令放在同一个模块；门梯独有的命令单独成模块（`cli_measure_coverage` 因此只有约 100 行也独立）。
2. 只有一条命令用得到的助手，住在那条命令的模块里，不上收到共享模块。
3. 共享底座只有 `cli_envelope` 与 `cli_preflight` 两个，各自的顶层名字被 L8 钉死；要加名字必须先改钉点。
4. 拆分不按行数硬拆函数：函数长度不做 lint，函数复杂度由既有 CRAP 检查承担；单文件 <800 行由 L3 承担。
5. 允许保留重复实现的边界：对外契约冻结面（旗标、JSON 键、退出码、门序文案）优先于去重，不为消除少量相似代码引入跨域抽象；入口层只调用领域公开入口，不复制业务判定。

## 3. 依赖与红线

红线只列当前代码里成立的条目。守卫它的测试写测试文件；没有测试的标「未守卫」。

| 红线 | 允许依赖 | 严禁依赖 | 依据 |
|---|---|---|---|
| Godot 进程只由 `gutexec/engine.py` 创建 | 标准库 | 任何其它文件里的进程创建 | `tests/unit/lint_rules_see1658_s8.py`（S8）：放行文件只有 `src/godot_qa_toolkit/gutexec/engine.py`，具名豁免清单为空；由 `tests/unit/test_atomization_lint_s8_see1704.py` 执行 |
| `gutexec` 不 import 业务包 | 标准库与 `digest` | `mutation`、`measurement`、`gherkin`、`coverage`、`risk`、`registry`、`complexity`、`arch` 与入口层 | 未守卫；实测 `gutexec/` 内唯一的包内 import 是 `_prewarm.py` 的 `from ..digest import sha256_file` |
| 中立叶模块零内部依赖 | 标准库与第三方 | 包内任何其它模块 | 未守卫；实测七个模块没有任何包内 import（含 `gdtoolkit_compat.py`） |
| 入口层只做参数解析与信封组装，业务判定归业务域 | 业务域公开入口、两个共享底座 | 入口层定义业务判定、复制领域逻辑 | 部分未守卫；机器面由 L4（信封单写出口）、L9（不得导入业务域私有名）与 L5/L7（静态域白名单、入口纯度）共同约束，业务判定的落点由 §2.2 的模块契约与 §2.1 矩阵核对 |
| 业务域不得导入入口层 | 业务域公开名、共享叶、标准库 | `cli` 与 `cli_*` 家族（模块级与函数内延迟导入都禁） | `tests/unit/lint_rules_see1772.py`（L10）：扫描域为八个业务域包的全部 Python 模块，含包内子层；由 `tests/unit/test_atomization_lint_see1772.py` 执行 |

没有被测试守卫的条目靠例行维护里的手工自检维持：改完 import 之后重跑一次 AST import 扫描，对照第 2.1 节的矩阵。

另有十条 lint 守卫的约定门（非依赖红线）。规则实现统一在 `tests/unit/lint_rules_see1772.py`；真实树正门与规则负对照在 `tests/unit/test_atomization_lint_see1772.py`，L9 的导入写法矩阵与 L4/L5 的形态判别在 `tests/unit/test_atomization_lint_forms_see1772.py`；`CLI_SPLIT_MAP` 拆分蓝图与再导出钉点在 `tests/unit/test_see1772_cli_split_pins.py`（蓝图钉，不属 lint 用例）。

| 门 | 判定 | 扫描域 |
|---|---|---|
| L1 `__all__` 私有名门 | `__all__` 不得含下划线私有名（Assign / AnnAssign / AugAssign） | `src/` 全树 Python 模块的模块级 `__all__` 赋值 |
| L2 静态扫描原语单源门 | 项目源枚举、排除集、autoload 解析、preload/load 与 class_name 判定、注释/串剥除只在 `mutation/gdscan.py` 定义；`plancheck` 三条具名豁免恰好命中一次 | `src/godot_qa_toolkit/mutation/` 包内（跨域同义面——scanwalk、coverage/instrument、measurement/classify、gutexec 槽克隆排除集——不在本门，跨域收敛归 SEE-1771） |
| L3 文件长度门 | 单文件 <800 行：存量超线以 (file, 行数) 基线登记（26 条，只摘不增），新增超线、基线内变长、文件降回线内或删除后条目未摘各即红 | `src/` 与 `tests/` 全树 Python 文件（splitlines 计数） |
| L4 信封单写出口 | 家族内只有 `cli_envelope` 直接写 stdout：`json.dump`、`print(json.dumps)`、`sys.stdout.write/writelines`（含别名与 from-import）即红；写 stderr 的提示不在限制内 | `cli.py` 与 11 个 `cli_*` 模块 |
| L5 静态命令不拉起 Godot | 禁入 `gutexec`/`coverage`/`mutation`；经 `cli_preflight` 只允许 `_resolve_project_root_or_contract`；域白名单为 `arch`/`complexity`/`registry`/`measurement.classify`/`projectroot`/`scanwalk`/`source_io`，超名单即红 | `cli_measure_static.py`（模块级与函数内延迟导入都查） |
| L6 兄弟导入形态 | 只准「导入模块、调用时取属性」：禁止模块级 `from .cli_x import 名字`；任何层级不得导入 `cli` 本身；模块级导入图无环 | `cli.py` 之外的 11 个 `cli_*` 模块 |
| L7 入口纯度 | `cli.py` 顶层只定义 `build_parser`、`main`、`_add_godot_bin_arg`、`_drift_tool_name`、`_CLI_PROC_ENV_KEYS`，其余一律再导出 | `cli.py` |
| L8 驻留清单 | `cli_envelope` 的 8 个顶层名、`cli_preflight` 的 4 个顶层名精确钉死，多一个少一个都红 | 两个共享底座模块 |
| L9 入口不得依赖业务域私有名 | import 语句或任意深度点链访问业务域下划线私有名即红（绝对与相对写法、含包级别名；无别名 import 的中间段不算绑定，同名无关变量与相似包名不判），基线为空 | `cli.py`、`cli_*.py`、`gutrun.py` |
| L10 业务域不得导入入口层 | 任一 import 指向 `cli` 或 `cli_*` 家族即红，含包内子层、模块级与函数内延迟导入 | 八个业务域包（mutation、measurement、gherkin、coverage、risk、registry、complexity、arch）全部 Python 模块 |

豁免与基线条目增删须与代码同一提交。函数长度不做 lint、不以行数为由硬拆函数——函数复杂度由既有 CRAP 检查承担（Owner 2026-12-20 裁决）。

业务域之间没有「不得互调」的红线：当前代码里业务域互相依赖（见矩阵），这是事实而不是违规。

### 3.1 共享叶模块清单

| 模块 | 提供什么 | 被谁 import |
|---|---|---|
| `digest.py` | 规范化 JSON、文本与文件的 sha256 摘要 | `gutexec`、`gherkin`、`mutation`、`measurement`、`coverage`、`registry`、`risk`（均模块级） |
| `gd_ast_utils.py` | 子树内最后一个叶子 token 的行号 | `mutation`、`coverage`、`registry`（均模块级） |
| `scanwalk.py` | 静态扫描命令共用的目录枚举与剪枝 | `complexity`（延迟）、`arch`（延迟） |
| `source_io.py` | 源码路径锚定与读文件，读失败按文件隔离 | `mutation`、`cli_measure_risk`（模块级）；`complexity`、`coverage`、`risk`、`measurement`、`cli_measure_run`、`cli_mutation`（延迟） |
| `fileops.py` | 临时目录的统一删除阶梯 | `measurement`（模块级）、`gherkin`（延迟） |
| `grammar_override.py` | 运行时语法覆盖层：包 init 幂等挂 `gdtoolkit.parser.parser.Parser._get_parser` 类级 wrap，只对 `gdscript.lark` 注入字符串键 Lua 字典规则，锚点漂移抛 `GrammarDriftError` | `__init__.py`（包 init）、`cli.py`、`complexity`、`mutation`、`measurement`、`registry`（以上模块级）；`complexity.convert_errors`、`risk`（延迟）。模块级不依赖包内任何模块，`gdtoolkit` 与 `lark` 只在函数内导入；落盘的补丁语法文件登记在 [artifacts-and-cache.md](artifacts-and-cache.md) |
| `gdtoolkit_compat.py` | gdtoolkit 语法缓存目录的并发预热：`ensure_parser_cache_dir` 以 `exist_ok=True` 预热并包裹 `parse()` 调用点，消除同 HOME 多进程首次解析的建目录竞争 | `risk`（模块级）；`measurement`、`cli.py`（延迟）。模块级不依赖包内任何模块，`gdtoolkit` 只在函数内导入 |

新增一个零内部依赖的模块时，把它加进本表与第 2.1 节的矩阵。

### 3.2 延迟导入与延迟依赖登记

延迟 import 决定加载期的依赖方向，也是最小安装环境能否启动 CLI 的前提。

| 延迟方 | 延迟导入 | 作用 |
|---|---|---|
| `cli.py` 与 11 个 `cli_*` 模块 | 各业务域（`gherkin`、`mutation`、`measurement`、`coverage`、`risk`、`complexity`、`registry`、`arch`、`gutexec`、`timing`、`projectroot`、`source_io`、`gdtoolkit_compat`） | `cli.py` 模块级只导入 11 个 `cli_*` 模块与 `doctor`/`grammar_override`/`gutrun`；域判定在 handler 被调用时才加载对应业务包——没有 gdtoolkit 的最小环境也能启动 CLI。例外两处模块级导入：`cli_mutation_targets` 到 `mutation.target_derivation`、`cli_preflight` 到 `gutexec.engine` |
| `__init__.py`（包 init） | `grammar_override`（安装只吞 `ImportError`） | 任何 gqt 模块被导入都先装上运行时语法覆盖层；gdtoolkit 缺席即跳过，CLI 照常启动 |
| `complexity`（`convert_errors.py`）、`risk`（`identity.py`） | `grammar_override` | 取 `GrammarDriftError`，放在兜底的 `except` 之前具名上抛 |
| `measurement` ↔ `mutation` | 互相都只在函数内导入 | 避免两个包在加载期形成循环 |
| `gutrun.py` | `cli_envelope`（`_emit` 等输出辅助，晚绑定）、`cli_preflight`（运行环境门）、`measurement.classify` | 处理器只在执行时取用 |
| `projectroot.py` | `gutexec`（`require_import_cache` 取导入缓存判据）、`gutexec.engine` | 首次导入引导只在需要时拉引擎 |
| `timing.py` | `gutexec.engine`（二进制类型探测） | 生成二进制类型标签时才用 |
| `coverage` | `source_io`、`mutation.map_contract`、`mutation.coverlink` | 续新与投影在选面解析后才发生 |
| `risk` | `coverage`、`mutation`、`source_io` | 风险测量按需调用覆盖投影 |
| `arch`、`complexity` | `scanwalk`、`source_io` | 枚举与读文件在扫描时才加载 |

入口层对业务域「何时导入」没有专项测试守卫（未守卫）：L9/L10 守的是导入的内容与方向，不守着什么时机导入。依据：AST import 扫描，2026-12-21，`967e1781`。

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
| 入口层模块契约表（第 2.2 节） | 新增、改名、删除入口模块；模块职责或共享底座顶层名字变化 | 更新契约表与分组规则对应条目；共享底座加名字先改 L8 钉点 |
| 共享叶模块清单（第 3.1 节） | 新增零内部依赖的模块，或给叶模块加了包内 import | 加进或移出清单；移出后它不再是中立叶模块 |
| 延迟导入登记（第 3.2 节） | 延迟 import 改成模块级，或反过来 | 更新登记；改成模块级前先确认不形成加载期循环 |
| 未接线模块登记表（第 3.3 节） | 引入未接线模块，或接线、删除 | 更新登记表，并同步契约入口的「deferred 登记」 |
| 环境变量开关通道（第 4.1 节） | 新增或删除一个经环境变量传给域模块的旗标，或改了域读点 | 更新第 4.1 节，并核对 `cli.py` 的 `_CLI_PROC_ENV_KEYS` |

### 4.1 旗标经进程环境变量传给域模块（SEE-1768 A3；SEE-1773 A3 结构化）

mutation 的三个 CLI 旗标开关（`--check-baseline` / `--intolerant-tests` / `--fail-on-red-baseline`）自 SEE-1773 起不再写进程环境变量：`cli_mutation.cmd_mutation` 在入口门后把旗标构造为 `run_switches.RunSwitches` 注入会话槽，命令出口 `finally` 复位；域消费点经 `session_*` 取值 helper 读槽，None（旗标未给）回退读环境变量——用户从 shell 设置与测试注入的用户配置面保留，行为与改前一致。新增这类开关时改 `RunSwitches` 字段、`cmd_mutation` 注入与域消费点三处；`os.environ` 的新写点必须登记进 `_CLI_PROC_ENV_KEYS`（lint E1，`tests/unit/lint_rules_see1773.py` 强制双向一致）。

| 开关 | src 写点 | 域读点 | 恢复 |
|---|---|---|---|
| `GQT_MUTATION_CHECK_BASELINE`（`--check-baseline`） | 无（SEE-1773 起经 run_switches 会话槽） | `mutation/runner_dryrun.py::_check_baseline_requested`（会话槽优先；env 回退，常量定义在 `mutation/runner_support.py`） | 无需（src 零写点；原两处写点与两处恢复已随 SEE-1773 摘除） |
| `GQT_MEASUREMENT_INTOLERANT_TESTS`（`--intolerant-tests`） | 无（同上） | `mutation/truth_select.py::_intolerant_tests_config`（会话槽优先；env 回退） | 无需（同上） |
| `GQT_MEASUREMENT_FAIL_ON_RED_BASELINE`（`--fail-on-red-baseline`） | 无（同上） | `measurement/orchestrator.py::fail_on_red_baseline`（会话槽优先；env 回退） | 无需（同上；原 `_run_mutation_serial` 局部恢复已摘除，恢复不对称问题随之消失） |
| `GQT_GODOT_BIN`（`--godot-bin`） | `gutexec/engine.py::apply_godot_bin_override` 与 `resolve_env_godot_bin_relative`，由 `cli_preflight.py::_apply_godot_bin_or_contract` 调用 | `gutexec/engine.py` 的二进制解析链、`measurement/recipe.py`、`mutation/truth_select.py` 的新鲜度缓存键 | `_CLI_PROC_ENV_KEYS`（lint E1 登记） |
| `GQT_ATTRIBUTION_MAP_MODE` | `cli.py` 不写，只来自调用方的环境 | `mutation/truth_select.py::mode` | 列在 `_CLI_PROC_ENV_KEYS` 里（lint E1 防御性恢复登记 `_DEFENSIVE_RESTORE_KEYS`） |

会话槽所有权（`run_switches._ACTIVE_SWITCHES`）：写者 `cli_mutation.cmd_mutation`（set/finally reset）；读者 `mutation.runner_dryrun`、`mutation.truth_select`、`measurement.orchestrator` 三处消费点；`run_switches` 是顶层共享模块（零包内依赖），不新增业务域间依赖边。

依据：`grep -rn` 各开关名在 `src/` 的命中（2026-12-21，`843a30e7` 基线 + SEE-1773 A3 交付）。开关对消费方的语义（取值与优先级）归 [mutation.md](../contracts/mutation.md) 与 [measure-run.md](../contracts/measure-run.md)，本文只登记进程内的传递路径。

## 5. 已知限制

- 红线表里的 `gutexec` 零业务依赖与中立叶零内部依赖两条没有测试守卫；「入口层只做参数解析与信封组装」只有部分机器面（L4/L5/L7/L9），违反未守卫部分不会让任何测试变红。
- 依赖矩阵是按单元统计的，单元内部的循环（例如 `mutation` 包内 `truth_select` 与 `truth_lines` 的互相引用）不在本文范围内；`truth_lines.py` 的模块注释说明了它用函数内导入避免加载期循环。
- `measurement/recipe.py` 会尝试从包根导入 `__version__`，包根没有定义这个属性，取不到时回落为文件内容哈希；这不是一个真实的依赖单元，所以没有进矩阵。
