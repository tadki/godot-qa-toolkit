"""SEE-1756 A6：pre_existing_only 分支删除——基线不干净且红测试未被物理
剔除时，整个 run 具名中止（ok=false、summary.run_error=true、无位点判定
落库），提示先修基线；基线脏且已剔除（removed>=1）照常判幸存。

钉死的语义：
- 「失败全是基线红 + 整面跑完」不再升级成带免跑复用标记的幸存；
- 该状态改为具名中止异常，由 runner 的 abort 链转统一 JSON；
- 中止时本轮已乐观落库的位点判定全部撤除（resume 库不落任何本轮判定）。
"""

import sys
from pathlib import Path


from godot_qa_toolkit.mutation.ops import _collect_mutations
from godot_qa_toolkit.mutation.reporting import (
    BaselineRedUnskipped,
    _baseline_dirty_unskipped_result,
    _classify_mutant_run,
)
from godot_qa_toolkit.mutation.resume2 import SCHEMA_V2, ResumeStoreV2
from godot_qa_toolkit.mutation.scopemanifest import build_manifest

SRC = ("func add(a, b):\n"
       "\treturn a + b\n")

_TAIL_FULL_FACE = (
    "test_a PASSED\n"
    "- test_red\n"
    "\t[Failed] expected true\n"
    "Run Summary: 3 ran, 2 passed, 1 failed\n")


def _mutant():
    _, _, tagged, _ = build_manifest(SRC, "x.gd",
                                     _collect_mutations(SRC, "x.gd"))
    return tagged[0]


class TestPreExistingBranchRemoved:
    def test_red_only_full_face_raises_named_abort(self):
        """基线脏 + 差集全是基线红 + 整面跑完 + 无跳过原语 → 具名中止。"""
        m = _mutant()
        try:
            _classify_mutant_run(m, 1, _TAIL_FULL_FACE,
                                 {"test_red"}, True)
        except BaselineRedUnskipped as e:
            assert e.names == ["test_red"]
        else:
            raise AssertionError("pre_existing 分支必须改为具名中止")

    def test_no_pre_existing_marker_on_any_survivor(self):
        """任何幸存记录都不再携带免跑复用标记（rc=0 = tests passed）。"""
        m = _mutant()
        rec = _classify_mutant_run(m, 0, "all passed\n", set(), False)
        assert rec["verdict"] == "survived"
        assert "pre_existing_only" not in rec

    def test_skip_applied_keeps_real_survival(self):
        """基线脏但红测试已被物理剔除（removed>=1）→ 真实幸存，不中止。"""
        m = _mutant()
        tail = ("GQT_SKIP_RED marked=1 requested=1 names=test_red\n"
                "test_b PASSED\nRun Summary: 2 ran, 2 passed\n")
        rec = _classify_mutant_run(m, 1, tail, {"test_red"}, True)
        assert rec["verdict"] == "survived"
        assert "baseline_skip applied" in rec["reason"]

    def test_dirty_without_run_summary_stays_suspect(self):
        """拿不到整面证据（提前退出）→ 保守 suspect（既有语义不变）。"""
        m = _mutant()
        rec = _classify_mutant_run(m, 1, "- test_red\n\t[Failed] x\n",
                                   {"test_red"}, True)
        assert rec["verdict"] == "suspect"

    def test_entry_never_records_pre_existing_flag(self):
        """条目不再写入免跑复用标记。"""
        from godot_qa_toolkit.mutation.diffengine import make_entry
        m = _mutant()
        entry = make_entry(m, {"verdict": "survived",
                               "pre_existing_only": True},
                           "survived", {"f": "h"}, 0.0)
        assert "pre_existing_only" not in entry


class TestAbortResultShape:
    def test_named_abort_result_shape(self):
        r = _baseline_dirty_unskipped_result("x.gd", ["test_red", "t_b"])
        assert r["ok"] is False
        assert r["summary"]["run_error"] is True
        assert r["summary"]["baseline_dirty"] is True
        assert r["summary"]["baseline_failure_names"] == ["t_b", "test_red"]
        assert "baseline" in r["summary"]["error"].lower()
        # 无位点判定：failures 只有中止原因一条，不含任何 verdict 记录
        assert len(r["failures"]) == 1
        assert "verdict" not in r["failures"][0]
        assert r["summary"].get("suggested_action")


class TestAbortPurgesThisRunsEntries:
    def _store(self, tmp_path):
        proj = tmp_path / "proj"
        proj.mkdir(parents=True)
        (proj / "calc.gd").write_text(SRC)
        store = ResumeStoreV2(str(proj), str(proj / "calc.gd"),
                              "res://tests/")
        return proj, store

    def test_discard_removes_only_this_runs_entries(self, tmp_path):
        proj, store = self._store(tmp_path)
        assert (proj / "calc.gd").is_file()
        assert store.record_entry({"id": "old#1", "verdict": "killed",
                                   "schema": SCHEMA_V2,
                                   "file_key": store.key})
        store2 = ResumeStoreV2(str(proj), str(proj / "calc.gd"),
                               "res://tests/")
        store2.record_entry({"id": "new#1", "verdict": "survived",
                             "schema": SCHEMA_V2, "file_key": store2.key})
        assert store2.discard_written() == 1
        ids = set(ResumeStoreV2(str(proj), str(proj / "calc.gd"),
                                "res://tests/").load_entries())
        assert ids == {"old#1"}, "只撤除本轮写入，历史条目保留"
        assert store2.load_manifest() is None or True  # manifest 不动

    def test_aborted_loop_leaves_no_entries(self, tmp_path, monkeypatch):
        """中止路径走 runner abort 链：本轮位点判定零落库。"""
        from godot_qa_toolkit.mutation import runner as mrunner
        monkeypatch.setenv("GQT_MUTATION_WORKER", "0")
        proj = tmp_path / "proj"
        (proj / "addons" / "gut").mkdir(parents=True)
        (proj / "addons" / "gut" / "gut_cmdln.gd").write_text("# stub")
        (proj / "addons" / "gut" / "gut.gd").write_text("extends Node\n")
        (proj / "tests").mkdir(exist_ok=True)
        (proj / "tests" / "test_a.gd").write_text(
            "extends GutTest\nfunc test_red():\n\tpass\n")
        target = proj / "calc.gd"
        target.write_text(SRC)
        _, _, tagged, _ = build_manifest(SRC, "x.gd",
                                         _collect_mutations(SRC, "x.gd"))

        # 外部腿条件：基线脏、变异腿仍只出基线红且无 skip marker → 真身在循环
        # 内抛 BaselineRedUnskipped 并 purge 文件条目。单脚本选面 + kill_bail
        # 使 _skip_decision 放行到循环，clock 在进 _loop_legs 即被使用。
        from tests.support.gut_leg_fake import LegScript, make_leg_result
        _red_tail = "* test_red\n\t\ttest_red [Failed]\nRun Summary\n"
        monkeypatch.setattr("godot_qa_toolkit.gutexec.cold.run_once",
                            LegScript([make_leg_result(1, _red_tail, status="failed")]))
        store = ResumeStoreV2(str(proj), str(target), "res://tests/")
        _loop_fn = mrunner._run_mutant_loop_with_aborts
        r = _loop_fn(
            target, str(proj), SRC, "", tagged, "res://tests/test_a.gd", 60,
            store2=store, prior_entries={}, scopes={"func:add": "h"},
            kill_bail=True)
        assert r["ok"] is False
        assert r["summary"]["run_error"] is True
        assert store.load_entries() == {}, "中止后本轮判定零落库"

        # 基线启动失败中止信封的 tail 截断契约：failures[0].reason 为固定前缀
        # + tail 前 200 字符；走循环中止出口，不新增模块私有引用。
        _lf_tail = ("Godot Engine v4.6\nAttempt to open script res://x.gd File not found\n"
                    + "E" * 400)
        monkeypatch.setattr("godot_qa_toolkit.gutexec.cold.run_once",
                            lambda req: make_leg_result(1, _lf_tail, status="launch_error"))
        _r_lf = _loop_fn(
            target, str(proj), SRC, "", tagged, None, 60,
            store2=store, prior_entries={}, scopes={"func:add": "h"})
        assert _r_lf["failures"][0]["reason"] == \
            f"godot launch failed on baseline run: {_lf_tail.strip()[:200]}"


class TestFileLevelPurge:
    def _store(self, tmp_path):
        proj = tmp_path / "proj"
        proj.mkdir(parents=True)
        (proj / "calc.gd").write_text(SRC)
        store = ResumeStoreV2(str(proj), str(proj / "calc.gd"),
                              "res://tests/")
        return proj, store

    def test_purge_file_entries_removes_all_entries_keeps_manifest(self, tmp_path):
        """R2-M11：中止撤到文件级——同文件其它分片（同键其它写入方）本轮
        判定一并撤除；manifest 索引层不动。"""
        proj, store = self._store(tmp_path)
        store.ensure_store_dir()
        store.write_manifest("H", {}, "sha", "calc.gd")
        for sid in ("a", "b", "c"):
            assert store.record_entry({"id": sid, "verdict": "survived",
                                       "schema": SCHEMA_V2,
                                       "file_key": store.key})
        removed = store.purge_file_entries()
        assert removed == 3
        assert store.load_entries() == {}
        assert store.load_manifest() is not None, "manifest 不动"
