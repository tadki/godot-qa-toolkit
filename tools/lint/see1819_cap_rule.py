"""SEE-1819 §SPEC-A15：每测试文件 18 条上限 + 存量基线只降不升。

单一规则源：`tests/conftest.py` 的收集钩子（每个测试目标自动执行，
§SPEC-A9 的临时目标因此自红）与 `tools/lint/see1819_cap.py`（§SPEC-A15
原生核对入口）都调本模块。计数口径：默认 `not real_godot` 下每文件
pytest 收集条数（参数化与 BDD 展开计入）。
"""


from __future__ import annotations


from pathlib import Path

CAP = 18  # pin: implementation-behavior: CAP 单测试文件收集条数默认上限 18 条
BASELINE_RELPATH = "tests/test_count_baseline_see1819.txt"  # pin: process-ratchet: load_baseline 读取收集条数棘轮文件由生成器重算


def load_baseline(path: Path) -> "dict[str, int]":
    """解析 `<cap> <relpath>` 基线（路径升序、无重复、格式合法）。"""
    caps: "dict[str, int]" = {}
    prev = ""
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(" ")
        if len(parts) != 2 or not parts[0].isdigit() \
                or not parts[1].startswith("tests/") \
                or not parts[1].endswith(".py"):
            raise ValueError(f"BAD_LINE {raw!r}")
        cap, rel = int(parts[0]), parts[1]
        if rel in caps:
            raise ValueError(f"DUP {rel}")
        if prev and rel <= prev:
            raise ValueError(f"UNSORTED {rel}")
        prev = rel
        caps[rel] = cap
    return caps


def check_counts(counts: "dict[str, int]",
                 caps: "dict[str, int]",
                 check_stale: bool = True) -> "list[str]":
    """逐文件判定：登记文件 actual<=cap；未登记文件 actual<=18。

    check_stale：只在「全树收集」时校验陈旧条（部分/单目标运行里
    未出现的登记条目不是陈旧）。"""
    errors: "list[str]" = []
    for rel in sorted(counts):
        n = counts[rel]
        if rel in caps:
            if n > caps[rel]:
                errors.append(
                    f"CAP_EXCEEDED {rel}: 收集到 {n} 条 > 登记上限 "
                    f"{caps[rel]}（存量基线只降不升，当前条数 {n}）")
        elif n > CAP:
            errors.append(
                f"UNLISTED_GT18 {rel}: 收集到 {n} 条 > 单文件上限 {CAP}"
                f"（未登记且超过上限 {CAP} 条，需拆分文件）")
    if check_stale:
        for rel in sorted(set(caps) - set(counts)):
            errors.append(
                f"STALE_ENTRY {rel}: 登记条目已无收集（摘除基线条目）")
    return errors


def format_summary(counts: "dict[str, int]", caps: "dict[str, int]",
                   errors: "list[str]") -> str:
    state = "FAIL" if errors else "PASS"
    return (f"manifest_entries={len(caps)} checked_files={len(counts)} "
            f"{state}")
