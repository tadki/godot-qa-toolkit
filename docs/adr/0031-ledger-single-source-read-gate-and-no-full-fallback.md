# ADR-0031：账本路径以逐记录判据为单源、环境子键分三层并取消全量回退

- **状态**：Accepted（Owner 裁决与 Leader Atlas 复核裁定分项标注）
- **日期**：2026-12-26（Atlas 复核裁定日；2026-12-27 补录）
- **关联**：SEE-1818（承接 SEE-1806，SEE-1794 第 3 块），PR #139（`shared/SEE-1806`）；修订 [ADR-0029](0029-ledger-key-immutable-objects-and-transition-gates.md) 第 3、4 点；接口见 [ledger-interface.md](../contracts/ledger-interface.md)，模块边界见 [ledger.md](../architecture/ledger.md)

## 背景

ADR-0029 定的过渡形态是组合读门（整图六面因素 ∪ 记录失配）加补不齐时一次全量回退，环境子键只有 `recipe_hash_pristine` / `report_recipe_hash` 两面。落在实处的后果（《定案总计划》4.2 表「现行做法」列与第五节实测）：`project.godot` 的注释或窗口尺寸、排除项说明文案、输出路径这类不进 key 的字段一变就整图过期；两臂共用一套配方，改 Gherkin harness、`ops_version` 或单条 `.feature` 也让 GUT 记录一起过期；改一个文件也全部文件重插。两套判据并存时，`status` 报出的过期原因与账本补跑面不同源。另有两项已登记的缺口：`_heads_lock` 宽捕 `OSError`，真实 IO 错误也按锁竞争重试到 30 秒超时；子键求值在一次读取内对同一文件重复哈希（ADR-0029 的 R-2）。

## 决策

核心：有账本时新鲜度只有一个判据源 `ledger_gate.records_state`；环境子键分三层、按臂各进各的记录；补不齐具名失败，不走全量。除注明外为 Leader Atlas 2026-12-26 复核裁定（实施计划 v2 复核，A～G）：

1. **判据单源**（Atlas 2026-12-25 定口径；Owner 裁定「不许以过渡名义假成功或混用两套判据」，裁决日期未核实）：账本路径的 `status` / `view` / `refresh` 只看 `records_state` 的 R（记录失配）+ M（缺记录）+ T（目标差集），不叠加整图六面因素；失配逐条具名列出（身份、类别、原因、文件或子键点路径），不截断。
2. **取消全量回退**（Owner 裁决，同上）：补跑后仍有失配即 `ledger_round_fail` 具名失败，兼容图还原续新前字节；`refresh` 成功等价于记录全部 fresh 且导出对齐。无账本路径装填后的首次写回同样不再兜底。原因码 `ledger_records_unfilled_full_fallback` 与 `heads.meta.ledger_fallback` 披露块退役。
3. **执行器选择不是兜底**（裁定 D、E）：某启用臂在册身份全部过期且数量不少于 `30` 时，该臂改走现行完整测量通道；只在开跑前按过期集合判定并经 `outcome.executor` 披露，写回与复检仍逐记录。账本路径取消校准到期全量，重跑面比例上限只保留为这一阈值。阈值依据是仓内留存估算：逐脚本约 8.9 秒、两臂全量约 4 分钟，30×8.9 ≈ 4.5 分钟与全量相当（真实耗时归 QA 披露）。
4. **三层环境子键与臂拆分**（《定案总计划》4.2；D8 Owner 2026-12-23 批准，D9 Owner「臂拆分肯定要做」）：公共层进所有记录（Godot 二进制与版本、gqt 版本、插桩代码摘要、Autoload 名到路径映射），GUT 臂层只进 GUT 记录（gutconfig 执行结构、GUT 插件版本与摘要），Gherkin 臂层只进 Gherkin 记录（适配器与接线摘要、`ops_version`、排除的 feature 键）。不进子键的字段改了零过期。批内求值：读侧一次求值内每个（臂，车道）至多求值一次、同一文件至多哈希一次，写回同批同口径，不加模块级缓存。
   **修订（D-013，Owner 2026-12-30 答卡裁决 D）**：公共层的「插桩代码摘要」（`instrumentation_sha256`）已删除，工具变化只看 `gqt_version`；同版本号下改量法账本不察觉是已知边界。取代本条原「插桩代码摘要进公共子键」的做法。
   **再修订（D-013 返工第②步，Owner 2026-12-30「不要搞这个 timeout 上限」「建账与增量用最优方式跑」指令）**：账本原生续新公开入口 `refresh_ledger` 的 `timeout_s` 默认改为 `None`（不再默认 600s 截断，亦不默认派生总预算），挂死改按「输出或 CPU 有无进展」判定并具名退出；续跑支持按批次断点跳过已完成部分（环境快照与选测未变前提）；`collect_record_inputs` 对 `lines` 只取非空命中键（空列表未命中不入输入——修实现缺陷，定案 4.1 输入超集原则不变）。细则见 `docs/contracts/ledger-renewal.md` §6。
5. **建图范围只做差集**（裁定 B、C）：新纳入与内容已变的已登记文件只插这些文件的测量，新事实并入未过期的记录；移出只含盘上还在的文件，零引擎摘除并重算 key；已删除的文件走记录过期。
6. **Gherkin 臂停用时冻结并豁免**：唯一开关 `GQT_MEASUREMENT_GHERKIN_DISABLED`，只看运行时；停用时该臂记录读门豁免、写回跳过、投影为 `disabled` 形态。补跑腿失败时有效 GUT 记录照写，Gherkin 指针与臂状态不动，`refresh` 具名失败（裁定 G）。退役变量 `GQT_MEASUREMENT_ACCEPTANCE_DISABLED` 在场即 fail-loud。
7. **`_heads_lock` 收窄**：只有锁竞争的 errno 才重试到超时并抛 `MapLockWaitTimeoutError`；其它 IO 错误立即原样上抛。

## 备选方案与否决理由

- **保留组合读门（六面 ∪ 记录失配）**：否决（Owner 裁定）。两套判据并存，`status` 报出的原因与补跑面不同源；整图因素继续让不进 key 的字段变化触发过期。
- **补不齐时一次全量回退**：否决（Owner 裁定）。以「过渡」名义把补不齐洗成成功，掩盖没跑成的记录；代价是补不齐时命令失败，由调用方修复后重试。
- **把执行器选择做成失败后的兜底**：否决（裁定 D）。失败后改走全量会让具名失败失去判别力；只在开跑前判定并披露。
- **三层子键各自重算整图配方**：否决。`build_recipe` 与逐记录判据无关，重复跑只会拖慢读路径；改用窄源求值，`build_recipe` 调用数为 0。
- **`_heads_lock` 继续宽捕 `OSError`**：否决。真实 IO 错误空等 30 秒再报成锁超时，掩盖原因。

## 后果与代价

- **收益**：不进 key 的字段变化零过期；两臂互不牵连过期；`status` 的失配清单就是补跑面。
- **读路径开销**：账本 fresh 时 KOL（618 个生产 `.gd`，账本 4736 个身份）单次 `status` 中位 12.703 秒（区间 12.299～12.905）、`view` 中位 12.861 秒（区间 12.751～13.077）；每次读调用 `discover_scope` 一次，单次求值约 1.6～1.8 秒，其余是逐记录重算（QA 第 9 轮 2026-12-27 实测，受验头 `27b3de24`，评论 `01a2b32b-049a-7007-8971-9ace677baae4` 附件 `kol_timing_r10.json` 与 `kol_status_repass_r10.log`）。
- **行为变化**：补不齐由「兜底后成功」变为具名失败；非插桩的 `gqt gut run`（冷分片）与 `gherkin run` 默认在工程 `addons/` 下临时写一个「当前测试」标记钩子文件，运行结束删除。
- **已知限制**：仍有消费方直读 `.qa-cache/attribution-map.json` 或沿用旧六面判据（`risk/map_measure.py`、`mutation/testscan.py`、`mutation/truth_select.py` 等），接入统一接口归第 4 块 SEE-1807，清单见 [ledger-consumers.md](../architecture/ledger-consumers.md)。第 4 块完成即终态，不设第 5 块（Owner 裁决 D-001，2026-12-25）。

## 补充修订（D-014 批，2026-12-30）

- 选择性续新输入摘要只计 `lines` 非空命中键（`[]` 未命中不计入「上次跑到的生产文件」，定案 4.1 输入面原则不变）。
- 规划容量公式里的 `0.25`/`2`/`0.12`/`1920` 为 **B06e 待校准遗留常量**（此前第②步文档/注释误写为「Owner D-012 裁决给定」，已更正并在来源串如实标注 `pending B06e calibration`）。
- 分批改由实测单位执行成本与冷启动开销经 `k=ceil(sqrt(c/u))` 推导（单批预期墙钟上界 `c+sqrt(c*u)+u`），断点续跑只补未完成批次并完整收割恢复批 CSV 日志；裸启内存探针一律隔离 `HOME`/`XDG`/`TMPDIR`。
