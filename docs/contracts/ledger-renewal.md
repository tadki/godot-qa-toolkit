# 账本原生续新闭环、写回与读表收割契约

> **CLI 入口**：本批无新 CLI 子命令；Python 公开门面 `ledger_entry.refresh_ledger`/`ledger_entry.select_and_renew`（CLI `measure map-update` 在 B08 `map_contract.refresh` 切源时接入）。
>
> **源码入口**：`attrmap/ledger_cycle.py`（闭环编排与分流单源）、`attrmap/ledger_writeback.py`（facts 写回与 CSV JSONL 收割单源）、`measurement/ledger_legs.py`（执行腿默认实现）；公开门面 `attrmap/ledger_entry.py`；探针读回原语 `measurement/increment_runner.py::read_probe_facts`；存储底座 `attrmap/ledger_store.py`
>
> 新鲜度判据 `records_state` 与 `csv_reads` 格式见 [ledger-interface.md](ledger-interface.md) 与 [ledger-selection.md](ledger-selection.md)；公共信封与退出码见 [envelope.md](envelope.md)；全部分册导航见 [contract.md](../contract.md)。
>
> 本文是权威契约来源之一；实现与本文冲突时以代码为准并回改本文。公共 Python 入口错误在 Python 边界直接抛异常（无进程 exit code），经 CLI 入口出口时按公共信封规则映射（现行 `map-update` 映射见 [measure-map.md](measure-map.md)）。

## 1. `ledger_entry.refresh_ledger` 与 `select_and_renew` 薄委托契约

- **`refresh_ledger(project_root, files=None, timeout_s=None, renew_budget_s=None, *, shard_width=None, gherkin_shards=None) -> dict`**：
  - 参数名/keyword-only 均不变；`timeout_s` 默认自 B05a 的 `600` 改为 `None`（D-013 返工 §SPEC-045，Owner 2026-12-30「不设默认超时上限」指令）：不传时不施加默认腿墙钟超时与总预算上限（挂死按进展判定具名退出，见 §6），显式传入才生效。函数体只做薄委托 `ledger_cycle.refresh_cycle(project_root, files, timeout_s, renew_budget_s=renew_budget_s, shard_width=shard_width, gherkin_shards=gherkin_shards)`，原样传参（`shard_width`/`gherkin_shards` 显式值透传，缺省走 §6 自动实测规划），不持有缓存、不直接 IO。
- **`select_and_renew(project_root, changed_files, *, timeout_s=600, renew_budget_s=None) -> dict`**：
  - 薄委托 `ledger_cycle.select_and_renew_cycle(project_root, changed_files, timeout_s=timeout_s, renew_budget_s=renew_budget_s)`。
  - 返回顶层两键 `{"selection": ..., "refresh": ...}`：`selection` 为 `{scripts: list[str], expired_unfilled: list[str], sources: dict[str, list[str]]}`（公开三键形，来源值 ⊆ `{record, declared, static}`），与 `refresh` 内实际执行选测来自**同一次** `ledger_select.select_tests_for_changes` 结果（不二次独立选测、不门面内先 `select_tests` 再 `refresh`）；无 heads 首次建账时 `selection` 即闭环实际执行的全集建账选测结果。
- **跨批未迁路径隔离（B08 前不变）**：`ledger_renew.refresh_ledger_round`（`map_contract.refresh` 账本分支在调）与 `ledger_gate.rerun_plan`（`map_status`/`map_status` 在调）在 B05a 代码零改动、返回契约与行为零变化；两者到 B08 随 `map_contract.refresh`/`map_status` 统一切源下线。`ledger_gate.ledger_status_dict`（供 `freshness_state`，无未迁生产调用方）自 B05a 改用 `ledger_cycle.plan_brief` 同源计划，不调 `rerun_plan`。

## 2. outcome JSON 逐键 schema 与 `view` 安排

`refresh_ledger` 的返回 `outcome`（及 `select_and_renew` 的 `refresh`）在 B05 阶段严格含以下 6 个顶层键：

| 键 | 类型 | 定义 |
| --- | --- | --- |
| `fresh` | `bool` | 恒 `True` 才返回（写回后 `records_state` 复检全 fresh 才返回；非 fresh 一律抛 `MapContractError`，不返回 `fresh=False` 的半成品成功对象） |
| `already_fresh` | `bool` | `True` 表示入口判 `files=None` 且无显式 `selection` 且账本 `records_state.fresh=True`，未跑任何执行腿、未写回；实际执行并写回后为 `False` |
| `parallelism` | `dict` | 8 键：`shard_width`/`gherkin_shards`（int，请求值，经 `map_contract` 同源解析：参数 > `GQT_MAP_SHARD_WIDTH`/`GQT_MAP_GHERKIN_SHARDS` env > 默认 6/4）、`*_source`（来源串，如 `"parameter shard_width=2"`/`"explicit env …"`/`"default: 6"`）、`gut_parallelism`/`gherkin_parallelism`（int，**实际生效值**——runplan 计划与执行适配器实收的并发宽，无腿执行时等于请求值；RP-G4 参数真实消费契约）、`global_godot_slots`/`global_godot_slots_source` |
| `executor` | `dict` | 3 键：`channel` ∈ `{"noop", "incremental", "full_measurement"}`（`noop` 仅 `already_fresh=True`；`full_flag`（无 heads 首次或 GUT `lane=test` 在册记录全过期）为 True 时 `"full_measurement"`，否则 `"incremental"`；`full_measurement` 仍复用同一执行原语、仅 `instrument_targets` 扩为生产宇宙）、`full_arms`（`full_flag` 时 `{"gut_full": "all_stale"}`，否则 `{}`）、`threshold`（int，恒 `30`，披露兼容键） |
| `selected_scripts` | `list[str]` | 本轮有执行证据实际跑成的执行项（`res://` GUT 脚本路径与 `res://<feature_path>` 排序去重；无头路径截断不影响 `records_state` 判定，仅作本轮实跑披露）；`already_fresh=True` 时为 `[]` |
| `instrumented_files` | `list[str]` | 本轮插桩的生产 `.gd` 仓相对 `rel` 排序去重（不含已删/未插桩文件、不含 CSV/`.feature`）；`already_fresh=True` 时为 `[]` |

- **`view` 键在 B05 阶段不存在**：`outcome` 不返回旧投影 `MapView` 也不返回 `view: None` 占位键（避免调用方误以为拿到旧 `MapView`）。
- **B08 视图定稿安排**：B08 将 `MapView` 改为纯账本查询支撑（去 `doc` 与旧三断言）且 `map_contract.refresh` 薄委托 `ledger_entry.refresh_ledger` 时，由 B08 在同一契约变更中定稿 `map_contract.refresh` 的视图适配（或保持其公开 `refresh` 视图契约适配键）与 `map-update` CLI `summary.mode`/`summary.reason` 映射，并同批更新测试与契约。B05a 不提前半切 `map_contract.refresh`。
- **`map-update` CLI `summary` 兼容**：B05a 未改 `map-update` CLI 与 `map_contract.refresh` 路径，P4「`map-update` `summary` 不变」在 B05a 原样成立。

## 3. `ledger_cycle` 公开闭环与分流接口

- **`refresh_cycle(project_root, files=None, timeout_s=None, renew_budget_s=None, *, shard_width=None, gherkin_shards=None, selection=None, runner=None, env_subkey_provider=None) -> dict`**：
  - `files=None`：非 fresh 自动从 `records_state` 失配 `file`、`missing.file`、`targets`（`added`/`removed`/`recheck`）与 stale 记录自身脚本/feature rel 汇总变更 rel 调一次 `select_tests_for_changes`。`files` 显式列表（含 `[]`）：按 `list(files)` 选测。`selection` 显式传入时复用该选测结果（缺 `instrument_targets` 键时经 `compute_instrument_targets` 补齐）。
  - 无 heads（首次建账）：无论 `files` 是否给定，自动按生产 `.gd` 宇宙全集调 `select_tests_for_changes`（全部 `prod_new` → 全部 GUT ∪ 全部非排除 `.feature`）并插桩生产宇宙。
  - `runner`：`None` 时新建 `LedgerLegRunner()` 实例；显式传入时须实现三个方法（见第 5 节），供测试/回放注入无引擎假执行。
  - `env_subkey_provider`：缺省 `ledger_key.env_subkey_provider`；在单次闭环内以局部闭包按 `(arm, lane)` memo，使选测、写回 `make_record` 与写回后复检 `records_state` 共用同一 env 快照。
- **`select_and_renew_cycle(project_root, changed_files, *, timeout_s=600, renew_budget_s=None, runner=None, env_subkey_provider=None) -> dict`**：恒执行一次选测并跑闭环；`shard_width`/`gherkin_shards` 用默认（`6`/`4`）；返回第 1 节 `{selection, refresh}`。
- **`split_selection_for_renew(project_root, selection, *, feature_map=None) -> dict`**（唯一分流原语）：
  - `gut_scripts`：`scripts` 中 `.lower().endswith(".gd")` 且非 `res://addons/gqt_gherkin/` 前缀的项补 `res://` 排序去重；`gut_script_names` 为其 `Path(s).name` basename 排序表（供 GUT `-gselect`）。`.feature` 绝不进入这两个列表。
  - `feature_keys` 与 `feature_rels`：对 `scripts` 中 `.feature` 项（剥 `res://` 得 `rel`）用 `feature_map`（缺省 `map_facts.features_disk_sha256(root)`）按 `rel` 反查权威 `key`（查不到回退 `map_facts.feature_disk_key(Path(rel).stem)`，即 `-`→`_`），剔除 `toolchain_face.gherkin_excluded_feature_keys(root)`；`feature_keys` 为排序的 `feature_key` 列表（`run_gherkin_increment_leg` 的 `feature_keys` 参数原样可传），`feature_rels` 为 `{feature_key: rel}`。
  - `instrument_targets`：`selection.get("instrument_targets")` 中 `.endswith(".gd")` 且盘上存在的 rel 排序去重（CSV、`.feature`、已删文件永不入内）。
  - `removed_test_scripts`：当前账本 `current_records` 中非 `gherkin://` 记录的脚本 rel（`identity` 的 `::` 前段剥 `res://`）中盘上文件已不存在的 rel 排序去重（供剔除指针与 `csv_reads` 项）。
- **`plan_brief(state, heads, records) -> tuple`**（无 `selection` 死参）与共享判定原语 `_full_renewal_required(state, heads, records) -> bool`：`_full_renewal_required` 为唯一全量插桩判定（无 heads `heads is None` → True；否则当前 `records` 中 `arm=gut_full` 且 `lane="test"` 的记录身份集非空且全部 ⊆ `state["stale_records"]` 身份集 → True；其余 False）。`plan_brief` 返回 `(would_refresh, reason)`：`state["fresh"]` 真 → `(None, None)`；`_full_renewal_required` 为真 → `("full", "ledger_full_renewal")`；其余 → `("increment", reason)`（`reason` 在 `mismatches` 或 `stale_records` 非空时为 `"ledger_records_stale"`，纯目标差集时为 `"ledger_targets_diff"`）。
- **`ledger_status_dict` 与闭环严格同一判定源**：`ledger_gate.ledger_status_dict` 复用 `load_inputs` 已装载的 `heads`/`records` 调 `records_state` 后直接调 `plan_brief(state, heads, records)`（**不调用 `select_tests_for_changes`**，不重复跑选测/建索引，也不调 `rerun_plan`）。闭环 `_run_cycle` 的 `full_flag` 也由同一个 `_full_renewal_required(pre_state, heads_before, records_before)` 给出，`executor.channel` 按 `full_flag` 为 `"full_measurement"`/`"incremental"`，因此 `freshness_state.would_refresh == "full"` 当且仅当闭环 `full_flag=True`（fresh/`None` 与 `"create"` 除外）。

## 4. `ledger_writeback.ingest_probe_facts` 与 CSV 收割契约

- **`ingest_probe_facts(project_root, facts, *, instrumented_rels=(), removed_rels=(), dropped_scripts=(), csv_log_path=None, csv_entries=None, changed_csv_rels=(), csv_replace_scripts=None, env_subkey_provider=None, t_start=None, timeout_s=600) -> dict`**：返回一次 `merge_heads` 合并后的 `heads` dict。
  - `facts` 为 dict，键 `"gut"`（GUT 腿结果 dict 或 `None`）与 `"gherkin"`（Gherkin 腿结果 dict 或 `None`）；为 `None` 的腿表示本轮未执行该腿，对应旧记录/簿记不被该腿改写（GUT `arms_state.gut_full` 只在 `facts["gut"]["probe_measured"]` 为真时更新）。
  - **`merge_lines_for_record(old_lines, measured_by_rel, instrumented_rels, removed_rels) -> dict`**（纯函数）：未插桩且非 removed 的旧键保留原行（int 去重排序）；`instrumented_rels - removed_rels` 中的每个 `rel` 设为实测行集（`measured_by_rel.get(rel)` 缺省为 `[]`——实测零覆盖如实写空列表）；`removed_rels` 永不出现于结果。
  - **`cleanse_record_for_removed(rec, removed_rels) -> dict | None`**（纯函数）：`rec` 的 `lines`/`input_files`/`functions`（按 `::` 前段 rel 匹配）剔除 `removed_rels`，其余 `input_files` 摘要与 `env_subkey` **原值保留**（绝不拿当前盘 sha 洗白未跑记录），`key` 经 `compute_record_key` 重算；若三项均未变化或 `removed_rels` 为空 → 返回 `None`（调用方不写对象不换指针）。
  - 记录重建只针对有执行证据的身份（`t2l`/`ran_idents` 集合，或该集合为空时取 `t2l`/`verdicts` 键；`lane="script"` 另含 `executed_scripts` 中非 `.feature` 脚本项），跳过脚本已删/在 `dropped_scripts` 的身份；已删 GUT 脚本指针或已删 `.feature`（`feature_path` 不在盘）的 Gherkin 记录从指针表剔除。新建记录统一调 `ls.make_record`（`csv_read_rels` 取合并后 `csv_reads.by_script[script_rel]` 的键集；Gherkin 记录 `csv_read_rels=[]`），所有对象锁外 `write_object`、指针/表/meta 一次 `merge_heads` 短锁提交。
  - Gherkin 重跑 `feature_keys` 内未在新写 `method_heads` 指针集中的旧 `base` Gherkin 记录（如已删 scenario 身份）剔除指针，防旧 feature sha 残留造成永久 stale。
- **CSV JSONL 收割 `harvest_csv_read_log(project_root, csv_log_path=None, *, entries=None, replace_scripts=(), tables=None, remove_csv_rels=None, timeout_s=30.0) -> dict`**：
  - 每行解析为 JSON dict（字段 `identity`/`script`/`test`/`table`/`line`/`row_key`）；空行跳过；坏 JSON 或非 dict JSON 抛 `MapContractError`（消息含文件名与行号）。`csv_log_path` 接受单个 `str | Path` **或路径序列（`list`/`tuple` 等可迭代）**：多文件按序读取合并，任何时刻各并发批写各自独立文件、收割端顺序读完；序列元素为 `None`/`""` 或某文件不存在按 0 条处理，任一存在的文件出现坏行立即抛 `MapContractError`（`fail-loud` 不跳过）。`csv_log_path=None` 或空序列 → 按 0 条日志处理（不报错）。
  - 调用 `lcsv.merge_csv_reads(root, entries, replace_scripts=..., tables=..., remove_csv_rels=...)` 短锁原子写 `csv_reads.json` 并返回合并后的完整字典（schema `gqt-ledger-csv-reads/1`）。
  - `ingest_probe_facts` 内部：当存在 `csv_log_path`/`csv_entries`/`replace_scripts`/`tables`/`remove_csv_rels` 任一非空时调 `harvest_csv_read_log`，把 `csv_replace_scripts` 与 `dropped_scripts`（均剥 `res://`）并集作 `replace_scripts`（本轮重跑脚本按新读表覆盖、零读取清旧项、已删脚本项清除），`removed_rels` 中 `.csv` 作 `remove_csv_rels`，`changed_csv_rels` 在盘 CSV 的 `csv_snapshot_of`（`sha256` 写文件字节 sha256）作 `tables` 刷新快照。
- **存储层增量**：
  - `ledger_store.merge_heads` 支持 `updates["remove_files"]`：从 `target_files`（列表过滤）、`file_identities`、`instrumentable_lines`、`meta.file_sha256`、`meta.production_content_sha256` 中摘除给定 rel（`res://` 前缀归一）。
  - `ledger_store.make_record` 新增可选参数 `csv_read_rels=None` 透传给 `collect_record_inputs`（其余参数顺序与行为不变）。
  - `ledger_csv.merge_csv_reads` 新增 keyword-only `remove_csv_rels=None`：从所有 `by_script[s]` 子表与 `tables` 快照摘除这些 CSV rel；`None` 时行为与 B04 完全一致。
  - `ledger_key.collect_record_inputs(..., csv_read_rels=None)`：删除 `_csv_content_rels` 全表 CSV 窄口径，改 `_csv_input_rels`（`csv_read_rels` 非 `None` 用传入集、缺省查 `csv_reads.json` `by_script[script_rel]` 键）；只并入非 `gherkin://` 记录的 `assets` 超集，`input_files` 含这些 CSV 的当前盘 sha 并计入 `key`。
  - 簿记零洗白：`tests_face` 对非 GUT 可执行 `.gd`（helper/mock）刷新现 sha、对写回后有记录的 GUT 脚本刷新现 sha；对**无记录的 GUT 可执行脚本**仅保留上轮 `tests_face` 已等于当前盘 sha 的旧豁免（不新增豁免，未补记录的新增/失配 GUT 脚本仍被 `_missing_gut` 判 `missing_record` 触发复检失败）。

## 5. 执行腿默认实现（B06d-1 起薄适配 runplan）、非插桩标记与探针读回

- `measurement/ledger_legs.py` 公开类 `LedgerLegRunner`（闭环默认 `runner`）保留三个公开方法作为**薄门面**；执行本体在 `measurement/ledger_gut_leg.py`（插桩/非插桩 GUT 腿）与 `measurement/ledger_gherkin_leg.py`（Gherkin 腿），统一经 `runplan.execute_run`（统一执行计划：批切分、并发宽、超时补跑、预算钳制、CSV 按腿绑定与收割、观测归一）。旧的逐脚本循环、`_auto_gut_workers` 自适应并发与裸线程扇出已删除（§SPEC-032：插桩腿一进程一批，进程数==批数；非插桩腿不再逐脚本串行）。
  - `measure_gut_instrumented(project_root, instrument_rels, script_names, timeout_s, *, gut_dirs=None, run_uuid=None, recipe=None, env_extra=None, workers=None, renew_budget_s=None, machine_snapshot=None, slot_executor=None, xdg_factory=None) -> dict`：`script_names` 以 **`res://` 全路径**传递（R-1，杜绝 basename 撞名）。`probe_sink` 域适配器（`GutInstrumentedAdapter`）`prepare_wave` 在一个隔离执行槽内一次同步槽树并写插桩/ATTR 钩子（源树零插桩写入），每腿经 `gutexec.cold.run_script_batch`（`-gdir= -gtest=<res:// 完整路径列表>`）一冷进程跑整批；`collect_wave` 一次 `read_probe_facts` 收齐全部腿 xdg（R-5）并把 `durations`（`.qa-cache/attr-durations-latest.json` 的 `runs[uuid]` 条目）并入 facts（G-23 修复：账本 `duration_s` 恢复真实耗时）。`workers` 为并发宽（§SPEC-034：经统一执行计划控制实际批数与并发，传 1 恒串行）；`env_extra` 白名单透传（R-12：`batch_env` 公开纯函数组装，`GQT_CSV_READ_LOG` 由执行计划按腿绑定最后覆盖）；`renew_budget_s` 经 runplan 总预算钳制各腿超时与截止。facts 以 `res://` 全路径为键，含 `csv_log_paths`（执行计划按腿绑定并收割后的实际路径）、`csv_completed_scripts`（只含确认跑完且其批 CSV 日志已完整读入的脚本）、`csv_missing_paths`（跑完但没生成日志的计划路径披露——记录器零读表不建文件，属「本腿无读表证据」：该腿脚本不进替换集、旧边保留，不中止续新）、`durations`、`parallelism`（实收生效宽）。
  - `measure_gut_uninstrumented(project_root, script_rels, timeout_s, *, csv_log_path=None, gut_dirs=None, mark_current_test=True, workers=None, renew_budget_s=None, machine_snapshot=None) -> dict`：runplan 冷通道（`test_mark` 钩子、显式 `mark_current_test=True` 保持 P9）按并发宽切精确脚本批，不再逐脚本串行；批级用户隔离（per_batch_user，HOME/XDG 一次性经 leg_env 注入）。**GUT 脚本级显式跳过处理（B06d-1 Q1 语义）**：豁免按脚本自己的段落判定、不因同批其他脚本失败连坐——腿**正常收尾**（终态 status 且输出到达 Run Summary/Totals）时，段内 `[Script skipped]` 标记 → 头记录照常刷新、不进 `not_run`；腿超时、拉起失败或输出未收尾（截断）时标记不可信，零测试内容的脚本仍计入 `not_run`/`timed_out` fail-loud（`_script_ran_sections`+`_leg_finished` 段落判定）。
  - `measure_gherkin(project_root, feature_keys, instrument_rels, timeout_s, *, run_uuid=None, recipe=None, shards=None, renew_budget_s=None, machine_snapshot=None) -> dict`：`GherkinBatchSuiteAdapter` 一次套件编译、一次插桩与槽准备，全部选中 feature 编译进槽内私有套件目录后**按批执行**——判定统一走 `build_gherkin_leg_verdicts` 单源（R-8/G-24：批内归属经 `_segment_by_script` 按生成脚本分段，不同 feature 同名 scenario 一红一绿互不误伤；同批某 feature 无执行证据时仅它进 `not_run`，同批其余 feature 照常判定）；无执行证据的 feature 身份进 `not_run`、verdicts 不伪造；红 feature 的不插桩对照（`_cmp`）不再丢弃，并入 facts `intolerant_comparison`（领域证据）；`durations` 按 leg uuid 合并回填。**批数同源（§SPEC-063，B06d-3 起）**：批数不再固定为每 feature 一进程——实测计划批数（`num_batches`，§SPEC-044/057 路径）优先；显式宽度（`shards`）→ 批数 = min(宽度, 键数)；都没有时交统一计划按生效宽度自动分组（`gherkin_num_batches=None`，与 GUT 腿同源），一批可含多 feature、共享一次套件编译/插桩/槽准备与一个冷进程；facts `gherkin_batch_source` ∈ {`measured_plan`,`explicit_width`,`auto_width`} 与 `gherkin_num_batches` 如实回显批数与来源。测量预算路径与单 feature 执行缝（`leg_executor`）不变（B06d 批次另行收口）。
- 执行账与未确认口径（R-7）：`not_run` 收「未确认跑成」——runplan 补跑后仍未确认的超时/拉起失败单元 + 零执行证据脚本（头部出现但无测试内容，且腿未正常收尾或段内无显式跳过标记）；`timed_out` 单列且同样触发闭环拦截。闭环对任一腿非空 `not_run` 立即抛 `MapContractError` fail-closed（§SPEC-032）。
- **身份随事实更新（§SPEC-064，B06d-4 起）**：写回时（单出处 `attrmap/ledger_identity_refresh.py` 纯逻辑，由 `ingest_probe_facts` 调用），本轮确认跑完的 GUT 脚本（`executed_scripts` 扣除 `not_run`、`timed_out` 与整脚本跳过集 `skipped_scripts` 点名的脚本）若在册旧 method 身份不在本轮「存在」身份集（`test_to_lines` ∪ `verdicts` ∪ `ran_idents` 中非 `gherkin://` 键）内（如测试改名、删测试方法），写回时从 `base`/`method_heads` 摘除并加入 `remove_methods` 剔除指针；**只剔该确认跑完脚本的不存在身份**：未重跑脚本、未确认跑完脚本（`not_run`/超时）与**整脚本被显式跳过的脚本**（`facts["skipped_scripts"]`：由 `assemble_gut_facts` 按「脚本段含 `[Script skipped]`、腿正常收尾且段内零测试行」如实组装，插桩与非插桩两臂同用该组装点）一律不参与剔除、旧记录原样保留且不进剔除披露；确实执行但零命中（`test_to_lines` 空值）与有测试行产出的单个测试跳过（测试行 `- test_x` 被真实扫描进 `ran_idents`/`verdicts`）均算「存在」不剔除。无跳过标记也无任何测试行的脚本不进 `skipped_scripts` 而仍按既有口径进 `not_run`（`zero_execution_evidence`）并触发闭环 `MapContractError`（防伪造口径不改）。剔除的身份列表经 `ingest_probe_facts(removed_out=...)` 汇入续新结果 `outcome["executor"]["removed_identities"]`（具名披露，无剔除为空列表；`outcome` 顶层六键契约不变）；防洗白口径不变（读表边替换仍只认带心跳证据的确认完成集）。
- CSV 防洗白（R-6/G-22，§SPEC-035）：CSV 日志路径由执行计划按批绑定并写入该批 env；收割只按 facts 计划路径读取；`csv_replace_scripts` **只取 `csv_completed_scripts`**（确认跑完且日志完整读入），未跑成或日志缺失的脚本旧读表边原样保留；只有 facts `csv_log_paths` **已报告收割**的计划路径在闭环收割前消失才具名 `MapContractError`（绝不按 0 行洗白）；跑完但没生成日志的腿不中止、只披露；无 CSV 采集时不覆盖已有 `by_script` 边。
- **零读表心跳（§SPEC-061，B06d-3 起）**：采集 env（`GQT_CSV_READ_LOG`）在场的每个引擎进程，由 gqt 自己的进程内脚本（插桩腿与 Gherkin 腿经既有预跑钩子、非插桩 GUT 腿经 `test_mark` 钩子）在该日志追加一行心跳 JSON（`{"heartbeat": ..., "pid": ...}`）；Python 侧绝不代写。收割按行跳过心跳（不进读表合并、不影响坏行判定）；因此「确认跑完且日志在场（带心跳）」的批次即使零读表也进替换集——该脚本/feature 的旧读表边被清；无日志（无心跳证据）的批次旧边保留、缺失路径具名披露。KOL 记录器「零读表不建文件」行为不变。
- **Gherkin 读表闭环（§SPEC-060，B06d-3 起）**：KOL 记录器放行 Gherkin 生成脚本两形态（主目录 `res://gherkin/generated/test_<key>.gd` 与 `.gqt-run-*/generated/` 同名三段）记录读表；gqt 收割经公开纯函数 `normalize_gherkin_script_key` 把生成脚本键归一为源 `.feature` 仓相对路径（无法溯源的 `gherkin/generated/` 路径具名报错，worker 不在放行清单）；读过 CSV 的 feature 经 `tests_reading_csv` 进选测并分流 Gherkin 腿（不含生成 `test_*.gd`）；Gherkin 腿按批绑定 CSV 日志路径收割（两臂同口径 `_require_existing`）；Gherkin 记录 `csv_read_rels` 取合并 `by_script` 中该 feature 的键集（不再硬编码空），并经 `collect_record_inputs` 计入记录输入——CSV 内容变 → 记录 key 变 → 过期 → 重跑回 fresh；未重跑的 feature 旧边原样保留。
- 参数真实消费（RP-G4，§SPEC-034）：`shard_width`/`gherkin_shards` 解析与 `map_contract` 同源（参数 > `GQT_MAP_SHARD_WIDTH`/`GQT_MAP_GHERKIN_SHARDS` > 默认 6/4），真实传入执行计划控制批数与并发；`renew_budget_s` 作为闭环总预算（各腿按剩余预算钳制，耗尽具名退出且不写回）；`outcome["parallelism"]` 新增 `gut_parallelism`/`gherkin_parallelism` 汇报实际生效值并等于执行适配器实收值。
- 标记契约（P9）：`RunRequest.mark_current_test` 默认 `False` 完全不动；闭环只在非插桩腿调用处显式传 `mark_current_test=True`（经 `hook_intents=("test_mark",)` → runplan `hooks="test_mark"`），插桩 GUT 腿不挂标记钩子。
- **`increment_runner.read_probe_facts(project_root, run_uuid, templates, xdg_homes, *, arm="gut_full") -> dict`**：公开探针 facts 读回原语（内部与 `_gherkin_leg_readback` 共用同一 `_collect_probe_payload` 实现，并把 `arm` 形参作为 `arm_label` 透传给 `build_attribution_map`，默认 `"gut_full"`）。读回顺序：`templates` 各 rel 的 `_read_attr_merged` → `persist_duration_summary` → `_read_registries(consume=True)` → `_fid_by_line_from_registry` → `build_attribution_map(arm_label, ...)` → `probes_fired` 组装 `leg_evidence` → `finally` 逐 `xdg` 目录 `force_rmtree` 回收（`xdg_homes` 的唯一回收点）。不读写任何整图 JSON 文件。

## 6. 环境变量、写入边界与失败出口

- **环境变量**：闭环不新增或改写 `os.environ` 任何键（E1 零新增写点）；CSV 日志路径仅经 `RunRequest.env_extra["GQT_CSV_READ_LOG"]` 注入引擎子进程。读取侧仍遵守 `GQT_MEASUREMENT_ACCEPTANCE_DISABLED`（在场时 `records_state` 抛 `MapContractError`）与 Gherkin 停用开关（`run_switches.gherkin_arm_disabled_fact()`）。
- **写入边界**：闭环只写 `.qa-cache/ledger-v1/` 内账本对象/指针/`csv_reads.json`（及其锁文件），以及位于系统临时目录的私有临时 CSV 日志目录（`finally` 用 `shutil.rmtree` 删除）；执行原语自身的隔离槽与备份走廊按 `increment_runner` 既有恢复契约执行。承诺**绝不创建/读取/写入 `attribution-map.json`**（含临时名改名落盘路径），不调用 `export_legacy_map`/`project_legacy_doc`/`project_tables`/`load_map`/`_load_map_doc`/`read_map_doc_soft`。Gherkin 臂停用时旧 Gherkin 指针与状态原样冻结，重开后经 Gherkin 续新恢复。
- **失败出口（Python 边界）**：坏 `decl_deps.json` 或坏 JSONL 或坏 `decl_deps` 抛 `MapContractError`（P5）；腿 `not_run` 抛 `MapContractError`（不救场）；写回后 `records_state` 非全 fresh 调 `ledger_renew.ledger_round_fail(state)` 抛 `MapContractError`（消息前缀 `"refresh still stale after ledger renewal (ledger_records_stale): "`，异常属性 `.mismatches` 与 `.stale_records` 为复检完整值）；`MapLockWaitTimeoutError` 与预算异常族原样上抛。若由调用方 CLI 边界捕获，exit `1`（stdout 有信封 JSON）；参数解析错误 exit `2`（stdout 无 JSON）。闭环绝不返回未通过 `records_state` 复检的 `fresh=True`。

## 7. §SPEC-010 选测真图回放脚本（B05b）

- **判据原命令**：`PYTHONPATH="$PWD/src" python3 tests/integration/check_see1794_select_replay.py --project-root <KOL 隔离副本>`（脚本 `tests/integration/check_see1794_select_replay.py` 为非 `test_` CLI 包装；比对/守卫纯逻辑单源在 `attrmap/ledger_replay.py`，单测 `tests/unit/test_see1807_select_replay_core.py` 直接测 `src` 公开名避免 unit→integration E4b 引用）。
- **期望语义与换算（输出 JSON `conversion_rule` 字段同步携带）**：对当前账本中每个有覆盖的生产文件 `rel`（`rel ∈ toolchain_face.production_gd_universe(root)` 且至少一条当前指针记录的 `lines[rel]` 非空，**含过期记录**），期望可执行项集 = 这些覆盖记录各自换算出的可执行项去重集合（`res://` GUT 脚本路径或 `res://<feature_path>`）；实际选测集 = `ledger_entry.select_tests(root, [rel])["scripts"]`；判定 `expected_items ⊆ actual_scripts`（集合超集）。换算规则：`lane="test"` 与 `lane="script"` GUT 记录 → `rec["script"]`（`res://...gd`，缺 `script` 时取 `identity` 的 `::` 前段补 `res://`）；Gherkin 记录（`arm=="gherkin"` 或 `identity` 以 `gherkin://` 开头）→ `"res://" + feature_path`（无 `feature_path` 时回退 `.feature` 的 `script`，否则该记录无合法执行项不计入但记录总数仍披露）。**不把带 `::test` 的 `identity` 直接与脚本路径列表比**；`identity` 只附在失败详情的 `missing_identities_by_item` 里作诊断。
- **P15 建账**：无 `heads.json` 且未给 `--replay-only` 时，调 `ledger_entry.refresh_ledger(root, files=None, timeout_s=int(--timeout), renew_budget_s=None)` 走 B05a 原生闭环建账（无 heads 自动按生产宇宙全集插桩建齐记录与表），输出 `built_ledger=true` 与 `build`（`elapsed_s`/`fresh`/`already_fresh`/`channel`/`selected_scripts_count`/`instrumented_files_count`）及 `stats.build_elapsed_s`；已有 heads 时 `built_ledger=false` 直接回放。建账抛异常 → 捕获写入 `error`（`type`/`message`/`mismatches`）与 `failure_reason="ledger_build_failed:<类型>"`，`rc=1`。
- **CLI 旗标**：`--project-root`（必填）；互斥 `--build-only`（只建账/确认已有账本全 fresh 且覆盖非空，不跑回放；`fresh=False` 时 `ok=false`、`rc=1`）与 `--replay-only`（只回放不建账；无 heads → `failure_reason="no_ledger_heads_and_replay_only"`、`rc=1`）；`--timeout <秒>`（float，默认 `1800`，传给闭环建账超时）；`--out <path>`（结果 JSON 落盘路径，缺省 `<project_root>/.qa-cache/see1807_select_replay_report.json`）。
- **输出与退出码**：stdout 恒为单个 JSON（与 `--out` 落盘内容一致，`ensure_ascii=False, indent=2`；进度日志不进 stdout）。核心键：`script="see1794_select_replay"`（非 `tool` 键，避开 src `TOOL_LITERAL` 门）、`ok: bool`、`built_ledger: bool`、`mode`（`"full_replay"`/`"build_only"` 或守卫失败报告）、`conversion_rule`、`project_root`（守卫通过时附）、`stats`（`records_total`/`gut_test_records`/`gut_script_records`/`gherkin_records`/`build_elapsed_s`/`covered_prod_files_count`/`verified_files_count`/`files_passed`/`files_failed`/`expected_items_total`/`hit_items_total`/`missing_items_total`/`production_gd_universe_count`/`total_elapsed_s`）、`freshness` 摘要、`per_file`（每文件 `file`/`expected_count`/`hit_count`/`selected_scripts_count`/`missing_count`/`elapsed_s`）、`failures`（每个漏选文件一条：`file`/`expected_count`/`hit_count`/`missing_count`/`selected_scripts_count`/`missing_items` 全量漏选可执行项/`missing_identities_by_item` 全量对应记录 identity）。退出码：`0` = `ok=true`；`1` = 漏选、建账失败或防假绿拒绝（`no_ledger_heads_and_replay_only`/`empty_ledger_records`/`no_covered_production_files`/`build_only_not_fresh` 等，绝不报 PASS）；`2` = 参数错误（argparse）或路径守卫拒绝（`path_guard_rejected`）。
- **路径安全守卫与写入边界**：`validate_isolated_project_root` 要求 `Path(project_root).resolve()` 严格位于 `/tmp` 内且不等于 `/tmp` 本身（防 `/tmp` 符号链接逃逸到 `/mnt/...` 等外部目录）、不存在 `.git`、存在 `project.godot`；违反抛 `ValueError` → CLI 映射 exit `2`（错误 JSON 缺省落 `/tmp/see1807_select_replay_report.json`，若显式给了 `--out` 落该路径）。回放阶段本身只读账本与源码，不写项目业务文件、不产 `attribution-map.json`；仅 P15 建账阶段按第 4 节写 `.qa-cache/ledger-v1/` 并清理私有临时目录，以及写上述结果报告 JSON（在隔离副本或调用方指定 `/tmp` 路径内）。脚本源码无 heredoc、不自行 `subprocess` 拉起引擎（引擎腿由闭环执行原语按既有槽/隔离机制执行）。

## 8. deferred 与测试 seam 登记

- deferred（四列：登记对象｜现状（唯一进入方式与守护测试）｜触发条件｜退出登记）：

| 登记对象 | 现状（唯一进入方式；守护测试） | 触发条件 | 退出登记 |
| --- | --- | --- | --- |
| `outcome["view"]` / `freshness_state` 的 `view` 键 | B05 阶段不存在（`ledger_cycle` 原生闭环 outcome；守护 `tests/unit/test_see1807_renew_cycle.py`） | B08 `MapView` 改纯账本查询支撑且 `map_contract.refresh`/`map_status` 薄委托账本接口 | B08 视图契约定稿接线后删除本条并同步 `ledger-interface.md` §11.4 |
| `map_contract.refresh` / `map_status.status` 切源到 `ledger_cycle` / `ledger_status_dict` | 暂留旧 `ledger_renew.refresh_ledger_round` 与 `ledger_gate.rerun_plan`（守护 `test_see1806_ledger_renew_part01/02`、`test_c3_map_contract_see1631` 原样全绿） | B08 薄委托批次派单执行 | B08 切源且旧 `refresh_ledger_round`/`rerun_plan` 零调用后删除本条 |
| `tests/support/no_legacy_map_io.py` 全量运行期拦截（§SPEC-021） | B05a 由新单测的公开函数/文件打开桩验证新闭环零旧图 IO；全仓插件未上线（守护 `test_see1807_renew_cycle.py` 的拦截测试） | B09 计划接线 `tests/conftest.py` 并按 §SPEC-021 原命令跑全仓 | B09 §SPEC-021 上线且本批单测内联拦截可精简时删除本条 |

- 测试 seam 说明：闭环测试通过公开参数 `runner`（以及公开模块属性 `ledger_cycle.refresh_cycle`、`ledger_cycle.select_and_renew_cycle`、`ledger_cycle.plan_brief`、`ledger_gate.ledger_status_dict`、`ledger_select.select_tests_for_changes`）注入假执行或桩；**无仅测试消费的公开符号、无新增退役别名、本窄修无私有名引用新增**（合并 master 带来的 `seam_baseline_see1773.json` 变化为上游既有基线合并，见三表台账说明）。

## 6. D-013 返工第②步契约增量（2026-12-30）

本节细化/取代第 1、3、5 节对应的默认值与默认腿实现描述；`outcome` 顶层 6 键不变，新增汇报键全部挂在 `executor` 与 `parallelism` 子字典内。`ledger-interface.md` 因 40,000 字节上限已满（39,997 字节）不在本批改字，本节为唯一契约增量落点。

### 6.1 记录输入面口径（定案 4.1 未收窄，修实现空键缺陷）

- 定案 4.1 原文「输入取超集：测试脚本本身、它引用的 helper 和 mock、上次跑到的生产文件、声明依赖涉及的文件、读到的资源」**一字不改**。
- 实现口径修正（`ledger_key.collect_record_inputs`）：`lines` 表给全部插桩文件建键、未命中的值为 `[]`（空列表 = 上次**没跑到**）；「上次跑到的生产文件」只取 `lines` 中**非空命中**（`lines[k]` 非空列表）的键，未命中空键及其一层内容 preload 不进输入摘要。选择续新失配判据与输入摘要同口径后，改一个生产文件只让真跑过它的记录失配、被选择重跑，收敛到全 fresh。

### 6.2 无默认时限与进展感知挂死守卫（§SPEC-045）

- `refresh_ledger`/`refresh_cycle` 的 `timeout_s` 默认 `None`、`renew_budget_s` 默认 `None`：不传时 runplan `plan.effective["no_timeout"]=True`、`timeout_enabled=False`、`renew_budget_enabled=False`，腿无墙钟超时、闭环无总预算截止。
- 显式传 `timeout_s` 或 `renew_budget_s`（非 None）才启用对应上限（显式 `timeout_s` 仍按 runplan 既有派生预算规则生效，除非另传 `renew_budget_s`）。结果 `executor.limits` 如实汇报 `timeout_enabled`/`timeout_s`/`budget_enabled`/`renew_budget_s`/`hang_stall_guard_s`/`source`。
- **挂死按有无进展判定**（`renew_runtime.progress_spawn(stall_s)`）：子进程在运行期间只要有 stdout/stderr 字节到达**或** `/proc/<pid>/stat` CPU 时间片增长就算有进展、继续跑；连续 `stall_s` 秒两者都零变化判挂死，杀进程并抛 `HangStallError`（非 `TimeoutExpired` 子类、不进 runplan `_REPAIRABLE` 状态表——**不静默重试**，原样具名退出且不写回账本）。`stall_s` 由实测墙钟算出（`renew_exec.compute_stall_s`，缓存命中不退化）：`max(20×裸启墙钟, 4×历史最慢单批墙钟 max_leg_wall_s, 4×平均单批墙钟, 10×模板墙钟)`（倍率为安全余量政策值，无固定秒数上限；仅全零 mock 输入退 1.0s 并披露），来源写进 `parallelism.budget_plan.stall_s_source` 与 `executor.limits.hang_stall_guard_s`。
- **预算时钟起点**：闭环 `renew_budget_s` 时钟在插桩模板与并发规划完成后、腿扇出前起算（总预算耗尽仍在写回前具名退出，不写回）。

### 6.3 批次断点续跑（`renew_runtime.RenewCheckpoint` + runplan `leg_checkpoint`）

- 存档：`<root>/.qa-cache/ledger-v1/renew-progress.json`，原子写（同目录唯一 tmp + `os.replace`，线程锁保护）。
- **断点键**：每腿键 = 腿内排序后 unit 集合的 sha256 前 20 位（配腿号前缀区分臂/批，并与臂命名空间 `gut:`/`gh:` 叠加隔离）。批次划分变了自然重跑该组；并发宽/负载波动不影响已完成批次命中。
- **续跑指纹**：`canonical_sha256({env: 本轮实际要跑臂的环境子键快照, scripts, features, inst, files, source_digest: 插桩目标文件内容 sha256 摘要})`（不含并发数值与预算参数）。指纹一致才沿用旧断点（`reused=True`）并沿用断点内保存的 `run_uuid` 使旧探针 sink 可被读回；指纹不一致直接丢弃旧进度另起存档。
- **只认「上轮已完成」快照**：`get_done` 只读实例加载时的 `prior_done` 快照，本轮运行中刚 `mark_done` 的条目对本轮 `get_done` 不可见（防跨线程/自跳过）。只持久化 `results` 非空且 `not_run` 为空的批次；恢复时也拒绝 `repaired.not_run` 非空的条目。
- **完成判定与清理**：续跑恢复缓存 `repaired` 与旧 xdg 探针目录（`py_library` 之外无耦合，XDG 在 `collect_wave` 读回合并成功后统一删除），并保留断点 `harvest_dir` 的各腿 CSV 日志路径供 `_try_cached_leg` 重读进 `csv_paths`/`csv_completed`，与本轮新跑批合并做一次探针读回和写回、全 fresh 复检；复检通过后先清 `.qa-cache/runplan-harvest` 全部历次收割目录（`renew_exec.cleanup_harvest_dirs`）再 `clear()` 断点文件（`clear()` 只删文件、保留 `prior_done`/`reused` 供 `executor.resume` 汇报）。
- **SIGKILL 后槽清理**：槽租约获取并 `sync_slot_tree` 后先对槽根执行 `_recover_stale_backups` 回收上进程遗留的陈旧备份；`sync_slot_tree` 保持纯同步语义（本轮套件文件照常同步进槽，供单 feature 腿在槽内 `res://` 运行），`.gqt-run-*` 清理归槽租约生命周期（`gutexec/exec_slot.py` 在租约获得后 yield 前与租约释放前各清理一次槽内 `gherkin/generated/` 下的 `.gqt-run-*`，持久槽结束时零残留且不打断租约内套件同步）。`GherkinBatchSuiteAdapter` 的私有套件目录直接建在槽内并在 teardown 回收，主根零套件目录污染。

### 6.4 实测预算规划、分批与两臂并行（§SPEC-044 / §SPEC-049）

- 规划纯函数 `runplan.budget.optimal_renew_plan`（默认真实路径且未显式给宽/env/runner 时生效，结果写 `parallelism.budget_plan` 与 `batch_derivation`）：
  - **机器实测输入**（单源 `gutexec.perf.sample_snapshot()`）：`cpu_count`（`os.cpu_count()` 主机逻辑核，另披露 `cpu_effective_cores`）、`load1`（1min 负载）、可用内存 MiB、引擎 RSS MiB（优先取上一轮 `RUSAGE_CHILDREN` 峰值；首轮用本次实测 `godot --headless --quit` 子进程 `os.wait4` `ru_maxrss`）。该裸启内存探针与其它子进程一样用一次性隔离 `HOME`/`XDG_DATA_HOME`/`TMPDIR`（`renew_runtime.isolated_probe_env`，不继承真实用户目录，测后整目录清理，§SPEC-048）。
  - **容量公式与常数出处（§SPEC-065，B06e-1 起生效，ADR-0034 取代 ADR-0030 计价与 CPU/内存上限条款）**：CPU 槽 = `floor((极限核数 − 实测 CPU 实占核数) ÷ 每路实测核数)`、内存槽 = `floor((可用内存 − 额外安全预留) ÷ 每路实测独占内存)`——内核可用内存（MemAvailable）已净扣其它进程实占，「额外安全预留」只是可用内存内另加的安全余量（规划层为 extra_engine 计入 2 份每路内存），不得再把非 gqt 进程占用当保留重复扣（T1 修正）；`per_lane_mem_mib` 等校准键统一映射进公式并标 `measured calibration file`，`capacity = min(cpu_slots, mem_slots)`；余量或可用额不为正判 **0 路并具名 `zero_reason`，不放大**。当前负载是 `/proc/stat` jiffies 差分实测实占（全部进程，含其它 gqt 进程），不再用 load1。旧常数（CPU 25% 余量、每路权重 2、内存 12%、保底 2048、基础额 1920、单价 2688/5376、上浮 8%）**不再参与两条路数计算**；静态单价仅在尚无实测时回退并标 `estimated`（出处=设计先验、适用范围=无实测校准时的保守上界）。实测值优先：校准文件放项目根固定路径 `.gqt-measured-budget.json`（§SPEC-066 采集脚本产出），规划侧 `attrmap/measured_plan.py` 组装实测参数对象后**显式传参**（`plan["measured_budget_params"]` → `RunOptions.measured_params` → `perf_req` → `build_plan`）喂给执行期预算租约，公式与租约同一把尺；全链不读/不写进程环境变量、不持模块级缓存（Owner 2026-12-31 裁决）；`EXTRA_ENGINE_RESERVE_CORES=2.0` 预留核额度让两臂第 2 引擎补额（`extra_engine`）即批即得，租约 CPU 折减不再用 `load1−committed`（防正反馈自锁）。零容量时 `_measured_concurrency` 具名拒绝（`MapContractError`），不借 None 偷偷放大。
  - **两臂并发宽分配**：各活跃臂保底 `min(n_arm, 2)` 请求位（反串行下限，政策规则），余槽按实测单位工作量 `n*u` 比例分配；跨进程实批并发由机器预算租约与全局引擎闸封顶（请求宽与 facts 实批宽都汇报）。
  - **分批（§SPEC-057② + §SPEC-058 收尾 + §SPEC-068，取代「一成待校准」与 §SPEC-057① 两句旧话）**：批数由实测 `u`、冷启动 `c` 与总量 `n` 共同推导——`ideal = u*n/w`，`budget = max(c, α*ideal)`（**α=0.01，B06e 按 §SPEC-058① 校准**：比值 R=ideal/c 达 1 万时额外波次启动开销占理想工作时间 ≤1%），`waves_max = max(1, floor(budget/c))` 保证 `(waves−1)*c ≤ budget`；批大小目标 `target = ceil(sqrt(n*c/(u*w)))`；`batches = min(n, max(w, min(ceil(n/target), waves_max*w)))`（各批差 ≤1）；**R ≥ 1e6 时批数另受 `b_cap_unit = n ÷ ceil(900c/u)` 封顶**（一批有效工作时间 ≥900c）；**批大小为 1 仅当 `n ≤ width` 或 `u ≥ c`**。①～③由判别测试在合成网格上核对并各带反例对照（`runplan/batch_policy.py` 单源谓词）。
  - **损失份额口径（§SPEC-058④，最坏情况）**：`loss_share` = `min(1, min(width, batches)×batch_size/n)`（在途批全部丢失；乘积超总量按物理上界封顶 1——批大小向上取整的多余部分物理上不存在），`loss_share_single_batch` = `batch_size/n` 另列；两者在 `batch_derivation`（含 `loss_share_semantics`）与夹具报告都写明口径。
  - **首轮无拟合（§SPEC-068③）**：不拿裸启动墙钟当每批启动开销切波数——首轮计划为两组相差 ≥2 倍、各 ≥2 批的拟合样本（`size_groups`/`batch_sizes_plan` 精确到批，总大小恒等于 n），经 runplan `explicit_batch_sizes` 一次执行精确切批；本轮写回后拟合成立则后续波按实测 u/c 推导，OLS 拒收（负斜率/组不良态）时如实标 `estimated` 并保留 `*_fit_skipped_reason`；`first_run_sample_done` 落盘后不再重复样本组执行。
  - **断点轮批划分稳定**：断点文件含已完成腿时，下一轮沿用上一轮批大小列表与并发宽（`renew-batch-plan.json`，与断点同生命周期），保证 `_leg_ck_key`（单元集合哈希）精确命中、只补未完成批，不因现场负载抖动重跑已完成批。
  - **拟合良态（④）**：u/c 拟合只在样本含「批大小相差 ≥2 倍的两组、每组 ≥2 样本」时记录；否则保持未拟合并把原因写进 `*_fit_skipped_reason`，不编造斜率。
  - **提交后辅助（⑥）**：`update_measured_costs` 与收割清理失败只记入 `post_commit_warnings`，不把已提交续新报成失败、也不静默；断点文件在全 fresh 复检后清理恰一次。
  - **单位成本落盘**：每轮成功提交后累计各批大小的墙钟均值样本并拟合 `u`/`c` 写 `<root>/.qa-cache/ledger-v1/renew-unit-costs.json`。
- **执行与准备**：两臂经 `runplan.budget.fanout` 并发跑；模板一次共享、GUT `prepare_wave` 幂等；feature 默认 `GherkinBatchSuiteAdapter`（槽内一次套件编译/插桩/validator 预检，冷进程多 key `-gtest` 批跑，`build_gherkin_leg_verdicts` 单源判定，teardown 清套件与槽）。注入 `leg_executor` 与 `increment_runner` 非账本调用方行为不变。
- **耗时与资源汇报**：`executor.stages_s`（`instrument_and_slot_prep` 取并发两臂 `prep_s` 的 `max`；`gut_arm`/`gherkin_arm` 扣各自 `prep_s`，口径见 `stages_s_source`）、`total_wall_s`、`peak_rss_mib`、`harvest_dirs_cleaned`。
