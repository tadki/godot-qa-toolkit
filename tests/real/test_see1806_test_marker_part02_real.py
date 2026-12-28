"""真机车道：由 tests/unit/test_see1806_test_marker_part02.py 搬入的真机用例。"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from godot_qa_toolkit.gutexec import cold as cold_mod
from godot_qa_toolkit.gutexec.resident import (
    HOST_SCRIPT_NAME, WORKER_DIRNAME, WorkerSession,
)
from godot_qa_toolkit.gutexec.types import RunRequest, Selection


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


class TestSpec009TestMarker:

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

    MARK_OBS_TAGS = {"before_all", "test_alpha", "test_beta", "after_all"}

    RESIDENT_HOST_FILES = frozenset({
        HOST_SCRIPT_NAME,
        f"{WORKER_DIRNAME}/boot", f"{WORKER_DIRNAME}/stop",
        f"{WORKER_DIRNAME}/worker-log.txt"})

    COLD_SLOT_FILES = frozenset({
        ".qa-cache/gqt-godot-slots/.gitignore",
        ".qa-cache/gqt-godot-slots/slot_0.lock"})

    @classmethod
    def _render_obs_script(cls) -> str:
        """OBS_SCRIPT 渲染单源（H1 修）：两占位符一次替换，残留即抛。"""
        src = (cls.OBS_SCRIPT
               .replace("__GQT_MARK_OBS_PREFIX__", MARK_OBS_PREFIX)
               .replace("__GQT_MARK_OBS_FORMAT__", MARK_OBS_GD_FORMAT))
        residue = [ln for ln in src.splitlines() if "__GQT_MARK_" in ln]
        assert not residue, f"渲染后仍含占位符残留：{residue}"
        return src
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
