"""§SPEC-058（SEE-1659；B08-3a 账本切源 (b) 改钉）：

`.qa-cache/.gitignore` 的原生单源所有者是 `gutexec.workspace.ensure_qa_cache_ignored`
（原生续新与槽池写前统一调用）。旧版「地图文件写入顺带吞 OSError、非 `*` 不改写」
是依附旧 attribution-map.json 装填链的历史契约；原生单源对非 `*` 自忽略内容执行
覆写（防槽池文件泄漏进目标仓 git status）并对写失败 fail-loud 抛 SlotProvisionError。
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from godot_qa_toolkit.gutexec.workspace import (
    SlotProvisionError,
    ensure_qa_cache_ignored,
)
from tests.unit.map_contract_fixtures import _make_project


def _git_sandbox_env() -> dict:
    env = dict(os.environ)
    env["GIT_CONFIG_GLOBAL"] = "/dev/null"
    env["GIT_CONFIG_SYSTEM"] = "/dev/null"
    return env


def _git_init(proj: Path) -> None:
    subprocess.run(["git", "init", "-q", str(proj)], check=True,
                   capture_output=True, timeout=30, env=_git_sandbox_env())


def _porcelain(proj: Path) -> list[str]:
    r = subprocess.run(
        ["git", "-C", str(proj), "status", "--porcelain"],
        check=True, capture_output=True, text=True, timeout=30,
        env=_git_sandbox_env())
    return r.stdout.splitlines()


def test_spec058_first_map_write_creates_self_ignore(tmp_path, monkeypatch):
    """判据 1：首次原生建槽/账本目录准备后 `.qa-cache/.gitignore` 为 `*`，
    git status 不显示 `.qa-cache/`（含其它未跟踪文件在场自检）。"""
    proj = _make_project(tmp_path)
    _git_init(proj)
    ret = ensure_qa_cache_ignored(str(proj))
    assert ret == proj / ".qa-cache"
    gi = proj / ".qa-cache" / ".gitignore"
    assert gi.is_file(), "第一次准备后必须补自含忽略文件"
    assert gi.read_text(encoding="utf-8").strip() == "*"
    lines = _porcelain(proj)
    qa = [ln for ln in lines if ".qa-cache" in ln]
    assert qa == [], f"git status 不得显示 .qa-cache/: {qa}"
    assert any(not ln.endswith(".qa-cache/") for ln in lines), lines


def test_spec058_existing_gitignore_left_untouched(tmp_path, monkeypatch):
    """判据 2（原生所有者契约）：既有非 `*` 忽略文件按防池泄漏契约覆写为 `*`
    （函数名保留；原历史语义为不改写，原生槽池契约取代并保证不污染 git）。"""
    proj = _make_project(tmp_path)
    cache = proj / ".qa-cache"
    cache.mkdir(parents=True)
    (cache / ".gitignore").write_text("!.keep\n", encoding="utf-8")
    _git_init(proj)
    ensure_qa_cache_ignored(str(proj))
    assert (cache / ".gitignore").read_text(encoding="utf-8").strip() == "*"
    (cache / "pool_slot_marker.tmp").write_text("x", encoding="utf-8")
    lines = _porcelain(proj)
    assert not any(".qa-cache" in ln for ln in lines), lines


def test_spec058_gitignore_write_failure_keeps_map_write(
        tmp_path, monkeypatch):
    """判据 3（原生 fail-loud 契约）：`.gitignore` 写失败抛 SlotProvisionError
    且链上保留原 OSError（不静默污染仓 git 状态），非 `.gitignore` 写不受拦。"""
    proj = _make_project(tmp_path)
    orig_write_text = Path.write_text

    def deny_gitignore_write(self, *a, **k):
        if self.name == ".gitignore":
            raise OSError(13, "permission denied (probe)")
        return orig_write_text(self, *a, **k)

    monkeypatch.setattr(Path, "write_text", deny_gitignore_write)
    with pytest.raises(SlotProvisionError, match="cannot self-ignore .qa-cache") as ei:
        ensure_qa_cache_ignored(str(proj))
    assert isinstance(ei.value.__cause__, OSError), ei.value.__cause__
    (proj / "other.txt").write_text("ok", encoding="utf-8")
    assert (proj / "other.txt").read_text(encoding="utf-8") == "ok"


def test_spec058_increment_map_write_creates_self_ignore(
        tmp_path, monkeypatch):
    """判据 1（增量/既有目录）：已有 `.qa-cache` 子内容但缺 `.gitignore` 时，
    补齐自含忽略文件且重复调用幂等。"""
    proj = _make_project(tmp_path)
    cache = proj / ".qa-cache"
    (cache / "ledger-v1").mkdir(parents=True)
    (cache / "ledger-v1" / "heads.json").write_text("{}", encoding="utf-8")
    _git_init(proj)
    ensure_qa_cache_ignored(str(proj))
    ensure_qa_cache_ignored(str(proj))
    gi = cache / ".gitignore"
    assert gi.is_file()
    assert gi.read_text(encoding="utf-8").strip() == "*"
    assert (cache / "ledger-v1" / "heads.json").is_file()
    assert not any(".qa-cache" in ln for ln in _porcelain(proj))
