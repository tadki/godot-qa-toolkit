# gqt 接口契约（入口）

> 权威来源：`src/godot_qa_toolkit/cli.py`。本文档化机器可判的输入/输出约定，消费方（agent、CI、其他脚本）以此为准。实现与本文冲突时以代码为准并回改本文档。
>
> 契约按域分册，放在 `docs/contracts/`；本页只给调用形态、分册导航与未接线模块的登记。公共信封、退出码与写入边界只在 [contracts/envelope.md](contracts/envelope.md) 定义一次，各域分册只写本域的增量。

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
| §8 | 本页「deferred 登记」 |
| §11、§13.1–§13.6 | `contracts/measure-run.md` |
| §13.7 | `contracts/measure-map.md` |
| §13.8、§13.9 | `contracts/measure-risk.md` |
| §14 | `contracts/mutation.md` |

## 3. deferred 登记（源码注释里的 `docs/contract.md §8` 即指本节）

以下模块当前**生产零调用方**，状态显式为 **deferred**——未接线进任何判据
报告链，消费方不得预期其输出出现在任一子命令 `summary` 中：

| 模块 | 现状（唯一进入方式） | deferred 触发条件（演进方向） |
|---|---|---|
| `fsprobe.py`（FsBaselineStore / probe_environment / recommend_projection） | 零写盘、只读探测；未接线。SEE-1773 复核结论：**沿用 deferred 登记**（不删除至接线时恢复）——理由见 [ADR-0027](adr/0027-reset-gates-removal-and-g3-deferred.md) | 待 mutation 报告链决策是否采用 fs 启动税投影时接线——届时将其 `recommend_projection` 输出并入报告的 `summary.fs_projection`，并在 cli/collector 层落地，需配套基线 store 与运行期探测的成套新功能 |
| `mutation/gdself_stats.py` | 仅 `python -m godot_qa_toolkit.mutation.gdself_stats --project-root <KOL>` 主动执行的一次性诊断脚本 | 无日常接线义务；gdself 正向索引立项且需定期量化收益时重估为周期工具 |
| G3 静态重放门（设计稿，非模块） | `mutation/reset_gates.py` 已随 SEE-1773 删除（生产零 importer、七门中五门生产等价或更强、G6 无需独立门）；G3 是唯一无生产等价的重置门，设计稿（判定语义 + 所需输入 + 未接线原因）归档于 [ADR-0027](adr/0027-reset-gates-removal-and-g3-deferred.md) | 宿主 worker 协议新增逐成员静态值回报字段且 Owner 批准将 G3 升级为事前门（行为变更，另行立项）时按设计稿实现；届时本条目移除 |

`fs_projection` 键不属于任何子命令的 `summary`；该接口属后续演进，不属于当前契约。
