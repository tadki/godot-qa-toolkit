# 制品与缓存读写矩阵（架构现状）

> **源码边界**：`src/godot_qa_toolkit/` 中写盘的模块；路径以被测项目根 `<root>` 为基准
> **关联契约**：写入边界见 [envelope.md](../contracts/envelope.md)，归属地图见 [measure-map.md](../contracts/measure-map.md)，续跑与执行机制见 [mutation-execution.md](../contracts/mutation-execution.md)，等价账本见 [mutation-equivalence.md](../contracts/mutation-equivalence.md)
> **关联决策**：[ADR-0005](../adr/0005-disk-shadow-slots-replace-memory-injection.md)（影子槽）、[ADR-0010](../adr/0010-attribution-map-unique-per-project.md)（归属地图项目唯一）、[ADR-0013](../adr/0013-prewarm-freshness-proof.md)（导入预热证明）、[ADR-0023](../adr/0023-mutation-eta-online-and-read-side-fold.md)（耗时估算的校准样本）、[ADR-0029](../adr/0029-ledger-key-immutable-objects-and-transition-gates.md)（账本不可变对象与过渡门）、[ADR-0031](../adr/0031-ledger-single-source-read-gate-and-no-full-fallback.md)（账本判据单源与取消全量回退）；落点见[文档索引](../README.md)
> **核对基准**：2026-12-27，源码 `27b3de24`。本文只写此刻为真的读写关系，取舍与沿革见关联决策。

## 1. 职责边界

- **负责**：登记 gqt 在被测项目、系统临时目录与用户目录里写入的每个制品：谁写、谁读、何时失效、怎么清理。
- **不负责**：对消费方的输出契约（归[契约入口](../contract.md)）；槽与预热的内部机制（归 [gutexec.md](gutexec.md)）；续跑与覆盖投影在流水线里的位置（归 [mutation-pipeline.md](mutation-pipeline.md)）。

## 2. 结构与数据流

```mermaid
flowchart LR
    MEAS["attrmap：续新编排 → measurement 槽内测量执行"] --> LEDGER["ledger-v1：记录对象与指针表"]
    LEDGER -->|记录全 fresh 才导出| MAP["attribution-map.json"]
    MAP --> SELECT["mutation 选面"]
    MAP --> BASE["mutation 判定基线"]
    MAP --> CACHE["gqt-coverage：投影派生缓存"]
    MAP --> COV["coverage 投影"]
    ESLOT["gqt-exec-slots：固定隔离槽"] --> MEAS
    BASE --> RUN["mutant 执行"]
    SELECT --> RUN
    CACHE --> RUN
    RUN --> RESUME["gqt-mutation-resume-v2"]
    RESUME --> DIFF["下一轮的差分跳过"]
    PREWARM["gqt-prewarm：导入预热证明"] --> SLOT["create_slot 影子槽"]
    SLOT --> RUN
```

读图：账本建立后归属事实来源是 `.qa-cache/ledger-v1/`；`attribution-map.json` 是账本记录逐条 fresh（`ledger_gate.records_state`）时由 `export_legacy_map` 原子导出的兼容投影视图（无账本时旧图自身仍是事实源；账本链路见 [ledger.md](ledger.md)）。覆盖投影派生缓存与续跑存储是兼容图的下游，绑定地图内容与执行证据，漂移即失效不再命中。`gqt-exec-slots` 承载测量腿在槽内的增量实拷与执行；预热证明只服务 `create_slot` 影子槽的复用判定。

## 3. 读写矩阵：`<root>/.qa-cache/` 内的制品

| 制品 | 写入方 | 读取方 | 失效锚点 | 清理 |
|---|---|---|---|---|
| `attribution-map.json`（归属地图兼容导出） | `attrmap/map_contract.py::refresh`（全程持 `<map>.lock`）：无账本或账本收口未启用时经 `map_build.ensure_map` 与增量管线以唯一临时文件加 `os.replace` 落盘；有账本且记录全 fresh 时由 `ledger_projection.export_legacy_map` 从账本投影以 tmp + `fsync` + `os.replace` 导出（已有导出与候选逐 JSON 相等时不写盘；`already_fresh` 而导出文件缺席时零引擎补导出）；账本单轮失败时 `attrmap/ledger_renew.py::_restore_export` 把文件还原成续新前字节 | `attrmap/map_contract.status` 与 `view`（消费入口）、`attrmap/verdict_source`（判定基线与新鲜度断言）、`mutation/truth_select`（选面）、`coverlink`（覆盖投影）、`coverage/mapping.py`、`risk/map_measure.py`、`mutation/plancheck.py`、`mutation/testscan.py` | `map_plan.decide` 的因素报告：schema、臂状态、recipe、测试面、内容指纹、feature 哈希、工具链哈希、视图契约（无账本路径）；有账本时只看 `ledger_gate.records_state` 的记录失配、缺记录与目标差集 | 不自动删除；装不出来的地图原子重建；账本记录失配时不被非 fresh 投影覆盖 |
| `attribution-map.json.lock` | `attrmap/map_source._refresh_lock`（flock） | 同左 | 不适用 | 不删；进程死亡时由操作系统释放 |
| `gqt-mutation-resume-v2/<file-key>/`（`manifest.json` 与逐位点条目） | `mutation/resume2.py::ResumeStoreV2`：manifest 由收尾方单点写，条目由各执行进程经 `runner.py`、`runhelp.py`、`worker_channel.py` 写 | `planning._plan_diff_phase`（经 `planner.py` 与 `diffengine.py` 的跳过规则与 killer 证书校验）、`merging.py`、`killbail.py` | file-key（项目内相对路径、`OPS_VERSION`、二进制类型、身份包摘要，不含测试面），加 header 与 scope 哈希、内容签名（不含行号）、`scene_hash`、位点级 `face_digest`、killed 证书与击杀测试选面 | 无自动清理；身份漂移的旧条目不读不写不删；基线脏且红测试未被剔除的中止路径经 `purge_file_entries` 撤除该文件全部条目（manifest 不动） |
| `gqt-coverage/<key>.json`（覆盖投影派生缓存） | `coverlink.py（顶层共享基座）`，投影时写穿 | `mutation/prefilter.py` 经 `coverlink.load_projection_raw` 读取与校验；`load_projected_coverage` 是契约入口登记的测试 seam | 绑定包逐项比对：map schema、recipe、目标文件 sha、测试面摘要、映射内容哈希、执行证据哈希 | 无自动清理 |
| `gqt-timing/<key>.json`（耗时历史） | `timing.py::TimingStore`，由 `executor.run_mutation_serial`（串行入口）与 `cli_mutation_run.py`（单文件编排）构造，供 mutation 串行/退串行路径使用 | 同左 | 7 天有效期加 `git_rev`；键是项目内相对路径、套件类型、tests_glob 与 binary_kind 标签的 sha1（`timing.py::store_key`） | 过期条目读作无历史，文件不删 |
| `gqt-mutation-cost-priors.json`（成本先验） | `mutation/cost_priors.py::record`，`executor.py` 单文件收尾时写，单写者 | `cost_priors.prefers_serial`（`executor.py` 的串并行仲裁）、`cost_priors.prefers_serial_quiet`（`eta.compute_eta` 的静态 ETA 通道判定） | 不失效；跨轮合并，0 值不覆盖旧值 | 无 |
| `gqt-mutation-file-timing.json`（耗时估算的逐文件校准样本，配 `gqt-mutation-file-timing.json.lock`） | `mutation/eta.py::record_file_leg`：串行路径由 `runner._record_eta_actual` 在 `run_mutation` 收尾写，并行编排由 `executor.py` 的单文件投影收尾写；多个 worker 并发写同一文件，靠内容为持有者 pid 的锁文件串行化读改写 | `eta.load_file_leg`（静态 ETA 的同通道历史）、`eta.tail_prior`（尾段先验） | 不失效；每个目标文件保留最近 24 条；数值字段损坏的条目整条跳过 | 无自动清理；活锁最多等 5 秒后放弃本条样本，持有者已死的锁由下一个写者回收 |
| `hang-registry.json`（卡住登记表，配 `hang-registry.lock`） | `mutation/hang_registry.py::record` / `resolve_transient` / `confirm`，冷热两条腿结束时追加，持文件锁 | 同模块的 `rows_this_run`（报告面 `hang_events`）与 `non_transient_count`（判击杀） | 测试选法（face 键）或被测代码（scope hash / 目标）变化即作废该域记录 | 无自动清理；跨进程跨次运行保留 |
| `host-wait-samples.json`（等待上限样本） | `mutation/host_wait.py::record_normal_run`：正常跑完的腿按选面键追加，落盘跨进程共享；写失败一次告警后回退进程内 | 同模块的 `derive_wait_ms`（推导上限）；不进 resume key | 文件缺失或损坏按空表处理（回落 120 秒） | 无自动清理；窗口按选面键保留最近 8 个 |
| `gqt-mutation-progress/<run-id>/`（进度分片） | `mutation/progress.py::ProgressReporter`，每个执行进程写自己的分片，带在线 ETA 时每个完成点重写 | `progress.read_progress`（读侧聚合，分片带 ETA 时另折叠出 run 级 `eta`；`src/` 内没有其它调用方） | 不适用，易失观测面 | run 目录保留 24 小时 |
| `gqt-prewarm/proof.json`（导入预热证明，配 `prewarm.lock`） | `gutexec/_prewarm.py::prewarm_with_proof` | 同模块的新鲜判定与 `guard_baseline_root` | 输入摘要或 `.godot` 输出封印与证书不一致 | 失效时改名 `.json.stale`，随后重签 |
| `gqt-godot-slots/slot_<i>.lock`（并发闸） | `gutexec/engine.py::GlobalGodotGate`（flock） | 同左 | 不适用 | 不删；进程退出即释放 |
| `mutation-pool/`（`pool.json`、`pool.lock`、`slots/<id>.lock`、`slots/slot-…/`） | `mutation/shadowpool.py`（取槽与归还）、`mutation/shadow.py`（mutant 写入与还原），建槽经 `gutexec.workspace.create_slot` | 同左 | 分层新鲜度：repo 侧 git 变更、目标三向校验、`.godot` 哨兵、预热证明双绑定 | 按槽数上限与磁盘预算做 LRU 清理；归还时还原目标并断言等于原码 |
| `probe-rw.lock`（插桩改写互斥） | `measurement/backup.py::probe_rw_lock`，供 `orchestrator.py`、`increment.py` 与 `diagnose.py` 使用 | 同左 | 不适用 | 不删 |
| `gqt-canonical-backups-<uid>/<run_uuid>/`（在树插桩备份） | `measurement/backup.py`：插桩前落 started 记录与逐文件原文 | 同模块的恢复走廊 | 不适用 | `finally` 原子恢复后删除；启动时回收同项目陈旧备份 |
| `gqt-intolerance-draft.json`（不耐受声明草稿） | `attrmap/map_source._persist_intolerance_draft`，建图或续新中断时写 | 使用者：保存为 `--intolerant-tests` 声明 | 不适用 | 无 |
| `gqt-gherkin-mutate-<pid>-<token>/` | `gherkin/mutate_runner.py`（batch 变异通道的 IR 临时副本） | 同次运行内 | 不适用 | 用后即删；下次启动清扫 pid 已死的残留 |
| `gqt-gherkin-worker-<uuid>/` 与 `gqt-gherkin-worker/` | `gherkin/mutate_runner.py`（常驻 worker 通道） | 同次运行内 | 不适用 | 退出与失败路径均回收；前者不带 pid 标记，被外部终止会滞留 |

| `ledger-v1/objects/<key>.json`（账本不可变记录对象） | `ledger_store.write_object`（由 `ledger_ingest.ingest_writeback` 经 `put_records` 在 `refresh` 的写回调用，`ledger_scope.apply_removals` / `merge_additions` 在差集摘除与新事实合并时也写新对象）：锁外写同目录 tmp + `fsync`，优先 `os.link` create-if-absent 原子发布（`FileExistsError` 直接复用现有对象、不进锁；`EXDEV`/`EPERM`/`EOPNOTSUPP`/`ENOSYS` 或无 `os.link` 走 `_heads_lock` 短锁内判存后 `os.replace`；其余 `OSError` 上抛） | `ledger_store.read_object` / `current_records`（供 `ledger_key` 失配计算、`ledger_projection` 投影、`ledger_query` 查询） | 同 key 永不改写（首写为准：同 key 重跑不刷新判定、行覆盖与 `duration_s`）；仅输入摘要、声明摘要或环境子键变化产生新 key 对象并移指针 | 剔除身份只删 `heads.json` 指针，旧对象留作孤儿不自动删除（GC 留后续专项）；`finally` 清自身临时文件 |
| `ledger-v1/heads.json`（当前生效指针表，配 `heads.json.lock`） | `ledger_store.merge_heads`（`put_records` 先锁外写全部对象再一次短锁提交）：`_heads_lock`（`fcntl.flock` NB 0.01s 轮询，默认 `timeout_s=30.0`，锁竞争超限抛 `MapLockWaitTimeoutError`，非锁竞争的 IO 错误立即原样上抛）内从磁盘重读再合并并 tmp + `fsync` + `os.replace`；`ledger_scope` 的差集摘除与新事实合并写新对象后同经 `merge_heads` 移指针 | `ledger_store.read_heads`（`map_status.status`、`map_read.view`、`map_contract`、`ledger_gate`、`ledger_key`、`ledger_query`、`ledger_projection`、`ledger_scope`、`ledger_renew`） | `schema_version="gqt-ledger-heads/1"`；`method_heads`/`script_heads`/`file_identities` 按键并入，`target_files`/`instrumentable_lines` 整键覆盖，`calibration`/`meta` 浅合并（`meta` 值为 `None` 表示删除该键），`remove_methods`/`remove_scripts` 显式剔除、`remove_files` 从目标/身份/插桩行/摘要表摘 rel 与 `prune_arms`+`prune_keep_*` 整臂剔除消失身份指针 | 不自动删除；缺失、坏 JSON、读失败或 schema 不符时 `read_heads` 返回 `None`（读门回退无账本路径） |
| `ledger-v1/decl_deps.json`（独立依赖声明） | 公开入口 `ledger_store.save_decl_deps`（`_heads_lock` 短锁 + tmp/`os.replace`；`refresh` 与 `ingest_writeback` 只读不写） | `ledger_store.load_decl_deps`（`ledger_key`、`ledger_query`、`ledger_ingest`） | `deps` 键为记录 `identity` 或 `res://` 脚本路径、值为依赖仓相对路径列表；声明列表变化经 `input_files` 的 `"\u0000decl_deps"` 保留摘要键使对应记录失配 | 不自动删除；缺文件 `load_decl_deps` 返空 `deps`；坏 JSON 或 schema 不符抛 `MapContractError`（账本读门捕获后按空声明表比对） |
| `ledger-v1/csv_reads.json`（CSV 读表记录与表快照，配 `csv_reads.json.lock`） | `ledger_csv.merge_csv_reads`（独立 `csv_reads.json.lock` 上 `fcntl.flock` NB 0.01s 轮询短锁，锁内重读合并 + 同目录 `mkstemp`/`fsync`/`os.replace` 原子写；超时 `MapLockWaitTimeoutError`，非竞争 IO 原样上抛）；上游由 `ledger_writeback.harvest_csv_read_log` 解析 JSONL 后调用 | `ledger_csv.load_csv_reads` / `tests_reading_csv`（CSV D17 选测）与 `collect_record_inputs`（`csv_reads` 精确 CSV 入记录 `input_files`）；闭环 `ingest_probe_facts` 经 `merge_csv_reads` 更新 | `schema_version="gqt-ledger-csv-reads/1"`；`by_script`（脚本 rel → CSV rel → `{rows, row_keys, csv_sha256, header}`）、`tables`（CSV rel → 表快照含 `sha256`）；`replace_scripts` 按脚本替换/清空、`remove_csv_rels` 从两表摘除删除 CSV | 不自动删除；缺文件返回空 `by_script`/`tables`；坏 JSON 或 schema 抛 `MapContractError`；只供选测/输入，绝不进探针 `lines` |
| `attr-durations-latest.json`（逐身份耗时摘要） | `shadowio.persist_duration_summary`（全量臂读回与增量 GUT/Gherkin 腿在 XDG 清理前调用）：读 `user://` 耗时 sink `qa-cov-attr-dur-<uuid>-<pid>.json` 与 `consume=False` 注册表 join 身份后，tmp + `fsync` + `os.replace` 按 `runs[run_uuid]` merge 写 `{"wall_ts", "durations"}` | `ledger_ingest.load_duration_window`（`ingest_writeback` 按 `t_start` 时间窗过滤，同身份晚者覆盖，写入本轮新建记录的 `duration_s`） | 文件缺失或损坏返回空表（`duration_s` 落 `None`）；输入未变导致同 key 命中旧对象时不改写对象内 `duration_s` | 无自动清理；进 c3r6 模板快照但不进语义指纹（D-017） |
| `.ledger-round.<随机>/product.json`（账本单轮续新的私有产物） | `attrmap/ledger_renew.py`（`_private_product_path` 建目录；增量腿、完整测量通道与目标差集测量把产物写到该路径） | 同模块读回后送 `ledger_ingest.ingest_writeback` 逐记录写回或 `ledger_scope` 并入行事实 | 不覆盖兼容图；`finally` 删除整个临时目录（进程被强杀时残留，无自动清扫） |
| `gqt-exec-slots/<group>/`（固定测量隔离槽：组内 `slot-<i>/`、`slot-<i>.lease`、`.manifests/slot-<i>.json`，槽内 `.gqt-exec-slot.json` 与 `.qa-exec-env/`） | `exec_slot.acquire_exec_slot`（建租约、`SLOT_MARK`）与 `exec_slot.sync_slot_tree`；调用方 `measurement/arms_exec.py`（`group="map-<arm>"`）与 `measurement/increment_runner.py`（`group="incr-gut"` / `"incr-gherkin"`）；腿内插桩与钩子只写槽内并在 `finally` 还原/清除 | 在槽内启动的 Godot/GUT 进程；`sync_slot_tree` 读 manifest 判增量 | manifest 记源 `[size, mtime_ns]`：未变且槽内 size 相符计 `skipped`，变更经 tmp + `fsync` + `os.replace` 实拷换 inode（`copied`，不硬链），源删删槽内 manifest 项（`removed`）；槽内引擎自生文件不在 manifest 永不清除；排除 `.git`/`.qa-cache`/`__pycache__`/`tests/reports/junit_report.xml`/`.gqt-exec-slot.json` | 槽目录、manifest 与租约文件复用不删；租约释放 `LOCK_UN` 并 `fd.close()`。全量臂本轮 `xdg/runs/<run_uuid>` 在臂读回后由 `cleanup_xdg_homes` 清理；增量 `xdg` 正常读回后清理（异常路径可残留），增量 `home`/`tmpdir` `finally` 即清；崩溃遗留的 `runs/<run_uuid>` 代码不清，按 mtime 年龄阈值离线回收 |

依据：对每个路径字面量在全仓 `grep`，再读写入点与读取点的函数体（2026-12-22 `fca2b9cb`；账本与耗时摘要两行按 2026-12-25 `6dfc53a0`、槽行按 2027-01-01 `b1b77255` 源码核对）。

## 4. 读写矩阵：项目之外的制品

| 制品 | 位置 | 写入方 | 读取方 | 清理 |
|---|---|---|---|---|
| fresh 农场槽 `gqt-mutation-farm/<slug>/gqt-slot-*` | 系统临时目录（linux 引擎） | `gutexec/workspace.py::create_slot`（未指定槽目录时：`gut run` 每片、池锁不可用时的回退） | 同次运行的引擎 | 用后即删；崩溃残留按 24 小时年龄清理（`mutation/shadow.py::prune_farm`）。win64 引擎的 fresh 槽落 `<root>/.qa-cache/mutation-pool/slots/` |
| 一次性隔离根 `gqt-godot-iso-<pid>-<token>/` | 系统临时目录 | `gutexec/engine.py::isolated_godot_env` | 同次运行的引擎 | 退出即销毁；下次启动清扫 pid 已死的残留 |
| 进程私有 `user://` 目录 `gqt-user-*` | 系统临时目录 | `gutexec/isolation.py::make_user_dir` | 同次运行的引擎 | 冷腿由 `mutation/runner.py` 在 `finally` 删除；常驻会话的目录没有显式删除，见第 7 节 |
| 补丁语法文件 `gqt-gd2py-grammar<uid>/gdscript-<哈希>.lark` | 系统临时目录 | `grammar_override.py::_patched_grammar_file`（内容寻址命名；同目录 tmp 加 `os.replace` 原子写） | 同模块 `_build_patched_parser` 的 `Lark.open`（不落 pickle，每个进程首次解析时构建） | 无清理：按 uid 分目录、按内容寻址，上游语法不变时跨进程复用同一个文件 |
| 会合目录 `.gqt-worker/` 与宿主脚本 `.gqt_worker_host.gd` | 影子槽内 | `gutexec/resident.py::WorkerSession` | 引擎侧宿主 GDScript | 会话启动前清场；随槽删除 |
| 测量准备缓存 `gqt-canonical-prep/<root-hash12>/` | 用户目录 `.cache`，`GQT_CANONICAL_PREP_DIR` 可覆写 | `measurement/prepcache.py` | 同左 | 按源码 sha256、recipe 哈希与 probe 算法版本失效；校验失败即隔离并重建 |
| 遗留 sink `qa-coverage-hits-*` | 隔离的 `user://` 与项目根 | 当前执行把 sink 写进一次性隔离的 `user://` | 不再是覆盖来源 | `coverage/evidence.py::prune_sinks`（`measure coverage --prune-sinks`，保留期缺省 7 天） |

| 测量临时 XDG / HOME / TMPDIR（`gqt-shard-*`、`gqt-incr-*`、`gqt-incr-home-*`、`gqt-incr-tmp-*`、`gqt-incr-gh-*`） | 系统临时目录（`tempfile.mkdtemp`） | 非槽根分片回退路径（`rep_env_for`）与增量 GUT/Gherkin 腿（`increment_runner.py`） | 同次腿执行与归属 sink 读回 | 增量腿 `home`/`tmpdir` 在腿内 `finally` 删除；增量 `xdg` 在调用方正常读回并落耗时摘要后 `force_rmtree`（异常中途退出可残留）；非槽分片 `xdg` 由臂清理入口回收；均无启动时陈旧清扫，崩溃残留需按 mtime 阈值清理 |

依据：同第 3 节的实测方法；补丁语法文件一行按 `8a903c1f` 复核，2026-12-20；临时测量环境行按 2026-12-25 `6dfc53a0` 核对。

## 5. 项目树内其它的 gqt 写入面

这三个位置不在 `.qa-cache/` 下，所以在影子槽里会被带走。

| 位置 | 写入方 | 读取方 | 清理 |
|---|---|---|---|
| `<root>/.gqt-attr-select/<id>/`（选面物化目录） | `mutation/truth_lines.py::materialize_selection`，按脚本集内容哈希命名，已存在即复用 | GUT（`-gdir`）、`killbail.py`（枚举脚本）、`shadowpool._sync_generated_dirs`（同步进 warm 槽） | 项目侧未见自动清理，见第 7 节 |
| `<root>/gherkin/generated/.gqt-run-<uuid>/`（私有套件目录） | `gherkin/suite.py`，带 `.gqt-owner` 标记 | 同次运行的 GUT | run 结束清理零残留 |
| `<root>/addons/gqt_test_mark_<run_id>.gd`（当前测试标记钩子，可带同名 `.uid` 边车） | `gutexec/test_mark.py::write_hook`（`stage` 进入时；`gqt gut run` 的冷分片与 `gqt gherkin run`） | 同次运行的 GUT（`-gpre_run_script=`） | `stage` 的 `finally` 经 `remove_hook` 只删本运行的文件与同名 `.uid` 边车 |

## 6. 写入纪律

- **真实源码树不落改动。** 变异只在影子槽内写目标（`mutation/shadow.py::inject_mutant`，临时文件加 `os.replace`）；归属建图（`test_attribution=True`）与增量续新的插桩只在 `gqt-exec-slots` 隔离槽内进行（槽内先落备份、`finally` 还原槽内并删槽内备份目录），非归属 `shadow_instrument=False` 路径保持源树插桩前先备份、`finally` 原子恢复（`measurement/backup.py`）。
- **一个制品一个写入方。** 兼容图只由 `attrmap/map_contract.py::refresh` 触发续新或账本导出（`export_legacy_map` 只由 `refresh` 链在记录全 fresh 时调用：锁外预检与锁内复检的已新鲜分支、账本单轮收尾、无账本路径的首次写回；已有导出逐 JSON 相等时不写盘）；账本记录对象由 `write_object` create-if-absent（首写者落盘），指针表经 `merge_heads` 短锁内重读合并，`decl_deps.json` 只由 `save_decl_deps` 写；续跑 manifest 只由收尾方写；成本先验只有 `cost_priors.record` 一个写者；耗时估算的校准样本只有 `eta.record_file_leg` 一个写入口，多个进程并发调用时由锁文件串行化。
- **项目等价账本只读。** `<root>/.gqt-equivalents.json` 由调用方手工登记，gqt 只在规划期读取（`equivalent.load_project_ledger`），不写、不改名；字段与生效规则见 [mutation-equivalence.md](../contracts/mutation-equivalence.md)。注意它与归属账本 `.qa-cache/ledger-v1/` 是两份不同制品。
- **原子写。** 地图、账本兼容图导出、账本对象与指针表、声明文件、耗时摘要（`attr-durations-latest.json`）、续跑条目、耗时历史、进度分片与 ETA 校准样本都先写临时文件再 `os.replace`（账本对象优先 `os.link` 原子入位，不支持时锁内 `os.replace`），读者不会读到半截文件；槽同步实拷也经 tmp + `fsync` + `os.replace` 换 inode，不原地覆写。
- **`.qa-cache/.gitignore` 有两种语义。** 建槽前置（`gutexec/workspace.py::ensure_qa_cache_ignored`）在文件不存在或内容不是 `*` 时覆写，写失败即失败；地图写入路径（`attrmap/map_source._ensure_map_dir_self_ignored`）只在文件不存在时写，写失败不报。两者是有意不同的。测量隔离槽另在 `.qa-cache/gqt-exec-slots/.gitignore` 缺失时写 `*`（写失败吞 `OSError`）。
- **跨进程互斥靠 flock 与锁顺序。** 地图锁、账本 `heads.json.lock`、槽位租约 `<slot-i>.lease`、`probe-rw.lock`、池账本锁、每槽锁、并发闸槽位；持锁进程死亡时由 OS 释放。账本 `heads.json.lock` 只在锁内做读 JSON/合并/写文件（不跑 sha 或引擎腿），对象写在锁外；`merge_heads` 锁内重读再合并使多进程写不同测试不丢更新。锁顺序固定「槽租约 → `GlobalGodotGate`（锚真实根）」，账本锁不与槽租约嵌套。ETA 校准样本的锁是内容为持有者 pid 的锁文件，经硬链接原子入位，由下一个写者回收（见 [mutation-eta.md](mutation-eta.md)）。

## 7. 已知限制

- `create_slot` 槽是项目的硬链接克隆（`gutexec/workspace.py::_populate`）：槽内新建与删除不穿透，原地改写真实仓已有的文件会穿透到真实仓（本条指 mutation / `gut run` 克隆槽；`gqt-exec-slots` 隔离槽为实拷，不硬链）。
- 常驻会话启动时创建的 `gqt-user-*` 目录，在 `WorkerSession.close()` 里没有显式删除；`worker_channel.py` 与 `killbail.py` 里也没有删除语句。这是读码结论，未实跑验证。
- `.gqt-attr-select/` 与 `gqt-coverage/`、续跑条目、耗时摘要都没有过期清理，只靠失效后不再命中或时间窗过滤。
- `gqt-gherkin-worker-<uuid>/` 不带 pid 标记，不在启动清扫范围之内。
- **孤儿对象与崩溃残留磁盘回收**：账本 `objects/` 孤儿对象不自动回收（保护持旧指针的并发读者，GC 留后续专项）；进程被强杀等崩溃遗留的槽内 `.qa-exec-env/xdg/runs/<run_uuid>` 与增量异常路径未走到读回后的 `gqt-incr*` 临时目录，代码不设自动清扫，回收口径为外部离线按 mtime 年龄阈值清理（如清理 mtime 超过 24 小时的 `runs/<run_uuid>` 子目录，清理时避开活跃 run）。
- **坏文件容错与 IO 错误**：`read_heads` 对坏 JSON/schema 不符返回 `None`（视同无账本走旧图读门），`read_object` 对坏 JSON 返回 `None`（读门披露为 `object_missing`）；`_heads_lock` 只对锁竞争的 errno 重试到超时并抛 `MapLockWaitTimeoutError`，其它 `OSError` 立即原样上抛。
