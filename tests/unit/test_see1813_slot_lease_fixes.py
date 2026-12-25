"""SEE-1813 Code Review 返修：DEF-12 / DEF-13 / DEF-14 判别用例。

- DEF-12：每轮 XDG 落槽内本轮专属子目录（``runs/<run_uuid>``）；清理
  只删本轮注册的子目录，另一持有者写入的文件不得被删；租约内可清
  历史轮遗留（``purge_slot_runs``）。
- DEF-13：``acquire_synced_exec_slot`` 把 ``sync_slot_tree`` 披露原样
  上报（arms 分片结果 ``shadow_disclosure`` 的来源）。
- DEF-14：等槽超时与槽同步失败转具名/领域出口——建图分片腿出
  ``gqt_status="gate_wait_timeout"`` 具名状态；增量 gut 腿转
  ``MeasurementError``、gherkin 腿转 ``GherkinRunError``。
"""

from __future__ import annotations

import json
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest

from godot_qa_toolkit.gutexec import exec_slot
from godot_qa_toolkit.gutexec.engine import GateWaitTimeoutError
from godot_qa_toolkit.measurement import arms, increment_runner
from godot_qa_toolkit.measurement.errors import MeasurementError
from godot_qa_toolkit.gherkin.run import GherkinRunError

from tests.unit.test_see1794_ledger_reconcile import _proj as _rproj


def _fake_slot(tmp_path: Path) -> Path:
    slot = tmp_path / "slots" / "slot-0"
    (slot / ".qa-exec-env").mkdir(parents=True, exist_ok=True)
    (slot / exec_slot.SLOT_MARK).write_text(
        json.dumps({"real_root": str(tmp_path), "group": "arms",
                    "index": 0}), encoding="utf-8")
    return slot


# ─────────────── DEF-12 ───────────────


def test_rep_env_slot_xdg_is_per_run_subdir(tmp_path):
    slot = _fake_slot(tmp_path)
    env1, xdg1 = exec_slot.rep_env_for(slot, "uuid-one", 0, 0)
    env2, xdg2 = exec_slot.rep_env_for(slot, "uuid-two", 0, 0)
    assert xdg1 != xdg2, "每轮 XDG 必须是本轮专属子目录"
    runs = (slot / ".qa-exec-env" / "runs").resolve()
    assert Path(xdg1).resolve().parent == runs
    assert Path(xdg2).resolve().parent == runs
    assert env1["XDG_DATA_HOME"] == xdg1
    assert Path(xdg1).is_dir() and Path(xdg2).is_dir()


def test_cleanup_xdg_homes_spares_other_holder_files(tmp_path):
    """前一进程登记并释放后，另一持有者在同一槽 XDG 下放的文件——前者
    的清理不得动它（去掉 per-run 子目录修复即红：两轮共用固定目录）。"""
    slot = _fake_slot(tmp_path)
    _, xdg1 = exec_slot.rep_env_for(slot, "uuid-one", 0, 0)
    _, xdg2 = exec_slot.rep_env_for(slot, "uuid-two", 0, 0)
    other_sink = Path(xdg2) / "godot" / "app_userdata" / "proj" / "sink.txt"
    other_sink.parent.mkdir(parents=True, exist_ok=True)
    other_sink.write_text("hits", encoding="utf-8")
    Path(xdg1, "godot", "app_userdata", "proj").mkdir(
        parents=True, exist_ok=True)
    Path(xdg1, "godot", "app_userdata", "proj", "sink.txt").write_text(
        "mine", encoding="utf-8")
    arms.cleanup_xdg_homes([xdg1], "test xdg")
    assert other_sink.is_file(), "另一持有者的 sink 不得被本轮清理删除"


def test_purge_slot_runs_clears_stale_leftovers(tmp_path):
    """持有租约后清历史轮遗留子目录；共享 env 锚（home/tmp）不动。"""
    slot = _fake_slot(tmp_path)
    stale = slot / ".qa-exec-env" / "runs" / "dead-uuid"
    (stale / "godot" / "app_userdata" / "p").mkdir(parents=True,
                                                   exist_ok=True)
    (stale / "godot" / "app_userdata" / "p" / "old.txt").write_text(
        "old", encoding="utf-8")
    keep = slot / ".qa-exec-env" / "home" / "keep.txt"
    keep.parent.mkdir(parents=True, exist_ok=True)
    keep.write_text("anchor", encoding="utf-8")
    exec_slot.purge_slot_runs(slot)
    assert not stale.exists(), "历史轮遗留子目录应在租约内清除"
    assert keep.is_file(), "共享 env 锚（home/tmp）不在清理面"


# ─────────────── DEF-13 ───────────────


def test_acquire_synced_exec_slot_reports_sync_disclosure(tmp_path,
                                                           monkeypatch):
    proj = tmp_path / "proj"
    (proj / "src").mkdir(parents=True, exist_ok=True)
    (proj / "src" / "calc.gd").write_text("extends Node\n", encoding="utf-8")
    (proj / "project.godot").write_text("config_version=5\n",
                                        encoding="utf-8")
    disclosure = {"copied": 3, "skipped": 0, "removed": 0, "deleted": 0,
                  "symlinks_dereferenced": 2, "dangling_links_removed": 1}
    seen = {}

    def fake_sync(source_root, slot_root, manifest_path=None):
        seen["source"] = str(source_root)
        seen["slot"] = str(slot_root)
        return dict(disclosure)

    monkeypatch.setattr(exec_slot, "sync_slot_tree", fake_sync)
    with exec_slot.acquire_synced_exec_slot(str(proj)) as (slot, got):
        assert got == disclosure, "同步披露必须原样上报（DEF-13）"
        assert seen["slot"] == str(slot.root)
        assert seen["source"] == str(proj)


def test_acquire_synced_exec_slot_propagates_sync_error(tmp_path,
                                                        monkeypatch):
    proj = tmp_path / "proj"
    proj.mkdir()
    from godot_qa_toolkit.gutexec.exec_slot import SlotSyncError

    def bad_sync(source_root, slot_root, manifest_path=None):
        raise SlotSyncError("dangling link in read-only dir")

    monkeypatch.setattr(exec_slot, "sync_slot_tree", bad_sync)
    with pytest.raises(SlotSyncError):
        with exec_slot.acquire_synced_exec_slot(str(proj)):
            pass


# ─────────────── DEF-14（建图分片腿：具名状态） ───────────────


def test_run_shard_leg_gate_wait_timeout_becomes_named_status(
        tmp_path, monkeypatch):
    proj = tmp_path / "proj"
    proj.mkdir()

    def raise_wait(project_root, *, group="map-gut_full",
                   pool_size_override=None, wait_timeout_s=None):
        raise GateWaitTimeoutError("exec slot wait exceeded 600s",
                                   cap_s=600.0, source="test")

    monkeypatch.setattr(exec_slot, "acquire_exec_slot", raise_wait)
    plan = {"args": ["-gdir=res://tests"]}
    r = arms.run_shard_leg(
        (0, plan), name="gut_full", plans=[plan], root=proj,
        run_uuid="u1", reps=1, timeout_s=10, adaptive_reps=False,
        prev_union=frozenset(), sink_by_rel={}, manifest_by_rel={},
        shadow_instrument=False, inst_by_rel={}, shadow_hook_files=[],
        shard_log_dir=None, xdg_homes=[])
    assert len(r["reps"]) == 1
    rep = r["reps"][0]
    assert rep["gqt_status"] == "gate_wait_timeout", \
        "DEF-14：等槽超时须走与等闸超时同一条具名状态"
    assert rep["rc"] is None and rep["timed_out"] is False


def test_run_shard_leg_sync_error_raises_measurement_error(
        tmp_path, monkeypatch):
    from godot_qa_toolkit.gutexec.exec_slot import SlotSyncError

    proj = tmp_path / "proj"
    proj.mkdir()

    def fake_sync(source_root, slot_root, manifest_path=None):
        raise SlotSyncError("dangling link")

    def ok_acquire(project_root, *, group="map-gut_full",
                   pool_size_override=None, wait_timeout_s=None):
        slot = tmp_path / "slot-x"
        slot.mkdir(exist_ok=True)
        return nullcontext(SimpleNamespace(root=slot, group=group, index=0,
                                           project_root=project_root,
                                           lease_fd=None))

    monkeypatch.setattr(exec_slot, "acquire_exec_slot", ok_acquire)
    monkeypatch.setattr(exec_slot, "sync_slot_tree", fake_sync)
    plan = {"args": ["-gdir=res://tests"]}
    with pytest.raises(MeasurementError):
        arms.run_shard_leg(
            (0, plan), name="gut_full", plans=[plan], root=proj,
            run_uuid="u1", reps=0, timeout_s=10, adaptive_reps=False,
            prev_union=frozenset(), sink_by_rel={}, manifest_by_rel={},
            shadow_instrument=False, inst_by_rel={}, shadow_hook_files=[],
            shard_log_dir=None, xdg_homes=[])


def test_run_shard_leg_shadow_disclosure_wired(tmp_path):
    """DEF-13 接线判别：``sync_slot_tree`` 的真实披露进分片结果
    ``shadow_disclosure``（去掉接线即红：恒为空 dict）。"""
    proj = tmp_path / "proj"
    (proj / "src").mkdir(parents=True, exist_ok=True)
    (proj / "src" / "calc.gd").write_text("extends Node\n",
                                          encoding="utf-8")
    link = proj / "src" / "linked.gd"
    link.symlink_to(proj / "src" / "calc.gd")
    plan = {"args": ["-gdir=res://tests"]}
    r = arms.run_shard_leg(
        (0, plan), name="gut_full", plans=[plan], root=proj,
        run_uuid="u1", reps=0, timeout_s=10, adaptive_reps=False,
        prev_union=frozenset(), sink_by_rel={}, manifest_by_rel={},
        shadow_instrument=False, inst_by_rel={}, shadow_hook_files=[],
        shard_log_dir=None, xdg_homes=[])
    assert r["shadow_disclosure"]["symlinks_dereferenced"] >= 1, \
        "DEF-13：sync 披露（symlink 解引用计数）必须接入分片结果"


# ─────────────── DEF-14（增量两腿：领域错误） ───────────────


def test_increment_gut_leg_slot_errors_become_measurement_error(
        tmp_path, monkeypatch):
    from tests.unit.test_see1794_ledger_projection import _proj

    proj = _proj(tmp_path)

    def raise_wait(project_root, *, group="incr-gut",
                   pool_size_override=None, wait_timeout_s=None):
        raise GateWaitTimeoutError("exec slot wait exceeded 600s",
                                   cap_s=600.0, source="test")

    monkeypatch.setattr(exec_slot, "acquire_exec_slot", raise_wait)
    with pytest.raises(MeasurementError) as ei:
        increment_runner.execute_rerun_scripts(
            proj, ["res://tests"], ["test_a.gd"], 10, {}, False, "u1")
    assert "gate_wait_timeout" in str(ei.value)

    def ok_acquire(project_root, *, group="incr-gut",
                   pool_size_override=None, wait_timeout_s=None):
        slot = tmp_path / "slot-incr"
        slot.mkdir(exist_ok=True)
        return nullcontext(SimpleNamespace(root=slot, group=group, index=0,
                                           project_root=project_root,
                                           lease_fd=None))

    from godot_qa_toolkit.gutexec.exec_slot import SlotSyncError

    def bad_sync(source_root, slot_root, manifest_path=None):
        raise SlotSyncError("boom")

    monkeypatch.setattr(exec_slot, "acquire_exec_slot", ok_acquire)
    monkeypatch.setattr(exec_slot, "sync_slot_tree", bad_sync)
    with pytest.raises(MeasurementError):
        increment_runner.execute_rerun_scripts(
            proj, ["res://tests"], ["test_a.gd"], 10, {}, False, "u1")


def test_increment_gherkin_leg_slot_errors_become_gherkin_run_error(
        tmp_path, monkeypatch):
    """gherkin 腿既有领域错误＝`GherkinRunError`（腿调用方
    `except (GherkinRunError, SuiteError, AddonError, MeasurementError)`
    具名收口）。直测 `_gherkin_leg_execute` 的公开驱动面不可行（私有），
    这里按腿入口 `run_gherkin_increment_leg` 的编译前置依赖注入槽错误：
    令 acquire 抛等槽超时/同步失败，断言腿以 `GherkinRunError` 出。"""
    from godot_qa_toolkit.gutexec.exec_slot import SlotSyncError
    from tests.unit.test_see1794_ledger_reconcile import _proj as _rproj

    for exc in (GateWaitTimeoutError("slot wait", cap_s=600.0,
                                     source="test"),
                SlotSyncError("boom")):
        sub = tmp_path / f"gh-{type(exc).__name__}"
        sub.mkdir(parents=True, exist_ok=True)
        proj = _rproj(sub)
        # 编译前置要求 GUT runner 文件在场；本测例在 acquire 即抛、
        # 不真跑 GUT——桩文件只满足存在性检查。
        gut_dir = proj / "addons" / "gut"
        gut_dir.mkdir(parents=True, exist_ok=True)
        (gut_dir / "gut_cmdln.gd").write_text("# stub runner\n",
                                              encoding="utf-8")
        (proj / "tests" / "unit" / "test_b.gd").unlink(missing_ok=True)

        def raise_slot(project_root, *, group="incr-gherkin",
                       pool_size_override=None, wait_timeout_s=None,
                       _exc=exc):
            raise _exc

        monkeypatch.setattr(exec_slot, "acquire_exec_slot", raise_slot)
        with pytest.raises(GherkinRunError):
            increment_runner.run_gherkin_increment_leg(
                proj, ["demo"], {}, {}, False, "u-gh", 30)
