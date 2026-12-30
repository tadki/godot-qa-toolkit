"""§SPEC-051 真机车道一致性结构检查（取代手写计数钉）。

不依赖任何手写计数：真机标记（pytest.mark.real_godot）↔ REAL_GODOT_LABELS 名单
↔ 宏接线三方结构一致；增删真机测试不需要手改任何名单或数字。
"""

from __future__ import annotations  # gazelle:include_dep //:cat_bazel_all_info,//:cat_root_all_info,//:cat_tests_all_info

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

def _has_real_mark(tree) -> bool:
    """AST 级检测 ``pytest.mark.real_godot``（装饰器/``pytestmark`` 赋值均覆盖；
    字符串字面量与合成 AST 样例文本不算标记）。"""
    for node in ast.walk(tree):
        if (isinstance(node, ast.Attribute) and node.attr == "real_godot"
                and isinstance(node.value, ast.Attribute)
                and node.value.attr == "mark"
                and isinstance(node.value.value, ast.Name)
                and node.value.value.id == "pytest"):
            return True
    return False


def _lane_labels() -> set:
    tree = ast.parse((ROOT / "bazel/test_tables.bzl").read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "REAL_GODOT_LABELS":
            return set(ast.literal_eval(node.value))
    return set()


def _label_to_srcs() -> dict:
    out = {}
    for bpath in (ROOT / "tests").rglob("BUILD.bazel"):
        pkg = str(bpath.parent.relative_to(ROOT)).replace("\\", "/")
        tree = ast.parse(bpath.read_text(encoding="utf-8"))
        for node in tree.body:
            if not (isinstance(node, ast.Expr) and isinstance(node.value, ast.Call)):
                continue
            call = node.value
            fname = call.func.id if isinstance(call.func, ast.Name) else (
                call.func.attr if isinstance(call.func, ast.Attribute) else "")
            if fname != "pytest_test":
                continue
            kws = {kw.arg: kw.value for kw in call.keywords if kw.arg}
            nm = kws.get("name")
            if not (isinstance(nm, ast.Constant) and isinstance(nm.value, str)):
                continue
            label = f"//{pkg}:{nm.value}" if pkg else f"//:{nm.value}"
            sn = kws.get("srcs")
            srcs = [e.value for e in sn.elts if isinstance(e, ast.Constant)
                    and isinstance(e.value, str)] if isinstance(sn, ast.List) else []
            out[label] = [f"{pkg}/{s}" if pkg else s for s in srcs]
    return out


def _marked_files() -> set:
    marked = set()
    for p in (ROOT / "tests").rglob("*.py"):
        try:
            tree = ast.parse(p.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        if _has_real_mark(tree):
            marked.add(str(p.relative_to(ROOT)).replace("\\", "/"))
    return marked


def test_macro_wires_real_godot_tag_for_labels_in_table():
    defs = (ROOT / "bazel/defs.bzl").read_text(encoding="utf-8")
    assert "real_godot" in defs, "宏必须保留 real_godot 标签接线"
    assert re.search(r'full_tags = \[x for x in full_tags if x not in \("fast", "manual"\)\] \+ \["real_godot"\]',
                     defs), "宏 is_real 分支必须把标签换成 real_godot（快车道 -real_godot 过滤因此天然排除真机目标）"


def test_every_real_godot_marker_file_is_in_lane_table():
    labels = _lane_labels()
    label_to_srcs = _label_to_srcs()
    src_to_label = {}
    for label, srcs in label_to_srcs.items():
        for s in srcs:
            src_to_label[s] = label
    for rel in _marked_files():
        assert rel in src_to_label, f"带 real_godot 标记的文件不在任何 pytest_test 目标: {rel}"
        assert src_to_label[rel] in labels, (
            f"带 real_godot 标记的目标不在 REAL_GODOT_LABELS 名单: {rel}")


def test_every_lane_label_target_file_carries_marker():
    labels = _lane_labels()
    label_to_srcs = _label_to_srcs()
    marked = _marked_files()
    print("DIAG ROOT=", ROOT, "marked_n=", len(marked),
          "cap60_in=", "tests/real/test_see1674_cap60_real.py" in marked,
          "e2egut_in=", "tests/real/test_see1794_runplan_e2e_gut.py" in marked,
          "c3int_in=", "tests/real/test_c3_integration_see1631_real.py" in marked,
          "sample_marked=", sorted(marked)[:3])
    for label in labels:
        assert label in label_to_srcs, f"REAL_GODOT_LABELS 名单里的目标不存在: {label}"
        srcs = label_to_srcs[label]
        hit = any(s in marked for s in srcs)
        assert hit, (f"名单目标 {label} 的测试文件不带 real_godot 标记: {srcs}; "
                     f"marked_n={len(marked)} "
                     f"probe_in_marked={'tests/real/test_see1674_cap60_real.py' in marked}")


def test_no_handwritten_count_pins_on_real_godot_lane():
    offenders = []
    pin_name = "MARKED_" + "COUNT_PIN"
    for rel in _marked_files():
        text = (ROOT / rel).read_text(encoding="utf-8")
        for pat in (re.compile(pin_name), re.compile(r"=\s*\d+\s*#.*真机.*计数")):
            if pat.search(text):
                offenders.append(rel)
    assert not offenders, f"真机车道仍存在手写计数钉: {offenders}"


def test_lane_labels_all_exist_as_files():
    labels = _lane_labels()
    label_to_srcs = _label_to_srcs()
    missing = [lbl for lbl in labels if lbl not in label_to_srcs]
    assert not missing, f"名单指向不存在的目标: {missing[:5]}"
