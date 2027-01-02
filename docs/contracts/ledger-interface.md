# 账本统一接口契约

> **CLI 入口**：`gqt measure map-update`（维护动作 `refresh` 的唯一 CLI 出口）；其余条目是 Python 公开入口，模块在 `src/godot_qa_toolkit/attrmap/` 包内。
>
> **源码入口**：`attrmap/ledger_entry.py`、`attrmap/ledger_query.py`、`attrmap/ledger_gate.py`、`attrmap/ledger_renew.py`、`attrmap/ledger_scope.py`、`attrmap/ledger_projection.py`、`attrmap/ledger_store.py`、`attrmap/ledger_key.py`、`attrmap/ledger_ingest.py`、`attrmap/map_status.py`、`attrmap/map_read.py`、`attrmap/map_contract.py`、`measurement/env_subkey.py`、`run_switches.py`
>
> 公共信封、退出码总表与公共旗标见 [envelope.md](envelope.md)；`map-update` 的 CLI 输出键与账本 schema 见 [measure-map.md](measure-map.md)；模块边界与依赖方向见 [ledger.md](../architecture/ledger.md)。全部分册的导航见入口 [contract.md](../contract.md)。
>
> 实现与本文冲突时以代码为准并回改本文。

## 1. 适用范围与接入规则

- **账本路径的判定**：`ledger_store.read_heads(project_root)` 返回非 `None`（`.qa-cache/ledger-v1/heads.json` 在场且 schema 为 `gqt-ledger-heads/1`）即账本路径：账本是归属事实源，`.qa-cache/attribution-map.json` 只是它的投影导出；返回 `None` 走无账本旧路径（整图六面判据，见 [measure-map.md](measure-map.md) 第 1 节）。同一次调用只使用一套判据，不叠加。
- **接入方规则**（Owner 裁决 2026-12-25，[ADR-0031](../adr/0031-ledger-single-source-read-gate-and-no-full-fallback.md)）：统一调本文的公开入口；不直读 `.qa-cache/ledger-v1/` 内部文件，不自行重算记录 key 判新鲜。现有消费方的接入现状见 [ledger-consumers.md](../architecture/ledger-consumers.md)。D18 统一公开门面为 `attrmap/ledger_entry.py`（签名、schema 与切源批次见第 11 节）。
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

- `rerun_plan(project_root, *, state=None, provider=None, sha_cache=None, heads=None, records=None) -> map_plan.RefreshPlan`：由过期记录、缺记录项与 `tests_face` 漂移项装配 `PlanInputs`，交现有 `map_plan.decide`。盘上已不存在的测试脚本与 feature 进 `gut_dropped` / `feature_dropped`（只剔不重跑）。过渡窄口径装配补充（`select_tests` 与原生续新已实施 D17/类型选测，旧 `rerun_plan` 仅留未迁 `map_status` 至 B08）：`tests_face` 漂移按 `reason` 写入 `classes` 的 `test_face_changed` 或 `test_removed` 车道，不进 `gut_rerun`；仅 `tests_face` 漂移时 `gut_rerun` 为空，但因 `factors` 非空 `would_refresh` 仍取 `"increment"`，由增量腿做零测试重跑的 `meta.tests_face` 绑定与分类台账刷新。仅因生产非 `.gd` 内容文件输入失配的 GUT 记录（失配项去掉连带 `key_mismatch` 后全为生产内容 `input`，`_content_only`）把内容路径写入 `classes["content_changed"]`、所属脚本 basename（脚本在盘上时）纳入 `gut_rerun` 走既有增量腿真实重跑：`gut_sources` 在 `lines` 内查到消费该内容的生产 `.gd` 时带 `content_prod:<gd>`，否则带 `ledger_record_expired`；未执行或无执行证据的记录绝不原地改写 `input_files` 或 `key` 洗成 fresh。以上仍走记录 key 与 `records_state` 的 R 单源判过期，不叠加整图六面判过期、不恢复全量回退（ADR-0031 决策 1、2 不变）。`factors` 文案为 `ledger_record:<identity>:<reason>:<tail>`（`tail` 依次取 `file`、`field`、`kind`；`tests_face` 项的 `<identity>` 为 `test_face:<rel>`、`<tail>` 为 `file` 即 `<rel>`）。无账本 heads 时返回空计划（`would_refresh` 为 `None`）。
- `RefreshPlan.would_refresh` 取值：`None`（无需续新）/ `create` / `error`（归不了类）/ `full` / `increment`；`reason` 为计划级原因。
- `evaluate_ledger(project_root, *, provider=None, sha_cache=None) -> (state, plan)`：一次装载同时给出 `records_state` 与 `rerun_plan`，两者共用 heads 与记录列表。

## 4. 只读入口：`map_status.status` 与 `map_read.view`

- `status(project_root, files=None) -> dict`（`map_contract.status` 再导出）。账本路径返回 `{present, fresh, factors, would_refresh, scope, reason, last_cost, mismatches, stale_records}`：`fresh` 与 `mismatches`、`stale_records` 取自 `records_state`；`factors` 为逐条失配文案（第 3 节格式）；`scope` 为因素 `:` 前缀去重排序；`fresh=True` 时另带 `view`（账本投影视图）。展示兜底：`fresh=False` 而计划未给动作时 `would_refresh="increment"`、`reason="ledger_records_stale"`（执行侧 `refresh` 重算计划并按第 5 节失败，不依赖这两个展示值）。导出图不可读且投影为 `None` 时返回 `present=False`、`fresh=False`、`would_refresh="create"`、`factors=["no attribution map and no ledger projection"]`、`mismatches=[]`、`stale_records=[]`。
- `view(project_root) -> MapView`（`map_contract.view` 再导出）：`fresh=True` 返回与 `status` 同一个投影视图；否则抛 `MapContractError("attribution map is not fresh: " + "; ".join(factors))`，异常属性 `.mismatches`、`.stale_records` 同 `status`。
- `line_to_features` 薄委托 `ledger_query`；`select_tests` 自 B03 起四个公开入口（`ledger_entry`/`map_read`/`map_contract`/`ledger_query`）均薄委托 `ledger_select.select_tests`（C1），键表见 [ledger-selection.md](ledger-selection.md) 与 [measure-map.md](measure-map.md) 第 4 节。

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
| | `autoloads` | `project.godot` 的 Autoload 名到路径映射（路径保留 `*` 启用标记） |
| `gut_full`（只进 GUT 记录） | `gutconfig` | `{dirs, include_subdirs, prefix, excluded}`，`dirs` 已扣除范围排除目录 |
| | `gut_plugin` | `{version, sha256}`，摘要不含 `.uid` / `.import` |
| `gherkin`（只进 Gherkin 记录） | `adapter_sha256` / `wiring_sha256` | `addons/gqt_gherkin` 下 `.gd` 适配源摘要 / `harness.gd` 摘要 |
| | `ops_version` / `excluded_feature_keys` | Gherkin 操作版本 / 范围排除的 feature 键 |

- **D-013（Owner 2026-12-30 答卡裁决 D）**：公共层不再含工具代码摘要（`instrumentation_sha256` 已删除，求值不读 `measurement`/`coverage`/`registry` 目录）；工具变化只看 `gqt_version`。已知边界：同版本号改量法账本不察觉（量法改动的发布必须带新版本号，Leader 配套做法）；`gqt_version` 取不到为 `"unknown"`（Bazel 沙箱与源码直跑实测均如此，editable 重装后刷新）。D-013 前存量记录经 `field="common.instrumentation_sha256"` 一次性 `env_changed`，全量续新建新基底后愈合。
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

## 11. 统一账本公开门面 `ledger_entry`

`attrmap/ledger_entry.py` 是 D18 账本对外统一门面：函数内惰性导入定义模块、调用时读当前公开属性调用（保补丁缝），不导入旧三门面/`verdict_source`，无旧图投影/直接 IO/模块级可变状态。`__all__` 恰为下表 19 个函数（B07a 起 `file_probe_coverage_batch` 入面；B07b 起 `select_face_covered_lines`/`ledger_fingerprint` 入面，窄修 N1 起 `select_face_covered_lines_from_pack` 纯推导层入面，B08-1 起 `target_selection_facts` 入面）；消费方按切源批次改接本门面，禁止直读 `.qa-cache/ledger-v1/` 内部文件。

### 11.1 定义单源、薄委托关系与切源批次

下表「当前落点」为当前交付态（B01～B03 已交付部分）；后续批次切换时保持本节所列目标 schema 与薄委托方向（除注明新增可选键外，键集不缩）。

| 公开入口（`ledger_entry`） | 定义单源 | 当前薄委托落点 | 后续切源批次 |
|---|---|---|---|
| `freshness_state` | `ledger_gate.records_state` + `ledger_cycle.plan_brief`（组装单源 `ledger_gate.ledger_status_dict`） | 薄委托 `ledger_gate.ledger_status_dict`（11 键，无 `view`） | B08 `map_status.status`/`map_contract.status` 薄委托本接口并附 `view` |
| `line_to_features` | `ledger_query.line_to_features` | 薄委托（无 heads 纯账本空集 + `map_missing`） | B08 `map_read`/`map_contract`/`MapView` 统一收敛 |
| `select_tests` | `ledger_select.select_tests_for_changes`（三键 `ledger_select.select_tests`） | 四门 `select_tests` 全部薄委托 `ledger_select.select_tests` | CSV D17 已接（B04）；旧 `rerun_plan` 留 B08 随 `map_status` 切源 |
| `file_probe_coverage` | `ledger_query.file_probe_coverage` | 薄委托 | B07 `coverage/mapping`、`risk/map_measure`、`prefilter` 等消费方接入 |
| `file_probe_coverage_batch` | `ledger_query.file_probe_coverage_batch`（B07a 批量查询单源） | 薄委托 | B07a `coverage/mapping`、`risk/map_measure` 批量消费方接入 |
| `select_face_covered_lines` | `ledger_query.select_face_covered_lines`（B07b「按选面求覆盖行」全仓唯一实体：候选脚本集（行事实脚本段 ∪ 脚本窗口，零行事实回落 face_dirs）→ `tests_glob` 边界过滤（含 `.gqt-attr-select/` 不截断口径）与显式脚本集求交 → covered（test ∪ script 车道）∩ 可插桩） | 薄委托 | B07b `coverage/mapping`、`risk/map_measure`、`mutation/prefilter` 三入口共用（单源改错三处同红的判别测试在 `test_see1807_unified_api_edges`） |
| `select_face_covered_lines_from_pack` | `ledger_query.select_face_covered_lines_from_pack`（同一实体的**纯推导层**：装载后单点推导，直接吃已装载覆盖包零二次装载；边界/求交/covered 推导与 `select_face_covered_lines` 逐语句一致） | 薄委托 | B07b 窄修 N1：`risk/map_measure`（闭包批量包）、`coverage/mapping`（`_mapping_ledger_probe` 包复用）走本入口，`mutation/prefilter` live 层经 `select_face_covered_lines`（装载后同走此层）——三入口共用同一纯推导层 |
| `target_selection_facts` | `ledger_facts.target_selection_facts`（B08-1 查询单源，自 ledger_query 物理迁出保持该文件 <800：一次装载同时给出统一新鲜状态 R+M+T 恰一次 + 该 rel 探针覆盖包/宇宙在场/文件绑定/GUT 函数面；返回 `{present, fresh, mismatches, pack, in_universe, file_sha256_bound, test_functions}`） | 薄委托 | B08-1 `mutation/truth_select` 文件级/行级/函数级选面共用（目标内零二次装载、无模块级缓存；性能判别测试在 `test_see1840_b081_selection.py`） |
| `ledger_fingerprint` | `ledger_query.ledger_fingerprint`（B07b 账本绑定指纹单源；窄修改**廉价指针摘要**：指针表（method_heads/script_heads 的 identity→key，key 含行事实内容）+ heads meta（臂状态/测试面/目标宇宙/可插桩面）的排序稳定 sha256，不内嵌 R+M+T 读门状态、零 `record_mismatches`；R+M+T 新鲜由 `freshness_state` 单次承担） | 薄委托 | B07b `mutation/prefilter` 派生缓存绑定包（指纹漂移 = 缓存失效回退；目标内容漂移由绑定包 target sha 层判） |
| `verdict_facts` | `ledger_query.verdict_facts` | 薄委托 | B07/B08 消费方接入；B08 `MapView.executable_reds` 薄委托 |
| `verdict_baseline_snapshots` | `ledger_query.verdict_baseline_snapshots` | 薄委托 | B08 `verdict_source.py` 精简壳单向薄委托本接口（P18） |
| `record_query` / `file_identities_of` / `target_universe` / `instrumentable_lines_of` / `execution_evidence` / `gherkin_face_for` | `ledger_query` 同名函数 | 薄委托（`file_identities_of` 内部复用 `ledger_store.file_identities_map`） | B07/B08 消费方与 `MapView` 对应方法薄委托接入 |
| `refresh_ledger` | `ledger_cycle.refresh_cycle` | 薄委托 `ledger_cycle.refresh_cycle`（原签名参数直传） | B05a 已切原生闭环；B08 `map_contract.refresh` 薄委托本入口 |
| `select_and_renew` | `ledger_cycle.select_and_renew_cycle` | 薄委托 `ledger_cycle.select_and_renew_cycle` | B05a 已切原生闭环（单次选测，不二次独立选测） |

### 11.2 `freshness_state`、`line_to_features` 与 `select_tests`

- **`freshness_state(project_root, files=None, *, provider=None, sha_cache=None) -> dict`**（只读、零写盘）
  - 组装单源：`ledger_gate.ledger_status_dict(project_root, files=None, provider=None, sha_cache=None) -> dict`（内部经 `load_inputs`/`records_state` 与函数内延迟 `ledger_cycle.plan_brief` 调用，不调 `rerun_plan`/`select_tests_for_changes`）；`ledger_entry.freshness_state` 只做单次薄委托，不重复拼状态键。
  - 返回键（11 键）：`present`（`heads is not None`）、`fresh`（`records_state` 值；无账本 `False`）、`factors`（`ledger_record:<identity>:<reason>:<tail>`，`tail` 取 `file`/`field`/`kind`）、`would_refresh`、`scope`、`reason`、`last_cost`（`heads.meta.increment` 的 `arm_exec_s + gherkin_leg_exec_s` 数值和保留 3 位小数，无数值为 `"unknown"`）、`mismatches`（`records_state` 全量不截断）、`stale_records`、`missing`、`targets`（`{added, removed, recheck}`）。
  - **`scope` 唯一口径**：`freshness_state`/`ledger_status_dict` 的 `scope` 恒为 `mismatches` 各条目非空 `kind` 去重排序列表（值域 `input`/`decl_deps`/`env_subkey`/`key_mismatch`/`object_missing`/`missing_record`/`tests_face`/`target_diff`，无失配/无账本为 `[]`）。§4 未迁 `map_status.status` 在 B08 切源前仍用其旧「因素 `:` 前缀去重排序」`scope` 与 fresh 时旧 `view`，两者在 B08 前不同源、不可混用；B08 `status` 薄委托本接口后 `scope` 统一为本口径（B08 同步核 `map-update` `summary.mode`/`reason`）。
  - **`would_refresh`/`reason` 与原生闭环同一判定原语**（取 `ledger_cycle.plan_brief(state, heads, records)` 返回，去死参 `selection`；复用 `load_inputs` 已装载 `heads`/`records` 传给 `plan_brief`，不调 `select_tests_for_changes` 也不调旧 `rerun_plan`/`map_plan.decide`）：无 heads → `would_refresh="create", reason="map_missing"`；`fresh=True` → `(None, None)`；有 heads 非 fresh 且命中全量条件 `_full_renewal_required`（无 heads 首建或当前全部 GUT `lane="test"` 记录身份均在 `stale_records` 中，闭环 `_run_cycle` 的 `full_flag` 亦由该函数给出）→ `would_refresh="full", reason="ledger_full_renewal"`（对应闭环 `executor.channel="full_measurement"`）；其余有 heads 非 fresh → `would_refresh="increment"`（对应 `channel="incremental"`），`reason` 取 `ledger_records_stale`（存在失配记录）或 `ledger_targets_diff`（纯目标差集 T 漂移）。`fresh` 只看 `records_state`（R+M+T 全账本判据）。
  - 无 heads 精确值：`present=False, fresh=False, would_refresh="create", reason="map_missing", factors=[], scope=[], mismatches=[], stale_records=[], missing=[], targets={"added": [], "removed": [], "recheck": []}, last_cost="unknown"`。`provider`/`sha_cache` 透传 `records_state`，`provider` 同时透传计划源 `select_tests_for_changes`（选测上下文复用）；`files` 为兼容保留参数不缩窄判据。`view` 在 B08 才附。
  - 错误出口：`GQT_MEASUREMENT_ACCEPTANCE_DISABLED` 在场抛 `MapContractError`；其余账本异常原样上抛，门面不吞错。
- **`line_to_features(project_root, rel, line) -> dict`**（只读、零写盘）
  - 返回键：`rel, line, tests, features, script_windows, expired_tests, expired_features, expired_script_windows, stale, gherkin_stale, details`（键定义见 [measure-map.md](measure-map.md) 第 4 节；过期命中保留主列表并额外入 `expired_*`）。
  - 新鲜/过期：有 heads 只扫当前指针记录；无 heads 返回全空列表、`stale=True`、`gherkin_stale=False`，`details=[{"identity": None, "kind": "map_missing", "file": None, "reason": "map_missing"}]`（P2），不回读 `attribution-map.json`、不调 `assert_map_fresh`（`_legacy_fallback` 与 `_load_usable_map` 等专属 helper 已物理删除）。
  - 错误出口：`rel` 为仓外绝对路径，或 `line` 非正整数/为布尔值 → `ValueError`（M-3，先于 heads 检查执行）。
- **`select_tests(project_root, changed_files=None, *, include_declared=True, include_static=True, env_subkey_provider=None) -> dict`**（只读零写盘）
  - 完整逐变更轨公式、分类优先级、`compute_instrument_targets` 插桩差集与 `classify_change` 词表见 [ledger-selection.md](ledger-selection.md)。
  - 三键：`scripts`（`res://` 脚本或 `res://<feature_path>` 排序去重）、`expired_unfilled`（记录 `identity` 排序，I-A 恒成立）、`sources`（键集同 `scripts`、值非空 ⊆ `{record,declared,static}`）。声明只增不减并集；不设数量/比例阈值、不截断。
  - 单源：唯一实体 `ledger_select.select_tests_for_changes`；四个同名公开入口均薄委托 `ledger_select.select_tests`（`ledger_query` 旧选测实现体已删）。
  - 语义/错误：`changed_files=None` 选当前失配记录；坏 `decl_deps.json` 抛 `MapContractError`（P5）；仓外绝对路径抛 `ValueError`。CSV D17 已接（B04），原生续新闭环已接（B05a，见 §11.4）。

### 11.3 探针覆盖、判定基线与文件/记录查询

`tests_glob` 过滤口径（`file_probe_coverage` / `verdict_facts` / `verdict_baseline_snapshots` 共用）：`None`/空串或字符串含 `.gqt-attr-select/` 时不按目录截断；其余剥 `res://` 后按 `res://<base.rstrip("/")>/` 前缀匹配。`verdict_facts`/`verdict_baseline_snapshots` 的前缀匹配对象是与快照红对同一口径解析出的 `res://` 脚本路径（`resolve_script(rec.verdict_script or rec.script, ident, basename_registry(heads.meta.tests_face))`，即 `_red_entry_of` 给出的 `script` 分量），与 `red_pairs` 中的脚本路径严格同值——`script` 为裸 basename 或 wrapper 路径而 `verdict_script` 指向真实脚本时，目录选面不会把红对误滤空。`scripts`（仅 `file_probe_coverage`）为显式脚本 `res://` 路径集（非 `res://` 自动补前缀），与 `tests_glob` 同时给出取交集。

- **`file_probe_coverage(project_root, rel, *, tests_glob=None, scripts=None) -> dict`**
  - 返回 13 键：`rel`（归一仓相对路径）、`covered_lines`（排序 int 列表）、`instrumentable_lines`（排序 int 列表）、`covered_count`（int）、`total_lines`（int，`len(instrumentable_lines)`）、`coverage_percent`（float，`round(100.0 * covered_count / total_lines, 2)`，`total_lines==0` 时 `100.0`）、`line_scripts`（`{"<line>": [script_res]}`）、`test_rows`（`{identity: [line]}`）、`script_rows`（`{script_res: [line]}`）、`face_dirs`（`{script_basename: [目录 rel]}`，源 `heads.meta.tests_face`）、`stale`（bool）、`expired_tests`（排序测试 `identity` 列表）、`execution`（`{arms_valid: bool, probes_fired: int|None, state: str|None}`，源 `heads.meta.arms_state`，`arms_valid` 经 `map_facts.arms_valid`）。
  - 新鲜/过期语义（P6）：只聚合 `arm="gut_full"`、`source="probe"` 当前指针记录（声明/静态绝不计入；`line_scripts`/`test_rows` 取 `lane="test"`，`script_rows` 取 `lane="script"`），逐记录用 `ledger_key.record_mismatches`（共享局部 sha/env 缓存）判过期。**只有未过期记录计入 `covered_lines`（test 与 script 车道行并集）与各覆盖表**；覆盖 `rel` 的过期测试记录身份进 `expired_tests`，任一覆盖 `rel` 的记录过期则 `stale=True`（T 目标差集本身不直接把本文件覆盖标 `stale`）。
  - 无账本（`heads is None`）：`covered_lines=[]`、`instrumentable_lines=[]`、`covered_count=0`、`total_lines=0`、`coverage_percent=100.0`、`line_scripts={}`、`test_rows={}`、`script_rows={}`、`face_dirs={}`、`stale=True`、`expired_tests=[]`、`execution={"arms_valid": False, "probes_fired": None, "state": None}`，绝不回读旧图伪造覆盖。上层 CRAP/coverage 须结合 `freshness_state`/`stale`/`execution.arms_valid` 判可用性并自行转具名 `CoverageMappingError`/`run_error`。
  - 错误出口：`rel` 为仓外绝对路径 → `ValueError`；`decl_deps.json` 损坏 → `MapContractError`。只读零写盘。
- **`file_probe_coverage_batch(project_root, rels, *, tests_glob=None, scripts=None, heads=None, records=None) -> dict`**（B07a 批量查询单源，只读零写盘）
  - 一次装载 heads/记录/声明并复用同批 sha/env 缓存，逐 rel 返回 `{<rel>: <覆盖包>}`；覆盖包键 = `file_probe_coverage` 的同 13 键 + 两个批量专用键：`target_sha256`（P10：优先未过期探针记录 `input_files[rel]`，无记录回落目标当前盘上 sha，不可读为 `""`）与 `gherkin_lines`（Gherkin 臂 `valid` 时该 rel 的记录行并集，臂缺席/非 `valid` 恒 `[]`——invalid 臂边不当命中）。单文件接口签名与返回键不变。
  - `heads`/`records` 可传入外部已装载结果复用（`records` 为当前指针记录全量列表）；缺省自行装载。`tests_glob`/`scripts` 过滤口径与单文件版一致；`rels` 内每个 `rel` 逐个归一校验（任一仓外绝对路径 → `ValueError`）。无账本（heads 缺席）逐 rel 返回与单文件无账本同语义的全空包（附加键 `target_sha256` 逐文件按盘上当前 sha 兜底、`gherkin_lines=[]`）。
  - `record_mismatches` 判过期按记录级共享（同一记录在多 rel 间只判一次）；`stale`/`expired_tests`/`execution` 披露键与单文件版同义。
- **`target_selection_facts(project_root, rel) -> dict`**（B08-1 入面，定义单源 `attrmap/ledger_facts.py`；只读零写盘）
  - 一次装载（heads + 当前指针记录）同时产出：统一新鲜状态（`records_state` R+M+T，全量评估**恰一次**）、该 rel 探针覆盖包（同 `file_probe_coverage` 13 键 + 批量专用键）、`in_universe`（rel ∈ heads.target_files）、`file_sha256_bound`（绑定该 rel 的当前记录 `input_files[rel]` 存在且全部与当前盘上 sha 一致）、`test_functions`（当前 GUT 臂 test 车道探针记录覆盖该 rel 的 `{identity: 排序函数面}`）。无账本 → `present=False`、`pack=None`、`file_sha256_bound=False`。
  - 消费方（mutation 选面三入口）在同一目标内复用本包（显式传参，零模块级缓存）；底层记录装载次数不随行组/函数组数量增长。
- **`select_face_covered_lines_from_pack(pack, *, tests_glob=None, scripts=None) -> dict`**（B07b 窄修 N1 入面；纯推导层，只读零写盘零 IO）
  - `pack` 为 `file_probe_coverage`/`file_probe_coverage_batch` 系列覆盖包（至少含 `line_scripts`/`script_rows`/`instrumentable_lines`/`face_dirs`/`stale`），函数不装载账本、不读盘；候选集推导、`tests_glob` 边界过滤（`.gqt-attr-select/` 不截断口径）与显式 `scripts` 求交、covered（test ∪ script 车道）∩ 可插桩的推导与 `select_face_covered_lines` 装载后部分逐语句一致（同一实体）。
  - 返回 5 键：`scripts`（排序候选 `res://` 路径）、`covered_lines`（排序 int）、`instrumentable_lines`（排序 int）、`empty_face`（bool，给了 `tests_glob` 且候选过滤后为空）、`stale`（bool，取 `pack["stale"]`）。消费方按各自域语义处置 `empty_face`（coverage/risk 报空面哨兵、mutation 预筛回退不过滤）。
- **`verdict_facts(project_root, *, tests_glob=None) -> dict`**
  - 返回 `{fresh, mismatches, red_entries, identities, reds, scripts_by_name}`：数据取 `arm="gut_full"`、`lane="test"`、`source="probe"` 当前指针记录（经 `tests_glob` 过滤；Gherkin 与 script 窗口不入判定表）。`identities` 为命中 GUT test `identity` 排序表；`red_entries` 仅收 `verdict=="red"` 项，值为 `[classification（None→"new"）, script_res, test_name]`，`script_res` 经 `test_identity.resolve_script(verdict_script 或 script, ident, tests_face basename 注册表)` 恢复 `res://`；`reds` 为排序去重 `[[script_res, test_name]]`；`scripts_by_name` 为盘上 `tests/**/*.gd` 的 `{basename: [res:// 排序]}`；`fresh`/`mismatches` 取自 `records_state`。
  - 新鲜/错误：只读如实披露不抛（过期账本仍返回上次 verdict 供诊断，消费方须按 `fresh` 判可用）；退役变量在场抛 `MapContractError`；无账本 `identities=[]`、`red_entries={}`、`reds=[]`、`fresh=True`（`records_state` 无 heads 原值，调用方须另判在场性；mutation 基线用下条带在场闸的接口）。`identities` 为账本判定身份全集（含跑过且绿但无归属行的守护测试），供 `mutation/equivalent.py` 判定表消费，不再读旧图 `test_verdicts ∪ test_to_files`；dry-run `selection_scale.map_bytes` 取 `record_query` 当前指针记录 JSON 序列化字节量（非负 int，非路径 stat）。
- **`verdict_baseline_snapshots(files, project_root, tests_glob=None, select_mode="full") -> tuple[dict, dict]`**
  - 返回 `(baselines, {})`：`baselines` 仅一个键 `key = tests_glob`（`None` 则键为 `None`），值为 `{"rc": 1 if 红对非空 else 0, "tail": <合成文本>, "elapsed": 0.0, "source": "map", "red_names": sorted 红测名, "red_pairs": sorted (script_res, test_name) 元组列表}`。`tail` 逐字节沿用 `verdict_source` 合成格式（`res://` 脚本头 + `* <name>`/`[Failed] <name>` + `Run Summary` + `- <name>`/`[Failed] <name>`），`parse_failures_with_scripts` 可解析脚本红对及 Run Summary 通配 `("*", name)` 项。`source="map"` 为兼容字面量，语义为账本快照（P18）。**`files`/`select_mode` 语义**：仅为对齐旧 `verdict_source.map_baseline_snapshots` 签名的兼容参数，函数体不读取其值——返回结果对二者取值不变，也不按 `files` 过滤失配或缩窄新鲜度。依据：① `records_state` 是整账本 R+M+T 唯一读门，按 `files` 局部过滤会让 `mutation/equivalent.py` 等 `files=[]` 调用方在账本过期时漏判 fail-open；② 旧 `_assert_target_files` 自 §SPEC-029 已全集对账、旧 `map_baseline_snapshots` 同样未用 `select_mode`。红对范围只由 `tests_glob` 过滤。
  - 新鲜/错误：新鲜度唯一看 `records_state`（不再调 `assert_map_fresh` 六面）。无 heads 或 `records_state` 非 fresh → 抛 `BaselineSourceError`（`map_errors.BaselineSourceError`，文案以 `baseline_source=map:` 开头并附全部失配的 `identity:reason:file` 明细，异常实例带 `.mismatches`、`.stale_records`），不返回半新鲜快照、不读旧图文件。零写盘。
- **文件/记录身份组**（全部只读零写盘；`rel`/`file_rel` 支持 `res://`、仓内绝对、仓相对，仓外绝对抛 `ValueError`）：
  - `record_query(project_root, identity=None, *, file_rel=None) -> {"records": [...], "count": int}`：当前指针记录按 `identity` 精确匹配与/或 `lines[file_rel]` 非空过滤（两参皆 `None` 返回全部当前指针记录），按 `identity` 排序；每条为裁剪字典 `{identity, lane, arm, script, feature_key, feature_path, verdict, classification, verdict_script, duration_s, key, lines, functions}`（不含 `env_subkey`/`input_files`/`command_shape`）。无账本 `{"records": [], "count": 0}`。
  - `file_identities_of(project_root) -> dict`：`heads.file_identities` 浅拷贝，无账本 `{}`。
  - `target_universe(project_root) -> list[str]`：`heads.target_files` 剥 `res://` 去重排序列表，无账本 `[]`。
  - `instrumentable_lines_of(project_root, rel) -> list[int]`：`heads.instrumentable_lines[rel]` 整数去重排序列表，无账本/未登记 `[]`。
  - `execution_evidence(project_root) -> dict`：`{arms_valid, probes_fired, gut_state, gherkin_state}`，源 `heads.meta.arms_state`：`arms_valid` 由 `map_facts.arms_valid` 判全表， `probes_fired` 取 `gut_full.probes_fired`（缺省 `None`），`gut_state`/`gherkin_state` 为对应臂状态字典浅拷贝（缺席 `None`）；无账本 `{"arms_valid": False, "probes_fired": None, "gut_state": None, "gherkin_state": None}`。
  - `gherkin_face_for(project_root, rel) -> dict | None`：源账本 `arm="gherkin"` 当前指针记录 `lines` 与 `heads.meta.arms_state.gherkin`。无账本、账本无任何 Gherkin 记录行、或 `rel` 上无 Gherkin 命中（且臂 `valid`）→ `None`；账本有 Gherkin 行但臂状态 `!= "valid"` → `{"unavailable": True, "state": <state>, "invalid_reason": <invalid_reason>, "lines": [], "feature_keys": [], "consumption": "not disclosed: invalid gherkin arm edges are not truth (state=<state>)"}`；臂 `valid` 且 `rel` 有命中 → `{"lines": [排序行号], "feature_keys": [排序 feature key], "identities": <去重身份数>, "consumption": "disclosed_only: gherkin scenario identities are not executable test faces in the GUT-only mutation model; selection/coverage stay gut_full-based"}`（与 `map_source.gherkin_disclosure` 同形同文案）。

### 11.4 原生续新闭环、写回与标记契约（B05a，详分册见链接）

完整键表、签名、防洗白公式、锁序与 deferred 登记见 **[ledger-renewal.md](ledger-renewal.md)**。门面核心口径：

- **`refresh_ledger` / `select_and_renew`**：`refresh_ledger(project_root, files=None, timeout_s=None, renew_budget_s=None, *, shard_width=None, gherkin_shards=None, intolerant_config=None)`，`ledger_entry` 薄委托 `ledger_cycle.refresh_cycle`（`intolerant_config` keyword-only 默认 `None` 原样透传至闭环写回前分类），`select_and_renew` 薄委托 `select_and_renew_cycle` 并返回 `{selection: <三键>, refresh: outcome}`，`selection` 与实跑选测同源一次 `select_tests_for_changes`。
- **`intolerant_config` 显式分类契约（D-003）**：形状由公开 `measurement.recipe.load_intolerant_config` 装载校验；`ledger_cycle` 写回前对命中的 GUT 红记录标 `classification="suspected_intolerant"` 且 `verdict` 保持 `"red"` 不洗绿，未命中保持原分类 `"new"`。scoped 声明按 `(script.removeprefix("res://"), name)` 匹配；bare 声明（无 `script`）仅在记录 script 为空时匹配，不扩大到带脚本名的 GUT 记录。底层严禁隐式读 `run_switches` 会话全局或环境变量，须由调用方经 `warm_map_if_enabled` / `cli_mutation` 显式传入；非 `dict` 传入抛 `ValueError` fail-loud。仅标注 GUT 红记录分类，旧臂门豁免与 `/7` 报告块不搬回。
- **B05 outcome 键（不含 `view`）**：`{fresh: True, already_fresh, parallelism: <6 键>, executor: {channel, full_arms, threshold}, selected_scripts, instrumented_files}`（`channel` ∈ `noop`/`incremental`/`full_measurement`）。不读写 `attribution-map.json`，不调旧导出/投影/装载函数。
- **`view` 与 B08**：`view`/`MapView` 在 B08 纯账本化且 `map_contract.refresh`/`map_status` 薄委托本接口时定稿；B08 前旧 `refresh_ledger_round`/`rerun_plan` 代码与外部契约零改动供旧路径用（见第 5 节）。
- **闭环不变量**：选测（含 CSV D17/声明）→ 单源分流（`.feature`→`feature_key` 不进 GUT）→ 插桩 `.gd` 差集执行 → `ingest_probe_facts` 防洗白写回（只换插桩 `lines`、只刷跑成记录输入/key、死键清理重算 key）→ `records_state` 复检；`not_run` 或非 fresh 抛 `MapContractError` 不救场。
- **CSV 与标记**：`collect_record_inputs` 去全表 CSV 改按 `csv_reads` 精确纳入 `input_files`；非插桩腿显式 `mark_current_test=True` 与 `GQT_CSV_READ_LOG`（默认 `False` 不动，P9）；JSONL 收割入 `csv_reads` 不进 `lines`（D7）。
- **边界**：只读接口零写盘；闭环只写 `.qa-cache/ledger-v1/` 与用后清理的临时 CSV 目录。`MapContractError` 族（含 `.mismatches`/`.stale_records`）原样上抛，不伪造 `fresh=True`。
