"""B06d-2 §SPEC-038：文件摘要缓存跨调用复用与失效（mtime_ns + 大小）。

「同大小改内容必失效」的负控把 `mtime_ns` 设在同一秒内只差纳秒——只按大小或
按整秒时间戳判有效的实现必红。经复用缓存的记录失配与新鲜度判定同不复用时一致。
L2/K5：读内容到登记之间被改写时不得把旧摘要钉在新状态上（读收进缓存）。
全部公开入口（`ledger_cache.ShaCache` + `collect_input_digests`/`record_mismatches`
/`freshness_state` 既有 `sha_cache=` 参数），零真机零私引。
"""

from __future__ import annotations

import os
from pathlib import Path

from godot_qa_toolkit.attrmap import ledger_cache as lc
from godot_qa_toolkit.attrmap import ledger_key as lk

from tests.support import ledger_seed as seed


def _proj(tmp_path):
    proj = seed.make_project(tmp_path, features=(), files={
        "prod.gd": seed.node_src(),
        "tests/unit/test_a.gd": seed.gut_src(["test_a"], preloads=["prod.gd"])})
    root = str(proj)
    seed.seed_ledger(proj, [
        seed.make_rec(root, "res://tests/unit/test_a.gd::test_a",
                      "res://tests/unit/test_a.gd", {"prod.gd": [2]})])
    return proj, root


def test_write_during_read_window_not_pinned(tmp_path, monkeypatch):
    """L2/K5 判别：读内容到登记摘要之间文件被改写——读收进缓存（读前/读后
    各取一次状态，不一致不登记）后，旧摘要不得钉在新状态上被后续复用。"""
    from godot_qa_toolkit import digest as digest_mod

    proj, root = _proj(tmp_path)
    real_sha = digest_mod.sha256_file

    def _sha_then_rewrite(path):
        val = real_sha(path)
        path.write_text(path.read_text(encoding="utf-8") + "# late write\n",
                        encoding="utf-8")
        return val

    monkeypatch.setattr(digest_mod, "sha256_file", _sha_then_rewrite)
    cache = lc.ShaCache(root)
    v1 = lk.collect_input_digests(root, ["prod.gd"], sha_cache=cache)
    assert v1["prod.gd"] != lk.MISSING
    v2 = lk.collect_input_digests(root, ["prod.gd"], sha_cache=cache)
    assert v2["prod.gd"] != v1["prod.gd"], \
        "读窗口内被改写不得把旧摘要钉在新状态上复用（登记必须被拒绝并重算）"
    v3 = lk.collect_input_digests(root, ["prod.gd"], sha_cache=cache)
    assert v3["prod.gd"] != v2["prod.gd"], "未登记的摘要每次读取都必须重算"


def test_reuse_unchanged_file_no_rehash(tmp_path, monkeypatch):
    proj, root = _proj(tmp_path)
    cache = lc.ShaCache(root)
    r1 = lk.collect_input_digests(root, ["prod.gd"], sha_cache=cache)
    calls = {"n": 0}
    real = __import__("godot_qa_toolkit.digest", fromlist=["sha256_file"]).sha256_file

    def _counting(p):
        calls["n"] += 1
        return real(p)

    monkeypatch.setattr("godot_qa_toolkit.digest.sha256_file", _counting)
    r2 = lk.collect_input_digests(root, ["prod.gd"], sha_cache=cache)
    assert calls["n"] == 0, "文件未变时必须复用摘要（不重算 sha256）"
    assert r2 == r1


def test_size_change_invalidates(tmp_path):
    proj, root = _proj(tmp_path)
    cache = lc.ShaCache(root)
    old = lk.collect_input_digests(root, ["prod.gd"], sha_cache=cache)
    (Path(root) / "prod.gd").write_text(seed.node_src() + "# more\n",
                                        encoding="utf-8")
    new = lk.collect_input_digests(root, ["prod.gd"], sha_cache=cache)
    assert new["prod.gd"] != old["prod.gd"], "大小变化必须失效并重算"


def test_same_size_content_change_invalidates_within_same_second(tmp_path):
    """判别负控（K2）：先让缓存登记某内容摘要，再换成**同大小**的另一份内容、
    mtime_ns 与原值同一秒内只差 1 纳秒——取摘要必须未命中且等于新内容的真实
    摘要。只按大小或按整秒时间戳判有效的实现必红（RED 证据见汇报）。"""
    proj, root = _proj(tmp_path)
    p = Path(root) / "prod.gd"
    p.write_text("a" * 40, encoding="utf-8")
    cache = lc.ShaCache(root)
    old = lk.collect_input_digests(root, ["prod.gd"], sha_cache=cache)
    assert old["prod.gd"] != lk.MISSING
    st1 = p.stat()
    p.write_text("b" * 40, encoding="utf-8")
    os.utime(p, ns=(st1.st_atime_ns, st1.st_mtime_ns + 1))
    new = lk.collect_input_digests(root, ["prod.gd"], sha_cache=cache)
    real = lc.file_digest(root, "prod.gd")
    assert new["prod.gd"] == real, "必须取到新内容的真实摘要（未命中缓存）"
    assert new["prod.gd"] != old["prod.gd"], \
        "同大小、mtime_ns 仅纳秒差的内容变化必须失效（只看大小/整秒粒度必红）"


def test_missing_file_roundtrip_and_invalidation(tmp_path):
    proj, root = _proj(tmp_path)
    cache = lc.ShaCache(root)
    r1 = lk.collect_input_digests(root, ["nope.gd"], sha_cache=cache)
    assert r1["nope.gd"] == lk.MISSING
    # 仍然缺失 → 复用 missing 哨兵
    r2 = lk.collect_input_digests(root, ["nope.gd"], sha_cache=cache)
    assert r2["nope.gd"] == lk.MISSING
    # 文件出现 → 失效并返回真实摘要
    (Path(root) / "nope.gd").write_text("extends Node\n", encoding="utf-8")
    r3 = lk.collect_input_digests(root, ["nope.gd"], sha_cache=cache)
    assert r3["nope.gd"] != lk.MISSING


def test_reused_cache_mismatch_and_freshness_consistent(tmp_path):
    """经复用缓存的记录失配与新鲜度判定同不复用时一致（文件变化后判 stale）。"""
    proj, root = _proj(tmp_path)
    from godot_qa_toolkit.attrmap import ledger_store as ls

    record = next(r for r in ls.current_records(root)
                  if r.get("identity") == "res://tests/unit/test_a.gd::test_a")
    cache = lc.ShaCache(root)
    assert lk.record_mismatches(root, record, sha_cache=cache) == []
    (Path(root) / "prod.gd").write_text(seed.node_src() + "# changed\n",
                                        encoding="utf-8")
    mm_reused = lk.record_mismatches(root, record, sha_cache=cache)
    mm_fresh = lk.record_mismatches(root, record, sha_cache={})
    assert mm_reused == mm_fresh != [], "复用缓存与不复用必须判得一致（文件已变）"
    from godot_qa_toolkit.attrmap import ledger_entry as le

    st = le.freshness_state(root, sha_cache=cache)
    assert st.get("fresh") is not True


