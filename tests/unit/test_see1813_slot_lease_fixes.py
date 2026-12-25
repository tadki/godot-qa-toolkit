"""SEE-1813 Code Review 返修判别用例：DEF-12 / DEF-13 / DEF-14 / DEF-15。

- DEF-12：每轮 XDG 落槽内本轮专属子目录（``runs/<run_uuid>``）；清理
  只删本轮注册的子目录，另一持有者写入的文件不得被删。
- DEF-13：``acquire_synced_exec_slot`` 把 ``sync_slot_tree`` 披露原样
  上报。
- DEF-14：等槽超时与槽同步失败转具名/领域出口——增量 gut 腿转
  ``MeasurementError``、gherkin 腿转 ``GherkinRunError``（建图分片腿
  的转译点在私有 ``_run_shard_leg`` 内，无私有名引用的公开判别面不
  存在，归 Revy 定向复验）。
- DEF-15（R5）：per-run 子目录**取租约不清任何遗留**（历史轮残留属
  磁盘面；清理面＝本轮注册项）；判别经公开 ``run_arm`` 驱动。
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

    from godot_qa_toolkit.gutexec.exec_slot import SlotSyncError

    def ok_acquire(project_root, *, group="incr-gut",
                   pool_size_override=None, wait_timeout_s=None):
        slot = tmp_path / "slot-incr"
        slot.mkdir(exist_ok=True)
        return nullcontext(SimpleNamespace(root=slot, group=group, index=0,
                                           project_root=project_root,
                                           lease_fd=None))

    def bad_sync(source_root, slot_root, manifest_path=None):
        raise SlotSyncError("boom")

    monkeypatch.setattr(exec_slot, "acquire_exec_slot", ok_acquire)
    monkeypatch.setattr(exec_slot, "sync_slot_tree", bad_sync)
    with pytest.raises(MeasurementError):
        increment_runner.execute_rerun_scripts(
            proj, ["res://tests"], ["test_a.gd"], 10, {}, False, "u1")


def test_increment_gherkin_leg_slot_errors_become_gherkin_run_error(
        tmp_path, monkeypatch):
    """gherkin 腿既用领域错误＝`GherkinRunError`（腿调用方
    `except (GherkinRunError, SuiteError, AddonError, MeasurementError)`
    具名收口）。经腿公开入口注入槽错误：令 acquire 抛等槽超时/同步
    失败，断言腿以 `GherkinRunError` 出。"""
    from godot_qa_toolkit.gutexec.exec_slot import SlotSyncError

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


# ─────────────── DEF-15（R5：取租约不清任何遗留） ───────────────


def test_same_run_slot_reuse_keeps_other_shard_sink(tmp_path, monkeypatch):
    """DEF-15 判别一（同任务内）：槽池＝1、两个分片复用同一槽——前一个
    分片写入的 sink 文件在后一个分片拉起那一刻必须仍在（per-run 子目录
    ``runs/<run_uuid>`` 谁都不能删）；否则前分片的覆盖数据丢失。"""
    import re as _re
    import subprocess as _sp

    from godot_qa_toolkit.measurement import shadowio
    from tests.unit.test_see1794_ledger_isolation import (
        _leg_prepared,
        _leg_proj,
    )

    proj = _leg_proj(tmp_path)
    seen: list = []
    pid_counter = [0]

    def fake_spawn(argv, capture_output=False, text=False, timeout=None,
                   cwd=None, env=None):
        pid_counter[0] += 1
        pid = pid_counter[0]
        cwd_path = Path(cwd) if cwd else Path.cwd()
        slot_name = cwd_path.name
        xdg = (env or {}).get("XDG_DATA_HOME") or ""
        if xdg:
            sink_dir = Path(xdg) / "godot" / "app_userdata" / "proj"
            sink_dir.mkdir(parents=True, exist_ok=True)
            prior = sorted(p.name for p in sink_dir.glob(
                "qa-coverage-hits-*"))
            own = sink_dir / f"qa-coverage-hits-pid{pid}-0.txt"
            own.write_text("0\n", encoding="utf-8")
        else:
            prior = []
            own = None
        seen.append({"slot": slot_name,
                     "own_sink": own.name if own else None,
                     "prior_sink_count": len(prior)})
        return _sp.CompletedProcess(argv, 0, stdout="", stderr="")

    monkeypatch.setattr(shadowio, "spawn_godot", fake_spawn)
    monkeypatch.setenv("GQT_GLOBAL_GODOT_SLOTS", "1")  # 槽池＝1：分片复用同槽
    (proj / "tests" / "extra").mkdir(parents=True, exist_ok=True)
    (proj / "tests" / "extra" / "test_x.gd").write_text(
        "extends GutTest\nfunc test_x() -> void:\n\tpass\n",
        encoding="utf-8")
    prepared = _leg_prepared(proj)
    recipe = {"gut_face": {"dirs": ["res://tests/unit",
                                    "res://tests/extra"]}}
    result = arms.run_arm(
        "gut_full", root=proj, prepared=dict(prepared), recipe=recipe,
        test_attribution=True, shadow_instrument=False, shard_width=2,
        timeout_s=30)
    assert len(seen) == 2, f"两个分片各拉起一次：{seen}"
    assert seen[0]["slot"] == seen[1]["slot"], "槽池＝1：两分片复用同槽"
    assert seen[0]["prior_sink_count"] == 0
    # DEF-15 核心：后一分片拉起时，前一分片的 sink 仍在（未被清）
    assert seen[1]["prior_sink_count"] >= 1, (
        f"DEF-15：后分片拉起时前分片 sink 被删：{seen}")
    _ = result  # run_arm 返回值不参与判别


def test_new_holder_does_not_delete_previous_run_dir(tmp_path, monkeypatch):
    """DEF-15 判别二（跨持有者）：上一个持有者刚写的 per-run 目录——
    新持有者取槽后不得删除（取租约路径不清任何遗留）。"""
    slot = _fake_slot(tmp_path)
    prev = slot / ".qa-exec-env" / "runs" / "prev-uuid"
    (prev / "godot" / "app_userdata" / "proj").mkdir(parents=True,
                                                     exist_ok=True)
    keep = prev / "godot" / "app_userdata" / "proj" / "sink.txt"
    keep.write_text("fresh data awaiting readback", encoding="utf-8")

    proj = tmp_path / "proj"
    proj.mkdir(parents=True, exist_ok=True)
    (proj / "project.godot").write_text("config_version=5\n",
                                        encoding="utf-8")
    with exec_slot.acquire_synced_exec_slot(str(proj), group="arms"):
        # 新持有者取槽（同步无源可同步）——不做任何清除
        pass
    assert keep.is_file(), "DEF-15：新持有者取槽不得删上一持有者的目录"
