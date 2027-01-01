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


def _record_loads(monkeypatch) -> "dict":
    """计数锚（窄修 F3）：底层记录装载——`ls.current_records` 与
    `lk.load_ledger_records`（真实记录装载函数）。闭包一次批量装载后
    逐文件查询零再装载，计数恒定不随目标数与车道数增长。"""
    from godot_qa_toolkit.attrmap import ledger_key as lk
    from godot_qa_toolkit.attrmap import ledger_store as ls

    loads = {"current_records": 0, "load_ledger_records": 0}
    real_cr = ls.current_records

    def counting_cr(*a, **k):
        loads["current_records"] += 1
        return real_cr(*a, **k)

    real_lr = lk.load_ledger_records

    def counting_lr(*a, **k):
        loads["load_ledger_records"] += 1
        return real_lr(*a, **k)

    monkeypatch.setattr(ls, "current_records", counting_cr)
    monkeypatch.setattr(lk, "load_ledger_records", counting_lr)
    return loads


def _digest_loads(monkeypatch) -> "dict":
    """计数锚（窄修 F3，与底层装载锚互不相同）：账本指纹/摘要的输入
    评估——`freshness_state`（recipe_hash 输入，R+M+T 全量评估）与
    `file_probe_coverage_batch`（manifest_sha 输入）各恰一次。"""
    from godot_qa_toolkit.attrmap import ledger_entry as le
    from godot_qa_toolkit.attrmap import ledger_query as lq

    loads = {"freshness_state": 0, "file_probe_coverage_batch": 0}
    real_fr = le.freshness_state

    def counting_fr(*a, **k):
        loads["freshness_state"] += 1
        return real_fr(*a, **k)

    real_batch = lq.file_probe_coverage_batch

    def counting_batch(*a, **k):
        loads["file_probe_coverage_batch"] += 1
        return real_batch(*a, **k)

    monkeypatch.setattr(le, "freshness_state", counting_fr)
    monkeypatch.setattr(lq, "file_probe_coverage_batch", counting_batch)
    return loads


def test_map_load_count_constant_across_targets(tmp_path, monkeypatch):
    """窄修 F3：N=1 与 N=5 个目标、两车道查询的底层记录装载恒为 1 次
    ——装载与记录过期判定不随目标数与车道数增长（一次批量装载，逐
    文件查询走纯推导层零再装载）。"""
    root = _project(tmp_path)
    loads = _record_loads(monkeypatch)
    m = shadow.map_scan_measure(str(root))
    m("systems/calc.gd", SRC, "res://tests/unit/")
    m("systems/calc.gd", SRC, None)
    assert loads == {"current_records": 1, "load_ledger_records": 1}, \
        f"账本记录装载必须恰一次，实测 {loads}"
    m("systems/calc.gd", SRC, None)
    m("systems/calc.gd", SRC, "res://tests/other/")
    m("systems/other.gd", SRC, None)
    m("systems/o2.gd", SRC, None)
    m("systems/o3.gd", SRC, None)
    m("systems/o4.gd", SRC, None)
    assert loads == {"current_records": 1, "load_ledger_records": 1}, \
        f"同账本查询不得重复装载（N=5 目标两车道后实测 {loads}）"


def test_map_level_fingerprints_computed_once(tmp_path, monkeypatch):
    """S-10（窄修 F3 恢复独立判别锚）：账本级指纹/摘要的输入各一次装载
    算一次——freshness_state（recipe_hash 输入）与批量装载
    （manifest_sha 输入）逐文件查询零复算。"""
    root = _project(tmp_path)
    loads = _digest_loads(monkeypatch)
    m = shadow.map_scan_measure(str(root))
    m("systems/calc.gd", SRC, "res://tests/unit/")
    m("systems/calc.gd", SRC, None)
    m("systems/other.gd", SRC, None)
    assert loads == {"freshness_state": 1,
                     "file_probe_coverage_batch": 1}, \
        f"账本级指纹/摘要必须一次装载算一次，实测 {loads}"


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
