"""真机车道：由 tests/unit/test_c3r26_return_items_see1651.py 搬入的真机用例。"""

from __future__ import annotations  # gazelle:include_dep //:cat_tests_all_info

import json

import pytest

from tests.support import map_builders as _v1

VALID_TRES = '[gd_resource type="Resource" format=3]\n\n[resource]\n'


@pytest.mark.real_godot
def test_matrix_content_change_test_body_form_real_godot(tmp_path,
                                                         monkeypatch):
    """真机（主流形态）：消费发生在 **test 体内**（script 车道为空）→
    改内容触发增量 → rerun 必含触达测试（D1 修复前 rerun 为空、假
    新鲜）。夹具断言基线 script 车道为空，不用 before_all 造形态。"""
    root = _v1._build_same_name_project(tmp_path / "r26-content")
    (root / "data.tres").write_text(VALID_TRES, encoding="utf-8")
    (root / "prod_user.gd").write_text(
        'extends RefCounted\nconst D = preload("res://data.tres")\n'
        "func value() -> int:\n\treturn 1\n", encoding="utf-8")
    (root / "tests" / "fill" / "test_data_user.gd").write_text(
        'extends GutTest\nconst US = preload("res://prod_user.gd")\n'
        "func test_user_value():\n"
        "\tassert_eq(US.new().value(), 1)\n", encoding="utf-8")
    scope = json.loads((root / ".gqt-scope.json")
                       .read_text(encoding="utf-8"))
    scope["production"]["include"].extend(
        [{"kind": "file", "value": "data.tres"},
         {"kind": "file", "value": "prod_user.gd"}])
    (root / ".gqt-scope.json").write_text(
        json.dumps(scope, ensure_ascii=False), encoding="utf-8")
    _v1._build_map(root, monkeypatch)
    map_file = root / ".qa-cache" / "attribution-map.json"
    doc = json.loads(map_file.read_text(encoding="utf-8"))
    arm = (doc.get("arms") or {}).get("gut_full") or {}
    # 夹具形态断言：基线 script 车道为空（真实建图主流形态）、test
    # 车道有触达——覆盖的正是 D1 缺的那条车道
    assert not (arm.get("script_to_lines") or {}), \
        sorted(arm.get("script_to_lines") or {})
    assert any("prod_user.gd" in (v or {})
               for v in (arm.get("test_to_lines") or {}).values()), \
        sorted((arm.get("test_to_lines") or {}))[:8]
    (root / "data.tres").write_text(
        VALID_TRES.replace("[resource]\n",
                           "[resource]\nk = 2\n"), encoding="utf-8")
    from godot_qa_toolkit.attrmap.map_contract import refresh

    out = refresh(str(root), ["calc_sign.gd"], timeout_s=500)
    assert out.get("fresh") is True, out
    doc = json.loads(map_file.read_text(encoding="utf-8"))
    inc = doc.get("increment") or {}
    assert inc.get("mode") == "incremental", inc
    assert "test_data_user.gd" in (inc.get("rerun_scripts") or []), inc
    sources = inc.get("rerun_sources") or {}
    assert any("content_prod:prod_user.gd" in s
               for s in (sources.get("test_data_user.gd") or [])), sources
@pytest.mark.real_godot
def test_matrix_parse_error_voids_renewal_real_godot(tmp_path, monkeypatch):
    """真机（§SPEC-047 改判）：真实 GUT 对注入 GDScript 解析错误的脚本
    `Failed to load script` 零测试执行 =「没跑成」——`refresh` 具名失败
    （臂 = gut_full、脚本、形态）、判定表不出 red 行、地图字节不变；
    修好脚本后下一次 refresh 自动重做并成功（不再走保守记红 + 命令成功）。
    """
    from godot_qa_toolkit.measurement.increment import IncrementError
    from godot_qa_toolkit.map_errors import MapContractError
    from godot_qa_toolkit.attrmap.map_contract import \
        refresh
    from godot_qa_toolkit.attrmap.verdict_source import BaselineSourceError

    root = _v1._build_same_name_project(tmp_path / "r26-parse")
    _v1._build_map(root, monkeypatch)
    map_file = root / ".qa-cache" / "attribution-map.json"
    victim = root / "tests" / "fill" / "test_calc_00.gd"
    keep = victim.read_text(encoding="utf-8")
    victim_ident = "res://tests/fill/test_calc_00.gd::test_add_00"
    before_doc = json.loads(map_file.read_text(encoding="utf-8"))
    assert (before_doc.get("test_verdicts") or {}).get(
        victim_ident, {}).get("verdict") == "green", victim_ident
    before_bytes = map_file.read_bytes()
    victim.write_text(keep + "\nfunc broken(:\n", encoding="utf-8")
    with pytest.raises((MapContractError, BaselineSourceError,
                        IncrementError)) as ei:
        refresh(str(root), ["calc_sign.gd"], timeout_s=500)
    msg = str(ei.value)
    assert "gut_full" in msg and "test_calc_00.gd" in msg, msg
    assert "zero_execution_evidence" in msg, msg
    # 地图字节不变（续新作废，不装半成品）
    assert map_file.read_bytes() == before_bytes, "map bytes changed"
    after = json.loads(map_file.read_text(encoding="utf-8"))
    assert (after.get("test_verdicts") or {}).get(
        victim_ident, {}).get("verdict") == "green", victim_ident
    # 修好后下一次命令自动重做并成功（真实 GUT 下该脚本跑成、判定重算）
    victim.write_text(keep + "\n# fixed: trigger content change\n",
                      encoding="utf-8")
    out2 = refresh(str(root), ["calc_sign.gd"], timeout_s=500)
    assert out2.get("fresh") is True, out2
    doc2 = json.loads(map_file.read_text(encoding="utf-8"))
    inc = doc2.get("increment") or {}
    assert inc.get("mode") == "incremental", inc
    assert inc.get("rerun_scripts") == ["test_calc_00.gd"], inc
    assert (doc2.get("test_verdicts") or {}).get(
        victim_ident, {}).get("verdict") == "green", \
        doc2.get("test_verdicts", {}).get(victim_ident)
