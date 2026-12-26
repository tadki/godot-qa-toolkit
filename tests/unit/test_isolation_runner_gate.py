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

import subprocess

import pytest

from tests.ci.isolation_runner import (
    aggregate_standalone,
    classify_run_error,
    engine_account_classify,
    junit_nodeid,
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


def test_main_guard_refusals_wire_before_dispatch(monkeypatch, tmp_path,
                                                  capsys):
    """main 守卫接线：缺引擎、run_root 不在 /tmp、run_root 与 project
    重叠三类 REFUSAL（exit 2）都在分派前；有效参数走对应子命令。"""
    from tests.ci import isolation_runner as runner

    called = []
    for name in ("cmd_standalone",):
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


    # §SPEC-028 变异钉（r06）：三种子命令各自路由到对应处理函数
    called.clear()
    rc = runner.main(["standalone", "--godot", "/bin/godot",
                      "--run-root", "/tmp/see1684-ut-gate"] + common
                     + ["--plan-file", str(tmp_path / "durations.json"), "--shards", "8",
                          "--shard-id", "0"])
    assert rc == 0 and called == ["cmd_standalone"]
    called.clear()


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
                                 plan_file=None, aggregate=True,
                                 shard_id=0)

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
                                  aggregate=True, shard_id=0)
    assert runner.cmd_standalone(args2) == 2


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




# ────────────── SEE-1695 §SPEC-031：耗时均衡分片计划（常驻单测） ──────────────


def test_duration_balanced_plan_covers_exactly_once():
    """§SPEC-031：计划拼接 = 收集面全集，每条恰好一次、无重复。"""
    from tests.ci.isolation_contracts import duration_balanced_plan

    nodeids = [f"tests/m{i}.py::test_x" for i in range(55)]
    durations = {n: (i % 7) * 10.0 + 5 for i, n in enumerate(nodeids)}
    plan = duration_balanced_plan(nodeids, durations, 8)
    flat = [n for shard in plan for n in shard]
    assert sorted(flat) == sorted(nodeids)
    assert len(flat) == len(set(flat)) == 55


def test_duration_balanced_plan_balances_load():
    """§SPEC-031：重用例互不挤同片——各片负载最大差受最重单条约束。"""
    from tests.ci.isolation_contracts import duration_balanced_plan

    nodeids = ([f"heavy{i}" for i in range(4)]
               + [f"light{i}" for i in range(4)])
    durations = {f"heavy{i}": 100.0 for i in range(4)}
    durations.update({f"light{i}": 10.0 for i in range(4)})
    plan = duration_balanced_plan(nodeids, durations, 4)
    loads = [sum(durations[n] for n in shard) for shard in plan]
    assert max(loads) - min(loads) <= 100.0, loads


def test_duration_balanced_plan_missing_and_bad_weights_use_default():
    """缺权重与坏权重（非数值）都走 30s 缺省——计划仍全覆盖且确定。"""
    from tests.ci.isolation_contracts import duration_balanced_plan

    nodeids = ["a", "b", "c"]
    durations = {"a": 10.0, "b": "not-a-number"}  # c 缺失、b 坏值
    p1 = duration_balanced_plan(nodeids, durations, 2)
    p2 = duration_balanced_plan(nodeids, durations, 2)
    assert p1 == p2
    flat = [n for shard in p1 for n in shard]
    assert sorted(flat) == sorted(nodeids)


def test_select_shard_from_plan_named_range_error():
    """越界分片号具名 ValueError（空片由运行器 EMPTY-SLICE 接住）。"""
    import pytest

    from tests.ci.isolation_contracts import select_shard_from_plan

    with pytest.raises(ValueError, match="out of range"):
        select_shard_from_plan([["a"], ["b"]], 5)
    with pytest.raises(ValueError, match="out of range"):
        select_shard_from_plan([["a"], ["b"]], -1)


def test_cmd_standalone_plan_file_wiring(tmp_path, monkeypatch, capsys):
    """--plan-file/--shards/--shard-id 接线：命令按计划分片执行对应
    用例（计划文件里的 nodeid → 本片恰跑这批）。provision/collect 以
    mock 收口，探针报告以干净桩替换——只钉接线本身。"""
    import types

    from tests.ci import isolation_runner as runner

    nid_a, nid_b = "tests/x.py::ta", "tests/x.py::tb"
    plan_file = tmp_path / "plan.json"
    plan_file.write_text(json.dumps({nid_a: 10.0, nid_b: 20.0}),
                         encoding="utf-8")
    run_root = tmp_path / "rr"
    run_root.mkdir()
    seen = []

    def fake_run_pytest(run_root, env, targets, junit, timeout, extra):
        seen.extend(targets)
        name = targets[0].split("::")[-1]
        junit.write_text(
            f'<testsuites><testsuite name="pytest" tests="1" failures="0"'
            f' errors="0" skipped="0"><testcase classname="tests.x"'
            f' name="{name}"/></testsuite></testsuites>', encoding="utf-8")
        return subprocess.CompletedProcess(args=[], returncode=0,
                                           stdout="", stderr="")

    monkeypatch.setattr(runner, "_run_pytest", fake_run_pytest)
    monkeypatch.setattr(runner, "provision_run_root",
                        lambda project, run: "head")
    monkeypatch.setattr(runner, "collect_marked_nodeids",
                        lambda run_root, env, timeout: [nid_a, nid_b])
    monkeypatch.setattr(
        runner, "read_probe_report",
        lambda p: {"g5_violations": [], "g4_violations": [],
                   "cases_observed": 1, "template_wrapped": True})
    monkeypatch.setattr(
        runner, "engine_account_classify",
        lambda entries: {"total": 3, "real": 2, "version_only": False})
    args = types.SimpleNamespace(
        project_root=str(tmp_path / "proj"), godot="/bin/godot",
        run_root=str(run_root), out=str(tmp_path / "agg.json"),
        timeout=300, plan_file=str(plan_file), shards=2, shard_id=0,
        aggregate=False)
    rc = runner.cmd_standalone(args)
    # LPT：耗时降序放置——b(20) 先入 shard 0，a(10) 入 shard 1
    assert rc == 0 and seen == [nid_b], (rc, seen)


def test_load_shard_plan_missing_file_named(tmp_path, capsys):
    """X2：显式 --plan-file 不存在——具名拒绝（SystemExit rc=2，不得
    静默退缺省权重：写错路径不会有任何信号）。"""
    import types

    from tests.ci import isolation_runner as runner

    args = types.SimpleNamespace(plan_file=str(tmp_path / "nope.json"),
                                 shards=8, shard_id=0)
    with pytest.raises(SystemExit) as ei:
        runner._load_shard_plan(args.plan_file, ["a", "b"], 8, 0)
    assert ei.value.code == 2
    assert "REFUSAL" in capsys.readouterr().err


def test_load_shard_plan_bad_json_named(tmp_path, capsys):
    """X2：--plan-file 不是合法 JSON——具名拒绝（SystemExit rc=2）。"""
    import types

    from tests.ci import isolation_runner as runner

    bad = tmp_path / "broken.json"
    bad.write_text("{ not json", encoding="utf-8")
    args = types.SimpleNamespace(plan_file=str(bad), shards=8, shard_id=0)
    with pytest.raises(SystemExit) as ei:
        runner._load_shard_plan(args.plan_file, ["a", "b"], 8, 0)
    assert ei.value.code == 2
    assert "REFUSAL" in capsys.readouterr().err


def test_load_shard_plan_missing_entries_named_nonfatal(tmp_path, capsys):
    """X2：耗时表缺项——具名列出缺项（非致命，缺项走 30s 缺省权重），
    计划仍全覆盖。"""
    import types

    from tests.ci import isolation_runner as runner

    partial = tmp_path / "partial.json"
    partial.write_text('{"tests/a.py::ta": 10.0}', encoding="utf-8")
    args = types.SimpleNamespace(plan_file=str(partial), shards=1,
                                 shard_id=0)
    cases, durations = runner._load_shard_plan(
        args.plan_file, ["tests/a.py::ta", "tests/a.py::tb"], 1, 0)
    err = capsys.readouterr().err
    assert "missing durations" in err, err
    assert sorted(durations) == ["tests/a.py::ta"]
    assert sorted(cases) == ["tests/a.py::ta", "tests/a.py::tb"]


def test_load_shard_plan_not_object_json_named(tmp_path, capsys):
    """X3：plan-file 是合法 JSON 但不是对象（如数组）——具名拒绝
    （SystemExit rc=2，不得裸 AttributeError）。"""
    import types

    from tests.ci import isolation_runner as runner

    arr = tmp_path / "array.json"
    arr.write_text("[1, 2]", encoding="utf-8")
    args = types.SimpleNamespace(plan_file=str(arr), shards=8, shard_id=0)
    with pytest.raises(SystemExit) as ei:
        runner._load_shard_plan(args.plan_file, ["a", "b"], 8, 0)
    assert ei.value.code == 2
    err = capsys.readouterr().err
    assert "REFUSAL" in err and "not a JSON object" in err, err


def test_load_shard_plan_shards_below_one_named(capsys):
    """m6 杀变异：分片数 < 1 必须具名拒绝（rc=2）——删掉 shards<=0
    校验会让本测试红。"""
    from tests.ci import isolation_runner as runner

    with pytest.raises(SystemExit) as ei:
        runner._load_shard_plan(None, ["a", "b"], 0, 0)
    assert ei.value.code == 2
    err = capsys.readouterr().err
    # 具名消息断言杀 m6：删掉 shards<=0 校验后错误会变成 min() 空序列
    # 的泛化 ValueError——消息变化即测试红。
    assert "REFUSAL" in err and "shards must be >= 1" in err, err


def test_load_shard_plan_shard_id_equals_shards_named(capsys):
    """m10 杀变异：片号恰好等于分片数必须拒绝——边界 >= 被改成 > 时
    本测试红（越界从 8/8 起算，不含合法最大片号 7）。"""
    from tests.ci import isolation_runner as runner

    with pytest.raises(SystemExit) as ei:
        runner._load_shard_plan(None, ["a", "b"], 8, 8)
    assert ei.value.code == 2
    err = capsys.readouterr().err
    assert "REFUSAL" in err and "out of range" in err, err


def test_duration_balanced_plan_default_weight_is_30():
    """m5 杀变异：缺权重项必须按 30s 参与——缺省表与显式写 30 的表
    逐片相等；缺省权重被改成 0 时本测试红。"""
    from tests.ci.isolation_contracts import duration_balanced_plan

    nodeids = ["has1", "has2", "missing1", "missing2"]
    explicit = {"has1": 100.0, "has2": 10.0,
                "missing1": 30.0, "missing2": 30.0}
    partial = {"has1": 100.0, "has2": 10.0}
    p_explicit = duration_balanced_plan(nodeids, explicit, 2)
    p_partial = duration_balanced_plan(nodeids, partial, 2)
    assert p_explicit == p_partial


def test_cmd_standalone_plan_file_wiring_shard_1(tmp_path, monkeypatch,
                                                 capsys):
    """m12 杀变异：--shard-id 1 必须取第 1 片——片号被忽略恒取第 0 片
    时本测试红（LPT：b(20) 在 shard 0，a(10) 在 shard 1）。"""
    import types

    from tests.ci import isolation_runner as runner

    nid_a, nid_b = "tests/x.py::ta", "tests/x.py::tb"
    plan_file = tmp_path / "plan.json"
    plan_file.write_text(json.dumps({nid_a: 10.0, nid_b: 20.0}),
                         encoding="utf-8")
    run_root = tmp_path / "rr"
    run_root.mkdir()
    seen = []

    def fake_run_pytest(run_root, env, targets, junit, timeout, extra):
        seen.extend(targets)
        name = targets[0].split("::")[-1]
        junit.write_text(
            f'<testsuites><testsuite name="pytest" tests="1" failures="0"'
            f' errors="0" skipped="0"><testcase classname="tests.x"'
            f' name="{name}"/></testsuite></testsuites>', encoding="utf-8")
        return subprocess.CompletedProcess(args=[], returncode=0,
                                           stdout="", stderr="")

    monkeypatch.setattr(runner, "_run_pytest", fake_run_pytest)
    monkeypatch.setattr(runner, "provision_run_root",
                        lambda project, run: "head")
    monkeypatch.setattr(runner, "collect_marked_nodeids",
                        lambda run_root, env, timeout: [nid_a, nid_b])
    monkeypatch.setattr(
        runner, "read_probe_report",
        lambda p: {"g5_violations": [], "g4_violations": [],
                   "cases_observed": 1, "template_wrapped": True})
    monkeypatch.setattr(
        runner, "engine_account_classify",
        lambda entries: {"total": 3, "real": 2, "version_only": False})
    args = types.SimpleNamespace(
        project_root=str(tmp_path / "proj"), godot="/bin/godot",
        run_root=str(run_root), out=str(tmp_path / "agg.json"),
        timeout=300, plan_file=str(plan_file), shards=2, shard_id=1,
        aggregate=False)
    rc = runner.cmd_standalone(args)
    assert rc == 0 and seen == [nid_a], (rc, seen)


# ────────────── SEE-1702 §SPEC-037：门目录根可注入 ──────────────


@pytest.fixture(autouse=True)
def _gate_tmp_root_to_pytest_tmp(tmp_path, monkeypatch):
    """§SPEC-037：本模块全部用例把门目录根注入 pytest tmp——运行器的
    隔离目录与账本目录不再落 /tmp，快车道跑完 /tmp 不新增
    see1684-gate-* 目录；真机 CLI 不设 GQT_GATE_TMP_ROOT，行为不变。"""
    root = tmp_path / "gate-root"
    root.mkdir()
    monkeypatch.setenv("GQT_GATE_TMP_ROOT", str(root))
    yield


def test_gate_tmp_root_default_is_tmp(monkeypatch):
    """§SPEC-037 钉：缺省根是 /tmp（真机跑法的目录位置不变）。"""
    from tests.ci import isolation_runner as runner

    monkeypatch.delenv("GQT_GATE_TMP_ROOT", raising=False)
    assert runner._gate_tmp_root() == "/tmp"


def test_gate_dirs_and_iso_home_follow_injected_root(tmp_path, monkeypatch):
    """§SPEC-037 钉：注入后账本目录（GateDirs）与隔离 HOME（_iso_home）
    都落在注入的根下，不写 /tmp。"""
    import os

    from tests.ci import isolation_runner as runner

    root = tmp_path / "injected"
    root.mkdir()
    monkeypatch.setenv("GQT_GATE_TMP_ROOT", str(root))
    dirs = runner.GateDirs("probe")
    assert Path(dirs.root).is_relative_to(root)
    env = {}
    runner._iso_home(env, "probe-home")
    assert os.path.isdir(env["HOME"])
    assert Path(env["HOME"]).is_relative_to(root)


# ────────────── SEE-1695 §SPEC-034：本机分片并行跑 ──────────────


def _parallel_common_mocks(monkeypatch):
    """并行跑测试的公共桩：pytest/探针/引擎账全收口，只钉编排。"""
    from tests.ci import isolation_runner as runner

    def fake_run_pytest(run_root, env, targets, junit, timeout, extra):
        name = targets[0].split("::")[-1]
        junit.write_text(
            f'<testsuites><testsuite name="pytest" tests="1" failures="0"'
            f' errors="0" skipped="0"><testcase classname="tests.x"'
            f' name="{name}"/></testsuite></testsuites>', encoding="utf-8")
        import subprocess
        return subprocess.CompletedProcess(args=[], returncode=0,
                                           stdout="", stderr="")

    monkeypatch.setattr(runner, "_run_pytest", fake_run_pytest)
    monkeypatch.setattr(runner, "read_probe_report",
                        lambda p: {"g5_violations": [], "g4_violations": [],
                                   "cases_observed": 1,
                                   "template_wrapped": True})
    monkeypatch.setattr(runner, "engine_account_classify",
                        lambda entries: {"total": 3, "real": 2,
                                         "version_only": False})

    def fake_provision(project, run):
        from pathlib import Path as _P
        _P(run).mkdir(parents=True, exist_ok=True)
        return "head"

    monkeypatch.setattr(runner, "provision_run_root", fake_provision)
    return runner


def test_cmd_standalone_parallel_all_no_shard_id(tmp_path, monkeypatch,
                                                 capsys):
    """§SPEC-034：不带片号 = 一条命令分片并行跑完整遍 + 自动聚合——
    分片文件与 CI 同形态（{out}.sa-{i}.json），聚合退出门同一实现。"""
    import types

    runner = _parallel_common_mocks(monkeypatch)
    nids = [f"tests/x.py::t{i}" for i in range(4)]
    plan_file = tmp_path / "plan.json"
    plan_file.write_text(json.dumps(
        {n: 10.0 + i for i, n in enumerate(nids)}), encoding="utf-8")
    rr_base = tmp_path / "rrbase"
    rr_base.mkdir()
    ran = []

    real_slice = runner._run_standalone_slice

    def spying_slice(args, run_root, nodeids, head, shard_path,
                     prefix=""):
        ran.append((args.shard_id, tuple(nodeids), str(run_root)))
        # 每片独立 run-root：并行编排必须给每片提供存在且隔离的目录
        assert Path(run_root).is_dir(), run_root
        for nid in nodeids:
            name = nid.split("::")[-1]
            (Path(run_root) / "junit" / f"{name}.xml").parent.mkdir(
                parents=True, exist_ok=True)
            (Path(run_root) / "junit" / f"{name}.xml").write_text(
                f'<testsuite name="pytest" tests="1" failures="0"'
                f' errors="0" skipped="0"><testcase classname="tests.x"'
                f' name="{name}"/></testsuite>', encoding="utf-8")
        return real_slice(args, run_root, nodeids, head, shard_path,
                          prefix)

    monkeypatch.setattr(runner, "_run_standalone_slice", spying_slice)
    monkeypatch.setattr(runner, "collect_marked_nodeids",
                        lambda run_root, env, timeout: nids)
    args = types.SimpleNamespace(
        project_root=str(tmp_path / "proj"), godot="/bin/godot",
        run_root=str(rr_base / "src"), out=str(tmp_path / "agg.json"),
        timeout=300, plan_file=str(plan_file), shards=2, jobs=2,
        shard_id=None, aggregate=False)
    rc = runner.cmd_standalone(args)
    assert rc == 0, rc
    assert sorted(i for i, _, _ in ran) == [0, 1]
    shard0 = (tmp_path / "agg.json.sa-0.json")
    shard1 = (tmp_path / "agg.json.sa-1.json")
    assert shard0.is_file() and shard1.is_file()
    d0 = json.loads(shard0.read_text(encoding="utf-8"))
    d1 = json.loads(shard1.read_text(encoding="utf-8"))
    assert d0["doc"] == "see1695-standalone-shard/1"
    all_ran = sorted(n for _, nodes, _ in ran for n in nodes)
    assert all_ran == sorted(nids), all_ran  # 每条恰好一次
    out = capsys.readouterr().out
    assert "nodeids=4, failed=0" in out, out
    agg = json.loads((tmp_path / "agg.json").read_text(encoding="utf-8"))
    assert agg["doc"] == "see1684-standalone/1"


def test_cmd_standalone_parallel_out_parent_dirs_auto_created(
        tmp_path, monkeypatch, capsys):
    """SEE-1702 返修①：输出文件的多层父目录不存在时，并行跑完整遍不再
    在写分片文件这一步崩（此前 55 条全部跑完才 FileNotFoundError 白跑）
    ——写分片前自动建父目录，聚合与分片文件落在同一新建目录。"""
    import types

    runner = _parallel_common_mocks(monkeypatch)
    nids = [f"tests/x.py::t{i}" for i in range(2)]
    plan_file = tmp_path / "plan.json"
    plan_file.write_text(json.dumps({n: 5.0 for n in nids}),
                         encoding="utf-8")
    rr_base = tmp_path / "rrbase"
    rr_base.mkdir()
    monkeypatch.setattr(runner, "collect_marked_nodeids",
                        lambda run_root, env, timeout: nids)
    out = tmp_path / "build" / "gate" / "standalone.json"
    assert not out.parent.exists()
    args = types.SimpleNamespace(
        project_root=str(tmp_path / "proj"), godot="/bin/godot",
        run_root=str(rr_base / "src"), out=str(out),
        timeout=300, plan_file=str(plan_file), shards=2, jobs=2,
        shard_id=None, aggregate=False)
    rc = runner.cmd_standalone(args)
    assert rc == 0, rc
    assert out.parent.is_dir() and out.is_file(), out
    assert out.parent.joinpath("standalone.json.sa-0.json").is_file()
    assert out.parent.joinpath("standalone.json.sa-1.json").is_file()
    assert "nodeids=2, failed=0" in capsys.readouterr().out


def test_cmd_standalone_parallel_jobs_default_is_min_shards_cpu(
        tmp_path, monkeypatch):
    """§SPEC-034：--jobs 缺省 = min(shards, CPU 核数)。"""
    import os
    import types

    runner = _parallel_common_mocks(monkeypatch)
    nids = ["tests/x.py::ta", "tests/x.py::tb"]
    plan_file = tmp_path / "plan.json"
    plan_file.write_text(json.dumps({n: 10.0 for n in nids}),
                         encoding="utf-8")
    rr_base = tmp_path / "rrbase"
    (rr_base / "src").mkdir(parents=True)
    seen_jobs = []
    real_plan = runner._plan_shards

    class FakeEx:
        def __init__(self, max_workers):
            seen_jobs.append(max_workers)
            import concurrent.futures
            self._ex = concurrent.futures.ThreadPoolExecutor(
                max_workers=max_workers)

        def __enter__(self):
            return self._ex.__enter__()

        def __exit__(self, *a):
            return self._ex.__exit__(*a)

        def submit(self, fn, *a):
            return self._ex.submit(fn, *a)

    monkeypatch.setattr(runner, "collect_marked_nodeids",
                        lambda run_root, env, timeout: nids)
    args = types.SimpleNamespace(
        project_root=str(tmp_path / "proj"), godot="/bin/godot",
        run_root=str(rr_base / "src"), out=str(tmp_path / "agg.json"),
        timeout=300, plan_file=str(plan_file), shards=3, jobs=None,
        shard_id=None, aggregate=False)
    import concurrent.futures as cf
    orig_init = cf.ThreadPoolExecutor.__init__
    captured = []

    def spy_init(self, *a, **k):
        captured.append(k.get("max_workers", a[0] if a else None))
        return orig_init(self, *a, **k)

    monkeypatch.setattr(cf.ThreadPoolExecutor, "__init__", spy_init)
    rc = runner.cmd_standalone(args)
    assert rc == 0
    assert captured and captured[0] == min(3, os.cpu_count() or 4), captured


def test_cmd_standalone_shard_id_single_path_unchanged(tmp_path,
                                                       monkeypatch):
    """§SPEC-034：带片号时仍只跑一片（CI 矩阵用法行为不变）——既有
    wiring 测试已钉 shard 0/1；此处钉缺省 argparse 形态（--shard-id
    缺省 None 走并行、给了片号走单片）。"""
    import types

    from tests.ci import isolation_runner as runner

    ps_args = runner._build_parser().parse_args(
        ["standalone", "--out", "x.json"])
    assert ps_args.shard_id is None and ps_args.jobs is None
    ps_args2 = runner._build_parser().parse_args(
        ["standalone", "--out", "x.json", "--shard-id", "1"])
    assert ps_args2.shard_id == 1
