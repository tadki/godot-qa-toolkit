"""真机测试辅助单源已迁 `tests/support/real_godot.py`（SEE-1658 期A）。

历史名（`_real_godot_bin` / `_gut_addon_src`）保留为兼容回导；新用例
一律从 `tests.support.real_godot` import。本文件不再承载实现。"""

from tests.support.real_godot import (  # noqa: F401 — 兼容回导
    gut_addon_src as _gut_addon_src,
    real_godot_bin as _real_godot_bin,
)
