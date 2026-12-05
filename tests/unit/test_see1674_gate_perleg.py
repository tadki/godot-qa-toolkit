"""SEE-1674 M2 §SPEC-018 — 并发闸两处修正（每腿持槽 + 冷腿锚真实仓根）。

判据（秒级、无引擎、多进程）：
- jobs = 容量 = 2 时，两个子进程各自跑真 run_worker_legs + 真 WorkerSession
  （仅引擎替身化：假宿主进程说 req/resp 文件协议、spawn_godot 假 GUT），
  看门狗内跑完且每条 mutant 都跑过冷对照腿（真闸锚真实仓根）；
- 空闲常驻会话不占槽（腿间 flock 探测可立即得槽）；
- 腿超时路径放槽前引擎已停（不得让引擎在闸外继续跑）；
- 影子槽根下不得出现 `.qa-cache/gqt-godot-slots/`（冷腿不再锚槽根）。
"""

import fcntl
import json
import os
import subprocess
import sys
import textwrap
import threading
import time
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from godot_qa_toolkit.mutation import godot_gate
from godot_qa_toolkit.mutation import inject as inject_mod
from godot_qa_toolkit.mutation import runner as mrunner
from godot_qa_toolkit.mutation import worker_channel
from godot_qa_toolkit.mutation.godot_gate import ENV_GLOBAL_SLOTS, slots_dir
from godot_qa_toolkit.mutation.ops import Mutant
from godot_qa_toolkit.mutation.worker_session import WorkerSession

SRC = str(Path(__file__).parent.parent.parent / "src")
GD_TARGET = "func add(a, b):\n\treturn a + b\n"


@pytest.fixture(autouse=True)
def _reset_mutation_process_state():
    """闸锚/env/script 全局与本进程二进制判定缓存的跨测试复位。"""
    yield
    inject_mod.reset_binary_kind_cache()
    mrunner._ACTIVE_ENV = None
    mrunner._ACTIVE_SCRIPT = mrunner.GUT_SCRIPT_RES_PATH
    mrunner._ACTIVE_GATE_ROOT = None


def _mutant(i):
    return Mutant(file="calc.gd", line=2, column=11, operator="+",
                  original="+", mutated="-", kind="AOR", scope_id="f",
                  n=i, stable_id=f"calc.gd#f#{i}")


def _build_project(root: Path) -> Path:
    """最小可过 require_import_cache 的 Godot 项目形态（无引擎依赖）。"""
    root.mkdir(parents=True, exist_ok=True)
    (root / "project.godot").write_text("config_version=5\n")
    (root / "addons" / "gut").mkdir(parents=True, exist_ok=True)
    (root / "addons" / "gut" / "gut_cmdln.gd").write_text("# gut stub\n")
    g = root / ".godot"
    g.mkdir(exist_ok=True)
    for name in ("uid_cache.bin", "imported",
                 "global_script_class_cache.cfg"):
        (g / name).write_text("x", encoding="utf-8")
    (root / "calc.gd").write_text(GD_TARGET, encoding="utf-8")
    return root


def _write_host_helper(tmp_path: Path, mode: str) -> str:
    """假宿主进程：boot 标记 + req/resp 文件会合（mode=resp）或只认 stop
    （mode=stop-only，永不回 req——腿超时路径用）。"""
    helper = tmp_path / f"fake_host_{mode}.py"
    helper.write_text(textwrap.dedent(f"""
        import json, os, sys, time
        from pathlib import Path
        work = Path(sys.argv[1]) / ".gqt-worker"
        (work / "boot").write_text("1")
        stop = work / "stop"
        while not stop.exists():
            req = work / "req.json"
            if req.exists():
                try:
                    d = json.loads(req.read_text(encoding="utf-8"))
                except Exception:
                    d = None
                if isinstance(d, dict) and {mode!r} == "resp":
                    resp = {{"leg": int(d.get("leg", 0)), "hash_ok": True,
                             "reload": {{}}, "source_sha": {{}},
                             "autoload_in_closure": [], "gut_ran": True,
                             "pass": 1, "fail": 0, "tests_ran": 1,
                             "timings": {{}}, "user_files": [],
                             "connections": []}}
                    tmp = work / "resp.tmp"
                    tmp.write_text(json.dumps(resp), encoding="utf-8")
                    os.replace(tmp, work / "resp.json")
                req.unlink(missing_ok=True)
            time.sleep(0.005)
    """), encoding="utf-8")
    return str(helper)


def _slot_lock_probe(project_root: str) -> bool:
    """非阻塞探测 slot_0.lock：True = 无人持有（槽已让出）。"""
    lock = slots_dir(project_root) / "slot_0.lock"
    if not lock.exists():
        return True  # 槽目录都不存在 = 必然无人持有
    fd = open(lock, "a+b")
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        fcntl.flock(fd, fcntl.LOCK_UN)
        return True
    except OSError:
        return False
    finally:
        fd.close()


class RecordingGate(godot_gate.GlobalGodotGate):
    """真实闸 + 锚点侧录（判据用：冷腿必须锚到真实仓根）。"""

    observed: list = []

    def __init__(self, project_root, *a, **k):
        super().__init__(project_root, *a, **k)
        RecordingGate.observed.append(project_root)


# --------------------------------------------------------------- L1 多进程

CHILD_SRC = textwrap.dedent("""
    import json, os, sys, time, types
    from pathlib import Path
    sys.path.insert(0, os.environ["GQT_L1_SRC"])
    import subprocess as _sp
    real_popen = _sp.Popen
    from godot_qa_toolkit.mutation import inject as inject_mod
    from godot_qa_toolkit.mutation import runner as mrunner
    from godot_qa_toolkit.mutation import worker_channel as wc
    from godot_qa_toolkit.mutation import runhelp as runhelp_mod
    from godot_qa_toolkit.mutation.godot_gate import GlobalGodotGate
    from godot_qa_toolkit.mutation.ops import Mutant

    cfg = json.loads(os.environ["GQT_L1_CFG"])
    helper = os.environ["GQT_L1_HELPER"]

    class RecordingGate(GlobalGodotGate):
        observed = []
        def __init__(self, root, *a, **k):
            super().__init__(root, *a, **k)
            RecordingGate.observed.append(root)
    wc.GlobalGodotGate = RecordingGate
    mrunner.GlobalGodotGate = RecordingGate

    def fake_popen(argv, **k):
        return real_popen([sys.executable, helper, k["cwd"]],
                          stdout=_sp.DEVNULL, stderr=_sp.DEVNULL)
    wc.subprocess.Popen = fake_popen
    # mutant_env 在 inject/runhelp/runner 三个命名空间都有顶层绑定（win64
    # 判定会拉 wslpath 子进程，与全局 Popen 替身互斥）——逐一替换。
    empty_env = lambda cfg_fs, user_dir: ({}, cfg_fs)
    inject_mod.mutant_env = empty_env
    runhelp_mod.mutant_env = empty_env
    mrunner.mutant_env = empty_env

    def fake_spawn(argv, **k):
        time.sleep(0.3)
        class _R:
            returncode = 1
            stdout = "* test_kill_x\\n    [Failed]: caught\\n"
            stderr = ""
        return _R()
    mrunner.spawn_godot = fake_spawn
    mrunner._adaptive_timeout = 5

    slot = types.SimpleNamespace(root=cfg["slot_root"],
                                 project_root=cfg["proj_root"])
    cold_seqs = []

    def cold_runner(m, seq):
        verdict = mrunner._run_single_mutant(
            m, Path(cfg["target"]), cfg["proj_root"], cfg["src"], "",
            "res://tests/", seq, set(), False, slot=slot, auto_name="a",
            target_rel="calc.gd", target_res="res://calc.gd")
        cold_seqs.append(seq)
        return verdict

    mutants = [Mutant(file="calc.gd", line=2, column=11, operator="+",
                      original="+", mutated="-", kind="AOR", scope_id="f",
                      n=i, stable_id="calc.gd#f#%d" % i) for i in (1, 2)]
    pairs, _fatals = wc.run_worker_legs(
        mutants, slot, "calc.gd", "res://calc.gd", (), "linux",
        "res://tests/",
        inject_fn=lambda m: ("sha-" + m.stable_id, None),
        cold_runner=cold_runner,
        record_fn=lambda m, v, elapsed_s=0.0: None,
        classify_fn=lambda m, leg: {"verdict": "killed", "id": m.stable_id},
        leg_timeout_s=30)
    Path(cfg["result_path"]).write_text(json.dumps({
        "ok": True,
        "cold_seqs": cold_seqs,
        "gate_anchors": RecordingGate.observed,
    }), encoding="utf-8")
""")


class TestMultiProcessJobsEqCapacity:
    def test_two_chunk_processes_complete_with_cold_control_legs(
            self, tmp_path, monkeypatch):
        """jobs = 容量 = 2：两个真 chunk 子进程在 30s 看门狗内跑完，各跑过
        每条 mutant 的冷对照腿；冷腿闸锚 = 真实仓根；影子槽根无闸目录。"""
        monkeypatch.setenv(ENV_GLOBAL_SLOTS, "2")
        monkeypatch.setenv(worker_channel.ENV_CANARY_EVERY, "1")
        proj = _build_project(tmp_path / "proj")
        helper = _write_host_helper(tmp_path, "resp")
        child = tmp_path / "l1_child.py"
        child.write_text(CHILD_SRC, encoding="utf-8")
        procs = []
        results = []
        for i in (0, 1):
            slot_root = _build_project(tmp_path / f"slot{i}")
            result_path = tmp_path / f"child{i}-result.json"
            env = dict(os.environ)
            env.update({
                "GQT_L1_SRC": SRC,
                "GQT_L1_CFG": json.dumps({
                    "slot_root": str(slot_root),
                    "proj_root": str(proj),
                    "target": str(slot_root / "calc.gd"),
                    "src": GD_TARGET,
                    "result_path": str(result_path),
                }),
                "GQT_L1_HELPER": helper,
            })
            procs.append(subprocess.Popen(
                [sys.executable, str(child)], env=env,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True))
            results.append((result_path, slot_root))
        deadline = time.monotonic() + 30.0
        outs = []
        for p in procs:
            remain = max(1.0, deadline - time.monotonic())
            try:
                out, err = p.communicate(timeout=remain)
            except subprocess.TimeoutExpired:
                p.kill()
                p.communicate()
                pytest.fail("chunk child exceeded the 30s watchdog — "
                            "cold control legs blocked (jobs == capacity)")
            outs.append((p.returncode, out, err))
        assert all(rc == 0 for rc, _o, _e in outs), \
            f"children must exit 0: {[(rc, e[-400:]) for rc, _o, e in outs]}"
        for (result_path, slot_root), (rc, _out, err) in zip(results, outs):
            doc = json.loads(result_path.read_text(encoding="utf-8"))
            assert doc["ok"] is True
            assert doc["cold_seqs"] == [0, 1], "每条 mutant 都有冷对照腿"
            assert doc["gate_anchors"], "冷对照腿必须真实过闸"
            assert set(doc["gate_anchors"]) == {str(proj)}, \
                f"冷腿闸必须锚真实仓根: {doc['gate_anchors']}"
            assert not (Path(slot_root) / ".qa-cache" / "gqt-godot-slots") \
                .exists(), "影子槽根下不得出现槽位锁目录（冷腿不锚槽根）"


# ------------------------------------------------------------- 空闲让槽

class TestSessionIdleYields:
    def test_slot_free_between_legs(self, tmp_path, monkeypatch):
        """容量 1：会话 spawn 一条假宿主、跑完一条腿后，槽必须立即可被
        第三方非阻塞抢到（空闲不占）。"""
        monkeypatch.setenv(ENV_GLOBAL_SLOTS, "1")
        proj = _build_project(tmp_path / "proj")
        slot_root = _build_project(tmp_path / "slot")
        helper = _write_host_helper(tmp_path, "resp")
        real_popen = subprocess.Popen

        def fake_popen(argv, **k):
            return real_popen([sys.executable, helper, k["cwd"]],
                              stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL)

        monkeypatch.setattr(worker_channel.subprocess, "Popen", fake_popen)
        monkeypatch.setattr(inject_mod, "mutant_env",
                            lambda cfg_fs, user_dir: ({}, cfg_fs))
        sess = WorkerSession(str(slot_root), str(proj), "linux",
                             leg_timeout_s=30)
        try:
            leg = sess.run_leg(0, "res://calc.gd", "sha", [],
                               "res://tests/")
            assert leg.gut_ran is True
            assert _slot_lock_probe(str(proj)), \
                "腿结束后槽必须让出（空闲不占名额）"
        finally:
            sess.close()


# ------------------------------------------------- 超时停引擎再放槽

class TestTimeoutStopsEngineBeforeRelease:
    def test_response_timeout_stops_engine_and_releases_slot(
            self, tmp_path, monkeypatch):
        """腿超时：run_leg 返回 fatal 前引擎已停（poll 非 None），槽已让出
        ——不得让引擎在闸外继续跑。"""
        monkeypatch.setenv(ENV_GLOBAL_SLOTS, "1")
        proj = _build_project(tmp_path / "proj")
        slot_root = _build_project(tmp_path / "slot")
        helper = _write_host_helper(tmp_path, "stop-only")
        real_popen = subprocess.Popen

        def fake_popen(argv, **k):
            return real_popen([sys.executable, helper, k["cwd"]],
                              stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL)

        monkeypatch.setattr(worker_channel.subprocess, "Popen", fake_popen)
        monkeypatch.setattr(inject_mod, "mutant_env",
                            lambda cfg_fs, user_dir: ({}, cfg_fs))
        sess = WorkerSession(str(slot_root), str(proj), "linux",
                             leg_timeout_s=2)
        try:
            leg = sess.run_leg(0, "res://calc.gd", "sha", [],
                               "res://tests/")
            assert leg.fatal is True
            assert "response timeout" in leg.fatal_reason
            assert sess.dead is True
            proc = sess.state.proc
            assert proc is not None and proc.poll() is not None, \
                "放槽前引擎必须已停（poll 非 None）"
            assert _slot_lock_probe(str(proj)), \
                "引擎停止后槽必须已释放"
        finally:
            sess.close()


# ------------------------------------------------- 冷腿锚真实仓根

class TestColdLegAnchorsRealRoot:
    def test_mutant_cold_leg_gate_anchors_real_project_root(
            self, tmp_path, monkeypatch):
        """mutant 冷腿经 _run_single_mutant → _run_gut_on_project 过真闸，
        锚 = 真实仓根（不是影子槽根）；影子槽根下无闸目录；run 后模块级
        锚复位。"""
        proj = _build_project(tmp_path / "proj")
        slot_root = _build_project(tmp_path / "slot")
        monkeypatch.setattr(mrunner, "GlobalGodotGate", RecordingGate)
        RecordingGate.observed.clear()

        def fake_spawn(argv, **k):
            class _R:
                returncode = 1
                stdout = "* test_kill_x\n    [Failed]: caught\n"
                stderr = ""
            return _R()

        monkeypatch.setattr(mrunner, "spawn_godot", fake_spawn)
        monkeypatch.setattr(mrunner, "_adaptive_timeout", 5)
        verdict = mrunner._run_single_mutant(
            _mutant(1), proj / "calc.gd", str(proj),
            GD_TARGET, "", "res://tests/", 0, set(), False,
            slot=types.SimpleNamespace(root=str(slot_root)), auto_name="a",
            target_rel="calc.gd", target_res="res://calc.gd")
        assert verdict.get("verdict") in ("survived", "run_error", "killed")
        assert RecordingGate.observed, "冷腿必须真实过闸"
        assert RecordingGate.observed == [str(proj)], \
            f"冷腿闸锚必须=真实仓根: {RecordingGate.observed}"
        assert not (slot_root / ".qa-cache" / "gqt-godot-slots").exists()
        assert mrunner._ACTIVE_GATE_ROOT is None, "run 后锚必须复位"


# --------------------------------- 持槽窗口贯穿 boot 与全程（硬化新增）

def _write_slow_boot_host(tmp_path: Path) -> str:
    """假宿主：先睡 1.2s 再写 boot 标记——把 boot 窗口拉长到可采样。"""
    helper = tmp_path / "fake_host_slow_boot.py"
    helper.write_text(textwrap.dedent("""
        import json, os, sys, time
        from pathlib import Path
        work = Path(sys.argv[1]) / ".gqt-worker"
        time.sleep(1.2)
        (work / "boot").write_text("1")
        stop = work / "stop"
        while not stop.exists():
            req = work / "req.json"
            if req.exists():
                try:
                    d = json.loads(req.read_text(encoding="utf-8"))
                except Exception:
                    d = None
                if isinstance(d, dict):
                    resp = {"leg": int(d.get("leg", 0)), "hash_ok": True,
                             "reload": {}, "source_sha": {},
                             "autoload_in_closure": [], "gut_ran": True,
                             "pass": 1, "fail": 0, "tests_ran": 1,
                             "timings": {}, "user_files": [],
                             "connections": []}
                    tmp = work / "resp.tmp"
                    tmp.write_text(json.dumps(resp), encoding="utf-8")
                    os.replace(tmp, work / "resp.json")
                req.unlink(missing_ok=True)
            time.sleep(0.005)
    """), encoding="utf-8")
    return str(helper)


def _sample_and_assert_holding(sess, proj, deadline_s: float = 20.0) -> None:
    """采样持槽窗口并断言（持槽硬化钉与 §SPEC-038 负对照共用体）。

    持槽窗口的真实边界是**腿工作完成**（`_run_leg_gated` 内 `_interpret`
    完成、`state.legs_run` 递增），此后 `run_leg` 在 finally 放槽——放槽
    到调用方观测到返回之间是生产合法尾窗（D-006 实测 0.7–19.8ms，与
    20ms 采样周期同量级），不计违规。判红条件：`legs_run == 0`（腿工作
    未完成）期间探到空槽——boot 窗口在内；腿返回后槽必须立即让出。"""
    outcome: dict = {}

    def runner():
        try:
            outcome["leg"] = sess.run_leg(0, "res://calc.gd", "sha", [],
                                          "res://tests/")
        except BaseException as e:  # noqa: BLE001 — 线程边界如实转达
            outcome["err"] = e

    th = threading.Thread(target=runner)
    th.start()
    free_samples = 0
    held_samples = 0
    deadline = time.monotonic() + deadline_s
    while th.is_alive() and time.monotonic() < deadline:
        if sess.state.proc is not None:
            if _slot_lock_probe(str(proj)):
                if sess.state.legs_run == 0:
                    free_samples += 1
            else:
                held_samples += 1
        time.sleep(0.02)
    th.join(timeout=30.0)
    assert "err" not in outcome, f"run_leg 异常: {outcome.get('err')}"
    assert outcome["leg"].gut_ran is True
    # 契约断言在前：负对照注入早放槽时 held 也会失真，先报违规本体
    assert free_samples == 0, \
        f"腿工作未完成期间探到空槽 {free_samples} 次"
    assert held_samples >= 20, \
        f"采样窗口过短（held={held_samples}）——夹具失真"
    assert _slot_lock_probe(str(proj)), "腿返回后槽必须立即让出"


class TestGateHeldThroughLegInclBoot:
    def test_slot_held_from_engine_spawn_until_leg_completes(
            self, tmp_path, monkeypatch):
        """§SPEC-018 持槽窗口硬化钉：引擎 spawn（boot 窗口在内）到腿工作
        完成的全程，真实仓根槽必须被本腿持有（boot 计入持槽窗口，过闸先于
        start()）；腿返回后槽立即让出。判红定界到腿工作完成
        （`legs_run == 0`），不放槽→返回的生产合法尾窗计入（D-006 根因）。"""
        monkeypatch.setenv(ENV_GLOBAL_SLOTS, "1")
        proj = _build_project(tmp_path / "proj")
        slot_root = _build_project(tmp_path / "slot")
        helper = _write_slow_boot_host(tmp_path)
        real_popen = subprocess.Popen

        def fake_popen(argv, **k):
            return real_popen([sys.executable, helper, k["cwd"]],
                              stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL)

        monkeypatch.setattr(worker_channel.subprocess, "Popen", fake_popen)
        monkeypatch.setattr(inject_mod, "mutant_env",
                            lambda cfg_fs, user_dir: ({}, cfg_fs))
        sess = WorkerSession(str(slot_root), str(proj), "linux",
                             leg_timeout_s=30)
        try:
            _sample_and_assert_holding(sess, proj)
        finally:
            sess.close()


class TestPrematureReleaseMustFail:
    """§SPEC-038 负对照：注入「腿返回前放槽」——腿工作未完成的 boot 窗口
    内提前调闸的 `__exit__` 放槽（引擎仍在跑、`legs_run == 0`），采样必须
    抓到空槽、用例判红；证明修复后的判据仍抓得住「槽提前释放」。"""

    def test_early_release_while_leg_incomplete_goes_red(
            self, tmp_path, monkeypatch):
        monkeypatch.setenv(ENV_GLOBAL_SLOTS, "1")
        proj = _build_project(tmp_path / "proj")
        slot_root = _build_project(tmp_path / "slot")
        helper = _write_slow_boot_host(tmp_path)
        real_popen = subprocess.Popen

        def fake_popen(argv, **k):
            return real_popen([sys.executable, helper, k["cwd"]],
                              stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL)

        monkeypatch.setattr(worker_channel.subprocess, "Popen", fake_popen)
        monkeypatch.setattr(inject_mod, "mutant_env",
                            lambda cfg_fs, user_dir: ({}, cfg_fs))

        real_gate = godot_gate.GlobalGodotGate

        class EarlyReleaseGate(real_gate):
            # 进闸 0.3s 后（boot 1.2s 睡眠内 = 腿工作未完成）提前放槽；
            # run_leg 的 finally 再调 __exit__ 幂等（fd 已 None 零操作）。
            def __enter__(self):
                entered = super().__enter__()
                threading.Timer(
                    0.3, lambda: self.__exit__(None, None, None)).start()
                return entered

        monkeypatch.setattr(worker_channel, "GlobalGodotGate",
                            EarlyReleaseGate)
        sess = WorkerSession(str(slot_root), str(proj), "linux",
                             leg_timeout_s=30)
        try:
            with pytest.raises(AssertionError, match="空槽"):
                _sample_and_assert_holding(sess, proj)
        finally:
            sess.close()


class TestExceptionPathStopsEngineBeforeRelease:
    def test_exception_in_leg_stops_engine_and_releases_slot(
            self, tmp_path, monkeypatch):
        """§SPEC-018 异常路径硬化钉：腿中异常（此处 _interpret 抛出）时
        run_leg 必须先停引擎再放槽再上抛——引擎不得在闸外继续跑。"""
        monkeypatch.setenv(ENV_GLOBAL_SLOTS, "1")
        proj = _build_project(tmp_path / "proj")
        slot_root = _build_project(tmp_path / "slot")
        helper = _write_host_helper(tmp_path, "resp")
        real_popen = subprocess.Popen

        def fake_popen(argv, **k):
            return real_popen([sys.executable, helper, k["cwd"]],
                              stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL)

        monkeypatch.setattr(worker_channel.subprocess, "Popen", fake_popen)
        monkeypatch.setattr(inject_mod, "mutant_env",
                            lambda cfg_fs, user_dir: ({}, cfg_fs))
        sess = WorkerSession(str(slot_root), str(proj), "linux",
                             leg_timeout_s=30)

        def boom(leg, resp):
            raise RuntimeError("interp exploded")

        monkeypatch.setattr(sess, "_interpret", boom)
        try:
            with pytest.raises(RuntimeError, match="interp exploded"):
                sess.run_leg(0, "res://calc.gd", "sha", [], "res://tests/")
            proc = sess.state.proc
            assert proc is not None and proc.poll() is not None, \
                "放槽前引擎必须已停（poll 非 None）——异常路径不得让引擎在闸外跑"
            assert _slot_lock_probe(str(proj)), "异常路径放槽后槽必须已释放"
        finally:
            sess.close()
