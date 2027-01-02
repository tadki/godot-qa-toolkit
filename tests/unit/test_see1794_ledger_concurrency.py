"""SEE-1805 §SPEC-004：多进程并发写——各进程只写自己的记录，短锁合并
指针零丢失；并发同 key 唯一内容零 .tmp；持锁超时具名失败。

fork+Barrier+join(60)，finally 清理未退出子进程；全程零真 Godot。"""


from __future__ import annotations

import multiprocessing
import fcntl
from pathlib import Path

import pytest

from godot_qa_toolkit.attrmap import ledger_key as lk
from godot_qa_toolkit.attrmap import ledger_store as ls
from godot_qa_toolkit.map_errors import MapLockWaitTimeoutError

from tests.unit.attribution_fixtures import install_recipe

PROCS = 8  # pin: implementation-behavior: PROCS 并发压力用例同时运行子进程数 8
PER_CHILD = 25  # pin: implementation-behavior: PER_CHILD 每个并发子进程写入账本条数 25


def _proj(tmp_path: Path) -> Path:
    proj = tmp_path / "proj"
    proj.mkdir()
    install_recipe(proj)
    (proj / "prod.gd").write_text("extends Node\n", encoding="utf-8")
    return proj


def _child_records(root: str, proc_idx: int) -> list[dict]:
    out: list[dict] = []
    for i in range(PER_CHILD):
        script = f"res://tests/unit/test_p{proc_idx}_{i}.gd"
        out.append(lk.make_record(
            root, lane="test", arm="gut_full",
            identity=f"{script}::test_x", script=script,
            lines={"prod.gd": [2]}, production_rels=["prod.gd"]))
        out.append(lk.make_record(
            root, lane="script", arm="gut_full", identity=script,
            script=script, lines={}, production_rels=["prod.gd"]))
    return out


def _child_main(barrier, root_str: str, proc_idx: int) -> None:
    barrier.wait()
    ls.put_records(root_str, _child_records(root_str, proc_idx))


def test_concurrent_put_records_no_lost_updates(tmp_path):
    """8 进程 Barrier 并发 put_records 各写 25 测试 → 200 方法指针与
    200 夹具指针零丢失；对象可重算 key。"""
    ctx = multiprocessing.get_context("fork")
    root = _proj(tmp_path)
    barrier = ctx.Barrier(PROCS)
    procs = [ctx.Process(target=_child_main, args=(barrier, str(root), i))
             for i in range(PROCS)]
    for p in procs:
        p.start()
    try:
        for p in procs:
            p.join(timeout=60)
    finally:
        for p in procs:
            if p.is_alive():
                p.terminate()
                p.join(timeout=5)
    assert all(p.exitcode == 0 for p in procs), \
        [p.exitcode for p in procs]
    heads = ls.read_heads(str(root))
    assert heads is not None
    assert len(heads["method_heads"]) == PROCS * PER_CHILD
    assert len(heads["script_heads"]) == PROCS * PER_CHILD
    for _ident, key in list(heads["method_heads"].items())[:8]:
        obj = ls.read_object(str(root), key)
        assert obj is not None
        assert lk.compute_record_key(
            obj["identity"], obj["command_shape"], obj["input_files"],
            obj.get("env_subkey")) == key


def test_concurrent_same_key_unique_content_no_tmp(tmp_path):
    """并发同 key：create-if-absent 只留首写对象，内容唯一、零 .tmp。"""
    ctx = multiprocessing.get_context("fork")
    root = _proj(tmp_path)
    shared = lk.make_record(str(root), lane="test", arm="gut_full",
                            identity="res://tests/unit/test_a.gd::test_shared",
                            script="res://tests/unit/test_a.gd",
                            lines={"prod.gd": [2]}, production_rels=["prod.gd"])
    (root / "tests").mkdir(exist_ok=True)
    (root / "tests" / "test_a.gd").write_text("extends GutTest\n",
                                              encoding="utf-8")

    def _one() -> None:
        ls.put_records(str(root), [shared])

    procs = [ctx.Process(target=_one) for _ in range(PROCS)]
    for p in procs:
        p.start()
    try:
        for p in procs:
            p.join(timeout=60)
    finally:
        for p in procs:
            if p.is_alive():
                p.terminate()
                p.join(timeout=5)
    assert all(p.exitcode == 0 for p in procs)
    heads = ls.read_heads(str(root))
    assert set(heads["method_heads"]) == {shared["identity"]}
    strays = [p.name for p in ls.objects_dir(str(root)).iterdir()
              if p.name.endswith(".tmp")]
    assert strays == [], strays
    obj = ls.read_object(str(root), shared["key"])
    assert obj["identity"] == shared["identity"]


def test_heads_lock_timeout_named(tmp_path):
    """锁被外部持有时短锁等待具名超时（MapLockWaitTimeoutError）。"""
    root = _proj(tmp_path)
    lock_path = (Path(root) / ls.LEDGER_DIR_REL / "heads.json.lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lf = open(lock_path, "a+")
    try:
        fcntl.flock(lf.fileno(), fcntl.LOCK_EX)
        with pytest.raises(MapLockWaitTimeoutError):
            ls.merge_heads(str(root), {"target_files": ["prod.gd"]},
                           timeout_s=0.05)
    finally:
        fcntl.flock(lf.fileno(), fcntl.LOCK_UN)
        lf.close()
