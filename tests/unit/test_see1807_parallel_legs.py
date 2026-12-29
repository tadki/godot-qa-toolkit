"""SEE-1807 B05b：`LedgerLegRunner.measure_gut_instrumented` 槽池并行分批合并单测（秒级）。

零真机：通过公开 `increment_runner` 函数 patch 注入假执行/假读回，验证并行批次使用各自独立
`run_uuid` 调用执行与 `read_probe_facts`、行覆盖/脚本行/函数/verdicts/`leg_evidence` 正确合并，
以及默认小批（<8 脚本）走单路调用保持兼容。
"""

from __future__ import annotations

import threading
from pathlib import Path

from godot_qa_toolkit.measurement import increment_runner, ledger_legs


def _patch_mod(monkeypatch, mod, mapping):
    for sym, fn in mapping.items():
        monkeypatch.setattr(mod, sym, fn)


def _install_parallel_fakes(monkeypatch):
    lock = threading.Lock()
    state = {"exec_calls": [], "read_calls": [], "by_uuid": {}, "not_run_uuid": None}

    def _fake_exec(root, dirs, script_names, timeout_s, templates, causal, run_uuid, *, env_extra=None):
        names = list(script_names)
        with lock:
            state["exec_calls"].append((names, run_uuid, env_extra))
            state["by_uuid"][run_uuid] = names
        results = []
        for i, n in enumerate(names):
            base = Path(n).stem
            results.append({
                "script": n, "rc": 0, "error": None,
                "out": f"res://tests/unit/{base}.gd\n* test_a\n[Passed]\n",
                "evidence": {"executed": [f"res://tests/unit/{base}.gd"], "pairs": [], "failing": []},
            })
        if run_uuid == state["not_run_uuid"]:
            results.append({"script": "missing.gd", "rc": None, "error": "boom",
                            "out": "", "evidence": {}})
        return results, [f"/tmp/fake_xdg_{run_uuid}"]

    def _fake_read(root, run_uuid, templates, xdg_homes, *, arm="gut_full"):
        with lock:
            state["read_calls"].append((run_uuid, arm, list(xdg_homes)))
            names = list(state["by_uuid"].get(run_uuid) or [])
        t2l = {}
        s2l = {}
        t2f = {}
        for n in names:
            base = Path(n).stem
            sc = f"res://tests/unit/{base}.gd"
            # 同一文件 p1.gd 不同 worker 不同行，验证按记录合并与全集覆盖
            ln = 10 + (int(run_uuid.split("_p")[-1]) if "_p" in run_uuid else 0)
            t2l[f"{sc}::test_a"] = {"p1.gd": [ln]}
            s2l[sc] = {"p1.gd": [ln]}
            t2f[f"{sc}::test_a"] = [f"p1.gd::f{ln}"]
        return {
            "test_to_lines": t2l, "script_to_lines": s2l,
            "test_to_functions": t2f, "script_to_functions": {},
            "leg_evidence": {"bundles": len(templates), "probes_fired": 5,
                             "vacuous": False},
        }

    _patch_mod(monkeypatch, increment_runner, {
        "prepare_attr_templates": lambda *a, **k: {"p1.gd": {"abs": "/x/p1.gd", "src": "", "template": "t"}},
        "execute_rerun_scripts": _fake_exec,
        "read_probe_facts": _fake_read,
    })
    return state


def test_parallel_batches_merge_facts_and_distinct_run_uuids(monkeypatch, tmp_path):
    st = _install_parallel_fakes(monkeypatch)
    names = [f"test_{i:02d}.gd" for i in range(9)]
    out = ledger_legs.LedgerLegRunner().measure_gut_instrumented(
        str(tmp_path), ["p1.gd"], names, 60, workers=3, run_uuid="baseA",
        env_extra={"GQT_CSV_READ_LOG": "/tmp/fake_log.jsonl"})

    exec_uuids = {c[1] for c in st["exec_calls"]}
    read_uuids = {c[0] for c in st["read_calls"]}
    assert len(exec_uuids) == 3 and exec_uuids == read_uuids, (exec_uuids, read_uuids)
    # 每个 worker 的 read_probe_facts 只收到自己的 xdg_homes
    for ru, arm, xdg_list in st["read_calls"]:
        assert xdg_list == [f"/tmp/fake_xdg_{ru}"]
        assert arm == "gut_full"
    # B06a 并发隔离契约：各并行批收到独立派生的 CSV 日志路径（其余 env_extra 键透传不变）
    batch_logs = [str((c[2] or {}).get("GQT_CSV_READ_LOG") or "") for c in st["exec_calls"]]
    assert all(p.startswith("/tmp/fake_log") and p.endswith(".jsonl") for p in batch_logs)
    assert len(set(batch_logs)) == 3
    assert set(out["csv_log_paths"]) == set(batch_logs)

    # 9 个脚本无重复无遗漏覆盖
    all_exec_names = sorted(n for c in st["exec_calls"] for n in c[0])
    assert all_exec_names == sorted(names)

    assert len(out["test_to_lines"]) == 9
    # 每条身份获得其所属 worker 的实测行，全集行并集包含三批行
    all_lines = sorted({v["p1.gd"][0] for v in out["test_to_lines"].values()})
    assert len(all_lines) == 3
    assert len(out["verdicts"]) == 9
    assert all(v["verdict"] == "green" for v in out["verdicts"].values())
    assert len(out["executed_scripts"]) == 9
    assert out["not_run"] == []
    assert out["leg_evidence"]["probes_fired"] == 15  # 3 批 × 5 合并求和
    assert out["leg_evidence"]["bundles"] == 1 and out["leg_evidence"]["vacuous"] is False


def test_parallel_batches_union_not_run_and_small_batch_single_call(monkeypatch, tmp_path):
    st = _install_parallel_fakes(monkeypatch)
    lock = threading.Lock()
    marked = set()

    orig_exec = increment_runner.execute_rerun_scripts

    def _flaky_second(root, dirs, script_names, timeout_s, templates, causal, run_uuid, *, env_extra=None):
        res, xdg = orig_exec(root, dirs, script_names, timeout_s, templates, causal, run_uuid, env_extra=env_extra)
        with lock:
            is_second = bool(marked) and run_uuid not in marked
            marked.add(run_uuid)
        if is_second:
            res.append({"script": "lost.gd", "rc": None, "error": "lost",
                        "out": "", "evidence": {}})
        return res, xdg

    _patch_mod(monkeypatch, increment_runner, {"execute_rerun_scripts": _flaky_second})
    names = [f"test_{i:02d}.gd" for i in range(6)]
    out = ledger_legs.LedgerLegRunner().measure_gut_instrumented(
        str(tmp_path), ["p1.gd"], names, 60, workers=2, run_uuid="baseB")
    assert any(x.get("detail") == "lost" for x in out["not_run"]), out["not_run"]

    # 默认小批（<8 脚本不传 workers）走单路，run_uuid 与入参一致（兼容既有测试）
    st_small = _install_parallel_fakes(monkeypatch)
    out_s = ledger_legs.LedgerLegRunner().measure_gut_instrumented(
        str(tmp_path), ["p1.gd"], ["test_a.gd"], 60, run_uuid="orig_uuid")
    assert len(st_small["exec_calls"]) == 1 and st_small["exec_calls"][0][1] == "orig_uuid"
    assert out_s["test_to_lines"]
