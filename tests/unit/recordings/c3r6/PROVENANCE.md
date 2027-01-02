# 来源与许可声明 — c3r6 录制件内嵌的 GUT 字体与图标导入数据

SEE-1702 §SPEC-036（D-004 之二）。本声明只做记录，不改录制件、不重录。
录制件其后在 SEE-1705 M7 重录过一次，见文末「重录记录」。

## 内嵌的是什么

`template.json` 的 `template_snapshot` 里的 `.godot/imported/` 是录制现场
Godot 4.6.2 导入器生成的导入产物，其中**内嵌的 GUT 附带字体与图标数据**
为以下两 类，共 **28 个文件，解码后合计 996,587 字节**：

- `*.fontdata` 13 个（875,323 字节）：12 个 TTF 字体的位图化字库
  （Anonymous Pro / Courier Prime / Lobster Two 各 4 款字重）+
  1 个 BMFont 位图字库（source_code_pro.fnt）；
- `*.ctex` 15 个（121,264 字节）：GUT 图标与字体无关的 UI 纹理压缩产物
  （GutIconV2 两款、GUT 插件 icon.png、gui/images 下的 6 个小图标、
  4 个 GUT 自带的 Folder/Script/HSplitContainer/VSplitContainer 矢量图标）。

实测口径（2026-12-05）：解码 `template_snapshot` 中全部 `___B64___` 前缀
条目并按上述两类归类计数，875,323 + 121,264 = 996,587 字节。快照里其余
条目（`.md5` 侧车、`.godot/editor/*` 折叠状态、`uid_cache.bin`、工程源
文件等）不是 GUT 资产本体，不在本声明范围。

## 来源

全部出自 KOL 检出（KingOfLikes-Godot）随附的 **GUT 9.6.0**
（`addons/gut/plugin.cfg`：`version="9.6.0"`，author Butch Wesley）。

## 许可与版权人

| 对象 | 许可 | 版权人 | 取证位置 |
| --- | --- | --- | --- |
| GUT 本体（含 GutIconV2、gui/images 图标、source_code_pro.fnt 的随附载体） | MIT | Tom "Butch" Wesley（版权行 `Copyright (c) 2018 Tom "Butch" Wesley`） | KOL `addons/gut/LICENSE.md` |
| Anonymous Pro（4 款） | SIL Open Font License 1.1 | (c) 2009, Mark Simonson（Reserved Font Name "Anonymous Pro"） | KOL `addons/gut/fonts/OFL.txt` 首段；TTF name 表同 |
| Courier Prime（4 款） | SIL Open Font License 1.1 | Copyright 2015 The Courier Prime Project Authors（Quote-Unquote Apps / Alan Dague-Greene） | KOL `addons/gut/fonts/CourierPrime-Regular.ttf` name 表 |
| Lobster Two（4 款） | SIL Open Font License 1.1 | (c) 2011, Pablo Impallari（www.impallari.com，Reserved Font Name "Lobster"） | KOL `addons/gut/fonts/LobsterTwo-Regular.ttf` name 表 |
| Source Code Pro（位图化 fnt） | SIL Open Font License 1.1 | © 2023 Adobe（Reserved Font Name "Source"） | 上游 `adobe-fonts/source-code-pro` release 分支 `LICENSE.md`；KOL 检出内 `addons/gut/source_code_pro.fnt` 文件本体无版权串，特此注明取证来源 |

GUT 的 MIT 全文见 KOL `addons/gut/LICENSE.md`；Anonymous Pro 的 OFL 1.1
全文见 KOL `addons/gut/fonts/OFL.txt`；其余三款的 OFL 1.1 为同一许可证
文本（SIL Open Font License Version 1.1）。

## 内嵌产物 → KOL 检出内实际文件对照

`*.fontdata`（13 个，源资产均为 TTF/fnt 原文件）：

| 内嵌导入产物 | KOL 检出内源文件 |
| --- | --- |
| `AnonymousPro-{Bold,BoldItalic,Italic,Regular}.ttf-*.fontdata` | `addons/gut/fonts/AnonymousPro-{Bold,BoldItalic,Italic,Regular}.ttf` |
| `CourierPrime-{Bold,BoldItalic,Italic,Regular}.ttf-*.fontdata` | `addons/gut/fonts/CourierPrime-{Bold,BoldItalic,Italic,Regular}.ttf` |
| `LobsterTwo-{Bold,BoldItalic,Italic,Regular}.ttf-*.fontdata` | `addons/gut/fonts/LobsterTwo-{Bold,BoldItalic,Italic,Regular}.ttf` |
| `source_code_pro.fnt-*.fontdata` | `addons/gut/source_code_pro.fnt` |

`*.ctex`（15 个，源资产均为图标）：

| 内嵌导入产物 | KOL 检出内源文件 |
| --- | --- |
| `GutIconV2_base.png-*.ctex` | `addons/gut/images/GutIconV2_base.png` |
| `GutIconV2_no_shine.png-*.ctex` | `addons/gut/images/GutIconV2_no_shine.png` |
| `icon.png-*.ctex` | `addons/gut/icon.png` |
| `arrow.png-*.ctex` | `addons/gut/gui/arrow.png` |
| `play.png-*.ctex` | `addons/gut/gui/play.png` |
| `eyey.png-*.ctex` | `addons/gut/images/eyey.png` |
| `green.png-*.ctex` | `addons/gut/images/green.png` |
| `red.png-*.ctex` | `addons/gut/images/red.png` |
| `yellow.png-*.ctex` | `addons/gut/images/yellow.png` |
| `Folder.svg-*.ctex` | `addons/gut/images/Folder.svg` |
| `Script.svg-*.ctex` | `addons/gut/images/Script.svg` |
| `HSplitContainer.svg-*.ctex`（含 `.editor.ctex` 与 `.editor.meta` 两个派生条目） | `addons/gut/images/HSplitContainer.svg` |
| `VSplitContainer.svg-*.ctex`（含 `.editor.ctex` 与 `.editor.meta` 两个派生条目） | `addons/gut/images/VSplitContainer.svg` |

说明：`.editor.*` 派生条目计入上面 15 个 `.ctex` 的口径内（imported 目录
下 15 个 `.ctex` 后缀条目逐一对账）。

## 重录记录

- 2026-12-06，SEE-1705 M7：`template.json` 与三份 `case_<x>/manifest.json` 在回放
  接缝三项收口之后重录，四个文件同一提交 `6baee95` 入库。来源提交 `fdb5004`，
  Godot `4.6.2.stable.official.71f334935`（Linux 原生引擎，用例件的 `binary_kind`
  为 `linux`），GUT 9.6.0，生成命令
  `python3 tests/integration/record_c3r6_replay.py --case all`。
- 相对基点 `ff8623f` 的旧件：三份用例件的条目数与站点序不变（27 / 51 / 37 条），
  `out` / `err` 文本零差异；差异只有 `registries` 站点的签名（空 `{}` 换成真实
  签名）与来源提交号（`25e6e13` → `fdb5004`）。
- 内嵌产物按新件重量（实测，2026-12-06：解码 `template_snapshot` 里全部
  `___B64___` 条目后按后缀归类）：`.godot/imported/` 下 `.fontdata` 13 个、
  875,323 字节，`.ctex` 15 个、121,264 字节，合计 28 个文件、996,587 字节，与
  旧件逐项相同；上面两张对照表的条目名（去掉哈希段）逐条对得上。
- 模板件 `gqt-prewarm/proof.json` 的引擎命令字段，由上一版的符号链接路径变成
  解析后的路径；是同一个二进制（`launcher_sha256` 相同，QA 复核的结论），属
  来源身份，不是内容漂移。

- 2026-12-06，SEE-1706 M8（QA 返修 D1）：`template.json` 与三份
  `case_<x>/manifest.json` 在宿主 GDScript 新增测试级计数段（`47342d3`）
  与腿级 `timeout` 字段（本轮返修）之后重录，四个文件同一提交入库。生成命令
  `python3 tests/integration/record_c3r6_replay.py --case all`，Godot
  `4.6.2.stable.official.71f334935`（Linux 原生引擎），GUT 9.6.0。
- 差异账（相对 M7 的 `6baee95` 重录件）：
  - 三份用例件的条目数与站点序不变（27 / 51 / 37 条）；
  - 每条腿记录的 `result` 新增 `timeout` 字段（本轮返修的
    `WorkerLegResult.timeout`）与四个宿主计数字段
    `test_ran_count` / `test_pass_count` / `test_fail_count` /
    `test_pending_count`（`47342d3` 的宿主计数段）——旧件零命中，新件逐条
    命中，是本次重录的可归因差异；
  - 其余差异（payload 里的对象实例 ID 类键值、模板快照的导入产物
    sha256）是**运行期非确定值**：同一代码连续录两次，21 / 41 / 23 条与
    模板件同样互不相同；比较侧由回放接缝归一化（重录后
    `test_c3r6_replay_rerecord_matches_stored` 三例本地真机通过）。
  - `semantic_digest` 与 `provenance`（来源提交号）随重录更新。
- 接缝清单 `SEAM_TARGETS` 未改（只改录制内容）。

- 2026-12-11，SEE-1733 ①g 第二轮（QA 第一轮 DEF-1 返修）：`template.json` 与三份
  `case_<x>/manifest.json` 在 J-R1 地图落键收口（报错面落键改到
  `arms.gut_full.gut_errors`，空面写 `{}`）与臂级中间键 `gut_errors_map` 清理之后
  （该两键已于 2026-12-12 §SPEC-029 随「报错也算击杀」整套恢复而删除，见下）
  重录，四个文件同一提交入库。生成命令
  `python3 tests/integration/record_c3r6_replay.py --case all`，Godot
  `4.6.2.stable.official.71f334935`（Linux 原生引擎），GUT 9.6.0，来源提交
  `0192846`。
- 键级对照账（基点 `6eee0fa` vs 返修头，模板产物
  `.qa-cache/attribution-map.json`）：顶层键零差异；`arms.gut_full` 差异两键——
  `gut_errors`（J-R1 收口的正式报错面落键，空面写 `{}`；2026-12-12 已删除）与
  `gut_errors_map`（J-R1 的臂级读侧中间键；2026-12-12 已删除）。
- 差异账：三份用例件的条目数与站点序不变（27 / 51 / 37）；
  `template_fingerprint` 的 `.qa-cache/attribution-map.json` 条目更新（旧
  `23a85f7a…` → 新值，内容差异 = 上述两键）；`base_counts`（19 / 12 / 7 / 0）
  三 case 不变。
- **遗留（停手登记）**：case_e 重放比对仍剩 `semantic_digest` 漂移——首个差异
  条目的差异字段为 `result.timings.gut_ms` / `reload_ms`（K-1 落地新增的运行期
  计时字段，每次运行必然不同），未进回放接缝的归一化名单。按「重录不得改写
  录制件的判红规则与比对逻辑」约束停手：修复方向是回放接缝归一化名单补
  K 落地新增的运行期字段（或录制侧剥离计时字段），留待裁定后处理；
  case_b / case_d 重放比对已转绿。

- 2026-12-12，SEE-1738 §SPEC-029（Owner 裁定「报错也算击杀」整套拿掉、恢复原
  实现）：三份 `case_<x>/manifest.json` 删除 worker_leg 记录的 `gut_errors` 键与
  case_e 输出段的 `GQT_GUT_ERRORS []` 行，`template.json` 的
  `.qa-cache/attribution-map.json` 快照删除 `arms.gut_full.gut_errors` 键；
  `semantic_digest`、`snapshot_content_sha256`、`template_fingerprint` 按改后
  内容重算（判红规则与比对逻辑未改）。G、A、K、H 带进来的字段
  （`gut_diagnostics` / `scripts_dropped` / `wait_s` / resume-v2 条目）原样保留。

## 未重录的派生更新

- 2026-12-15，SEE-1751：本次**未重录**。`template_fingerprint` 将
  `.qa-cache/attribution-map.json` 的 `report_recipe_hash` 纳入挥发键后，
  仅按新口径重算四个 JSON 中受影响的派生指纹与 `semantic_digest`，随修复提交
  `cabb514` 入库；`template_snapshot` 内嵌 map 的 `report_recipe_hash` 字节未改。
  - `template.json`：仅 `template_fingerprint` 的
    `.qa-cache/attribution-map.json` 条目由 `23a85f7a…` 变为 `a8029a93…`。
  - 三份用例件：同一地图指纹同步更新；`semantic_digest` 分别为 case_b
    `0bfcd6e5…` → `f3dfc930…`、case_d `94d0492b…` → `7c9b81ff…`、case_e
    `e122a6cc…` → `ce494bcd…`。
  - `template_snapshot`、`snapshot_content_sha256`、`entries`、`base_counts` 与
    `provenance` 均不变；场景步骤与接缝清单未改，`report_recipe_hash` 以外的
    语义字段仍参与指纹，快照全文自检及 Godot / GUT 版本比对不变。

- 2026-12-22，SEE-1771 r6（终审返修第 5 项）：`template.json` 与三份
  `case_<x>/manifest.json` 在地图域独立化（attrmap/ 新域、地图正门
  `map_generate.measure_map_doc`、run 侧零续新结构化、prefilter 链归位
  `mutation/prefilter.py`、私有名全面转正）之后重录，四个文件同一提交
  入库。生成命令 `python3 tests/integration/record_c3r6_replay.py
  --case all`，Godot `4.6.2.stable.official.71f334935`（Linux 原生引擎，
  `/home/jerry/gqt-probe-bin/godot`），GUT 9.6.0
  （`GQT_FORMS_GUT_DIR=/home/jerry/tools/godot-mcp/tests/gd/addons/gut`），
  `GQT_GLOBAL_GODOT_SLOTS=2` 串行独占，来源提交 `cee24ee8`（录制在仓内
  检出执行，`provenance.gqt_commit` 为真实提交号，不再是 QA 沙盒的
  `unknown`）。
- 差异账：三份用例件的条目数与站点序不变（27 / 51 / 37）；`base_counts`
  （19 / 12 / 7 / 0）三 case 不变；case_data 全部落在原断言面（case_b
  entry red + `res://tests/test_new_red_cov.gd` + marked 3/3；case_d
  inc==full 且 killed/survived 双侧在场；case_e line⊆full、killed 一致、
  无 mismatch）——与 Revy QA 沙盒重录件逐项同值。
- 恢复面：`test_c3r6_fakekill_see1631.py` 粘回 case_b/case_d/case_e 三条
  改录制回放用例（基点 `5de854fa` 用例体逐字；三条真机用例
  `test_r6_removal_updates_table` / `test_r7_case_g_passing_test_green_in_
  table` / `test_r9_delete_csv_content_renews` 此前一直在树，未删）；
  `test_c3r6_replay_rerecord_pending.py` 空壳（L8）删除。
- **遗留（停手登记，与 SEE-1733 K-1 同类）**：`matches_stored` 重录比对
  三例仍被预存在归一化缺口阻断——捕获 `out` 内 `res://.gqt_beacon_host_
  <PID>.gd`（PID 随机）未进回放接缝归一化名单，同代码连录两次
  `semantic_digest` 必漂移。已登记 pending-decisions **D-001** 待 Owner
  裁决（Atlas 终审裁定不纳入本返修包），修复方向：接缝归一化名单补
  `\.gqt_beacon_host_\d+\.gd` 模式。

- 2026-12-22，SEE-1771 §SPEC-004（M3 / D-001，Owner 裁决并入）：回放接缝
  归一化补两类 PID 宿主脚本路径——`.gqt_beacon_host_<PID>.gd` 与
  `.gqt_direct_host_<PID>.gd` 的数字 PID 段统一占位化（`replay_seam.
  _HOST_SCRIPT_RE` → `.gqt_<kind>_host_{PID}.gd`；根因：冷直驱 backtrace
  把宿主脚本 res:// 路径写进捕获 `out`，PID 逐 run 不同——case_b/case_d
  由 beacon 形态触发，case_e 直驱路径另由 direct_host 形态触发）。四件
  按新口径重录，生成命令 `python3 tests/integration/record_c3r6_replay.py
  --case all`，Godot `4.6.2.stable.official.71f334935`（Linux 原生引擎），
  GUT 9.6.0（`GQT_FORMS_GUT_DIR` 指 godot-mcp 检出），`GQT_GLOBAL_GODOT_
  SLOTS=2` 串行独占，来源提交 `9a20f7ca`（`gqt_commit` 同值）。
- 差异账（相对 r6 记录的 `cee24ee8` 件）：条目数与站点序不变
  （27 / 51 / 37）；`base_counts`（19 / 12 / 7 / 0）与 case_data 原断言面
  不变；唯一语义差异 = 捕获 `out` 中宿主脚本 PID 段占位化（beacon
  3/6/3 处 + case_e 直驱 direct_host 2 行×3 处）；`semantic_digest` 更新为
  case_b `ac4f34d6…`、case_d `1de92c49…`、case_e `00d18f47…`。
- 背书闭环：`pytest tests/unit/test_c3r6_replay_rerecord_see1695.py
  -m real_godot`（真机 Godot 4.6.2 + GUT 9.6.0）三例 `matches_stored`
  全部通过（exit 0，3 passed）——上文两处「遗留（停手登记）」的 M3
  归一化缺口（SEE-1733 K-1 timings 与本次 beacon/direct host PID）至此
  全部关闭；既有 timings/路径/slot/uuid 归一化零回退（`test_see1705_
  seam_closures.py` 原例全绿 + 新增正负例钉同代码不同 PID 同摘要、
  非挥发性变化仍漂移）。

- 2026-12-23，SEE-1782 §SPEC-004（D-006，Owner 裁决
  `re-record-kol-gut`，作答评论 `01a2a047-96ae-7007-b1fb-c68c39b6aa5f`）：
  golden 的 GUT 源切回与 CI 真机门（`ci-realmachine.yml`）同源的 KOL
  `addons/gut`（GUT 9.6.0，含 26 个受控 `.import`；只读引用），四件
  按新口径重录并同一提交入库。生成命令 `python3
  tests/integration/record_c3r6_replay.py --case all`，Godot
  `4.6.2.stable.official.71f334935`（Linux 原生引擎），GUT 9.6.0
  （`GQT_FORMS_GUT_DIR` 指 KOL 检出 `addons/gut`），`GQT_GLOBAL_GODOT_
  SLOTS=2` 串行独占 + 隔离 HOME/XDG/TMPDIR，来源提交 `9dbc4041`
  （`gqt_commit` 同值；该头已含 H-1 接缝两阶段安装修复，
  `replay_seam.py` 本轮零改动）。
- 差异账（相对上一版 `9a20f7ca` 件，由脚本对前后 JSON 逐字段实算）：
  - 条目数与站点计数逐 case 零差量：case_b 27（measurement_gut 4 /
    attr_merged 1 / registries 1 / worker_leg 20 / mutation_cold_gut
    1）、case_d 51（attr_merged 2 / hits_merged 1）、case_e 37
    （attr_merged 0）——与 master golden（`5de854fa` 件）完全一致；
    `base_counts`（19 / 12 / 7 / 0）与 case_data 原断言面不变。
  - `semantic_digest`：case_b `ac4f34d6…` → `f3dfc930…`、case_d
    `1de92c49…` → `7c9b81ff…`、case_e `00d18f47…` → `ce494bcd…`
    ——新值与 master golden（`5de854fa` 件）逐字节一致。
  - 差异归因（两因素）：
    ① **GUT 源 godot-mcp → KOL**：旧件 `measurement_gut.err` 内 3 段
    GUT GUI 资源 `invalid UID` WARNING + GDScript backtrace
    （godot-mcp GUT 缺 `.import`，字体/场景按文本路径回退加载所致）
    全部消失（新件 err 为空，`out`/`rc`/`sig` 不变）；`mutation_cold_
    gut.out` 尾部 21 行同族 WARNING 随之消失——其 backtrace 帧正是
    M3 占位化的宿主脚本 `res://.gqt_beacon_host_{PID}.gd:25`
    （case_b/case_d）与 `_gqt_verify_scripts
    (res://.gqt_direct_host_{PID}.gd:111)`（case_e），故宿主脚本占位
    计数 beacon 3/6/3、direct 0/6 → 全部归零（M3 归一化规则保留，
    仅该告警面不再触发）。
    ② **接缝两阶段安装修复（`9dbc4041`）**：本次为修复后接缝上的
    首次正式录制，`attr_merged` 不再被嵌套包装重复记录（H-1 的
    27→28 根因）；新旧件 `attr_merged`/`registries` payload 经
    pid-秩归一化逐值相等，归属/注册表语义零漂移。
  - 挥发面（不进语义摘要）：`worker_leg.result.timings`
    （gut_ms/reload_ms）逐腿不同；`template_snapshot` 键集 127→131
    （+4 = HSplit/VSplitContainer 的 editor `.ctex/.meta` 导入产物，
    KOL GUT 携带；`gqt-mutation-resume-v2` 目录哈希随录制临时根成对
    增删）、6 个挥发键值更新（`uid_cache.bin`、`filesystem_cache10`、
    `attribution-map.json`、prewarm `proof.json` 等）；
    `snapshot_content_sha256` 随快照全文重算；
    `template_fingerprint` 31 键零差量（挥发键不在指纹内）。
  - `provenance`：godot/gut 版本与 `binary_kind` 不变；`gqt_commit`
    `9a20f7ca` → `9dbc4041`。
- 背书闭环：真机 Godot 4.6.2 + KOL GUT 9.6.0 下三条 `matches_stored`
  全部通过（exit 0，3 passed）；另以交付头 `git archive` 全新 `/tmp`
  副本复跑三条全过；官方 `isolation_runner standalone` 全量真机
  70 条 exit 0 / failed 0；全量快车道 5725 passed / 4 skipped
  exit 0（详见 SEE-1782 交付说明的 `--json-report` 台账）。

- 2026-12-25，SEE-1813 §SPEC-019（D-016 重录批准 + D-017 口径 +
  §SPEC-021 DEF-11 输入超集收紧落地后）：`template.json` 与三份
  `case_<x>/manifest.json` 在账本域落地（§SPEC-001～010）、运行期产物
  快照/指纹口径（D-017：隔离槽/备份目录不进快照；账本目录与耗时缓存
  进快照不进指纹）、回放账本工具链对齐（§SPEC-018 测试支撑）与 GUT
  本体退出输入超集（§SPEC-021）之后重录，四个文件与 `PROVENANCE.md`
  本条同一提交入库。生成命令 `python3 tests/integration/record_c3r6_
  replay.py --case all`，Godot `4.6.2.stable.official.71f334935`
  （Linux 原生引擎），GUT 9.6.0（`GQT_FORMS_GUT_DIR` 指 KOL 检出
  `addons/gut`，树哈希 `3ece5641…8788`），`GQT_GLOBAL_GODOT_SLOTS=2`
  串行独占 + 隔离 HOME/XDG/TMPDIR，来源提交 `06ec82ee`（`gqt_commit`
  同值；真机 `matches_stored` 三例背书按派单在本提交推送后执行，结果
  见 SEE-1813 第 4 次派单汇报）。
- 差异账（相对 `9dbc4041` 件，脚本对前后 JSON 逐字段实算）：
  - 条目数与站点计数：case_b 27 零差量（measurement_gut 4 /
    attr_merged 1 / registries 1 / worker_leg 20 / mutation_cold_gut
    1）；case_d 51→46（DEF-8 落地：第二相 5 条引擎重建条目
    `measurement_gut`×2 / `hits_merged` / `attr_merged` / `registries`
    在账本读门 + 补导出新设计下不再发生，`worker_leg` 40 零差量，
    `mutation_cold_gut` 2 零差量）；case_e 37 零差量。
    `base_counts`（19 / 12 / 7 / 0）三 case 不变；case_data 原断言面
    三案与旧件逐字段相同（case_b entry red + 完整 script + marked
    3/3；case_d inc==full 且 killed/survived 双侧在场；case_e
    line⊆full、killed 一致、无 mismatch）。
  - `semantic_digest`：case_b `f3dfc930…` → `91b23c44…`、case_d
    `7c9b81ff…` → `496c7151…`、case_e `ce494bcd…` → `c14e1837…`
    （case_d 的摘要变化即上条 5 条站点差量；case_b/case_e 的摘要变化
    来自账本对象与耗时摘要进快照后的 `snapshot_content_sha256` 链路
    字段，归一化条目与存档逐条相同）。
  - 模板快照 131→137 键（+6 = 账本目录 5 键 `heads.json` +
    4 个对象、耗时缓存 1 键；`gqt-mutation-resume-v2` 目录哈希随录制
    临时根成对增删 19）；快照/指纹口径按 D-017：隔离槽与备份目录不进
    快照，账本与耗时缓存进快照不进指纹；`template_fingerprint` 31 键
    零差量（唯一内容更新 = `.qa-cache/attribution-map.json` 条目）；
    `content_classes` 增 `.qa-cache/ledger-v1/` 与
    `.qa-cache/attr-durations-latest.json` 两类。
  - 账本输入审计（§SPEC-021 生效证据）：4 条记录的 `input_files` 各为
    `decl_deps` + `src/calc_sign.gd` + 对应 `tests/test_*.gd`，零
    `addons/gut/` 输入，全部输入 ∈ 快照键集。
  - `provenance`：godot/gut 版本与 `binary_kind` 不变；`gqt_commit`
    `9dbc4041` → `06ec82ee`。

## SEE-1807 B08-3a（2027-01-02）：门面切原生闭环后的原生腿正式重录

- **重录依据**：`map_contract.refresh` 本批由旧建图阶梯改为薄委托账本原生
  续新闭环（`ledger_entry.refresh_ledger`），暖图测量腿改走
  `LedgerLegRunner.measure_gut_instrumented` / `measure_gut_uninstrumented` /
  `measure_gherkin`，不再经旧 `shadowio._run_one_gut` 与 `attr_merged`/
  `registries` 内层读接口。按 Leader 与 Owner 裁定原则（真实账本单一事实源、
  回放不空转、重录仅限测试回放 manifest 且完整性断言不放宽），在隔离环境
  用仓内官方录制工具正式录制一次（1 次，未超 2 次上限）。
- **录制命令**（隔离 hermetic Python 3.12 与真实引擎 `GQT_GODOT_BIN`，输出到
  `/tmp` 全新目录后复制 manifest/template 入本目录）：
  `python3 tests/integration/record_c3r6_replay.py --case all --out /tmp/b083a_rec_r1 --diff-account /tmp/b083a_rec_r1_diff.md`
  （退出码 `0`，耗时 `262.1s`，录制日期 `2027-01-02`）。
- **接缝扩展与匹配方式**：`tests/support/replay_seam.py` 新增
  `LedgerLegRunner` 三个公开方法拦截站点 `ledger_gut_inst` /
  `ledger_gut_uninst` / `ledger_gh`；腿内 shadowio 内层读调用不重复入清单
  （线程局部深度防并发腿互抑）；CSV 日志文件内容随腿条目落盘并在消费时还原。
  回放沿用并实测 `site` 内按归一 `sig` 的多重集匹配（并发宽度 `workers`/`shards`
  对称剔除出匹配键，目标脚本/feature/插桩文件集与 `timeout_s` 全保留）；
  `__exit__` 零未消费完整性断言与 `data == manifest["case_data"]` 原断言逐字未改。
- **前后条目数与站点差量**（`case_b` 27→23、`case_d` 46→45、`case_e` 37→39）：
  - `case_b`：旧 `measurement_gut` 4、`attr_merged` 1、`registries` 1 退场；
    新 `ledger_gut_uninst` 1 + `ledger_gut_inst` 1 进场；`worker_leg` 20、
    `mutation_cold_gut` 1 不变。
  - `case_d`：旧 `measurement_gut` 2、`attr_merged` 1、`registries` 1 退场；
    新 `ledger_gut_inst` 2 + `ledger_gut_uninst` 1 进场；`worker_leg` 40、
    `mutation_cold_gut` 2 不变。
  - `case_e`：新增 `ledger_gut_inst` 2（两次 mutation 各自原生暖腿）；
    `worker_leg` 35、`mutation_cold_gut` 2 不变，其余站点 0。
  - `semantic_digest`：case_b `91b23c440c96` → `2f7d3feaefcb`、case_d
    `496c7151f5f5` → `dbb901c04df2`、case_e `c14e1837980c` → `589ef377ac7d`。
- **判定与原业务断言核对（原生录制侧实测）**：引擎 `4.6.2.stable.official.71f334935`
  与 `binary_kind` 不变；`case_b` `entry.verdict=red`、`script` 完整
  `res://tests/test_new_red_cov.gd`、`counts == base_counts`（19/12/7/0）、
  `marked="3/3"`；`case_d` `mixed_pass={"verdict":"green"}`、`mixed_fail.verdict=red`
  且 `inc_counts == full_counts`（19/15/4/0，`killed`/`survived` 双侧在场）；
  `case_e` `line_counts.mutants=14 <= 19`、`killed=12 == 12 > 0`、两 mismatch
  旗标均 `False`。回放完整性负控见 `tests/unit/test_see1807_b083_replay.py`。
