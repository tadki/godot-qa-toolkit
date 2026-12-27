"""SEE-1772 §SPEC-007 I12：mutation 目标推导入口壳（薄包装层）。

git 目标派生实现在 ``mutation.target_derivation``（公开名
MutationTargetsUnavailable / git_diff_changed_names / git_diff_targets，
本模块薄别名再导出供 cli.py 再导出链与既有测试 patch 点继续生效）。
入口职责留本壳：``<file>#<lines>`` 卡尺解析（FILE_LINES_RE）、positionals
归一、零目标 dry-run plan 信封、target hint；失败信封与 plan 输出经
``cli_envelope``（emit_error / _emit）晚绑定。measurement.classify 耦合
（gd_universe 调用 + ScopeError→MutationTargetsUnavailable 包装）按 I12
规则 3 留入口壳，经 ``universe_provider`` 注入派生域（派生域不 import
classify；provider 惰性调用，保持 git 采集先行的既有失败优先序）。
cli_mutation 的 1 位置参数调用点与既有测试的 ``cli._git_diff_targets
(root)`` 直调面经本壳保持不变。"""

from __future__ import annotations

import argparse
import json
import re

from godot_qa_toolkit import cli_envelope
from godot_qa_toolkit.mutation.target_derivation import (
    MutationTargetsUnavailable,
    git_diff_changed_names as _git_diff_changed_names,  # noqa: F401 — 再导出
    git_diff_targets as _git_diff_targets_impl,
)

FILE_LINES_RE = re.compile(r"^(?P<file>.+\.gd)#(?P<spec>[0-9][0-9,\-]*)$")
# 旧私有名别名：cli.py 再导出链与既有测试 patch 点的既有形态。
_FILE_LINES_RE = FILE_LINES_RE


def _scope_universe_or_fail(root: str) -> set[str]:
    """R-BUG-7：classify 生产宇宙（Zero discovery——不做路径推断）；
    范围规则不可读具名失败。classify 耦合留壳（I12 规则 3），作为
    ``universe_provider`` 注入派生域。"""
    from godot_qa_toolkit.measurement.classify import ScopeError, gd_universe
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
    """把 positionals 归一为单一 `<file>#<lines>` 卡尺或 git diff 目标集。

    - 形如 `<file>.gd#10-20,30` 的位置参数 → 单文件行级卡尺（与 `--lines` 冲突
      fail-loud；不可与普通文件混用）。
    - 无位置参数 → git diff 推导（生产宇宙 provider 注入派生域）。
    返回 int 表示已发布错误，None 表示 `args.files` 已就绪。"""
    raw = list(getattr(args, "files", []) or [])
    addressed: list[tuple[str, str]] = []
    plain: list[str] = []
    for token in raw:
        m = FILE_LINES_RE.match(token)
        (addressed.append((m.group("file"), m.group("spec")))
         if m else plain.append(token))
    if addressed:
        if len(addressed) > 1 or plain:
            msg = ("<file>#<lines> addresses a single file and cannot be mixed "
                   "with other targets")
            return cli_envelope.emit_error('mutation', msg)
        file_path, spec = addressed[0]
        if getattr(args, "lines", None) and args.lines != spec:
            msg = ("conflicting line selection: <file>#<lines> and --lines differ")
            return cli_envelope.emit_error('mutation', msg)
        args.lines = spec
        args.files = [file_path]
        return None
    if plain:
        args.files = plain
        return None
    try:
        args.files = _git_diff_targets(args.project_root)
    except ValueError as e:
        # SEE-1667 R-BUG-4：dry-run 的首用路径（先拿 plan 看问题清单与
        # 成本）在无派生目标时仍以 plan_blocked 形态给出 plan（exit code
        # 保持 1，与 contract.md fail-loud 及 --lines 零位点先例一致）；
        # 非 dry-run 的既有错误信封不变。
        if getattr(args, "dry_run", False):
            return cli_envelope._emit(_dry_run_no_targets_plan(args, e))
        return cli_envelope.emit_error('mutation', str(e))
    return None


def _dry_run_no_targets_plan(args: argparse.Namespace,
                             err: "MutationTargetsUnavailable | ValueError") -> dict:
    """无派生目标 dry-run 的 plan_blocked 信封：static_plan 支持无目标；
    缺目标作为 error 级 plan 问题具名列出（先例：tests_glob_target_missing；
    failures reason 与 plan 门信封同构——`{code}: {evidence}`）。"""
    from godot_qa_toolkit.mutation.plancheck import build_plan_blocked_payload, static_plan

    code = getattr(err, "code", "mutation_targets_missing")
    fix = getattr(err, "fix",
                  "change or add a production .gd file, or pass target "
                  "files explicitly")
    reason = str(err)
    plan = static_plan(args.project_root, None,
                       getattr(args, "tests", None))
    plan["problems"].append({
        "severity": "error",
        "code": code,
        "level": "P0",
        "source": "git diff HEAD (no positional files)",
        "evidence": {"reason": reason},
        "fix": fix,
        "auto_prepare_covered": False,
    })
    # SEE-1772 §SPEC-007 I6：信封构造收口 plancheck 公开单源
    #（failures 同形："{code}: {evidence_json}"，evidence=原始 reason 包装）。
    evidence_json = json.dumps({"reason": reason}, ensure_ascii=False)
    return build_plan_blocked_payload(plan, failures=[
        {"reason": f"{code}: {evidence_json}"}])


def _mutation_target_hint(args: argparse.Namespace) -> "str | None":
    raw_files = list(getattr(args, "files", []) or [])
    if not raw_files:
        return None
    m = FILE_LINES_RE.match(raw_files[0])
    return m.group("file") if m else raw_files[0]
