"""SEE-1631 C2-R1：map 过期在 prepare 自动续新（§SPEC-021）的行为判据。

- map 缺失 → prepare 走全脸建图阶梯（ensure_map）；
- 目标文件/tests_face 漂移且 recipe 守恒 → 走增量续新（只重跑失效面）；
- recipe pristine 失配 → 走全脸重建阶梯（先移除 stale 旧图）；
- 续新后仍不一致 / 续新失败 → BaselineSourceError 具名 fail-loud；
- P1 gate：map 源下 attribution_map_missing_or_stale 不再阻断（自动续新）。
"""


from __future__ import annotations
from godot_qa_toolkit.attrmap import map_build as amb

import json
from pathlib import Path

import pytest

from godot_qa_toolkit.map_errors import MapContractError

from tests.unit.attribution_fixtures import install_recipe


def _fresh_map(tmp_path: Path, files: dict[str, str]) -> dict:
    import hashlib
    import sys as _sys
    from tests.unit.attribution_fixtures import _feature_sha_of
    from godot_qa_toolkit.measurement.attribution import ATTRIBUTION_SCHEMA
    from godot_qa_toolkit.attrmap.map_source import _fresh_recipe_hash

    install_recipe(tmp_path)
    pristine = _fresh_recipe_hash(str(tmp_path))
    assert pristine
    # C3-R19（要点②）：status 的预言即 refresh 的实际动作——report_
    # recipe_hash 须为当前树的注入哈希，增量资格判定（hash_ok）才成立、
    # 预言才是 increment（占位符会让预言落 full、增量腿不可达）。
    from godot_qa_toolkit.measurement.toolchain import inject_toolchain
    from godot_qa_toolkit.measurement.recipe import build_recipe

    _recipe, _err = build_recipe(tmp_path)
    assert _err is None, _err
    report_hash = inject_toolchain(tmp_path, dict(_recipe))["recipe_hash"]
    face = {rel: hashlib.sha256(c.encode()).hexdigest()
            for rel, c in files.items()}
    return {
        "schema_version": ATTRIBUTION_SCHEMA,
        "report_recipe_hash": report_hash,
        "recipe_hash_pristine": pristine,
        "project_root": str(tmp_path),
        "identity": "res://script::test_name",
        "causal": {"enabled": False},
        "file_sha256": dict(face), "target_files": sorted(face),
        "tests_face": dict(face), "instrumentable_lines": {},
        "arms": {"gut_full": {"test_to_lines": {}, "script_to_lines": {},
                              "tests": 0, "scripts": 0, "files": 0,
                              "pairs": 0, "function_pairs": 0,
                              "test_to_functions": {},
                              "script_to_functions": {},
                              # 基线 file 边：无边的生产文件在增量分类判
                              # prod_new（具名全量回退），有边才走增量。
                              "file_to_tests": {"prod.gd":
                                                ["tests/unit/test_a.gd::"
                                                 "test_a"]},
                              "file_to_scripts": {},
                              "line_pairs": 0, "script_line_pairs": 0,
                              "test_to_lines": {}, "script_to_lines": {},
                              "line_to_tests": {}}},
        "arms_state": {"gut_full": {"state": "valid", "bundles": 1,
                                    "pairs": 0, "probes_fired": 5,
                                    "vacuous": False}},
        "test_verdicts": {}, "notes": [],
        # C3-R19（P4 夹具同步）：契约认可的地图必须带 `feature_sha256`
        # 键（install_recipe 的 demo.feature 在基线）——缺键会被判具名
        # 全量重建，增量路由测试不再可达增量腿。
        "feature_sha256": _feature_sha_of(tmp_path),
    }


def _write_map(tmp_path: Path, doc: dict) -> None:
    cache = tmp_path / ".qa-cache"
    cache.mkdir(exist_ok=True)
    (cache / "attribution-map.json").write_text(json.dumps(doc),
                                                encoding="utf-8")


def test_drift_detection_classifies_changed_files(tmp_path):
    from godot_qa_toolkit.attrmap.map_fresh import _map_drift

    files = {"tests/unit/test_a.gd": "extends GutTest\n",
             "prod.gd": "extends Node\n"}
    (tmp_path / "tests" / "unit").mkdir(parents=True, exist_ok=True)
    (tmp_path / "tests" / "unit" / "test_a.gd").write_text(files[
        "tests/unit/test_a.gd"])
    (tmp_path / "prod.gd").write_text(files["prod.gd"])
    doc = _fresh_map(tmp_path, files)
    (tmp_path / "prod.gd").write_text("extends Node\n# changed\n")
    changed, drift = _map_drift(doc, str(tmp_path),
                                ["prod.gd", "tests/unit/test_a.gd"])
    assert "prod.gd" in changed
    assert all("tests/unit/test_a.gd" not in d for d in drift)


def test_prepare_missing_map_uses_ensure_map(tmp_path, monkeypatch):
    import godot_qa_toolkit.attrmap.verdict_source as vs
    from godot_qa_toolkit.attrmap import map_contract as _mc
    from godot_qa_toolkit.attrmap import ledger_entry as le

    calls = []
    def _spy_refresh(root, files=None, timeout_s=600, **kw):
        calls.append(("refresh", root, list(files or [])))
        return {"fresh": True, "already_fresh": False}

    monkeypatch.setattr(le, "refresh_ledger", _spy_refresh)
    monkeypatch.setattr("godot_qa_toolkit.attrmap.map_contract.view",
                        lambda r: "LEDGER_VIEW")
    monkeypatch.setattr(vs, "assert_map_fresh", lambda *a, **k: None)
    (tmp_path / "systems").mkdir(parents=True, exist_ok=True)
    (tmp_path / "systems" / "calc.gd").write_text("extends Node\n")
    out = _mc.prepare_map_for_baseline(str(tmp_path),
                                      ["tests/unit/test_a.gd"])
    assert out.endswith("ledger-v1")
    # B08-3a (b)：薄适配 prepare_map_for_baseline 的续新唯一入口已是原生
    # refresh_ledger（取代旧 ensure_map 分支）；断言调用恰一次且目标透传。
    assert len(calls) == 1 and calls[0][0] == "refresh"
    assert calls[0][2] == ["tests/unit/test_a.gd"]


def test_prepare_drift_uses_increment(tmp_path, monkeypatch):
    import godot_qa_toolkit.attrmap.verdict_source as vs
    from godot_qa_toolkit.attrmap import ledger_entry as le

    captured_files = []
    def _spy_refresh(root, files=None, timeout_s=600, **kw):
        captured_files.append(list(files or []))
        return {"fresh": True, "already_fresh": False}

    monkeypatch.setattr(le, "refresh_ledger", _spy_refresh)
    monkeypatch.setattr("godot_qa_toolkit.attrmap.map_contract.view",
                        lambda r: "LEDGER_VIEW")
    monkeypatch.setattr(vs, "assert_map_fresh", lambda *a, **k: None)
    from godot_qa_toolkit.attrmap import map_contract as _mc
    (tmp_path / "tests" / "unit").mkdir(parents=True, exist_ok=True)
    (tmp_path / "prod.gd").write_text("extends Node\n")
    out = _mc.prepare_map_for_baseline(str(tmp_path),
                                      ["prod.gd", "tests/unit/test_a.gd"])
    assert out.endswith("ledger-v1")
    # B08-3a (b)：门面不再自行判增量/全量分派旧腿，而把调用方给定目标集原样
    # 透传给原生续新单源（原生闭环内部按账本事实选增量/全量）。
    assert captured_files == [["prod.gd", "tests/unit/test_a.gd"]]


def test_prepare_recipe_mismatch_rebuilds(tmp_path, monkeypatch):
    from godot_qa_toolkit.attrmap import ledger_entry as le

    unlink_calls = []
    real_unlink = Path.unlink
    def spy_unlink(self, *a, **k):
        unlink_calls.append(str(self))
        return real_unlink(self, *a, **k)
    monkeypatch.setattr(Path, "unlink", spy_unlink)
    calls = []
    def _spy_refresh(root, files=None, timeout_s=600, **kw):
        calls.append(root)
        return {"fresh": True, "already_fresh": False}
    monkeypatch.setattr(le, "refresh_ledger", _spy_refresh)
    monkeypatch.setattr("godot_qa_toolkit.attrmap.map_contract.view",
                        lambda r: "LEDGER_VIEW")
    from godot_qa_toolkit.attrmap import map_contract as _mc
    _mc.prepare_map_for_baseline(str(tmp_path), ["tests/unit/test_a.gd"])
    # B08-3a (b)：原生闭环内部完成原子写与全量判定；门面前提「失败路径不
    # 先删旧图（attribution-map.json 字节不变）」断言逐字保留。
    assert len(calls) == 1
    assert not any("attribution-map.json" in u for u in unlink_calls), \
        "重建不得先删除旧图（旧图字节须在失败路径下不变）"


def test_prepare_still_inconsistent_fail_loud(tmp_path, monkeypatch):
    from godot_qa_toolkit.attrmap.verdict_source import BaselineSourceError
    from godot_qa_toolkit.attrmap.map_contract import prepare_map_for_baseline

    files = {"tests/unit/test_a.gd": "extends GutTest\n"}
    (tmp_path / "tests" / "unit").mkdir(parents=True, exist_ok=True)
    (tmp_path / "tests" / "unit" / "test_a.gd").write_text(files[
        "tests/unit/test_a.gd"])
    doc = _fresh_map(tmp_path, files)
    doc["tests_face"]["tests/unit/test_a.gd"] = "deadbeef"
    _write_map(tmp_path, doc)
    # C3 契约：续新后复检仍 stale → MapContractError 具名（旧图字节不变）；
    # BaselineSourceError（§SPEC-021 老形态）同样保留为合法具名出口。
    with pytest.raises((MapContractError, BaselineSourceError)) as ei:
        prepare_map_for_baseline(str(tmp_path), ["tests/unit/test_a.gd"])
    assert ("still stale" in str(ei.value) or "prepare renewal" in
            str(ei.value) or "still inconsistent" in str(ei.value))


def test_p1_gate_map_blocker_auto_continues_under_map_source(
        tmp_path, monkeypatch):
    """§SPEC-021：map 源下 attribution_map_missing_or_stale 不再阻断
    （prepare 自动续新接管）；其他 P1 仍阻断。"""
    import godot_qa_toolkit.cli as cli

    args = type("A", (), {})()
    args.dry_run = False
    args.auto_prepare = False
    args.select_mode = "line"
    args.tests = None
    args.files = ["systems/calc.gd"]
    args.project_root = str(tmp_path)
    args.attribution_map = None
    plan = {"problems": [
        {"level": "P1", "severity": "warning",
         "code": "attribution_map_missing_or_stale",
         "auto_prepare_covered": True,
         "evidence": {"present": False, "fresh": False, "reason": "x"}},
    ]}
    monkeypatch.setenv("GQT_MUTATION_BASELINE_SOURCE", "map")
    rc = cli._p1_prepare_gate(args, plan)
    assert rc is None, "map 阻断项在 map 源下必须自动续新放行"


def test_p1_gate_other_blockers_still_block_under_map_source(
        tmp_path, monkeypatch):
    import godot_qa_toolkit.cli as cli

    args = type("A", (), {})()
    args.dry_run = False
    args.auto_prepare = False
    args.select_mode = "line"
    args.tests = None
    args.files = ["systems/calc.gd"]
    args.project_root = str(tmp_path)
    args.attribution_map = None
    # 目标文件必须真实存在（gate 的目标存在性校验先于阻断 emit）
    (tmp_path / "systems").mkdir(parents=True, exist_ok=True)
    (tmp_path / "systems" / "calc.gd").write_text("extends Node\n",
                                                  encoding="utf-8")
    plan = {"problems": [
        {"level": "P1", "severity": "warning",
         "code": "gutconfig_missing",
         "auto_prepare_covered": False,
         "evidence": {}},
    ]}
    monkeypatch.setenv("GQT_MUTATION_BASELINE_SOURCE", "map")
    rc = cli._p1_prepare_gate(args, plan)
    assert rc is not None, "非 map 阻断项仍按既有契约阻断"
