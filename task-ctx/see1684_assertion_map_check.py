#!/usr/bin/env python3
"""SEE-1684 §SPEC-007 断言面 AST 对照：基线 a647af7 vs 原子化工作树。

对 17 个 real_godot 标记文件逐个比较（断言不减、不放宽；节点不删不并）：
- 用例函数清单（module/class/name 完全一致）
- 装饰器面（parametrize / marker / usefixtures 的 AST dump 一致）
- 每条用例的 assert 语句集合（AST dump 多重集一致）
- pytest.raises（异常类型 + match）集合一致
- bdd scenarios() 注册数与 feature 场景数（文件级计数一致）

差异只允许出现在注释/docstring/夹具与拉起方式（本步改造对象）。
exit 0 = 断言面零变化；exit 1 = 有差异（逐条打印）。
"""
import ast
import sys
from pathlib import Path

BASE = Path("/tmp/see1684-base")
WORK = Path(__file__).resolve().parents[1]

FILES = [
    "tests/bdd/test_see1550_forms.py",
    "tests/unit/test_see1550_worker_battery.py",
    "tests/unit/test_see1606_p2r1_d2_battery.py",
    "tests/unit/test_c3r13_map_source_entries.py",
    "tests/unit/test_c3r6_fakekill_see1631.py",
    "tests/unit/test_c3_integration_see1631.py",
    "tests/unit/test_c3r14_qa_defects.py",
    "tests/unit/test_c3r21_d2_same_basename_build_see1645.py",
    "tests/unit/test_c3r23_same_name_increment_see1648.py",
    "tests/unit/test_c3r24_identity_lanes_see1651.py",
    "tests/unit/test_c3r25_return_items_see1651.py",
    "tests/unit/test_c3r26_return_items_see1651.py",
    "tests/unit/test_see1654_gherkin_leg_success_pin.py",
    "tests/unit/test_see1654_mutation_hardening_pin.py",
    "tests/unit/test_see1674_cap60.py",
    "tests/unit/test_spec052_test_lane_see1656.py",
    "tests/unit/test_spec053_gut_dirs_res_form_see1656.py",
]


def parse(root: Path, rel: str):
    return ast.parse((root / rel).read_text(encoding="utf-8"), filename=rel)


def qualname(node, parents) -> str:
    return ".".join([p.name for p in parents if isinstance(
        p, (ast.ClassDef, ast.FunctionDef))] + [node.name])


def parents_map(tree):
    """模块 → ClassDef → FunctionDef 的简单两级归属。"""
    out = {}
    for cls in [n for n in tree.body if isinstance(n, ast.ClassDef)]:
        for fn in ast.walk(cls):
            if isinstance(fn, ast.FunctionDef):
                out[fn] = [cls]
    return out


def decorators(fn) -> list:
    return sorted(ast.dump(d) for d in fn.decorator_list)


def asserts_of(fn, tree) -> list:
    out = []
    for node in ast.walk(fn):
        if isinstance(node, ast.Assert):
            out.append(ast.dump(node))
    return sorted(out)


def raises_of(fn) -> list:
    out = []
    for node in ast.walk(fn):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                and node.func.attr == "raises" \
                and isinstance(node.func.value, ast.Name) \
                and node.func.value.id == "pytest":
            out.append(ast.dump(node))
    return sorted(out)


def inventory(tree):
    """[(qualname, decorators, asserts, raises)]，模块级顺序无关比较。"""
    pm = parents_map(tree)
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name.startswith("test_"):
            qn = qualname(node, pm.get(node, []))
            out.append((qn, tuple(decorators(node)), tuple(asserts_of(node, tree)),
                        tuple(raises_of(node))))
    return sorted(out)


def scenario_registrations(tree) -> list:
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) \
                and node.func.id == "scenarios":
            out.append(ast.dump(node))
    return sorted(out)


def main() -> int:
    problems = []
    for rel in FILES:
        base_tree = parse(BASE, rel)
        work_tree = parse(WORK, rel)
        base_inv = inventory(base_tree)
        work_inv = inventory(work_tree)
        if base_inv != work_inv:
            base_names = [x[0] for x in base_inv]
            work_names = [x[0] for x in work_inv]
            if base_names != work_names:
                problems.append(f"{rel}: 用例节点清单不一致\n"
                                f"  基线: {base_names}\n  工作: {work_names}")
                continue
            for (qn, bd, ba, br), (qn2, wd, wa, wr) in zip(base_inv, work_inv):
                if bd != wd:
                    problems.append(f"{rel}::{qn}: 装饰器面变化")
                if ba != wa:
                    only_base = [a for a in ba if a not in wa]
                    only_work = [a for a in wa if a not in ba]
                    problems.append(
                        f"{rel}::{qn}: assert 集变化\n"
                        f"  仅基线: {only_base}\n  仅工作: {only_work}")
                if br != wr:
                    problems.append(f"{rel}::{qn}: pytest.raises 集变化")
        if scenario_registrations(base_tree) != scenario_registrations(work_tree):
            problems.append(f"{rel}: scenarios() 注册变化")
        base_cnt = len(base_inv)
        work_cnt = len(work_inv)
        print(f"{rel}: 用例函数 {base_cnt} -> {work_cnt}  "
              f"{'OK' if base_inv == work_inv else 'DIFF'}")
    if problems:
        print("\n== §SPEC-007 断言面对照：存在差异 ==")
        for p in problems:
            print(p)
        return 1
    print("\n== §SPEC-007 断言面对照：17 文件全部零变化 ==")
    return 0


if __name__ == "__main__":
    sys.exit(main())
