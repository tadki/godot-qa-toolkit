"""SEE-1772 I12：git 目标推导域（mutation 的 .gd 目标面）——自入口壳
``cli_mutation_targets`` 迁入。

git diff 改动名收集、scope 全集缝、目标解析与归一、零目标 dry-run 计划
构造。共享契约面经 ``cli_envelope.X`` 晚绑定；measurement.classify 耦合
（gd_universe 调用 + ScopeError 包装）不进本模块——生产宇宙经
``universe_provider`` 参数由调用方注入（惰性调用，保持 git 采集先行的
既有失败优先序）。"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

from .. import cli_envelope

FILE_LINES_RE = re.compile(r"^(?P<file>.+\.gd)#(?P<spec>[0-9][0-9,\-]*)$")


class MutationTargetsUnavailable(ValueError):
    """git diff 派生不可用（非 git 仓 / git 失败 / 无目标 / 全非生产）。

    ValueError 族（既有派生钉保持 raises-ValueError）；code/fix 供
    dry-run 的 plan_blocked 信封随原因出具文案（复核返工顺手项：
    非 git 仓、scope 规则不可读不得套「改产品文件」）。"""

    def __init__(self, code: str, message: str, fix: str):
        super().__init__(message)
        self.code = code
        self.fix = fix


def git_diff_changed_names(root: str) -> list[str]:
    """git diff HEAD（含暂存+未暂存）并上未跟踪文件——git_diff_targets
    的收集前半（原内联段搬移）。"""
    def _git(*argv: str) -> subprocess.CompletedProcess:
        # 不递归子模块：KOL 等仓的 vendor 子模块常是未初始化/断链 gitlink，
        # 递归会 fatal: not a git repository 并让整轮 diff 失败。
        return subprocess.run(
            ["git", "-C", root, "-c", "submodule.recurse=false", *argv],
            capture_output=True, text=True)

    top = _git("rev-parse", "--show-toplevel")
    if top.returncode != 0:
        raise MutationTargetsUnavailable(
            "mutation_targets_not_git",
            f"not a git repository under {root}; no-arg mutation requires git "
            f"diff (pass files explicitly)",
            "run inside a git checkout, or pass target files explicitly")
    changed = _git("diff", "--name-only", "--diff-filter=ACMR",
                   "--relative", "--ignore-submodules=all", "HEAD")
    if changed.returncode != 0:
        raise MutationTargetsUnavailable(
            "git_diff_failed",
            f"git diff HEAD failed under {root}: {changed.stderr.strip()[:240]}",
            "inspect the git failure, or pass target files explicitly")
    untracked = _git("ls-files", "--others", "--exclude-standard")
    return [ln.strip() for ln in
            (changed.stdout + "\n" + untracked.stdout).splitlines()
            if ln.strip()]


def scope_universe_or_fail(root: str,
                           universe_provider: Callable[[str], set[str]]) -> set[str]:
    """生产宇宙获取缝（I12 规则 3：本模块不 import measurement.classify）。

    classify 耦合——gd_universe 调用与 ScopeError→MutationTargetsUnavailable
    包装——由调用方注入的 ``universe_provider`` 承担：``universe_provider(root)``
    返回生产宇宙集合（生产 .gd 的 ``res://`` 名集合），provider 自身负责把
    范围规则不可读包装成 MutationTargetsUnavailable。provider 惰性调用，
    保持 git 采集先行的既有失败优先序。"""
    return universe_provider(root)


def git_diff_targets(root: str,
                     universe_provider: Callable[[str], set[str]]) -> list[str]:
    """无位置参数时按 git diff 推导目标（§SPEC-020）。

    基准：HEAD（工作区相对 HEAD 的已跟踪改动，含暂存+未暂存）并上未跟踪的
    .gd 文件。非 Git 仓库 / git 失败 / 无改动 → MutationTargetsUnavailable
    （ValueError 族，fail-loud；携带 plan 用的 code/fix 文案——复核返工
    顺手项：fix 文案随原因走，不套「改产品文件」）。

    ``universe_provider(root)`` 返回生产宇宙集合（见 scope_universe_or_fail）。"""
    names = git_diff_changed_names(root)

    def _in_scope(name: str) -> bool:
        parts = name.split("/")
        # 排除隐藏目录（.qa-cache/.gqt-attr-select/.godot 等工具产物）与
        # vendored addons/——它们不是被测项目源码，纳入会污染默认目标集。
        if any(p.startswith(".") for p in parts):
            return False
        return not (parts and parts[0] == "addons")

    # SEE-1667 R-BUG-7：派生目标按项目自己的 scope 分类过滤（classify
    # 的生产宇宙）。测试类/非生产 .gd 不是变异目标：宇宙门按构造不可能
    # 把它们纳入，留着只会以 target_not_in_map_universe 的「refresh the
    # map」假指引收场。
    universe = scope_universe_or_fail(root, universe_provider)

    files: list[str] = []
    skipped: list[str] = []
    for name in sorted(dict.fromkeys(names)):
        if not (name.endswith(".gd") and _in_scope(name)
                and (Path(root) / name).is_file()):
            continue
        if f"res://{name}" not in universe:
            skipped.append(name)
            continue
        if name not in files:
            files.append(name)
    if skipped:
        print(f"mutation: skipped non-production changed files (outside "
              f"the scope universe): {skipped}", file=sys.stderr)
    if not files:
        if skipped:
            raise MutationTargetsUnavailable(
                "mutation_targets_missing",
                "no mutation targets from git diff HEAD — changed .gd "
                "files are all outside the production scope universe "
                f"(tests/non-production): skipped={skipped}; pass "
                "production files explicitly",
                "change or add a production .gd file, or pass target "
                "files explicitly")
        raise MutationTargetsUnavailable(
            "mutation_targets_missing",
            "no changed .gd files from git diff HEAD (nothing to mutate); "
            "pass files explicitly",
            "change or add a production .gd file, or pass target files "
            "explicitly")
    return files


def normalize_mutation_targets(args: argparse.Namespace,
                               universe_provider: Callable[[str], set[str]]) -> int | None:
    """把 positionals 归一为单一 `<file>#<lines>` 卡尺或 git diff 目标集。

    - 形如 `<file>.gd#10-20,30` 的位置参数 → 单文件行级卡尺（与 `--lines` 冲突
      fail-loud；不可与普通文件混用）。
    - 无位置参数 → git diff 推导。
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
        args.files = git_diff_targets(args.project_root, universe_provider)
    except ValueError as e:
        # SEE-1667 R-BUG-4：dry-run 的首用路径（先拿 plan 看问题清单与
        # 成本）在无派生目标时仍以 plan_blocked 形态给出 plan（exit code
        # 保持 1，与 contract.md fail-loud 及 --lines 零位点先例一致）；
        # 非 dry-run 的既有错误信封不变。
        if getattr(args, "dry_run", False):
            return cli_envelope._emit(dry_run_no_targets_plan(args, e))
        return cli_envelope.emit_error('mutation', str(e))
    return None


def dry_run_no_targets_plan(args: argparse.Namespace,
                            err: "MutationTargetsUnavailable | ValueError") -> dict:
    """无派生目标 dry-run 的 plan_blocked 信封：static_plan 支持无目标；
    缺目标作为 error 级 plan 问题具名列出（先例：tests_glob_target_missing；
    failures reason 与 plan 门信封同构——`{code}: {evidence}`）。"""
    from .plancheck import static_plan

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
    from .plancheck import build_plan_blocked_payload
    evidence_json = json.dumps({"reason": reason}, ensure_ascii=False)
    return build_plan_blocked_payload(plan, failures=[
        {"reason": f"{code}: {evidence_json}"}])


def mutation_target_hint(args: argparse.Namespace) -> "str | None":
    raw_files = list(getattr(args, "files", []) or [])
    if not raw_files:
        return None
    m = FILE_LINES_RE.match(raw_files[0])
    return m.group("file") if m else raw_files[0]
