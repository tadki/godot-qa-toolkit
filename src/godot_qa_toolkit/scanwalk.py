"""SEE-1667 A-BUG-09：静态扫描命令共用的目录枚举出处。

complexity / arch / parity 对同一棵树必须扫到同一批文件（parity help
承诺 same roots as the complexity gate）。隐藏目录与依赖目录
（.venv、node_modules、.git、.godot、.qa-cache——前三类由「.」前缀
规则覆盖）不进扫描面；显式传入的路径本身在隐藏目录下时仍生效——
剪枝只作用于枚举根之下发现的子目录。complexity 的 .py 面沿用同一
剪枝口径（dev-forge CI 复杂度门依赖 .py 扫描）。
"""

from __future__ import annotations

from pathlib import Path

# 非隐藏但语义等同依赖目录的名字；隐藏目录由「.」前缀规则统一覆盖。
DEPENDENCY_DIRS = frozenset({"node_modules"})


def _pruned(name: str) -> bool:
    return name.startswith(".") or name in DEPENDENCY_DIRS


def iter_files(root: Path, suffixes: "tuple[str, ...]") -> list[Path]:
    """root 之下按后缀枚举文件（排序稳定）；剪枝规则见模块头。

    与 rglob 同口径：目录符号链接跟随（is_dir 语义）；文件不按点号
    前缀剔除（rglob 的既有行为，parity 原先经 glob 隐式跳过点号——
    统一后以本出处为准）。"""
    out: list[Path] = []
    if not root.is_dir():
        return out

    def _walk(dir_path: Path) -> None:
        for entry in sorted(dir_path.iterdir()):
            if entry.is_dir():
                if not _pruned(entry.name):
                    _walk(entry)
            elif entry.is_file() and entry.name.endswith(suffixes):
                out.append(entry)

    _walk(root)
    return out
