"""Shared pytest fixtures and the BDD migration hooks."""

from __future__ import annotations

import sys
from pathlib import Path

import os

import pytest

from godot_qa_toolkit.attrmap import map_source as ams

from tests.bdd.plugin import *

# 测试辅助模块（attribution_fixtures 等）与被测用例同目录
sys.path.insert(0, str(Path(__file__).parent / "unit"))


def pytest_configure(config: pytest.Config) -> None:
    """SEE-1658 §SPEC-004：注册 real_godot marker；默认只跑快车道
    （用户显式传 -m 时尊重用户选择）。--strict-markers 已在
    pyproject addopts 开启（F2）：未注册 marker 收集期直接报错，
    行为由 lint S1b 探针真实覆盖。

    注意：本定义遮蔽了 `from tests.bdd.plugin import *` 带入的
    pytest_configure（内含 bdd 报告面 initialize）——必须在同处
    显式补调，否则 _gqt_bdd_* 报告钩子在首个 bdd 场景即崩。"""
    from tests.bdd.plugin import initialize as _bdd_initialize
    _bdd_initialize(config)
    config.addinivalue_line(
        "markers",
        "real_godot: 用例拉起真实 Godot 引擎（真机组；默认快车道自动"
        "反选，未标记用例强制走 stub）")
    config.addinivalue_line(
        "markers",
        "eta_diagnostic: 旧静态 ETA hold-out 判据的诊断面（SEE-1754 "
        "§SPEC-021 起硬门由在线动态 §SPEC-021 承接；诊断可复现、随套件"
        "执行并出报告，不作为通过门）")
    if not config.option.markexpr:
        config.option.markexpr = "not real_godot"


@pytest.fixture(autouse=True)
def _stub_godot_binary_for_unmarked(request, monkeypatch, tmp_path_factory):
    """SEE-1658 §SPEC-004：未标记 real_godot 的用例一律钉 stub——
    机器上有没有真 Godot，快车道结果都相同（旧「真空才注入」的
    嗅探语义退役；真机组用例带 marker，不受本 fixture 影响）。
    机器无关性判据：快车道进程账中非 stub 引擎拉起 = 0。"""
    if request.node.get_closest_marker("real_godot"):
        return
    stub = tmp_path_factory.mktemp("stub-bin") / "godot"
    # --version 输出合法版本串：identity 解析成功，避免 planner/executor
    # disclosure parity 在 stub 下不对称
    stub.write_text('#!/bin/sh\nif [ "$1" = "--version" ]; then '
                    'echo "4.6.2-stable.official.stub"; exit 0; fi\n'
                    'exit 0\n', encoding="utf-8")
    stub.chmod(0o755)
    monkeypatch.setenv("GQT_GODOT_BIN", str(stub))


@pytest.fixture
def bdd_state() -> dict:
    """Fresh mutable scenario context, discarded after each scenario."""

    return {}


@pytest.fixture(autouse=True)
def _attribution_map_default_off(monkeypatch):
    """SEE-1581：测试面默认关闭归属映射的自动生成/刷新（映射不可用即 fail-loud）。

    需要映射语义的用例显式写映射（attribution_fixtures.write_map），新鲜
    映射仍会被正常消费；auto 生成属于 CLI 生产默认，不在单元测试触发。
    """
    from godot_qa_toolkit.attrmap import map_source as truth_select
    monkeypatch.setenv(ams.ENV_MODE, "off")
    monkeypatch.delenv("GQT_ATTRIBUTION_MAP", raising=False)
    # SEE-1594 §SPEC-019：单元测试不得触发真实 `godot --import`（假
    # project.godot fixture 会让自动导入外呼真实引擎）；零配置自动导入只
    # 在真实 KOL 矩阵/生产路径生效。
    monkeypatch.setenv("GQT_AUTO_IMPORT", "0")
    ams.reset_ledger()
    yield
    ams.reset_ledger()


@pytest.fixture(autouse=True)
def _mutation_baseline_default_cold(monkeypatch):
    """SEE-1631 §SPEC-020：单元测试面默认 legacy 冷启动判定基线。

    生产默认（map 源）由 CLI 消费方生效；单元套件的大量 mutation 机制
    反例（并行分片/预算重试/prefilter 复用/进度面等）以冷启动为既定主体
    ——统一在此回退 cold，map 源行为由 test_c2_verdict_source_see1631.py
    专属覆盖（该文件显式改写本默认）。"""
    monkeypatch.setenv("GQT_MUTATION_BASELINE_SOURCE", "cold")
    yield


# SEE-1756 R2-L17：仓库根 .qa-cache 防线——任何用例把 hang-registry /
# host-wait 样本写进真仓库根时，用例结束即清场（产物属于临时根）。
import os as _os


@pytest.fixture(autouse=True)
def _guard_repo_root_qa_cache():
    yield
    root = _os.getcwd()
    cache = _os.path.join(root, ".qa-cache")
    if not _os.path.isdir(cache):
        return
    import shutil as _shutil
    for name in ("hang-registry.lock", "host-wait-samples.json",
                 "host-wait-samples.json.lock", "hang-registry.json"):
        _p = _os.path.join(cache, name)
        try:
            _os.unlink(_p)
        except OSError:
            pass
    _sub = _os.path.join(cache, "see1726")
    if _os.path.isdir(_sub) and not any(_os.scandir(_sub)):
        try:
            _shutil.rmtree(_sub)
        except OSError:
            pass


@pytest.fixture(name="pin_perf_cores")
def _pin_perf_cores_fixture(monkeypatch):
    """§SPEC-024 测试钉核缝：`_perf_budget_isolated` 的快照核数钉 16
    （宿主无关）后，需要验证其他核数口径的用例经此显式钉快照——钉法
    换缝、验证语义不变。"""
    from godot_qa_toolkit.gutexec import perf

    def _pin(cores: int) -> None:
        def _snapshot():
            import time as _time
            return {"sampled_at": _time.time(),
                    "mem_total_mib": 262144, "mem_available_mib": 240000,
                    "mem_available_source": "memavailable",
                    "cgroup_mem_max_mib": None, "cgroup_headroom_mib": None,
                    "load1": 0.0, "load5": 0.0, "cores": int(cores)}

        monkeypatch.setattr(perf, "sample_snapshot", _snapshot)
        perf.reset_snapshot_cache()

    return _pin


@pytest.fixture(autouse=True)
def _perf_budget_isolated(request, monkeypatch, tmp_path_factory):
    """SEE-1796 Code 2A（设计 §8.3 基线注入，现行命名）：每个测试把
    `GQT_PERF_BUDGET_DIR` 隔离到临时目录（子进程继承），并把公开
    `perf.sample_snapshot` patch 成充足内存快照。§SPEC-024（终批后 CI
    回归窄修）：快照核数**钉常量 16**，不随宿主核数变化——动态上限
    （25% CPU 余量口径：16 核 → D=6；`slot_capacity` 缺省 8）在
    小规格宿主与本机一致，快车道并行期望不随 runner 缩水。需要验证
    小上限/低核公式的用例改用 `pin_perf_cores` 夹具显式钉核（换缝不
    换语义）。`real_godot` 标记的用例
    保留真快照但仍隔离预算目录。1 秒缓存 `snapshot_cached` 在 patch
    前后清空（公开 `perf.reset_snapshot_cache`），避免读到替换前
    ≤1 秒的旧缓存。"""
    from godot_qa_toolkit.gutexec import perf
    monkeypatch.setenv("GQT_PERF_BUDGET_DIR",
                       str(tmp_path_factory.mktemp("gqt-budget") / "root"))
    perf.reset_snapshot_cache()
    # SEE-1811 §SPEC-023 R2（M2 测试隔离）：命令级披露登记与命令作用域
    # 每用例复位——登记/投影断言不依赖用例执行顺序。
    perf.clear_command_perf_block()
    perf.close_command_scope()
    if request.node.get_closest_marker("real_godot"):
        yield
        perf.reset_snapshot_cache()
        perf.clear_command_perf_block()
        perf.close_command_scope()
        return

    def _abundant_snapshot():
        import time as _time
        return {"sampled_at": _time.time(),
                "mem_total_mib": 262144, "mem_available_mib": 240000,
                "mem_available_source": "memavailable",
                "cgroup_mem_max_mib": None, "cgroup_headroom_mib": None,
                "load1": 0.0, "load5": 0.0,
                "cores": 16}

    monkeypatch.setattr(perf, "sample_snapshot", _abundant_snapshot)
    yield
    perf.reset_snapshot_cache()
    perf.clear_command_perf_block()
    perf.close_command_scope()
