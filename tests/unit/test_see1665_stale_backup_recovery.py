"""SEE-1665 §SPEC-003：被杀后的插桩残留可恢复（B-BUG-005 / R-BUG-1 /
SEE-1660 原 #1 同族统一修）。

契约：
- 备份记录落点在 `<project_root>/.qa-cache/gqt-canonical-backups-<uid>/`
  ——不依赖与被杀进程相同的 TMPDIR / HOME / XDG（跨环境可发现）；
- 私有性与防符号链接校验不回退：per-uid 0700、lstat 拒 symlink、
  O_NOFOLLOW 走廊、非 POSIX fail-loud；
- 启动时先恢复（有可信备份）、后检测残留：仍有插桩残留（探针标识 /
  钩子文件 / project.godot autoload）即具名失败并列出受影响文件，
  绝不带残留继续——检测先于任何重活（有界结论，§SPEC-004 的结构面）；
- `_arm_stage` 的备份目录同样落在新落点（被杀进程的恢复记录在后续
  任意环境下找得到）。

测试自包含：临时目录现场构造，零 Godot。
"""


from __future__ import annotations

import json
import os
import subprocess
import tempfile
from pathlib import Path

import pytest

from godot_qa_toolkit.measurement import orchestrator
from godot_qa_toolkit.measurement.arms import _arm_stage
from godot_qa_toolkit.measurement.backup import (
    MeasurementError,
    _backup_base,
    _recover_stale_backups,
    detect_probe_residue,
    require_no_probe_residue,
)

RESIDUE_MARK = "__qa_cov_probe_"


def _base_for(root: Path) -> Path:
    uid = os.getuid()
    return root / ".qa-cache" / f"gqt-canonical-backups-{uid}"


# ---------- 落点与私有性 ----------

def test_backup_base_is_in_tree_per_uid_private(tmp_path):
    base = _backup_base(tmp_path)
    assert base == _base_for(tmp_path)
    assert base.is_dir()
    st = base.lstat()
    assert st.st_mode & 0o777 == 0o700
    assert st.st_uid == os.getuid()


def test_backup_base_ignores_tempdir_env(tmp_path, monkeypatch):
    """备份根不再取 `tempfile.gettempdir()`——换任何 TMPDIR 后落点不变，
    被杀进程的记录在新环境下仍然可发现。"""
    foreign = tmp_path / "foreign-tmp"
    foreign.mkdir()
    monkeypatch.setenv("TMPDIR", str(foreign))
    monkeypatch.setattr(tempfile, "tempdir", str(foreign))
    base = _backup_base(tmp_path)
    assert base == _base_for(tmp_path)
    assert foreign not in base.parents


def test_backup_base_rejects_symlink_base(tmp_path):
    base = _base_for(tmp_path)
    base.parent.mkdir(parents=True)
    target = tmp_path / "elsewhere"
    target.mkdir()
    base.symlink_to(target)
    with pytest.raises(MeasurementError):
        _backup_base(tmp_path)


def test_backup_base_rejects_symlink_qa_cache(tmp_path):
    cache = tmp_path / ".qa-cache"
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    cache.symlink_to(elsewhere)
    with pytest.raises(MeasurementError):
        _backup_base(tmp_path)


def test_backup_base_rejects_open_mode(tmp_path):
    base = _base_for(tmp_path)
    base.mkdir(parents=True)
    base.chmod(0o755)
    try:
        with pytest.raises(MeasurementError):
            _backup_base(tmp_path)
    finally:
        base.chmod(0o700)


def test_backup_base_no_uid_fails_loud(tmp_path, monkeypatch):
    monkeypatch.delattr(os, "getuid", raising=False)
    with pytest.raises(MeasurementError):
        _backup_base(tmp_path)


# ---------- 跨环境恢复 ----------

def _write_killed_state(root: Path) -> dict:
    """模拟被杀 run 的现场：两个生产文件带探针、钩子残留、pg 原文。"""
    f1 = root / "autoload" / "a.gd"
    f2 = root / "autoload" / "b.gd"
    f1.parent.mkdir(parents=True)
    orig1 = "extends Node\nfunc fire() -> void:\n\tpass\n"
    orig2 = "extends Node\nfunc water() -> void:\n\tpass\n"
    f1.write_text(orig1 + f"\tif {RESIDUE_MARK}0():\n\t\tpass\n",
                  encoding="utf-8")
    f2.write_text(orig2 + f"\tvar _x = {RESIDUE_MARK}1()\n",
                  encoding="utf-8")
    flusher = root / "addons" / "gqt_cov_flusher.gd"
    flusher.parent.mkdir(parents=True, exist_ok=True)
    flusher.write_text("# leftover flusher\n", encoding="utf-8")
    return {
        "files": {str(f1): orig1, str(f2): orig2},
        "created": [str(flusher)],
        "probed": [f1, f2],
        "flusher": flusher,
    }


def _write_backup_record(root: Path, state: dict, pg: str | None) -> Path:
    base = _base_for(root)
    base.mkdir(parents=True, mode=0o700)
    rec_dir = base / "281d6279-c10b-408c-8c4f-35c4643ca1c9"
    rec_dir.mkdir()
    record = {
        "run_uuid": "281d6279-c10b-408c-8c4f-35c4643ca1c9",
        "project_root": str(root.resolve()),
        "files": state["files"],
        "created": state["created"],
    }
    if pg is not None:
        record["project_godot"] = pg
    (rec_dir / "started.json").write_text(
        json.dumps(record, ensure_ascii=False), encoding="utf-8")
    return rec_dir


def test_recovery_restores_killed_run_across_tempdir(tmp_path, monkeypatch):
    """被杀进程的备份记录（落在新落点）在**另一套 TMPDIR**下被下一次
    调用发现并恢复：生产文件回原文、created 删除、记录目录删除、
    返回计数 1。"""
    root = tmp_path / "proj"
    root.mkdir()
    state = _write_killed_state(root)
    rec_dir = _write_backup_record(root, state, pg=None)
    foreign = tmp_path / "another-tmp"
    foreign.mkdir()
    monkeypatch.setenv("TMPDIR", str(foreign))
    monkeypatch.setattr(tempfile, "tempdir", str(foreign))
    restored = _recover_stale_backups(root)
    assert restored == 1
    for orig_path, original in state["files"].items():
        assert Path(orig_path).read_text(encoding="utf-8") == original
        assert RESIDUE_MARK not in Path(orig_path).read_text(
            encoding="utf-8")
    assert not state["flusher"].exists()
    assert not rec_dir.exists()


def test_recovery_skips_record_of_other_project(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    state = _write_killed_state(root)
    base = _base_for(root)
    base.mkdir(parents=True, mode=0o700)
    rec_dir = base / "some-uuid"
    rec_dir.mkdir()
    record = {
        "run_uuid": "some-uuid",
        "project_root": str(tmp_path / "other-project"),
        "files": state["files"],
        "created": state["created"],
    }
    (rec_dir / "started.json").write_text(json.dumps(record),
                                          encoding="utf-8")
    assert _recover_stale_backups(root) == 0
    # 记录不可信 → 不恢复、不删除；残留仍在
    assert RESIDUE_MARK in state["probed"][0].read_text(encoding="utf-8")


def test_recovery_restores_project_godot(tmp_path):
    """diagnose 形态记录（含 project.godot 原文）恢复 pg。"""
    root = tmp_path / "proj"
    root.mkdir()
    state = _write_killed_state(root)
    pg = root / "project.godot"
    pg_orig = "[application]\nconfig/name=\"p\"\n"
    pg.write_text(pg_orig + "[autoload]\nGqtCovFlusher="
                  "\"*res://addons/gqt_cov_flusher.gd\"\n",
                  encoding="utf-8")
    _write_backup_record(root, state, pg=pg_orig)
    assert _recover_stale_backups(root) == 1
    assert pg.read_text(encoding="utf-8") == pg_orig


# ---------- 残留检测（具名失败，不带残留继续） ----------

def test_detect_probe_residue_names_all_findings(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    state = _write_killed_state(root)
    pg = root / "project.godot"
    pg.write_text("[autoload]\nGqtCovFlusher="
                  "\"*res://addons/gqt_cov_flusher.gd\"\n",
                  encoding="utf-8")
    findings = detect_probe_residue(
        root, [str(state["probed"][0]), "res://autoload/b.gd"],
        hook_relpaths=("addons/gqt_cov_flusher.gd",),
        pg_text=pg.read_text(encoding="utf-8"))
    joined = "\n".join(findings)
    assert "autoload/a.gd" in joined
    assert "autoload/b.gd" in joined
    assert "addons/gqt_cov_flusher.gd" in joined
    assert "project.godot" in joined


def test_require_no_probe_residue_raises_named(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    state = _write_killed_state(root)
    with pytest.raises(MeasurementError) as ei:
        require_no_probe_residue(root, [state["probed"][0]],
                                 recovered=0)
    msg = str(ei.value)
    assert "autoload/a.gd" in msg
    assert "residue" in msg.lower()


def test_clean_tree_passes_detection(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    clean = root / "autoload" / "a.gd"
    clean.parent.mkdir(parents=True)
    clean.write_text("extends Node\nfunc fire() -> void:\n\tpass\n",
                     encoding="utf-8")
    require_no_probe_residue(root, [clean], recovered=0)


def test_measure_stage_detection_precedes_prepare(tmp_path, monkeypatch):
    """有界结论的结构面：`_measure_stage` 在构建插桩面（_prepare_targets，
    map-update 空转的发生点）**之前**做残留检测——残留树上具名失败，
    重活零执行。"""
    root = tmp_path / "proj"
    root.mkdir()
    probed = root / "autoload" / "a.gd"
    probed.parent.mkdir(parents=True)
    probed.write_text(f"extends Node\n\t{RESIDUE_MARK}0()\n",
                      encoding="utf-8")
    calls = {"prepare": 0}

    def _fail_prepare(*a, **k):
        calls["prepare"] += 1
        raise AssertionError("_prepare_targets must not run on residue")

    monkeypatch.setattr(orchestrator, "_prepare_targets", _fail_prepare)
    monkeypatch.setattr(orchestrator, "_recover_stale_backups",
                        lambda _root: 0)
    with pytest.raises(MeasurementError) as ei:
        orchestrator._measure_stage(
            root, ["autoload"], "rh", True, False, False, None, None)
    assert calls["prepare"] == 0
    assert "autoload/a.gd" in str(ei.value)


def test_residue_outside_targets_named_refused(tmp_path, monkeypatch):
    """§SPEC-011②（复核退回项 2）：扫描面含项目生产面——无可信备份、
    钩子文件已被清掉，残留只在**非本次目标**的生产文件里时，测量入口
    仍具名失败并列出该文件（绝不放行带残留插桩）。"""
    root = tmp_path / "proj"
    root.mkdir()
    clean_face = root / "autoload" / "a.gd"
    clean_face.parent.mkdir(parents=True)
    clean_face.write_text("extends Node\nfunc fire() -> void:\n\tpass\n",
                          encoding="utf-8")
    polluted = root / "other.gd"
    polluted.write_text(f"extends Node\n\t{RESIDUE_MARK}7()\n",
                        encoding="utf-8")
    # 本次目标 = autoload/（不含 other.gd）；无钩子残留（已被清掉）

    def _fail_prepare(*a, **k):
        raise AssertionError("_prepare_targets must not run on residue")

    monkeypatch.setattr(orchestrator, "_prepare_targets", _fail_prepare)
    monkeypatch.setattr(orchestrator, "_recover_stale_backups",
                        lambda _root: 0)
    with pytest.raises(MeasurementError) as ei:
        orchestrator._measure_stage(
            root, ["autoload"], "rh", True, False, False, None, None)
    assert "other.gd" in str(ei.value)


def test_residue_in_non_production_target_named_refused(
        tmp_path, monkeypatch):
    """§SPEC-011②（复核退回项 2 并集方向）：扫描面 = 生产面 ∪ 本次改写面
    ——残留只在「本次会改写、但不属于生产面」的目标文件里（隐藏目录
    不算生产面）时，测量入口仍具名拒绝；守卫不放过改写面上的残留。"""
    from godot_qa_toolkit.measurement.classify import gd_universe

    root = tmp_path / "proj"
    (root / ".dev").mkdir(parents=True)  # 隐藏目录：通用规则下不算生产面
    target = root / ".dev" / "tool.gd"
    target.write_text(f"extends Node\n\t{RESIDUE_MARK}7()\n",
                      encoding="utf-8")
    assert "res://.dev/tool.gd" not in gd_universe(root)  # 确在生产面之外

    def _fail_prepare(*a, **k):
        raise AssertionError("_prepare_targets must not run on residue")

    monkeypatch.setattr(orchestrator, "_prepare_targets", _fail_prepare)
    monkeypatch.setattr(orchestrator, "_recover_stale_backups",
                        lambda _root: 0)
    with pytest.raises(MeasurementError) as ei:
        orchestrator._measure_stage(
            root, [str(target)], "rh", True, False, False, None, None)
    assert ".dev/tool.gd" in str(ei.value)


# ---------- 臂舞台备份落点 ----------

def test_arm_stage_backup_dir_lives_in_tree(tmp_path):
    """`_arm_stage` 的备份目录落 `<root>/.qa-cache/gqt-canonical-backups-<uid>/`
    ——被杀进程的 started.json 在后续任意环境找得到。"""
    root = tmp_path / "proj"
    (root / "addons" / "gut").mkdir(parents=True)
    (root / "addons" / "gut" / "gut_cmdln.gd").write_text("# gut\n",
                                                         encoding="utf-8")
    (root / "project.godot").write_text("[application]\n",
                                        encoding="utf-8")
    staged = _arm_stage("gut_full", root=root, prepared={}, recipe={
        "gut_face": {"dirs": []}}, test_attribution=False,
        attribution_causal=False, shadow_instrument=False, shard_width=6,
        gherkin=None, gherkin_repeats=1)
    backup_dir = staged["backup_dir"]
    assert backup_dir.parent == _base_for(root)
    assert (backup_dir / "started.json").is_file()
    record = json.loads((backup_dir / "started.json")
                        .read_text(encoding="utf-8"))
    assert record["project_root"] == str(root)


# ---------- 增量腿恢复走廊（§SPEC-011③） ----------

def test_increment_leg_leaves_recoverable_started_record(tmp_path):
    """gut 增量腿的 started 记录与臂同走廊：记录落 per-uid 私有备份根；
    模拟被杀现场（生产文件被改写 + 钩子已写）后，`_recover_stale_backups`
    恢复原文、删除钩子、清记录目录。"""
    from godot_qa_toolkit.measurement import increment_runner

    root = tmp_path / "proj"
    root.mkdir()
    target = root / "autoload" / "a.gd"
    target.parent.mkdir(parents=True)
    original = "extends Node\nfunc fire() -> void:\n\tpass\n"
    target.write_text(original, encoding="utf-8")
    hook_rel = "addons/gqt_cov_flusher.gd"
    started_files = {str(target): original}
    hook_files = [(hook_rel, "# flusher\n")]
    backup_dir = increment_runner._increment_backup_stage(
        root, started_files, hook_files, "incr-uuid-0001")
    assert backup_dir.parent == _base_for(root)
    # 被杀现场：生产文件带探针 + 钩子在场（记录已在盘上）
    target.write_text(original + f"\tif {RESIDUE_MARK}0():\n\t\tpass\n",
                      encoding="utf-8")
    hook_abs = root / hook_rel
    hook_abs.parent.mkdir(parents=True, exist_ok=True)
    hook_abs.write_text("# flusher\n", encoding="utf-8")
    assert _recover_stale_backups(root) == 1
    assert target.read_text(encoding="utf-8") == original
    assert not hook_abs.exists()
    assert not backup_dir.exists()


def test_execute_rerun_scripts_cleans_record_on_success(
        tmp_path, monkeypatch):
    """gut 增量腿成功路径：插桩写入前落 started 记录，finally 恢复原文、
    清钩子、删除记录目录（零残留）。"""
    from godot_qa_toolkit.measurement import increment_runner

    root = tmp_path / "proj"
    root.mkdir()
    target = root / "autoload" / "a.gd"
    target.parent.mkdir(parents=True)
    original = "extends Node\nfunc fire() -> void:\n\tpass\n"
    target.write_text(original, encoding="utf-8")
    templates = {
        "autoload/a.gd": {
            "abs": str(target), "src": original,
            "template": "extends Node\nfunc fire() -> void:\n\tpass\n",
        },
    }
    seen = {"record_on_disk": False}

    def fake_rerun_one(r, name, args_head, timeout_s, xdg):
        base = _base_for(r)
        seen["record_on_disk"] = any(p.is_dir() for p in base.iterdir()) \
            if base.is_dir() else False
        return {"script": name, "rc": 0, "out": "", "error": None}

    monkeypatch.setattr(increment_runner, "_rerun_one", fake_rerun_one)
    results, _xdg = increment_runner.execute_rerun_scripts(
        root, [], ["test_a"], 30, templates, False, "incr-uuid-0002")
    assert results and results[0]["rc"] == 0
    assert seen["record_on_disk"] is True  # GUT 运行期间记录在盘（可恢复）
    assert target.read_text(encoding="utf-8") == original
    base = _base_for(root)
    assert not base.is_dir() or list(base.iterdir()) == []
