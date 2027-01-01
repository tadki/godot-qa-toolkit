"""SEE-1581：mutation 真值选面（truth_select）单元判据。

覆盖：新鲜账本 → 精确脚本集/选择目录（`.gqt-attr-select/`，位于影子
排除面之外）；账本不可用/过期/臂失效 → **fail-loud**（Owner 定稿：取消
自动全脸，全脸仅显式审计）；lenient 旁路（证书归属）返回 full_face 描述；
零引用以账本为准；kill 证书归属来源两态。
B08-1（SEE-1840）：供面从旧图种子改账本种子（`fx.line_facts_map`），
业务断言逐字保留。
"""


from __future__ import annotations

import json
from pathlib import Path

import pytest

from godot_qa_toolkit.attrmap import map_source as ams

from godot_qa_toolkit.mutation import truth_select
from tests.unit.attribution_fixtures import line_facts_map

TARGET = "func add(a, b):\n\treturn a + b\n"
IDENT = "test_hit.gd::test_ok"


def _project(tmp_path: Path) -> Path:
    proj = tmp_path / "proj"
    (proj / "tests" / "unit").mkdir(parents=True)
    (proj / "tests" / "unit" / "test_hit.gd").write_text(
        "extends GutTest\nfunc test_ok() -> void:\n\tpass\n")
    (proj / "calc.gd").write_text(TARGET)
    return proj


def test_fresh_map_yields_exact_selection_dir(tmp_path):
    proj = _project(tmp_path)
    line_facts_map(proj, {IDENT: {"calc.gd": [2]}},
                   instrumentable={"calc.gd": [2, 3]})
    sel = truth_select.resolve_selection(proj, str(proj / "calc.gd"))
    assert sel["source"] == "runtime_mapping"
    assert sel["zero_ref"] is False
    assert sel["tests"] == ["res://tests/unit/test_hit.gd"]
    assert sel["tests_glob"].startswith("res://.gqt-attr-select/")
    wrapper = (proj / ".gqt-attr-select" /
               sel["tests_glob"].rstrip("/").rsplit("/", 1)[-1] /
               "test_hit.gd")
    assert wrapper.is_file()
    assert 'extends "res://tests/unit/test_hit.gd"' in wrapper.read_text(
        encoding="utf-8")


def test_no_map_fails_loud_strict(tmp_path):
    proj = _project(tmp_path)
    with pytest.raises(ams.MutationSelectionError) as ei:
        truth_select.resolve_selection(proj, str(proj / "calc.gd"))
    assert ei.value.reason == "no_attribution_map"
    # lenient 旁路（证书归属）返回 full_face 描述，不抛
    sel = truth_select.resolve_selection(proj, str(proj / "calc.gd"),
                                         strict=False)
    assert sel["source"] == "full_face"
    assert sel["tests_glob"] is None


def test_zero_ref_from_mapping_only(tmp_path):
    # 零引用：calc.gd 在账本宇宙且可插桩，但零行事实（无测试文件 →
    # M 缺记录判据天然为零）。
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "calc.gd").write_text(TARGET)
    line_facts_map(proj, {}, instrumentable={"calc.gd": [2, 3]})
    sel = truth_select.resolve_selection(proj, str(proj / "calc.gd"))
    assert sel["source"] == "runtime_mapping"
    assert sel["zero_ref"] is True
    assert sel["tests_glob"] is None


def test_test_face_drift_marks_stale(tmp_path):
    proj = _project(tmp_path)
    line_facts_map(proj, {IDENT: {"calc.gd": [2]}},
                   instrumentable={"calc.gd": [2, 3]})
    (proj / "tests" / "unit" / "test_hit.gd").write_text(
        "extends GutTest\nfunc test_ok() -> void:\n\tpass\n# drift\n")
    with pytest.raises(ams.MutationSelectionError) as ei:
        truth_select.resolve_selection(proj, str(proj / "calc.gd"))
    assert "tests_face_drift" in ei.value.reason
    sel = truth_select.resolve_selection(proj, str(proj / "calc.gd"),
                                         strict=False)
    assert sel["source"] == "full_face"


def test_file_drift_marks_stale(tmp_path):
    proj = _project(tmp_path)
    line_facts_map(proj, {IDENT: {"calc.gd": [2]}},
                   instrumentable={"calc.gd": [2, 3]})
    (proj / "calc.gd").write_text(TARGET + "\n# drift\n")
    with pytest.raises(ams.MutationSelectionError) as ei:
        truth_select.resolve_selection(proj, str(proj / "calc.gd"))
    assert "file_binding" in ei.value.reason


def test_hard_failed_measurement_is_not_truth(tmp_path):
    proj = _project(tmp_path)
    line_facts_map(proj, {IDENT: {"calc.gd": [2]}},
                   instrumentable={"calc.gd": [2, 3]})
    from godot_qa_toolkit.attrmap import ledger_store as ls
    heads = ls.read_heads(str(proj))
    gut = dict(((heads.get("meta") or {}).get("arms_state") or {})
               .get("gut_full") or {})
    gut.update({"state": "invalid", "invalid_reason": "run_error",
                "bundles": 0, "pairs": 0})
    ls.merge_heads(str(proj), {"meta": {"arms_state": {"gut_full": gut}}})
    with pytest.raises(ams.MutationSelectionError) as ei:
        truth_select.resolve_selection(proj, str(proj / "calc.gd"))
    assert "measurement_invalid" in ei.value.reason


def test_function_selection_and_file_fallback(tmp_path):
    proj = _project(tmp_path)
    line_facts_map(proj, {IDENT: {"calc.gd": [2]}},
                   instrumentable={"calc.gd": [2, 3]},
                   functions={IDENT: ["calc.gd::add"]})
    fn = truth_select.resolve_function_selection(proj, str(proj / "calc.gd"),
                                                 "calc.gd::add")
    assert fn["source"] == "function_mapping"
    assert fn["tests"] == ["res://tests/unit/test_hit.gd"]
    assert fn["tests_glob"].startswith("res://.gqt-attr-select/")
    # 未命中的函数 → 文件级回退并披露
    fb = truth_select.resolve_function_selection(proj, str(proj / "calc.gd"),
                                                 "calc.gd::ghost")
    assert fb["source"] == "file_fallback"
    assert fb["reason"] == "function_not_in_mapping"


def test_refresh_validation_rejects_lost_identities(tmp_path):
    proj = _project(tmp_path)
    # 本用例钉的是 ams.validate_refresh 的旧图契约（独立于选面切源），
    # 供面仍走 legacy 夹具（B08-3 清零范围内，此处原样保留）。
    from tests.unit.attribution_fixtures import write_map
    write_map(proj, {"calc.gd": ["test_hit.gd::test_ok",
                                 "test_other.gd::test_y"]},
              legacy_compat=True)
    before = ams.load_map(proj / ".qa-cache" /
                                   "attribution-map.json")
    after = json.loads(json.dumps(before))
    after["increment"] = {"rerun_scripts": ["test_hit.gd"],
                          "dropped_scripts": []}
    after["arms"]["gut_full"]["test_to_files"] = {
        "test_hit.gd::test_ok": ["calc.gd"]}
    with pytest.raises(ams.MutationSelectionError) as ei:
        ams.validate_refresh(before, after)
    assert ei.value.reason == "refresh_lost_identities"


def test_unique_tmp_files_differ(tmp_path):
    a = ams._unique_tmp(str(tmp_path / "m.json"))
    b = ams._unique_tmp(str(tmp_path / "m.json"))
    assert a != b and Path(a).parent == tmp_path
    Path(a).unlink()
    Path(b).unlink()


def test_ownership_source_runtime_and_none_without_map(tmp_path, capsys):
    proj = _project(tmp_path)
    line_facts_map(proj, {IDENT: {"calc.gd": [2]}},
                   instrumentable={"calc.gd": [2, 3]})
    owner = truth_select.ownership_for(str(proj), str(proj / "calc.gd"))
    assert owner.source == "runtime_mapping"
    assert owner.owner_of("test_ok") == "res://tests/unit/test_hit.gd"
    # A09：账本缺席 → None（证书不产出，保守重跑）+ 具名披露；不静态兜底
    ams.reset_ledger()
    from godot_qa_toolkit.attrmap import ledger_store as _ls
    import shutil as _shutil
    _shutil.rmtree(proj / ".qa-cache" / "ledger-v1")
    owner2 = truth_select.ownership_for(str(proj), str(proj / "calc.gd"))
    assert owner2 is None
    err = capsys.readouterr().err
    assert "no kill certificate" in err and "conservative rerun" in err


def test_ownership_identity_source_excludes_gherkin(tmp_path):
    """B08-1 窄修 F2：身份源 = GUT test 车道 probe（verdict_facts().identities
    契约口径）——Gherkin 记录在场（含与 GUT 测试同名的场景身份）不污染
    归属表：GUT 测试名返回正确脚本；Gherkin 场景名不返回 GUT 脚本路径。"""
    from godot_qa_toolkit.mutation.truth_lines import RuntimeOwnership
    from godot_qa_toolkit.attrmap import ledger_entry as _le
    proj = _project(tmp_path)
    line_facts_map(
        proj, {IDENT: {"calc.gd": [2]}},
        instrumentable={"calc.gd": [2, 3]},
        # Gherkin 场景身份恰与 GUT 测试身份同名场景段（name=test_ok）。
        gherkin_facts={"res://tests/unit/test_hit.gd::test_ok":
                       {"calc.gd": [3]}})
    owner = truth_select.ownership_for(str(proj), str(proj / "calc.gd"))
    assert owner is not None and owner.source == "runtime_mapping"
    # GUT 测试名归属正确（不被 Gherkin 记录带偏成多主 → None）。
    assert owner.owner_of("test_ok") == "res://tests/unit/test_hit.gd"
    # Gherkin 场景名不返回 GUT 脚本路径（身份源无 Gherkin 记录）。
    assert owner.owner_of("res://tests/unit/test_hit.gd::test_ok") is None
    # 负控锚：verdict_facts().identities 口径不含 gherkin 身份。
    idents = _le.verdict_facts(str(proj)).get("identities") or []
    assert IDENT in idents
    assert not any(str(i).startswith("res://tests/unit/test_hit.gd::")
                   and str(i) != IDENT for i in idents)
    # 纯 RuntimeOwnership 直构造负控：若喂全量 record_query 身份
    # （旧行为，含 GUT :: 场景形态的同名身份），GUT 名归属将多主化。
    raw = RuntimeOwnership(
        str(proj), [f"{IDENT}", "res://tests/unit/test_hit.gd::test_ok"])
    assert raw.owner_of("test_ok") is None
