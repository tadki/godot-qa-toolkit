"""SEE-1667 A-BUG-09 + 复核返工 R1：静态扫描命令共用的目录枚举出处。

complexity / arch / parity 对同一棵树必须扫到同一批文件（parity help
承诺 same roots as the complexity gate）。剪枝规则：隐藏目录与依赖目录
（.venv、node_modules、.git、.godot、.qa-cache——前三类由「.」前缀
规则覆盖）不进扫描面；显式传入的路径本身在隐藏目录下时仍生效——
剪枝只作用于枚举根之下发现的子目录。complexity 的 .py 面沿用同一
剪枝口径（dev-forge CI 复杂度门依赖 .py 扫描）。

复核返工 R1（§SPEC-003 回归钉）：
- 目录符号链接不跟随（与基点 rglob 同口径——`loop -> .` 不展开、
  不重复计数）；
- 不可读目录不抛出：按不可读文件同纪律把 (目录, 原因) 交调用方记账
  （arch/complexity 进 unparseable 计入 gate 判定，parity 进
  read_error/cc_unmeasured）——单个 JSON、零 traceback。
"""

from __future__ import annotations

from pathlib import Path

# 非隐藏但语义等同依赖目录的名字；隐藏目录由「.」前缀规则统一覆盖。
DEPENDENCY_DIRS = frozenset({"node_modules"})

# iter_files 的不可读目录条目：(目录路径, "OSErrorType: message")
Unreadable = "tuple[list[tuple[Path, str]], list[tuple[Path, str]]]"


def _pruned(name: str) -> bool:
    return name.startswith(".") or name in DEPENDENCY_DIRS


def iter_files(root: Path, suffixes: "tuple[str, ...]") -> Unreadable:
    """root 之下按后缀枚举文件（排序稳定）；返回 (files, unreadable)。

    剪枝与符号链接规则见模块头；文件不按点号前缀剔除（rglob 的既有
    行为，parity 自此也扫点号开头的文件——三命令 .gd 集合一致）。"""
    out: list[Path] = []
    unreadable: list[tuple[Path, str]] = []
    if not root.is_dir():
        return out, unreadable

    def _walk(dir_path: Path) -> None:
        try:
            entries = sorted(dir_path.iterdir())
        except OSError as e:
            unreadable.append((dir_path,
                               f"unreadable dir: {type(e).__name__}: {e}"))
            return
        for entry in entries:
            try:
                if entry.is_symlink():
                    # 复核第三批顺手项：后缀不匹配的符号链接（如
                    # notes.txt -> 不可读位置）按基点口径忽略——不 stat
                    # 目标，不进候选，不判红。
                    if not entry.name.endswith(suffixes):
                        continue
                    # 后缀匹配的文件符号链接（含断链/环/指向不可读）：
                    # 进候选，读侧失败按不可读文件记账（rglob 同口径）。
                    out.append(entry)
                    continue
                if entry.is_dir():
                    if not _pruned(entry.name):
                        _walk(entry)
                elif entry.is_file() and entry.name.endswith(suffixes):
                    out.append(entry)
            except OSError as e:
                # 复核第五批目标1：处理器内不得再 stat 条目（entry.is_dir()
                # 会对同一 PermissionError 重抛——可读不可进入目录下条目
                # 的 stat 全部 EACCES）——文案统一 entry，类型区分交由
                # iterdir 失败侧的 "unreadable dir" 标签。
                unreadable.append(
                    (entry, f"unreadable entry: {type(e).__name__}: {e}"))

    _walk(root)
    return out, unreadable
