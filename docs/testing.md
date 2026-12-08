# 测试侧约定：两条车道、静态 lint 与运行态门

本库自测（`tests/`）分两条车道：**快车道**不拉真引擎，默认命令只跑它；**真机组**
拉真实 Godot，必须显式选择。车道的实现是 `pyproject.toml`、`tests/conftest.py` 与
`tests/support/real_godot.py`；静态 lint 门的用例在
`tests/unit/test_atomization_lint_see1658.py`、
`tests/unit/test_atomization_lint_rev15_see1658.py` 与
`tests/unit/test_atomization_lint_s8_see1704.py`（规则实现于
`tests/unit/lint_rules_see1658.py`、`tests/unit/lint_rules_see1658_s5_s7.py` 与
`tests/unit/lint_rules_see1658_s8.py`），
运行态门在 `tests/ci/isolation_runner.py`，它同时是本机跑真机组与真机 CI 门
（`.github/workflows/ci-realmachine.yml`）的入口。真机用例从 SEE-1684（M4）起统一采用
**只读模板 + 每条用例真拷贝**；SEE-1695（M5）起，原先要拉引擎的三条门槛用例改为
**录制回放**并归入快车道，录制件由真机上的重录比对背书。规则变了就同一 PR 改
代码和本文，两者不一致时以代码为准。

## 两条车道

| 车道 | 怎么选 | 用例 | 引擎 | 进 CI |
|---|---|---|---|---|
| 快车道 | 默认，`pytest tests/` | 未标记 `real_godot` 的全部用例，含录制回放用例 | conftest 注入的 stub，不拉真引擎 | 是，必需检查 |
| 真机组 | 显式选 `real_godot`；正式跑法经运行器（见下文「运行态门」） | 带 `real_godot` marker 的用例，含重录比对 | 真实 Godot | 必需检查不跑；真机 CI 门配了每天两次的定时，不拦截 PR |

- **默认只跑快车道。** 未传 `-m` 时选择式是 `not real_godot`；命令行传了 `-m`
  就以传入的为准。两组不相交，并集是全部用例。
- **真机组的正式跑法是经运行器逐条独立进程跑，以聚合为准**（Owner 2026-12-05
  裁决）。`pytest tests/ -m real_godot` 保留为开发者顺手的跑法，不作验收依据。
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

截至 SEE-1705 M7（代码头 `7c187dd`），隔离 HOME / XDG / TMPDIR 的干净副本上
全量收集为 **4375 条**（实测）：快车道 **4320 条**，真机组 **55 条**、分布在
**19 个文件**。副本找得到 KOL 树时（环境变量 `KOL_ROOT` 或 `SEE1288_REPO`，或
并排的 `KingOfLikes-Godot` 目录），`tests/bdd/test_see1546_wp1a_kol.py` 另收集
3 条真实 KOL 树用例，合计 4378 条（实测）。

真机组的构成：M4 头是 52 条 / 17 个文件，其中 49 条 / 15 个文件是
M1 之前带引擎可用性门槛的用例；1 条 / 1 个文件（`test_c3r14_qa_defects.py`）
原先没有门槛却会触引擎，M1 给它补了 marker；2 条 / 1 个文件
（`test_see1674_cap60.py`）是 M2 新增的常驻目录面上限用例。此后 SEE-1691 增加
3 条 / 1 个文件（`tests/integration/test_see1691_mutation_e2e.py`）；M5 把
`test_c3r6_fakekill_see1631.py` 的 case_b / case_d / case_e 三条改为录制回放
（该文件 9 条 → 6 条），并新增重录比对 3 条 / 1 个文件
（`test_c3r6_replay_rerecord_see1695.py`），条数相抵，文件数 17 → 18 → 19。
钉死的只有真机组条数（见下文 S1）。快车道条数随宿主的收集条件略有出入，
两组数字都以三向收集对账为准。

## CI 触发与必需检查

- `.github/workflows/ci-pytest.yml`（workflow 名 `ci-pytest`）只保留
  `pull_request` 与 `workflow_dispatch`，不配置 `push`；PR 合入只跑一遍快速门禁。
  job ID `pytest-unit` 与 Python 3.10 / 3.11 / 3.12 矩阵不变，展开为以下三条
  required checks，且与 master ruleset `25349180` 的 required contexts 逐字一致：
  - `Fast pytest (unit + BDD, Python 3.10)`
  - `Fast pytest (unit + BDD, Python 3.11)`
  - `Fast pytest (unit + BDD, Python 3.12)`
- `.github/workflows/ci-realmachine.yml` 只保留两条 `schedule`（UTC 04:00 / 12:00）
  与 `workflow_dispatch`，不在 required checks 内，也不拦截 PR。
- 两个 workflow 中所有 KOL checkout 的 `repository` 均为 canonical slug
  `Popkit-Games/KingOfLikes-Godot`；本地目录 `KingOfLikes-Godot`、secret 名
  `KOL_CHECKOUT_TOKEN`、真机分片与聚合语义不变。

## 常用命令

以下命令都在仓库根目录执行，`PYTHONPATH="$PWD/src"` 保证测的是当前这棵树。
`addopts` 已带 `-q`，命令行再传 `-q` 会叠成 `-qq`，末尾的统计行就没了。

```bash
# 快车道（默认）：不需要 Godot
PYTHONPATH="$PWD/src" python3 -m pytest tests/

# 真机组：开发者顺手的跑法，不作验收依据。正式跑法见下文「运行态门」。
PYTHONPATH="$PWD/src" python3 -m pytest tests/unit/test_see1606_p2r1_d2_battery.py -m real_godot
PYTHONPATH="$PWD/src" python3 -m pytest tests/ -m real_godot

# 静态 lint 门单独跑（30 条，分三个文件）
PYTHONPATH="$PWD/src" python3 -m pytest tests/unit/test_atomization_lint_see1658.py \
  tests/unit/test_atomization_lint_rev15_see1658.py \
  tests/unit/test_atomization_lint_s8_see1704.py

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

位置是 `tests/unit/test_atomization_lint_see1658.py`（17 条）、
`tests/unit/test_atomization_lint_rev15_see1658.py`（6 条）与
`tests/unit/test_atomization_lint_s8_see1704.py`（7 条，SEE-1704 M6），合计 30 个
pytest 用例；规则实现集中在 `tests/unit/lint_rules_see1658.py`（S1–S4、S6 与 AST 标记面
识别）、`tests/unit/lint_rules_see1658_s5_s7.py`（S5、S7）和
`tests/unit/lint_rules_see1658_s8.py`（S8）。它做纯 AST 与文本扫描，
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
| S8 | `src/` 内直接拉起 Godot 进程的代码只允许出现在 `gutexec/engine.py`（spawn_godot / run_godot / spawn_resident_worker 原语）。扫描 subprocess 过程创建调用（模块/成员别名与 `<expr>.subprocess` 接缝链都认），argv 判定：argv[0] 非字面量（`sys.executable` 除外）、字面量引擎名、`--headless --import` 特征三类任一命中；实参只看位置实参（与 S5 同口径），`run(args=[…])` 这类关键字写法不在识别面内；git / stat / cp / find / pip 等非引擎子进程不误报。豁免是固定具名条目（文件+类限定函数名），现只剩一条：`gherkin/mutate_runner.py` 的 `_spawn_worker`（Gherkin 不迁不改）；`gutexec/resident.py` 的 `WorkerSession.start` 那一条已随 SEE-1705 M7 摘除，负对照是往 `resident.py` 放回一处拉起，判红并点名文件与行；每条恰好命中一次，零命中/多命中判红 |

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
带 marker 的用例模块。模板内容是否被写、克隆是否与模板共享 inode、用例前后的
`GQT_*` 环境键与登记全局是否零差异，由下文运行态门判定，不由静态 lint 代替。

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
6. 同一 PR 把 `MARKED_COUNT_PIN` 改成新的条数，跑 lint 门和三向收集对账，并按
   下文「耗时表」更新 `tests/ci/standalone-durations.json`。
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
的接缝：`SEAM_TARGETS` 逐条列出站点、产品模块和属性名，截至代码头 `7c187dd` 仍是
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

最近一次重录是 SEE-1705 M7（提交 `6baee95`，来源提交 `fdb5004`，Linux 原生引擎，
接缝三项收口之后）：相对基点 `ff8623f` 的旧件，三份用例件的条目数与站点序不变，
`out` / `err` 文本零差异；差异只有 `registries` 站点的签名与来源提交号。

**受录制件冻结约束的项。** 下面几处的行为已被仓内录制件固定，改动必须连同重录
一起做，单独改会让回放或重录比对变红：

- 接缝清单 `SEAM_TARGETS`：产品侧新增、删除或重排这些调用，回放按站点或签名
  具名失败。
- 归一化规则 `normalize_text`（项目根、HOME、影子根、临时根、槽位名、uuid 与
  GUT 墙钟行换成占位符）：录制件与语义摘要都按它归一，改规则等于改已存条目。
  SEE-1705 M7 收口后，临时根与影子根占位符的前缀字符类排除引号、方括号与换行：
  带空格、`@`、`+` 的临时根整段归成占位符，日志行 `using [<路径>]` 里路径之前的
  文字保留。已登记的弱点（未修）：路径之前既没有引号也没有方括号的自由文本行，
  会一路吞到上一个分隔符；现有录制件里没有这种形态。
- `registries` 站点的签名：SEE-1705 M7 起不再是空 `{}`，而是真实签名（根归一、
  `run_uuid`、`consume`），回放换参即具名失败；已存条目按这套签名落账。
- `CaseEnv` 的进程内临时目录：SEE-1705 M7 起 `CaseEnv` 体内进程内 `tempfile`
  跟随隔离的 `TMPDIR`，退出后进程级缓存复原。录制与回放两侧同改，三份用例件的
  条数与站点序不变（27 / 51 / 37 条）。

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

## 运行态门：standalone

入口是 `tests/ci/isolation_runner.py`，只有 `standalone` 一个模式（Owner 2026-12-05
裁决）：真机组的 55 条用例**逐条独立进程冷跑一遍**，每条用例配全新的 HOME / XDG /
TMPDIR、一份引擎账和一份统一层拉起账。每条用例查五件事：

| 查什么 | 判据 |
|---|---|
| 通过且可归因 | 用例没有红、没有超时；进程退出码大于 0 而 JUnit 里没有红，记 `run_error`；用例必须出现在 JUnit 的执行面里 |
| 引擎账 | 大于 0。只有 `--version` 探测的用例具名披露（`version_only`），不算失败 |
| 模板与克隆 | 只读模板冻结后快照一致；克隆树与模板树没有同一 inode 的文件 |
| 环境与登记全局 | 用例前后的 `GQT_*` 环境键与登记的产品模块全局零差异（探针 `tests/ci/isolation_probe.py`；探针账本缺会话起点、或观察到的用例数与 JUnit 对不上，同样记 `run_error`） |
| 账本对账（G6，SEE-1705 M7） | 引擎账里的每一条都对得上统一层的拉起记录（发起进程号与 argv 相同，同一对发起进程号加 argv 多次拉起按计数对账），统一层也没有多余的记录；拉起失败的尝试豁免。对不上的条目具名进分片记录（`g6_violations`，带 argv、进程号、发起模块） |

**挂载位置：有真实 Godot 与 GUT addon 的宿主上，于 QA 最终头执行；CI 里由真机 CI 门
跑同一套（配了每天两次的定时，触发情况见下文）。** 运行器每次从 `--project-root` 按内容供给一个无 `.git`、
无硬链接的 `--run-root` 真副本，用例都在副本里跑，不在交付树里跑。`--run-root`
必须位于 `/tmp` 下，且与项目根互不包含；不要把它指向交付树或任一项目目录的祖先。
命令在仓库根目录执行，用模块形式调用（与 CI 相同，不需要另设 `PYTHONPATH`）。
调用前显式设置引擎和 GUT 来源：

```bash
export GQT_GODOT_BIN=/path/to/godot
export GQT_FORMS_GUT_DIR=/path/to/KingOfLikes-Godot/addons/gut
# HOME 被隔离时保住用户级的 site-packages（pytest 装在那里）；平时是空操作。
export PYTHONUSERBASE="${PYTHONUSERBASE:-$HOME/.local}"

# 每轮用一个新的工作目录。聚合读的是输出目录里同前缀的全部分片文件，
# 留着上一轮的分片会把结果凑错。
test ! -e /tmp/realmachine-gate && mkdir /tmp/realmachine-gate

# 预检：引擎与 GUT 来源齐备才继续（CI 分片作业的第一步）。
sh tests/ci/ci_preflight.sh "$GQT_GODOT_BIN" "$GQT_FORMS_GUT_DIR"
```

**本机一条命令，分片并行。** 不带片号参数时，运行器按耗时表把 55 条分片，在本机并行
起多个进程各跑一片（每片一份新的 run 副本），跑完自动聚合。分片文件、聚合与退出门
和 CI 用的是同一段代码：

```bash
python3 -m tests.ci.isolation_runner standalone \
  --project-root . --godot "$GQT_GODOT_BIN" \
  --run-root /tmp/realmachine-gate/run \
  --plan-file tests/ci/standalone-durations.json \
  --out /tmp/realmachine-gate/out/standalone.json
```

- 开头一行 `parallel: 8 shards, jobs=<并发数>` 给出分片数与并发数：`--shards` 缺省
  8；并发数 `--jobs` 缺省取 `min(分片数, CPU 核数)`（16 核机器上是 8），要指定就
  给一个正整数。
- 输出目录事先不存在会自动建，但建目录发生在跑完、写分片文件的时候；本轮产物是
  8 个分片文件 `standalone.json.sa-<片号>.json` 和聚合文件 `standalone.json`。
- 退出码只由聚合决定。分片的非零退出码只在 stderr 里列成一行
  `shard rc != 0: [...]`。分片数不要多于用例数：多出的片是空片，具名拒绝
  （`EMPTY-SLICE`），但这一片的非零退出码不改变整条命令的结果。
- 耗时因机器与负载而异。在一台 16 核机器上按缺省并发实测，一遍在 249 到 312 秒
  之间（三次）；CI 上最终头一轮 8 片的用例墙钟相加是 1130 秒
  （[run 47550810011](https://github.com/tadki/godot-qa-toolkit/actions/runs/47550810011)，
  代码头 `65e822e`）。

**带片号：只跑一片（CI 矩阵的用法）。** 带 `--shard-id` 时只跑一片，CI 的分片矩阵
就是每个片号起一个作业；本机要单独复现某一片时同此。片号从 0 起，结果写进
`<out>.sa-<片号>.json`，退出码只反映这一片：

```bash
python3 -m tests.ci.isolation_runner standalone \
  --project-root . --godot "$GQT_GODOT_BIN" \
  --run-root /tmp/realmachine-gate/sa-3 \
  --plan-file tests/ci/standalone-durations.json \
  --shards 8 --shard-id 3 \
  --out /tmp/realmachine-gate/out/standalone.json
```

八片齐了之后聚合；验收以这一步的退出码和判定行为准：

```bash
python3 -m tests.ci.isolation_runner standalone \
  --project-root . --godot "$GQT_GODOT_BIN" \
  --run-root /tmp/realmachine-gate/agg \
  --out /tmp/realmachine-gate/out/standalone.json --aggregate
```

聚合不拉引擎，但要收集一遍用例面来对账：输出目录里同前缀的分片文件必须让每条用例
恰好出现一次，缺片、重复都具名拒绝（退出码 2）。聚合不核对分片文件是不是同一轮
产生的，所以每轮用新的输出目录。

**看结论。** 聚合绿时打印一行判定，退出码 0：

```text
nodeids=55, failed=0, timeout=0, run_error=0, engine_ledger_zero=0, not_collected=0, version_only=1, g5=0, g4=0, g6=0
```

`failed`、`timeout`、`run_error`、`engine_ledger_zero`、`not_collected`、`g5`、`g4`、`g6`
八项全为 0 才算门绿，任一非 0 退出码为 1。`version_only` 是披露计数，不是失败项：
引擎账只有 `--version` 的用例逐条列在 stderr 的 `VERSION_ONLY:` 行里。

**分片的退出码不含 g5 与 g4。** 分片只在出现红、超时、`run_error`、未收集、引擎账
为零或 G6 违规时返回非 0；G5 / G4 的违规照常写进分片 JSON，但只在聚合的退出门里判定。
分片全绿不等于门绿，验收以聚合的退出码和判定行为准。

**G6：账本对账（SEE-1705 M7）。** 统一层是 `gutexec/engine.py` 的三个拉起原语
（`spawn_godot` / `run_godot` / `spawn_resident_worker`），每次拉起留一条带发起模块的
记录。开关是 `GQT_G6_LEDGER`，运行器逐用例注入，指向该用例的统一层账
`g6-unified-<用例>.jsonl`；开关不在时统一层不写任何账，引擎子进程的环境变量不变。
对账用两份账：引擎账（记账转发器每次引擎调用记一行，五列：时间戳、进程号、发起
进程号、cwd、参数串）与统一层账。负对照是在副本里加一条绕过统一层直拉引擎的标记
用例，跑一轮后聚合 `g6=1`、退出码 1，stderr 的 `G6_VIOLATION:` 行点名这条用例。对账
规则的正反两面钉在 `tests/unit/test_g6_reconciliation_see1705.py`。

**显式失败。** 缺前置、坏参数、聚合对不上都是具名拒绝，退出码 2，不静默绿；预检的
拒绝退出码 1。下面每条至多调一次引擎 `--version`，不跑任何用例：

```bash
# 缺引擎：运行器具名拒绝，退出码 2。
env -u GQT_GODOT_BIN python3 -m tests.ci.isolation_runner standalone \
  --project-root . --run-root /tmp/realmachine-gate/neg-engine \
  --out /tmp/realmachine-gate/neg-engine.json

# 缺 GUT 来源：预检具名拒绝，退出码 1。
sh tests/ci/ci_preflight.sh "$GQT_GODOT_BIN" /tmp/definitely-no-gut

# run 副本不在 /tmp 下：具名拒绝，退出码 2。
python3 -m tests.ci.isolation_runner standalone \
  --project-root . --godot "$GQT_GODOT_BIN" \
  --run-root "$PWD/neg-runroot" --shard-id 0 \
  --out /tmp/realmachine-gate/neg-runroot.json

# 片号越界：具名拒绝，退出码 2。
python3 -m tests.ci.isolation_runner standalone \
  --project-root . --godot "$GQT_GODOT_BIN" \
  --run-root /tmp/realmachine-gate/neg-shard-id \
  --plan-file tests/ci/standalone-durations.json \
  --shards 8 --shard-id 8 \
  --out /tmp/realmachine-gate/neg-shard-id.json

# 分片数多于用例数：多出的空片具名拒绝，退出码 2。
python3 -m tests.ci.isolation_runner standalone \
  --project-root . --godot "$GQT_GODOT_BIN" \
  --run-root /tmp/realmachine-gate/neg-empty-slice \
  --plan-file tests/ci/standalone-durations.json \
  --shards 64 --shard-id 63 \
  --out /tmp/realmachine-gate/neg-empty-slice.json

# 显式给的耗时表不存在：具名拒绝，退出码 2，不退回缺省权重。
python3 -m tests.ci.isolation_runner standalone \
  --project-root . --godot "$GQT_GODOT_BIN" \
  --run-root /tmp/realmachine-gate/neg-plan \
  --plan-file tests/ci/no-such-durations.json \
  --shards 8 --shard-id 0 \
  --out /tmp/realmachine-gate/neg-plan.json

# 缺分片：聚合具名拒绝，退出码 2。输出目录里只放一片，就来试聚合。
mkdir /tmp/realmachine-gate/partial
cp /tmp/realmachine-gate/out/standalone.json.sa-0.json /tmp/realmachine-gate/partial/
python3 -m tests.ci.isolation_runner standalone \
  --project-root . --godot "$GQT_GODOT_BIN" \
  --run-root /tmp/realmachine-gate/agg-partial \
  --out /tmp/realmachine-gate/partial/standalone.json --aggregate
```

**清理。** 运行器不自动清理：每条用例的隔离目录和账本目录留在门目录根下的
`see1684-gate-*`，run 副本留在 `--run-root` 下，都由调用方在验收结束后删除。本机
一条命令跑一遍，实测留下 63 个目录和 184 MB 的 run 副本。

门目录根缺省是 `/tmp`，可以用环境变量 `GQT_GATE_TMP_ROOT` 指到别的目录，主要给
单测用：门单测把它指到 pytest 的 `tmp_path`，所以快车道跑完不再往 `/tmp` 留目录。
真机跑法不要设它。根固定在 `/tmp` 是有意的：宿主会清自己的临时目录，根中途被删
会让探针和账本写入失败。

**耗时表。** `tests/ci/standalone-durations.json` 是「用例 nodeid → 墙钟秒」的表，
现值 55 条，等于真机组的收集面（实测）。分片按它做均衡：用例按耗时降序逐个放进当前
累计耗时最小的一片，每条恰好落一片；耗时相同的按 nodeid 字典序定稳定序。按仓内的
表，8 片的计划负载在 133.7 到 139.7 秒之间，合计 1085.3 秒（实测，按表逐片求和）。
最重的三条重录比对（52.1 / 69.6 / 78.0 秒）因此分散在不同片里。

- 表里没有的用例按 30 秒的缺省权重入片，并在 stderr 具名列出（`PLAN: missing
  durations for N nodeid(s), using default 30s: [...]`），不致命；不带 `--plan-file`
  时全部用缺省权重。真机用例有增减时更新这张表。
- 显式给了 `--plan-file` 而文件不存在、不是合法 JSON 或不是对象，一律具名拒绝
  （退出码 2），不静默退回缺省权重。
- 表里的值是某一次 CI 运行的实测，运行之间有波动。它只决定怎么分片，不参与判定；
  收集面之外的条目不参与分片。

再生成：取一次全覆盖全绿的真机 CI 门运行，从它的聚合工件里读每条用例的 `wall_s`。
本机聚合文件的形态相同，但分片均衡要匹配 CI runner 的耗时，所以用 CI 的工件：

```bash
gh run download <run-id> --repo tadki/godot-qa-toolkit \
  -n gate-sa-aggregate -D /tmp/realmachine-gate/durations
jq -j -S --indent 1 'reduce .nodeids[] as $r ({}; .[$r.nodeid] = $r.wall_s)' \
  /tmp/realmachine-gate/durations/standalone.json \
  > /tmp/realmachine-gate/durations/standalone-durations.json
diff <(jq -S 'keys[]' tests/ci/standalone-durations.json) \
     <(jq -S 'keys[]' /tmp/realmachine-gate/durations/standalone-durations.json)
cp /tmp/realmachine-gate/durations/standalone-durations.json \
  tests/ci/standalone-durations.json
jq length tests/ci/standalone-durations.json
```

`diff` 没有输出说明键集合没变；有输出说明真机组的收集面变了，逐条核对后同样覆盖。
最后一行的条数应等于真机组的条数（现值 55）。

## 真机 CI 门（不拦截 PR）

`.github/workflows/ci-realmachine.yml`（`name: ci-realmachine`）在 GitHub 的 ubuntu
runner 上把运行态门整套跑一遍：装 Godot（沿用 `docs/godot-binary-cache-design.md`
§2 的缓存方案，缓存未命中时下载官方 zip，先校验 sha512 再安装）、检出 KOL 取
`addons/gut`、过预检，然后 8 片并行加聚合，另配显式失败演示、定向循环、通路自检与
红源通知。它**不在必需检查内**：PR 合入只看 `ci-pytest.yml` 的快车道三档
（Python 3.10 / 3.11 / 3.12），真机 CI 门不拦 PR（Owner 2026-12-05 裁决）。

| 作业 | 做什么 | 何时跑 |
|---|---|---|
| `standalone-shards` | 运行态门的 8 个分片，矩阵并行，片号 0–7 | 常规轮 |
| `standalone-aggregate` | 聚合 8 片，退出码即门结论 | 常规轮 |
| `negative-probes` | 三条显式失败演示 | 常规轮 |
| `c3r13-loop` | c3r13 两条用例的定向循环 | 手动，`loop=true` |
| `webhook-probe` | 向红源通知的入口 POST 一份测试负载 | 手动，`probe_webhook=true` |
| `notify-red` | 门变红时经 webhook 通知 | 任一门作业失败或被取消；整轮被取消时不跑 |

- **触发**：定时每天两次，加手动 `workflow_dispatch`；不随 push 或 PR 触发。定时是
  北京时间 12:00 与 20:00（cron `0 4 * * *` 与 `0 12 * * *`，UTC）。
- **定时只在默认分支上生效。** GitHub 的 `schedule` 只触发 master 上的工作流文件。
  工作流随 PR #107 在 2026-12-05 11:07 UTC 合进 master，每天两次从那时起才具备
  触发条件。
- **定时运行出现过一次，时刻与 cron 对不上，原因未查。** 文档轮实查（2026-12-06
  07:45 UTC，命令见下）：master 上事件类型为 `schedule` 的运行只有一条，run
  47562946235，创建于 2026-12-05 20:01:36 UTC，头 `65e822e`，结论 success，墙钟
  3 分 58 秒（实测，取 GitHub 的运行计时）。20:01 UTC 是北京时间的 04:01，恰好是
  `0 4 * * *` 这条按北京时间读的时刻，与 cron 写明的 UTC 时刻对不上。合并后的
  2026-12-05 12:00 UTC 与 2026-12-06 04:00 UTC 两个时刻，截至实查时都没有对应的
  运行。定时会触发，但不按 cron 写的时刻，原因未查。GitHub 文档写明：高负载时
  定时会延迟，负载足够高时排队的运行会被丢弃，并建议避开整点，而 cron 落在整点。
  公共仓库 60 天没有活动时，定时工作流会被自动停用。

查定时运行（上面那一条是目前唯一的一次）：

```bash
gh run list --repo tadki/godot-qa-toolkit --workflow ci-realmachine.yml --event schedule
```

**手动触发**有两个布尔输入 `loop` 与 `probe_webhook`，缺省都是 `false`。都不勾是
完整的一轮；勾了哪个，就只跑对应的那一个作业，其余全部跳过。走 Actions 页面
（`ci-realmachine` → Run workflow），或用命令：

```bash
# 完整的一轮
gh workflow run ci-realmachine.yml --repo tadki/godot-qa-toolkit --ref master
# 只跑通路自检
gh workflow run ci-realmachine.yml --repo tadki/godot-qa-toolkit --ref master \
  -f probe_webhook=true
# 只跑定向循环
gh workflow run ci-realmachine.yml --repo tadki/godot-qa-toolkit --ref master \
  -f loop=true
```

`--ref` 指向哪个分支，就跑那个分支上的工作流文件。工作流有改动的 PR 合并之前，把
`master` 换成分支名，跑的才是新版本。

- **装 Godot 先校验再安装。** 缓存未命中时，三个装 Godot 的作业（分片、显式失败
  演示、定向循环）都调 `tests/ci/install_godot.sh`：下载官方 zip，先按 sha512
  校验，校验不过就非零退出、不安装；校验通过才解压安装。期望的校验值与版本钉在
  工作流 `env` 的同一处（`GODOT_SHA512` 与 `GODOT_VERSION`）；校验值取自 Godot
  官方发布的 `SHA512-SUMS.txt`（官方不发布 sha256 的清单）。缓存 key 带上校验值，
  版本或校验值一变缓存就失效；缓存命中时跳过下载与安装，复用的是校验过的二进制。
  升级 Godot 时改 `GODOT_VERSION` 与 `GODOT_SHA512` 两处。
- **前置显式失败**：`standalone-shards` 先过预检 `tests/ci/ci_preflight.sh`。缺引擎、
  引擎版本不是 4.6.x、缺 GUT 来源（`KOL_CHECKOUT_TOKEN` 不可用时 KOL 检出被跳过）
  都具名拒绝，不静默绿。`negative-probes` 把三条拒绝路径各演示一次：运行器缺引擎
  退出 2、预检缺 GUT 退出 1、校验值不对时安装脚本非零退出且目标位置不出现二进制；
  哪一条没有按预期拒绝，该作业就失败。演示第三条要再下载一次官方 zip。
- **看结论**：`standalone-aggregate` 的退出码，以及日志里聚合的判定行（字段同上
  文）。分片作业全绿不等于门绿。聚合 JSON、分片 JSON 与各段耗时
  （`timings-sa-*.json`）作为工件上传：`gate-sa-shard-<片号>` 与
  `gate-sa-aggregate`，保留 30 天。
- **同一分支同时只跑一轮。** `concurrency` 组按分支，新的一轮会取消进行中的一轮。
  要手动跑定向循环或自检，先等正在进行的那一轮结束。
- **取消也算没过。** 作业撞上 `timeout-minutes`（分片 25 分钟、聚合 10 分钟）被
  GitHub 取消时，运行的结论是 `cancelled`，在 GitHub 上显示为灰色而不是红色。它
  仍然是一次没过的门，红源通知会为它发。整个运行被取消（被新一轮顶掉，或有人手动
  取消）时不发通知。
- **定向循环**：手动触发时把输入 `loop` 设为 `true`，常规作业全部跳过，只跑
  `c3r13-loop`：把 `test_c3r13_map_source_entries.py` 的两条真机用例连续跑 10 次，
  保留每轮现场工件（`c3r13-loop-keep`，保留 14 天）。它最初是为复现 c3r13 的侧车
  闪红加的；闪红的根因已查明并修复（见下文 D-003），作业目前保留，一轮约 10 分钟。
  它在检出目录里直接跑真机用例，与「真机命令在 `/tmp` 下无 `.git` 的副本上跑」
  的约定不符，是有意的例外。
- **红源通知**：`notify-red` 在 `standalone-shards`、`standalone-aggregate`、
  `negative-probes`、`c3r13-loop` 任一结果为 `failure` 或 `cancelled` 时运行，经
  webhook 通知 Multica 里负责处理红源的 Atlas（接收端是一个只由 webhook 触发的
  autopilot）。负载带仓库、运行链接、运行号和出错的作业名。
  - 入口是自签证书的 HTTPS 入口。地址与证书放在仓库 secret
    `MULTICA_AUTOPILOT_WEBHOOK_URL` 与 `MULTICA_AUTOPILOT_WEBHOOK_CA`，不写进
    仓库、日志或工作流输出；CI 的请求必须带这张证书做校验。
  - 日志只打印状态行 `webhook notify: curl rc=<rc>, HTTP status=<code>`，2xx 才接着
    打印 `webhook notify delivered`。通知步骤是 `continue-on-error`：通知失败不改变
    门的结论，`notify-red` 作业本身也仍显示成功，所以送达与否要看这两行日志。
  - 地址的 secret 为空时跳过（`webhook skipped`）；证书的 secret 为空时具名失败。
  - 通路的搭建与撤掉办法记在 issue 里（SEE-1695、SEE-1702 的网络改动说明），不写进
    仓库。
  - 送达在 CI 上验证过一次，用的是人为制造的红
    （[run 47497726347](https://github.com/tadki/godot-qa-toolkit/actions/runs/47497726347)，
    被依赖的作业超时被取消，通知返回 200）；整轮被取消的一次
    （[run 47498192275](https://github.com/tadki/godot-qa-toolkit/actions/runs/47498192275)）
    没有发通知。通知在自然的红下的送达至今没有发生过，也就没有验证到：合并后的
    真机门运行都是绿的。
- **通路自检**：手动触发时把输入 `probe_webhook` 设为 `true`，只跑 `webhook-probe`：
  向同一个入口、用同一张证书 POST 一份测试负载（带 `probe: true`），打印
  `webhook probe: curl rc=<rc>, HTTP status=<code>`，2xx 才算自检通过，否则该作业
  红；两个 secret 任一为空时自检作业也红。这是从 GitHub 一侧验证入口可达的唯一
  手段。每跑一次自检，接收端的 autopilot 就会起一次 run，属预期，不要拿它做例行
  检查。自检返回过 200 两次：代码头 `215c68b` 上一次
  （[run 47498360407](https://github.com/tadki/godot-qa-toolkit/actions/runs/47498360407)），
  合并后从 master 发出一次
  （[run 47513269144](https://github.com/tadki/godot-qa-toolkit/actions/runs/47513269144)）。

**耗时实测**（实测；整轮墙钟取 GitHub 计时接口的 `run_duration_ms`）。8 片形态
整轮全绿的运行，合并前 6 次在 217 到 226 秒之间；合并后 3 次：master 上 198 秒
（[run 47512881633](https://github.com/tadki/godot-qa-toolkit/actions/runs/47512881633)），
分支上 217 秒
（[run 47516747000](https://github.com/tadki/godot-qa-toolkit/actions/runs/47516747000)，
走的是缓存未命中路径）与 227 秒
（[run 47550810011](https://github.com/tadki/godot-qa-toolkit/actions/runs/47550810011)，
代码头 `65e822e`；受测头 `74cb4df` 与它内容一致）。运行之间有波动。代码头
`65e822e` 这一轮的分段：

| 段 | 墙钟（秒） |
|---|---|
| `standalone-shards` 八片，片号 0 到 7（门内计时） | 131 / 131 / 146 / 147 / 169 / 165 / 176 / 130 |
| `standalone-shards` 八片（作业起止，含装环境） | 147 / 144 / 170 / 162 / 190 / 187 / 196 / 150 |
| `standalone-aggregate` | 8（门内计时）/ 25（作业起止） |
| `negative-probes` | 21（作业起止） |
| 整轮 | 227 |
| 各作业墙钟之和 | 1392（约 23.2 分钟，按作业起止时间戳） |

按合并后三次运行推算，每天两次大约 45 到 46 个 runner 分钟（估计）。

缓存的两条路径都在 CI 上走过。缓存未命中时，每个作业的日志是
`Cache not found for input keys: godot-Linux-4.6.2-stable-<校验值>` →
`install_godot: verifying sha512` → `godot.zip: OK` →
`install_godot: checksum OK, installing`；缓存命中时是
`Cache restored from key: godot-Linux-4.6.2-stable-<校验值>`，安装步骤跳过。显式
失败演示里校验值不对的那一条是
`sha512sum: WARNING: 1 computed checksum did NOT match` → `godot.zip: FAILED` →
`install rc=1 (expect non-zero = refused at checksum)`。

Owner 2026-12-05 裁决后的定位：PR 合入只检查快车道，这一点不变；真机面每天两次在
CI 上检查，跑红经 webhook 通知 Atlas 安排处理，通知机制做在 GitHub CI 这一侧。

## D-003 到 D-006：裁决与处置结果

Owner 2026-12-05 裁决：剩下的四件都按建议处理，要修的在本 issue 里修，不单开
issue。四件都已修完，代码头 `65e822e`。

- **Godot 官方 zip 下载先校验再安装（D-004 之一）。** 做法见上文「装 Godot 先校验
  再安装」。钉的校验值与 Godot 官方 `SHA512-SUMS.txt` 里
  `Godot_v4.6.2-stable_linux.x86_64.zip` 的条目逐字一致。
- **录制件内嵌 GUT 字体与图标的来源与许可声明（D-004 之二）。** 声明在
  `tests/unit/recordings/c3r6/PROVENANCE.md`，见上文「模板件里内嵌的 GUT 字体与
  图标数据」。立声明时录制件没有改、没有重录；SEE-1705 M7 重录后声明按新件复核，见
  声明末尾「重录记录」。
- **快车道不再往 `/tmp` 留目录（D-005）。** 门目录根可以注入（`GQT_GATE_TMP_ROOT`），
  缺省仍是 `/tmp`，真机跑法的行为不变；门单测把根指到 pytest 的 `tmp_path`。实测
  快车道全量跑前跑后 `/tmp/see1684-gate-*` 的目录名集合不变。此前一次全量会留 19
  个目录：10 个隔离目录、9 个账本目录，都出自
  `tests/unit/test_isolation_runner_gate.py`。
- **持槽窗口用例的时序偶发（D-006）。** 必需检查上
  `tests/unit/test_see1674_gate_perleg.py::TestGateHeldThroughLegInclBoot::test_slot_held_from_engine_spawn_until_leg_completes`
  偶发判红（「探到空槽 1 次」）。根因在用例的采样判据，产品没有问题：产品在腿
  工作完成之后、`run_leg` 返回之前就在 `finally` 里放槽，这段合法尾窗实测 0.7 到
  19.8 毫秒，与用例 20 毫秒的采样周期同量级，用例却拿「跑腿的线程还活着」当「腿
  还在进行」。修复（`7217e4b`，只改测试）：判红定界改成「腿工作还没完成」
  （`state.legs_run == 0`）期间探到空槽才算违规，三条断言都没有放宽；另加一条
  负对照，在腿工作没完成时注入提前放槽，用例必须变红。修复后该用例本机连续 300
  次加 CPU 受压 100 次 0 失败，QA 复跑 75 次全绿、负对照 20 次全部变红。
- **c3r13 的 csv 侧车闪红（D-003）。** `test_c3r13_map_source_entries.py` 的两条
  用例在 CI 上低频闪红，报
  `production content drift — ['changed:data/table.en.translation']`。根因在测试
  夹具：它写了一张**没有 `.import` 声明的裸数据表** `data/table.csv`，Godot 对裸
  csv 套缺省的翻译表导入器；csv 改动后的第一次引擎导入以 Godot 内部错误
  （`Condition "bucket_table_size == 0"`）中途失败，`.import` 更新与翻译侧车落盘
  的先后不确定，地图指纹若在落定前取，落定的写入就成了 run 期的内容漂移。KOL 仓
  里 29 张数据表 csv 全部显式声明 `importer="keep"`（2026-11-13 的约定），没有裸
  csv，这个错误在真实项目里不会出现。修复：夹具的数据表照 KOL 约定补
  `importer="keep"` 的 `.import` 声明（不再套翻译导入器、不产生侧车）；对照实验
  实证旧夹具每轮改动后首次导入都带 2 次内部错误、改对后全部轮次为 0。产品代码
  不变。
