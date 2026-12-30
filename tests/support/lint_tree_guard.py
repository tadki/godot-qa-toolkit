"""扫描树哨兵自守工具（SEE-1825；Owner 2026-12-30 评论 01a2c57d-ccf4-7e93-8aa5-f2bbc4e58c2d 原话「原则一定要守住，就是必要且等价」；以「列表非空 + 已知哨兵文件在场」哨兵机制落实扫描缺树判红为 Leader 作出的裁决）。

扫描型测试在 Bazel runfiles 缺输入时，空 rglob 或 grep 异常可能静默判绿
（0 违规）。这里只按「列表非空 + 已知哨兵文件在场」判定，不硬编码文件
总数，避免正常增删源码文件引起误报。纯 stdlib。
"""
from __future__ import annotations

from pathlib import Path


def _norm_rel_item(item) -> str:
    raw = item[0] if isinstance(item, tuple) else item
    return str(raw).replace("\\", "/")


def _matches_rel(norm_path: str, rel: str) -> bool:
    # 段边界后缀或精确相等：兼容仓相对 rel 与 runfiles 绝对/前缀路径。
    return norm_path == rel or norm_path.endswith("/" + rel)


def _missing_from_items(items: list[str], required_rels) -> list[str]:
    required = [str(r).replace("\\", "/") for r in required_rels]
    return [rel for rel in required
            if not any(_matches_rel(item, rel) for item in items)]


def require_tree_sentinels(paths: list, required_rels) -> list:
    """要求扫描结果非空且覆盖全部哨兵 rel，返回原列表；否则 AssertionError。"""
    items = [_norm_rel_item(item) for item in paths]
    missing = _missing_from_items(items, required_rels)
    if not items or missing:
        raise AssertionError(
            f"scan tree guard failed: scanned file count={len(items)}, "
            f"missing sentinels={missing}")
    return paths


def require_tree_dir_has_sentinels(root_dir, required_rel_files) -> None:
    """要求 root_dir 是目录且其下哨兵文件均存在（供 rglob/grep 前预检）。"""
    root = Path(root_dir)
    missing = [rel for rel in required_rel_files
               if not (root / rel).is_file()]
    if not root.is_dir() or missing:
        raise AssertionError(
            f"scan dir guard failed: dir={str(root)!r} "
            f"(is_dir={root.is_dir()}), missing files={missing}")
