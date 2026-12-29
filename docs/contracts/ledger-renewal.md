# 账本原生续新闭环、写回与读表收割契约

> **CLI 入口**：本批无新 CLI 子命令；Python 公开门面 `ledger_entry.refresh_ledger`/`ledger_entry.select_and_renew`（CLI `measure map-update` 在 B08 `map_contract.refresh` 切源时接入）。
>
> **源码入口**：`attrmap/ledger_cycle.py`（闭环编排与分流单源）、`attrmap/ledger_writeback.py`（facts 写回与 CSV JSONL 收割单源）、`measurement/ledger_legs.py`（执行腿默认实现）；公开门面 `attrmap/ledger_entry.py`；探针读回原语 `measurement/increment_runner.py::read_probe_facts`；存储底座 `attrmap/ledger_store.py`
>
> 新鲜度判据 `records_state` 与 `csv_reads` 格式见 [ledger-interface.md](ledger-interface.md) 与 [ledger-selection.md](ledger-selection.md)；公共信封与退出码见 [envelope.md](envelope.md)；全部分册导航见 [contract.md](../contract.md)。
>
> 本文是权威契约来源之一；实现与本文冲突时以代码为准并回改本文。公共 Python 入口错误在 Python 边界直接抛异常（无进程 exit code），经 CLI 入口出口时按公共信封规则映射（现行 `map-update` 映射见 [measure-map.md](measure-map.md)）。

## 1. `ledger_entry.refresh_ledger` 与 `select_and_renew` 薄委托契约

- **`refresh_ledger(project_root, files=None, timeout_s=600, renew_budget_s=None, *, shard_width=None, gherkin_shards=None) -> dict`**：
  - 签名与 B01 一致（参数名/默认值/`shard_width` 与 `gherkin_shards` keyword-only 均不变）；函数体只做运行时属性薄委托 `ledger_cycle.refresh_cycle(project_root, files, timeout_s, renew_budget_s=renew_budget_s, shard_width=shard_width, gherkin_shards=gherkin_shards)`，原样传参（`None` 参数由 `ledger_cycle` 内默认解析为 `6`/`4`），不持有缓存、不直接 IO。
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
| `parallelism` | `dict` | 6 键：`shard_width`（int，缺省 6）、`shard_width_source`（`"default"`/`"parameter"`）、`gherkin_shards`（int，缺省 4）、`gherkin_shards_source`（`"default"`/`"parameter"`）、`global_godot_slots`（int 或 `null`）、`global_godot_slots_source`（`"env"`/`"default"`/`"invalid_env"`） |
| `executor` | `dict` | 3 键：`channel` ∈ `{"noop", "incremental", "full_measurement"}`（`noop` 仅 `already_fresh=True`；`full_flag`（无 heads 首次或 GUT `lane=test` 在册记录全过期）为 True 时 `"full_measurement"`，否则 `"incremental"`；`full_measurement` 仍复用同一执行原语、仅 `instrument_targets` 扩为生产宇宙）、`full_arms`（`full_flag` 时 `{"gut_full": "all_stale"}`，否则 `{}`）、`threshold`（int，恒 `30`，披露兼容键） |
| `selected_scripts` | `list[str]` | 本轮有执行证据实际跑成的执行项（`res://` GUT 脚本路径与 `res://<feature_path>` 排序去重；无头路径截断不影响 `records_state` 判定，仅作本轮实跑披露）；`already_fresh=True` 时为 `[]` |
| `instrumented_files` | `list[str]` | 本轮插桩的生产 `.gd` 仓相对 `rel` 排序去重（不含已删/未插桩文件、不含 CSV/`.feature`）；`already_fresh=True` 时为 `[]` |

- **`view` 键在 B05 阶段不存在**：`outcome` 不返回旧投影 `MapView` 也不返回 `view: None` 占位键（避免调用方误以为拿到旧 `MapView`）。
- **B08 视图定稿安排**：B08 将 `MapView` 改为纯账本查询支撑（去 `doc` 与旧三断言）且 `map_contract.refresh` 薄委托 `ledger_entry.refresh_ledger` 时，由 B08 在同一契约变更中定稿 `map_contract.refresh` 的视图适配（或保持其公开 `refresh` 视图契约适配键）与 `map-update` CLI `summary.mode`/`summary.reason` 映射，并同批更新测试与契约。B05a 不提前半切 `map_contract.refresh`。
- **`map-update` CLI `summary` 兼容**：B05a 未改 `map-update` CLI 与 `map_contract.refresh` 路径，P4「`map-update` `summary` 不变」在 B05a 原样成立。

## 3. `ledger_cycle` 公开闭环与分流接口

- **`refresh_cycle(project_root, files=None, timeout_s=600, renew_budget_s=None, *, shard_width=None, gherkin_shards=None, selection=None, runner=None, env_subkey_provider=None) -> dict`**：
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

## 5. 执行腿默认实现、非插桩标记与探针读回

- `measurement/ledger_legs.py` 公开类 `LedgerLegRunner`（闭环默认 `runner`）三个公开方法签名与返回要点：
  - `measure_gut_instrumented(project_root, instrument_rels, script_names, timeout_s, *, gut_dirs=None, run_uuid=None, recipe=None, env_extra=None, workers=None) -> dict`：复用 `increment_runner.prepare_attr_templates` 一次性准备只读共享模板后调 `execute_rerun_scripts` 与 `read_probe_facts`；可选 `env_extra` 透传子进程 env（闭环插桩分支传 `env_extra={"GQT_CSV_READ_LOG": <私有临时路径>}`，使一次插桩腿同时产出探针行覆盖与 CSV 读表 JSONL，闭环插桩分支只跑一次插桩腿、不再跑第二遍非插桩腿）。并发分批规则（B05b）：`workers` 显式指定并发批数；缺省 `<8` 脚本单路（使用原始 `run_uuid`），≥8 脚本取 `min(6, exec_slot.pool_size(root), 脚本数)` 批按轮询均分（`_round_robin_chunks`）。**CSV 日志并发隔离（B06a）**：多批（`chunks > 1`）时若 `env_extra` 含非空 `GQT_CSV_READ_LOG`（记为 `B`），第 `i` 批子进程 env 中的 `GQT_CSV_READ_LOG` 改为同目录派生文件 `<B 的 stem>.batch<i><B 的 suffix，缺省 .jsonl>`（其余 `env_extra` 键原样复制保留），使任意两个并发 Godot 进程绝不追加同一个日志文件；单批（含 `workers=1` 或 `<8` 脚本默认单路）时 `env_extra`（含 `GQT_CSV_READ_LOG` 原路径）原样透传不派生。facts 返回新增键 `csv_log_paths: list[str]`：单路为 `[原 csv_log_path]`（若未传 `GQT_CSV_READ_LOG` 则为 `[]`），多批为各批派生路径列表；`measure_gut_uninstrumented`（自身按脚本串行冷跑，无并发进程共写）同样在返回 facts 中附 `csv_log_paths`（`[csv_log_path]` 或 `[]`）。各批以 `<base_uuid>_p<i>` 独立 `run_uuid` 经公开池原语 `gutexec.perf.thread_fanout`（P2 池构造单源合规）在独立执行槽并发执行，只读共享同一 `templates`，各批 `xdg_homes` 由该批 `read_probe_facts` 内部 `finally` 回收一次；外层合并各批 `test_to_lines`/`script_to_lines`（按 `(ident, rel)` 行集并集）、`test_to_functions`/`script_to_functions`（fid 集并集）、执行账 `results` 顺序拼接后统一算 `verdicts`/`ran_idents`/`not_run`/`timed_out`（任何一批 `not_run` 都进入合并 `not_run` 触发闭环 fail-loud），`leg_evidence` 合并为 `{bundles: len(templates), probes_fired: 各批之和, vacuous: 各批全 vacuous}`。返回含 `probe_measured=True` 与上述合并键、`csv_log_paths` 及 `arm_exec_s` 的 dict。闭环 `_run_gut_parts` 将 `facts["csv_log_paths"]`（缺键时回退 `[base_csv_log_path]`，空腿为 `[]`）作为 `csv_log_path` 传给 `ingest_probe_facts` → `harvest_csv_read_log` 合并多文件，并继续以本轮 `executed_scripts` 作 `csv_replace_scripts`（本轮重跑但零读表的脚本清掉旧 CSV 读表项）。`GQT_CSV_READ_LOG` 文件均在闭环私有 `tmp_dir` 内，腿结束 `finally` 清理临时目录时一并删除，不残留。
  - `increment_runner.execute_rerun_scripts` 增 keyword-only `env_extra=None`：非空时经 `_call_rerun_one` → `_rerun_one` 在独立 `env` 字典上 `env.update(env_extra)` 注入子进程环境（`env_extra` 为空时不传额外 kwarg、保持对既有 5 位置参 `_rerun_one` 测试替身的兼容，子进程 env 与 B05a 默认一致）；位置参数签名顺序不变。
  - `measure_gut_uninstrumented(project_root, script_rels, timeout_s, *, csv_log_path=None, gut_dirs=None, mark_current_test=True) -> dict`：对每个 `script_rels` 调 `gutexec.cold.run_once(RunRequest(project_root=..., timeout_s=..., selection=Selection(tests_glob=<res:// 脚本路径>), env_extra={"GQT_CSV_READ_LOG": <csv_log_path>}（仅 csv_log_path 非空）, isolation="fresh", mark_current_test=True, label="ledger-noninstrumented"))`；返回 `probe_measured=False` 的 GUT facts dict（`lines` 由写回侧继承，`ran_idents`/`verdicts` 由 GUT 输出 `* test_` 行与执行账证据算出）。
  - `measure_gherkin(project_root, feature_keys, instrument_rels, timeout_s, *, run_uuid=None, recipe=None) -> dict`：复用 `prepare_attr_templates`（仅 `instrument_rels` 非空时准备模板）与 `run_gherkin_increment_leg`；按编译 scenario 身份集合（`gherkin_scenarios` ∪ `t2l`）和 `executions` 的 `failing_tests` 逐场景算 `verdict`（场景红不判 `not_run`；仅腿未执行/拉起失败/`rc=None`/`rc!=0` 且零可归因失败名判 `not_run`）；`feature_keys=[]` 早返空结果不执行。
- 执行账判定分离口径（`parse_gut_script_results`）：`error_kind=="timeout"` 入 `timed_out`（不刷新该脚本旧行）；`error` 非空或 `rc is None`（`launch_or_rc_missing`）、`rc != 0` 且零 `failing`（`rc_nonzero_no_failing_names`）、`rc == 0` 且 `executed`/`pairs`/`failing` 全空（`zero_execution_evidence`）入 `not_run`。闭环对任一腿非空 `not_run` 立即抛 `MapContractError` fail-loud。
- 标记契约（P9）：`RunRequest.mark_current_test` 与 `LegSpec.mark_current_test` 默认 `False` 完全不动；默认 False 时 argv 与工程树逐字节不变（`test_see1806_test_marker_*` 零改钉）。闭环只在非插桩腿调用处显式传 `mark_current_test=True`，插桩 GUT 腿不挂标记钩子避免争写 `gqt_cov_slot`。
- **`increment_runner.read_probe_facts(project_root, run_uuid, templates, xdg_homes, *, arm="gut_full") -> dict`**：公开探针 facts 读回原语（内部与 `_gherkin_leg_readback` 共用同一 `_collect_probe_payload` 实现，并把 `arm` 形参作为 `arm_label` 透传给 `build_attribution_map`，默认 `"gut_full"`）。读回顺序：`templates` 各 rel 的 `_read_attr_merged` → `persist_duration_summary`（consume=False 旁读）→ `_read_registries(consume=True)` → `_fid_by_line_from_registry` → `build_attribution_map(arm_label, ...)` → 按非空 `probe_lines` 读 `_read_hits_merged` 求 `probes_fired` 并组装 `leg_evidence`（`bundles=len(templates)`、`probes_fired`、`vacuous=bool(templates) and all(无 probe_lines)`）→ `finally` 逐 `xdg` 目录 `force_rmtree` 回收（`xdg_homes` 的唯一回收点）。不读写任何整图 JSON 文件。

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
