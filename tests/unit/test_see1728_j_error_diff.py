"""SEE-1728 ①d 工作项 J —— 报错差集击杀（§SPEC-018 a/b/c 行为面）。

替身放在引擎输出层：宿主 marker 行（GQT_GUT_ERRORS <json>）走产品代码
的解析 → 归一化 → 差集 → 并列判定。判定零放宽：(b) 基线已有同错不算
击杀；(c) 基线不可得退回现行判定并具名披露；归属不到测试只披露。
"""

from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "src"

sys.path.insert(0, str(SRC))

from godot_qa_toolkit.mutation import killbail, runner  # noqa: E402
from godot_qa_toolkit.mutation.error_diff import (  # noqa: E402
    error_diff_keys, normalize_gut_error, owner_script_of, owner_test_of)
from godot_qa_toolkit.mutation.runhelp import _sm_classify  # noqa: E402

REC = {"test": "res://tests/unit/test_probe.gd:test_kills",
       "type": 1,
       "msg": "Attempt to call function 'null' in base 'Nil'",
       "loc": "res://src/calc.gd:108", "handled": True}


def _marker(recs):
    return f"GQT_GUT_ERRORS {json.dumps(recs)}".replace("'", '"')


import json  # noqa: E402


@pytest.fixture(autouse=True)
def _reset_j_run_globals():
    """每条用例收尾还原触达的产品模块全局（基线报错集、差集披露旗标）。"""
    yield
    from godot_qa_toolkit.mutation import runhelp
    runner._BASELINE_GUT_ERRORS = None
    runhelp._ERROR_DIFF_DISCLOSED = False


class TestNormalizer:
    def test_volatile_parts_are_normalized(self):
        a = normalize_gut_error({**REC, "loc": "res://src/calc.gd:108"})
        b = normalize_gut_error({**REC, "loc": "res://src/calc.gd:109"})
        assert a == b, "行号抹平"
        a = normalize_gut_error({**REC, "msg": "bad at 0x7f00a1 and "
                                               "gqt-slot-ab12cd34/x"})
        b = normalize_gut_error({**REC, "msg": "bad at 0xdeadbeef and "
                                               "gqt-slot-9988aabb/x"})
        assert a == b, "地址与随机段抹平"

    def test_different_message_is_different_key(self):
        a = normalize_gut_error({**REC, "msg": "one thing"})
        b = normalize_gut_error({**REC, "msg": "another thing"})
        assert a != b

    def test_owner_fields(self):
        assert owner_test_of(REC) == "test_kills"
        assert owner_script_of(REC) == "res://tests/unit/test_probe.gd"

    def test_diff_none_when_baseline_unavailable(self):
        assert error_diff_keys([REC], None) is None


class _FakeMutant:
    kind = "boundary"
    original = "0"
    mutated = "1"
    line = 108
    column = 1
    operator = "0→1"
    stable_id = "s#108#0"
    file = "src/calc.gd"


class TestGR12ParallelKill:
    def _tail(self, recs):
        return ("* test_kills\n[Passed]\n" + killbail.GUT_ERRORS_MARKER
                + " " + json.dumps(recs) + "\n")

    def _classify(self, tail, baseline, ownership_fn=None, silence=True):
        from godot_qa_toolkit.mutation import runhelp
        runner._BASELINE_GUT_ERRORS = baseline
        # 旗标在 runhelp：True=静音一次性行披露；False=先复位（供 stderr
        # 披露断言）；None=保持现状（一次性披露的第二次调用）。
        if silence is True:
            runhelp._ERROR_DIFF_DISCLOSED = True
        elif silence is False:
            runhelp.reset_error_diff_disclosure()
        try:
            return _sm_classify(_FakeMutant(), 0, tail, set(), False,
                                "extends Node\n", ownership_fn, ".")
        finally:
            runner._BASELINE_GUT_ERRORS = None

    def test_handled_error_diff_kills_with_certificate(self, tmp_path,
                                                       monkeypatch):
        """(a)：变异体造成的报错被用例全置 handled、断言值与原实现相同
        → 旧判定 survived；报错差集并列击杀 + 证书以报错测试名签发。"""
        monkeypatch.chdir(tmp_path)
        (tmp_path / "tests" / "unit").mkdir(parents=True)
        (tmp_path / "tests" / "unit" / "test_probe.gd").write_text(
            "extends GutTest\nfunc test_kills() -> void:\n\tpass\n",
            encoding="utf-8")
        tail = self._tail([REC])
        script = "res://tests/unit/test_probe.gd"
        owner = types.SimpleNamespace(
            _by_name={"test_kills": [script]},
            owner_of=lambda n: script if n == "test_kills" else None)
        verdict = self._classify(
            tail, [{**REC, "msg": "unrelated baseline error"}],
            ownership_fn=lambda: owner)
        assert verdict["verdict"] == "killed"
        assert verdict.get("killed_by_error_diff") is True
        assert verdict.get("killed_by"), "证书以报错记录的测试名签发"
        assert verdict["killed_by"][0]["test_name"] == "test_kills"

    def test_baseline_same_error_is_not_killed(self):
        """(b)：基线已有、用例声明为预期的报错在变异体下原样出现 → 不算
        击杀（survived 维持）。"""
        tail = self._tail([REC])
        verdict = self._classify(tail, [REC])
        assert verdict["verdict"] == "survived"
        assert "killed_by_error_diff" not in verdict

    def test_instance_id_renormalized_no_false_kill(self):
        """(b)+J-R5：基线声明为预期的报错带着每次不同的实例编号（
        节点名#数字）重现 → 归一化抹平 → 不算击杀。"""
        base = {**REC, "msg": "Node#1001: something expected"}
        mutant = {**REC, "msg": "Node#8823: something expected"}
        tail = self._tail([mutant])
        verdict = self._classify(tail, [base])
        assert verdict["verdict"] == "survived", verdict.get("verdict")
        assert "killed_by_error_diff" not in verdict

    def test_chunk_worker_sets_baseline_from_payload(self, monkeypatch,
                                                     tmp_path):
        """J-R3：默认并行的子进程经 payload 拿到基线报错集（进程内存的
        全局量回不来，随预计算基线一起下发）。"""
        from godot_qa_toolkit.mutation import merging, runner

        runner._BASELINE_GUT_ERRORS = None
        payload = {"project_root": str(tmp_path), "file": "res://x.gd",
                   "budget": 1, "timeout_s": 10, "tests_glob": None,
                   "baseline_gut_errors": [dict(REC)],
                   "baseline": None, "retry_ids": [], "serial": False}
        # _chunk_worker 会真跑 run_mutation——只测「设全局」段：直接调
        # 内部前段不可行，改以 payload 键存在 + worker 读取行为钉
        monkeypatch.setattr(merging, "_x",
                            lambda name: (lambda *a, **k: {"ok": True,
                                                           "mutants": 0}))
        out = merging._chunk_worker(payload)
        assert runner._BASELINE_GUT_ERRORS == [dict(REC)]
        assert "_gut_diag_transfer" not in out

    def test_run_entry_resets_baseline(self, tmp_path):
        """J-R3：run 入口清零（同一进程上一次 cold 源的基线不沿用）。"""
        from godot_qa_toolkit.mutation import runner
        runner._BASELINE_GUT_ERRORS = [dict(REC)]
        # 入口清零与 diagnostics 清零同一落点（executor.run_mutation_files
        # 开头）——以源码顺序钉住（行为面：并行用例已在 transfer 用例钉）。
        src = (REPO / "src" / "godot_qa_toolkit" / "mutation"
               / "executor.py").read_text()
        i_ld = src.index("_ld.clear()")
        i_bl = src.index("_rr._BASELINE_GUT_ERRORS = None", i_ld)
        assert 0 < i_ld < i_bl, "基线清零必须紧跟诊断清零（run 入口）"

    def test_baseline_unavailable_falls_back_with_disclosure(
            self, capsys):
        """(c)：基线报错集不可得 → 退回现行判定 + verdict 具名披露
        （不默认基线无报错）。"""
        tail = self._tail([REC])
        verdict = self._classify(tail, None)
        assert verdict["verdict"] == "survived"
        assert verdict.get("error_diff") == "unavailable"

    def test_stderr_disclosed_once_per_run(self, capsys):
        """(c)：stderr 一次性具名披露在旗标所在模块 runhelp 上——首腿
        披露、旗标置位、同进程第二条腿不再重复（修前旗标被设在 runner
        上，披露从未被静音也从未被断言）。"""
        from godot_qa_toolkit.mutation import runhelp
        tail = self._tail([REC])
        v1 = self._classify(tail, None, silence=False)
        assert v1["verdict"] == "survived"
        assert v1.get("error_diff") == "unavailable"
        err1 = capsys.readouterr().err
        assert "error-diff kill source unavailable" in err1, err1
        assert runhelp._ERROR_DIFF_DISCLOSED is True, "披露后旗标必须置位"
        self._classify(tail, None, silence=None)  # 保持旗标 → 不再披露
        err2 = capsys.readouterr().err
        assert "error-diff kill source unavailable" not in err2, \
            f"同进程第二条腿不得重复披露：{err2}"

    def test_unattributable_diff_disclosed_not_killed(self):
        """(c)：归属不到测试的报错不计击杀、只披露。"""
        orphan = {"test": "", "type": 1, "msg": "orphan error",
                  "loc": "res://x.gd:1", "handled": True}
        tail = self._tail([orphan])
        verdict = self._classify(tail, [])
        assert verdict["verdict"] == "survived"
        assert verdict.get("handled_errors"), "只披露 handled_errors"
        assert "killed_by_error_diff" not in verdict


class TestJR8IncrementMerge:
    """J-R8：续新报错面按测试合并——重跑的测试换新、没重跑的保留、
    被删的清掉；残缺面不得当基线（None 退回）。"""

    def test_rerun_test_replaced_others_kept(self):
        from godot_qa_toolkit.mutation.error_diff import merge_gut_error_map
        old = {"res://tests/a.gd::test_old": ["old-key"],
               "res://tests/b.gd::test_keep": ["keep-key"]}
        fresh = [{"test": "res://tests/a.gd::test_old", "type": 1,
                  "msg": "new error", "loc": "res://a.gd:9"}]
        out = merge_gut_error_map(old, fresh)
        assert "res://tests/a.gd::test_old" in out and (
            "old-key" not in out["res://tests/a.gd::test_old"])
        assert out["res://tests/b.gd::test_keep"] == ["keep-key"]

    def test_dropped_script_cleared(self):
        from godot_qa_toolkit.mutation.error_diff import merge_gut_error_map
        old = {"res://tests/gone.gd::test_x": ["gone-key"]}
        out = merge_gut_error_map(old, [], dropped_scripts={"res://tests/gone.gd"})
        assert out == {}

    def test_no_baseline_and_no_fresh_is_unavailable(self):
        from godot_qa_toolkit.mutation.error_diff import merge_gut_error_map
        assert merge_gut_error_map(None, None) is None
