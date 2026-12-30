"""SEE-1807 B06d-1：插桩 GUT 腿 runplan 批化单测（秒级，原并行分批测试改钉）。

零真机：公开依赖注入（假 `slot_executor`、假 `read_probe_facts`），断言 9 脚本 × 并发宽 3
切成 3 个不相交精确批——一进程一批（腿数==批数==进程数）、各腿收到独立 CSV 日志路径、
行覆盖/verdicts/`leg_evidence` 跨腿正确合并、单脚本小批单腿且 `run_uuid` 透传、
批内零执行证据脚本进 `not_run`（R-7）。
"""

from __future__ import annotations

from pathlib import Path

from godot_qa_toolkit.gutexec.types import RunResult
from godot_qa_toolkit.measurement import increment_runner, ledger_gut_leg

_ROOMY = {"sampled_at": 0.0, "mem_total_mib": 131072, "mem_available_mib": 120000,
          "cgroup_mem_max_mib": None, "cgroup_headroom_mib": None,
          "load1": 0.0, "load5": 0.0, "cores": 64}


def _patch_mod(monkeypatch, mod, mapping):
    for sym, fn in mapping.items():
        monkeypatch.setattr(mod, sym, fn)


def _batch_pass(units: list, batch_idx: int, csv_paths: list) -> RunResult:
    lines: list = []
    executed: list = []
    for u in units:
        sc = u if str(u).startswith("res://") else "res://" + str(u)
        lines.append(f"{sc}\n* test_a\n[Passed]\n")
        executed.append(sc)
    if csv_paths and csv_paths[-1]:
        p = Path(csv_paths[-1])
        p.parent.mkdir(parents=True, exist_ok=True)
        # 真实钩子先写心跳行（§SPEC-061/R8：无心跳行不算收割成功）
        p.write_text('{"identity": "x", "script": "s"}\n'
                     '{"heartbeat": "u", "pid": 1}\n', encoding="utf-8")
    return RunResult(status="passed", rc=0, tail="", stdout="".join(lines),
                     tests_ran=len(units), pass_count=len(units), fail_count=0,
                     executed_scripts=executed,
                     evidence={"executed": executed, "pairs": [], "failing": []})


def _install_fakes(monkeypatch):
    state = {"legs": [], "read_calls": []}

    def _fake_read(root, run_uuid, templates, xdg_homes, *, arm="gut_full"):
        state["read_calls"].append({"uuid": run_uuid, "arm": arm,
                                    "xdg": list(xdg_homes)})
        t2l, s2l, t2f = {}, {}, {}
        for i, leg in enumerate(state["legs"]):
            for u in leg["units"]:
                sc = u if str(u).startswith("res://") else "res://" + str(u)
                ln = 10 + i  # 同名目标行按腿位移，验证跨腿并集
                t2l[f"{sc}::test_a"] = {"p1.gd": [ln]}
                s2l[sc] = {"p1.gd": [ln]}
                t2f[f"{sc}::test_a"] = [f"p1.gd::f{ln}"]
        return {"test_to_lines": t2l, "script_to_lines": s2l,
                "test_to_functions": t2f, "script_to_functions": {},
                "leg_evidence": {"bundles": len(templates), "probes_fired": 15,
                                 "vacuous": False}}

    _patch_mod(monkeypatch, increment_runner, {
        "prepare_attr_templates": lambda root, *a, **k: {
            "p1.gd": {"abs": str(Path(root) / "p1.gd"), "src": "", "template": "t"}},
        "read_probe_facts": _fake_read,
    })
    return state


def test_batches_one_process_per_batch_merge_and_distinct_csv(monkeypatch, tmp_path):
    st = _install_fakes(monkeypatch)
    registered_xdg: list = []

    def _xdg_factory():
        xdg = str(tmp_path / f"xdg_leg_{len(registered_xdg):02d}")
        registered_xdg.append(xdg)
        return xdg

    units = [f"res://tests/unit/test_{i:02d}.gd" for i in range(9)]
    out = ledger_gut_leg.run_instrumented(
        str(tmp_path), ["p1.gd"], units, 60, gut_dirs=["res://tests/"],
        run_uuid="baseA", env_extra={"GQT_CSV_READ_LOG": str(tmp_path / "log.jsonl")},
        shard_width=3, slot_executor=_fake_leg_exec(st), xdg_factory=_xdg_factory,
        machine_snapshot=_ROOMY)

    # 一进程一批：腿数==批数==3，各腿精确不相交、并集==全部脚本
    assert len(st["legs"]) == 3
    all_units = sorted(u for leg in st["legs"] for u in leg["units"])
    assert all_units == sorted(units)
    assert len({tuple(sorted(leg["units"])) for leg in st["legs"]}) == 3
    # B06a 并发隔离契约（改钉到新缝）：各腿独立 CSV 日志路径，facts 原样回报
    batch_logs = [str((leg["leg_env"] or {}).get("GQT_CSV_READ_LOG") or "")
                  for leg in st["legs"]]
    assert all(p.startswith(str(tmp_path)) for p in batch_logs)
    assert len(set(batch_logs)) == 3
    assert sorted(out["csv_log_paths"]) == sorted(batch_logs)
    assert sorted(out["csv_completed_scripts"]) == sorted(units)
    # R-5/I-13：每腿登记独立 XDG 目录，唯一一次读回收到的清单与登记一致
    assert len(registered_xdg) == 3 and len(set(registered_xdg)) == 3
    assert len(st["read_calls"]) == 1
    assert st["read_calls"][0]["uuid"] == "baseA" and st["read_calls"][0]["arm"] == "gut_full"
    assert st["read_calls"][0]["xdg"] == registered_xdg
    assert out["test_to_lines"] and len(out["test_to_lines"]) == 9
    all_lines = sorted({v["p1.gd"][0] for v in out["test_to_lines"].values()})
    assert all_lines == [10, 11, 12]
    assert len(out["verdicts"]) == 9  # pin: implementation-behavior: verdicts 并行腿裁决结果列表长度固定为 9
    assert all(v["verdict"] == "green" for v in out["verdicts"].values())
    assert len(out["executed_scripts"]) == 9 and out["not_run"] == []
    assert out["leg_evidence"]["probes_fired"] == 15
    assert out["leg_evidence"]["bundles"] == 1 and out["leg_evidence"]["vacuous"] is False


def _fake_leg_exec(st):
    def _exec(slot_root, units, timeout_s, leg_env, leg_id):
        idx = len(st["legs"])
        st["legs"].append({"units": list(units), "leg_env": dict(leg_env),
                           "leg_id": leg_id})
        return _batch_pass(list(units), idx,
                           [str((leg_env or {}).get("GQT_CSV_READ_LOG") or "")])
    return _exec


def test_zero_evidence_script_into_not_run_and_small_batch_single_leg(monkeypatch, tmp_path):
    st = _install_fakes(monkeypatch)
    base_exec = _fake_leg_exec(st)

    def _exec_missing_one(slot_root, units, timeout_s, leg_env, leg_id):
        res = base_exec(slot_root, units, timeout_s, leg_env, leg_id)
        # 恰一个脚本零执行证据（头部未出现在 stdout/evidence）→ R-7 not_run
        lost = "res://tests/unit/test_05.gd"
        if lost not in [str(u) for u in units]:
            return res
        res.executed_scripts = [s for s in res.executed_scripts if s != lost]
        res.evidence = dict(res.evidence or {},
                            executed=[s for s in (res.evidence or {}).get("executed", [])
                                      if s != lost])
        res.stdout = res.stdout.replace(f"{lost}\n", "")
        return res

    units = [f"res://tests/unit/test_{i:02d}.gd" for i in range(6)]
    out = ledger_gut_leg.run_instrumented(
        str(tmp_path), ["p1.gd"], units, 60, gut_dirs=["res://tests/"],
        run_uuid="baseB", shard_width=2, slot_executor=_exec_missing_one,
        machine_snapshot=_ROOMY)
    lost = [n for n in out["not_run"] if n.get("script") == units[-1]]
    assert lost and lost[0]["shape"] == "zero_execution_evidence", out["not_run"]
    assert units[-1] not in out["executed_scripts"]
    assert set(units[:-1]) <= set(out["executed_scripts"])

    # 单脚本小批：恰 1 腿，run_uuid 透传到读回
    st2 = _install_fakes(monkeypatch)
    out_s = ledger_gut_leg.run_instrumented(
        str(tmp_path), ["p1.gd"], ["res://tests/unit/test_a.gd"], 60,
        gut_dirs=["res://tests/"], run_uuid="orig_uuid",
        slot_executor=_fake_leg_exec(st2), machine_snapshot=_ROOMY)
    assert len(st2["legs"]) == 1
    assert st2["read_calls"][0]["uuid"] == "orig_uuid"
    assert out_s["test_to_lines"] and out_s["not_run"] == []
