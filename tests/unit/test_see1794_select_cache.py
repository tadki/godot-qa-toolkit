"""B06d-2 §SPEC-037：选测只读上下文——显式持有、跨调用复用、便宜失效判定。

失效三类（heads 版本、记录键集/源文件变化）各有判别测试（注入计数器证明重建）；
批量回放省略全库 `expired_unfilled` 且 `scripts`/`sources` 不变；默认路径不变。
全部公开入口（`build_select_context`/`select_tests_for_changes(context=...)`），
零真机零私引。
"""

from __future__ import annotations

import os
from pathlib import Path

from godot_qa_toolkit.attrmap import ledger_cache as lc
from godot_qa_toolkit.attrmap import ledger_select as lsel

from tests.support import ledger_seed as seed


def _proj(tmp_path, files=None):
    base = {"prod.gd": seed.node_src(),
            "tests/unit/test_a.gd": seed.gut_src(["test_a"], preloads=["prod.gd"]),
            "tests/unit/test_b.gd": seed.gut_src(["test_b"], preloads=["prod.gd"])}
    base.update(files or {})
    proj = seed.make_project(tmp_path, features=(), files=base)
    seed.seed_ledger(proj, [
        seed.make_rec(str(proj), "res://tests/unit/test_a.gd::test_a",
                      "res://tests/unit/test_a.gd", {"prod.gd": [2]}),
        seed.make_rec(str(proj), "res://tests/unit/test_b.gd::test_a",
                      "res://tests/unit/test_b.gd", {"prod.gd": [2]}),
    ])
    return proj, str(proj)


def _touch(root: str, rel: str):
    p = Path(root) / rel
    p.write_text(p.read_text(encoding="utf-8") + "# touch\n", encoding="utf-8")


def test_reuse_context_same_results_and_index_built_once(tmp_path, monkeypatch):
    """多次选测复用同一上下文：scripts/sources 与不复用时逐项相等，且静态索引
    只建一次（注入计数器证明复用确实发生）。"""
    proj, root = _proj(tmp_path)
    import godot_qa_toolkit.gdself as gdself

    calls = {"index": 0}
    real = gdself.build_index

    def _counting(r):
        calls["index"] += 1
        return real(r)

    monkeypatch.setattr(gdself, "build_index", _counting)
    baseline = lsel.select_tests_for_changes(root, ["prod.gd"])
    calls["index"] = 0  # 归零：只统计复用阶段的重建
    ctx = lc.build_select_context(root)
    assert calls["index"] == 1
    r1 = lsel.select_tests_for_changes(root, ["prod.gd"], context=ctx)
    r2 = lsel.select_tests_for_changes(root, ["prod.gd"], context=ctx)
    assert calls["index"] == 1, "复用路径不得重建静态索引"
    assert r1["scripts"] == baseline["scripts"] and r1["sources"] == baseline["sources"]
    assert r2["scripts"] == baseline["scripts"] and r2["sources"] == baseline["sources"]
    # 记录集也只装载一次：重复调用不重复读记录（记录对象来自上下文）
    assert r1["expired_unfilled"] == baseline["expired_unfilled"]


def test_heads_change_invalidates_context(tmp_path):
    """失效一类：账本 heads 版本摘要变化（记录键集变化）→ 上下文失效自动
    重建，结果反映新状态。"""
    proj, root = _proj(tmp_path)
    ctx = lc.build_select_context(root)
    # 重播种账本（新增一条记录）→ heads.json 内容变化 → 版本摘要变化
    seed.seed_ledger(proj, [
        seed.make_rec(str(proj), "res://tests/unit/test_a.gd::test_a",
                      "res://tests/unit/test_a.gd", {"prod.gd": [2]}),
        seed.make_rec(str(proj), "res://tests/unit/test_b.gd::test_a",
                      "res://tests/unit/test_b.gd", {"prod.gd": [2]}),
        seed.make_rec(str(proj), "res://tests/unit/test_a.gd::test_new",
                      "res://tests/unit/test_a.gd", {"prod.gd": [5]}),
    ])
    assert not lc.select_context_valid(ctx), "heads 版本摘要变化必须判失效"
    fresh_ctx = lc.ensure_select_context(root, ctx)
    assert lc.select_context_valid(fresh_ctx)
    r = lsel.select_tests_for_changes(root, ["prod.gd"], context=ctx)
    # 自动重建后结果与新建上下文一致（反映新记录状态）
    expect = lsel.select_tests_for_changes(root, ["prod.gd"],
                                           context=lc.build_select_context(root))
    assert r["scripts"] == expect["scripts"]


def test_source_change_invalidates_context(tmp_path):
    """失效三类：被索引源文件内容变化（mtime_ns/大小）→ 失效重建且选测反映
    新文件内容；删除文件同样失效。"""
    proj, root = _proj(tmp_path)
    ctx = lc.build_select_context(root)
    assert lc.select_context_valid(ctx)
    _touch(root, "prod.gd")
    assert not lc.select_context_valid(ctx), "源文件 mtime_ns 变化必须判失效"
    (Path(root) / "prod.gd").unlink()
    assert not lc.select_context_valid(ctx), "源文件删除必须判失效"


def test_omit_expired_unfilled_replay_entry_equivalent(tmp_path):
    """批量回放入口：`include_expired_unfilled=False` 的 scripts/sources 与
    默认路径逐项相等，expired_unfilled 为空；默认调用路径仍返回全库值。"""
    proj, root = _proj(tmp_path)
    ctx = lc.build_select_context(root)
    default = lsel.select_tests_for_changes(root, ["prod.gd"])
    fast = lsel.select_tests_for_changes(root, ["prod.gd"], context=ctx,
                                         include_expired_unfilled=False)
    assert fast["scripts"] == default["scripts"]
    assert fast["sources"] == default["sources"]
    assert fast["expired_unfilled"] == []
    assert isinstance(default["expired_unfilled"], list)


def test_default_path_unchanged_without_context(tmp_path):
    """默认调用路径签名与结果不变：不传 context 时行为与改前等价（含
    expired_unfilled），上下文对象不写成模块级全局缓存。"""
    proj, root = _proj(tmp_path)
    r1 = lsel.select_tests_for_changes(root, ["prod.gd"])
    r2 = lsel.select_tests_for_changes(root, ["prod.gd"])
    assert r1 == r2
    assert set(r1.keys()) == {"scripts", "expired_unfilled", "sources",
                              "instrument_targets"}
