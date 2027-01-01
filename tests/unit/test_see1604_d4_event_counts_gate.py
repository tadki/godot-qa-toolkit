"""SEE-1604 D4：`event_counts_stale` 在 mutation / coverage 消费侧只作
如实披露（Owner 决策 2：增量产物不可用的拒绝门作废，"事件计数未重测"
不得阻断消费）。

原拒绝门（显式消费侧具名拒绝 event_counts_stale）随定案 21 退役；
本文件改为钉住新契约：带 event_counts_stale=true 的增量产物照常被
mutation 选面与 coverage 选面消费（新鲜图零续新），不因披露位被拒。
"""


from __future__ import annotations
from godot_qa_toolkit.attrmap import map_source as ams

import json
from pathlib import Path

from godot_qa_toolkit.mutation import truth_select
from godot_qa_toolkit.coverage import mapping as covmap
from tests.unit.attribution_fixtures import write_map

TARGET = "func add(a, b):\n\treturn a + b\n"


def _project(tmp_path: Path) -> Path:
    proj = tmp_path / "proj"
    (proj / "tests" / "unit").mkdir(parents=True)
    (proj / "tests" / "unit" / "test_hit.gd").write_text(
        "extends GutTest\nfunc test_ok() -> void:\n\tpass\n")
    (proj / "calc.gd").write_text(TARGET)
    return proj


def _stale_event_map(proj: Path) -> str:
    """新鲜账本但 increment.event_counts_stale=true（B08-1 等价适配：
    披露位注入 heads.meta.increment，账本标识路径返回）。"""
    from godot_qa_toolkit.attrmap import ledger_store as ls

    map_path = write_map(proj, {"calc.gd": ["test_hit.gd::test_ok"]},
                         legacy_compat=False)
    ls.merge_heads(str(proj), {"meta": {"increment": {
        "mode": "incremental", "event_counts_stale": True}}})
    return map_path


def test_event_stale_disclosure_map_consumed_at_mutation(tmp_path,
                                                         monkeypatch):
    """决策 2：event_counts_stale 只作披露——mutation 选面照常消费
    （runtime_mapping），不因披露位具名拒绝、零续新。"""
    monkeypatch.setenv(ams.ENV_MODE, "auto")
    proj = _project(tmp_path)
    _stale_event_map(proj)
    from godot_qa_toolkit.attrmap import map_contract as mc
    calls: list[str] = []
    monkeypatch.setattr(mc, "refresh",
                        lambda *a, **k: calls.append("renew") or {})
    sel = truth_select.resolve_selection(proj, str(proj / "calc.gd"))
    assert sel["source"] == "runtime_mapping"
    assert calls == []          # 新鲜图零续新（refresh 阶梯零调用）


def test_event_stale_disclosure_map_consumed_at_coverage(tmp_path,
                                                         monkeypatch):
    """决策 2：coverage 消费同样照常消费带披露位的产物（B07a 账本口径：
    账本种入并注入 meta.increment.event_counts_stale 披露位 → 投影照常
    出分、零续新）。"""
    from godot_qa_toolkit.attrmap import ledger_store as ls
    from godot_qa_toolkit.attrmap import map_contract as mc

    monkeypatch.setenv(ams.ENV_MODE, "off")
    proj = _project(tmp_path)
    write_map(proj, {"calc.gd": ["test_hit.gd::test_ok"]})
    ls.put_records(str(proj), [], meta_updates={
        "increment": {"mode": "incremental", "event_counts_stale": True}})
    calls: list[str] = []
    monkeypatch.setattr(mc, "refresh",
                        lambda *a, **k: calls.append("renew") or {})
    out = covmap.project_file_coverage(str(proj), str(proj / "calc.gd"),
                                       prepare_fn=lambda *a, **k: None)
    assert out.get("source") == "line_mapping_projection", out
    assert calls == []
