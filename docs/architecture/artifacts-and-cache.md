# 制品与缓存读写矩阵（架构现状）

> **源码边界**：`src/godot_qa_toolkit/` 中写盘的模块；路径以被测项目根 `<root>` 为基准
> **关联契约**：写入边界见 [envelope.md](../contracts/envelope.md)，归属地图见 [measure-map.md](../contracts/measure-map.md)，续跑与执行机制见 [mutation-execution.md](../contracts/mutation-execution.md)，等价账本见 [mutation-equivalence.md](../contracts/mutation-equivalence.md)
> **关联决策**：[ADR-0005](../adr/0005-disk-shadow-slots-replace-memory-injection.md)（影子槽）、[ADR-0010](../adr/0010-attribution-map-unique-per-project.md)（归属地图项目唯一）、[ADR-0013](../adr/0013-prewarm-freshness-proof.md)（导入预热证明）、[ADR-0023](../adr/0023-mutation-eta-online-and-read-side-fold.md)（耗时估算的校准样本）；落点见[文档索引](../README.md)
> **核对基准**：2026-12-22，源码 `fca2b9cb`。本文只写此刻为真的读写关系，取舍与沿革见关联决策。

## 1. 职责边界

- **负责**：登记 gqt 在被测项目、系统临时目录与用户目录里写入的每个制品：谁写、谁读、何时失效、怎么清理。
- **不负责**：对消费方的输出契约（归[契约入口](../contract.md)）；槽与预热的内部机制（归 [gutexec.md](gutexec.md)）；续跑与覆盖投影在流水线里的位置（归 [mutation-pipeline.md](mutation-pipeline.md)）。

## 2. 结构与数据流

```mermaid
flowchart LR
    MEAS["attrmap：续新编排 → measurement 测量执行"] --> MAP["attribution-map.json"]
    MAP --> SELECT["mutation 选面"]
    MAP --> BASE["mutation 判定基线"]
    MAP --> CACHE["gqt-coverage：投影派生缓存"]
    MAP --> COV["coverage 投影"]
    BASE --> RUN["mutant 执行"]
    SELECT --> RUN
    CACHE --> RUN
    RUN --> RESUME["gqt-mutation-resume-v2"]
    RESUME --> DIFF["下一轮的差分跳过"]
    PREWARM["gqt-prewarm：导入预热证明"] --> SLOT["影子槽"]
    SLOT --> RUN
```

读图：归属地图是唯一的持久事实源；覆盖投影派生缓存与续跑存储都是它的下游，绑定地图内容与执行证据，漂移即失效不再命中。预热证明只服务影子槽的复用判定。

## 3. 读写矩阵：`<root>/.qa-cache/` 内的制品

| 制品 | 写入方 | 读取方 | 失效锚点 | 清理 |
|---|---|---|---|---|
| `attribution-map.json`（归属地图） | `attrmap/map_contract.py::refresh`，持 `<map>.lock`，经 `attrmap/map_build.ensure_map` 与增量管线以唯一临时文件加 `os.replace` 落盘 | `attrmap/map_contract.status` 与 `view`（消费入口）、`attrmap/verdict_source`（判定基线与新鲜度断言）、`mutation/truth_select`（选面）、`coverlink`（覆盖投影）、`coverage/mapping.py`、`risk/map_measure.py`、`mutation/plancheck.py`、`mutation/testscan.py` | `map_plan.decide` 的因素报告：schema、臂状态、recipe、测试面、内容指纹、feature 哈希、工具链哈希、视图契约 | 不自动删除；装不出来的地图原子重建 |
| `attribution-map.json.lock` | `attrmap/map_source._refresh_lock`（flock） | 同左 | 不适用 | 不删；进程死亡时由操作系统释放 |
| `gqt-mutation-resume-v2/<file-key>/`（`manifest.json` 与逐位点条目） | `mutation/resume2.py::ResumeStoreV2`：manifest 由收尾方单点写，条目由各执行进程经 `runner.py`、`runhelp.py`、`worker_channel.py` 写 | `planning._plan_diff_phase`（经 `planner.py` 与 `diffengine.py` 的跳过规则与 killer 证书校验）、`merging.py`、`killbail.py` | file-key（项目内相对路径、`OPS_VERSION`、二进制类型、身份包摘要，不含测试面），加 header 与 scope 哈希、内容签名（不含行号）、`scene_hash`、位点级 `face_digest`、killed 证书与击杀测试选面 | 无自动清理；身份漂移的旧条目不读不写不删；基线脏且红测试未被剔除的中止路径经 `purge_file_entries` 撤除该文件全部条目（manifest 不动） |
| `gqt-coverage/<key>.json`（覆盖投影派生缓存） | `coverlink.py（顶层共享基座）`，投影时写穿 | `mutation/prefilter.py` 经 `coverlink.load_projection_raw` 读取与校验；`load_projected_coverage` 是契约入口登记的测试 seam | 绑定包逐项比对：map schema、recipe、目标文件 sha、测试面摘要、映射内容哈希、执行证据哈希 | 无自动清理 |
| `gqt-timing/<key>.json`（耗时历史） | `timing.py::TimingStore`，由 `cli.py` 构造，mutation 的串行路径使用 | 同左 | 7 天有效期加 `git_rev`；键是文件真实路径、套件类型与 tests_glob 的 sha1 | 过期条目读作无历史，文件不删 |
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

依据：对每个路径字面量在全仓 `grep`，再读写入点与读取点的函数体（2026-12-22，`fca2b9cb`）。

## 4. 读写矩阵：项目之外的制品

| 制品 | 位置 | 写入方 | 读取方 | 清理 |
|---|---|---|---|---|
| fresh 农场槽 `gqt-mutation-farm/<slug>/gqt-slot-*` | 系统临时目录（linux 引擎） | `gutexec/workspace.py::create_slot`（未指定槽目录时：`gut run` 每片、池锁不可用时的回退） | 同次运行的引擎 | 用后即删；崩溃残留按 24 小时年龄清理（`mutation/shadow.py::prune_farm`）。win64 引擎的 fresh 槽落 `<root>/.qa-cache/mutation-pool/slots/` |
| 一次性隔离根 `gqt-godot-iso-<pid>-<token>/` | 系统临时目录 | `gutexec/engine.py::isolated_godot_env` | 同次运行的引擎 | 退出即销毁；下次启动清扫 pid 已死的残留 |
| 进程私有 `user://` 目录 `gqt-user-*` | 系统临时目录 | `gutexec/engine.py::make_user_dir` | 同次运行的引擎 | 冷腿由 `mutation/runner.py` 在 `finally` 删除；常驻会话的目录没有显式删除，见第 7 节 |
| 补丁语法文件 `gqt-gd2py-grammar<uid>/gdscript-<哈希>.lark` | 系统临时目录 | `grammar_override.py::_patched_grammar_file`（内容寻址命名；同目录 tmp 加 `os.replace` 原子写） | 同模块 `_build_patched_parser` 的 `Lark.open`（不落 pickle，每个进程首次解析时构建） | 无清理：按 uid 分目录、按内容寻址，上游语法不变时跨进程复用同一个文件 |
| 会合目录 `.gqt-worker/` 与宿主脚本 `.gqt_worker_host.gd` | 影子槽内 | `gutexec/resident.py::WorkerSession` | 引擎侧宿主 GDScript | 会话启动前清场；随槽删除 |
| 测量准备缓存 `gqt-canonical-prep/<root-hash12>/` | 用户目录 `.cache`，`GQT_CANONICAL_PREP_DIR` 可覆写 | `measurement/prepcache.py` | 同左 | 按源码 sha256、recipe 哈希与 probe 算法版本失效；校验失败即隔离并重建 |
| 遗留 sink `qa-coverage-hits-*` | 隔离的 `user://` 与项目根 | 当前执行把 sink 写进一次性隔离的 `user://` | 不再是覆盖来源 | `coverage/evidence.py::prune_sinks`（`measure coverage --prune-sinks`，保留期缺省 7 天） |

依据：同第 3 节的实测方法；补丁语法文件一行按 `8a903c1f` 复核，2026-12-20。

## 5. 项目树内其它的 gqt 写入面

这两个位置不在 `.qa-cache/` 下，所以在影子槽里会被带走。

| 位置 | 写入方 | 读取方 | 清理 |
|---|---|---|---|
| `<root>/.gqt-attr-select/<id>/`（选面物化目录） | `mutation/truth_lines.py::materialize_selection`，按脚本集内容哈希命名，已存在即复用 | GUT（`-gdir`）、`killbail.py`（枚举脚本）、`shadowpool._sync_generated_dirs`（同步进 warm 槽） | 项目侧未见自动清理，见第 7 节 |
| `<root>/gherkin/generated/.gqt-run-<uuid>/`（私有套件目录） | `gherkin/suite.py`，带 `.gqt-owner` 标记 | 同次运行的 GUT | run 结束清理零残留 |

## 6. 写入纪律

- **真实源码树不落改动。** 变异只在影子槽内写目标（`mutation/shadow.py::inject_mutant`，临时文件加 `os.replace`）；测量在树插桩前先备份，`finally` 原子恢复（`measurement/backup.py`）。
- **一个制品一个写入方。** 地图只由 `attrmap/map_contract.py::refresh` 续新；续跑 manifest 只由收尾方写；成本先验只有 `cost_priors.record` 一个写者；耗时估算的校准样本只有 `eta.record_file_leg` 一个写入口，多个进程并发调用时由锁文件串行化。
- **项目等价账本只读。** `<root>/.gqt-equivalents.json` 由调用方手工登记，gqt 只在规划期读取（`equivalent.load_project_ledger`），不写、不改名；字段与生效规则见 [mutation-equivalence.md](../contracts/mutation-equivalence.md)。
- **原子写。** 地图、续跑条目、耗时历史、进度分片与 ETA 校准样本都是先写临时文件再 `os.replace`，读者不会读到半截文件。
- **`.qa-cache/.gitignore` 有两种语义。** 建槽前置（`gutexec/workspace.py::ensure_qa_cache_ignored`）在文件不存在或内容不是 `*` 时覆写，写失败即失败；地图写入路径（`attrmap/map_source._ensure_map_dir_self_ignored`）只在文件不存在时写，写失败不报。两者是有意不同的。
- **跨进程互斥靠 flock。** 地图锁、`probe-rw.lock`、池账本锁、每槽锁、并发闸槽位；持锁进程死亡时由操作系统释放。ETA 校准样本的锁是另一类：内容为持有者 pid 的锁文件，经硬链接原子入位，持有者进程死亡后由下一个写者回收（结构见 [mutation-eta.md](mutation-eta.md)）。

## 7. 已知限制

- 槽是项目的硬链接克隆（`gutexec/workspace.py::_populate`）：槽内新建与删除不穿透，原地改写真实仓已有的文件会穿透到真实仓。
- 常驻会话启动时创建的 `gqt-user-*` 目录，在 `WorkerSession.close()` 里没有显式删除；`worker_channel.py` 与 `killbail.py` 里也没有删除语句。这是读码结论，未实跑验证。
- `.gqt-attr-select/` 与 `gqt-coverage/`、续跑条目都没有过期清理，只靠失效后不再命中。
- `gqt-gherkin-worker-<uuid>/` 不带 pid 标记，不在启动清扫范围之内。
