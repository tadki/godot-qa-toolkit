"""SEE-1769 §SPEC-001：`measure diagnose` 的插桩写入/恢复必须与普通测量、
增量续新和建图共用 `<project_root>/.qa-cache/probe-rw.lock`。

判据（J-001）：
- 用真实子进程 flock 占住 `probe-rw.lock`；占锁期间 `run_measurement_diagnose`
  零插桩写入、零备份记录、零引擎拉起，锁释放后才进入插桩段。
- 在途任务的备份记录不被后到 diagnose 当残留恢复；持有者死亡（SIGKILL，
  flock 由内核释放）后遗留插桩由下一次 diagnose 入口恢复，源树逐字节还原。
"""


from __future__ import annotations

import json
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from godot_qa_toolkit.measurement import diagnose
from godot_qa_toolkit.measurement.backup import (
    PROBE_RESIDUE_MARK,
    _backup_base,
)

TARGET_SRC = """extends RefCounted


func work(n: int) -> int:
\tvar acc = 0
\tfor i in range(n):
\t\tacc += i
\treturn acc
"""

FEATURE = (
    "Feature: F\n  Scenario Outline: s\n    Then hp is <left>\n"
    "    # types: <hp>:int, <left>:numeric\n    Examples:\n"
    "      | hp | left |\n      | 10 | 7    |\n"
)

GUT_OUTPUT = (
    "res://tests/unit/test_game.gd\n* test_ok\n[Passed]\n"
    "Totals\n------\nTests 1\nPassing Tests 1\n"
)


class _FakeCompleted:
    returncode = 0
    stdout = GUT_OUTPUT
    stderr = ""
    gqt_status = None


def _make_project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    (root / "addons" / "gut").mkdir(parents=True)
    (root / "addons" / "gut" / "gut_cmdln.gd").write_text(
        "# gut\n", encoding="utf-8")
    (root / "project.godot").write_text(
        'config_version=5\n[application]\nconfig/name="diag"\n',
        encoding="utf-8")
    (root / ".gutconfig.json").write_text(json.dumps(
        {"dirs": ["res://tests/"], "include_subdirs": True,
         "prefix": "test_"}), encoding="utf-8")
    (root / "tests" / "unit").mkdir(parents=True)
    (root / "tests" / "unit" / "test_game.gd").write_text(
        "extends GutTest\nfunc test_ok() -> void:\n\tassert_true(true)\n",
        encoding="utf-8")
    feats = root / "addons" / "gqt_gherkin" / "features"
    feats.mkdir(parents=True)
    (feats / "demo.feature").write_text(FEATURE, encoding="utf-8")
    (root / "src_game").mkdir()
    (root / "src_game" / "cell.gd").write_text(TARGET_SRC, encoding="utf-8")
    from tests.unit.gherkin_fixtures import ensure_addon_metadata

    ensure_addon_metadata(root)
    return root


@pytest.fixture
def project(tmp_path: Path) -> Path:
    return _make_project(tmp_path)


def _recipe(project: Path) -> dict:
    from godot_qa_toolkit.measurement.recipe import build_recipe

    recipe, error = build_recipe(project)
    assert error is None, error
    return recipe


def _targets(project: Path) -> list[str]:
    return sorted(str(p) for p in (project / "src_game").glob("*.gd"))


def _install_fake_gut(monkeypatch) -> list:
    calls: list = []

    def _fake(root, gut_args, timeout_s):
        calls.append((str(root), list(gut_args)))
        return _FakeCompleted(), 0.01

    monkeypatch.setattr(diagnose, "_run_one_gut", _fake)
    return calls


def _start_lock_holder(lock_path: Path) -> subprocess.Popen:
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    code = (
        "import fcntl, sys\n"
        "f = open(sys.argv[1], 'a+')\n"
        "fcntl.flock(f.fileno(), fcntl.LOCK_EX)\n"
        "print('HELD', flush=True)\n"
        "sys.stdin.readline()\n"
        "fcntl.flock(f.fileno(), fcntl.LOCK_UN)\n"
    )
    holder = subprocess.Popen(
        [sys.executable, "-c", code, str(lock_path)],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    assert holder.stdout is not None
    assert holder.stdout.readline().strip() == "HELD"
    return holder


def _release_lock_holder(holder: subprocess.Popen) -> None:
    assert holder.stdin is not None
    holder.stdin.write("release\n")
    holder.stdin.flush()
    holder.wait(timeout=30)


def _snapshot(root: Path) -> dict[Path, bytes]:
    return {p: p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


class _DiagnoseRun:
    def __init__(self, project: Path, recipe: dict, progress: Path):
        self.project = project
        self.recipe = recipe
        self.progress = progress
        self.result: dict = {}
        self.done = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        try:
            self.result["report"] = diagnose.run_measurement_diagnose(
                self.project, _targets(self.project), self.recipe, ["demo"],
                timeout_s=60, progress_out=str(self.progress))
        except BaseException as exc:  # noqa: BLE001 — 测试线程记录原始异常
            self.result["error"] = exc
        finally:
            self.done.set()

    def start(self) -> "_DiagnoseRun":
        self._thread.start()
        return self

    def join(self, timeout: float = 30.0) -> None:
        self._thread.join(timeout)
        assert not self._thread.is_alive(), "diagnose thread did not finish"


def _dead_in_flight_state(project: Path) -> tuple[Path, Path, str, str]:
    """写入一份在途 diagnose 留下的可信备份记录与插桩现场。"""
    cell = project / "src_game" / "cell.gd"
    pg = project / "project.godot"
    flusher = project / "addons" / "gqt_cov_flusher.gd"
    original_pg = pg.read_text(encoding="utf-8")
    cell.write_text(
        TARGET_SRC + f"\tvar _x = {PROBE_RESIDUE_MARK}0()\n",
        encoding="utf-8")
    pg.write_text(original_pg + "[autoload]\nGqtCovFlusher="
                  '"*res://addons/gqt_cov_flusher.gd"\n',
                  encoding="utf-8")
    flusher.write_text("# leftover flusher\n", encoding="utf-8")
    base = _backup_base(project)
    rec = base / "3f1c0a50-4f1c-4e6e-9e5e-111111111111"
    rec.mkdir(mode=0o700)
    (rec / "started.json").write_text(json.dumps({
        "run_uuid": rec.name,
        "project_root": str(project.resolve()),
        "files": {str(cell): TARGET_SRC},
        "project_godot": original_pg,
        "created": [str(flusher)],
    }, ensure_ascii=False), encoding="utf-8")
    return cell, pg, original_pg, TARGET_SRC


def test_diagnose_blocks_until_probe_rw_lock_is_free(
        project: Path, tmp_path: Path, monkeypatch) -> None:
    recipe = _recipe(project)
    calls = _install_fake_gut(monkeypatch)
    lock_path = project / ".qa-cache" / "probe-rw.lock"
    holder = _start_lock_holder(lock_path)
    try:
        before = _snapshot(project)
        run = _DiagnoseRun(project, recipe, tmp_path / "diag.json").start()
        assert not run.done.wait(0.7), (
            "diagnose finished while probe-rw.lock was held by another "
            "process; it must wait for the lock before writing")
        assert calls == [], "engine leg started before probe-rw lock acquired"
        assert _snapshot(project) == before, (
            "diagnose modified the project tree while probe-rw.lock was held")
        assert not list(_backup_base(project).glob("*")), (
            "diagnose created a backup record while probe-rw.lock was held")
        assert not run.progress.exists(), (
            "diagnose wrote progress while probe-rw.lock was held")
        _release_lock_holder(holder)
        run.join()
        assert "error" not in run.result, run.result.get("error")
        assert calls, "diagnose must run after the lock is released"
        report = run.result["report"]
        assert report["ok"] is True
        assert report["features"][0]["instrumented"]["hit_files"] == 0
    finally:
        if holder.poll() is None:
            holder.kill()
            holder.wait()


def test_in_flight_backup_not_restored_until_holder_dies_then_recovered(
        project: Path, tmp_path: Path, monkeypatch) -> None:
    recipe = _recipe(project)
    calls = _install_fake_gut(monkeypatch)
    lock_path = project / ".qa-cache" / "probe-rw.lock"
    holder = _start_lock_holder(lock_path)
    cell, pg, original_pg, original_cell = _dead_in_flight_state(project)
    rec_dir = next(iter(_backup_base(project).iterdir()))
    try:
        run = _DiagnoseRun(project, recipe, tmp_path / "diag.json").start()
        assert not run.done.wait(0.7), (
            "diagnose finished/restored while the in-flight holder still "
            "held probe-rw.lock")
        assert calls == []
        assert rec_dir.is_dir(), (
            "later diagnose consumed the in-flight backup record while its "
            "holder was alive")
        assert PROBE_RESIDUE_MARK in cell.read_text(encoding="utf-8"), (
            "later diagnose restored the in-flight task's instrumented file")
        assert "GqtCovFlusher" in pg.read_text(encoding="utf-8")
        # 持有者死亡（SIGKILL）：内核释放 flock，下一次 diagnose 才能恢复。
        holder.kill()
        holder.wait(timeout=30)
        run.join()
        assert "error" not in run.result, run.result.get("error")
        assert calls, "diagnose should proceed after the holder died"
        assert cell.read_text(encoding="utf-8") == original_cell
        assert pg.read_text(encoding="utf-8") == original_pg
        assert not (project / "addons" / "gqt_cov_flusher.gd").exists()
        assert not list(_backup_base(project).glob("*")), (
            "stale backup record must be consumed by startup recovery")
        assert run.result["report"]["ok"] is True
    finally:
        if holder.poll() is None:
            holder.kill()
            holder.wait()
