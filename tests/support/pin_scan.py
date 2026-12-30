"""仓内文本扫描原语（§SPEC-050 等价改造）：替代外部 grep 子进程。

语义与 ``grep -RnE`` 对齐：按行正则匹配目录树内全部文件（不跟随符号链接），
返回命中行列表；目录不存在/无命中返回空列表（调用方以「命中必须为空」
表达流程不变量）。"""
from __future__ import annotations

import re
from pathlib import Path


def scan_dir_for_pattern(rel_dir: str, pattern: str) -> list:
    base = Path(__file__).resolve().parents[2] / rel_dir
    if not base.is_dir():
        return []
    rx = re.compile(pattern)
    hits: list = []
    for p in sorted(base.rglob("*")):
        if not p.is_file() or p.is_symlink():
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for i, line in enumerate(text.splitlines(), 1):
            if rx.search(line):
                hits.append(f"{p.relative_to(base.parent)}:{i}:{line}")
    return hits
