"""SEE-1738 §SPEC-023(c) 卡住登记表 与 §SPEC-024 样本跨进程——单元面。

登记表（`mutation/hang_registry`）：冷热两通道共用的唯一模块，落盘带锁、
跨进程与跨次运行保留；判击杀规则在模块内——同一位点两次未被判成瞬时的
卡住即确认，不限通道组合与轮次；选法（face）或被测代码（scope hash/目标）
变了对应记录作废；表缺失或损坏按空表处理。

样本（`mutation/host_wait`）：落盘在项目 `.qa-cache` 下、按选面键区分，
跨进程与跨次运行共享；缺失或损坏回落 120 秒；并发写不丢样本、不写坏文件；
推导口径不变。
"""


from __future__ import annotations

import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO = Path(__file__).parents[2]
SRC = REPO / "src"



class _Site:
    def __init__(self, sid: str = "s#0") -> None:
        self.stable_id = sid
        self.scope_id = "sc"


def _hang_kwargs(**over):
    kw = dict(channel="cold", selection="dir", face="glob:res://tests/",
              scope_hash="h1", target="res://src/calc.gd",
              wait_cap_ms=120000, wait_source="default", waited_ms=15000,
              progress=None)
    kw.update(over)
    return kw


class TestHangRegistryKillRule:
    """§SPEC-023(c)：判击杀规则——两次未被判成瞬时的卡住即确认。"""

    def test_two_non_transient_hangs_confirm(self, tmp_path):
        from godot_qa_toolkit.mutation import hang_registry
        hang_registry.reset_local()
        hang_registry.configure(str(tmp_path), "run-a")
        m = _Site()
        hang_registry.record(m, **_hang_kwargs())
        assert not hang_registry.is_confirmed(
            m, face=_hang_kwargs()["face"], scope_hash="h1",
            target="res://src/calc.gd"), "一次未瞬时卡住不构成击杀"
        hang_registry.record(m, **_hang_kwargs(channel="worker_hot"))
        assert hang_registry.is_confirmed(
            m, face=_hang_kwargs()["face"], scope_hash="h1",
            target="res://src/calc.gd"), "两次未被判成瞬时的卡住即确认"
        hang_registry.reset_local()

    def test_transient_hang_not_counted(self, tmp_path):
        from godot_qa_toolkit.mutation import hang_registry
        hang_registry.reset_local()
        hang_registry.configure(str(tmp_path), "run-a")
        m = _Site()
        row = hang_registry.record(m, **_hang_kwargs())
        hang_registry.resolve_transient(row)
        hang_registry.record(m, **_hang_kwargs())
        assert not hang_registry.is_confirmed(
            m, face=_hang_kwargs()["face"], scope_hash="h1",
            target="res://src/calc.gd"), "被判成瞬时的卡住不参与计数"
        hang_registry.reset_local()

    def test_cross_run_retention(self, tmp_path):
        """跨次运行保留：上一次运行的非瞬时卡住，下一次仍参与计数。"""
        from godot_qa_toolkit.mutation import hang_registry
        hang_registry.reset_local()
        hang_registry.configure(str(tmp_path), "run-1")
        m = _Site()
        hang_registry.record(m, **_hang_kwargs())
        hang_registry.configure(str(tmp_path), "run-2")
        assert hang_registry.non_transient_count(
            m, face=_hang_kwargs()["face"], scope_hash="h1",
            target="res://src/calc.gd") == 1, "落盘表跨次运行保留"
        hang_registry.record(m, **_hang_kwargs())
        assert hang_registry.is_confirmed(
            m, face=_hang_kwargs()["face"], scope_hash="h1",
            target="res://src/calc.gd"), "跨轮两次未瞬时 → 确认"
        hang_registry.reset_local()

    def test_face_or_scope_change_invalidates(self, tmp_path):
        """测试选法（face）或被测代码（scope hash / 目标）变了 → 旧记录
        作废（不参与计数）。"""
        from godot_qa_toolkit.mutation import hang_registry
        hang_registry.reset_local()
        hang_registry.configure(str(tmp_path), "run-a")
        m = _Site()
        hang_registry.record(m, **_hang_kwargs())
        hang_registry.record(m, **_hang_kwargs(
            face="glob:res://tests/other/"))
        hang_registry.record(m, **_hang_kwargs(scope_hash="h2"))
        hang_registry.record(m, **_hang_kwargs(target="res://src/other.gd"))
        assert not hang_registry.is_confirmed(
            m, face=_hang_kwargs()["face"], scope_hash="h1",
            target="res://src/calc.gd"), \
            "选法/代码域不同的记录不参与计数（只有 1 条同域）"
        hang_registry.reset_local()

    def test_rows_this_run_only(self, tmp_path):
        from godot_qa_toolkit.mutation import hang_registry
        hang_registry.reset_local()
        hang_registry.configure(str(tmp_path), "run-1")
        m = _Site()
        hang_registry.record(m, **_hang_kwargs())
        hang_registry.configure(str(tmp_path), "run-2")
        assert hang_registry.rows_for_run("run-1"), "按运行号可取上一轮登记"
        rows = hang_registry.rows_this_run()
        assert rows == [], "本轮登记表只含本运行号（run-2 还没有行）"
        hang_registry.record(m, **_hang_kwargs())
        assert len(hang_registry.rows_this_run()) == 1
        hang_registry.reset_local()

    def test_corrupt_table_treated_as_empty(self, tmp_path):
        from godot_qa_toolkit.mutation import hang_registry
        table = tmp_path / ".qa-cache" / "hang-registry.json"
        table.parent.mkdir(parents=True)
        table.write_text("{ not json", encoding="utf-8")
        hang_registry.reset_local()
        hang_registry.configure(str(tmp_path), "run-a")
        m = _Site()
        hang_registry.record(m, **_hang_kwargs())
        assert not hang_registry.is_confirmed(
            m, face=_hang_kwargs()["face"], scope_hash="h1",
            target="res://src/calc.gd"), "损坏的表按空表处理（不崩、不猜）"
        hang_registry.reset_local()

    def test_concurrent_writes_keep_all_rows(self, tmp_path):
        from godot_qa_toolkit.mutation import hang_registry
        hang_registry.reset_local()
        hang_registry.configure(str(tmp_path), "run-a")
        m = _Site()

        def _rec(i: int) -> None:
            hang_registry.record(_Site(f"s#{i}"), **_hang_kwargs())

        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(_rec, range(40)))
        assert (  # pin: implementation-behavior: hang_registry 并发写入后总行数不丢保持 40 行
            len(hang_registry.rows()) == 40), '并发写不丢样本（锁内读改写）'
        hang_registry.reset_local()


class TestHangRegistryRowSemantics:
    """§SPEC-023(c)：登记行字段语义——「这是它第几次」按同域自增；
    结局只把未被判成瞬时的行标为 confirmed。"""

    def test_ordinal_increments_within_domain(self, tmp_path):
        from godot_qa_toolkit.mutation import hang_registry
        hang_registry.reset_local()
        hang_registry.configure(str(tmp_path), "run-a")
        m = _Site()
        for _ in range(3):
            hang_registry.record(m, **_hang_kwargs())
        face = _hang_kwargs()["face"]
        ords = [r["ordinal"] for r in hang_registry.rows()
                if r["face"] == face]
        assert ords == [1, 2, 3], f"同域第几次必须自增：{ords}"
        hang_registry.record(m, **_hang_kwargs(face="glob:res://tests/other/"))
        other = [r["ordinal"] for r in hang_registry.rows()
                 if r["face"] == "glob:res://tests/other/"]
        assert other == [1], f"不同选法域各自从 1 起：{other}"
        hang_registry.reset_local()

    def test_confirm_marks_only_non_transient(self, tmp_path):
        from godot_qa_toolkit.mutation import hang_registry
        hang_registry.reset_local()
        hang_registry.configure(str(tmp_path), "run-a")
        m = _Site()
        r1 = hang_registry.record(m, **_hang_kwargs())
        hang_registry.resolve_transient(r1)
        r2 = hang_registry.record(m, **_hang_kwargs())
        hang_registry.confirm(m.stable_id, face=_hang_kwargs()["face"],
                              scope_hash="h1", target="res://src/calc.gd")
        by_id = {r["row_id"]: r["outcome"] for r in hang_registry.rows()}
        assert by_id[r1] == "transient", (
            f"已判瞬时的行不得被 confirm 改成 confirmed：{by_id}")
        assert by_id[r2] == "confirmed", by_id
        hang_registry.reset_local()


class TestReportingNonterminationKeys:
    """§SPEC-023(a)：单列计数/位点清单/具名理由由逐位点 results 求得；
    不终止击杀没有证书不计入 killed_cert_omitted（R2-返修 E）。"""

    def test_summary_keys_and_cert_omitted_exclusion(self):
        from godot_qa_toolkit.mutation.reporting import _mutation_report
        nt = {"id": "s#2", "verdict": "killed",
              "killed_by_nontermination": True,
              "reason": "mutation-induced non-termination: hung twice — x"}
        plain = {"id": "s#1", "verdict": "killed", "reason": "new failure"}
        rep = _mutation_report("x.gd", killed=2, survived=0, timeout_count=0,
                               run_error_count=0, suspect_count=0,
                               invalid_count=0, budget=10,
                               results=[nt, plain])
        s = rep["summary"]
        assert s["nontermination_killed"] == 1, s
        assert s["nontermination_sites"] == ["s#2"], s
        assert s["nontermination_reason"] == nt["reason"], (
            f"理由取位点记录原文（具名「变异体导致不终止」）：{s}")
        assert s.get("killed_cert_omitted") == 1, (
            f"只有普通无证书击杀计入缺证书：{s}")
        rep2 = _mutation_report("x.gd", killed=1, survived=0,
                                timeout_count=0, run_error_count=0,
                                suspect_count=0, invalid_count=0, budget=10,
                                results=[nt])
        assert "killed_cert_omitted" not in rep2["summary"], (
            "只有不终止击杀时不得计入缺证书（R2-返修 E）")
