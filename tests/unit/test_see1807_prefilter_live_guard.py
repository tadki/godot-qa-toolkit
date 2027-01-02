"""SEE-1840 B07b 窄修 F1（宁多跑不假过滤红线）：prefilter live 层失败
语义判别。

- ① 账本不新鲜（绑定不可用）且覆盖为空 → 不允许以 projection_live
  出场，apply 回退不过滤（pool == executed、uncovered == []）；
- ② inst 空 covered 非空的不一致组合 → 回退不过滤（旧口径
  `map lacks instrumentable surface` 语义）；
- ③ 账本绑定可用的正常 live 命中仍按 covered 过滤（guard 不许把成功
  路径一并误伤）。

注入只走公开缝（`ledger_entry.freshness_state` 公开薄委托，E4a 零私有
引用）；「失败时仍返回非 None 空 cov」桩的负控在已提交状态一次性副本
进行（窄修汇报附证据），不入仓。
"""


from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import tests.unit.attribution_fixtures as fx
from godot_qa_toolkit import coverlink
from godot_qa_toolkit.mutation import prefilter

TARGET = "utils/t.gd"
OTHER = "utils/o.gd"
SRC = "extends RefCounted\n\nfunc f(a):\n\tif a > 0:\n\t\treturn 1\n\treturn 0\n"
UNIT = "res://tests/unit/test_a.gd"
GLOB = "res://tests/unit/"


def _proj(tmp_path: Path) -> Path:
    proj = tmp_path / "proj"
    fx.install_recipe(proj)
    (proj / "utils").mkdir(parents=True)
    (proj / "utils" / "t.gd").write_text(SRC, encoding="utf-8")
    (proj / "utils" / "o.gd").write_text(SRC, encoding="utf-8")
    (proj / "tests" / "unit").mkdir(parents=True)
    (proj / "tests" / "unit" / "test_a.gd").write_text(
        "extends Node\n", encoding="utf-8")
    return proj


def _mutants():
    return [SimpleNamespace(line=4, stable_id="m1"),
            SimpleNamespace(line=5, stable_id="m2")]


def test_binding_unavailable_empty_cover_falls_back_unfiltered(
        tmp_path, monkeypatch):
    """① 账本绑定不可用（fresh=False）且覆盖为空：回退不过滤（宁多跑
    不假过滤）。freshness_state 经公开薄委托缝注入。"""
    from godot_qa_toolkit.attrmap import ledger_entry
    proj = _proj(tmp_path)
    # 行事实只种在 OTHER 上：TARGET 零覆盖但可插桩面非空、候选面非空
    # 且零过期——live 层会走到绑定判定处（covered=set()）。
    fx.line_facts_map(
        proj, {UNIT: {OTHER: [4]}},
        instrumentable={OTHER: [4, 5], TARGET: [4, 5]})
    monkeypatch.setattr(ledger_entry, "freshness_state",
                        lambda *a, **k: {"present": True, "fresh": False})
    mutants = _mutants()
    disclosures: dict = {}
    unc, pool = prefilter.apply_coverage_prefilter(
        mutants, str(Path(proj) / TARGET), str(proj), GLOB, [UNIT],
        None, None, True, disclosures,
        map_path=coverlink.MAP_PATH_UNRESOLVED)
    assert unc == []
    assert pool == mutants
    assert disclosures["coverage_prefilter"] == "store_miss"


def test_empty_instrumentable_with_covered_falls_back_unfiltered(tmp_path):
    """② inst 空 covered 非空的不一致组合：回退不过滤（旧口径语义），
    且披露为 store_miss（不得以 projection_live 出场）。"""
    proj = _proj(tmp_path)
    # TARGET 有行事实（covered 非空）但 heads.instrumentable_lines 不含
    # TARGET（inst 空）——live 层不得以 inst=set() 的 live 包出场。
    fx.line_facts_map(
        proj, {UNIT: {TARGET: [4]}}, instrumentable={OTHER: [4, 5]})
    mutants = _mutants()
    disclosures: dict = {}
    unc, pool = prefilter.apply_coverage_prefilter(
        mutants, str(Path(proj) / TARGET), str(proj), GLOB, [UNIT],
        None, None, True, disclosures,
        map_path=coverlink.MAP_PATH_UNRESOLVED)
    assert unc == []
    assert pool == mutants
    assert disclosures["coverage_prefilter"] == "store_miss", disclosures


def test_live_success_still_filters(tmp_path):
    """③ 账本绑定可用的正常 live 命中仍按 covered 过滤（guard 不许把
    成功路径一并误伤）。"""
    proj = _proj(tmp_path)
    fx.line_facts_map(
        proj, {UNIT: {TARGET: [4]}}, instrumentable={TARGET: [4, 5]})
    mutants = _mutants()
    unc, pool = prefilter.apply_coverage_prefilter(
        mutants, str(Path(proj) / TARGET), str(proj), GLOB, [UNIT],
        None, None, True, None, map_path=coverlink.MAP_PATH_UNRESOLVED)
    assert [u.stable_id for u in unc] == ["m2"]
    assert [p.stable_id for p in pool] == ["m1"]
