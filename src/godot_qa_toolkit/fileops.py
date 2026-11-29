"""§SPEC-051 两臂临时目录统一删除阶梯的公共落点（4b L-AE：中立模块，
gherkin 包不再反向依赖 measurement）。只依赖标准库；measurement 侧经
`shadowio.force_rmtree` 单源继承既有调用面与测试缝。"""

from __future__ import annotations

import os
import shutil
from pathlib import Path


def force_rmtree(path: Path, context: str) -> None:
    """§SPEC-051：两臂临时目录统一删除阶梯——正常删 → 失败则恢复写位后
    强删 → 仍失败具名 stderr 报出（不静默、不抛；失败不改变调用方流程，
    残留由具名披露承载）。"""
    import sys

    try:
        shutil.rmtree(path)
        return
    except OSError as first:
        for dirpath, _dirnames, _filenames in os.walk(path, topdown=False):
            try:
                os.chmod(dirpath, 0o700)
            except OSError:
                pass
        try:
            shutil.rmtree(path)
        except OSError as e:
            print(f"measure: {context} cleanup failed: {e} "
                  f"(initial: {first})", file=sys.stderr)
