"""SEE-1806 §SPEC-009：非插桩运行的「当前测试」标记。

快车道（本文件主体，零引擎秒级）：
- 钩子模板可解析（gd parser）；回调签名与 GUT 9.6 五信号参数个数一致
  （``start_script``/``start_test`` 各 1 参，``end_test``/``end_script``
  /``end_run`` 不带参），常驻宿主段同查；
- ``stage`` 两运行互不干扰（唯一文件、各删各的、含 ``.uid`` 边车）；
- 关闭时冷通道 argv 与工程树逐字节不变；开启时挂载唯一钩子并在任何
  退出路径只清理自己；
- 哪些腿带键：gutrun 冷/常驻分片的 ``LegSpec`` 带键，键贯通常驻
  ``run_leg`` 请求；``LegSpec``/``RunRequest`` 缺省关闭（mutation、
  mutate、validator、measurement 对照腿不开）。

真机腿（``real_godot``，本环节不跑，QA 在受验头一次实跑）：测试体内读
到当前用例、切换即更新、窗口外槽位为 0、项目树前后逐字节相同（含
``.uid`` 边车）——冷通道与常驻宿主各一组。

只用公开名打桩（E4a）。"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from godot_qa_toolkit.gdtoolkit_compat import ensure_parser_cache_dir
from godot_qa_toolkit.gutexec import cold as cold_mod
from godot_qa_toolkit.gutexec import engine as gengine
from godot_qa_toolkit.gutexec import test_mark
from godot_qa_toolkit.gutexec._resident_std import ResidentSession
from godot_qa_toolkit.gutexec.resident import WorkerSession
from godot_qa_toolkit.gutexec.test_mark import (
    MARK_ARGV_KEY, TEST_MARK_HOOK_GD, argv_with_hook, hook_fs_path, stage,
)
from godot_qa_toolkit.gutexec.types import LegSpec, RunRequest, RunResult
from godot_qa_toolkit.gutexec.workspace import Workspace


class FakeCompleted:
    def __init__(self, stdout="", stderr="", returncode=0):
        self.stdout = stdout
        self.stderr = stderr
        self.returncode = returncode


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


def _gd_funcs(src: str) -> dict:
    """GDScript 模板 → {函数名: 位置参数个数}（gd parser 可解析为前置，
    函数签名按 GDScript 语法的 func 头正则提取）。"""
    from gdtoolkit.parser import parser as gd_parser

    gd_parser.parse(src)
    out: dict = {}
    for m in re.finditer(r"^func (\w+)\(([^)]*)\) ->", src,
                         flags=re.M):
        params = m.group(2).strip()
        out[m.group(1)] = 0 if not params else len(params.split(","))
    return out


class TestSee1806TestMarker:
    # -- 模板与信号契约 ------------------------------------------------

    def test_hook_template_parses(self):
        ensure_parser_cache_dir()
        assert _gd_funcs(TEST_MARK_HOOK_GD), "钩子模板可解析"

    def test_signal_arity_matches_gut96(self):
        got = _gd_funcs(TEST_MARK_HOOK_GD)
        assert {k: v for k, v in got.items() if k.startswith("_on_")} == {
            "_on_start_script": 1, "_on_start_test": 1, "_on_end_test": 0,
            "_on_end_script": 0, "_on_end_run": 0}, got
        for sig in ("start_script", "start_test", "end_test", "end_script",
                    "end_run"):
            assert re.search(rf"gut\.{sig}\.connect\(", TEST_MARK_HOOK_GD), \
                sig

    def test_host_template_mark_section_arity(self):
        from godot_qa_toolkit.gutexec.host_gd import WORKER_HOST_GD

        ensure_parser_cache_dir()
        from gdtoolkit.parser import parser as gd_parser

        gd_parser.parse(WORKER_HOST_GD)
        marks = {m.group(1): len(m.group(2).strip().split(","))
                 if m.group(2).strip() else 0
                 for m in re.finditer(r"func (_on_mark_\w+)\(([^)]*)\)",
                                      WORKER_HOST_GD)}
        assert marks == {"_on_mark_start_script": 1, "_on_mark_start_test": 1,
                         "_on_mark_end_test": 0, "_on_mark_end_script": 0,
                         "_on_mark_end_run": 0}, marks
        assert 'req.get("mark_current_test", false)' in WORKER_HOST_GD

    # -- stage：两运行互不干扰 -----------------------------------------

    def test_stage_unique_files_do_not_interfere(self, proj):
        with stage(str(proj)) as res_a:
            with stage(str(proj)) as res_b:
                assert res_a != res_b, "两运行文件唯一"
                fa = Path(proj, res_a.removeprefix("res://"))
                fb = Path(proj, res_b.removeprefix("res://"))
                assert fa.is_file()
                assert fb.is_file()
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
        no_exit = argv_with_hook(["res://addons/gut/gut_cmdln.gd"], "res://m")
        assert no_exit == ["res://addons/gut/gut_cmdln.gd",
                           f"{MARK_ARGV_KEY}=res://m"]

    # -- 冷通道开关两态 -------------------------------------------------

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
        # 关闭形态 argv = 开启形态去掉键（其余逐字节相同）
        assert [a for a in argv_on if a != key] == [
            "stub-godot", "--headless", "--path", str(proj),
            "-s", "res://addons/gut/gut_cmdln.gd",
            "-gdir=res://tests/", "-ginclude_subdirs", "-gexit"]
        assert len(seen["hook_during"]) == 1, "spawn 期间唯一钩子文件在树内"
        assert seen["hook_bytes"] == TEST_MARK_HOOK_GD
        assert not any(p.name.startswith("gqt_test_mark_")
                       for p in Path(proj).rglob("*")), "退出路径零残留"

    # -- 哪些腿带键 ------------------------------------------------------

    def test_request_and_leg_defaults_off(self):
        assert RunRequest(project_root="x").mark_current_test is False
        assert LegSpec().mark_current_test is False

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
        import contextlib
        import io
        import json as _json

        from godot_qa_toolkit import cli

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cli.main(argv)
        return rc, _json.loads(buf.getvalue())

    def test_gutrun_shard_legs_carry_key(self, tmp_path, monkeypatch):
        """gut run 冷/常驻分片的 ``LegSpec`` 带键（公开 CLI 入口 + 公开
        接缝捕获）。"""
        import godot_qa_toolkit.gutexec.engine as gengine
        import godot_qa_toolkit.gutrun as gutrun
        from godot_qa_toolkit.gutexec.types import LegsResult

        proj = self._make_proj(tmp_path, ("a", "b"))

        def _spawn(argv, **k):
            return type("C", (), {"stdout": "* t\n[Passed]\n",
                                  "stderr": "", "returncode": 0})()

        monkeypatch.setattr(gengine, "spawn_godot", _spawn)

        class _FakeSession:
            boot_s = 0.0

            def __init__(self, *a, **k):
                pass

            def close(self):
                pass

        captured: dict = {}

        def _fake_run_legs(workspace, selection, legs, **kw):
            captured.setdefault("legs", []).extend(legs)
            return LegsResult(legs=[RunResult(status="passed", rc=0,
                                              tail="x")],
                              transports=["cold"], gate_events=[])

        monkeypatch.setattr(gutrun, "run_legs", _fake_run_legs)
        monkeypatch.setattr(gutrun, "open_session", _FakeSession)
        monkeypatch.setattr(
            gutrun, "create_slot",
            lambda project_root, kind, slot_dir=None: (
                tmp_path / "slot", {}))
        rc, out = self._run_cli(["gut", "run", "--project-root", str(proj),
                                 "--jobs", "2"])
        assert rc == 0, out
        assert captured["legs"], "两片都经统一入口"
        assert all(s.mark_current_test for s in captured["legs"]), \
            "gut run 冷/常驻分片 LegSpec 都带键"

    def test_leg_request_writes_key_only_when_on(self, tmp_path):
        """开启 → req 带 ``mark_current_test``；关闭 → 键缺席（mutation
        腿与既有 req 字节形态不变）。"""
        work = tmp_path / ".gqt-worker"
        work.mkdir()
        sess = object.__new__(WorkerSession)
        sess.slot_root = str(tmp_path)
        sess.project_root = str(tmp_path)
        sess.kind = "linux"

        def _recurse(glob):
            return False

        sess._tests_recurse = _recurse
        sess._host_wait_resolver = None
        sess._dir_face_cap_ms = lambda: 60000
        kw = dict(tests_scripts=None, baseline_failures=None,
                  skip_red_tests=None, allow_tests=None, tests_recurse=None)
        WorkerSession._leg_request(sess, 0, "", "", [], None, **kw)
        off_req = json.loads((work / "req.json").read_text(encoding="utf-8"))
        assert "mark_current_test" not in off_req, off_req
        WorkerSession._leg_request(sess, 1, "", "", [], None, **kw,
                                   mark_current_test=True)
        on_req = json.loads((work / "req.json").read_text(encoding="utf-8"))
        assert on_req.get("mark_current_test") is True, on_req

    def test_resident_run_passes_request_key(self, tmp_path, monkeypatch):
        """``ResidentSession.run`` 把 ``RunRequest.mark_current_test`` 送到
        ``WorkerSession.run_leg``（mutation 腿缺省 False 仍不带键）。"""
        from godot_qa_toolkit.gutexec.resident import WorkerLegResult

        ws = Workspace.slot(project_root=str(tmp_path),
                            slot_root=str(tmp_path), kind="linux")
        sess = ResidentSession(ws, leg_timeout_s=30)
        captured: dict = {}

        def _fake_run_leg(self, **kw):
            captured.update(kw)
            return WorkerLegResult(leg=0, ok=True, gut_ran=True,
                                   tests_ran=1, pass_count=1, fail_count=0)

        marker = RunResult(status="passed", rc=0, tail="x")
        monkeypatch.setattr(WorkerSession, "run_leg", _fake_run_leg)
        monkeypatch.setattr(ResidentSession, "_project",
                            lambda self, leg, request: marker)
        sess.run(RunRequest(project_root=str(tmp_path), timeout_s=30,
                            mark_current_test=True))
        assert captured.get("mark_current_test") is True, captured
        sess.run(RunRequest(project_root=str(tmp_path), timeout_s=30))
        assert captured.get("mark_current_test") is False, \
            "缺省请求（mutation 形态）不带键"

    # -- 真机腿（real_godot，QA 实跑；本环节不执行）----------------------

    OBS_SCRIPT = '''extends GutTest

func _observe(tag: String) -> void:
\tvar slot := int(Engine.get_meta("gqt_cov_slot", -999))
\tvar reg: Array = Engine.get_meta("gqt_cov_ctx_registry", [])
\tvar ident := ""
\tif slot > 0 and slot <= reg.size():
\t\tident = str(reg[slot - 1])
\tprint("GQT_MARK_OBS ", tag, " slot=", slot, " ident=", ident)

func before_all() -> void:
\t_observe("before_all")

func test_alpha() -> void:
\t_observe("test_alpha")

func test_beta() -> void:
\t_observe("test_beta")

func after_all() -> void:
\t_observe("after_all")
'''

    def _real_project(self, tmp_path, monkeypatch):
        """真机夹具：GUT addon 工程，一次导入，冻结模板 + 克隆。"""
        import shutil

        from tests.support.real_godot import (
            build_real_project_template, engine_subprocess_env,
            require_gut_addon_src, require_real_godot,
        )

        godot_bin = require_real_godot()
        gut_src = require_gut_addon_src()
        env = engine_subprocess_env()
        monkeypatch.setenv("GQT_GODOT_BIN", godot_bin)
        root = tmp_path / "proj"
        (root / "tests").mkdir(parents=True)
        shutil.copytree(gut_src, root / "addons" / "gut")
        (root / "project.godot").write_text(
            'config_version=5\n\n[application]\nconfig/name="mark-fixture"\n',
            encoding="utf-8")
        (root / "tests" / "test_mark.gd").write_text(self.OBS_SCRIPT,
                                                     encoding="utf-8")
        tpl = build_real_project_template(root, godot_bin=godot_bin,
                                          env=env)
        return godot_bin, env, tpl

    def _tree_snapshot(root: Path) -> dict:
        return {str(p.relative_to(root)): p.read_bytes()
                for p in sorted(root.rglob("*")) if p.is_file()}

    @pytest.mark.real_godot
    def test_real_cold_body_reads_identity_switch_updates_and_zero_residue(
            self, tmp_path, monkeypatch):
        """真机冷通道：测试体内读到当前用例、切换即更新、窗口外槽位为
        0、项目树前后逐字节相同（含 .uid 边车）。"""
        godot_bin, env, tpl = self._real_project(tmp_path, monkeypatch)
        proj = tpl.clone(tmp_path / "clone")
        try:
            before = self._tree_snapshot(proj)
            monkeypatch.setenv("GQT_GODOT_BIN", godot_bin)
            r = cold_mod.run_once(RunRequest(
                project_root=str(proj), timeout_s=120,
                isolation="fresh", mark_current_test=True,
                selection=__import__(
                    "godot_qa_toolkit.gutexec.types",
                    fromlist=["Selection"]).Selection(
                    tests_glob="res://tests/test_mark.gd")))
            assert r.status == "passed", (r.status, r.tail[-400:])
            obs = [ln for ln in r.stdout.splitlines()
                   if ln.startswith("GQT_MARK_OBS")]
            assert len(obs) == 4, obs
            by_tag = {ln.split()[2]: ln for ln in obs}
            assert "slot=0" in by_tag["before_all"], by_tag
            assert "slot=0" in by_tag["after_all"], by_tag
            ia = by_tag["test_alpha"]
            ib = by_tag["test_beta"]
            assert "slot=" in ia and "slot=0" not in ia, ia
            assert "ident=test" in ia and "test_alpha" in ia, ia
            assert "test_beta" in ib and "test_alpha" not in ib, \
                "切换测试即更新身份"
            after = self._tree_snapshot(proj)
            assert after == before, "项目树前后逐字节相同（含 .uid 边车）"
        finally:
            tpl.release()

    @pytest.mark.real_godot
    def test_real_resident_mark_zero_residue(self, tmp_path, monkeypatch):
        """真机常驻宿主：带键腿跑完，项目树零残留（含 .uid 边车）。"""
        import hashlib
        import shutil

        from tests.support.real_godot import (
            engine_subprocess_env, require_gut_addon_src, require_real_godot,
        )

        godot_bin = require_real_godot()
        gut_src = require_gut_addon_src()
        env = engine_subprocess_env()
        monkeypatch.setenv("GQT_GODOT_BIN", godot_bin)
        fixture = tmp_path / "proj"
        (fixture / "tests").mkdir(parents=True)
        shutil.copytree(gut_src, fixture / "addons" / "gut")
        (fixture / "project.godot").write_text(
            'config_version=5\n\n[application]\nconfig/name="mark-fixture"\n',
            encoding="utf-8")
        (fixture / "tests" / "test_mark.gd").write_text(self.OBS_SCRIPT,
                                                        encoding="utf-8")
        from tests.support.real_godot import engine_import_project

        engine_import_project(fixture, godot_bin=godot_bin, env=env,
                              timeout=120, cwd=fixture)
        slot_root = tmp_path / "slot"
        shutil.copytree(fixture, slot_root)
        sha = hashlib.sha256((fixture / "project.godot").read_bytes())
        before = self._tree_snapshot(slot_root)
        sess = WorkerSession(str(slot_root), str(fixture), "linux",
                             godot_bin=godot_bin, leg_timeout_s=120,
                             env_extra=dict(env))
        try:
            leg = sess.run_leg(0, "res://project.godot", sha.hexdigest(), [],
                               "res://tests", mark_current_test=True)
        finally:
            sess.close()
        assert not leg.fatal, leg.fatal_reason
        assert leg.gut_ran and (leg.tests_ran or 0) == 2, \
            (leg.gut_ran, leg.tests_ran)
        after = self._tree_snapshot(slot_root)
        assert after == before, "常驻腿零残留（含 .uid 边车）"
