"""SEE-1667 编码第二批 S3（§SPEC-005 / D-001）：默认双臂 run 退出语义。

两臂 valid、可测子集非空且全有效、union 因 vacuous/no_probe_fired 文件
未认证 → exit 0、certification=uncertified、新具名
exit_semantics=artifacts_usable_union_uncertified_dual_arm（不复用
artifacts_usable_union_uncertified——后者绑定映射本轮新鲜 +
attribution_usable），stderr 列不可测文件与原因。臂 invalid 等真失败仍
exit 1；单臂暂停路径与归属路径语义零变化。
"""


from __future__ import annotations

import json

from godot_qa_toolkit.cli import _measure_run_summary, cmd_measure_run
from godot_qa_toolkit import cli_measure_run
from godot_qa_toolkit import cli_preflight



def _report(*, union_valid=False, gut="valid", gherkin="valid",
            measurable_files=3, measurable_valid=3,
            unmeasurable=None, gherkin_paused=False):
    report = {
        "arms": [
            {"arm": "gut_full", "state": gut},
            {"arm": "gherkin", "state": gherkin},
        ],
        "union": {
            "valid": union_valid,
            "files": measurable_files + len(unmeasurable or []),
            "measurable": {"files": measurable_files,
                           "valid": measurable_valid,
                           "all_valid": (measurable_files > 0
                                         and measurable_valid
                                         == measurable_files)},
            "unmeasurable": unmeasurable or [],
        },
    }
    if gherkin_paused:
        report["gherkin_arm"] = "paused disclosure"
    return report


def test_dual_arm_uncertified_exit_zero_named_semantics(capsys):
    summary, ok = _measure_run_summary(
        _report(unmeasurable=[{"file": "res://ui/hud.gd",
                               "reason": "no_probe_fired"}]),
        attribution_out=None, attribution_usable=False)
    assert ok is True
    assert summary["certification"] == "uncertified"
    assert summary["exit_semantics"] == \
        "artifacts_usable_union_uncertified_dual_arm"
    assert summary["union"]["unmeasurable"][0]["file"] == "res://ui/hud.gd"


def test_invalid_arm_still_failed_exit_one():
    summary, ok = _measure_run_summary(
        _report(gut="invalid"), attribution_out=None,
        attribution_usable=False)
    assert ok is False
    assert summary["certification"] == "unusable"
    assert summary["exit_semantics"] == "failed"


def test_measurable_subset_invalid_still_failed():
    """可测子集内 union 无效（超时/契约违约）不属不可测档 → 仍 failed。"""
    summary, ok = _measure_run_summary(
        _report(measurable_valid=2),  # 3 files, 2 valid
        attribution_out=None, attribution_usable=False)
    assert ok is False
    assert summary["exit_semantics"] == "failed"


def test_no_unmeasurable_means_plain_union_invalid_failed():
    summary, ok = _measure_run_summary(
        _report(union_valid=False, unmeasurable=[]),
        attribution_out=None, attribution_usable=False)
    assert ok is False
    assert summary["exit_semantics"] == "failed"


def test_single_arm_pause_path_unchanged():
    summary, ok = _measure_run_summary(
        _report(gherkin="invalid", gherkin_paused=True),
        attribution_out=None, attribution_usable=False)
    assert ok is True
    assert summary["exit_semantics"] == "single_arm_usable_gherkin_paused"


def test_attribution_path_unchanged():
    summary, ok = _measure_run_summary(
        _report(unmeasurable=[{"file": "x.gd", "reason": "vacuous"}]),
        attribution_out="/tmp/map.json", attribution_usable=True)
    assert ok is True
    assert summary["exit_semantics"] == "artifacts_usable_union_uncertified"


def test_empty_arms_means_no_positive_evidence_failed():
    """双臂档要求正面证据：arms 块为空/缺失（无在场臂）不得按「全臂
    valid」成立——空集上的全称判定是假阳性，仍 failed。"""
    report = {
        "arms": [],
        "union": {
            "valid": False,
            "measurable": {"files": 3, "valid": 3, "all_valid": True},
            "unmeasurable": [{"file": "res://ui/hud.gd",
                              "reason": "no_probe_fired"}],
        },
    }
    summary, ok = _measure_run_summary(
        report, attribution_out=None, attribution_usable=False)
    assert ok is False
    assert summary["exit_semantics"] == "failed"


def test_report_without_union_block_failed(tmp_path, capsys, monkeypatch):
    """复核第四批顺手项（§SPEC-005）：report 没有 union 块 → failed
    （不可测档要求正面证据——measurable.files 非空且全有效；无 union
    块即无正面证据）。"""
    report = {
        "arms": [{"arm": "gut_full", "state": "valid"},
                 {"arm": "gherkin", "state": "valid"}],
        # 无 union 键
    }
    summary, ok = _measure_run_summary(
        report, attribution_out=None, attribution_usable=False)
    assert ok is False
    assert summary["certification"] == "unusable"
    assert summary["exit_semantics"] == "failed"


def test_cmd_level_invalid_arm_exits_one(tmp_path, capsys, monkeypatch):
    """D-001 负对照（cmd 级钉）：臂 invalid 等真失败在 CLI 层仍 exit 1
    （summary 层的 failed 判定经 cmd_measure_run 全程保持非零退出）。"""
    from types import SimpleNamespace

    import godot_qa_toolkit.cli as cli_mod

    report = _report(gut="invalid")
    recipe_path = tmp_path / "recipe.json"
    recipe_path.write_text('{"recipe": 1}', encoding="utf-8")
    monkeypatch.setattr("godot_qa_toolkit.measurement.orchestrator."
                        "run_measurement", lambda *a, **k: report)
    monkeypatch.setattr("godot_qa_toolkit.measurement.recipe.verify_recipe",
                        lambda r: (True, None))
    monkeypatch.setattr(cli_preflight, "_resolve_project_root_or_contract",
                        lambda *a, **k: None)
    monkeypatch.setattr(cli_preflight, "_apply_godot_bin_or_contract",
                        lambda *a, **k: None)
    monkeypatch.setattr(cli_measure_run, "_gd_targets_under_roots",
                        lambda roots: ["/p/calc.gd"])
    monkeypatch.setattr(cli_preflight, "_godot_bin_ready",
                        lambda p: ("/fake/godot", True, ""))
    monkeypatch.setattr(cli_preflight, "_bootstrap_import_or_contract",
                        lambda *a, **k: None)
    monkeypatch.setattr(cli_measure_run, "_attribution_args",
                        lambda a: (None, None, False))
    monkeypatch.setattr(cli_measure_run, "_attribution_usable",
                        lambda *a, **k: False)
    out_file = tmp_path / "report.json"
    args = SimpleNamespace(
        recipe=str(recipe_path), roots=["/p"], project_root=str(tmp_path),
        timeout=300, gherkin_probe_keys=None, evidence_dir=None,
        stability_baseline=None, shard_width=6, gherkin_shards=4,
        shard_log_dir=None, baseline_failures=None, intolerant_tests=None,
        gherkin_repeats=3, test_attribution=False, attribution_out=None,
        attribution_causal=False, arms_parallel=False, gherkin_adaptive=False,
        out=str(out_file))
    rc = cmd_measure_run(args)
    captured = capsys.readouterr()
    assert rc == 1
    payload = json.loads(captured.out)
    assert payload["ok"] is False
    assert payload["summary"]["exit_semantics"] == "failed"
    assert payload["summary"]["certification"] == "unusable"
    assert payload["failures"] == [{"reason": "union invalid or arms invalid"}]
    assert "unmeasurable file" not in captured.err


def test_stderr_lists_unmeasurable_files(tmp_path, capsys, monkeypatch):
    """D-001：uncertified 档 stderr 列不可测文件与原因。"""
    from types import SimpleNamespace

    import godot_qa_toolkit.cli as cli_mod

    report = _report(unmeasurable=[{"file": "res://ui/hud.gd",
                                    "reason": "no_probe_fired"}])
    recipe_path = tmp_path / "recipe.json"
    recipe_path.write_text('{"recipe": 1}', encoding="utf-8")
    monkeypatch.setattr("godot_qa_toolkit.measurement.orchestrator."
                        "run_measurement", lambda *a, **k: report)
    monkeypatch.setattr("godot_qa_toolkit.measurement.recipe.verify_recipe",
                        lambda r: (True, None))
    monkeypatch.setattr(cli_preflight, "_resolve_project_root_or_contract",
                        lambda *a, **k: None)
    monkeypatch.setattr(cli_preflight, "_apply_godot_bin_or_contract",
                        lambda *a, **k: None)
    monkeypatch.setattr(cli_measure_run, "_gd_targets_under_roots",
                        lambda roots: ["/p/calc.gd"])
    monkeypatch.setattr(cli_preflight, "_godot_bin_ready",
                        lambda p: ("/fake/godot", True, ""))
    monkeypatch.setattr(cli_preflight, "_bootstrap_import_or_contract",
                        lambda *a, **k: None)
    monkeypatch.setattr(cli_measure_run, "_attribution_args",
                        lambda a: (None, None, False))
    monkeypatch.setattr(cli_measure_run, "_attribution_usable",
                        lambda *a, **k: False)
    out_file = tmp_path / "report.json"
    args = SimpleNamespace(
        recipe=str(recipe_path), roots=["/p"], project_root=str(tmp_path),
        timeout=300, gherkin_probe_keys=None, evidence_dir=None,
        stability_baseline=None, shard_width=6, gherkin_shards=4,
        shard_log_dir=None, baseline_failures=None, intolerant_tests=None,
        gherkin_repeats=3, test_attribution=False, attribution_out=None,
        attribution_causal=False, arms_parallel=False, gherkin_adaptive=False,
        out=str(out_file))
    rc = cmd_measure_run(args)
    captured = capsys.readouterr()
    assert rc == 0
    assert "unmeasurable file res://ui/hud.gd: no_probe_fired" \
        in captured.err
    assert json.loads(captured.out)["ok"] is True
