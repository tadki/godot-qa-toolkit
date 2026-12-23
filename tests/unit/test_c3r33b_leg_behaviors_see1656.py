"""SEE-1656 C3-R33b（腿的行为）：§SPEC-050 / 051 / 054 / 055 + 顺手项。

- §SPEC-050：不插桩对照进两条增量腿——feature 增量腿按红 feature 逐个
  对照；GUT 增量腿对「基线绿、本轮红」的脚本多跑一次不插桩 GUT。对照
  绿 → `suspected_intolerant` + 声明草稿；对照红 → 保持红、分类沿基线；
  对照跑不出来 → 保持红 + 具名披露；没有新红零额外进程。
- §SPEC-051：轮数旋钮（默认 1 遍；自适应 → 连续两遍命中并集不增长停、
  上限参数）与临时目录强制删除（正常删 → 恢复写位强删 → 仍失败具名报）。
- §SPEC-054：feature 臂全量路径在引擎零输出时不得 valid（真实管线）。
- §SPEC-055：显式传入、内容未变且已在指纹的文件不进变更面。
- 顺手项：L-R（测试车道 `.gd` 限定）、L-P（超时判别旧文本分支清理）、
  L-Q（坏地图重建 stderr 对准原因）、L-A2（失败全量重建文案对准臂门原因）。

身份与产物形态取自真实建图产物或其派生的夹具工厂（决策 19）。
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import godot_qa_toolkit.measurement.shadowio as shadowio

import pytest

MAP_REL = ".qa-cache/attribution-map.json"


# ═══════════════════ §SPEC-055：显式传入的内容未变文件 ═══════════════════

def _proj_with_content_face(tmp_path):
    from godot_qa_toolkit.measurement.attribution import \
        _production_content_fingerprint
    from tests.unit.map_contract_fixtures import _fresh_doc, _make_project

    proj = _make_project(tmp_path)
    (proj / "data").mkdir(exist_ok=True)
    (proj / "data" / "table.csv").write_text("k,v\n1,2\n", encoding="utf-8")
    doc = _fresh_doc(proj)
    doc["production_content_sha256"] = _production_content_fingerprint(proj)
    return proj, doc


def test_spec055_explicit_unchanged_content_file_stays_fresh(tmp_path):
    """显式传入、内容未变、已在指纹的非脚本文件 → 不进变更面（现状为
    `content_new` + 全量回退，`8250775` 上本测红）。"""
    from tests.unit.map_contract_fixtures import _write_map
    from godot_qa_toolkit.attrmap.map_contract import status

    proj, doc = _proj_with_content_face(tmp_path)
    _write_map(proj, doc)
    st = status(str(proj), ["data/table.csv"])
    assert st.get("fresh") is True, st
    assert st.get("would_refresh") is None, st


def test_spec055_explicit_unchanged_test_script_stays_fresh(tmp_path):
    """显式传入、内容未变的 tests_face 脚本 → 不误触发重跑。"""
    from tests.unit.map_contract_fixtures import _write_map
    from godot_qa_toolkit.attrmap.map_contract import status

    proj, doc = _proj_with_content_face(tmp_path)
    _write_map(proj, doc)
    st = status(str(proj), ["tests/unit/test_a.gd"])
    assert st.get("fresh") is True, st


def test_spec055_explicit_unchanged_feature_stays_fresh(tmp_path):
    """显式传入、内容未变的 feature 文件 → 不误触发 feature 腿。"""
    from tests.unit.map_contract_fixtures import _write_map
    from godot_qa_toolkit.attrmap.map_contract import status

    proj, doc = _proj_with_content_face(tmp_path)
    _write_map(proj, doc)
    st = status(str(proj), ["addons/gqt_gherkin/features/demo.feature"])
    assert st.get("fresh") is True, st


def test_spec055_explicit_changed_file_still_drifts(tmp_path):
    """显式传入且内容确有变化 → 照常进变更面（不误放绿）。"""
    from tests.unit.map_contract_fixtures import _write_map
    from godot_qa_toolkit.attrmap.map_contract import status

    proj, doc = _proj_with_content_face(tmp_path)
    _write_map(proj, doc)
    (proj / "data" / "table.csv").write_text("k,v\n1,3\n", encoding="utf-8")
    st = status(str(proj), ["data/table.csv"])
    assert st.get("fresh") is False, st


# ═══════════════════ 顺手项 L-R：测试车道 `.gd` 限定 ═══════════════════

def test_lr_gut_dir_test_prefixed_non_script_not_test_lane(tmp_path):
    """gut 目录下 `test_` 开头的非 `.gd` 文件不得被判成测试、进重跑面
    （`8250775` 上 `_is_gut_executed` 不看后缀，本测红）。"""
    from godot_qa_toolkit.measurement.increment import classify_changes

    proj, doc = _proj_with_content_face(tmp_path)
    (proj / "tests" / "unit" / "test_x.tscn").write_text(
        "[gd_scene]\n", encoding="utf-8")
    classes = classify_changes(proj, ["tests/unit/test_x.tscn"], doc)
    assert classes.get("test_changed") == [], classes
    assert classes.get("test_new") == [], classes


# ═══════════════════ 顺手项 L-P：超时判别旧文本分支清理 ═══════════════════

def test_lp_error_text_without_kind_is_not_timeout():
    """`error_kind` 缺席时不得按 `timed out` 文本判超时（产品内无生产者，
    旧分支清理后 → 落入「没跑成」形态 i）。"""
    from godot_qa_toolkit.measurement.increment import \
        _partition_rerun_executions

    rec = {"script": "t.gd", "rc": None, "out": "",
           "error": "GUT timed out after 5s"}
    ran, timed_out, not_run = _partition_rerun_executions([rec])
    assert timed_out == [], timed_out
    assert len(not_run) == 1 and not_run[0]["shape"] == \
        "launch_or_rc_missing", not_run


# ═══════════════════ §SPEC-051：轮数旋钮 ═══════════════════

def test_spec051_rep_plan_default_one():
    """默认（自适应关）→ 只跑一遍；上限参数只在自适应开时生效。"""
    from godot_qa_toolkit.measurement.arms import _gherkin_rep_plan

    assert _gherkin_rep_plan(3, adaptive=False, has_gherkin=True) == 1
    assert _gherkin_rep_plan(3, adaptive=True, has_gherkin=True) == 3
    assert _gherkin_rep_plan(0, adaptive=True, has_gherkin=True) == 1
    assert _gherkin_rep_plan(3, adaptive=True, has_gherkin=False) == 1


def _stub_shard_env(monkeypatch, hits_by_round):
    """stub `_orch("_run_one_gut")` 与 `_orch("_read_hits_merged")`：
    按轮次返回配置的命中集合。"""
    import godot_qa_toolkit.measurement.orchestrator as orch

    state = {"round": 0}

    class _R:
        returncode = 0
        stdout = ""
        stderr = ""

    def _fake_run_one(*_a, **_k):
        return _R(), 0.0

    def _fake_read_hits(root, run_uuid, rel, manifest, xdgs, consume=False):
        idx = min(state["round"], len(hits_by_round) - 1)
        state["round"] += 1
        return set(hits_by_round[idx]), len(hits_by_round[idx])

    monkeypatch.setattr(shadowio, "_run_one_gut", _fake_run_one)
    monkeypatch.setattr(shadowio, "_read_hits_merged", _fake_read_hits)
    return state


def test_spec051_adaptive_two_round_stop(tmp_path, monkeypatch):
    """自适应：命中并集连续两遍不增长即停——命中在第 1、2 轮增长，第
    3、4 轮不变 → 跑满 4 遍后跳出（旧「一遍不增长即停」只会跑 3 遍，
    本判据区分两种语义）。"""
    from godot_qa_toolkit.measurement.arms import _shard_run_reps

    state = _stub_shard_env(monkeypatch, [{1}, {1, 2}, {1, 2}, {1, 2}])
    reps, _u = _shard_run_reps(
        tmp_path / "s", tmp_path / "shadow", [], "uuid", "gherkin", 0,
        reps=5, timeout_s=10, adaptive_reps=True, prev_union=None,
        sink_by_rel={"a.gd": "sink"}, manifest_by_rel={"a.gd": [1]},
        shard_log_dir=None, xdg_homes=[])
    assert len(reps) == 4, len(reps)


def test_spec051_adaptive_cap_truncates(tmp_path, monkeypatch):
    """自适应上限截断：命中每轮都增长 → 恰好跑满上限。"""
    from godot_qa_toolkit.measurement.arms import _shard_run_reps

    grow = [{1}, {1, 2}, {1, 2, 3}, {1, 2, 3, 4}, {1, 2, 3, 4, 5}]
    state = _stub_shard_env(monkeypatch, grow)
    reps, _u = _shard_run_reps(
        tmp_path / "s", tmp_path / "shadow", [], "uuid", "gherkin", 0,
        reps=3, timeout_s=10, adaptive_reps=True, prev_union=None,
        sink_by_rel={"a.gd": "sink"}, manifest_by_rel={"a.gd": [1]},
        shard_log_dir=None, xdg_homes=[])
    assert len(reps) == 3, len(reps)


def test_spec051_non_adaptive_single_round(tmp_path, monkeypatch):
    """非自适应：即使 reps>1 也只跑一遍（默认面）。"""
    from godot_qa_toolkit.measurement.arms import _shard_run_reps

    _stub_shard_env(monkeypatch, [{1}, {1, 2}])
    reps, _u = _shard_run_reps(
        tmp_path / "s", tmp_path / "shadow", [], "uuid", "gut_full", 0,
        reps=1, timeout_s=10, adaptive_reps=False, prev_union=None,
        sink_by_rel={}, manifest_by_rel={}, shard_log_dir=None,
        xdg_homes=[])
    assert len(reps) == 1, len(reps)


# ═══════════════════ §SPEC-051：临时目录强制删除 ═══════════════════

def test_spec051_force_rmtree_readonly_dir_removed(tmp_path):
    """只读目录（0555）→ 正常删失败 → 恢复写位后强删成功。"""
    from godot_qa_toolkit.measurement.shadowio import force_rmtree

    d = tmp_path / "ro"
    (d / "sub").mkdir(parents=True)
    (d / "sub" / "f.txt").write_text("x", encoding="utf-8")
    os.chmod(d / "sub", 0o555)
    os.chmod(d, 0o555)
    try:
        force_rmtree(d, "test readonly")
        assert not d.exists()
    finally:
        if d.exists():
            os.chmod(d, 0o700)


def test_spec051_force_rmtree_failure_named(tmp_path, monkeypatch, capsys):
    """强删仍失败 → 具名 stderr 报出（不静默、不抛）。"""
    import godot_qa_toolkit.measurement.shadowio as sh

    d = tmp_path / "stuck"
    d.mkdir()
    (d / "f").write_text("x", encoding="utf-8")

    def _boom(*_a, **_k):
        raise OSError("simulated stuck dir")

    monkeypatch.setattr(sh.shutil, "rmtree", _boom)
    sh.force_rmtree(d, "stuck context")
    err = capsys.readouterr().err
    assert "stuck context" in err and "cleanup failed" in err, err


# ═══════════════════ §SPEC-050：feature 增量腿对照 ═══════════════════

def test_spec050_gherkin_comparison_routes_suspected_intolerant():
    """feature 腿对照绿 → 该 feature 的红场景记 `suspected_intolerant`
    + 声明草稿；对照红 → 沿基线；跑不出来 → 保持红 + 具名披露。"""
    from godot_qa_toolkit.measurement.increment import _verdict_gherkin_rerun

    green_key, red_key, nokey = "feat_green", "feat_red", "feat_noev"
    idents = {f"gherkin://feature/{green_key}::t1": {"verdict": "green"},
              f"gherkin://feature/{red_key}::t1": {"verdict": "green"},
              f"gherkin://feature/{nokey}::t1": {"verdict": "green"}}
    fresh = {"executions": [{"rc": 1,
                             "failing_tests": ["t1"],
                             "executed_scripts": ["res://g.gd"]}]}
    comparison = {"green": {green_key}, "red": {red_key},
                  "no_evidence": {nokey}, "executions": []}
    out = _verdict_gherkin_rerun(
        idents, fresh, {green_key, red_key, nokey},
        comparison=comparison)
    assert idents[f"gherkin://feature/{green_key}::t1"]["classification"] == \
        "suspected_intolerant", idents
    assert idents[f"gherkin://feature/{red_key}::t1"]["classification"] != \
        "suspected_intolerant", idents
    assert idents[f"gherkin://feature/{nokey}::t1"]["verdict"] == "red"
    assert any(d.get("script") == f"gherkin://feature/{green_key}"
               for d in out["draft"]), out
    assert nokey in str(out.get("no_evidence")), out


# ═══════════════════ §SPEC-050：GUT 增量腿对照 ═══════════════════

def test_spec050_gut_uninstrumented_routing():
    """新红测试不插桩通过 → `suspected_intolerant`；其余保持原分类。"""
    from godot_qa_toolkit.measurement.increment_runner import \
        _apply_gut_uninstrumented

    merged = {
        "res://tests/unit/test_x.gd::test_intolerant":
            {"verdict": "red", "classification": "new"},
        "res://tests/unit/test_x.gd::test_really_red":
            {"verdict": "red", "classification": "new"},
        "res://tests/unit/test_x.gd::test_fine": {"verdict": "green"},
    }
    baseline = {"res://tests/unit/test_x.gd::test_fine":
                {"verdict": "green"}}
    comparison = {"test_x.gd": {"rc": 0,
                                "failing": ["test_really_red"],
                                "executed": ["res://tests/unit/test_x.gd"]}}
    out = _apply_gut_uninstrumented(merged, baseline, comparison)
    assert merged["res://tests/unit/test_x.gd::test_intolerant"][
        "classification"] == "suspected_intolerant"
    assert merged["res://tests/unit/test_x.gd::test_really_red"][
        "classification"] == "new"
    assert any("test_intolerant" in str(d) for d in out["draft"]), out


# ═══════════════════ §SPEC-054：N-6 真实管线 ═══════════════════

class _ZeroOutputGodot:
    """引擎零输出：所有 spawn 返回 rc=0、空 stdout（validator 同样回落
    rc=0 空输出——纯假管线，两种 pytest 形态可跑）。"""

    def __init__(self):
        import subprocess as _sp

        self.real_run = _sp.run

    VERDICT = ('{"ok": true, "supported_majors": [1]}')

    def __call__(self, *a, **k):
        argv_str = " ".join(str(x) for x in (a[0] if a else []))
        if "godot" not in argv_str:
            # find/cp 等辅助子命令透传真实实现（否则 shadow 取证 TypeError）
            return self.real_run(*a, **k)
        if "validator" in argv_str:
            # validator 预检：合法 verdict JSON（与真机 validator.gd 同构）
            class V:
                returncode = 0
                stdout = self.VERDICT
                stderr = ""
            return V()

        class R:
            returncode = 0
            stdout = ""
            stderr = ""
        return R()


def test_spec054_gherkin_zero_output_arm_not_valid(tmp_path, monkeypatch):
    """真实管线（feature 臂全量路径）：引擎零输出（一条测试都没跑）→
    feature 臂不得落成 `valid`（§SPEC-054 现状钉：R-3 取证不可达——对账
    R2 在零输出且 feature 非空时先判 `reconciliation_failed`，无需零证据
    门；本测把该现状钉成常驻判据）。"""
    import subprocess as sp

    from tests.support import s63_lazy_baseline as s63
    from tests.support.s63_lazy_baseline import (  # noqa: F401 — fixture
        project,
    )
    from godot_qa_toolkit.measurement.orchestrator import run_measurement

    proj = project.__wrapped__(tmp_path) if hasattr(project, "__wrapped__") \
        else _make_s63_project(tmp_path)
    monkeypatch.setattr(sp, "run", _ZeroOutputGodot())
    report = run_measurement(proj, s63._targets(proj),
                             s63._recipe(proj, tmp_path))
    gherkin_arm = next(a for a in report["arms"]
                       if isinstance(a, dict) and a.get("arm") == "gherkin")
    # §SPEC-054 判据本体：零输出不得落成 valid——具名原因 =
    # reconciliation_failed（对账 R2 先于任何零证据判定；零证据门不可达，
    # R-3 取证，见 4a §SPEC-054 行）
    assert gherkin_arm.get("state") != "valid", gherkin_arm
    assert gherkin_arm.get("invalid_reason"), gherkin_arm


def _make_s63_project(tmp_path):
    """与 s63 `project` fixture 同形的真实布局（该 fixture 是 pytest
    fixture，此处直接构造同形项目，含 src_game 目标）。"""
    import sys

    sys.path.insert(0, str(Path(__file__).parent))
    from attribution_fixtures import install_recipe
    from gherkin_fixtures import ensure_addon_metadata

    root = tmp_path / "proj"
    (root / "addons" / "gut").mkdir(parents=True)
    (root / "addons" / "gut" / "gut_cmdln.gd").write_text("# gut\n",
                                                          encoding="utf-8")
    (root / "project.godot").write_text(
        'config_version=5\n[application]\nconfig/name="lazy-fixture"\n',
        encoding="utf-8")
    (root / ".gutconfig.json").write_text(json.dumps(
        {"dirs": ["res://tests/"], "include_subdirs": True,
         "prefix": "test_"}), encoding="utf-8")
    (root / "tests" / "unit").mkdir(parents=True)
    (root / "tests" / "unit" / "test_game.gd").write_text(
        "extends GutTest\nfunc test_ok() -> void:\n\tassert_true(true)\n",
        encoding="utf-8")
    feats = root / "addons" / "gqt_gherkin" / "features"
    feats.mkdir(parents=True)
    (feats / "demo.feature").write_text(
        "Feature: F\n  Scenario Outline: s\n    Then hp is <left>\n"
        "    # types: <hp>:int, <left>:numeric\n    Examples:\n"
        "      | hp | left |\n      | 10 | 7    |\n", encoding="utf-8")
    game = root / "src_game"
    game.mkdir()
    (game / "cell.gd").write_text(
        "extends RefCounted\n\n\nfunc sign(x: int) -> int:\n"
        "\tif x > 0:\n\t\treturn 1\n\treturn -1\n", encoding="utf-8")
    install_recipe(root)
    ensure_addon_metadata(root)
    return root


# ═══════════════════ 顺手项 L-Q / L-A2：错误文案对准实际原因 ═══════════════════

def test_lq_unreadable_map_rebuild_stderr_names_reason(tmp_path, monkeypatch,
                                                       capsys):
    """O-1 坏地图走创建重建时 stderr 须写明「不可装载」，不得误报
    「map missing」。"""
    from godot_qa_toolkit.attrmap import map_contract as mc
    from godot_qa_toolkit.attrmap import verdict_source as vs

    proj, doc = _proj_with_content_face(tmp_path)
    map_file = proj / MAP_REL
    map_file.parent.mkdir(parents=True, exist_ok=True)
    map_file.write_text("{not json", encoding="utf-8")
    calls = {}

    def _fake_build_missing(root, files, timeout_s, *, reason=None,
                            **kwargs):
        calls["reason"] = reason
        from tests.unit.map_contract_fixtures import _write_map
        _write_map(proj, doc)
        return str(map_file)

    monkeypatch.setattr(vs, "_prepare_build_missing", _fake_build_missing)
    out = mc.refresh(str(proj), [], timeout_s=10)
    assert out.get("fresh") is True
    assert calls.get("reason") and "unreadable" in calls["reason"], calls


def test_la2_fallback_full_face_failure_names_arm_cause(tmp_path,
                                                        monkeypatch):
    """失败全量重建（臂门原因在 report 里）→ 具名错误指向臂门原因，而非
    下游 `attribution map missing arms.gut_full`。"""
    import godot_qa_toolkit.measurement.increment as inc

    proj, _doc = _proj_with_content_face(tmp_path)
    out = proj / "out.json"

    def _fake_run_measurement(root, targets, recipe, **kw):
        Path(kw["attribution_out"]).write_text(json.dumps({
            "schema_version": "test-attribution/7",
            "arms": {}, "arms_state": {},
            "test_verdicts": {}, "target_files": [], "file_sha256": {},
            "tests_face": {}, "instrumentable_lines": {},
        }), encoding="utf-8")
        return {"ok": False,
                "arms": [{"arm": "gut_full", "state": "invalid",
                          "invalid_reason": "no_execution_evidence"}]}

    monkeypatch.setattr(inc, "run_measurement", _fake_run_measurement)
    from godot_qa_toolkit.map_errors import MapContractError

    with pytest.raises(MapContractError) as ei:
        inc.fallback_full_face(proj, [], {"recipe_hash": "h"}, out, {},
                                "new_prod_file_fallback", False, 30, 0.0)
    msg = str(ei.value)
    assert "fallback full-face rebuild failed" in msg, msg
    assert "no_execution_evidence" in msg, msg
    assert "missing arms.gut_full" not in msg, msg
