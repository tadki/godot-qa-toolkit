"""SEE-1717 §SPEC-023 — `measure risk` 单次装载重构（GQT-017）。

- 同图上 N 个目标的地图装载次数不随 N 增长（一次读入，闭包查询）；
- 覆盖行集由 coverlink.project_coverage_from_map 既有投影给出（单一
  真源——S-1），闭包只做一次装载与 face 过滤（S-1 探针场景：非默认
  `--core-tests` 按给定目录取面，不回落全量面）。
"""


from __future__ import annotations

import json  # gazelle:include_dep //src/godot_qa_toolkit/mutation
from pathlib import Path

from godot_qa_toolkit.risk import shadow

SRC = """extends RefCounted


func work(n: int) -> int:
\tvar acc = 0
\tfor i in range(n):
\t\tacc += i
\treturn acc
"""

# S-1 探针场景：第 1 行归 unit 测试、第 2 行归另一目录的测试。
MAP_DOC = {
    "schema_version": "test-attribution/7",
    "target_files": ["systems/calc.gd"],
    "file_sha256": {"systems/calc.gd": "x"},
    "recipe_hash_pristine": "pristine",
    "tests_face": {"res://tests/unit/test_a.gd": "x",
                   "res://tests/other/test_b.gd": "x"},
    "instrumentable_lines": {"systems/calc.gd": [5, 6, 7]},
    "arms_state": {"gut_full": {"bundles": 1, "pairs": 2,
                                "probes_fired": 3, "state": "valid"}},
    "arms": {"gut_full": {"line_to_tests": {
        "systems/calc.gd": {
            "5": ["res://tests/unit/test_a.gd::t1"],
            "6": ["res://tests/other/test_b.gd::t2"],
            "7": ["res://tests/other/test_b.gd::t2"],
        },
    }}},
}


def _project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    (root / "systems").mkdir(parents=True)
    (root / ".qa-cache").mkdir(parents=True)
    (root / "systems" / "calc.gd").write_text(SRC, encoding="utf-8")
    (root / ".qa-cache" / "attribution-map.json").write_text(
        json.dumps(MAP_DOC), encoding="utf-8")
    return root


def _stub_projection(monkeypatch):
    """桩 project_coverage_from_map：按 scripts 与行事实求交（模拟身份
    归属投影），记录每次调用的 scripts 参数。"""
    from godot_qa_toolkit import coverlink as cl
    calls: list[list] = []

    def fake(root, doc, target_file, scripts, tests_glob, **kw):
        calls.append(list(scripts))
        rows = MAP_DOC["arms"]["gut_full"]["line_to_tests"][
            "systems/calc.gd"]
        covered: set = set()
        for ln, tests in rows.items():
            if any(t.split("::")[0] in set(scripts) for t in tests):
                covered.add(int(ln))
        return covered, None

    monkeypatch.setattr(cl, "project_coverage_from_map", fake)
    return calls


def test_map_load_count_constant_across_targets(tmp_path, monkeypatch):
    """N=1 与 N=3 个目标的地图装载次数都是 1——不随目标数增长。"""
    root = _project(tmp_path)
    loads = {"n": 0}
    real_read = Path.read_text

    def counting_read(self, *a, **k):
        if str(self).endswith("attribution-map.json"):
            loads["n"] += 1
        return real_read(self, *a, **k)

    monkeypatch.setattr(Path, "read_text", counting_read)
    m = shadow.map_scan_measure(str(root))
    assert loads["n"] == 1
    m("systems/calc.gd", SRC, "res://tests/unit/")
    m("systems/calc.gd", SRC, None)
    m("systems/calc.gd", SRC, None)
    assert loads["n"] == 1, "同图查询不得重复装载"


def test_map_level_fingerprints_computed_once(tmp_path, monkeypatch):
    """S-10：地图级三族摘要（测试面摘要/执行证据/工具链对照）一次装载时
    算一次——逐文件查询零复算（指纹计数不随 N 增长）。"""
    root = _project(tmp_path)
    calls = {"n": 0}

    
    from godot_qa_toolkit import coverlink as cl
    real_fp = cl.projection_map_fingerprints

    def counting_fp(root_p, doc, tests_face=None):
        calls["n"] += 1
        return real_fp(root_p, doc, tests_face)

    monkeypatch.setattr(cl, "projection_map_fingerprints", counting_fp)
    m = shadow.map_scan_measure(str(root))
    m("systems/calc.gd", SRC, "res://tests/unit/")
    m("systems/calc.gd", SRC, None)
    m("systems/other.gd", SRC, None)
    assert calls["n"] == 1, "地图级指纹必须一次装载算一次，逐文件零复算"


def test_custom_core_tests_take_its_own_face(tmp_path, monkeypatch):
    """S-1 探针场景：core_tests=res://tests/other/ 时该面按给定目录取
    （covered={7}），不回落全量面（full={5,6,7}）。"""
    root = _project(tmp_path)
    calls = _stub_projection(monkeypatch)
    m = shadow.map_scan_measure(str(root), core_tests="res://tests/other/")
    core = m("systems/calc.gd", SRC, "res://tests/other/")["summary"]
    assert sorted(core["hits_lines"]) == [6, 7]
    assert calls[-1] == ["res://tests/other/test_b.gd"], \
        "core 面选脚本须只含 other 目录脚本"
    full = m("systems/calc.gd", SRC, None)["summary"]
    assert sorted(full["hits_lines"]) == [5, 6, 7]


def test_default_core_tests_uses_unit_dir(tmp_path, monkeypatch):
    root = _project(tmp_path)
    calls = _stub_projection(monkeypatch)
    m = shadow.map_scan_measure(str(root))
    unit = m("systems/calc.gd", SRC, "res://tests/unit/")["summary"]
    assert sorted(unit["hits_lines"]) == [5]
    assert calls[-1] == ["res://tests/unit/test_a.gd"]


def test_probes_fired_non_numeric_guarded(tmp_path):
    """S-4：arms_state.probes_fired 非数字 → 按 0 处理，不抛 ValueError。"""
    root = _project(tmp_path)
    doc = dict(MAP_DOC)
    doc["arms_state"] = {"gut_full": {"probes_fired": "three",
                                      "state": "valid"}}
    (root / ".qa-cache" / "attribution-map.json").write_text(
        json.dumps(doc), encoding="utf-8")
    m = shadow.map_scan_measure(str(root))
    out = m("systems/calc.gd", SRC, None)
    assert out["ok"] is False
    assert out["summary"].get("run_error") is True
    assert "probes_fired" in out["summary"].get("error", "")


def test_probes_fired_type_error_guarded(tmp_path):
    """Harden（§SPEC-009 补强）：probes_fired 为非数标量（list → int()
    抛 TypeError 而非 ValueError）同样具名 malformed，不裸抛。"""
    root = _project(tmp_path)
    doc = dict(MAP_DOC)
    doc["arms_state"] = {"gut_full": {"probes_fired": [1, 2],
                                      "state": "valid"}}
    (root / ".qa-cache" / "attribution-map.json").write_text(
        json.dumps(doc), encoding="utf-8")
    m = shadow.map_scan_measure(str(root))
    out = m("systems/calc.gd", SRC, None)
    assert out["ok"] is False
    assert out["summary"].get("run_error") is True
    assert "probes_fired" in out["summary"].get("error", "")


def test_unreadable_map_yields_named_run_error(tmp_path):
    root = tmp_path / "proj"
    (root / ".qa-cache").mkdir(parents=True)
    (root / ".qa-cache" / "attribution-map.json").write_text("not-json")
    m = shadow.map_scan_measure(str(root))
    out = m("systems/calc.gd", SRC, None)
    assert out["ok"] is False
    assert out["summary"].get("run_error") is True
