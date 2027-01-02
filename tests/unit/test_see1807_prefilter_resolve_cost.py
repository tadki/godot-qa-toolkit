"""SEE-1840 B07b 窄修 F4：prefilter 热路径单次评估判别。

一次 `resolve_coverage_for_prefilter` 内 fingerprint 与 freshness_state
（全量新鲜度评估，内含 `ledger_status_dict`）各至多计算一次（显式参数
向下透传）；store 命中时零逐记录行覆盖聚合（`record_mismatches` 零
调用）；账本指纹改廉价指针摘要（不内嵌 R+M+T 读门状态）后绑定漂移仍
正确判 miss（key 漂移 → 指纹漂移 → store 显式失效 → live 新行集）。
计数全部经公开名 monkeypatch（E4a 零私有引用）。
"""


from __future__ import annotations

from pathlib import Path

import tests.unit.attribution_fixtures as fx
from godot_qa_toolkit.attrmap import ledger_entry
from godot_qa_toolkit.attrmap import ledger_gate
from godot_qa_toolkit.attrmap import ledger_query
from godot_qa_toolkit.mutation import prefilter

TARGET = "utils/t.gd"
SRC = "extends RefCounted\n\nfunc f(a):\n\tif a > 0:\n\t\treturn 1\n\treturn 0\n"
UNIT = "res://tests/unit/test_a.gd"
GLOB = "res://tests/unit/"


def _proj(tmp_path: Path) -> Path:
    proj = tmp_path / "proj"
    fx.install_recipe(proj)
    (proj / "utils").mkdir(parents=True)
    (proj / "utils" / "t.gd").write_text(SRC, encoding="utf-8")
    (proj / "tests" / "unit").mkdir(parents=True)
    (proj / "tests" / "unit" / "test_a.gd").write_text(
        "extends Node\n", encoding="utf-8")
    return proj


def _count(monkeypatch, mod, name) -> "dict":
    calls = {"n": 0}

    real = getattr(mod, name)

    def counting(*a, **k):
        calls["n"] += 1
        return real(*a, **k)

    monkeypatch.setattr(mod, name, counting)
    return calls


def _resolve(proj):
    return prefilter.resolve_coverage_for_prefilter(
        str(proj), str(Path(proj) / TARGET), GLOB,
        scripts=[UNIT], binary_kind=None, identity=None)


def test_store_miss_counts_at_most_one_each(tmp_path, monkeypatch):
    """store 未命中路径：fingerprint / freshness_state / ledger_status_dict
    各至多 1 次（旧实现 fingerprint 内嵌读门 + live 层重复评估）。"""
    proj = _proj(tmp_path)
    fx.line_facts_map(proj, {UNIT: {TARGET: [4]}},
                      instrumentable={TARGET: [4, 5]})
    fp = _count(monkeypatch, ledger_query, "ledger_fingerprint")
    fr = _count(monkeypatch, ledger_entry, "freshness_state")
    sd = _count(monkeypatch, ledger_gate, "ledger_status_dict")
    cov, inst, why, source = _resolve(proj)
    assert source == "projection_live", why
    assert cov == {4} and inst == {4, 5}
    assert fp["n"] <= 1, fp
    assert fr["n"] <= 1, fr
    assert sd["n"] <= 1, sd


def test_store_hit_counts_at_most_one_and_zero_record_aggregation(
        tmp_path, monkeypatch):
    """store 命中路径：三个计数各至多 1 次，且零逐记录行覆盖聚合
    （行聚合唯一入口 select_face_covered_lines 零调用——R+M+T 的
    record_mismatches 属 freshness_state 内部 R 评估，不在此计数）。"""
    proj = _proj(tmp_path)
    fx.line_facts_map(proj, {UNIT: {TARGET: [4]}},
                      instrumentable={TARGET: [4, 5]})
    assert _resolve(proj)[3] == "projection_live"
    fp = _count(monkeypatch, ledger_query, "ledger_fingerprint")
    fr = _count(monkeypatch, ledger_entry, "freshness_state")
    sd = _count(monkeypatch, ledger_gate, "ledger_status_dict")
    sel = _count(monkeypatch, ledger_query, "select_face_covered_lines")
    cov, inst, why, source = _resolve(proj)
    assert source == "projection_store", why
    assert cov == {4} and inst == {4, 5}
    assert fp["n"] <= 1, fp
    assert fr["n"] <= 1, fr
    assert sd["n"] <= 1, sd
    assert sel["n"] == 0, "store 命中不得做逐记录行覆盖聚合"


def test_binding_key_drift_still_misses_store(tmp_path):
    """廉价指纹下绑定漂移仍正确判 miss：账本新增身份（指针表 key 漂移）
    → 指纹漂移 → store 显式失效 → live 给出新行集（同身份改写按 D18
    create-if-absent 不生效，漂移须走真实新记录）。"""
    proj = _proj(tmp_path)
    fx.line_facts_map(proj, {UNIT: {TARGET: [4]}},
                      instrumentable={TARGET: [4, 5]})
    assert _resolve(proj)[3] == "projection_live"
    fx.line_facts_map(proj, {UNIT: {TARGET: [4]},
                             "res://tests/unit/test_a.gd::t2": {TARGET: [3]}},
                      instrumentable={TARGET: [3, 4, 5]})
    cov, inst, why, source = _resolve(proj)
    assert source == "projection_live", why
    assert cov == {3, 4} and inst == {3, 4, 5}
