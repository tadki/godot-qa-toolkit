"""SEE-1772 §SPEC-002/003/005 规范沉淀：三条静态 lint 规则（非测试模块）。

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
不在本门扫描域）。判定：共享原语模块 ``mutation/gdscan.py`` 之外的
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
"""
from __future__ import annotations

import ast
from pathlib import Path


def iter_src_py():
    """(rel, path)：src/ 全树 Python 文件，rel 带 ``src/`` 仓相对前缀。"""
    src = Path(__file__).resolve().parents[2] / "src"
    for p in sorted(src.rglob("*.py")):
        yield "src/" + p.relative_to(src).as_posix(), p


def src_files():
    """[(rel, tree)]：src/ 全树已解析 AST（L1 扫描域）。"""
    return [(rel, ast.parse(p.read_text(encoding="utf-8"), filename=rel))
            for rel, p in iter_src_py()]


def mutation_src_files():
    """[(rel, tree)]：mutation 包内已解析 AST（L2 扫描域）。"""
    return [(rel, tree) for rel, tree in src_files()
            if rel.startswith("src/godot_qa_toolkit/mutation/")]


_L2_SHARED_MODULE = "src/godot_qa_toolkit/mutation/gdscan.py"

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
            "mutation/gdscan.py 之外重定义 —— 单源门（SEE-1772-L2）；"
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

FILE_LINE_LIMIT = 800

# 存量超线基线（初建于交付头 871ae05a；随并入 master b7708162 的
# SEE-1769 增量在 4665c371 重述——cli/runner/planning/equivalent/
# test_risk/test_see1564 六条计数上抬与 executor.py 新条目均为并入侧
# 既有事实，非本批增长；splitlines 口径）：只登记当前真实 ≥800 行的
# 文件，不得用来掩盖新增超线文件。文件降回 <800 行或被删除 → 条目
# 陈旧须摘除；基线内文件行数超过登记值 → 变长即红；回落（仍 ≥800）
# 不红（棘轮 max_seen 口径：登记值即历史最高，允许回落后再回升到
# 登记值以内）。
_FILE_LENGTH_BASELINE = {
    "src/godot_qa_toolkit/cli.py": 3416,
    "src/godot_qa_toolkit/measurement/increment.py": 2672,
    "tests/unit/test_canonical_report_see1546.py": 1729,
    "src/godot_qa_toolkit/measurement/arms.py": 1606,
    "tests/unit/test_final_review_r25.py": 1517,
    "src/godot_qa_toolkit/mutation/truth_select.py": 1488,
    "src/godot_qa_toolkit/mutation/runner.py": 1359,
    "tests/unit/test_c3_integration_see1631.py": 1281,
    "src/godot_qa_toolkit/measurement/attribution.py": 1240,
    "src/godot_qa_toolkit/mutation/reporting.py": 1071,
    "src/godot_qa_toolkit/gutexec/engine.py": 1063,
    "src/godot_qa_toolkit/measurement/orchestrator.py": 1036,
    "src/godot_qa_toolkit/mutation/planning.py": 999,
    "tests/unit/test_gherkin_v2_see1468.py": 985,
    "tests/unit/test_see1666_cli_envelope.py": 952,
    "tests/unit/test_mutation_eta_see1754.py": 931,
    "src/godot_qa_toolkit/mutation/identity.py": 903,
    "tests/unit/test_isolation_runner_gate.py": 903,
    "tests/unit/test_gut_run_exec_see1706.py": 885,
    "src/godot_qa_toolkit/gherkin/mutate_runner.py": 868,
    "tests/unit/test_see1728_k.py": 865,
    "tests/unit/test_see1668_harden_threading.py": 862,
    "src/godot_qa_toolkit/mutation/equivalent.py": 850,
    "tests/unit/test_risk_see1546.py": 853,
    "src/godot_qa_toolkit/mutation/verdict_source.py": 834,
    "src/godot_qa_toolkit/mutation/executor.py": 803,  # SEE-1769 并入（b7708162），非本批增长
    "tests/unit/test_see1564_hardener_strengthen.py": 816,
}


def py_line_counts():
    """[(rel, 行数)]：src/ 与 tests/ 全树 Python 文件（splitlines 计数，
    带 `src/`/`tests/` 仓相对前缀，与 L1/L2 的 rel 形态一致）。"""
    root = Path(__file__).resolve().parents[2]
    out = []
    for top in ("src", "tests"):
        base = root / top
        for p in sorted(base.rglob("*.py")):
            rel = f"{top}/" + p.relative_to(base).as_posix()
            out.append((rel, len(p.read_text(encoding="utf-8").splitlines())))
    return out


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
