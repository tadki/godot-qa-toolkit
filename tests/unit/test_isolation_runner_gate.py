"""SEE-1684 M4 §SPEC-016 门（运行态）——运行器判定逻辑的快车道单测。

只测 tests/ci/isolation_runner.py 的纯函数合同：junit 红集解析与
nodeid 重构（参数化/类/bdd）、正逆序 diff 与 A/A 稳定性、分片汇总的
恰好一次覆盖、run_error 判定（rc>0 而 junit 无红）、分片切分、引擎账
分类（--version 探测 vs 真实拉起）、记账 shim 的 #exec 行。
红集身份 = nodeid（bdd 场景名 / 类方法 / 参数化全保留）。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.ci.isolation_runner import (
    aggregate_standalone,
    build_slice,
    classify_run_error,
    engine_account_classify,
    junit_nodeid,
    order_diff_summary,
    parse_junit_red_set,
    shim_script_text,
)

JUNIT_TPL = """<testsuites>
  <testsuite name="pytest" tests="3" failures="{failures}" errors="0" skipped="0">
    <testcase classname="tests.unit.test_demo" name="test_plain"
              file="tests/unit/test_demo.py" line="10"/>
    <testcase classname="tests.unit.test_demo" name="test_param[case0]"
              file="tests/unit/test_demo.py" line="20">
      {failure}
    </testcase>
    <testcase classname="tests.unit.test_demo.TestGroup" name="test_method"
              file="tests/unit/test_demo.py" line="30"/>
  </testsuite>
</testsuites>
"""


def _write_junit(tmp_path: Path, failures: int) -> Path:
    failure = ("<failure message=\"boom\">trace</failure>" if failures
               else "")
    jp = tmp_path / "junit.xml"
    jp.write_text(JUNIT_TPL.format(failures=failures, failure=failure),
                  encoding="utf-8")
    return jp


def test_junit_nodeid_reconstructs_plain_param_and_class():
    """红集身份 = nodeid：类前缀剥模块点分路径、参数化与 bdd 名保留。"""
    import xml.etree.ElementTree as ET

    root = ET.fromstring(JUNIT_TPL.format(failures=0, failure=""))
    tcs = list(root.iter("testcase"))
    assert junit_nodeid(tcs[0]) == "tests/unit/test_demo.py::test_plain"
    assert junit_nodeid(tcs[1]) == \
        "tests/unit/test_demo.py::test_param[case0]"
    assert junit_nodeid(tcs[2]) == \
        "tests/unit/test_demo.py::TestGroup::test_method"
    # bdd：场景名即 name，类名无类后缀
    bdd = ET.fromstring(
        '<tc classname="tests.bdd.test_see1550_forms" name="场景 甲" '
        'file="tests/bdd/test_see1550_forms.py"/>')
    assert junit_nodeid(bdd) == "tests/bdd/test_see1550_forms.py::场景 甲"


def test_parse_junit_red_set_collects_only_failed(tmp_path):
    """红集只收 failure/error 节点；executed 面 = 全部 testcase nodeid。"""
    jp = _write_junit(tmp_path, failures=1)
    red, executed, err = parse_junit_red_set(jp)
    assert err is None
    assert red == ["tests/unit/test_demo.py::test_param[case0]"]
    assert "tests/unit/test_demo.py::test_plain" in executed
    assert len(executed) == 3
    # 绿跑：红集为空、执行面不变
    green_dir = tmp_path / "green"
    green_dir.mkdir()
    red0, executed0, err0 = parse_junit_red_set(
        _write_junit(green_dir, 0))
    assert red0 == [] and err0 is None and len(executed0) == 3


def test_parse_junit_missing_file_is_named_error(tmp_path):
    red, executed, err = parse_junit_red_set(tmp_path / "nope.xml")
    assert red == [] and executed == set()
    assert err is not None and "nope.xml" in err


def test_classify_run_error_rc_positive_without_red(tmp_path):
    """rc>0 而 junit 无红 = run_error（退出码与红集矛盾，不得静默绿）。"""
    assert classify_run_error(rc=3, timed_out=False, red=[],
                              junit_err=None) is not None
    assert classify_run_error(rc=3, timed_out=False,
                              red=["tests/x.py::t"], junit_err=None) is None
    assert classify_run_error(rc=0, timed_out=False, red=[],
                              junit_err=None) is None
    assert classify_run_error(rc=None, timed_out=True, red=[],
                              junit_err=None) == "timeout"
    assert classify_run_error(rc=-9, timed_out=False, red=[],
                              junit_err=None) == "signal 9"


def test_order_diff_summary_and_aa_unstable():
    """正逆序 diff = 前两轮并集与后两轮并集的对称差；A/A 不稳定计数。"""
    def _round(reds):
        return {"red_pairs": [(r,) for r in reds]}
    rounds = {
        "forward1": _round([]), "forward2": _round([]),
        "reverse1": _round(["tests/a.py::t1"]),
        "reverse2": _round(["tests/a.py::t1"]),
    }
    diff, aa = order_diff_summary(rounds)
    assert diff == [("tests/a.py::t1",)] and aa == 0
    rounds["forward1"] = _round(["tests/a.py::t1"])
    diff, aa = order_diff_summary(rounds)
    assert diff == [] and aa == 1


def test_aggregate_standalone_exact_once_coverage(tmp_path):
    """汇总：nodeid 恰好出现一次——重复或缺口都 fail-loud。"""
    all_nodeids = ["tests/a.py::t1", "tests/a.py::t2", "tests/b.py::t3"]
    (tmp_path / "shard0.json").write_text(json.dumps({"records": [
        {"nodeid": "tests/a.py::t1", "red": [], "run_error": None,
         "timeout": False, "collected": True}]}), encoding="utf-8")
    (tmp_path / "shard1.json").write_text(json.dumps({"records": [
        {"nodeid": "tests/a.py::t2", "red": [], "run_error": None,
         "timeout": False, "collected": True},
        {"nodeid": "tests/b.py::t3", "red": [], "run_error": None,
         "timeout": False, "collected": True}]}), encoding="utf-8")
    doc, err = aggregate_standalone(all_nodeids,
                                    sorted(tmp_path.glob("shard*.json")))
    assert err is None and doc["summary"]["nodeids"] == 3
    # 重复：同一 nodeid 出现在两个分片
    (tmp_path / "shard0.json").write_text(json.dumps({"records": [
        {"nodeid": "tests/a.py::t1", "red": [], "run_error": None,
         "timeout": False, "collected": True},
        {"nodeid": "tests/a.py::t2", "red": [], "run_error": None,
         "timeout": False, "collected": True}]}), encoding="utf-8")
    doc, err = aggregate_standalone(all_nodeids,
                                    sorted(tmp_path.glob("shard*.json")))
    assert err is not None and "duplicate" in err
    # 缺口：shard1 缺 b.py::t3
    (tmp_path / "shard0.json").write_text(json.dumps({"records": [
        {"nodeid": "tests/a.py::t1", "red": [], "run_error": None,
         "timeout": False, "collected": True}]}), encoding="utf-8")
    (tmp_path / "shard1.json").write_text(json.dumps({"records": [
        {"nodeid": "tests/a.py::t2", "red": [], "run_error": None,
         "timeout": False, "collected": True}]}), encoding="utf-8")
    doc, err = aggregate_standalone(all_nodeids,
                                    sorted(tmp_path.glob("shard*.json")))
    assert err is not None and "missing" in err


def test_build_slice_semantics():
    items = list(range(7))
    assert build_slice(items, "0:3") == [0, 1, 2]
    assert build_slice(items, "2:3") == [6]
    assert build_slice(items, "0:0") == items
    with pytest.raises(ValueError):
        build_slice(items, "bogus")


def test_engine_account_classifies_version_only():
    """引擎账分类：只有 --version 探测的用例具名（version_only），
    真实拉起算 real；总账为 0 是 G1 违规。"""
    acc = engine_account_classify([
        "/bin/godot --version",
        "/bin/godot --headless --import --path /p",
    ])
    assert acc["total"] == 2 and acc["real"] == 1
    assert acc["version_only"] is False
    acc = engine_account_classify(["/bin/godot --version"])
    assert acc["total"] == 1 and acc["real"] == 0
    assert acc["version_only"] is True
    acc = engine_account_classify([])
    assert acc["total"] == 0 and acc["version_only"] is False


def test_shim_script_carries_exec_marker_and_ledger_line():
    """记账 shim：#exec 行（防 inject._kind_of_executable 判 win64）、
    账本与真引擎路径烘焙进脚本（产品净化 env 不丢）、最后 exec 真引擎。"""
    text = shim_script_text("/real/engine/godot", "/tmp/ledger.jsonl")
    assert "#exec" in text
    assert "/real/engine/godot" in text and "/tmp/ledger.jsonl" in text
    assert "GQT_ENGINE_LEDGER" not in text \
        and "GQT_ENGINE_REAL_GODOT" not in text
    assert text.lstrip().startswith("#!") and "exec " in text.splitlines()[-1]
