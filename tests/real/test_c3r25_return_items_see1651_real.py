"""真机车道：由 tests/unit/test_c3r25_return_items_see1651.py 搬入的真机用例。"""

from __future__ import annotations  # gazelle:include_dep //:cat_tests_all_info

import json

import pytest


@pytest.mark.real_godot
def test_matrix_feature_change_increment_real_godot(tmp_path, monkeypatch):
    """真机（§SPEC-016）：同名夹具建图 → 基线补种最小 gherkin 臂
    （stub 校验器预检可通过——真实 harness 的建图臂需要 KOL 全量运行
    时，不在合成夹具范围；腿的编译 / 回放 / 校验 / GUT 执行全链真机
    真实）→ 只改 feature 内容 → 续新增量成功、gherkin 重跑腿真实
    执行、执行账带 failing_tests / failing_scenarios（N5 修复前这条腿
    在 GUT 返回后必崩）。"""
    from tests.support import map_builders as _v1

    root = _v1._build_same_name_project(tmp_path / "r25-feat")
    _v1._build_map(root, monkeypatch)
    map_file = root / ".qa-cache" / "attribution-map.json"
    doc = json.loads(map_file.read_text(encoding="utf-8"))
    ident = "gherkin://feature/demo::s::1"
    # 补种 24 个合成 feature 键：gherkin 重跑比例帽 0.05，单 feature 面
    # 重跑占比 1.0 会具名回退全量；1/25 = 0.04 走真腿
    f2l = {f"demo_filler_{i:02d}": {"calc_sign.gd": [3]}
           for i in range(24)}
    f2l["demo"] = {"calc_sign.gd": [3]}
    doc["arms"]["gherkin"] = {
        "feature_to_lines": f2l,
        "test_to_lines": {ident: {"calc_sign.gd": [3]}},
        "line_to_features": {"calc_sign.gd": {"3": [ident]}},
        "tests": 1, "pairs": 1,
    }
    doc.setdefault("test_verdicts", {})[ident] = {
        "verdict": "green", "classification": "pre_existing"}
    (doc.setdefault("arms_state", {}))["gherkin"] = {
        "state": "valid", "invalid_reason": None, "bundles": 1,
        "pairs": 1, "probes_fired": 10, "vacuous": False}
    map_file.write_text(json.dumps(doc, ensure_ascii=False),
                        encoding="utf-8")
    feat = root / "addons" / "gqt_gherkin" / "features" / "demo.feature"
    feat.write_text(
        feat.read_text(encoding="utf-8") + "# touched by C3-R25\n",
        encoding="utf-8")
    from godot_qa_toolkit.attrmap.map_contract import refresh

    out = refresh(str(root), ["calc_sign.gd"], timeout_s=500)
    assert out.get("fresh") is True, out
    doc = json.loads(map_file.read_text(encoding="utf-8"))
    inc = doc.get("increment") or {}
    assert inc.get("mode") == "incremental", inc
    assert inc.get("gherkin_rerun_features") == ["demo"], inc
    gh_execs = inc.get("gherkin_leg_executions") or []
    assert gh_execs, inc
    assert "failing_tests" in gh_execs[0], gh_execs[0]
    assert gh_execs[0].get("failing_scenarios") is not None, gh_execs[0]
@pytest.mark.real_godot
def test_matrix_content_change_real_godot(tmp_path, monkeypatch):
    """真机：内容文件被 prod gd preload、prod gd 被测试触达 → 改内容
    触发增量，`rerun_scripts` 必含触达测试（重跑面 = 静态直连消费者
    ∪ 触达消费 gd 的测试，因素表第 1 行）。"""
    from tests.support import map_builders as _v1

    root = _v1._build_same_name_project(tmp_path / "r25-content")
    # 合法空 Resource（可被 preload——prod_user 必须可编译，否则触达链
    # 整体断裂）；静态扫描的 path 字面量只认 preload/load 调用。
    (root / "data.tres").write_text(
        '[gd_resource type="Resource" format=3]\n\n[resource]\n',
        encoding="utf-8")
    # 测试脚本经 before_all 实例化后调用（before_all 属脚本窗口）：
    # 本夹具覆盖 content_prod 触达反查的 **script 车道** 腿；test 车道
    # 主流形态由 test_c3r26 的 test_matrix_content_change_test_body_
    # form_real_godot 覆盖（C3-R26/D1 行事实双车道）。
    (root / "prod_user.gd").write_text(
        'extends RefCounted\nconst D = preload("res://data.tres")\n'
        "func value() -> int:\n\treturn 1\n", encoding="utf-8")
    (root / "tests" / "fill" / "test_data_user.gd").write_text(
        'extends GutTest\nconst US = preload("res://prod_user.gd")\n'
        "var _u\n"
        "func before_all():\n\t_u = US.new()\n"
        "\tassert_eq(_u.value(), 1)\n"
        "func test_user_value():\n\tassert_eq(_u.value(), 1)\n",
        encoding="utf-8")
    scope = json.loads((root / ".gqt-scope.json")
                       .read_text(encoding="utf-8"))
    scope["production"]["include"].extend(
        [{"kind": "file", "value": "data.tres"},
         {"kind": "file", "value": "prod_user.gd"}])
    (root / ".gqt-scope.json").write_text(
        json.dumps(scope, ensure_ascii=False), encoding="utf-8")
    _v1._build_map(root, monkeypatch)
    map_file = root / ".qa-cache" / "attribution-map.json"
    (root / "data.tres").write_text("k=2\n", encoding="utf-8")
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
