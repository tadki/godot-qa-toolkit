"""SEE-1806 §SPEC-009 + §SPEC-012：非插桩运行的「当前测试」标记。
快车道：观测行格式单源（OBS_SCRIPT 写盘统一经 ``_render_obs_script``
渲染、残留即红）、钩子模板/五信号/slot 裁定语义/stage/argv 与腿带键
形态钉住；§SPEC-012 真机辅助正负控直测 + 全类参数绑定 AST 自检。
真机四腿（QA 终验）：观测统一走 sink 通道（D1：GUT banner 残行污染
stdout 首个观测行）；常驻树冻结逐项豁免宿主固有文件（D2）。"""


from __future__ import annotations

import re

import subprocess

import sys

from pathlib import Path

import pytest

from godot_qa_toolkit.gutexec import cold as cold_mod

from godot_qa_toolkit.gutexec import engine as gengine

from godot_qa_toolkit.gutexec._resident_std import ResidentSession

from godot_qa_toolkit.gutexec.resident import (
    HOST_SCRIPT_NAME, WORKER_DIRNAME, WorkerSession,
)

from godot_qa_toolkit.gutexec.test_mark import (
    MARK_ARGV_KEY, TEST_MARK_HOOK_GD, argv_with_hook, stage,
)

from godot_qa_toolkit.gutexec.types import (
    LegSpec, RunRequest, RunResult, Selection,
)

from godot_qa_toolkit.gutexec.workspace import Workspace

MARK_OBS_PREFIX = "GQT_MARK_OBS"

MARK_SINK_ENV = "GQT_MARK_SINK"

MARK_OBS_TEMPLATE = ("{prefix} {tag} meta={meta} slot={slot} "
                     "attr={attr} prod={prod} ident={ident}")

MARK_OBS_GD_FORMAT = (
    MARK_OBS_TEMPLATE
    .replace("{prefix}", "%s").replace("{tag}", "%s")
    .replace("{meta}", "%d").replace("{slot}", "%d")
    .replace("{attr}", "%d").replace("{prod}", "%s")
    .replace("{ident}", "%s"))

def _obs_pattern():
    rx = re.escape(MARK_OBS_TEMPLATE)
    for name, pat in (("{prefix}", re.escape(MARK_OBS_PREFIX)),
                      ("{tag}", r"(\S+)"), ("{meta}", r"(\d)"), ("{slot}", r"(-?\d+)"),
                      ("{attr}", r"(\d)"), ("{prod}", r"(\S+)"), ("{ident}", r"(.*)")):
        rx = rx.replace(re.escape(name), pat)
    return re.compile(r"^" + rx + r"$")

def parse_mark_obs(text: str) -> dict:
    """观测行解析（正则由 MARK_OBS_TEMPLATE 派生），全字段、重复 tag 取首条。"""
    out: dict = {}
    for ln in text.splitlines():
        m = _obs_pattern().match(ln.strip())
        if m is None:
            continue
        tag, meta, slot, attr, prod, ident = m.groups()
        out.setdefault(tag, {
            "meta": meta == "1", "slot": int(slot),
            "attr": attr == "1", "prod": prod, "ident": ident or ""})
    return out

class FakeCompleted:
    def __init__(self, stdout="", stderr="", returncode=0):
        self.stdout, self.stderr, self.returncode = stdout, stderr, returncode

class RecordingGate:
    def __init__(self, root):
        self.root = root

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

GUT_EVIDENCE = "* test_a_ok\n[Passed]\n"

@pytest.fixture
def proj(tmp_path):
    p = tmp_path / "proj"
    (p / "addons" / "gut").mkdir(parents=True)
    (p / "addons" / "gut" / "gut_cmdln.gd").write_text("# gut\n",
                                                       encoding="utf-8")
    return p

@pytest.fixture
def spawn_calls(monkeypatch):
    calls = []

    def _spawn(argv, capture_output=True, text=True, timeout=None, cwd=None,
               env=None):
        calls.append({"argv": list(argv), "env": dict(env or {}),
                      "cwd": cwd, "timeout": timeout})
        return FakeCompleted(stdout=GUT_EVIDENCE, stderr="", returncode=0)

    monkeypatch.setattr(gengine, "spawn_godot", _spawn)
    return calls

def _request(proj, **kw):
    kw.setdefault("project_root", str(proj))
    kw.setdefault("timeout_s", 30)
    kw.setdefault("command", lambda: "stub-godot")
    kw.setdefault("project_path", lambda p: p)
    kw.setdefault("gate", RecordingGate)
    return RunRequest(**kw)

class TestSpec009TestMarker:

    def test_stage_unique_files_do_not_interfere(self, proj):
        with stage(str(proj)) as res_a:
            with stage(str(proj)) as res_b:
                assert res_a != res_b, "两运行文件唯一"
                fa = Path(proj, res_a.removeprefix("res://"))
                fb = Path(proj, res_b.removeprefix("res://"))
                assert fa.is_file() and fb.is_file()
            assert not fb.exists(), "先结束的运行只删自己的文件"
            assert fa.exists(), "另一运行的文件不受影响"
        assert not fa.exists()

    def test_stage_cleans_own_uid_sidecar(self, proj):
        with stage(str(proj)) as res_a:
            sidecar = Path(proj, res_a.removeprefix("res://") + ".uid")
            sidecar.write_text("x", encoding="utf-8")
        assert not sidecar.exists(), "只清理自己文件的同名 .uid 边车"

    def test_argv_with_hook_inserts_before_gexit(self):
        base = ["res://addons/gut/gut_cmdln.gd", "-gdir=res://t", "-gexit"]
        out = argv_with_hook(base, "res://addons/gqt_test_mark_x.gd")
        assert out == ["res://addons/gut/gut_cmdln.gd", "-gdir=res://t",
                       f"{MARK_ARGV_KEY}=res://addons/gqt_test_mark_x.gd",
                       "-gexit"]

    def test_cold_argv_off_byte_identical(self, proj, spawn_calls):
        r = cold_mod.run_once(_request(proj))
        assert r.status == "passed"
        assert len(spawn_calls) == 1
        baseline = ["stub-godot", "--headless", "--path", str(proj),
                    "-s", "res://addons/gut/gut_cmdln.gd",
                    "-gdir=res://tests/", "-ginclude_subdirs", "-gexit"]
        assert spawn_calls[0]["argv"] == baseline, spawn_calls[0]["argv"]
        assert not any(p.name.startswith("gqt_test_mark_")
                       for p in Path(proj).rglob("*")), "关闭零工程树写入"

    def test_cold_argv_on_mounts_and_cleans(self, proj, monkeypatch):
        seen: dict = {}

        def _spawn(argv, capture_output=True, text=True, timeout=None,
                   cwd=None, env=None):
            seen["argv"] = list(argv)
            hooks = sorted(Path(proj).rglob("gqt_test_mark_*.gd"))
            seen["hook_during"] = [p.name for p in hooks]
            seen["hook_bytes"] = (hooks[0].read_text(encoding="utf-8")
                                  if hooks else None)
            return FakeCompleted(stdout=GUT_EVIDENCE, stderr="",
                                 returncode=0)

        monkeypatch.setattr(gengine, "spawn_godot", _spawn)
        r = cold_mod.run_once(_request(proj, mark_current_test=True))
        assert r.status == "passed"
        argv_on = seen["argv"]
        assert argv_on[-1] == "-gexit"
        key = argv_on[-2]
        assert key.startswith(MARK_ARGV_KEY + "=res://addons/gqt_test_mark_")
        assert len(seen["hook_during"]) == 1
        assert seen["hook_bytes"] == TEST_MARK_HOOK_GD
        assert not any(p.name.startswith("gqt_test_mark_")
                       for p in Path(proj).rglob("*")), "退出路径零残留"

    def test_request_and_leg_defaults_off(self):
        assert RunRequest(project_root="x").mark_current_test is False
        assert LegSpec().mark_current_test is False

    def _cli_fakes(self, monkeypatch, tmp_path):
        import godot_qa_toolkit.gutexec.engine as gengine_mod
        import godot_qa_toolkit.gutrun as gutrun
        from godot_qa_toolkit.gutexec.types import LegsResult

        captured: dict = {}

        def _fake_run_legs(workspace, selection, legs, **kw):
            captured.setdefault("legs", []).extend(legs)
            return LegsResult(legs=[RunResult(status="passed", rc=0,
                                              tail="x")],
                              transports=["cold"], gate_events=[])

        class _FakeSession:
            boot_s = 0.0

            def __init__(self, *a, **k):
                pass

            def close(self):
                pass

        def _spawn(argv, **k):
            return type("C", (), {"stdout": "* t\n[Passed]\n",
                                  "stderr": "", "returncode": 0})()

        monkeypatch.setattr(gutrun, "run_legs", _fake_run_legs)
        monkeypatch.setattr(gutrun, "open_session", _FakeSession)
        monkeypatch.setattr(
            gutrun, "create_slot",
            lambda project_root, kind, slot_dir=None: (
                tmp_path / "slot", {}))
        monkeypatch.setattr(gengine_mod, "spawn_godot", _spawn)
        return captured

    def test_gutrun_shard_legs_carry_key(self, tmp_path, monkeypatch):
        """gut run 冷/常驻分片 LegSpec 带键（公开 CLI 入口 + 公开接缝）。"""
        from godot_qa_toolkit import cli

        proj = self._make_proj(tmp_path, ("a", "b"))
        captured = self._cli_fakes(monkeypatch, tmp_path)
        rc = self._run_cli(["gut", "run", "--project-root", str(proj),
                            "--jobs", "2"])
        assert rc == 0
        assert captured["legs"], "两片都经统一入口"
        assert all(s.mark_current_test for s in captured["legs"]), \
            "gut run 冷/常驻分片 LegSpec 都带键"

    def test_gutrun_cold_shard_argv_exactly_one_mark_key(
            self, tmp_path, monkeypatch):
        """G5 钉条：gut run 冷分片 argv 标记键恰 1 个（真实统一入口 +
        公开拉起缝记录 argv）。"""
        import godot_qa_toolkit.gutexec.engine as gengine_mod

        proj = self._make_proj(tmp_path, ("a",))
        rec: list = []

        def _spawn_rec(argv, **k):
            rec.append(list(argv))
            return type("C", (), {"stdout": "* t\n[Passed]\n",
                                  "stderr": "", "returncode": 0})()

        monkeypatch.setattr(gengine_mod, "spawn_godot", _spawn_rec)
        rc = self._run_cli(["gut", "run", "--project-root", str(proj),
                            "--jobs", "1"])
        assert rc == 0, self._last_cli_out[-600:]
        assert len(rec) == 1, rec
        marks = [a for a in rec[0]
                 if a.startswith("-gpre_run_script=res://addons/"
                                "gqt_test_mark_")]
        assert len(marks) == 1, rec[0]

    def test_leg_request_writes_key_only_when_on(self, tmp_path,
                                                 monkeypatch):
        """开启 → req 带键；关闭 → 缺席。真 WorkerSession + 假宿主讲协议。"""
        work = tmp_path / ".gqt-worker"
        work.mkdir()
        record = work / "req-keys.txt"
        host_py = tmp_path / "fake_host.py"
        host_py.write_text(
            "import json, os, sys, time\n"
            "work = sys.argv[1]\n"
            "open(os.path.join(work, 'boot'), 'w').write('1')\n"
            "while True:\n"
            "    if os.path.exists(os.path.join(work, 'stop')):\n"
            "        break\n"
            "    rq = os.path.join(work, 'req.json')\n"
            "    if os.path.exists(rq):\n"
            "        try:\n"
            "            req = json.loads(open(rq, encoding='utf-8').read())\n"
            "            rec = open(sys.argv[2], 'a', encoding='utf-8')\n"
            "            rec.write('mark_current_test=' + str(req.get('mark_current_test', False)) + '\\n')\n"
            "            rec.close()\n"
            "            resp = {'leg': int(req.get('leg', -1)), 'hash_ok': True,\n"
            "                    'reload': {}, 'source_sha': {},\n"
            "                    'autoload_in_closure': [], 'gut_ran': False,\n"
            "                    'pass': 0, 'fail': 0, 'timings': {}}\n"
            "            open(os.path.join(work, 'resp.tmp'), 'w').write(json.dumps(resp))\n"
            "            os.replace(os.path.join(work, 'resp.tmp'), os.path.join(work, 'resp.json'))\n"
            "            os.remove(rq)\n"
            "        except Exception:\n"
            "            pass\n"
            "    time.sleep(0.01)\n",
            encoding="utf-8")

        def _fake_spawn(argv, *, cwd, env, stdout_fh):
            return subprocess.Popen(
                [sys.executable, str(host_py), str(work), str(record)],
                cwd=cwd, env=env, stdout=stdout_fh,
                stderr=subprocess.STDOUT, text=True, start_new_session=True)

        monkeypatch.setattr(gengine, "spawn_resident_worker", _fake_spawn)
        sess = WorkerSession(str(tmp_path), str(tmp_path), "linux",
                             leg_timeout_s=30)
        try:
            sess.run_leg(0, "res://project.godot", "0" * 64, [],
                         "res://tests")
            sess.run_leg(1, "res://project.godot", "0" * 64, [],
                         "res://tests", mark_current_test=True)
        finally:
            sess.close()
        lines = record.read_text(encoding="utf-8").splitlines()
        assert lines == ["mark_current_test=False",
                         "mark_current_test=True"], lines

    def test_resident_run_passes_request_key(self, tmp_path, monkeypatch):
        """``ResidentSession.run`` 把请求键送到 ``WorkerSession.run_leg``（公开名打桩）。"""
        from godot_qa_toolkit.gutexec.resident import WorkerLegResult

        ws = Workspace.slot(project_root=str(tmp_path),
                            slot_root=str(tmp_path), kind="linux")
        sess = ResidentSession(ws, leg_timeout_s=30)
        captured: dict = {}

        def _fake_run_leg(self, **kw):
            captured.update(kw)
            return WorkerLegResult(leg=0, ok=True, gut_ran=True,
                                   tests_ran=1, pass_count=1, fail_count=0)

        monkeypatch.setattr(WorkerSession, "run_leg", _fake_run_leg)
        sess.run(RunRequest(project_root=str(tmp_path), timeout_s=30,
                            mark_current_test=True))
        assert captured.get("mark_current_test") is True, captured
        sess.run(RunRequest(project_root=str(tmp_path), timeout_s=30))
        assert captured.get("mark_current_test") is False, \
            "缺省请求（mutation 形态）不带键"

    OBS_SCRIPT = '''extends GutTest
const __PREFIX = "__GQT_MARK_OBS_PREFIX__"
func _observe(tag: String) -> void:
\tvar has_meta := Engine.has_meta("gqt_cov_slot")
\tvar slot := int(Engine.get_meta("gqt_cov_slot", 0)) if has_meta else 0
\tvar reg: Array = Engine.get_meta("gqt_cov_ctx_registry", [])
\tvar ident := ""
\tif has_meta and slot > 0 and slot <= reg.size():
\t\tident = str(reg[slot - 1])
\tvar attr_meta := Engine.has_meta("gqt_cov_attr")
\tvar prod := load("res://scripts/prod.gd")
\tvar prod_v := str(prod.new().value()) if prod != null else "unloadable"
\tvar line := "__GQT_MARK_OBS_FORMAT__" % [
\t\t__PREFIX, tag, 1 if has_meta else 0, slot,
\t\t1 if attr_meta else 0, prod_v, ident]
\tprint(line)
\tvar sink := OS.get_environment("GQT_MARK_SINK")
\tif sink != "":
\t\tvar f := FileAccess.open(sink, FileAccess.READ_WRITE \\
\t\t\t\tif FileAccess.file_exists(sink) else FileAccess.WRITE)
\t\tif f != null:
\t\t\tf.seek_end()
\t\t\tf.store_line(line)
\t\t\tf.close()
func before_all() -> void:
\t_observe("before_all")
func test_alpha() -> void:
\t_observe("test_alpha")
func test_beta() -> void:
\t_observe("test_beta")
func after_all() -> void:
\t_observe("after_all")'''

    @classmethod
    def _render_obs_script(cls) -> str:
        """OBS_SCRIPT 渲染单源（H1 修）：两占位符一次替换，残留即抛。"""
        src = (cls.OBS_SCRIPT
               .replace("__GQT_MARK_OBS_PREFIX__", MARK_OBS_PREFIX)
               .replace("__GQT_MARK_OBS_FORMAT__", MARK_OBS_GD_FORMAT))
        residue = [ln for ln in src.splitlines() if "__GQT_MARK_" in ln]
        assert not residue, f"渲染后仍含占位符残留：{residue}"
        return src

    def _make_proj(self, tmp_path, scripts):
        p = tmp_path / "proj"
        (p / "addons" / "gut").mkdir(parents=True)
        (p / "addons" / "gut" / "gut_cmdln.gd").write_text(
            "# gut\n", encoding="utf-8")
        t = p / "tests" / "unit"
        t.mkdir(parents=True)
        for s in scripts:
            (t / f"test_{s}.gd").write_text(f"# test_{s}.gd\n",
                                            encoding="utf-8")
        return p

    def _run_cli(self, argv):
        import contextlib, io

        from godot_qa_toolkit import cli

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cli.main(argv)
        self._last_cli_out = buf.getvalue()
        return rc

    def _build_mark_project(self, root, gut_src):
        """GUT 工程 + 生产 prod.gd（G3 零插桩面）+ 渲染单源观测脚本。"""
        import shutil

        (root / "tests").mkdir(parents=True)
        (root / "scripts").mkdir()
        shutil.copytree(gut_src, root / "addons" / "gut")
        (root / "project.godot").write_text(
            'config_version=5\n\n[application]\nconfig/name="mark-fixture"\n',
            encoding="utf-8")
        (root / "scripts" / "prod.gd").write_text(
            "extends RefCounted\n\n\nfunc value() -> int:\n\treturn 7\n",
            encoding="utf-8")
        (root / "tests" / "test_mark.gd").write_text(
            self._render_obs_script(), encoding="utf-8")

    def _real_project(self, tmp_path, monkeypatch):
        """真机夹具：真机工程构建 + 一次导入冻结模板 + 克隆。"""
        from tests.support.real_godot import (
            build_real_project_template, engine_subprocess_env,
            require_gut_addon_src, require_real_godot)

        godot_bin = require_real_godot()
        env = engine_subprocess_env()
        monkeypatch.setenv("GQT_GODOT_BIN", godot_bin)
        root = tmp_path / "proj"
        self._build_mark_project(root, require_gut_addon_src())
        tpl = build_real_project_template(root, godot_bin=godot_bin, env=env)
        return godot_bin, tpl

    def _resident_fixture(self, tmp_path, monkeypatch, slot_dir, sink_name):
        """常驻两腿共用夹具（返回 godot_bin/slot_root/sha/env2/allow）。"""
        import hashlib
        import shutil

        from tests.support.real_godot import (
            engine_import_project, engine_subprocess_env,
            require_gut_addon_src, require_real_godot)

        godot_bin = require_real_godot()
        env = engine_subprocess_env()
        monkeypatch.setenv("GQT_GODOT_BIN", godot_bin)
        fixture = tmp_path / "proj"
        self._build_mark_project(fixture, require_gut_addon_src())
        engine_import_project(fixture, godot_bin=godot_bin, env=env,
                              timeout=120, cwd=fixture)
        slot_root = tmp_path / slot_dir
        shutil.copytree(fixture, slot_root)
        sha = hashlib.sha256((fixture / "project.godot").read_bytes())
        env2 = dict(env)
        env2[MARK_SINK_ENV] = str(tmp_path / sink_name)
        return godot_bin, slot_root, sha, env2, self.RESIDENT_HOST_FILES

    @staticmethod
    def _tree_snapshot(root: Path) -> dict:
        return {str(p.relative_to(root)): p.read_bytes()
                for p in sorted(root.rglob("*")) if p.is_file()}

    MARK_OBS_TAGS = {"before_all", "test_alpha", "test_beta", "after_all"}

    RESIDENT_HOST_FILES = frozenset({
        HOST_SCRIPT_NAME,
        f"{WORKER_DIRNAME}/boot", f"{WORKER_DIRNAME}/stop",
        f"{WORKER_DIRNAME}/worker-log.txt"})

    COLD_SLOT_FILES = frozenset({
        ".qa-cache/gqt-godot-slots/.gitignore",
        ".qa-cache/gqt-godot-slots/slot_0.lock"})

    def _assert_tree_frozen(self, root: Path, before: dict,
                            allow: frozenset = frozenset()) -> None:
        """M3 统一快照判据：全树文件名集合前后相同（含 .uid 边车）；
        ``.godot/`` 外逐字节相同。``allow`` 逐项精确豁免宿主固有文件
        （新增放行、内容不比较、非目录通配；删除/其余变化必红）。"""
        after = self._tree_snapshot(root)
        added = set(after) - set(before)
        assert added <= allow, ("文件名集合变化：", sorted(added - allow))
        assert set(before) <= set(after), (
            "文件缺失：", sorted(set(before) - set(after)))
        for rel, data in before.items():
            if rel.split("/")[0] == ".godot":
                continue
            assert after.get(rel) == data, f"内容变化：{rel}"

    def _assert_on_observations(self, obs: dict) -> None:
        """G1/G2/G3 判据共用断言：体内读到标识、切换更新、体外 0、零插桩。"""
        assert obs["before_all"]["meta"] is True
        assert obs["before_all"]["slot"] == 0, "窗口外槽位 0"
        assert obs["after_all"]["slot"] == 0, "窗口外槽位 0"
        ia = obs["test_alpha"]
        ib = obs["test_beta"]
        assert ia["meta"] and ia["slot"] > 0, ia
        assert ia["ident"].endswith("::test_alpha"), ia
        assert ib["ident"].endswith("::test_beta"), "切换测试即更新"
        assert "test_alpha" not in ib["ident"], ib
        assert ia["attr"] is False and ib["attr"] is False, \
            "生产零插桩：gqt_cov_attr meta 缺席"

    @pytest.mark.real_godot
    def test_real_cold_on_identity_switch_window_zero_instrument(
            self, tmp_path, monkeypatch):
        """真机冷通道（开）：体内读标识、切换更新、体外 0、零插桩、
        树零残留；观测走 sink 通道（D1：banner 残行污染 stdout 首行）。"""
        godot_bin, tpl = self._real_project(tmp_path, monkeypatch)
        proj = tpl.clone(tmp_path / "clone")
        sink = tmp_path / "mark-sink-cold-on.txt"
        try:
            before = self._tree_snapshot(proj)
            prod_before = (proj / "scripts" / "prod.gd").read_bytes()
            monkeypatch.setenv("GQT_GODOT_BIN", godot_bin)
            r = cold_mod.run_once(RunRequest(
                project_root=str(proj), timeout_s=120,
                isolation="fresh", mark_current_test=True,
                env_extra={MARK_SINK_ENV: str(sink)},
                selection=Selection(tests_glob="res://tests/test_mark.gd")))
            assert r.status == "passed", (r.status, r.tail[-400:])
            obs = parse_mark_obs(sink.read_text(encoding="utf-8"))
            assert set(obs) == self.MARK_OBS_TAGS, sorted(obs)
            self._assert_on_observations(obs)
            assert all(o["prod"] == "7" for o in obs.values()), "生产文件被调用且未被改写"
            assert (proj / "scripts" / "prod.gd").read_bytes() == prod_before
            self._assert_tree_frozen(proj, before, self.COLD_SLOT_FILES)
        finally:
            tpl.release()

    @pytest.mark.real_godot
    def test_real_cold_off_no_meta_no_write(self, tmp_path, monkeypatch):
        """真机冷通道（关）：体内 meta 缺席、树零变化（同走 sink 通道）。"""
        godot_bin, tpl = self._real_project(tmp_path, monkeypatch)
        proj = tpl.clone(tmp_path / "clone")
        sink = tmp_path / "mark-sink-cold-off.txt"
        try:
            before = self._tree_snapshot(proj)
            monkeypatch.setenv("GQT_GODOT_BIN", godot_bin)
            r = cold_mod.run_once(RunRequest(
                project_root=str(proj), timeout_s=120, isolation="fresh",
                env_extra={MARK_SINK_ENV: str(sink)},
                selection=Selection(tests_glob="res://tests/test_mark.gd")))
            assert r.status == "passed", (r.status, r.tail[-400:])
            obs = parse_mark_obs(sink.read_text(encoding="utf-8"))
            assert set(obs) == self.MARK_OBS_TAGS, sorted(obs)
            for o in obs.values():
                assert o["meta"] is False, o
            self._assert_tree_frozen(proj, before, self.COLD_SLOT_FILES)
        finally:
            tpl.release()

    @pytest.mark.real_godot
    def test_real_resident_on_sink_and_zero_residue(
            self, tmp_path, monkeypatch):
        """真机常驻（开）：sink（工程树外）观测同判据 + 零残留（G2）。"""
        godot_bin, slot_root, sha, env2, allow = self._resident_fixture(
            tmp_path, monkeypatch, "slot", "mark-sink.txt")
        before = self._tree_snapshot(slot_root)
        sess = WorkerSession(str(slot_root), str(tmp_path / "proj"),
                             "linux", godot_bin=godot_bin, leg_timeout_s=120,
                             env_extra=env2)
        try:
            leg = sess.run_leg(0, "res://project.godot", sha.hexdigest(), [],
                               "res://tests", mark_current_test=True)
        finally:
            sess.close()
        assert not leg.fatal, leg.fatal_reason
        assert leg.gut_ran and (leg.tests_ran or 0) == 2
        obs = parse_mark_obs(
            (tmp_path / "mark-sink.txt").read_text(encoding="utf-8"))
        assert set(obs) == self.MARK_OBS_TAGS, sorted(obs)
        self._assert_on_observations(obs)
        self._assert_tree_frozen(slot_root, before, allow)

    @pytest.mark.real_godot
    def test_real_resident_off_fresh_session_no_meta(
            self, tmp_path, monkeypatch):
        """真机常驻（关）：独立全新会话跑缺省腿——体内 ``gqt_cov_slot``
        meta 缺席、工程树零变化（不排在带键腿后，避免前腿 meta 干扰）。"""
        godot_bin, slot_root, sha, env2, allow = self._resident_fixture(
            tmp_path, monkeypatch, "slot-off", "mark-sink-off.txt")
        before = self._tree_snapshot(slot_root)
        sess = WorkerSession(str(slot_root), str(tmp_path / "proj"),
                             "linux", godot_bin=godot_bin, leg_timeout_s=120,
                             env_extra=env2)
        try:
            leg = sess.run_leg(0, "res://project.godot", sha.hexdigest(), [],
                               "res://tests")
        finally:
            sess.close()
        assert not leg.fatal, leg.fatal_reason
        obs = parse_mark_obs(
            (tmp_path / "mark-sink-off.txt").read_text(encoding="utf-8"))
        assert set(obs) == self.MARK_OBS_TAGS, sorted(obs)
        for o in obs.values():
            assert o["meta"] is False, o
        self._assert_tree_frozen(slot_root, before, allow)
