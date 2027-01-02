# 测试侧约定：静态 lint 门与新增真机用例

本文讲：静态 lint 门查什么（S1–S8、L1–L10、E1–E4 与 D1–D5，其中 L1–L10
的架构分层背景见 [module-map.md](../architecture/module-map.md) §2.2 与 §3）、18 条用例上限与
Bazel 静态门目标、未定义名静态门与文档大小上限 lint 怎么跑、以及新增真机用例怎么写。S/L/E/D 家族共用同一套
`lint_rules_*` / `test_atomization_lint_*` 组织形态；
车道归属、CI 触发与常用命令见 [README.md](README.md)；真机组的正式跑法见
[testing-gate.md](testing-gate.md)。

## 静态 lint 门

位置是 `tests/unit/test_atomization_lint_see1658.py`（17 条）、
`tests/unit/test_atomization_lint_rev15_see1658.py`（6 条）与
`tests/unit/test_atomization_lint_s8_see1704.py`（7 条），合计 30 个
pytest 用例；规则实现集中在 `tests/unit/lint_rules_see1658.py`（S1–S4、S6 与 AST 标记面
识别）、`tests/unit/lint_rules_see1658_s5_s7.py`（S5、S7）和
`tests/unit/lint_rules_see1658_s8.py`（S8）。它做纯 AST 与文本扫描，
不需要 Godot，随默认的 `pytest tests/` 一起跑；CI 的 Bazel 快车道必需检查
`Fast pytest (affected)` 跑的就是快车道，所以每次都过这道门。

| 规则 | 查什么 |
|---|---|
| S1 | `real_godot` 已注册；带它的用例条数等于钉死值 `MARKED_COUNT_PIN`（定义在 `test_atomization_lint_see1658.py`，现值 75）。增删真机用例须同一 PR 改钉死值 |
| S1b | `--strict-markers` 真生效：未注册的 marker 让收集报错 |
| S2 | 不得有引擎可用性 skip（`pytest.skip` / `skipif` / `xfail`，含把理由放进变量的写法）；不得自带探测（`shutil.which("godot")`，真机用例里直读 `GQT_GODOT_BIN`）。`tests/support/` 不受限 |
| S3 | 真机用例实际能拿到的非 function 夹具只能来自只读模板工厂白名单或已登记的 `tmp_path_factory`；覆盖签名、`usefixtures`、function 夹具转手与 autouse，识别位置参数、关键字和模块常量 scope。显式消费链上的白名单夹具按**实际生效定义是否引用模板工厂**判定，不是只认名字 |
| S4 | 不得 import 其它 `test_*` 模块。跨文件共享的 helper 放 `tests/support/` |
| S5 | 标记文件不得直接用 `subprocess` 拉引擎；识别模块/成员别名与多轮赋值别名、`run` / `Popen` / `call` / `check_call` / `check_output` / `getoutput` / `getstatusoutput`、探测调用绑定的引擎变量和字面量引擎 argv。只拦引擎调用，`python -m` CLI、`cp`、Python 假宿主等非引擎子进程不误报 |
| S6 | 不得写死本机路径（`/mnt/d/GodotProjects`、`/home/jerry`，含同一位置的用户名、挂载点、Windows 盘符等别种拼法） |
| S7 | 全部携带 `real_godot` 标记的文件（`_iter_marked_files()` 实测当前 28 个）中，真机用例可达的引擎子进程 env 只经 `engine_subprocess_env` 构造；AST 拦截整表复制、展开、合并、裸别名与整表传递等语义等价变体，不按几个字面量匹配 |
| S8 | `src/` 内直接拉起 Godot 进程的代码只允许出现在 `gutexec/engine.py`（spawn_godot / run_godot / spawn_resident_worker 原语）。扫描 subprocess 过程创建调用（模块/成员别名与 `<expr>.subprocess` 接缝链都认），argv 判定：argv[0] 非字面量（`sys.executable` 除外）、字面量引擎名、`--headless --import` 特征三类任一命中；实参只看位置实参（与 S5 同口径），`run(args=[…])` 这类关键字写法不在识别面内；git / stat / cp / find / pip 等非引擎子进程不误报。豁免是固定具名条目（文件 + 类限定函数名），当前为空：`gherkin/mutate_runner.py` 的 `_spawn_worker` 经 `engine.spawn_worker_engine` 拉起，`gutexec/resident.py` 的进程创建已并入 `engine.py`；往这两处放回直接拉起的代码都会判红并点名文件与行。新增豁免时每条必须恰好命中一次，零命中或多命中判红 |

S3 的「实际生效定义」按 pytest 解析顺序判定：测试模块内定义优先于 conftest；
同层同名以后定义为准；多层 conftest 取消费者目录链最近一层。autouse 只对
**存在标记消费者的文件**判定（该文件及其 conftest 目录链）；未标记文件自身的
autouse、无标记消费者目录中的 conftest autouse 不构成违规，同一夹具被多个标记
文件触达只点名一次。autouse 白名单名字直接放行；模板工厂核验作用于签名、
`usefixtures` 与 function 转手的显式消费链。

S7 的扫描单元包括标记文件的模块级语句、夹具、helper、BDD 步骤与标记测试函数；
未标记测试函数不扫描。`copy/items/keys/values()`、`dict(os.environ, …)`、
`{**os.environ}`、`os.environ | {...}`、普通/标注/元组/海象别名、整表迭代与整表
作实参都在检查内；单键读取允许。少数非引擎或已登记适配器按「文件 + 函数名」显式
豁免（`_S7_ALLOW_FUNCS`），不靠缩小扫描面放行。

已知边界：S3 尚未建模类内用例的类级夹具消费者上下文；当前 28 个标记文件没有
类级夹具定义，新增这种结构前先补规则与负对照。S2 的 env 直读检查只作用于带
marker 的用例模块。模板内容是否被写、克隆是否与模板共享 inode、用例前后的
`GQT_*` 环境键与登记全局零差异，由运行态门（[testing-gate.md](testing-gate.md)）
判定，不由静态 lint 代替。

## 隐式状态与测试边界 lint 门（E1–E4，SEE-1773）

位置是 `tests/unit/test_atomization_lint_see1773.py`（E1–E3）与
`tests/unit/test_atomization_lint_seam_see1773.py`（E4a–E4c 与补丁面门自检）；规则实现
在 `tests/unit/lint_rules_see1773.py`（E1–E3）与
`tests/unit/lint_rules_see1773_seam.py`（E4，扫描域 tests/ 全树）。取舍与取代关系：E1 见
[ADR-0036](../adr/0036-env-readonly-and-godot-bin-override-via-session-slot.md)，E2-F 见
[ADR-0037](../adr/0037-mutable-state-registry-only-shrinks-frozen-at-69.md)，L3 行数门见
[ADR-0038](../adr/0038-file-length-gate-drops-baseline-whitelist.md)。

| 规则 | 查什么 |
|---|---|
| E1 | env 写点零容忍：`src/` 内任何 `os.environ` 写点即红——下标赋值与 `del`，以及 `setdefault`、`pop`、`update`、`clear` 调用；任意键名，认 `import os as` 别名。读外部配置、给子进程传 `env=`、`tests/` 里设环境变量不在判定面。扫描域 `src/` 全树 Python 模块 |
| E2 | 模块级可变状态两层检查。第一层登记双向一致：判定主轴是写点通道（模块作用域赋值名存在 src 内任一写点——`global` 声明、原地变更方法调用、Subscript Store、AugAssign、或经 import 别名解析的跨模块属性写——即状态；无写点的容器常量、`__all__`、工厂缝不判）。状态必须在 `_MUTABLE_STATE_REGISTRY` 逐条登记（含所有权与读写者注释），新增未登记即红、条目陈旧（符号消失或再无写点）即红。第二层是下一行的只减不增 |
| E2-F | 只减不增：登记表须为冻结允许集 `tests/unit/frozen_mutable_state_see1836.json` 的子集，登记表新增冻结集之外的条目即红；冻结集条数不得超过硬顶常量 `FROZEN_MUTABLE_STATE_HARD_CAP`（现值 69，Owner 2027-01-01 裁决「从现在起不许新增，冻在 69 个」）；冻结集的内容指纹须等于常量 `FROZEN_MUTABLE_STATE_SHA256`。两个常量都在 `tests/unit/lint_rules_frozen_see1836.py`，与数据文件分属两处改动点。守卫目标 `//tests/unit:test_atomization_lint_frozen_see1836`（真实树正门把 E2 与本层串联），扫描域 `tests/unit/` 的登记表、冻结数据文件与规则常量。冻结集单边摘除在册条目、数据文件缺失或形态非法均即红 |
| E3 | GUT 诊断累积面唯一性：持有者是 `gutexec/diagnostics_ledger.py` 的 `_LEDGERS`（按 `mutation` / `measurement` / `gherkin` 三个域分桶）。写点通道候选里名字含 `_GUT_DIAGNOSTICS` 或 `GUT_DIAGNOSTICS_LEDGER` 的，只能是登记的退役兼容别名：`runner_support` 的 `_LAST_GUT_DIAGNOSTICS` 绑定 `mutation` 桶、`shadowio` 的 `GUT_DIAGNOSTICS_LEDGER` 绑定 `measurement` 桶、`mutate_runner` 的 `_LAST_GUT_DIAGNOSTICS` 绑定 `gherkin` 桶，各与自己那个桶是同一个 list 对象；出现未登记的累积面即红，登记条目消失即红 |
| E4a | tests→src 私有符号引用白名单基线（`seam_baseline_see1773.json`，AST 四通道口径：import 语句级/属性访问级/setattr 字符串级/importlib 级，键 = (test 文件, src 模块, 符号) 的事件计数）。新增键或计数上升即红；下降允许并提示摘基线值；基线键消失即陈旧红。新增私有引用须改走公开 seam 或经 Leader 复核登记基线；引用规则、退役别名的保留条件与仅测试消费的公开符号登记表见[契约入口](../contract.md)第 3.2 节 |
| E4b | unit 车道引用跨车道驱动内部（tests.integration/tests.ci 包路径、integration+benchmarks 的裸名 import 与 spec 加载、含模块级路径常量）按 `_LANE_ISOLATION_ALLOW` 登记只减不增；新增未登记即红。tests.support 是共享夹具层不在域内；subprocess 跑行为门不在域内 |
| E4c | integration/bdd pytest 收集面内 `sys.path` 插入登记（conftest 已全局插 tests/unit；src 经 editable 安装可导入）——白名单为空集，任何新插入即红 |
| E5 | tests→src 模块名补丁重绑门：七档补丁重绑事件（含实例档），基线只减不增与总量硬顶（`tests/unit/see1831_patch_gate_baseline.json` 与 `lint_rules_see1831.py` 的 `_INITIAL_EVENT_CAP`）、接缝登记表、窄复核、src 侧按值导入小规则见[契约入口](../contract.md)第 3.2 节。规则实现均在 `tests/unit/`：入口 `lint_rules_see1831.py`、分类 `lint_rules_see1831_classify.py`、映射与分档底座 `lint_rules_see1831_modmap.py`、src 侧 `lint_rules_see1831_src_side.py`；守卫与自检在 `tests/unit/test_atomization_lint_seam_see1773.py`（目标 `//tests/unit:test_atomization_lint_seam_see1773`） |

E2-F 的更新规则：往冻结允许集里加任何新条目，或摘一条再换入不同条目（总数不变），
都按上调处理，须 Owner 裁决，并显式同步第二处常量 `FROZEN_MUTABLE_STATE_SHA256`；
总数上调时还要同步 `FROZEN_MUTABLE_STATE_HARD_CAP` 与数据文件的 `hard_cap` 字段。
只有与登记表同步的摘除不需要裁决，摘后同步指纹常量。冻结集现有 69 条，与登记表
逐条一致（实测 2027-01-02 于 `d28899c5`）。

已知边界：E1 不识别 `os.environ |= {...}` 与经别名引用的写入（`e = os.environ` 后
`e[…] = …`、`del e[…]`、`e.update(…)`、`e.pop(…)`），`src/` 现无这两种写法；
`test_atomization_lint_hard_see1836.py::test_e1_goal84_known_limit_augassign_and_alias_unjudged`
钉住这两种形态当前不判，规则扩展时该钉变红提醒同步。会话槽传播的真机哨兵
`//tests/unit:test_see1836_s3_sentinel_real` 只在 `--godot-bin` 与相对路径
`GQT_GODOT_BIN` 两通道 × GUT 与 Gherkin 两臂上断言哨兵二进制的 argv 被拉起，
不覆盖子进程环境里的 `GQT_GODOT_BIN` 键值（派生链的 argv[0] 由
`resolved_godot_path` 解析，会话槽优先、回退环境变量）；后者由
`//tests/unit:test_godot_bin_slot_hard_see1836` 的 env 捕获断言覆盖。会话槽模块
`gutexec/godot_bin_slot.py` 在 `gutexec` 包内，`toolchain_face.py` 这类轻量路径
用函数内导入避开 import 期加载，但首次调用仍会执行该包的 `__init__`。

## 入口层边界 lint 门（L1–L10，SEE-1772）

规则实现在 `tests/unit/lint_rules_see1772.py`；真实树正门与规则负对照在
`tests/unit/test_atomization_lint_see1772.py`，L9 导入写法矩阵与 L4/L5 形态判别在
`tests/unit/test_atomization_lint_forms_see1772.py`（`CLI_SPLIT_MAP` 拆分蓝图与再导出钉点在
`test_see1772_cli_split_pins.py`，属钉点文件不计入 lint 用例数）。入口层模块契约与分组规则见
[module-map.md](../architecture/module-map.md) §2.2。

| 门 | 判定 | 扫描域 |
|---|---|---|
| L1 `__all__` 私有名门 | `__all__` 不得含下划线私有名（Assign / AnnAssign / AugAssign） | `src/` 全树 Python 模块的模块级 `__all__` 赋值 |
| L2 静态扫描原语单源门 | 项目源枚举、排除集、autoload 解析、preload/load 与 class_name 判定、注释/串剥除只在 `gdscan.py` 定义；`plancheck` 三条具名豁免恰好命中一次 | `src/godot_qa_toolkit/mutation/` 包内（跨域同义面不在本门，清单见规则实现的模块说明；跨域边集由 D3 封口，见下文 D3） |
| L3 文件长度门 | 单文件 <800 行：`src/` 与 `tests/` 下任何 Python 文件 ≥800 行即红、799 行即绿；无基线白名单，超线须拆文件收敛 | `src/` 与 `tests/` 全树 Python 文件（splitlines 计数） |
| L4 信封单写出口 | 家族内只有 `cli_envelope` 直接写 stdout：`json.dump`、`print(json.dumps)`、`sys.stdout.write/writelines`（含别名与 from-import）即红；写 stderr 的提示不在限制内 | `cli.py` 与 11 个 `cli_*` 模块 |
| L5 静态命令不拉起 Godot | 禁入 `gutexec`/`coverage`/`mutation`；经 `cli_preflight` 只允许 `_resolve_project_root_or_contract`；域白名单为 `arch`/`complexity`/`registry`/`measurement.classify`/`projectroot`/`scanwalk`/`source_io`，超名单即红 | `cli_measure_static.py`（模块级与函数内延迟导入都查） |
| L6 兄弟导入形态 | 只准「导入模块、调用时取属性」：禁止模块级 `from .cli_x import 名字`；任何层级不得导入 `cli` 本身；模块级导入图无环 | `cli.py` 之外的 11 个 `cli_*` 模块 |
| L7 入口纯度 | `cli.py` 顶层只定义 `build_parser`、`main`、`_add_godot_bin_arg`、`_drift_tool_name` 4 个名，其余一律再导出 | `cli.py` |
| L8 驻留清单 | `cli_envelope` 的 8 个顶层名、`cli_preflight` 的 4 个顶层名精确钉死，多一个少一个都红（名单见 [module-map.md](../architecture/module-map.md) §2.2） | 两个共享底座模块 |
| L9 入口不得依赖业务域私有名 | import 语句或任意深度点链访问业务域下划线私有名即红（绝对与相对写法、含包级别名），基线为空 | `cli.py`、`cli_*.py`、`gutrun.py` |
| L10 业务域不得导入入口层 | 任一 import 指向 `cli` 或 `cli_*` 家族即红，含包内子层、模块级与函数内延迟导入 | 九个业务域包（`mutation`/`measurement`/`gherkin`/`coverage`/`risk`/`registry`/`complexity`/`arch`/`attrmap`）的全部 Python 模块 |

## 跨域依赖边界 lint 门（D1–D5，SEE-1771）

位置是 `tests/unit/test_atomization_lint_see1771.py`；规则实现在
`tests/unit/lint_rules_see1771.py`。判定与边界原则见
[module-map.md](../architecture/module-map.md) §3.4。

| 规则 | 查什么 |
|---|---|
| D1 | 依赖红线②守卫：扫描域 `gutexec/` 全部 Python 模块；import 只许标准库、包内子模块互引（`from .` level=1）与 `digest`（`from ..digest import …`、`from .. import digest`、`from godot_qa_toolkit.digest import …` 认；平导入 `import godot_qa_toolkit...` 判红）；模块级与函数内延迟同查（守卫 `test_d1_real_tree_gutexec_boundary`） |
| D2 | 依赖红线③守卫：扫描域即九个中立叶文件（`digest`/`gd_ast_utils`/`scanwalk`/`source_io`/`fileops`/`grammar_override`/`gdtoolkit_compat`/`run_switches`/`stagetiming`，与 [module-map.md](../architecture/module-map.md) §3.1 同源）；零包内 import，模块级与函数内同查；叶清单增删与 §3.1、§2.1 矩阵同一提交（守卫 `test_d2_real_tree_neutral_leaves`） |
| D3 / D3-M1 | D3 跨域 import 白名单：九个业务域（`mutation`、`measurement`、`gherkin`、`coverage`、`risk`、`registry`、`complexity`、`arch`、`attrmap`）包内全部 `.py` 之间的跨包 import（模块级或延迟）按 `(源文件, 目标模块 fqn)` 钉语句数，基线 `_CROSS_DOMAIN_BASELINE`（当前 82 键 / 87 句实测）。新增未登记或语句数变多即红；登记边消失或变少为陈旧条目即红（只摘不增）。目标粒度如 `from ..measurement.recipe import build_recipe` 记 `measurement.recipe` 一句；同模块再加一句 import 即语句数 +1 判红（守卫 `test_d3_real_tree_whitelist_matches_exactly`）。D3-M1：§SPEC-011 扩域后覆盖业务域间**及业务域 ↔ 根目录业务共用模块**（`map_decision.py` 等顶层 `.py`）的跨单元 `from` 导入单下划线（非 dunder）私有名即红，公开名与同单元引用不判；目标单元经 `_from_targets` 按真实文件映射解析（合成样本回退 fqn 首段口径）；`gutexec`（源与目标）与入口层文件（`cli.py`/`cli_*.py`/`gutrun.py`/根 `__init__.py`，归 L9）不进本判定（守卫 `test_d3m1_real_tree_no_cross_domain_private_imports` 及 §SPEC-011 新增正反例六则） |
| D4 | 模块级/类体 import 图判据：扫描域 `src/` 全部 Python 模块，`_module_level_imports`（Module 顶层 + 类体，不含函数体）任一解析环即红（`module_level_cycle_offenders`，守卫 `test_d4_real_tree_module_level_acyclic`）。全 AST 文件级判据：同扫描域，覆盖函数内延迟 import，`ImportFrom` 统一经 `_from_targets` 逐绑定名解析到真实子模块文件；**跨域 SCC 零容忍**——非平凡强连通分量（Tarjan，≥2 节点或自环）含 ≥2 个功能域标签（包目录如 `mutation/` 或顶层文件名如 `map_facts.py`，与 `graph_scan.domain_of` 同口径）即红（守卫 `test_d4_real_tree_file_level_acyclic`、`test_p5_real_tree_zero_cross_domain_scc`），**D3 白名单不构成豁免**（判据不读 `_CROSS_DOMAIN_BASELINE`）。单域非平凡分量由 `single_domain_scc_report` **只单列，不判红也不钉尺寸**（当前实测 `mutation/` 18 与 2、`gutexec/` 4 与 2、`gherkin/` 4、`attrmap/` 2）；不写「全树无环」。两判据均直接扫真实源码 AST，不设静态 JSON 图基线 |
| D5 | 建图正门单点：扫描域 `src/godot_qa_toolkit/mutation/` 与 `src/godot_qa_toolkit/attrmap/` 全部 Python 模块；`run_measurement` 的全名直绑（含 as 别名/`*`）、父模块形态与平导入三形态只许 `attrmap/map_generate.py`（`_MAP_TRIGGER_HOLDER`）绑定（守卫 `test_d5_real_tree_map_trigger_single_point`）。建图测量腿唯一经 `attrmap/map_generate.py::measure_map_doc` 触发；其它 `orchestrator` 公共 helper（如 `acquire_lazy_baseline` 公共家在 `measurement.baseline`）不在本门，由 D3/D3-M1 管 |

```bash
# D1–D5 / D3-M1 真树正门：全部 passed，退出码 0（纯 AST 扫描，不需要 Godot）
PYTHONPATH="$PWD/src" python3 -m pytest tests/unit/test_atomization_lint_see1771.py -q

# D4 同源图工具的独立现扫与重放：跨域 SCC=0 时两条命令均退出码 0（2027-01-01 源码 `b1b77255` 现扫 210 节点 / 954 边 / 1389 语句）
PYTHONPATH="$PWD" python3 tests/arch/see1771_scc/graph_scan.py --out /tmp/archi-see1782-g.json
python3 tests/arch/see1771_scc/replay_scc.py --graph /tmp/archi-see1782-g.json --require-clean
```

## Bazel 适配 lint 与门目标

以下规则的计数与目标数核对基准为 2027-01-01 在 `b1b77255` 实测。

**导入与路径写法约定**（grep 判据）：

- **不改 `sys.path`**：`tests/` 下 `test_*.py` 测试文件与 `src` 不得有 `sys.path.insert` / `append` / `extend`
  （含 `conftest.py` 与 `tests/support/`）；测试文件口径实测计数为 `0`。按 `src`、`tests`、`benchmarks`
  全量 `*.py` 跑 grep 当前实测为 `1`：唯一命中是 `tests/integration/record_c3r6_replay.py`
  （`py_binary` 重录 CLI 驱动脚本，非 `py_test` 目标；直接脚本运行需仓根入 `sys.path`，
  master 预存、不在本单改动范围）。Bazel 靠 runfiles 与 `PYTHONPATH` 提供导入路径，
  原生靠 `--import-mode=importlib` 与 `PYTHONPATH="$PWD/src"`；integration/bdd 另有 E4c 门。
- **不对 `__file__` 解析绝对路径**：`tests/` 内不得对 `__file__` 调 `resolve()` / `absolute()` 或
  `realpath(__file__…)` 找仓内文件（防解析穿 runfiles 符号链接脱离执行根），用 `Path(__file__).parents[…]`。

```bash
# sys.path 改写检查（测试文件口径）：期望输出 0（rc=0）
/usr/bin/grep -rnE "sys\.path\.(insert|append|extend)" tests --include='test_*.py' | wc -l

# 全量 *.py 口径：当前实测 1（唯一命中 tests/integration/record_c3r6_replay.py，见上）
/usr/bin/grep -rnE "sys\.path\.(insert|append|extend)" src tests benchmarks --include='*.py' | wc -l

# __file__ 路径解析检查：期望输出 0（rc=0）
/usr/bin/grep -rnE "__file__\)?\.(resolve|absolute)\(\)|realpath\(__file__" tests --include='*.py' | wc -l
```

**每测试文件 18 条上限与存量基线只降不升**：

- **单一规则源**：`tools/lint/see1819_cap_rule.py`（`CAP = 18`，依赖方向 `tests → tools`）；
  `tests/conftest.py` 钩子与 `tools/lint/see1819_cap.py` 都加载它。
- **计数口径**：默认 `not real_godot`（跳过带该标记的项）下每文件 pytest 收集条数，参数化与 BDD 展开计入。
- **基线格式**：`tests/test_count_baseline_see1819.txt` 每行 `<上限> <tests/…py>`（单空格分隔），
  路径严格升序、不重复，空行与 `#` 注释跳过；当前 **101** 条（实测）。格式错误报 `BAD_LINE` / `DUP` / `UNSORTED`。
- **判定**：未登记文件 ≤18，超出报 `UNLISTED_GT18`（文案同时点名实际条数与上限 `18`）；登记文件 ≤ 登记上限，
  超出报 `CAP_EXCEEDED`。基线 `cap` 只降不升，新文件不加基线。
- **两个执行面**：
  - 收集钩子（原生与 Bazel 两侧都执行）：`pytest_collection_modifyitems` 先调
    `tests.bdd.plugin.pytest_collection_modifyitems` 再查本次收集文件（`check_stale=False`，
    单文件/子集不查未收集到的基线条目），违规抛 `pytest.UsageError` 非零退出。
    `SEE1819_CAP_REPORT_ONLY=1` 仅供全树脚本跳过钩子统一评估。
  - 全树脚本 `tools/lint/see1819_cap.py`：进程内 `pytest.main --collect-only` 统计全树，
    以 `check_stale=True` 评估（多查 `STALE_ENTRY`：登记文件收集为 0 即陈旧须摘除）。
    末行 `manifest_entries=<N> checked_files=<M> PASS|FAIL`，rc 0 / 1。`STALE_ENTRY`
    只在基线登记文件本次收集为 0（`set(caps) - set(counts)`）时触发，`checked_files`
    是有非 `real_godot` 收集项的文件数（`len(counts)`）。`test_complexity_wp1a_see1546.py`
    与 `test_risk_crap_contract.py`、`test_risk_identity_shadow.py` 仅部分函数带 `@_SKIP_NO_KOL`（`skipif`），文件其余用例仍收集；
    无 KOL tar 且无 KOL 检出时模块级 `pytest.skip` 的 `tests/bdd/test_see1546_wp1a_kol.py` 与
    `test_see1288_fork_cli.py`（均不在基线内）收集为 0，使 `checked_files` 比有 KOL 时少 2
    （无 KOL 实测 `manifest_entries=101 checked_files=534 PASS`；有 KOL 时上界为 563 个测试文件
    减 27 个纯 `real_godot` 文件，即 536 个）。
- **拆分文件现状（均 ≤18 条、不占基线，拆分只移动代码不改断言）**：`tests/unit/` 下
  `test_canonical_input_contract_see1546_part01` 至 `_part16`（16 片）、
  `test_see1811_harden_perf_cov_part01` 至 `_part06`（6 片），以及
  `test_see1806_ledger_renew_part01` / `_part02` 与 `test_see1806_test_marker_part01` / `_part02`
  （各 2 片，扩展名均为 `.py`）。SEE-1831② 另按主题拆出 17 个测试文件与 6 个 `*_fixtures.py` 夹具，同样不占基线、每个 ≤18 条：
  `test_c3_integration_r2_r4`、`test_canonical_report_spec066`、`test_canonical_report_stage2`、`test_canonical_report_stage3`、`test_final_review_godotbin`、`test_final_review_godotbin2`、`test_final_review_shadow`、`test_final_review_stage2`、`test_gherkin_v2_exempt_flow`、`test_gherkin_v2_stage2`、`test_gut_run_exec_harden`、`test_isolation_runner_shard`、`test_mutation_eta_disclosure`、`test_risk_crap_contract`、`test_see1666_measure_run`、`test_see1668_harden_misc`、`test_see1728_k_narrow`；夹具 `c3_fixtures`、`canonical_report_fixtures`、`eta_fixtures`、`final_review_fixtures`、`gutrun_exec_fixtures`、`k_fixtures`（均在 `tests/unit/`，扩展名 `.py`）。

```bash
# 全树 18 条与基线核对（末行 manifest_entries=101 checked_files=<非真机收集文件数> PASS，rc=0）
PYTHONPATH="$PWD/src" python3 tools/lint/see1819_cap.py
```

**Bazel 静态门、新鲜度与名单目标**：5 个手写 `py_test` 门（下表前三个静态门加 `requirements_test`、
`kol_targets_manifest_test`）均带 `fast` 标签，经根 `see1819_gate_*.py` wrapper 调 `tools/` 实现。

| 目标 | 规则与扫描面 | 通过输出（均 rc=0）与负控 |
|---|---|---|
| `//:ruff_f821_test` | `tools/lint/ruff_f821_gate.py` 用锁内 `@pypi//ruff`（`ruff==0.17.7`）runfiles 里的 ruff 二进制跑 `ruff check --select F821 src tests`（扫描面 `src` 与 `tests`；原生对照 `native-fast-pytest` 仍扫 `.`） | `ruff F821 clean`；负控引入未定义名时输出含 `F821`、rc=1 |
| `//:import_gate_test` | `tools/gates/import_gate.py` 先 `python -m compileall -q` 扫 runfiles 内 `src/godot_qa_toolkit`，再经 `//tools/gates:gqt_cli` 跑 `LEAVES` 19 个 `--help`（清单与 `native-fast-pytest` Import gate 相同） | `import gate: compileall + 19 leaves PASS`；叶子 import 失败时打印详情、rc=1 |
| `//:complexity_gate_test` | `tools/gates/complexity_gate.py` 经 `//tools/gates:gqt_cli` 跑 `gqt measure complexity tests/fixtures/complex.gd --warn 10 --max 15`（`complex.gd` 经 `data` 挂入） | `complexity gate PASS`；夹具超限时打印 JSON 详情、rc=1 |
| `//:gazelle_test` | 官方 `gazelle_test` 生成的 `sh_test` 比对 Gazelle 账本与源树是否同步 | 实测标签含 `external`、`no-cache`、`no-sandbox`，每次执行 |
| `//:requirements_test` | `tools/lint/requirements_lock_check.py` 离线核对 `.in` 与锁（规则见 [testing-bazel.md](testing-bazel.md)「加依赖与更新锁」） | `requirements: .in=27 lock=27 PASS`；不一致报对应码并 rc=1 |
| `//:gazelle_python_manifest_test` | `test_suite` 包住官方派生 `go_test` 目标 `:gazelle_python_manifest.test`（不能用 `alias` 替代），校验 `gazelle_python.yaml` 新鲜度 | rc=0（`test_suite` 展开执行该 `go_test`） |
| `//:kol_targets_manifest_test` | `tools/lint/kol_targets_manifest_check.py` 核对 `KOL_TARGET_LABELS` 与 `bazel/kol_targets_see1819.txt` | `kol_targets: 5 entries PASS`；不一致报 `MISMATCH`、rc=1 |

## 未定义名静态门（F821）

本地与 CI 同一把尺子：Ruff 经 test extra 钉版（`ruff==0.17.7`），Bazel 必需门为
`//:ruff_f821_test`（扫 `src` 与 `tests`）；原生对照 `native-fast-pytest` 保留同
命令（`pip install -e '.[test]'` 后扫 `.`）。

```bash
# 未定义名静态门：全树扫描；通过时输出 All checks passed!，退出码 0
ruff check --select F821 .
```

- **查什么**：只查未定义名——`sys` 没 import 就用、模块级标志没定义这类缺陷。
  全树扫描，不缩小扫描面、不加屏蔽注释来凑绿。
- **排除面**：`pyproject.toml` 的 `[tool.ruff] extend-exclude` 只排除
  `KingOfLikes-Godot`。原生对照 `native-fast-pytest` 在这道门之前把 KOL 检出到这个
  目录，KOL 自身的未定义名不属于本仓的门；gqt 自己的扫描面不变。
- **契约测试**：`tests/unit/test_ci_workflow_contract.py` 钉住 `ci-bazel.yml` 的
  `on.pull_request.types` 是显式四值 `[opened, synchronize, reopened, ready_for_review]`
  （draft PR 不跑检查，转 ready 时由 `ready_for_review` 触发）、draft 跳过与
  `workflow_dispatch` 保留、两条必需检查命令、test extra 钉了 `ruff==`，并钉住
  `native-fast-pytest` 保留 `ruff check --select F821 .` 原生对照。

## 文档大小上限 lint

判据与精确计数规则的单源在仓库根 `doc_size_lint.py` 的模块说明；维护指引入口写文本公式与
检查命令（见 [doc-maintenance.md](../doc-maintenance.md)），位置归类与[文档索引](../README.md)
第 2 节一致。文档只设总量上限，不设单篇上限。

| 项 | 口径 |
|---|---|
| 纯代码字节 P | `src/godot_qa_toolkit/` 下递归全部 `.py`（含 `__init__.py`）去掉空行、注释、文档串与行尾注释后的 UTF-8 字节数之和，保留缩进、不计换行 |
| 现状类文档字节 T | 现状类位置全部文件（含非 `.md` 文件）原始字节数之和，位置清单见[文档索引](../README.md)第 2 节 |
| 增长类位置 | 不计入 T、不限制，也不报未归类（清单见 `doc_size_lint.py` 模块说明与[文档索引](../README.md)第 2 节） |
| 上限与比例系数 | 上限 `L = (RATIO_WAN × P) // 10000`（整数下取整）。比例系数由 `doc_size_lint.py` 的整数常量 `RATIO_WAN` 表示（`r = RATIO_WAN / 10000`），以脚本常量为准 |
| 判定 | `T <= L` 且未归类为空 → PASS、退出码 `0`；否则 FAIL、退出码 `1`，打印超出量（`T - L`，未超记 `0`）并逐条点名未归类 `.md` 的相对路径 |

```bash
# 人工自检（仓库根）：打印 P、r、上限、T、超出量与「判定: PASS」，未超且零未归类时退出码 0
python3 doc_size_lint.py
# Bazel 自检（fast 标签，快车道内）
bazel test //tests/unit:test_doc_size_lint --test_output=summary
```

- **Bazel 目标 `//tests/unit:test_doc_size_lint`**（实现文件 `tests/unit/test_doc_size_lint.py`）：
  - 真实树正门断言 `unclassified == []`、`T <= limit`、`exit_code == 0`，并用四个哨兵文件
    （根 `README.md`、`CLAUDE.md`、`docs/contract.md`、`src/godot_qa_toolkit/__init__.py`）
    与文件数、P 下限防空目录假绿（空目录样本在负对照里必触发 `AssertionError`）。
  - 另含 P 计数规则表、位置归类表、合成目录压线/超限/未归类与增长类豁免用例；改文档后属「改 `docs/` 后至少跑」的检查集（见 [testing-bazel.md](testing-bazel.md)）。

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
