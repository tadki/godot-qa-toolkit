"""SEE-1819 §SPEC-A15 原生核对入口：

    PYTHONPATH="$PWD/src" python3 tools/lint/see1819_cap.py

输入 tests/test_count_baseline_see1819.txt；计数口径 = 默认 not real_godot
下每文件 pytest 收集条数（参数化与 BDD 展开计入）。未登记文件 ≤18；
登记文件 actual ≤ 登记值；末行 `manifest_entries=N checked_files=M PASS|FAIL`，
退出码 0/1。规则与 conftest 收集钩子共用 tools/lint/see1819_cap_rule.py。
"""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_rule_module():
    rule_path = REPO_ROOT / "tools" / "lint" / "see1819_cap_rule.py"
    spec = importlib.util.spec_from_file_location(
        "see1819_cap_rule", rule_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _collect_counts():
    """进程内跑 pytest 收集（不派生进程），按文件统计收集条数。"""
    # 裸跑（判据命令只给 PYTHONPATH=src/）时仓根不在 sys.path，tests/ 下
    # 模块级 `from tools.lint...` 的测试文件收集即 ModuleNotFoundError；
    # 仓根由本脚本自定位（REPO_ROOT），与计数/上限判定规则无关。
    sys.path.insert(0, str(REPO_ROOT))
    import pytest

    counts: "dict[str, int]" = {}

    class _Counter:
        def pytest_collection_modifyitems(self, items):
            for item in items:
                if item.get_closest_marker("real_godot"):
                    continue
                rel = item.nodeid.split("::", 1)[0]
                if rel.startswith("tests/") and rel.endswith(".py"):
                    counts[rel] = counts.get(rel, 0) + 1

    # 关掉 conftest 的即场 enforcement（由本脚本统一评估与打印）。
    os.environ["SEE1819_CAP_REPORT_ONLY"] = "1"
    try:
        rc = pytest.main(
            ["tests/", "--collect-only", "-q",
             "-m", "not real_godot", "-p", "no:cacheprovider",
             "-o", "addopts=--import-mode=importlib --strict-markers"],
            plugins=[_Counter()])
    finally:
        os.environ.pop("SEE1819_CAP_REPORT_ONLY", None)
    if rc != 0:
        return None
    return counts


def main() -> int:
    rule = _load_rule_module()
    try:
        caps = rule.load_baseline(REPO_ROOT / rule.BASELINE_RELPATH)
    except (OSError, ValueError) as exc:
        print(f"baseline error: {exc}")
        print("manifest_entries=0 checked_files=0 FAIL")
        return 1
    counts = _collect_counts()
    if counts is None:
        print("collection failed (pytest rc != 0)")
        print("manifest_entries=%d checked_files=0 FAIL" % len(caps))
        return 1
    errors = rule.check_counts(counts, caps)
    for err in errors:
        print(err)
    print(rule.format_summary(counts, caps, errors))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
