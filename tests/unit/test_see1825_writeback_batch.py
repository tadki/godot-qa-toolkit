"""SEE-1825 B06e-2 实现批 A：写回批量发布（deferred_publish）判别单测。

钉住的安全不变量（停点 A 放行约束 1）：
- 批内先建（tmp 落盘、未发布）→ 批退出一次同步屏障后原子发布；
- heads 被替换之前，本轮对象必须已经落盘（flush 先于 merge_heads）；
- 未跑成即失败：批内异常 → 全部 tmp 清理、零发布、账本零变化；
- 批外 write_object 行为不变（逐对象 tmp+fsync+link 原子发布）；
- 同 key 首写为准：批内命中已存在对象不覆盖。
"""
import json

import pytest

from godot_qa_toolkit.attrmap import ledger_store as ls


def _rec(key, verdict="pass"):
    return {"key": key, "identity": f"res://t_{key}.gd::test_a", "lane": "test",
            "arm": "gut", "schema": ls.LEDGER_RECORD_SCHEMA,
            "verdict": verdict}


def test_write_object_outside_batch_unchanged(tmp_path):
    root = str(tmp_path)
    p = ls.write_object(root, _rec("k1"))
    assert p.is_file()
    assert ls.read_object(root, "k1")["verdict"] == "pass"


def test_deferred_batch_invisible_then_published(tmp_path):
    root = str(tmp_path)
    with ls.deferred_publish(root) as batch:
        ls.write_object(root, _rec("a"))
        ls.write_object(root, _rec("b"))
        assert batch.pending_count == 2
        assert ls.read_object(root, "a") is None
        assert ls.read_object(root, "b") is None
    assert ls.read_object(root, "a")["verdict"] == "pass"
    assert ls.read_object(root, "b")["verdict"] == "pass"


def test_deferred_batch_exception_publishes_nothing(tmp_path):
    root = str(tmp_path)
    with pytest.raises(RuntimeError):
        with ls.deferred_publish(root):
            ls.write_object(root, _rec("x"))
            raise RuntimeError("mid-batch failure")
    assert ls.read_object(root, "x") is None
    objs = ls.objects_dir(root)
    assert not [p for p in objs.iterdir() if p.name.endswith(".tmp")]


def test_deferred_batch_first_write_wins_on_existing(tmp_path):
    root = str(tmp_path)
    ls.write_object(root, _rec("keep", verdict="old"))
    with ls.deferred_publish(root):
        ls.write_object(root, _rec("keep", verdict="new"))
        ls.write_object(root, _rec("n2"))
    assert ls.read_object(root, "keep")["verdict"] == "old"
    assert ls.read_object(root, "n2")["verdict"] == "pass"


def test_nested_or_mismatched_root_writes_publish_inline(tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    with ls.deferred_publish(str(tmp_path)):
        ls.write_object(str(other), _rec("o1"))
        assert ls.read_object(str(other), "o1") is not None
    assert ls.read_object(str(other), "o1") is not None


def test_no_tmp_residue_after_success(tmp_path):
    root = str(tmp_path)
    with ls.deferred_publish(root):
        for i in range(5):
            ls.write_object(root, _rec(f"r{i}"))
    objs = ls.objects_dir(root)
    assert sorted(p.name for p in objs.iterdir() if p.name.endswith(".tmp")) == []
    assert len([p for p in objs.iterdir() if p.name.endswith(".json")]) == 5


def test_stale_tmp_swept_on_enter_fresh_tmp_kept(tmp_path, monkeypatch):
    import os
    import time

    root = str(tmp_path)
    objs = ls.objects_dir(root)
    objs.mkdir(parents=True, exist_ok=True)
    stale = objs / ".ledger-obj.deadbeef.tmp"
    stale.write_text("{}", encoding="utf-8")
    fresh = objs / ".ledger-obj.cafe0000.tmp"
    fresh.write_text("{}", encoding="utf-8")
    old = time.time() - ls._TMP_SWEEP_MAX_AGE_S - 60
    os.utime(stale, (old, old))
    with ls.deferred_publish(root):
        assert stale.exists() is False
        assert fresh.exists() is True
    assert fresh.exists() is True


def test_syncfs_failure_discards_batch_and_raises(tmp_path, monkeypatch):
    from godot_qa_toolkit.map_error_types import MapContractError

    root = str(tmp_path)
    monkeypatch.setattr(ls, "_sync_fs",
                        lambda p: (_ for _ in ()).throw(
                            MapContractError("syncfs failed probe")))
    with pytest.raises(MapContractError):
        with ls.deferred_publish(root):
            ls.write_object(root, _rec("never_published"))
    assert ls.read_object(root, "never_published") is None
    objs = ls.objects_dir(root)
    assert [p for p in objs.iterdir() if p.name.endswith(".tmp")] == []
