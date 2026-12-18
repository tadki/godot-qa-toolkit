# 测试侧约定：ETA 准确率验收

本文讲 `tests/integration/eta_dynamic_acceptance.py` 怎么证明 ETA 的准确率：在真机上采集 calibration 与 hold-out 两组 run，再按固定判据评分。它不是 gqt 的一级命令，也不在 pytest 快车道里。口径本身定义在 [mutation-disclosures.md](../contracts/mutation-disclosures.md)「耗时估算（ETA）」条，模型结构见 [mutation-eta.md](../architecture/mutation-eta.md)，取舍见 [ADR-0023](../adr/0023-mutation-eta-online-and-read-side-fold.md)。评分的纯函数面由 `tests/unit/test_eta_dynamic_score.py` 钉住。

## 采集怎么做才可信

| 做法 | 内容 | 防的是什么 |
|---|---|---|
| 两个集合、各自持久的工作根 | calibration 与 hold-out 各用一个合成轻量工程（不少于 16 个可变异位点，带绿测、GUT 与 recipe），预建归属地图；每个集合的第一条 warm-up run 只吸收冷启动，不入证据 | 首跑冷启动与地图缺失污染初始估计 |
| 逐 run 强制真实执行 | 每条 run 之前清掉 resume-v2 台账；校准史、地图与 prewarm 保留 | 差分复用让位点不真跑 |
| 冻结 calibration 快照 | hold-out 根的校准史从 calibration 根拷来并另存到 `holdout-frozen/`；每条 hold-out run 之前恢复这一份，记下 `gqt-mutation-file-timing.json` 与 `gqt-mutation-cost-priors.json` 的 sha256 前 16 位 | 后一条 hold-out 消费前一条的样本 |
| 同工作量、同参照 | 验收的 dry-run 与正式 run 用同一个 `--budget`、`--jobs` 与 `--select full`；外部墙钟取进程启动到真实退出（有 pidfd 时精确等退出，没有时退回 1 秒轮询并如实量化） | 估算与实跑的位点数错配；1 秒量化掩盖误差 |
| 负载窗口自然形成 | run 前与真实退出后各取一次 loadavg，按 idle / light / loaded / heavy 分桶；run 之后等负载落回再做下一条（hold-out 最多等 240 秒，其余 30 秒） | 连续 run 自增负载，冷却值冒充窗口证据 |
| 证据绑定代码头 | 每条证据记 `git rev-parse HEAD`；已有证据的代码头与当前不一致时拒绝沿用（退出码 2），`--force` 才重采 | 换头之后新旧证据混用 |
| 旁路采样只供对账 | 外部每秒读一次进度分片（只读本 run 的分片），经读侧折叠生成 run 级时间线 | 产品侧零轮询；采样结果不参与判分 |

run 的编排（核对基准 2026-12-19，源码 `34c430f`）：calibration 串行 3 条、并行 3 条，hold-out 串行与并行交替各 3 条。并行是 `--jobs 4`；hold-out 并行的 `--budget` 是 17，其余是 50。

## 操作与判据

前置：机器上有真引擎与 GUT addon（环境变量 `GQT_FORMS_GUT_DIR`，或传 `--gut-dir`）。不得制造或施压共享机器的负载。命令都在仓库根目录执行。

```bash
# 看用法与旗标：两个子命令 run-all 与 score；通过时退出码 0
PYTHONPATH="$PWD/src" python3 -m tests.integration.eta_dynamic_acceptance --help

# 采集：真机 6 个 calibration 与 6 个 hold-out，证据写 build/eta-dynamic-evidence/
PYTHONPATH="$PWD/src" python3 -m tests.integration.eta_dynamic_acceptance run-all \
  --godot <godot> --gut-dir <GUT addon 目录>

# 评分：通过时退出码 0，不通过时退出码 1；结果写 build/eta-dynamic-score.json
PYTHONPATH="$PWD/src" python3 -m tests.integration.eta_dynamic_acceptance score \
  --require-runs 6 --max-initial-error 0.30 --max-online-error 0.10

# 评分逻辑的回归：纯函数面与 score 子命令的退出码，快车道，不需要 Godot
PYTHONPATH="$PWD/src" python3 -m pytest tests/unit/test_eta_dynamic_score.py
```

`run-all` 的 `--workroot` 缺省是 `/tmp/eta-dynamic`，`--evidence` 缺省是 `build/eta-dynamic-evidence`；`score --evidence` 的缺省与它一致，`--godot` 缺省取 `GQT_GODOT_BIN`，没有就是 `godot`。

| 检查 | 命令 | 通过条件 |
|---|---|---|
| 用法可读 | `--help`（上文） | 退出码 0，列出 `run-all` 与 `score` |
| 评分逻辑 | `pytest tests/unit/test_eta_dynamic_score.py`（上文） | 退出码 0 |
| 真机验收 | `run-all` 之后 `score`（上文） | `score` 退出码 0，输出的 `verdict` 是 `passed`、`failures` 为空 |

`score` 逐项判的是：

- calibration 与 hold-out 各不少于 `--require-runs`（缺省 6）条。
- 每条 hold-out 至少 16 个有效位点。
- 初始估计：有数值时相对误差不超过 `--max-initial-error`（缺省 0.30）；没有数值时，原始 dry-run 的 `summary.plan.eta` 必须是 `status=unavailable` 且 `reasons` 非空，否则不通过。
- 数值初始估计按通道各不少于 2 条，不能全部以 `unavailable` 规避。
- 在线：`n12` / `p50` / `p75` 三个首跨快照都在，各自 `total_estimate_s` 相对外部墙钟的误差不超过 `--max-online-error`（缺省 0.10）。参照是 `wall_external_s`，不是 `eta_actual.wall_s`。
- 各条 hold-out 的两个冻结快照摘要都在，且分别完全相同。
- 全部证据的 `code_head` 是同一个非空、非 `unknown` 的字符串。
- hold-out 的负载窗口不少于 2 档。

`score` 写出的 JSON（schema `gqt-eta-dynamic-score/1`）里另有 `calibration_rows` 与每条 hold-out 的 `checkpoint_estimates`：前者披露校准集的误差但不判分，后者是外部采样时间线上的估计值，只供与产品内部的快照对账。

## 已知边界

- 需要真引擎；采样、墙钟与负载窗口都只在真机上有意义。整轮采集要跑 12 条真机 run，外加每个集合一条 warm-up，不是每次改动都要跑。
- 等不到第二个自然负载窗口时 `score` 如实判不通过，不制造负载来凑。
- `--evidence` 与 `score` 的输出路径都相对于当前目录；在仓库根执行会写进 `build/`，该目录不进版本库。
- 评分只认 hold-out。calibration 集的 run 参与过校准史的形成，不能拿来证明精度。
- 最近一次通过的完整证据在 SEE-1754 的评论 `01a28ab1-9874`（代码头 `bf60cd1`，评分通过）。
