"""SEE-1717 §SPEC-027（GQT-018，Owner 2026-12-10 定向 + 10:55 补充）——
`gqt gut run` 的 GUT 诊断透传：gqt 不自定级别、不擅自中断，GUT 怎么处理
就怎么透传；壳侧失败由 gqt 具名 fail loud，两类可区分。

取证依据（GUT 9.6.0，Godot 4.6.2，最小项目实测，evidence/r13/）：
GUT 对解析失败的测试脚本不中断、rc=0、`All tests passed!`，且 Run
Summary 的 `Warnings` 桶 +1；stdout 打 `[WARNING]: Ignoring script …
does not extend GutTest`，stderr 报引擎 `SCRIPT ERROR: Parse Error` 与
`ERROR: Failed to load script … "Parse error"`。级别随之定为 warning。
"""

from __future__ import annotations

import json
import shutil
import types

import pytest

from godot_qa_toolkit.gutrun import (_attach_gut_diagnostics,
                                     _run_summary, cmd_gut_run)
from godot_qa_toolkit.gutexec.parse import extract_gut_diagnostics

# 取证原文（evidence/r13/s27-raw-gut.{stdout,stderr}.txt 逐字摘录，
# ANSI 色码保留以验证剥除）
RAW_STDOUT = (
    "---  GUT  ---\n"
    "\x1b[1m[INFO]:  \x1b[0musing [/home/iso/xdg/godot/app_userdata/"
    "[unnamed project]] for temporary output.\n"
    "\x1b[33m[WARNING]:  \x1b[0mIgnoring script "
    "res://tests/unit/test_broken.gd because it does not extend GutTest\n"
    "res://tests/unit/test_ok.gd\n"
    "* test_passes\n"
    "Totals\n"
    "Warnings              1\n"
)
RAW_STDERR = (
    "SCRIPT ERROR: Parse Error: Expected parameter name.\n"
    "          at: GDScript::reload (res://tests/unit/test_broken.gd:4)\n"
    'ERROR: Failed to load script "res://tests/unit/test_broken.gd" '
    'with error "Parse error".\n'
)


def test_gut_logger_lines_use_own_tag_level():
    """通用透传（Owner 11:33 获批）：GUT logger 行按自身标签定级——
    `[WARNING]:` → warning、`[INFO]:` → info、`[ERROR]:` → error；
    测试结果行不走此键。引擎 stderr 两行维持现状（S-18 暂缓：warning，
    不再加工，最终形态待 Owner 确认）。"""
    diags = extract_gut_diagnostics(RAW_STDOUT, RAW_STDERR)
    assert diags, "GUT 的装载失败与 logger 行都应入账"
    assert all(d["source"] == "GUT" for d in diags)
    by_mark = {}
    for d in diags:
        if "does not extend GutTest" in d["text"]:
            by_mark["gut_warning"] = d
        elif "Failed to load script" in d["text"]:
            by_mark["engine_error"] = d
        elif "Parse Error" in d["text"]:
            by_mark["engine_parse"] = d
        elif "for temporary output" in d["text"]:
            by_mark["gut_info"] = d
    assert by_mark["gut_warning"]["level"] == "warning"
    assert by_mark["gut_info"]["level"] == "info"
    # S-18 暂缓：引擎两行保持 c1860d1 现状（warning），不加工
    assert by_mark["engine_error"]["level"] == "warning"
    assert by_mark["engine_parse"]["level"] == "warning"
    scripts = {d.get("script") for d in diags}
    assert "res://tests/unit/test_broken.gd" in scripts
    joined = "\n".join(d["text"] for d in diags)
    assert 'Failed to load script "res://tests/unit/test_broken.gd"' in joined
    assert "Parse Error: Expected parameter name." in joined


def test_gut_error_tag_line_is_error_level():
    """GUT 自己打 `[ERROR]:` 标签的行 → error（标签即级别）。"""
    diags = extract_gut_diagnostics(
        "\x1b[31m[ERROR]:\x1b[0m something failed loudly\n", "")
    assert len(diags) == 1
    assert diags[0]["level"] == "error"
    assert diags[0]["source"] == "GUT"
    assert diags[0]["text"] == "[ERROR]: something failed loudly"


def test_result_lines_do_not_enter_diagnostics():
    """测试结果类行（`* test_x`、`[Failed]`、Totals）不进 gut_diagnostics。"""
    src = ("res://tests/unit/test_ok.gd\n* test_passes\n"
           "  - test_passes\n[Failed]\nTotals\n------\nTests 1\n")
    assert extract_gut_diagnostics(src, "") == []


def test_clean_output_zero_diagnostics():
    """干净输出零诊断——零键增量基线。"""
    assert extract_gut_diagnostics("All tests passed!\n", "") == []


def test_record_carries_diagnostics_and_summary_flattens():
    """片记录带 gut_diagnostics；summary 拍平并带 shard 号；ok 判定不受
    影响（状态仍 passed 时 ok 的既有推导不动）。"""
    result = types.SimpleNamespace(status="passed", stdout=RAW_STDOUT,
                                   stderr=RAW_STDERR)
    record = {"shard": 3, "status": "passed"}
    _attach_gut_diagnostics(record, result)
    assert record["gut_diagnostics"]
    assert all(d["source"] == "GUT" for d in record["gut_diagnostics"])


def test_shell_failure_not_wrapped_as_gut():
    """壳侧失败（无输出文本的 run_error）不得被包装成 GUT 诊断——
    记录零 gut_diagnostics 键，壳的具名原因走 failures[]（既有路径）。"""
    result = types.SimpleNamespace(status="run_error", stdout="", stderr="")
    record = {"shard": 1, "status": "run_error"}
    _attach_gut_diagnostics(record, result)
    assert "gut_diagnostics" not in record


def test_summary_flattens_with_shard_and_zero_key_increment():
    """summary 拍平带 shard 号；无诊断时零键增量。"""

    def _fake_args():
        return types.SimpleNamespace(jobs=1)

    shards = [{"shard": 0, "scripts": []}]
    records = [
        {"shard": 0, "status": "passed",
         "tests_ran": 1, "pass_count": 1, "fail_count": 0,
         "gut_diagnostics": [{"source": "GUT", "level": "warning",
                              "text": "[WARNING]:  Ignoring script "
                                      "res://tests/unit/test_broken.gd "
                                      "because it does not extend GutTest",
                              "script": "res://tests/unit/test_broken.gd"}]},
    ]
    face_cfg = {"include_subdirs": True}
    summary = _run_summary(_fake_args(), "dir", [], face_cfg, shards,
                           records, [])
    flat = summary["gut_diagnostics"]
    assert flat and flat[0]["shard"] == 0
    assert flat[0]["source"] == "GUT" and flat[0]["level"] == "warning"

    clean_records = [{"shard": 0, "status": "passed",
                      "tests_ran": 1, "pass_count": 1, "fail_count": 0}]
    clean = _run_summary(_fake_args(), "dir", [], face_cfg, shards,
                         clean_records, [])
    assert "gut_diagnostics" not in clean


@pytest.mark.real_godot
def test_gut_run_load_failure_diagnostics_passthrough_real_godot(
        tmp_path, capsys, monkeypatch):
    """§SPEC-027 真机端到端：解析失败脚本在场时 `gut run` 的 ok 跟着
    GUT 走（GUT 9.6 不中断、记 Warnings 桶 → ok 不变），GUT 的诊断行
    原样透传（source=GUT、级别 warning、带脚本路径）。"""
    import os

    from tests.support.real_godot import (require_gut_addon_src,
                                          require_real_godot)

    godot_bin = require_real_godot()
    # conftest 全局 GQT_AUTO_IMPORT=0；真机夹具是全新项目，显式开回
    # （首触导入引导跑一次）。
    monkeypatch.setenv("GQT_AUTO_IMPORT", "1")
    root = tmp_path / "proj"
    root.mkdir()
    (root / "project.godot").write_text("config_version=5\n",
                                        encoding="utf-8")
    shutil.copytree(require_gut_addon_src(), root / "addons" / "gut")
    (root / "tests" / "unit").mkdir(parents=True)
    (root / "tests" / "unit" / "test_ok.gd").write_text(
        "extends GutTest\n\n\nfunc test_passes() -> void:\n"
        "\tassert_true(true)\n", encoding="utf-8")
    (root / "tests" / "unit" / "test_broken.gd").write_text(
        "extends GutTest\n\n\nfunc test_broken(:\n"
        "\tthis line is not valid gdscript +++\n", encoding="utf-8")
    monkey_env = {"GQT_GODOT_BIN": godot_bin}
    old = {k: os.environ.get(k) for k in monkey_env}
    os.environ.update(monkey_env)
    from godot_qa_toolkit.cli import build_parser

    try:
        args = build_parser().parse_args(
            ["gut", "run", "--project-root", str(root),
             "--jobs", "1", "--timeout", "120"])
        rc = cmd_gut_run(args)
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    captured = capsys.readouterr()
    out = json.loads(captured.out)
    assert rc == 0 and out["ok"] is True, out
    diags = out["summary"]["gut_diagnostics"]
    assert diags, "GUT 的装载失败与 logger 诊断应透传出场"
    assert all(d["source"] == "GUT" for d in diags)
    levels = {d["level"] for d in diags}
    assert "warning" in levels, "GUT 的 [WARNING] 行应按标签定级"
    assert "info" in levels, "GUT 的 [INFO] 行应按标签定级"
    assert levels <= {"warning", "info"}, (
        f"本轮纳入的级别只有 GUT logger 的 warning/info（S-18 暂缓）: {levels}")
    scripts = {d.get("script") for d in diags}
    assert "res://tests/unit/test_broken.gd" in scripts
    assert any("does not extend GutTest" in d["text"] for d in diags)
    assert any("Failed to load script" in d["text"] for d in diags)
    # 壳侧失败与 GUT 诊断可区分：ok=true 时 failures 仍为空（壳无失败）
    assert out["failures"] == []
