"""SEE-1771 §SPEC-002 具名接口钉：跨域消费一律走公共具名面。

`verdict_source.features_disk_sha256`（原 `_features_disk_sha256` 私有名
被 measurement.increment 跨域直呼，SEE-1768 A2 §SPEC-002 处置：转正）。
期望值由测试内独立 hashlib 复算，不依赖被测实现。"""
from __future__ import annotations

import hashlib
from pathlib import Path


def test_features_disk_sha256_public_named_interface(tmp_path):
    from godot_qa_toolkit.mutation import verdict_source as vs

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
