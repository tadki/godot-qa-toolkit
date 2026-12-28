# 账本统一接口契约

> **CLI 入口**：`gqt measure map-update`（维护动作 `refresh` 的唯一 CLI 出口）；其余条目是 Python 公开入口，模块在 `src/godot_qa_toolkit/attrmap/` 包内。
>
> **源码入口**：`attrmap/ledger_gate.py`、`attrmap/ledger_renew.py`、`attrmap/ledger_scope.py`、`attrmap/ledger_projection.py`、`attrmap/ledger_store.py`、`attrmap/ledger_key.py`、`attrmap/ledger_ingest.py`、`attrmap/map_status.py`、`attrmap/map_read.py`、`attrmap/map_contract.py`、`measurement/env_subkey.py`、`run_switches.py`
>
> 公共信封、退出码总表与公共旗标见 [envelope.md](envelope.md)；`map-update` 的 CLI 输出键与账本 schema 见 [measure-map.md](measure-map.md)；模块边界与依赖方向见 [ledger.md](../architecture/ledger.md)。全部分册的导航见入口 [contract.md](../contract.md)。
>
> 实现与本文冲突时以代码为准并回改本文。

## 1. 适用范围与接入规则

- **账本路径的判定**：`ledger_store.read_heads(project_root)` 返回非 `None`（`.qa-cache/ledger-v1/heads.json` 在场且 schema 为 `gqt-ledger-heads/1`）即账本路径：账本是归属事实源，`.qa-cache/attribution-map.json` 只是它的投影导出；返回 `None` 走无账本旧路径（整图六面判据，见 [measure-map.md](measure-map.md) 第 1 节）。同一次调用只使用一套判据，不叠加。
- **接入方规则**（Owner 裁决 2026-12-25，[ADR-0031](../adr/0031-ledger-single-source-read-gate-and-no-full-fallback.md)）：统一调本文的公开入口；不直读 `.qa-cache/ledger-v1/` 内部文件，不自行重算记录 key 判新鲜。现有消费方的接入现状见 [ledger-consumers.md](../architecture/ledger-consumers.md)。
- **版本化标识**：记录 `gqt-ledger-record/1`、指针表 `gqt-ledger-heads/1`、key `gqt-ledger-key/1`、声明 `gqt-ledger-decl-deps/1`；投影出的兼容图 schema 为 `test-attribution/7`。记录字段与 key 组成见 [measure-map.md](measure-map.md) 第 3 节。

## 2. 新鲜度判据：`ledger_gate.records_state`

`records_state(project_root, *, provider=None, sha_cache=None, heads=None, records=None) -> dict`。只读、零写盘、零引擎。`heads` 与 `records` 可传入同一次装载的结果（`load_inputs(project_root) -> (heads, records)`），不重复读对象。

- **判据单源**：`fresh` 由 `records_state` 单源给出（[ADR-0031](../adr/0031-ledger-single-source-read-gate-and-no-full-fallback.md) 决策 1），`fresh` 为 `True` 当且仅当 `mismatches` 为空。`mismatches` 汇集 R（记录失配）、M（缺记录）、T（目标差集）与 `tests_face` 绑定漂移四部分：
  - R（记录失配）：指针表在册记录逐条比对输入文件摘要、声明摘要、环境子键与重算 key。
  - M（缺记录）：GUT 当前执行面内无记录、且脚本摘要不等于 `meta.tests_face` 记录值的测试脚本（`meta.tests_face` 同 sha 的脚本不重跑）；Gherkin 臂启用时盘上未排除、无记录且不命中已知指纹豁免的 feature。已知指纹豁免（`_known_feature_shas`）：仅当 `meta.arms_state.gherkin.state == "valid"` 时取 `meta.feature_sha256` 映射，盘上 feature 的 sha 与映射中同 key 值相等即视为已知 feature 豁免 M（零探针事实的 filler/通过型 feature 可不入身份表）；臂非 `valid` 时不豁免。
  - T（目标差集）：建图范围变化只做差集——`added`（在当前生产宇宙、未登记）、`removed`（已登记、移出宇宙且文件仍在盘上；文件已删走 R）、`recheck`（已登记、仍在宇宙、内容与登记摘要不同、且没有记录因它失配）。
  - `tests_face` 绑定漂移（过渡窄口径，Owner 2026-12-27 方案 A 裁决，评论 `01a2b773-dbd1-7027-80fe-dae95b08c2d2`）：`meta.tests_face` 为非空字典时，对 `tests/` 树下不属于 GUT 当前执行面（`toolchain_face.gut_test_scripts`）的脚本（`meta.tests_face` 在册键与盘上 `tests/**/*.gd` 的并集）比对摘要——不在盘上为 `test_removed`，sha 不等（含新出现的非执行面 `.gd`）为 `test_face_changed`。GUT 执行面内脚本一律跳过（仍由 R / M 负责，不重复出项）。这类条目只进 `mismatches` 并影响 `fresh`，不进 `stale_records` 与 `missing`，`rerun_plan` 也不给它们排测试重跑（不伪造引擎运行）。

| 键 | 类型 | 定义 |
|---|---|---|
| `fresh` | bool | `mismatches` 为空 |
| `mismatches` | list[dict] | R + M + T 与 `tests_face` 绑定漂移的完整清单，不截断；条目键见下表 |
| `stale_records` | list[dict] | `{identity, lane, key, reasons}`；R 项 `key` 为指针 key、`reasons` 为去重排序的原因；M 项 `key` 为 `None`、`reasons=["missing_record"]`；对象缺席 `reasons=["object_missing"]` |
| `missing` | list[dict] | M 明细：`{kind: "missing_record", arm, lane: "test", identity, file, reason: "missing_record"}`，GUT 另带 `script`（`res://` 路径），Gherkin 另带 `feature_key` |
| `targets` | dict | `{added: [rel], removed: [rel], recheck: [rel]}`，仓相对路径，已排序 |

| `kind` | `reason` | `file` | 附加键 |
|---|---|---|---|
| `input` | `changed` / `removed` | 仓相对路径 | 无 |
| `decl_deps` | `declared_changed` | `None` | 无 |
| `env_subkey` | `env_changed` | `None` | `field`、`expected`、`actual`：记录与现值顶层键集相同时逐变化叶子一条，`field` 为点路径；键集不同时按顶层键各一条，`expected` / `actual` 为该顶层子字典的规范化摘要 |
| `key_mismatch` | `key_mismatch` | `None` | 无 |
| `object_missing` | `object_missing` | `None` | 指针指向的对象缺席或不可解析 |
| `missing_record` | `missing_record` | 脚本或 feature 相对路径 | 无 |
| `tests_face` | `test_face_changed` / `test_removed` | 非 GUT 执行面脚本相对路径 | `identity` 为 `test_face:<rel>`；只在 `mismatches` 出现 |
| `target_diff` | `target_added` / `target_removed` / `target_recheck` | 仓相对路径 | `identity` 为 `target:<rel>`，`detail` 同 `added` / `removed` / `recheck` |

- **无账本 heads**：返回 `{"fresh": True, "mismatches": [], "stale_records": [], "missing": [], "targets": {"added": [], "removed": [], "recheck": []}}`，不抛错；无账本路径的新鲜度不归本函数判。
- **Gherkin 臂停用**（第 9 节）：`gherkin://` 身份的失配、过期与缺记录项从三个清单剔除并重算 `fresh`；停用臂的记录仍被扫描求值。
- **退役变量 fail-loud**：环境里存在 `GQT_MEASUREMENT_ACCEPTANCE_DISABLED` 时抛 `MapContractError`，文案见第 9 节。

## 3. 补跑计划：`ledger_gate.rerun_plan` 与 `evaluate_ledger`

- `rerun_plan(project_root, *, state=None, provider=None, sha_cache=None, heads=None, records=None) -> map_plan.RefreshPlan`：由过期记录、缺记录项与 `tests_face` 漂移项装配 `PlanInputs`，交现有 `map_plan.decide`。盘上已不存在的测试脚本与 feature 进 `gut_dropped` / `feature_dropped`（只剔不重跑）。过渡窄口径装配补充（同上述 Owner 2026-12-27 方案 A 裁决，CSV 读表记录与精确按类型选测终态归第 4 块 `SEE-1807`，当前冻结未实施）：`tests_face` 漂移按 `reason` 写入 `classes` 的 `test_face_changed` 或 `test_removed` 车道，不进 `gut_rerun`；仅 `tests_face` 漂移时 `gut_rerun` 为空，但因 `factors` 非空 `would_refresh` 仍取 `"increment"`，由增量腿做零测试重跑的 `meta.tests_face` 绑定与分类台账刷新。仅因生产非 `.gd` 内容文件输入失配的 GUT 记录（失配项去掉连带 `key_mismatch` 后全为生产内容 `input`，`_content_only`）把内容路径写入 `classes["content_changed"]`、所属脚本 basename（脚本在盘上时）纳入 `gut_rerun` 走既有增量腿真实重跑：`gut_sources` 在 `lines` 内查到消费该内容的生产 `.gd` 时带 `content_prod:<gd>`，否则带 `ledger_record_expired`；未执行或无执行证据的记录绝不原地改写 `input_files` 或 `key` 洗成 fresh。以上仍走记录 key 与 `records_state` 的 R 单源判过期，不叠加整图六面判过期、不恢复全量回退（ADR-0031 决策 1、2 不变）。`factors` 文案为 `ledger_record:<identity>:<reason>:<tail>`（`tail` 依次取 `file`、`field`、`kind`；`tests_face` 项的 `<identity>` 为 `test_face:<rel>`、`<tail>` 为 `file` 即 `<rel>`）。无账本 heads 时返回空计划（`would_refresh` 为 `None`）。
- `RefreshPlan.would_refresh` 取值：`None`（无需续新）/ `create` / `error`（归不了类）/ `full` / `increment`；`reason` 为计划级原因。
- `evaluate_ledger(project_root, *, provider=None, sha_cache=None) -> (state, plan)`：一次装载同时给出 `records_state` 与 `rerun_plan`，两者共用 heads 与记录列表。

## 4. 只读入口：`map_status.status` 与 `map_read.view`

- `status(project_root, files=None) -> dict`（`map_contract.status` 再导出）。账本路径返回 `{present, fresh, factors, would_refresh, scope, reason, last_cost, mismatches, stale_records}`：`fresh` 与 `mismatches`、`stale_records` 取自 `records_state`；`factors` 为逐条失配文案（第 3 节格式）；`scope` 为因素 `:` 前缀去重排序；`fresh=True` 时另带 `view`（账本投影视图）。展示兜底：`fresh=False` 而计划未给动作时 `would_refresh="increment"`、`reason="ledger_records_stale"`（执行侧 `refresh` 重算计划并按第 5 节失败，不依赖这两个展示值）。导出图不可读且投影为 `None` 时返回 `present=False`、`fresh=False`、`would_refresh="create"`、`factors=["no attribution map and no ledger projection"]`、`mismatches=[]`、`stale_records=[]`。
- `view(project_root) -> MapView`（`map_contract.view` 再导出）：`fresh=True` 返回与 `status` 同一个投影视图；否则抛 `MapContractError("attribution map is not fresh: " + "; ".join(factors))`，异常属性 `.mismatches`、`.stale_records` 同 `status`。
- `line_to_features(project_root, rel, line)` 与 `select_tests(project_root, changed_files=None, *, include_declared=True, include_static=True, env_subkey_provider=None)` 是 `ledger_query` 同名函数的薄委托，键表见 [measure-map.md](measure-map.md) 第 4 节。

## 5. 维护入口：`map_contract.refresh` 与账本单轮

`refresh(project_root, files=None, timeout_s=600, renew_budget_s=None, *, shard_width=None, gherkin_shards=None) -> dict`。账本路径的执行顺序：锁外 `status` 已新鲜 → 零引擎返回；否则进 `<map>.lock` 复检后调 `ledger_renew.refresh_ledger_round`（T 差集 → 执行器选择 → 增量腿或完整测量通道 → 逐记录写回 → 复检 `records_state`，全新鲜才导出）。

| outcome 键 | 类型 | 定义 |
|---|---|---|
| `fresh` | bool | 成功恒为 `True` |
| `already_fresh` | bool | 进锁前已新鲜为 `True`（此时除 `fresh` / `already_fresh` 外只带 `parallelism` 与 `view`，不带 `executor`） |
| `view` | MapView | 账本投影（`align=False`）构造的只读视图 |
| `executor` | dict | `{channel, full_arms, threshold}`，见下 |
| `scope_diff` | dict | 仅建图范围差集非空时在场：`{removed: [rel], added: [rel], recheck: [rel]}`，跑了目标测量时另带 `merged_records`（并入行事实的记录数） |
| `parallelism` | dict | `shard_width` / `shard_width_source` / `gherkin_shards` / `gherkin_shards_source` |
| `renewal` | dict | 有续新总时限时在场：`budget_s` / `source` / `effective_timeout_s` |
| `perf` | dict | 性能预算披露，规则见 [envelope.md](envelope.md) |

- **`executor.channel` 取值**：`"scope_diff"`（纯差集轮，未跑增量腿或完整通道）、`"full_measurement"`（至少一臂走完整测量通道）、`"incremental"`（其余）。`full_arms` 为空字典或 `{<arm>: {arm, registered, expired, threshold}}`；`threshold` 恒为 `30`（`ledger_renew.FULL_ARM_ALL_EXPIRED_THRESHOLD`）。纯 `tests_face` 绑定刷新等零 `gut_rerun` 轮同样报 `"incremental"`（此时 `full_arms={}`，可无测试脚本被执行）。
- **执行器选择**：某启用臂在册身份数不少于 `30` 且全部过期（R 或 M 命中）时，该臂改走现行完整测量通道（产物写私有路径、只入账本逐记录写回）；开跑前判定并经 `full_arms` 披露，不改新鲜度语义。仅因生产内容文件输入失效的过期身份（`ledger_gate.content_only_expired`）在统计全过期时剔除——纯内容输入过期不触发整臂完整测量通道，走既有增量腿。
- **`gqt measure map-update`**：`summary.mode` 取刷新前 `status.would_refresh`（空则 `"fresh"`），`summary.reason` 取刷新前 `status.reason`；`executor` 与 `scope_diff` 不投影进 `summary`，读 Python 返回值。成功 exit `0`。
- **具名失败**（均为 `MapContractError` 子类实例，`.mismatches` / `.stale_records` 随异常下发；兼容图保持续新前的字节，续新前无文件则不留文件；已写入的账本记录与指针不回滚，下轮按 `records_state` 继续）：计划归不了类 `refresh refused (ledger rerun plan): <reason>`；补跑后仍有失配 `refresh still stale after ledger renewal (ledger_records_stale): <失配文案…>`；完整通道产物臂无效 `ledger full channel product arm not valid: arm=<arm> state=<state> invalid_reason=<原因>; <失配文案…>`；差集产物臂无效 `ledger scope product arm not valid: <arm>=<state>; …`（两条里的 `state`、`invalid_reason` 取 `repr` 形态，如 `state='invalid'`）；配方不可用 `ledger full measurement channel recipe unavailable: <原因>` / `ledger scope measure recipe unavailable: <原因>`；缺基线 `ledger refresh round requires a baseline project/map`；管线异常 `renewal pipeline failed (<异常类型>): <消息>`；预算耗尽 `renewal budget exceeded after stage '<阶段>': budget=<秒>s (source: <来源>) — refusing to continue; old map bytes unchanged`。
- **CLI 落点**：上述失败经 `map-update` 输出 `ok=false`、exit `1`，`summary={"mode": <刷新前 mode>, "error": <异常文本>}`（有诊断时加 `gut_diagnostics`），`failures=[{"reason": <异常文本>}]`。旗标非法为 exit `2`（stdout 无 JSON）。
- **取消全量兜底**：账本路径补不齐即具名失败，不再调用整图全量重建救场；无账本路径装填后的首次写回复检仍不新鲜，同样具名失败。`heads.meta.ledger_fallback` 披露键与原因码 `ledger_records_unfilled_full_fallback` 不再产生，首次写回复检通过时以 `meta={"ledger_fallback": None}` 删除遗留的旧键。
- **裁定 G**：Gherkin 补跑腿失败时，本轮有效的 GUT 记录照常写回，Gherkin 臂指针与臂状态不动，`refresh` 具名失败。
- **写入边界**：`.qa-cache/ledger-v1/objects/<key>.json` 与 `heads.json`（含 `heads.json.lock`）；私有产物目录 `.qa-cache/.ledger-round.*/product.json`（`finally` 删除）；`.qa-cache/attribution-map.json` 及其 `.lock`；增量腿与完整通道自身的写入见 [measure-run.md](measure-run.md)。

## 6. 投影导出：`ledger_projection.project_legacy_doc` 与 `export_legacy_map`

- `project_legacy_doc(project_root, *, align=True, heads=None, records=None) -> dict | None`：当前指针记录（仅 `source="probe"`、所在臂状态缺席或为 `valid`）投影成兼容图；`align=True` 把自检字段写成当前现值且不改记录；无 heads 或无可投影臂返回 `None`。只读零写盘。
- `export_legacy_map(project_root) -> str | None`：先以 `records_state` 自守，任一失配返回 `None` 且不写盘；再投影、过视图契约检查 `check_view_contract`（`MapView` 构造期同一组断言），不通过返回 `None`；已有导出与候选逐 JSON 相等时返回路径且不写盘；否则同目录临时文件加 `fsync` 与 `os.replace` 原子导出，返回导出路径。
- `attribution-map.json` 不参与账本路径的新鲜度判定（读门只看 `records_state`）；`status` 读它只取 `last_cost`，读不到改用投影。

## 7. 环境子键（三层）与批内求值

`env_subkeys(project_root, arm, lane) -> {"common": {...}, <arm>: {...}}`（`toolchain_face.env_subkeys` 是公开薄包装，实现单源在 `measurement/env_subkey.py`）。`arm` 只取 `gut_full` 或 `gherkin`，其它值抛 `ValueError`。

| 层 | 键 | 内容 |
|---|---|---|
| `common`（进所有记录） | `godot` | `{path, version, sha256}` |
| | `gqt_version` | 包版本，取不到为 `"unknown"` |
| | `instrumentation_sha256` | `measurement` / `coverage` / `registry` 三个包的内容摘要 |
| | `autoloads` | `project.godot` 的 Autoload 名到路径映射（路径保留 `*` 启用标记） |
| `gut_full`（只进 GUT 记录） | `gutconfig` | `{dirs, include_subdirs, prefix, excluded}`，`dirs` 已扣除范围排除目录 |
| | `gut_plugin` | `{version, sha256}`，摘要不含 `.uid` / `.import` |
| `gherkin`（只进 Gherkin 记录） | `adapter_sha256` / `wiring_sha256` | `addons/gqt_gherkin` 下 `.gd` 适配源摘要 / `harness.gd` 摘要 |
| | `ops_version` / `excluded_feature_keys` | Gherkin 操作版本 / 范围排除的 feature 键 |

- **不进子键**：范围排除项的 `reason`、原始 gutconfig 字典、显示计数、输出路径、`project.godot` 里不影响运行的字段（窗口尺寸、注释等）——这些变化零过期。
- **求值失败**：Gherkin 臂层在 `addons/gqt_gherkin` 缺失、其下无 `.gd` 适配源或缺 `harness.gd` 时抛 `ValueError`。
- **批内求值（R-2）**：`batch_env_subkeys(project_root)` 返回与 `env_subkeys` 同签名的 provider，同批各（臂，车道）共享同一份文件摘要缓存，公共层只求值一次。读侧 `records_state` 的一次调用内每个（臂，车道）至多求值一次、同一文件至多哈希一次；写侧 `ledger_ingest.ingest_writeback` 同批同样至多求值一次。自定义或被打桩的 provider 仍按（臂，车道）逐槽位调用。无模块级缓存。另外，`map_contract._settle_ledger_for_refresh`（无账本首次写回结算）与 `ledger_renew.refresh_ledger_round`（账本单轮，覆盖轮起始 `evaluate_ledger`、`_renew_stale` 写回与末次 `state2` 复检）在整个「写回 + 紧接复检」范围共用同一个 `_memoized_env_subkey_provider(None, root)` 实例（默认 provider 底层走 `batch_env_subkey`）：各（臂，车道）在该共享实例的整个生命周期内只求值一次，避免 `godot --version` 探针瞬态失败（`version_probe` 对异常 / `rc≠0` / 空 stdout 不缓存，`env_subkey` 得 `"unknown"`）后紧接复检成功拿到真实版本而误判写后自检 `env_changed`（ADR-0031 决策 4「写回同批同口径」）。该 memo 是随本次 settle / 单轮调用释放的局部闭包，无新增模块级缓存、不跨轮锁死：下一轮重新求值，若上轮确把 `"unknown"` 写进记录，健康环境下下一轮仍按 `env_changed`（`field="common.godot.version"`）判过期并续新愈合。

## 8. 指针短锁：`ledger_store._heads_lock`

`merge_heads(project_root, updates, *, timeout_s=30.0) -> dict` 在 `heads.json.lock` 上以非阻塞 `flock` 轮询（间隔 `0.01s`）取锁，锁内重读、合并、原子写回。

- **锁竞争**（`EACCES` / `EAGAIN` / `EWOULDBLOCK`）：轮询到 `timeout_s` 仍拿不到锁，抛 `MapLockWaitTimeoutError`（`MapContractError` 子类，`cap_s` 与 `source="parameter timeout_s=<秒>"` 随异常），消息为 `ledger heads lock wait exceeded <秒>s on <锁路径> — another writer holds the lock (named failure, never proceeding without the lock)`。
- **非锁竞争的 IO 错误**：立即原样上抛，不重试、不等到超时、不改抛锁超时。
- 经 CLI 出口（`map-update`）时锁超时按第 5 节「CLI 落点」输出 exit `1`。

## 9. Gherkin 臂停用与 invalid 冻结

- **唯一开关** `GQT_MEASUREMENT_GHERKIN_DISABLED`（判定单源 `run_switches.gherkin_arm_disabled_fact`）：未设置，或取值去空白后为 `""` / `"0"` / `"false"` 时启用；其它取值一律停用（如 `"1"`、`"true"`、`"no"`；区分大小写，`"False"` 也停用）。只看运行时环境，不回查上次写回的臂状态。
- **退役变量** `GQT_MEASUREMENT_ACCEPTANCE_DISABLED`：只要存在于环境（含空串）即 fail-loud，不按新名判定。测量编排入口 `measurement.orchestrator.gherkin_arm_disabled` 抛 `MeasurementError`；账本读门（`records_state`，因而 `status` / `view`）抛 `MapContractError`。两者文案相同：`GQT_MEASUREMENT_ACCEPTANCE_DISABLED is retired — use GQT_MEASUREMENT_GHERKIN_DISABLED=1 to pause the gherkin arm (fail-loud: the retired name is never ignored silently)`。
- **停用时的语义**：读门豁免该臂记录的失配、缺记录与重跑计划；写回跳过该臂，旧指针与 `meta.arms_state.gherkin` 保持原值；投影把该臂输出为 `disabled` 形态（`arms_state.gherkin.state="disabled"`、`arms.gherkin={}`，无边、判定不出场）；执行器选择不计入该臂。建图范围移出的摘除是臂无关簿记，停用臂的记录同样摘除并重算 key。
- **补跑腿 invalid 时**：`ingest_writeback` 跳过该臂的写回，旧指针与臂状态不动（不整臂剔除）；读门不因存盘的 `invalid` 豁免该臂记录，失配如实报出。

## 10. 非插桩运行的「当前测试」标记

标记协议的机器契约（argv 键、三键 meta、挂载点与写入边界）归 [gut-and-doctor.md](gut-and-doctor.md)「当前测试标记」一节；本节只声明它与账本的关系：标记供第 4 块的 CSV 读表记录取「当前测试」身份，不改变记录 key、不进环境子键。
