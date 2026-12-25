# 测试侧约定：录制回放与重录比对

本文讲三条录制回放用例怎么做到零引擎、录制件怎么自检、什么时候要重录，以及哪些
改动受录制件的冻结约束。车道归属与常用命令见 [README.md](README.md)。

## 录制回放与重录比对

`tests/unit/test_c3r6_fakekill_see1631.py` 里有三条**录制回放**用例：场景步照原样
执行（断言逐字保留），只是把场景步内对引擎的调用换成按序消费录制件。回放自身
不解析、不拉起任何引擎。

| 快车道用例（不带 marker） | 验证的行为 | 录制件 |
|---|---|---|
| `test_r6_case_b_cov_red_test_full_path_no_fake_kill` | 触达产品代码的新失败测试：补表条目是完整 `res://` 路径，判定数字与基线一致，`skip-red marked=3/3` | `case_b/manifest.json` |
| `test_r8_case_d_mixed_script_inc_vs_full_consistent` | 通过与失败并存的新脚本逐测试落表；增量 map 与全量重建 map 的 mutation 判定一致 | `case_d/manifest.json` |
| `test_r9_case_e_default_line_no_parity_invalidations` | 默认行选面无 `baseline_map_mismatch` 整批作废，可杀判定与 `--select full` 一致 | `case_e/manifest.json` |

**车道归属。** 三条回放用例零引擎，归快车道，每次默认测试都跑。给录制件背书的
重录比对 `test_c3r6_replay_rerecord_matches_stored[case_b|case_d|case_e]`
（`tests/unit/test_c3r6_replay_rerecord_see1695.py`）要在真机上重走同一场景，
带 marker，归真机组，计入钉死的 70 条（与 S1 `MARKED_COUNT_PIN` 一致，实测见 [testing-gate.md](testing-gate.md)）。

**录制件。** 都在 `tests/unit/recordings/c3r6/`，schema `gqt-replay/1`：
`template.json` 是共享模板件（模板态快照，仓内只存一份），三份
`case_<x>/manifest.json` 是各场景的引擎调用序列。每份都带来源（`provenance`）：
Godot 版本、GUT 版本（addon `plugin.cfg` 的 `version`）、gqt 提交、生成命令；
用例件另有引擎二进制形态（`binary_kind`）。

**模板指纹与工具链身份。** `template_fingerprint` 对
`.qa-cache/attribution-map.json` 先递归剔除 `_FINGERPRINT_VOLATILE_KEYS`
（逐 run 墙钟 / 计时字段与 `report_recipe_hash`），再做路径归一化与 SHA-256；
这些键仍进 `template_snapshot` 并受 `snapshot_content_sha256` 的全文自检约束，
但不进跨 run 语义指纹。回放物化后，`run_case_replay` 在 `CaseEnv` 环境窗口内
调用 `realign_template_map_toolchain`，可计算时只把该 map 的
`report_recipe_hash` 重算为当前进程工具链身份（含已安装 gqt 包版本），使它与
回放体内产品的新鲜判定使用同一身份。因此，只有 gqt 包版本 bump 导致该字段变化时，
录制件不过期、无需重录；`arms` 等其他语义字段仍参与指纹，Godot / GUT 版本漂移
仍按下表判红。

**账本与运行期目录的快照/指纹口径（D-017）。** `PRUNE_GLOBS` 剪除 `.qa-cache/gqt-exec-slots` 与 `.qa-cache/gqt-canonical-backups`（隔离槽与备份目录不进快照）；`.qa-cache/ledger-v1/`（入 `_FINGERPRINT_SKIP_PREFIXES`）与 `.qa-cache/attr-durations-latest.json`（入 `_FINGERPRINT_SKIP_FILES`）**进 `template_snapshot` 但不进 `template_fingerprint`**（账本对象含 `duration_s`、耗时缓存含逐 run 耗时与 `wall_ts`），模板件 `content_classes` 登记这两类。模板 `template_fingerprint` 保持 31 键（含 `.qa-cache/attribution-map.json`）。

**回放时的账本工具链身份对齐（§SPEC-018）。** `run_case_replay` 在同一 `CaseEnv` 窗口内先调 `realign_template_map_toolchain`，再调 `tests/support/r6_replay_flow.py` 的 `realign_ledger_toolchain`：后者在回放环境 `report_recipe_hash` 与录制值不同时，重写账本记录的 `env_subkey.report_recipe_hash`、按当前 `input_files` 重算 `key`、更新两张指针表与 `heads.meta.report_recipe_hash`（无账本或哈希不可得时不动），使账本与兼容图用同一套工具链身份过读门。耗时采集对注册表的旁读走 `_read_registries_peek`（`consume=False`），不占 `registries` 录制条目；槽内拉起路径在 `replay_seam` 签名中归一化。审计账本输入是否落在快照内时，口径为**「文件输入全部 ∈ 快照键集」**（`input_files` 的 `"\u0000decl_deps"` 是声明列表摘要保留键，不是文件输入）。

**加载即自检，下列情况具名失败：**

| 情况 | 报错里的具名面 |
|---|---|
| 用例件内容被改而语义摘要没同步（篡改） | `semantic_digest mismatch` |
| 模板快照任一文件被改，包括改了内容又同步内容摘要 | `snapshot_content_sha256 mismatch` / `template_fingerprint mismatch` |
| 用例件与模板件不配套（各自被改或跨版本携带） | `template_fingerprint does not bind to the shared template` |
| 重录比对发现引擎栈版本漂移（过期） | `provenance.godot_version: stored=… fresh=…`（`gut_version` 同） |
| 重录比对发现条目、基线计数或模板指纹漂移 | `semantic_digest drift` / `base_counts drift` / `template_fingerprint drift in` |
| 生成录制件时 GUT 来源缺 `plugin.cfg` 或缺 `version` | `gut addon provenance unavailable` |

**回放怎么做到零引擎。** 场景步内的引擎调用都经 `tests/support/replay_seam.py`
的接缝：`SEAM_TARGETS` 逐条列出站点、产品模块和属性名，截至代码头 `7c187dd` 是
7 个站点、19 条绑定点（mutation 冷通道 GUT、measurement 建图 GUT、命中合并与
探针 sink 读回、归属证据与注册表读回、常驻 worker 的逐腿结果）。record 模式包住
真引擎并逐条落账；replay 模式用单一游标按录制序消费，站点或签名对不上就抛
`ReplayMismatch`。另有两道兜底：回放用的引擎 stub 只回答 `--version`（录制时的
引擎身份串），其它调用一律退出 127 并在 stderr 写
`replay-stub: unexpected engine invocation (missed seam)`；回放结束时游标必须
恰好走完，产品少调一个接缝就报 `replay entries not fully consumed`。

**重录。** 接缝清单变了、产品对引擎的调用序列变了，或 Godot / GUT 升版，录制件
就过期，重录比对会在真机组变红。重录命令（仓库根目录，需要真引擎与 GUT 来源）：

```bash
python3 tests/integration/record_c3r6_replay.py --case all
```

只支持全量重录：三份用例件共享同一模板件，单独重录一份会产出不配套的半套录制
件。命令直接覆盖 `tests/unit/recordings/c3r6/` 下的四个文件；`gqt_commit` 取自
当前检出的 HEAD，无 `.git` 的副本里会落成 `unknown`，所以要入库的重录在 git
检出里跑。重录后同一 PR 提交四个文件，并跑一遍 [README.md](README.md)「常用命令」
里的回放命令和真机组里的重录比对三条。录制件的来源信息（Godot 版本、GUT 版本、
gqt 提交）在每份录制件的 `provenance` 里，不在本文维护。

**受录制件冻结约束的项。** 下面几处的行为已被仓内录制件固定，改动必须连同重录
一起做，单独改会让回放或重录比对变红：

- 接缝清单 `SEAM_TARGETS`：产品侧新增、删除或重排这些调用，回放按站点或签名
  具名失败。
- 归一化规则 `normalize_text`（项目根、HOME、影子根、临时根、槽位名、uuid 与
  GUT 墙钟行换成占位符）：录制件与语义摘要都按它归一，改规则等于改已存条目。
  临时根与影子根占位符的前缀字符类排除引号、方括号与换行：
  带空格、`@`、`+` 的临时根整段归成占位符，日志行 `using [<路径>]` 里路径之前的
  文字保留。已登记的弱点（未修）：路径之前既没有引号也没有方括号的自由文本行，
  会一路吞到上一个分隔符；现有录制件里没有这种形态。
- `registries` 站点的签名是真实签名（根归一、`run_uuid`、`consume`），回放换参即
  具名失败；已存条目按这套签名落账。
- `CaseEnv` 的进程内临时目录：`CaseEnv` 体内进程内 `tempfile`
  跟随隔离的 `TMPDIR`，退出后进程级缓存复原。录制与回放两侧同口径，三份用例件的
  条数与站点序是 27 / 51 / 37 条。

三个场景在录制与回放时都显式 `--jobs 1` 并走进程内 CLI，因为接缝只在串行的单个
进程内生效；并行与子进程形态由 `test_default_parallel_see1413.py` 等并行专属
用例和 c3r6 其余真机用例承载。

**模板件里内嵌的 GUT 字体与图标数据。** `build_case_project()` 把 GUT addon
整个拷进测试项目，引擎 `--import` 后 `.godot/imported/` 下留下导入产物。
快照保留 `.godot/` 是因为 prewarm 证明的 digest 覆盖整棵导入缓存树（录制件的
`content_classes` 逐类写明了消费方）。其中来自 GUT 的字体与图标共 28 个文件、
解码后 996,587 字节（实测，两轮独立解码一致）：13 个 `.fontdata`（Anonymous Pro、
Courier Prime、Lobster Two 各 4 个字重样式，另加位图字体 `source_code_pro.fnt`
的产物）和 15 个 `.ctex`。

来源、许可与版权人逐项记在录制件旁边的声明
`tests/unit/recordings/c3r6/PROVENANCE.md`：内嵌的全部来自 KOL 仓
`KingOfLikes-Godot` 的 `addons/gut`（录制时 GUT 9.6.0）；GUT 本体是 MIT，四款字体
都是 SIL Open Font License 1.1；声明里还有内嵌产物到 KOL 检出里源文件的对照表，
每一条都能在 KOL 检出里指到实际文件。录制件里的是引擎导入产物，不是字体源文件；
声明只做记录，不改录制件、不重录。
