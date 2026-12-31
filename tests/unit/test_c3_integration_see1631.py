"""SEE-1631 C3 步③：mutation 接入行为判据（§SPEC-032 判据④⑤）。"""


from __future__ import annotations
from godot_qa_toolkit.attrmap import map_build as amb, map_source as ams

import json

import pytest


import os
from pathlib import Path


# C3-R8 退回3：进程内 CLI 调用会把 GQT_* 开关写进 os.environ 不恢复
# （FAIL_ON_RED / CHECK_BASELINE / INTOLERANT / AUTO_PREPARE）——同批
# 先跑的测试会把这些泄漏值带给本模块，使结果依赖
# 批内顺序。逐测试剔除（conftest 自有键由 conftest 的 autouse 管理）。
_PROCESS_LEAKED_GQT_SWITCHES = (
    "GQT_MEASUREMENT_FAIL_ON_RED_BASELINE",
    "GQT_MUTATION_CHECK_BASELINE",
    "GQT_MEASUREMENT_INTOLERANT_TESTS",
    "GQT_MUTATION_AUTO_PREPARE",
)


@pytest.fixture(autouse=True)
def _scrub_process_leaked_gqt_switches(monkeypatch):
    for _key in _PROCESS_LEAKED_GQT_SWITCHES:
        monkeypatch.delenv(_key, raising=False)


def test_run_side_resolve_selection_zero_renewal(monkeypatch, tmp_path):
    """SEE-1771 r5 §SPEC-002：run 侧零续新由结构保证——resolve_selection
    签名不再有 renew 形参，ownership 链零续新入口。"""
    import inspect
    from godot_qa_toolkit.mutation import truth_select as ts
    sig = inspect.signature(ts.resolve_selection)
    assert "renew" not in sig.parameters, "选面入口不得再有续新开关"


def test_plan_map_section_calls_status(monkeypatch, tmp_path):
    """plan 的 map 段改调契约 status（不进 resolve/preview 旧路径）。"""
    from godot_qa_toolkit.mutation import plancheck
    from pathlib import Path

    called = {"status": 0, "preview": 0}

    def fake_status(root, files=None):
        called["status"] += 1
        return {"present": False, "fresh": False,
                "factors": ["no attribution map"],
                "would_refresh": "create", "scope": ["missing"],
                "last_cost": "unknown"}
    from godot_qa_toolkit.attrmap import map_contract as _mcp
    monkeypatch.setattr(_mcp, "status", fake_status)
    # P3c（r2.5）：map_preview_state 迁 map_status 只读层（断
    # map_source→map_contract 回接），preview 打桩点随迁。
    import godot_qa_toolkit.attrmap.map_status as _msp
    monkeypatch.setattr(_msp, "map_preview_state",
                        lambda r, t: called.__setitem__(
                            "preview", called["preview"] + 1) or {})
    probs = plancheck._map_problem(Path(tmp_path), str(tmp_path / "c.gd"))
    assert called["status"] == 1 and called["preview"] == 0
    codes = [p["code"] for p in probs]
    assert "attribution_map_missing_or_stale" in codes
    ev = probs[0]["evidence"]
    assert ev["would_refresh"] == "create"


def test_refresh_lock_recheck_merges(monkeypatch, tmp_path):
    """SEE-1771 r5：锁内新鲜度复检语义收敛 refresh 阶梯单链——stale 图
    经 refresh 锁内复检仍 stale → 走续新阶梯（唯一执行链），选面侧零
    续新入口。"""
    from godot_qa_toolkit.attrmap import map_contract as mc
    calls = {"renewal": 0}
    monkeypatch.setattr(mc, "_renewal_ladder",
                        lambda *a, **k: calls.__setitem__(
                            "renewal", calls["renewal"] + 1))
    import godot_qa_toolkit.map_errors as _me
    MapContractError = _me.MapContractError
    def stub_build_missing(*a, **k):
        calls["renewal"] += 1
        raise MapContractError("build-missing stub stop")
    # _prepare_build_missing 由 _refresh_locked 函数级导入自 verdict_source——
    # 源模块打桩即可拦截
    monkeypatch.setattr("godot_qa_toolkit.attrmap.verdict_source."
                        "_prepare_build_missing", stub_build_missing)
    with pytest.raises(MapContractError, match="build-missing stub stop"):
        mc.refresh(str(tmp_path), [])
    assert calls["renewal"] == 1, "无图 → 唯一续新链恰一入口"






def test_d14_gherkin_leg_executions_flow():
    """D14：真实增量路径 gherkin 腿执行账（failing_tests /
    failing_scenarios）流入 verdict 合成——不再整腿保守红（最小夹具：
    真实编译命名 + 真实解析链派生的腿账注入真实合并函数；腿端回写由
    run_gherkin_increment_leg 常驻测试覆盖。C3-R27/D3：判定按
    failing_tests——与身份段同一命名空间（编译测试名）逐名）。"""
    from godot_qa_toolkit.measurement.increment import _merged_test_verdicts
    from tests.unit.gherkin_verdict_fixtures import (
        FAIL_SCENARIO,
        FEATURE,
        PASS_SCENARIO,
        _ident_of,
        _leg_account,
        _test_name,
    )

    baseline = {"test_verdicts": {
        _ident_of(_test_name(PASS_SCENARIO)): {"verdict": "green"},
        _ident_of(_test_name(FAIL_SCENARIO)): {"verdict": "green"},
    }}
    # 真实腿账形态：run_gherkin_increment_leg 写 failing_tests（编译测试
    # 名，截断前提取）并回写 failing_scenarios（scenario 名，桥映射）
    fresh = {"executions": [_leg_account([FAIL_SCENARIO], [PASS_SCENARIO])]}
    merged = _merged_test_verdicts(
        baseline, [], rerun_scripts=set(), dropped_scripts=set(),
        removed_rels=set(), fresh_gherkin=fresh,
        gherkin_rerun={FEATURE}, gherkin_dropped=set())
    assert merged[_ident_of(_test_name(FAIL_SCENARIO))]["verdict"] == "red"
    assert merged[_ident_of(_test_name(PASS_SCENARIO))] == {"verdict": "green"}


def test_d15_explicit_stale_run_side_zero_renewal(tmp_path, monkeypatch):
    """SEE-1771 r5 §SPEC-002：D15 的「消费入口自刷」语义已由 refresh
    阶梯唯一承担——run 侧 resolve_selection 遇 stale 只回终态，零续新
    入口（renew 链在选面侧结构性移除）。"""
    import json as _json
    from godot_qa_toolkit.mutation import truth_select as ts

    (tmp_path / ".qa-cache").mkdir(exist_ok=True)
    doc = {"schema_version": "test-attribution/7",
           "recipe_hash_pristine": "old", "file_sha256": {"calc.gd": "x"},
           "tests_face": {"tests/unit/test_a.gd": "old"},
           "arms_state": {"gut_full": {"state": "valid"}},
           "arms": {"gut_full": {}}, "test_verdicts": {}}
    (tmp_path / ".qa-cache" / "attribution-map.json").write_text(
        _json.dumps(doc))
    calls = {"refresh": 0}
    from godot_qa_toolkit.attrmap import map_contract as mc
    monkeypatch.setattr(mc, "refresh",
                        lambda *a, **k: calls.__setitem__(
                            "refresh", calls["refresh"] + 1) or {})
    sel = ts.resolve_selection(str(tmp_path),
                               str(tmp_path / "calc.gd"),
                               strict=False)
    assert calls["refresh"] == 0, "run 侧选面零续新（refresh 只在 prepare）"
    assert sel.get("source") != "runtime_mapping", "stale 图不作真值"




def test_f1_universe_exact_four_configs(tmp_path):
    """F1 四种配置：ensure_generate 的建图目标 = 范围规则 production
    .gd 逐项相等（纯函数级——直接调 _ensure_generate 的 targets 推导）。"""
    root = tmp_path / "proj"
    (root / "systems").mkdir(parents=True)
    (root / "top.gd").write_text("extends Node\n")
    for n in "abc":
        (root / "systems" / f"{n}.gd").write_text("extends Node\n")
    (root / "addons" / "gut").mkdir(parents=True)
    (root / "addons" / "gut" / "t.gd").write_text("extends Node\n")
    (root / "tests" / "unit").mkdir(parents=True)
    (root / "tests" / "unit" / "test_a.gd").write_text("extends GutTest\n")
    (root / ".gutconfig.json").write_text(json.dumps(
        {"dirs": ["res://tests/unit"], "include_subdirs": True,
         "prefix": "test_"}))

    from godot_qa_toolkit.measurement.classify import discover_scope
    from godot_qa_toolkit.attrmap.map_build import _ensure_targets_exact

    def universe(rules):
        (root / ".gqt-scope.json").write_text(json.dumps(rules))
        return [p.removeprefix("res://")
                for p in discover_scope(root)["gd"]]

    # A：include 目录 systems + exclude 单文件 systems/b.gd
    got = universe({"production": {
        "include": [{"kind": "dir", "value": "systems"}],
        "exclude": [{"kind": "file", "value": "systems/b.gd",
                     "reason": "dead"}]}})
    # F1 判据：ensure 目标清单 = production 宇宙逐项相等（绝对路径化）
    exact = _ensure_targets_exact([str(root / rel) for rel in got])
    assert exact == [str(root / rel) for rel in sorted(got)]
    # B：include 类型 *.gd + exclude addons、tests
    got = universe({"production": {
        "include": [{"kind": "ext", "value": "*.gd"}],
        "exclude": [{"kind": "dir", "value": "addons", "reason": "a"},
                    {"kind": "dir", "value": "tests", "reason": "t"}]}})
    assert "top.gd" in got and "systems/a.gd" in got
    assert not any(v.startswith("addons/") for v in got)
    # C：include 单个根级文件 top.gd
    got = universe({"production": {
        "include": [{"kind": "file", "value": "top.gd"}]}})
    assert got == ["top.gd"]
    # D：include systems 两个目录形态（KOL 形态——纯函数级以 systems
    # 单目录为代表；D12 真路径测试已断言 target_files == universe）
    got = universe({"production": {
        "include": [{"kind": "dir", "value": "systems"},
                    {"kind": "ext", "value": "*.gd"}]}})
    assert "top.gd" in got


def test_f4_default_map_unreadable_named_json(tmp_path, monkeypatch, capsys):
    """F4：默认 map 不可读（坏 JSON）→ CLI 全链具名 JSON、零 traceback。"""
    (tmp_path / "project.godot").write_text("config_version=5\n")
    (tmp_path / "calc.gd").write_text(
        "extends RefCounted\nfunc f(a):\n\treturn a\n")
    (tmp_path / "tests" / "unit").mkdir(parents=True)
    (tmp_path / "tests" / "unit" / "test_a.gd").write_text(
        "extends GutTest\nfunc test_a():\n\tpass\n")
    (tmp_path / ".gutconfig.json").write_text(json.dumps(
        {"dirs": ["res://tests/unit"], "include_subdirs": True,
         "prefix": "test_"}))
    from tests.unit.attribution_fixtures import install_recipe
    from tests.unit.gherkin_fixtures import ensure_addon_metadata
    install_recipe(tmp_path)
    ensure_addon_metadata(tmp_path)
    map_file = tmp_path / ".qa-cache" / "attribution-map.json"
    map_file.parent.mkdir(parents=True, exist_ok=True)
    map_file.write_text("{ not a map", encoding="utf-8")
    monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
    monkeypatch.delenv("GQT_MUTATION_BASELINE_SOURCE", raising=False)
    from godot_qa_toolkit import cli as cli_mod
    from godot_qa_toolkit.attrmap import map_contract as mc

    def fake_rm(root, targets, recipe, *, attribution_out, **_kw):
        doc = {"schema_version": "test-attribution/7",
               "report_recipe_hash": "r", "recipe_hash_pristine":
               mc.__dict__.get("_x", None) or None,
               "project_root": str(root), "identity": "i",
               "causal": {"enabled": False},
               "file_sha256": {Path(t).name: "x" for t in targets},
               "target_files": [Path(t).name for t in targets],
               "tests_face": {}, "instrumentable_lines": {},
               "arms": {"gut_full": {"test_to_lines": {}}},
               "arms_state": {"gut_full": {"state": "valid",
                                           "bundles": 1, "pairs": 2,
                                           "probes_fired": 2,
                                           "vacuous": False}},
               "test_verdicts": {}}
        Path(attribution_out).write_text(json.dumps(doc))
        return None
    import godot_qa_toolkit.measurement.orchestrator as orch_mod
    monkeypatch.setattr(orch_mod, "run_measurement", fake_rm)
    from godot_qa_toolkit import projectroot as pr_mod
    monkeypatch.setattr(pr_mod, "ensure_import_cache",
                        lambda project_root, **_kw: None)
    args = cli_mod.build_parser().parse_args([
        "mutation", str(tmp_path / "calc.gd"),
        "--project-root", str(tmp_path),
        "--budget", "2", "--auto-prepare"])
    rc = cli_mod.cmd_mutation(args)
    captured = capsys.readouterr()
    assert "Traceback" not in captured.err, "零 traceback"
    assert rc in (0, 1, 2)
    if captured.out.strip():
        payload = json.loads(captured.out)
        assert payload.get("tool") == "mutation"
        # 具名形态：要么 map 不可用重建成功，要么具名 JSON 失败——不得裸异常
        summary = payload.get("summary") or {}
        assert payload.get("ok") in (True, False)
        if payload.get("ok") is False:
            assert summary.get("error") or payload.get("failures")


def test_r2_mapview_violation_named_json(tmp_path, monkeypatch, capsys):
    """C3-R2 项1：MapView 构造期断言（§SPEC-015 invalid 臂边保留）触发时，
    CLI 全链输出具名 JSON、零 traceback。"""
    (tmp_path / "project.godot").write_text("config_version=5\n")
    (tmp_path / "calc.gd").write_text("extends Node\nfunc f(a):\n\treturn a\n")
    (tmp_path / "tests" / "unit").mkdir(parents=True)
    (tmp_path / "tests" / "unit" / "test_a.gd").write_text(
        "extends GutTest\nfunc test_a():\n\tpass\n")
    (tmp_path / ".gutconfig.json").write_text(json.dumps(
        {"dirs": ["res://tests/unit"], "include_subdirs": True,
         "prefix": "test_"}))
    from tests.unit.attribution_fixtures import install_recipe
    from tests.unit.gherkin_fixtures import ensure_addon_metadata
    install_recipe(tmp_path)
    ensure_addon_metadata(tmp_path)
    map_file = tmp_path / ".qa-cache" / "attribution-map.json"
    map_file.parent.mkdir(parents=True, exist_ok=True)
    # otherwise-fresh map，但保留 invalid gherkin 臂的边（§SPEC-015 拦截面）
    doc = {"schema_version": "test-attribution/7",
           "recipe_hash_pristine": None,
           "project_root": str(tmp_path),
           "file_sha256": {"calc.gd": "x"},
           "target_files": ["calc.gd"],
           "tests_face": {"tests/unit/test_a.gd": "x"},
           "arms": {"gut_full": {"test_to_lines": {}},
                    "gherkin": {"test_to_lines": {"x": {}}}},
           "arms_state": {"gut_full": {"state": "valid", "bundles": 1,
                                       "pairs": 1, "probes_fired": 1,
                                       "vacuous": False},
                          "gherkin": {"state": "invalid"}},
           "instrumentable_lines": {"calc.gd": [1]},
           "test_verdicts": {}}
    map_file.write_text(json.dumps(doc), encoding="utf-8")
    monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
    from godot_qa_toolkit import cli as cli_mod
    from godot_qa_toolkit import projectroot as pr_mod
    monkeypatch.setattr(pr_mod, "ensure_import_cache",
                        lambda project_root, **_kw: None)
    args = cli_mod.build_parser().parse_args([
        "mutation", str(tmp_path / "calc.gd"),
        "--project-root", str(tmp_path),
        "--budget", "2", "--auto-prepare"])
    rc = cli_mod.cmd_mutation(args)
    captured = capsys.readouterr()
    assert "Traceback" not in captured.err, "零 traceback"
    assert captured.out.strip(), "stdout 必须有具名 JSON"
    payload = json.loads(captured.out)
    assert payload.get("ok") is False
    summary = payload.get("summary") or {}
    assert "§SPEC-015" in str(summary.get("error")) or payload.get(
        "failures"), "MapView 断言触发必须具名"
    assert rc in (1, 2)


def test_r2_refresh_still_stale_named_json(tmp_path, monkeypatch, capsys):
    """C3-R2 项1（续新后仍不新鲜形态）：refresh 装填后校验失败 → CLI
    具名 JSON、零 traceback。"""
    (tmp_path / "project.godot").write_text("config_version=5\n")
    (tmp_path / "calc.gd").write_text("extends Node\nfunc f(a):\n\treturn a\n")
    (tmp_path / "tests" / "unit").mkdir(parents=True)
    (tmp_path / "tests" / "unit" / "test_a.gd").write_text(
        "extends GutTest\nfunc test_a():\n\tpass\n")
    (tmp_path / ".gutconfig.json").write_text(json.dumps(
        {"dirs": ["res://tests/unit"], "include_subdirs": True,
         "prefix": "test_"}))
    map_file = tmp_path / ".qa-cache" / "attribution-map.json"
    map_file.parent.mkdir(parents=True, exist_ok=True)
    doc = {"schema_version": "test-attribution/7",
           "recipe_hash_pristine": "stale", "project_root": str(tmp_path),
           "file_sha256": {"calc.gd": "x"}, "target_files": ["calc.gd"],
           "tests_face": {}, "instrumentable_lines": {},
           "arms": {"gut_full": {"test_to_lines": {}}},
           "arms_state": {"gut_full": {"state": "valid", "bundles": 1,
                                       "pairs": 1, "probes_fired": 1,
                                       "vacuous": False}},
           "test_verdicts": {}}
    map_file.write_text(json.dumps(doc), encoding="utf-8")
    monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
    from godot_qa_toolkit import cli as cli_mod
    from godot_qa_toolkit.attrmap import verdict_source as vs

    def boom(root, files, timeout_s=600):
        from godot_qa_toolkit.map_errors import MapContractError
        raise MapContractError(
            "refresh still stale after renewal (old map bytes unchanged)")
    # refresh 内延迟 import verdict_source 符号——patch 源模块属性
    monkeypatch.setattr(vs, "_prepare_build_missing", boom)
    from godot_qa_toolkit import projectroot as pr_mod
    monkeypatch.setattr(pr_mod, "ensure_import_cache",
                        lambda project_root, **_kw: None)
    args = cli_mod.build_parser().parse_args([
        "mutation", str(tmp_path / "calc.gd"),
        "--project-root", str(tmp_path),
        "--budget", "2", "--auto-prepare"])
    rc = cli_mod.cmd_mutation(args)
    captured = capsys.readouterr()
    assert "Traceback" not in captured.err, "零 traceback"
    assert captured.out.strip(), "stdout 必须有具名 JSON"
    payload = json.loads(captured.out)
    assert payload.get("ok") is False
    assert rc in (1, 2)


def test_r2_backup_root_no_residue_on_refresh_failure(tmp_path, monkeypatch):
    """C3-R2 项2：refresh 失败（project.godot missing）→ 备份根无残留
    （创建处自清）；他进程刚建的目录不被误删。"""
    from godot_qa_toolkit.measurement.backup import _backup_base

    proj = tmp_path / "proj"
    proj.mkdir(parents=True)
    (proj / "calc.gd").write_text("extends Node\nfunc f(a):\n\treturn a\n")
    (proj / "tests" / "unit").mkdir(parents=True)
    (proj / "tests" / "unit" / "test_a.gd").write_text(
        "extends GutTest\nfunc test_a():\n\tpass\n")
    (proj / ".gutconfig.json").write_text(json.dumps(
        {"dirs": ["res://tests/unit"], "include_subdirs": True,
         "prefix": "test_"}))
    # 无 project.godot → refresh 阶梯内 run_measurement 具名失败
    from godot_qa_toolkit.attrmap.map_contract import refresh

    # SEE-1665：备份根随项目树（<root>/.qa-cache/gqt-canonical-backups-<uid>），
    # 0700 私有（_backup_base 的私有性校验会拒绝开放写位）
    base = _backup_base(proj)
    base.mkdir(parents=True, exist_ok=True, mode=0o700)
    other_dir = base / "other-process-dir"
    other_dir.mkdir(exist_ok=True)
    (other_dir / "started.json").write_text("{}")
    # L-AL 收窄：per-uid 共享备份根里，本 run 之前已存在的目录（他进程/
    # 他 run 残留）不属于本测断言面——只对「本次 run 新出现的空备份目录
    # 必须自清」断言，消除跨 run 脆断言。
    before = {p.name for p in base.iterdir() if p.is_dir()}
    try:
        refresh(str(proj), [str(proj / "calc.gd")], timeout_s=60)
        raised = False
    except Exception:
        raised = True
    assert raised, "缺 project.godot 的 refresh 必须具名失败"
    appeared = {p.name for p in base.iterdir() if p.is_dir()} - before
    # 本次 run 创建的空备份目录自清；他进程目录不被误删
    empty_left = [n for n in appeared
                  if not any((base / n).iterdir())]
    assert not empty_left, f"refresh 失败不得残留空备份目录: {empty_left}"
    assert other_dir.is_dir(), "他进程已存在的目录不得被误删"
    assert other_dir.is_dir(), "他进程目录不得被误删"
    # 测试自身清理他进程模拟目录（避免污染共享 TMPDIR 的后续断言）
    import shutil as _sh
    _sh.rmtree(other_dir, ignore_errors=True)


def _r2_project(tmp_path) -> "object":
    proj = tmp_path / "proj"
    proj.mkdir(parents=True, exist_ok=True)
    (proj / "project.godot").write_text("config_version=5\n")
    (proj / "calc.gd").write_text("extends Node\nfunc f(a):\n\treturn a\n")
    (proj / "tests" / "unit").mkdir(parents=True)
    (proj / "tests" / "unit" / "test_a.gd").write_text(
        'extends GutTest\nconst C = preload("res://calc.gd")\n'
        "func test_a():\n\tassert_eq(C.new().f(1), 1)\n")
    (proj / ".gutconfig.json").write_text(json.dumps(
        {"dirs": ["res://tests/unit"], "include_subdirs": True,
         "prefix": "test_"}))
    return proj


def test_r2_full_rebuild_failure_keeps_old_map(tmp_path, monkeypatch):
    """C3-R3 项2：全量重建中途失败 → 旧 map 字节不变（默认路径）。"""
    import hashlib as _hl

    from godot_qa_toolkit.attrmap import map_contract as mc

    proj = _r2_project(tmp_path)
    map_file = proj / ".qa-cache" / "attribution-map.json"
    map_file.parent.mkdir(parents=True, exist_ok=True)
    map_file.write_text('{"schema_version": "test-attribution/7"}',
                        encoding="utf-8")
    before = _hl.sha256(map_file.read_bytes()).hexdigest()
    monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
    monkeypatch.setattr(amb, "_ensure_generate",
                        lambda *a, **k: (_ for _ in ()).throw(
                            ams.MutationSelectionError(
                                "attribution_generate_failed: boom")))
    with pytest.raises(Exception):
        mc.prepare_map_for_baseline(str(proj), ["calc.gd"], timeout_s=60)
    assert map_file.is_file(), "旧 map 不得被销毁"
    assert _hl.sha256(map_file.read_bytes()).hexdigest() == before


def test_r2_increment_failure_keeps_old_map(tmp_path, monkeypatch):
    """C3-R3 项2：增量中途失败 → 旧 map 字节不变（默认路径）。"""
    import hashlib as _hl

    from godot_qa_toolkit.attrmap import map_contract as mc

    proj = _r2_project(tmp_path)
    map_file = proj / ".qa-cache" / "attribution-map.json"
    map_file.parent.mkdir(parents=True, exist_ok=True)
    map_file.write_text('{"schema_version": "test-attribution/7"}',
                        encoding="utf-8")
    before = _hl.sha256(map_file.read_bytes()).hexdigest()
    monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
    from godot_qa_toolkit.measurement import increment as _inc
    monkeypatch.setattr(_inc, "run_attribution_increment",
                        lambda *a, **k: (_ for _ in ()).throw(
                            _inc.IncrementError("increment failed: boom")))
    with pytest.raises(Exception):
        mc.prepare_map_for_baseline(str(proj), ["calc.gd"], timeout_s=60)
    assert map_file.is_file(), "旧 map 不得被销毁"
    assert _hl.sha256(map_file.read_bytes()).hexdigest() == before




def _r2_stale_invalid_arm_map(tmp_path):
    """构造 otherwise-fresh 但保留 invalid gherkin 臂边的 map（§SPEC-015
    视图断言触发面）。"""
    import hashlib as _hl

    proj = _r2_project(tmp_path)
    from tests.unit.attribution_fixtures import install_recipe
    from tests.unit.gherkin_fixtures import ensure_addon_metadata
    install_recipe(proj)
    ensure_addon_metadata(proj)
    from godot_qa_toolkit.attrmap.map_source import _fresh_recipe_hash
    map_file = proj / ".qa-cache" / "attribution-map.json"
    map_file.parent.mkdir(parents=True, exist_ok=True)
    doc = {"schema_version": "test-attribution/7",
           "recipe_hash_pristine": _fresh_recipe_hash(str(proj)),
           "project_root": str(proj),
           "file_sha256": {"calc.gd": _hl.sha256(
               (proj / "calc.gd").read_bytes()).hexdigest()},
           "target_files": ["calc.gd"],
           "tests_face": {"tests/unit/test_a.gd": _hl.sha256(
               (proj / "tests" / "unit" / "test_a.gd")
               .read_bytes()).hexdigest()},
           "arms": {"gut_full": {"test_to_lines": {}},
                    "gherkin": {"test_to_lines": {"x": {}}}},
           "arms_state": {"gut_full": {"state": "valid", "bundles": 1,
                                       "pairs": 1, "probes_fired": 1,
                                       "vacuous": False},
                          "gherkin": {"state": "invalid"}},
           "instrumentable_lines": {"calc.gd": [1]},
           "test_verdicts": {}}
    map_file.write_text(json.dumps(doc), encoding="utf-8")
    return proj, map_file
























