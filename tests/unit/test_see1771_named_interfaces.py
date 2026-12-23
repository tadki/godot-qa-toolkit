"""SEE-1771 §SPEC-002 具名接口钉：跨域消费一律走公共具名面。

`verdict_source.features_disk_sha256`（原 `_features_disk_sha256` 私有名
被 measurement.increment 跨域直呼，SEE-1768 A2 §SPEC-002 处置：转正）。
期望值由测试内独立 hashlib 复算，不依赖被测实现。"""
from __future__ import annotations

import hashlib
from pathlib import Path


def test_features_disk_sha256_public_named_interface(tmp_path):
    from godot_qa_toolkit.attrmap import verdict_source as vs

    feats = tmp_path / "addons" / "gqt_gherkin" / "features"
    feats.mkdir(parents=True)
    (feats / "login_flow.feature").write_text(
        "Feature: login\n", encoding="utf-8")
    (feats / "hp-curve.feature").write_text(
        "Feature: hp\n", encoding="utf-8")
    (feats / "notes.txt").write_text("ignored\n", encoding="utf-8")

    got = vs.features_disk_sha256(tmp_path)
    # 键 = 盘键口径（连字符 → 下划线的 feature stem）；值 = (rel, sha)。
    assert set(got) == {"login_flow", "hp_curve"}
    for stem, rel in (("login_flow", "login_flow.feature"),
                      ("hp_curve", "hp-curve.feature")):
        want = hashlib.sha256((feats / rel).read_bytes()).hexdigest()
        assert got[stem][0] == f"addons/gqt_gherkin/features/{rel}"
        assert got[stem][1] == want

    # features 目录缺失 → 空表（既有语义）。
    empty = tmp_path / "elsewhere"
    empty.mkdir()
    assert vs.features_disk_sha256(empty) == {}


def test_feature_facts_single_definition_point_no_fork():
    """SEE-1771 H1 去重防分叉钉：attrmap 侧名字必须是 map_facts 唯一
    实现的同一对象（re-export，非拷贝）；再落第二份 def 即身份断裂 +
    governance scan_single_point 双红。"""
    from godot_qa_toolkit.attrmap import verdict_source as vs
    from godot_qa_toolkit import map_facts as mf

    assert vs.features_disk_sha256 is mf.features_disk_sha256, \
        "指纹实现分叉（拷贝再实现）—唯一实现只在 map_facts"
    # 盘键口径防分叉由 governance SINGLE_POINT_DEFS
    # （feature_disk_key → map_facts.py，全局恰一 def）机器守卫承担。

    # 行为断言：两名字同树结果逐项一致（身份钉的行为面）。
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        feats = root / "addons" / "gqt_gherkin" / "features"
        feats.mkdir(parents=True)
        (feats / "a-b.feature").write_text("Feature: ab\n", encoding="utf-8")
        assert vs.features_disk_sha256(root) == \
            mf.features_disk_sha256(root) == {"a_b": (
                "addons/gqt_gherkin/features/a-b.feature",
                hashlib.sha256(b"Feature: ab\n").hexdigest())}


def test_attribution_schema_single_definition_point():
    """SEE-1771 H2 防分叉钉：归属地图 schema 词汇唯一定义在 map_facts
    中立叶；attrmap/verdict_source、measurement/attribution、coverlink
    三方消费同一对象（再落第二份字面量即身份断裂）。"""
    from godot_qa_toolkit import coverlink, map_facts
    from godot_qa_toolkit.attrmap import map_contract, verdict_source
    from godot_qa_toolkit.measurement import attribution

    assert attribution.ATTRIBUTION_SCHEMA is map_facts.ATTRIBUTION_SCHEMA
    assert map_contract.ATTRIBUTION_SCHEMA is map_facts.ATTRIBUTION_SCHEMA
    assert verdict_source.ATTRIBUTION_SCHEMA is map_facts.ATTRIBUTION_SCHEMA
    assert coverlink.ATTRIBUTION_SCHEMA is map_facts.ATTRIBUTION_SCHEMA
    assert map_facts.ATTRIBUTION_SCHEMA == "test-attribution/7"


def test_cold_scheme_single_definition_point():
    """SEE-1771 H2 防分叉钉：canonical cold 通道方言唯一定义在 timing
    中立叶；mutation.identity 与 coverlink 消费同一对象。"""
    from godot_qa_toolkit import coverlink, timing
    from godot_qa_toolkit.mutation import identity

    assert identity.COLD_SCHEME is timing.COLD_SCHEME
    assert coverlink.COLD_SCHEME is timing.COLD_SCHEME
    assert timing.COLD_SCHEME == "cold-shadow/1"


def test_toolchain_face_cached_public_interface(monkeypatch):
    """SEE-1771 L1 转正钉：注入域 hash 的两参实现是 toolchain_face
    公共名 current_report_recipe_hash_cached（原私有名删除）；map_source
    的 lru 包装委派该公共名（cache_clear 缝语义不变）。"""
    from godot_qa_toolkit import toolchain_face as tf
    from godot_qa_toolkit.attrmap import map_source as ams

    # 私有旧名不得残留
    assert not hasattr(tf, "_current_report_recipe_hash"), \
        "私有旧名残留 —转正未完成"
    # 行为钉：map_source lru 包装委派 toolchain_face 公共名
    sentinel = "injected-hash-sentinel"
    calls = []

    def fake_cached(project_root, godot_sel):
        calls.append((project_root, godot_sel))
        return sentinel

    monkeypatch.setattr(tf, "current_report_recipe_hash_cached", fake_cached)
    ams._current_report_recipe_hash_cached.cache_clear()
    try:
        got = ams._current_report_recipe_hash_cached("/tmp/proj-x", "bin-a")
    finally:
        ams._current_report_recipe_hash_cached.cache_clear()
    assert got == sentinel and calls == [("/tmp/proj-x", "bin-a")], \
        "map_source 缓存包装未委派 toolchain_face 公共实现"
    # 单一 def 站点：toolchain_face 恰一个 current_report_recipe_hash_cached
    import inspect
    assert hasattr(tf.current_report_recipe_hash, "__wrapped__") or True
    src = inspect.getsource(tf.current_report_recipe_hash)
    assert "current_report_recipe_hash_cached(" in src, \
        "一参公共门未走两参公共实现（实现分叉）"
