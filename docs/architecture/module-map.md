# 模块依赖图与红线（架构现状）

> **源码边界**：`src/godot_qa_toolkit/`（全部顶层包与顶层模块）
> **关联契约**：[契约入口](../contract.md)；未接线模块的消费方语义与测试 seam 登记见其中第 3 节
> **关联决策**：[ADR-0008](../adr/0008-unified-gutexec-execution-layer-and-gut-run.md)（统一执行层）、[ADR-0009](../adr/0009-command-surface-converges-to-top-level-entries.md)（命令面收敛）、[ADR-0010](../adr/0010-attribution-map-unique-per-project.md)（归属地图项目唯一）、[ADR-0026](../adr/0026-d003-runtime-grammar-override.md)（运行时语法覆盖层）；落点见[文档索引](../README.md)
> **核对基准**：2026-12-22，源码 `fca2b9cb`。本文只写此刻为真的依赖关系，取舍与沿革见关联决策。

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
    H7 -.-> ATTRMAP["attrmap/"]
    H7 -.-> COVERAGE["coverage/"]
    H7 -.-> RISK["risk/"]
    H7 -.-> STATIC["complexity/ · registry/ · arch/"]
    H7 -.-> GUTEXEC
    H7 -.-> PROOT["projectroot.py"]
    TARGETS -.-> MEASUREMENT
    MRUN -.-> MUTATION
    MRUN -.-> TIMING["timing.py"]
    H7 -.-> SWITCHES["run_switches.py"]
    MUTATION -.-> SWITCHES
    MEASUREMENT -.-> SWITCHES
    GUTRUN --> GUTEXEC
    GUTRUN -.-> ENVELOPE
    GUTRUN -.-> PREFLIGHT
    GUTRUN -.-> MEASUREMENT
    GHERKIN --> GUTEXEC
    MUTATION --> GUTEXEC
    MEASUREMENT --> GUTEXEC
    COVERAGE --> GUTEXEC
    ATTRMAP -.-> GUTEXEC
    MEASUREMENT --> GHERKIN
    MEASUREMENT --> COVERAGE
    COVERAGE --> MUTATION
    MUTATION --> ATTRMAP
    MUTATION -.-> MEASUREMENT
    ATTRMAP -.-> MEASUREMENT
    COVERAGE -.-> ATTRMAP
    MUTATION --> COVERLINK["coverlink.py"]
    ATTRMAP -.-> COVERLINK
    COVERAGE -.-> COVERLINK
    RISK -.-> COVERLINK
    ATTRMAP --> MAPFACTS["map_facts.py"]
    MEASUREMENT --> MAPFACTS
    COVERLINK --> MAPFACTS
    ATTRMAP -.-> TOOLCHAIN["toolchain_face.py"]
    MEASUREMENT -.-> TOOLCHAIN
    COVERLINK -.-> TOOLCHAIN
    TOOLCHAIN -.-> MEASUREMENT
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

读图：实线是模块级 import，虚线是只在函数内出现的延迟 import；分组节点（H7、STATIC、LEAF）只画到组，组内哪条边属于哪个模块以第 2.1 节矩阵为准，中立叶之间谁 import 谁见第 3.1 节。入口层对业务域的依赖都是函数内延迟 import，只有两处模块级例外：`cli_mutation_targets` 到 `mutation.target_derivation`、`cli_preflight` 到 `gutexec`。`attrmap` 持有地图维护编排，测量执行经公开接口延迟调用 `measurement`；`measurement → mutation` 与 `measurement → attrmap` 均为 0。`coverlink` 只保留中立投影与缓存机制，`mutation/prefilter.py` 承接 mutation 专属预筛链；`map_facts` 与 `toolchain_face` 是共享事实/新鲜度模块，不是第 3.1 节定义的零内部依赖叶。`projectroot.py`、`timing.py`、`fsprobe.py` 是准叶模块：只有函数内延迟 import，不进第 3.1 节清单；`fsprobe.py` 没有任何 importer，是未接线模块（第 3.3 节）。`run_switches.py` 是带进程内状态的中立叶，指向它的三条边都是延迟 import（通道见第 4.1 节）；`gutexec/diagnostics_ledger.py` 对读写方的边并入指向 `gutexec/` 的边。

### 2.1 依赖矩阵

单元是顶层包或顶层模块。M 表示模块级 import（含也在函数内重复导入的），D 表示只在函数或方法内延迟 import。

| 单元 | M：依赖 | D：依赖 | 出处（M 的发起文件） |
|---|---|---|---|
| `cli.py` | `cli_envelope`、`cli_gherkin`、`cli_measure_coverage`、`cli_measure_map`、`cli_measure_risk`、`cli_measure_run`、`cli_measure_static`、`cli_mutation`、`cli_mutation_run`、`cli_mutation_targets`、`cli_preflight`、`doctor`、`grammar_override`、`gutrun` | `gdtoolkit_compat` | `cli.py` 顶部 import 与再导出块 |
| `cli_envelope.py` | 无 | 无 | 只依赖标准库 |
| `cli_preflight.py` | `cli_envelope`、`gutexec` | `projectroot` | `cli_preflight.py` 顶部的 `from . import cli_envelope` 与 `from .gutexec.engine import detect_binary_kind` |
| `cli_gherkin.py` | `cli_envelope`、`cli_preflight` | `gherkin`、`gutexec` | 顶部 `from . import cli_envelope, cli_preflight`；命令分支的函数内导入 |
| `cli_mutation_targets.py` | `cli_envelope`、`mutation` | `measurement` | 顶部 `from . import cli_envelope` 与 `from .mutation.target_derivation import …`；`measurement.classify` 在 `_scope_universe_or_fail` 内延迟导入 |
| `cli_mutation.py` | `cli_envelope`、`cli_mutation_run`、`cli_mutation_targets`、`cli_preflight` | `attrmap`、`gutexec`、`map_errors`、`measurement`、`mutation`、`run_switches`、`source_io` | 顶部 `from . import cli_preflight, cli_mutation_run, cli_mutation_targets, cli_envelope` |
| `cli_mutation_run.py` | 无 | `mutation`、`timing` | 串行编排与分派的函数内导入 |
| `cli_measure_static.py` | `cli_envelope`、`cli_preflight` | `arch`、`complexity`、`measurement`、`projectroot`、`registry` | 顶部 `from . import cli_envelope, cli_preflight`；五条只读命令的函数内导入 |
| `cli_measure_run.py` | `cli_envelope`、`cli_preflight` | `measurement`、`source_io` | 顶部 `from . import cli_envelope, cli_preflight` |
| `cli_measure_coverage.py` | `cli_envelope`、`cli_preflight` | `coverage`、`gutexec` | 顶部 `from . import cli_envelope, cli_preflight` |
| `cli_measure_map.py` | `cli_envelope`、`cli_preflight` | `attrmap`、`gutexec`、`map_errors` | 顶部 `from . import cli_envelope, cli_preflight` |
| `cli_measure_risk.py` | `cli_envelope`、`cli_preflight`、`source_io` | `attrmap`、`map_errors`、`measurement`、`mutation`、`risk` | 顶部 `from .source_io import anchor_targets_to_project_root` 与 `from . import cli_envelope, cli_preflight` |
| `gutrun.py` | `gutexec` | `cli_envelope`、`cli_preflight`、`measurement` | `gutrun.py`；`gutexec` 在函数内也重复导入 |
| `doctor.py` | 无 | 无 | — |
| `gherkin/` | `digest`、`gutexec` | `fileops` | `suite.py`（digest）；`addon`、`run`、`suite`、`mutate_runner`（gutexec） |
| `mutation/` | `attrmap`、`coverlink`、`gd_ast_utils`、`gdscan`、`gdself`、`grammar_override`、`gutexec`、`registry`、`source_io`、`stagetiming`、`timing` | `map_errors`、`measurement`、`run_switches`、`test_identity`、`toolchain_face` | 模块级：`truth_select`（attrmap 公开选面查询；新鲜度断言改走 `attrmap.map_fresh`，P3a）、`prefilter`（coverlink 与 `attrmap.map_read.view`，P3d 改道）；延迟：`measurement.classify`/`recipe`（公开接口；P4b 起 mutation/ 全目录对 `measurement.orchestrator` 的跨域 import 为 0）、`toolchain_face`、`test_identity`、`runner_dryrun`→`attrmap.map_status`（`map_preview_state`，P3c 改道）、`runner`→`measurement.baseline`（`acquire_lazy_baseline`，P4b 改调公共家，runner→measurement.orchestrator 边消失）；跨域边集见 `lint_rules_see1771.py::_CROSS_DOMAIN_BASELINE` |
| `measurement/` | `coverage`、`digest`、`fileops`、`gherkin`、`grammar_override`、`gutexec`、`map_facts` | `gdself`、`gdtoolkit_compat`、`map_errors`、`map_plan`、`registry`、`risk`、`run_switches`、`source_io`、`stagetiming`、`toolchain_face` | `arms`、`backup`、`diagnose`、`instrument`、`orchestrator`、`baseline`、`intolerance`、`errors`（coverage）；`increment`、`increment_runner`、`instrument`、`prepcache`、`recipe`（digest）；`shadowio`（fileops）；`arms`、`diagnose`、`orchestrator`、`recipe`（gherkin）；`classify`、`exclusion_face`、`instrument`、`orchestrator`、`shadowio`（gutexec）；`increment`/`attribution`（map_facts）；`run_exit`（toolchain_face）；`baseline` 持 `acquire_lazy_baseline` 唯一实现（P4b 自 orchestrator 迁入；模块级：coverage.runner 的 launch-failure 判定 `looks_like_godot_launch_failure`、shadowio 的 `_run_one_gut` 通道、crapbuild 的基线对指纹 `_pairs_sha256`；延迟仅 shadowio 的 `leg_cap_status`）；`arms` 延迟消费 `baseline.acquire_lazy_baseline`（P4b 改调公共家）与 `exclusion_face`（gut_face 守卫直取单源）；orchestrator 保留 `acquire_lazy_baseline` 再导出（baseline 不回接，无回边） |
| `attrmap/`（归属地图共享域） | `digest`、`map_errors`、`map_facts`、`map_plan` | `coverlink`、`gutexec`、`measurement`、`projectroot`、`run_switches`、`source_io`、`test_identity`、`toolchain_face` | 模块级：`map_source`（digest、map_errors）、`map_contract`（map_errors、map_plan、map_fresh、map_status、map_source、map_read、map_view、map_facts）、`verdict_source`（map_errors、map_facts、map_fresh、map_source、map_view）、`map_fresh`（map_errors、map_facts）、`map_status`（map_errors、map_facts、map_fresh、map_plan、map_source、map_view）、`map_view`（map_errors）；延迟：`map_contract`→`verdict_source`（refresh 阶梯 `_prepare_*` 与 `_verify_prepared`）与 `map_source`（load_map/锁/等待秒）/`gutexec.engine`（slot 并行）、`verdict_source`→`map_build`（`ensure_map`）与 `measurement.increment`/`measurement.recipe`（公开接口）、`map_status`→`map_decision`/`measurement.recipe`/`measurement.toolchain`/`source_io`（增量计划单源与锚定，D3 已登记）、`map_source`→`map_facts`/`toolchain_face`、`map_fresh`→`toolchain_face`/`coverlink`/`measurement.classify`、`map_view`→`map_source`（tests_for/gherkin_gate，P3d 落图）/`test_identity` |
| `attrmap/map_fresh.py` | `map_errors`、`map_facts` | `coverlink`、`measurement`（`classify` 公开名）、`toolchain_face` | 六面断言、`assert_map_fresh` 总门、drift 分类与 `_prepare_drift_state`（P3c 自 verdict_source 迁入）唯一实现（P3a 归位；r2.3 recipe 双面哈希直取 `toolchain_face`，不 import map_source/map_contract/verdict_source 维护侧）；消费方 `map_contract`/`map_status`/`verdict_source`/`truth_select` |
| `attrmap/map_status.py` | `map_errors`、`map_facts`、`map_plan`、`map_source`、`map_view` | `map_decision`（`build_increment_plan` 增量计划单源）、`measurement`（`recipe`/`toolchain` 公开名，D3 已登记）、`source_io`（`map_preview_state` 锚定） | `status` 全文与因素收集/`_build_plan`/`_feature_face_drift`/`_last_measured_cost`/`_report_hash_drift_reason` 唯一实现（P3c 自 map_contract 迁入）与 `map_preview_state`（自 map_source 迁入——断其 map_contract 回接，map_source 退出跨域环）；不 import verdict_source/map_build/map_generate 或 measurement 执行模块；消费方 `map_contract`（公共门面再导出与 refresh）/`map_build`/`runner_dryrun` |
| `attrmap/map_view.py` | `map_errors` | `test_identity` | MapView 值对象本体、构造期三断言（`check_view_contract` 纯函数单源，自 map_plan 迁入）与 `_red_entries`/`executable_reds` 读取逻辑唯一实现（P3b 归位，r2.4）；`tests_for`/`gherkin_gate` 自 map_contract 过渡子类并入（map_view→map_source 计划边落图）；`map_contract.MapView` 为再导出（单一类，`is` 同一对象）；消费方 `map_contract`/`map_status`/`map_read`/`verdict_source` |
| `attrmap/map_read.py` | `map_errors`、`map_status` | `map_source` | 公开 `view()` 只读入口唯一实现（P3d 归位，r2.6；`map_contract.view` 为公共门面再导出）；单向调 map_status+MapView，无反向边；消费方 coverage/mapping、coverage/runner、truth_lines、planner、equivalent、planning、prefilter、cli_measure_risk（P3d 改道） |
| `coverlink.py` | `digest`、`map_facts`、`timing` | `toolchain_face` | 顶层中立投影与缓存基座；零业务域出边，mutation 专属预筛在 `mutation/prefilter.py` |
| `map_facts.py` | `digest` | 无 | 地图 schema、tests/feature 指纹、gherkin 身份与臂有效性的纯事实模块 |
| `toolchain_face.py` | 无 | `measurement` | `fresh_recipe_hash`、`current_report_recipe_hash`、`current_report_recipe_hash_cached`；延迟调用 `measurement.recipe`/`instrument` |
| `gdself.py` | `gdscan` | 无 | 项目静态依赖索引，共用 `gdscan` 扫描原语 |
| `map_plan.py` | `map_errors` | 无 | 地图续新决策表与契约异常再导出 |
| `coverage/` | `digest`、`gd_ast_utils`、`gutexec`、`mutation`、`registry`、`timing`；类型/常量中立叶 `model.py`、`probe.py`（P1a，零依赖） | `attrmap`、`coverlink`、`map_errors`、`source_io` | `evidence`、`union`（digest）；`instrument`（gd_ast_utils、model、probe、registry.lines、gdtoolkit——runner 回指已拆）；`runner`（gutexec、registry、timing、model、probe、evidence）；`mapping`（mutation、attrmap、coverlink）；`mapping` 的映射续新 P4a 起经调用方透传的显式 `prepare_fn`（cli_measure_coverage 注入 `attrmap.map_contract.refresh` 组合适配；本模块不再 import map_contract，预期图 mapping→map_contract 边移除） |
| `risk/` | `complexity`、`digest`、`gdtoolkit_compat`、`registry` | `coverage`、`coverlink`、`grammar_override`、`source_io` | `identity`（complexity、gdtoolkit_compat、registry）；`map_measure`、`shadow`（digest、coverage、coverlink） |
| `complexity/` | `grammar_override`、`registry` | `scanwalk`、`source_io` | `parity.py` 到 `registry.functions` 与 `grammar_override` |
| `registry/` | `complexity`、`digest`、`gd_ast_utils`、`grammar_override` | 无 | `functions.py` 到 `complexity.gd_ast_oracle` 与 `grammar_override` |
| `arch/` | `complexity` | `scanwalk` | `collector.py` 到 `complexity.convert_errors` |
| `gutexec/` | `digest` | 无 | `_prewarm.py` |
| `gutexec/diagnostics_ledger.py` | 无 | 无 | 包内子模块，因为是跨域累积面的持有者而单列；只依赖标准库，读写方见 [gutexec.md](gutexec.md) §5.1 |
| `__init__.py`（包 init） | `grammar_override` | 无 | 包导入即安装运行时语法覆盖层（`grammar_override.install()`，gdtoolkit 缺席即跳过） |
| `grammar_override.py` | 无 | 无 | — |
| `gdtoolkit_compat.py` | 无 | 无 | 只依赖标准库与第三方 |
| `projectroot.py` | 无 | `gutexec` | 延迟到 `gutexec`（`require_import_cache`）与 `gutexec.engine` |
| `timing.py` | 无 | `gutexec` | 延迟到 `gutexec.engine` |
| `run_switches.py` | 无 | 无 | 只依赖标准库；持有旗标开关的会话槽（第 4.1 节） |
| `fsprobe.py` | 无 | `gutexec` | 延迟到 `gutexec.engine`（模块未接线） |

M 与 D 皆空（只依赖标准库与第三方）的单元：`digest.py`、`fileops.py`、`gd_ast_utils.py`、`scanwalk.py`、`source_io.py`、`gdscan.py`、`stagetiming.py`、`test_identity.py`、`map_errors.py`，以及矩阵内的 `cli_envelope.py`、`doctor.py`、`grammar_override.py`、`gdtoolkit_compat.py`、`run_switches.py`。依据：AST import 扫描，2026-12-22，`fca2b9cb`（解析每个 `.py` 的 `import` 与 `from … import`，相对 import 解析到单元，标准库与第三方不计入，不引入业务代码）。`complexity` 与 `registry` 互相依赖，但发生在不同文件上：`complexity/parity.py` 在模块级导入 `registry.functions`，`registry/functions.py` 在模块级导入 `complexity.gd_ast_oracle`；两个文件之间没有直接的循环。`arch` 模块级依赖 `complexity`：`arch/collector.py` 只取 `complexity.convert_errors` 的转换失败分类，`complexity` 不反向依赖 `arch`。包内各域对 `grammar_override` 的依赖都只是取 `GrammarDriftError` 这一个异常类，机制见 [ADR-0026](../adr/0026-d003-runtime-grammar-override.md)。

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

1. 输入契约相同的命令放在同一个模块；门梯独有的命令单独成模块。
2. 只有一条命令用得到的助手，住在那条命令的模块里，不上收到共享模块。
3. 共享底座只有 `cli_envelope` 与 `cli_preflight` 两个，各自的顶层名字被 L8 钉死；要加名字必须先改钉点。
4. 允许保留重复实现的边界：对外契约冻结面（旗标、JSON 键、退出码、门序文案）优先于去重，不为消除少量相似代码引入跨域抽象；入口层只调用领域公开入口，不复制业务判定。

## 3. 依赖与红线

红线只列当前代码里成立的条目。守卫它的测试写测试文件；没有测试的标「未守卫」。

| 红线 | 允许依赖 | 严禁依赖 | 依据 |
|---|---|---|---|
| Godot 进程只由 `gutexec/engine.py` 创建 | 标准库 | 任何其它文件里的进程创建 | `tests/unit/lint_rules_see1658_s8.py`（S8）：放行文件只有 `src/godot_qa_toolkit/gutexec/engine.py`，具名豁免清单为空；由 `tests/unit/test_atomization_lint_s8_see1704.py` 执行 |
| `gutexec` 不 import 业务包 | 标准库、包内子模块互引与 `digest` | `mutation`、`measurement`、`gherkin`、`coverage`、`risk`、`registry`、`complexity`、`arch` 与入口层 | `tests/unit/lint_rules_see1771.py`（D1）：`gutexec/` 内 import 只许标准库、包内子模块互引（level=1）与 `digest`（模块级与函数内延迟同查）；由 `tests/unit/test_atomization_lint_see1771.py` 执行 |
| 中立叶模块零内部依赖 | 标准库与第三方 | 包内任何其它模块 | `lint_rules_see1771.py`（D2）：§3.1 清单九个模块零包内 import，模块级与函数内同查；由 `test_atomization_lint_see1771.py` 执行 |
| 入口层只做参数解析与信封组装，业务判定归业务域 | 业务域公开入口、两个共享底座 | 入口层定义业务判定、复制领域逻辑 | 部分机器面由 L4、L9 与 L5/L7 共同约束，业务判定的落点由 §2.2 的模块契约与 §2.1 矩阵核对；残余语义面保持文档约束（理由见第 5 节）：「解析/组装」与「业务判定」没有可静态判定的谓词边界，硬造谓词会对正常入口代码大面积误报，而可枚举的违规形态（写出口、静态命令域、家族导入形态、顶层名、驻留名、私有名、层次方向）已由 L4–L10 钉住（SEE-1772 残留项的处置结论，2026-12-21） |
| 业务域不得导入入口层 | 业务域公开名、共享叶、标准库 | `cli` 与 `cli_*` 家族（模块级与函数内延迟导入都禁） | `tests/unit/lint_rules_see1772.py`（L10）：扫描域为八个业务域包的全部 Python 模块，含包内子层；由 `tests/unit/test_atomization_lint_see1772.py` 执行 |

另有十四条 lint 守卫的约定门（非依赖红线），下列测试文件都在 `tests/unit/`。L1–L10 的规则实现在 `lint_rules_see1772.py`，真实树正门与规则负对照在 `test_atomization_lint_see1772.py`，L9 的导入写法矩阵与 L4/L5 的形态判别在 `test_atomization_lint_forms_see1772.py`；`CLI_SPLIT_MAP` 拆分蓝图与再导出钉点在 `test_see1772_cli_split_pins.py`（蓝图钉，不属 lint 用例）。E1–E4 管隐式状态与测试边界，规则实现在 `lint_rules_see1773.py` 与 `lint_rules_see1773_seam.py`，守卫测试是 `test_atomization_lint_see1773.py`（扫描 `src/`）与 `test_atomization_lint_seam_see1773.py`（扫描 `tests/`）。D1–D5 管跨域依赖边界（SEE-1771），规则实现在 `lint_rules_see1771.py`，真实树正门与规则负对照在 `test_atomization_lint_see1771.py`。逐条判定见 [testing-lint.md](../engineering/testing-lint.md)；登记表与保留规则见[契约入口](../contract.md)第 3 节，维护时机见本文第 4 节。

| 门 | 判定 | 扫描域 |
|---|---|---|
| L1 `__all__` 私有名门 | `__all__` 不得含下划线私有名（Assign / AnnAssign / AugAssign） | `src/` 全树 Python 模块的模块级 `__all__` 赋值 |
| L2 静态扫描原语单源门 | 项目源枚举、排除集、autoload 解析、preload/load 与 class_name 判定、注释/串剥除只在 `mutation/gdscan.py` 定义；`plancheck` 三条具名豁免恰好命中一次 | `src/godot_qa_toolkit/mutation/` 包内（跨域同义面不在本门，清单见规则实现的模块说明；跨域边集已由 D3 白名单封口，见 §3.4） |
| L3 文件长度门 | 单文件 <800 行：存量超线以 (file, 行数) 基线登记（只摘不增，登记值的口径见 [architecture.md](../doc-specs/architecture.md)，条目在 `tests/unit/lint_rules_see1772.py` 的 `_FILE_LENGTH_BASELINE`），新增超线、基线内变长、文件降回线内或删除后条目未摘各即红 | `src/` 与 `tests/` 全树 Python 文件（splitlines 计数） |
| L4 信封单写出口 | 家族内只有 `cli_envelope` 直接写 stdout：`json.dump`、`print(json.dumps)`、`sys.stdout.write/writelines`（含别名与 from-import）即红；写 stderr 的提示不在限制内 | `cli.py` 与 11 个 `cli_*` 模块 |
| L5 静态命令不拉起 Godot | 禁入 `gutexec`/`coverage`/`mutation`；经 `cli_preflight` 只允许 `_resolve_project_root_or_contract`；域白名单为 `arch`/`complexity`/`registry`/`measurement.classify`/`projectroot`/`scanwalk`/`source_io`，超名单即红 | `cli_measure_static.py`（模块级与函数内延迟导入都查） |
| L6 兄弟导入形态 | 只准「导入模块、调用时取属性」：禁止模块级 `from .cli_x import 名字`；任何层级不得导入 `cli` 本身；模块级导入图无环 | `cli.py` 之外的 11 个 `cli_*` 模块 |
| L7 入口纯度 | `cli.py` 顶层只定义 `build_parser`、`main`、`_add_godot_bin_arg`、`_drift_tool_name`、`_CLI_PROC_ENV_KEYS`，其余一律再导出 | `cli.py` |
| L8 驻留清单 | `cli_envelope` 的 8 个顶层名、`cli_preflight` 的 4 个顶层名精确钉死，多一个少一个都红 | 两个共享底座模块 |
| L9 入口不得依赖业务域私有名 | import 语句或任意深度点链访问业务域下划线私有名即红（绝对与相对写法、含包级别名），基线为空 | `cli.py`、`cli_*.py`、`gutrun.py` |
| L10 业务域不得导入入口层 | 任一 import 指向 `cli` 或 `cli_*` 家族即红，含包内子层、模块级与函数内延迟导入 | 八个业务域包的全部 Python 模块（包名见上方红线表） |
| D1 红线②守卫：gutexec 零业务依赖 | `gutexec/` 内 import 只许标准库、包内子模块互引（level=1）与 `digest`；越线即红，模块级与函数内延迟同查 | `gutexec/` 全部 Python 模块 |
| D2 红线③守卫：中立叶零内部依赖 | §3.1 清单九个模块出现任何包内 import 即红，模块级与函数内同查 | 九个中立叶模块 |
| D3 跨域 import 白名单与私有名门 | 九个业务域之间的 import（模块级或函数内延迟）以 `_CROSS_DOMAIN_BASELINE` 登记的 (源文件, 目标模块, 语句数) 为基线：新增未登记、语句数变多、登记边消失或变少各即红；D3-M1 对跨业务域 import 单下划线私有名判红，公开名与同域引用不判 | 九个业务域包的全部 Python 模块；D3-M1 不扩到 `gutexec` 与顶层共享模块 |
| D4 模块级与文件级导入环 | 模块级/类体 import 形成的任一环即红；文件级全 AST 图覆盖函数内延迟 import，自 P5 起为跨域 SCC 零容忍：任一强连通分量含 ≥2 个功能域标签（包目录/顶层文件名，与 graph_scan.domain_of 同口径）即红，**D3 白名单不构成豁免**；单域分量（如 mutation 15+2、gherkin 4、gutexec 2）不判红只单列，历史跨域分量已清零（见第 5 节） | `src/` 全树 Python 模块 |
| D5 建图正门单点 | `run_measurement` 的全名直绑、父模块与平导入三形态只许 `attrmap/map_generate.py`；其它 orchestrator 公共 helper 不在本门，由 D3/D3-M1 管 | `src/godot_qa_toolkit/mutation/` 与 `src/godot_qa_toolkit/attrmap/` 全部 Python 模块 |

豁免与基线条目增删须与代码同一提交。函数长度不做 lint、不以行数为由硬拆函数——函数复杂度由既有 CRAP 检查承担（Owner 2026-12-20 裁决）。业务域之间允许互相 import（第 3.4 节边界规则：跨域只经公开核心接口），但边集封口在 D3 白名单。

### 3.1 共享叶模块清单

| 模块 | 提供什么 | 被谁 import |
|---|---|---|
| `digest.py` | 规范化 JSON、文本与文件的 sha256 摘要 | `gutexec`、`gherkin`、`mutation`、`measurement`、`coverage`、`registry`、`risk`（均模块级） |
| `gd_ast_utils.py` | 子树内最后一个叶子 token 的行号 | `mutation`、`coverage`、`registry`（均模块级） |
| `scanwalk.py` | 静态扫描命令共用的目录枚举与剪枝 | `complexity`（延迟）、`arch`（延迟） |
| `source_io.py` | 源码路径锚定与读文件，读失败按文件隔离 | 模块级：`mutation`、`cli_measure_risk`；延迟：`complexity`、`coverage`、`risk`、`measurement`、`cli_measure_run`、`cli_mutation` |
| `fileops.py` | 临时目录的统一删除阶梯 | `measurement`（模块级）、`gherkin`（延迟） |
| `grammar_override.py` | 运行时语法覆盖层：包导入即安装，锚点漂移抛 `GrammarDriftError`，机制见 [ADR-0026](../adr/0026-d003-runtime-grammar-override.md) | 模块级：`__init__.py`（包 init）、`cli.py`、`complexity`、`mutation`、`measurement`、`registry`；延迟：`complexity.convert_errors`、`risk`。模块级不依赖包内任何模块，`gdtoolkit` 与 `lark` 只在函数内导入；落盘的补丁语法文件登记在 [artifacts-and-cache.md](artifacts-and-cache.md) |
| `gdtoolkit_compat.py` | gdtoolkit 语法缓存目录的并发预热（`ensure_parser_cache_dir`），消除同 HOME 多进程首次解析的建目录竞争 | `risk`（模块级）；`measurement`、`cli.py`（延迟）。模块级不依赖包内任何模块，`gdtoolkit` 只在函数内导入 |
| `run_switches.py` | mutation 旗标开关的进程内会话槽：`RunSwitches` 与注入、装载、取值接口（第 4.1 节） | `cli_mutation.py`、`mutation`、`measurement`（均延迟） |
| `stagetiming.py` | 通用阶段计时、stage 键与归因 | `mutation`（模块级与延迟）、`measurement`（延迟） |

### 3.2 延迟导入与延迟依赖登记

延迟 import 决定加载期的依赖方向，也是最小安装环境能否启动 CLI 的前提。

| 延迟方 | 延迟导入 | 作用 |
|---|---|---|
| `cli.py` 与 11 个 `cli_*` 模块 | 各业务域与 `gutexec`、`timing`、`projectroot`、`source_io`、`gdtoolkit_compat`（逐行见第 2.1 节矩阵） | 域判定在 handler 被调用时才加载对应业务包——没有 gdtoolkit 的最小环境也能启动 CLI；模块级的例外只有两处，见第 2 节读图 |
| `__init__.py`（包 init） | `grammar_override`（安装只吞 `ImportError`） | 任何 gqt 模块被导入都先装上运行时语法覆盖层；gdtoolkit 缺席即跳过，CLI 照常启动 |
| `complexity`（`convert_errors.py`）、`risk`（`identity.py`） | `grammar_override` | 取 `GrammarDriftError`，放在兜底的 `except` 之前具名上抛 |
| `measurement` → `mutation` / `attrmap` | 均为 0；measurement 只经 `map_facts`、`toolchain_face`、`map_plan` 等共享模块消费地图事实 | D4 的 r5 禁向文件环为 0；跨域公开接口边按 (源文件, 目标模块) 登记在 `_CROSS_DOMAIN_BASELINE`（D3），新增未登记即红；全树历史分量见第 5 节 |
| `gutrun.py` | `cli_envelope`（`_emit` 等输出辅助，晚绑定）、`cli_preflight`（运行环境门）、`measurement.classify` | 处理器只在执行时取用 |
| `projectroot.py` | `gutexec`（`require_import_cache` 取导入缓存判据）、`gutexec.engine` | 首次导入引导只在需要时拉引擎 |
| `timing.py` | `gutexec.engine`（二进制类型探测） | 生成二进制类型标签时才用 |
| `coverage` | `source_io`、`attrmap.map_contract`（公开核心接口 `view`）、`coverlink`（顶层） | 续新与投影在选面解析后才发生 |
| `risk` | `coverage`、`mutation`、`source_io` | 风险测量按需调用覆盖投影 |
| `arch`、`complexity` | `scanwalk`、`source_io` | 枚举与读文件在扫描时才加载 |

### 3.3 未接线模块登记表

下面的模块在 `src/` 内没有任何 importer。消费方不得预期它们的输出出现在任一子命令的 `summary` 里，语义以[契约入口](../contract.md)的「deferred 与测试 seam 登记」为准。

| 模块 | 当前状态 | 接线触发条件 | 依据 |
|---|---|---|---|
| `fsprobe.py` | 未接线；文件系统探测与启动基线建议，生产命令不会调用 | mutation 报告链决定采用启动税投影时，把建议值并入报告并在 CLI 层接线 | AST import 扫描：零 importer |
| `mutation/gdself_stats.py` | 未接线；一次性只读统计脚本，只能经 `python -m godot_qa_toolkit.mutation.gdself_stats` 主动执行 | 没有日常接线义务；需要定期量化收益时再评估 | AST import 扫描：零 importer |

### 3.4 功能归属、公开核心接口与跨域边界（SEE-1771，Owner 2026-12-21 边界规则）

**边界规则**（Owner 裁决）：不禁止模块间调用；跨域调用只能调用目标功能核心所在处的公开接口/输出结果，不得伸入其内部子模块；被多个域使用的子模块必须中立化为共用基座。

- **功能归属**：`mutation` 只保留变异选面、位点与计划、注入、执行、kill 判定及变异报告；归属地图是独立的共享功能域 `attrmap/`（schema/view、status/refresh、create/increment/full、freshness/fingerprint、地图专属增量计算），公开核心接口 = `map_contract.status` / `view` / `refresh` 与 `map_source` 查询面；`map_plan`（决策表）与错误类型（`map_errors.py`）为顶层共享模块。`measurement` 保留 recipe/scope、双臂测量、union 与 CRAP、diagnose、性能报告。`gdself`/`gdscan`（项目静态依赖分析）、`stagetiming`（通用计时）、`gutexec/version_probe`（Godot 版本探测）为共享基座。
- **共享事实与预筛拆分**：`map_facts` 持有 `ATTRIBUTION_SCHEMA`、`current_tests_face`、`feature_disk_key`/`features_disk_sha256`、`gherkin_feature_of`、`arms_valid`，只依赖 `digest`，无业务域出边；`toolchain_face` 持有公共实现 `fresh_recipe_hash`、`current_report_recipe_hash`、`current_report_recipe_hash_cached`，只延迟依赖 `measurement.recipe`/`toolchain`（P1c：inject_toolchain 唯一实现在 measurement/toolchain.py），`map_source` 的 lru 包装与 `cache_clear` 测试缝保留在消费侧。`coverlink` 只保留覆盖投影、缓存、身份戳与 map 指纹，依赖 `digest`/`timing`/`map_facts` 并延迟依赖 `toolchain_face`，零业务域出边；mutation 专属的 `apply_coverage_prefilter`、`resolve_coverage_for_prefilter`、`prefilter_resolve_map` 位于 `mutation/prefilter.py`，地图读取经 `map_contract.view`。
- **公开 helper 与单源**：跨域 helper 一律使用公共名，包括 `measurement.baseline.acquire_lazy_baseline` / `gutconfig_face_args`（P4b 公共家；orchestrator 保留 `acquire_lazy_baseline` 再导出——baseline 不回接 orchestrator，无回边）、`measurement.toolchain.inject_toolchain`、`map_decision` 公开入口（`classify_changes`/`compute_invalidation`/`baseline_gherkin_feature_keys`/`fid_file_of`/`script_name_of`）、`map_facts.FEATURES_REL_PREFIX`（P2a 转正）、`measurement.increment.fallback_full_face`、`attrmap.map_source.tests_face_drift`、`attrmap.map_fresh.assert_map_fresh`（P3a 归位的地图新鲜度公开断言门；六面断言与 drift 家族唯一实现，`verdict_source` 不再兼容再导出，断言/drift 私有 helper 的测试消费方直取 `map_fresh`）、`attrmap.map_view.MapView`（P3b 归位的只读视图值对象单一类：构造期三断言 `check_view_contract` 纯函数单源自 map_plan 迁入、`executable_reds`/`_red_entries` 读取逻辑唯一实现自 verdict_source 迁入；P3d `tests_for`/`gherkin_gate` 自过渡子类并入、`map_contract.MapView` 为再导出同一对象）、`attrmap.map_status.status` / `map_preview_state`（P3c 归位的只读状态层：status 全文唯一实现，`map_contract.status` 为公共门面再导出，`map_preview_state` 自 map_source 迁入并断其维护侧回接）、`attrmap.map_read.view`（P3d 归位的只读视图入口唯一实现：单向调 map_status+MapView；coverage/mutation/risk 只读消费方改走此入口，`map_contract.view` 为公共门面再导出；verdict_source 不再回指 refresh——prepare 适配器迁 `map_contract` 门面）、`attrmap.map_contract.refresh` 经 cli_measure_coverage 的显式 `prepare_fn` 注入（P4a：coverage/mapping 不再 import map_contract，映射续新由 CLI 透传组合适配；coverage/mapping→map_contract 计划边移除、cli_measure_coverage→map_contract 计划边落图）、`map_errors.BaselineSourceError`（地图域具名错误唯一定义，P3a 自 verdict_source 移入）；`feature_disk_key` / `features_disk_sha256` 只在 `map_facts` 定义，attrmap 侧再导出同一对象，不保留第二实现。
- **建图正门（D5）**：地图域测量腿触发只经 `attrmap/map_generate.measure_map_doc` 具名正门，`run_measurement` 调用点单点收敛在 `attrmap/map_generate.py`（G-R9 诊断吸收经 `gutexec.diagnostics_ledger.merge_scope` 同点执行）。归属地图对外维护动作只有 `status`（只读）与 `refresh`（prepare 阶段）（[ADR-0010](../adr/0010-attribution-map-unique-per-project.md)）。
- **run 侧零续新（结构保证）**：`resolve_selection` 签名无 `renew` 形参——续新唯一执行链 = `map_contract.refresh` 阶梯（`_prepare_build_missing`/`_prepare_full_rebuild`/`_prepare_increment_renewal`）；休眠链（`ensure_map` 选面侧调用、`_auto_increment`、`_regenerate`、`run_attribution_increment` 直调自建计划）已结构性删除（R0/R1/R2 结构钉守卫）。
- **跨域 import 白名单与私有名门（D3/D3-M1）**：九个业务域之间的 import 边按 (源文件, 目标模块, 语句数) 登记 `lint_rules_see1771.py::_CROSS_DOMAIN_BASELINE`；新增须同一提交登记并更新第 2.1 节矩阵，边消失摘条目。`measurement → mutation` 与 `measurement → attrmap` 均为 0；跨业务域 import 单下划线私有名即红，D3 登记不能豁免私有实现。
- **循环依赖检测（D4）**：模块级导入图无环；文件级全 AST 图覆盖延迟 import，自 P5 升级为跨域 SCC 零容忍（任一跨域强连通分量即红、D3 白名单不豁免、单域分量只单列，见第 5 节与 testing-lint D4 行）。该判据不宣称全树无环——单域历史环如实单列。
- **GUT 诊断账本**持有者与显式注入约定见第 2 节读图与 [gutexec.md](gutexec.md) §5.1（SEE-1773 单一持有者）。

## 4. 关键状态与副作用

本文登记的是结构，本身不产生读写。各登记表是活页，变化时机如下。

| 登记表 | 什么时候变 | 变了要做什么 |
|---|---|---|
| 依赖矩阵（第 2.1 节） | 新增、删除顶层包或顶层模块；import 方向变化 | 重跑 AST import 扫描，更新矩阵与图 |
| 入口层模块契约表（第 2.2 节） | 新增、改名、删除入口模块；模块职责或共享底座顶层名字变化 | 更新契约表与分组规则对应条目；共享底座加名字先改 L8 钉点 |
| 共享叶模块清单（第 3.1 节） | 新增零内部依赖的模块，或给叶模块加了包内 import | 同一提交加进或移出清单与第 2.1 节的矩阵；移出后它不再是中立叶模块 |
| 延迟导入登记（第 3.2 节） | 延迟 import 改成模块级，或反过来 | 更新登记；改成模块级前先确认不形成加载期循环 |
| 未接线模块登记表（第 3.3 节） | 引入未接线模块，或接线、删除 | 同一提交更新登记表，并同步契约入口的「deferred 与测试 seam 登记」 |
| 旗标开关通道（第 4.1 节） | 旗标开关或域读点增删 | 更新第 4.1 节；会话槽开关改 `RunSwitches` 字段、注入与消费点，环境变量键核对 `_CLI_PROC_ENV_KEYS` |
| 模块级可变状态与 GUT 诊断别名（E2、E3） | 模块级可变状态或读写者变化；退役别名增删 | 更新 `tests/unit/lint_rules_see1773.py` 的 `_MUTABLE_STATE_REGISTRY`（每条写所有权与读写者）与 `_GUT_LEDGER_REGISTRY`；只被测试重绑的补丁缝记在同文件的 `_PATCH_SEAM_NOTES` |
| 跨域 import、私有名、导入环与建图正门（D3/D3-M1/D4/D5） | 新增、改道或删除业务域 import；跨域私有名变化；地图域家族或建图触发点移动 | 同一提交更新 `_CROSS_DOMAIN_BASELINE` 与第 2.1 节矩阵；跨域私有名先转正公共名；地图域家族变化同步 D4 清单与负例；`run_measurement` 触发点移动同步 D5 持有者与 §3.4 |

### 4.1 旗标开关通道：会话槽与进程环境变量

mutation 的三个旗标开关（`--check-baseline` / `--intolerant-tests` / `--fail-on-red-baseline`）不写进程环境变量，走 `run_switches.py` 的会话槽：`cli_mutation.cmd_mutation` 在入口门之后把旗标构造成 `RunSwitches` 注入，命令出口 `finally` 复位。域消费点先读会话槽，槽里是 `None`（旗标未给）时回退读环境变量，用户从 shell 设置的值照常生效。开关对消费方的语义归 [mutation.md](../contracts/mutation.md) 与 [measure-run.md](../contracts/measure-run.md)。

| 旗标 | `RunSwitches` 字段 | 环境变量回退键 | 域消费点 |
|---|---|---|---|
| `--check-baseline` | `check_baseline` | `GQT_MUTATION_CHECK_BASELINE`（常量在 `mutation/runner_support.py`） | `mutation/runner_dryrun.py::_check_baseline_requested` |
| `--intolerant-tests <path>` | `intolerant_tests` | `GQT_MEASUREMENT_INTOLERANT_TESTS` | `attrmap/map_build.py::_intolerant_tests_config` |
| `--fail-on-red-baseline` | `fail_on_red_baseline` | `GQT_MEASUREMENT_FAIL_ON_RED_BASELINE` | `measurement/orchestrator.py::fail_on_red_baseline` |

会话槽（`run_switches._ACTIVE_SWITCHES`）的读写方：`cmd_mutation` 的注入先于 plan 门与 prepare 阶段（串行与并发共用同一个 prepare）；父层 `mutation/executor_impl.py::_stamp_worker_switches`（`_build_chunks` 内）与 `mutation/caliper_parallel.py::run_parallel`（经 `_chunk_payloads`）把槽快照盖进每个分片的 `run_switches` 键；worker 入口 `mutation/merging.py::_chunk_worker` 经 `use_active_switches` 从 payload 装载，任务结束恢复调用前的槽，spawn 与 forkserver 子进程不靠 fork 继承；上表三个域消费点经 `session_*` 取值函数读取。开关随分片下发，当前没有生产路径在 worker 里读这三个开关。

仍经进程环境变量传给域模块的键只有下面两个。`main()` 在一次调用结束时按 `_CLI_PROC_ENV_KEYS` 把环境恢复到调用前；lint E1 强制 src 写点的 `GQT_*` 键都在枚举里、枚举条目都有 src 写点或防御性登记。

| 环境变量键 | src 写点 | 域读点 | 恢复 |
|---|---|---|---|
| `GQT_GODOT_BIN`（`--godot-bin`） | `gutexec/engine.py::apply_godot_bin_override` 与 `resolve_env_godot_bin_relative`，由 `cli_preflight.py::_apply_godot_bin_or_contract` 调用 | `gutexec/engine.py` 的二进制解析链、`measurement/recipe.py`、`mutation/truth_select.py` 的新鲜度缓存键 | `_CLI_PROC_ENV_KEYS` |
| `GQT_ATTRIBUTION_MAP_MODE` | 无，只来自调用方的环境 | `attrmap/map_source.py::mode` | 列在 `_CLI_PROC_ENV_KEYS` 里，lint 登记为防御性恢复（`_DEFENSIVE_RESTORE_KEYS`） |

依据：`grep -rn` 三个环境变量名、`run_switches` 与 `_CLI_PROC_ENV_KEYS` 在 `src/` 的命中（2026-12-22，`fca2b9cb`）。

## 5. 已知限制

- 「入口层只做参数解析与信封组装」保持文档约束（SEE-1772 残留项的处置结论，2026-12-21）：机器面由 L4/L5/L6/L7/L8/L9/L10 钉住可枚举的违规形态（写出口、静态命令域、家族导入形态与环、顶层名、驻留名、私有名、层次方向）；「解析/组装」与「业务判定」的语义边界没有可静态判定的 AST 谓词，硬造门会大面积误报，故残余面靠 §2.2 模块契约表与 §2.1 矩阵核对。入口层对业务域「何时导入」也没有专项守卫（L9/L10 守导入的内容与方向，不守时机）——时机语义由 §3.2 的延迟导入登记约束。红线②③已由 D1/D2 守卫（2026-12-21 起）。
- 依赖矩阵是按单元统计的，单元内部的循环（例如 `mutation` 包内 `truth_select` 与 `truth_lines` 的互相引用）不在本文范围内；`truth_lines.py` 的模块注释说明了它用函数内导入避免加载期循环。
- 历史基点携带的 25 节点跨域强连通分量已于 SEE-1782（P0–P4b）拆解至**跨域 SCC=0**（真树重放 0 节点/0 边），并由 D4 全 AST 文件级跨域 SCC 零容忍守卫钉住（任一跨域 SCC 即红，D3 白名单不豁免；基于源码实算而非 JSON 快照）。剩余非平凡分量均为**单域内部环**，路线范围内只单列不拆：当前重放为 `mutation/` 两个分量（15 与 2）、`gherkin/` 4、`gutexec/` 2。单域内部环 ≠ 全树无环，按域如实单列。
- `measurement/recipe.py` 会尝试从包根导入 `__version__`，包根没有定义这个属性，取不到时回落为文件内容哈希；这不是一个真实的依赖单元，所以没有进矩阵。
