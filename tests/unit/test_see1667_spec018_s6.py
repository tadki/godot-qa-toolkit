"""SEE-1667 编码第二批 S6（§SPEC-018 / D-004）：② 同类漏网点收口。

(a) parity worker 单文件解析/读盘异常隔离为 read_error 记账（KOL 全树
    实测 gd2py SyntaxError 穿池裸 traceback → 现在单个 JSON、零
    traceback、异常文件进 read_error）；
(b) truth_select.load_map 顶层非对象（JSON 数组）具名拒绝（SelectionError
    → 调用方信封 exit 1），不再裸 AttributeError。
"""

from __future__ import annotations

import json

from godot_qa_toolkit.cli import main as cli_main


def test_parity_worker_exception_isolated_as_convert_error(tmp_path, capsys):
    """worker 对无法 gd2py 转换的文件异常隔离进 read_error，单 JSON 零
    traceback；其余文件照常出分。"""
    good = tmp_path / "good.gd"
    good.write_text("func ok(x):\n\treturn x\n", encoding="utf-8")
    bad = tmp_path / "bad.gd"
    bad.write_text("var from = 1\n", encoding="utf-8")  # Python 关键字标识符
    report = tmp_path / "parity.json"
    rc = cli_main(["measure", "parity", str(tmp_path),
                   "--project-root", str(tmp_path),
                   "--report", str(report)])
    captured = capsys.readouterr()
    doc = json.loads(captured.out)
    assert rc == 0
    assert doc["ok"] is True
    assert "Traceback" not in captured.err
    by_file = {f["file"]: f for f in doc["files"]}
    # SEE-1769 §SPEC-009：转换产物校验失败归 convert_error（不再误作 read_error）
    assert by_file["bad.gd"]["parse"] == "convert_error"
    assert doc["summary"]["convert_error"] >= 1
    assert by_file["good.gd"]["parse"] == "ok"


def test_load_map_rejects_non_object_top_level(tmp_path):
    """§SPEC-018(b)：JSON 数组顶层 → SelectionError 具名失败（修前裸
    AttributeError）；合法对象仍通过。"""
    import pytest

    from godot_qa_toolkit.mutation.truth_select import SelectionError, \
        load_map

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
    monkeypatch.setattr("godot_qa_toolkit.cli._apply_godot_bin_or_contract",
                        lambda *a, **k: None)
    rc = cli_main(["measure", "risk", "a.gd", "--project-root", str(proj),
                   "--report", str(tmp_path / "r.json")])
    captured = capsys.readouterr()
    doc = json.loads(captured.out)
    assert rc == 1
    assert doc["ok"] is False
    assert "Traceback" not in captured.err
    assert doc["summary"].get("error") or doc["failures"]
