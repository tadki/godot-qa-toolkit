"""SEE-1772 §SPEC-002/003/005/006/007 规范沉淀：十条静态 lint 规则（非测试模块）。

沿用 SEE-1658 M6 lint 门形态：规则实现在 ``lint_rules_*`` 模块、用例在
``test_atomization_lint_*``，随 pytest 全量执行（ci-pytest 快车道）。

L1 ``private_export_offenders``——``__all__`` 不得含下划线私有名。
扫描域：``src/`` 全树 Python 模块的模块级 ``__all__`` 赋值（Assign /
AnnAssign / AugAssign）。私有名进公共导出清单 = 自相矛盾的公共面承诺
（SEE-1768 A6）；导出私有名一律改从定义模块导入或转正去下划线。

L2 ``scan_primitive_offenders``——静态扫描原语单源。扫描域：
``src/godot_qa_toolkit/mutation/`` 包内（SEE-1768 B1 是 mutation 包内
收敛；跨域同义面——arch/scanwalk、coverage/instrument、
measurement/classify、gutexec/workspace 槽克隆排除集——归 SEE-1771，
不在本门扫描域）。判定：共享原语模块 ``gdscan.py``（顶层中立叶）之外的
文件再定义同义原语即红，四族签名——
- autoload 行解析正则（模式含 ``res://`` + ``\\*?`` + ``\\w``）；
- preload/load 字面量正则（模式含 ``preload`` + ``load`` + ``(``；
  锚定/不锚两形都算同义重定义）；
- class_name 正则（模式含 ``class_name``）；
- 扫描排除集（集合字面量含 ≥2 个 {".git", ".qa-cache", ".godot"}
  成员——含全部三者为同义集，两成员已是同义族变体）。

具名豁免（(文件, 赋值名) 固定条目 + 恰好命中一次的卫生自检，照 S8）：
- plancheck.py ``_PRELOAD_RE`` / ``_AUTOLOAD_RE`` / ``_SKIP_DIRS``：
  dry-run 轻量预查的既有判定口径（全文本行匹配、不容忍等号空格、
  ``load(`` 不容空格），改动会变更 plancheck 判定结果——超 SEE-1772
  第一批授权；收敛另行立项。

L3 ``file_length_offenders``——单文件 <800 行（§SPEC-005）。扫描域：
``src/`` 与 ``tests/`` 全树 Python 文件。判定：不在基线且 ≥800 行 =
新增超线；基线内文件行数超过登记值 = 变长。存量超线文件以
``_FILE_LENGTH_BASELINE`` 登记（只摘不增）；文件删除或降回线内 =
条目陈旧，由 ``file_length_baseline_hygiene`` 判红。函数长度不做
lint（Owner 2026-12-20 裁决）；行数口径与基线语义见 L3 节的注释。

L4–L8 cli 家族边界契约（§SPEC-006，五条）。扫描域：``cli.py`` 与 11 个
``cli_*`` 模块（L5 只看 ``cli_measure_static.py``，L7 只看 ``cli.py``）。
- L4 ``envelope_write_exit_offenders``：家族内只有 ``cli_envelope`` 直接
  写 stdout（json.dump / print(json.dumps) / sys.stdout.write/writelines，
  含别名与 from-import；stderr 提示不在限制内）。
- L5 ``static_module_boundary_offenders``：静态命令不拉起 Godot——禁入
  gutexec/coverage/mutation；经 ``cli_preflight`` 只允许
  ``_resolve_project_root_or_contract``；域白名单 arch/complexity/
  registry/measurement.classify/projectroot/scanwalk/source_io。
- L6 ``sibling_import_offenders``：兄弟导入只准「导入模块、调用时取
  属性」；禁止模块级 ``from .cli_x import 名字``；任何层级不得导入
  ``cli`` 本身；模块级导入图无环。
- L7 ``entry_purity_offenders``：``cli.py`` 顶层只定义 build_parser/
  main/_add_godot_bin_arg/_drift_tool_name/_CLI_PROC_ENV_KEYS，其余一律
  再导出。
- L8 ``residency_offenders``：驻留清单——``cli_envelope`` 8 个、
  ``cli_preflight`` 4 个顶层定义名精确钉死，多一个少一个都红。

L9 ``entry_private_import_offenders``——入口层不得导入业务域私有名
（§SPEC-007 I1，基线为空）。扫描域：``cli.py``、``cli_*.py``、
``gutrun.py``。import 语句或任意深度点链访问下划线私有名即红；绝对与
相对写法、含包级别名。只把 import 实际绑定的名字当业务域别名：无别名
import 的中间段不绑定、同名无关变量与相似包名不判。

L10 ``layering_offenders``——业务域不得导入入口层（§SPEC-007 I12）。
任一 import 指向 ``cli`` 或 ``cli_*`` 家族即红，含包内子层、模块级与
函数内延迟导入。扫描域：九个业务域包（mutation/measurement/gherkin/
coverage/risk/registry/complexity/arch/attrmap）全部 Python 模块。
"""
from __future__ import annotations

import ast
from pathlib import Path

from tests.support.lint_tree_guard import require_tree_sentinels


def iter_src_py():
    """(rel, path)：src/ 全树 Python 文件，rel 带 ``src/`` 仓相对前缀。"""
    src = Path(__file__).parents[2] / "src"
    items = [("src/" + p.relative_to(src).as_posix(), p)
             for p in sorted(src.rglob("*.py"))]
    require_tree_sentinels(items, ["src/godot_qa_toolkit/digest.py"])
    yield from items


def src_files():
    """[(rel, tree)]：src/ 全树已解析 AST（L1 扫描域）。"""
    return [(rel, ast.parse(p.read_text(encoding="utf-8"), filename=rel))
            for rel, p in iter_src_py()]


def mutation_src_files():
    """[(rel, tree)]：mutation 包 + 顶层共享扫描器 gdscan（L2 扫描域；
    gdscan 已中立化到包顶层，原语单源门跨包看住它）。"""
    return [(rel, tree) for rel, tree in src_files()
            if rel.startswith("src/godot_qa_toolkit/mutation/")
            or rel == _L2_SHARED_MODULE]


_L2_SHARED_MODULE = "src/godot_qa_toolkit/gdscan.py"

# 具名豁免：(文件, 模块级赋值名)；每条须在交付树上恰好命中一次。
_L2_EXEMPT = {
    ("src/godot_qa_toolkit/mutation/plancheck.py", "_PRELOAD_RE"),
    ("src/godot_qa_toolkit/mutation/plancheck.py", "_AUTOLOAD_RE"),
    ("src/godot_qa_toolkit/mutation/plancheck.py", "_SKIP_DIRS"),
}

_SCAN_EXCLUDE_MARKERS = {".git", ".qa-cache", ".godot"}


# ─────────────────────────────── L1 ───────────────────────────────

def _all_assign_nodes(tree):
    """模块级 ``__all__`` 赋值节点（Assign / AnnAssign / AugAssign）。"""
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == "__all__"
                for t in stmt.targets):
            yield stmt
        elif (isinstance(stmt, ast.AnnAssign)
              and isinstance(stmt.target, ast.Name)
              and stmt.target.id == "__all__" and stmt.value is not None):
            yield stmt
        elif (isinstance(stmt, ast.AugAssign)
              and isinstance(stmt.target, ast.Name)
              and stmt.target.id == "__all__"):
            yield stmt


def private_export_offenders(files) -> list:
    """[(rel, tree)] 内 ``__all__`` 私有名违规文案（L1）。"""
    out = []
    for rel, tree in files:
        for stmt in _all_assign_nodes(tree):
            for node in ast.walk(stmt):
                if (isinstance(node, ast.Constant)
                        and isinstance(node.value, str)
                        and node.value.startswith("_")):
                    out.append(
                        f"{rel}: `__all__` 含下划线私有名 {node.value!r}"
                        " —— 公共导出面不得宣称私有 API（SEE-1772-L1）；"
                        "消费方改从定义模块导入，或转正去下划线")
    return out


# ─────────────────────────────── L2 ───────────────────────────────

def _is_re_compile_call(node) -> bool:
    f = node.func
    if isinstance(f, ast.Attribute) and f.attr == "compile":
        return True
    return isinstance(f, ast.Name) and f.id == "compile"


def _compile_str_patterns(value):
    """赋值内 ``re.compile(<字符串字面量>)`` 的模式串。"""
    for node in ast.walk(value):
        if isinstance(node, ast.Call) and _is_re_compile_call(node):
            if (node.args and isinstance(node.args[0], ast.Constant)
                    and isinstance(node.args[0].value, str)):
                yield node.args[0].value


def _set_members(value):
    """赋值内集合字面量（``{...}`` / ``frozenset({...})``）的字符串成员。"""
    for node in ast.walk(value):
        if isinstance(node, ast.Set):
            members = node
        elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
              and node.func.id == "frozenset" and node.args
              and isinstance(node.args[0], ast.Set)):
            members = node.args[0]
        else:
            continue
        yield {n.value for n in ast.walk(members)
               if isinstance(n, ast.Constant) and isinstance(n.value, str)}


def _violation_kinds(value) -> list:
    """赋值命中的原语签名种类（四族任一；同一签名同赋值只计一次）。"""
    kinds: list = []
    for pattern in _compile_str_patterns(value):
        if "res://" in pattern and r"\*?" in pattern and r"\w" in pattern:
            kinds.append("autoload 行解析正则")
        if "preload" in pattern and "load" in pattern and "(" in pattern:
            kinds.append("preload/load 字面量正则")
        if "class_name" in pattern:
            kinds.append("class_name 正则")
    for members in _set_members(value):
        if len(_SCAN_EXCLUDE_MARKERS & members) >= 2:
            kinds.append("扫描排除集")
    return list(dict.fromkeys(kinds))


def _named_assigns(tree):
    """模块级具名赋值 (赋值语句, 名字)。"""
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign):
            for t in stmt.targets:
                if isinstance(t, ast.Name):
                    yield stmt, t.id
        elif (isinstance(stmt, ast.AnnAssign)
              and isinstance(stmt.target, ast.Name)
              and stmt.value is not None):
            yield stmt, stmt.target.id


def _primitive_hits(files) -> list:
    """yield (rel, 名字, kind)：共享模块外的同义原语定义命中。"""
    for rel, tree in files:
        if rel == _L2_SHARED_MODULE:
            continue  # 唯一定义点自身不判
        for stmt, name in _named_assigns(tree):
            for kind in _violation_kinds(stmt.value):
                yield rel, name, kind


def scan_primitive_offenders(files, exempt=_L2_EXEMPT) -> list:
    """L2 违规文案：共享模块外的同义原语定义（豁免条目除外）。"""
    out = []
    for rel, name, kind in _primitive_hits(files):
        if (rel, name) in exempt:
            continue
        out.append(
            f"{rel}: 静态扫描原语 {name!r}（{kind}）在共享原语模块 "
            "gdscan.py（顶层中立叶）之外重定义 —— 单源门（SEE-1772-L2）；"
            "改从 gdscan 导入，或确属不同判定语义时在 "
            "lint_rules_see1772._L2_EXEMPT 具名豁免并写明保留理由")
    return out


def exemption_hygiene(files, exempt=_L2_EXEMPT) -> list:
    """豁免条目恰好命中一次的自检：零命中=条目陈旧须摘除；多命中=条目
    不精确（一个赋值名只应命中一处签名）。"""
    hit_counts = {entry: 0 for entry in exempt}
    for rel, name, _kind in _primitive_hits(files):
        entry = (rel, name)
        if entry in hit_counts:
            hit_counts[entry] += 1
    out = []
    for entry, n in hit_counts.items():
        if n == 0:
            out.append(f"L2 豁免条目 {entry[0]}::{entry[1]} 命中 0 次"
                       "（条目陈旧：对应定义已不存在，摘除豁免）")
        elif n > 1:
            out.append(f"L2 豁免条目 {entry[0]}::{entry[1]} 命中 {n} 次"
                       "（应为 1：一个赋值名只应命中一处签名）")
    return out


def offenders(files, exempt=_L2_EXEMPT) -> list:
    """L2 全量违规文案：重定义违规 + 豁免卫生自检。"""
    return scan_primitive_offenders(files, exempt) \
        + exemption_hygiene(files, exempt)


# ─────────────────────── L3 文件长度门（§SPEC-005） ──────────────────────
#
# Owner 2026-12-20 裁决：文件长度加 lint，函数长度不做 lint、不因行数
# 硬拆函数；函数复杂度由既有 CRAP 检查承担。本门只管单文件行数。

FILE_LINE_LIMIT = 800  # pin: implementation-behavior: FILE_LINE_LIMIT 单文件行数上限 800 行门限出处为 Owner 裁决

# 存量超线基线（初建于交付头 871ae05a；cli.py 条目于 §SPEC-001 拆分
# 降回 641 行后摘除；随并入 master b7708162 的
# SEE-1769 增量在 4665c371 重述——cli/runner/planning/equivalent/
# test_risk/test_see1564 六条计数上抬与 executor.py 新条目均为并入侧
# 既有事实，非本批增长；orchestrator/truth_select/test_c3_integration
# 三条在 SEE-1773 A3 交付随其授权结构化增量重述为交付头真实行数——
# mutate_runner 一条在返修2 分桶交付随其授权增量重述为 871（同口径）；
# 钉当前值，后续任何增长立即红；splitlines 口径）：只登记当前真实
# ≥800 行的文件，不得用来掩盖新增超线文件。文件降回 <800 行或被删除
# → 条目陈旧须摘除；基线内文件行数超过登记值 → 变长即红；回落
# （仍 ≥800）不红（棘轮 max_seen 口径：登记值即历史最高，允许回落
# 后再回升到登记值以内）。
_FILE_LENGTH_BASELINE = {
    "src/godot_qa_toolkit/attrmap/ledger_cycle.py": 805,
    "src/godot_qa_toolkit/gherkin/mutate_runner.py": 871,
    "src/godot_qa_toolkit/gutexec/engine.py": 1052,
    "src/godot_qa_toolkit/measurement/arms.py": 1605,
    "src/godot_qa_toolkit/measurement/attribution.py": 1240,
    "src/godot_qa_toolkit/measurement/increment.py": 2051,
    "src/godot_qa_toolkit/measurement/increment_runner.py": 843,
    "src/godot_qa_toolkit/measurement/orchestrator.py": 839,
    "src/godot_qa_toolkit/mutation/equivalent.py": 850,
    "src/godot_qa_toolkit/mutation/identity.py": 842,
    "src/godot_qa_toolkit/mutation/planning.py": 998,
    "src/godot_qa_toolkit/mutation/reporting.py": 1071,
    "src/godot_qa_toolkit/mutation/runner.py": 1359,
    "tests/unit/test_c3_integration_see1631.py": 903,
    "tests/unit/test_canonical_report_see1546.py": 1729,
    "tests/unit/test_final_review_r25.py": 1511,
    "tests/unit/test_gherkin_v2_see1468.py": 985,
    "tests/unit/test_gut_run_exec_see1706.py": 885,
    "tests/unit/test_isolation_runner_gate.py": 903,
    "tests/unit/test_mutation_eta_see1754.py": 919,
    "tests/unit/test_risk_see1546.py": 853,
    "tests/unit/test_see1666_cli_envelope.py": 952,
    "tests/unit/test_see1668_harden_threading.py": 855,
    "tests/unit/test_see1728_k.py": 865,
}


def py_line_counts():
    """[(rel, 行数)]：src/ 与 tests/ 全树 Python 文件（splitlines 计数，
    带 `src/`/`tests/` 仓相对前缀，与 L1/L2 的 rel 形态一致）。"""
    root = Path(__file__).parents[2]
    out = []
    for top in ("src", "tests"):
        base = root / top
        for p in sorted(base.rglob("*.py")):
            rel = f"{top}/" + p.relative_to(base).as_posix()
            out.append((rel, len(p.read_text(encoding="utf-8").splitlines())))
    return require_tree_sentinels(
        out, ["src/godot_qa_toolkit/digest.py", "tests/conftest.py"])


def file_length_offenders(pairs, baseline=_FILE_LENGTH_BASELINE) -> list:
    """L3 违规文案（行数对 [(rel, n)]）：不在基线的 ≥800 行文件 = 新增
    超线；基线内文件行数超过登记值 = 基线内变长。"""
    out = []
    for rel, n in pairs:
        if rel in baseline:
            if n > baseline[rel]:
                out.append(
                    f"{rel}: 行数 {n} 超过基线登记值 {baseline[rel]}"
                    " —— 基线内文件继续变长即红（SEE-1772-L3/§SPEC-005）")
        elif n >= FILE_LINE_LIMIT:
            out.append(
                f"{rel}: 单文件 {n} 行 ≥ {FILE_LINE_LIMIT} 且不在存量基线"
                " —— 新增超线即红（SEE-1772-L3/§SPEC-005）；拆文件收敛，"
                "或经 Leader/Owner 裁决后再登记基线")
    return out


def file_length_baseline_hygiene(pairs,
                                 baseline=_FILE_LENGTH_BASELINE) -> list:
    """L3 基线卫生自检：条目对应文件已删除或已降回 <800 行 = 条目陈旧，
    须摘除登记（只摘不增——基线不得新增条目掩盖新增超线文件）。"""
    counts = dict(pairs)
    out = []
    for rel in baseline:
        n = counts.get(rel)
        if n is None:
            out.append(f"L3 基线条目 {rel} 对应文件已不存在"
                       "（条目陈旧：摘除基线登记）")
        elif n < FILE_LINE_LIMIT:
            out.append(f"L3 基线条目 {rel} 现为 {n} 行"
                       f"（< {FILE_LINE_LIMIT}）—— 条目陈旧：文件已降回"
                       "线内，摘除基线登记")
    return out


def file_length_offenders_all(pairs,
                              baseline=_FILE_LENGTH_BASELINE) -> list:
    """L3 全量违规文案：超线违规 + 基线卫生自检。"""
    return file_length_offenders(pairs, baseline) \
        + file_length_baseline_hygiene(pairs, baseline)


# ───────────── L4–L8 cli 家族边界契约（§SPEC-006，5 条） ─────────────

CLI_ENTRY = "src/godot_qa_toolkit/cli.py"

# 家族成员（12 模块划分定稿；cli.py 本身与 cli_*.py）
def cli_family_files():
    """[(rel, path)]：入口与 11 个 cli_* 家族模块。"""
    root = Path(__file__).parents[2] / "src" / "godot_qa_toolkit"
    fam = ["cli_envelope", "cli_preflight", "cli_gherkin",
           "cli_mutation_targets", "cli_mutation", "cli_mutation_run",
           "cli_measure_static", "cli_measure_coverage", "cli_measure_run",
           "cli_measure_map", "cli_measure_risk"]
    out = [(CLI_ENTRY, root / "cli.py")]
    for m in fam:
        out.append((f"src/godot_qa_toolkit/{m}.py", root / f"{m}.py"))
    return out


# L4 信封单写出口：家族内只有 cli_envelope 允许直接写 stdout
def envelope_write_exit_offenders(files) -> list:
    """家族内 cli_envelope 之外的 stdout 直写（json.dump/print(json.dumps)/
    sys.stdout.write/writelines，含别名导入与 from-import）即红；stderr 不在限制内。"""
    out = []
    for rel, path in files:
        if rel.endswith("cli_envelope.py"):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
        # Pass 1: 收集 json/sys 别名
        json_aliases = {"json"}
        sys_aliases = {"sys"}
        sys_stdout_aliases = set()
        json_dumps_aliases = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for a in node.names:
                    if a.name == "json":
                        json_aliases.add(a.asname or "json")
                    elif a.name == "sys":
                        sys_aliases.add(a.asname or "sys")
            elif isinstance(node, ast.ImportFrom):
                if node.module == "sys" and node.level == 0:
                    for a in node.names:
                        if a.name == "stdout":
                            sys_stdout_aliases.add(a.asname or "stdout")
                elif node.module == "json" and node.level == 0:
                    for a in node.names:
                        if a.name == "dumps":
                            json_dumps_aliases.add(a.asname or "dumps")
        # Pass 2: 检查 stdout 直写
        for node in ast.walk(tree):
            hit = None
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "dump"
                    and isinstance(node.func.value, ast.Name)
                    and node.func.value.id in json_aliases):
                hit = "json.dump"
            elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                  and node.func.id == "print"):
                # stderr 不在限制内
                if any(kw.arg == "file" and "stderr" in ast.dump(kw.value)
                       for kw in node.keywords):
                    continue
                for a in ast.walk(node):
                    if isinstance(a, ast.Call):
                        f = a.func
                        if (isinstance(f, ast.Name)
                                and f.id in json_dumps_aliases) or \
                           (isinstance(f, ast.Attribute) and f.attr == "dumps"
                            and isinstance(f.value, ast.Name)
                            and f.value.id in json_aliases):
                            hit = "print(json.dumps"
            elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                  and node.func.attr in ("write", "writelines")
                  and isinstance(node.func.value, ast.Attribute)
                  and node.func.value.attr == "stdout"
                  and isinstance(node.func.value.value, ast.Name)
                  and node.func.value.value.id in sys_aliases):
                hit = f"sys.stdout.{node.func.attr}"
            elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                  and node.func.attr in ("write", "writelines")
                  and isinstance(node.func.value, ast.Name)
                  and node.func.value.id in sys_stdout_aliases):
                hit = f"stdout.{node.func.attr}"
            if hit:
                out.append(f"{rel}: 直接写 stdout（{hit}，L{node.lineno}）—— 家族唯一写出口是 "
                           "cli_envelope._emit（SEE-1772-L4/§SPEC-006；stderr 提示不在限制内）")
    return out


# L5 静态命令不拉起 Godot：cli_measure_static 的禁入域 + 装载白名单
_STATIC_FORBIDDEN_ROOTS = {"gutexec", "coverage", "mutation"}
_STATIC_PREFLIGHT_ALLOW = {"_resolve_project_root_or_contract"}
_STATIC_DOMAIN_ALLOW = {".arch", ".complexity", ".registry",
                        ".measurement.classify", ".projectroot",
                        ".scanwalk", ".source_io"}


def static_module_boundary_offenders(rel, path) -> list:
    """cli_measure_static.py：导入 gutexec/coverage/mutation（任何层级，含
    绝对导入）、经 cli_preflight 使用白名单之外的装载、延迟导入域超出
    白名单 → 红。"""
    out = []
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if not a.name.startswith("godot_qa_toolkit."):
                    continue  # 标准库或第三方，不检查
                mod = _normalize_domain(a.name)
                root = mod.split(".")[0]
                if root in _STATIC_FORBIDDEN_ROOTS:
                    out.append(f"{rel}: 导入 {a.name}（L{node.lineno}）—— "
                               "不拉起 Godot 的模块禁入 gutexec/coverage/mutation"
                               "（SEE-1772-L5/§SPEC-006）")
                elif mod and (
                (root == "measurement"
                 and mod != "measurement.classify")
                or (root != "measurement"
                    and root not in {"arch", "complexity", "registry",
                                     "projectroot", "scanwalk",
                                     "source_io"})):
                    out.append(f"{rel}: 导入 {a.name}（L{node.lineno}）超出"
                               "白名单 —— 允许域：arch/complexity/registry/"
                               "measurement.classify/projectroot（+scanwalk/"
                               "source_io 读侧）（SEE-1772-L5）")
        if isinstance(node, ast.ImportFrom):
            mod = _normalize_domain(node.module or "")
            if node.level == 0 and not (node.module or "").startswith("godot_qa_toolkit."):
                continue  # 标准库或第三方，不检查
            root = mod.split(".")[0]
            if root in _STATIC_FORBIDDEN_ROOTS:
                out.append(f"{rel}: 导入 {node.module}（L{node.lineno}）—— "
                           "不拉起 Godot 的模块禁入 gutexec/coverage/mutation"
                           "（SEE-1772-L5/§SPEC-006）")
            elif mod and (
                    (root == "measurement"
                     and mod != "measurement.classify")
                    or (root != "measurement"
                        and root not in {"arch", "complexity", "registry",
                                         "projectroot", "scanwalk",
                                         "source_io"})):
                out.append(f"{rel}: 延迟导入 .{mod}（L{node.lineno}）超出"
                           "白名单 —— 允许域：arch/complexity/registry/"
                           "measurement.classify/projectroot（+scanwalk/"
                           "source_io 读侧）（SEE-1772-L5）")
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "cli_preflight"
                and node.func.attr not in _STATIC_PREFLIGHT_ALLOW):
            out.append(f"{rel}: 经 cli_preflight 使用 {node.func.attr}"
                       f"（L{node.lineno}）—— static 只允许"
                       "_resolve_project_root_or_contract（SEE-1772-L5）")
    return out


# L6 兄弟导入形态：家族模块（非入口）模块级只准 from . import 模块；
# 任何层级不得导入 cli 本身；模块级导入图无环。
def sibling_import_offenders(files) -> list:
    out = []
    graph: dict = {}
    for rel, path in files:
        if rel == CLI_ENTRY:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
        me = rel.rsplit("/", 1)[-1][:-3]
        graph.setdefault(me, set())
        family_names = {"cli_envelope", "cli_preflight", "cli_gherkin",
                        "cli_mutation_targets", "cli_mutation",
                        "cli_mutation_run", "cli_measure_static",
                        "cli_measure_coverage", "cli_measure_run",
                        "cli_measure_map", "cli_measure_risk"}
        for node in tree.body:  # 仅模块级
            if isinstance(node, ast.ImportFrom) and node.level >= 1:
                if node.module:
                    # `from .cli_x import 名字`（含 `from .cli import …`）：
                    # 导入时绑定名字打断补丁缝，模块级禁用
                    target = node.module.split(".")[0]
                    if target in family_names or target == "cli":
                        for a in node.names:
                            out.append(
                                f"{rel}: 模块级 from .{node.module} import "
                                f"{a.name}（L{node.lineno}）—— 兄弟导入只准"
                                "「导入模块、调用时取属性」（SEE-1772-L6/§SPEC-006）")
                else:
                    # `from . import 模块[, 模块2]`：合法形态，记模块级边
                    graph[me] |= {a.name for a in node.names}
            if isinstance(node, ast.Import):
                for a in node.names:
                    if a.name == "godot_qa_toolkit.cli":
                        out.append(f"{rel}: 导入 cli 本身（L{node.lineno}）—— "
                                   "家族任何层级不得导入入口（SEE-1772-L6）")
            if isinstance(node, ast.ImportFrom) and node.module == "godot_qa_toolkit.cli":
                out.append(f"{rel}: 导入 cli 本身（L{node.lineno}）—— "
                           "家族任何层级不得导入入口（SEE-1772-L6）")
    # 环检测（家族内模块级边）
    def cyc(node, seen, stack):
        if node in stack:
            cycle = stack[stack.index(node):] + [node]
            return cycle
        if node in seen:
            return None
        seen.add(node)
        for nxt in graph.get(node, ()):
            r = cyc(nxt, seen, stack + [node])
            if r:
                return r
        return None

    seen: set = set()
    for start in graph:
        r = cyc(start, seen, [])
        if r:
            out.append("家族模块级导入成环：" + " → ".join(r)
                       + "（SEE-1772-L6）")
            break
    return out


# L7 入口纯度：cli.py 顶层只定义 5 个入口名，其余只能是再导出
CLI_ENTRY_DEFS = {"_add_godot_bin_arg", "_CLI_PROC_ENV_KEYS",
                  "_drift_tool_name", "main", "build_parser"}


def entry_purity_offenders(rel, path) -> list:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
    defined = {n.name for n in tree.body
               if isinstance(n, (ast.FunctionDef, ast.ClassDef))}
    defined |= {t.id for n in tree.body if isinstance(n, ast.Assign)
                for t in n.targets if isinstance(t, ast.Name)}
    defined |= {n.target.id for n in tree.body
                if isinstance(n, ast.AnnAssign)
                and isinstance(n.target, ast.Name)}
    bad = defined - CLI_ENTRY_DEFS
    if bad:
        return [f"{rel}: 顶层定义 {sorted(bad)} 超出入口纯度清单 —— 入口只定义 "
                "build_parser/main/_add_godot_bin_arg/_drift_tool_name/"
                "_CLI_PROC_ENV_KEYS，其余一律再导出（SEE-1772-L7/§SPEC-006）"]
    return []


# L8 驻留清单：两个共享模块的顶层定义名字精确钉死
_RESIDENCY = {
    "src/godot_qa_toolkit/cli_envelope.py": {
        "_emit_godot_unavailable", "_emit", "emit_error", "_error_envelope",
        "_usage_exit", "read_json_document", "write_json_report",
        "print_unmatched_exclusions"},
    "src/godot_qa_toolkit/cli_preflight.py": {
        "_godot_bin_ready", "_apply_godot_bin_or_contract",
        "_resolve_project_root_or_contract",
        "_bootstrap_import_or_contract"},
}


def residency_offenders(files) -> list:
    out = []
    for rel, path in files:
        if rel not in _RESIDENCY:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
        defined = {n.name for n in tree.body
                   if isinstance(n, (ast.FunctionDef, ast.ClassDef))}
        defined |= {t.id for n in tree.body if isinstance(n, ast.Assign)
                    for t in n.targets if isinstance(t, ast.Name)}
        defined |= {n.target.id for n in tree.body
                    if isinstance(n, ast.AnnAssign)
                    and isinstance(n.target, ast.Name)}
        extra = defined - _RESIDENCY[rel]
        missing = _RESIDENCY[rel] - defined
        if extra:
            out.append(f"{rel}: 驻留清单外定义 {sorted(extra)} —— 要加名字先改 "
                       "lint_rules_see1772._RESIDENCY 钉点（SEE-1772-L8/§SPEC-006）")
        if missing:
            out.append(f"{rel}: 驻留清单内名字缺失 {sorted(missing)} —— 条目陈旧，"
                       "摘除或恢复定义（SEE-1772-L8）")
    return out


def boundary_offenders() -> list:
    """L4–L8 + L10 分层门全量违规文案（真实交付树）。"""
    files = cli_family_files()
    out = envelope_write_exit_offenders(files)
    for rel, path in files:
        if rel.endswith("cli_measure_static.py"):
            out += static_module_boundary_offenders(rel, path)
    out += sibling_import_offenders(files)
    out += entry_purity_offenders(CLI_ENTRY,
                                  Path(__file__).parents[2]
                                  / "src" / "godot_qa_toolkit" / "cli.py")
    out += residency_offenders(files)
    out += layering_offenders(iter_src_py())
    return out


# ── L9 入口层不得导入业务域私有名（§SPEC-007 I1；基线为空） ──────────

_ENTRY_PRIVATE_IMPORT_DOMAINS = {"measurement", "mutation", "gherkin",
                                  "coverage", "risk", "registry",
                                  "complexity", "arch", "attrmap"}


def _normalize_domain(mod_or_name: str) -> str:
    """去掉 godot_qa_toolkit. 前缀（绝对导入归一为相对路径形态）。"""
    if mod_or_name.startswith("godot_qa_toolkit."):
        return mod_or_name[len("godot_qa_toolkit."):]
    return mod_or_name


def entry_private_import_offenders(files) -> list:
    """入口层（cli.py + cli_*.py + gutrun.py）的 import 语句或模块属性
    访问业务域下划线私有名即红（基线为空）。只把 import 语句实际绑定
    的名字当作业务域别名：无别名 ``import godot_qa_toolkit.mutation
    .runner`` 绑定的是 ``godot_qa_toolkit``（中间段不是绑定名，同名无
    关变量不误报）；包名按整体精确匹配（``godot_qa_toolkit_extra`` 不
    算）；相对写法 ``from . import <域> [as m]``（入口层模块都在包顶层）
    绑定域包别名，之后再判多级点链访问私有名。"""
    out = []
    for rel, path in files:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
        # Phase 1: import 语句实际绑定的名字 → 归一化目标（域相对形态）
        bindings: dict = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for a in node.names:
                    bindings[a.asname or a.name.split(".")[0]] = \
                        _normalize_domain(a.name)
            elif isinstance(node, ast.ImportFrom):
                base = _normalize_domain(node.module or "")
                for a in node.names:
                    if base in ("", "godot_qa_toolkit"):
                        # `from . import <域> [as m]` 与 `from
                        # godot_qa_toolkit import <域> [as m]`：绑定的都是
                        # 包顶层模块（入口层模块都在包顶层，包名整体匹配）
                        target = a.name
                    else:
                        target = f"{base}.{a.name}"
                    bindings[a.asname or a.name] = target
        # Phase 2: from-import 私有名 + 实际绑定名上的点链私有访问
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                root = _normalize_domain(node.module or "").split(".")[0]
                if root in _ENTRY_PRIVATE_IMPORT_DOMAINS:
                    for a in node.names:
                        if a.name.startswith("_"):
                            out.append(
                                f"{rel}: 导入业务域私有名 {node.module}.{a.name}"
                                f"（L{node.lineno}）—— 入口不得依赖业务域私有名"
                                "（SEE-1772-L9/§SPEC-007 I1）；领域出公开入口")
            # 点链属性访问：任何深度，从绑定到业务域的根 Name 出发
            if isinstance(node, ast.Attribute) and node.attr.startswith("_"):
                parts = [node.attr]
                cur = node.value
                while isinstance(cur, ast.Attribute):
                    parts.append(cur.attr)
                    cur = cur.value
                if isinstance(cur, ast.Name):
                    root = (bindings.get(cur.id) or "").split(".")[0]
                    if root in _ENTRY_PRIVATE_IMPORT_DOMAINS:
                        chain = ".".join([cur.id, *reversed(parts)])
                        out.append(
                            f"{rel}: 模块属性访问业务域私有名 "
                            f"{chain}"
                            f"（L{node.lineno}）—— 入口不得依赖业务域私有名"
                            "（SEE-1772-L9/§SPEC-007 I1）；领域出公开入口")
    return out


# ───────────── L10 业务域不得导入入口层（§SPEC-007 I12） ─────────────

# 业务域包（依赖方向的下游）：入口层（cli.py + cli_* 家族 + gutrun.py）
# 可以导入业务域，业务域不得反向导入入口层。gutrun.py 是入口层，不在
# 扫描域（顶层模块，不属任何业务域包）。
_LAYERING_DOMAIN_DIRS = {"mutation", "measurement", "gherkin", "coverage",
                         "risk", "registry", "complexity", "arch",
                         "attrmap"}


def _entry_layer_target(first: str) -> bool:
    """首段名指向入口层（cli 本体或 cli_* 家族模块）。"""
    return first == "cli" or first.startswith("cli_")


def _entry_layer_import_names(node) -> list:
    """import 节点指向入口层的具名目标（空表 = 无违规）。相对任意层级
    （from .cli / from ..cli_x / from . import cli_envelope）与绝对形态
    （import godot_qa_toolkit.cli / from godot_qa_toolkit.cli import /
    from godot_qa_toolkit import cli）都判。"""
    if isinstance(node, ast.Import):
        return [a.name for a in node.names
                if a.name == "godot_qa_toolkit.cli"
                or a.name.startswith("godot_qa_toolkit.cli_")]
    if isinstance(node, ast.ImportFrom):
        if node.level >= 1:
            if node.module:
                if _entry_layer_target(node.module.split(".")[0]):
                    return [node.module]
                return []
            # `from . import cli[, cli_envelope]` 形态：按别名首段判
            return [a.name for a in node.names
                    if _entry_layer_target(a.name)]
        if node.module and (node.module == "godot_qa_toolkit.cli"
                            or node.module.startswith(
                                "godot_qa_toolkit.cli_")):
            return [node.module]
        if node.module == "godot_qa_toolkit":
            return [f"godot_qa_toolkit.{a.name}" for a in node.names
                    if _entry_layer_target(a.name)]
        return []
    return []


def layering_offenders(files) -> list:
    """业务域模块导入入口层（cli / cli_* 家族）的违规文案（L10）。

    files: [(rel, Path)]（iter_src_py 形态，rel 带 ``src/`` 仓相对前缀）。
    扫描域：八个业务域包（mutation/measurement/gherkin/coverage/risk/
    registry/complexity/arch）内全部 Python 模块——含包内子层、模块级与
    函数内延迟导入。判定：任一 import 指向 cli 本体或 cli_* 家族即红——
    业务域→入口层的依赖方向倒置（I12 的 mutation/target_derivation
    import cli_envelope 即此类；依赖方向只允许入口层→业务域）。"""
    out = []
    for rel, path in files:
        parts = rel.split("/")
        if (len(parts) < 3 or parts[0] != "src"
                or parts[1] != "godot_qa_toolkit"
                or parts[2] not in _LAYERING_DOMAIN_DIRS):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
        for node in ast.walk(tree):
            for target in _entry_layer_import_names(node):
                out.append(
                    f"{rel}: 导入入口层 {target}（L{node.lineno}）—— 业务域"
                    "不得导入入口层 cli/cli_* 家族（SEE-1772-L10/"
                    "§SPEC-007 I12）；依赖方向只允许入口层→业务域（经公开名）")
    return out
