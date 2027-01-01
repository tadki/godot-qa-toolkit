"""SEE-1773 §SPEC-001/002 规范沉淀：隐式状态与测试边界 lint 规则（非测试模块）。

沿用 SEE-1658 M6 / SEE-1772 L 家族形态：规则实现在 ``lint_rules_*`` 模块、
用例在 ``test_atomization_lint_*``，随 pytest 全量执行（ci-pytest 快车道）。
规则代号 E1–E4（SEE-1773）。

E1 ``env_switch_registry_offenders``——env 写点零容忍（SEE-1836-s3
§SPEC-011）。CLI 旗标与 Godot 二进制覆盖值已分别上收 ``run_switches``
与 ``gutexec.godot_bin_slot`` 会话槽；``src/`` 内对 ``os.environ`` 的
任何写点（赋值、删除、``update``、``pop``、``setdefault``、``clear``）
均判红，不再按 ``GQT_`` 前缀或键名开豁免。旧的 ``cli.py``
``_CLI_PROC_ENV_KEYS`` 恢复枚举与 ``_DEFENSIVE_RESTORE_KEYS`` 防御登记
机制随写点清零一并退役。扫描域：``src/`` 全树 Python 模块的 os.environ
写点；键名取 Str 常量或模块级字符串常量回溯（``_ENV_X = "GQT_..."``
形态），仅用于违规文案点名。合法用法零命中：读外部传入配置、给子进程
传 ``env=``、``tests/`` 注入配置环境变量均不在判定面。
"""
from __future__ import annotations

import ast
from pathlib import Path

from tests.support.lint_tree_guard import require_tree_sentinels
from tests.unit import lint_parse_cache as _CACHE


def iter_src_py():
    """(rel, path)：src/ 全树 Python 文件，rel 带 ``src/`` 仓相对前缀。"""
    src = Path(__file__).parents[2] / "src"
    items = [("src/" + p.relative_to(src).as_posix(), p)
             for p in sorted(src.rglob("*.py"))]
    require_tree_sentinels(items, [
        "src/godot_qa_toolkit/digest.py",
        "src/godot_qa_toolkit/gutexec/engine.py",
    ])
    yield from items


def src_files():
    """[(rel, tree)]：src/ 全树已解析 AST（进程内解析一次共享，
    SEE-1831 §SPEC-004；同一列表对象供各规则共享派生缓存）。"""
    return _CACHE.derived_tree(
        "src_files", iter_src_py,
        lambda: [(rel, _CACHE.parse_file(p, rel))
                 for rel, p in iter_src_py()])


def _module_const_strs(tree) -> "dict[str, str]":
    """模块级字符串常量表（键名回溯用）。"""
    out: "dict[str, str]" = {}
    for node in tree.body:
        target = None
        value = None
        if isinstance(node, ast.Assign) and len(node.targets) == 1 \
                and isinstance(node.targets[0], ast.Name):
            target, value = node.targets[0].id, node.value
        elif isinstance(node, ast.AnnAssign) \
                and isinstance(node.target, ast.Name) \
                and node.value is not None:
            target, value = node.target.id, node.value
        if target is not None and isinstance(value, ast.Constant) \
                and isinstance(value.value, str):
            out[target] = value.value
    return out


def _resolve_key(node, consts: "dict[str, str]") -> "str | None":
    """写点键名：Str 常量直取；Name 经模块级字符串常量回溯。"""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Name) and node.id in consts:
        return consts[node.id]
    return None


def env_write_points(tree) -> "list[tuple[int, str]]":
    """[(lineno, key)]：os.environ 写点（SEE-1836-s3 §SPEC-011 零容忍扩展：
    Subscript Store 赋值 + Subscript 删除（del）+ ``setdefault``/``pop``/
    ``update``/``clear`` 调用；**任意键名**，不再限 ``GQT_`` 前缀）。

    合法用法零命中（正例白名单）：读外部传入配置（``os.environ.get`` /
    下标读）、构造 ``dict(os.environ)`` 给子进程传 ``env=``、``tests/``
    里为注入配置而设置环境变量——均不在判定面（非 src 读取/透传形态）。

    子串预筛是**标识符级**条件：规则判定 ``os.environ`` 属性节点（含
    ``import os as`` 别名与任意空白/括号/续行写法），该节点存在则源
    文本必含 ``environ`` 标识符——预筛只允许这类必要标识符，不得依赖
    标点相邻（复核②留痕：``environ[`` 形态判据因 ``os.environ ["X"]``、
    ``(os.environ)["X"]``、续行三种合法写法漏判而复原为标识符级；
    判定面与预筛面逐项对照见
    test_e1_shared_cache_path_matches_direct_parse）。合成树照常全查。
    实现：单遍扫描收集事件与 ``import os as`` 别名（别名可后于使用点
    出现，故事件带接收者名、解释在收集后进行），命中序与原两遍版
    一致；走查只发生在预筛命中的文件上。"""
    text = _CACHE.tree_text(tree)
    if text is not None and "environ" not in text:
        return []
    raw: "list[tuple[int, str, ast.expr | None]]" = []
    os_alias: "str | None" = None
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "os" and alias.asname \
                        and os_alias is None:
                    os_alias = alias.asname
        elif isinstance(node, ast.Subscript) \
                and isinstance(node.ctx, (ast.Store, ast.Del)) \
                and isinstance(node.value, ast.Attribute) \
                and node.value.attr == "environ" \
                and isinstance(node.value.value, ast.Name):
            raw.append((getattr(node, "lineno", 0),
                        node.value.value.id, node.slice))
        elif (isinstance(node, ast.Call)
              and isinstance(node.func, ast.Attribute)
              and node.func.attr in ("setdefault", "pop", "update", "clear")
              and isinstance(node.func.value, ast.Attribute)
              and node.func.value.attr == "environ"
              and isinstance(node.func.value.value, ast.Name)):
            key_arg = node.args[0] if node.args else None
            raw.append((getattr(node, "lineno", 0),
                        node.func.value.value.id, key_arg))
    if not raw:
        return []
    consts = _module_const_strs(tree)
    out: "list[tuple[int, str]]" = []
    for lineno, recv, key_node in raw:
        if recv != "os" and recv != os_alias:
            continue
        if key_node is None:
            out.append((lineno, "<environ>"))
            continue
        key = _resolve_key(key_node, consts)
        if key is not None:
            out.append((lineno, key))
        else:
            out.append((lineno, "<environ>"))
    return out


def env_switch_registry_offenders(files) -> "list[str]":
    """E1 零容忍（SEE-1836-s3 §SPEC-011）：``src/`` 内任何 ``os.environ``
    写点（赋值/删除/update/pop/setdefault/clear，任意键名）即红。合法
    用法零命中：读外部传入配置、给子进程传 ``env=``、``tests/`` 注入
    配置环境变量均不在判定面。写点聚合经共享派生缓存，同一 files 列表
    只算一次（SEE-1831 §SPEC-004）。"""
    problems: "list[str]" = []

    def compute() -> "dict[str, list[tuple[str, int]]]":
        writes: "dict[str, list[tuple[str, int]]]" = {}
        for rel, tree in files:
            for lineno, key in env_write_points(tree):
                writes.setdefault(key, []).append((rel, lineno))
        return writes

    writes = _CACHE.derived("see1773.env_writes", files, compute)
    for key in sorted(writes):
        sites = ", ".join(f"{rel}:L{n}" for rel, n in writes[key])
        problems.append(
            f"{sites}: os.environ 写点 {key}（E1 零容忍，SEE-1836-s3 "
            "§SPEC-010 写点清零后 src 内禁止任何进程级环境写点）——"
            "改走 godot_bin_slot / run_switches 会话槽或显式传参")
    return problems


# ─────────────────────────────── E3 ───────────────────────────────

# GUT 诊断累积面登记：持有者真身 + 退役兼容别名（SEE-1773 A5）。
# 键 = (文件, 名字)；除持有者外全部是各绑定本域桶 list 对象的退役兼容
# 别名（返修2 分桶后 runner_support/mutate_runner/shadowio 各绑
# mutation/gherkin/measurement 桶；只增不改真身重绑），承载既有测试
# 直接操作面。
_GUT_LEDGER_REGISTRY: "set[tuple[str, str]]" = {
    ("src/godot_qa_toolkit/gutexec/diagnostics_ledger.py", "_LEDGERS"),
    ("src/godot_qa_toolkit/gutexec/diagnostics_ledger.py", "LEDGERS"),
    ("src/godot_qa_toolkit/mutation/runner_support.py",
     "_LAST_GUT_DIAGNOSTICS"),
    ("src/godot_qa_toolkit/gherkin/mutate_runner.py",
     "_LAST_GUT_DIAGNOSTICS"),
    ("src/godot_qa_toolkit/measurement/shadowio.py",
     "GUT_DIAGNOSTICS_LEDGER"),
}

_GUT_LEDGER_NAME_MARKERS = ("_GUT_DIAGNOSTICS", "GUT_DIAGNOSTICS_LEDGER")


def _is_gut_ledger_name(rel: str, name: str) -> bool:
    if rel == "src/godot_qa_toolkit/gutexec/diagnostics_ledger.py" \
            and name in ("_LEDGERS", "LEDGERS"):
        return True
    return any(marker in name for marker in _GUT_LEDGER_NAME_MARKERS)


def _module_bound_names(tree) -> "set[str]":
    """模块命名空间绑定的名字（模块级赋值 + import 绑定，含别名）。"""
    out = set(_module_scope_assigns(tree))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            for a in node.names:
                out.add(a.asname or a.name)
        elif isinstance(node, ast.Import):
            for a in node.names:
                out.add(a.asname or a.name.split(".")[0])
    return out


def gut_ledger_offenders(files) -> "list[str]":
    """E3：GUT 诊断累积面唯一性（第四面即红）。

    新累积面判定走 E2 写点通道候选（有写点的 ``GUT`` 诊断面名字）；登记
    条目在场判定走模块命名空间绑定（持有者/别名多为 from-import 绑定，
    无本模块写点）。"""
    problems: "list[str]" = []
    candidates = module_state_candidates(files)
    for (rel, name) in sorted(candidates):
        if not _is_gut_ledger_name(rel, name):
            continue
        if (rel, name) not in _GUT_LEDGER_REGISTRY:
            problems.append(
                f"{rel}:L{candidates[(rel, name)]}: 第四个 GUT 诊断累积面 "
                f"{name}（E3）—— 累积面唯一持有者是 "
                "gutexec/diagnostics_ledger._LEDGERS；走 record/snapshot/"
                "take/clear 显式接口，不得新建并列累积面")
    bound = {rel: _module_bound_names(tree) for rel, tree in files
             if rel in {r for r, _n in _GUT_LEDGER_REGISTRY}}
    for (rel, name) in sorted(_GUT_LEDGER_REGISTRY):
        if rel not in bound or name not in bound[rel]:
            problems.append(
                f"{rel}: GUT 诊断累积面登记条目 {name} 在树上不存在"
                "（E3 陈旧条目）—— 摘除登记或恢复符号")
    return problems


def offenders(files) -> "list[str]":
    """E 家族聚合（E1–E3）。"""
    return env_switch_registry_offenders(files) \
        + mutable_state_offenders(files) \
        + gut_ledger_offenders(files)


# ─────────────────────────────── E2 ───────────────────────────────
#
# # E3 ``gut_ledger_offenders``——GUT 诊断累积面写者/吸收者唯一性（§SPEC-001
# A5 的 lint 化）。三域并列 LEDGER 已上收 ``gutexec/diagnostics_ledger.py``
# 单一持有者（record/snapshot/take/clear 显式接口）；写点通道候选中名字
# 匹配 GUT 诊断面模式（``*_GUT_DIAGNOSTICS*`` / ``*_LEDGER*``）的
# (src 模块级状态) 必须是持有者真身或登记的退役兼容别名——出现第四个
# 累积面即红，登记别名/持有者消失即红。
#
# E2 ``mutable_state_offenders``——模块级可变状态白名单（§SPEC-001 A4 的
# lint 化）。判据：``_LAST_*``/``_ACTIVE_*`` 等模块级可变状态必须登记进
# ``_MUTABLE_STATE_REGISTRY``，新增未登记即红；条目陈旧（符号消失）即红。
#
# 状态判定主轴是**写点通道**（语义定义：模块作用域赋值名在 src 内存在
# 任一写点即状态）：同模块 ``global`` 声明、原地变更方法调用、
# Subscript Store、AugAssign；或经 import 别名解析的跨模块属性
# Store/AugAssign/原地变更（如 executor_impl 对 ``runner._BASELINE_RED_MAP``
# 的 ``|=``、runner_dryrun 对 ``_FACE_SCRIPT_BY_BASENAME`` 的重绑）。
# 无写点的模块级容器（变异表、词表、``__all__``、frozenset 排除集等
# 常量）不判——E2 只管可变状态，不管常量。
#
# 登记表每条注明所有权与读写者（A4 逐条登记事实，lint 只消费
# (文件, 名字) 键集合；与 docs/architecture/module-map.md 的活绑定登记
# 互为镜像，文档化落点由 Archi 阶段写入）。真身 _LEDGERS 见
# gutexec/diagnostics_ledger.py（按域分桶，返修 R2 起各桶经显式 scope
# 接口读写）。

_MUTATING_METHODS = {
    "append", "extend", "insert", "clear", "pop", "remove", "update",
    "add", "discard", "setdefault", "popitem",
    "symmetric_difference_update", "difference_update",
    "intersection_update",
}

_MUTABLE_STATE_REGISTRY: "dict[str, dict[str, str]]" = {
    "src/godot_qa_toolkit/attrmap/ledger_store.py": {
        "_BATCH_STATE": ("owner ledger_store.py；写 deferred_publish.__enter__/__exit__"
                         "（按线程键的批量发布语境挂/摘，Subscript Store 写点，"
                         "SEE-1825 实现批 A）；读 write_object 判批内/批外；"
                         "退出即摘，零跨请求残留"),
    },
    "src/godot_qa_toolkit/measurement/increment_runner.py": {
        "_TEMPLATE_EXECUTOR_FACTORY": ("owner increment_runner.py；写 "
                                       "set_template_executor_factory（SEE-1825 实现批 B "
                                       "执行器注入点，默认 None=串行）；"
                                       "读 prepare_attr_templates；单测 setattr 注入"),
    },
    "src/godot_qa_toolkit/mutation/runner.py": {
        "_LAST_RUN_STATUS":
            "owner runner.py；写 runner.py:219-220（global+覆盖）；"
            "读 src 零（仅信息性披露态）；tests patch test_see1720_status_seams.py",
        "_ACTIVE_ENV": "owner runner.py；写 runner.py:734/747/791；读 runner.py:210（RunRequest 组装）；tests patch 6 文件",
        "_ACTIVE_SCRIPT": "owner runner.py；写 runner.py:734/750/752/792；读 runner.py:210；tests patch 6 文件",
        "_ACTIVE_GATE_ROOT": "owner runner.py；写 runner.py:734/757/793；读 runner.py:211；tests patch 6 文件",
        "_ACTIVE_ALLOW_TESTS": "owner runner.py；写 runner.py:610/613；读 runner.py:742/786/1080 + 活绑定 runhelp.py:300/412、runner_support.py:290、reporting.py:935；tests patch test_see1610_impl_test_filter.py",
        "_ACTIVE_ALLOW_SCOPE": "owner runner.py；写 runner.py:610/614；读活绑定 runner_support.py:246；tests patch test_see1610_impl_test_filter.py",
        "_adaptive_timeout": "owner runner.py；写 runner.py:1011-1012；读 runner.py:763 + 活绑定 runhelp.py:268、worker_channel.py:664；tests patch 4 文件",
        "_BASELINE_RED_MAP": "owner runner.py；写 runner.py:1019-1022 + 跨文件 executor_impl.py:233（|= 原地扩）；读 runner.py 多点 + reporting.py:504；tests patch 6 处",
        "_FACE_SCRIPT_BY_BASENAME": "owner runner.py；写 runner_dryrun.py:141-142（跨文件重绑）+ tests 原地键操作；读 reporting.py:515/893；tests patch test_see1738_wait_samples_real_forms.py",
        "_LAST_LEG_TAIL": "owner runner.py；写 runner.py:769-770；读 runner.py:913 + 活绑定 runner_support.py:183-204；tests 读 test_see1728_k.py",
    },
    "src/godot_qa_toolkit/gutexec/_perf_ledger.py": {
        "_ACTIVE": ("owner _perf_ledger.py；写 acquire/_grant_lease/"
                    "_create_ticket（本进程持有 fd 的票/租约登记）；"
                    "读 release/_grant_lease/scan（同进程持有态）；"
                    "跨进程活性权威是 flock 文件本身，本表仅进程内句柄"),
        "_PSS_CACHE": ("owner _perf_ledger.py；写/读 _pss_cached"
                       "（PSS 秒级缓存，复核 N2 锁内取数用）；无跨进程语义"),
    },
    "src/godot_qa_toolkit/gutexec/perf.py": {
        "_SNAP_CACHE": ("owner perf.py；写/读 snapshot_cached"
                        "（1s 采样缓存，复核 H10）"),
        "_HOLDS": ("owner perf.py；写 hold/__exit__（Hold 复用登记，"
                   "复核 M4）；读 hold/__exit__ 同键判 is-self"),
    },
    "src/godot_qa_toolkit/gutexec/_perf_entry.py": {
        "PLAN_STACK": ("owner _perf_entry.py；写 perf.Hold __enter__/"
                       "__exit__（活动计划栈，SEE-1802 2B）；读 top_plan/"
                       "engine_gate/optional_engine_slot/import_engine_slot/"
                       "record_engine_sample"),
        "_ENTRY_PLAN": ("owner _perf_entry.py；写 cli_entry_gate/"
                        "set_entry_plan/release_entry_plan；读 entry_plan/"
                        "resolve_entry_plan（CLI 门登记计划复用与兜底释放，"
                        "SEE-1802 2B 返修）"),
        "_COMMAND_PERF_BLOCK": ("owner _perf_entry.py；写 "
                                "note_command_perf_block/"
                                "clear_command_perf_block/release_entry_plan"
                                "（§SPEC-023 命令级披露登记单点）；读 "
                                "command_perf_block/cli_envelope._emit"
                                "（统一出口投影，读后清）"),
        "_COMMAND_SCOPE_OPEN": ("owner _perf_entry.py；写 cli_entry_gate/"
                                "open_command_scope/close_command_scope/"
                                "release_entry_plan（§SPEC-023 R2 命令作用域"
                                "开关）；读 command_scope_open/"
                                "note_command_perf_block"),
    },
    "src/godot_qa_toolkit/gutexec/_perf_ledger.py": {
        "_ACTIVE": ("owner _perf_ledger.py；写 acquire/release/"
                    "worker_init（活跃租约登记，复核 M5）；读 get_active/"
                    "scan_committed"),
        "_PSS_CACHE": ("owner _perf_ledger.py；写/读 scan_committed "
                       "（PSS 秒级缓存，复核 N2 锁内取数用）"),
        "_LOCAL_ENGINE_CREDIT": ("owner _perf_ledger.py；写 add/sub/take/"
                                 "give/worker_engine_credit（进程本地引擎 "
                                 "credit，SEE-1803 2B：注入 add 与扣回 sub "
                                 "互逆守恒；take_engine_credit 消费判定）"),
        "_WORKER_CLEANUP_HOOKS": ("owner _perf_ledger.py；写 "
                                  "register_worker_cleanup（perf 侧注册）；"
                                  "读 worker_init 执行（SEE-1802 返修高 3）"),
    },
    "src/godot_qa_toolkit/attrmap/face_events.py": {
        "_PREPARE_EVENTS": "owner face_events.py；写 :95/115/140（global）；读 prepare 事件投影",
    },
    "src/godot_qa_toolkit/mutation/hang_registry.py": {
        "_STORE_ROOT": "owner hang_registry.py；写 :39/:62（configure）；读落盘表路径",
        "_RUN_ID": "owner hang_registry.py；写 :39/:62（configure）；读 hang 事件归属",
        "_RUN_START": "owner hang_registry.py；写 :39/:62（configure）；读 hang 事件时间",
        "_STORE_WARNED": "owner hang_registry.py；写 :139（once-warn）；读落盘失败提示",
        "_MEMORY": "hang 事件内存累积面（披露键 hang_events）；写 run 内 append；读 hang_registry 读者",
    },
    "src/godot_qa_toolkit/mutation/host_wait.py": {
        "_STORE_ROOT": "owner host_wait.py；写 :45/:229；读历史表路径",
        "_PERSIST_WARNED": "owner host_wait.py；写 :146（once-warn）",
        "_HISTORY": "owner host_wait.py；写历史记录；读 test_see1728_k.py",
        "_LAST_RESOLUTION": "owner host_wait.py；写 :190-212；读 reset_history 清 :231",
    },
    "src/godot_qa_toolkit/mutation/progress.py": {
        "_pruned_roots": "owner progress.py；写 :74（global）；读剪枝判定",
        "_run_seq_ms": "owner progress.py；写 :74（序列计数）",
        "_run_seq": "owner progress.py；写 :74（序列计数）",
    },
    "src/godot_qa_toolkit/attrmap/map_source.py": {
        "_LEDGER": "attribution 台账（自动续新/回退事件，非 GUT 诊断）；写 :65 append；读 :51 ledger()；清 :58-61；conftest autouse reset",
        "_INCREMENTED": "owner attrmap/map_source.py；增量臂去重；写/读 select 链",
        "_REGENERATED": "owner attrmap/map_source.py；重建去重；写/读 select 链；tests patch test_see1728_g_r7r8r9.py:195",
        "_REFRESH_LOCK_DEPTH": "per-path 锁深计数（原地 setdefault/del）",
    },
    "src/godot_qa_toolkit/mutation/gdstatic.py": {
        "_class_script_maps": "手工缓存；写扫描回填；tests patch test_see1756_static_type_pins.py",
        "_member_script_intros": "手工缓存；写扫描回填",
        "_scan_cache": "手工缓存（上限 _SCAN_CACHE_LIMIT）；tests clear test_see1754_decl_scan.py",
    },
    "src/godot_qa_toolkit/mutation/identity.py": {
        "_SCENE_REF_CACHE": "场景引用缓存；写扫描回填",
    },
    "src/godot_qa_toolkit/mutation/identity_certificate.py": {
        "_last_body_reason": "owner identity_certificate.py；写 :631（global）；读 body 判定披露",
    },
    "src/godot_qa_toolkit/gutexec/version_probe.py": {
        "_VERSION_CACHE": "版本缓存；写探测回填；tests clear test_see1674_spec010_version_cache.py（SEE-1771 r5 自 identity 中立化迁入）",
        "_VERSION_PROBE_CACHE": "版本探测缓存；tests clear 同上",
    },
    "src/godot_qa_toolkit/mutation/shadow.py": {
        "_GIT_DELTA_CACHE": "git delta 缓存；写扫描回填",
    },
    "src/godot_qa_toolkit/mutation/baseline.py": {
        "_BASELINE_FAILURE_REASONS":
            "基线预跑失败原因旁路表（键=(root,tests_glob)，返回契约被测试"
            "替身钉死故走旁路）；写 _run_baseline_snapshot 失败路径"
            "（Subscript Store/pop）；读 _precompute_baselines 降级告警",
    },
    "src/godot_qa_toolkit/mutation/shadowpool.py": {
        "WARNED_NO_FCNTL": "once-warn 旗标（fcntl 缺席提示）；写 :75-77（global）",
    },
    "src/godot_qa_toolkit/mutation/equivalent.py": {
        "_env_warned": "once-warn 旗标；写 :105",
        "_verdict_table_warned": "once-warn 旗标；写 :664",
    },
    "src/godot_qa_toolkit/mutation/sitegate.py": {
        "_killer_conservative_warned": "once-warn 旗标；写 :179",
    },
    "src/godot_qa_toolkit/run_switches.py": {
        "_ACTIVE_SWITCHES":
            "SEE-1773 A3：CLI 旗标会话槽（唯一真身）；写 "
            "cli_mutation.cmd_mutation（set/finally reset）经 "
            "set_active_switches、merging._chunk_worker 经 "
            "use_active_switches 从分片 payload 装载（任务结束恢复）；"
            "读 session_* 三个取值 helper；tests test_see1773_run_switches.py",
    },
    "src/godot_qa_toolkit/cli_mutation.py": {
        "_MUTATION_PREPARE_OUTCOMES": "prepare outcome sink；写 :220/316（作为 outcome_sink 传入）；清 :462；读 :495；tests 读 test_see1772_cli_split_pins.py",
    },
    "src/godot_qa_toolkit/gutrun.py": {
        "_LIVE_SESSIONS": "活动会话登记；写 add :340、discard :104/356；读 test_gut_run_exec_see1706.py",
    },
    "src/godot_qa_toolkit/gutexec/diagnostics_ledger.py": {
        "_LEDGERS":
            "SEE-1773 A5：GUT 诊断累积面唯一真身（返修2 按域分桶："
            "mutation/measurement/gherkin）；写本模块 record/take/clear/"
            "merge_scope（三域写读者全部经显式接口带 scope）；退役兼容"
            "别名（runner_support/mutate_runner._LAST_GUT_DIAGNOSTICS、"
            "shadowio.GUT_DIAGNOSTICS_LEDGER）由 E3 登记管",
    },
    "src/godot_qa_toolkit/gutexec/engine.py": {
        "_BINARY_KIND_CACHE": "二进制 kind 缓存；写 :420/:442；重置钩子 reset_binary_kind_cache；tests patch 8 处/5 文件",
        "_warned_no_fcntl": "once-warn 旗标；写 :846/:931/:939；重置钩子 reset_warn_state",
        "_PDEATHSIG_DISCLOSED": "once-warn 旗标；写 :154",
    },
    "src/godot_qa_toolkit/gutexec/isolation.py": {
        "_atexit_registered": "临时文件 atexit 钩子登记（自 engine.py 键迁移）；写 atexit 注册（global）；读 atexit 回调",
        "_TEMP_FILES": "临时文件登记（自 engine.py 键迁移）；写 register/forget/cleanup；读 atexit 清理 + tests",
    },
    "src/godot_qa_toolkit/gutexec/resident.py": {
        "_channel_ns": "接缝命名空间（worker_channel 导入时注册）；写 :53 bind_channel_namespace；tests patch 2 处",
    },
    "src/godot_qa_toolkit/gutexec/godot_bin_slot.py": {
        "_ACTIVE_GODOT_BIN":
            "SEE-1836-s3 §SPEC-010：GQT_GODOT_BIN 覆盖的显式会话槽"
            "（唯一真身）；写 cli_preflight._apply_godot_bin_or_contract"
            "（入口解析门 set_godot_bin）；读 engine.resolved_godot_path"
            "（会话槽优先解析链）、godot_bin_slot.merge_into_env（子进程"
            " env 并入）、measurement.recipe（工具链探测）；cli 直调多 "
            "run 场景经 reset_godot_bin 显式收口",
    },
    "src/godot_qa_toolkit/gherkin/mutate_runner.py": {
        "_WORKER_DIAG_LINES": "worker stdout 行缓冲（LEDGER A 原料管线，str 非诊断条目）；写泵线程；tests 4 文件",
        "_WORKER_STDERR_LINES": "worker stderr 行缓冲（同上）；写泵线程",
        "_WORKER_DIAG_THREAD": "泵线程引用；写 :387",
    },
    "src/godot_qa_toolkit/measurement/recipe.py": {
        "_TOOLCHAIN_CACHE": "工具链探测缓存；写 :314；tests 读 test_c3r22_qa_r2_returns_see1645.py",
    },
    "src/godot_qa_toolkit/measurement/backup.py": {
        "_PROBE_LOCK_DEPTH": "per-path 探针锁深计数（原地 setdefault/del，无 global）",
    },
    "src/godot_qa_toolkit/gdtoolkit_compat.py": {
        "_WARMED": "one-shot init 旗标；写 :43；tests patch test_c3r14_qa_defects.py",
        "_PARSER_WRAPPED": "one-shot init 旗标；写 :24",
    },
    "src/godot_qa_toolkit/grammar_override.py": {
        "_INSTALLED": "one-shot init 旗标；写 :58（幂等安装守卫）",
    },
}

def _module_scope_assigns(tree) -> "dict[str, int]":
    """模块作用域赋值名（不进函数/类体；Try/If/With/For/While 的直接
    体算模块级——进程能力探针的 try/except 条件赋值在内）：
    {name: lineno}。from-import 的绑定不算赋值（真身归属定义模块）。"""
    out: "dict[str, int]" = {}
    containers = (ast.Try, ast.If, ast.With, ast.For, ast.While,
                  ast.AsyncWith, ast.AsyncFor)

    def visit(stmts) -> None:
        for node in stmts:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef,
                                 ast.ClassDef)):
                continue
            if isinstance(node, ast.Assign):
                for t in node.targets:
                    if isinstance(t, ast.Name):
                        out.setdefault(t.id, node.lineno)
            elif isinstance(node, ast.AnnAssign) \
                    and isinstance(node.target, ast.Name) \
                    and node.value is not None:
                out.setdefault(node.target.id, node.lineno)
            elif isinstance(node, containers):
                for sub in (list(getattr(node, "body", []))
                            + list(getattr(node, "orelse", []))
                            + list(getattr(node, "finalbody", []))):
                    visit([sub])

    visit(tree.body)
    return out


def _alias_from_bare_import(aliases, node, module_set) -> None:
    """``import godot_qa_toolkit.pkg.mod as a`` 绑定（无别名绑首段）。"""
    for alias in node.names:
        if alias.name in module_set:
            aliases[alias.asname or alias.name.split(".")[0]] = alias.name


def _alias_from_from_import(aliases, node, pkg, module_set) -> None:
    """``from <pkg> import mod as a`` 绑定（含相对层级换算）。"""
    if node.level == 0:
        base_parts = node.module.split(".")
    else:
        base_parts = pkg[:len(pkg) - (node.level - 1)] \
            + (node.module.split(".") if node.module else [])
    base = ".".join(base_parts)
    for alias in node.names:
        full = f"{base}.{alias.name}" if base else alias.name
        if full in module_set:
            aliases[alias.asname or alias.name] = full


def _name_payload(node) -> "str | None":
    """原地变更方法调用的接收者 Name 载荷：裸 Name（``x.append``）或
    容器字典桶的 Subscript（``_LEDGERS[scope].clear``——分桶持有者的
    写点形态）。"""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name):
        return node.value.id
    return None


def _file_write_facts(tree):
    """单遍扫描的每文件写点事实（SEE-1831 §SPEC-004：每文件一次
    ast.walk 取代逐名双遍）——(global 名集, 本模块 Name 载荷写点名集,
    跨模块属性写点事件 [(别名绑定名, 属性)], import 节点列表)。

    本模块写点名 = global 声明 / AugAssign Name / Subscript Store
    Name / 原地变更方法调用的 Name（或容器桶 Subscript）载荷；跨模块
    事件 = Attribute 目标的 Assign/AugAssign/Subscript Store 与
    ``mod.attr.mutate()`` 原地变更——过滤在消费侧按目标名集与别名
    解析进行（跨模块归属语义见 module_state_candidates 文档串；SEE-1831
    复核留痕：归属按别名实际指向的唯一目标模块判定，系对原逐目标
    枚举的收紧，真实树零差异，已登记《测试改钉/适配台账》）。"""
    global_names: "set[str]" = set()
    own_writes: "set[str]" = set()
    attr_events: "list[tuple[str, str]]" = []
    imports: list = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Global):
            global_names.update(node.names)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            imports.append(node)
        elif isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Attribute) \
                        and isinstance(t.value, ast.Name):
                    attr_events.append((t.value.id, t.attr))
        elif isinstance(node, ast.AugAssign):
            t = node.target
            if isinstance(t, ast.Name):
                own_writes.add(t.id)
            elif isinstance(t, ast.Attribute) \
                    and isinstance(t.value, ast.Name):
                attr_events.append((t.value.id, t.attr))
        elif isinstance(node, ast.Subscript) \
                and isinstance(node.ctx, ast.Store):
            v = node.value
            if isinstance(v, ast.Name):
                own_writes.add(v.id)
            elif isinstance(v, ast.Attribute) \
                    and isinstance(v.value, ast.Name):
                attr_events.append((v.value.id, v.attr))
        elif isinstance(node, ast.Call) \
                and isinstance(node.func, ast.Attribute) \
                and node.func.attr in _MUTATING_METHODS:
            payload = _name_payload(node.func.value)
            if payload is not None:
                own_writes.add(payload)
            elif isinstance(node.func.value, ast.Attribute) \
                    and isinstance(node.func.value.value, ast.Name):
                attr_events.append(
                    (node.func.value.value.id, node.func.value.attr))
    return global_names, own_writes, attr_events, imports


def _aliases_from_imports(rel: str, imports,
                          module_set: "set[str]") -> "dict[str, str]":
    """预收集的 import 节点 → 别名绑定（与逐文件 ast.walk 版本同语义）。"""
    parts = rel[len("src/"):-3].split("/") if rel.startswith("src/") \
        else rel.split("/")[:-1]
    pkg = parts[:-1]
    aliases: "dict[str, str]" = {}
    for node in imports:
        if isinstance(node, ast.Import):
            _alias_from_bare_import(aliases, node, module_set)
        elif isinstance(node, ast.ImportFrom) and (
                node.level == 0
                and (node.module or "").startswith("godot_qa_toolkit")
                or node.level > 0):
            _alias_from_from_import(aliases, node, pkg, module_set)
    return aliases


def module_state_candidates(files) -> "dict[tuple[str, str], int]":
    """{(rel, name): 行号}：模块级赋值名中存在任一 src 写点者（同一
    files 列表重复调用共享派生结果；每文件单遍扫描写点事实）。

    跨模块归属语义（SEE-1831 复核收紧留痕，见《测试改钉/适配台账》
    「规则语义收紧」条目）：属性写点按别名实际指向的唯一目标模块归属；
    原实现会给「属性名恰为任一被导入目标模块的模块级名」的每个目标
    各记一候选（文件同时导入 M1/M2、写指向 M1 的 ``a.attr`` 而 M2
    也有模块级 ``attr`` 时会把 M2 误记）。真实树无同名并存写点，两版
    零差异；负例见 test_e2_alias_attr_write_not_attributed_to_same_
    named_module。"""

    def compute() -> "dict[tuple[str, str], int]":
        module_set = set()
        for rel, _tree in files:
            if rel.startswith("src/"):
                module_set.add(rel[len("src/"):][:-3].replace("/", "."))
        assigns = {rel: _module_scope_assigns(tree) for rel, tree in files}
        facts = {rel: _file_write_facts(tree) for rel, tree in files}
        candidates: "dict[tuple[str, str], int]" = {}
        for rel, tree in files:
            names = assigns[rel]
            globals_, own, _attrs, _imports = facts[rel]
            for name in names:
                if name in globals_ or name in own:
                    candidates[(rel, name)] = names[name]
        for rel, tree in files:
            _g, _o, attr_events, imports = facts[rel]
            aliases = _aliases_from_imports(rel, imports, module_set)
            if not aliases:
                continue
            target_rels = set(aliases.values())
            per_target: "dict[str, set[str]]" = {}
            for t_rel in target_rels:
                t_file = "src/" + t_rel.replace(".", "/") + ".py"
                if t_file in assigns:
                    per_target[t_rel] = set(assigns[t_file])
            if not per_target:
                continue
            for t_rel, t_names in per_target.items():
                t_file = "src/" + t_rel.replace(".", "/") + ".py"
                for aid, attr in attr_events:
                    if attr in t_names and aliases.get(aid) == t_rel:
                        candidates.setdefault((t_file, attr),
                                              assigns[t_file][attr])
        return candidates

    return _CACHE.derived("see1773.candidates", files, compute)


# tests patch 缝事实（不参与 E2 判定，Archi 文档化素材）：src 无写点
# 但被 tests 大量 setattr 重绑的模块级绑定——改名/换宿主即测试地震。
_PATCH_SEAM_NOTES: "dict[str, dict[str, str]]" = {
    "src/godot_qa_toolkit/mutation/executor.py": {
        "_worker_pool": "进程池工厂缝；tests setattr 45 处/21 文件——重构地震面，动不得",
    },
    "src/godot_qa_toolkit/mutation/caliper_parallel.py": {
        "_pool_factory": "进程池工厂缝；tests setattr 2 文件",
    },
    "src/godot_qa_toolkit/mutation/identity.py": {
        "_SCENE_REF_MT": "场景引用缓存锁（进程内互斥，导入后不变）",
    },
    "src/godot_qa_toolkit/mutation/runner.py": {
        "_TIMEOUT_SCALE": "常量 2.0（无写点）；runhelp.py:58 另有同名重复常量（SEE-1768 B4 已知面）",
    },
}


def mutable_state_offenders(files) -> "list[str]":
    """E2：模块级可变状态与登记表双向一致。"""
    problems: "list[str]" = []
    candidates = module_state_candidates(files)
    for (rel, name) in sorted(candidates):
        if rel not in _MUTABLE_STATE_REGISTRY \
                or name not in _MUTABLE_STATE_REGISTRY[rel]:
            problems.append(
                f"{rel}:L{candidates[(rel, name)]}: 模块级可变状态 {name} "
                "未登记进 _MUTABLE_STATE_REGISTRY（E2）—— 新增状态须逐条"
                "登记所有权与读写者，或改为显式上下文对象")
    registered = {(rel, name)
                  for rel, names in _MUTABLE_STATE_REGISTRY.items()
                  for name in names}
    for (rel, name) in sorted(registered - set(candidates)):
        problems.append(
            f"{rel}: 登记条目 {name} 在树上不存在或已无写点（E2 陈旧"
            "条目）—— 摘除登记或恢复符号")
    return problems
