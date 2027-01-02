"""SEE-1825 实现批 C：洁净面检查增量缓存判别单测。

钉住（停点 A 放行约束 4）：异常中断与外部改动后不得漏检——
- 缓存键为 mtime_ns+size：外部改动必然键变 → 重扫必检出；
- 发现残留不写缓存；缓存缺失/损坏 → 全量重扫；
- 干净复跑跳过已缓存文件内容重读（缓存真实生效）；
- 默认（未设 GQT_FACE_CACHE）走原逐文件全量扫描、不写缓存（D-021：
  KOL 规模计时缓存无实质收益，默认关；显式 ``=1`` 才开启）。
"""
import json
import os
from pathlib import Path

import pytest

from godot_qa_toolkit.coverage.probe import PROBE_PREFIX as MARK
from godot_qa_toolkit.measurement import backup
from godot_qa_toolkit.measurement.errors import MeasurementError


def _seed(tmp_path, n=3):
    root = tmp_path / "proj"
    (root / "systems").mkdir(parents=True)
    for i in range(n):
        (root / "systems" / f"f{i}.gd").write_text(
            f"extends Node\nvar v{i} = {i}\n", encoding="utf-8")
    return root


def _guard(root):
    backup.require_clean_stage_face(
        Path(root), recovered=0, rewrite_face=[], hook_relpaths=(),
        pg_text_fn=None)


def _cache_path(root):
    return Path(root) / ".qa-cache" / "gqt-face-scan-cache.json"


def test_clean_tree_passes_and_writes_cache(tmp_path, monkeypatch):
    monkeypatch.setenv("GQT_FACE_CACHE", "1")
    root = _seed(tmp_path)
    _guard(root)
    assert _cache_path(root).is_file()


def test_residue_after_clean_run_is_caught(tmp_path, monkeypatch):
    monkeypatch.setenv("GQT_FACE_CACHE", "1")
    root = _seed(tmp_path)
    _guard(root)
    (root / "systems" / "new_probe.gd").write_text(
        f"extends Node\n{MARK}\n", encoding="utf-8")
    with pytest.raises(MeasurementError) as ei:
        _guard(root)
    assert "new_probe.gd" in str(ei.value)


def test_external_edit_introducing_residue_is_caught(tmp_path, monkeypatch):
    monkeypatch.setenv("GQT_FACE_CACHE", "1")
    root = _seed(tmp_path)
    _guard(root)
    p = root / "systems" / "f1.gd"
    p.write_text(p.read_text(encoding="utf-8") + f"\n{MARK}\n", encoding="utf-8")
    with pytest.raises(MeasurementError) as ei:
        _guard(root)
    assert "f1.gd" in str(ei.value)


def test_corrupt_cache_full_rescan(tmp_path, monkeypatch):
    monkeypatch.setenv("GQT_FACE_CACHE", "1")
    root = _seed(tmp_path)
    _guard(root)
    _cache_path(root).write_text("{not json", encoding="utf-8")
    _guard(root)
    assert json.loads(_cache_path(root).read_text(encoding="utf-8"))


def test_residue_first_run_writes_no_cache(tmp_path, monkeypatch):
    monkeypatch.setenv("GQT_FACE_CACHE", "1")
    root = _seed(tmp_path)
    (root / "systems" / "dirty.gd").write_text(f"extends Node\n{MARK}\n",
                                               encoding="utf-8")
    with pytest.raises(MeasurementError):
        _guard(root)
    assert not _cache_path(root).exists()


def test_cached_files_not_reread(tmp_path, monkeypatch):
    monkeypatch.setenv("GQT_FACE_CACHE", "1")
    root = _seed(tmp_path)
    _guard(root)
    real_read = Path.read_bytes
    reads = []

    def counting(self):
        reads.append(str(self))
        return real_read(self)

    monkeypatch.setattr(Path, "read_bytes", counting)
    _guard(root)
    assert reads == []


def test_env_disable_switch_walks_legacy_path(tmp_path, monkeypatch):
    monkeypatch.setenv("GQT_FACE_CACHE", "0")
    root = _seed(tmp_path)
    _guard(root)
    assert not _cache_path(root).exists()


def test_default_off_no_cache_when_env_unset(tmp_path, monkeypatch):
    """D-021：默认（未设 GQT_FACE_CACHE）走原路径，不写缓存文件。"""
    monkeypatch.delenv("GQT_FACE_CACHE", raising=False)
    root = _seed(tmp_path)
    _guard(root)
    assert not _cache_path(root).exists()


def test_size_change_alone_invalidates(tmp_path, monkeypatch):
    monkeypatch.setenv("GQT_FACE_CACHE", "1")
    root = _seed(tmp_path)
    _guard(root)
    p = root / "systems" / "f2.gd"
    p.write_text(p.read_text(encoding="utf-8") + f"\n# x{MARK}\n",
                 encoding="utf-8")
    with pytest.raises(MeasurementError):
        _guard(root)


def test_cache_on_and_off_same_verdict_dirty(tmp_path, monkeypatch):
    """§SPEC-076⑥ 差分判别：同一批文件在缓存开、关两条路径下对残留给出
    相同结论（具名同一文件）。"""
    root = _seed(tmp_path)
    (root / "systems" / "dirty.gd").write_text(f"extends Node\n{MARK}\n",
                                               encoding="utf-8")
    monkeypatch.setenv("GQT_FACE_CACHE", "1")
    with pytest.raises(MeasurementError) as on_err:
        _guard(root)
    monkeypatch.setenv("GQT_FACE_CACHE", "0")
    with pytest.raises(MeasurementError) as off_err:
        _guard(root)
    assert "dirty.gd" in str(on_err.value)
    assert "dirty.gd" in str(off_err.value)


def test_cache_on_and_off_same_verdict_clean(tmp_path, monkeypatch):
    root = _seed(tmp_path)
    monkeypatch.setenv("GQT_FACE_CACHE", "1")
    _guard(root)
    monkeypatch.delenv("GQT_FACE_CACHE", raising=False)
    _guard(root)
    monkeypatch.setenv("GQT_FACE_CACHE", "0")
    _guard(root)
