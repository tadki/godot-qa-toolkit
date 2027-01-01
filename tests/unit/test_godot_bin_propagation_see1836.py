"""SEE-1836 §SPEC-031 承接文件：阶段③新增的两条 godot bin 会话槽传播
用例自 ``test_godot_bin_unify_see1525.py`` 挪入——该文件回到集成分支的
用例集合（条数基线恢复 34），本文件 2 条、未登记基线（SEE-1819 单文件
18 条上限内）。用例体与挪位前逐字一致，断言零改动（§SPEC-013 覆盖面
不减；进程池工作进程在 spawn 启动方式下的解析由本目标承载）。

覆盖面：executor ``_build_chunks`` 与 caliper ``_chunk_payloads`` 两个
分片构造方经 ``merging.stamp_godot_bin`` 的盖章闭环、进程池工作进程按
payload 装载（§SPEC-010 目标52/53）、同进程交错切换 bin 时工具链面缓存
键随会话槽取值变化（§SPEC-010）。
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from godot_qa_toolkit.gutexec import engine as inject

ELF_MAGIC = b"\x7fELF" + b"\x00" * 8


def _mk_binary(tmp_path: Path, name: str, content: bytes = ELF_MAGIC) -> Path:
    p = tmp_path / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(content)
    p.chmod(0o755)
    return p


@pytest.fixture(autouse=True)
def _fresh_kind_cache():
    inject.reset_binary_kind_cache()
    yield
    inject.reset_binary_kind_cache()


@pytest.fixture(autouse=True)
def _env_guard(monkeypatch):
    # apply_godot_bin_override 直接写 os.environ——经 monkeypatch 登记恢复
    # 点，防真实全局 GQT_GODOT_BIN（~/.bashrc 导出）跨用例泄漏。
    monkeypatch.setenv("GQT_GODOT_BIN", os.getenv("GQT_GODOT_BIN", ""))
    yield


def _spawn_worker_load(payload):
    """spawn 池工作进程入口（模块级 picklable）：执行生产 worker 侧
    实际使用的装载逻辑（`_chunk_worker` 入口 with 块里的同款
    `godot_bin_slot.use_godot_bin`），回传装载后的槽值与解析结果。"""
    from godot_qa_toolkit.gutexec import godot_bin_slot
    from godot_qa_toolkit.gutexec.engine import resolved_godot_path
    with godot_bin_slot.use_godot_bin(payload.get("godot_bin")):
        return {"slot": godot_bin_slot.get_godot_bin(),
                "resolved": resolved_godot_path()}


def test_spawn_worker_propagates_godot_bin_via_payload(tmp_path,
                                                       monkeypatch):
    """SEE-1836-s3 §SPEC-010（目标52/53）：生产通道是 payload 穿线——
    executor 的 `_build_chunks` 与 caliper 的 `_chunk_payloads` 两个构造
    方都经 `merging.stamp_godot_bin` 盖章，工作进程经 `_chunk_worker`
    入口的 `use_godot_bin` 按装载。本测对两个构造方各断言槽快照等于
    指定路径，再在 spawn 启动方式的工作进程里用同款装载逻辑验证解析；
    不带该键的 payload 装载后槽为空（校准侧漏盖即在此变红）。"""
    import multiprocessing
    from concurrent.futures import ProcessPoolExecutor

    from godot_qa_toolkit.gutexec import godot_bin_slot

    elf = _mk_binary(tmp_path / "bin", "godot_spawn")
    godot_bin_slot.set_godot_bin(str(elf))

    # 构造方 1：executor._build_chunks 分片带槽快照（位点收集走 seam 替身，
    # 与 test_see1606_h1_hardener 同款——本测只关心盖章，不关心收集）
    from godot_qa_toolkit.mutation import executor as _executor
    chunk = {"file": str(tmp_path / "x.gd"), "total_sites": 1,
             "retry_ids": [1]}
    monkeypatch.setattr(_executor, "_plan_file_chunks",
                        lambda *a, **k: ([chunk], None, None))
    chunks, _settled, _v2ctx = _executor._build_chunks(
        [str(tmp_path / "x.gd")], str(tmp_path), 50, 60, None, 1)
    assert chunks, "夹具必须产出至少一个分片"
    assert all(c["godot_bin"] == str(elf) for c in chunks), \
        "executor 构造方必须给每个分片盖章槽快照"

    # 构造方 2：caliper._chunk_payloads 校准分片带槽快照
    from godot_qa_toolkit.mutation.caliper_parallel import _chunk_payloads
    payloads = _chunk_payloads(
        path="x.gd", project_root=str(tmp_path), slices=[[1], [2]],
        baseline={}, budget=10, timeout_s=60, tests_glob=None,
        binary_kind=None, timeout_factor=2.0, total_sites=2,
        identity=None, worker_channel=None, select_mode="lines",
        selection_meta={}, break_on_baseline_failure=False,
        baseline_break_trigger="red", kill_bail=None, run_id="r",
        hang_run_id="h", n_retry=2, changed_events=None)
    assert payloads, "夹具必须产出至少一个校准分片"
    assert all(p["godot_bin"] == str(elf) for p in payloads), \
        "caliper 构造方必须给每个分片盖章槽快照"

    # spawn 工作进程：同款装载逻辑（use_godot_bin）解析到指定二进制
    ctx = multiprocessing.get_context("spawn")
    with ProcessPoolExecutor(max_workers=1, mp_context=ctx) as pool:
        seen = pool.submit(_spawn_worker_load, dict(payloads[0])).result()
        blank = pool.submit(
            _spawn_worker_load, {"retry_ids": [1]}).result()
    godot_bin_slot.reset_godot_bin()
    assert seen["slot"] == str(elf)
    assert seen["resolved"] == str(elf)
    # 不带 godot_bin 键的 payload 装载后槽为空（漏盖即不可解析）
    assert blank["slot"] is None


def test_toolchain_face_interleaved_bin_changes_hash(tmp_path):
    """SEE-1836-s3 §SPEC-010：同进程交错用不同 --godot-bin 调用时，工具链
    面缓存键随会话槽取值切换——两次键不同，第二次不得复用第一次的缓存
    （cli.main 文档串「交错调用各自行为与在新进程里一致」的契约钉）。"""
    from godot_qa_toolkit import toolchain_face as tf
    from godot_qa_toolkit.gutexec import godot_bin_slot

    proj = tmp_path / "proj"
    proj.mkdir(parents=True)
    from tests.unit.attribution_fixtures import install_recipe
    from tests.unit.gherkin_fixtures import ensure_addon_metadata
    install_recipe(proj)
    ensure_addon_metadata(proj)
    (proj / "tests" / "unit").mkdir(parents=True, exist_ok=True)
    (proj / "tests" / "unit" / "test_a.gd").write_text(
        "extends GutTest\n", encoding="utf-8")
    (proj / "prod.gd").write_text("extends Node\n", encoding="utf-8")
    # 可运行的包装二进制：build_recipe 需真实拉起引擎取 --version。
    # 底层二进制走单源解析回退（conftest 下是 stub 快车道，本机有真
    # godot 时是真引擎）——包装层自行伪造 --version 输出制造两个不同
    # 工具链面，与底层是什么引擎无关。
    from godot_qa_toolkit.gutexec.engine import resolved_godot_path
    godot_bin_slot.reset_godot_bin()
    real = resolved_godot_path()
    assert real, "无可用 godot 二进制（env/PATH 均缺）"
    bin_a = tmp_path / "godot_a"
    bin_a.write_text(f"""#!/bin/sh
if [ "$1" = "--version" ]; then echo "4.6.2-stable.official.wrap_a"; exit 0; fi
exec {real} "$@"
""")
    bin_a.chmod(0o755)
    bin_b = tmp_path / "godot_b"
    bin_b.write_text(f"""#!/bin/sh
if [ "$1" = "--version" ]; then echo "4.6.2-stable.official.wrap_b"; exit 0; fi
exec {real} "$@"
""")
    bin_b.chmod(0o755)

    godot_bin_slot.set_godot_bin(str(bin_a))
    h1 = tf.current_report_recipe_hash(str(proj))
    godot_bin_slot.set_godot_bin(str(bin_b))
    h2 = tf.current_report_recipe_hash(str(proj))
    godot_bin_slot.reset_godot_bin()
    assert h1 is not None and h2 is not None
    # 两个包装二进制各自 --version 输出不同（wrap_a / wrap_b）→ 工具链
    # 版本字典不同 → 工具链面哈希必须不同（交错调用不复用旧键）。
    assert h1 != h2, "换 bin 指向必须换工具链面哈希（交错调用不复用）"
