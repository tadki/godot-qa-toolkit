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
| `gqt measure scope` / `map-update` | [measure-map.md](contracts/measure-map.md) | 测试地图与范围规则契约 |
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
| 公开门面的命名 | 放 `<域>_entry.py`，函数体运行时委托到定义模块（调用时才读模块属性），测试照旧在定义模块的私有名上打补丁。现有 `mutation/runner_entry.py` | 入口层不得导入业务域私有名（L9，基线为空） |
| 旧位置的同名再导出 | 与定义模块是同一对象；补丁点迁走后再考虑删除 | `tests/unit/test_see1772_cli_split_pins.py`（`CLI_SPLIT_MAP`）与 L7 |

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
| 环境变量 `GQT_MEASUREMENT_ACCEPTANCE_DISABLED` | 墓碑：只要被设置就抛 `MeasurementError`，不按新名判定；文案由 `tests/unit/test_gherkin_boundary_r5_see1624.py` 钉住 | [measure-run.md](contracts/measure-run.md)「measure 默认双臂」条 | 旧名若被静默忽略，「已恢复双臂」会被读成「仍暂停」 |

**仅测试消费的公开符号。** 模块级公开名在 `src/` 内没有读取点（定义与写入不算）、只被 `tests/` 读取时登记进下表；已写进分册或 runbook 的读侧入口不算。登记不改变它的公开性；是否降为私有或改名另行裁决。为测试暴露新的公开钩子时，同一提交登记。下表目前登记盘点 SEE-1768 点名并核实的条目，不是全量。

| 符号 | 测试拿它做什么 | 消费它的测试 |
|---|---|---|
| `measurement/acc_govern.py` 的 `ACCEPTANCE_FAILURE_CLASSES`、`acceptance_identity`、`classify_acceptance_failure`、`classify_red_quadrant`、`acceptance_evidence_block`、`intolerant_draft` | 验收对等治理的常量与纯函数：失败分类表、场景身份、失败分类、红象限、证据块、不耐受声明草稿。同模块只有 `parse_gherkin_scenarios` 接进了生产 | `tests/unit/test_see1615_acc_govern.py` |
| `mutation/equivalent.py::disclose_summary` | 等价账本的报告面加法键（`equivalent_registered` / `equivalent_ineffective`） | `tests/unit/test_see1756_project_entries.py` |
| `measurement/increment.py::diff_artifacts` | 两张归属产物的逐边差分 | `tests/unit/test_canonical_increment_see1581.py` |
| `gutexec/engine.py::reset_binary_kind_cache` | 测试钩子：清空进程内的二进制类型判定缓存 | 多个单测，如 `tests/unit/test_godot_bin_unify_see1525.py` |
| `gutexec/engine.py::reset_warn_state` | 测试钩子：恢复「只告警一次」的状态 | `tests/unit/test_global_gate.py`、`tests/bdd/test_see1400_global_gate.py` |
| `mutation/hang_registry.py::reset_local` | 单元测试隔离：清空进程内存兜底表并解除存储根绑定，落盘表不动 | 多个单测，如 `tests/unit/test_see1738_hang_and_samples.py` |
| `mutation/hang_registry.py::rows_for_run` | 读取本运行号的卡住行 | `tests/unit/test_see1738_hang_and_samples.py` |
