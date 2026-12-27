"""SEE-1754 §SPEC-008：`worker_channel._legs_one` 腿超时分支的未定义名回归。

ctx 缺 `cold_face` 时，超时登记必须落到已导入的 `_face_key` 别名上
（目录选法、`glob:` 形 face 键），不得抛 NameError；行号回到位点本身。
修前该分支在缺 `cold_face` 的调用（如行级直驱的构造路径）抛 NameError，
登记静默丢失——本轮补行为钉。
"""


from __future__ import annotations


from types import SimpleNamespace

import pytest

from godot_qa_toolkit.mutation import hang_registry, worker_channel


@pytest.fixture(autouse=True)
def _isolated_registry(tmp_path):
    hang_registry.configure(tmp_path, run_id="see1754-test")
    yield
    hang_registry.reset_local()


class _FakeSession:
    def __init__(self, leg):
        self._leg = leg
        self.dead = False

    def run_leg(self, seq, target_res, mutant_sha, closure, tests_glob,
                **kwargs):
        return self._leg


def _timeout_leg():
    return SimpleNamespace(
        timeout=True, fatal=False, state_drift=False, gut_ran=True,
        fatal_reason=None, bail_info={"scripts_run": 3, "scripts_total": 177})


def _ctx(leg, **overrides):
    c = worker_channel._legs_ctx(
        slot="slot-0", kind="worker", tests_glob="res://tests/unit/",
        leg_timeout_s=60, timings_out={},
        inject_fn=lambda m: ("sha", None),
        cold_runner=lambda m, seq: (_ for _ in ()).throw(
            AssertionError("cold_runner must not run for seq>0")),
        record_fn=lambda m, verdict, elapsed=None: None,
        classify_fn=lambda m, leg: "timeout", **overrides)
    # 实跑调用方在 _legs_ctx 之外补的运行态键（runner._worker_window）。
    c.update({"baseline_failures": [], "red_pairs": [], "allow_tests": [],
              "kill_bail": False, "tests_scripts": None})
    c["session"] = _FakeSession(leg)
    return c


def test_timeout_without_cold_face_registers_hot_row():
    """缺 `cold_face` 的超时腿：正常登记（channel/selection/face 齐全），
    不抛 NameError。"""
    leg = _timeout_leg()
    m = SimpleNamespace(stable_id="s1", scope_id="f", line=42)
    c = _ctx(leg)
    gut_ran = worker_channel._legs_one(c, 1, m, "res://target.gd", [], True)
    assert gut_ran is True
    rows = hang_registry.rows_this_run()
    assert len(rows) == 1, f"expected exactly one hot row, got {rows}"
    row = rows[0]
    assert row["channel"] == "worker_hot"
    assert row["selection"] == "dir"
    assert row["face"] == "glob:res://tests/unit/"
    assert row["site"] == "s1"
    assert row["progress"] == "3/177"


def test_timeout_with_cold_face_keeps_cold_domain():
    """带 `cold_face` 的既有语义不回退：登记沿用冷重跑同域的 face/选法。"""
    leg = _timeout_leg()
    m = SimpleNamespace(stable_id="s1", scope_id="f", line=7)
    c = _ctx(leg, cold_face=("scripts:a b c", "scripts"))
    worker_channel._legs_one(c, 1, m, "res://target.gd", [], True)
    rows = hang_registry.rows_this_run()
    assert len(rows) == 1
    assert rows[0]["face"] == "scripts:a b c"
    assert rows[0]["selection"] == "scripts"
