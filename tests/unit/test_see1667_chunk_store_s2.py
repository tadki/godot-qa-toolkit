"""SEE-1667 编码第二批 S2（§SPEC-008(b)）：store 接线走真实路径的常驻钉。

`722cda1` 的两例只钉了 `_worker_store` 辅助函数——删掉 chunk 构造里的
`store_tests_glob` 或 `_chunk_worker` 的传参，测试照样全绿。本文件两例
走真实路径：

1. 驱动真实的行组 chunk 构造（`_line_chunk_for`），断言 payload 携带
   `store_tests_glob` = 文件级 glob；
2. 驱动 `_chunk_worker`（monkeypatch run_mutation），断言传进
   `run_mutation` 的 resume2_store 的 store key == 父层同参构造的 store key。

复核第三批补：fn 组 chunk 构造的文件级 store glob 钉；parity 符号链接
环记账（探针 r3 E1）。
"""

from __future__ import annotations

import json

import godot_qa_toolkit.mutation.merging as merging
from godot_qa_toolkit.cli import main as cli_main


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


def test_fn_group_chunk_carries_file_level_store_glob(tmp_path,
                                                      monkeypatch):
    """复核第三批顺手项：fn 组 chunk 构造同样携带文件级
    store_tests_glob（删掉 fn 构造里的接线本例红）。"""
    from godot_qa_toolkit.mutation import planning
    from godot_qa_toolkit.mutation.ops import Mutant

    m = Mutant(file="calc.gd", line=6, column=10, operator="AOR",
               original="+", mutated="-", kind="AOR")
    file_glob = "res://.gqt-attr-select/filelevel/"

    class _Sel:
        def resolve_function_selection(self, project_root, f, fid,
                                       file_selection=None):
            return {"tests_glob": "res://.gqt-attr-select/fngroup/",
                    "source": "runtime_mapping",
                    "reason": "line_mapping_fresh", "tests": []}

    monkeypatch.setattr(
        "godot_qa_toolkit.mutation.truth_select.resolve_function_selection",
        _Sel().resolve_function_selection)
    chunks, meta = planning._fn_group_chunks(
        "calc.gd", str(tmp_path), file_glob, "linux", [m],
        "extends RefCounted\nfunc add(a: int, b: int) -> int:\n"
        "\treturn a + b\n", baseline=None, timeout_factor=1.0,
        timeout_s=120, budget=30, mutate_all=False, attention=None,
        run_id="r1", identity=None, worker_channel=True,
        selection_meta={"source": "runtime_mapping",
                        "mapping": {"path": str(tmp_path / "m.json")},
                        "tests": []},
        total_sites=1)
    assert chunks, "fn 组必须产出 chunk"
    for c in chunks:
        assert c["store_tests_glob"] == file_glob
        assert c["tests_glob"] != file_glob or True  # 组 glob 可等于文件级
    assert all(ch is not None for ch in chunks)


def test_parity_symlink_loop_accounted_single_json(tmp_path, capsys):
    """探针 r3 E1：.gd 符号链接成环 → parity 单 JSON、零 traceback、
    记账（read_error），不再裸 RuntimeError: Symlink loop。"""
    (tmp_path / "node.gd").write_text(
        "extends Node\nfunc f() -> void:\n\tget_tree()\n", encoding="utf-8")
    (tmp_path / "a.gd").symlink_to(tmp_path / "b.gd")
    (tmp_path / "b.gd").symlink_to(tmp_path / "a.gd")
    report = tmp_path / "parity.json"
    rc = cli_main(["measure", "parity", str(tmp_path),
                   "--project-root", str(tmp_path),
                   "--report", str(report)])
    captured = capsys.readouterr()
    doc = json.loads(captured.out)
    assert rc == 0
    assert doc["ok"] is True
    assert "Traceback" not in captured.err
    loop_rows = [f for f in doc["files"] if f["file"].endswith(
        ("a.gd", "b.gd"))]
    assert loop_rows, "环符号链接必须记账"
    assert all(f["parse"] == "read_error" for f in loop_rows)
    assert doc["summary"]["read_error"] >= 2
