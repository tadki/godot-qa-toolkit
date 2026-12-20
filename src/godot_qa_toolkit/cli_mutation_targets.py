"""SEE-1772 §SPEC-007 I12：mutation 目标推导（薄包装层）。

实现已下沉至 ``mutation.target_derivation``（公开名）；本模块保留旧
私有名别名供 cli.py 再导出链与既有测试 patch 点继续生效。measurement
.classify 耦合（gd_universe 调用 + ScopeError→MutationTargetsUnavailable
包装）按 I12 规则 3 留在入口壳，经 ``universe_provider`` 注入派生域
（派生域不 import classify；provider 惰性调用，保持 git 采集先行的
既有失败优先序）。cli_mutation 的 1 位置参数调用点与既有测试的
``cli._git_diff_targets(root)`` 直调面经本壳保持不变。"""

from __future__ import annotations

import argparse

from .mutation.target_derivation import (
    FILE_LINES_RE as _FILE_LINES_RE,
    MutationTargetsUnavailable,
    dry_run_no_targets_plan as _dry_run_no_targets_plan,
    git_diff_changed_names as _git_diff_changed_names,
    git_diff_targets as _git_diff_targets_impl,
    mutation_target_hint as _mutation_target_hint,
    normalize_mutation_targets as _normalize_mutation_targets_impl,
)


def _scope_universe_or_fail(root: str) -> set[str]:
    """R-BUG-7：classify 生产宇宙（Zero discovery——不做路径推断）；
    范围规则不可读具名失败。classify 耦合留壳（I12 规则 3），作为
    ``universe_provider`` 注入派生域。"""
    from .measurement.classify import ScopeError, gd_universe
    try:
        return set(gd_universe(root))
    except ScopeError as e:
        raise MutationTargetsUnavailable(
            "scope_rules_unreadable",
            f"scope rules unreadable under {root}: {e}",
            "fix the scope rules (.gqt-scope.json), or pass target files "
            "explicitly") from e


def _git_diff_targets(root: str) -> list[str]:
    """无位置参数时按 git diff 推导目标（§SPEC-020）——注入生产宇宙
    provider 后委托派生域。"""
    return _git_diff_targets_impl(root, _scope_universe_or_fail)


def _normalize_mutation_targets(args: argparse.Namespace) -> int | None:
    """positionals 归一为单一 `<file>#<lines>` 卡尺或 git diff 目标集
    （委托派生域；注入生产宇宙 provider）。"""
    return _normalize_mutation_targets_impl(args, _scope_universe_or_fail)
