"""SEE-1717 §SPEC-027（GQT-018，Owner 终裁：只传 error 级）—— `gqt gut
run` 的诊断透传：

- GUT 自己的 ``[ERROR]:`` 行：source=GUT、level=error，原样透传；
- Godot 引擎 stderr 的 error 行（``SCRIPT ERROR: …`` / ``ERROR: …``）：
  source=Godot、level=error，原样透传——GUT 的 tracker 跟踪不到的
  错误，Godot 的原话（含 ``at: … (res://…:行号)`` 位置行）必须传出来；
- 低于 error 的 GUT 标签（``[WARNING]:`` / ``[INFO]:``）暂不传；
- 测试结果类行（``Failed`` 等）走 ``failures[]``，不进诊断；
- ``ok`` 与退出码跟 GUT 走：GUT 9.6.0 实测（evidence/r13/）对装载
  失败不中断、rc=0，故 ``ok`` 不变；
- 壳侧失败（分片/槽位/拉起/超时/聚合）不进诊断，由 gqt 具名 reason
  走 ``failures[]``——两类可区分。
"""

from __future__ import annotations

import json
import os
import shutil
import types

import pytest

from godot_qa_toolkit.gutrun import _run_summary, cmd_gut_run
from godot_qa_toolkit.gutexec import diagnostics
from godot_qa_toolkit.gutexec import perf
from godot_qa_toolkit.gutexec.parse import extract_gut_diagnostics


from tests.support.perf_fixtures import fix_abundant_snapshot as _fix_abundant_snapshot


def test_abundant_snapshot_fixture_pins_cores_host_independent(
        tmp_path, monkeypatch):
    """SEE-1822 回归钉（快车道）：真机例的充足快照夹具核数必须宿主无关
    （§SPEC-024 口径钉常量）——核数随 `os.cpu_count()` 时，4 核宿主的
    CPU 维预算（25% 余量 → k_cpu=3//2=1）会把显式 `--jobs 4` 钳成单片
    退冷通道，`scripts_dropped` 随之消失（2026-12-26 真机 CI 两例红）。
    行为断言走公开计划入口：模拟 4 核宿主装上夹具快照后，`gut_run`
    `--jobs 4` 的授予片数不得低于请求。"""
    monkeypatch.setattr(os, "cpu_count", lambda: 4)
    _fix_abundant_snapshot(monkeypatch)
    plan = perf.resolve_entry_plan("gut_run", {
        "entry": "gut_run", "units": {"shard": 4}, "requested_jobs": 4,
        "timeout_s": 120, "project_root": str(tmp_path)})
    with perf.hold(plan):
        pass  # 即取即放：租约在 with 退出时释放
    assert plan["run"]["shards"]["shard"] == 4, plan["run"]["shards"]
    assert plan["effective"]["clamped"] is False, plan["effective"]


def _attach(record, result, channel="cold"):
    """产品落点 `gutrun._land_shard_diagnostics` 本身（CR-M5：不得用测试
    内复制品替身——落点语义（含无诊断零键增量）由产品代码自证）。"""
    from godot_qa_toolkit.gutrun import _land_shard_diagnostics
    _land_shard_diagnostics(record, result, channel)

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


def test_resident_merged_log_diagnostics_extracted():
    """S-23 + H-1（Harden）：常驻片腿日志合流（stdout=引擎+GUT 合流面、
    stderr 恒空）——resident 通道下引擎 error 块从 stdout 提取，条目
    集合与冷通道形态**逐条一致**（顺序、文本、来源、脚本归属、级别
    全等，不只是来源/级别）；诊断缺失或形态漂移即 RED（2902c91 只扫
    stderr；e3194dc 首版只断言来源与级别）。"""
    result = types.SimpleNamespace(status="passed",
                                   stdout=RAW_STDOUT + RAW_STDERR,
                                   stderr="")
    record = {"shard": 2, "status": "passed"}
    _attach(record, result, channel="resident")
    diags = record["gut_diagnostics"]
    # 冷通道参照形态：同一组取证原文按冷通道分离流（GUT→stdout、
    # 引擎→stderr）提取——合流提取不得改变条目集合。
    cold = extract_gut_diagnostics(RAW_STDOUT, RAW_STDERR)
    assert cold, "冷通道参照本身必须产出诊断条目"
    assert diags == cold, (diags, cold)


def test_cold_channel_ignores_engine_blocks_in_stdout():
    """冷通道保持既有口径：引擎块只从 stderr 提取——同一份合流文本放
    在 stdout、stderr 留空时零诊断（对 2902c91 逐字节一致的前提）。"""
    result = types.SimpleNamespace(status="passed",
                                   stdout=RAW_STDOUT + RAW_STDERR,
                                   stderr="")
    record = {"shard": 0, "status": "passed"}
    _attach(record, result, channel="cold")
    assert "gut_diagnostics" not in record


def test_gut_error_tag_line_is_error_level():
    """GUT 自己打 `[ERROR]:` 标签的行 → error，source=GUT。"""
    diags = extract_gut_diagnostics(
        "\x1b[31m[ERROR]:\x1b[0m something failed loudly\n", "")
    assert len(diags) == 1
    assert diags[0]["level"] == "error"
    assert diags[0]["source"] == "GUT"
    assert diags[0]["text"] == "[ERROR]: something failed loudly"


def test_godot_error_lines_passed_with_godot_source():
    """Godot 引擎 stderr 的 error 块（头行 + at: 位置行）→ source=godot、
    level=error、带脚本路径——GUT tracker 跟踪不到的错误原话传出；
    backtrace 帧行不逐条透传。"""
    stderr = (
        "SCRIPT ERROR: Parse Error: Expected parameter name.\n"
        "          at: GDScript::reload (res://tests/unit/test_broken.gd:4)\n"
        "          GDScript backtrace (most recent call first):\n"
        "              [0] _parse_script "
        "(res://addons/gut/test_collector.gd:76)\n"
        "              [1] add_script (res://addons/gut/gut.gd:1053)\n"
        'ERROR: Failed to load script "res://tests/unit/test_broken.gd" '
        'with error "Parse error".\n'
    )
    diags = extract_gut_diagnostics("", stderr)
    assert len(diags) == 3, diags
    assert all(d["source"] == "godot" for d in diags)
    assert all(d["level"] == "error" for d in diags)
    texts = [d["text"] for d in diags]
    assert texts[0] == ("SCRIPT ERROR: Parse Error: "
                        "Expected parameter name.")
    assert texts[1] == ("          at: GDScript::reload "
                        "(res://tests/unit/test_broken.gd:4)")
    assert texts[2] == ('ERROR: Failed to load script '
                        '"res://tests/unit/test_broken.gd" with error '
                        '"Parse error".')
    scripts = {d.get("script") for d in diags}
    assert "res://tests/unit/test_broken.gd" in scripts
    assert not any("test_collector" in d["text"] for d in diags), \
        "backtrace 帧行不逐条透传"


def test_engine_error_block_attributed_to_tests_not_passed():
    """归属规则（修订 67 S-20 收紧）：调用栈帧落在测试面且函数名以
    `test` 开头的引擎错误块不重复列——测试失败时 §SPEC-015 已在
    failures[].detail，全绿的跑不列被断言为预期的 push_error。"""
    stderr = (
        "SCRIPT ERROR: assert_always: expected push_error\n"
        "          at: GDScript::push_error (res://tests/unit/test_ok.gd:6)\n"
        "          GDScript backtrace (most recent call first):\n"
        "              [0] test_pushes (res://tests/unit/test_ok.gd:7)\n"
    )
    assert extract_gut_diagnostics("", stderr) == []


def test_engine_error_in_test_file_non_test_func_passes_through():
    """S-20：帧行在测试文件里但函数名不以 `test` 开头（装载期 `_init`）
    的引擎错误块不算归属到测试——必须透传（此前实现整块跳过会静默
    丢掉装载测试脚本时的引擎错误）。"""
    stderr = (
        "SCRIPT ERROR: Parse Error: bad init\n"
        "          at: GDScript::reload "
        "(res://tests/unit/test_widget.gd:3)\n"
        "          GDScript backtrace (most recent call first):\n"
        "              [0] _init (res://tests/unit/test_widget.gd:5)\n"
    )
    diags = extract_gut_diagnostics("", stderr)
    assert len(diags) == 2, diags
    assert all(d["source"] == "godot" and d["level"] == "error"
               for d in diags)
    assert diags[0]["text"].startswith("SCRIPT ERROR: Parse Error: bad init")
    assert diags[0]["script"] == "res://tests/unit/test_widget.gd"
    assert "at: GDScript::reload" in diags[1]["text"]


def test_user_error_variants_are_godot_source():
    """`USER ERROR:` / `USER SCRIPT ERROR:` 同走 godot 来源。"""
    diags = extract_gut_diagnostics(
        "", "USER ERROR: boom\nUSER SCRIPT ERROR: boom again\n")
    assert [d["source"] for d in diags] == ["godot", "godot"]
    assert all(d["level"] == "error" for d in diags)


def test_sub_error_gut_tags_not_passed():
    """GUT 的 `[WARNING]:` / `[INFO]:` 行（低于 error）暂不传。"""
    diags = extract_gut_diagnostics(RAW_STDOUT, "")
    assert diags == [], "低于 error 的 GUT 标签不透传"


def test_gut_error_lines_deduplicated_by_text():
    """S-21：GUT `[ERROR]:` 行按文本去重——同一行出现两次只出一条
    （恢复 a2d55cf 的语义；拆分时曾丢失）。"""
    line = "\x1b[31m[ERROR]:\x1b[0m duplicate boom\n"
    diags = extract_gut_diagnostics(line + line, "")
    assert len(diags) == 1, diags
    assert diags[0]["level"] == "error" and diags[0]["source"] == "GUT"
    assert diags[0]["text"] == "[ERROR]: duplicate boom"


def test_engine_block_lines_deduplicated_by_text():
    """引擎块的头行文本去重同样在场（两处同口径）。"""
    stderr = "ERROR: same load failure\nERROR: same load failure\n"
    diags = extract_gut_diagnostics("", stderr)
    assert len(diags) == 1, diags
    assert diags[0]["text"] == "ERROR: same load failure"


def test_result_lines_do_not_enter_diagnostics():
    """测试结果类行（`* test_x`、`[Failed]`、Totals）不进 gut_diagnostics。"""
    src = ("res://tests/unit/test_ok.gd\n* test_passes\n"
           "  - test_passes\n[Failed]\nTotals\n------\nTests 1\n")
    assert extract_gut_diagnostics(src, "") == []


def test_record_carries_diagnostics_with_sources():
    """片记录带 gut_diagnostics（引擎来源在场），summary 拍平带 shard。"""
    result = types.SimpleNamespace(status="passed", stdout=RAW_STDOUT,
                                   stderr=RAW_STDERR)
    record = {"shard": 3, "status": "passed"}
    _attach(record, result)
    sources = {d["source"] for d in record["gut_diagnostics"]}
    assert sources == {"godot"}


def test_shell_failure_not_wrapped_as_gut():
    """壳侧失败（无输出文本的 run_error）不得被包装成诊断——记录零
    gut_diagnostics 键，壳的具名原因走 failures[]（既有路径）。"""
    result = types.SimpleNamespace(status="run_error", stdout="", stderr="")
    record = {"shard": 1, "status": "run_error"}
    _attach(record, result)
    assert "gut_diagnostics" not in record


def test_summary_flattens_with_shard_and_zero_key_increment():
    """summary 拍平带 shard 号；无诊断时零键增量。"""

    def _fake_args():
        return types.SimpleNamespace(jobs=1)

    shards = [{"shard": 0, "scripts": []}]
    records = [
        {"shard": 0, "status": "passed",
         "tests_ran": 1, "pass_count": 1, "fail_count": 0,
         "gut_diagnostics": [{"source": "godot", "level": "error",
                              "text": "SCRIPT ERROR: Parse Error: x",
                              "script": "res://tests/unit/test_broken.gd"}]},
    ]
    face_cfg = {"include_subdirs": True}
    summary = _run_summary(_fake_args(), "dir", [], face_cfg, shards,
                           records, [])
    flat = summary["gut_diagnostics"]
    assert flat and flat[0]["shard"] == 0
    assert flat[0]["source"] == "godot" and flat[0]["level"] == "error"

    clean_records = [{"shard": 0, "status": "passed",
                      "tests_ran": 1, "pass_count": 1, "fail_count": 0}]
    clean = _run_summary(_fake_args(), "dir", [], face_cfg, shards,
                         clean_records, [])
    assert "gut_diagnostics" not in clean








# load() 非 null 但 can_instantiate()==false 的包装脚本（extends 目标缺失，
# SEE-1615 §SPEC-HANG 的 KOL 实测形态）










