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


# ────────── §SPEC-028 hardener：探针读面 / 守卫接线 / 汇总退出门 ──────────


def test_read_probe_report_collects_violations(tmp_path):
    """探针账本 → 判定面：G5（env/globals diff）、G4（template/clone-inode
    不 ok）、cases_observed 与 template_wrapped 各自归位；干净用例不进
    违规面；账本缺失具名。"""
    from tests.ci.isolation_runner import read_probe_report

    missing = read_probe_report(tmp_path / "nope.jsonl")
    assert missing["g4_violations"] == ["probe report missing"]
    assert missing["template_wrapped"] is False

    report = tmp_path / "probe.jsonl"
    lines = [
        {"kind": "session-start", "cwd": "/x"},
        {"kind": "case", "nodeid": "tests/a.py::t1",
         "env_diff": {"GQT_X": ["1", "2"]}, "globals_diff": []},
        {"kind": "case", "nodeid": "tests/a.py::t2",
         "env_diff": {}, "globals_diff": ["godot_qa_toolkit.m.runner._M"]},
        {"kind": "case", "nodeid": "tests/a.py::t3",
         "env_diff": {}, "globals_diff": []},
        {"kind": "template", "root": "/tpl", "files": 3,
         "changed": ["data/f.csv"], "released": True, "ok": False},
        {"kind": "clone-inode", "clone": "/c", "shared": ["(1, 2)"],
         "ok": False},
    ]
    report.write_text(
        "\n".join(json.dumps(x, ensure_ascii=False) for x in lines),
        encoding="utf-8")
    out = read_probe_report(report)
    assert out["template_wrapped"] is True
    assert out["cases_observed"] == 3
    assert len(out["g5_violations"]) == 2
    assert out["g5_violations"][0]["nodeid"] == "tests/a.py::t1"
    assert out["g5_violations"][1]["globals"] == \
        ["godot_qa_toolkit.m.runner._M"]
    assert len(out["g4_violations"]) == 2


def test_probe_missing_err_flags_unwrapped_and_mismatch(tmp_path):
    """探针对账守卫：模板未包裹（探针未激活）与 probe/junit 用例数错位
    都必须具名；对齐时为 None。"""
    from tests.ci.isolation_runner import _probe_missing_err

    assert _probe_missing_err({"template_wrapped": False,
                               "cases_observed": 0}, set()) is not None
    report = {"template_wrapped": True, "cases_observed": 2}
    executed = {"tests/a.py::t1", "tests/a.py::t2", "tests/a.py::t3"}
    err = _probe_missing_err(report, executed)
    assert err is not None and "probe=2" in err and "junit=3" in err
    assert _probe_missing_err({"template_wrapped": True,
                               "cases_observed": 3}, executed) is None


def test_order_targets_forward_and_reverse():
    """order 轮序：正序 = 收集序；逆序 = 文件与用例全链倒置。"""
    from tests.ci.isolation_runner import _order_targets

    nodeids = ["tests/a.py::t1", "tests/a.py::t2", "tests/b.py::t3"]
    files = ["tests/a.py", "tests/b.py"]
    fwd = _order_targets(nodeids, files, "forward1")
    assert fwd == nodeids
    rev = _order_targets(nodeids, files, "reverse1")
    assert rev == list(reversed(nodeids))
    only_b = _order_targets(nodeids, ["tests/b.py"], "forward2")
    assert only_b == ["tests/b.py::t3"]


def test_main_guard_refusals_wire_before_dispatch(monkeypatch, tmp_path,
                                                  capsys):
    """main 守卫接线：缺引擎、run_root 不在 /tmp、run_root 与 project
    重叠三类 REFUSAL（exit 2）都在分派前；有效参数走对应子命令。"""
    import types

    from tests.ci import isolation_runner as runner

    called = []
    for name in ("cmd_standalone", "cmd_order", "cmd_selftest"):
        monkeypatch.setattr(runner, name,
                            lambda args, _n=name: called.append(_n) or 0)
    common = ["--project-root", str(tmp_path / "proj"),
              "--out", str(tmp_path / "out.json")]
    rc = runner.main(["standalone", "--godot", ""] + common)
    assert rc == 2 and not called
    assert "engine path required" in capsys.readouterr().err

    rc = runner.main(["standalone", "--godot", "/bin/godot",
                      "--run-root", "/home/x/gate"] + common)
    assert rc == 2 and not called
    assert "not under /tmp" in capsys.readouterr().err

    rc = runner.main(["order", "--godot", "/bin/godot",
                      "--run-root", str(tmp_path / "proj-run"),
                      "--project-root", str(tmp_path / "proj-run" / "proj")]
                     + ["--out", str(tmp_path / "out.json")])
    assert rc == 2 and not called
    assert "REFUSAL" in capsys.readouterr().err

    rc = runner.main(["selftest", "--godot", "/bin/godot",
                      "--run-root", "/tmp/see1684-ut-gate"] + common)
    assert rc == 0 and called == ["cmd_selftest"]

    # §SPEC-028 变异钉（r06）：三种子命令各自路由到对应处理函数
    called.clear()
    rc = runner.main(["standalone", "--godot", "/bin/godot",
                      "--run-root", "/tmp/see1684-ut-gate"] + common
                     + ["--slice", "0:1"])
    assert rc == 0 and called == ["cmd_standalone"]
    called.clear()
    rc = runner.main(["order", "--godot", "/bin/godot",
                      "--run-root", "/tmp/see1684-ut-gate"] + common)
    assert rc == 0 and called == ["cmd_order"]


def test_provision_run_root_rebuilds_and_writes_manifest(tmp_path):
    """run 副本供给：真拷贝落位 + 交付头 manifest；重复供给幂等重建
    （无 stale 复用面）。"""
    from tests.ci.isolation_runner import provision_run_root

    proj = tmp_path / "proj"
    (proj / "tests").mkdir(parents=True)
    (proj / "tests" / "marker.txt").write_text("payload", encoding="utf-8")
    run_root = tmp_path / "run" / "gate"
    head = provision_run_root(proj, run_root)
    assert head == ""  # 非 git 树（rev-parse 无输出）
    copied = run_root / "tests" / "marker.txt"
    assert copied.read_text(encoding="utf-8") == "payload"
    manifest = json.loads(
        (run_root / ".see1684-run-root.json").read_text(encoding="utf-8"))
    assert manifest["head_sha"] == ""
    (proj / "tests" / "marker.txt").write_text("payload2", encoding="utf-8")
    provision_run_root(proj, run_root)
    assert (run_root / "tests" / "marker.txt").read_text(
        encoding="utf-8") == "payload2"


def test_gatedirs_shim_artifacts_contract(tmp_path):
    """账面工件：shim 可执行且烘焙真引擎与账本路径、#exec 行在；
    ledger/probe/junit 均落 GateDirs 根。"""
    import os

    from tests.ci.isolation_runner import GateDirs

    dirs = GateDirs("ut", real_godot="/real/engine/godot")
    shim = dirs.shim("ut-1", dirs.ledger("ut-1"))
    assert shim.is_file() and os.access(shim, os.X_OK)
    text = shim.read_text(encoding="utf-8")
    assert "#exec" in text and "/real/engine/godot" in text
    assert str(dirs.ledger("ut-1")) in text
    assert dirs.probe_report("ut-1").is_relative_to(dirs.root)
    assert dirs.junit("ut-1").is_relative_to(dirs.root)


def _standalone_shard(out_dir: Path, name: str, records: list) -> Path:
    sp = out_dir / f"agg.json.sa-{name}.json"
    sp.write_text(json.dumps({"records": records}, ensure_ascii=False),
                  encoding="utf-8")
    return sp


def _clean_rec(nid: str, engine_total: int = 3) -> dict:
    return {"nodeid": nid, "red": [], "rc": 0, "wall_s": 1.0,
            "timeout": False, "run_error": None, "collected": True,
            "engine": {"total": engine_total, "real": engine_total,
                       "version_only": False},
            "g5_violations": [], "g4_violations": [], "output_tail": ""}


def test_cmd_standalone_aggregate_exit_gates(monkeypatch, tmp_path):
    """standalone 汇总退出门逐项咬合：全洁 exit 0；failed/timeout/
    run_error/engine_ledger_zero/not_collected/g5/g4 任一非零 exit 1
    且具名；重复与缺分片 exit 2。"""
    import types

    from tests.ci import isolation_runner as runner

    nid = "tests/a.py::t1"
    monkeypatch.setattr(runner, "provision_run_root",
                        lambda project, run: "head")
    monkeypatch.setattr(runner, "collect_marked_nodeids",
                        lambda run_root, env, timeout: [nid])
    out_dir = tmp_path / "agg"
    out_dir.mkdir()
    args = types.SimpleNamespace(project_root=str(tmp_path), godot="/bin/g",
                                 run_root="/tmp/see1684-ut-sa",
                                 out=str(out_dir / "agg.json"), timeout=300,
                                 slice=None, aggregate=True)

    _standalone_shard(out_dir, "0", [_clean_rec(nid)])
    assert runner.cmd_standalone(args) == 0

    def _with(mutate):
        rec = _clean_rec(nid)
        mutate(rec)
        (out_dir / "agg.json.sa-0.json").write_text(
            json.dumps({"records": [rec]}, ensure_ascii=False),
            encoding="utf-8")
        return runner.cmd_standalone(args)

    cases = {
        "engine_ledger_zero": lambda r: r.update(
            engine={"total": 0, "real": 0, "version_only": False}),
        "not_collected": lambda r: r.update(collected=False),
        "failed": lambda r: r.update(red=["x"]),
        "run_error": lambda r: r.update(run_error="unattributed rc=3"),
        "timeout": lambda r: r.update(timeout=True),
        "g5": lambda r: r.update(
            g5_violations=[{"nodeid": nid, "env": {"G": ["1", "2"]},
                            "globals": []}]),
        "g4": lambda r: r.update(
            g4_violations=[{"template": "/t", "changed": ["f"]}]),
    }
    for label, mutate in cases.items():
        assert _with(mutate) == 1, f"汇总退出门未咬合: {label}"

    # 重复 nodeid 跨分片 → 具名拒绝 exit 2
    _standalone_shard(out_dir, "1", [_clean_rec(nid)])
    assert runner.cmd_standalone(args) == 2
    # 缺分片 → exit 2
    empty_dir = tmp_path / "agg2"
    empty_dir.mkdir()
    args2 = types.SimpleNamespace(project_root=str(tmp_path),
                                  godot="/bin/g", run_root="/tmp/see1684-ut-sa",
                                  out=str(empty_dir / "agg.json"), timeout=300,
                                  slice=None, aggregate=True)
    assert runner.cmd_standalone(args2) == 2


def _order_shard(out_dir: Path, name: str, round_name: str, nodeids: list,
                 red_pairs=None, collected=True, run_errors=None,
                 g5=None, g4=None) -> Path:
    sp = out_dir / f"agg.json.ord-{round_name}-{name}.json"
    sp.write_text(json.dumps({
        "round": round_name, "red_pairs": red_pairs or [],
        "run_errors": run_errors or [], "g5_violations": g5 or [],
        "g4_violations": g4 or [],
        "records": [{"round": round_name, "nodeid": n, "red": bool(red_pairs),
                     "collected": collected} for n in nodeids],
    }, ensure_ascii=False), encoding="utf-8")
    return sp


def test_cmd_order_aggregate_exit_gates(tmp_path):
    """order 汇总退出门逐项咬合：全洁 exit 0；正逆序 diff / A/A 不稳 /
    run_error / 红面 / not_collected / g5 / g4 任一非零 exit 1；重复
    (round,nodeid) 与未知轮次 exit 2。"""
    import types

    from tests.ci import isolation_runner as runner

    nids = ["tests/a.py::t1", "tests/a.py::t2"]
    out_dir = tmp_path / "ord"
    out_dir.mkdir()
    args = types.SimpleNamespace(out=str(out_dir / "agg.json"))

    def _write_all(**kw):
        for i, r in enumerate(("forward1", "forward2", "reverse1",
                               "reverse2")):
            _order_shard(out_dir, f"0{i}", r, nids, **kw)

    _write_all()
    assert runner._aggregate_order(args, tmp_path, nids) == 0

    # 正逆序红集不一致（reverse 两轮各红一条）→ diff=1 → exit 1
    out_a = tmp_path / "ord-diff"
    out_a.mkdir()
    args_a = types.SimpleNamespace(out=str(out_a / "agg.json"))
    for i, r in enumerate(("forward1", "forward2")):
        _order_shard(out_a, f"0{i}", r, nids)
    for i, r in enumerate(("reverse1", "reverse2")):
        _order_shard(out_a, f"1{i}", r, nids,
                     red_pairs=[(nids[0],)])
    assert runner._aggregate_order(args_a, tmp_path, nids) == 1

    # A/A 不稳定（forward1 红、forward2 绿同向）→ exit 1
    out_b = tmp_path / "ord-aa"
    out_b.mkdir()
    args_b = types.SimpleNamespace(out=str(out_b / "agg.json"))
    _order_shard(out_b, "00", "forward1", nids, red_pairs=[(nids[1],)])
    _order_shard(out_b, "01", "forward2", nids)
    _order_shard(out_b, "10", "reverse1", nids)
    _order_shard(out_b, "11", "reverse2", nids)
    assert runner._aggregate_order(args_b, tmp_path, nids) == 1

    # run_error / g5 / g4 / not_collected 各自 → exit 1
    out_c = tmp_path / "ord-err"
    out_c.mkdir()
    args_c = types.SimpleNamespace(out=str(out_c / "agg.json"))
    for i, r in enumerate(("forward1", "forward2", "reverse1", "reverse2")):
        _order_shard(out_c, f"0{i}", r, nids,
                     run_errors=[f"{r}: unattributed rc=3"])
    assert runner._aggregate_order(args_c, tmp_path, nids) == 1

    out_d = tmp_path / "ord-g5"
    out_d.mkdir()
    args_d = types.SimpleNamespace(out=str(out_d / "agg.json"))
    for i, r in enumerate(("forward1", "forward2", "reverse1", "reverse2")):
        _order_shard(out_d, f"0{i}", r, nids,
                     g5=[{"nodeid": nids[0], "env": {"K": ["1", "2"]},
                          "globals": []}])
    assert runner._aggregate_order(args_d, tmp_path, nids) == 1

    out_e = tmp_path / "ord-nc"
    out_e.mkdir()
    args_e = types.SimpleNamespace(out=str(out_e / "agg.json"))
    for i, r in enumerate(("forward1", "forward2", "reverse1", "reverse2")):
        _order_shard(out_e, f"0{i}", r, nids, collected=(r != "forward1"))
    assert runner._aggregate_order(args_e, tmp_path, nids) == 1

    # 重复 (round,nodeid) → exit 2
    out_f = tmp_path / "ord-dup"
    out_f.mkdir()
    args_f = types.SimpleNamespace(out=str(out_f / "agg.json"))
    _order_shard(out_f, "00", "forward1", nids)
    _order_shard(out_f, "01", "forward1", nids)
    _order_shard(out_f, "10", "reverse1", nids)
    _order_shard(out_f, "11", "reverse2", nids)
    _order_shard(out_f, "20", "forward2", nids)
    assert runner._aggregate_order(args_f, tmp_path, nids) == 2

    # 未知轮次 → exit 2
    out_g = tmp_path / "ord-bad"
    out_g.mkdir()
    args_g = types.SimpleNamespace(out=str(out_g / "agg.json"))
    _order_shard(out_g, "00", "forward3", nids)
    assert runner._aggregate_order(args_g, tmp_path, nids) == 2


def test_cmd_selftest_ok_chain_gates(monkeypatch, tmp_path):
    """selftest ok 链逐腿咬合：四向全过 exit 0；受害单跑红/合跑不红/
    未具名受害/中和不绿/污染单跑红任一 → exit 1。"""
    import types

    from tests.ci import isolation_runner as runner

    monkeypatch.setattr(runner, "provision_run_root",
                        lambda project, run: "head")

    def _legs(**kw):
        base = {"victim_standalone_exit": 0, "order_polluted_exit": 1,
                "order_polluted_victim_named": True, "order_clean_exit": 0,
                "order_polluted_red": ["v"], "polluter_standalone_exit": 0}
        base.update(kw)
        return base

    args = types.SimpleNamespace(project_root=str(tmp_path), godot="/bin/g",
                                 run_root="/tmp/see1684-ut-st",
                                 out=str(tmp_path / "st.json"), timeout=300)
    (Path("/tmp/see1684-ut-st-selftest") / "tests" / "unit").mkdir(
        parents=True, exist_ok=True)
    for label, kw in {
        "all_pass": {},
        "victim_sa_red": {"victim_standalone_exit": 1},
        "polluted_not_red": {"order_polluted_exit": 0},
        "victim_not_named": {"order_polluted_victim_named": False},
        "clean_not_green": {"order_clean_exit": 1},
        "polluter_sa_red": {"polluter_standalone_exit": 1},
    }.items():
        monkeypatch.setattr(runner, "_selftest_legs",
                            lambda run_root, dirs, a, p, v, n, _kw=kw:
                            _legs(**_kw))
        expect = 0 if label == "all_pass" else 1
        rc = runner.cmd_selftest(args)
        assert rc == expect, f"selftest ok 链未咬合: {label} rc={rc}"
    import shutil
    shutil.rmtree("/tmp/see1684-ut-st-selftest", ignore_errors=True)


def test_cmd_order_aggregate_red_face_and_g4_solo_gates(tmp_path):
    """order 汇总门独立咬合：四轮同红（diff=0、A/A=0）仅红面非零 →
    exit 1；仅 g4 非零 → exit 1。"""
    import types

    from tests.ci import isolation_runner as runner

    nids = ["tests/a.py::t1"]
    out_h = tmp_path / "ord-redface"
    out_h.mkdir()
    args_h = types.SimpleNamespace(out=str(out_h / "agg.json"))
    for i, r in enumerate(("forward1", "forward2", "reverse1", "reverse2")):
        _order_shard(out_h, f"0{i}", r, nids, red_pairs=[(nids[0],)])
    assert runner._aggregate_order(args_h, tmp_path, nids) == 1

    out_i = tmp_path / "ord-g4"
    out_i.mkdir()
    args_i = types.SimpleNamespace(out=str(out_i / "agg.json"))
    for i, r in enumerate(("forward1", "forward2", "reverse1", "reverse2")):
        _order_shard(out_i, f"0{i}", r, nids,
                     g4=[{"clone": "/c", "shared_inodes": ["(1, 2)"]}])
    assert runner._aggregate_order(args_i, tmp_path, nids) == 1


def test_cmd_order_aggregate_missing_coverage_gate(tmp_path):
    """order 汇总门：nodeid 未被四轮覆盖（missing）→ exit 1 具名。"""
    import types

    from tests.ci import isolation_runner as runner

    nids = ["tests/a.py::t1", "tests/a.py::t2"]
    out_j = tmp_path / "ord-miss"
    out_j.mkdir()
    args_j = types.SimpleNamespace(out=str(out_j / "agg.json"))
    for i, r in enumerate(("forward1", "forward2", "reverse1", "reverse2")):
        _order_shard(out_j, f"0{i}", r, [nids[0]])
    assert runner._aggregate_order(args_j, tmp_path, nids) == 1


def test_run_root_refusal_run_inside_project_named():
    """§SPEC-028 变异钉（r02）：run_root 落在 project_root 之内（project
    是 run 的祖先）也必须具名拒绝——provision 的 rmtree 会删掉项目内
    子树；与「字符串前缀相交」必须放行的边界互斥。"""
    from tests.ci.isolation_runner import run_root_refusal

    run = Path("/tmp/gate-run/deep/run")
    proj = Path("/tmp/gate-run")
    assert run_root_refusal(run, proj) is not None
    # 字符串前缀相交但互不包含：放行（既有边界不变）
    assert run_root_refusal(Path("/tmp/gate-run/deep/other"),
                            Path("/tmp/gate-run-other")) is None


def test_cmd_order_aggregate_aa_unstable_solo_gate(tmp_path):
    """§SPEC-028 变异钉（r27）：四轮红集跨向一致（diff=0）但同向两轮
    不等（A/A 不稳）——仅 aa_unstable 非零也必须 exit 1。"""
    import types

    from tests.ci import isolation_runner as runner

    nids = ["tests/a.py::t1"]
    out_k = tmp_path / "ord-aa-solo"
    out_k.mkdir()
    args_k = types.SimpleNamespace(out=str(out_k / "agg.json"))
    _order_shard(out_k, "00", "forward1", nids, red_pairs=[(nids[0],)])
    _order_shard(out_k, "01", "forward2", nids)
    _order_shard(out_k, "10", "reverse1", nids, red_pairs=[(nids[0],)])
    _order_shard(out_k, "11", "reverse2", nids, red_pairs=[(nids[0],)])
    assert runner._aggregate_order(args_k, tmp_path, nids) == 1


def test_cmd_order_aggregate_aa_reverse_solo_gate(tmp_path):
    """§SPEC-028 变异钉（r27 邻位）：A/A 不稳仅在 reverse 向（forward
    两轮一致、diff=0）——aggregate 必须因 aa_unstable=1 exit 1。"""
    import types

    from tests.ci import isolation_runner as runner

    nids = ["tests/a.py::t1"]
    out_m = tmp_path / "ord-aa-rev"
    out_m.mkdir()
    args_m = types.SimpleNamespace(out=str(out_m / "agg.json"))
    _order_shard(out_m, "00", "forward1", nids, red_pairs=[(nids[0],)])
    _order_shard(out_m, "01", "forward2", nids, red_pairs=[(nids[0],)])
    _order_shard(out_m, "10", "reverse1", nids, red_pairs=[(nids[0],)])
    _order_shard(out_m, "11", "reverse2", nids)
    assert runner._aggregate_order(args_m, tmp_path, nids) == 1
    # §SPEC-028 变异钉（r27 邻位）：aa 判定面必须独立进汇总 JSON——
    # diff=0 且仅 reverse 向不稳时 summary.aa_unstable == 1
    shard_docs = []
    for name, r in (("00", "forward1"), ("01", "forward2"),
                    ("10", "reverse1"), ("11", "reverse2")):
        shard_docs.append(json.loads(
            (out_m / f"agg.json.ord-{r}-{name}.json").read_text(
                encoding="utf-8")))
    doc, err = aggregate_order_docs(shard_docs, nids)
    assert err is None
    assert doc["summary"]["aa_unstable"] == 1, doc["summary"]
    assert doc["summary"]["forward_reverse_diff"] == 0
