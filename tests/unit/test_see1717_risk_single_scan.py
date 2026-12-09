"""SEE-1717 §SPEC-023 — `measure risk` 单次装载重构（GQT-017）。

- 同图上 N 个目标的地图装载次数不随 N 增长（一次读入，闭包查询）；
- 单次扫描派生的 full/unit 覆盖行集与逐文件 run_coverage 投影一致
  （CRAP 是 (cc, coverage) 的纯函数——行集一致即逐函数分数一致）。
"""

from __future__ import annotations

import json
from pathlib import Path

from godot_qa_toolkit.risk import shadow

SRC = """extends RefCounted


func work(n: int) -> int:
\tvar acc = 0
\tfor i in range(n):
\t\tacc += i
\treturn acc


func other() -> str:
\treturn "x"
"""

MAP_DOC = {
    "schema_version": "test-attribution/7",
    "arms": {"gut_full": {"line_to_tests": {
        "systems/calc.gd": {
            "5": ["res://tests/unit/test_a.gd::t1"],
            "6": ["res://tests/unit/test_a.gd::t1",
                  "res://tests/integration/test_b.gd::t2"],
            "7": ["res://tests/integration/test_b.gd::t2"],
            "12": [],
        },
        "systems/other.gd": {
            "3": ["res://tests/integration/test_b.gd::t2"],
        },
    }}},
}


def _project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    (root / "systems").mkdir(parents=True)
    (root / ".qa-cache").mkdir(parents=True)
    (root / "systems" / "calc.gd").write_text(SRC, encoding="utf-8")
    (root / "systems" / "other.gd").write_text(
        'extends RefCounted\n\n\nfunc other() -> str:\n\treturn "x"\n',
        encoding="utf-8")
    (root / ".qa-cache" / "attribution-map.json").write_text(
        json.dumps(MAP_DOC), encoding="utf-8")
    return root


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
    m("systems/other.gd", SRC, None)
    assert loads["n"] == 1, "同图查询不得重复装载"


def test_single_scan_matches_per_file_projection(tmp_path, monkeypatch):
    """full/unit 两个面的逐文件覆盖行集 == 逐文件 run_coverage 投影
    （gut_full 单源；行集一致 ⇒ CRAP 逐函数一致）。"""
    root = _project(tmp_path)
    m = shadow.map_scan_measure(str(root))
    full = m("systems/calc.gd", SRC, None)["summary"]["hits_lines"]
    unit = m("systems/calc.gd", SRC, "res://tests/unit/")["summary"][
        "hits_lines"]
    # 全量面：凡有行事实的行全覆盖（5/6/7）；空集行（12）不在 covered。
    assert full == {5, 6, 7}
    # unit 面：行测试集与 unit 目录有交集的行（5/6），仅集成测试的行不在。
    assert unit == {5, 6}
    other_full = m("systems/other.gd", SRC, None)["summary"]["hits_lines"]
    assert other_full == {3}
    assert m("systems/missing.gd", SRC, None)["summary"]["hits_lines"] == set()


def test_rerun_lookup_is_identical(tmp_path):
    """同配方复跑（noise 车道）与首次查询返回同一行集——字典查找恒等。"""
    root = _project(tmp_path)
    m = shadow.map_scan_measure(str(root))
    a = m("systems/calc.gd", SRC, None)["summary"]["hits_lines"]
    b = m("systems/calc.gd", SRC, None)["summary"]["hits_lines"]
    assert a is b or a == b


def test_unreadable_map_yields_empty_coverage(tmp_path):
    root = tmp_path / "proj"
    (root / ".qa-cache").mkdir(parents=True)
    (root / ".qa-cache" / "attribution-map.json").write_text("not-json")
    m = shadow.map_scan_measure(str(root))
    assert m("systems/calc.gd", SRC, None)["summary"]["hits_lines"] == set()
