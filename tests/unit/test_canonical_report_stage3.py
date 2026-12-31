"""test_canonical_report_see1546 后段簇（逐字搬移，SEE-1831②）

SEE-1546 WP3 PR-C — gqt measure run 双源批式编排单测（§SPEC-037）。

判据先行（TDD RED）：批式臂（gut_full 一次 + acceptance 私有目录一次）、
逐文件 sink `qa-coverage-hits-{uuid}-{file_key8}`、在树插桩备份/恢复零残留、
coverage-union/1 逐文件 union、canonical-report/1 形状（arms=2、run_uuid
不同、union.valid、not_certified、exploratory、performance.gherkin_probe）、
evidence recipe.arm 显式注入（缺省推断保留向后兼容）、失败臂 → union invalid。
"""


from __future__ import annotations

import json
import os
import re
import subprocess as sp
import sys
from pathlib import Path

import godot_qa_toolkit.measurement.shadowio as shadowio

import pytest

import godot_qa_toolkit.measurement.orchestrator as orch
import godot_qa_toolkit.measurement.arms_stage as arms_stage
from godot_qa_toolkit.measurement.orchestrator import (
    MeasurementError,
    REPORT_VERSION,
    batch_sink_name,
    file_key8,
    run_measurement,
)

from tests.support.canonical_report import FakeGodot  # noqa: F401 — SEE-1831② 拆分适配
from tests.unit.canonical_report_fixtures import (  # noqa: F401 — SEE-1831② 拆分共享夹具
    CrossScriptDuplicateGodot,
    FailingConfigFaceGodot,
    MixedSummaryGodot,
    ReconcileBreakerGodot,
    TwoFailuresConfigFaceGodot,
    UnparseableFaceGodot,
    _recipe,
    _targets,
    project,
)  # SEE-1658 S4 单源

def _recipe(project: Path, tmp_path: Path) -> tuple[dict, Path]:
    from godot_qa_toolkit.measurement.recipe import build_recipe
    recipe, error = build_recipe(project)
    assert error is None, error
    path = tmp_path / "recipe.json"
    path.write_text(json.dumps(recipe), encoding="utf-8")
    return recipe, path
def _targets(project: Path) -> list[str]:
    return sorted(str(p) for p in (project / "src_game").glob("*.gd"))

def _recipe(project: Path, tmp_path: Path) -> tuple[dict, Path]:
    from godot_qa_toolkit.measurement.recipe import build_recipe
    recipe, error = build_recipe(project)
    assert error is None, error
    path = tmp_path / "recipe.json"
    path.write_text(json.dumps(recipe), encoding="utf-8")
    return recipe, path
def _targets(project: Path) -> list[str]:
    return sorted(str(p) for p in (project / "src_game").glob("*.gd"))

TARGET_SRC = """extends RefCounted


func work(n: int) -> int:
\tvar acc = 0
\tfor i in range(n):
\t\tacc += i
\treturn acc


func probe_only() -> int:
\treturn 7
"""

TARGET_SRC_2 = """extends Node


func ready_hook() -> void:
\tset_process(false)
"""

@pytest.fixture()








def test_undeclared_intolerant_failure_still_gates(project, tmp_path):
    """§SPEC-061b 反向：未具名的插桩新增失败照常门控（旁路仅限具名项）。"""
    recipe, _ = _recipe(project, tmp_path)
    sp.run = TwoFailuresConfigFaceGodot(project)
    report = run_measurement(project, _targets(project), recipe,
                           baseline_failures={("", "test_font_row_height")})
    assert report["ok"] is False
    assert report["failures"]["gated"] is True
    assert report["failures"]["arms"]["gut_full"]["new"] == \
        ["test_intolerant_probe_shape"]
    assert report["instrumentation_intolerant"]["declared"] == []
    assert not any(r["score_status"] == "scored"
                   for r in report["crap"]["records"])

def test_coverage_limitation_reason_named_on_unstable(project, tmp_path):
    """§SPEC-061c：声明的覆盖限制文件，其 unstable 记录必须携带具名理由
    （provenance.stability_reason），报告披露限制清单——不伪造确定性。"""
    recipe, _ = _recipe(project, tmp_path)
    sp.run = FakeGodot(project)
    base = run_measurement(project, _targets(project), recipe)
    doc = json.loads(json.dumps(base))
    changed_fid = None
    for u in doc["unions"]:
        if u.get("union") is None:
            continue
        for row in u["union"]["per_fid"]:
            if row["covered_line_ids"]:
                row["covered_line_ids"] = row["covered_line_ids"][:-1]
                changed_fid = row["fid"]
                break
        if changed_fid:
            break
    assert changed_fid
    rel = changed_fid.split("::")[0]
    baseline_path = tmp_path / "baseline.json"
    baseline_path.write_text(json.dumps(doc), encoding="utf-8")
    rerun = run_measurement(
        project, _targets(project), recipe,
        stability_baseline=str(baseline_path),
        intolerant_config={"coverage_limitations": [
            {"file": rel, "reason": "tool limitation: late-mounted UI "
                                    "instantiation is not reproducible "
                                    "under instrumentation slowdown"}]})
    blk = rerun["instrumentation_intolerant"]
    assert blk["declared"] == []
    assert rerun["coverage_limitations"] == [
        {"file": rel, "reason": "tool limitation: late-mounted UI "
                                "instantiation is not reproducible under "
                                "instrumentation slowdown"}]
    rec = next(r for r in rerun["crap"]["records"]
               if r["function_id"] == changed_fid)
    assert rec["score_status"] == "unstable"
    assert rec["provenance"]["stability_reason"].startswith("tool limitation")

def test_gherkin_repeats_union_convergence_disclosed(project, tmp_path,
                                                        monkeypatch):
    """§SPEC-062C：验收臂 N 次重复取行集并集，报告披露收敛轮数；
    确定性 fixture 每轮并集相同 → 第 1 轮即收敛（rounds_used=1 < N）。
    SEE-1623 H4：双臂机制测试显式走恢复路径（acceptance 默认暂停）。"""
    monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "0")
    recipe, _ = _recipe(project, tmp_path)
    sp.run = FakeGodot(project)
    report = run_measurement(project, _targets(project), recipe,
                           gherkin_repeats=3, gherkin_adaptive=True)
    arm_b = next(a for a in report["arms"] if a["arm"] == "gherkin")
    assert arm_b["repeats"] == 3
    conv = arm_b["convergence"]
    assert conv["bound"] == 3
    # §SPEC-051 新语义：确定性 fixture 第 1 轮即收敛（rounds_used == 1）；
    # 两遍不增长停 → 共跑 3 遍（bound 截断）
    assert conv["rounds_used"] == 1
    assert conv["converged"] is True
    arm_a = next(a for a in report["arms"] if a["arm"] == "gut_full")
    assert arm_a["repeats"] == 1
    assert arm_a["convergence"] is None
    # 并集语义：重复不虚增覆盖（确定性 rep 并集 == 单轮全量）
    assert all(u["valid"] for u in report["unions"])

def test_gherkin_repeats_nonconvergence_reported_with_bound(
        project, tmp_path, monkeypatch):
    """§SPEC-062C 反例：逐轮新增命中 → rounds_used == bound 且
    converged=false（未收敛如实披露，不伪造确定性）。"""

    monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "0")
    recipe, _ = _recipe(project, tmp_path)
    sp.run = FakeGodot(project)

    real_merged = arms_stage._read_hits_merged
    grow_reads: dict = {}

    def growing_merged(root, run_uuid, rel, manifest, xdg_homes,
                       retain_dir=None, consume=True):
        hits, probes = real_merged(root, run_uuid, rel, manifest, xdg_homes,
                                   retain_dir=retain_dir, consume=consume)
        # SEE-1810 保真度（DEF-4 同组）：槽化后腿 rep 复用同一固定 XDG
        # 目录（exec_slot.rep_env_for），rep 序号不再可由 basename 解析
        # （旧 §SPEC-063f basename 解析随槽化退役）——逐轮新增改按读回
        # 次序模拟：第 k 次读回 = 第 k 轮，第 1..k-1 轮各发现一个新命中
        grow = grow_reads.get(rel, 0)
        grow_reads[rel] = grow + 1
        if grow > 0 and manifest:
            extra = min(manifest[-1], max(hits) + grow) if hits else \
                manifest[0]
            hits = set(hits) | {int(extra)}
        return hits, probes

    monkeypatch.setattr(arms_stage, "_read_hits_merged", growing_merged)
    report = run_measurement(project, _targets(project), recipe,
                           gherkin_repeats=3, gherkin_adaptive=True)
    arm_b = next(a for a in report["arms"] if a["arm"] == "gherkin")
    conv = arm_b["convergence"]
    assert conv["bound"] == 3
    # §SPEC-051：自适应逐轮新增命中 → 恒不收敛，跑满上限
    assert conv["rounds_used"] == 3
    assert conv["converged"] is False

def test_flusher_drains_in_predelete_not_exit_tree():
    """§SPEC-062A（R5 drain 顺序重验证结论）：GUT 收尾把注入节点移出树，
    _exit_tree 早于引擎关停相位会丢 autoload shutdown 命中；drain 必须挂
    NOTIFICATION_PREDELETE（孤儿节点析构晚于 autoload 退出相位，隔离实验
    实证双标记全捕获）。"""

    assert "NOTIFICATION_PREDELETE" in orch._FLUSHER_GD
    assert "func _exit_tree" not in orch._FLUSHER_GD

def test_timeout_cause_tail_decodes_bytes():
    """TimeoutExpired.stdout 恒为 bytes（即便 subprocess text=True）——
    超时路径 tail 拼接必须安全解码，不得 TypeError。"""
    from godot_qa_toolkit.measurement.orchestrator import _cause_tail

    class FakeTE:
        stdout = b"partial stdout"
        stderr = b"partial stderr"

    assert _cause_tail(FakeTE()) == "partial stdout\npartial stderr"
    assert _cause_tail(None) == ""

def test_unparseable_nonzero_failure_gates_arm(project, tmp_path):
    """§SPEC-063a 反例（Revy 新 H-1）：rc=1 且无可解析失败名 = 不可归因
    失败 → run_error 门控（ok=false、union invalid、零 scored）。"""
    recipe, _ = _recipe(project, tmp_path)
    sp.run = UnparseableFaceGodot(project)
    report = run_measurement(
        project, _targets(project), recipe,
        baseline_failures={("", "test_font_row_height")})
    assert report["ok"] is False
    assert report["failures"]["gated"] is False  # 非新增失败路径
    gut = next(a for a in report["arms"] if a["arm"] == "gut_full")
    assert gut["state"] == "invalid"
    # §SPEC-PLANFIRST：rc!=0 且无可解析失败名细分归因
    assert gut["invalid_reason"] == "unattributed_failures"
    assert not any(r["score_status"] == "scored"
                   for r in report["crap"]["records"])

def test_reconciliation_failure_invalidates_union_and_scores(
        project, tmp_path, monkeypatch):
    """§SPEC-063b 反例（Revy 新 H-2）：acceptance 对账失败必须臂无效 +
    union 无效 + 零出分（不得静默 scored）。SEE-1623 H4：显式恢复路径。"""
    monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "0")
    recipe, _ = _recipe(project, tmp_path)
    sp.run = ReconcileBreakerGodot(project)
    report = run_measurement(project, _targets(project), recipe)
    acc = next(a for a in report["arms"] if a["arm"] == "gherkin")
    assert acc["state"] == "invalid"
    assert acc["invalid_reason"] == "reconciliation_failed"
    assert acc["reconciliation"]["ok"] is False
    assert report["ok"] is False
    assert all(not u["valid"] for u in report["unions"])
    assert not any(r["score_status"] == "scored"
                   for r in report["crap"]["records"])

def test_same_name_cross_script_exclusion_is_identity_scoped(
        project, tmp_path):
    """§SPEC-063c 反例（Revy 新 H-3）：排除声明带 script 时仅豁免该脚本
    的失败对，另一脚本的同名失败必须照常门控（不得合并豁免）。"""
    import os as _os
    (project / "tests" / "unit" / "test_other.gd").write_text(
        "extends GutTest\nfunc test_duplicate() -> void:\n"
        "\tassert_true(false)\n")
    recipe, _ = _recipe(project, tmp_path)
    sp.run = CrossScriptDuplicateGodot(project)
    report = run_measurement(
        project, _targets(project), recipe,
        intolerant_config={"tests": [
            {"name": "test_duplicate",
             "script": "res://tests/unit/test_game.gd",
             "reason": "byte-exact contract scoped to script one"}]})
    gut = next(a for a in report["arms"] if a["arm"] == "gut_full")
    tf = gut["test_failures"]
    assert tf["instrumentation_intolerant"] == \
        ["res://tests/unit/test_game.gd::test_duplicate"]
    assert sorted(tf["new_pairs"]) == \
        ["res://tests/unit/test_other.gd::test_duplicate"]
    assert report["failures"]["gated"] is True
    assert report["ok"] is False
    assert not any(r["score_status"] == "scored"
                   for r in report["crap"]["records"])

def test_intolerant_declaration_requires_reason(project, tmp_path):
    """§SPEC-063e 反例（Revy M-2）：缺非空 reason 的声明 = 配置错误，
    fail-fast 拒绝（不得空论证旁路）。"""
    recipe, _ = _recipe(project, tmp_path)
    sp.run = FakeGodot(project)
    from godot_qa_toolkit.measurement.orchestrator import MeasurementError
    with pytest.raises(MeasurementError):
        run_measurement(project, _targets(project), recipe,
                      intolerant_config={"tests": [
                          {"name": "test_inf_bookmark_and_share_signals_"
                                   "are_noops"}]})
    with pytest.raises(MeasurementError):
        run_measurement(project, _targets(project), recipe,
                      intolerant_config={"tests": [
                          {"name": "test_x", "reason": "   "}]})

def test_prep_cache_non_dict_root_quarantined(project, tmp_path,
                                              monkeypatch):
    """§SPEC-063d 反例（Revy M-1）：缓存文件为合法 JSON 但根类型非 dict
    （[]）→ quarantine + miss（fresh 重建），不得 AttributeError。"""
    import glob as g
    import json as j

    from godot_qa_toolkit.measurement import prepcache
    monkeypatch.setenv("GQT_CANONICAL_PREP_DIR", str(tmp_path / "prep"))
    recipe, _ = _recipe(project, tmp_path)
    sp.run = FakeGodot(project)
    run_measurement(project, _targets(project), recipe)
    entries = g.glob(str(prepcache.prep_dir(project)) + "/*.json")
    assert entries
    for path in entries:
        Path(path).write_text("[]", encoding="utf-8")
    warm = run_measurement(project, _targets(project), recipe)
    assert warm["preparation"]["cache"]["hits"] == 0, \
        "non-dict root entries must be quarantined, not loaded"
    assert g.glob(str(prepcache.prep_dir(project)) + "/*.bad"), \
        "non-dict root must be quarantined as .bad"

def test_summary_section_failures_gate_mixed_form(project, tmp_path):
    """§SPEC-064a 反例（Revy N-H-1）：已归因基线失败 + Summary-only 新
    失败的混合形态必须门控——Summary 失败以 ("", test) 未归因对纳入。"""
    recipe, _ = _recipe(project, tmp_path)
    sp.run = MixedSummaryGodot(project)
    report = run_measurement(
        project, _targets(project), recipe,
        baseline_failures={("res://tests/unit/test_game.gd",
                            "test_known_baseline")})
    gut = next(a for a in report["arms"] if a["arm"] == "gut_full")
    tf = gut["test_failures"]
    assert "::test_summary_secret" in tf["new_pairs"], tf
    assert report["failures"]["gated"] is True
    assert report["ok"] is False
    assert not any(r["score_status"] == "scored"
                   for r in report["crap"]["records"])

def test_baseline_absorption_is_pair_scoped_and_rejects_bare_names(
        project, tmp_path):
    """§SPEC-064b 反例（Revy N-M-3）：基线按 (script, test) 身份对吸收——
    脚本 A 的既有同名失败不吸收脚本 B 的新同名失败；裸名基线身份歧义
    fail-closed 拒绝。"""
    import os as _os
    (project / "tests" / "unit" / "test_other.gd").write_text(
        "extends GutTest\nfunc test_duplicate() -> void:\n"
        "\tassert_true(false)\n")
    recipe, _ = _recipe(project, tmp_path)
    sp.run = CrossScriptDuplicateGodot(project)
    report = run_measurement(
        project, _targets(project), recipe,
        baseline_failures={("res://tests/unit/test_game.gd",
                            "test_duplicate")})
    gut = next(a for a in report["arms"] if a["arm"] == "gut_full")
    tf = gut["test_failures"]
    assert sorted(tf["new_pairs"]) == \
        ["res://tests/unit/test_other.gd::test_duplicate"], tf
    assert report["failures"]["gated"] is True
    assert report["ok"] is False

    from godot_qa_toolkit.measurement.orchestrator import MeasurementError
    with pytest.raises(MeasurementError):
        run_measurement(project, _targets(project), recipe,
                      baseline_failures={"test_duplicate"})

def test_coverage_limitation_requires_file_and_reason(project, tmp_path):
    """§SPEC-064c 反例（Revy N-M-1）：coverage_limitations 缺 file 或非空
    reason → MeasurementError fail-fast（盲点披露不得静默消失）。"""
    recipe, _ = _recipe(project, tmp_path)
    sp.run = FakeGodot(project)
    from godot_qa_toolkit.measurement.orchestrator import MeasurementError
    with pytest.raises(MeasurementError):
        run_measurement(project, _targets(project), recipe,
                      intolerant_config={"coverage_limitations": [
                          {"file": "scenes/ui/infi/infi_post_visual.gd"}]})
    with pytest.raises(MeasurementError):
        run_measurement(project, _targets(project), recipe,
                      intolerant_config={"coverage_limitations": [
                          {"file": "a.gd", "reason": "  "}]})

def test_parse_failing_pairs_summary_and_gqt_run_normalization():
    """§SPEC-064a/b 解析钉定：Summary 段 ("", test) 未归因对纳入；.gqt-run
    per-run uuid 归一为 `.gqt-run-*`（跨 run 基线可比）。"""
    # P4b（r2.7）：唯一实现迁 measurement/baseline
    from godot_qa_toolkit.measurement.baseline import _parse_failing_pairs
    out = (
        "res://gherkin/generated/.gqt-run-ab12cd34/generated/test_x.gd\n"
        "* test_known\n"
        "  [Failed] a\n"
        "Run Summary\n"
        "- test_secret\n"
        "  [Failed] b\n")
    pairs = _parse_failing_pairs(out)
    assert pairs == {
        ("res://gherkin/generated/.gqt-run-*/generated/test_x.gd",
         "test_known"),
        ("", "test_secret"),
    }

def test_config_fields_must_be_non_empty_strings(project, tmp_path):
    """§SPEC-065 反例（Revy R17-LOW）：tests.name/script 与
    coverage_limitations.file/reason 须为非空 str——类型错（如 file=123，
    会在附着层失配静默失效）或空值一律 MeasurementError fail-fast。"""
    recipe, _ = _recipe(project, tmp_path)
    sp.run = FakeGodot(project)
    from godot_qa_toolkit.measurement.orchestrator import MeasurementError
    cases = [
        {"tests": [{"name": 123, "reason": "r"}]},
        {"tests": [{"name": "t", "reason": "r", "script": 123}]},
        {"tests": [{"name": "t", "reason": "r", "script": ""}]},
        {"tests": ["not-a-dict"]},
        {"coverage_limitations": [{"file": 123, "reason": "r"}]},
        {"coverage_limitations": [{"file": "a.gd", "reason": ""}]},
        {"coverage_limitations": ["not-a-dict"]},
    ]
    for cfg in cases:
        with pytest.raises(MeasurementError):
            run_measurement(project, _targets(project), recipe,
                          intolerant_config=cfg)

def test_valid_config_passes_type_validation(project, tmp_path, monkeypatch):
    """§SPEC-065 正向：合法声明（含 script 作用域 + coverage limitation）
    通过类型校验，报告 declared/limitations 逐字段保持非空 str。
    SEE-1623 H4：union ok 断言走显式恢复路径。"""
    monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "0")
    recipe, _ = _recipe(project, tmp_path)
    sp.run = FakeGodot(project)
    report = run_measurement(
        project, _targets(project), recipe,
        intolerant_config={
            "tests": [{"name": "test_t", "reason": "contract",
                       "script": "res://tests/unit/test_game.gd"}],
            "coverage_limitations": [
                {"file": "src_game/cell.gd", "reason": "tool limitation"}]})
    d = report["instrumentation_intolerant"]["declared"]
    assert d == [{"name": "test_t", "reason": "contract",
                  "script": "res://tests/unit/test_game.gd"}]
    assert report["coverage_limitations"] == [
        {"file": "src_game/cell.gd", "reason": "tool limitation"}]
    assert report["ok"] is True

def test_script_null_rejected_and_absent_script_legal(project, tmp_path):
    """§SPEC-065/R19 反例（Revy LOW）：显式 `script:null` 不得静默降级为
    bare-name 声明——键提供即须通过非空 str 校验（MeasurementError）；
    键缺省保留既有 bare-name 合法行为（declared 无 script 键）。"""
    recipe, _ = _recipe(project, tmp_path)
    sp.run = FakeGodot(project)
    from godot_qa_toolkit.measurement.orchestrator import MeasurementError
    with pytest.raises(MeasurementError):
        run_measurement(project, _targets(project), recipe,
                      intolerant_config={"tests": [
                          {"name": "test_x", "script": None,
                           "reason": "reason"}]})
    # 同类可选顶层键：显式 null / 非 list 拒绝（不得静默当空）
    with pytest.raises(MeasurementError):
        run_measurement(project, _targets(project), recipe,
                      intolerant_config={"tests": None})
    with pytest.raises(MeasurementError):
        run_measurement(project, _targets(project), recipe,
                      intolerant_config={"coverage_limitations": None})
    with pytest.raises(MeasurementError):
        run_measurement(project, _targets(project), recipe,
                      intolerant_config={"coverage_limitations": "x"})
    # 键缺省（bare-name）合法路径不变：declared 无 script 键
    report = run_measurement(
        project, _targets(project), recipe,
        intolerant_config={"tests": [{"name": "test_t",
                                      "reason": "contract"}]})
    d = report["instrumentation_intolerant"]["declared"]
    assert d == [{"name": "test_t", "reason": "contract"}]
    assert all("script" not in x for x in d)


