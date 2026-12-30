"""真机车道：由 tests/unit/test_c3r23_same_name_increment_see1648.py 搬入的真机用例。"""

from __future__ import annotations  # gazelle:include_dep //:cat_tests_all_info

import json

import pytest

from tests.support.map_builders import (  # SEE-1658 S4 单源
    A_IDENT,
    B_IDENT,
    _build_map,
    _build_same_name_project,
)


@pytest.mark.real_godot
def test_same_name_increment_keeps_verdicts_and_edges(tmp_path,
                                                      monkeypatch):
    """真机全链：建图 → 只改 a/ 脚本（注释）触发增量 → 两个身份判定
    各自保留（a 绿 / b 红）、arm 双边在场、map 源基线红集只含真红
    （skip-red 只命中真红、绿杀手不被误跳过）。"""
    root = _build_same_name_project(tmp_path)
    _build_map(root, monkeypatch)
    a_script = root / "tests" / "a" / "test_green.gd"
    a_script.write_text(
        'extends GutTest\nconst C = preload("res://calc_sign.gd")\n'
        "# touched: trigger test_changed increment\n"
        "func test_sign_positive():\n\tassert_eq(C.new().sign(5), 1)\n",
        encoding="utf-8")
    from godot_qa_toolkit.attrmap.map_contract import refresh

    out = refresh(str(root), ["calc_sign.gd"], timeout_s=500)
    assert out.get("fresh") is True
    doc = json.loads((root / ".qa-cache" / "attribution-map.json")
                     .read_text(encoding="utf-8"))
    # ⓪ 增量路径必须真实走过 incremental（全量回退会掩盖 V1 的增量
    # 语义——rerun 面已用 filler 稀释到阈值以下）
    inc_meta = doc.get("increment") or {}
    assert inc_meta.get("mode") == "incremental", inc_meta
    assert inc_meta.get("rerun_scripts") == ["test_green.gd"], inc_meta
    table = doc.get("test_verdicts") or {}
    # ① 判定守恒：a/ 绿（未被 b/ 的失败污染）、b/ 红（判定不丢）
    assert table.get(A_IDENT, {}).get("verdict") == "green", \
        {k: v.get("verdict") for k, v in table.items()}
    assert table.get(B_IDENT, {}).get("verdict") == "red", \
        {k: v.get("verdict") for k, v in table.items()}
    # ② arm 双边在场（同名两身份的行事实都保留）
    t2l = ((doc.get("arms") or {}).get("gut_full") or {}) \
        .get("test_to_lines") or {}
    assert A_IDENT in t2l and B_IDENT in t2l, sorted(t2l)
    assert (t2l.get(A_IDENT) or {}).get("calc_sign.gd"), t2l
    assert (t2l.get(B_IDENT) or {}).get("calc_sign.gd"), t2l
    # ③ map 源基线红集只含真红（skip-red 只命中真红；绿杀手留在 face）
    from godot_qa_toolkit.attrmap.verdict_source import map_baseline_snapshots

    baselines, _failures = map_baseline_snapshots(
        ["calc_sign.gd"], str(root), None)
    snap = baselines[None]
    assert snap.get("red_pairs") == \
        [("res://tests/b/test_green.gd", "test_sign_positive")], \
        snap.get("red_pairs")
