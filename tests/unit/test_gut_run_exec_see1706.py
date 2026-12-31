"""SEE-1706 M8 code-a——``gqt gut run`` 分片并行与失败形态钉（§SPEC-002 / §SPEC-004）。

判据面（快车道，假统一入口 / 假会话 / 假冷通道；§SPEC-002 ③ 的冷 argv
同形钉走真 ``run_legs`` → 真 ``run_once``，仅接缝注入 stub 引擎）：

- §SPEC-002 ① 选面按脚本枚举、排序后均衡切 ``min(jobs, 脚本数)`` 片，
  每脚本恰好一片、并集等于选面，计划披露；
- §SPEC-002 ② ``--jobs`` 缺省 ``max(2, cpu//2)``；``--jobs 1`` 单片串行；
- §SPEC-002 ③ 每片经 ``gutexec.run_legs`` 执行；只有一片且冷通道可表达
  （full / 显式目录 / 单脚本面）走冷通道（``Workspace.real`` +
  ``isolation="fresh"``）；其余每片经 ``open_session`` 槽工作区 +
  ``run_legs(session=...)`` 常驻执行；通道逐片披露不静默换道；
- §SPEC-002 ③ 冷 argv 与冷通道外壳逐字节同形（对拍锚）；
- §SPEC-004 ① 超时片 timeout + exit 1 具名；② 引擎缺失 exit 1 具名零
  拉起；③ 零测试片 not_run + exit 1 不记成通过；④ 单片失败其余片照常
  披露。
"""


from __future__ import annotations

from godot_qa_toolkit.gutexec import paths  # noqa: F401 — SEE-1831② 补丁目标随迁（E4a 可见）
from godot_qa_toolkit.measurement import arms_exec  # noqa: F401 — SEE-1831② 补丁目标随迁（E4a 可见）
from godot_qa_toolkit.measurement import arms_gate  # noqa: F401 — SEE-1831② 补丁目标随迁（E4a 可见）
from godot_qa_toolkit.mutation import runner_plan  # noqa: F401 — SEE-1831② 补丁目标随迁（E4a 可见）
from godot_qa_toolkit.mutation import runner_batch  # noqa: F401 — SEE-1831② 补丁目标随迁（E4a 可见）


from tests.unit.gutrun_exec_fixtures import (  # noqa: F401
    FakeLegs,
    FakeSession,
    _argv,
    _res_scripts,
    _run,
    fakes,
    make_proj,
    no_engine,
)

import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).parents[2]
SRC = REPO / "src"


import godot_qa_toolkit.gutrun as gutrun, godot_qa_toolkit.cli_preflight as cli_preflight
from godot_qa_toolkit.gutexec import (LegSpec, RunResult, Selection,
                                      Workspace)


# ---------------------------------------------------------------- fixtures


# ------------------------------------------------- §SPEC-002 选面与分片

class TestSpec002Plan:
    def test_full_face_jobs1_single_cold_leg(self, tmp_path, fakes):
        proj = make_proj(tmp_path)
        rc, out = _run(_argv(proj, "--jobs", "1"))
        assert rc == 0 and out["ok"] is True
        calls = fakes["legs"].calls
        assert len(calls) == 1
        c = calls[0]
        assert isinstance(c["workspace"], Workspace)
        assert c["workspace"].slot_root is None  # 真实根工作区
        assert c["selection"].tests_glob is None  # full 审计面
        assert c["selection"].scripts == ()
        leg = c["legs"][0]
        assert isinstance(leg, LegSpec)
        assert leg.isolation == "fresh"  # 冷腿一次性 user:// 隔离
        assert c["kw"]["session"] is None  # 无常驻会话
        assert out["summary"]["shards"][0]["channel"] == "cold"

    def test_dir_face_jobs1_cold(self, tmp_path, fakes):
        proj = make_proj(tmp_path)
        rc, out = _run(_argv(proj, "--jobs", "1",
                             "--tests", "res://tests/unit/"))
        assert rc == 0
        c = fakes["legs"].calls[0]
        assert c["selection"].tests_glob == "res://tests/unit/"
        assert c["workspace"].slot_root is None
        assert out["summary"]["shards"][0]["channel"] == "cold"

    def test_script_face_jobs1_cold(self, tmp_path, fakes):
        proj = make_proj(tmp_path)
        rc, out = _run(_argv(proj, "--jobs", "1",
                             "--tests", "res://tests/unit/test_a.gd"))
        assert rc == 0
        c = fakes["legs"].calls[0]
        assert c["selection"].tests_glob == "res://tests/unit/test_a.gd"
        assert out["summary"]["shards"][0]["scripts"] == \
            ["res://tests/unit/test_a.gd"]

    def test_default_jobs_max2_cpu_half(self, tmp_path, fakes,
                                        monkeypatch, pin_perf_cores):
        proj = make_proj(tmp_path, scripts=("a", "b", "c", "d", "e"))
        pin_perf_cores(8)  # §SPEC-024：钉核换缝（快照核数），断言语义不变
        rc, out = _run(_argv(proj))
        assert rc == 0
        shards = out["summary"]["plan"]["shards"]  # SEE-1796 2B：默认按 D（8 核 D=3）切 [2,2,1]
        assert len(shards) == 3 and [len(s["scripts"]) for s in shards] == [2, 2, 1]
        eff = out["summary"]["perf"]["plan"]["effective"]
        assert (eff["requested"], eff["granted"], eff["clamped"]) == (3, 3, False)

    def test_shards_sorted_balanced_disjoint_union(self, tmp_path, fakes):
        proj = make_proj(tmp_path, scripts=("c", "a", "e", "b", "d"))
        rc, out = _run(_argv(proj, "--jobs", "2"))
        assert rc == 0
        shards = out["summary"]["plan"]["shards"]
        assert len(shards) == 2
        merged = [s for sh in shards for s in sh["scripts"]]
        expect = sorted(_res_scripts(proj, ("a", "b", "c", "d", "e")))
        assert merged == expect  # 并集等于选面且整体有序
        assert len(set(merged)) == len(merged)  # 互斥
        for sh in shards:
            assert sh["scripts"] == sorted(sh["scripts"])

    def test_per_shard_dispatch_exact_scripts(self, tmp_path, fakes):
        proj = make_proj(tmp_path, scripts=("a", "b", "c"))
        rc, out = _run(_argv(proj, "--jobs", "2"))
        assert rc == 0
        dispatched = [c["selection"].scripts for c in fakes["legs"].calls]
        planned = [tuple(s["scripts"])
                   for s in out["summary"]["plan"]["shards"]]
        assert sorted(dispatched) == sorted(planned)
        for c in fakes["legs"].calls:
            assert isinstance(c["selection"], Selection)
            assert c["selection"].tests_glob is None
            assert len(c["selection"].scripts) >= 1

    def test_jobs1_multi_script_selection_resident(self, tmp_path, fakes):
        proj = make_proj(tmp_path, scripts=("a", "b"))
        rc, out = _run(_argv(proj, "--jobs", "1", "--tests",
                             "res://tests/unit/test_b.gd,"
                             "res://tests/unit/test_a.gd"))
        assert rc == 0
        calls = fakes["legs"].calls
        assert len(calls) == 1  # 单片
        c = calls[0]
        # 多脚本精确面冷通道不可表达 → 常驻槽工作区
        assert c["workspace"].slot_root is not None
        assert c["kw"]["session"] is not None
        assert c["selection"].scripts == (
            "res://tests/unit/test_a.gd", "res://tests/unit/test_b.gd")
        assert out["summary"]["shards"][0]["channel"] == "resident"

    def test_resident_slot_reclaimed_when_open_session_fails(
            self, tmp_path, monkeypatch, fakes):
        # 建槽之后、开会话失败时槽也要回收（回收 try 覆盖 create_slot 之后
        # 的全部退出路径）。
        proj = make_proj(tmp_path, scripts=("a", "b"))

        def _boom(*a, **k):
            raise RuntimeError("worker boot failed: simulated")

        monkeypatch.setattr(gutrun, "open_session", _boom)
        rc, out = _run(_argv(proj, "--jobs", "2"))
        assert rc == 1
        assert out["summary"]["shards"][0]["status"] == "run_error"
        assert all(s["removed"] for s in fakes["slots"]), \
            "slot must be reclaimed when open_session raises"
        assert all(s["status"] == "run_error"
                   for s in out["summary"]["shards"])

    def test_parallel_shards_resident_slot_sessions(self, tmp_path, fakes):
        proj = make_proj(tmp_path, scripts=("a", "b", "c"))
        rc, out = _run(_argv(proj, "--jobs", "3"))
        assert rc == 0
        assert len(fakes["slots"]) == 3
        assert len(FakeSession.instances) == 3  # 每片各自会话
        assert all(s.close_count == 1 for s in FakeSession.instances)
        for c in fakes["legs"].calls:
            assert c["workspace"].slot_root is not None
            assert c["kw"]["session"] is not None
        assert all(s["removed"] for s in fakes["slots"])  # 槽已回收
        assert all(rec["channel"] == "resident"
                   for rec in out["summary"]["shards"])

    def test_dir_face_recursion_follows_project_config(self, tmp_path,
                                                       fakes):
        # 显式目录面枚举复刻既有判据：.gutconfig.json#include_subdirs
        proj = make_proj(tmp_path, scripts=("a",), subdir="unit")
        nested = proj / "tests" / "unit" / "nested"
        nested.mkdir()
        (nested / "test_n.gd").write_text("# n\n", encoding="utf-8")
        rc, out = _run(_argv(proj, "--jobs", "1", "--tests",
                             "res://tests/unit/"))
        assert rc == 0
        # 配置缺省 false → 枚举不递归，nested 不入面
        assert out["summary"]["plan"]["shards"][0]["scripts"] == \
            ["res://tests/unit/test_a.gd"]

    def test_empty_dir_config_recurses_when_configured(self, tmp_path,
                                                       fakes):
        proj = make_proj(tmp_path, scripts=("a",), subdir="unit",
                         gutconfig={"include_subdirs": True})
        nested = proj / "tests" / "unit" / "nested"
        nested.mkdir()
        (nested / "test_n.gd").write_text("# n\n", encoding="utf-8")
        rc, out = _run(_argv(proj, "--jobs", "1", "--tests",
                             "res://tests/unit/"))
        assert rc == 0
        assert out["summary"]["plan"]["shards"][0]["scripts"] == [
            "res://tests/unit/nested/test_n.gd",
            "res://tests/unit/test_a.gd"]


# -------------------------------------------------- §SPEC-002 ③ 冷 argv 锚

class TestSpec002ColdAnchorArgv:
    def test_jobs1_full_face_argv_matches_cold_shell(self, tmp_path,
                                                     monkeypatch):
        """``--jobs 1`` full 面冷 argv 与冷通道外壳逐字节同形（对拍锚）。"""
        import godot_qa_toolkit.gutexec.engine as gengine
        from godot_qa_toolkit import cli

        proj = make_proj(tmp_path, scripts=("a",))
        monkeypatch.setattr(
            cli_preflight, "_godot_bin_ready",
            lambda root, cmd=None: ("stub-godot", True, ""))
        argvs = []

        def _spawn(argv, **k):
            argvs.append(list(argv))
            from godot_qa_toolkit.gutexec.cold import _frame_tail
            return type("C", (), {"stdout": "* test_x\n[Passed]\n",
                                  "stderr": "", "returncode": 0})()

        monkeypatch.setattr(gengine, "spawn_godot", _spawn)
        monkeypatch.setattr(gengine, "godot_command", lambda: "stub-godot")
        monkeypatch.setattr(paths, "godot_project_path", lambda p, k=None: p)
        rc, out = _run(_argv(proj, "--jobs", "1"))
        assert rc == 0
        assert len(argvs) == 1, "SEE-1806 批 6 窄修（G5）：恰好拉起一次"
        marks = [a for a in argvs[0] if a.startswith("-gpre_run_script=res://addons/gqt_test_mark_")]
        assert marks and marks == [a for a in argvs[0] if a.startswith("-gpre_run_script=res://")]
        assert [a for a in argvs[0] if a not in marks] == ["stub-godot", "--headless", "--path", str(proj), "-s", "res://addons/gut/gut_cmdln.gd", "-gdir=res://tests/", "-ginclude_subdirs", "-gexit"]

    def test_jobs1_cold_gate_anchors_real_root(self, tmp_path,
                                               monkeypatch):
        import godot_qa_toolkit.gutexec.engine as gengine
        from godot_qa_toolkit import cli

        proj = make_proj(tmp_path, scripts=("a",))
        monkeypatch.setattr(
            cli_preflight, "_godot_bin_ready",
            lambda root, cmd=None: ("stub-godot", True, ""))
        anchors = []

        class RecGate:
            def __init__(self, root):
                self.root = root

            def __enter__(self):
                anchors.append(self.root)
                return self

            def __exit__(self, *exc):
                return False

        monkeypatch.setattr(gengine, "spawn_godot",
                            lambda argv, **k: type(
                                "C", (), {"stdout": "* t\n[Passed]\n",
                                          "stderr": "",
                                          "returncode": 0})())
        monkeypatch.setattr(gengine, "godot_command", lambda: "stub-godot")
        monkeypatch.setattr(paths, "godot_project_path", lambda p, k=None: p)
        monkeypatch.setattr(gengine, "GlobalGodotGate", RecGate)
        rc, out = _run(_argv(proj, "--jobs", "1"))
        assert rc == 0
        assert anchors == [str(proj)]  # 闸锚真实仓根


# ------------------------------------------------ §SPEC-002 信封与拉起账

class TestSpec002Envelope:
    def test_envelope_summary_keys(self, tmp_path, fakes):
        proj = make_proj(tmp_path, scripts=("a", "b"))
        rc, out = _run(_argv(proj, "--jobs", "2"))
        assert rc == 0
        s = out["summary"]
        for key in ("selection", "plan", "concurrency", "totals",
                    "shards", "spawns"):
            assert key in s, key
        rec = s["shards"][0]
        for key in ("shard", "scripts", "channel", "status", "reason",
                    "tests_ran", "pass_count", "fail_count", "elapsed_s"):
            assert key in rec, key
        assert s["totals"] == {"tests_ran": 2, "pass_count": 2,
                               "fail_count": 0}
        assert len(s["spawns"]) == 2
        assert s["spawns"][0]["shard"] in (0, 1)
        assert s["plan"]["jobs_requested"] == 2

    def test_spawn_account_cold_vs_resident(self, tmp_path, fakes):
        proj = make_proj(tmp_path, scripts=("a",))
        rc, out = _run(_argv(proj, "--jobs", "1"))
        assert rc == 0
        spawn = out["summary"]["spawns"][0]
        assert set(spawn.keys()) == {"shard", "channel", "kind",
                                     "elapsed_s"}
        assert spawn["shard"] == 0
        assert spawn["channel"] == "cold"
        assert spawn["kind"] == "process"

    def test_shard_record_surfaces_pending_count(self, tmp_path, fakes):
        # 常驻片的测试级 pending 档（GUT 汇总口径的差额来源）随分片记录披露。
        proj = make_proj(tmp_path, scripts=("a", "b"))
        # 键控（按腿标签）：结果与分片确定绑定，不依赖线程调度次序
        fakes["legs"].results = {
            "shard-0": RunResult(
                status="passed", rc=0, tail="", transport="resident",
                source="structured", tests_ran=10, pass_count=9,
                fail_count=0,
                evidence={"test_counts": {"ran": 10, "pass": 9,
                                          "fail": 0, "pending": 1}})}
        rc, out = _run(_argv(proj, "--jobs", "2"))
        assert rc == 0
        assert out["summary"]["shards"][0]["pending_count"] == 1
        # 冷腿/无证据源时如实缺席（None）
        assert out["summary"]["shards"][1]["pending_count"] is None

    def test_spawn_account_resident_boot(self, tmp_path, fakes):
        proj = make_proj(tmp_path, scripts=("a", "b"))
        rc, out = _run(_argv(proj, "--jobs", "2"))
        assert rc == 0
        for spawn in out["summary"]["spawns"]:
            assert spawn["channel"] == "resident"
            assert spawn["kind"] == "session"
            assert spawn["boot_s"] == 0.5


# ------------------------------------------ 返修：枚举判据（§SPEC-002 ①）

def _write_scope_rules(proj, excluded_dirs):
    """`.gqt-scope.json`：tests.exclude 的 dir 条目真正生效（排除即最终
    判定，与 recipe 的 gut_face 减除同语义）。"""
    (proj / "src").mkdir(exist_ok=True)
    (proj / ".gqt-scope.json").write_text(json.dumps({
        "production": {"include": [{"kind": "dir", "value": "src"}]},
        "tests": {"exclude": [{"kind": "dir", "value": d, "reason": "r"}
                              for d in excluded_dirs]},
    }), encoding="utf-8")


class TestSpec002ReworkEnumeration:
    """枚举判据复用既有 GUT 选面单源（前缀 + 递归 + 排除目录）——枚举
    出来的清单 = GUT 对同一选面会收集的清单（mock/helper 不进面）。"""

    def test_enumeration_applies_test_prefix(self, tmp_path, fakes):
        # 缺省前缀 test_：helper/mock 不进面（KOL 实测 318 个 .gd 里
        # 304 个带前缀，其余 14 个是 mock/helper）。
        proj = make_proj(tmp_path, files=("test_a.gd", "helper.gd",
                                          "mock_b.gd"))
        rc, out = _run(_argv(proj, "--jobs", "1"))
        assert rc == 0
        assert out["summary"]["plan"]["shards"][0]["scripts"] == \
            ["res://tests/unit/test_a.gd"]

    def test_enumeration_honors_configured_prefix(self, tmp_path, fakes):
        proj = make_proj(tmp_path, files=("spec_x.gd", "test_y.gd"),
                         gutconfig={"prefix": "spec_"})
        rc, out = _run(_argv(proj, "--jobs", "1"))
        assert rc == 0
        assert out["summary"]["plan"]["shards"][0]["scripts"] == \
            ["res://tests/unit/spec_x.gd"]

    def test_enumeration_honors_tests_exclude_dir(self, tmp_path, fakes):
        proj = make_proj(tmp_path, files=("test_a.gd",))
        perf = proj / "tests" / "perf"
        perf.mkdir()
        (perf / "test_p.gd").write_text("# p\n", encoding="utf-8")
        _write_scope_rules(proj, ["tests/perf"])
        rc, out = _run(_argv(proj, "--jobs", "1", "--tests",
                             "res://tests/unit/,res://tests/perf/"))
        assert rc == 0
        assert out["summary"]["plan"]["shards"][0]["scripts"] == \
            ["res://tests/unit/test_a.gd"]

    def test_excluded_dir_face_is_empty_selection(self, tmp_path, fakes):
        proj = make_proj(tmp_path, files=("test_a.gd",))
        perf = proj / "tests" / "perf"
        perf.mkdir()
        (perf / "test_p.gd").write_text("# p\n", encoding="utf-8")
        _write_scope_rules(proj, ["tests/perf"])
        rc, out = _run(_argv(proj, "--jobs", "1", "--tests",
                             "res://tests/perf/"))
        assert rc == 1
        assert out["ok"] is False
        assert "error" in out["summary"]


# -------------------------------------- 返修：冷通道可表达性（目标 2 ③）

class TestSpec001ColdExpressibility:
    def test_single_script_outside_tests_routes_resident(self, tmp_path,
                                                         fakes):
        # 冷通道单脚本面按 -gdir=res://tests/ + -gselect 词干选取——
        # res://tests/ 之外的 .gd 冷通道表达不了（会误报零测试）→
        # 常驻 add_script 精确面。
        proj = make_proj(tmp_path, scripts=("a",))
        spec = proj / "spec" / "helpers"
        spec.mkdir(parents=True)
        (spec / "test_x.gd").write_text("# x\n", encoding="utf-8")
        rc, out = _run(_argv(proj, "--jobs", "1", "--tests",
                             "res://spec/helpers/test_x.gd"))
        assert rc == 0
        assert out["summary"]["shards"][0]["channel"] == "resident"
        assert out["summary"]["plan"]["shards"][0]["scripts"] == \
            ["res://spec/helpers/test_x.gd"]

    def test_single_script_inside_tests_stays_cold(self, tmp_path, fakes):
        proj = make_proj(tmp_path, scripts=("a",))
        rc, out = _run(_argv(proj, "--jobs", "1", "--tests",
                             "res://tests/unit/test_a.gd"))
        assert rc == 0
        assert out["summary"]["shards"][0]["channel"] == "cold"

    def test_non_prefix_script_face_routes_resident(self, tmp_path, fakes):
        # 前缀不匹配的脚本冷通道收集不到（GUT 按 -gprefix 过滤收集）→
        # 常驻 add_script 精确面。
        proj = make_proj(tmp_path, files=("helper.gd",))
        rc, out = _run(_argv(proj, "--jobs", "1", "--tests",
                             "res://tests/unit/helper.gd"))
        assert rc == 0
        assert out["summary"]["shards"][0]["channel"] == "resident"


# ---------------------------------- 返修：校验顺序与原因码（目标 2 ①②）


# ------------------------------------------------------- §SPEC-004 失败形态


# ------------------- 硬化补充钉（§SPEC-009 变异对照，只增断言）


class TestSpec001SelectionBoundaryHarden:
    """--tests 边界：存在但越界 / 存在但非目录非 .gd。"""

    def test_existing_path_outside_root_named_exit1(self, tmp_path, no_engine):
        # 路径存在但不属于项目根 → 具名拒绝（K5 变异点：删越界检查会放行
        # 或崩成 traceback）。
        proj = tmp_path / "proj"
        (proj / "addons" / "gut").mkdir(parents=True)
        (proj / "addons" / "gut" / "gut_cmdln.gd").write_text(
            "# gut\n", encoding="utf-8")
        outside = tmp_path / "outside"
        outside.mkdir()
        (outside / "test_x.gd").write_text("# x\n", encoding="utf-8")
        rc, out = _run(_argv(proj, "--jobs", "1", "--tests", str(outside)))
        assert rc == 1
        assert out["ok"] is False
        assert "outside the project root" in json.dumps(out)

    def test_existing_non_gd_file_named_exit1(self, tmp_path, fakes):
        # 存在但不是目录也不是 .gd → 具名拒绝（K6 变异点：把非目录一律当
        # 单脚本放行会绕过形态校验）。
        proj = make_proj(tmp_path, scripts=("a",))
        (proj / "tests" / "unit" / "notes.txt").write_text(
            "x\n", encoding="utf-8")
        rc, out = _run(_argv(proj, "--jobs", "1", "--tests",
                             "res://tests/unit/notes.txt"))
        assert rc == 1
        assert out["ok"] is False
        assert "must be a directory or a .gd script" in json.dumps(out)
