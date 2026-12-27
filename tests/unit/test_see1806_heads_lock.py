"""SEE-1806 批 1 §SPEC-010：``_heads_lock`` 非锁竞争 IO 错误立即上抛。

``EACCES``/``EAGAIN``（含 ``EWOULDBLOCK``）仍轮询至超时；``EIO`` 等其余
``OSError`` 原样立即上抛，不空等超时；超时契约仍为
``MapLockWaitTimeoutError``。测试只用公开名打桩（``fcntl.flock``）。
"""

from __future__ import annotations

import errno
import fcntl
import time
from pathlib import Path

import pytest

from godot_qa_toolkit.attrmap import ledger_store as ls
from godot_qa_toolkit.map_errors import MapLockWaitTimeoutError


def _root(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    root.mkdir()
    return root


class TestSpec010HeadsLock:

    def test_non_contention_io_error_raises_immediately(
            self, tmp_path, monkeypatch):
        root = _root(tmp_path)

        def _flock(fd, operation):
            if operation & fcntl.LOCK_NB:
                raise OSError(errno.EIO, "simulated I/O error")
            return None

        monkeypatch.setattr(fcntl, "flock", _flock)
        start = time.monotonic()
        with pytest.raises(OSError) as caught:
            ls.merge_heads(str(root), {"target_files": ["a.gd"]},
                           timeout_s=2.0)
        elapsed = time.monotonic() - start
        assert not isinstance(caught.value, MapLockWaitTimeoutError)
        assert caught.value.errno == errno.EIO
        assert elapsed < 1.0, elapsed

    @pytest.mark.parametrize("err", [errno.EACCES, errno.EAGAIN])
    def test_contention_errnos_still_poll(self, tmp_path, monkeypatch,
                                          err):
        root = _root(tmp_path)
        attempts = {"lock": 0}

        def _flock(fd, operation):
            if not (operation & fcntl.LOCK_NB):
                return None
            attempts["lock"] += 1
            if attempts["lock"] == 1:
                raise OSError(err, "lock contended")
            return None

        monkeypatch.setattr(fcntl, "flock", _flock)
        heads = ls.merge_heads(str(root), {"target_files": ["a.gd"]},
                               timeout_s=1.0)
        assert attempts["lock"] == 2
        assert heads["target_files"] == ["a.gd"]

    def test_timeout_contract_unchanged(self, tmp_path, monkeypatch):
        root = _root(tmp_path)

        def _flock(fd, operation):
            if operation & fcntl.LOCK_NB:
                raise OSError(errno.EAGAIN, "busy")
            return None

        monkeypatch.setattr(fcntl, "flock", _flock)
        start = time.monotonic()
        with pytest.raises(MapLockWaitTimeoutError) as caught:
            ls.merge_heads(str(root), {"target_files": ["a.gd"]},
                           timeout_s=0.05)
        assert time.monotonic() - start < 1.0
        assert caught.value.cap_s == 0.05
