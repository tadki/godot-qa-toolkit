# SEE-1684 探索报告 C：gqt 的 support / conftest / lint 门 / 文档落点（只读）

- 来源：Phase 1 只读探索（并行子代理产出，Leader 未逐条复核；标注 ★ 的条目 Leader 另行核实）。
- 对象：`godot-qa-toolkit` 头 `a647af7`。零写入、零实跑。

## 1. env 工厂与共用 HOME

`engine_subprocess_env(extra, home_root, keep_gqt_switches, godot_bin)` 在 `tests/support/real_godot.py:74-106` ★。它先剔除 `GQT_*` 开关（:87-88），再把 HOME、三个 `XDG_*_HOME`、TMPDIR 指到同一根下（:92-101），`godot_bin` 非空则注入 `GQT_GODOT_BIN`（:102-103），`extra` 最后覆盖（:104-105）。

**共用机制** ★：`home_root` 为空时，根固定是 `$(GQT_REALMACHINE_TMP 或 tempfile.gettempdir())/gqt-real-godot-home`（:89-91）。函数不返回根路径，也不清理；`GQT_REALMACHINE_TMP` 全仓只有这一处引用，没有调用方设置。所以不传 `home_root` 的调用方共用同一个 HOME / XDG / TMPDIR，跨用例、跨进程、跨次运行都延续。

| 调用方 | 传参 | 隔离根 |
|---|---|---|
| `tests/unit/test_c3_integration_see1631.py:185` | 只传 `godot_bin` | 共用 |
| `tests/unit/test_c3_integration_see1631.py:250` | 只传 `godot_bin` | 共用 |
| `tests/unit/test_see1674_cap60.py:377` | 无参 | 共用；同一份 env 还在 :386 传给 `WorkerSession(env_extra=…)` |
| `tests/unit/test_c3r14_qa_defects.py:560-566` | `extra` + `home_root=tmp_path` | 用例独立 |
| `tests/unit/test_c3r13_map_source_entries.py:154-156` ★ | `extra` + `home_root=home` | 模块内共享（`home` 来自 module 级夹具，:105-111） |
| `tests/unit/test_c3r6_fakekill_see1631.py:25` | 只 import，无调用 | 实际用自带的 `_child_env`（:58-66）手搓 `GQT_` 过滤 |

**GUT 缺省路径** ★：`gut_addon_src()`（:52-62）先看 `GQT_FORMS_GUT_DIR`，否则取 `Path.home()/tools/KingOfLikes-Godot/addons/gut`，以 `gut_cmdln.gd` 在场为准。`Path.home()` 在 pytest 进程里求值，所以 pytest 本身跑在隔离 HOME 下时缺省路径不存在，`require_gut_addon_src()`（:65-71）具名失败 `real GUT addon unavailable`，必须显式设 `GQT_FORMS_GUT_DIR`。另有一处绕开单源：`tests/unit/test_c3r14_qa_defects.py:556` 直接读这个变量，没设就不拷 GUT。

## 2. 分组机制

- **注册与默认反选** ★：`tests/conftest.py:18-34` 的 `pytest_configure` 登记 marker，`markexpr` 为空时设成 `not real_godot`；命令行传了 `-m` 以传入为准。
- **strict**：`pyproject.toml:43` 的 `addopts` 带 `--strict-markers`；`testpaths = ["tests"]`（:37）。全仓只有这一个 conftest。
- **强制 stub** ★：`tests/conftest.py:37-52` 的 autouse 夹具，节点带 `real_godot` 就不动，否则把 `GQT_GODOT_BIN` 指到新写的假二进制。它只覆盖 env，不拦 PATH 上的 `godot`。
- **无引擎** ★：`require_real_godot()`（`real_godot.py:41-49`）经 `real_godot_bin()`（:23-38，`GQT_GODOT_BIN` 优先、否则 `shutil.which`，实跑一次 `--version`，输出含 `stub` 不算）拿到 `None` 时抛 `RuntimeError("real godot binary unavailable…")`，是 error 不是 skip。没有缓存，每次调用都真跑 `--version`。

## 3. lint 门（`tests/unit/test_atomization_lint_see1658.py`）

`MARKED_COUNT_PIN = 52`（:19）★。共 7 个用例 ★：S1 两个（:50、:80）、S1b（:87）、S2（:179）、S4（:256）、S6（:276）、S7（:306）。

**扫描域** ★：`_iter_test_py()`（:31-40）遍历 `tests/**/*.py`，产出带全前缀的 `tests/…` 路径，跳过规则文件自身。白名单必须用这个前缀形态（:22-25）。

| 规则 | 做法 |
|---|---|
| S1 | 子进程收集计数（:57-77），未指定 cwd，用相对路径 `tests/` |
| S2 | `tests/support/` 整体豁免（:182）。(a)(b) 是文本字面量：三种 skip 前缀、六个探测函数名（:185-193）；(c)–(e) 只对 `test_*.py` 走 AST；(e) 只认 `GQT_GODOT_BIN` |
| S4 | AST：import 的首段以 `test_` 开头即违规（:256-270） |
| S6 | 纯文本：两个字面量加三条正则（用户名、挂载点、盘符的别种拼法，:278-289） |
| S7 ★ | 只扫 `tests/unit/` 里文本含 `real_godot` 和 `def test_` 的文件（:311-315）；命中三个字面量之一即违规（:308、:321-322） |

**S7 的三个字面量** ★：`os.environ.items() if not k.startswith("GQT_")`、`dict(os.environ)`、`dict(_os.environ)`。

**S2 加强的手法**（可照搬到 S7）：

- AST 定位 skip 家族调用，含模块级 `pytestmark`（:136-153）。
- 对调用里的字符串实参跑正则族 `_SKIP_REASON_SIG`（:123-129）：大小写不敏感，`godot|gut|engine` 与 `unavailable|missing…` 在 40 字符内双向邻接。
- 字符串经模块级变量转手的一步回溯（:156-165）。
- 从 `support.real_godot` import 的探测名被用作条件（:168-176）。

S6 的加强只是正则族，没有 AST。

**S7 现在会漏的形态**（按字面量推断，未实跑）：

- `os.environ.copy()`、`{**os.environ}`、`dict(os.environ, K=1)`、`dict(os.environ.items())`、`os.environ | {…}`。
- `env = os.environ` 别名、`from os import environ`、换行写的推导式、`import os` 的其它别名。
- 结构性缺口一：`tests/bdd/test_see1550_forms.py` 是标记文件，却不在 S7 扫描域。
- 结构性缺口二：标记判定靠子串，import 了 `tests.support.real_godot` 的未标记文件也被当成标记文件。

## 4. S3、S5 的落点

**可复用**：`_iter_test_py`、`_TEST_MODULE`（:133）、`MARKER`、白名单集合的写法。`_parse`（:43）定义了没人调用 ★。

**既有约束**：

1. 「标记文件」现在有两份手写文本判定，扫描域不同（S2(e) 是全部 test 模块，S7 只 `tests/unit/`）。S3、S5 宜抽一个按 AST 认 `pytestmark = pytest.mark.real_godot` 和装饰器的公共函数，四处共用，否则 bdd 那个文件还会漏。
2. S2 豁免整个 `tests/support/`，S3 的白名单则要认「夹具定义所在的文件」。conftest 的 `bdd_state` 是 function 级（`conftest.py:55-59` ★）。
3. `tests/ci/isolation_runner.py` 建好后自动进扫描域：S2(a)(b)、S4、S6 生效，里面不能有探测名、skip 字面量、本机路径。它的单测若放 `tests/unit/`，全规则生效并改变三向收集的快车道数。
4. S3、S5 的负对照要写成不带 marker 的 lint 用例，否则会动钉死值。
5. S1b 运行时会往 `tests/unit/` 写一个临时探针再删（:95-111 ★），运行态门若对仓库树做快照要避开。

**既有欠账**：`test_s2_…` 有 72 行（:179-250），超 50 行；其余用例都不超 30 行。加两条后 lint 共 9 个用例。

## 5. `docs/testing.md` 落点（124 行）

| 位置 | 现在的内容 | 文档轮要动 |
|---|---|---|
| :30-34 | 截至 M2 的 3785 / 3733 / 52 | 数字已过时（M3 后是 3995 / 52 / 3995） |
| :62-67 | lint 门「7 个 pytest 用例」 | 改条数 |
| :69-76 | 规则表（S1、S1b、S2、S4、S6、S7） | 加 S3、S5 |
| :78-80 | 现有边界：S7 按字面匹配；夹具作用域、模板写入、用例顺序不在本门内 | S7 加强后改写；后三项归运行态门 |
| :90 | `engine_subprocess_env(...)` 说明 | 换成模板加克隆的约定 |
| :92-100 | 写真机用例五步；第 3 步写明不传 `home_root` 就共用一个根 | 第 2、3 步重写 |
| :102-124 | 示例代码（`copytree` 拷 GUT、`engine_subprocess_env(home_root=tmp_path)`） | 重写 |
| 无 | 运行态门三模式的用法 | 新增一节 |

`README.md:205`、:232、:238 只有指针，没有规则细节。

## 范围外一笔

`tests/support/map_builders.py:28-29` 的 `build_map` 直接拉引擎做导入且不传 `env`，继承 pytest 进程的整个环境（含真实 HOME 和 conftest 写入的 `GQT_*`）。它在 S2 豁免域和 S7 扫描域之外；S5 要不要管 support 里的直拉，需要定。

## Leader 核实记录（2026-12-02，头 `a647af7`）

- ★ 标记条目已对照源码逐行核实：`real_godot.py` 全文、`tests/conftest.py` 全文、lint 门全文。
- 未核实的条目：第 1 节调用方表中除 c3r13 外的五处行号、`pyproject.toml` 的行号、第 5 节 `docs/testing.md` 的行号、`README.md` 的行号。使用前以分支直读为准。
