# 测试侧约定：两条车道、静态 lint 与运行态门

本库自测（`tests/`）分两条车道：**快车道**不拉真引擎，默认命令只跑它；**真机组**
拉真实 Godot，必须显式选择。车道的实现是 `pyproject.toml`、`tests/conftest.py` 与
`tests/support/real_godot.py`；静态 lint 门的用例在
`tests/unit/test_atomization_lint_see1658.py` 与
`tests/unit/test_atomization_lint_rev15_see1658.py`（规则实现于
`tests/unit/lint_rules_see1658.py` 与 `tests/unit/lint_rules_see1658_s5_s7.py`），
运行态门在 `tests/ci/isolation_runner.py`。真机用例从 SEE-1684（M4）起统一采用
**只读模板 + 每条用例真拷贝**；SEE-1695（M5）起，原先要拉引擎的三条门槛用例改为
**录制回放**并归入快车道，录制件由真机上的重录比对背书。规则变了就同一 PR 改
代码和本文，两者不一致时以代码为准。

## 两条车道

| 车道 | 怎么选 | 用例 | 引擎 | 进 CI |
|---|---|---|---|---|
| 快车道 | 默认，`pytest tests/` | 未标记 `real_godot` 的全部用例，含录制回放用例 | conftest 注入的 stub，不拉真引擎 | 是，必需检查 |
| 真机组 | 显式，`pytest tests/ -m real_godot` | 带 `real_godot` marker 的用例，含重录比对 | 真实 Godot | 必需检查不跑；实验档跑，不拦截 |

- **默认只跑快车道。** 未传 `-m` 时选择式是 `not real_godot`；命令行传了 `-m`
  就以传入的为准。两组不相交，并集是全部用例。
- **归属看用例自己拉不拉引擎。** 录制回放用例回放的是真引擎的产物，自身零引擎，
  所以在快车道；给录制件背书的重录比对要在真机上重走场景，所以在真机组。
- **未标记用例强制走 stub。** conftest 的 autouse fixture 把 `GQT_GODOT_BIN` 钉到
  一个假二进制（`--version` 输出 `4.6.2-stable.official.stub`）。机器上装没装
  Godot，快车道结果都相同；需要真引擎的用例必须标 marker，否则拿到的是 stub。
- **marker 严格。** `addopts` 带 `--strict-markers`：未注册的 marker 让收集直接
  报错，不是告警。新 marker 先在 `tests/conftest.py` 的 `pytest_configure` 里登记。
- **真机组没有引擎是失败，不是 skip。** 用例经 `require_real_godot()` 取引擎，
  机器上没有真引擎时具名失败（`real godot binary unavailable`）。`tests/` 里不许
  写「引擎不可用就 skip」，也不许自带探测。
- **真机组的前置。** 机器装有 Godot（`GQT_GODOT_BIN`，或 `PATH` 上的 `godot`），
  并且找得到 GUT addon（`GQT_FORMS_GUT_DIR`，或默认的
  `~/tools/KingOfLikes-Godot/addons/gut`；以目录下有 `gut_cmdln.gd` 为准）。

截至 SEE-1695（M5，代码头 `cece5ad`），隔离 HOME / XDG / TMPDIR 的干净副本上
全量收集为 **4316 条**（实测）：快车道 **4261 条**，真机组 **55 条**、分布在
**19 个文件**。真机组的构成：M4 头是 52 条 / 17 个文件，其中 49 条 / 15 个文件是
M1 之前带引擎可用性门槛的用例；1 条 / 1 个文件（`test_c3r14_qa_defects.py`）
原先没有门槛却会触引擎，M1 给它补了 marker；2 条 / 1 个文件
（`test_see1674_cap60.py`）是 M2 新增的常驻目录面上限用例。此后 SEE-1691 增加
3 条 / 1 个文件（`tests/integration/test_see1691_mutation_e2e.py`）；M5 把
`test_c3r6_fakekill_see1631.py` 的 case_b / case_d / case_e 三条改为录制回放
（该文件 9 条 → 6 条），并新增重录比对 3 条 / 1 个文件
（`test_c3r6_replay_rerecord_see1695.py`），条数相抵，文件数 17 → 18 → 19。
钉死的只有真机组条数（见下文 S1）。快车道条数随宿主的收集条件略有出入，
两组数字都以三向收集对账为准。

## 常用命令

以下命令都在仓库根目录执行，`PYTHONPATH="$PWD/src"` 保证测的是当前这棵树。
`addopts` 已带 `-q`，命令行再传 `-q` 会叠成 `-qq`，末尾的统计行就没了。

```bash
# 快车道（默认）：不需要 Godot
PYTHONPATH="$PWD/src" python3 -m pytest tests/

# 真机组：单个文件，或整组
PYTHONPATH="$PWD/src" python3 -m pytest tests/unit/test_see1606_p2r1_d2_battery.py -m real_godot
PYTHONPATH="$PWD/src" python3 -m pytest tests/ -m real_godot

# 静态 lint 门单独跑（23 条，分两个文件）
PYTHONPATH="$PWD/src" python3 -m pytest tests/unit/test_atomization_lint_see1658.py \
  tests/unit/test_atomization_lint_rev15_see1658.py

# 录制回放三条，以及录制件的判红规则：快车道，不需要 Godot
PYTHONPATH="$PWD/src" python3 -m pytest tests/unit/test_c3r6_fakekill_see1631.py \
  -k "case_b or case_d or case_e"
PYTHONPATH="$PWD/src" python3 -m pytest tests/unit/test_c3r6_replay_rerecord_see1695.py \
  tests/unit/test_replay_seam_gates_see1695.py -m "not real_godot"

# 三向收集对账：前两行相加等于全部用例；第一行与第三行应相同
PYTHONPATH="$PWD/src" python3 -m pytest tests/ --collect-only -v | tail -1
PYTHONPATH="$PWD/src" python3 -m pytest tests/ -m real_godot --collect-only -v | tail -1
PYTHONPATH="$PWD/src" python3 -m pytest tests/ -m "not real_godot" --collect-only -v | tail -1

# 看没有引擎时的行为：预期全部 errors、退出码 1，报 real godot binary unavailable
GQT_GODOT_BIN=/nonexistent/godot PYTHONPATH="$PWD/src" \
  python3 -m pytest tests/unit/test_see1606_p2r1_d2_battery.py -m real_godot
```

## 静态 lint 门

位置是 `tests/unit/test_atomization_lint_see1658.py`（17 条）与
`tests/unit/test_atomization_lint_rev15_see1658.py`（6 条），合计 23 个 pytest
用例；规则实现集中在 `tests/unit/lint_rules_see1658.py`（S1–S4、S6 与 AST 标记面
识别）和 `tests/unit/lint_rules_see1658_s5_s7.py`（S5、S7）。它做纯 AST 与文本扫描，
不需要 Godot，随默认的 `pytest tests/` 一起跑；CI（`.github/workflows/ci-pytest.yml`，
Python 3.10 / 3.11 / 3.12 三档）跑的就是快车道，所以每次都过这道门。

| 规则 | 查什么 |
|---|---|
| S1 | `real_godot` 已注册；带它的用例条数等于钉死值 `MARKED_COUNT_PIN`（现值 55）。增删真机用例须同一 PR 改钉死值 |
| S1b | `--strict-markers` 真生效：未注册的 marker 让收集报错 |
| S2 | 不得有引擎可用性 skip（`pytest.skip` / `skipif` / `xfail`，含把理由放进变量的写法）；不得自带探测（`shutil.which("godot")`，真机用例里直读 `GQT_GODOT_BIN`）。`tests/support/` 不受限 |
| S3 | 真机用例实际能拿到的非 function 夹具只能来自只读模板工厂白名单或已登记的 `tmp_path_factory`；覆盖签名、`usefixtures`、function 夹具转手与 autouse，识别位置参数、关键字和模块常量 scope。显式消费链上的白名单夹具按**实际生效定义是否引用模板工厂**判定，不是只认名字 |
| S4 | 不得 import 其它 `test_*` 模块。跨文件共享的 helper 放 `tests/support/` |
| S5 | 标记文件不得直接用 `subprocess` 拉引擎；识别模块/成员别名与多轮赋值别名、`run` / `Popen` / `call` / `check_call` / `check_output` / `getoutput` / `getstatusoutput`、探测调用绑定的引擎变量和字面量引擎 argv。只拦引擎调用，`python -m` CLI、`cp`、Python 假宿主等非引擎子进程不误报 |
| S6 | 不得写死本机路径（`/mnt/d/GodotProjects`、`/home/jerry`，含同一位置的用户名、挂载点、Windows 盘符等别种拼法） |
| S7 | 全部标记文件（当前 19 个）中，真机用例可达的引擎子进程 env 只经 `engine_subprocess_env` 构造；AST 拦截整表复制、展开、合并、裸别名与整表传递等语义等价变体，不再按几个字面量匹配 |

S3 的「实际生效定义」按 pytest 解析顺序判定：测试模块内的定义优先于 conftest；
同文件或同一 conftest 内的同名定义以后定义为准；多层 conftest 取消费者目录链上
最近的一层。autouse 只对**存在标记消费者的文件**判定，且仅考虑该文件及其适用
conftest 目录链；未标记文件自身的 autouse、无标记消费者目录中的 conftest autouse
都不构成违规，同一 conftest 夹具被多个标记文件触达时只点名一次。autouse 的白名单
名字直接放行；模板工厂引用核验作用于签名、`usefixtures` 与 function 转手的显式
消费链。

S7 的扫描单元包括标记文件的模块级语句、夹具、helper、BDD 步骤与标记测试函数；
未标记测试函数不扫描。`copy/items/keys/values()`、`dict(os.environ, …)`、
`{**os.environ}`、`os.environ | {...}`、普通/标注/元组/海象别名、整表迭代与整表
作实参都在检查内；单键读取允许。少数非引擎或已登记适配器按「文件 + 函数名」显式
豁免（`_S7_ALLOW_FUNCS`），不靠缩小扫描面放行。

已知边界：S3 尚未建模类内用例的类级夹具消费者上下文；当前 19 个标记文件没有
类级夹具定义，新增这种结构前必须先补规则与负对照。S2 的 env 直读检查只作用于
带 marker 的用例模块。模板内容是否被写、克隆是否与模板共享 inode、用例顺序与
进程内状态泄漏由下文运行态门判定，不由静态 lint 代替。

## 新增真机用例

引擎、GUT 来源、子进程 env 与引擎导入只从 `tests/support/real_godot.py` 取：

| 入口 | 用途 | 缺失时 |
|---|---|---|
| `require_real_godot()` | 真引擎路径 | 具名失败 `real godot binary unavailable` |
| `require_gut_addon_src()` | GUT addon 目录；`gut_addon_src()` 是返回 `None` 的版本 | 具名失败 `real GUT addon unavailable` |
| `engine_subprocess_env(...)` | 真机子进程 env：默认剔除 `GQT_*` 开关，HOME / XDG / TMPDIR 指向**本次调用独立**的隔离根；`godot_bin` 非空时注入 `GQT_GODOT_BIN`，`extra` 最后合并 | — |
| `build_real_project_template(...)` | 项目组装完成后做一次引擎 `--import`，再冻结为只读模板 | — |
| `RealProjectTemplate.clone(...)` | 按内容 `copytree` 出每条用例自己的项目并恢复可写位；禁止硬链接 | — |

写法约定：

1. 标 marker：整文件用 `pytestmark = pytest.mark.real_godot`，单条用
   `@pytest.mark.real_godot`。
2. 非 function 夹具只负责**建只读模板**：项目文件与 GUT addon 在模板根组装好，
   经 `build_real_project_template()` 导入一次并冻结；`yield` 后调用 `release()`，
   让临时目录可以清理。不要在用例里写模板。
3. 另建 **function 级克隆夹具**，每条用例调用 `template.clone(tmp_path / "proj")`。
   所有原地写、缓存、CSV 覆写与测试前置都落在自己的克隆上；不得用 `os.link`、
   `cp -al` 或其它硬链接方式复制模板。
4. 原先依赖同模块前序用例状态时，在该用例自己的克隆上显式重建前置，不能靠执行
   顺序补状态。每条真机子进程传独立的 `home_root`；不传也会新建独立根，但测试
   用 `tmp_path` 能更清楚地表达所有权与清理边界。
5. 引擎拉起收进 `tests/support`；测试文件不要直接用 `subprocess` 拉 Godot。
6. 同一 PR 把 `MARKED_COUNT_PIN` 改成新的条数，并跑 lint 门和三向收集对账。
7. 进程内调用 CLI（`cli.main`）的用例，`GQT_*` 开关按逐用例口径管理：运行态门的
   G5 探针比对每条用例前后的 `GQT_*` 键与登记的产品模块全局
   （`tests/ci/isolation_probe.py` 的 `GLOBALS_REGISTRY`），模块级夹具不得跨用例
   持有 `GQT_*` 键。建图时临时要用的开关，在 `yield` 之前用 `snapshot_gqt_env` /
   `restore_gqt_env` 还原；用例自己需要的开关由 function 级 autouse 夹具逐条设、
   逐条撤（`set_gqt_env`）。

```python
import pytest

from tests.support.real_godot import (
    build_real_project_template,
    engine_subprocess_env,
    require_real_godot,
)

pytestmark = pytest.mark.real_godot


def _build_project_files(root):
    ...  # 写 project.godot / 测试资源，并拷入 require_gut_addon_src()


@pytest.fixture(scope="module")
def demo_template(tmp_path_factory):
    godot = require_real_godot()
    root = tmp_path_factory.mktemp("demo-template") / "proj"
    _build_project_files(root)
    template = build_real_project_template(
        root,
        godot_bin=godot,
        env=engine_subprocess_env(
            home_root=tmp_path_factory.mktemp("demo-template-home"),
            godot_bin=godot,
        ),
    )
    yield template
    template.release()


@pytest.fixture
def demo_project(demo_template, tmp_path):
    project = demo_template.clone(tmp_path / "proj")
    env = engine_subprocess_env(
        home_root=tmp_path / "home", godot_bin=demo_template.godot_bin
    )
    return project, env


def test_demo(demo_project):
    project, env = demo_project
    assert project.is_dir()
    ...  # 在克隆上重建本例前置；用 env 调用被测 CLI，行为断言也只针对克隆
```

## 录制回放与重录比对

SEE-1695（M5）把 `tests/unit/test_c3r6_fakekill_see1631.py` 里三条要拉引擎的门槛
用例改为**录制回放**：场景步照原样执行（断言逐字保留），只是把场景步内对引擎的
调用换成按序消费录制件。回放自身不解析、不拉起任何引擎。

| 快车道用例（不带 marker） | 验证的行为 | 录制件 |
|---|---|---|
| `test_r6_case_b_cov_red_test_full_path_no_fake_kill` | 触达产品代码的新失败测试：补表条目是完整 `res://` 路径，判定数字与基线一致，`skip-red marked=3/3` | `case_b/manifest.json` |
| `test_r8_case_d_mixed_script_inc_vs_full_consistent` | 通过与失败并存的新脚本逐测试落表；增量 map 与全量重建 map 的 mutation 判定一致 | `case_d/manifest.json` |
| `test_r9_case_e_default_line_no_parity_invalidations` | 默认行选面无 `baseline_map_mismatch` 整批作废，可杀判定与 `--select full` 一致 | `case_e/manifest.json` |

**车道归属。** 三条回放用例零引擎，归快车道，每次默认测试都跑。给录制件背书的
重录比对 `test_c3r6_replay_rerecord_matches_stored[case_b|case_d|case_e]`
（`tests/unit/test_c3r6_replay_rerecord_see1695.py`）要在真机上重走同一场景，
带 marker，归真机组，计入钉死的 55 条。

**录制件。** 都在 `tests/unit/recordings/c3r6/`，schema `gqt-replay/1`：
`template.json` 是共享模板件（模板态快照，仓内只存一份），三份
`case_<x>/manifest.json` 是各场景的引擎调用序列。每份都带来源（`provenance`）：
Godot 版本、GUT 版本（addon `plugin.cfg` 的 `version`）、gqt 提交、生成命令；
用例件另有引擎二进制形态（`binary_kind`）。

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
的接缝：`SEAM_TARGETS` 逐条列出站点、产品模块和属性名，截至代码头 `cece5ad` 是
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
检出里跑。重录后同一 PR 提交四个文件，并跑一遍上面的回放命令和真机组里的重录
比对三条。

**受录制件冻结约束的项。** 下面几处的行为已被仓内录制件固定，改动必须连同重录
一起做，单独改会让回放或重录比对变红：

- 接缝清单 `SEAM_TARGETS`：产品侧新增、删除或重排这些调用，回放按站点或签名
  具名失败。
- 归一化规则 `normalize_text`（项目根、HOME、影子根、临时根、槽位名、uuid 与
  GUT 墙钟行换成占位符）：录制件与语义摘要都按它归一，改规则等于改已存条目。
- `registries` 站点的签名（现为空 `{}`，只按顺序消费）：收紧后已存条目全部
  签名不符。
- `CaseEnv` 的进程内临时目录：`TMPDIR` 只对子进程生效，进程内 `tempfile` 跟随
  进程级缓存、不随本 env 变化；把缓存重算进隔离目录会改变产品的接缝调用序。

三个场景在录制与回放时都显式 `--jobs 1` 并走进程内 CLI，因为接缝只在串行的单个
进程内生效；并行与子进程形态由 `test_default_parallel_see1413.py` 等并行专属
用例和 c3r6 其余真机用例承载。

**模板件里内嵌的 GUT 字体与图标数据。** `build_case_project()` 把 GUT addon
整个拷进测试项目，引擎 `--import` 后 `.godot/imported/` 下留下导入产物。
快照保留 `.godot/` 是因为 prewarm 证明的 digest 覆盖整棵导入缓存树（录制件的
`content_classes` 逐类写明了消费方）。截至代码头 `cece5ad`，其中来自 GUT 的
字体与图标共 28 个文件、解码后 996,587 字节（实测）：13 个 `.fontdata`
（Anonymous Pro、Courier Prime、Lobster Two 各 4 个字重样式，另加位图字体
`source_code_pro.fnt` 的产物）和 15 个 `.ctex`。来源与许可以 GUT addon 自带的
许可文件为准：

- 来源是 KOL 仓 `KingOfLikes-Godot` 的 `addons/gut`（录制时 GUT 9.6.0，经
  `GQT_FORMS_GUT_DIR` 指定）。源文件在 `addons/gut/fonts/`（12 个 TTF）、
  `addons/gut/images/`、`addons/gut/gui/`，以及 `addons/gut/icon.png` 和
  `addons/gut/source_code_pro.fnt`。
- GUT addon 的许可见 `addons/gut/LICENSE.md`（MIT，Copyright (c) 2018
  Tom "Butch" Wesley）；随附图标没有另外的声明文件。
- 字体的许可见 `addons/gut/fonts/OFL.txt`（SIL Open Font License 1.1）。该文件
  的版权声明只写了 Anonymous Pro（Mark Simonson，保留字体名 Anonymous Pro）。
  Courier Prime 与 Lobster Two 在 addon 内没有各自的声明文件，两款 TTF 的
  name 表写明 OFL 1.1 与各自版权人（实测）；`source_code_pro.fnt` 是内嵌 PNG
  纹理的 Godot 位图字体资源，文件内没有许可信息。
- 录制件里的是引擎导入产物，不是字体源文件。本仓是否为它们补一份许可声明、
  或把这部分排除出录制件，待裁决（SEE-1695 D-004）。

## 运行态门：standalone / order / selftest

入口是 `tests/ci/isolation_runner.py`，判定覆盖 G1–G5：

| 模式 | 跑法与判据 |
|---|---|
| `standalone` | 55 条标记用例逐条独立进程冷跑，独立 HOME / XDG / TMPDIR；检查 G1 引擎账大于 0（仅 `--version` 的用例具名披露）、G4 模板快照与克隆 inode、G5 环境和登记全局零泄漏 |
| `order` | 全部 19 个标记文件按正序、逆序各两轮（`forward1` / `forward2` / `reverse1` / `reverse2`）；比较各轮 nodeid 红集、同序 A/A 稳定性与收集完整性，同时检查 G4 / G5 |
| `selftest` | 运行器只在 run 副本写入环境污染对，验证 G3 四向：受害单跑绿 → 合跑红且点名受害 → 中和后合跑回绿 → 污染单跑绿；交付树不注入 |

**挂载位置：有真实 Godot 与 GUT addon 的宿主上，于 QA 最终头执行；CI 里另有一个
不拦截的实验档跑同一套（见下文「CI 实验档」）。** 运行器每次从 `--project-root`
按内容供给一个无 `.git`、无硬链接的 `--run-root` 真副本。`--run-root` 必须位于
`/tmp` 下，且与项目根互不包含；不要把它指向交付树或任一项目目录的祖先。调用前
显式设置引擎和 GUT 来源：

```bash
export GQT_GODOT_BIN=/path/to/godot
export GQT_FORMS_GUT_DIR=/path/to/KingOfLikes-Godot/addons/gut
export PYTHONUSERBASE="${PYTHONUSERBASE:-$HOME/.local}"
export PYTHONPATH="$PWD:$PWD/src"

# 输出目录必须为本轮新建的空目录，避免旧分片混入 aggregate。
test ! -e /tmp/see1684-gate && mkdir /tmp/see1684-gate

# 预检：引擎与 GUT 来源齐备才继续（CI 实验档各真机作业的第一步）。
sh tests/ci/ci_preflight.sh "$GQT_GODOT_BIN" "$GQT_FORMS_GUT_DIR"
```

长跑用 `--slice <idx>:<count>` 分片：`idx` 从 0 开始，`count` 是每批数量，不是
批数。standalone 按**用例**切片；order 按**文件**切片，验收口径要求每片至少 2 个
文件、全部 19 文件和四轮都跑到。每个分片命令都会重新供给 run 副本；同一模式的
所有分片使用同一个 `--out` 前缀，最后以 `--aggregate` 的结果为准。汇总要求每条
用例（order 则是每轮每条用例）恰好出现一次，重复、缺口或缺轮退出 2。

```bash
# standalone：每片 14 条，四片覆盖 55 条（末片 13 条）。
for s in 0:14 1:14 2:14 3:14; do
  python3 tests/ci/isolation_runner.py standalone \
    --project-root . --godot "$GQT_GODOT_BIN" \
    --run-root /tmp/see1684-gate/standalone-run \
    --out /tmp/see1684-gate/standalone.json --slice "$s"
done

# 四片全部完成后汇总；验收以这一步的退出码和判定行为准。
python3 tests/ci/isolation_runner.py standalone \
  --project-root . --godot "$GQT_GODOT_BIN" \
  --run-root /tmp/see1684-gate/standalone-run \
  --out /tmp/see1684-gate/standalone.json --aggregate

# order：每片 7 个文件，三片覆盖 19 个标记文件（7 / 7 / 5）；每片内四轮依次跑完。
for s in 0:7 1:7 2:7; do
  python3 tests/ci/isolation_runner.py order \
    --project-root . --godot "$GQT_GODOT_BIN" \
    --run-root /tmp/see1684-gate/order-run \
    --out /tmp/see1684-gate/order.json --slice "$s"
done

# 三片全部完成后汇总；缺任一片或任一轮都不能判绿。
python3 tests/ci/isolation_runner.py order \
  --project-root . --godot "$GQT_GODOT_BIN" \
  --run-root /tmp/see1684-gate/order-run \
  --out /tmp/see1684-gate/order.json --aggregate

# selftest：负对照只写入 <run-root>-selftest，结束后删除注入的两个测试文件。
python3 tests/ci/isolation_runner.py selftest \
  --project-root . --godot "$GQT_GODOT_BIN" \
  --run-root /tmp/see1684-gate/selftest-run \
  --out /tmp/see1684-gate/selftest.json
```

**分片的退出码不含 g5 与 g4。** standalone 分片只在出现红、超时、`run_error`、
未收集或引擎账为零时返回非 0；order 的单轮分片只在出现红、`run_error`、探针缺失
或未收集时返回非 0。G5 / G4 的违规照常写进分片 JSON，但只在 `--aggregate` 的
退出门里判定：分片全绿不等于门绿，验收以 `--aggregate` 的退出码和判定行为准。

显式失败的三种形态（至多调一次引擎 `--version`，不跑任何用例）：

```bash
# 缺引擎：运行器具名拒绝，退出码 2。
env -u GQT_GODOT_BIN python3 tests/ci/isolation_runner.py standalone \
  --project-root . --run-root /tmp/see1684-gate/neg-engine \
  --out /tmp/see1684-gate/neg-engine.json

# 缺 GUT 来源：预检具名拒绝，退出码 1。
sh tests/ci/ci_preflight.sh "$GQT_GODOT_BIN" /tmp/definitely-no-gut

# 分片越界：空切片具名失败，退出码 2（收集面与位置窗错位，不得静默绿）。
python3 tests/ci/isolation_runner.py standalone \
  --project-root . --godot "$GQT_GODOT_BIN" \
  --run-root /tmp/see1684-gate/neg-slice-run \
  --out /tmp/see1684-gate/neg-slice.json --slice 9:14
```

standalone 聚合绿的判据行是 `failed=0`、`timeout=0`、`run_error=0`、
`engine_ledger_zero=0`、`not_collected=0`、`g5=0`、`g4=0`；order 还要求
`missing=0`、`forward_reverse_diff=0`、`aa_unstable=0`、`red_face=0`。
`version_only` 是引擎账只有 `--version` 的用例的披露计数，不是失败项。
`rc>0` 而 JUnit 无红会记为 `run_error`，不得把进程异常当成无失败。运行器及其探针
在 `/tmp` 创建的隔离目录由调用方在验收结束后清理。

## CI 实验档（不拦截）

`.github/workflows/ci-realmachine-experiment.yml` 是独立 workflow，**不在必需检查
内**：必需检查只有 `ci-pytest.yml` 的快车道三档（Python 3.10 / 3.11 / 3.12），不装
Godot。实验档在 GitHub 的 ubuntu runner 上装 Godot（沿用
`docs/godot-binary-cache-design.md` §2 的缓存方案）、检出 KOL 取 `addons/gut`，
把真机组与运行态门整套跑一遍，并量出各段耗时。

| 作业 | 做什么 | 分片 |
|---|---|---|
| `real-group` | 真机组全量，`pytest tests/ -m real_godot` | 单作业 |
| `standalone-shards` | 运行态门 standalone | `0:14` / `1:14` / `2:14` / `3:14` |
| `standalone-aggregate` | 汇总四片，退出码即门结论 | — |
| `order-shards` | 运行态门 order，每片内四轮依次跑完 | `0:7` / `1:7` / `2:7` |
| `order-aggregate` | 汇总三片，退出码即门结论 | — |
| `selftest` | G3 四向负对照 | 单作业 |
| `negative-probes` | 两条显式失败演示 | 单作业 |
| `c3r13-loop` | 仅 `loop=true` 时运行的定向循环 | 单作业 |

- **触发**：每周两次定时（周三、周日 02:00 UTC）加手动 `workflow_dispatch`；
  不随 push 或 PR 触发。
- **前置显式失败**：除 `negative-probes` 与 `c3r13-loop` 外，每个作业先过预检
  `tests/ci/ci_preflight.sh`。缺引擎、引擎版本不是 4.6.x、缺 GUT 来源
  （`KOL_CHECKOUT_TOKEN` 不可用时 KOL 检出被跳过）都具名拒绝，不静默绿。
  `negative-probes` 把两条拒绝路径各演示一次：运行器缺引擎退出 2、预检缺 GUT
  退出 1；哪一条静默退出 0，该作业就失败。
- **看结论**：两个聚合作业的退出码，以及日志里 `--aggregate` 的汇总行（字段同
  上文本地输出）；分片作业全绿不等于门绿。聚合 JSON 与各段耗时作为工件上传。
  分片矩阵的批号从 0 起，写成 `1:14…` 会漏跑首批，由空切片具名失败和聚合的
  `missing` 保险丝抓住。
- **定向循环**：手动触发时把输入 `loop` 设为 `true`，常规作业全部跳过，只跑
  `c3r13-loop`：把 `test_c3r13_map_source_entries.py` 的两条真机用例连续跑 10 次，
  保留每轮现场工件，用来复现下文的侧车闪红。它在检出目录里直接跑真机用例，
  与「真机命令在 `/tmp` 下无 `.git` 的副本上跑」的约定不符，是有意的例外；
  根因钉住后随输入一起撤除。

**耗时实测与归档现状**（实测，run 47368385340，2026-12-04，受测头 `d30b28e`，
全覆盖全绿：13 个作业里 12 个成功，`c3r13-loop` 按设计跳过）：

| 段 | 墙钟（秒） |
|---|---|
| `real-group` | 751 |
| `standalone-shards` 四片 | 317 / 264 / 485 / 174 |
| `standalone-aggregate` | 20 |
| `order-shards` 三片（每片四轮） | 1082 / 1664 / 274 |
| `order-aggregate` | 30 |
| `selftest` | 18 |
| `negative-probes` | 14 |
| 整轮 | 1698（交付自报；按 run 起止时间戳复算为 1701） |
| runner 分钟合计 | 84.9 |

按 M5 的三档规则（不到 10 分钟做门，10–20 分钟每天定时，超过 20 分钟每周
两次），整轮墙钟 28.3 分钟落在「每周两次」一档，触发已按此配置，先不做门。
归档按单轮墙钟还是按总机器时间、分片是否专门调优，待 Owner 裁决
（SEE-1695 D-002）；裁决前不调分片。运行态门从实验档转为正式 CI 门的时机
由耗时实测决定，不预设。

实验档上还挂着三件待裁决的事，这里只记已测事实与现状：

- **c3r13 侧车闪红**：`test_c3r13_map_source_entries.py` 的两条用例在 CI 上低频
  闪红（第六、十轮各红一条，报
  `production content drift — ['changed:data/table.en.translation']`），dev 机
  未复现，定向循环 10 次也未复现。已测的机制：Godot 4.6 会自动导入夹具里的
  裸 csv，生成 `table.csv.import` 与侧车 `table.en.translation`；侧车内容随 csv
  变更重编译，重导入落在指纹检查之前则绿、之后则红。根因在产品侧还是夹具侧、
  如何路由，待 Owner 裁决（SEE-1695 D-003）；裁决前按已披露红源处理，实验档
  偶发红、具名可判。
- **CI 级负对照**：往一次性分支推一条带污染用例的提交、让实验档变红再去掉
  复绿，这一条尚未执行，待 Owner 授权（SEE-1695 D-001）。
- **Godot 官方 zip 下载**目前没有 sha256 校验（沿用缓存方案，版本进缓存
  key）；是否补上待裁决（SEE-1695 D-004）。
