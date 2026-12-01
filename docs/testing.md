# 测试侧约定：两条车道与静态 lint 门

本库自测（`tests/`）分两条车道：**快车道**不拉真引擎，默认命令只跑它；**真机组**
拉真实 Godot，必须显式选择。车道的实现是 `pyproject.toml`、`tests/conftest.py` 与
`tests/support/real_godot.py`，静态 lint 门是
`tests/unit/test_atomization_lint_see1658.py`（SEE-1658 §SPEC-004 / 017，SEE-1663
M1 落地）。规则变了就同一 PR 改代码和本文；两者不一致时以代码为准。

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

截至 SEE-1674（M2）：全部用例 3785 条，快车道 3733 条，真机组 52 条、分布在
17 个文件。这 52 条分三部分：49 条 / 15 个文件是 M1 之前带引擎可用性门槛的
用例；1 条 / 1 个文件（`test_c3r14_qa_defects.py`）原先没有门槛却会触引擎，
M1 给它补了 marker；2 条 / 1 个文件（`test_see1674_cap60.py`）是 M2 新增的
常驻目录面上限用例。钉死的只有真机组条数（见下文 S1），其余数字随用例增减。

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

位置是 `tests/unit/test_atomization_lint_see1658.py`，7 个 pytest 用例。它做纯 AST
与文本扫描，不需要 Godot，随默认的 `pytest tests/` 一起跑；CI
（`.github/workflows/ci-pytest.yml`，Python 3.10 / 3.11 / 3.12 三档）跑的就是
快车道，所以每次都过这道门。

| 规则 | 查什么 |
|---|---|
| S1 | `real_godot` 已注册；带它的用例条数等于钉死值 `MARKED_COUNT_PIN`（现值 52）。增删真机用例须同一 PR 改钉死值 |
| S1b | `--strict-markers` 真生效：未注册的 marker 让收集报错 |
| S2 | 不得有引擎可用性 skip（`pytest.skip` / `skipif` / `xfail`，含把理由放进变量的写法）；不得自带探测（`shutil.which("godot")`，真机用例里直读 `GQT_GODOT_BIN`）。`tests/support/` 不受限 |
| S4 | 不得 import 其它 `test_*` 模块。跨文件共享的 helper 放 `tests/support/` |
| S6 | 不得写死本机路径（`/mnt/d/GodotProjects`、`/home/jerry`，含同一位置的用户名、挂载点、Windows 盘符等别种拼法） |
| S7 | `tests/unit/` 下带 marker 的用例文件里，子进程 env 只经 `engine_subprocess_env` 构造；自抄 env 过滤惯用法的写法会被点名 |

现有边界：S7 按字面匹配，`os.environ.copy()`、`{**os.environ}` 这类等价写法不在
检查内；S2 的 env 直读检查只作用于带 marker 的用例模块。夹具作用域、对项目模板的
写入、用例之间的顺序不在本门范围内。

## 新增真机用例

引擎、GUT 来源、子进程 env 只从 `tests/support/real_godot.py` 取：

| 入口 | 用途 | 缺失时 |
|---|---|---|
| `require_real_godot()` | 真引擎路径 | 具名失败 `real godot binary unavailable` |
| `require_gut_addon_src()` | GUT addon 目录；`gut_addon_src()` 是返回 `None` 的版本 | 具名失败 `real GUT addon unavailable` |
| `engine_subprocess_env(...)` | 真机子进程 env：默认剔除 `GQT_*` 开关，HOME / XDG / TMPDIR 指向隔离根；`godot_bin` 非空时注入 `GQT_GODOT_BIN`，`extra` 最后合并 | — |

写一条真机用例：

1. 标 marker：整文件用 `pytestmark = pytest.mark.real_godot`，单条用
   `@pytest.mark.real_godot`。
2. 项目建在用例自己的临时目录里，GUT addon 从来源拷进去，不写来源仓库。
3. 隔离根每条用例传自己的 `home_root`；不传时所有调用方共用
   `gqt-real-godot-home` 这一个根。
4. 同一 PR 把 `MARKED_COUNT_PIN` 改成新的条数。
5. 跑一遍 lint 门和三向收集对账（命令见上文）。

```python
import shutil

import pytest

from tests.support.real_godot import (
    engine_subprocess_env,
    require_gut_addon_src,
    require_real_godot,
)

pytestmark = pytest.mark.real_godot


def test_demo(tmp_path):
    godot = require_real_godot()         # 无真引擎：具名失败，不 skip
    gut_src = require_gut_addon_src()    # 无 GUT addon：具名失败，不 skip
    proj = tmp_path / "proj"
    (proj / "addons").mkdir(parents=True)
    shutil.copytree(gut_src, proj / "addons" / "gut")
    env = engine_subprocess_env(home_root=tmp_path, godot_bin=godot)
    ...  # 在 proj 上拉引擎、跑 GUT，断言行为
```
