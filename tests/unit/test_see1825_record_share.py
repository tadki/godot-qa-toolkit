"""SEE-1825 实现批 D：单轮内账本记录装载共享判别单测。

钉住（停点 A 放行约束 3）：
- 写回基线可复用「同一状态」的装载：heads 一致 → 不再全量重读
  （current_records 零调用）；
- heads 不一致（外部已变更）→ 立即回退全量重读（上下文失效规则）；
- 未传共享装载 → 行为与历史一致；
- 复检（写回后状态验证）不受影响，仍走写回后的重读。
"""
import pytest

from godot_qa_toolkit.attrmap import ledger_store as ls
from godot_qa_toolkit.attrmap import ledger_writeback as lwb

MIN_HEADS = {"method_heads": {}, "script_heads": {}, "remove_methods": [],
             "remove_scripts": [], "file_identities": {}, "target_files": [],
             "instrumentable_lines": {}, "meta": {}, "remove_files": []}


def _rec(ident):
    return {"key": f"k_{abs(hash(ident))}", "identity": ident, "lane": "test",
            "arm": "gut", "script": ident.partition("::")[0], "in_universe": True}


def test_prepare_base_records_uses_passed_records(tmp_path, monkeypatch):
    root = str(tmp_path)
    (tmp_path / "a.gd").write_text("extends Node\n", encoding="utf-8")
    monkeypatch.setattr(ls, "current_records",
                        lambda r: (_ for _ in ()).throw(AssertionError("must not reread")))
    rec = _rec("res://a.gd::t1")
    base, ptr = {}, {"method_heads": {}, "script_heads": {}}
    lwb._prepare_base_records(root, set(), set(), base, ptr, [], [],
                              records=[rec])
    assert base["res://a.gd::t1"] is rec


def test_prepare_base_records_default_still_reads(tmp_path, monkeypatch):
    root = str(tmp_path)
    calls = []
    monkeypatch.setattr(ls, "current_records", lambda r: calls.append(1) or [])
    lwb._prepare_base_records(root, set(), set(), {}, {"method_heads": {}, "script_heads": {}}, [], [])
    assert calls == [1]


def _tiny_ledger(root):
    ls.merge_heads(str(root), dict(MIN_HEADS))


def test_ingest_reuses_loaded_records_when_heads_match(tmp_path, monkeypatch):
    root = tmp_path / "proj"
    root.mkdir()
    _tiny_ledger(root)
    heads = ls.read_heads(str(root))
    calls = []
    monkeypatch.setattr(ls, "current_records",
                        lambda r: calls.append(1) or [_rec("res://a.gd::t1")])
    out = lwb.ingest_probe_facts(
        str(root), {"gut": {"test_to_lines": {}}, "gherkin": None},
        loaded_records=(heads, [_rec("res://shared.gd::s1")]))
    assert calls == []
    assert ls.read_heads(str(root)) is not None


def test_ingest_rereads_when_heads_diverge(tmp_path, monkeypatch):
    root = tmp_path / "proj"
    root.mkdir()
    _tiny_ledger(root)
    stale_heads = dict(MIN_HEADS)
    stale_heads["meta"] = {"drift": True}
    calls = []
    monkeypatch.setattr(ls, "current_records",
                        lambda r: calls.append(1) or [])
    lwb.ingest_probe_facts(
        str(root), {"gut": {"test_to_lines": {}}, "gherkin": None},
        loaded_records=(stale_heads, []))
    assert calls == [1]


def test_ingest_without_shared_load_reads(tmp_path, monkeypatch):
    root = tmp_path / "proj"
    root.mkdir()
    _tiny_ledger(root)
    calls = []
    monkeypatch.setattr(ls, "current_records",
                        lambda r: calls.append(1) or [])
    lwb.ingest_probe_facts(str(root), {"gut": {"test_to_lines": {}},
                                       "gherkin": None})
    assert calls == [1]


def test_recheck_does_not_reuse_pre_writeback_load(tmp_path, monkeypatch):
    """§SPEC-076④（停点 A 风险约束 3 判别）：复检必须做写后全新读取。
    把 `lk.load_ledger_records` 换成计数器：写回基线复用装载（复检前
    零调用），随后 `ledger_cycle._records_state` 必须自己触发一次全新
    读取——若有人把写回前的装载接进复检，计数为 0，本测试判红。"""
    import godot_qa_toolkit.attrmap.ledger_cycle as lc
    import godot_qa_toolkit.attrmap.ledger_key as lk

    root = tmp_path / "proj"
    root.mkdir()
    _tiny_ledger(root)
    heads = ls.read_heads(str(root))
    calls = []
    real_load = lk.load_ledger_records
    monkeypatch.setattr(lk, "load_ledger_records",
                        lambda r, h: (calls.append(1), real_load(r, h))[1])
    lwb.ingest_probe_facts(str(root), {"gut": {"test_to_lines": {}},
                                       "gherkin": None},
                           loaded_records=(heads, []))
    assert calls == [], "写回基线不应触发全新读取（复用装载）"
    calls.clear()
    st = lc._records_state(str(root), None)
    assert calls == [1], "复检未做写后全新读取（复用写回前装载即判红）"
    assert isinstance(st, dict) and "fresh" in st
