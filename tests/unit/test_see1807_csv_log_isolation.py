"""SEE-1807 B06d-1：CSV 读表日志按腿绑定隔离与多文件收割单测（秒级、零真机零子进程）。

锁定（B06d-1 改钉到 runplan 计划绑定缝）：插桩批各腿由执行计划绑定独立 ``GQT_CSV_READ_LOG``
绝对路径（无多进程并发追加同一文件）、批进程 env 白名单组装（声明键透传、CSV 计划键最后
覆盖）、`harvest_csv_read_log` 支持路径序列与单路径兼容、坏行具名 fail-loud、闭环只把
「确认跑完且日志已读」的脚本交给 `replace_scripts`（R-6 防洗白）。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from godot_qa_toolkit.attrmap import ledger_csv as lcsv

HB = '{"heartbeat": "u", "pid": 1}'
from godot_qa_toolkit.attrmap import ledger_cycle as lcyc
from godot_qa_toolkit.attrmap import ledger_writeback as lwb
from godot_qa_toolkit.gutexec.types import RunResult
from godot_qa_toolkit.map_errors import MapContractError
from godot_qa_toolkit.measurement import ledger_gut_leg

from tests.support import ledger_seed as seed

_ROOMY = {"sampled_at": 0.0, "mem_total_mib": 131072, "mem_available_mib": 120000,
          "cgroup_mem_max_mib": None, "cgroup_headroom_mib": None,
          "load1": 0.0, "load5": 0.0, "cores": 64}


def _batch_pass(units, csv_path):
    lines, executed = [], []
    for u in units:
        sres = u if str(u).startswith("res://") else "res://" + str(u)
        lines.append(f"{sres}\n* test_a\n[Passed]\n")
        executed.append(sres)
    if csv_path:
        p = Path(csv_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a", encoding="utf-8") as f:
            f.write(json.dumps({"heartbeat": "u", "pid": 1}) + "\n")
            for sres in executed:
                f.write(json.dumps({"identity": f"{sres}::test_a", "script": sres,
                                    "test": "test_a", "table": "data/c1.csv",
                                    "line": 2, "row_key": f"{csv_path}"}) + "\n")
    return RunResult(status="passed", rc=0, tail="", stdout="".join(lines),
                     tests_ran=len(units), pass_count=len(units), fail_count=0,
                     executed_scripts=executed,
                     evidence={"executed": executed, "pairs": [], "failing": []})


def test_parallel_legs_get_distinct_planned_csv_paths(tmp_path):
    state = {"legs": []}

    def _exec(slot_root, units, timeout_s, leg_env, leg_id):
        state["legs"].append({"units": list(units), "leg_env": dict(leg_env),
                              "env": ledger_gut_leg.batch_env(
                                  {"GQT_CSV_READ_LOG": str(tmp_path / "base.jsonl"),
                                   "GQT_OTHER": "keep"},
                                  leg_env, "/xdg", "/home", "/tmp")})
        return _batch_pass(list(units), (leg_env or {}).get("GQT_CSV_READ_LOG"))

    units = [f"res://tests/unit/test_{i:02d}.gd" for i in range(9)]
    out = ledger_gut_leg.run_instrumented(
        str(tmp_path), ["prod.gd"], units, 60, gut_dirs=["res://tests/"],
        run_uuid="isoA", env_extra={"GQT_CSV_READ_LOG": str(tmp_path / "base.jsonl"),
                                    "GQT_OTHER": "keep"},
        shard_width=3, slot_executor=_exec, machine_snapshot=_ROOMY)

    log_paths = [leg["leg_env"].get("GQT_CSV_READ_LOG") for leg in state["legs"]]
    assert len(log_paths) == 3 and len(set(log_paths)) == 3, log_paths
    assert all(lp and lp != str(tmp_path / "base.jsonl") for lp in log_paths)
    # R-12 白名单：声明键透传、隔离基底就位、计划 CSV 键最后覆盖
    for leg in state["legs"]:
        assert leg["env"]["GQT_OTHER"] == "keep"
        assert leg["env"]["HOME"] == "/home" and leg["env"]["XDG_DATA_HOME"] == "/xdg"
        assert leg["env"]["GQT_CSV_READ_LOG"] == leg["leg_env"]["GQT_CSV_READ_LOG"]
    assert sorted(out["csv_log_paths"]) == sorted(log_paths)
    # 每腿日志独立落盘且只含各自脚本记录；base 未被共写
    merged = []
    for lp in log_paths:
        assert Path(lp).is_file()
        merged.extend(Path(lp).read_text(encoding="utf-8").splitlines())
    assert len(merged) == 12  # pin: implementation-behavior: 9 条读表项 + 3 条腿级心跳行（§SPEC-061/R8 假写照真实钩子先写心跳行，行数随心跳证据+3）
    assert not Path(tmp_path / "base.jsonl").exists()


def test_single_leg_planned_csv_path_bound(tmp_path):
    state = {"legs": []}

    def _exec(slot_root, units, timeout_s, leg_env, leg_id):
        state["legs"].append({"units": list(units), "leg_env": dict(leg_env)})
        return _batch_pass(list(units), (leg_env or {}).get("GQT_CSV_READ_LOG"))

    out = ledger_gut_leg.run_instrumented(
        str(tmp_path), ["prod.gd"], ["res://tests/unit/test_a.gd",
                                     "res://tests/unit/test_b.gd"], 60,
        gut_dirs=["res://tests/"], run_uuid="singleU",
        env_extra={"GQT_CSV_READ_LOG": str(tmp_path / "single.csv.jsonl")},
        slot_executor=_exec, machine_snapshot=_ROOMY)
    assert len(state["legs"]) == 1
    bound = state["legs"][0]["leg_env"].get("GQT_CSV_READ_LOG")
    assert bound and bound != str(tmp_path / "single.csv.jsonl"), bound
    assert out["csv_log_paths"] == [bound]
    assert Path(bound).is_file()


def test_harvest_csv_read_log_accepts_list_and_single_str(tmp_path):
    proj = seed.make_project(tmp_path, files={
        "data/c1.csv": "k,v\nr2,1\n", "data/c2.csv": "k,v\nx9,5\n",
        "prod.gd": seed.node_src()})
    root = str(proj)
    p1 = Path(root) / "b1.jsonl"
    p2 = Path(root) / "b2.jsonl"
    p1.write_text(json.dumps({"script": "res://tests/unit/test_a.gd", "table": "data/c1.csv",
                              "line": 2, "row_key": "r2"}) + "\n"
                  + f"{HB}\n", encoding="utf-8")
    p2.write_text(json.dumps({"script": "tests/unit/test_b.gd", "table": "data/c2.csv",
                              "line": 2, "row_key": "x9"}) + "\n"
                  + f"{HB}\n", encoding="utf-8")

    doc = lwb.harvest_csv_read_log(root, [str(p1), Path(p2)],
                                   replace_scripts=["tests/unit/test_a.gd", "tests/unit/test_b.gd"])
    bs = doc["by_script"]
    assert set(bs) == {"tests/unit/test_a.gd", "tests/unit/test_b.gd"}
    assert bs["tests/unit/test_a.gd"]["data/c1.csv"]["row_keys"] == ["r2"]
    assert bs["tests/unit/test_b.gd"]["data/c2.csv"]["rows"] == [2]

    doc2 = lwb.harvest_csv_read_log(root, str(p1))
    assert "tests/unit/test_a.gd" in doc2["by_script"]


def test_harvest_multi_file_bad_line_fail_loud_with_file_label(tmp_path):
    proj = seed.make_project(tmp_path, files={"prod.gd": seed.node_src()})
    root = str(proj)
    good = Path(root) / "ok_part.jsonl"
    bad = Path(root) / "bad_part_2.jsonl"
    good.write_text(json.dumps({"script": "res://tests/unit/test_a.gd", "table": "data/c1.csv",
                                "line": 2, "row_key": "r2"}) + "\n"
                    + f"{HB}\n", encoding="utf-8")
    bad.write_text('{"script": "ok"}\n{not valid json\n', encoding="utf-8")
    with pytest.raises(MapContractError) as ei:
        lwb.harvest_csv_read_log(root, [str(good), str(bad)])
    assert "bad_part_2.jsonl" in str(ei.value)


def test_closed_loop_replaces_only_confirmed_csv_scripts(monkeypatch, tmp_path):
    seed.install_fake_env(monkeypatch)
    monkeypatch.delenv("GQT_MEASUREMENT_GHERKIN_DISABLED", raising=False)
    csv_rel = "data/c1.csv"
    proj = seed.make_project(tmp_path, features=(), files={
        csv_rel: "k,v\nr2,1\n", "prod.gd": seed.node_src(),
        "tests/unit/test_a.gd": seed.gut_src(["test_a"]),
        "tests/unit/test_b.gd": seed.gut_src(["test_a"])})
    root = str(proj)
    seed.seed_ledger(proj, [
        seed.make_rec(root, "res://tests/unit/test_a.gd::test_a",
                      "res://tests/unit/test_a.gd", {"prod.gd": [2]}),
        seed.make_rec(root, "res://tests/unit/test_b.gd::test_a",
                      "res://tests/unit/test_b.gd", {"prod.gd": [2]}),
    ])
    # 预置 test_b 的旧 CSV 读表项；真实记录器零读表时不建文件（Q3），本轮
    # test_b 腿无日志 → 不进 csv_completed → 旧读表边保留（不洗白）
    lcsv.merge_csv_reads(root, [{
        "script": "tests/unit/test_b.gd", "table": csv_rel, "line": 99, "row_key": "stale_b"}])
    assert csv_rel in lcsv.load_csv_reads(root)["by_script"].get("tests/unit/test_b.gd", {})

    state = {"legs": []}

    def _exec(slot_root, units, timeout_s, leg_env, leg_id):
        csv_p = (leg_env or {}).get("GQT_CSV_READ_LOG")
        state["legs"].append({"units": [str(u) for u in units], "csv": csv_p})
        res = _batch_pass(list(units), "")
        # 真实钩子建模（§SPEC-061/R8）：进程启动先写心跳行；只有 test_a 腿
        # 读表写读行，test_b 腿零读表 → 只有心跳、无读行 → 旧边被清（零读表
        # 心跳语义）；test_b 无日志 → 不进 completed → 旧边保留
        if any(str(u).endswith("test_a.gd") for u in units):
            p = Path(csv_p)
            p.parent.mkdir(parents=True, exist_ok=True)
            with open(p, "a", encoding="utf-8") as f:
                f.write(json.dumps({"heartbeat": "u_iso", "pid": 1}) + "\n")
                for u in units:
                    if str(u).endswith("test_a.gd"):
                        f.write(json.dumps(
                            {"script": str(u).removeprefix("res://"),
                             "table": csv_rel, "line": 2,
                             "row_key": "new_a"}) + "\n")
        return res

    class _ParallelRunner(ledger_gut_leg_runner()):
        def measure_gut_instrumented(self, *args, **kw):
            kw["workers"] = 2
            kw["slot_executor"] = _exec
            kw["machine_snapshot"] = _ROOMY
            return super().measure_gut_instrumented(*args, **kw)

    # 改 prod.gd 触发增量选测（含 test_a 与 test_b）与插桩腿
    (proj / "prod.gd").write_text(seed.node_src() + "# changed\n", encoding="utf-8")
    out = lcyc.refresh_cycle(root, files=["prod.gd"], timeout_s=60,
                             runner=_ParallelRunner())
    assert out["fresh"] is True
    assert len(state["legs"]) == 2

    bs = lcsv.load_csv_reads(root)["by_script"]
    assert "tests/unit/test_a.gd" in bs
    assert bs["tests/unit/test_a.gd"][csv_rel]["rows"] == [2]
    assert bs["tests/unit/test_a.gd"][csv_rel]["row_keys"] == ["new_a"]
    # Q3 真实记录器建模（§SPEC-061/R8 后契约）：test_b 腿零读表无日志 →
    # 不进 csv_completed、不进 replace_scripts → 旧读表边保留
    assert bs["tests/unit/test_b.gd"][csv_rel]["row_keys"] == ["stale_b"]


def ledger_gut_leg_runner():
    from godot_qa_toolkit.measurement import ledger_legs

    return ledger_legs.LedgerLegRunner
