"""SEE-1769 §SPEC-003 D-003 运行时语法覆盖层。

`gdtoolkit`（含 4.8.0）的 `gdscript.lark` 只接受裸标识符作 Lua 风格字典键
（`eq_dict_element: NAME "=" type_cast`），而 Godot 4.6 引擎接受字符串键
（GUT 官方插件 `error_tracker.gd:62` 即此形态）。本模块在包导入时幂等地
给 `Parser._get_parser` 挂类级 wrap：仅对 `gdscript.lark` 注入扩写规则
`eq_dict_element: (NAME | string | rstring) "=" type_cast`；`comments.lark`
与其它 grammar 原样委托上游原方法。

- 安装时不读语法、不构建——读语法与 Lark 构建延迟到首次解析；
- 补丁文本原子写入 gqt 自有命名空间（内容哈希命名，tmp + os.replace），
  构建经 `Lark.open(..., cache=False)` 复刻上游全部构建选项，不落 pickle
  （上游缓存零污染）；
- 被钉住的原规则行缺失/重复 = 上游语法漂移 → 具名 `GrammarDriftError`
  （含 gdtoolkit 版本与期望规则），CLI 边界转单 JSON 信封；
- 半补丁窗口：安装时若单例已实体化 `_parser` / `_parser_with_metadata`
  （上游语法构建的旧对象）则删除重建，保证任何导入顺序都生效；
- 已含新规则的语法文本走 no-op 分支（上游合入后本覆盖层自动失效）。

退出条件（ADR-0026）：上游 gdtoolkit 合入同面规则后，锚点断言失败计数
为 0 的版本可直接删除本模块与 `__init__.py` 的安装调用。
"""

from __future__ import annotations

import hashlib
import os
import tempfile
from pathlib import Path

ANCHOR_RULE = 'eq_dict_element: NAME "=" type_cast'
PATCHED_RULE = 'eq_dict_element: (NAME | string | rstring) "=" type_cast'


class GrammarDriftError(RuntimeError):
    """上游 gdscript.lark 的锚点规则缺失或重复——语法漂移，覆盖层拒绝
    继续解析（fail-loud），不静默放行也不静默跳过。"""


_INSTALLED = False


def reset_materialized_parsers() -> None:
    """删除单例上已实体化的解析器字段（半补丁窗口的显式入口）：下一次
    解析经 wrap 重建；供测试的漂移/重建/一致性钉使用。`_comment_parser`
    走上游原方法，重建结果不变，一并重置以支持构建路径的替身观测。"""
    import importlib

    parser_module = importlib.import_module("gdtoolkit.parser.parser")
    singleton = parser_module.parser
    for attr in ("_parser", "_parser_with_metadata", "_comment_parser"):
        if attr in singleton.__dict__:
            del singleton.__dict__[attr]


def install() -> bool:
    """幂等安装类级 wrap；gdtoolkit 缺席即跳过（最小 CI 契约不变）。"""
    global _INSTALLED
    if _INSTALLED:
        return True
    try:
        import importlib

        parser_module = importlib.import_module("gdtoolkit.parser.parser")
        from gdtoolkit.parser.parser import Parser
    except ImportError:
        return False
    if getattr(Parser._get_parser, "_gqt_grammar_override", False):
        _INSTALLED = True
        return True

    original = Parser._get_parser

    def _get_parser_with_grammar(self, name, add_metadata=False,
                                 grammar_filename="gdscript.lark"):
        if os.path.basename(str(grammar_filename)) == "gdscript.lark":
            return _build_patched_parser(add_metadata)
        # comments.lark 与其它 grammar 原样委托上游原方法。
        return original(self, name, add_metadata, grammar_filename)

    _get_parser_with_grammar._gqt_grammar_override = True
    _get_parser_with_grammar.__wrapped__ = original
    Parser._get_parser = _get_parser_with_grammar

    # 半补丁窗口：包导入前已实体化的上游语法解析器删除重建
    # （CachedProperty 落在实例 __dict__，删除后属性经 wrap 重算）。
    singleton = parser_module.parser
    for attr in ("_parser", "_parser_with_metadata"):
        if attr in singleton.__dict__:
            del singleton.__dict__[attr]
    _INSTALLED = True
    return True


def _installed_grammar_text() -> str:
    import importlib

    parser_module = importlib.import_module("gdtoolkit.parser.parser")
    directory = Path(parser_module.__file__).parent
    return (directory / "gdscript.lark").read_text(encoding="utf-8")


def _patched_grammar_text() -> str:
    """安装版语法文本 → 注入扩写规则；锚点缺失/重复即具名漂移。"""
    import importlib

    text = _installed_grammar_text()
    if ANCHOR_RULE not in text and PATCHED_RULE in text:
        # 已含新规则的语法（上游合入后）——no-op 分支，原文本直出。
        return text
    count = text.count(ANCHOR_RULE)
    if count != 1:
        from importlib.metadata import version as _version

        version = _version("gdtoolkit")
        raise GrammarDriftError(
            f"gdtoolkit grammar drift: expected exactly one anchor rule "
            f"{ANCHOR_RULE!r} in gdscript.lark, found {count} "
            f"(gdtoolkit version={version}) — the D-003 grammar override "
            "refuses to parse; update or remove the override module "
            "(see ADR-0026)")
    return text.replace(ANCHOR_RULE, PATCHED_RULE)


def _grammar_namespace_dir() -> Path:
    try:
        uid = f"-{os.getuid()}"
    except AttributeError:  # 非 POSIX
        uid = ""
    return Path(tempfile.gettempdir()) / f"gqt-gd2py-grammar{uid}"


def _patched_grammar_file() -> Path:
    """补丁文本落盘（内容哈希命名、tmp + os.replace 原子写）→ 返回路径。

    命名哈希用 blake2b（内容寻址命名，非数据摘要）：sha256 惯用式实现
    按仓库纪律只存于 digest.py（test_digest_is_single_implementation）。
    """
    text = _patched_grammar_text()
    digest = hashlib.blake2b(text.encode("utf-8"), digest_size=8).hexdigest()
    target = _grammar_namespace_dir() / f"gdscript-{digest}.lark"
    if target.is_file():
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.parent / f".{target.name}.tmp-{os.getpid()}"
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, target)
    return target


def _build_patched_parser(add_metadata: bool):
    """复刻上游 `_get_parser` 的全部 Lark 构建选项，仅三处不同：
    grammar 用补丁文本、cache=False（不落 pickle，上游缓存零污染）。
    上游 4.5.0 的 `_get_parser` 签名无法传 cache=False，故在此按上游
    选项逐项复刻（选项漂移由锚点断言与 ADR-0026 退出条件兜住）。"""
    from gdtoolkit.parser.gdscript_indenter import GDScriptIndenter
    from lark import Lark

    return Lark.open(
        str(_patched_grammar_file()),
        parser="lalr",
        start="start",
        postlex=GDScriptIndenter(),  # type: ignore
        propagate_positions=add_metadata,
        maybe_placeholders=False,
        cache=False,
        regex=True,
    )
