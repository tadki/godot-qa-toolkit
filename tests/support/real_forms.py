"""真机用例共享的隔离环境辅助（SEE-1738 tidy 的单源整理）。

原先 `test_see1733_j_real_forms.py`、`test_see1738_renewal_real_forms.py`
与 `test_see1738_worker_leg_error_isolation.py` 各自逐字复制 `_isolated_env`
与 `_apply_env`；按原子化 lint 的隔离单源纪律（探测/隔离单源只允许在
tests/support 下定义）收敛到此处。语义与原逐字副本一致：HOME/XDG/TMPDIR
经 `engine_subprocess_env` 单源构造，调用方 monkeypatch 应用。
"""


from __future__ import annotations


from pathlib import Path

from tests.support.real_godot import engine_subprocess_env, require_real_godot


def isolated_env(tmp_path: Path) -> dict:
    godot_bin = require_real_godot()
    return engine_subprocess_env(home_root=str(tmp_path / "isol"),
                                 godot_bin=godot_bin)


def apply_env(monkeypatch, env: dict) -> None:
    for key in ("HOME", "XDG_DATA_HOME", "XDG_CONFIG_HOME",
                "XDG_CACHE_HOME", "TMPDIR", "GQT_GODOT_BIN"):
        if key in env:
            monkeypatch.setenv(key, env[key])
