"""SEE-1738 §SPEC-023(c)/§SPEC-032：卡住登记表在入口与并行面的投影。

- 并行/单文件投影：`executor._project_single_file` 把本轮登记表落进
  summary 的 `hang_events`；
- 两个入口在建 run 时绑定项目根与运行号（落盘表才跨进程共享）；
- 分片子进程从 payload 沿用父层运行号。
"""

from __future__ import annotations

import sys
from types import SimpleNamespace
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "src"

sys.path.insert(0, str(SRC))

from godot_qa_toolkit.mutation import executor, hang_registry, merging  # noqa: E402


def _site(sid: str = "s#0"):
    return SimpleNamespace(stable_id=sid, scope_id="sc")


def _kw():
    return dict(channel="cold", selection="dir",
                face="glob:res://tests/", scope_hash="h",
                target="res://x.gd", wait_cap_ms=120000,
                wait_source="default", waited_ms=1000, progress=None)


def test_project_single_file_projects_hang_events(tmp_path):
    hang_registry.reset_local()
    hang_registry.configure(str(tmp_path), "run-a")
    hang_registry.record(_site(), **_kw())
    envelope = {"results": [{"summary": {}}], "stage_timings": {}, "jobs": 0,
                "disk_delta_bytes": 0}
    executor._project_single_file(envelope, ["x.gd"], str(tmp_path))
    summary = envelope["results"][0]["summary"]
    assert summary.get("hang_events"), summary
    assert summary["hang_events"][0]["site"] == "s#0", summary
    hang_registry.reset_local()


def test_parallel_entry_configures_hang_registry(tmp_path):
    from godot_qa_toolkit.mutation import host_wait
    key = host_wait.face_key("res://tests/")
    hang_registry.reset_local()
    host_wait.reset_history()
    host_wait.configure(str(tmp_path))
    for _ in range(5):
        host_wait.record_normal_run(key, 10000)
    host_wait.reset_history()
    executor.run_mutation_files(
        ["res://x.gd"], str(tmp_path),
        precomputed_plan={"problems": [{"severity": "error", "code": "probe",
                                        "evidence": {}, "fix": ""}],
                          "elapsed_s": 0.0},
        tests_glob="res://tests/")
    assert hang_registry.run_id(), "并行入口必须绑定本轮运行号"
    assert host_wait.derive_wait_ms(key) == (40000, 5), (
        "并行入口必须装载落盘样本（§SPEC-024）")
    hang_registry.record(_site(), **_kw())
    table = tmp_path / ".qa-cache" / "hang-registry.json"
    assert table.is_file(), "入口绑定的存储根必须生效（落盘表）"
    hang_registry.reset_local()
    host_wait.reset_history()


def test_chunk_worker_configures_run_id_from_payload(tmp_path, monkeypatch):
    hang_registry.reset_local()
    monkeypatch.setattr(merging, "_x",
                        lambda name: (lambda *a, **k: {"ok": True,
                                                       "mutants": 0}))
    payload = {"project_root": str(tmp_path), "file": "res://x.gd",
               "budget": 1, "timeout_s": 10, "tests_glob": None,
               "baseline": None, "retry_ids": [], "serial": True,
               "binary_kind": None, "timeout_factor": 2.0,
               "identity": None, "select_mode": "line",
               "selection_meta": None, "kill_bail": None,
               "hang_run_id": "parent-run-7"}
    merging._chunk_worker(payload)
    assert hang_registry.run_id() == "parent-run-7", hang_registry.run_id()
    hang_registry.reset_local()
