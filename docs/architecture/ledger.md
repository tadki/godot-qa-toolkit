# 账本（架构现状）

> **源码边界**：`src/godot_qa_toolkit/attrmap/` 的 `ledger_*.py` 与门面 `map_status.py`、`map_read.py`、`map_contract.py`；`src/godot_qa_toolkit/measurement/env_subkey.py`、`toolchain_face.py`、`run_switches.py`、`gutexec/test_mark.py`
> **关联契约**：[ledger-interface.md](../contracts/ledger-interface.md)（判据、入口、outcome 与失败出口）、[measure-map.md](../contracts/measure-map.md)（`map-update` 与账本 schema）、[gut-and-doctor.md](../contracts/gut-and-doctor.md)（当前测试标记）
> **关联决策**：[ADR-0029](../adr/0029-ledger-key-immutable-objects-and-transition-gates.md)（不可变对象与 key）、[ADR-0031](../adr/0031-ledger-single-source-read-gate-and-no-full-fallback.md)（判据单源、三层子键与取消全量回退）
> **核对基准**：2026-12-28，源码 `34a7d514`。本文只写此刻为真的结构，取舍与沿革见关联决策。

## 1. 职责边界

- **负责**：逐记录判新鲜（`records_state`，R 记录失配 + M 缺记录 + T 目标差集）；由过期记录推导补跑计划；账本路径的单轮续新编排（差集、执行器选择、写回、复检、导出）；账本到兼容图的投影与「全 fresh 才导出」；三层环境子键求值；非插桩运行的「当前测试」标记。
- **不负责**：测量执行（增量腿与完整测量通道在 `measurement`，账本链路经 `verdict_source` 与 `map_generate` 调用）；无账本旧路径的整图六面判据（`map_status` 的无 heads 分支与 `map_fresh`）；续新决策表本身（`map_plan.decide`，账本链路只装配输入）；按变更类型选测与 CSV 读表（SEE-1807）；地图 CLI 适配（`cli_measure_map.py`）。

## 2. 结构与数据流

```mermaid
flowchart LR
    subgraph FACADE["公开入口（attrmap 门面）"]
        ENTRY["ledger_entry：D18 统一门面"]
        STATUS["map_status.status"]
        VIEW["map_read.view"]
        REFRESH["map_contract.refresh"]
        QUERY["ledger_query：line_to_features 等只读查询"]
        SELECT["ledger_select：选测/插桩差集单源"]
    end
    subgraph LEDGER["账本链路"]
        RENEW["ledger_renew：单轮续新"]
        GATE["ledger_gate：records_state / rerun_plan"]
        SCOPE["ledger_scope：目标差集"]
        INGEST["ledger_ingest：写回"]
        EVID["ledger_evidence：执行证据"]
        PROJ["ledger_projection：投影与导出"]
        KEY["ledger_key：key 与失配"]
        STORE["ledger_store：对象 / 指针 / 短锁"]
    end
    ENV["measurement/env_subkey：三层环境子键"]
    SWITCH["run_switches：Gherkin 臂开关"]
    LEGS["verdict_source 增量腿 / map_generate 完整测量通道"]
    OBJ[("ledger-v1/objects")]
    HEADS[("ledger-v1/heads.json")]
    MAP[("attribution-map.json：兼容投影")]

    STATUS --> GATE
    VIEW --> STATUS
    REFRESH --> RENEW
    ENTRY --> GATE
    ENTRY --> SELECT
    QUERY --> SELECT
    QUERY --> KEY
    QUERY --> STORE
    RENEW --> GATE
    RENEW --> SCOPE
    RENEW --> INGEST
    RENEW --> PROJ
    RENEW --> LEGS
    GATE --> KEY
    GATE --> SCOPE
    INGEST --> EVID
    INGEST --> KEY
    PROJ --> GATE
    SCOPE --> KEY
    KEY --> STORE
    PROJ --> STORE
    KEY -.-> ENV
    GATE -.-> SWITCH
    INGEST -.-> SWITCH
    PROJ -.-> SWITCH
    STORE --> OBJ
    STORE --> HEADS
    PROJ -->|记录全 fresh| MAP
```

读图：门面是唯一入口。只读方向上 `view` 调 `status`，`status` 调 `ledger_gate.records_state`，后者把逐记录失配（`ledger_key`）、缺记录（本模块内算）与目标差集（`ledger_scope`）合成一份清单。维护方向上 `refresh` 调 `ledger_renew` 做一轮：先处理目标差集，再按过期集合选执行器跑增量腿或完整测量通道，产物经 `ledger_ingest` 逐记录写入 `ledger_store`，复检全新鲜后由 `ledger_projection` 导出兼容图。指向模块的实线是 import（模块级或函数内延迟），指向制品的实线是写入，虚线是只读环境子键与运行时开关。兼容图文件只是快照，账本路径的判据不读它。

## 3. 依赖与红线

模块级 import 与函数内延迟 import 的实测（2026-12-27，`27b3de24`）：对 `src/godot_qa_toolkit/attrmap/ledger_*.py` 与三个门面执行 `grep -nE '^(from|import) '` 取模块级边，执行 `grep -nE '^\s+from \.'` 取函数内延迟边。

| 模块 | 允许依赖 | 严禁依赖 | 依据 |
|---|---|---|---|
| `ledger_store` | 标准库、`digest`、`map_errors`；`make_record` 在函数内延迟取 `ledger_key` 的输入摘要与 key 计算 | 其它账本模块；地图维护侧 | 上述 grep；环与守卫见下表 |
| `ledger_key` | `ledger_store`、`digest`、`map_errors`；延迟取 `toolchain_face`、`gdself` 与 `ledger_csv`（`csv_reads` 精确 CSV 超集） | `ledger_ingest`、`ledger_projection`、`ledger_gate`、`ledger_renew`、地图维护侧 | 上述 grep |
| `ledger_evidence` | 标准库；延迟取 `run_switches` | 任何账本模块与地图模块 | 上述 grep |
| `ledger_ingest` | `ledger_store`、`ledger_key` 公开名、`ledger_evidence`；延迟取 `gdself`、`map_facts` | 无（约束在对面：`ledger_key` 不得在模块级回指本模块） | 上述 grep |
| `ledger_projection` | 模块级只 `ledger_store`；延迟取 `ledger_evidence`、`ledger_gate.records_state`、`map_source`、`map_view`、`map_errors`、`map_facts`、`digest`、`toolchain_face` | `map_status`、`map_read`、`map_contract`、`ledger_renew`、`ledger_ingest` | 上述 grep |
| `ledger_scope` | `ledger_store`、`ledger_key`、`digest`、`toolchain_face` | `ledger_gate`、`ledger_projection`、`ledger_renew` 与三个门面 | 上述 grep |
| `ledger_gate` | `ledger_store`、`ledger_key`、`map_plan`、`map_facts`、`toolchain_face`、`digest`；延迟取 `ledger_scope`、`run_switches`、`map_errors`、`ledger_cycle`（`plan_brief`）、`ledger_select` | `ledger_projection` 与任何导出函数；三个门面（模块级不 import `ledger_cycle` 防回指环） | 上述 grep |
| `ledger_query` | `ledger_store`、`ledger_key`；延迟取 `map_facts`、`gdself`、`test_identity`、`ledger_gate`、`ledger_select`（`select_tests` 薄委托）、`map_errors` | `map_contract`、`map_status`、`map_read`（三门面）、`map_source`/`map_fresh`（零旧图回退） | 上述 grep；行覆盖与只读查询，选测薄委托 `ledger_select` |
| `ledger_select` | 模块级只 `ledger_csv`、`ledger_store`、`ledger_key`；函数内延迟 `gdself`、`toolchain_face`、`map_facts` | `ledger_query`、三门面、`map_fresh`、`map_decision`、`ledger_projection`、`verdict_source` | `tests/unit/test_see1807_unified_api_edges.py` AST 门 + §SPEC-001～008 测试 |
| `ledger_csv` | 模块级标准库、`gdscan`、`ledger_store`（`ledger_dir`）、`map_errors`；不 import `ledger_select` 或任何选测器 | `ledger_select`、三门面、`map_fresh`、`map_decision`、`ledger_projection` | `tests/unit/test_see1807_csv_diff_edges.py`、`test_see1794_select_csv.py` |
| `ledger_entry` | 函数内延迟只取同域 `ledger_gate`、`ledger_select`、`ledger_query`、`ledger_cycle` 公开函数 | `map_contract`、`map_status`、`map_read`、`verdict_source`、`map_fresh`、`ledger_projection`、直接文件 IO、模块级可变状态 | `tests/unit/test_see1794_unified_ledger_api.py`、`test_see1807_unified_api_edges.py` |
| `ledger_cycle` | 模块级标准库、`map_facts`、`toolchain_face`、`digest`、`map_errors` 与同域 `ledger_key`/`ledger_select`/`ledger_store`/`ledger_writeback`；函数内延迟 `ledger_gate`、`ledger_renew`（`ledger_round_fail`）、`run_switches`、`measurement.ledger_legs`（唯一 D3 新边 `|measurement`×1） | 模块级 import `ledger_gate`/`ledger_renew`（防回环）、`map_contract`/`map_status`/`map_read`/`map_source`/`map_fresh`/`map_decision`/`ledger_projection`、`run_measurement` 绑定 | `tests/unit/test_see1807_renew_cycle.py` |
| `ledger_writeback` | 模块级标准库、`gdself`、`map_facts`、`toolchain_face`、`digest`、`map_errors` 与同域 `ledger_csv`/`ledger_key`/`ledger_store` | `ledger_cycle`、`ledger_gate`、`ledger_renew`、门面与旧投影/导出函数 | `tests/unit/test_see1807_renew_writeback.py` |
| `ledger_replay` | 模块级标准库、`toolchain_face` 与同域 `ledger_store`；函数内延迟同域 `ledger_entry` | 旧图装载/导出/投影函数；跨域业务模块 import | `tests/unit/test_see1807_select_replay_core.py` |
| `ledger_perturb` | 模块级标准库、`gutexec.parse` 与同域 `ledger_replay`；函数内延迟同域 `ledger_entry` | 旧图装载/导出/投影函数；跨域业务模块 import | `tests/unit/test_see1807_perturb_script_core.py` |
| `ledger_renew` | 模块级只 `map_errors`、`map_plan`；`ledger_gate`、`ledger_scope`、`ledger_ingest`、`ledger_projection`、`ledger_evidence`、`ledger_store`、`map_source`、`map_view`、`map_read.view_from_doc`、`map_facts`、`toolchain_face`、`verdict_source`、`map_generate` 全部在函数内延迟 | `map_contract`（门面单向调用本模块）、`map_status` | 上述 grep |
| 三个门面 | `map_status` 延迟取 `ledger_store`、`ledger_gate`、`ledger_projection`；`map_read` 延迟取 `ledger_store`、`ledger_query`、`ledger_select`；`map_contract` 模块级再导出 `line_to_features`、薄委托 `select_tests`（延迟取 `ledger_select`），延迟取 `ledger_ingest`、`ledger_projection`、`ledger_store`、`ledger_renew` | 无（约束在对面：账本模块不得反向 import 门面，见下表） | 上述 grep |
| `measurement/env_subkey` | `digest`、`gutexec` 的 `engine` / `face` / `version_probe`、`measurement` 的 `classify` / `toolchain` | `attrmap`（账本域经 `toolchain_face` 取用本模块，反向即成跨域环） | `tests/unit/test_atomization_lint_see1771.py` 的 `test_d4_real_tree_file_level_acyclic`、`test_p5_real_tree_zero_cross_domain_scc` |
| `run_switches`、`gutexec/test_mark` | 只有标准库 | 任何业务包 | 上述 grep；守卫同上一行 |

| 红线 | 守卫 |
|---|---|
| `ledger_gate` 不得 import `ledger_projection`（`export_legacy_map` 已延迟取 `records_state`，反向即递归） | 未守卫：同域环，D4 只单列不判红 |
| `ledger_entry` 只做运行时薄委托与契约状态/组合薄组装，不导入旧门面或 `verdict_source`、不直接 IO、不做旧图投影 | `tests/unit/test_see1794_unified_ledger_api.py`（AST 静态门 + 定义模块公开函数补丁缝测试） |
| 账本模块不得 import `map_contract` 与 `map_status`；除 `ledger_renew` 延迟取 `map_read.view_from_doc` 外，也不得 import `map_read` | 未守卫：同上 |
| 全树模块级 import 无环 | `tests/unit/test_atomization_lint_see1771.py` 的 `test_d4_real_tree_module_level_acyclic`；`ledger_store.make_record` 与 `ledger_key` 之间的文件级延迟互引是单域分量，D4 只单列 |
| 有 heads 时读门只取 `records_state`，补跑后仍失配即具名失败、不调整图全量重建 | `tests/unit/test_see1794_env_disclosure.py` 的 `test_verification3_still_stale_named_failure_no_full`；`tests/unit/test_see1794_ledger_read_api.py` 的 `test_r3_still_stale_named_failure_no_export_no_fallback` |
| `export_legacy_map` 只在记录全 fresh 时写盘 | `tests/unit/test_see1794_ledger_projection.py` 的 `test_export_only_when_fresh_and_atomic` |
| `_heads_lock` 只对锁竞争重试，其它 IO 错误立即上抛 | `tests/unit/test_see1806_heads_lock.py` 的 `test_non_contention_io_error_raises_immediately`、`test_contention_errnos_still_poll` |
| 当前测试标记关闭时 argv、请求文件与工程树逐字节不变 | `tests/unit/test_see1806_test_marker.py` 的 `test_cold_argv_off_byte_identical`、`test_leg_request_writes_key_only_when_on` |

## 4. 判据单源

`records_state` 是账本路径唯一的新鲜度判据，R、M、T 三类的定义、返回结构与失配条目的键见 [ledger-interface.md](../contracts/ledger-interface.md) 第 2 节。要点只有三条结构事实：

- **一次装载多处复用**：`ledger_gate.load_inputs` 读 heads 与当前指针记录各一次，`records_state`、`rerun_plan` 与投影共用同一份，`evaluate_ledger` 把它们打包成一次调用。
- **计划不另起炉灶**：`rerun_plan` 把过期记录、缺记录项与 `tests_face` 漂移项装配成 `map_plan.PlanInputs`，决策仍由 `map_plan.decide` 给出。
- **Gherkin 臂停用是过滤不是跳过**：`records_state` 先扫完全部记录，再把 `gherkin://` 身份的失配从清单里剔掉并重算 `fresh`。
- **输入超集与 CSV 精确口径（B05a 起分路径收敛）**：新原生续新闭环与 `ledger_entry` 链路下，`collect_record_inputs` 的 GUT 超集 = 测试脚本、helper/mock BFS、`lines` 生产文件、`decl_deps` 声明、测试侧资源 + `lines` 内生产 `.gd` 一层 `preload`/`load` 非 `.gd` 内容资源 + **该测试 `csv_reads` 读表记录中的 CSV**（`csv_read_rels` 显式传入优先，缺省查 `csv_reads.json`；SEE-1823 把所有生产 CSV 塞入每条 GUT 记录的 `_csv_content_rels` 已删除），Gherkin 记录不加内容/CSV 超集。未迁旧路径（`map_status`/`ledger_gate.rerun_plan`/旧 `refresh_ledger_round`）在 B08 切源前仍按原函数体读取记录 `input_files` 判新鲜与计划，其 `content_changed` 增量分支继续对仍含内容输入的失配记录生效；`tests_face` 非 GUT 漂移、Gherkin `valid` 臂 `feature_sha256` 豁免与 `records_state` R+M+T 单源判据不变。字段与原因码见 [ledger-interface.md](../contracts/ledger-interface.md) 第 2、3、11 节，输入超集见 [measure-map.md](../contracts/measure-map.md)。

## 5. 三层环境子键

子键的层与键见 [ledger-interface.md](../contracts/ledger-interface.md) 第 7 节。结构上 `measurement/env_subkey.py` 是实现单源，账本域只经 `toolchain_face` 的薄包装取用；求值不调 `build_recipe`，没有模块级缓存。两处批内去重：读侧 `ledger_key` 在一次 `collect_ledger_record_mismatches` 里用同一份 `sha_cache` 与 `provider_cache` 贯穿全部记录，默认 provider 换成 `batch_env_subkeys` 的批内上下文；写侧 `ledger_ingest.ingest_writeback` 同批按（臂，车道）至多求值一次。此外，`map_contract._settle_ledger_for_refresh` 的写回与紧接复检、以及 `refresh_ledger_round` 整轮（起始判据、增量写回与末次 `state2` 复检）共享同一个 `_memoized_env_subkey_provider(None, root)` 实例，保证同批写后自检同口径；该 memo 随单次 settle / 单轮调用释放，跨轮重新求值（契约细节见 [ledger-interface.md](../contracts/ledger-interface.md) 第 7 节）。

## 6. 「当前测试」标记（`gutexec/test_mark.py`）

标记让不插桩的测试运行也带「当前测试」身份，供第 4 块的 CSV 读表记录使用。它不入 `attrmap` 域，只依赖标准库。

- **三键 meta**：`gqt_cov_slot`、`gqt_cov_ctx_registry`、`gqt_cov_phase`。键名与归属钩子相同，读法一致：`slot>0` 时 `registry[slot-1]` 是 `"test\t<脚本 res 路径>::<测试名>"`。`slot` 只在测试体内大于 0，`before_all` / `after_all`、测试之间、脚本之间一律为 0；`phase` 同窗（体内 1、体外 0），只作维护，不是外部契约。归属钩子（`measurement/probe_templates`）不改。
- **两种载体**：冷通道与两个 gherkin 入口写唯一钩子文件 `res://addons/gqt_test_mark_<run_id>.gd`，经 argv 键 `-gpre_run_script=<res 路径>` 交给 GUT 预运行，钩子连 GUT 9.6 的五个信号（`start_script`、`start_test`、`end_test`、`end_script`、`end_run`）；常驻通道不写文件，宿主模板（`gutexec/host_gd.py`）按请求键 `mark_current_test` 直连同一组信号。
- **四个开启点**：`gutrun` 的冷分片与常驻分片（`LegSpec.mark_current_test=True`）、`gherkin/run.py` 的 `run_suite`、`gherkin/suite.py` 的 `run_suite_dir`（`test_mark.stage(project_root)` 挂载，单参，每次运行内部生成唯一 id）。`RunRequest` 与 `LegSpec` 的 `mark_current_test` 缺省 `False`；mutation、`gherkin mutate`、validator 预检、measurement 对照腿不开。
- **清理**：`stage` 的 `finally` 只删本运行的钩子文件与同名 `.uid` 边车。

## 7. 关键状态与副作用

| 读写目标 | 操作 | 说明 |
|---|---|---|
| `.qa-cache/ledger-v1/`（`objects/`、`heads.json`、`decl_deps.json`） | 写 | 读写矩阵与清理规则见 [artifacts-and-cache.md](artifacts-and-cache.md) 第 3 节 |
| `.qa-cache/attribution-map.json` | 写 | 只在记录全 fresh 时导出；账本单轮失败时还原成续新前字节 |
| `.qa-cache/.ledger-round.*/product.json` | 写 | 单轮续新的私有产物，`finally` 删除 |
| `res://addons/gqt_test_mark_<run_id>.gd` | 写 | 冷通道与 gherkin 入口的标记钩子，运行结束删除 |
| `GQT_MEASUREMENT_GHERKIN_DISABLED` | 读 | Gherkin 臂运行时开关，读方为 `ledger_gate`、`ledger_evidence` 与测量编排 |
| `GQT_MEASUREMENT_ACCEPTANCE_DISABLED` | 读 | 退役名，在场即具名失败 |
| `GQT_ATTRIBUTION_MAP_MODE` | 读 | `off` 时无账本路径的首次写回不建账本；已有 heads 时读门与续新仍走账本路径（开关的其余语义见 [measure-map.md](../contracts/measure-map.md)） |

账本模块没有模块级可变状态：摘要缓存、子键求值上下文都是单次调用内的局部变量。

## 8. 已知限制

- **读路径开销**：账本 fresh 时 KOL（618 个生产 `.gd`，账本 4736 个身份）单次 `status` 中位 12.703 秒、`view` 中位 12.861 秒，其中 `discover_scope` 每次读调用一次约 1.6～1.8 秒，其余是逐记录重算（SEE-1818 QA 第 9 轮实测，评论 `01a2b32b-049a-7007-8971-9ace677baae4`）；是否另立优化项待 Owner 裁决。
- **`status` 的展示兜底**：不新鲜而计划未给动作时 `would_refresh` 写成 `"increment"`，与内部计划可能不一致；执行侧 `refresh` 重算计划并具名失败，不依赖该值（SEE-1818 代码审查 LOW-1，评论 `01a2b1ab-a036-7dfa-80c2-9f70a81a9ff7`）。
- **差集半程失败的簿记时点**：移出清理先于目标测量落地，测量或臂有效性闸失败时移除已生效而 `added` 与 `scope_rules` 簿记未写；移除幂等，下一轮自恢复（同上 LOW-2）。
- **Gherkin 臂停用时其记录仍逐条求值环境子键**：`records_state` 先调 `collect_ledger_record_mismatches` → `record_mismatches` → `_current_env` 按（臂，车道）求值 `env_subkey`，停用豁免过滤 `_filter_inactive_gherkin` 在这之后才执行。触发边界：账本含 Gherkin 记录、`addons/gqt_gherkin` 在场且运行时 `GQT_MEASUREMENT_GHERKIN_DISABLED=1` 时，正常冻结，`records_state` 返回 `fresh=True`、`stale_records` 为空，不报错；同样账本含 Gherkin 记录但 `addons/gqt_gherkin` 目录缺失时，无论停用开关打开还是关闭都抛 `ValueError: addons/gqt_gherkin not found in project root — strict single root required for the adapter-source fingerprint`，不是具名的 `MapContractError`（目录在但无 `.gd` 适配器源码或缺 `harness.gd` 亦抛 `ValueError`，后两种为读码）。已实测（Leader 2026-12-27，`/tmp` 无 `.git` 副本对含 1 条 Gherkin 记录的账本实跑 `records_state`，出处：本 issue 评论 `01a2b37b-05d5-73cb-a410-9607fb935834`）。
- **代码注释与实现不符**：`attrmap/map_contract.py` 的 `_refresh_locked` 内注释仍写「补不齐一次全量兜底」，同文件 `_settle_ledger_for_refresh` 的说明是「不再有全量兜底」；`ledger_store.LEDGER_FALLBACK_REASON` 在 `src/` 内已无读取方。两处订正归编码轮。
