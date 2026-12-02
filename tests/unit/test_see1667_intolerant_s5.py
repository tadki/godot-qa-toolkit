"""SEE-1667 编码第二批 S5（§SPEC-016 / D-003 口径 C）：mutation
--intolerant-tests 接通消费 + 入口校验 + 披露。

- (2) 损坏/形态不符文件入口即拒（intolerant-tests load failed 信封
  exit 1），dry-run 同校验；
- (1) env 开关在入口设置（plan 门之前），会建图的形态到达消费点；
- (3) 输出具名披露声明数/生效数/原因（dry-run 明写未生效）；
- (4) 建图中断草稿行形与装载器同构（name/reason/script）；
- (5) 环境开关命令结束恢复（_CLI_PROC_ENV_KEYS finally）。
"""

from __future__ import annotations

import json

from godot_qa_toolkit.cli import _CLI_PROC_ENV_KEYS, _load_intolerant_config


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


def test_malformed_file_rejected_at_entry_even_dry_run(tmp_path, capsys):
    root = _toy_repo(tmp_path)
    bad = tmp_path / "bad.json"
    bad.write_text('{"tests": "not-a-list"}', encoding="utf-8")
    rc = cli_main_rc(["mutation", "--dry-run", "--project-root", str(root),
                      "--intolerant-tests", str(bad)])
    doc = json.loads(capsys.readouterr().out)
    assert rc == 1
    assert doc["ok"] is False
    assert "intolerant-tests load failed" in doc["summary"]["error"] \
        or "malformed" in doc["summary"]["error"] \
        or "intolerant" in doc["summary"]["error"]


def test_unparseable_file_rejected_named_envelope(tmp_path, capsys):
    root = _toy_repo(tmp_path)
    bad = tmp_path / "broken.json"
    bad.write_text("not json at all {{{", encoding="utf-8")
    rc = cli_main_rc(["mutation", "--dry-run", "--project-root", str(root),
                      "--intolerant-tests", str(bad)])
    doc = json.loads(capsys.readouterr().out)
    assert rc == 1
    assert "intolerant-tests load failed" in doc["summary"]["error"]


def test_env_switch_registered_for_process_restore():
    assert "GQT_MEASUREMENT_INTOLERANT_TESTS" in _CLI_PROC_ENV_KEYS


def test_draft_row_shape_matches_loader():
    """(4)：草稿行（truth_select 中断报告写出的形）必须能被装载器
    （orchestrator._parse_intolerant_config 同构校验）接受——name/reason
    必填、script 可选；修前写 "test" 键被装载器按缺 name 拒。"""
    from godot_qa_toolkit.measurement.orchestrator import \
        _parse_intolerant_config
    from godot_qa_toolkit.mutation import truth_select as ts

    newp = ["res://calc.gd::test_add"]
    # 重放 _build_gate_fail_reason 的草稿构造（同键名同形）
    draft = [{"script": p.split("::", 1)[0],
              "name": p.split("::", 1)[1],
              "reason": "suspected_instrumentation_intolerance"} for p in newp]
    import inspect
    src = inspect.getsource(ts._build_gate_fail_reason)
    assert '"name":' in src and '"test":' not in src, \
        "草稿写侧必须用 name 键（装载器契约）"
    tests, scoped, bare, limits = _parse_intolerant_config({"tests": draft})
    assert tests[0]["name"] == "test_add"
    assert scoped == {("res://calc.gd", "test_add")}


def test_loader_tool_neutral_for_mutation():
    err, cfg = _load_intolerant_config("/nonexistent/x.json",
                                       tool="mutation")
    assert err is not None
    assert err["tool"] == "mutation"
    assert "intolerant-tests load failed" in err["summary"]["error"]
    assert cfg is None


def cli_main_rc(argv):
    from godot_qa_toolkit.cli import main as cli_main

    return cli_main(argv)


def capsus_read(capsys):
    return capsys.readouterr().out
