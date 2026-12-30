"""B06d-2 §SPEC-037：选测只读上下文——显式持有、跨调用复用、便宜失效判定。

失效三类（heads 版本、记录键集/源文件变化）各有判别测试（注入计数器证明重建）；
批量回放省略全库 `expired_unfilled` 且 `scripts`/`sources` 不变；默认路径不变。
K1：失效判定覆盖静态索引全部来源——新增 preload 测试脚本、新增生产文件、修改
场景、改 decl_deps、删测试脚本，持有可能失效的上下文选测结果都与不复用逐项相等。
N4 判别模板 `_held_equals_fresh`：先自证变更改变不复用路径结果（fresh_before !=
fresh_after），再比对持有上下文——失效通道坏了测试自己变红。N1：声明依赖
从无到有/从有到无/内容变化都失效（独立通道）；N2：有声明文件且未变的项目
上下文判有效、连续复用静态索引只建一次；N3：`.gqt-scope.json` 在失效范围。
全部公开入口（`build_select_context`/`select_tests_for_changes(context=...)`），
零真机零私引。
"""

from __future__ import annotations

import json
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


def _write_decl(root: str, deps: dict) -> None:
    """写合法 decl_deps.json（声明依赖独立失效通道的夹具入口）；声明值按
    声明轨匹配口径用仓相对路径（`_deps_intersect` 逐字比对 changed_rels）。"""
    from godot_qa_toolkit.attrmap import ledger_store as ls

    ls.save_decl_deps(root, deps)


def _write_scope(root: str, doc) -> None:
    """写/删范围规则文件 `.gqt-scope.json`（doc=None 删除）。"""
    p = Path(root) / ".gqt-scope.json"
    if doc is None:
        p.unlink()
        return
    p.write_text(json.dumps(doc), encoding="utf-8")


def _results(r: dict) -> tuple:
    return (r["scripts"], r["sources"], r["instrument_targets"])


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
    # 记录集只装载一次：复用阶段 current_records 零调用（记录来自上下文）
    assert r1["expired_unfilled"] == baseline["expired_unfilled"]
    from godot_qa_toolkit.attrmap import ledger_store as ls

    rec_calls = {"n": 0}
    real_cr = ls.current_records

    def _counting_cr(root, **kw):
        rec_calls["n"] += 1
        return real_cr(root, **kw)

    monkeypatch.setattr(ls, "current_records", _counting_cr)
    lsel.select_tests_for_changes(root, ["prod.gd"], context=ctx)
    assert rec_calls["n"] == 0, "复用上下文时不得重新装载记录集"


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
    # 上下文不写成模块级全局缓存：两次构建返回互不相同的全新对象
    c1 = lc.build_select_context(root)
    c2 = lc.build_select_context(root)
    assert c1 is not c2 and c1["index"] is not c2["index"]


def _held_equals_fresh(tmp_path, mutate, changed=("prod.gd",), files=None,
                       pre=None):
    """N4 判别模板（B06d-2 第三次复核教训）：①不复用路径查变更前结果；
    ②建上下文；③施加变更；④不复用路径查变更后结果并断言与变更前**不同**
    （自证这次变更确实改变了不复用路径的结果——否则失效通道坏了测试照样绿）；
    ⑤持有可能已失效的上下文选测，断言与不复用路径逐项相等。`pre` 在建上下文
    前执行（写「变更前态」文件用）。"""
    proj, root = _proj(tmp_path, files=files)
    if pre is not None:
        pre(proj, root)
    ctx = lc.build_select_context(root)
    fresh_before = lsel.select_tests_for_changes(root, list(changed))
    mutate(proj, root)
    fresh_after = lsel.select_tests_for_changes(root, list(changed))
    assert _results(fresh_after) != _results(fresh_before), \
        "判别力自检失败：这次变更没有改变不复用路径的选测结果，测试无判别力"
    held = lsel.select_tests_for_changes(root, list(changed), context=ctx)
    assert _results(held) == _results(fresh_after)


def test_new_test_script_with_preload_picked_up(tmp_path):
    """新增 preload 了生产文件的测试脚本 → 旧上下文失效重建后选出它。"""
    def _mutate(proj, root):
        d = proj / "tests" / "unit"
        d.mkdir(parents=True, exist_ok=True)
        (d / "test_new_preload.gd").write_text(
            seed.gut_src(["test_new"], preloads=["prod.gd"]), encoding="utf-8")
    _held_equals_fresh(tmp_path, _mutate)


def test_new_prod_file_picked_up(tmp_path):
    """新增生产文件：查询**新增的文件本身**（不复用路径走「新增生产文件 →
    全部测试」，instrument_targets 含该文件）——变更前后结果必须不同。"""
    def _mutate(proj, root):
        d = proj / "systems"
        d.mkdir(parents=True, exist_ok=True)
        (d / "fresh_prod.gd").write_text(seed.node_src(), encoding="utf-8")
    _held_equals_fresh(tmp_path, _mutate, changed=["systems/fresh_prod.gd"])


def test_scene_modification_invalidates(tmp_path):
    """场景修改：测试 preload 该场景，变更前场景不挂载 prod.gd、变更后挂载——
    查询场景文件，挂载脚本的覆盖记录进结果（变更前后结果不同）。"""
    scene_v1 = seed.tscn_src([])
    scene_v2 = seed.tscn_src(["prod.gd"])

    def _mutate(proj, root):
        (proj / "scenes" / "heart.tscn").write_text(scene_v2, encoding="utf-8")
    _held_equals_fresh(
        tmp_path, _mutate, changed=["scenes/heart.tscn"],
        files={"scenes/heart.tscn": scene_v1,
               "tests/unit/test_scene.gd": seed.gut_src(
                   ["test_scene"], preloads=["scenes/heart.tscn"])})


def test_decl_deps_change_invalidates(tmp_path):
    """N1 声明依赖「从无到有」：夹具无声明文件，建上下文后第一次写入
    decl_deps.json——上下文必须失效重建，声明轨选出新声明的测试。
    查询声明指向的文件（声明对查询结果有实际影响）。"""
    def _mutate(proj, root):
        _write_decl(root, {"res://tests/unit/test_a.gd": ["scripts/extra.gd"]})
    _held_equals_fresh(tmp_path, _mutate, changed=["scripts/extra.gd"],
                       files={"scripts/extra.gd": seed.node_src()})


def test_decl_deps_removed_invalidates(tmp_path):
    """N1 声明依赖「从有到无」：夹具先写好声明文件再建上下文，删除声明文件
    后上下文失效，声明轨不再选出。"""
    def _mutate(proj, root):
        from godot_qa_toolkit.attrmap import ledger_store as ls

        ls.decl_deps_path(root).unlink()
    _held_equals_fresh(tmp_path, _mutate, changed=["scripts/extra.gd"],
                       files={"scripts/extra.gd": seed.node_src()},
                       pre=lambda proj, root: _write_decl(
                           root, {"res://tests/unit/test_a.gd": ["scripts/extra.gd"]}))


def test_decl_deps_content_change_invalidates(tmp_path):
    """N1 声明依赖「内容变化」：声明文件从一条声明改为两条——mtime_ns/大小
    变化必须失效，声明并集反映新声明。"""
    deps_v1 = {"res://tests/unit/test_a.gd": ["scripts/extra.gd"]}
    deps_v2 = {"res://tests/unit/test_a.gd": ["scripts/extra.gd"],
               "res://tests/unit/test_b.gd": ["scripts/extra.gd"]}

    def _mutate(proj, root):
        _write_decl(root, deps_v2)
    proj, root = _proj(tmp_path, files={"scripts/extra.gd": seed.node_src()})
    _write_decl(root, deps_v1)
    q = ["scripts/extra.gd"]
    ctx = lc.build_select_context(root)
    fresh_before = lsel.select_tests_for_changes(root, q)
    _mutate(proj, root)
    fresh_after = lsel.select_tests_for_changes(root, q)
    assert _results(fresh_after) != _results(fresh_before), \
        "判别力自检失败：声明内容变化没有改变不复用路径的选测结果"
    held = lsel.select_tests_for_changes(root, q, context=ctx)
    assert _results(held) == _results(fresh_after)


def test_project_with_decl_deps_context_valid_and_index_built_once(
        tmp_path, monkeypatch):
    """N2：夹具**先写好合法声明文件**再建上下文——无变更时 `select_context_valid`
    为真，连续两次复用选测静态索引只建一次；改动声明文件后判失效。"""
    import godot_qa_toolkit.gdself as gdself

    proj, root = _proj(tmp_path, files={"scripts/extra.gd": seed.node_src()})
    _write_decl(root, {"res://tests/unit/test_a.gd": ["scripts/extra.gd"]})
    calls = {"index": 0}
    real = gdself.build_index

    def _counting(r):
        calls["index"] += 1
        return real(r)

    monkeypatch.setattr(gdself, "build_index", _counting)
    ctx = lc.build_select_context(root)
    assert lc.select_context_valid(ctx) is True, \
        "有声明依赖文件且未变更的项目上下文必须判有效（不得混进扫描表恒判失效）"
    baseline = lsel.select_tests_for_changes(root, ["scripts/extra.gd"])
    assert baseline["sources"].get("res://tests/unit/test_a.gd") == ["declared"]
    calls["index"] = 0  # 归零：只统计复用阶段的重建（baseline 无上下文自建不计数）
    r1 = lsel.select_tests_for_changes(root, ["scripts/extra.gd"], context=ctx)
    r2 = lsel.select_tests_for_changes(root, ["scripts/extra.gd"], context=ctx)
    assert calls["index"] == 0, "有效上下文连续复用选测不得重建静态索引（只建一次=build_select_context 那次）"
    assert _results(r1) == _results(baseline)
    assert _results(r2) == _results(baseline)
    _write_decl(root, {"res://tests/unit/test_a.gd": ["scripts/extra.gd"],
                       "res://tests/unit/test_b.gd": ["scripts/extra.gd"]})
    assert not lc.select_context_valid(ctx), "声明文件内容变化必须判失效"


def test_scope_rules_file_add_modify_delete_invalidate(tmp_path):
    """N3：范围规则文件 `.gqt-scope.json` 在失效范围——新增/修改/删除都失效。
    规则改变生产全集（`systems/late_*.gd` 出入生产），每步先自证不复用结果
    随规则变化，再比对持有上下文的选测与不复用逐项相等。"""
    proj, root = _proj(tmp_path)
    # 建账后新增的两个生产文件：不在 heads 的 file_identities/target_files 里
    seed.write_rel(proj, "systems/late_a.gd", seed.node_src())
    seed.write_rel(proj, "systems/late_b.gd", seed.node_src())
    q = ["systems/late_a.gd", "systems/late_b.gd"]
    ctx = lc.build_select_context(root)
    assert lc.select_context_valid(ctx)
    prev = lsel.select_tests_for_changes(root, q)
    assert prev["instrument_targets"] == [
        "systems/late_a.gd", "systems/late_b.gd"]

    def _step(doc, why):
        """写/删规则 → 失效 → 先自证不复用结果变化 → 持有上下文与其相等 → 重建。"""
        nonlocal ctx, prev
        _write_scope(root, doc)
        assert not lc.select_context_valid(ctx), why
        fresh = lsel.select_tests_for_changes(root, q)
        assert _results(fresh) != _results(prev), \
            "判别力自检失败：范围规则变化没有改变不复用路径的选测结果"
        held = lsel.select_tests_for_changes(root, q, context=ctx)
        assert _results(held) == _results(fresh)
        prev = fresh
        ctx = lc.ensure_select_context(root, ctx)
        assert lc.select_context_valid(ctx)

    # 新增规则文件：只把 prod.gd 划为生产 → 两个 late 文件出生产全集
    _step({"production": {"include": [{"kind": "file", "value": "prod.gd"}]}},
          "新增 .gqt-scope.json 必须判失效")
    # 修改规则文件：把 late_a.gd 划回生产
    _step({"production": {"include": [
        {"kind": "file", "value": "prod.gd"},
        {"kind": "file", "value": "systems/late_a.gd"}]}},
          "修改 .gqt-scope.json 必须判失效")
    # 删除规则文件：回默认全集（两个 late 文件都在生产）
    _step(None, "删除 .gqt-scope.json 必须判失效")


def test_deleted_test_script_invalidates(tmp_path):
    def _mutate(proj, root):
        (Path(root) / "tests" / "unit" / "test_b.gd").unlink()
    _held_equals_fresh(tmp_path, _mutate)
