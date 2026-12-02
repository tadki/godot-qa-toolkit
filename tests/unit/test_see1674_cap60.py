"""SEE-1674 M2 §SPEC-021 — 常驻目录面 60 秒写死上限 → 与会话超时同源。

判据（秒级快车道）：
- run_leg 的 req 携带目录面上限（dir_wait_ms），取值由会话超时（
  leg_timeout_s，即 --timeout 与自适应派生）同源派生，宿主上限严格小于
  Python 等腿截止（留余量），不新增旗标；
- 超线分类 = 具名 timeout（含配置上限值，与冷通道腿超时同档）；
- 没有超时证据的 gut_ran=false 仍是笼统 run_error；
- 脚本清单面（tests_scripts）req 行为不变（host_wait_ms/bail_chunk 原样）。
真机用例（real_godot，小上限秒级）在文件尾：上限内跑完 / 超线具名 timeout。
"""

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from godot_qa_toolkit.mutation import inject as inject_mod
from godot_qa_toolkit.mutation import worker_channel
from godot_qa_toolkit.mutation.killbail import (
    resolve_bail_chunk,
    resolve_host_wait_ms,
)
from godot_qa_toolkit.mutation.ops import Mutant
from godot_qa_toolkit.mutation.reporting import classify_worker_leg
from godot_qa_toolkit.mutation.worker_session import (
    WORKER_HOST_GD,
    WorkerLegResult,
    WorkerSession,
)

SRC = str(Path(__file__).parent.parent.parent / "src")


def _mutant():
    return Mutant(file="x.gd", line=2, column=11, operator="+",
                  original="+", mutated="-", kind="AOR", scope_id="f",
                  n=1, stable_id="x.gd#f#1")


# --------------------------------------------------------------- req 契约


def _build_session_fixture(tmp_path: Path, recorder: Path):
    """真 WorkerSession + 假宿主进程：抄送 req.json 后按协议回 resp。"""
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "project.godot").write_text("config_version=5\n")
    slot_root = tmp_path / "slot"
    slot_root.mkdir()
    helper = tmp_path / "cap60_host.py"
    helper.write_text(
        "import json, os, sys, time\n"
        "from pathlib import Path\n"
        "recorder = Path(os.environ['CAP60_RECORDER'])\n"
        "work = Path(sys.argv[1]) / '.gqt-worker'\n"
        "(work / 'boot').write_text('1')\n"
        "stop = work / 'stop'\n"
        "while not stop.exists():\n"
        "    req = work / 'req.json'\n"
        "    if req.exists():\n"
        "        try:\n"
        "            d = json.loads(req.read_text(encoding='utf-8'))\n"
        "        except Exception:\n"
        "            d = None\n"
        "        if isinstance(d, dict):\n"
        "            recorder.write_text(json.dumps(d), encoding='utf-8')\n"
        "            resp = {'leg': int(d.get('leg', 0)), 'hash_ok': True,\n"
        "                     'reload': {}, 'source_sha': {},\n"
        "                     'autoload_in_closure': [], 'gut_ran': True,\n"
        "                     'pass': 1, 'fail': 0, 'tests_ran': 1,\n"
        "                     'timings': {}, 'user_files': [],\n"
        "                     'connections': []}\n"
        "            tmp = work / 'resp.tmp'\n"
        "            tmp.write_text(json.dumps(resp), encoding='utf-8')\n"
        "            os.replace(tmp, work / 'resp.json')\n"
        "        req.unlink(missing_ok=True)\n"
        "    time.sleep(0.005)\n",
        encoding="utf-8")
    real_popen = subprocess.Popen

    def fake_popen(argv, **k):
        return real_popen([sys.executable, str(helper), k["cwd"]],
                          stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL,
                          env={**os.environ,
                               "CAP60_RECORDER": str(recorder)})

    return slot_root, proj, fake_popen


def _expected_cap_ms(leg_timeout_s: int) -> int:
    grace = max(5, int(leg_timeout_s) // 10)
    return max(1, int(leg_timeout_s) - grace) * 1000


class TestDirFaceCapFromSessionTimeout:
    @pytest.mark.parametrize("leg_timeout_s", [60, 300, 600, 900])
    def test_req_carries_cap_strictly_below_python_deadline(
            self, tmp_path, monkeypatch, leg_timeout_s):
        """req.dir_wait_ms 与会话超时同源派生，且严格小于 Python 等腿截止
        （leg_timeout_s 秒）——超线由宿主先具名，不被 response timeout
        的会话致命抢走。"""
        monkeypatch.setenv("GQT_GLOBAL_GODOT_SLOTS", "4")
        recorder = tmp_path / "req-recorded.json"
        slot_root, proj, fake_popen = _build_session_fixture(
            tmp_path, recorder)
        monkeypatch.setattr(worker_channel.subprocess, "Popen", fake_popen)
        monkeypatch.setattr(inject_mod, "mutant_env",
                            lambda cfg_fs, user_dir: ({}, cfg_fs))
        sess = WorkerSession(str(slot_root), str(proj), "linux",
                             leg_timeout_s=leg_timeout_s)
        try:
            leg = sess.run_leg(0, "res://project.godot",
                               "sha-of-project-godot", [], "res://tests/")
            assert leg.gut_ran is True
        finally:
            sess.close()
        req = json.loads(recorder.read_text(encoding="utf-8"))
        assert "dir_wait_ms" in req, "req 必须携带目录面上限"
        assert req["dir_wait_ms"] == _expected_cap_ms(leg_timeout_s)
        assert req["dir_wait_ms"] < leg_timeout_s * 1000, \
            "宿主上限必须严格小于 Python 等腿截止"

    def test_cap_grace_floor_five_seconds(self):
        """小超时会话（如 8s 真机用例）：上限 = 超时 - max(5, 10%) 秒。
        断言**产品代码**（WorkerSession._dir_face_cap_ms）的派生结果，
        期望值为字面量——余量下限 5 秒被改成 1 时本用例必须变红
        （§SPEC-025：此前断言测试内照抄公式的 _expected_cap_ms，对产品
        变异恒真）。"""
        assert WorkerSession("", "", "linux",
                             leg_timeout_s=8)._dir_face_cap_ms() == 3000, \
            "8s 会话的余量下限必须为 5 秒（3000ms = 8000 - 5000）"
        assert WorkerSession("", "", "linux",
                             leg_timeout_s=60)._dir_face_cap_ms() == 54000
        assert WorkerSession("", "", "linux",
                             leg_timeout_s=600)._dir_face_cap_ms() == 540000


# --------------------------------------------------------------- 分类契约


class TestCappedLegClassification:
    def test_capped_leg_is_named_timeout_with_cap_value(self):
        leg = WorkerLegResult(leg=0, hash_ok=True, gut_ran=False,
                              dir_capped=True, dir_wait_ms=54000)
        verdict = classify_worker_leg(_mutant(), leg, set(), False, None,
                                      "proj", "src")
        assert verdict["verdict"] == "timeout"
        assert "54000" in verdict["reason"], "原因必须含配置上限值"

    def test_no_timeout_evidence_stays_generic_run_error(self):
        """没有超时证据的 gut_ran=false 仍是笼统 run_error（既有默认路径）。"""
        leg = WorkerLegResult(leg=0, hash_ok=True, gut_ran=False)
        verdict = classify_worker_leg(_mutant(), leg, set(), False, None,
                                      "proj", "src")
        assert verdict["verdict"] == "run_error"
        assert "no GUT run stream" in verdict["reason"]

    def test_capped_evidence_ignored_when_gut_ran_true(self):
        """end 与 cap 同帧竞速时 end 优先（gut_ran=True 正常分类，cap 证据
        不参与判定——与宿主 on_end 先置位语义一致）。"""
        leg = WorkerLegResult(leg=0, hash_ok=True, gut_ran=True,
                              fail_count=0, tests_ran=1,
                              dir_capped=True, dir_wait_ms=54000)
        verdict = classify_worker_leg(_mutant(), leg, set(), False, None,
                                      "proj", "src")
        assert verdict["verdict"] == "survived"


# --------------------------------------------------------------- 脚本清单面


class TestScriptFaceUnchanged:
    def test_script_face_req_keeps_host_wait_and_bail_chunk(
            self, tmp_path, monkeypatch):
        """tests_scripts 腿：req 的 host_wait_ms / bail_chunk 语义不变
        （单点解析值原样下发），目录面上限为附加键（宿主脚本面分支忽略）。"""
        monkeypatch.setenv("GQT_GLOBAL_GODOT_SLOTS", "4")
        monkeypatch.setenv("GQT_MUTATION_HOST_WAIT_MS", "12345")
        recorder = tmp_path / "req-recorded.json"
        slot_root, proj, fake_popen = _build_session_fixture(
            tmp_path, recorder)
        monkeypatch.setattr(worker_channel.subprocess, "Popen", fake_popen)
        monkeypatch.setattr(inject_mod, "mutant_env",
                            lambda cfg_fs, user_dir: ({}, cfg_fs))
        sess = WorkerSession(str(slot_root), str(proj), "linux",
                             leg_timeout_s=600)
        try:
            leg = sess.run_leg(0, "res://project.godot", "sha", [],
                               None,
                               tests_scripts=["res://tests/a.gd"])
            assert leg.gut_ran is True
        finally:
            sess.close()
        req = json.loads(recorder.read_text(encoding="utf-8"))
        assert req["host_wait_ms"] == resolve_host_wait_ms() == 12345
        assert req["bail_chunk"] == resolve_bail_chunk()
        assert req["tests_scripts"] == ["res://tests/a.gd"]


# ------------------------------------------------- 宿主 GDScript 契约钉


class TestHostGdContract:
    def test_host_reads_req_cap_and_reports_capped(self):
        """宿主目录面分支：上限吃 req.dir_wait_ms（旧协议缺省回退 60s），
        超线时回传具名证据（dir_capped + 实际上限值）。既有钉子保留：
        gut_ran 仍绑定 done["end"]，事件等待与同帧边界语义不变。"""
        whost = " ".join(WORKER_HOST_GD.split())
        assert 'int(req.get("dir_wait_ms", 60000))' in whost
        assert 'resp["dir_capped"] = true' in whost
        assert 'resp["dir_wait_ms"] = dir_wait_ms' in whost
        assert 'resp["gut_ran"] = done["end"]' in whost
        assert "await _leg_settled" in whost
        assert "while not done" not in whost

    def test_dir_face_timer_uses_configured_cap_expression(self):
        """§SPEC-021 F3（复核 M6）：目录面计时器必须以 req 下发的上限值
        建计时器——写死 60.0 的旧形态不得回归（快车道钉，真机两例之外
        的第一道防线；照 test_see1615_hang_guard 的宿主钉写法）。"""
        whost = " ".join(WORKER_HOST_GD.split())
        assert "create_timer(float(dir_wait_ms) / 1000.0)" in whost, \
            "目录面计时器必须吃 req 下发的 dir_wait_ms（不得写死 60.0）"
        assert "create_timer(60.0)" not in whost


class TestHostGdCapEvidenceChain:
    def test_host_cap_evidence_set_and_reported(self):
        """硬化钉：宿主 cap 到点必须置证据位（on_cap 内 capped["hit"]），
        且 dir_capped 回传必须以证据位为条件——证据位与回传链任一缺失
        （cap 到点无证据 / 无条件回传）都判 FAIL。宿主 GDScript 快车道
        不可运行，源钉是真机两例之外的第一道防线（同 TestHostGdContract
        既有写法），运行时行为由 real_godot 用例兜底。"""
        whost = " ".join(WORKER_HOST_GD.split())
        assert 'capped["hit"] = true' in whost, \
            "cap 到点必须置证据位（on_cap 内 capped hit）"
        assert 'if capped["hit"]:' in whost, \
            "dir_capped 回传必须以证据位为条件"


# -------------------------------------------------- capped resp 端到端映射


def _build_capped_host_fixture(tmp_path: Path, recorder: Path):
    """真 WorkerSession + 假宿主：req 照抄后回「cap 超线」resp
    （gut_ran=False + dir_capped=True + dir_wait_ms=54000）。"""
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "project.godot").write_text("config_version=5\n")
    slot_root = tmp_path / "slot"
    slot_root.mkdir()
    helper = tmp_path / "cap60_capped_host.py"
    helper.write_text(
        "import json, os, sys, time\n"
        "from pathlib import Path\n"
        "recorder = Path(os.environ['CAP60_RECORDER'])\n"
        "work = Path(sys.argv[1]) / '.gqt-worker'\n"
        "(work / 'boot').write_text('1')\n"
        "stop = work / 'stop'\n"
        "while not stop.exists():\n"
        "    req = work / 'req.json'\n"
        "    if req.exists():\n"
        "        try:\n"
        "            d = json.loads(req.read_text(encoding='utf-8'))\n"
        "        except Exception:\n"
        "            d = None\n"
        "        if isinstance(d, dict):\n"
        "            recorder.write_text(json.dumps(d), encoding='utf-8')\n"
        "            resp = {'leg': int(d.get('leg', 0)), 'hash_ok': True,\n"
        "                     'reload': {}, 'source_sha': {},\n"
        "                     'autoload_in_closure': [], 'gut_ran': False,\n"
        "                     'dir_capped': True, 'dir_wait_ms': 54000,\n"
        "                     'pass': 0, 'fail': 0, 'tests_ran': 0,\n"
        "                     'timings': {}, 'user_files': [],\n"
        "                     'connections': []}\n"
        "            tmp = work / 'resp.tmp'\n"
        "            tmp.write_text(json.dumps(resp), encoding='utf-8')\n"
        "            os.replace(tmp, work / 'resp.json')\n"
        "        req.unlink(missing_ok=True)\n"
        "    time.sleep(0.005)\n",
        encoding="utf-8")
    real_popen = subprocess.Popen

    def fake_popen(argv, **k):
        return real_popen([sys.executable, str(helper), k["cwd"]],
                          stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL,
                          env={**os.environ,
                               "CAP60_RECORDER": str(recorder)})

    return slot_root, proj, fake_popen


class TestCappedRespEndToEnd:
    def test_capped_resp_maps_through_run_leg_to_named_timeout(
            self, tmp_path, monkeypatch):
        """端到端硬化钉：宿主回传的 cap 证据必须经 run_leg 的 resp 映射
        （dir_capped / dir_wait_ms 字段）落到 WorkerLegResult，并驱动分类
        出具名 timeout（原因含上限值）——映射任一字段丢失都判 FAIL。"""
        monkeypatch.setenv("GQT_GLOBAL_GODOT_SLOTS", "4")
        recorder = tmp_path / "req-recorded.json"
        slot_root, proj, fake_popen = _build_capped_host_fixture(
            tmp_path, recorder)
        monkeypatch.setattr(worker_channel.subprocess, "Popen", fake_popen)
        monkeypatch.setattr(inject_mod, "mutant_env",
                            lambda cfg_fs, user_dir: ({}, cfg_fs))
        sess = WorkerSession(str(slot_root), str(proj), "linux",
                             leg_timeout_s=300)
        try:
            leg = sess.run_leg(0, "res://project.godot", "sha", [],
                               "res://tests/")
        finally:
            sess.close()
        assert leg.gut_ran is False
        assert leg.fatal is False, "cap 超线是具名 timeout，不是会话致命"
        assert leg.dir_capped is True, \
            "resp.dir_capped 必须映射进 WorkerLegResult"
        assert leg.dir_wait_ms == 54000, \
            "resp.dir_wait_ms 必须映射进 WorkerLegResult"
        verdict = classify_worker_leg(_mutant(), leg, set(), False, None,
                                      "proj", "src")
        assert verdict["verdict"] == "timeout"
        assert "54000" in verdict["reason"], "原因必须含映射来的配置上限值"


# ===================================================== 真机用例（小上限秒级）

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
