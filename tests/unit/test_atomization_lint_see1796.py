"""SEE-1796 §SPEC-017：边界 lint 用例（P1 探针 / P2 池构造）。

负对照样例：perf 之外的探针读取/池构造判红；perf 文件自身放行；
基线卫生自检绿（基线恰与真实树一致）。
"""


from __future__ import annotations  # gazelle:include_dep //:cat_src_all_info

import ast
import sys
from pathlib import Path

import pytest


import tests.unit.lint_rules_see1796 as rules


def _tree(src: str):
    return ast.parse(src)


class TestProbeRule:
    def test_existing_tree_has_no_new_probe_offenders(self):
        files = rules.src_files()
        assert rules.perf_probe_offenders(files) == []

    def test_existing_tree_baseline_hygiene_green(self):
        files = rules.src_files()
        assert rules.perf_probe_baseline_stale(files) == []

    def test_new_probe_read_outside_perf_is_red(self, tmp_path):
        p = tmp_path / "business.py"
        p.write_text('TEXT = "/proc/meminfo"\n')
        files = [("src/godot_qa_toolkit/mutation/business.py",
                  _tree(p.read_text()))]
        out = rules.perf_probe_offenders(files)
        assert out and "/proc/meminfo" in out[0]

    def test_probe_in_perf_probe_file_is_allowed(self, tmp_path):
        p = tmp_path / "probe.py"
        p.write_text('TEXT = "/proc/meminfo"\n')
        rel = "src/godot_qa_toolkit/gutexec/_perf_probe.py"
        files = [(rel, _tree(p.read_text()))]
        assert rules.perf_probe_offenders(files) == []

    def test_baseline_stale_when_site_disappears(self):
        files = [("src/godot_qa_toolkit/stagetiming.py", _tree("X = 1\n"))]
        out = rules.perf_probe_baseline_stale(files)
        assert out and "摘除登记" in out[0]

    def test_baseline_growth_is_red(self, tmp_path):
        p = tmp_path / "st.py"
        p.write_text('A = "VmHWM:"\nB = "VmHWM:"\nC = "VmHWM:"\nD = "VmHWM:"\n')
        files = [("src/godot_qa_toolkit/stagetiming.py",
                  _tree(p.read_text()))]
        out = rules.perf_probe_offenders(files)
        assert out and "超基线" in out[0]


class TestPoolRule:
    def test_existing_tree_matches_baseline(self):
        files = rules.src_files()
        assert rules.perf_pool_offenders(files) == []
        assert rules.perf_pool_baseline_stale(files) == []

    def test_new_pool_construction_outside_perf_is_red(self, tmp_path):
        p = tmp_path / "biz.py"
        p.write_text(
            "from concurrent.futures import ThreadPoolExecutor\n"
            "def f():\n"
            "    with ThreadPoolExecutor(max_workers=2) as x:\n"
            "        pass\n")
        files = [("src/godot_qa_toolkit/gherkin/biz.py",
                  _tree(p.read_text()))]
        out = rules.perf_pool_offenders(files)
        assert out and "ThreadPoolExecutor" in out[0]

    def test_seam_assignment_outside_perf_counts(self, tmp_path):
        p = tmp_path / "seam.py"
        p.write_text("import concurrent.futures\n"
                     "_pool = ProcessPoolExecutor\n")
        files = [("src/godot_qa_toolkit/mutation/seam.py",
                  _tree(p.read_text()))]
        out = rules.perf_pool_offenders(files)
        assert out and "ProcessPoolExecutor" in out[0]

    def test_pool_in_perf_run_is_allowed(self, tmp_path):
        p = tmp_path / "run.py"
        p.write_text("from concurrent.futures import ProcessPoolExecutor\n"
                     "def make():\n"
                     "    return ProcessPoolExecutor(max_workers=1)\n")
        rel = "src/godot_qa_toolkit/gutexec/_perf_run.py"
        files = [(rel, _tree(p.read_text()))]
        assert rules.perf_pool_offenders(files) == []

    def test_pool_baseline_stale_when_site_disappears(self, monkeypatch):
        # U3 真实树池基线已清零；负对照用临时基线钉「计数 0 → 摘除登记」语义不变。
        monkeypatch.setattr(rules, "_POOL_BASELINE", {
            ("src/godot_qa_toolkit/measurement/arms.py", "ThreadPoolExecutor"): 1})
        files = [("src/godot_qa_toolkit/measurement/arms.py",
                  _tree("X = 1\n"))]
        out = rules.perf_pool_baseline_stale(files)
        assert out and "摘除登记" in out[0]

    def test_pool_baseline_growth_is_red(self, tmp_path, monkeypatch):
        monkeypatch.setattr(rules, "_POOL_BASELINE", {
            ("src/godot_qa_toolkit/measurement/arms.py", "ThreadPoolExecutor"): 1})
        p = tmp_path / "arms.py"
        p.write_text(
            "from concurrent.futures import ThreadPoolExecutor\n"
            "def a():\n    return ThreadPoolExecutor(max_workers=1)\n"
            "def b():\n    return ThreadPoolExecutor(max_workers=1)\n"
            "def c():\n    return ThreadPoolExecutor(max_workers=1)\n")
        files = [("src/godot_qa_toolkit/measurement/arms.py",
                  _tree(p.read_text()))]
        out = rules.perf_pool_offenders(files)
        assert out and "超基线" in out[0]
