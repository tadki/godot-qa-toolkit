# 测试侧约定：静态 lint 门与新增真机用例

本文讲三件事：静态 lint 门查什么（S1–S8、E1–E4 与 D1–D5）、未定义名静态门怎么跑、
以及新增真机用例怎么写。S 家族（真机测试纪律）与 L 家族（SEE-1772 源码
边界契约 L1–L10，判定语义与扫描域见 `tests/unit/lint_rules_see1772.py`
模块说明；D 家族见同目录 `lint_rules_see1771.py`）共用同一套
`lint_rules_*` / `test_atomization_lint_*` 组织形态；
车道归属、CI
触发与常用命令见 [README.md](README.md)；真机组的正式跑法见
[testing-gate.md](testing-gate.md)。

## 静态 lint 门

位置是 `tests/unit/test_atomization_lint_see1658.py`（17 条）、
`tests/unit/test_atomization_lint_rev15_see1658.py`（6 条）与
`tests/unit/test_atomization_lint_s8_see1704.py`（7 条），合计 30 个
pytest 用例；规则实现集中在 `tests/unit/lint_rules_see1658.py`（S1–S4、S6 与 AST 标记面
识别）、`tests/unit/lint_rules_see1658_s5_s7.py`（S5、S7）和
`tests/unit/lint_rules_see1658_s8.py`（S8）。它做纯 AST 与文本扫描，
不需要 Godot，随默认的 `pytest tests/` 一起跑；CI（`.github/workflows/ci-pytest.yml`，
Python 3.10 / 3.11 / 3.12 三档）跑的就是快车道，所以每次都过这道门。

| 规则 | 查什么 |
|---|---|
| S1 | `real_godot` 已注册；带它的用例条数等于钉死值 `MARKED_COUNT_PIN`（现值 70）。增删真机用例须同一 PR 改钉死值 |
| S1b | `--strict-markers` 真生效：未注册的 marker 让收集报错 |
| S2 | 不得有引擎可用性 skip（`pytest.skip` / `skipif` / `xfail`，含把理由放进变量的写法）；不得自带探测（`shutil.which("godot")`，真机用例里直读 `GQT_GODOT_BIN`）。`tests/support/` 不受限 |
| S3 | 真机用例实际能拿到的非 function 夹具只能来自只读模板工厂白名单或已登记的 `tmp_path_factory`；覆盖签名、`usefixtures`、function 夹具转手与 autouse，识别位置参数、关键字和模块常量 scope。显式消费链上的白名单夹具按**实际生效定义是否引用模板工厂**判定，不是只认名字 |
| S4 | 不得 import 其它 `test_*` 模块。跨文件共享的 helper 放 `tests/support/` |
| S5 | 标记文件不得直接用 `subprocess` 拉引擎；识别模块/成员别名与多轮赋值别名、`run` / `Popen` / `call` / `check_call` / `check_output` / `getoutput` / `getstatusoutput`、探测调用绑定的引擎变量和字面量引擎 argv。只拦引擎调用，`python -m` CLI、`cp`、Python 假宿主等非引擎子进程不误报 |
| S6 | 不得写死本机路径（`/mnt/d/GodotProjects`、`/home/jerry`，含同一位置的用户名、挂载点、Windows 盘符等别种拼法） |
| S7 | 全部标记文件（当前 19 个）中，真机用例可达的引擎子进程 env 只经 `engine_subprocess_env` 构造；AST 拦截整表复制、展开、合并、裸别名与整表传递等语义等价变体，不按几个字面量匹配 |
| S8 | `src/` 内直接拉起 Godot 进程的代码只允许出现在 `gutexec/engine.py`（spawn_godot / run_godot / spawn_resident_worker 原语）。扫描 subprocess 过程创建调用（模块/成员别名与 `<expr>.subprocess` 接缝链都认），argv 判定：argv[0] 非字面量（`sys.executable` 除外）、字面量引擎名、`--headless --import` 特征三类任一命中；实参只看位置实参（与 S5 同口径），`run(args=[…])` 这类关键字写法不在识别面内；git / stat / cp / find / pip 等非引擎子进程不误报。豁免是固定具名条目（文件 + 类限定函数名），当前为空：`gherkin/mutate_runner.py` 的 `_spawn_worker` 经 `engine.spawn_worker_engine` 拉起，`gutexec/resident.py` 的进程创建已并入 `engine.py`；往这两处放回直接拉起的代码都会判红并点名文件与行。新增豁免时每条必须恰好命中一次，零命中或多命中判红 |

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
`GQT_*` 环境键与登记全局是否零差异，由运行态门（[testing-gate.md](testing-gate.md)）
判定，不由静态 lint 代替。

## 隐式状态与测试边界 lint 门（E1–E4，SEE-1773）

位置是 `tests/unit/test_atomization_lint_see1773.py`（E1–E3）与
`tests/unit/test_atomization_lint_seam_see1773.py`（E4a–E4c）；规则实现
在 `tests/unit/lint_rules_see1773.py`（E1–E3）与
`tests/unit/lint_rules_see1773_seam.py`（E4，扫描域 tests/ 全树）。

| 规则 | 查什么 |
|---|---|
| E1 | env 开关登记完整性：`src/` 内 `os.environ` 写点（Subscript Store 赋值与 `setdefault`；`pop`/`del` 是恢复语义不算）的每个 `GQT_*` 键必须在 `cli.py` `_CLI_PROC_ENV_KEYS` 进程级恢复枚举内；枚举条目必须有 src 写点或在 `_DEFENSIVE_RESTORE_KEYS` 防御登记。mutation 旗标开关已上收 `run_switches` 会话槽（module-map §4.1），新增 env 写点漏登记即红 |
| E2 | 模块级可变状态白名单：判定主轴是写点通道（模块作用域赋值名存在 src 内任一写点——`global` 声明、原地变更方法调用、Subscript Store、AugAssign、或经 import 别名解析的跨模块属性写——即状态；无写点的容器常量、`__all__`、工厂缝不判）。状态必须在 `_MUTABLE_STATE_REGISTRY` 逐条登记（含所有权与读写者注释），新增未登记即红、条目陈旧（符号消失或再无写点）即红 |
| E3 | GUT 诊断累积面唯一性：持有者是 `gutexec/diagnostics_ledger.py` 的 `_LEDGERS`（按 `mutation` / `measurement` / `gherkin` 三个域分桶）。写点通道候选里名字含 `_GUT_DIAGNOSTICS` 或 `GUT_DIAGNOSTICS_LEDGER` 的，只能是登记的退役兼容别名：`runner_support` 的 `_LAST_GUT_DIAGNOSTICS` 绑定 `mutation` 桶、`shadowio` 的 `GUT_DIAGNOSTICS_LEDGER` 绑定 `measurement` 桶、`mutate_runner` 的 `_LAST_GUT_DIAGNOSTICS` 绑定 `gherkin` 桶，各与自己那个桶是同一个 list 对象；出现未登记的累积面即红，登记条目消失即红 |
| E4a | tests→src 私有符号引用白名单基线（`seam_baseline_see1773.json`，AST 四通道口径：import 语句级/属性访问级/setattr 字符串级/importlib 级，键 = (test 文件, src 模块, 符号) 的事件计数）。新增键或计数上升即红；下降允许并提示摘基线值；基线键消失即陈旧红。新增私有引用须改走公开 seam 或经 Leader 复核登记基线；引用规则、退役别名的保留条件与仅测试消费的公开符号登记表见[契约入口](../contract.md)第 3 节 |
| E4b | unit 车道引用跨车道驱动内部（tests.integration/tests.ci 包路径、integration+benchmarks 的裸名 import 与 spec 加载、含模块级路径常量）按 `_LANE_ISOLATION_ALLOW` 登记只减不增；新增未登记即红。tests.support 是共享夹具层不在域内；subprocess 跑行为门不在域内 |
| E4c | integration/bdd pytest 收集面内 `sys.path` 插入登记（conftest 已全局插 tests/unit；src 经 editable 安装可导入）——白名单为空集，任何新插入即红 |

## 跨域依赖边界 lint 门（D1–D5，SEE-1771）

位置是 `tests/unit/test_atomization_lint_see1771.py`；规则实现在
`tests/unit/lint_rules_see1771.py`。判定与背景（跨域调用允许形态、
建图正门契约）见 [module-map.md](../architecture/module-map.md) §3.4。

| 规则 | 查什么 |
|---|---|
| D1 | 依赖红线②守卫：`gutexec/` 内 import 只许标准库、包内子模块互引（`from .` level=1）与 `digest`（`from ..digest`、`from .. import digest`、绝对 `godot_qa_toolkit.digest` 三种写法都认）；模块级与函数内延迟同查，越线即红 |
| D2 | 依赖红线③守卫：module-map §3.1 清单九个中立叶模块零包内 import，模块级与函数内同查；叶清单增删与 §3.1、矩阵同一提交 |
| D3 | 跨域 import 白名单：九个业务域之间的 import（模块级或延迟）按 (源文件, 目标模块) 钉语句数，基线 `_CROSS_DOMAIN_BASELINE` 为 SEE-1771 收口交付头的真实边集。新增未登记、语句数变多即红；登记边消失或变少为陈旧条目即红（只摘不增）。目标模块粒度：`from ..measurement.recipe import build_recipe` 记 `measurement.recipe` 一句；新增 import 同模块再一句即语句数 +1 判红，须先登记。D3-M1 对跨业务域 import 单下划线私有名判红，公开名与同域引用不判；`gutexec` 与顶层共享模块不扩入该域集 |
| D4 | 模块级/类体 import 图存在任一环即红；文件级全 AST 图覆盖函数内延迟 import，自 P5 起升级为**跨域 SCC 零容忍**：任一强连通分量（Tarjan，≥2 节点或自环）含 ≥2 个功能域标签即红（域标签 = 包目录或顶层文件名，与 `tests/arch/see1771_scc/graph_scan.domain_of` 同口径），每分量输出成员文件；**D3 白名单不构成豁免**（判据不读 `_CROSS_DOMAIN_BASELINE`，负例实测）。全部节点同属一个功能域的历史分量（如 `mutation/` 15 与 2、`gherkin/` 4、`gutexec/` 2）**不判红、只单列**（`single_domain_scc_report`）；不得写成全树无环——单域历史环如实单列存在 |
| D5 | 建图正门单点：`mutation/` 与 `attrmap/` 内 `run_measurement` 的全名直绑、父模块与平导入三形态只许 `attrmap/map_generate.py`；其它公共 helper 的再导出/直取（P4b 起 `acquire_lazy_baseline`/`gutconfig_face_args` 公共家在 `measurement.baseline`，`fail_on_red_baseline` 在 `measurement.orchestrator`）不在本门，由 D3/D3-M1 管 |

## 未定义名静态门（F821）

位置是 `ci-pytest.yml` 的 `pytest-unit` 作业：安装之后、导入检查之前跑下面这条
命令。本地与 CI 是同一把尺子，Ruff 经 test extra 钉版带入（`ruff==0.17.7`），CI
的五处安装点都走 `pip install -e '.[test]'`。

```bash
# 未定义名静态门：全树扫描；通过时输出 All checks passed!，退出码 0
ruff check --select F821 .
```

- **查什么**：只查未定义名——`sys` 没 import 就用、模块级标志没定义这类缺陷。
  全树扫描，不缩小扫描面、不加屏蔽注释来凑绿。
- **排除面**：`pyproject.toml` 的 `[tool.ruff] extend-exclude` 只排除
  `KingOfLikes-Godot`。`ci-pytest` 在这道门之前把 KOL 检出到这个目录，KOL 自身的
  未定义名不属于本仓的门；gqt 自己的扫描面不变。
- **契约测试**：`tests/unit/test_ci_workflow_contract.py` 钉住四件事——
  `on.pull_request.types` 是显式四值 `[opened, synchronize, reopened, ready_for_review]`
  （draft PR 不跑检查，转 ready 时由 `ready_for_review` 触发）；draft 跳过与
  `workflow_dispatch` 保留；步骤 `f821-undefined-names-gate` 在 `Install` 之后，
  命令逐字是 `ruff check --select F821 .`；test extra 钉了 `ruff==`。

## 新增真机用例

引擎、GUT 来源、子进程 env 与引擎导入只从 `tests/support/real_godot.py` 取：

| 入口 | 用途 | 缺失时 |
|---|---|---|
| `require_real_godot()` | 真引擎路径 | 具名失败 `real godot binary unavailable` |
| `require_gut_addon_src()` | GUT addon 目录；`gut_addon_src()` 是返回 `None` 的版本 | 具名失败 `real GUT addon unavailable` |
| `engine_subprocess_env(...)` | 真机子进程 env：默认剔除 `GQT_*` 开关，HOME / XDG / TMPDIR 指向**本次调用独立**的隔离根；`godot_bin` 非空时注入 `GQT_GODOT_BIN`，`extra` 最后合并 | — |
| `run_engine(argv, *, godot_bin=None, env=None, timeout=300, cwd=None)` | 真机引擎子进程的统一拉起入口：任意形态的引擎调用都经它，env 缺省走 `engine_subprocess_env`，拉起经统一层 `gutexec.engine.run_godot`；返回 `CompletedProcess` | — |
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
4. 用例需要前序用例的状态时，在该用例自己的克隆上显式重建前置，不能靠执行
   顺序补状态。每条真机子进程传独立的 `home_root`；不传也会新建独立根，但测试
   用 `tmp_path` 能更清楚地表达所有权与清理边界。
5. 引擎拉起收进 `tests/support`；测试文件不要直接用 `subprocess` 拉 Godot。
6. 同一 PR 把 `MARKED_COUNT_PIN` 改成新的条数，跑 lint 门和三向收集对账，并按
   [testing-gate.md](testing-gate.md) 的「耗时表」更新
   `tests/ci/standalone-durations.json`。
7. 进程内调用 CLI（`cli.main`）的用例，`GQT_*` 开关按逐用例口径管理：运行态门的
   G5 探针比对每条用例前后的 `GQT_*` 键与登记的产品模块全局
   （`tests/ci/isolation_probe.py` 的 `GLOBALS_REGISTRY`），模块级夹具不得跨用例
   持有 `GQT_*` 键。建图时临时要用的开关，在 `yield` 之前用 `snapshot_gqt_env` /
   `restore_gqt_env` 还原；用例自己需要的开关由 function 级 autouse 夹具逐条设、
   逐条撤（`set_gqt_env`）。
8. 夹具里的数据表 csv 照 KOL 约定显式声明 `importer="keep"` 的 `.import`。不写
   声明的裸 csv 会被 Godot 套上缺省的翻译表导入器：csv 改动后的第一次引擎导入
   可能以 Godot 内部错误（`Condition "bucket_table_size == 0"`）中途失败，`.import`
   更新与翻译侧车落盘的先后不确定；地图指纹若在落定前取，落定的写入就成了 run 期
   的内容漂移。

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
