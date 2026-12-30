"""仓内文本扫描原语（§SPEC-050 等价改造）：替代外部 grep 子进程。

语义与 ``grep -R`` 对齐：跟随符号链接（runfiles 里源文件全是符号链接），
按行正则匹配目录树内全部文件，返回命中行列表；目录不存在/无命中返回
空列表（调用方以「命中必须为空」表达流程不变量）。

基目录由调用方传入，本模块不自行 ``resolve()``——保证扫描范围在
runfiles 已声明输入内，不越界到源检出目录。"""
from __future__ import annotations

import re
from pathlib import Path


def scan_dir_for_pattern(base_dir: Path, rel_dir: str, pattern: str) -> list:
    """在 ``base_dir / rel_dir`` 下按行正则搜索（跟随符号链接）。

    ``base_dir`` 是 runfiles/workspace 根（由调用方传入，如 ``TEST_SRCDIR/_main``），
    ``rel_dir`` 是相对于根的目录路径。返回 ``[相对路径:行号:行内容]`` 命中列表。
    """
    base = Path(base_dir) / rel_dir
    if not base.is_dir():
        return []
    rx = re.compile(pattern)
    hits: list = []
    for p in sorted(base.rglob("*")):
        if not p.is_file():
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for i, line in enumerate(text.splitlines(), 1):
            if rx.search(line):
                hits.append(f"{p.relative_to(base)}:{i}:{line}")
    return hits
