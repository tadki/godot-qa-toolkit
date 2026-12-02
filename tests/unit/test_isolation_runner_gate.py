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
    aggregate_order_docs,
    aggregate_standalone,
    build_slice,
    classify_run_error,
    engine_account_classify,
    junit_nodeid,
    order_diff_summary,
    parse_junit_red_set,
    run_root_refusal,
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


def test_run_root_refusal_covers_both_containment_directions():
    """复核 F1：run_root 与 project_root 任一方向包含（或相等）都必须
    REFUSAL——project 在 run_root 之内时 provision 的 rmtree 会连项目
    副本一起删掉；两者不相交时放行（/tmp 前置由调用方另行把关）。
    注意按 Path 祖先语义判定：/tmp/gate 与 /tmp/gate-run 只是字符串
    前缀相交，不是包含关系，必须放行。"""
    run = Path("/tmp/gate-run")
    proj_in_run = Path("/tmp/gate-run/proj")
    proj_contains_run = Path("/tmp")
    string_prefix_not_ancestor = Path("/tmp/gate")
    other = Path("/tmp/other-tree")
    assert run_root_refusal(run, run) is not None
    assert run_root_refusal(run, proj_in_run) is not None
    assert run_root_refusal(proj_contains_run, run) is not None
    assert run_root_refusal(run, other) is None
    assert run_root_refusal(string_prefix_not_ancestor, run) is None


def test_aggregate_standalone_counts_not_collected(tmp_path):
    """复核 F2：standalone 汇总必须把 collected=false 计入 not_collected
    （该 nodeid 未出现在 junit 执行面 = 理论假绿通道）。"""
    all_nodeids = ["tests/a.py::t1", "tests/a.py::t2"]
    (tmp_path / "shard0.json").write_text(json.dumps({"records": [
        {"nodeid": "tests/a.py::t1", "red": [], "run_error": None,
         "timeout": False, "collected": False},
        {"nodeid": "tests/a.py::t2", "red": [], "run_error": None,
         "timeout": False, "collected": True}]}), encoding="utf-8")
    doc, err = aggregate_standalone(all_nodeids,
                                    sorted(tmp_path.glob("shard*.json")))
    assert err is None
    assert doc["summary"]["not_collected"] == 1
    assert doc["not_collected_list"] == ["tests/a.py::t1"]


def test_aggregate_order_counts_not_collected():
    """复核 F2：order 汇总必须把 collected=false 计入 not_collected 并
    覆盖四轮；全收集时为 0。"""
    nid_a = "tests/a.py::t1"
    nid_b = "tests/a.py::t2"
    shards = []
    for round_name in ("forward1", "forward2", "reverse1", "reverse2"):
        shards.append({"round": round_name, "red": [], "red_pairs": [],
                       "executed": [nid_a],
                       "run_errors": [], "g5_violations": [],
                       "g4_violations": [],
                       "records": [
                           {"round": round_name, "nodeid": nid_a,
                            "red": False, "collected": True},
                           {"round": round_name, "nodeid": nid_b,
                            "red": False, "collected": round_name
                            == "forward1"}]})
    doc, err = aggregate_order_docs(shards, [nid_a, nid_b])
    assert err is None
    assert doc["summary"]["not_collected"] == 3, doc["summary"]
    doc2, err2 = aggregate_order_docs(
        [dict(s, records=[dict(r, collected=True) for r in s["records"]])
         for s in shards], [nid_a, nid_b])
    assert err2 is None and doc2["summary"]["not_collected"] == 0
