"""SEE-1717 §SPEC-023 — `measure risk` 单次装载重构（GQT-017）。

- 同账本上 N 个目标的数据装载次数不随 N 增长（一次批量装载，闭包查询）；
- 覆盖行集由账本批量探针覆盖单源给出（B07a 切源，S-1 语义保留），闭包
  只做一次装载与 face 过滤（S-1 探针场景：非默认 `--core-tests` 按给定
  目录取面，不回落全量面）。

B07a（SEE-1840）等价适配：种数据从旧图 JSON 改为账本探针记录；业务
断言逐字保留。
"""


from __future__ import annotations

from pathlib import Path

from godot_qa_toolkit.risk import shadow

SRC = """extends RefCounted


func work(n: int) -> int:
\tvar acc = 0
\tfor i in range(n):
\t\tacc += i
\treturn acc
"""


def _project(tmp_path: Path) -> Path:
    """账本种子的合成项目：行事实第 1 行归 unit 测试、第 2/3 行归另一
    目录的测试（face 车道探针场景）。"""
    from godot_qa_toolkit import toolchain_face
    from godot_qa_toolkit.attrmap import ledger_store as ls
    from godot_qa_toolkit.digest import sha256_file

    root = tmp_path / "proj"
    (root / "systems").mkdir(parents=True)
    (root / "tests" / "unit").mkdir(parents=True)
    (root / "tests" / "other").mkdir(parents=True)
    (root / "systems" / "calc.gd").write_text(SRC, encoding="utf-8")
    (root / "tests" / "unit" / "test_a.gd").write_text(
        "extends GutTest\n", encoding="utf-8")
    (root / "tests" / "other" / "test_b.gd").write_text(
        "extends GutTest\n", encoding="utf-8")
    root_s = str(root)
    recs = [
        ls.make_record(root_s, lane="test", arm="gut_full",
                       identity="res://tests/unit/test_a.gd::t1",
                       script="res://tests/unit/test_a.gd",
                       lines={"systems/calc.gd": [5]}, verdict="green"),
        ls.make_record(root_s, lane="test", arm="gut_full",
                       identity="res://tests/other/test_b.gd::t2",
                       script="res://tests/other/test_b.gd",
                       lines={"systems/calc.gd": [6, 7]}, verdict="green"),
    ]
    meta = {
        "arms_state": {"gut_full": {"bundles": 1, "pairs": 2,
                                    "probes_fired": 3, "state": "valid",
                                    "vacuous": False}},
        "file_sha256": {"systems/calc.gd": sha256_file(
            root / "systems" / "calc.gd")},
        "tests_face": {"tests/unit/test_a.gd": sha256_file(
            root / "tests" / "unit" / "test_a.gd"),
            "tests/other/test_b.gd": sha256_file(
                root / "tests" / "other" / "test_b.gd")},
        "feature_sha256": {},
    }
    ls.put_records(root_s, recs, meta_updates=meta)
    ls.merge_heads(root_s, {
        "target_files": toolchain_face.production_gd_universe(root_s),
        "instrumentable_lines": {"systems/calc.gd": [5, 6, 7]},
        "file_identities": {},
    })
    return root


def _batch_loads(monkeypatch) -> "dict":
    """计数锚：`ledger_query.file_probe_coverage_batch` 调用次数
    （闭包生成恰一次，逐文件查询零再装载）。"""
    from godot_qa_toolkit.attrmap import ledger_query as lq

    loads = {"n": 0}
    real_batch = lq.file_probe_coverage_batch

    def counting_batch(*a, **k):
        loads["n"] += 1
        return real_batch(*a, **k)

    monkeypatch.setattr(lq, "file_probe_coverage_batch", counting_batch)
    return loads


def test_map_load_count_constant_across_targets(tmp_path, monkeypatch):
    """N=1 与 N=3 个目标的数据装载次数都是 1——不随目标数增长。"""
    root = _project(tmp_path)
    loads = _batch_loads(monkeypatch)
    m = shadow.map_scan_measure(str(root))
    assert loads["n"] == 1
    m("systems/calc.gd", SRC, "res://tests/unit/")
    m("systems/calc.gd", SRC, None)
    m("systems/calc.gd", SRC, None)
    assert loads["n"] == 1, "同账本查询不得重复装载"


def test_map_level_fingerprints_computed_once(tmp_path, monkeypatch):
    """S-10：账本级数据与摘要一次装载时算一次——逐文件查询零复算
    （装载计数不随 N 增长；B07a 摘要随批量装载单次生成）。"""
    root = _project(tmp_path)
    loads = _batch_loads(monkeypatch)
    m = shadow.map_scan_measure(str(root))
    m("systems/calc.gd", SRC, "res://tests/unit/")
    m("systems/calc.gd", SRC, None)
    m("systems/other.gd", SRC, None)
    assert loads["n"] == 1, "账本级数据必须一次装载算一次，逐文件零复算"


def test_custom_core_tests_take_its_own_face(tmp_path):
    """S-1 探针场景：core_tests=res://tests/other/ 时该面按给定目录取
   （covered={7}），不回落全量面（full={5,6,7}）。"""
    root = _project(tmp_path)
    m = shadow.map_scan_measure(str(root), core_tests="res://tests/other/")
    core = m("systems/calc.gd", SRC, "res://tests/other/")["summary"]
    assert sorted(core["hits_lines"]) == [6, 7]
    full = m("systems/calc.gd", SRC, None)["summary"]
    assert sorted(full["hits_lines"]) == [5, 6, 7]


def test_default_core_tests_uses_unit_dir(tmp_path):
    root = _project(tmp_path)
    m = shadow.map_scan_measure(str(root))
    unit = m("systems/calc.gd", SRC, "res://tests/unit/")["summary"]
    assert sorted(unit["hits_lines"]) == [5]


def test_probes_fired_non_numeric_guarded(tmp_path):
    """S-4：arms_state.probes_fired 非数字 → 按 0 处理，不抛 ValueError。"""
    from godot_qa_toolkit import toolchain_face
    from godot_qa_toolkit.attrmap import ledger_store as ls

    root = _project(tmp_path)
    meta = {
        "arms_state": {"gut_full": {"probes_fired": "three",
                                    "state": "valid"}},
        "file_sha256": {"systems/calc.gd": ""},
        "tests_face": {},
        "feature_sha256": {},
    }
    ls.put_records(str(root), [], meta_updates=meta)
    ls.merge_heads(str(root), {"target_files":
                               toolchain_face.production_gd_universe(str(root))})
    m = shadow.map_scan_measure(str(root))
    out = m("systems/calc.gd", SRC, None)
    assert out["ok"] is False
    assert out["summary"].get("run_error") is True
    assert "probes_fired" in out["summary"].get("error", "")


def test_probes_fired_type_error_guarded(tmp_path):
    """Harden（§SPEC-009 补强）：probes_fired 为非数标量（list → int()
    抛 TypeError 而非 ValueError）同样具名 malformed，不裸抛。"""
    from godot_qa_toolkit.attrmap import ledger_store as ls

    root = _project(tmp_path)
    ls.put_records(str(root), [], meta_updates={
        "arms_state": {"gut_full": {"probes_fired": [1, 2],
                                    "state": "valid"}},
        "file_sha256": {}, "tests_face": {}, "feature_sha256": {}})
    m = shadow.map_scan_measure(str(root))
    out = m("systems/calc.gd", SRC, None)
    assert out["ok"] is False
    assert out["summary"].get("run_error") is True
    assert "probes_fired" in out["summary"].get("error", "")


def test_unreadable_map_yields_named_run_error(tmp_path):
    """无账本（B07a 口径：旧图文件不再参与装载）→ 具名 run_error。"""
    root = tmp_path / "proj"
    (root / ".qa-cache").mkdir(parents=True)
    (root / ".qa-cache" / "attribution-map.json").write_text("not-json")
    m = shadow.map_scan_measure(str(root))
    out = m("systems/calc.gd", SRC, None)
    assert out["ok"] is False
    assert out["summary"].get("run_error") is True
