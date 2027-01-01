"""SEE-1831② test_gut_run_exec_* 拆分共享替身与 helper（逐字搬移）。"""

import json
from pathlib import Path
import pytest
import godot_qa_toolkit.gutrun as gutrun, godot_qa_toolkit.cli_preflight as cli_preflight
from godot_qa_toolkit.gutexec import RunResult


def make_proj(tmp_path, scripts=("a", "b", "c"), subdir="unit",
              gutconfig=None, files=None):
    """替身工程：addons/gut + tests/<subdir>/test_*.gd（无 project.godot
    → 零配置导入引导与导入缓存门均不触发，快车道零引擎）。

    ``files`` 给定时按原文件名落盘（前缀/排除判据钉用），``scripts``
    忽略。"""
    p = tmp_path / "proj"
    (p / "addons" / "gut").mkdir(parents=True)
    (p / "addons" / "gut" / "gut_cmdln.gd").write_text("# gut\n",
                                                       encoding="utf-8")
    t = p / "tests" / subdir
    t.mkdir(parents=True)
    for name in (files if files is not None else
                 (f"test_{s}.gd" for s in scripts)):
        (t / name).write_text(f"# {name}\n", encoding="utf-8")
    if gutconfig is not None:
        (p / ".gutconfig.json").write_text(json.dumps(gutconfig),
                                           encoding="utf-8")
    return p


@pytest.fixture
def no_engine(monkeypatch):
    """引擎前置校验替身（不依赖宿主机 godot）；slot 制备与常驻/冷通道由
    各测试按需换假。"""
    from godot_qa_toolkit import cli

    monkeypatch.setattr(
        cli_preflight, "_godot_bin_ready",
        lambda root, cmd=None: ("stub-godot", True, ""))


class FakeSession:
    """open_session 替身：记录构造与 run/close，逐会话脚本化结果。"""

    instances = []

    def __init__(self, workspace, leg_timeout_s=600, env_extra=None,
                 godot_bin=None):
        self.workspace = workspace
        self.leg_timeout_s = leg_timeout_s
        self.requests = []
        self.close_count = 0
        self.boot_s = 0.5
        self.next_result = None
        FakeSession.instances.append(self)

    def run(self, request):
        self.requests.append(request)
        return self.next_result

    def close(self):
        self.close_count += 1


class FakeLegs:
    """run_legs 替身：记录 (workspace, selection, legs, kw)，派发脚本化结果。

    派发语义（两种）：

    - ``results`` 是 **list** → 按调用次序弹出（单片场景用；多片场景下
      调用次序由线程调度决定，故多片用例不得用 list）；
    - ``results`` 是 **dict** → 按腿标签取（``legs[0].label``，形如
      ``shard-<i>``），缺席键 → 缺省绿结果。

    多片用例一律用 dict 键控：结果与分片**确定绑定**，不依赖线程调度
    次序（CI 上 ``--jobs 2`` 的两个片谁先取到脚本化结果本无保证）。
    """

    def __init__(self):
        self.calls = []
        self.results = []          # list（次序语义）或 dict（腿标签键控语义）
        self.default = lambda ws, sel, legs: RunResult(
            status="passed", rc=0, tail="", transport="resident",
            source="structured", tests_ran=1, pass_count=1, fail_count=0)

    def _wrap(self, r):
        return type("L", (), {"legs": [r], "transports": [r.transport],
                              "gate_events": []})()

    def _scripted(self, legs):
        """取本腿的脚本化结果（dict 按腿标签键控；list 按调用次序）。"""
        results = self.results
        if isinstance(results, dict):
            label = getattr(legs[0], "label", None) if legs else None
            return results.get(label)
        return results.pop(0) if results else None

    def __call__(self, workspace, selection, legs, **kw):
        self.calls.append({"workspace": workspace, "selection": selection,
                           "legs": legs, "kw": kw})
        r = self._scripted(legs)
        if isinstance(r, Exception):
            raise r
        if r is None:
            r = self.default(workspace, selection, legs)
        return self._wrap(r)


@pytest.fixture
def fakes(monkeypatch, no_engine):
    """统一入口接缝整体换假：open_session / run_legs / create_slot。"""
    FakeSession.instances = []
    legs = FakeLegs()
    slots = []

    def _fake_create_slot(project_root, kind, slot_dir=None):
        import tempfile

        d = Path(tempfile.mkdtemp(prefix="gqt-fake-slot-"))
        slots.append({"root": project_root, "kind": kind, "dir": d,
                      "removed": False})
        return d, {"linked": 0, "copied": 0, "slot_id": d.name,
                   "root": str(d)}

    monkeypatch.setattr(gutrun, "run_legs", legs)
    monkeypatch.setattr(gutrun, "open_session", FakeSession)
    monkeypatch.setattr(gutrun, "create_slot", _fake_create_slot)
    import shutil
    orig_rm = shutil.rmtree

    def _tracking_rmtree(path, *a, **k):
        for s in slots:
            if str(s["dir"]) == str(path):
                s["removed"] = True
        return orig_rm(path, *a, **k)

    monkeypatch.setattr(shutil, "rmtree", _tracking_rmtree)
    return {"legs": legs, "sessions": FakeSession, "slots": slots}


def _argv(proj, *extra):
    return ["gut", "run", "--project-root", str(proj), *extra]


def _run(argv):
    from godot_qa_toolkit.cli import main

    class Cap:
        pass

    import contextlib
    import io
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = main(argv)
    return rc, json.loads(buf.getvalue())


def _res_scripts(proj, names, subdir="unit"):
    return [f"res://tests/{subdir}/test_{n}.gd" for n in names]



