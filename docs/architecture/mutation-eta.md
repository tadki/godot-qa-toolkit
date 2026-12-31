# mutation 的耗时估算 ETA（架构现状）

> **源码边界**：`src/godot_qa_toolkit/mutation/`（`eta.py`、`eta_online.py`、`progress.py`）及其宿主 `cli.py`、`runner.py`（含 `runner_plan.py`、`runner_batch.py`）、`runner_dryrun.py`、`executor.py`
> **关联契约**：字段与口径见 [mutation-disclosures.md](../contracts/mutation-disclosures.md)「耗时估算（ETA）」条，串并行仲裁见 [mutation-selection.md](../contracts/mutation-selection.md)「成本感知串/并行仲裁」条；制品的读写矩阵见 [artifacts-and-cache.md](artifacts-and-cache.md)
> **关联决策**：[ADR-0023](../adr/0023-mutation-eta-online-and-read-side-fold.md)；落点见[文档索引](../README.md)
> **核对基准**：2027-01-01，源码 `b1b77255`。本文只写此刻为真的结构，取舍与沿革见关联决策。

## 1. 职责边界

- **负责**：dry-run 的静态耗时估算；正式 run 的在线 ETA（分片内跟踪、run 级首跨快照、读侧折叠）；实测回填与逐文件校准样本的读写。
- **不负责**：输出键的精确定义（归关联契约）；串并行仲裁本身（在 `cost_priors.py`，ETA 只复用它的判定）；进度面的计数与分片落盘纪律（`progress.py` 的进度部分，见 [mutation-pipeline.md](mutation-pipeline.md)）；准确率验收的跑法（见 [testing-eta-acceptance.md](../engineering/testing-eta-acceptance.md)）。

## 2. 结构与数据流

```mermaid
flowchart LR
    DR["dry-run：runner_dryrun._core_dry_run"] --> SE["eta.compute_eta：静态 ETA"]
    FT[("gqt-mutation-file-timing.json")] --> SE
    CP[("gqt-mutation-cost-priors.json")] --> SE
    MAP[("归属地图状态")] --> SE
    SE --> PE["summary.plan.eta 与一行 stderr"]
    RUN["正式 run：每个分片一个 OnlineEta"] --> SH[("进度分片的 eta")]
    SH --> RD["read_progress 经 fold_run_eta：run 级 eta"]
    RUN --> HS["逐完成点 history"]
    HS --> RC["父层 run_level_checkpoints_from_histories：首跨快照"]
    RC --> EA["summary.eta_actual 与 eta_dynamic"]
    RUN --> SP["收尾样本：步长、固定开销、CLI 相位、尾段"]
    SP --> FT
    PE -. 下一次估算的校准 .-> FT
```

读图：静态 ETA 只读三样输入——本文件的校准样本、成本先验、地图状态——算出 `summary.plan.eta`，不拉引擎也不写盘。正式 run 里每个分片各有一个 `OnlineEta`，随进度分片落盘；读侧 `read_progress` 用各分片当前的 `eta` 折叠出 run 级值，父层另从各分片的逐完成点历史重建首跨快照。run 收尾把实测写回校准样本，供下一次估算使用。

一次 run 的时间基点只有一个来源：

```mermaid
sequenceDiagram
    participant PKG as 包 __init__
    participant CLI as cli.cmd_mutation
    participant EXE as executor 与 runner
    participant SH as 分片 OnlineEta
    participant FS as 校准样本
    PKG->>PKG: 导入时读一次单调时钟 COMMAND_STARTED_MONOTONIC
    CLI->>EXE: command_started_monotonic 随调用下传
    EXE->>SH: 经分片 ctx 注入同一基点
    SH->>SH: 每个完成点更新 elapsed_s 与剩余估算
    EXE->>FS: 收尾写入 pre_impl_s 等实测样本
```

读图：基点取在包导入处，解释器启动与导入时间计入 CLI 相位；同一个值一路传到每个分片，分片的 `elapsed_s` 与父层重建的首跨快照因此同基。`pre_impl_s` 是 run 入口相对该基点的差值，随收尾样本落盘。

## 3. 依赖与红线

| 红线 | 约束 | 依据 |
|---|---|---|
| ETA 不拉引擎 | 静态 ETA 零引擎调用，计算只有只读文件加算术 | `tests/unit/test_mutation_eta_see1754.py` 的 `static` / `under_one_second` / `no_execution_change` 用例 |
| 逐完成事件 O(1) | 每个完成点只更新本分片的定长状态（窗口 32 个点、最近 4 个间隔、3 个标量），与 jobs 无关 | `tests/unit/test_mutation_eta_dynamic.py` 的 tick / overhead / bounded 用例 |
| run 级取值 O(J) | 读侧每读折叠 1 次，父层重建经 k 路归并、只在首跨处取值，无全量排序 | `tests/unit/test_mutation_eta_queue_see1754.py` 的 `test_rebuild_scales_linear_large_event_stream` |
| 零新增 I/O、线程、轮询 | 读侧折叠只读已有的进度分片；跟踪器在调用方线程内同步更新 | `tests/unit/test_mutation_eta_dynamic.py` 的 `TestNeutrality`、`test_no_threads_or_processes_spawned` |
| 不进指纹 | 动态字段不进 `plan_id`；进度分片与校准样本不进 replay 指纹 | `tests/unit/test_mutation_eta_dynamic.py::TestNeutrality`、`tests/unit/test_see1754_replay_fingerprint.py` |
| ETA 模块不反向依赖宿主 | `eta.py`、`eta_online.py`、`test_identity.py` 模块级只 import 标准库，函数内只 import `mutation` 包内模块与 `timing` | `grep -nE '^(import|from) ' src/godot_qa_toolkit/mutation/{eta,eta_online,progress,test_identity}.py`（2026-12-19，`34c430f`）；未守卫 |

## 4. 关键状态与副作用

| 状态 | 持有者 | 读写与生命周期 |
|---|---|---|
| 命令入口时刻 `COMMAND_STARTED_MONOTONIC` | `godot_qa_toolkit/__init__.py` | 进程内只读，包导入时取一次；直接调用库而未传 `command_started_monotonic` 时，分片退回 run 起点或跟踪器创建时刻 |
| 分片内跟踪器 `OnlineEta` | `progress.ProgressReporter` | 进程内、单线程；每个完成点追加窗口与逐完成点历史，线性于本分片位面；随 reporter 销毁 |
| 进度分片的 `eta` | 进度分片文件 | 每个完成点随分片原子重写；易失，run 目录保留 24 小时 |
| 校准样本 `.qa-cache/gqt-mutation-file-timing.json` | `eta.record_file_leg`（唯一写入口） | 每个目标文件最多 24 条、旧到新；run 收尾写入，dry-run 只读；损坏的数值字段整条跳过 |
| 锁文件 `gqt-mutation-file-timing.json.lock` | `eta._acquire_file_timing_lock` | 内容是持有者 pid；持有者进程已死即回收，活着则最多等 5 秒后放弃本条样本 |

## 5. 模型要点

**静态 ETA**（`eta.compute_eta`）。先判通道：与实跑仲裁同一判定，有效 jobs 为 1 或小规模域内成本先验判串行即 `serial`。再查本文件同通道的校准样本，没有就判 `unavailable`，不给点估。有样本时，估算由三段相加：经常性 CLI 相位的版本化先验 3.4 秒；可静态判定的固定项（成本先验里的基线阶段、地图缺失或过期的续新、导入缓存缺失）；工作量项，有稳态步长样本时取「轮数 × 步长中位数 + impl 固定开销中位数 + 尾段」，各取最近 8 条。区间是点估的 0.6 到 1.6 倍。

**分片内在线 ETA**（`eta_online.OnlineEta`）。步频取窗口最近 4 个间隔：以最快的一个为基准，剔除超过 1.8 倍的 canary 慢腿，对保留的最近 2 个取均值。剩余时间是「当前这条腿已跑掉的部分折抵后的一步」加上「其余位点各一步」，并行通道再加尾段。完成点不足 `min(12, total)` 或窗口不足两个完成点时是 `learning`，三个时长字段为空。

**run 级首跨快照**（`eta_online.run_level_checkpoints_from_histories`）。父层把各分片的逐完成点历史按时刻做 k 路归并，逐事件 O(1) 维护每个分片的完成数、首末完成时刻与最近 4 个间隔。run 级完成数首次达到 12 个、50%、75% 时各取一次值：所有在跑分片都有可信步频时是稳态，剩余取各分片排空时间的最大值加尾段；有分片还没有可信步频时取「队列感知」与全局完成曲线最小二乘外推两者中较大的一个，不估短。区间下界为剩余的 0.9 倍，上界为 1.25 倍，每个未稳或在飞超时的分片再给上界加 3 倍步频；只有最小二乘可用时取拟合区间。

**读侧折叠**（`eta_online.fold_run_eta`）。只用各并行分片当前 `eta` 的既有键：步频取分片的 `rate_sites_per_s`，只有一个间隔且明显偏慢的分片与尚无完成点的分片用池化步频（有足够间隔的分片步频的中位数）。完成点合计满 12 才给 `estimated`。尾段数值与来源由父层经分片上下文下发、写进分片的 `reasons`，读侧不另读校准史。

预登记常数都在 `eta_online` 与 `eta` 的模块级，看到 hold-out 结果之后不再调整：

| 常数 | 值 | 用在哪 |
|---|---|---|
| `LEARNING_SAMPLES` | 12 | 学习期与 `n12` 快照的门槛 |
| `WINDOW` | 32 | 分片内完成点窗口 |
| `SLOW_LEG_FACTOR` | 1.8 | canary 慢腿与在飞超时的判别倍率 |
| `INTERVAL_WINDOW` | 4 | 步频取样的间隔个数 |
| `TAIL_DEFAULT_S` / `TAIL_DEFAULT_S_M` | 0.40 | 尾段缺省先验，区间半宽 0.25 |
| `CANARY_UPPER_FACTOR` | 3.0 | 首跨快照上界的每分片余量 |
| `WORK_LO_FACTOR` / `WORK_HI_FACTOR` | 0.90 / 1.25 | run 级剩余的区间系数 |
| `CLI_PHASE_RECURRING_S` | 3.4 | 静态 ETA 的经常性 CLI 相位先验 |
| `FILE_TIMING_MAX_SAMPLES` | 24 | 每个目标文件保留的校准样本数 |

## 6. 模块落点与引用面

| 模块 | 放什么 | 谁引用 |
|---|---|---|
| `eta.py` | 静态 ETA、校准样本的读写与锁、尾段先验 | `cli.py`（`plan_only` 形态）、`runner_dryrun.py`、`runner_batch.py`、`executor.py`、`progress.py`、`caliper_parallel.py`、`eta_online.py` |
| `eta_online.py` | 分片内跟踪器、run 级首跨重建、读侧折叠、信封级 ETA 聚合 | `progress.py`、`merging.py`；`executor.py` 重导出聚合并保持原引用面 |
| `progress.py` | 进度 reporter（stderr 行、分片落盘、内建跟踪器）与读侧 `read_progress` | `runner.py`、`runhelp.py`、`executor.py`、`executor_impl.py`、`caliper_parallel.py` |
| `executor.py` | 编排门面：`run_mutation_files`、信封收尾、单文件投影里的 ETA 投影与校准回填编排、各道门与并行信封 | `cli.py` |
| `executor_impl.py` | impl 编排支撑：零引用门、单文件串行门、impl 快路径、settled 记录、结果注入簇、分片构建与诊断合并 | 经 `executor.py` 重导出 |
| `runner.py`、`runner_plan.py`、`runner_batch.py` | 单文件入口 `run_mutation`、mutant 循环、`_record_eta_actual` 回填：计划与 mutant 循环在 `runner_plan.py`，`run_mutation` 与 `_record_eta_actual` 在 `runner_batch.py`，`runner` 经模块级 `__getattr__` 转发两者的名 | `cli.py`、`executor.py`、`executor_impl.py`、`planning.py` 等 |
| `runner_support.py` | runner 支撑层：腿诊断与资源上限、超时披露、复检与挂起面、baseline-skip 决策、地图 parity 门 | 经 `runner.py` 重导出 |
| `runner_dryrun.py` | 前置探测与 dry-run 静态门、setup 与卡尺段、dry-run 的静态 ETA 计算、卡尺并行入口 | 经 `runner.py` 与 `runner_support.py` 重导出 |
| `test_identity.py` | 测试身份的键形归一，供 `equivalent_ledger.py` 与 `verdict_source.py` 共用 | `equivalent_ledger.py`、`verdict_source.py` |

引用面约定：支撑模块经门面重导出，`executor.*` 与 `runner.*` 的既有引用与测试替身缝保持有效；支撑模块回引门面时用函数内导入，读门面的可变全局时经 `runner.xxx` / `executor.xxx` 活绑定取值。各模块的文件头注释写明自己的边界。依据：各模块的模块级导入与重导出清单（2027-01-01，`b1b77255`）。

`runner.py` 的模块级可变状态与跨文件读写方（SEE-1768 A4）；跨文件读取一律经 `runner` 模块对象取值，模块级常量不在此表：

| 状态 | 写者 | 跨文件读写方 |
|---|---|---|
| `_LAST_RUN_STATUS` | `runner.py::_run_gut_on_project`，每腿记一次最近一次的具名状态 | `src/` 内没有读点，只有测试读取与打桩 |
| `_ACTIVE_ENV`、`_ACTIVE_SCRIPT`、`_ACTIVE_GATE_ROOT` | `runner.py::_run_single_mutant`，腿内切换、`finally` 复位 | `runner.py::_run_gut_on_project` 读出并经 `RunRequest` 注入执行层；测试直接打桩这三个名字 |
| `_ACTIVE_ALLOW_TESTS`、`_ACTIVE_ALLOW_SCOPE` | `runner.py::_activate_allow_tests` | `runhelp.py`、`reporting_worker.py`、`runner_support.py` |
| `_adaptive_timeout` | `runner.py::_loop_baseline` | `runhelp.py`、`worker_channel.py` |
| `_BASELINE_RED_MAP` | `runner.py::_loop_baseline` 整体重赋值；`executor_impl.py::_build_chunks` 原地并入快照红集 | `reporting.py`、`runner_plan.py`、`runner_batch.py` |
| `_FACE_SCRIPT_BY_BASENAME` | `runner_dryrun.py::_core_setup` 整体重赋值 | `reporting.py`、`reporting_worker.py` |
| `_LAST_LEG_TAIL` | `runner.py::_run_single_mutant`，腿收尾时写 | `runner_support.py`（挂起标记与进度解析） |

依据：对各状态名在 `src/` 的全文检索（2027-01-01，`b1b77255`）。

## 7. 已知限制

- `summary.eta_actual` 的 `scope` 标签是 `command_wall`，`wall_s` 的取值是 run 入口到执行返回的实现段，不含 CLI 相位。三条执行路径的键集一致（`scope`、`wall_s`、`channel`、`jobs`、`executed`、`baseline_source`、`calibration_recorded`、`dynamic`），但 `wall_s` 与整条命令的外部墙钟相差 CLI 相位，要整条命令的墙钟须外部计时。
- 读侧折叠的区间上界没有 canary 余量：`fold_run_eta` 里给未稳分片加上余量的分支不可达（有未稳分片时池化步频必为空）。Harden B09 判为构造性等价，只记录，未改代码。
- 并行卡尺的 run 级首跨快照用缺省尾段先验重建（`merging._file_summary`），并行编排路径另按校准史取尾段（`executor.py` 的单文件投影）；两条路径的快照在尾段数值与 `reasons` 的来源令牌上可以不同。读码结论，未实跑验证。
- dry-run 不经覆盖段，`executed_estimate` 含实跑时会归 `uncovered` 或 `load_time` 的位点，这类位点多时静态 ETA 偏长。读码结论，未实跑验证。
- 静态 ETA 在本文件没有同通道校准样本时一律 `unavailable`，首次运行某个文件或换了通道之后的那次 dry-run 没有点估。
