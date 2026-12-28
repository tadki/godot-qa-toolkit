"""真机车道：由 tests/unit/test_see1674_cap60.py 搬入的真机用例。"""

from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path

import pytest

from godot_qa_toolkit.gutexec.resident import WorkerSession
from godot_qa_toolkit.mutation.ops import Mutant
from godot_qa_toolkit.mutation.reporting import classify_worker_leg


def _mutant():
    return Mutant(file="x.gd", line=2, column=11, operator="+",
                  original="+", mutated="-", kind="AOR", scope_id="f",
                  n=1, stable_id="x.gd#f#1")


SLEEPER_GD = """extends GutTest

func test_sleep() -> void:
\tawait wait_seconds({seconds:.1f})
\tpass_test("slept {seconds:.1f}s")
"""
def _real_fixture_project(root: Path, gut_src: Path, seconds: float) -> Path:
    """带真实 GUT addon 的最小目录面夹具：project.godot + sleeper 测试。"""
    (root / "addons").mkdir(parents=True, exist_ok=True)
    (root / "project.godot").write_text(
        'config_version=5\n\n[application]\nconfig/name="cap60-fixture"\n')
    (root / "tests" / "cap_probe").mkdir(parents=True)
    (root / "tests" / "cap_probe" / "test_cap_probe_sleep.gd").write_text(
        SLEEPER_GD.format(seconds=seconds), encoding="utf-8")
    dest = root / "addons" / "gut"
    subprocess.run(["cp", "-a", str(gut_src) + "/", str(dest) + "/"],
                   check=True)
    return root
def _real_import(project_root: Path, godot_bin: str, env: dict) -> None:
    """夹具的一次性引擎导入（真机前置，rc 非 0 即具名失败）。

    引擎拉起走 tests/support 单点（A5/S5，SEE-1684）；rc 语义不变。"""
    from tests.support.real_godot import engine_import_project

    r = engine_import_project(project_root, godot_bin=godot_bin, env=env,
                              timeout=120, cwd=project_root)
    if r.returncode != 0:
        raise RuntimeError(
            f"fixture import failed rc={r.returncode}: "
            f"{(r.stderr or r.stdout)[-400:]}")
def _run_real_dir_face_leg(tmp_path, seconds: float,
                           leg_timeout_s: int) -> tuple:
    from tests.support.real_godot import (
        engine_subprocess_env, require_gut_addon_src, require_real_godot,
    )

    godot_bin = require_real_godot()
    gut_src = require_gut_addon_src()
    env = engine_subprocess_env()
    fixture = _real_fixture_project(tmp_path / "proj", gut_src, seconds)
    _real_import(fixture, godot_bin, env)
    slot_root = tmp_path / "slot"
    subprocess.run(["cp", "-a", str(fixture) + "/", str(slot_root) + "/"],
                   check=True)
    sha = hashlib.sha256((slot_root / "project.godot").read_bytes())
    sess = WorkerSession(str(slot_root), str(fixture), "linux",
                         godot_bin=godot_bin, leg_timeout_s=leg_timeout_s,
                         env_extra=dict(env))
    try:
        leg = sess.run_leg(0, "res://project.godot", sha.hexdigest(), [],
                           "res://tests/cap_probe")
    finally:
        sess.close()
    return leg, godot_bin, env


@pytest.mark.real_godot
class TestDirFaceCapRealEngine:
    def test_leg_within_cap_completes_like_cold(self, tmp_path):
        """上限内跑完：3s sleeper 在 60s 会话（54s 目录面上限）内正常完成，
        pass/fail/tests_ran 具备真实 GUT 运行证据。"""
        leg, _bin, _env = _run_real_dir_face_leg(tmp_path, 3.0, 60)
        assert leg.gut_ran is True, f"fatal={leg.fatal_reason}"
        assert leg.ok is True
        assert leg.tests_ran == 1
        assert leg.pass_count == 1 and leg.fail_count == 0

    def test_leg_over_cap_is_named_timeout(self, tmp_path):
        """超线具名 timeout：8s 会话（3s 目录面上限）跑 6s sleeper →
        宿主 3s 到点回证据，分类 = timeout（非 run_error、非会话致命）。"""
        leg, _bin, _env = _run_real_dir_face_leg(tmp_path, 6.0, 8)
        assert leg.gut_ran is False
        assert leg.dir_capped is True, f"fatal={leg.fatal_reason}"
        assert leg.dir_wait_ms == 3000
        assert leg.fatal is False, "超线腿是具名 timeout，不是会话致命"
        verdict = classify_worker_leg(_mutant(), leg, set(), False, None,
                                      "proj", "src")
        assert verdict["verdict"] == "timeout"
        assert "3000" in verdict["reason"]
