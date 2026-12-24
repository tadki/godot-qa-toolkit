"""SEE-1772 §SPEC-002：mutation 域 GDScript 静态扫描共享原语（单源）。

变异域"读懂 GDScript 项目"的小原语（项目源枚举、排除集、autoload 解析、
preload/load 与 class_name 判定、注释/串剥除）原本在 gdstatic / gdself /
channel_router / testscan / beacon 各写一份且已漂移（SEE-1768 B1）。本模块
把它们收拢为唯一定义点，五个文件改为本模块的调用方；判定语义以
``tests/unit/test_see1772_scan_parity.py`` 对照冻结旧实现钉住。

已裁决漂移（对照测试逐条显式断言，不得静默回改）：
- ① autoload 行解析取**容忍形**（beacon 口径：等号空格、行尾注释均识）。
  gdself 旧不容忍形是零引用守卫的漏报方向——单源后只会多识 autoload。
- ② 枚举/排除集取 parts 口径 + casefold 后缀 + ``is_file`` 过滤：
  a) 嵌套 ``.qa-cache``/``.godot`` 也排除（gdself 旧形只排根级前缀）；
  b) 大写后缀（``.GD``）进源集合（channel_router 旧形大小写敏感 glob）；
  c) 断链符号链接不进源集合（channel_router 旧形计入目标、读侧静默失败）。
  方向均为"缓存产物/断链不是项目源"，常规树（KOL/gqt）零判定差。
- ③ class_name 正则取容忍缩进形（gdstatic/gdself 口径）；channel_router
  旧零缩进形收紧为同源——缩进形态只会多识别一条 compile-time 边（保守，
  多判冷不丢正确性）。
- ④ 注释/串剥除保留两形：状态机 ``strip_noise``（gdself 语义，未闭合串
  吞到 EOF）与 ``CODE_NOISE_RE``（channel_router 语义，行内闭合）——边缘
  语义有意不同，不互改，只单源定义。
- ⑤ ``project.godot`` 读取走 ``errors="replace"`` + OSError 空串（beacon
  口径）；gdself 旧严格 utf-8 读遇非 UTF-8 字节会整体失败。

不收敛项（有意保留，lint 规则具名豁免，见 lint_rules_see1772）：
- ``plancheck`` 的轻量预查正则（全文本行匹配、不容忍空格、``load(`` 不容
  空）是既有判定口径，改动会变更 plancheck 判定结果——超本轮授权；
- 跨域（arch/scanwalk、coverage/instrument、measurement/classify、
  gutexec/workspace 槽克隆排除集）不在 B1 包内单源范围，跨域收敛归
  SEE-1771。
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path

# 参与引用图/索引的源文件后缀（gdself/channel_router 同一集合；casefold 比较）
SOURCE_SUFFIXES = frozenset({".gd", ".tscn", ".tres"})

# 扫描排除集（gdstatic/gdself/channel_router 既有三成员的同一并集；
# 嵌套层级一律生效）。跨域口径（scanwalk 的隐藏目录 + node_modules）归
# SEE-1771，不在本集合。
EXCLUDED_SCAN_DIRS = frozenset({".git", ".qa-cache", ".godot"})

# 顶层 class_name 声明（compile-time 全局类；容忍缩进，内嵌 class X 不匹配）
CLASS_NAME_DECL_RE = re.compile(
    r"^\s*class_name\s+([A-Za-z_]\w*)", re.MULTILINE)

# preload/load 资源字面量，两形（语义差见模块头④；禁止在消费方重定义）：
# - 不锚右括号：插值形态 load("res://x/%s.gd" % id) 的引号后跟格式表达式
#   而非 ``)``——gdself 靠它捕获动态前缀目录做保守兜底；
# - 锚右括号：只采静态可扫的完整调用——channel_router/testscan 靠它豁免
#   运行时构造路径（synthesis 定案）。
RES_LITERAL_RE = re.compile(r'\b(?:preload|load)\s*\(\s*"([^"]+)"')
RES_CALL_RE = re.compile(r'\b(?:preload|load)\s*\(\s*"([^"]+)"\s*\)')

# 标识符 token（裸名引用判定的唯一依据；注释/字符串先剥除）
IDENT_RE = re.compile(r"[A-Za-z_]\w*")

# 注释/字符串剥除的正则形（channel_router 语义：保留换行，token 语义不变；
# GDScript 无字符字面量，三引号须先于单/双引号匹配）
CODE_NOISE_RE = re.compile(
    r'#.*?$'
    r'|"""(?:\\.|[^\\])*?"""'
    r"|'''(?:\\.|[^\\])*?'''"
    r'|"(?:\\.|[^"\\\n])*"'
    r"|'(?:\\.|[^'\\\n])*'",
    re.MULTILINE)

# project.godot ``[autoload]`` 段条目（容忍形，漂移①；值为含 res:// 前缀
# 的原样路径，投影折叠交调用方）
_AUTOLOAD_ENTRY_RE = re.compile(r'^(\w+)\s*=\s*"\*?(res://[^"]+)"')

# 列 0 const 字符串声明（SEE-1804 常量表：``: String =`` 与 ``:=`` 两形，
# 值为单个字符串字面量；缩进声明不收——调用方在剥注释文本上匹配，行尾
# 注释已剥成空格）
CONST_STRING_DECL_RE = re.compile(
    r"^const\s+([A-Za-z_]\w*)\s*(?::\s*[A-Za-z_]\w*)?\s*(?::=|=)\s*"
    r"(?:\"((?:\\.|[^\"\\])*)\"|'((?:\\.|[^'\\])*)')\s*$",
    re.MULTILINE)

# load/preload 调用点起始（实参区间由括号配平界定，不锚右括号——插值
# 形态 load("res://x/%s.gd" % id) 同样成点）
_LOAD_CALL_START_RE = re.compile(r"\b(?:preload|load)\s*\(")


def strip_noise(text: str) -> str:
    """单遍扫描剥除注释与字符串字面量（替换为空格保位）。

    标识符匹配（class_name/stem 词）只认真实代码；res:// 字面量提取在
    本函数之前对 raw 做（字面量本体就在字符串里）。引号/转义/行注释
    交替态机处理，避免「先删串后删注释」的嵌套误判。
    """
    out: list[str] = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c == "#":
            while i < n and text[i] != "\n":
                i += 1
            out.append(" ")
        elif c in "\"'":
            triple = text[i:i + 3] == c * 3
            quote = c * 3 if triple else c
            i += len(quote)
            while i < n:
                if text[i] == "\\":
                    i += 2
                    continue
                if text.startswith(quote, i):
                    i += len(quote)
                    break
                i += 1
            out.append(" ")
        else:
            out.append(c)
            i += 1
    return "".join(out)


def _scan_string_end(text: str, i: int, quote: str, n: int) -> int:
    """字符串字面量内层扫描：转义跨两字符，遇闭合引号返回其起点。

    未闭合（EOF）时返回循环终值——转义越界可 > n，调用方 ``min`` 保位。"""
    while i < n:
        if text[i] == "\\":
            i += 2
            continue
        if text.startswith(quote, i):
            return i
        i += 1
    return i


def strip_comments(text: str) -> "tuple[str, list[tuple[int, int]]]":
    """剥除注释（字符替换为空格保位），返回 (文本, 字符串字面量区间)。

    与 ``strip_noise`` 同一状态机形状（引号/转义/三引号交替处理），但
    字符串本体原样保留；区间为剥注释后文本内的 (start, end)——不含
    引号、指向字面量值。SEE-1804：gdself 据此把「注释之外的全部
    res:// 字符串」与「load 调用点」分开取。"""
    out: list[str] = list(text)
    spans: list[tuple[int, int]] = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c == "#":
            while i < n and text[i] != "\n":
                out[i] = " "
                i += 1
        elif c in "\"'":
            start = i
            triple = text[i:i + 3] == c * 3
            quote = c * 3 if triple else c
            width = len(quote)
            i += width
            i = _scan_string_end(text, i, quote, n)
            spans.append((start + width, min(i, n)))
            i += width
        else:
            i += 1
    return "".join(out), spans


def erase_strings(text: str, spans: "list[tuple[int, int]]") -> str:
    """把 ``strip_comments`` 给出的字面量区间抹成空格（换行保位）。

    产物专供 ``iter_load_calls`` 的括号配平：串内括号不再干扰。"""
    out: list[str] = list(text)
    for a, b in spans:
        for k in range(a, b):
            if out[k] != "\n":
                out[k] = " "
    return "".join(out)


def iter_load_calls(code: str) -> Iterator["tuple[int, int]"]:
    """``load``/``preload`` 调用点实参区间（抹串文本上括号配平）。

    在字符串已抹除的文本上枚举，串内括号不再干扰配平；yield (起, 止)
    ——不含括号本身，坐标与入参文本一致。括号不闭合的残缺调用跳过。"""
    for m in _LOAD_CALL_START_RE.finditer(code):
        depth = 1
        j = m.end()
        n = len(code)
        while j < n and depth:
            c = code[j]
            if c == "(":
                depth += 1
            elif c == ")":
                depth -= 1
            j += 1
        if depth == 0:
            yield m.end(), j - 1


def has_dot_dir(rel: str) -> bool:
    """相对路径的任一目录段以点开头（SEE-1804：gdself 索引不收录点
    开头的遗留临时目录；文件名本身以点开头不算目录段）。"""
    return any(part.startswith(".") for part in rel.split("/")[:-1])


def iter_project_sources(root: Path) -> Iterator[tuple[Path, str]]:
    """产出 (path, rel_posix)：gd 与 .tscn/.tres 资产，排序稳定。

    排除集/后缀/断链口径见模块头②。"""
    for path in sorted(root.rglob("*")):
        if not path.is_file() or (EXCLUDED_SCAN_DIRS & set(path.parts)):
            continue
        if path.suffix.casefold() not in SOURCE_SUFFIXES:
            continue
        yield path, path.relative_to(root).as_posix()


def iter_source_paths(project_root: "str | Path") -> list[Path]:
    """枚举形态的消费方便捷面：排序源路径列表（channel_router 形态）。"""
    return [p for p, _rel in iter_project_sources(Path(project_root))]


def read_project_godot(project_root: "str | Path") -> str:
    """project.godot 全文（容错读取：非 UTF-8 字节替换、缺文件/不可读 →
    空串，漂移⑤）。"""
    try:
        return (Path(project_root) / "project.godot").read_text(
            encoding="utf-8", errors="replace")
    except OSError:
        return ""


def parse_autoloads(pg_text: str) -> dict[str, str]:
    """``[autoload]`` 段 → {node 名: res:// 路径(原样, 含前缀)}（容忍形，
    漂移①）。段外行不采；空段/缺段 → 空表。"""
    out: dict[str, str] = {}
    in_section = False
    for raw in pg_text.splitlines():
        line = raw.strip()
        if line.startswith("[") and line.endswith("]"):
            in_section = line == "[autoload]"
            continue
        if not in_section or "=" not in line:
            continue
        m = _AUTOLOAD_ENTRY_RE.match(line)
        if m:
            out[m.group(1)] = m.group(2)
    return out


def autoload_res_map(project_root: "str | Path") -> dict[str, str]:
    """{res:// 脚本路径 → autoload 单例名}（beacon 投影的共享实现）。"""
    return {res: name
            for name, res in parse_autoloads(
                read_project_godot(project_root)).items()}
