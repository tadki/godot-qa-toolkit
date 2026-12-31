"""test_isolation_runner_gate 后半主题簇（逐字搬移，SEE-1831②）——与主文件共享夹具与契约口径

SEE-1684 M4 §SPEC-016 门（运行态）——运行器判定逻辑的快车道单测。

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
