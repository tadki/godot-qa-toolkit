# ADR-0030：并发与资源决策统一交给性能模块 perf，按可用内存与 CPU 负载动态裁定并以机器级账本协调多进程

- **状态**：Accepted；其「动态上限二维取小」条款与静态计价表自 2026-12-31 起由 [ADR-0034](0034-measured-budget-and-batch-policy-closeout.md) 取代（D-012：容量改按实测输入计算，旧常数 0.75/权重 2/load1/12%/2048/1920/2688/5376 退出两条路数计算，仅作无实测回退并注明出处）
- **日期**：2026-12-23（Owner 裁决：审定设计方案并确认按实施计划开工）；补录于 2026-12-26
- **关联**：SEE-1796（设计与实施）、SEE-1800 / SEE-1802 / SEE-1803 / SEE-1809 / SEE-1811（实施与验收）；PR #138（分支 `shared/SEE-1796`）

## 背景

- 各命令原本各自按固定 CPU 公式 `max(2, cpu//2)` 决定并发（mutation 的 `jobs_cap` / `default_jobs`、`gqt gut run` 的默认分片数、引擎槽容量）。公式只看核数：不看可用内存，不看机器上的其它负载；同机多个 gqt 进程各自按公式开满额，唯一的跨进程约束是 `GlobalGodotGate` 的引擎槽数。
- 内存侧没有保护：单进程 `RLIMIT_*` / cgroup 内存硬顶已由 Owner 于 2026-12-09 撤销。
- Owner 提出四条硬性目标：① 运行时按当前可用内存与 CPU 负载动态计算并发上限；② 默认并发分片数不得超过该上限；③ 显式传入的 `--jobs` 与手工并发上限 env 同样受该上限封顶，超出时钳到上限并给出机器可读的具名披露；④ 同机多个 GQT 进程之间统一分配负载与资源预算。
- 验收读数（QA 第 4 轮，受验头 `c1577fe2`）：全量 pytest 6108 passed、10 环境 skip；standalone 真机门 8 分片 `nodeids=70, failed=0`，`budget_wait_timeout` 与 `budget_unavailable` 均为 0。

## 决策

Owner 于 2026-12-23 裁决采用下列方案（Owner 2026-12-25 追加入口收敛指示）：

1. **单点模块**：性能决策只在 `src/godot_qa_toolkit/gutexec/perf.py`（公开面）与其内部件 `_perf_entry.py` / `_perf_ledger.py` / `_perf_model.py` / `_perf_probe.py` / `_perf_run.py`；全部标准库。公开接口为 `ask(request)`（返回 `gqt-perf-plan/1` 计划）与 `hold(plan)`（返回 `Hold`，提供 `pool` / `dispatch` / `fanout` / `engine` / `current` / `disclosure`）。
2. **动态上限二维取小**：内存侧保留量 `max(2048, ceil(12% × M_cap))` MiB；CPU 侧 gqt 合计权重上限 `floor(0.75 × 有效核数)`，并按外部负载（`load1` 减去 gqt 已授权权重）折减，保底 1 路；批准数 = min(内存允许数, CPU 允许数, 请求数)。
3. **机器级账本**：`/var/tmp/gqt-perf-<uid>/`（env `GQT_PERF_BUDGET_DIR` 为唯一覆盖口），`coordinator.lock` 短互斥加每票 / 租约一个 flock 文件；活租约只按 flock 判死，无 TTL、无心跳；准入不做二次扣减，已占用按 PSS 计并以承诺额封顶加回；排队先来先服务，队首买不起最小包时允许有界小单旁路，过期票由对端清理。
4. **计价**：单位包按「基础额 + 每单位额」计（如 mutation 每包 1920 + 5376 MiB、权重 2；分片类每片 2688 MiB、权重 2；`extra_engine` 补额权重 1；`ast_worker` 512 + 512 MiB、权重 1）；静态单进程命令登记权重 1 且不等待。
5. **预算不足时排队而非降级**：等待上限 `min(等槽上限, 180 秒)`，超时报 `budget_wait_timeout`（exit 1、stdout 单 JSON）；账本目录不可用时报 `budget_unavailable`（fail-closed）；绝不无账降级串行。
6. **封顶与披露**：默认并发、显式 `--jobs`、`GQT_MUTATION_JOBS_CAP`、`--shard-width` / `--gherkin-shards` 及其 env 都不超动态上限；显式 `--jobs 1` 恒为 1；显式值被压小时 `jobs_limit_reason` 取 `memory_budget` 或 `load_budget`（env 上限最紧时保持 `jobs_cap`）；对外 JSON 只新增 `summary.perf`。
7. **只读预览与回退**：`--dry-run` 只走预览口径，不排队、不登记租约、不写账本；应急回退 `GQT_PERF_SCHEDULER=legacy_cpu_only` 退回旧 CPU 公式且不参与账本，stderr 告警并在 `summary.perf` 的计划 `mode` 披露。
8. **运行中重看**：采样缓存 1 秒，最早每 30 秒重看一次负载；降档对后续派发生效，升档需连续两次重看稳定且每次加 1 路；不终止在跑的 worker 与引擎。
9. **入口收敛**：perf 的申请与持有只存在于核心运行模块入口（统一入口门 `cli_entry_gate`、地图续新、测量、gut run 分片执行、mutation 执行层、gherkin 核心入口、引擎门）；命令处理器不含 perf 申请、持有与披露拼装；命令级 `summary.perf` 由 perf 单点登记、`cli_envelope._emit` 单点投影。

## 备选方案与否决理由

- **固定 CPU 公式 `max(2, cpu//2)`**：不看内存与外部负载，多进程各自开满额。否决；该公式只保留为引擎槽容量缺省与回退模式的公式。
- **单进程 `RLIMIT_*` / cgroup 内存硬顶**：Owner 已于 2026-12-09 撤销，本期不恢复。
- **TTL 或心跳租约**：进程被 `SIGKILL` 后留下死账。否决；flock 由内核在进程死亡时释放，天然无死账。
- **按 PID 出生凭证判活**：租约文件的 flock 已能区分死活，无需再核对进程身份。未采用。
- **按 RSS 计已占用内存**：COW 共享页被重复计入。否决；改用 PSS。
- **额度不足时无账降级串行**：多人同时降级仍可能叠加成 OOM。否决；改为排队加具名超时。
- **常驻 sidecar 做遥测**：节拍已足够稀疏，不值得为此多养一个常驻进程。否决。
- **在各命令处理器逐个接入 perf 并拼装 `summary.perf`**：覆盖散落在十几个文件，逐命令补披露。否决（Owner 2026-12-25 指示）；改在核心运行模块入口接入。

## 后果与代价

- **收益**：默认与显式并发都不超过机器当前余量；同机多个 gqt 进程共用一本账；预算问题全部具名可诊断；「开几路、等多久、留多少余量」只有一个决策点。
- **代价与约束**：
  - 新增机器级目录与文件锁；目录不可用、被他人预占或磁盘满时命令 fail-closed（exit 1）。
  - 高负载下命令会排队，最长多等 180 秒；显式 `--jobs` 可能被压小并披露原因。
  - 新增或改动预算获取点必须经 `resolve_entry_plan`（或 `thread_window_plan`）取计划，不得直连 `ask`。
  - 程序化直调命令处理器（绕过 `cli.main`）不自动投影命令级 `summary.perf`，需要时显式调用 `perf.open_command_scope()`；此项为 Leader 裁决（D-010），Owner 终批可推翻。
  - 旧版 gqt 进程与其它负载不入账，只经可用内存与 `load1` 间接计入。
  - `--jobs` 的 `--help` 默认并发文案已同步为动态上限口径（Owner 2026-12-26 裁决：修改后再合并）；`mutation/executor.py` 有两项 `cc>15`，由 SEE-1814 重构一并治理（Owner 2026-12-26 裁决）。
