"""SEE-1667 编码第二批 S2（§SPEC-008(b)）：store 接线走真实路径的常驻钉。

`722cda1` 的两例只钉了 `_worker_store` 辅助函数——删掉 chunk 构造里的
`store_tests_glob` 或 `_chunk_worker` 的传参，测试照样全绿。本文件两例
走真实路径：

1. 驱动真实的行组 chunk 构造（`_line_chunk_for`），断言 payload 携带
   `store_tests_glob` = 文件级 glob；
2. 驱动 `_chunk_worker`（monkeypatch run_mutation），断言传进
   `run_mutation` 的 resume2_store 的 store key == 父层同参构造的 store key。
"""

from __future__ import annotations

import godot_qa_toolkit.mutation.merging as merging


def test_line_chunk_payload_carries_file_level_store_glob(tmp_path):
    """真实组 chunk 构造：payload 带文件级 store_tests_glob（组 glob 只
    承载 GUT 面）。删掉构造里的 store_tests_glob 本例即红。"""
    from godot_qa_toolkit.mutation.ops import Mutant
    from godot_qa_toolkit.mutation import planning

    m = Mutant(file="calc.gd", line=6, column=10, operator="AOR",
               original="+", mutated="-", kind="AOR")
    chunk, uncovered, meta = planning._line_chunk_for(
        "calc.gd", str(tmp_path), "res://.gqt-attr-select/filelevel/",
        "linux", {"test_add"}, [m],
        baseline=None, timeout_factor=1.0, timeout_s=120, budget=30,
        mutate_all=False, attention=None, run_id="r1", identity=None,
        worker_channel=True, total_sites=1,
        selection_meta={"source": "runtime_mapping",
                        "mapping": {"path": str(tmp_path / "m.json")}},
        by_name={"test_add": ("res://tests/test_calc.gd",)},
        seq=0, executed_list=[m])
    assert chunk is not None
    assert chunk["tests_glob"] != "res://.gqt-attr-select/filelevel/"
    assert chunk["store_tests_glob"] == "res://.gqt-attr-select/filelevel/"
    assert uncovered == {"signature": ["test_add"], "tests": 1,
                         "mutants": 1}


def test_chunk_worker_passes_parent_keyed_store_to_run_mutation(
        tmp_path, monkeypatch):
    """驱动 _chunk_worker：传入 run_mutation 的 resume2_store 的 store key
    必须等于父层同参构造的 store key。删掉 _chunk_worker 的传参本例即红。"""
    from godot_qa_toolkit.mutation.resume2 import ResumeStoreV2

    captured: dict = {}

    def fake_run_mutation(*a, **k):
        captured["store"] = k.get("resume2_store")
        return {"tool": "mutation", "ok": True, "summary": {},
                "failures": []}

    import godot_qa_toolkit.mutation.executor as executor_mod
    monkeypatch.setattr(executor_mod, "run_mutation", fake_run_mutation)

    file_glob = "res://.gqt-attr-select/filelevel/"
    group_glob = "res://.gqt-attr-select/groupdir/"
    payload = {
        "file": "calc.gd", "project_root": str(tmp_path),
        "budget": 30, "timeout_s": 120, "tests_glob": group_glob,
        "store_tests_glob": file_glob, "binary_kind": "linux",
        "retry_ids": ["calc.gd#func:add#1"], "baseline": {"snap": {}},
        "identity": {"inject_scheme": "disk-farm/1"},
        "worker_channel": True, "selection_mode": "line",
        "selection_meta": {"source": "runtime_mapping"},
    }
    merging._chunk_worker(payload)
    assert captured.get("store") is not None, \
        "_chunk_worker 必须给 run_mutation 传 resume2_store"
    parent = ResumeStoreV2(str(tmp_path), "calc.gd", file_glob,
                           binary_kind="linux",
                           identity=payload["identity"])
    assert captured["store"].key == parent.key


def test_chunk_worker_no_injection_when_same_glob(tmp_path, monkeypatch):
    """组 glob == 文件级 glob：零注入（worker 自建即同 key）。"""
    import godot_qa_toolkit.mutation.executor as executor_mod

    captured: dict = {}

    def fake_run_mutation(*a, **k):
        captured["store"] = k.get("resume2_store")
        return {"tool": "mutation", "ok": True, "summary": {},
                "failures": []}

    monkeypatch.setattr(executor_mod, "run_mutation", fake_run_mutation)
    payload = {
        "file": "calc.gd", "project_root": str(tmp_path),
        "budget": 30, "timeout_s": 120,
        "tests_glob": "res://.gqt-attr-select/same/",
        "store_tests_glob": "res://.gqt-attr-select/same/",
        "binary_kind": "linux", "retry_ids": ["x#1"],
        "baseline": {"snap": {}}, "identity": None,
        "worker_channel": True, "selection_mode": "line",
    }
    merging._chunk_worker(payload)
    assert captured.get("store") is None
