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

    def _classify(self, tail, baseline, ownership_fn=None):
        runner._BASELINE_GUT_ERRORS = baseline
        runner._ERROR_DIFF_DISCLOSED = True  # 静音一次性行披露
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

    def test_baseline_unavailable_falls_back_with_disclosure(
            self, capsys):
        """(c)：基线报错集不可得 → 退回现行判定 + verdict 具名披露
        （不默认基线无报错）。"""
        tail = self._tail([REC])
        verdict = self._classify(tail, None)
        assert verdict["verdict"] == "survived"
        assert verdict.get("error_diff") == "unavailable"

    def test_unattributable_diff_disclosed_not_killed(self):
        """(c)：归属不到测试的报错不计击杀、只披露。"""
        orphan = {"test": "", "type": 1, "msg": "orphan error",
                  "loc": "res://x.gd:1", "handled": True}
        tail = self._tail([orphan])
        verdict = self._classify(tail, [])
        assert verdict["verdict"] == "survived"
        assert verdict.get("handled_errors"), "只披露 handled_errors"
        assert "killed_by_error_diff" not in verdict
