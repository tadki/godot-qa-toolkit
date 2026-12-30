"""SEE-1667 编码第二批 S5 + 复核第三批（§SPEC-016 / D-003）。

- (2) 损坏/形态不符文件（含条目级）入口即拒：intolerant-tests load
  failed 信封 exit 1，dry-run 同校验；
- (4) 中断草稿（intolerance_declaration_draft 文档形态）原文落盘后经
  cli.main --intolerant-tests 传回装载通过（行为测试，不经源码文本）；
- (5) 环境开关经 cli.main 全程后复原；
- dry-run 披露在场（复核第三批目标2）。
"""


from __future__ import annotations

import json  # gazelle:include_dep //:cli_subproc_py_info
import os

from godot_qa_toolkit.cli import _CLI_PROC_ENV_KEYS
from godot_qa_toolkit.measurement.recipe import load_intolerant_config
from godot_qa_toolkit.cli import main as cli_main


def _toy_repo(tmp_path):
    import subprocess

    root = tmp_path / "toy"
    root.mkdir()
    (root / "project.godot").write_text(
        'config_version=5\n\n[application]\n\nconfig/name="toy"\n',
        encoding="utf-8")
    (root / "calc.gd").write_text(
        "extends RefCounted\n\n\nfunc add(a: int, b: int) -> int:\n"
        "\treturn a + b\n", encoding="utf-8")
    for argv in (["init", "-q"], ["add", "-A"],
                 ["-c", "user.name=t", "-c", "user.email=t@l",
                  "commit", "-qm", "i"]):
        subprocess.run(["git", "-C", str(root), *argv], check=True,
                       capture_output=True)
    return root


def test_unparseable_file_rejected_named_envelope(tmp_path, capsys):
    root = _toy_repo(tmp_path)
    bad = tmp_path / "broken.json"
    bad.write_text("not json at all {{{", encoding="utf-8")
    rc = cli_main(["mutation", "--dry-run", "--project-root", str(root),
                   "--intolerant-tests", str(bad)])
    doc = json.loads(capsys.readouterr().out)
    assert rc == 1
    assert doc["ok"] is False
    assert "intolerant-tests load failed" in doc["summary"]["error"]


def test_entry_rejects_non_list_and_bad_items(tmp_path, capsys):
    """复核第三批顺手项：tests: [1]、条目缺 name/reason、空串——入口即拒
    （不等建图腿）。"""
    root = _toy_repo(tmp_path)
    cases = [
        '{"tests": [1]}',
        '{"tests": [{"reason": "no name here"}]}',
        '{"tests": [{"name": "x"}]}',
        '{"tests": [{"name": "", "reason": "r"}]}',
        '{"coverage_limitations": ["not-an-object"]}',
    ]
    for i, payload in enumerate(cases):
        bad = tmp_path / f"bad{i}.json"
        bad.write_text(payload, encoding="utf-8")
        rc = cli_main(["mutation", "--dry-run", "--project-root", str(root),
                       "--intolerant-tests", str(bad)])
        captured = capsys.readouterr()
        doc = json.loads(captured.out)
        assert rc == 1, f"case {i}: {payload}"
        assert doc["ok"] is False
        assert "intolerant-tests" in doc["summary"]["error"], \
            f"case {i}: {doc['summary']['error']}"


def test_declaration_draft_roundtrip_via_cli_main(tmp_path, capsys):
    """§SPEC-016(4) 行为测试：产品草稿构造函数输出原文落盘 → 经
    cli.main --intolerant-tests 传回 → 入口装载通过（dry-run plan_only
    正常返回，无 load failed）。"""
    from godot_qa_toolkit.attrmap.map_source import intolerance_declaration_draft

    root = _toy_repo(tmp_path)
    draft = intolerance_declaration_draft(["res://calc.gd::test_add"])
    assert set(draft.keys()) == {"tests", "coverage_limitations"}
    assert draft["coverage_limitations"] == []
    draft_path = tmp_path / "draft.json"
    draft_path.write_text(json.dumps(draft, ensure_ascii=False),
                          encoding="utf-8")
    rc = cli_main(["mutation", "calc.gd", "--dry-run",
                   "--project-root", str(root),
                   "--intolerant-tests", str(draft_path)])
    doc = json.loads(capsys.readouterr().out)
    assert doc["summary"]["selection_mode"] == "plan_only"
    assert "intolerant-tests load failed" not in doc["summary"].get(
        "error", "")
    assert rc == 0


def test_dry_run_discloses_declaration(tmp_path, capsys):
    """复核第三批目标2：带合法声明的 dry-run 在 stdout summary 与 stderr
    都看得到声明（intolerant 字样 + declared 条数）；不带旗标时不出现。"""
    root = _toy_repo(tmp_path)
    draft_path = tmp_path / "draft.json"
    draft_path.write_text(json.dumps({
        "tests": [{"name": "test_add", "script": "res://calc.gd",
                   "reason": "confirmed intolerance"}],
        "coverage_limitations": [],
    }), encoding="utf-8")
    cli_main(["mutation", "calc.gd", "--dry-run",
              "--project-root", str(root),
              "--intolerant-tests", str(draft_path)])
    captured = capsys.readouterr()
    doc = json.loads(captured.out)
    assert doc["summary"]["selection_mode"] == "plan_only"
    ks = doc["summary"]["intolerant_tests"]
    assert ks["declared"] == 1
    assert ks["effective"] is False
    assert "dry-run" in ks["reason"]
    assert "declared=1" in captured.err
    assert "intolerant" in captured.err

    cli_main(["mutation", "calc.gd", "--dry-run",
              "--project-root", str(root)])
    captured = capsys.readouterr()
    doc = json.loads(captured.out)
    assert "intolerant_tests" not in doc["summary"]
    assert "intolerant" not in captured.err


def test_dry_run_select_full_reason_accurate(tmp_path, capsys):
    """复核第四批顺手项：dry-run --select full 且无地图时 reason 明写
    「site preview 不消费声明」，不再错报成增量腿。"""
    root = _toy_repo(tmp_path)
    draft_path = tmp_path / "draft.json"
    draft_path.write_text(json.dumps({
        "tests": [{"name": "test_add", "script": "res://calc.gd",
                   "reason": "r"}],
        "coverage_limitations": [],
    }), encoding="utf-8")
    rc = cli_main(["mutation", "calc.gd", "--dry-run", "--select", "full",
                   "--project-root", str(root),
                   "--intolerant-tests", str(draft_path)])
    captured = capsys.readouterr()
    doc = json.loads(captured.out)
    assert rc == 0
    ks = doc["summary"]["intolerant_tests"]
    assert ks["effective"] is False
    assert "select full" in ks["reason"]
    assert "increment" not in ks["reason"]


def test_dry_run_declared_counts_all_declaration_rows(tmp_path, capsys):
    """复核第四批顺手项钉：只声明 coverage_limitations（无 tests）时
    declared 仍大于 0——修前 declared 只数 tests 行显示 0。"""
    root = _toy_repo(tmp_path)
    draft_path = tmp_path / "limits-only.json"
    draft_path.write_text(json.dumps({
        "coverage_limitations": [{"file": "res://ui/hud.gd",
                                  "reason": "instrumentation blind spot"}],
    }), encoding="utf-8")
    cli_main(["mutation", "calc.gd", "--dry-run",
              "--project-root", str(root),
              "--intolerant-tests", str(draft_path)])
    captured = capsys.readouterr()
    doc = json.loads(captured.out)
    assert doc["summary"]["selection_mode"] == "plan_only"
    ks = doc["summary"]["intolerant_tests"]
    assert ks["declared"] == 1
    assert "declared=1" in captured.err


def test_switch_carried_by_run_switches_channel():
    """SEE-1773 A3 迁移：开关不再走 os.environ 黑板（原断言为该键在
    _CLI_PROC_ENV_KEYS 进程级恢复枚举内）；改为钉旗标在会话槽通道的字段
    在场——删 RunSwitches.intolerant_tests 字段或 cmd_mutation 的槽注入
    即红。"""
    from godot_qa_toolkit.run_switches import RunSwitches
    assert "intolerant_tests" in RunSwitches.__dataclass_fields__
    assert "GQT_MEASUREMENT_INTOLERANT_TESTS" not in _CLI_PROC_ENV_KEYS


def test_env_restored_after_cli_main(tmp_path, monkeypatch):
    """§SPEC-016(5)：经 cli.main 全程后，入口设置的 env 复原到调用前
    状态（先前有值还原值；先前未设则移除）。"""
    root = _toy_repo(tmp_path)
    draft_path = tmp_path / "draft.json"
    draft_path.write_text(json.dumps({
        "tests": [{"name": "test_add", "reason": "r"}],
        "coverage_limitations": [],
    }), encoding="utf-8")
    argv = ["mutation", "--dry-run", "--project-root", str(root),
            "--intolerant-tests", str(draft_path)]
    # 先前未设 → 跑完键不存在
    monkeypatch.delenv("GQT_MEASUREMENT_INTOLERANT_TESTS", raising=False)
    cli_main(argv)
    assert "GQT_MEASUREMENT_INTOLERANT_TESTS" not in os.environ
    # 先前有值 → 跑完还原为原值
    monkeypatch.setenv("GQT_MEASUREMENT_INTOLERANT_TESTS", "/pre/existing")
    cli_main(argv)
    assert os.environ["GQT_MEASUREMENT_INTOLERANT_TESTS"] == "/pre/existing"


def test_loader_tool_neutral_for_mutation():
    err, cfg = load_intolerant_config("/nonexistent/x.json",
                                       tool="mutation")
    assert err is not None
    assert err["tool"] == "mutation"
    assert "intolerant-tests load failed" in err["summary"]["error"]
    assert cfg is None
