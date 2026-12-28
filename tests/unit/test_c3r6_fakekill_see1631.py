"""SEE-1631 C3-R6：新增失败测试后 full 面 map 源 mutation 不得假 kill。

两种情况（Leader 夹具复现）：
- A：新测试**不触达**产品代码（无归属事实）→ 执行账补 red 进表；
- B：新测试**触达**产品代码 → 补进表的 `script` 必须是完整 `res://`
  路径（物理跳过按完整路径命中）。

断言落在 mutation 判定数字与 skip-red 的 marked/requested 上：
新增失败测试续新之后，同一条 full 面 mutation 数字与基线一致，
`skip-red marked=N/N`（请求跳过几个红测就物理跳过几个）。"""


from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from tests.support.real_godot import (  # SEE-1658 期A 单源
    require_real_godot,
)
from tests.support.r6_child_env import (  # moved
    _MODULE_ENV_KEYS,
    _child_env,
)
from tests.support.r6_replay_flow import build_case_project, \
    load_recording_checked


def _r6_replay_recording(case: str) -> dict:
    """SEE-1695 §SPEC-008：录制件加载与防篡改自检（flow 单源）。"""
    return load_recording_checked(case)


def _run_case_replay(case: str, manifest: dict, tmp_path) -> dict:
    """快车道回放入口：场景步走 r6_replay_flow 单一出处，判据数据与
    原真机断言面一一对应（见交付断言映射表）。"""
    from tests.support import r6_replay_flow as _flow

    return _flow.run_case_replay(case, manifest, tmp_path / "proj",
                                 tmp_path / "home")












def test_r8_child_env_isolated_from_leaked_switches():
    """C3-R8 退回3：泄漏进进程的 GQT_* 开关不得进入本模块子进程 env
    （只保留本模块自己声明的键）。"""
    base = {**os.environ,
            "GQT_MEASUREMENT_FAIL_ON_RED_BASELINE": "1",
            "GQT_ATTRIBUTION_MAP": "/leaked/map.json",
            "GQT_MUTATION_CHECK_BASELINE": "1",
            "PATH": "/usr/bin:/bin"}
    env = _child_env(base, Path("/tmp/x"))
    assert "GQT_MEASUREMENT_FAIL_ON_RED_BASELINE" not in env
    assert "GQT_MUTATION_CHECK_BASELINE" not in env
    assert env["GQT_ATTRIBUTION_MAP"] == ""
    assert env["GQT_MUTATION_BASELINE_SOURCE"] == "map"
    assert env["PATH"] == "/usr/bin:/bin"
    assert "GQT_GODOT_BIN" not in env  # 不在 base 里泄漏继承
    # 已解析的真引擎由调用方显式注入（标准隔离环境 PATH 无 godot）
    env2 = _child_env(base, Path("/tmp/x"), "/real/godot")
    assert env2["GQT_GODOT_BIN"] == "/real/godot"





































# ── SEE-1771 r6 恢复（基点 5de854fa 用例体逐字粘回；
#    改录制回放，真机重录见 tests/unit/recordings/c3r6/PROVENANCE.md）──

def test_r6_case_b_cov_red_test_full_path_no_fake_kill(tmp_path):
    """情况 B：触达产品代码的新失败测试——补表条目 script 为完整
    res:// 路径，full 面判定数字与基线一致，skip-red marked=3/3。

    SEE-1695 §SPEC-002：改录制回放（真机录制件 + 接缝回放，零引擎，
    断言逐字保留；重录比对在 test_c3r6_replay_rerecord_see1695）。"""
    manifest = _r6_replay_recording("case_b")
    data = _run_case_replay("case_b", manifest, tmp_path)
    entry = data["entry"]
    assert entry is not None and entry.get("verdict") == "red"
    assert entry.get("script") == "res://tests/test_new_red_cov.gd", entry
    assert data["counts"] == manifest["base_counts"], \
        (manifest["base_counts"], data["counts"])
    assert data["marked"] == "3/3", data["marked"]


def test_r8_case_d_mixed_script_inc_vs_full_consistent(tmp_path):
    """C3-R8 退回2：新增脚本里通过与失败并存 → 逐测试落表（pass=green、
    fail=red）；带 --mutate-all 的 mutation 在增量 map 与全量重建 map 上
    判定一致（此前增量把通过的也记红，mutation 假存活）。

    SEE-1695 §SPEC-002：改录制回放（断言逐字保留；重录比对见
    test_c3r6_replay_rerecord_see1695）。"""
    manifest = _r6_replay_recording("case_d")
    data = _run_case_replay("case_d", manifest, tmp_path)
    assert data["mixed_pass"] == {"verdict": "green"}
    fail_entry = data["mixed_fail"] or {}
    assert fail_entry.get("verdict") == "red", fail_entry
    assert data["inc_counts"] == data["full_counts"], \
        (data["inc_counts"], data["full_counts"])
    assert data["inc_counts"]["killed"] and data["inc_counts"]["survived"], \
        data["inc_counts"]


def test_r9_case_e_default_line_no_parity_invalidations(tmp_path):
    """C3-R9 退回2：默认行选面（闭包含既有红测）→ 照常出结果，无
    baseline_map_mismatch 整批作废；判定与 --select full 同一棵树一致
    （此前 worker parity 门拿物理跳过后的失败集比全量红集必然失配）。

    SEE-1695 §SPEC-002：改录制回放（断言逐字保留；重录比对见
    test_c3r6_replay_rerecord_see1695）。"""
    manifest = _r6_replay_recording("case_e")
    data = _run_case_replay("case_e", manifest, tmp_path)
    # 行选面对零可执行引用的 mutant 做终态短路（⊆ 全量面）；可杀判定
    # 与全量一致；无整批作废
    assert data["line_counts"]["mutants"] <= data["full_counts"]["mutants"], \
        (data["line_counts"], data["full_counts"])
    assert data["line_counts"]["killed"] == data["full_counts"]["killed"], \
        (data["line_counts"], data["full_counts"])
    assert data["line_counts"]["killed"] > 0, data["line_counts"]
    assert not data["line_err_mismatch"]
    assert not data["full_err_mismatch"]
