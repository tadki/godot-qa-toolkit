"""SEE-1754 §SPEC-019①（QA D-006）：plan-only / 缺位点数的单文件 dry-run
也必须携带 `summary.plan.eta` 的 unavailable 对象（null 时长 + 具名
reasons）并在 stderr 恰好输出一行对应 ETA 摘要——诚实性边界对所有
dry-run 输出形态一致，不新增引擎/GUT 调用。
"""


from __future__ import annotations

import argparse

import godot_qa_toolkit.cli as cli
from godot_qa_toolkit import cli_preflight
from godot_qa_toolkit import cli_envelope


def _capture(monkeypatch):
    captured: dict = {}
    monkeypatch.setattr(cli_envelope, "_emit",
                        lambda result: captured.update(result) or 1)
    return captured


def _plan_only_args(tmp_path) -> argparse.Namespace:
    """无地图 + 非 full 模式的单文件 dry-run → plan_only 早退形态
    （与 SEE-1623 M7 契约测试同构）。"""
    root = tmp_path / "proj"
    root.mkdir()
    (root / "project.godot").write_text(
        'config_version=5\n[application]\nconfig/name="m7"\n')
    (root / "calc.gd").write_text(
        "extends RefCounted\n\nfunc add(a, b):\n\treturn a + b\n")
    return argparse.Namespace(
        project_root=str(root), files=[str(root / "calc.gd")],
        tests=None, select_mode="line", dry_run=True,
        attribution_map=None, auto_prepare=False, timeout=600)


def test_plan_only_dry_run_carries_unavailable_eta(tmp_path, monkeypatch):
    captured = _capture(monkeypatch)
    cli._plan_gate_mutation(_plan_only_args(tmp_path))
    assert captured.get("summary", {}).get("selection_mode") == "plan_only"
    eta = captured["summary"]["plan"]["eta"]
    assert eta["schema"] == "gqt-mutation-eta/1"
    assert eta["scope"] == "command_wall"
    assert eta["status"] == "unavailable"
    assert eta["estimate_s"] is None and eta["range_s"] is None
    assert eta["reasons"], "unavailable 形态必须具名 reasons"


def test_plan_only_dry_run_stderr_has_exactly_one_eta_line(
        tmp_path, monkeypatch, capsys):
    captured = _capture(monkeypatch)
    cli._plan_gate_mutation(_plan_only_args(tmp_path))
    assert captured.get("summary", {}).get("selection_mode") == "plan_only"
    err = capsys.readouterr().err
    lines = [ln for ln in err.splitlines()
             if ln.startswith("mutation ETA:")]
    assert len(lines) == 1, f"stderr ETA 行数={len(lines)}：{lines}"
    assert "unavailable" in lines[0]
