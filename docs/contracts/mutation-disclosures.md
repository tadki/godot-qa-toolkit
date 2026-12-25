# mutation 契约：输出与披露

> **CLI 入口**：`gqt mutation`（入口见 [mutation.md](mutation.md)）
>
> **源码入口**：`src/godot_qa_toolkit/mutation/`（`reporting.py`、`progress.py`、`identity.py`、`eta.py`、`eta_online.py`）
>
> 公共信封、退出码总表与公共旗标见 [envelope.md](envelope.md)；本文只定义本域的增量。全部分册的导航见 [../contract.md](../contract.md)。
>
> 实现与本文冲突时以代码为准并回改本文。

## 1. 披露治理（键只加不改；未触发披露条件时零键增量）

- **截断**：位点数超过 budget 时 dry-run 与正式跑均带 `summary.budget_truncated: true`，并同场给 `total_sites`（截断前全量）、`budget`（dry-run 亦落 summary）与 `executed_estimate`（dry-run）/`executed`（正式跑）。
- **并发**：`jobs` 恒为**真实生效并发**；显式 `--jobs` 高于生效并发时披露 `summary.requested_jobs`（钳制前请求值）与 `jobs_limit_reason`。`jobs_limit_reason` 词表：`selection_groups` / `mutation_sites`（单元钳制——分别按签名组数与组内分片后的片数）+ `jobs_cap` / `memory_budget` / `load_budget`（显式值被动态上限压小：`GQT_MUTATION_JOBS_CAP` 最紧时取 `jobs_cap`，CPU 负载维最紧时取 `load_budget`，否则取 `memory_budget`；上限口径见 [envelope.md](envelope.md)「性能预算与命令级披露」）/ `serial_fallback`（单文件在 `file` / `full` 选面下、按 budget 封顶的位点总数不超过生效 jobs 时退串行）/ `cost_prior`（同一选面下成本先验判串行）/ `caliper_serial`（显式 `--jobs > 1` 的卡尺未进入并行：`--mutation` 恒属此档；`--lines` 的至多一个 retry 位点、基线安全回退等串行形态也在此档）。**并行 `--lines` 的披露**：显式 `--jobs > 1` 时 `requested_jobs` 恒在场，`jobs=min(有效 jobs, 片数)`、`chunk_slices=片数`；有效 jobs 被 cap 钳制时 reason 取 `jobs_cap` / `memory_budget` / `load_budget` 之一（口径见词表），否则片数小于请求值时 reason=`mutation_sites`，无钳制则不落 reason。其他路径的 **`requested_jobs` 落键面**：cap 钳制（生效值 < 显式请求）与三种串行原因时在场；只有单元钳制且 cap 未钳制时不落该键。单元钳制与 cap 钳制并存时 reason 取单元钳制那一条（有效并发由更小的一方决定）。三种串行原因仅在显式 `--jobs > 1` 时披露——`--jobs 1` 即请求本身、未显式传值时零键增量。
- **换面**：显式 `--tests` 面窄于目标位点的归因测试面时（判定只在默认行级 / `fn` 选面下做，`file` / `full` 选面不做比对），`summary.test_selection.explicit_tests_narrower={attribution_scripts, selected_scripts}` 且 stderr 一行精简警示 `mutation: explicit --tests face is narrower than the target's attribution face (<selected>/<attribution> scripts) — verdicts may under-report kills`；覆盖全部归因测试或无映射时不落键、不打印。不扩大用户的显式选择，纯咨询披露。
- **复用**：差分复用被评估时 `resumed` / `diff_skipped` / `killed_by_certificates` 恒在场（零复用 = `resumed:0`、空列）；「全复用 + 部分未覆盖」定终态的 note 如实写「N covered site(s) diff-skipped (reused); M uncovered site(s) not executed」。`--mutate-all` 下全位点执行、`diff_skipped` 空列。
- **低超时**：显式 `--timeout` 低于默认 600 时 stderr 一行提示（`mutation: --timeout <N> is below the 600s default — timeouts are raised as their own verdict and block the ok gate (slow survivors surface as timeout, not killed)`）并落 `summary.timeout_below_default: true`；等于/高于默认零输出。
- **invalid 聚合**：`summary.invalid_by_kind` 按算子 kind 聚合，合计恒等于 `invalid_mutants`；零 invalid 时键缺席。
- **等价账本的系统条目与 `operator_type_filter`**：必然无效或无法可靠评分的变体由等价账本剪除（条目与生效条件见 [mutation-equivalence.md](mutation-equivalence.md)），算子只管生成。`summary.operator_type_filter` 的键是系统条目 id，值为命中数：`EQ_AOR_STRING_CONCAT`、`EQ_AOR_FORMAT_PERCENT`、`EQ_ROR_NULL_ORDER`、`EQ_ROR_STRINGNAME_ORDER`、`EQ_ROR_OBJECT_ORDER`、`EQ_ARITH_ZERO_ADD`、`EQ_ARITH_ZERO_SUB`、`EQ_ARMSWAP_SYMMETRIC`、`EQ_EMPTY_STRING_ORDER`。合计等于被剪掉的候选数；没有命中时不落该键，dry-run 与正式跑同键（并行父层同口径）。被剪位点的去向在 `summary.site_decisions`（`equivalent(system:<条目 id>)`），逐条明细在 `summary.equivalent_pruned.items[]`；类型判不了的位点照旧生成（运行期仍可能 invalid）。

## 2. summary 机制披露

- **summary 机制披露**：`inject_scheme`（恒在场，含 dry-run）、`slot_mode`（`fresh`|`warm`；有槽执行语义时在场）、`freshness`（分层权威逐层结论，同上条件在场）、`worker_channel`（每轮通道决策与 reason，见 [mutation-execution.md](mutation-execution.md)「W 通道」条）、`farm`（槽位 mode/decision/reason/proof_binding，见 farm/prewarm 条）、`prewarm`（decision/reason/import_wall_s）。`killed_by_certificates`（有 killed 证书时）与 `suspected_orphans`（孤儿诊断 ∧ 存在 survived 时）为按语义在场的键，见「正常输出」。
- **prepare 续新并行度**：当次 prepare 记录到带 `parallelism` 的 `refresh()` outcome 时，取末条 outcome 向 `summary` 投影 `shard_width` / `shard_width_source` / `gherkin_shards` / `gherkin_shards_source`，并附 `global_godot_slots` / `global_godot_slots_source`。解析优先级与两道并发闸的关系见 [measure-map.md](measure-map.md)「建图并行度」；dry-run、cold 等无 prepare 续新 outcome 的形态零键增量。

## 3. 测量仪表与机制披露

- **测量仪表**：`stage_timings`（全键见 `stagetiming.STAGE_KEYS`：16 键 `test_scan`/`prewarm`/`baseline`/`per_mutant`/`worker_boot`/`slot_sync`/`prefilter`/`farm_provision`/`planning`/`route_scan`/`instrument_prepare`/`baseline_preflight`/`gut_full_arm`/`gherkin_arm`/`selection`/`total`，单位秒，round 3，同一阶段多次发生按求和累计；正常输出里单位级 `summary.stage_timings` 恒为这 16 键，dry-run 与正式跑都带）；运行级 `stage_timings` 与下列三个字段只在非 dry-run 的正常输出：`stage_reconciliation`、`rss_peak_mb`（本进程 `VmHWM` 高水位，Linux `/proc` 读取，不可得 = `0.0` 诚实缺省；godot 子进程内存不计入）、`disk_delta_bytes`（`.qa-cache` + ext4 影子农场树的前后字节差）。**披露层级**：单位级（`summary.stage_timings`）= 该单元亲自执行的阶段——`prewarm` 只在并行父层发生、单元恒 `0.0`；`baseline` = 本 run 消费的 baseline GUT 耗时（含复用父层快照的 elapsed，占比归因口径）；运行级（多文件信封 `stage_timings`）= 父层编排阶段（`test_scan`/`prewarm`/`baseline`/`prefilter`/`planning`/`total`）+ 各分片执行阶段（`per_mutant`/`worker_boot`/`slot_sync`/`farm_provision`/`route_scan`，并入键集 `stagetiming.EXEC_STAGE_KEYS`）求和。`selection` 只在单位级披露，运行级不并入：运行级 `selection` 恒 `0.0`，各单元的选面耗时留在运行级的 `unexplained_s` 里。同名阶段跨层语义不同（单元 `baseline`=快照耗时 vs 父层=预跑墙钟），**不得盲目合并**。`stage_reconciliation` 把阶段分解对账到墙钟：`{wall_s, attributed_s, unexplained_s, over_attributed_s, prewarm_import_s, prewarm_decision}`——`slot_sync` 是含 `farm_provision` + `baseline` + `per_mutant` 的窗口、`total` 是墙钟基准，二者不参与求和；**`selection` 计入归因键集**；并行分片阶段求和可超过墙钟（并发重叠），溢出以 `over_attributed_s` 显式披露，不得让 `unexplained_s=0` 伪装成完全归因。`disk_delta_bytes` 仅运行级信封与单文件 summary（并行分片各自走树会重复且语义归 run）。 可用 map 路径的 dry-run 同样披露 `stage_timings`（`selection` 与 `planning` 实测，`baseline`/`per_mutant` 恒 `0.0`）、`stage_reconciliation` 与 `selection_scale={map_path, map_bytes, selected_test_scripts}`（map 文件字节数 + 选面命中的测试脚本数；无地图时 `map_path`/`map_bytes` 为 `null`、`selected_test_scripts` 为 `0`）；零 GUT/零续新/零导入不变。**单元级 `selection` 的组成**：runtime-mapping 选面本体（`resolve_selection`，大地图装载 + 过滤）+ 位点收集 / manifest 标定 / 等价账本询问 + 位点粒度求交（`site_granularity`）+ dry-run 的选点与求交披露；单元级 `test_scan` 恒 `0.0`（`test_scan` 是父层编排阶段）。单元级 `planning` 含映射预览的大地图装载与 plan 组装。**`static_plan` 全 run 恰一次**：在 plan 门计算；单文件 dry-run 经 `precomputed_plan` 把结果下发到 per-file `planning` 复用，多文件 dry-run 仍逐文件现算并归 `planning`。plan 门那次计算在单元墙钟之外（`stage_timings.total` 自 `run_mutation` 入口起算），JSON 里没有对应的耗时键，只有 stderr 一行 `mutation: plan <N> problem(s) (<M> error) in <秒>s`；是否补披露键待 Owner 裁决。**ETA 一次性固定项扣减键集**是 `stagetiming.ETA_FIXED_STAGE_KEYS`（`baseline`/`farm_provision`/`prewarm`/`instrument_prepare`/`gherkin_arm`/`gut_full_arm`/`selection`）：`runner` 的腿样本按单位级 `stage_timings` 扣除，`selection` 在这一侧生效；`executor` 的 impl-overhead 样本按运行级信封扣除，`selection` 在这一侧恒为 `0.0`。
- **`slot_sync` 口径**：窗口 = 槽获取（含 fresh 制备 / warm delta 同步）→ 归还断言**全程**，故**包含整段 `per_mutant` 执行**；槽位固定成本 = `slot_sync` − `per_mutant`（QA 实测 ≈0.09 s/chunk）。
- **farm / prewarm 机制披露**：每轮 `summary.farm` 给出 `{mode, decision, reason, proof_binding, proof_reason, validation, linked?, copied?, generated_dirs?}`。`mode` ∈ `fresh` / `warm`；`decision` ∈ `created` / `reused` / `rebuilt`，`reason` 如 `fresh_farm_created` / `warm_created` / `warm_reused` / `proof_drift_rebuild` / `proof_drift_persists` / `slot_tree_missing` / `freshness_ambiguity` / `generated_dirs_missing`；复用/重建路径另披露 `generated_dirs={synced, pruned}`。`proof_binding` ∈ `pending` / `bound` / `drift_persisted` / `inactive`；`validation` 保留逐层新鲜度结论。prewarm 结果单文件投影为 `summary.prewarm`、多文件在信封顶层 `prewarm`，形如 `{decision, reason, import_calls, probe_s, proof_id?, import_wall_s?}`：`decision` ∈ `skipped_non_project` / `disabled` / `imported_no_lock` / `fresh_skip` / `imported_certified` / `imported_uncertified`；`fresh_skip` = 证书双摘要逐位一致且 `import_calls=0`（`reason=proof_fresh`）；`import_wall_s` 为实际导入墙钟，证书签发需两次成功导入，故为两段之和。`freshness` 字符串列表保留为人类可读兼容面，机器消费以 `farm` / `prewarm` 为准。
- **测量专用 gated 旋钮**：`GQT_MUTATION_JOBS_CAP`（压低 jobs 上限：生效上限 = min(动态上限, 该值)，该值同样受动态上限封顶；正整数含 `1` 取原值，`"0"`、负数或非数字 stderr 告警后按未设处理）、`GQT_MUTATION_POOL_MAX_SLOTS`（覆写 warm 池槽上限，缺省 8，钳下限 1，无效值告警后回退；Linux/win64 同池）、`GQT_MUTATION_BASELINE_IN_FARM`（baseline 改在一次性 ext4 影子槽副本内实测——fresh 槽用完即弃、不进 warm 池；opt-in 默认 **OFF**；制备失败降级回真实仓并 stderr 披露，披露值取**实际生效值**，降级时为 `false`）。旋钮**仅在 set 时披露**：信封 `knobs`，单文件投影进 `summary.knobs`。

## 4. 运行进度面与中止契约

- **运行进度面（非判据面）**：每个变异体判定完成时向 **stderr** 输出一行 `[<done>/<total>] <verdict> L<line> <stable_id> <elapsed>s`（并行分片追加 ` worker=<标签>`——`wN`、`line:<seq>`、`fn:<fid>`，组内再分片带 `.<n>` 后缀，卡尺并行为 `caliperN`；基线降级串行分片为 `worker=serial`；分片的在线 ETA 进入 `estimated` 后同一行再追加 ` eta=~<total_estimate_s>s [<low>~<high>]`，不另起行，见第 6 节；`total` 为整 run 的执行面，非单 worker 切片——静态 invalid 位点计入分母也计入 done，故每个 worker 都能走到 `[n/n]`）——串行与并行路径同一计数点，**stdout 恒为恰好一个 JSON**（进度绝不进 stdout）。机器可读面同步原子更新：`<root>/.qa-cache/gqt-mutation-progress/<run-id>/<file-slug>.<worker>.<pid>.json`，字段 `done / total / killed / survived / timeout / run_errors / suspect / invalid_mutants / elapsed_s / started_at / updated_at`（另有 `schema` / `run_id` / `file` / `worker` / `pid` / `updated_at_ts`，带在线 ETA 跟踪器时再加 `eta` 对象；进度行 verdict → 分片字段名：`killed`、`survived`、`timeout`、`run_error`→`run_errors`、`suspect`、`invalid_mutant`→`invalid_mutants`；卡住计数不在进度面里，只在卡住登记表）。分片按 worker 进程私有（文件名含 worker 槽位与 pid，各写各的路径；写盘 = 同目录 tmp + `os.replace`），聚合只在读侧发生（`godot_qa_toolkit.mutation.progress.read_progress(root[, file])`：按 file 分组，计数求和、`total`/`elapsed_s` 取 max、时间取极值，只取 `updated_at` 最新的 run；有并行分片 ETA 时返回值另带 run 级 `eta`，见第 6 节）——**无共享写者、无文件锁、无读-改-写，故无并行写竞争**。写失败（只读盘 / `.qa-cache` 被占 / Windows 上读者持有目标文件）一次 stderr 告警后放弃进度面；进度面不进 `summary`、不参与 ok 门禁、不影响判定。
- **基线快照失败降级告警**：并行单文件规划（`_plan_file_chunks`）在 `_ensure_shared_baseline` 返回 `None` 且差分后 `executed_list` 非空时经 `_plan_serial_fallback` 把该文件整卷退为单 worker 串行任务分片（`serial: True`、`tests_glob=glob`，不注入父层快照与 `retry_ids`，worker 自调 `run_mutation` 自建基线与差分），并向 stderr 发 `mutation: baseline snapshot failed for <file>: <reason> — this file falls back to serial single-worker execution (continuing)`（该 stderr 行只在 `glob` 非 `None` 时输出；`glob is None` 的串行回退不发此告警，含 `glob is None` 冷跑兜底也失败的形态）。`<reason>` = `(baseline_failures or {}).get(glob)`，无记录或为假值时用兜底字面量 `no baseline snapshot returned`。串行分片进度标签为 `worker=serial`（进度文件 `<file-slug>.serial.<pid>.json`），该文件合并后 `summary.jobs` 为 1、无 `chunk_slices`，也不落 `jobs_limit_reason=serial_fallback`（该 reason 只属于前置位点规模/预算串行门，见第 1 节「并发」条）；前置串行门、零引用/零位点短路、`executed_list` 为空的零执行收尾与多位点 `--lines` 卡尺安全门回退都不发本告警。**只披露、不失败、不改变判定**（worker 的实跑判定照常汇总进 `ok` 与退出码）。cold 源下 `glob` 非 `None` 而取不到快照的原因即父层预跑该 glob 失败（异常 / 非零 `rc`）；map 源父层按 `tests_glob` 或 `None` 键合成的共享快照对四个选面入口（默认 `line` / `fn` / `full` / 显式 `--tests`）均非空，正常 map 源流程不进入此回退（键与回退规则见 [mutation-selection.md](mutation-selection.md)「父层共享基线池与取用」条）。
- 中止契约（cold 源的 baseline 本身不可信时，mutant 数据不产出；map 源没有基线运行可超时）：

```json
{"tool":"mutation","ok":false,
 "summary":{"file":"...","run_error":true,"error":"..."},
 "failures":[{"reason":"baseline GUT timed out after Ns ..."}]}
```
  注意：该形态下 `summary` 无 `killed` 等键（消费方不要按默认 0 读取）。cold 源的 baseline 超时中止另附 `summary.suggested_action` 与 `summary.suggested_action_kind`：`raise_timeout` = `--timeout` 未达 600s 预算上限，建议抬到上限；`narrow_face` = 已到/超上限，`--select full` 跑整套 GUT 审计、真实规模项目装不进该预算，建议改 `--select line|fn`（缺省 line）或卡尺面 `--lines`/`--mutation`，或缩减 `.gutconfig.json` 的 dirs。已在上限时不得再回显同值 `--timeout`。默认 `--timeout` 即 600（=上限）：未显式降低时超时一律落 `narrow_face`，`raise_timeout` 仅出现于显式低于上限的调用。
- **一次性 `user://` 隔离目录建不出时具名中止**：mutant 腿（冷腿与常驻会话）的引擎都带一个一次性的 `user://` 隔离目录（`gqt-user-*`；linux 通道经 `XDG_DATA_HOME` 下发，win64 通道另设 `APPDATA`）。目录建不出来时用上面「中止契约」同形的信封具名中止：`summary.error="user:// isolation provisioning failed — mutation data untrustworthy"`，`failures[0].reason` 以 `user:// isolation provisioning failed:` 开头，exit 1，不交付任何 mutant 判定。它与「shadow slot provisioning failed」是两个独立的具名原因。两个调用点都在引擎拉起之前失败：失败点之后该 run 路径上零引擎拉起，不留 cfg 临时文件；worker 侧在放槽之后结束，不占槽。适用范围是 mutant 腿——未变异基线腿与 prepare 链（导入、建图）不建一次性目录，照用调用方环境的 `user://`。
- 另有三种具名失败：`ok=false`、exit `1`，都不交付位点判定。
  - **基线脏且红测试未被物理剔除**：`summary.run_error=true`，另带 `baseline_dirty`、`baseline_failures`、`baseline_failure_names`、`error`、`suggested_action`；`failures[0].reason` 以 `run aborted: baseline red tests were not physically skipped while failures ⊆ baseline reds:` 开头；该文件本轮写入的续跑条目全部撤除（`resume2.purge_file_entries`）。触发条件见 [mutation-execution.md](mutation-execution.md) 的 `--break-on-baseline-failure` 条。
  - **项目等价账本不合法**：零位点执行，`summary.error` 以 `equivalence ledger invalid — zero sites executed` 开头并指出哪一条缺什么；并发编排里该文件落一条 settled 记录。字段与 `<原因>` 的形态见 [mutation-equivalence.md](mutation-equivalence.md)。
  - **`--mutation` 指向等价位点**：`summary.error` 与 `failures[0].reason` 同为 `--mutation targets an equivalent site (<label> at line <n>): the site is pruned by the equivalence ledger — rerun with GQT_MUTATION_EQUIVALENCE=0 to force execution`，实跑与 dry-run 同文同形。

## 5. 正常输出与 validity

- 正常输出：`summary: {file, mutants, killed, survived, timeout, run_errors, kill_rate, budget}` + `{suspect, invalid_mutants, adaptive_timeout_s}` + 按模式在场 `{resumed, diff_skipped, retry_total, executed, untouched_ranges, total_sites, attention, coverage_prefilter, selected}`（仅在对应语义在场时出现）+ 差分与等价账本的加法键 `{site_decisions, registration_stubs, equivalent_pruned, equivalent_registered, equivalent_ineffective, reused_nontermination_killed}`（在场条件见 [mutation-equivalence.md](mutation-equivalence.md) 与 [mutation-execution.md](mutation-execution.md)）+ 按模式在场 `{inject_scheme, slot_mode, freshness, killed_by_certificates, killed_cert_omitted, suspected_orphans}`（条件在场性见 [mutation-execution.md](mutation-execution.md)「summary 机制披露」条）+ 按语义在场 `{zero_ref_short_circuit, short_circuit_reason}`（仅短路定终态记录在场；`short_circuit_reason=no_mutation_sites` 为 no-sites 路径）+ 按语义在场 `{selection_mode, selection_groups, jobs_limit_reason, test_selection, attribution, lines_selection, worker_channel, farm, prewarm, stage_reconciliation}`（行级真值选面/卡尺/机制披露在场时；`coverage_prefilter` 另含 source 分层来源）+ 按语义在场 `{site_fold, chunk_slices}`（默认行级编排路径的续行折叠披露，以及默认行级或并行 `--lines` 的总片数；卡尺的折叠映射随既有 `test_selection` 键的 `folded_lines` 透出，`--lines` 复用沿用的 `diff_skipped` 见 [mutation-selection.md](mutation-selection.md) 的卡尺寻址条）+ 按语义在场 `{nontermination_killed, nontermination_sites, nontermination_reason}`（判为「变异体导致不终止」的击杀条数、稳定 id 排序的位点清单与具名理由，零条零键增量）+ `hang_events`（本轮卡住登记行，冷热共用表的本运行投影）+ `diff_skipped_reasons`（被沿用的不终止击杀的 `{site_id: trigger}`，trigger 恒为 `reused:nontermination_killed`；零条零键增量；只有串行路径落键，并行路径读 `summary.site_decisions`）+ `host_wait`（最近一次解析的 `{ms, source, samples}`：上限来源与样本数，来源面随请求面）；正式 run 另有耗时估算键 `{eta_actual, eta_dynamic}`（定义见第 6 节）与 `load_time`（有归 `load_time` 的位点时在场，`{count, sites}`，见 validity 契约条）+ `perf`（性能预算的命令级披露，成功信封在场；定义见 [envelope.md](envelope.md)「性能预算与命令级披露」）；`failures` = 非 killed 的 mutant 明细，每项增 **`id`** 列（verdict ∈ survived/timeout/run_error/suspect/invalid_mutant/uncovered（开放集合，容忍未来新增档位）；survived 记录在疑似孤儿诊断命中时另带 `suspected_orphan: true`）。
- **execution_plan 只读聚合**：普通 run 与 dry-run 的 `summary.execution_plan` 均把已算出的值按 `selection/route/budget/diff/preconditions` 五组重排，纯读现有 dict，不新增副作用或改变既有键。dry-run 额外携带 `execution_plan_meta`（derived/observed/runtime 分区、仅 derived 的 `plan_id`、四类 answers、只读 `map_state` 与 lint-only assumptions），结构见 `--dry-run` 条。

- **test 级筛选披露**：`summary.test_filter = {enabled, disabled_by, applied, allow_identities, script_lane_fallback, scope}`。`enabled`/`disabled_by` 描述开关及关断来源；`applied` 表示是否实际下发非空 allow；`allow_identities` 是 `[script,test]` 对数，`script_lane_fallback` 是 `[script,"*"]` 整脚本保留数；`scope` 实际下发时恒为 `line`，未下发时为 `null`。逐 mutant `verdict.test_face` 含 `requested`（allow 对数）、`kept`（保留测试数）、`removed`（物理移除测试数）、`whole_script_fallback`（整脚本保留的脚本数）；cold marker v2 另含 `matched_pairs`（命中 collector 的 allow 对数）与 `overlap_red`（其中已被 skip_red 先删的重叠对数），worker 腿披露 `overlap_red`、不保证 `matched_pairs`。过滤已启用但宿主未及打点（如 timeout/run_error）时以 `marker_missing=true` 兜底，各计数为 `null`。五档 `killed`/`survived`/`timeout`/`run_error`/`suspect` 均可携带该键；killed 记录另落 `summary.killed_by_certificates[].test_face` 与 resume store 条目（store 为**最后写者**披露，后续关断轮或 worker 覆写可替换，消费方不得当作不可变历史证书）。`summary.test_face = {applied_legs, kept, removed, whole_script_fallback, marker_missing_legs, overlap_red, by_verdict}` 聚合实际有披露的腿；`kept`/`removed` 只累加 marker 在场腿，`marker_missing_legs` 单列，`by_verdict` 给各 verdict 档腿数。
- **validity 契约**：`invalid_mutant` = 语法预检失败（不跑 GUT）；`suspect` = baseline 脏、这一腿没有物理跳过红测试的证据、差集为空，且拿不出「整面跑完、失败集 ⊆ 基线红」的证据——拿得出就整轮具名中止，不落 suspect（判定在 `reporting._classify_mutant_run`，冷腿与 worker 腿同一口径）；`uncovered` = 该行没有映射测试，或覆盖前置过滤判定未覆盖（quality 信号，非工具失败）；`load_time` = 位点的折叠行不可插桩（module-scope / 声明行）且没有映射测试：不执行、不进执行数、不计 `uncovered`、不占 budget，`site_decisions` 记 `load_time`，`summary.load_time = {count, sites}`（`sites` 为 `{stable_id: line}`）具名列出，全部位点都是 `load_time` 时保留文件记录并附 `note`（分类条件见 [mutation-selection.md](mutation-selection.md)「默认 `--select line`」条）；判为「变异体导致不终止」的位点记 `killed`（同轮/跨轮两次未被判成瞬时的卡住，`killed_by_nontermination` 标记，单列 `nontermination_*` 计数与位点，见 [mutation-execution.md](mutation-execution.md)「卡住判定与击杀」条）。`killed_cert_omitted` 不含这类击杀（无证书是设计如此，不是漏签）。
- `ok = survived==0 且 timeout==0 且 run_errors==0 且 suspect==0`——`uncovered` 与 `load_time` 不计入门禁失败档（质量信号）；`invalid_mutant` 不参与 ok 判定；判为「变异体导致不终止」的击杀计入 `killed`，故不卡 `ok` 门禁。
- 变异点 `kind` 枚举（**开放集合，按前缀归类**——消费方过滤 kind 时须容忍未知值）：`AOR` / `ROR` / `UOI` / `boundary` / `TERNARY`（cond_not + arm_swap）/ `GUARD_NOT`（守卫取反；守卫表达式内含可变异算子时去重跳过）/ `LOGICAL`（and⇄or）/ `MEMBERSHIP`（in→not in；`not in` 因 AST 无位置信息暂只支持单向）/ `IS_NOT`（is 取反）。verdict 枚举同为开放集合（容忍未来新增档位）。

## 6. 耗时估算（ETA）

ETA 是只读观测面：不拉引擎、不改执行与判定、不进 `plan_id`、不参与 `ok`；估不出来时如实给 `unavailable` 或 `learning`，不给假精确值。结构与模型见 [mutation-eta.md](../architecture/mutation-eta.md)，取舍见 [ADR-0023](../adr/0023-mutation-eta-online-and-read-side-fold.md)。

- **口径**：静态 ETA、在线 ETA 与 `eta_actual` 的 `scope` 都是公共字面量 `command_wall`。在线 ETA 的 `elapsed_s` 自命令入口起算（`godot_qa_toolkit.COMMAND_STARTED_MONOTONIC`：包导入时读一次单调时钟），已含解释器启动、包导入、plan 与入口处地图续新的耗时；静态估算用版本化先验 `eta.CLI_PHASE_RECURRING_S`（3.4 秒）计入这段经常性相位。`eta_actual.wall_s` 的取值范围见「实测回填」条。
- **静态 ETA（dry-run）**：每个单文件 dry-run 在 `summary.plan.eta` 给一个对象（多文件时在各 `results[i].summary.plan.eta`），并向 stderr 输出恰一行摘要。不写校准、不进 prepare，计算只有只读文件加算术。12 键恒在：

| 键 | 取值 | 定义 |
|---|---|---|
| `schema` | 字符串 | 恒为 `gqt-mutation-eta/1` |
| `scope` | 字符串 | 恒为 `command_wall` |
| `status` | `estimated` / `unavailable` | 数值估算与通道未知的包络都是 `estimated`；证据不足为 `unavailable` |
| `estimate_s` | 数值 / `null` | 点估秒数；包络与 `unavailable` 为 `null` |
| `range_s` | `[low, high]` / `null` | 区间秒数，`0 <= low <= high`；`unavailable` 为 `null` |
| `channel` | `serial` / `parallel` / `null` | 与实跑的串并仲裁同一判定：有效 jobs 为 1，或位点数不超过 8 且成本先验判串行取 `serial`，其余 `parallel`；位点数未知为 `null` |
| `baseline_source` | `map` / `unknown` / `null` | 只读地图状态为 `map_fresh` 时 `map`，否则 `unknown`；位点数未知为 `null` |
| `calibration_source` | `project_history` / `null` | 数值估算一律取本文件同通道历史；包络与 `unavailable` 为 `null` |
| `sample_count` | 整数 / `null` | 同文件同通道历史样本数；包络与 `unavailable` 为 `null` |
| `dominant_factors[]` | `{factor, detail, added_s}` | 估算的分项，`added_s` 是该项计入的秒数；`factor` 取值见下 |
| `assumptions[]` | 字符串数组 | 估算前提，如冷基线降级不可静态判定、由区间保守端覆盖 |
| `reasons[]` | 字符串数组 | `unavailable` 的具名原因；`estimated` 为空数组 |

  - `unavailable` 的 `reasons`：`missing_executed_estimate`（位点数未知，`plan_only` 形态恒为此）、`zero_executable_sites`、以 `no same-channel (<channel>) per-file history for this face` 开头的说明（缺本文件同通道历史时不给点估，先跑一次校准）。
  - `estimate_s` = `cli_phase` + 固定项 + 工作量项。固定项来自可静态判定的地图续新（`map_create` 270 秒、`map_increment` 45 秒）、导入缓存缺失（`import` 60 秒）与成本先验里的基线阶段（`baseline`）。工作量项：有稳态步长样本的历史取 `ceil(executed_estimate / 有效 jobs) × median(step_s) + median(impl_overhead_s)`（各取最近 8 条）加尾段先验（`impl_rounds_x_step`；尾段只并入并行通道，取同文件并行通道最近 8 条正 `post_run_s` 的中位数，缺史用 0.40 秒）；只有腿时延的旧历史取串行 `executed_estimate × leg_s`（`serial_vs_parallel`）或并行 `ceil(executed_estimate / 有效 jobs) × leg_s`（`sites_x_per_site`，slot 农场无暖槽时另计 `slot_farm_provision` 95 秒）。`prewarm` 表示预热证明缺席，`added_s` 为 `0.0`。有效 jobs 取 `effective_jobs`，不是 dry-run 对外占位的 `summary.jobs=1`。`range_s = [0.6 × estimate_s, 1.6 × estimate_s]`。
  - 通道不可判定（jobs 未知）时给包络：`status=estimated`、`estimate_s=null`、`range_s = [executed × 45 / 8 × 0.25, executed × 45 × 4]`。
- **dry-run 的 stderr 摘要行（恰一行）**：三种形态。
  - `mutation ETA: estimated channel=<channel> est=<estimate_s>s range=[<low>s, <high>s] (calibration=project_history, samples=<n>)`
  - `mutation ETA: envelope (channel unknown) range=[<low>s, <high>s] — no point estimate`
  - `mutation ETA: unavailable reason=<reasons，以 "; " 连接>`

  `plan_only` 形态（无可用地图）同样给 `summary.plan.eta` 与这一行，`reason` 为 `missing_executed_estimate`。
- **在线 ETA（正式 run）**：每个进度分片带 `eta` 对象，每完成一个有效位点更新一次，随分片原子落盘；建不起跟踪器的分片没有该键，进度面照常。`model` 恒为 `gqt-online-eta/1`，15 键恒在：

| 键 | 定义 |
|---|---|
| `model` | 恒为 `gqt-online-eta/1` |
| `scope` | 恒为 `command_wall` |
| `status` | `learning` / `estimated`；`learning` 时 `remaining_s`、`total_estimate_s`、`range_s` 为 `null` |
| `elapsed_s` | 自命令入口已过的秒数 |
| `remaining_s` | `max(0, 步频 − 在飞时长) + (剩余位点 − 1) × 步频 + 尾段`；尾段只并入并行通道 |
| `total_estimate_s` | `elapsed_s + remaining_s` |
| `range_s` | `[low, high]`，按窗口内步频的上下界与尾段区间展开 |
| `rate_sites_per_s` | 本分片剔除 canary 慢腿后的步频（位点/秒），`learning` 期也可读；不足两个完成点为 `null` |
| `sample_count` | 有效完成点数，与 `completed` 同值 |
| `completed` | 本分片有效完成点数 |
| `total` | 本分片的 ETA 分母：分片位面扣除静态 invalid 预检位点 |
| `channel` | `serial` / `parallel` |
| `jobs` | 生效并发 |
| `reasons[]` | 具名说明，见下 |
| `updated_at` | 快照时刻（单调时钟读数） |

  `status`：完成点少于 `min(12, total)`，或窗口内不足两个完成点，取 `learning`；其余 `estimated`。`reasons[]` 的取值：`learning: <completed>/12 valid samples — not a converged estimate`、`window has fewer than 2 completions yet — not enough to estimate throughput`、`initial prior <x>s as reference only (dry-run static eta)`（父层下发了初始先验时）、`tail=<x>s source=<project_history|default_priors|parent_ctx>`（并入尾段时）。人读形态并进当次进度行（第 4 节），不另起行。
- **run 级 ETA（读侧折叠）**：`read_progress(root[, file])` 的返回值在有并行分片 ETA 时增加 `eta` 键，与分片 `eta` 同 15 键；`channel=parallel`、`jobs` 为在场并行分片数、`rate_sites_per_s=null`。只用当前各并行分片的 `eta` 折叠，不读校准史、零新增 I/O。完成点合计不足 12 取 `learning`，其余 `estimated`。`reasons[]` 首项是 `steady: queue-aware (read-side fold)` 或 `learning: <completed>/12 valid samples — not a converged estimate`，有尚无可信步频的分片时加 `ramp-up: unsettled workers <worker,…>`，末项 `tail=<x>s source=<parent_ctx|shard_ctx|default_priors>`。`range_s = [elapsed_s + 0.90 × 排空 + tail_lo, elapsed_s + 1.25 × 排空 + tail_hi]`；未稳分片不另加 canary 余量——该加项分支在折叠路径上不可达（Harden B09 观察，只记录，未改代码）。
- **实测回填**：正式 run 在 `summary.eta_actual` 回填实测，并带判据快照 `eta_actual.dynamic`（同一对象也以 `summary.eta_dynamic` 出现）。串行、并行编排与并行卡尺三条路径的键集一致，至少含 `scope`、`wall_s`、`channel`、`jobs`、`executed`、`baseline_source`（`reused` / `cold`）、`calibration_recorded` 与 `dynamic`。字段取本次 run 的真实值：`jobs` 为生效并发（位点数不超过 jobs 时自动降档）、`executed` 为实际执行位点数、`baseline_source` 与实际复用一致；`calibration_recorded` 是 `record_file_leg` 的真实写入结果，写失败为 `false`，不是「本轮跑过即 true」。分片合并不丢键。

| 路径 | `dynamic` 的键 |
|---|---|
| 串行（单 reporter，非卡尺） | `checkpoints`、`final`、`worker`、`history` |
| 并行卡尺 | `checkpoints`、`final`、`history` |
| 并行编排（多分片） | `checkpoints`、`final` |

  - **`scope` 标签与 `wall_s` 取值**：`scope` 是公共字面量 `command_wall`，`wall_s` 的取值是实现段——从 `run_mutation`（串行）或 `run_mutation_files`（并行编排）入口到执行返回的墙钟，不含其前的 CLI 相位，与整条命令的外部墙钟相差这一段。要整条命令的墙钟须外部计时。
  - **判据快照**：`checkpoints` 的键取 `n12` / `p50` / `p75` 中已首跨的，没跨到的不出现。并行编排与并行卡尺是 run 级首跨快照（由各分片逐完成点历史重建，`channel=parallel`、`jobs` 取末个分片的生效并发）；串行是该 reporter 的分片级首跨快照，另带 `completed_at_s`。每个快照含 `model`、`scope`、`status`、`checkpoint`、`elapsed_s`、`completed`、`total`、`remaining_s`、`total_estimate_s`、`range_s`、`sample_count`、`channel`、`jobs`、`reasons[]`；`reasons[]` 首项标明分支：`steady: queue-aware`，或非稳态的 `ramp-up: conservative max(queue, fit)` / `ramp-up: queue-only (fit unavailable)` / `ramp-up: least-squares only`；末项 `tail=<x>s source=<project_history|default_priors>`。`final` 是末次快照；`history[]` 是逐完成点记录 `{elapsed_s, completed, total, remaining_s, total_estimate_s, rate_sites_per_s, status, worker}`。
- **校准存储**：正式 run 收尾把本文件的腿样本写入 `<root>/.qa-cache/gqt-mutation-file-timing.json`，下次 dry-run 的 `project_history` 取自它；读写方、锁与清理见 [artifacts-and-cache.md](../architecture/artifacts-and-cache.md)。校准样本不进 resume key，也不进 replay 指纹。
- **准确率口径（验收用，不是运行期承诺）**：数值初始估算（dry-run 的 `estimate_s`）逐 run 相对误差 ≤30%，且串行、并行各至少 2 个 hold-out run 给出数值估算——只有 `status=unavailable` 且 `reasons` 非空才豁免。在线 ETA 在完成点合计满 12 个、50%、75% 三个首跨点的 `total_estimate_s` 逐 run 相对误差 ≤10%，缺 checkpoint 即不通过。参照是外部墙钟（进程启动到真实退出），不用 `eta_actual.wall_s` 作分母。证据须来自至少 6 个 calibration run 加 6 个全新 hold-out run：hold-out 每个至少 16 个有效位点，合起来覆盖至少两个自然负载窗口；hold-out 每跑一条之前恢复同一份冻结的 calibration 快照，不消费前序 hold-out 的样本。采集与评分的做法见 [testing-eta-acceptance.md](../engineering/testing-eta-acceptance.md)。
