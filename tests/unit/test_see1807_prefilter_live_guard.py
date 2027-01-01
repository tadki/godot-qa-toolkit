"""SEE-1840 B07b 窄修 F1（宁多跑不假过滤红线）：prefilter live 层失败
语义判别。

- ① 账本绑定不可用且覆盖为空 → 不允许以 projection_live 出场，apply
  回退不过滤（pool == executed、uncovered == []）；
- ② 负控：调用方对「失败时仍返回非 None 空 cov」的错误实现必须免疫
  （live_why is None 兜底）——把桩换成错误返回，证明测试能抓红；
- ③ inst 空 covered 非空的不一致组合 → 回退不过滤（旧口径
  `map lacks instrumentable surface` 语义）。
"""


from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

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
    """① mock 账本绑定不可用且覆盖为空：回退不过滤（宁多跑不假过滤）。"""
    proj = _proj(tmp_path)
    # 行事实只种在 OTHER 目标上：TARGET 零覆盖但候选面非空（face_dirs
    # 回落）且零过期，live 层会走到 binding 判定处（covered=set()）。
    fx.line_facts_map(
        proj, {UNIT: {OTHER: [4]}}, instrumentable={OTHER: [4, 5]})
    monkeypatch.setattr(prefilter, "_ledger_binding",
                        lambda *a, **k: None)
    mutants = _mutants()
    disclosures: dict = {}
    unc, pool = prefilter.apply_coverage_prefilter(
        mutants, str(Path(proj) / TARGET), str(proj), GLOB, [UNIT],
        None, None, True, disclosures,
        map_path=coverlink.MAP_PATH_UNRESOLVED)
    assert unc == []
    assert pool == mutants
    assert disclosures["coverage_prefilter"] == "store_miss"


def test_broken_live_stub_returning_none_cov_with_reason_is_blocked(
        tmp_path, monkeypatch):
    """② 负控：注入「失败时仍返回非 None 空 cov」的错误实现——调用方
    live_why is None 兜底必须判 miss 回退（旧实现此测试抓红）。"""
    proj = _proj(tmp_path)
    fx.line_facts_map(
        proj, {UNIT: {OTHER: [4]}}, instrumentable={OTHER: [4, 5]})
    monkeypatch.setattr(
        prefilter, "_prefilter_live_projection",
        lambda *a, **k: (set(), {4, 5},
                         "ledger binding unavailable for live projection"))
    mutants = _mutants()
    unc, pool = prefilter.apply_coverage_prefilter(
        mutants, str(Path(proj) / TARGET), str(proj), GLOB, [UNIT],
        None, None, True, None, map_path=coverlink.MAP_PATH_UNRESOLVED)
    assert unc == []
    assert pool == mutants


def test_empty_instrumentable_with_covered_falls_back_unfiltered(tmp_path):
    """③ inst 空 covered 非空的不一致组合：回退不过滤（旧口径语义）。"""
    proj = _proj(tmp_path)
    # TARGET 有行事实（covered 非空）但 heads.instrumentable_lines 不含
    # TARGET（inst 空）——live 层不得以 inst=set() 的 live 包出场。
    fx.line_facts_map(
        proj, {UNIT: {TARGET: [4]}}, instrumentable={OTHER: [4, 5]})
    mutants = _mutants()
    unc, pool = prefilter.apply_coverage_prefilter(
        mutants, str(Path(proj) / TARGET), str(proj), GLOB, [UNIT],
        None, None, True, None, map_path=coverlink.MAP_PATH_UNRESOLVED)
    assert unc == []
    assert pool == mutants


def test_live_success_still_filters(tmp_path):
    """护栏：账本绑定可用的正常 live 命中仍按 covered 过滤（guard 不许
    把成功路径一并误伤）。"""
    proj = _proj(tmp_path)
    fx.line_facts_map(
        proj, {UNIT: {TARGET: [4]}}, instrumentable={TARGET: [4, 5]})
    mutants = _mutants()
    unc, pool = prefilter.apply_coverage_prefilter(
        mutants, str(Path(proj) / TARGET), str(proj), GLOB, [UNIT],
        None, None, True, None, map_path=coverlink.MAP_PATH_UNRESOLVED)
    assert [u.stable_id for u in unc] == ["m2"]
    assert [p.stable_id for p in pool] == ["m1"]
