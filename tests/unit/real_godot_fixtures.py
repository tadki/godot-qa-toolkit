"""真机测试辅助单源（4b L-T：各真机测试文件的重复定义收敛到此）。

`_real_godot_bin`：GQT_GODOT_BIN 优先、其次 PATH；conftest 真空 stub
（--version 输出带 official.stub 标记）不算真引擎——真空形态照旧 skip
（C3-R7 退回2 口径，7 处定义逻辑逐字节同源后合并）。
`_gut_addon_src`：真实 GUT addon 来源（test_c3r23 口径的自含实现，
三候选搜索）。注意：`test_c3r21` 的同名辅助搜索列表少一候选
（无 /mnt/d 兜底），搜索顺序语义不同，维持其本地定义不入本单源。
"""

from __future__ import annotations

from pathlib import Path


def _real_godot_bin() -> "str | None":
    import os
    import shutil
    import subprocess as _sp

    cand = os.environ.get("GQT_GODOT_BIN") or shutil.which("godot")
    if not cand or not Path(cand).is_file():
        return None
    try:
        r = _sp.run([str(cand), "--version"], capture_output=True,
                    text=True, timeout=60)
    except (OSError, _sp.TimeoutExpired):
        return None
    if "stub" in (r.stdout or ""):
        return None
    return str(cand)


def _gut_addon_src() -> "Path | None":
    import os

    for cand in (os.environ.get("GQT_FORMS_GUT_DIR", ""),
                 "/mnt/d/GodotProjects/king-of-likes/addons/gut",
                 str(Path.home() / "tools" / "KingOfLikes-Godot" / "addons"
                     / "gut")):
        p = Path(cand) if cand else None
        if p is not None and (p / "gut_cmdln.gd").is_file():
            return p
    return None
