"""lint 家族共享解析缓存（SEE-1831 §SPEC-004）。

进程内每个仓库文件只读一次、解析一次：各 ``lint_rules_*`` 规则模块与
``test_atomization_lint_*`` 用例共享同一份缓存。缓存键含
``(st_mtime_ns, st_size)``——磁盘内容未变即复用，内容变化自然失效
（含 tmp_path 内的用例临时文件）。

``derived`` 以 ``(标签, id(files))`` 缓存全树派生结果：``src_files()``
返回共享同一列表对象，规则间重复派生（边集/引用计数等）即命中同一
缓存；不同列表（如 ``files + [合成样本]``）各自计算。列表与派生结果
一并强引用，id 不会复用。
"""
from __future__ import annotations

import ast
from pathlib import Path

_text_cache: "dict[tuple, str]" = {}
_tree_cache: "dict[tuple, ast.AST]" = {}
_tree_text: "dict[int, str]" = {}
_line_count_cache: "dict[tuple, int]" = {}
_derived_cache: "dict[tuple, object]" = {}


def _cache_key(path) -> tuple:
    path = Path(path)
    st = path.stat()
    return (str(path.resolve()), st.st_mtime_ns, st.st_size)


def file_text(path) -> str:
    key = _cache_key(path)
    text = _text_cache.get(key)
    if text is None:
        text = Path(path).read_text(encoding="utf-8")
        _text_cache[key] = text
    return text


def parse_file(path, filename=None) -> "ast.AST":
    key = _cache_key(path)
    tree = _tree_cache.get(key)
    if tree is None:
        text = file_text(path)
        tree = ast.parse(text) if filename is None \
            else ast.parse(text, filename=filename)
        _tree_cache[key] = tree
        _tree_text[id(tree)] = text
    return tree


def tree_text(tree) -> "str | None":
    """共享解析树对应的源码文本；非本缓存解析的树（合成样本）返回
    None——规则据此跳过子串预筛，判定语义不变。"""
    return _tree_text.get(id(tree))


def line_count(path) -> int:
    key = _cache_key(path)
    n = _line_count_cache.get(key)
    if n is None:
        n = len(file_text(path).splitlines())
        _line_count_cache[key] = n
    return n


def derived(key, files, compute):
    """(key, id(files)) 键的全树派生结果共享（详见模块说明）。"""
    k = (key, id(files))
    hit = _derived_cache.get(k)
    if hit is None:
        hit = (files, compute())
        _derived_cache[k] = hit
    return hit[1]


def import_node_lists(files):
    """与 files 对齐的 per-file import 节点表（同一 files 列表共享一次
    遍历；节点序与逐文件 ast.walk 一致，供各 import 类规则共享）。"""

    def compute():
        return [[n for n in ast.walk(tree)
                 if isinstance(n, (ast.Import, ast.ImportFrom))]
                for _rel, tree in files]

    return derived("import_node_lists", files, compute)
