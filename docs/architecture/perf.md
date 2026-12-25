# 性能预算（perf）（架构现状）

> **源码边界**：`src/godot_qa_toolkit/gutexec/`（公开面 `perf.py`，内部件 `_perf_entry.py` / `_perf_ledger.py` / `_perf_model.py` / `_perf_probe.py` / `_perf_run.py`）
> **关联契约**：`docs/contracts/envelope.md`（等待上限与 `summary.perf`）、`docs/contracts/mutation-disclosures.md`（`jobs_limit_reason`）、`docs/contracts/measure-map.md`、`docs/contracts/gut-and-doctor.md`
> **关联决策**：[ADR-0030](../adr/0030-dynamic-concurrency-cap-via-perf-and-machine-ledger.md)
> **核对基准**：2026-12-26，源码 `c1577fe2`。本文只写此刻为真的结构，取舍与沿革见关联决策。

## 1. 职责边界

- **负责**：按当前可用内存与 CPU 负载给出动态并发上限；裁定一条命令或一个核心运行模块可以开几路、最多等多久、留多少余量；在同机多个 gqt 进程之间用一本机器级账本分配预算；产出命令级 `summary.perf` 披露块。
- **不负责**：引擎槽目录与 flock 占槽本身（`GlobalGodotGate`，见 [gutexec.md](gutexec.md)）；命令语义上的 `--timeout` 与续新总时限；各命令对生效宽度的解析来源（参数 > env > 缺省的解析留在原处，perf 只钳生效值）。

## 2. 结构与数据流

```mermaid
flowchart LR
  CLI["cli.py 统一入口<br/>perf.cli_entry_gate"] --> ASK["perf.ask<br/>gqt-perf-plan/1"]
  CORE["核心运行模块入口<br/>地图续新 / 测量 / gut run 分片执行<br/>mutation 执行层 / gherkin 核心入口"] --> RESOLVE["perf.resolve_entry_plan<br/>复用线程窗口或入口计划，否则 ask"]
  RESOLVE --> ASK
  PROBE["_perf_probe<br/>MemAvailable / cgroup / loadavg / cpu.max"] --> ASK
  ASK --> LEDGER["机器级账本<br/>/var/tmp/gqt-perf-<uid>/"]
  ASK --> HOLD["perf.hold 得到 Hold<br/>pool / dispatch / fanout / engine"]
  HOLD --> CORE
  HOLD --> GATE["engine_gate<br/>包住 GlobalGodotGate"]
  CORE -. "note_command_perf_block" .-> EMIT["cli_envelope._emit<br/>单点投影 summary.perf"]
  CLI --> EMIT
```

读图：CLI 在调用处理函数前经统一入口门问一次 perf，成功后立即持有外层 `Hold` 窗口；命令内的核心运行模块经 `resolve_entry_plan` 取计划，同线程已有窗口时复用同一计划与同一 `Hold`（一条命令全程活跃租约不超过一份），否则自己 `ask`。`ask` 读探针快照与账本占用得到计划；`Hold` 按计划放行派发与引擎，引擎门先取进程本地 credit 再进 `GlobalGodotGate`。核心模块把顶层租约的披露块登记到 perf，统一出口 `_emit` 投影成 `summary.perf`。

## 3. 接入面

| 阶段 | 位点 | 请求档 |
|---|---|---|
| 入口 | `cli.py`（`perf.cli_entry_gate` / `release_entry_plan`）；未接入的命令返回 `None` 直派 | 按命令：`mutation`、`gut_run`、`measure_run`、`parity`、`static`（`measure suite/scope/complexity/arch/registry-diff`）等；`doctor` 不接入 |
| 地图续新 | `attrmap/map_contract.py`（`refresh`）、`attrmap/map_build.py`（`_ensure_map_locked`） | `map_update` |
| 测量 | `measurement/orchestrator.py`（`run_measurement`）、`measurement/diagnose.py`（`run_measurement_diagnose`）、`complexity/parity.py`（`_run_tasks`） | `measure_run` / `measure_diagnose` / `parity` |
| gut run 分片执行 | `gutrun.py`（`_gut_run_plan` 解析计划，`_execute_shards` 持有并扇出） | `gut_run` |
| mutation 执行层 | `mutation/executor.py`（串行派发、并行信封、串行门）、`mutation/caliper_parallel.py`（`run_parallel`） | `mutation` / `mutation_serial` |
| gherkin 核心入口 | `gherkin/run.py`（核心入口的命令级门装饰器） | `gherkin_run` / `gherkin_mutate` |
| 引擎门 | `gutexec/_perf_entry.py`（`engine_gate`）；经 `gherkin/run.py` 的 `_spawn_headless_once` 与 mutate worker 通道的闸构造处进入 | 进程本地 credit，不足时 `extra_engine` 补额 |
| 只读预览 | `mutation/runner_dryrun.py`、`mutation/executor.py` 的披露取块 | 预览口径，零租约零账本 |

登记的例外：`cli_mutation_run.py`（`_run_mutation_serial_body`）的租约属 mutation 串行执行编排，是命令处理器里唯一的持有点；单文件 `--jobs 1` 串行编排并入 executor 核心的重构归 SEE-1814。

## 4. 依赖与红线

| 模块 | 允许依赖 | 严禁依赖 | 依据 |
|---|---|---|---|
| `gutexec/perf.py` 与 `_perf_*.py` | 标准库、同包相对导入 | 业务域模块；`gutexec/` 之外的 import | `test_d1_real_tree_gutexec_boundary`（D1，见 [testing-lint.md](../engineering/testing-lint.md)） |
| 负载探针代码（读 `/proc` 的内存与负载） | `gutexec/_perf_probe.py`、`gutexec/_perf_run.py` 与存量例外基线 `stagetiming.py` | 其它模块新增 | `tests/unit/test_atomization_lint_see1796.py`（规则 `tests/unit/lint_rules_see1796.py`；基线只摘不增） |
| 进程池 / 线程池直接构造 | perf 执行器 `gutexec/_perf_run.py` 与存量例外基线 `measurement/arms.py` | 其它模块新增 | 同上 |
| 计划 JSON | `gqt-perf-plan/1` 的顶层键集 | 缺键、错型、非法枚举值 | `tests/unit/test_see1796_perf_api.py` |
| 业务路径的预算获取 | `perf.resolve_entry_plan` / `perf.thread_window_plan` | 直连 `perf.ask`（入口门、只读预览与引擎补额除外） | 未守卫（判据为 `/usr/bin/grep` 枚举 `ask(`） |
| 命令处理器（`cli_*.py` 的 `cmd_*`、`gutrun.cmd_gut_run`） | — | 申请或持有租约、手工拼 `summary.perf` | 未守卫（§SPEC-023 以 grep 枚举核对；登记例外见第 3 节） |
| 并发语义 | 默认、显式 `--jobs` 与 env 覆写均不超过动态上限 | 放大 `--jobs 1` | `tests/unit/test_see1796_entry_caps.py`、`tests/unit/test_see1796_dynamic_budget.py` |
| `--dry-run` | 只读预览 | 排队、登记租约、创建文件 | `tests/unit/test_see1796_dryrun_and_disclosure.py` |
| 账本 | 活租约只按 flock 判死 | 超卖：承诺总量超过上限 | `tests/integration/test_see1796_cross_process_budget.py` |
| 命令作用域 | 命令级投影只属于 CLI 命令作用域 | 程序化直调处理器自动投影 | `tests/unit/test_see1811_spec23_perf.py`、`tests/unit/test_see1803_cli_window_budget.py` |
| 窗口与 credit 守恒 | 嵌套获取复用同一计划与同一 `Hold` | 二次 `ask`、重复注入 credit | `tests/unit/test_see1802_2b_perf_entry.py`、`tests/unit/test_see1802_2b_rework.py` |

## 5. 关键状态与副作用

| 读写目标 | 操作 | 生命周期与清理 |
|---|---|---|
| `/var/tmp/gqt-perf-<uid>/coordinator.lock` | 创建、读写 | 协调锁文件常驻；短互斥，抢锁超时按锁忙退避重试 |
| `/var/tmp/gqt-perf-<uid>/leases/*.lock` | 创建、读写、删除 | 每票 / 租约一个文件，256 字节定长头；持有者全程持 flock，进程死亡由内核放锁，对端扫描时核对 inode 后 unlink；过期票由对端清理 |
| env `GQT_PERF_BUDGET_DIR` | 读 | 账本根的唯一覆盖口；目录不可用或非当前 uid 所有即 `budget_unavailable` |
| env `GQT_PERF_SCHEDULER` | 读 | `legacy_cpu_only` 时 stderr 告警一次，不参与账本 |
| env `GQT_PERF_OOM_SCORE_ADJ` | 读 | 池 worker 的 `oom_score_adj`；未设时动态模式取默认 500、回退模式不改写，`0` 表示不写 |
| 进程内状态（活动计划栈、线程窗口栈、命令作用域、命令级披露登记） | 读写 | `release_entry_plan` 与 `_emit` 读后清；池 worker 初始化时清空线程窗口栈 |

程序化直调命令处理器时命令作用域未开启：核心模块的披露只经返回值通道（`outcome["perf"]`、`report["perf"]`、结果级 `perf`），需要命令级 `summary.perf` 时显式调用 `perf.open_command_scope()`。

## 6. 已知限制

- `gqt mutation --jobs` 与 `gqt gut run --jobs` 的 `--help` 仍印旧公式 `default = max(2, cpu//2)`；修正需改源码，待 Owner 裁决（D-014，SEE-1811）。
- `mutation/executor.py` 的 `_impl_parallel_envelope` 与 `run_mutation_files` 圈复杂度大于 15；待 Owner 裁决（D-012，SEE-1811）。
- `perf.open_command_scope()` 无配对保护：同线程嵌套 `cli.main` 时内层释放会关掉外层作用域；仓内产品路径无此形态。
- 旧版 gqt 进程与其它负载不入账，只经可用内存与 `load1` 间接计入预算。
