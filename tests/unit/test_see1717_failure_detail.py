"""SEE-1717 §SPEC-015 — 失败明细（GQT-001）。

`failures[].detail` 透出断言消息与引擎错误片段（两套失败夹具：断言失败
与引擎运行时错误——样本取自真实 GUT 运行捕获，见 evidence/r4/
probe-gut-stream.out）。gherkin run 的 `Unexpected Errors:` 形态补引擎
续行与 backtrace 归属的 ERROR 首行；reason 首条断言消息语义不变。
"""


from __future__ import annotations

import types

from godot_qa_toolkit.gutexec.parse import extract_failure_details
from godot_qa_toolkit.gherkin.run import _failure_details

# 真实捕获样本（KOL 夹具 test_failing_probe.gd 一次运行；ANSI 已剥）：
# 夹具一 test_plain_assert_failure = 断言失败；夹具二 test_runtime_error_failure
# = 引擎运行时错误（get_node 未命中 → 引擎 ERROR + Unexpected Errors 块）。
STDOUT_SAMPLE = """\
res://tests/unit/see1717probe4/test_failing_probe.gd
* test_plain_assert_failure
    [Failed]:  [2] expected to equal [3]:  deliberate failure for detail transparency check
      at line 7
* test_runtime_error_failure
    [Failed]:  unreachable: get_node null check
      at line 12
    [Failed]:  Unexpected Errors:
    [1] <engine-0>Method/function failed. Returning: nullptr
      at line -1
0/2 passed.

==============================================
= Run Summary
==============================================
res://tests/unit/see1717probe4/test_failing_probe.gd
- test_plain_assert_failure
    [Failed]:  [2] expected to equal [3]:  deliberate failure for detail transparency check
          at line 7
- test_runtime_error_failure
    [Failed]:  unreachable: get_node null check
          at line 12
"""

STDERR_SAMPLE = """\
ERROR: Node not found: "/root/definitely_not_a_node_see1717" (absolute path attempted from "/root/GutRunner/@Node@13").
   at: get_node (scene/main/node.cpp:1960)
   GDScript backtrace (most recent call first):
       [0] test_runtime_error_failure (res://tests/unit/see1717probe4/test_failing_probe.gd:11)
       [1] _run_test (res://addons/gut/gut.gd:615)
"""


def test_assert_failure_detail_has_message():
    d = extract_failure_details(STDOUT_SAMPLE)
    assert "deliberate failure for detail transparency check" in \
        d["test_plain_assert_failure"]
    assert "at line 7" in d["test_plain_assert_failure"]
    # 断言失败条目不带引擎错误（backtrace 归属另一测试）
    assert "Node not found" not in d["test_plain_assert_failure"]


def test_runtime_error_detail_has_message_and_engine_lines():
    d = extract_failure_details(STDOUT_SAMPLE, STDERR_SAMPLE)
    det = d["test_runtime_error_failure"]
    assert "unreachable: get_node null check" in det
    assert "[1] <engine-0>Method/function failed" in det
    assert "Node not found" in det


def test_gherkin_failure_details_keeps_reason_message_adds_engine():
    det = _failure_details(STDOUT_SAMPLE, STDERR_SAMPLE)
    # reason 面：首条断言消息不变
    assert det["test_plain_assert_failure"].startswith(
        "[2] expected to equal [3]")
    # detail 面：Unexpected Errors 形态补引擎续行 + backtrace 归属 ERROR
    rt = det["test_runtime_error_failure"]
    assert rt.startswith("unreachable: get_node null check")
    assert "<engine-0>" in rt
    assert "Node not found" in rt


def test_clean_stream_yields_no_details():
    assert extract_failure_details("", "") == {}
    green = "res://tests/unit/ok.gd\n* test_ok\n0/1 passed.\n"
    assert extract_failure_details(green, "") == {}


def test_gut_run_failed_shard_entries_attach_bounded_detail():
    """Harden（§SPEC-009 缺口补钉）：gutrun._failed_shard_entries 按测试名
    把 extract_failure_details 的明细挂到 failures[].detail——断言消息
    在场，backtrace 归属的引擎片段只挂到失败测试、不串到别的条目。"""
    from godot_qa_toolkit.gutrun import _failed_shard_entries

    probe = "res://tests/unit/see1717probe4/test_failing_probe.gd"
    result = types.SimpleNamespace(
        status="failed", stdout=STDOUT_SAMPLE, stderr=STDERR_SAMPLE,
        failing_pairs=[(probe, "test_plain_assert_failure"),
                       (probe, "test_runtime_error_failure")],
        failing_tests=["test_plain_assert_failure",
                       "test_runtime_error_failure"],
        evidence={})
    entries = _failed_shard_entries(1, result)
    by_test = {e.get("test"): e for e in entries}
    runtime = by_test["test_runtime_error_failure"].get("detail")
    assert runtime is not None
    assert "unreachable: get_node null check" in runtime
    assert "Node not found" in runtime
    plain = by_test["test_plain_assert_failure"].get("detail")
    assert plain is not None
    assert "Node not found" not in plain
