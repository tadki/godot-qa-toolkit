"""SEE-1806 §SPEC-005：账本路径单轮续新（批 4 收口）。

单轮顺序与引擎次数、未重跑记录逐字节不变、部分重跑失败指针与臂状态
不动（具名失败带属性）、增量基线取自投影、records 一次装载计数、
`_evaluate_fresh` 透传计划、装填前校验不作第二套判据、执行器选择（裁定
D：阈值/全臂过期）。零真 Godot（公开名桩）。"""


from __future__ import annotations

from pathlib import Path

import pytest

from godot_qa_toolkit.attrmap import ledger_gate

from godot_qa_toolkit.attrmap import ledger_key as lk

from godot_qa_toolkit.attrmap import ledger_renew

from godot_qa_toolkit.map_errors import BaselineSourceError, MapContractError

IDA = "res://tests/unit/test_a.gd::test_a"

IDB = "res://tests/unit/test_b.gd::test_b"

GH = "gherkin://feature/demo::s0"

class TestSpec006CrapLineCoverage:

    def test_restore_export_branches(self, tmp_path, monkeypatch):
        """``_restore_export``：before=None 删现存导出（正常与 unlink
        OSError 吞掉两形）、before 有值时导出缺失/字节漂移写回旧字节。"""
        import pathlib

        root = str(tmp_path)
        p = Path(root) / ".qa-cache" / "attribution-map.json"
        p.parent.mkdir(parents=True)
        p.write_bytes(b"stale")
        ledger_renew._restore_export(root, None)
        assert not p.exists()
        ledger_renew._restore_export(root, b"old")
        assert p.read_bytes() == b"old"
        p.write_bytes(b"drift")
        ledger_renew._restore_export(root, b"old")
        assert p.read_bytes() == b"old"

        def _boom(self):
            raise OSError(1, "unlink blocked")

        p.write_bytes(b"stale")
        monkeypatch.setattr(pathlib.Path, "unlink", _boom)
        ledger_renew._restore_export(root, None)
        assert p.read_bytes() == b"stale"

    def test_since_full_falls_back_to_meta_increment(self):
        """``_since_full``：calibration 缺失/为 None 时回退读
        meta.increment.increments_since_full；全缺为 0。"""
        heads = {"calibration": {"increments_since_full": None},
                 "meta": {"increment": {"increments_since_full": 5}}}
        assert ledger_gate._since_full(heads) == 5
        assert ledger_gate._since_full({
            "meta": {"increment": {"increments_since_full": 3}}}) == 3
        assert ledger_gate._since_full({}) == 0

    def test_evidence_ident_gherkin_feature(self):
        """``_evidence_ident``：``gherkin://`` 身份行表有证据且 feature
        键非空 → 并入 gh_features；无证据不入。"""
        gh_features: set = set()
        ledger_renew._evidence_ident(
            GH, (frozenset(), frozenset()), (frozenset({GH}), frozenset()),
            set(), gh_features)
        assert gh_features == {"demo"}
        gh2: set = set()
        ledger_renew._evidence_ident(
            GH, (frozenset(), frozenset()), (frozenset(), frozenset()),
            set(), gh2)
        assert gh2 == set()

    def test_flatten_env_leaves_leaf_shapes(self):
        """``_flatten_env_leaves``：非 dict 与空 dict 是叶子（前缀拼点
        路径；无前缀的空 dict 丢弃）。"""
        assert lk._flatten_env_leaves("v", prefix="a.b") == {"a.b": "v"}
        assert lk._flatten_env_leaves({}, prefix="empty") == {"empty": {}}
        assert lk._flatten_env_leaves({}) == {}

    def test_eval_and_renew_or_settle_named_fail(self, tmp_path,
                                                 monkeypatch):
        """``_eval_and_renew_or_settle``：评估后仍不 fresh 且计划
        would_refresh 为 None → ledger_round_fail 具名失败（异常携带
        mismatches/stale_records）。"""
        import types

        state = {"fresh": False,
                 "mismatches": [{"identity": IDA, "reason": "stale"}],
                 "stale_records": [{"identity": IDB}]}
        plan = types.SimpleNamespace(would_refresh=None)
        monkeypatch.setattr(ledger_gate, "evaluate_ledger",
                            lambda root: (state, plan))
        with pytest.raises(MapContractError,
                           match="ledger_records_stale") as ei:
            ledger_renew._eval_and_renew_or_settle(
                str(tmp_path), None, False, {}, 30, renew_deadline=None,
                renew_budget_s=0, renew_budget_source="test",
                shard_width=0, gherkin_shards=0, t_start_wall=0.0)
        assert ei.value.mismatches == [{"identity": IDA, "reason": "stale"}]
        assert ei.value.stale_records == [{"identity": IDB}]
