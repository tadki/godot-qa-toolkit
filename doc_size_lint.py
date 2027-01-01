#!/usr/bin/env python3
"""文档大小动态上限 lint（可独立执行，也可 import 调用判定函数）。

用法（仓库根）：``python3 doc_size_lint.py [--root <dir>]``，退出码 0=通过，
1=违规（超限或未归类位置）；输出恒含 P、r、上限、T 与判定。零子进程。

## 精确计数规则（独立脚本按此逐条实现应得到逐字节相等的 P、T、上限）

P（纯代码大小，`src/godot_qa_toolkit` 递归全部 `.py`，含 `__init__.py`）：

    P = 0
    for path in sorted((root / "src/godot_qa_toolkit").rglob("*.py")):
        data = path.read_bytes()
        text = data.decode("utf-8")          # 严格 UTF-8
        lines = text.split("\n")             # 按换行符切，与 tokenize 行号同口径（末空行不计）
        cut = {}                             # 行号 -> 行尾注释起始字符列
        doc_rows = set()                     # 块首字符串覆盖的行号
        prev = None                          # 最近一个有效 token 的 string
        SKIP = {tokenize.NL, tokenize.NEWLINE, tokenize.COMMENT,
                tokenize.INDENT, tokenize.DEDENT, tokenize.ENCODING,
                tokenize.ENDMARKER}
        for tok in tokenize.tokenize(io.BytesIO(data).readline):
            if tok.type == tokenize.COMMENT:
                # 同一行多个 COMMENT 取第一个（实际 Python 行尾注释只有一个）
                cut.setdefault(tok.start[0], tok.start[1])
            if tok.type not in SKIP:
                if tok.type == tokenize.STRING and (prev is None or prev in (":", ";")):
                    for r in range(tok.start[0], tok.end[0] + 1):
                        doc_rows.add(r)
                prev = tok.string
        for idx, line in enumerate(lines, 1):
            if idx in doc_rows:
                continue                     # docstring 整行剔除
            if idx in cut:
                line = line[:cut[idx]]       # 去行尾注释（按字符列切）
            s = line.rstrip(" \t\r")         # 去行尾空格/制表符/CR（兼容 CRLF）
            if s:                            # 空行（含去注释后全空白）剔除
                P += len(s.encode("utf-8"))  # 保留缩进，不计换行符

  注：docstring 的操作口径是「前一个有效 token 不存在、或其后字符串值为
  ':' / ';' 的 STRING token」（文件首字符串、def/class/语句块冒号后的首个
  字符串字面量）；字符串字面量内部的 `#` 不是 COMMENT，不触发截断。

位置归类（扫描 root 下全部普通文件：不跟随符号链接；跳过任一路径段为
``.git``、``__pycache__``、``.venv`` 或顶层段以 ``bazel-`` 开头的项）：

- 增长类（不计数、不限制，也不报未归类）：相对 posix 路径以 ``docs/adr/``、
  ``docs/archive/``、``.dev/acceptance/``、``evidence/``、
  ``tests/unit/recordings/`` 任一开头。
- 现状类（计入 T）：相对路径恰为 ``README.md`` 或 ``CLAUDE.md``，或以
  ``.dev/docs/``、``docs/`` 开头且不属于增长类。判增长类在先。
  T = 现状类每个文件的原始字节数（`stat().st_size`，含一切空白与换行）之和；
  该类按位置归集全部文件（含非 `.md` 后缀文件）。
- 未归类：不属于上述两类且相对路径以 `.md` 结尾的文件（文档文件按 `.md`
  后缀判定；非 `.md` 文件不在归类位置时不计 T、也不报未归类）。

上限与判定：比例系数 r 以整数万分位常量 ``RATIO_WAN`` 精确表示（r =
RATIO_WAN / 10000），上限 ``L = (RATIO_WAN * P) // 10000``（整数下取整，
零浮点差异）。T <= L 且未归类为空 → 退出码 0；否则退出码 1，输出超出量
（`T - L`，未超限记 0）与逐个未归类相对路径。
"""
from __future__ import annotations

import argparse
import io
import json
import tokenize
from pathlib import Path

# 比例系数（待文档篇之后定稿）：暂取当前头实测 ceil(T/P)=5401 上浮 5% 到
# 整数万分位（向上取整），给文档篇正常增长留余量；定稿时改回最终头的
# ceil(T/P)（不加余量），由文档篇后最后一个提交完成。
RATIO_WAN = 5672

_SRC_SUBDIR = ("src", "godot_qa_toolkit")
_GROWTH_PREFIXES = (
    "docs/adr/",
    "docs/archive/",
    ".dev/acceptance/",
    "evidence/",
    "tests/unit/recordings/",
)
_SKIP_DIRS = (".git", "__pycache__", ".venv")
_STR = tokenize.STRING
_COM = tokenize.COMMENT
_SKIP = frozenset({
    tokenize.NL, tokenize.NEWLINE, tokenize.COMMENT, tokenize.INDENT,
    tokenize.DEDENT, tokenize.ENCODING, tokenize.ENDMARKER,
})


def code_size_of_bytes(data: bytes) -> int:
    """按模块说明的精确规则计单个 `.py` 文件的纯代码字节数（P 分量）。"""
    text = data.decode("utf-8")
    lines = text.split("\n")
    n = len(lines)
    if n == 0:
        return 0
    cut: dict[int, int] = {}
    doc = bytearray(n + 2)
    prev = None
    for tok in tokenize.tokenize(io.BytesIO(data).readline):
        t = tok.type
        if t == _COM:
            r = tok.start[0]
            if r not in cut:
                cut[r] = tok.start[1]
            continue
        if t in _SKIP:
            continue
        if t == _STR and (prev is None or prev == ":" or prev == ";"):
            a = tok.start[0]
            b = tok.end[0]
            for r in range(a, b + 1):
                if 0 <= r <= n:
                    doc[r] = 1
        prev = tok.string
    total = 0
    for i in range(1, n + 1):
        if doc[i]:
            continue
        line = lines[i - 1]
        c = cut.get(i)
        if c is not None:
            line = line[:c]
        s = line.rstrip(" \t\r")
        if s:
            total += len(s.encode("utf-8"))
    return total


def code_size_P(root: Path) -> "tuple[int, int]":
    """(P, 计入的 .py 文件数)。"""
    total = 0
    count = 0
    base = root.joinpath(*_SRC_SUBDIR)
    if not base.is_dir():
        return 0, 0
    for p in sorted(base.rglob("*.py")):
        if any(seg in _SKIP_DIRS for seg in p.relative_to(root).parts):
            continue
        total += code_size_of_bytes(p.read_bytes())
        count += 1
    return total, count


def classify_relpath(rel: str) -> "str | None":
    """rel（posix 相对路径）→ 'growth' | 'current' | None（未归类）。"""
    for g in _GROWTH_PREFIXES:
        if rel.startswith(g):
            return "growth"
    if rel == "README.md" or rel == "CLAUDE.md":
        return "current"
    if rel.startswith(".dev/docs/") or rel.startswith("docs/"):
        return "current"
    return None


def measure_docs(root: Path) -> "tuple[int, list[str], int]":
    """(T 现状总字节, 未归类 .md 相对路径列表, 现状文件数)。"""
    t = 0
    cur_files = 0
    uncl: list[str] = []
    for p in sorted(root.rglob("*")):
        if p.is_symlink() or not p.is_file():
            continue
        parts = p.relative_to(root).parts
        if parts[0].startswith("bazel-") or any(seg in _SKIP_DIRS for seg in parts[:-1]):
            continue
        rel = p.relative_to(root).as_posix()
        k = classify_relpath(rel)
        if k == "current":
            t += p.stat().st_size
            cur_files += 1
        elif k is None and rel.endswith(".md"):
            uncl.append(rel)
    uncl.sort()
    return t, uncl, cur_files


def evaluate(root: Path, ratio_wan: "int | None" = None) -> dict:
    """纯判定结果字典（P、T、r、上限、超出量、未归类、退出码）。"""
    rw = RATIO_WAN if ratio_wan is None else ratio_wan
    p, py_files = code_size_P(root)
    t, uncl, cur_files = measure_docs(root)
    limit = (rw * p) // 10000
    excess = t - limit if t > limit else 0
    ok = not uncl and excess == 0
    rep = {"P": p, "T": t, "ratio": f"{rw // 10000}.{rw % 10000:04d}",
           "ratio_wan": rw, "limit": limit, "excess": excess,
           "unclassified": uncl, "py_files": py_files,
           "current_files": cur_files, "pass": ok,
           "provisional": ratio_wan is None,
           "exit_code": 0 if ok else 1}
    return rep



def report_lines(rep: dict) -> "list[str]":
    verdict = "PASS" if rep["pass"] else "FAIL"
    lines = [
        f"P（纯代码字节）= {rep['P']}（{rep['py_files']} 个 .py 文件）",
        f"r（比例系数）= {rep['ratio']}" + ("（待文档篇之后定稿）" if rep.get("provisional") else ""),
        f"上限 r×P（下取整）= {rep['limit']}",
        f"T（现状类文档字节）= {rep['T']}（{rep['current_files']} 个文件）",
        f"超出量 = {rep['excess']} 字节",
    ]
    lines.extend(f"UNCLASSIFIED 未归类文档位置: {rel}"
                 for rel in rep["unclassified"])
    lines.append(f"判定: {verdict}")
    return lines


def main(argv: "list[str] | None" = None, ratio_wan: "int | None" = None) -> int:
    parser = argparse.ArgumentParser(description="文档大小动态上限 lint")
    parser.add_argument("--root", type=Path,
                        default=Path(__file__).resolve().parent,
                        help="仓库根目录（默认脚本所在目录）")
    parser.add_argument("--json", action="store_true",
                        help="以 JSON 额外输出结构化结果")
    args = parser.parse_args(argv)
    rep = evaluate(args.root, ratio_wan)
    for line in report_lines(rep):
        print(line)
    if args.json:
        print(json.dumps(rep, ensure_ascii=False))
    return rep["exit_code"]


if __name__ == "__main__":
    raise SystemExit(main())
