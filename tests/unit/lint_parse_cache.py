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
_frozen = False


def _cache_key(path) -> tuple:
    path = Path(path)
    st = path.stat()
    # 不做 resolve()：沙箱 runfiles 树的符号链接逐文件解析是可测量
    # 开销（SEE-1831 §SPEC-004）；同一扫描面内路径形态一致，按原样
    # 字符串 + (mtime_ns, size) 键控即可。
    return (str(path), st.st_mtime_ns, st.st_size)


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


def freeze_once():
    """首批全树解析完成后冻结 GC 代际（幂等）：缓存持有的 AST 不再被
    后续每次回收扫描。纯 GC 优化，判定语义不变（SEE-1831 §SPEC-004）。"""
    global _frozen
    if not _frozen:
        import gc
        gc.collect()
        gc.freeze()
        _frozen = True


def derived(key, files, compute):
    """(key, id(files)) 键的全树派生结果共享（详见模块说明）。

    **共享契约**：返回值（及 ``src_files``/``tests_files`` 返回的 files
    列表本身）是跨规则共享的同一可变容器——调用方只读，不得就地修改；
    就地修改会静默污染其他规则的缓存视图。需要自有副本时由调用方
    自行浅拷贝。"""
    k = (key, id(files))
    hit = _derived_cache.get(k)
    if hit is None:
        hit = (files, compute())
        _derived_cache[k] = hit
    return hit[1]


def derived_tree(key, iter_fn, build):
    """全树列表建表（``src_files``/``tests_files`` 形态）：建表结果共享
    同 ``derived``；首次建表后显式 ``freeze_once``——GC 冻结只发生在
    建表处，不在通用 ``derived`` 路径隐式触发。"""

    def compute():
        out = build()
        freeze_once()
        return out

    return derived(key, iter_fn, compute)


def import_node_lists(files):
    """与 files 对齐的 per-file import 节点表（同一 files 列表共享一次
    遍历；节点序与逐文件 ast.walk 一致，供各 import 类规则共享）。"""

    def compute():
        return [[n for n in ast.walk(tree)
                 if isinstance(n, (ast.Import, ast.ImportFrom))]
                for _rel, tree in files]

    return derived("import_node_lists", files, compute)


EMPTY_TREE = ast.parse("", filename="<lint-scan-skip>")
_tree_text[id(EMPTY_TREE)] = ""


def scoped_src_files(key, iter_fn, needed):
    """``[(rel, tree)]``：``needed(rel, text)`` 为真的文件解析真树，其余
    条目挂共享空模块 AST 占位（解析省略）。**契约**：调用方每条消费该
    列表的规则必须先做路径/子串预筛——预筛判据须覆盖占位条件（占位 ⇔
    所有预筛都不可能命中），占位树为空、遍历即零命中，语义与真树一致；
    新增全树遍历规则前须先扩 ``needed``。"""

    def compute():
        out = []
        for rel, p in iter_fn():
            text = file_text(p)
            out.append((rel, parse_file(p) if needed(rel, text)
                        else EMPTY_TREE))
        freeze_once()
        return out

    return derived(key, iter_fn, compute)
