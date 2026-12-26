"""SEE-1667 编码第二批 S6（§SPEC-018 / D-004）：② 同类漏网点收口。

(a) parity worker 单文件解析/读盘异常隔离为 read_error 记账（KOL 全树
    实测 gd2py SyntaxError 穿池裸 traceback → 现在单个 JSON、零
    traceback、异常文件进 read_error）；
(b) ams.load_map 顶层非对象（JSON 数组）具名拒绝（SelectionError
    → 调用方信封 exit 1），不再裸 AttributeError。
"""


from __future__ import annotations
from godot_qa_toolkit.attrmap import map_source as ams

import json
from pathlib import Path

from godot_qa_toolkit.cli import main as cli_main
from godot_qa_toolkit import cli_preflight


def test_parity_worker_exception_isolated_as_read_error(tmp_path, capsys,
                                                        monkeypatch):
    """worker 对单文件异常隔离进 read_error 记账（不炸池），单 JSON 零
    traceback；其余文件照常出分。SEE-1769 §SPEC-003 后 `var from` 形态
    已可测，worker 异常人群改以替身驱动钉住隔离机器本身。"""
    import godot_qa_toolkit.complexity.parity as parity_mod

    good = tmp_path / "good.gd"
    good.write_text("func ok(x):\n\treturn x\n", encoding="utf-8")
    bad = tmp_path / "bad.gd"
    bad.write_text("func probe() -> int:\n\treturn 1\n", encoding="utf-8")
    report = tmp_path / "parity.json"

    real_inner = parity_mod._parity_file_task_inner

    def _boom_for_bad(path, label):
        if Path(label).name == "bad.gd":
            raise RuntimeError("worker substitute boom")
        return real_inner(path, label)

    monkeypatch.setattr(parity_mod, "_parity_file_task_inner",
                        _boom_for_bad)
    rc = cli_main(["measure", "parity", str(tmp_path),
                   "--project-root", str(tmp_path),
                   "--report", str(report)])
    captured = capsys.readouterr()
    doc = json.loads(captured.out)
    assert rc == 0
    assert doc["ok"] is True
    assert "Traceback" not in captured.err
    by_file = {f["file"]: f for f in doc["files"]}
    # worker 异常隔离进 read_error 记账（parity.py §SPEC-018a 注释口径）
    assert by_file["bad.gd"]["parse"] == "read_error"
    assert doc["summary"]["read_error"] >= 1
    assert by_file["good.gd"]["parse"] == "ok"


def test_load_map_rejects_non_object_top_level(tmp_path):
    """§SPEC-018(b)：JSON 数组顶层 → SelectionError 具名失败（修前裸
    AttributeError）；合法对象仍通过。"""
    import pytest


    from godot_qa_toolkit.attrmap.map_source import SelectionError
    from godot_qa_toolkit.attrmap.map_source import load_map

    arr = tmp_path / "map.json"
    arr.write_text('[{"not": "a map"}]', encoding="utf-8")
    with pytest.raises(SelectionError) as ei:
        load_map(arr)
    assert "top-level JSON must be an object" in str(ei.value)

    scalar = tmp_path / "scalar.json"
    scalar.write_text('42', encoding="utf-8")
    with pytest.raises(SelectionError):
        load_map(scalar)

    ok_map = tmp_path / "ok.json"
    ok_map.write_text(json.dumps({
        "schema_version": "test-attribution/7",
        "arms": {"gut_full": {}},
    }), encoding="utf-8")
    assert load_map(ok_map)["schema_version"] == "test-attribution/7"


def test_risk_with_array_map_named_envelope(tmp_path, monkeypatch, capsys):
    """经 risk 入口读数组地图：具名失败信封 exit 1、单 JSON、零
    traceback（不再裸 AttributeError 穿 CLI）。"""
    proj = tmp_path / "game"
    proj.mkdir()
    (proj / "project.godot").write_text("x", encoding="utf-8")
    (proj / "a.gd").write_text("extends RefCounted\n", encoding="utf-8")
    (proj / ".qa-cache").mkdir()
    (proj / ".qa-cache" / "attribution-map.json").write_text(
        '[]', encoding="utf-8")
    monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
    monkeypatch.setattr("godot_qa_toolkit.cli_preflight._apply_godot_bin_or_contract",
                        lambda *a, **k: None)
    rc = cli_main(["measure", "risk", "a.gd", "--project-root", str(proj),
                   "--report", str(tmp_path / "r.json")])
    captured = capsys.readouterr()
    doc = json.loads(captured.out)
    assert rc == 1
    assert doc["ok"] is False
    assert "Traceback" not in captured.err
    assert doc["summary"].get("error") or doc["failures"]
