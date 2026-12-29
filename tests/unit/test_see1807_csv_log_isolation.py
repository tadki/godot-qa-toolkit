"""SEE-1807 B06a：CSV 读表日志并发隔离与多文件收割单测（秒级、零真机零子进程）。

锁定：并行插桩批各写独立 JSONL 文件（无多进程并发追加同一文件）、单执行路径 `GQT_CSV_READ_LOG`
路径行为不变、`harvest_csv_read_log` 支持路径序列与单路径兼容、任一文件坏行具名 fail-loud、
闭环经真实 `LedgerLegRunner` 合并多批日志并按本轮执行脚本替换 `csv_reads` 旧项。
"""

from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest

from godot_qa_toolkit.attrmap import ledger_csv as lcsv
from godot_qa_toolkit.attrmap import ledger_cycle as lcyc
from godot_qa_toolkit.attrmap import ledger_writeback as lwb
from godot_qa_toolkit.map_errors import MapContractError
from godot_qa_toolkit.measurement import increment_runner, ledger_legs

from tests.support import ledger_seed as seed


def _patch_mod(monkeypatch, mod, mapping):
    for sym, fn in mapping.items():
        monkeypatch.setattr(mod, sym, fn)


def _install_gut_fakes(monkeypatch, state):
    lock = threading.Lock()

    def _fake_exec(root, dirs, script_names, timeout_s, templates, causal, run_uuid, *, env_extra=None):
        names = list(script_names)
        log_p = (env_extra or {}).get("GQT_CSV_READ_LOG")
        with lock:
            state.setdefault("calls", []).append((list(names), run_uuid, log_p, dict(env_extra or {})))
            state["by_uuid"] = state.get("by_uuid", {})
            state["by_uuid"][run_uuid] = names
            if log_p:
                # 同一执行进程连续追加记录（模拟单进程内多行写同一自有日志）
                with open(log_p, "a", encoding="utf-8") as f:
                    for n in names:
                        sres = f"res://tests/unit/{n}"
                        row = {"identity": f"{sres}::test_a", "script": sres,
                               "test": "test_a", "table": "data/c1.csv",
                               "line": 2, "row_key": f"{log_p}"}
                        if state.get("only_test_a") and not n.startswith("test_a"):
                            continue
                        f.write(json.dumps(row) + "\n")
        results = []
        for n in names:
            sres = f"res://tests/unit/{n}"
            results.append({"script": n, "rc": 0, "error": None,
                            "out": f"{sres}\n* test_a\n[Passed]\n",
                            "evidence": {"executed": [sres], "pairs": [], "failing": []}})
        return results, [f"/tmp/fake_b06a_xdg_{run_uuid}"]

    def _fake_read(root, run_uuid, templates, xdg_homes, *, arm="gut_full"):
        t2l = {}
        for n in state["by_uuid"].get(run_uuid, []):
            sres = f"res://tests/unit/{n}"
            t2l[f"{sres}::test_a"] = {"prod.gd": [2]}
        return {"test_to_lines": t2l, "script_to_lines": {},
                "test_to_functions": {}, "script_to_functions": {},
                "leg_evidence": {"bundles": 1, "probes_fired": 4, "vacuous": False}}

    _patch_mod(monkeypatch, increment_runner, {
        "prepare_attr_templates": lambda *a, **k: {
            "prod.gd": {"abs": "/x/prod.gd", "src": "", "template": "t"}},
        "execute_rerun_scripts": _fake_exec,
        "read_probe_facts": _fake_read,
    })


def test_parallel_batches_use_distinct_csv_log_files(monkeypatch, tmp_path):
    state = {}
    _install_gut_fakes(monkeypatch, state)
    base_log = str(tmp_path / "csv_reads.jsonl")
    names = [f"test_{i:02d}.gd" for i in range(9)]
    out = ledger_legs.LedgerLegRunner().measure_gut_instrumented(
        str(tmp_path), ["prod.gd"], names, 60, workers=3, run_uuid="isoA",
        env_extra={"GQT_CSV_READ_LOG": base_log, "GQT_OTHER": "keep"})

    log_paths = [c[2] for c in state["calls"]]
    assert len(log_paths) == 3 and len(set(log_paths)) == 3, log_paths
    assert all(lp != base_log for lp in log_paths)
    assert all(c[3].get("GQT_OTHER") == "keep" for c in state["calls"])
    assert sorted(out["csv_log_paths"]) == sorted(log_paths)
    # 每个批次日志独立落盘且含各自脚本记录，原 base 文件未多批共写
    merged_lines = []
    for lp in log_paths:
        assert Path(lp).is_file()
        merged_lines.extend(Path(lp).read_text(encoding="utf-8").splitlines())
    assert len(merged_lines) == 9
    assert not Path(base_log).exists()


def test_single_worker_path_preserves_exact_csv_log_env(monkeypatch, tmp_path):
    state = {}
    _install_gut_fakes(monkeypatch, state)
    base_log = str(tmp_path / "single.csv.jsonl")
    out = ledger_legs.LedgerLegRunner().measure_gut_instrumented(
        str(tmp_path), ["prod.gd"], ["test_a.gd", "test_b.gd"], 60,
        run_uuid="singleU", env_extra={"GQT_CSV_READ_LOG": base_log})
    assert len(state["calls"]) == 1
    assert state["calls"][0][2] == base_log
    assert out["csv_log_paths"] == [base_log]
    assert Path(base_log).is_file()


def test_harvest_csv_read_log_accepts_list_and_single_str(tmp_path):
    proj = seed.make_project(tmp_path, files={
        "data/c1.csv": "k,v\nr2,1\n", "data/c2.csv": "k,v\nx9,5\n",
        "prod.gd": seed.node_src()})
    root = str(proj)
    p1 = Path(root) / "b1.jsonl"
    p2 = Path(root) / "b2.jsonl"
    p1.write_text(json.dumps({"script": "res://tests/unit/test_a.gd", "table": "data/c1.csv",
                              "line": 2, "row_key": "r2"}) + "\n", encoding="utf-8")
    p2.write_text(json.dumps({"script": "tests/unit/test_b.gd", "table": "data/c2.csv",
                              "line": 2, "row_key": "x9"}) + "\n", encoding="utf-8")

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
                                "line": 2, "row_key": "r2"}) + "\n", encoding="utf-8")
    bad.write_text('{"script": "ok"}\n{not valid json\n', encoding="utf-8")
    with pytest.raises(MapContractError) as ei:
        lwb.harvest_csv_read_log(root, [str(good), str(bad)])
    assert "bad_part_2.jsonl" in str(ei.value)


def test_closed_loop_parallel_batches_harvest_and_replace_csv_reads(monkeypatch, tmp_path):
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
    # 预置 test_b 的旧 CSV 读表项，本轮 test_b 重跑后未读该表 → 必须被 replace_scripts 清除
    lcsv.merge_csv_reads(root, [{
        "script": "tests/unit/test_b.gd", "table": csv_rel, "line": 99, "row_key": "stale_b"}])
    assert csv_rel in lcsv.load_csv_reads(root)["by_script"].get("tests/unit/test_b.gd", {})

    state = {"only_test_a": True}
    _install_gut_fakes(monkeypatch, state)

    class _ParallelRunner(ledger_legs.LedgerLegRunner):
        def measure_gut_instrumented(self, *args, **kw):
            kw["workers"] = 2
            return super().measure_gut_instrumented(*args, **kw)

    # 改 prod.gd 触发增量选测（含 test_a 与 test_b）与插桩腿
    (proj / "prod.gd").write_text(seed.node_src() + "# changed\n", encoding="utf-8")
    out = lcyc.refresh_cycle(root, files=["prod.gd"], timeout_s=60,
                             runner=_ParallelRunner())
    assert out["fresh"] is True

    log_paths = [c[2] for c in state["calls"]]
    assert len(set(log_paths)) == 2, log_paths
    bs = lcsv.load_csv_reads(root)["by_script"]
    assert "tests/unit/test_a.gd" in bs
    assert bs["tests/unit/test_a.gd"][csv_rel]["rows"] == [2]
    assert bs["tests/unit/test_a.gd"][csv_rel]["row_keys"] != ["stale_b"]
    # test_b 本轮重跑未读该 CSV，旧项已被清理
    assert "tests/unit/test_b.gd" not in bs
