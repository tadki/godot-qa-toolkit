# SEE-1684 探索报告 D：M1 / M2 / M3 移交事项的原始证据（只读）

- 来源：Leader 读取 SEE-1658、SEE-1663（M1）、SEE-1674（M2）、SEE-1679（M3）的 description 与评论线程、M1 文档轮的验证记录附件。
- 零实跑。引用的评论 id 可在对应 issue 上回读。

## 1. 规则定义（SEE-1658「规则定义」）

**原子化 A1–A7**

| 规则 | 内容 |
| --- | --- |
| A1 登记 | 带 `real_godot` marker 且开 `--strict-markers`；不得有引擎可用性 skip，不得自带探测（M1 已完成） |
| A2 夹具 | 非 function 作用域的夹具只出自只读白名单（只读模板工厂 + 框架自带夹具） |
| A3 写入 | 对只读模板零写入；克隆一律真拷贝 |
| A4 环境 | 用例前后 `GQT_*` 环境键集合与值一致，登记的产品模块全局回到默认值 |
| A5 拉起 | 每次引擎拉起都归属当前用例 |
| A6 顺序 | 单跑、任意序、全量，红集一致 |
| A7 负对照 | 门能被一条故意污染的用例弄红 |

**静态 lint**：S3 真机用例的非 function 夹具必须在只读白名单（AST 一层）；S5 真机文件不得直接 `subprocess` 拉引擎。

**运行态门 G1–G6**

| 门 | 内容 |
| --- | --- |
| G1 standalone | 逐文件单跑，红集为空，每条用例的引擎账大于 0 |
| G2 order | 正序与逆序各两轮，逐 nodeid 红集一致 |
| G3 selftest | 污染用例加受害用例：单跑绿、合跑红、中性化后恢复绿 |
| G4 | 只读模板运行前后快照一致 |
| G5 | 环境与全局零泄漏 |
| G6 | 每次引擎调用都由统一模块发起并归属当前用例（归 M7） |

## 2. 只读模板的定案要点（SEE-1658 方案要点与裁定）

- 原子化：只读模板（预导入一次，含 `.godot`）+ 每条用例真拷贝克隆。硬链接克隆会污染模板，禁用。
- 隔离性能对照的实测（`SEE1658-iso-ab-probe.py`、`SEE1658-iso-ab-unit.json`，在 SEE-1658）：模板本体 15 个文件、5KB；已导入模板 490 个文件、6.0MB；真拷贝约 0.044 秒/次；不带已导入的 `.godot` 时每条用例要重新导入约 4.9 秒。
- 风险登记：若实测 `.godot` 含绝对路径不可迁移，则退化为每副本预热一次。

## 3. M1 移交给 M4 的事项（SEE-1663「留给后续 milestone 的发现」）

1. env 工厂不带参数时，各调用方共用同一个 HOME 目录。M4 改成每条用例独立。
2. S7 仍按字面匹配，`os.environ.copy()`、`{**os.environ}` 这类语义等价变体不在内，留给 M4。
   - M1 QA 最终头回归的 R3-3（评论 `01a22eb2-5de6-7e37-a36a-903c6be241ac`）：「S7 门存在语义等价绕避缺口——`{**os.environ}`、`os.environ.copy()`、`env = os.environ` 推导式等自然惯用法可逃逸该门（执行者1 注入实测 lint 全绿）；description 已登记同款遗留归 M4，本轮独立探针再次证实缺口真实存在，建议 M4 优先处理。」
3. 同一进程里先跑某些测试会泄漏状态，运行态门要覆盖这一类。
   - M1 修复轮交付（Bachi，评论 `01a22de5-1b11-7961-ba4d-84d0b2ddca0d`）的失败命令第 3 条原文：「A 形态 rr2 首跑 → rc=1：`AssertionError: ... baseline_source=map: production content drift — ['added:data/i18n.text.translation-X6NGlo', ...]`（同块先行变异测试状态泄漏；拆 rr2a/rr2b 两子块后均 rc=0）」。形态是：同进程里先跑的用例改了共享状态，后跑的用例把它当成生产内容漂移。
4. 7 个真机测试文件里有 9 行注释还写着旧的「无真机就 skip」语义，行为已经正确。清单在 M1 文档轮的验证记录 `SEE1663-doc-verify.md` 第 76 行（评论 `01a22ee4-cefe-7ac0-aad1-ffa12dbf41c2` 的附件）：`test_see1550_worker_battery.py:9`、`test_see1606_p2r1_d2_battery.py:9`、`test_see1654_gherkin_leg_success_pin.py:19`、`test_see1654_mutation_hardening_pin.py:14,70`、`test_c3r24_identity_lanes_see1651.py:19,351`、`test_c3r25_return_items_see1651.py:22`、`test_c3r26_return_items_see1651.py:16`。

M1 另有两条与 M4 相关的教训：

- D1（HIGH）：M1 第一步改写 `tests/bdd/test_see1550_forms.py` 时丢了 `forms_project` 上方的 `@pytest.fixture(scope="session")`，整个 `tests/` 的 fixture 数从 117 变成 116，真机组 50 条里 41 过 9 红；Leader 两轮 diff 复核都没发现，QA 的结构扫描才发现。
- 真机批最长 447 秒，逼近单次前台命令的上限，后续要拆批。

## 4. M2 的相关事实（SEE-1674）

- `MARKED_COUNT_PIN` 由 50 改为 52（cap60 目录面真机两例）。
- M2 在 tidy 阶段登记并小修了一处测试顺序依赖：按文件大小轮转分 8 组运行时，`test_see1606_p2_baseline_filter.py::TestExplicitBreak::test_dirty_baseline_aborts_before_any_mutant_gut` 因 `test_c3_integration_see1631.py::test_r9_env_switches_restored_after_serial_mutation` 经 `_run_mutation_serial` 改了模块级 `_BASELINE_BREAK_TRIGGER` 未还原而失败。证据包 `SEE1674-leader-review-r3-orderdep.tar.gz` 与 `SEE1674-orderdep-fix-evidence.tar.gz`（在 SEE-1674 的派单线程上）。
- M1 留下的可复用脚本在 `SEE1658-f3-scripts-v2.tar.gz`（SEE-1663）：记账 shim `godot`（必须带 `#exec` 行，否则 `inject._kind_of_executable` 会把 wrapper 判成 win64）、账本分类器 `classify_ledger.py` 等。

## 5. M3 之后的事实（SEE-1679）

- master 头 `a647af7`；三向收集 3995 / 52 / 3995；快车道 coverage 93.9158%；CRAP high-risk 27 条；radon cc>15 共 10 条、max 26。
- M3 留下的 6 个旧位置转发模块按 Owner 裁决暂时保留（SEE-1679 账本 D-003）。
- KOL 真副本的归因地图不是逐字节可复现的，跨臂比对时以同树 A/A 为噪声带（M4 只读 KOL 作参考，不做 KOL 产物比对）。
