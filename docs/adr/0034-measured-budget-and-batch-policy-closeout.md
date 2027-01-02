# ADR-0034：并发预算改为实测输入计算（§SPEC-065）并收尾分批政策（§SPEC-058/068），取代 ADR-0030 的计价与 CPU/内存上限条款

- **状态**：Accepted（取代 [ADR-0030](0030-dynamic-concurrency-cap-via-perf-and-machine-ledger.md) 的「动态上限二维取小」条款与静态计价表；ADR-0030 其余条款——单点模块、机器级账本、多进程协调、GlobalGodotGate 项目目录锚定——继续有效）
- **日期**：2026-12-31（B06e-1）
- **关联**：SEE-1825 §SPEC-065/066/067/068；D-012 Owner 裁决（「CPU 完全就是拍脑袋定的，我们用多少 CPU 是计算出来的」）；PR #158（`shared/SEE-1807`）

## 背景

ADR-0030 的容量公式带一组没有出处的常数：CPU 留 25% 余量、每路权重 2、拿一分钟平均负载（load1）当当前负载；内存保留 12%、保底 2048 MiB、基础额 1920 MiB、单价 2688/5376 MiB、上浮 8%。D-012 裁决点名这些是拍脑袋值：极限负载、当前负载、余量、每路实占应当是**算出来**的，不是拍出来的。此外 load1 是一分钟滞后平均，在真实并发上来后把「自己造成的负载」误当外部负载折减，形成正反馈自锁（本批实测复现：并发放大后租约 `external_load_weight(load1, committed)` 使所有新引擎 15 秒饿死）。

## 决策

### 1. 容量公式（`runplan/measured_capacity.py` 单出处）

- **CPU 路数** = `floor((极限核数 − 实测当前 CPU 实占核数) ÷ 每路实测 CPU 核数)`。极限核数取配额（cgroup `cpu.max`）后的有效核数，其次 affinity，其次 `cpu_count`；当前负载为 `/proc/stat` jiffies 两次采样差分 × 极限核数（全部进程，含其它 gqt 进程），**不用 load1**。
- **内存路数** = `floor((可用内存 − 实测保留需求 − 基础额) ÷ 每路实测独占内存)`。
- **机器容量** = `min(CPU 路数, 内存路数)`；余量或可用额不为正时判 **0 路并具名原因**（`zero_reason`），绝不借 `max(1,…)` 或固定比例放大。
- 实现层：`optimal_renew_plan`（续新规划）与 `static_budget(measured_cap=…)`（执行期 runplan 宽度）都吃这套输入。

### 2. 旧常数退出方式

`PROFILES`/`POLICY` 静态表**保留原文不动**（既有 U1 基线审计与静态回退口径不变），但规划侧把 `MeasuredBudgetParams` 显式传进 `build_plan` 时，`build_plan` 通过 `gutexec.measured_budget.apply_profile_overrides` 以**不可变浅拷贝**替换单价（`mib`）、每路权重（`weight`）与基础额（`base_mib`），`reserve` 用保留需求（可用内存内额外安全余量），CPU 总权重预算用实测余量——静态值仅在「尚无任何实测」时回退，其出处、取值依据与适用范围即本节与契约文档 §6.4。旧常数从两条路数的计算中退出。

### 3. 公式与租约同一把尺（显式参数传递）

实测预算参数（极限核数、基线占用、每路核数/内存、保留、基础额）由规划侧 `attrmap/measured_plan.py`（职责单源，原 `ledger_cycle._measured_concurrency` 整块拆出）组装为不可变参数对象 `gutexec.measured_budget.MeasuredBudgetParams`，经 `plan["measured_budget_params"]` → `exec_cycle_legs` → 腿门面 → `RunOptions.measured_params` → `perf_req["measured_budget_params"]` **显式传参**进入执行期预算租约的 `build_plan`／`_plan_grant`／`_fit_unit_set`——链路上任何一层都不读进程环境变量、不写运行时快照、不持模块级缓存（Owner 2026-12-31 裁决：杜绝为过行数红线的压行与内部环境变量暗道，参数一律显式传参、职责拆新文件）。校准文件入口同样是显式的：§SPEC-066/067 采集脚本把校准 JSON 放到项目根固定路径 `.gqt-measured-budget.json`，`measured_plan.read_calibration` 只读这一个显式位置。

### 4. CPU 实测口径细节（全部为标明出处的政策值）

- `CPU_SAMPLE_WINDOW_S = 0.25`：`/proc/stat` 采样窗口，取值依据是 0.25s 内每核约 25 tick，足以抑制瞬时抖动且不像 load1 滞后一分钟。
- 每路 CPU 核数无实测时回退 `1.0`（标 `estimated`，单核串行基线估计）；不回退到权重 2（拍脑袋值）。
- 每路内存无实测时回退静态先验单价 2688 MiB（标 `estimated`）；有上一轮真实子进程峰值 RSS（`renew-unit-costs.json` 的 `peak_child_rss_mib`）时用实测峰值。
- 内存同构：内核可用内存（`MemAvailable`，受 cgroup 余量约束）已净扣其它进程实占，**这就是内存余量**（极限 = 内存总量、当前负载 = 其它进程实占）；「保留需求」只能是**可用内存之内额外留出的安全余量**（默认 0；`extra_engine` 额外预留单独计入），绝不把 `MemTotal − MemAvailable` 或非 gqt 进程 PSS 再扣一次（首交曾重复扣减致 16 核机器仅 2 路，返工 T1 修正）。校准文件每路内存键为 `per_lane_mem_mib`，规划侧映射进 `lane_mem_mib` 并标 `measured calibration file`；用了回退值的字段全部进 `estimated_fields`。
- `EXTRA_ENGINE_RESERVE_CORES = 2.0`（另含内存侧等价预留 2 份每路内存）：为 D-002 第 2 引擎短等补额（`extra_engine`）预留的额度，两臂并发最多同时申请 2 份。**公式侧扣这 2 份、租约侧不扣**（公式 `reserve_mem_mib`/`cpu_busy_cores` 计入预留算出业务容量；租约预算基线 `lease_baseline_busy_cores` 与 `params.reserve_mib` 取不含预留的基线）——公式给出的业务路数全部占满后，租约账上仍多出 ≥2 核/≥2 份内存额度给 `extra_engine` 立即获批。若两侧同扣预留，账上并没有真正多出额度，业务占满后 `extra_engine` 会被挤到 0。内存预留只含「可用内存内额外余量」，绝不含已被内核可用内存扣除的非 gqt 进程占用（T1）。修掉的旧自锁：租约 CPU 折减不再用 `load1 − committed`（正反馈误扣），已承诺额度只由账本 `committed` 扣一次。

### 5. 分批政策收尾（§SPEC-057②/058/068）

- 启动开销占比政策值 **α = 0.01**（原 0.1，按 §SPEC-058① 校准：比值 R=ideal/c 达 1 万时额外波次启动开销占理想工作时间 ≤1%；§SPEC-057② 的「一成」标注「待 B06e 校准」就此落地）。
- **R ≥ 100 万时一批有效工作时间 ≥ 900× 冷启动**：批数上限 `b_cap_unit = n ÷ ceil(900c/u)`；R < 1e6 不生效（不为一万倍以下规模引入无谓约束）。
- **批大小为 1** 仅当 `n ≤ width` 或 `u ≥ c`（`batch_policy.bs1_respects_boundary`）。
- **一次中断最多损失份额**（最坏口径：在途批全部丢失）= `min(1, min(width, batches) × batch_size ÷ n)`（乘积超总量时按物理上界封顶 1——批大小向上取整带来的多余部分物理上不存在）；**单批份额** `batch_size ÷ n` 另列；两者在 `batch_derivation`（`loss_share`/`loss_share_worst`/`loss_share_single_batch` + `loss_share_semantics`）与夹具报告都写明口径。§SPEC-057① 的两句旧话（「总量放大十倍批大小严格变大」「不出现一单元一批退化」）由 §SPEC-058 取代。
- **首轮无拟合不拿裸启动墙钟切波**（§SPEC-068③）：首轮计划为两组拟合样本（`first_run_sample_groups`：`m1=max(1, n//8)` 与 `m2=2*m1` 各 ≥2 批，`batch_sizes_plan` 精确列表含尾批，总大小恒等于 n），经 runplan `explicit_batch_sizes` 一次执行切出精确批；本轮写回 `renew-unit-costs.json` 后拟合成立则后续波按实测 u/c 推导，OLS 被拒（负斜率/组不良态）则如实标 `estimated` 并保留 `fit_skipped_reason`（`first_run_sample_done` 落盘后不再重复样本组执行，改走均匀估计批）。
- **断点轮批划分稳定化**：`_leg_ck_key` 是批内单元集合哈希，划分变则已完成批重跑。现场 CPU 抖动曾使批数在轮间漂移（3 批×16 与 4 批×12 错位重跑）；现只要断点文件含已完成腿（提交成功即清除，生命周期对齐），下一轮 `stabilize_plan_for_checkpoint` 沿用上一轮批大小列表与并发宽（`renew-batch-plan.json` 同目录同生命周期），保证断点精确命中、只补未完成批。

### 6. 判别测试与实测校准

- §SPEC-065/068 判别测试（`test_see1825_budget_measured_formula`、`test_see1825_batch_policy_closeout`，另按 §SPEC-058 更正 `test_see1825_batch_overhead_bound` 与 `test_see1825_renew_runplan_optimal`）在合成实测输入上网格核对公式结果，各带新旧公式可区分的对照；实现前 RED 证据存档。
- §SPEC-066 采集脚本（`check_see1825_budget_measure.py`）在隔离副本量出：每 Python 工人 PSS/USS 双口径、每路引擎 CPU/内存（均值/P50/P95/峰值，活跃窗口口径）、保留需求、基础额、gqt 全进程 CPU 合计守门（超极限即失败并记时段）；先小夹具跑通再上 KOL 副本。
- §SPEC-067 校验脚本（`check_see1825_budget_calibrated.py`）用校准 JSON 在 KOL 规模副本实跑全量建账 + 增量续新，核全 fresh、无未执行、环境变化 0、CPU 不超极限、计划值全部实测或显式参数（估计标明）。

## 影响

- 续新两臂并发与批数从「静态先验钳制」变为「实测公式 + 租约同尺」；同机并发放大后有界且不 self-lock。
- `gutexec/_perf_model.py` 新逻辑放新模块 `gutexec/measured_budget.py`；`attrmap/ledger_cycle.py` 的续新规划职责放 `attrmap/measured_plan.py`；`ledger_cycle.py` 实际 803 行（超 800，按 Owner 分工不拆不压，原样转整理阶段处理）。
- 不做（B06e-2 边界）：收割写回、插桩与槽准备压降、选择性续新准备占比、读仓输入审计器盲区；全局引擎闸保持按项目目录锚定（Owner 2026-12-23 裁决）不变。
