"""SEE-1656 C3-R33a（决策 27/28 落地）：契约与失败语义的常驻判据。

- §SPEC-046：分类缺口归位——(a) 新增非脚本生产内容 → `content_new` →
  `fallback: new_prod_file_fallback`；(b) 删除无测试触达的生产 `.gd` →
  `prod_removed` 增量；(c) 删除两臂不认识的路径 → 零副作用；
  (d) 真·归不了类（盘上非四类 / 项目根之外）→ `would_refresh="error"`、
  具名失败、零 Godot 进程、地图字节不变。
- §SPEC-047：GUT 增量腿「没跑成」= 续新作废（三种形态具名失败、不出
  判定行）；超时按名排除（`partial` + `excluded_tests`，旧行事实与判定
  原样继承）；跑成了但失败照旧逐名记红。
- §SPEC-048：两臂臂状态块同一张表——增量后 `arms_state.gut_full.pairs`
  = 合并后 `arms.gut_full.pairs`；两臂同输入同规则。
- §SPEC-049：O-1 坏地图按创建重建；O-6 feature 臂 invalid 时
  `map-update` ok=false / exit 1、写明臂/步骤/原因与地图已更新。
- F-22：全量路径无效 feature 臂的归属边与判定行不出场（真实
  `reconciliation_failed` 生产者形状，决策 19）。

身份、指纹、臂形态一律取自真实产物形状或其派生夹具工厂（决策 19）；
夹具基座 = `map_contract_fixtures`（c3r19 同源）。
"""


from __future__ import annotations

import json

import pytest

from tests.unit.map_contract_fixtures import (
    _fresh_doc,
    _make_project,
    _write_map,
)

MAP_REL = ".qa-cache/attribution-map.json"


def _proj_with_content_face(tmp_path):
    """夹具项目 + 与树一致的 `production_content_sha256`（真实指纹函数
    现算，决策 19）。"""
    from godot_qa_toolkit.measurement.attribution import \
        _production_content_fingerprint

    proj = _make_project(tmp_path)
    doc = _fresh_doc(proj)
    doc["production_content_sha256"] = _production_content_fingerprint(proj)
    return proj, doc


def _injected_recipe(proj):
    from godot_qa_toolkit.measurement.toolchain import inject_toolchain
    from godot_qa_toolkit.measurement.recipe import build_recipe

    recipe, error = build_recipe(proj)
    assert error is None, error
    return inject_toolchain(proj, dict(recipe))


def _classes(**over):
    out = {k: [] for k in (
        "test_changed", "test_new", "test_removed", "prod_changed",
        "prod_new", "prod_removed", "content_changed", "content_new",
        "content_removed", "feature_changed", "feature_new",
        "feature_removed", "unknown")}
    out.update(over)
    return out


def _increment_plan(proj, doc, changed):
    from godot_qa_toolkit.map_decision import build_increment_plan

    return build_increment_plan(proj, _injected_recipe(proj), doc,
                                list(changed), 0)


def _pipeline_baseline(proj, doc):
    """管线入口的基线形态（load_baseline 校验 arms.gut_full 边键在场）。"""
    out = json.loads(json.dumps(doc))
    gut = out.setdefault("arms", {}).setdefault("gut_full", {})
    gut.setdefault("test_to_files", {})
    gut.setdefault("test_to_functions", {})
    gut.setdefault("script_to_functions", {})
    return out


def _plan_of(proj, doc, changed):
    from godot_qa_toolkit.map_plan import FactorReport, decide

    inputs, extra = _increment_plan(proj, doc, changed)
    return decide(FactorReport(True, tuple(extra)), inputs), inputs


# ───────────────────────── §SPEC-046(a) ─────────────────────────

def test_spec046a_new_content_file_content_new_full_fallback(tmp_path):
    """新增非脚本生产内容（盘上、不在指纹）→ `content_new` → 两臂全量、
    原因 `new_prod_file_fallback`（2dcb752 上落 A-14
    `increment_not_eligible`）。"""
    proj, doc = _proj_with_content_face(tmp_path)
    (proj / "data").mkdir(exist_ok=True)
    (proj / "data" / "table.csv").write_text("k,v\n1,2\n", encoding="utf-8")
    plan, inputs = _plan_of(proj, doc, ["data/table.csv"])
    assert inputs.classes.get("content_new") == ["data/table.csv"], \
        inputs.classes
    assert plan.would_refresh == "full", plan.would_refresh
    assert plan.reason == "new_prod_file_fallback", plan.reason
    assert plan.gut.action == "full" and plan.feature.action == "full", plan


def test_spec046a_status_prediction_matches_plan(tmp_path):
    """`status` 的预言与计划一致（四入口一致的同源要求）。"""
    from godot_qa_toolkit.attrmap.map_contract import status

    proj, doc = _proj_with_content_face(tmp_path)
    _write_map(proj, doc)
    (proj / "data").mkdir(exist_ok=True)
    (proj / "data" / "table.csv").write_text("k,v\n1,2\n", encoding="utf-8")
    st = status(str(proj), [])
    assert st.get("would_refresh") == "full", st
    assert st.get("reason") == "new_prod_file_fallback", st


# ───────────────────────── §SPEC-046(b) ─────────────────────────

def test_spec046b_untested_prod_gd_delete_prod_removed_increment(tmp_path):
    """删除没有任何基线边的生产 `.gd`（在 file_sha256、无边、无 fid）→
    `prod_removed` 增量、零 GUT 进程（重跑面为空）；`status` 的预言与
    之一致（2dcb752 上落 A-14 两臂全量）。"""
    import hashlib

    from godot_qa_toolkit.attrmap.map_contract import status

    proj, doc = _proj_with_content_face(tmp_path)
    (proj / "untouched.gd").write_text("extends Node\n", encoding="utf-8")
    doc["file_sha256"]["untouched.gd"] = hashlib.sha256(
        (proj / "untouched.gd").read_bytes()).hexdigest()
    doc["target_files"] = sorted(doc["target_files"] + ["untouched.gd"])
    doc["instrumentable_lines"]["untouched.gd"] = [1]
    _write_map(proj, doc)
    (proj / "untouched.gd").unlink()
    plan, inputs = _plan_of(proj, doc, ["untouched.gd"])
    assert inputs.classes.get("prod_removed") == ["untouched.gd"], \
        inputs.classes
    assert inputs.gut_rerun == (), inputs.gut_rerun
    assert plan.gut.action == "keep", plan
    st = status(str(proj), [])
    assert st.get("fresh") is False and st.get("would_refresh") == \
        "increment", st


# ───────────────────────── §SPEC-046(c) ─────────────────────────

def test_spec046c_unknown_path_delete_zero_effect(tmp_path):
    """删除两臂都不认识的路径（不在盘上、不在任何指纹）→ 专用无副作用
    车道：不报错、零重跑、零剔除。L-K 收紧：断言走 `_
    increment_decision` 增量判定管线（分类 → 宇宙过滤 → hash 闸 →
    失效计算 → 重跑面），不是只测 classify 单函数。"""
    from godot_qa_toolkit.map_decision import _increment_decision
    from godot_qa_toolkit.measurement.increment import classify_changes

    proj, doc = _proj_with_content_face(tmp_path)
    classes = classify_changes(proj, ["ghost.gd"], doc)
    assert classes.get("untracked_removed") == ["ghost.gd"], classes
    assert classes.get("unknown") == [], classes
    recipe = {"recipe_hash": doc["report_recipe_hash"]}
    classes2, invalidation, rerun, reason = _increment_decision(
        proj, recipe, doc, ["ghost.gd"],
        since_full=0, calibration_every=5, rerun_full_face_ratio=0.5)
    assert classes2["untracked_removed"] == ["ghost.gd"], classes2
    assert rerun == set(), rerun
    assert invalidation["rerun"] == set(), invalidation
    assert invalidation["dropped"] == set(), invalidation
    assert reason == "incremental", reason


# ───────────────── 同类扫描（决策 15）：测试车道成员资格 ─────────────────
# R-1 复核（§SPEC-052）：本段原「qa_tests 成员资格」测试已撤——其基线是
# 手写形态（决策 19 违例），且该场景在真实地图不可达（`current_tests_
# face` 只扫 `tests/` 树，基线里不会有 `qa_tests/…` 键）。测试车道的
# 成员资格判据（GUT 会执行的脚本）及其对 `tests_face` 侧辅助脚本（mock
# / 辅助 / 探针 / CI）的处置，见 `test_spec052_test_lane_see1656.py`。

# ───────────────────────── §SPEC-046(d) ─────────────────────────

def test_spec046d_unclassifiable_named_error_no_executors(
        tmp_path, monkeypatch):
    """盘上非四类文件（显式 files 进变更面）→ `would_refresh="error"`、
    reason 同文含路径；`refresh` 具名失败、任何执行器不启动、地图字节
    不变。"""
    from godot_qa_toolkit.attrmap import map_contract as mc

    proj, doc = _proj_with_content_face(tmp_path)
    map_file = _write_map(proj, doc)
    stray = proj / "notes.xyz"
    stray.write_text("not production content\n", encoding="utf-8")
    before = map_file.read_bytes()

    st = mc.status(str(proj), [str(stray)])
    assert st.get("would_refresh") == "error", st
    assert st.get("reason", "").startswith("increment_not_eligible"), st
    assert "notes.xyz" in str(st.get("reason")), st

    def _boom(*_a, **_k):
        raise AssertionError("executor must not run for unclassifiable")

    from godot_qa_toolkit.attrmap import verdict_source as vs

    monkeypatch.setattr(vs, "_prepare_build_missing", _boom)
    monkeypatch.setattr(vs, "_prepare_full_rebuild", _boom)
    monkeypatch.setattr(vs, "_prepare_increment_renewal", _boom)
    with pytest.raises(mc.MapContractError) as ei:
        mc.refresh(str(proj), [str(stray)], timeout_s=10)
    assert "increment_not_eligible" in str(ei.value), ei.value
    assert map_file.read_bytes() == before, "map bytes changed on error path"


def test_spec046d_outside_root_path_named_error_not_crash(tmp_path):
    """项目根之外的显式路径 → 具名 `increment_not_eligible` 因素（不得
    ValueError 崩溃）。"""
    from godot_qa_toolkit.attrmap import map_contract as mc

    proj, doc = _proj_with_content_face(tmp_path)
    _write_map(proj, doc)
    outside = tmp_path / "outside.gd"
    outside.write_text("extends Node\n", encoding="utf-8")
    st = mc.status(str(proj), [str(outside)])
    assert st.get("would_refresh") == "error", st
    assert "increment_not_eligible" in str(st.get("factors")), st


# ───────────────────────── §SPEC-047 ─────────────────────────

def _rec_parse_error():
    from godot_qa_toolkit.measurement.increment_runner import \
        _execution_record

    out = ("Godot Engine v4.6.2.stable.official.\n"
           "Failed to load script res://tests/unit/test_a.gd with error "
           "\"Parse Error: Unexpected end of expression\".\n")
    return _execution_record("test_a.gd", 0, out)


def _rec_rc1_no_failing():
    from godot_qa_toolkit.measurement.increment_runner import \
        _execution_record

    return _execution_record(
        "test_b.gd", 1, "Godot Engine v4.6.2.stable.official.\n")


def test_spec047_not_run_shapes_partition():
    """「没跑成」三形态的分类：(i) 执行异常 / rc 缺失；(ii) rc≠0 且无
    失败名；(iii) rc=0 且零执行证据；超时单列。"""
    from godot_qa_toolkit.measurement.increment import \
        _partition_rerun_executions

    timeout_rec = {"script": "test_slow.gd", "rc": None, "out": "",
                   "error": "GUT timed out after 8s (args: ...)",
                   "error_kind": "timeout"}
    crash_rec = {"script": "test_c.gd", "rc": None, "out": "",
                 "error": "spawn failed", "error_kind": "error"}
    ran_rec = {"script": "test_ok.gd", "rc": 0, "out": "res://tests/x/test_ok.gd\n* test_pass\n", "error": None,
               "evidence": {"executed": ["res://tests/x/test_ok.gd"],
                            "pairs": [], "failing": []}}
    ran, timed_out, not_run = _partition_rerun_executions(
        [_rec_parse_error(), _rec_rc1_no_failing(), timeout_rec,
         crash_rec, ran_rec])
    assert ran == [ran_rec], ran
    assert timed_out == ["test_slow.gd"], timed_out
    shapes = {r["script"]: r["shape"] for r in not_run}
    assert shapes == {
        "test_a.gd": "zero_execution_evidence",
        "test_b.gd": "rc_nonzero_no_failing_names",
        "test_c.gd": "launch_or_rc_missing",
    }, shapes


def test_spec047_not_run_voids_renewal_no_verdict_rows(
        tmp_path, monkeypatch):
    """没跑成 → 增量续新作废：具名 `IncrementError`（臂 = gut_full、脚本、
    形态在场），产物不落盘，判定表不新增任何 red 行（地图字节不变）。"""
    import godot_qa_toolkit.measurement.increment as inc
    from godot_qa_toolkit.measurement.increment import IncrementError
    from godot_qa_toolkit.map_plan import ArmPlan, PlanInputs, \
        RefreshPlan

    proj, doc = _proj_with_content_face(tmp_path)
    doc = _pipeline_baseline(proj, doc)
    doc["test_verdicts"] = {
        "res://tests/unit/test_a.gd::test_a": {"verdict": "green"}}
    baseline_path = proj / "baseline.json"
    baseline_path.write_text(json.dumps(doc), encoding="utf-8")
    out_path = proj / "renewed.json"

    def _fake_arm(root, target_files, recipe, rerun, timeout_s, causal):
        return 0.0, {k: {} for k in (
            "test_to_files", "test_to_functions", "script_to_files",
            "script_to_functions", "test_to_lines", "script_to_lines")}, \
            [_rec_parse_error()], {}

    monkeypatch.setattr(inc, "_run_increment_arm", _fake_arm)
    plan = RefreshPlan(
        gut=ArmPlan("increment", rerun=("test_a.gd",)),
        feature=ArmPlan("keep"),
        inputs=PlanInputs(gut_rerun=("test_a.gd",), classes=_classes(),
                          since_full=0))
    with pytest.raises(IncrementError) as ei:
        inc._run_attribution_increment_locked(
            str(proj), [str(proj / "prod.gd")],
            {"recipe_hash": doc["report_recipe_hash"]}, baseline_path,
            [], out_path, timeout_s=60, plan=plan)
    msg = str(ei.value)
    assert "gut_full" in msg and "test_a.gd" in msg, msg
    assert not out_path.exists(), "voided renewal must not write the map"


def test_spec047_timeout_excluded_partial_command_success(
        tmp_path, monkeypatch):
    """超时 → 该脚本按名进 `arms_state.gut_full.excluded_tests`、
    `partial=true`；旧行事实与判定原样继承；其余照常、命令成功。"""
    import godot_qa_toolkit.measurement.increment as inc
    from godot_qa_toolkit.map_plan import ArmPlan, PlanInputs, \
        RefreshPlan

    proj, doc = _proj_with_content_face(tmp_path)
    doc = _pipeline_baseline(proj, doc)
    slow = "res://tests/unit/test_slow.gd::test_slow"
    ok = "res://tests/unit/test_a.gd::test_a"
    doc["test_verdicts"] = {slow: {"verdict": "red",
                                   "classification": "pre_existing",
                                   "script": slow.split("::")[0]},
                            ok: {"verdict": "green"}}
    baseline_path = proj / "baseline.json"
    baseline_path.write_text(json.dumps(doc), encoding="utf-8")
    out_path = proj / "renewed.json"

    def _fake_arm(root, target_files, recipe, rerun, timeout_s, causal):
        fresh = {k: {} for k in (
            "test_to_files", "test_to_functions", "script_to_files",
            "script_to_functions", "test_to_lines", "script_to_lines")}
        fresh["test_to_lines"] = {ok: {"prod.gd": [1]}}
        fresh["test_to_files"] = {ok: ["prod.gd"]}
        timeout_rec = {"script": "test_slow.gd", "rc": None, "out": "",
                       "error": "GUT timed out after 8s", "error_kind":
                       "timeout"}
        ran_rec = {"script": "test_a.gd", "rc": 0,
                   "out": "res://tests/unit/test_a.gd\n* test_a\n",
                   "error": None,
                   "evidence": {"executed": ["res://tests/unit/test_a.gd"],
                                "pairs": [], "failing": []}}
        return 0.0, fresh, [timeout_rec, ran_rec], {}

    def _fake_gherkin_section(*_a, **_k):
        inv = _a[5]
        return inv, set(), set(), None, [], 0.0, None, None, None

    monkeypatch.setattr(inc, "_run_increment_arm", _fake_arm)
    monkeypatch.setattr(inc, "_gherkin_renewal_section",
                        _fake_gherkin_section)
    plan = RefreshPlan(
        gut=ArmPlan("increment", rerun=("test_slow.gd", "test_a.gd")),
        feature=ArmPlan("keep"),
        inputs=PlanInputs(gut_rerun=("test_slow.gd", "test_a.gd"),
                          classes=_classes(), since_full=0))
    artifact = inc._run_attribution_increment_locked(
        str(proj), [str(proj / "prod.gd")],
        {"recipe_hash": doc["report_recipe_hash"]}, baseline_path,
        [], out_path, timeout_s=60, plan=plan)
    assert out_path.is_file(), artifact
    artifact = json.loads(out_path.read_text(encoding="utf-8"))
    gut_state = artifact["arms_state"]["gut_full"]
    assert gut_state.get("partial") is True, gut_state
    assert gut_state.get("excluded_tests") == ["test_slow.gd"], gut_state
    table = artifact["test_verdicts"]
    # 超时脚本：旧行判定原样继承（不得保守记红、不得改写）
    assert table[slow] == doc["test_verdicts"][slow], table[slow]
    # 跑成的脚本照常重算
    assert table[ok] == {"verdict": "green"}, table[ok]
    # §SPEC-048：增量后 gut 状态 pairs = 合并后 arms.gut_full.pairs
    assert gut_state["pairs"] == artifact["arms"]["gut_full"]["pairs"], \
        (gut_state, artifact["arms"]["gut_full"]["pairs"])


def test_spec047_strip_fresh_for_excluded():
    """超时脚本的 fresh 边不参与合并——旧行事实原样继承的结构前提。"""
    from godot_qa_toolkit.measurement.increment import \
        _strip_fresh_for_excluded

    fresh = {
        "test_to_files": {"res://tests/a/test_slow.gd::t1": ["p.gd"],
                          "res://tests/a/test_ok.gd::t2": ["p.gd"]},
        "test_to_functions": {}, "script_to_files": {},
        "script_to_functions": {},
        "test_to_lines": {"res://tests/a/test_slow.gd::t1": {"p.gd": [3]}},
        "script_to_lines": {}}
    out = _strip_fresh_for_excluded(fresh, {"test_slow.gd"})
    assert out["test_to_files"] == {
        "res://tests/a/test_ok.gd::t2": ["p.gd"]}, out
    assert out["test_to_lines"] == {}, out


# ───────────────────────── §SPEC-048 ─────────────────────────

def test_spec048_gut_state_pairs_track_merged_after_increment(tmp_path):
    """增量产物 `arms_state.gut_full.pairs` = 合并后
    `arms.gut_full.pairs`（2dcb752 上原样继承基线值）。"""
    from godot_qa_toolkit.measurement.increment import \
        _build_increment_artifact

    proj, doc = _proj_with_content_face(tmp_path)
    doc["arms_state"]["gut_full"] = {"state": "valid", "bundles": 2,
                                     "pairs": 5, "probes_fired": 7,
                                     "vacuous": False}
    merged = {"pairs": 3, "tests": 1, "scripts": 1, "files": 1,  # pin: implementation-behavior: merged 增量后配对状态合并结果 pairs 为 3 行对 2
              "function_pairs": 0, "line_pairs": 2, "script_line_pairs": 0}
    artifact = _build_increment_artifact(
        doc, merged, {"recipe_hash": "h"}, proj, _classes(), [],
        {"dropped": [], "sources": {}}, 0, 0.0)
    gut_state = artifact["arms_state"]["gut_full"]
    assert gut_state["pairs"] == 3, gut_state
    assert gut_state["pairs"] == artifact["arms"]["gut_full"]["pairs"]
    assert gut_state["bundles"] == 2 and gut_state["probes_fired"] == 7, \
        gut_state


def test_spec048_same_table_both_arms(tmp_path):
    """两臂同输入同规则：gut 臂经 `_assemble_arm_state`、gherkin 臂经其
    gherkin 入口 `_assemble_gherkin_arm_state`（各自真实装配入口，L-J
    收紧：不得同函数同输入自证恒真）——同键同值（缺键补 None），
    `pairs` 均按合并后行事实重算。"""
    from godot_qa_toolkit.measurement.attribution import (
        _assemble_arm_state,
        _assemble_gherkin_arm_state,
    )

    base = {"state": "valid", "bundles": 2, "pairs": 5, "probes_fired": 7}
    gut = _assemble_arm_state(dict(base), pairs=3)
    baseline_doc = {"arms_state": {"gherkin": dict(base)}}
    gh = _assemble_gherkin_arm_state(baseline_doc, {"pairs": 3})
    assert set(gh) == set(gut), (sorted(gut), sorted(gh))
    assert gh == gut, (gut, gh)
    assert gut["invalid_reason"] is None and gut["vacuous"] is None, gut
    assert gut["pairs"] == 3, gut
    assert "excluded_tests" in gut and "partial" in gut, gut


# ───────────────────────── §SPEC-049 O-1 ─────────────────────────

def test_spec049_o1_unreadable_map_rebuilds_as_create(tmp_path,
                                                      monkeypatch):
    """O-1：不可装载的地图（坏 JSON）→ `refresh` 按创建原子重建（不走
    具名拒绝）；重建失败路径由 ensure_map 的原子写承担。"""
    from godot_qa_toolkit.attrmap import map_contract as mc
    from godot_qa_toolkit.attrmap import verdict_source as vs

    proj, doc = _proj_with_content_face(tmp_path)
    map_file = _write_map(proj, doc)
    map_file.write_text("{not json", encoding="utf-8")
    calls = {"build": 0}

    def _fake_build_missing(root, files, timeout_s, *, reason=None,
                            **kwargs):
        calls["build"] += 1
        calls["reason"] = reason
        _write_map(proj, doc)
        return str(map_file)

    monkeypatch.setattr(vs, "_prepare_build_missing", _fake_build_missing)
    out = mc.refresh(str(proj), [], timeout_s=10)
    assert calls["build"] == 1, calls
    assert out.get("fresh") is True, out


# ───────────────────────── §SPEC-049 O-6 ─────────────────────────

def _invalid_feature_view(proj, doc):
    from godot_qa_toolkit.attrmap.map_contract import MapView

    invalid = dict(doc)
    invalid["arms_state"] = {**doc.get("arms_state"),
                             "gherkin": {"state": "invalid",
                                         "invalid_reason":
                                         "feature arm rebuild failed: "
                                         "GherkinRunError: validator "
                                         "preflight failed",
                                         "invalid_evidence": None,
                                         "partial": False,
                                         "excluded_tests": [],
                                         "bundles": 0, "pairs": 0,
                                         "probes_fired": 0,
                                         "vacuous": False}}
    return MapView(str(proj), invalid,
                   map_path=str(proj / MAP_REL))


def test_spec049_o6_map_update_reports_failure_on_invalid_feature_arm(
        tmp_path, monkeypatch, capsys):
    """O-6：本次产物 feature 臂 invalid → `map-update` ok=false、exit 1、
    summary 写明臂（gherkin）、步骤（invalid_reason）、原因与地图已更新；
    GUT 臂结果保留。"""
    import godot_qa_toolkit.cli as cli_mod
    from godot_qa_toolkit.attrmap import map_contract as mc

    proj, doc = _proj_with_content_face(tmp_path)
    _write_map(proj, doc)
    view = _invalid_feature_view(proj, doc)

    monkeypatch.setattr(mc, "status",
                        lambda root, files: {"would_refresh": "increment",
                                             "reason": None})
    monkeypatch.setattr(mc, "refresh",
                        lambda root, files, timeout_s, renew_budget_s=None,
                        **_kw:
                        {"fresh": True, "already_fresh": False,
                         "view": view})
    args = cli_mod.build_parser().parse_args(
        ["measure", "map-update", "--project-root", str(proj)])
    rc = cli_mod.cmd_measure_map_update(args)
    out = json.loads(capsys.readouterr().out)
    assert rc == 1 and out.get("ok") is False, (rc, out)
    s = out.get("summary") or {}
    assert s.get("invalid_arm") == "gherkin", s
    assert "validator preflight failed" in str(s.get("invalid_step")), s
    assert s.get("map_updated") is True, s
    assert "GUT" in str(s), s


def test_spec049_o6_already_fresh_output_unchanged(
        tmp_path, monkeypatch, capsys):
    """O-6 边界：地图已新鲜（本次 run 什么都没做）时即使臂 invalid 也
    不改输出——「本次产物」语义（O-6 报失败随本次续新/创建；already_
    fresh 的输出与既有契约逐字节相同）。"""
    import godot_qa_toolkit.cli as cli_mod
    from godot_qa_toolkit.attrmap import map_contract as mc

    proj, doc = _proj_with_content_face(tmp_path)
    _write_map(proj, doc)
    view = _invalid_feature_view(proj, doc)
    monkeypatch.setattr(mc, "status",
                        lambda root, files: {"would_refresh": None,
                                             "reason": None})
    monkeypatch.setattr(mc, "refresh",
                        lambda root, files, timeout_s, renew_budget_s=None,
                        **_kw:
                        {"fresh": True, "already_fresh": True,
                         "view": view})
    args = cli_mod.build_parser().parse_args(
        ["measure", "map-update", "--project-root", str(proj)])
    rc = cli_mod.cmd_measure_map_update(args)
    out = json.loads(capsys.readouterr().out)
    assert rc == 0 and out.get("ok") is True, (rc, out)
    s = out.get("summary") or {}
    assert "invalid_arm" not in s and "map_updated" not in s, s


def test_spec049_o6_valid_feature_arm_output_unchanged(
        tmp_path, monkeypatch, capsys):
    """O-6 反向：feature 臂 valid 时输出保持 2dcb752 形态（无 invalid
    键、ok=true）。"""
    import godot_qa_toolkit.cli as cli_mod
    from godot_qa_toolkit.attrmap import map_contract as mc
    from godot_qa_toolkit.attrmap.map_contract import MapView

    proj, doc = _proj_with_content_face(tmp_path)
    _write_map(proj, doc)
    view = MapView(str(proj), doc, map_path=str(proj / MAP_REL))
    monkeypatch.setattr(mc, "status",
                        lambda root, files: {"would_refresh": None,
                                             "reason": None})
    monkeypatch.setattr(mc, "refresh",
                        lambda root, files, timeout_s, renew_budget_s=None,
                        **_kw:
                        {"fresh": True, "already_fresh": True,
                         "view": view})
    args = cli_mod.build_parser().parse_args(
        ["measure", "map-update", "--project-root", str(proj)])
    rc = cli_mod.cmd_measure_map_update(args)
    out = json.loads(capsys.readouterr().out)
    assert rc == 0 and out.get("ok") is True, (rc, out)
    s = out.get("summary") or {}
    assert "invalid_arm" not in s and "invalid_step" not in s, s
    assert "map_updated" not in s, s


# ───────────────────────── F-22 ─────────────────────────

def _real_gut_arm_doc():
    from godot_qa_toolkit.measurement.arms import _arm_doc

    return _arm_doc(
        "gut_full", "uuid-g", 1.0, True, False, True, None, False,
        None, [], set(), [], set(), 1, None, None, False,
        {"test_to_lines": {"res://tests/unit/test_a.gd::test_a":
                           {"prod.gd": [1]}},
         "test_to_files": {"res://tests/unit/test_a.gd::test_a":
                           ["prod.gd"]}},
        {}, None, [], [])


def test_f22_invalid_feature_arm_writes_no_edges_or_rows(tmp_path):
    """F-22（真实 reconciliation_failed 生产者形状）：全量路径的产物不得
    给无效 feature 臂写归属边与判定行（§SPEC-015 同形）。"""
    from godot_qa_toolkit.measurement.arms import _arm_doc
    from godot_qa_toolkit.measurement.attribution import _attribution_section

    invalid_gherkin = _arm_doc(
        "gherkin", "uuid-h", 2.0, False, False, False,
        "reconciliation_failed", False, None, [], set(), [], set(), 1,
        None, None, False,
        {"test_to_lines": {"gherkin://feature/x::t": {"prod.gd": [3]}},
         "test_to_files": {"gherkin://feature/x::t": ["prod.gd"]}},
        {"a": {"sentinels": {"probes_fired": 5, "vacuous": False}}},
        None, [], [],
        invalid_evidence={"observed": 3, "new_failures": 2,
                          "keys": ["k1", "k2"]},
        timeout_excluded=[])
    arms = (_real_gut_arm_doc(), invalid_gherkin)
    out = tmp_path / "artifact.json"
    _attribution_section(
        True, arms, "h", tmp_path, str(out), causal=False,
        file_sha256={"prod.gd": "x"}, target_files=["prod.gd"],
        tests_face={})
    doc = json.loads(out.read_text(encoding="utf-8"))
    assert "gherkin" not in (doc.get("arms") or {}), sorted(doc["arms"])
    assert not [k for k in (doc.get("test_verdicts") or {})
                if str(k).startswith("gherkin://")], \
        sorted(doc.get("test_verdicts") or {})[:8]
    gh_state = (doc.get("arms_state") or {}).get("gherkin") or {}
    assert gh_state.get("state") == "invalid", gh_state
    assert gh_state.get("invalid_reason") == "reconciliation_failed", \
        gh_state
    # GUT 臂事实不受牵连
    assert "gut_full" in (doc.get("arms") or {}), sorted(doc["arms"])
    gut_rows = [k for k in (doc.get("test_verdicts") or {})
                if not str(k).startswith("gherkin://")]
    assert gut_rows, doc.get("test_verdicts")
