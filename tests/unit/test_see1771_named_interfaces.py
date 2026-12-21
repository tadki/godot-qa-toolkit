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
    assert vs._feature_disk_key is mf.feature_disk_key, \
        "盘键口径分叉 —唯一实现在 map_facts.feature_disk_key"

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
