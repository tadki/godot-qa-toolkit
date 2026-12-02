# 测试侧约定：两条车道、静态 lint 与运行态门

本库自测（`tests/`）分两条车道：**快车道**不拉真引擎，默认命令只跑它；**真机组**
拉真实 Godot，必须显式选择。车道的实现是 `pyproject.toml`、`tests/conftest.py` 与
`tests/support/real_godot.py`；静态 lint 门在
`tests/unit/test_atomization_lint_see1658.py`（规则实现于
`tests/unit/lint_rules_see1658.py`），运行态门在 `tests/ci/isolation_runner.py`。
真机用例从 SEE-1684（M4）起统一采用**只读模板 + 每条用例真拷贝**；规则变了就同一
PR 改代码和本文，两者不一致时以代码为准。

## 两条车道

| 车道 | 怎么选 | 用例 | 引擎 | 进 CI |
|---|---|---|---|---|
| 快车道 | 默认，`pytest tests/` | 未标记 `real_godot` 的全部用例 | conftest 注入的 stub，不拉真引擎 | 是 |
| 真机组 | 显式，`pytest tests/ -m real_godot` | 带 `real_godot` marker 的用例 | 真实 Godot | 否 |

- **默认只跑快车道。** 未传 `-m` 时选择式是 `not real_godot`；命令行传了 `-m`
  就以传入的为准。两组不相交，并集是全部用例。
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

截至 SEE-1684（M4，代码头 `2362877`），干净副本的全量收集为 **4097 条**：
快车道 **4045 条**，真机组 **52 条**、分布在 17 个文件。这 52 条分三部分：
49 条 / 15 个文件是 M1 之前带引擎可用性门槛的用例；1 条 / 1 个文件
（`test_c3r14_qa_defects.py`）原先没有门槛却会触引擎，M1 给它补了 marker；
2 条 / 1 个文件（`test_see1674_cap60.py`）是 M2 新增的常驻目录面上限用例。
钉死的只有真机组条数（见下文 S1），其余数字随用例增减。

## 常用命令

以下命令都在仓库根目录执行，`PYTHONPATH="$PWD/src"` 保证测的是当前这棵树。
`addopts` 已带 `-q`，命令行再传 `-q` 会叠成 `-qq`，末尾的统计行就没了。

```bash
# 快车道（默认）：不需要 Godot
PYTHONPATH="$PWD/src" python3 -m pytest tests/

# 真机组：单个文件，或整组
PYTHONPATH="$PWD/src" python3 -m pytest tests/unit/test_see1606_p2r1_d2_battery.py -m real_godot
PYTHONPATH="$PWD/src" python3 -m pytest tests/ -m real_godot

# 静态 lint 门单独跑
PYTHONPATH="$PWD/src" python3 -m pytest tests/unit/test_atomization_lint_see1658.py

# 三向收集对账：前两行相加等于全部用例；第一行与第三行应相同
PYTHONPATH="$PWD/src" python3 -m pytest tests/ --collect-only -v | tail -1
PYTHONPATH="$PWD/src" python3 -m pytest tests/ -m real_godot --collect-only -v | tail -1
PYTHONPATH="$PWD/src" python3 -m pytest tests/ -m "not real_godot" --collect-only -v | tail -1

# 看没有引擎时的行为：预期全部 errors、退出码 1，报 real godot binary unavailable
GQT_GODOT_BIN=/nonexistent/godot PYTHONPATH="$PWD/src" \
  python3 -m pytest tests/unit/test_see1606_p2r1_d2_battery.py -m real_godot
```

## 静态 lint 门

位置是 `tests/unit/test_atomization_lint_see1658.py`，现有 23 个 pytest 用例；
规则实现集中在 `tests/unit/lint_rules_see1658.py`。它做纯 AST 与文本扫描，不需要
Godot，随默认的 `pytest tests/` 一起跑；CI（`.github/workflows/ci-pytest.yml`，
Python 3.10 / 3.11 / 3.12 三档）跑的就是快车道，所以每次都过这道门。

| 规则 | 查什么 |
|---|---|
| S1 | `real_godot` 已注册；带它的用例条数等于钉死值 `MARKED_COUNT_PIN`（现值 52）。增删真机用例须同一 PR 改钉死值 |
| S1b | `--strict-markers` 真生效：未注册的 marker 让收集报错 |
| S2 | 不得有引擎可用性 skip（`pytest.skip` / `skipif` / `xfail`，含把理由放进变量的写法）；不得自带探测（`shutil.which("godot")`，真机用例里直读 `GQT_GODOT_BIN`）。`tests/support/` 不受限 |
| S3 | 真机用例实际能拿到的非 function 夹具只能来自只读模板工厂白名单或已登记的 `tmp_path_factory`；覆盖签名、`usefixtures`、function 夹具转手与 autouse，识别位置参数、关键字和模块常量 scope。显式消费链上的白名单夹具按**实际生效定义是否引用模板工厂**判定，不是只认名字 |
| S4 | 不得 import 其它 `test_*` 模块。跨文件共享的 helper 放 `tests/support/` |
| S5 | 标记文件不得直接用 `subprocess` 拉引擎；识别模块/成员别名与多轮赋值别名、`run` / `Popen` / `call` / `check_call` / `check_output` / `getoutput` / `getstatusoutput`、探测调用绑定的引擎变量和字面量引擎 argv。只拦引擎调用，`python -m` CLI、`cp`、Python 假宿主等非引擎子进程不误报 |
| S6 | 不得写死本机路径（`/mnt/d/GodotProjects`、`/home/jerry`，含同一位置的用户名、挂载点、Windows 盘符等别种拼法） |
| S7 | 全部标记文件（当前 17 个）中，真机用例可达的引擎子进程 env 只经 `engine_subprocess_env` 构造；AST 拦截整表复制、展开、合并、裸别名与整表传递等语义等价变体，不再按几个字面量匹配 |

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

已知边界：S3 尚未建模类内用例的类级夹具消费者上下文；当前 17 个标记文件没有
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

## 运行态门：standalone / order / selftest

入口是 `tests/ci/isolation_runner.py`，判定覆盖 G1–G5：

| 模式 | 跑法与判据 |
|---|---|
| `standalone` | 52 条标记用例逐条独立进程冷跑，独立 HOME / XDG / TMPDIR；检查 G1 引擎账大于 0（仅 `--version` 的用例具名披露）、G4 模板快照与克隆 inode、G5 环境和登记全局零泄漏 |
| `order` | 全部 17 个标记文件按正序、逆序各两轮（`forward1` / `forward2` / `reverse1` / `reverse2`）；比较各轮 nodeid 红集、同序 A/A 稳定性与收集完整性，同时检查 G4 / G5 |
| `selftest` | 运行器只在 run 副本写入环境污染对，验证 G3 四向：受害单跑绿 → 合跑红且点名受害 → 中和后合跑回绿 → 污染单跑绿；交付树不注入 |

**挂载位置：只在有真实 Godot 与 GUT addon 的宿主上，于 QA 最终头执行；不进入
现有 CI。** 运行器每次从 `--project-root` 按内容供给一个无 `.git`、无硬链接的
`--run-root` 真副本。`--run-root` 必须位于 `/tmp` 下，且与项目根互不包含；不要把它
指向交付树或任一项目目录的祖先。调用前显式设置引擎和 GUT 来源：

```bash
export GQT_GODOT_BIN=/path/to/godot
export GQT_FORMS_GUT_DIR=/path/to/KingOfLikes-Godot/addons/gut
export PYTHONUSERBASE="${PYTHONUSERBASE:-$HOME/.local}"
export PYTHONPATH="$PWD:$PWD/src"

# 输出目录必须为本轮新建的空目录，避免旧分片混入 aggregate。
test ! -e /tmp/see1684-gate && mkdir /tmp/see1684-gate
```

长跑用 `--slice <idx>:<count>` 分片：`idx` 从 0 开始，`count` 是每批数量，不是
批数。standalone 按**用例**切片；order 按**文件**切片，验收口径要求每片至少 2 个
文件、全部 17 文件和四轮都跑到。每个分片命令都会重新供给 run 副本；同一模式的
所有分片使用同一个 `--out` 前缀，最后以 `--aggregate` 的结果为准。汇总要求每条
用例（order 则是每轮每条用例）恰好出现一次，重复、缺口或缺轮退出 2。

```bash
# standalone：本例 9 条/片；再依次跑 1:9、2:9、3:9、4:9、5:9（末片 7 条）。
python3 tests/ci/isolation_runner.py standalone \
  --project-root . --godot "$GQT_GODOT_BIN" \
  --run-root /tmp/see1684-gate/standalone-run \
  --out /tmp/see1684-gate/standalone.json --slice 0:9

# 六片全部完成后汇总；分片自身的红/超时/引擎账为零也会立即返回非 0。
python3 tests/ci/isolation_runner.py standalone \
  --project-root . --godot "$GQT_GODOT_BIN" \
  --run-root /tmp/see1684-gate/standalone-run \
  --out /tmp/see1684-gate/standalone.json --aggregate

# order：本例 3 文件/片、单跑 forward1；再覆盖 slice 0:3…5:3 与四轮的全部组合。
python3 tests/ci/isolation_runner.py order \
  --project-root . --godot "$GQT_GODOT_BIN" \
  --run-root /tmp/see1684-gate/order-run \
  --out /tmp/see1684-gate/order.json --slice 0:3 --round forward1

# 6 片 × 4 轮全部完成后汇总；缺任一片或任一轮都不能判绿。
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

standalone 聚合绿的判据行是 `failed=0`、`timeout=0`、`run_error=0`、
`engine_ledger_zero=0`、`not_collected=0`、`g5=0`、`g4=0`；order 还要求
`missing=0`、`forward_reverse_diff=0`、`aa_unstable=0`、`red_face=0`。
`rc>0` 而 JUnit 无红会记为 `run_error`，不得把进程异常当成无失败。运行器及其探针
在 `/tmp` 创建的隔离目录由调用方在验收结束后清理。
