"""SEE-1754 §SPEC-019②（QA D-007）：正式 run 新增的挥发计时存储
`.qa-cache/gqt-mutation-file-timing.json` 必须纳入 replay 模板指纹剔除面
——逐 run 抖动的计时缓存不进语义指纹（与 hang-registry /
host-wait-samples 同面），c3r6 存量录制件照原样比对通过，不重录掩盖。"""


from __future__ import annotations

from tests.support import replay_seam as rs


def _snapshot(file_timing: str) -> dict:
    return {
        "tests/unit/test_a.gd": "extends GutTest\n",
        "project.godot": 'config_version=5\n',
        ".qa-cache/gqt-mutation-file-timing.json": file_timing,
    }


def test_file_timing_store_excluded_from_template_fingerprint():
    """同一模板、不同逐 run 计时内容 → 语义指纹逐字节一致（挥发面不进
    指纹，录制件跨 run 可比）。"""
    snap_a = _snapshot('{"res://x.gd": [{"leg_s": 12.5, "jobs": 8}]}')
    snap_b = _snapshot('{"res://x.gd": [{"leg_s": 88.1, "jobs": 4}]}')
    fp_a = rs.template_fingerprint(snap_a, "/repo", "/home")
    fp_b = rs.template_fingerprint(snap_b, "/repo", "/home")
    assert fp_a == fp_b, "file-timing 内容变化不得改变语义指纹"


def test_file_timing_store_in_skip_list_contract():
    """契约：挥发计时存储与既有逐 run 挥发面同清单收口。"""
    assert ".qa-cache/gqt-mutation-file-timing.json" \
        in rs._FINGERPRINT_SKIP_FILES
    # 既有挥发面不回退
    assert ".qa-cache/hang-registry.json" in rs._FINGERPRINT_SKIP_FILES
    assert ".qa-cache/host-wait-samples.json" in rs._FINGERPRINT_SKIP_FILES


def test_real_persistent_artifacts_still_fingerprinted():
    """不放宽：真实持久产物（归属地图、测试脚本）仍在指纹面——改动即
    具名暴露。"""
    snap_a = _snapshot("{}")
    snap_b = _snapshot("{}")
    snap_b["tests/unit/test_a.gd"] = "extends GutTest\n# changed\n"
    fp_a = rs.template_fingerprint(snap_a, "/repo", "/home")
    fp_b = rs.template_fingerprint(snap_b, "/repo", "/home")
    assert fp_a != fp_b
    map_a = dict(_snapshot("{}"))
    map_a[".qa-cache/attribution-map.json"] = '{"fresh": true}'
    map_b = dict(_snapshot("{}"))
    map_b[".qa-cache/attribution-map.json"] = '{"fresh": false}'
    fp_ma = rs.template_fingerprint(map_a, "/repo", "/home")
    fp_mb = rs.template_fingerprint(map_b, "/repo", "/home")
    assert fp_ma != fp_mb
