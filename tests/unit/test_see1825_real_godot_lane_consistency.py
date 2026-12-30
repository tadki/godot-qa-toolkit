"""§SPEC-051 真机车道一致性结构检查（取代手写计数钉）。

真机标记（pytest.mark.real_godot）↔ REAL_GODOT_LABELS 名单↔ 宏接线三方结构
一致；名单由 tools/lint/gen_repo_filegroups.py 从标记自动派生（生成文件、check_stale
保鲜门核对），增删带标记测试只需重跑生成器、无需手改名单条目。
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


def _macro_tag_wired(defs_text: str) -> bool:
    """AST 结构判定宏对真机名单目标的标签接线：is_real 分支把 "real_godot" 加进
    full_tags，且 full_tags 作为 tags 实参传给 pytest 规则调用。"""
    tree = ast.parse(defs_text)
    for fn in tree.body:
        if not isinstance(fn, ast.FunctionDef):
            continue
        matched_list = False
        for n in ast.walk(fn):
            if (isinstance(n, ast.Assign) and len(n.targets) == 1
                    and isinstance(n.targets[0], ast.Name) and n.targets[0].id == "is_real"
                    and isinstance(n.value, ast.Call)
                    and isinstance(n.value.func, ast.Name) and n.value.func.id == "_matches"
                    and any(isinstance(a, ast.Name) and a.id == "REAL_GODOT_LABELS"
                            for a in n.value.args)):
                matched_list = True
        if not matched_list:
            continue
        full_tags_has_tag = False
        tags_arg_uses_full = False
        for n in ast.walk(fn):
            if (isinstance(n, ast.If) and isinstance(n.test, ast.Name) and n.test.id == "is_real"):
                for stmt in n.body:
                    if (isinstance(stmt, ast.Assign)
                            and any(isinstance(t, ast.Name) and t.id == "full_tags"
                                    for t in stmt.targets)):
                        for sub in ast.walk(stmt.value):
                            if isinstance(sub, ast.Constant) and sub.value == "real_godot":
                                full_tags_has_tag = True
            if isinstance(n, ast.Call):
                fname = n.func.id if isinstance(n.func, ast.Name) else getattr(n.func, "attr", "")
                if "pytest_test" in fname:
                    for kw in n.keywords:
                        if kw.arg == "tags" and isinstance(kw.value, ast.Name) and kw.value.id == "full_tags":
                            tags_arg_uses_full = True
        return full_tags_has_tag and tags_arg_uses_full
    return False


def test_macro_wires_real_godot_tag_for_labels_in_table():
    defs = (ROOT / "bazel/defs.bzl").read_text(encoding="utf-8")
    assert _macro_tag_wired(defs), (
        "宏 is_real 分支必须把 real_godot 标签写进 full_tags 并作为 tags 传给 pytest 规则")


def test_macro_wiring_check_rejects_synthetic_breaks():
    real_defs = (ROOT / "bazel/defs.bzl").read_text(encoding="utf-8")
    broken1 = real_defs.replace('+ ["real_godot"]', '+ ["zz_probe_tag"]')
    assert not _macro_tag_wired(broken1)
    broken2 = real_defs.replace("tags = full_tags", "tags = list(tags)")
    assert not _macro_tag_wired(broken2)
    assert _macro_tag_wired(real_defs)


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


def test_lane_labels_generated_from_markers_no_hand_edit():
    txt = (ROOT / "bazel/test_tables.bzl").read_text(encoding="utf-8")
    assert txt.startswith("# GENERATED by tools/lint/gen_repo_filegroups.py")
    assert "# pin:" not in txt and "CLI_SUBPROC_TEST_LABELS" not in txt
    marked = _marked_files()
    label_to_srcs = _label_to_srcs()
    expected = {lbl for lbl, srcs in label_to_srcs.items() if any(s in marked for s in srcs)}
    assert _lane_labels() == expected and expected
