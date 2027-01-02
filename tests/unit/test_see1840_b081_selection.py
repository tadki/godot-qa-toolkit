"""SEE-1840 B08-1：选面/行组热路径单次装载判别（B07b 教训同款）。

- `resolve_selection` 与 `resolve_line_group_selection`（one-shot）在同一
  目标内全量新鲜度评估恰 1 次、底层记录装载恰 1 次（事实包经
  `target_selection_facts` 共享，零模块级缓存）；
- 行组数量增长时底层记录装载次数不随之增长；
- `planner.site_granularity` 数据装载零新鲜度评估、恰 1 次记录装载
  （行组/函数组增长不放大）。

计数全部经公开名 monkeypatch（E4a 零私有引用）。
"""


from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import tests.unit.attribution_fixtures as fx
from godot_qa_toolkit.attrmap import ledger_gate
from godot_qa_toolkit.attrmap import ledger_key as lk
from godot_qa_toolkit.attrmap import ledger_store as ls
from godot_qa_toolkit.map_facts import LEDGER_IDENTITY_REL
from godot_qa_toolkit.mutation import planner
from godot_qa_toolkit.mutation import truth_select

TARGET = "utils/calc.gd"
SRC = ("extends RefCounted\n\nfunc f(a):\n\tif a > 0:\n\t\treturn 1\n"
       "\treturn 0\n")
UNIT = "res://tests/unit/"
IDENTS = ["test_a.gd::t1", "test_b.gd::t2", "test_c.gd::t3"]


def _proj(tmp_path: Path) -> Path:
    proj = tmp_path / "proj"
    fx.install_recipe(proj)
    (proj / "utils").mkdir(parents=True)
    (proj / "utils" / "calc.gd").write_text(SRC, encoding="utf-8")
    (proj / "tests" / "unit").mkdir(parents=True)
    for bare in ("test_a", "test_b", "test_c"):
        (proj / "tests" / "unit" / f"{bare}.gd").write_text(
            "extends Node\n", encoding="utf-8")
    fx.line_facts_map(
        proj, {IDENTS[0]: {TARGET: [2]}, IDENTS[1]: {TARGET: [3]},
               IDENTS[2]: {TARGET: [4]}},
        instrumentable={TARGET: [2, 3, 4]})
    return proj


def _count(monkeypatch, mod, name) -> "dict":
    calls = {"n": 0}

    real = getattr(mod, name)

    def counting(*a, **k):
        calls["n"] += 1
        return real(*a, **k)

    monkeypatch.setattr(mod, name, counting)
    return calls


def test_resolve_selection_single_load(tmp_path, monkeypatch):
    """文件级解析：全量新鲜度评估（records_state，R+M+T 单一读门）恰 1
    次、底层记录装载恰 1 次。"""
    proj = _proj(tmp_path)
    sd = _count(monkeypatch, ledger_gate, "records_state")
    lr = _count(monkeypatch, lk, "load_ledger_records")
    sel = truth_select.resolve_selection(proj, str(proj / TARGET))
    assert sel["source"] == "runtime_mapping", sel.get("reason")
    assert sd["n"] == 1, sd
    assert lr["n"] == 1, lr


def test_line_group_oneshot_shares_single_load(tmp_path, monkeypatch):
    """行级 one-shot（未传 file_selection）：与文件级共享同一事实包——
    新鲜度评估与底层记录装载各恰 1 次（零二次装载）。"""
    proj = _proj(tmp_path)
    sd = _count(monkeypatch, ledger_gate, "records_state")
    lr = _count(monkeypatch, lk, "load_ledger_records")
    cr = _count(monkeypatch, ls, "current_records")
    sel = truth_select.resolve_line_group_selection(
        proj, str(proj / TARGET), [2], strict=False)
    assert sel["source"] == "line_mapping", sel.get("reason")
    assert sel["tests"] == ["res://tests/unit/test_a.gd"]
    assert sd["n"] == 1, sd
    assert lr["n"] == 1, lr
    assert cr["n"] <= 2, cr


def test_line_group_growth_constant_loads(tmp_path, monkeypatch):
    """行组数量增长：1 组与 3 组的底层记录装载次数相同（恒 1，不随组数
    增长）。"""
    proj = _proj(tmp_path)
    counts = []
    for lines in ([2], [2, 3], [2, 3, 4]):
        lr = _count(monkeypatch, lk, "load_ledger_records")
        truth_select.resolve_line_group_selection(
            proj, str(proj / TARGET), lines, strict=False)
        counts.append(lr["n"])
    assert counts == [1, 1, 1], f"装载次数随组数增长：{counts}"


def test_site_granularity_single_load_no_freshness(tmp_path, monkeypatch):
    """planner.site_granularity：数据装载恰 1 次、零全量新鲜度评估；
    行组数量增长不放大装载。"""
    proj = _proj(tmp_path)
    selection_meta = {
        "source": "runtime_mapping",
        "mapping": {"path": str(Path(proj) / LEDGER_IDENTITY_REL)},
        "tests": [], "tests_glob": UNIT}
    lr = _count(monkeypatch, lk, "load_ledger_records")
    sd = _count(monkeypatch, ledger_gate, "records_state")
    cr = _count(monkeypatch, ls, "current_records")
    mutants = [SimpleNamespace(line=ln, stable_id=f"m{ln}")
               for ln in (2, 3, 4)]
    faces, selections, mapped, inst = planner.site_granularity(
        str(proj), str(proj / TARGET), SRC, mutants, selection_meta, "line")
    assert faces and selections and mapped
    assert set(inst) == {2, 3, 4}
    # site 路径装载走 file_probe_coverage（ls.current_records），不经
    # 读门 load_ledger_records，也不做全量新鲜度评估。
    assert lr["n"] == 0, f"site_granularity 不经读门装载：{lr}"
    assert sd["n"] == 0, f"site_granularity 不做全量新鲜度评估：{sd}"
    assert cr["n"] == 1, f"site_granularity 数据装载恰一次：{cr}"
    # 行组数量增长（同 3 组再跑一轮）装载不放大
    faces2, selections2, mapped2, _inst2 = planner.site_granularity(
        str(proj), str(proj / TARGET), SRC, mutants, selection_meta, "line")
    assert faces2 == faces and selections2 == selections
    assert mapped2 == mapped
    assert cr["n"] == 2, f"两次调用恒 2 次（每次恰 1）：{cr}"
