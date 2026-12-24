"""SEE-1705 M7 拉起面钉（同一份用例在基点 ff8623f 与交付头上各跑一遍
逐项通过，§SPEC-001② / §SPEC-002③ / §SPEC-003①）。

假 spawn 记参，期望值逐项写死（argv、--path、cwd、环境变量、超时、闸根、
拉起次数），覆盖 8 处调用点的全部实参形态：env 与闸根的有无、带
``-gpre_run_script`` 的插桩腿、increment_runner 557 行两个 ``-gexit`` 的
形态、有 ``project.godot`` 而没有导入缓存的工程；失败语义（GUT 缺失 /
超时 / 二进制不可用）与常驻 worker 的 ``Popen`` 拉起面（argv、cwd、env、
stdout、stderr、text、异常原样上抛）同样钉死。

补丁点在两棵树上同形命中：
- 建图腿钉 ``measurement.shadowio`` 命名空间三绑定（``spawn_godot`` /
  ``godot_command`` / ``GlobalGodotGate``）——基点直呼与交付头经
  ``RunRequest`` 接缝注入都在调用时读取同一命名空间；
- 常驻拉起钉标准库 ``subprocess.Popen``——基点 ``_wc.subprocess`` 即
  stdlib 模块对象（注册或回退两条解析路都落到它）；交付头
  ``engine.spawn_resident_worker`` 读同一模块属性。
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

import godot_qa_toolkit.gutexec.engine as gengine
import godot_qa_toolkit.measurement.shadowio as shadowio
from godot_qa_toolkit.gutexec.resident import WorkerSession
from godot_qa_toolkit.measurement.backup import (GutTimeoutError,
                                                 MeasurementError)
from godot_qa_toolkit.gutexec.engine import BinaryConfigError

_GUT_SCRIPT = "res://addons/gut/gut_cmdln.gd"


# ---------------------------------------------------------------- 假件

class SpawnRec:
    calls = []


def _fake_spawn(argv, **kwargs):
    SpawnRec.calls.append((list(argv), kwargs))
    return subprocess.CompletedProcess(list(argv), 0, stdout="pin-out",
                                       stderr="pin-err")


class RecordingGate:
    instances = []

    def __init__(self, project_root):
        self.project_root = project_root
        RecordingGate.instances.append(project_root)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeWorkerProc:
    instances = []

    def __init__(self, argv, cwd=None, env=None, stdout=None, stderr=None,
                 text=True, start_new_session=None, preexec_fn=None):
        self.argv = list(argv)
        self.cwd = cwd
        self.env = dict(env or {})
        self.stdout = stdout
        self.stderr = stderr
        self.text = text
        # SEE-1720 §SPEC-003 新拉起面：独立进程组 + 内存上限 preexec。
        self.start_new_session = start_new_session
        self.preexec_fn = preexec_fn
        self.returncode = None
        # SEE-1802 2B 起 _stop_engine 对已存活进程读 VmHWM（/proc/<pid>）；
        # 假 pid=0 恒不存在 → 采样按「已退出」跳过。
        self.pid = 0
        work = Path(cwd) / ".gqt-worker"
        work.mkdir(parents=True, exist_ok=True)
        (work / "boot").write_text("1", encoding="utf-8")
        FakeWorkerProc.instances.append(self)

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        return 0

    def kill(self):
        self.returncode = 0


_PIN_STUB_GODOT = "/bin/gqt-pin-stub"
_REAL_POPEN = subprocess.Popen


def _popen_dispatch(argv, **kwargs):
    """只接住 worker 拉起（argv[0] = 测试 stub godot）；其余 Popen 调用
    （如 wslpath_win 经 subprocess.run 的内部 Popen）透传真实 Popen。"""
    if argv and argv[0] == _PIN_STUB_GODOT:
        return FakeWorkerProc(argv, **kwargs)
    return _REAL_POPEN(argv, **kwargs)


@pytest.fixture
def seam(monkeypatch):
    """钉 shadowio 命名空间三绑定（基点/交付头同形命中）。"""
    SpawnRec.calls.clear()
    RecordingGate.instances.clear()
    monkeypatch.setattr(shadowio, "spawn_godot", _fake_spawn)
    monkeypatch.setattr(shadowio, "godot_command", lambda: "/fake/godot")
    monkeypatch.setattr(shadowio, "GlobalGodotGate", RecordingGate)
    yield
    SpawnRec.calls.clear()
    RecordingGate.instances.clear()


@pytest.fixture
def gut_project(tmp_path):
    root = tmp_path / "proj"
    (root / "addons" / "gut").mkdir(parents=True)
    (root / "addons" / "gut" / "gut_cmdln.gd").write_text("# gut\n",
                                                          encoding="utf-8")
    return root


def tmp_xdg(root):
    """调用方形态的 XDG_DATA_HOME 值（进程环境 + 独立目录）。"""
    return root.parent / "xdg"


# ------------------------------------------------- 建图腿拉起面（8 处形态）

def test_map_leg_bare_form_pins_spawn_surface(seam, gut_project):
    # diagnose 142/229、orchestrator 927 形态：无 env、无闸根
    root = gut_project
    r, elapsed = shadowio._run_one_gut(root, ["-gdir=res://tests/unit"], 77)
    assert len(SpawnRec.calls) == 1, SpawnRec.calls
    argv, kwargs = SpawnRec.calls[0]
    assert argv == ["/fake/godot", "--headless", "--path", str(root),
                    "-s", _GUT_SCRIPT, "-gdir=res://tests/unit", "-gexit"]
    assert kwargs["cwd"] == str(root)
    assert kwargs["env"] is None
    assert kwargs["timeout"] == 77
    assert kwargs["capture_output"] is True
    assert kwargs["text"] is True
    assert RecordingGate.instances == [str(root)]
    assert isinstance(r, subprocess.CompletedProcess)
    assert list(r.args) == argv
    assert r.returncode == 0 and r.stdout == "pin-out" and r.stderr == "pin-err"
    assert isinstance(elapsed, float) and elapsed >= 0.0


def test_map_leg_env_and_gate_form_pins_spawn_surface(seam, gut_project):
    # arms 112/1282、increment 139/356/557 形态：env + 闸根
    root = gut_project
    env = {"A": "1", "XDG_DATA_HOME": str(tmp_xdg(root))}
    gate = root / "gate-root"
    shadowio._run_one_gut(root, ["-gselect=demo"], 33, env=env,
                          gate_root=gate)
    assert len(SpawnRec.calls) == 1
    argv, kwargs = SpawnRec.calls[0]
    assert kwargs["env"] == env
    assert RecordingGate.instances == [str(gate)]
    assert argv == ["/fake/godot", "--headless", "--path", str(root),
                    "-s", _GUT_SCRIPT, "-gselect=demo", "-gexit"]


def test_map_leg_instrumented_leg_form_pins_spawn_surface(seam, gut_project):
    # 带插桩钩子的腿（increment 139/356）：-gpre_run_script 在 -gexit 之前
    root = gut_project
    env = {"XDG_DATA_HOME": str(tmp_xdg(root))}
    args = ["-gdir=res://tests/gen", "-gpre_run_script=res://hooks/pre.gd"]
    shadowio._run_one_gut(root, args, 55, env=env, gate_root=root)
    argv, kwargs = SpawnRec.calls[0]
    assert argv == ["/fake/godot", "--headless", "--path", str(root),
                    "-s", _GUT_SCRIPT, *args, "-gexit"]
    assert kwargs["env"] == env


def test_map_leg_double_gexit_form_pins_spawn_surface(seam, gut_project):
    # increment 557 形态：调用方 argv 自带 -gexit，原语再追加一个
    root = gut_project
    env = {"XDG_DATA_HOME": str(tmp_xdg(root))}
    args = ["-gdir=res://tests", "-ginclude_subdirs", "-gselect=name",
            "-gexit"]
    shadowio._run_one_gut(root, args, 44, env=env, gate_root=root)
    argv, _kw = SpawnRec.calls[0]
    assert argv.count("-gexit") == 2
    assert argv[-2:] == ["-gexit", "-gexit"]
    assert argv[:6] == ["/fake/godot", "--headless", "--path", str(root),
                        "-s", _GUT_SCRIPT]


def test_map_leg_runs_without_import_cache(seam, gut_project):
    # 有 project.godot 而没有导入缓存的工程：建图腿不新增导入缓存前置
    root = gut_project
    (root / "project.godot").write_text("config_version=5\n",
                                        encoding="utf-8")
    r, _ = shadowio._run_one_gut(root, ["-gdir=res://tests/"], 10)
    assert len(SpawnRec.calls) == 1
    assert r.returncode == 0


# ------------------------------------------------- 建图腿失败语义（§SPEC-001③）

def test_map_leg_raw_channel_skips_output_parsing(gut_project, monkeypatch):
    """SEE-1705 M7 原样通道（tidy 收口的行为面）：执行账与 Run Summary
    计数解析跳过——带可解析汇总块的输出也不进账面（消费方只取
    rc/stdout/stderr，结果账面不带解析字段）。"""
    root = gut_project
    summary_out = ("pin-out\n"
                   "Totals\n"
                   "------\n"
                   "Tests                 7\n"
                   "Passing Tests         5\n"
                   "Failing Tests         2\n")

    def spawn_with_summary(argv, **kwargs):
        SpawnRec.calls.append((list(argv), kwargs))
        return subprocess.CompletedProcess(list(argv), 1, stdout=summary_out,
                                           stderr="")

    monkeypatch.setattr(shadowio, "spawn_godot", spawn_with_summary)
    monkeypatch.setattr(shadowio, "godot_command", lambda: "/fake/godot")
    SpawnRec.calls.clear()
    from godot_qa_toolkit.gutexec.cold import run_once
    from godot_qa_toolkit.gutexec.types import RunRequest

    result = run_once(RunRequest(
        project_root=str(root), timeout_s=5,
        raw_gut_args=("-gdir=res://tests/",), env_extra=None,
        raise_on_timeout=True, spawn=spawn_with_summary,
        command=lambda: "/fake/godot", project_path=lambda p: p,
        gate=RecordingGate))
    assert result.rc == 1
    assert result.stdout == summary_out
    assert result.tests_ran is None
    assert result.pass_count is None
    assert result.fail_count is None
    assert result.executed_scripts == []
    assert result.failing_tests == []
    assert result.evidence["summary_present"] is False
    assert len(SpawnRec.calls) == 1


def test_std_channel_missing_gut_message_unchanged(gut_project):
    """标准通道前置（tidy 拆入 ``_require_std_preconditions``）的消息面：
    GUT 入口脚本缺失 → ``FileNotFoundError`` 消息逐字不变、零拉起。"""
    from godot_qa_toolkit.gutexec.cold import run_once
    from godot_qa_toolkit.gutexec.types import RunRequest

    root = gut_project
    (root / "addons" / "gut" / "gut_cmdln.gd").unlink()
    SpawnRec.calls.clear()
    with pytest.raises(FileNotFoundError) as ei:
        run_once(RunRequest(project_root=str(root), timeout_s=5,
                            spawn=_fake_spawn, command=lambda: "/fake/godot",
                            project_path=lambda p: p, gate=RecordingGate))
    assert str(ei.value) == (f"GUT runner not found: "
                             f"{root}/addons/gut/gut_cmdln.gd")
    assert SpawnRec.calls == []


def test_map_leg_missing_gut_error_is_unchanged(seam, tmp_path):
    root = tmp_path / "nogut"
    root.mkdir()
    with pytest.raises(MeasurementError) as ei:
        shadowio._run_one_gut(root, ["-gdir=res://tests/"], 5)
    gut = root / "addons" / "gut" / "gut_cmdln.gd"
    assert str(ei.value) == f"GUT runner not found: {gut}"
    assert ei.value.__cause__ is None
    assert SpawnRec.calls == []


def test_map_leg_timeout_error_semantics(seam, gut_project, monkeypatch):
    def boom(argv, **kwargs):
        raise subprocess.TimeoutExpired(cmd=argv, timeout=kwargs["timeout"])

    monkeypatch.setattr(shadowio, "spawn_godot", boom)
    root = gut_project
    with pytest.raises(GutTimeoutError) as ei:
        shadowio._run_one_gut(root, ["-gselect=x"], 9)
    assert str(ei.value) == "GUT timed out after 9s (args: -gselect=x)"
    assert isinstance(ei.value.__cause__, subprocess.TimeoutExpired)


def test_map_leg_binary_error_semantics(seam, gut_project, monkeypatch):
    def boom(argv, **kwargs):
        raise BinaryConfigError("godot binary not found in PATH: x")

    monkeypatch.setattr(shadowio, "spawn_godot", boom)
    root = gut_project
    with pytest.raises(MeasurementError) as ei:
        shadowio._run_one_gut(root, ["-gselect=x"], 9)
    assert str(ei.value) == "godot binary not found in PATH: x"
    assert type(ei.value.__cause__) is BinaryConfigError


# ------------------------------------------------- 常驻 worker 拉起面（§SPEC-002③）

def test_resident_worker_popen_surface_pins(tmp_path, monkeypatch):
    FakeWorkerProc.instances.clear()
    monkeypatch.setattr(subprocess, "Popen", _popen_dispatch)
    # 二进制类型判定钉成 linux 通道（tmp 内 ELF 魔数假件）：win64 通道的
    # UNC/WSLENV 形态是 mutant_env 既有行为，由独立用例承载，拉起面钉取
    # 确定的 linux 形态。
    fake_linux_bin = tmp_path / "godot-linux"
    fake_linux_bin.write_bytes(b"\x7fELF" + b"\x00" * 12)
    fake_linux_bin.chmod(0o755)
    monkeypatch.setenv("GQT_GODOT_BIN", str(fake_linux_bin))
    monkeypatch.setattr(gengine, "_BINARY_KIND_CACHE", None)
    slot = tmp_path / "slot"
    proj = tmp_path / "proj"
    slot.mkdir()
    proj.mkdir()
    s = WorkerSession(str(slot), str(proj), "linux",
                      godot_bin=_PIN_STUB_GODOT, leg_timeout_s=30,
                      env_extra={"PIN_KEY": "V"})
    s.start()
    assert len(FakeWorkerProc.instances) == 1
    proc = FakeWorkerProc.instances[-1]
    assert proc.argv == ["/bin/gqt-pin-stub", "--headless", "--path",
                         str(slot), "-s", "res://.gqt_worker_host.gd"]
    assert proc.cwd == str(slot)
    assert proc.text is True
    assert proc.stderr is subprocess.STDOUT
    assert str(getattr(proc.stdout, "name", "")).endswith("worker-log.txt")
    # SEE-1720 §SPEC-003：worker 引擎独立进程组 + 内存上限 preexec（上限
    # 缺省 4096 MiB 激活 → preexec 在场）。
    assert proc.start_new_session is True
    assert callable(proc.preexec_fn)
    env = proc.env
    assert env["PIN_KEY"] == "V"
    assert env["GQT_MUTATION_CFG"] == str(
        slot / ".gqt-worker" / "placeholder.json")
    assert Path(env["XDG_DATA_HOME"]).name.startswith("gqt-user-")
    # env 基底 = 进程环境（mutant_env 通道键与 env_extra 之外的键逐项继承）
    overridable = {"XDG_DATA_HOME", "APPDATA", "WSLENV", "GQT_MUTATION_CFG",
                   "PIN_KEY"}
    assert set(os.environ) <= set(env)
    for key, value in os.environ.items():
        if key in overridable:
            continue
        assert env.get(key) == value, f"env 继承面漂移: {key}"
    assert (slot / ".gqt_worker_host.gd").is_file()
    s.close()
    assert (slot / ".gqt-worker" / "stop").exists()
    assert s.state.proc is None


def test_resident_worker_popen_exception_propagates(tmp_path, monkeypatch):
    def boom(argv, **kwargs):
        if argv and argv[0] == _PIN_STUB_GODOT:
            raise RuntimeError("popen boom")
        return _REAL_POPEN(argv, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", boom)
    slot = tmp_path / "slot"
    proj = tmp_path / "proj"
    slot.mkdir()
    proj.mkdir()
    s = WorkerSession(str(slot), str(proj), "linux",
                      godot_bin=_PIN_STUB_GODOT, leg_timeout_s=30)
    try:
        with pytest.raises(RuntimeError, match="popen boom"):
            s.start()
    finally:
        log_fh = getattr(s.state, "log_fh", None)
        if log_fh is not None:
            log_fh.close()
