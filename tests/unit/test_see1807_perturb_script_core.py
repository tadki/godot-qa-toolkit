"""SEE-1807 B06b：§SPEC-009 扰动回放核心 `ledger_perturb` 秒级合成单测（零真引擎）。

覆盖 13 锚点定义与变换、锚点唯一性负控、恢复基线文件与 `ledger-v1` 快照、集合差与覆盖断言、
`gut run` 信封归一与 rc 防假绿守卫、回放编排 happy/漏选/空执行证据/锚点失败早退与默认门面委托。
"""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

import pytest

from godot_qa_toolkit.attrmap import ledger_entry as le
from godot_qa_toolkit.attrmap import ledger_perturb as lp

_SPEC_FILES = {
    "resources/economy/DT_Economy.csv": "key,value,note\nlike_per_epd,10,note\nbase_click_value,1.0,基础点击值（现行取值原样迁入）\n",
    "resources/cyberdomain/DT_CyberDomain.csv": "key,value\ncell_price_base,2,note\n",
    "resources/hardware/DT_Hardware.csv": "id,UnlockCost,note\n1,262,item\n",
    "resources/items/DT_AffixPool.csv": "k\nlcps_pct,prefix,pct,1,3,\n",
    "resources/vendor/DT_VendorPricing.csv": "k\nx,2,1.25,1.5,0.15,\n",
    "scenes/ui/like_heart/like_heart.tscn": '[gd_scene load_steps=2 format=3 uid="uid://like_heart_kol"]\n[node name="LikeHeart" type="Control"]\ncustom_minimum_size = Vector2(64, 64)\n[node name="HeartIcon" type="TextureRect" parent="."]\n',
    "scenes/ui/title_screen/title_screen.tscn": '[gd_scene format=3]\ntext = "新游戏"\n',
}


def _make_synthetic_project(root: Path, *, mutate=None) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "project.godot").write_text("config_version=5\n", encoding="utf-8")
    for rel, txt in _SPEC_FILES.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(txt, encoding="utf-8")
    ldir = root / ".qa-cache" / "ledger-v1"
    (ldir / "objects").mkdir(parents=True, exist_ok=True)
    (ldir / "heads.json").write_text('{"method_heads": {}}', encoding="utf-8")
    (ldir / "objects" / "a.json").write_text('{"v": 1}', encoding="utf-8")
    if mutate is not None:
        mutate(root)
    return root


@pytest.fixture
def proj_under_tmp():
    # 在真实 `/tmp` 下建隔离目录（满足脚本 `/tmp` 路径守卫），用后清理
    d = Path(tempfile.mkdtemp(prefix="see1807_lp_test_", dir="/tmp"))
    try:
        yield _make_synthetic_project(d)
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_path_guard_and_apply_text_all_13_modes(proj_under_tmp):
    assert lp.validate_project_root(str(proj_under_tmp)) == proj_under_tmp.resolve()
    with pytest.raises(ValueError):
        lp.validate_project_root("/var/tmp/not_tmp_probe")

    texts = {rel: p.read_text(encoding="utf-8") for rel, p in
             ((r, proj_under_tmp / r) for r in _SPEC_FILES)}
    for sp in lp.PERTURBATIONS:
        base = texts[sp["anchor_file"]]
        assert base.count(sp["old"]) == 1, sp["index"]
        out = lp.apply_perturbation_text(sp, base)
        assert out != base, sp["index"]
        if sp["index"] == 5:
            assert out.endswith("probe_new_key,5,probe row\n") and base.endswith("\n")
        if sp["index"] == 13:
            assert 'name="LikeHeartV2"' in out and 'uid="uid://like_heart_kol"' not in out
            contents = lp.build_perturbation_contents(sp, texts)
            assert list(contents) == ["scenes/ui/like_heart/like_heart_v2.tscn"]
    # 无 uid 时 `_apply_copy_new` 也保留非 uid 场景头
    sp13 = lp.PERTURBATIONS[12]
    plain_scene = '[gd_scene format=3]\n[node name="LikeHeart"]\n'
    out_plain = lp.apply_perturbation_text(sp13, plain_scene)
    assert out_plain.startswith("[gd_scene format=3]\n") and "LikeHeartV2" in out_plain
    # 错误路径：锚点 0 次、2 次、未知 mode、append 无换行
    with pytest.raises(ValueError):
        lp.apply_perturbation_text(sp13, plain_scene.replace("LikeHeart", "Other"))
    with pytest.raises(ValueError):
        lp.apply_perturbation_text(sp13, plain_scene + plain_scene)
    bad_mode = dict(sp13, mode="bogus", old="LikeHeart")
    with pytest.raises(ValueError):
        lp.apply_perturbation_text(bad_mode, plain_scene)
    bad_nl = dict(lp.PERTURBATIONS[4], old="x")
    with pytest.raises(ValueError):
        lp.apply_perturbation_text(bad_nl, "abcx")


def test_validate_anchors_all_error_branches():
    good_texts = {rel: txt for rel, txt in _SPEC_FILES.items()}
    ok, errs = lp.validate_anchors(lp.PERTURBATIONS, good_texts, {})
    assert ok and errs == []

    # 锚点 0 次（与 anchor_file_missing）与 2 次
    t_missing = dict(good_texts)
    t_missing["resources/items/DT_AffixPool.csv"] = "k\nno_match\n"
    ok2, errs2 = lp.validate_anchors(lp.PERTURBATIONS, t_missing, {})
    assert not ok2 and any(e["reason"] == "anchor_count_0_not_1" for e in errs2)
    t_missing2 = dict(good_texts)
    del t_missing2["resources/vendor/DT_VendorPricing.csv"]
    ok3, errs3 = lp.validate_anchors(lp.PERTURBATIONS, t_missing2, {})
    assert not ok3 and any(e["reason"] == "anchor_file_missing" for e in errs3)
    t_dup = dict(good_texts)
    t_dup["resources/cyberdomain/DT_CyberDomain.csv"] = "cell_price_base,2,\ncell_price_base,2,\n"
    ok4, errs4 = lp.validate_anchors(lp.PERTURBATIONS, t_dup, {})
    assert not ok4 and any(e["reason"] == "anchor_count_2_not_1" for e in errs4)

    # append 无换行与 probe_new_key 已存在
    app = [lp.PERTURBATIONS[4]]
    ok5, errs5 = lp.validate_anchors(app, {app[0]["anchor_file"]: "abc without newline"}, {})
    assert not ok5 and len(errs5) >= 1
    ok6, errs6 = lp.validate_anchors(app, {app[0]["anchor_file"]: app[0]["old"] + "\nprobe_new_key,1,x\n"}, {})
    assert not ok6 and any(e["reason"] == "append_key_already_present" for e in errs6)

    # 第 13 项目标文件或 .uid 已存在
    ok7, errs7 = lp.validate_anchors(lp.PERTURBATIONS, good_texts, {"scenes/ui/like_heart/like_heart_v2.tscn.uid": True})
    assert not ok7 and any(e["reason"] == "new_target_already_exists" for e in errs7)


def test_set_difference_and_coverage_pure():
    assert lp.compute_new_red_scripts(["res://a.gd"], ["res://a.gd", "res://b.gd"]) == ["res://b.gd"]
    assert lp.compute_new_red_scripts([], []) == []
    cov, miss, ok = lp.evaluate_coverage(["res://b.gd", "res://c.gd"], ["b.gd"])
    assert cov == ["res://b.gd"] and miss == ["res://c.gd"] and ok is False
    # `_as_res` 对裸相对路径 `b.gd` 同样归一为 `res://b.gd`
    cov2, miss2, ok2 = lp.evaluate_coverage(["res://b.gd"], ["res://b.gd", "res://z.gd"])
    assert cov2 == ["res://b.gd"] and miss2 == [] and ok2 is True


def test_restore_baseline_files_and_ledger_snapshot(proj_under_tmp):
    snap_dir = Path(tempfile.mkdtemp(prefix="see1807_lsnap_", dir="/tmp")) / "snap"
    try:
        snaps = {}
        for sp in lp.PERTURBATIONS:
            p = proj_under_tmp / sp["file"]
            if p.is_file():
                snaps[sp["file"]] = p.read_bytes()
        snaps["scenes/ui/like_heart/like_heart.tscn"] = (proj_under_tmp / "scenes/ui/like_heart/like_heart.tscn").read_bytes()
        info = lp.save_ledger_snapshot(str(proj_under_tmp), str(snap_dir))
        assert info["files_count"] == 2

        # 破坏基线文件、删除一个基线文件、写新增 .tscn 与 .uid、篡改 ledger-v1（改文件+加孤儿文件）
        (proj_under_tmp / "resources/economy/DT_Economy.csv").write_text("corrupted", encoding="utf-8")
        (proj_under_tmp / "scenes/ui/title_screen/title_screen.tscn").unlink()
        v2 = proj_under_tmp / "scenes/ui/like_heart/like_heart_v2.tscn"
        v2.write_text("new scene", encoding="utf-8")
        Path(str(v2) + ".uid").write_text("uid://temp\n", encoding="utf-8")
        (proj_under_tmp / ".qa-cache/ledger-v1/heads.json").write_text("CORRUPT", encoding="utf-8")
        (proj_under_tmp / ".qa-cache/ledger-v1/orphan.txt").write_text("extra", encoding="utf-8")
        (proj_under_tmp / ".qa-cache/ledger-v1/objects/a.json").unlink()

        res = lp.restore_baseline_state(
            str(proj_under_tmp), snaps, str(snap_dir),
            remove_new_rels=["scenes/ui/like_heart/like_heart_v2.tscn"])
        assert res["ok"] is True and res["mismatches"] == []
        assert (proj_under_tmp / "resources/economy/DT_Economy.csv").read_bytes() == snaps["resources/economy/DT_Economy.csv"]
        assert not v2.exists() and not Path(str(v2) + ".uid").exists()
        assert (proj_under_tmp / ".qa-cache/ledger-v1/objects/a.json").read_text() == '{"v": 1}'
        assert not (proj_under_tmp / ".qa-cache/ledger-v1/orphan.txt").exists()
    finally:
        shutil.rmtree(snap_dir.parent, ignore_errors=True)


def _synthetic_runner_setup(proj, *, select_map=None, fail_map=None, bad_evidence_items=()):
    """假 `run_full_fn`/`select_fn` 按磁盘当前真实扰动态解析项号 `index` 查表（同文件多项不串）。"""
    fm = fail_map or {}
    sm = select_map or {}

    def _current_idx(root) -> "int | None":
        r = Path(root)
        for sp in lp.PERTURBATIONS:
            if sp["mode"] == "copy_new":
                if (r / sp["file"]).exists():
                    return sp["index"]
                continue
            cur = (r / sp["anchor_file"]).read_text(encoding="utf-8")
            if sp["mode"] == "replace" and sp["new"] in cur and sp["old"] not in cur:
                return sp["index"]
            if sp["mode"] == "append" and "probe_new_key,5,probe row" in cur:
                return sp["index"]
        return None

    calls = []

    def _run_full(root):
        idx = _current_idx(root)
        failed = list(fm.get("base", [])) if idx is None else list(fm.get(idx, []))
        calls.append(("run", idx, list(failed)))
        has_ev = idx not in bad_evidence_items
        return {
            "has_evidence": has_ev, "tests_ran": 100 if has_ev else 0, "fail_count": len(failed),
            "executed_count": 10 if has_ev else 0, "executed_scripts": ["res://tests/unit/t.gd"] if has_ev else [],
            "failed_scripts": failed, "unattributed_tests": [], "infra_errors": [],
            "shard_count": 1, "channels": ["resident"], "totals": {},
        }

    def _select(root, files):
        idx = _current_idx(root)
        chosen = list(sm.get(idx, []))
        calls.append(("select", idx, files[0], list(chosen)))
        return {"scripts": chosen, "sources": {}}

    return _run_full, _select, calls


def test_replay_happy_all_13_items_and_restore_verified(proj_under_tmp):
    orig_texts = {rel: (proj_under_tmp / rel).read_text(encoding="utf-8") for rel in _SPEC_FILES}
    # 默认基线失败 1 个脚本（故意验证差集会减掉基线已有红脚本）
    fail_map = {"base": ["res://tests/unit/test_pre.gd"]}
    select_map = {}
    for sp in lp.PERTURBATIONS:
        fail_map[sp["index"]] = ["res://tests/unit/test_pre.gd", f"res://tests/unit/new_{sp['index']}.gd"]
        select_map[sp["index"]] = [f"res://tests/unit/new_{sp['index']}.gd"]
    rf, sf, calls = _synthetic_runner_setup(proj_under_tmp, select_map=select_map, fail_map=fail_map)

    report, rc = lp.run_perturbation_replay(
        str(proj_under_tmp), run_full_fn=rf, select_fn=sf,
        build_fn=lambda r, t: {}, freshness_fn=lambda r: {"present": True, "fresh": True})
    assert rc == 0 and report["ok"] is True and report["items_count"] == 13
    assert report["mode"] == "full_13" and report["built_ledger"] is False
    for it in report["items"]:
        assert it["covered"] and it["ok"] and it["restored_ok"]
        assert it["baseline_failed_scripts"] == ["res://tests/unit/test_pre.gd"]
        assert len(it["new_red_scripts"]) == 1 and it["new_red_scripts"][0] in it["selected_scripts"]
    # 跑完副本文件字节恢复如初，第 13 项新文件已删除
    for rel, txt in orig_texts.items():
        assert (proj_under_tmp / rel).read_text(encoding="utf-8") == txt
    assert not (proj_under_tmp / "scenes/ui/like_heart/like_heart_v2.tscn").exists()
    assert sum(1 for c in calls if c[0] == "run") == 26


def test_replay_miss_and_empty_evidence_and_anchor_abort(proj_under_tmp):
    # 1) 漏选新增变红 → rc=1 且列出 missing_scripts，即使其余项过仍失败；跑完仍恢复
    select_map = {1: []}
    rf, sf, _ = _synthetic_runner_setup(proj_under_tmp, select_map=select_map, fail_map={
        "base": [], 1: ["res://tests/unit/test_missed.gd"]})
    rep1, rc1 = lp.run_perturbation_replay(
        str(proj_under_tmp), run_full_fn=rf, select_fn=sf, only="1",
        build_fn=lambda r, t: {}, freshness_fn=lambda r: {"present": True, "fresh": True})
    assert rc1 == 1 and rep1["ok"] is False and rep1["items"][0]["missing_scripts"] == ["res://tests/unit/test_missed.gd"]
    assert rep1["items"][0]["failure_reason"] == "selected_scripts_miss_new_red_scripts"
    assert rep1["items"][0]["restored_ok"] is True

    # 2) 扰动后全量无执行证据（0 测试/空脚本集）→ 即使新增变红为空集也 fail-loud rc=1
    rf2, sf2, _ = _synthetic_runner_setup(proj_under_tmp, select_map={}, fail_map={"base": []}, bad_evidence_items=(2,))
    rep2, rc2 = lp.run_perturbation_replay(
        str(proj_under_tmp), run_full_fn=rf2, select_fn=sf2, only="2",
        build_fn=lambda r, t: {}, freshness_fn=lambda r: {"present": True, "fresh": True})
    assert rc2 == 1 and rep2["failure_reason"] == "perturbation_items_failed_or_count_mismatch"
    assert rep2["items"][0]["failure_reason"] == "perturbed_run_no_evidence_or_infra_error"

    # 3) 基线全量无执行证据 → item 报 baseline_run_no_evidence_or_infra_error 并恢复
    rf3, sf3, _ = _synthetic_runner_setup(proj_under_tmp, fail_map={}, bad_evidence_items=("base",))
    # bad_evidence_items 检查 perturbed_idx（基线时 perturbed_idx=None），补直接返回假基线证据：
    def _bad_base_run(root):
        return {"has_evidence": False, "failed_scripts": [], "executed_scripts": [], "tests_ran": 0}
    rep3, rc3 = lp.run_perturbation_replay(
        str(proj_under_tmp), run_full_fn=_bad_base_run, select_fn=sf3, only="3",
        build_fn=lambda r, t: {}, freshness_fn=lambda r: {"present": True, "fresh": True})
    assert rc3 == 1 and rep3["items"][0]["failure_reason"] == "baseline_run_no_evidence_or_infra_error"

    # 4) 锚点非唯一 → 一次全量都不跑直接 rc=1
    p = proj_under_tmp / "resources/cyberdomain/DT_CyberDomain.csv"
    p.write_text("cell_price_base,2,\ncell_price_base,2,\n", encoding="utf-8")
    calls = []
    rep4, rc4 = lp.run_perturbation_replay(
        str(proj_under_tmp), run_full_fn=lambda r: calls.append(1) or {}, select_fn=lambda r, f: {})
    assert rc4 == 1 and rep4["failure_reason"] == "anchor_uniqueness_failed" and calls == []

    # 5) `--only` 非法序号 → rc=2
    rep5, rc5 = lp.run_perturbation_replay(
        str(proj_under_tmp), run_full_fn=lambda r: {}, only="2,99,abc,2")
    # 注意上面锚点已被改坏会先触发 anchor_uniqueness_failed，恢复锚点后重测 only 非法
    p.write_text(_SPEC_FILES["resources/cyberdomain/DT_CyberDomain.csv"], encoding="utf-8")
    rep5, rc5 = lp.run_perturbation_replay(
        str(proj_under_tmp), run_full_fn=lambda r: {}, only="2,99,abc,2")
    assert rc5 == 2 and rep5["failure_reason"] == "invalid_only_indices"


def test_default_facade_delegates_and_build_branches(proj_under_tmp, monkeypatch):
    build_calls = []
    monkeypatch.setattr(le, "freshness_state",
                        lambda r: {"present": bool(build_calls), "fresh": bool(build_calls)})

    def _fake_build(root, files=None, timeout_s=600, renew_budget_s=None):
        build_calls.append((root, files, timeout_s))
        return {"fresh": True, "executor": {"channel": "full_measurement"},
                "selected_scripts": ["a"], "instrumented_files": ["prod.gd"]}

    monkeypatch.setattr(le, "refresh_ledger", _fake_build)
    # 默认 select_tests 用公开门面（打桩）——测默认 `_default_select` 分支
    monkeypatch.setattr(le, "select_tests", lambda r, files: {"scripts": [], "sources": {}})
    rf, _, _ = _synthetic_runner_setup(proj_under_tmp)
    rep, rc = lp.run_perturbation_replay(str(proj_under_tmp), run_full_fn=rf, only="8", ledger_timeout_s=123)
    assert rc == 0 and rep["built_ledger"] is True and rep["ledger_action"] == "built"
    assert build_calls and build_calls[0][2] == 123 and rep["build"]["channel"] == "full_measurement"

    # 建账后仍不 fresh 分支
    calls_n = [0]

    def _stale_fs(r):
        calls_n[0] += 1
        return {"present": True, "fresh": calls_n[0] >= 2}

    monkeypatch.setattr(le, "freshness_state", _stale_fs)
    rep2, rc2 = lp.run_perturbation_replay(
        str(proj_under_tmp), run_full_fn=rf, only="8", freshness_fn=None,
        build_fn=lambda r, t: {"fresh": True}, ledger_timeout_s=99)
    # 默认 freshness_fn：第 1 次前置 False、第 2 次建账后 True → rc=0
    assert rc2 == 0 and rep2["built_ledger"] is True

    # 直接显式 freshness_fn 测「建账后仍非 fresh」失败分支
    seq = iter([{"present": False, "fresh": False}, {"present": True, "fresh": False}])
    rep3, rc3 = lp.run_perturbation_replay(
        str(proj_under_tmp), run_full_fn=rf, only="8",
        freshness_fn=lambda r: next(seq), build_fn=lambda r, t: {"fresh": False})
    assert rc3 == 1 and rep3["failure_reason"] == "ledger_not_fresh_after_build" and rep3["built_ledger"] is True

    # 建账抛异常分支
    def _boom(r, t):
        raise RuntimeError("build exploded detail")

    rep4, rc4 = lp.run_perturbation_replay(
        str(proj_under_tmp), run_full_fn=rf, only="8",
        freshness_fn=lambda r: {"present": False, "fresh": False}, build_fn=_boom)
    assert rc4 == 1 and rep4["failure_reason"].startswith("ledger_build_failed:RuntimeError")


def test_summarize_full_gut_output_concrete_dedup_and_evidence():
    sample = (
        "res://tests/unit/test_a.gd\n"
        "* test_ok\n[Passed]\n"
        "* test_bad\n[Failed] expected 1 got 2\n"
        "res://tests/unit/test_b.gd\n"
        "* test_b2\n[Failed] mismatch\n"
        "==============================================\n"
        "= Run Summary\n"
        "res://tests/unit/test_a.gd\n"
        "- test_bad\n[Failed]\n"
        "- test_summary_only\n[Failed]\n"
        "Totals\n"
        "------\n"
        "Tests                10\n"
        "Passing Tests         6\n"
        "Failing Tests         4\n"
    )
    out = lp.summarize_full_gut_output(3, sample)
    assert out["failed_scripts"] == ["res://tests/unit/test_a.gd", "res://tests/unit/test_b.gd"]
    assert out["unattributed_tests"] == ["test_summary_only"]
    assert out["tests_ran"] == 10 and out["fail_count"] == 4 and out["pass_count"] == 6
    assert out["has_evidence"] is True and out["executed_count"] >= 2 and out["rc"] == 3
    assert out["infra_errors"] == []

    # 超时或缺 Totals 块 → 无执行证据（防假绿）
    t_out = lp.summarize_full_gut_output(-1, sample, timed_out=True)
    assert t_out["has_evidence"] is False and t_out["infra_errors"]
    no_tot = lp.summarize_full_gut_output(1, "res://tests/unit/a.gd\n* test_a\n[Failed]\n")
    assert no_tot["has_evidence"] is False and no_tot["tests_ran"] is None
    # 只有通配无脚本归属时全计入 unattributed
    w = lp.summarize_full_gut_output(1, "- test_lone\n[Failed]\nTotals\n------\nTests 2\nFailing Tests 1\n")
    assert w["failed_scripts"] == [] and w["unattributed_tests"] == ["test_lone"]


def test_report_declares_cold_single_process_runner(proj_under_tmp):
    rf, sf, _ = _synthetic_runner_setup(proj_under_tmp)
    rep, rc = lp.run_perturbation_replay(
        str(proj_under_tmp), run_full_fn=rf, select_fn=sf, only="12",
        build_fn=lambda r, t: {}, freshness_fn=lambda r: {"present": True, "fresh": True})
    assert rc == 0 and "runner_mode" in rep and "full_gut_command" in rep
    assert "jobs_requested" not in rep and "jobs" not in rep


def test_new_failed_unattributed_guard(proj_under_tmp):
    # 基线无失败，扰动出现无脚本归属失败测试名 → 防假绿判失败（绝不按脚本差集空假报通过）
    def _rf_seq():
        n = [0]

        def _run(root):
            n[0] += 1
            if n[0] % 2 == 1:
                return {"has_evidence": True, "tests_ran": 100, "executed_count": 10,
                        "failed_scripts": [], "unattributed_tests": [], "infra_errors": []}
            return {"has_evidence": True, "tests_ran": 100, "executed_count": 10,
                    "failed_scripts": [], "unattributed_tests": ["test_mystery_red"], "infra_errors": []}
        return _run

    rep, rc = lp.run_perturbation_replay(
        str(proj_under_tmp), run_full_fn=_rf_seq(), select_fn=lambda r, f: {"scripts": []},
        only="12", build_fn=lambda r, t: {}, freshness_fn=lambda r: {"present": True, "fresh": True})
    assert rc == 1 and rep["items"][0]["failure_reason"] == "new_failed_tests_without_script_attribution"
