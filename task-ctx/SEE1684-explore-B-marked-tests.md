# SEE-1684 探索报告 B：gqt 真机测试文件与夹具现状（只读）

- 来源：Phase 1 只读探索（并行子代理产出，Leader 未逐条复核；标注 ★ 的条目 Leader 另行核实）。
- 对象：`godot-qa-toolkit` 分支 `shared/SEE-1684`，头 `a647af7`（等于 master）。
- 计数来自 AST，未跑 `--collect-only`；零实跑、仓库零改动。下文 U=`tests/unit/`，B=`tests/bdd/`。

## 1. 清单：17 个文件，unit 43 + bdd 9 = 52

整文件标记（模块级 `pytestmark`，3 个）：B/test_see1550_forms.py:34（9 个场景，`features/see1550_forms.feature:6-48`）；U/test_see1550_worker_battery.py:26（1 函数 × 3 参数 = 3）；U/test_see1606_p2r1_d2_battery.py:21（7）。

逐用例装饰器（14 个，全部与未标记用例混在同一文件）：

| 文件（U/ 下） | 标记用例行 | 同文件未标记函数 |
| --- | --- | --- |
| test_c3_integration_see1631.py | 135、204、373 | 25 |
| test_c3r13_map_source_entries.py | 203、218 | 2 |
| test_c3r14_qa_defects.py | 519 | 17 |
| test_c3r21_d2_same_basename_build_see1645.py | 90、115 | 0 |
| test_c3r23_same_name_increment_see1648.py | 225 | 7 |
| test_c3r24_identity_lanes_see1651.py | 354、399、430、458、486 | 12 |
| test_c3r25_return_items_see1651.py | 99、250 | 6 |
| test_c3r26_return_items_see1651.py | 81、213 | 4 |
| test_c3r6_fakekill_see1631.py | 196–377，共 9 | 1 |
| test_see1654_gherkin_leg_success_pin.py | 122 | 2 |
| test_see1654_mutation_hardening_pin.py | 143 | 4 |
| test_see1674_cap60.py | 397、406（类级标记 :395） | 10 |
| test_spec052_test_lane_see1656.py | 209 | 5 |
| test_spec053_gut_dirs_res_form_see1656.py | 200 | 5 |

## 2. 非 function 夹具：6 个，5 个文件 ★

`tests/support/` 与 `real_godot_fixtures.py` 里没有夹具。

| 夹具 | scope | 做什么 | 共享的可变对象 |
| --- | --- | --- | --- |
| `forms_project` B/test_see1550_forms.py:41 | session | 拷模板 + GUT，导入一次 | 9 个场景在同一项目上原地跑 `run_mutation` |
| `battery_project` U/test_see1550_worker_battery.py:42 | module | 同上 | 3 个参数用例共用 |
| `d2_project` U/test_see1606_p2r1_d2_battery.py:89（`_build_project` :58） | module | 模板 + 脚本，导入一次 | 6 个用例共用；`_materialize` :79 逐条写入 `.gqt-attr-select/` |
| `h1_project` 同文件 :202 | module | 独立项目，导入一次 | 1 个用例（:204 写明不与 D1/D2 共享） |
| `map_source_project` U/test_c3r13_map_source_entries.py:106 | module | 从零建项目，自带 `home_root`，导入一次 | 2 个用例原地覆写 csv |
| `r6_project` U/test_c3r6_fakekill_see1631.py:95 | module | 从零建项目，HOME 来自模块内 `_child_env` :58，导入并在夹具里跑一次基线 | 9 个用例原地增删测试文件、续新 |

另有 function 级 autouse 复位夹具：test_c3_integration_see1631.py:11、:38；d2_battery:34。

## 3. 直接 subprocess：12 个文件，不是 7 ★

issue 原文的「7」只数了不带别名的 `subprocess.X(`。另有 5 个文件用 `import subprocess as sp` / `_sp`，字面 grep 漏掉：c3_integration（:182、:247）、c3r21（:18）、see1654_mutation_hardening_pin（:45）、spec052（:214）、spec053（:206）。

拉引擎（`<godot> --headless --import`，引擎路径都取自 `require_real_godot()`）：

- 夹具内：forms:52、worker_battery:48、d2_battery:73/:228、c3r13:157、c3r6:146。
- 用例内：c3_integration:183/:248（env 走 `engine_subprocess_env(godot_bin=…)`）、c3r14:567、spec052:221、spec053:213。
- helper 内：c3r21:78、see1654_mutation:101、cap60:359；support 里 map_builders.py:28、real_godot.py:32（`--version` 探测）。

不拉引擎（S5 不应误报）：

- c3r14:316 起持锁占位进程（未标记用例）。
- c3r14:576、c3r6:32 起 `python -m godot_qa_toolkit.cli`。
- cap60:352/:381 是 `cp -a`；cap60:86/:289 取 `subprocess.Popen` 起 Python 假宿主（未标记用例）。

无直接 subprocess（经 `map_builders._build_map`）：c3r23、c3r24、c3r25、c3r26、see1654_gherkin_leg_success_pin。

## 4. 被测项目从哪来

- 模板 `tests/fixtures/see1550_forms`（15 个文件）拷到 tmp，每条用例一份：c3_integration（:148/:222/:392）、c3r21（:41）、see1654_mutation（:78）；经 `_build_same_name_project`（map_builders.py:54）的有 c3r23、c3r24 ×5、c3r25 ×2、c3r26 ×2、see1654_gherkin。
- 模板拷贝但共享：forms、worker_battery、d2_battery。
- 从零建、模块共享：c3r13、c3r6。
- 从零建、每条用例一份：c3r14（:538）、cap60（:378）、spec052、spec053。
- 原地写只发生在共享夹具的项目上。仓内模板没人写，所有使用方都是 `shutil.copytree`（另有 3 个快车道文件也拷它）。
- `--import` 次数：共享的 6 次（forms 9 条用例 1 次、worker 3/1、d2 6/1 加 1/1、c3r13 2/1、c3r6 9/1）；每条用例自己导的 21 次，其中基于模板 16 次、从零建 5 次。c3_integration 的 d10 不直接导入，靠 `GQT_AUTO_IMPORT=1`。
- 导入前写文件：c3_integration、c3r21、d2_battery、`_build_same_name_project`。导入后改再续新：c3r13、c3r6、c3r23–26、see1654_gherkin、spec052/053。

## 5. 补丁点（真机车道：标记用例、其 helper 与夹具）

- 产品属性补丁只有 2 处：`mutation.directdrive.write_direct_cfg`（c3_integration:498）、`mutation.map_contract.refresh`（c3r13:179）。
- 不经 monkeypatch 的模块全局直写：`mutation.runner._BASELINE_RED_MAP = set()`（c3_integration:17、d2_battery:39）；`mutation.runner._FACE_SCRIPT_BY_BASENAME = {}`（c3_integration:18）。
- 环境变量写入全走 `monkeypatch.setenv`，键是 `GQT_GODOT_BIN`、`GQT_ATTRIBUTION_MAP_MODE`、`GQT_AUTO_IMPORT`、`GQT_MUTATION_BASELINE_SOURCE`、`GQT_MEASUREMENT_GHERKIN_DISABLED`（c3_integration:173-181、242-246、414-420；c3r13:25、47、170；c3r21:75-77；see1654_mutation:74-76；spec052:217-219；spec053:209-211；map_builders.py:25-27）。
- 同文件未标记用例另有 61 处补丁和 2 处手工全局写（spec053:111/117 的 `increment_runner._run_one_gut`、c3r14:347 的 `gdtoolkit_compat._WARMED`），不在真机车道，是 QA 的对照基线。
- 不复原的 `sys.path.insert`：c3_integration:153/224/394、c3r14:406/459/550、c3r21:45、map_builders.py:56、c3r6:107、c3r25:44、see1654_mutation:82、spec052:175。
- 测试文件里现有的手搓 env（S7 变体）：c3r6 `_child_env`:58-71（被 :109 使用，未标记用例 :74-91 钉着它）；`{**os.environ` 在 c3r6:77、cap60:92/:295；直读 `GQT_FORMS_GUT_DIR` 在 c3r14:556。
- support 签名：
  - real_godot.py：`real_godot_bin()`:23、`require_real_godot()`:41、`gut_addon_src()`:52、`require_gut_addon_src()`:65、`engine_subprocess_env(extra=None, home_root=None, keep_gqt_switches=False, godot_bin=None)`:74。
  - map_builders.py：`A_IDENT`:13、`B_IDENT`:14、`build_map(root, monkeypatch)`:18（别名 `_build_map`:39）、`_build_same_name_project(tmp_path)`:42。
  - real_godot_fixtures.py（9 行）只回导 `_gut_addon_src`、`_real_godot_bin`。
  - 其余四个模块非真机相关，只列签名、用途未展开：`canonical_report.FakeGodot`:12；`impl_test_filter._fixture_project`:13、`_feature_sha_1610`:28、`_write_line_map_1610`:40；`map_entry._run_cli`:12、`_bypass_entry_helpers`:21；`s63_lazy_baseline.project`:49、`_recipe`:75、`_targets`:84、`LazyScenarioGodot`:88、`_map_doc`:181、`CleanLazyGodot`:198。

## 6. 旧「无真机就 skip」注释：9 行 / 7 个文件 ★

都是 docstring 或注释，没有真的 skip 调用。

- U/test_see1550_worker_battery.py:9「环境守卫（CI 无引擎 → 模块级 skip，非红）与 forms BDD 同型。」
- U/test_see1606_p2r1_d2_battery.py:9「环境守卫与 see1550 worker battery 同型（无真实 Godot/GUT → skip）。」
- U/test_see1654_mutation_hardening_pin.py:14「…`_real_build_arm`；无真机/无 GUT addon 按仓库惯例 skip）」；:70「产物；无真机/无 GUT addon 按仓库惯例 skip。」
- U/test_c3r24_identity_lanes_see1651.py:19「按仓库既有惯例 skip。」；:351「真机段：…端到端（无真机 skip）」
- U/test_c3r25_return_items_see1651.py:22「…端到端成立，无真机按仓库惯例 skip。」
- U/test_c3r26_return_items_see1651.py:16「…真实 GUT 解析失败），无真机按仓库惯例 skip。」
- U/test_see1654_gherkin_leg_success_pin.py:19「heal 与全量一致）。无真机按仓库惯例 skip。」

## 对 M4 改造的风险观察

1. 14 个文件是混车道的：逐文件单跑与乱序门必须按 `-m real_godot` 选节点，整文件跑会带进 105 个快车道用例。
2. c3r6 天生顺序依赖 ★：case A / B 建文件，`test_r6_removal_updates_table`:237 删它们（新项目上是空过）；逆序时 case A 期望 `marked=="2/2"`（:210），而 case B 建的 `test_new_red_cov.gd` 还在；`_reset_increment_counter`:273 的 docstring 写着「被前面用例多次续新」。c3r13 两条用例也接着用对方产出的地图（:208、:223）。逆序门会先红。
3. `forms_project` 是 M1 D1 的出事点（曾丢 `@pytest.fixture(scope="session")`），改夹具时 9 个场景的注册不能丢。
4. 不带 `home_root` 的 `engine_subprocess_env()` 共用一个 HOME（cap60:377；c3_integration:185/:250 只传 `godot_bin`）★；另有 8 处导入不传 env，走当前进程的 HOME（forms:52、worker_battery:48、d2_battery:73/:228、c3r21:78、see1654_mutation:101、spec052:221、spec053:213、map_builders.py:28）。
5. S5 按字面匹配会漏 5 个别名文件、误伤 4 类不拉引擎的用法，需要解析别名并只认引擎 argv。
6. c3r6 的 `_child_env` 是测试文件里的 env 工厂（在 lint 的 `_S7_ALLOW_FILES` 白名单里 ★），换到 support 会改变未标记用例 :74-91 钉的东西。真机路径还大量 import `tests/unit` 下的 `attribution_fixtures`、`gherkin_fixtures`、`map_contract_fixtures`（17 个文件加 map_builders 共 47 行），模板工厂放进 `tests/support` 会反向依赖 `tests/unit`。
7. `real_godot_bin()` 每次调用都起一次 `--version`（无缓存 ★）：G1「每条用例引擎账大于 0」会记入这些探测，算不算要先定。
8. 未标记用例的 61 处补丁与 2 处手工全局写自 M1 起不与标记用例同批运行，G5 看不到它们；M4 的 diff 不应碰。

未核实：产品内部（`refresh`、`run_mutation`、自动导入）的引擎拉起次数。

## Leader 核实记录（2026-12-02，头 `a647af7`）

- ★ 第 2 节的 6 个夹具与所在 5 个文件：与 issue 原文「5 个含非 function 作用域的夹具」的口径差一个（`d2_project` 与 `h1_project` 同文件），以本报告逐个计为准。
- ★ 第 3 节：6 个标记文件里有 `import subprocess as _sp / sp`（c3_integration:182、:247；c3r21:18；see1654_mutation_hardening_pin:45；spec052:214；spec053:206；c3r14:526），字面计数漏掉它们。
- ★ 第 6 节：与 M1 文档轮验证记录 `SEE1663-doc-verify.md` 第 76 行的清单逐行一致。
- ★ 风险 2：`r6_project` 是 module 级夹具（:94-154），建项目、导入一次并跑一次基线；`test_r6_case_a…`（:195-210）与 `test_r6_case_b…`（:214-232）在同一项目上写不同文件，case A 断言 `marked == "2/2"` 依赖 case B 的文件不存在；`test_r6_removal_updates_table`（:236-244）用 `unlink(missing_ok=True)` 删这两个文件——在全新克隆上两个文件本就不存在，断言恒真。`map_source_project`（c3r13:105-159）同理被两条用例（:202-229）共用、原地覆写 csv。
- ★ 风险 4：`tests/support/real_godot.py:89-91`——`home_root` 为空时根固定为 `$(GQT_REALMACHINE_TMP 或 tempfile.gettempdir())/gqt-real-godot-home`，函数不返回根路径也不清理。
- ★ 风险 6：`tests/unit/test_atomization_lint_see1658.py:24-25` 的 `_S7_ALLOW_FILES` 含 `tests/unit/test_c3r6_fakekill_see1631.py`。
- ★ 风险 7：`tests/support/real_godot.py:23-38`，每次调用实跑 `--version`。
