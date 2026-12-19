"""Unified CLI for godot-qa-toolkit (SEE-1268 M1; SEE-1583 hierarchy).

Every subcommand emits the unified JSON contract:
    {"tool": ..., "ok": bool, "summary": {...}, "failures": [...]}

Exit code is 0 on ok, 1 on any failure — the machine verdict consumers rely on.
SEE-1583 groups the surface into four top-level entries — `gherkin`,
`mutation`, `measure` (all measurement/scoring/diagnostics faces) and
`doctor`. Old top-level entries are gone without aliases or deprecation
shims: unknown names exit 2 via argparse. SEE-1624 D-n3：旧 acceptance
前缀 flags 全量改 `--gherkin-*`，旧 CLI 别名不恢复，旧 flag exit 2。"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from .doctor import cmd_doctor
from .grammar_override import GrammarDriftError
from .gutrun import cmd_gut_run, gutrun_jobs_type
# complexity/coverage/mutation are imported lazily inside their cmd_* handlers:
# they pull in gdtoolkit, so a gdtoolkit-less environment (e.g. a minimal CI
# runner) must still start the CLI (§SPEC-114, SEE-1367).


def _godot_bin_ready(project_root: Path,
                     cmd: str | None = None) -> tuple[str, bool, str]:
    """§SPEC-075/076/078：解析 godot 启动命令并做同源启动校验（存在性+
    执行位+exec-format+shebang 解释器）——校验条件与子进程实际拉起条
    件一致。核心实现为 gutexec.engine.godot_launch_issue（§SPEC-078 M3
    同源：measurement 与 mutation/measure coverage/gherkin 共用同一校验函数）。

    - 相对路径按子进程 cwd（= project_root）解析后校验（消除 CLI cwd
      与子进程 cwd 的漂移窗口，R32-M 形态 1）；
    - 裸名走继承 PATH 查找（与 subprocess 语义一致，§SPEC-077）；
    - 「有执行位但内容不可执行」及「#! 头解释器不可用」→ 拒绝
      （R32-M 形态 2 + §SPEC-078 M1——OS exec 会抛裸 traceback）。
    返回 (cmd, ok, reason)；reason 仅供诊断消息。cmd 参数供测试注入。"""
    from .gutexec.engine import godot_command, godot_launch_issue

    if cmd is None:
        cmd = godot_command()
    _, reason = godot_launch_issue(str(project_root), cmd)
    return cmd, not reason, reason


def _emit_godot_unavailable(tool: str, cmd: str, reason: str = "") -> int:
    detail = f": {reason}" if reason else ""
    return _emit({"tool": tool, "ok": False,
                  "summary": {"error": f"godot binary not found or not "
                                       f"executable: {cmd}{detail} "
                                       f"(set GQT_GODOT_BIN or --godot-bin)"},
                  "failures": [{"reason": "godot binary unavailable"}]})


def _emit(result: dict) -> int:
    json.dump(result, sys.stdout, ensure_ascii=False, indent=2)
    sys.stdout.write("\n")
    return 0 if result["ok"] else 1


def _error_envelope(tool: str, msg: str) -> dict:
    """统一失败信封（tool / ok=false / summary.error / failures[].reason）。
    键序即 stdout 键序——各叶子命令的具名失败出口共用此同形构造；
    summary.error 与 failures[].reason 文案不同的出口（如 registry-diff
    形态拒绝）不在此形内，保持就地构造。"""
    return {"tool": tool, "ok": False,
            "summary": {"error": msg},
            "failures": [{"reason": msg}]}


def _lark_unexpected_input() -> "tuple[type, ...]":
    """lark 解析异常族（UnexpectedCharacters/UnexpectedToken 的公共基类）。

    延迟导入保持 §SPEC-114 最小 CI 面（gdtoolkit/lark 缺席环境不因本
    except 分支收集失败）。"""
    from lark.exceptions import UnexpectedInput
    return (UnexpectedInput,)


def _apply_godot_bin_or_contract(tool: str, args: argparse.Namespace) -> int | None:
    """§SPEC-1525-002：--godot-bin 命令级覆盖注入（> GQT_GODOT_BIN > PATH），
    显式配置错误 → 统一 JSON 错误契约（ok:false，与既有 BinaryConfigError
    出口同形态）。返回 None 表示继续派发；返回 int 为已完成的错误响应。

    修复轮 F-1/F-2（hardener 上报）：注入后立即 refresh 重判——(a) 显式 env
    非法路径在此早验证并转契约，先于 gherkin/measure coverage 的 GUT/重放等任何其他
    校验（不得被掩盖、不得裸 traceback，与 mutation 同形态）；(b) 同进程切换
    二进制后 binary kind 必须重钉，--path 形态与 timing 键成分取覆盖后真实
    类型（与 mutation 既有 refresh 语义对齐）。"""
    from .gutexec.engine import (
        BinaryConfigError,
        apply_godot_bin_override,
        detect_binary_kind,
        resolve_env_godot_bin_relative,
    )

    try:
        # §SPEC-078 M2：flag/env 显式相对路径统一在入口按子进程 cwd
        # （project_root）解析校验——project-only 有效配置不得按 CLI
        # cwd 误拒；解析后的绝对路径写回 env 供后续链与子进程共用。
        # 无 project_root 的直调方（F-1/F-2 单元契约）保持原语义。
        project_root = getattr(args, "project_root", None)
        base_dir = str(project_root) if project_root is not None else None
        apply_godot_bin_override(getattr(args, "godot_bin", None),
                                 base_dir=base_dir)
        if base_dir is not None:
            resolve_env_godot_bin_relative(base_dir)
        detect_binary_kind(refresh=True)
    except BinaryConfigError as e:
        return _emit({
            "tool": tool,
            "ok": False,
            "summary": {"error": str(e)},
            "failures": [{"reason": str(e)}],
        })
    return None


def _resolve_project_root_or_contract(tool: str, args: argparse.Namespace,
                                      *, target: str | None = None) -> int | None:
    """§SPEC-019：统一项目根解析（显式优先 → 目标/CWD 向上发现）。

    成功时把解析结果写回 `args.project_root`（后续链路沿用字符串形态），
    失败时返回已发布的 JSON 错误码（fail-loud）。"""
    from .projectroot import ProjectRootError, resolve_project_root

    try:
        root = resolve_project_root(getattr(args, "project_root", None),
                                    target=target)
    except ProjectRootError as e:
        return _emit({"tool": tool, "ok": False,
                      "summary": {"error": str(e)},
                      "failures": [{"reason": str(e)}]})
    args.project_root = str(root)
    return None


def _bootstrap_import_or_contract(tool: str, args: argparse.Namespace,
                                  root: str | None = None) -> int | None:
    """零配置：新鲜检出缺 `.godot` 时自动导入一次（失败 fail-loud）。

    `root` 缺省用 `args.project_root`；gherkin 的 `directory` 位置参数
    形态传入实际项目根（CR-2：引导作用的根与引擎运行的根一致）。"""
    from .projectroot import ImportBootstrapError, ensure_import_cache

    try:
        ensure_import_cache(root if root is not None else args.project_root,
                            godot_bin=getattr(args, "godot_bin", None))
    except ImportBootstrapError as e:
        return _emit({"tool": tool, "ok": False,
                      "summary": {"error": str(e)},
                      "failures": [{"reason": str(e)}]})
    return None


def _gherkin_import_cache_gate(args: argparse.Namespace,
                               root: str | None = None) -> int | None:
    """A-BUG-06：导入缓存不全又没走成导入引导时（GQT_AUTO_IMPORT=0 显式
    关断），失败原因指向导入缓存缺失本身——不再只有 validator 的
    `V2: harness smoke_check red`（A-081 起点）。非 Godot 目录无此门。
    `root` 缺省用 `args.project_root`（CR-2：directory 形态传实际根）。"""
    from .mutation.shadow import SlotProvisionError, require_import_cache

    try:
        require_import_cache(
            root if root is not None else args.project_root)
    except SlotProvisionError as e:  # CR-4：只收缓存判据失败，不吞意外
        return _emit({"tool": "gherkin", "ok": False,
                      "summary": {"error": str(e)},
                      "failures": [{"reason": str(e)}]})
    return None


# `<file>#<lines>`：行级地址写法（file 必须以 .gd 结尾，spec 为单行/区间/多段）。
_FILE_LINES_RE = re.compile(r"^(?P<file>.+\.gd)#(?P<spec>[0-9][0-9,\-]*)$")


class MutationTargetsUnavailable(ValueError):
    """git diff 派生不可用（非 git 仓 / git 失败 / 无目标 / 全非生产）。

    ValueError 族（既有派生钉保持 raises-ValueError）；code/fix 供
    dry-run 的 plan_blocked 信封随原因出具文案（复核返工顺手项：
    非 git 仓、scope 规则不可读不得套「改产品文件」）。"""

    def __init__(self, code: str, message: str, fix: str):
        super().__init__(message)
        self.code = code
        self.fix = fix


def _git_diff_changed_names(root: str) -> list[str]:
    """git diff HEAD（含暂存+未暂存）并上未跟踪文件——_git_diff_targets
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


def _scope_universe_or_fail(root: str) -> set[str]:
    """R-BUG-7：classify 生产宇宙（Zero discovery——不做路径推断）；
    范围规则不可读具名失败（原内联段搬移）。"""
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
    """无位置参数时按 git diff 推导目标（§SPEC-020）。

    基准：HEAD（工作区相对 HEAD 的已跟踪改动，含暂存+未暂存）并上未跟踪的
    .gd 文件。非 Git 仓库 / git 失败 / 无改动 → MutationTargetsUnavailable
    （ValueError 族，fail-loud；携带 plan 用的 code/fix 文案——复核返工
    顺手项：fix 文案随原因走，不套「改产品文件」）。"""
    names = _git_diff_changed_names(root)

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
    universe = _scope_universe_or_fail(root)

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


def _normalize_mutation_targets(args: argparse.Namespace) -> int | None:
    """把 positionals 归一为单一 `<file>#<lines>` 卡尺或 git diff 目标集。

    - 形如 `<file>.gd#10-20,30` 的位置参数 → 单文件行级卡尺（与 `--lines` 冲突
      fail-loud；不可与普通文件混用）。
    - 无位置参数 → git diff 推导。
    返回 int 表示已发布错误，None 表示 `args.files` 已就绪。"""
    raw = list(getattr(args, "files", []) or [])
    addressed: list[tuple[str, str]] = []
    plain: list[str] = []
    for token in raw:
        m = _FILE_LINES_RE.match(token)
        (addressed.append((m.group("file"), m.group("spec")))
         if m else plain.append(token))
    if addressed:
        if len(addressed) > 1 or plain:
            msg = ("<file>#<lines> addresses a single file and cannot be mixed "
                   "with other targets")
            return _emit({"tool": "mutation", "ok": False,
                          "summary": {"error": msg},
                          "failures": [{"reason": msg}]})
        file_path, spec = addressed[0]
        if getattr(args, "lines", None) and args.lines != spec:
            msg = ("conflicting line selection: <file>#<lines> and --lines differ")
            return _emit({"tool": "mutation", "ok": False,
                          "summary": {"error": msg},
                          "failures": [{"reason": msg}]})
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
            return _emit(_dry_run_no_targets_plan(args, e))
        return _emit({"tool": "mutation", "ok": False,
                      "summary": {"error": str(e)},
                      "failures": [{"reason": str(e)}]})
    return None


def _dry_run_no_targets_plan(args: argparse.Namespace,
                             err: "MutationTargetsUnavailable | ValueError") -> dict:
    """无派生目标 dry-run 的 plan_blocked 信封：static_plan 支持无目标；
    缺目标作为 error 级 plan 问题具名列出（先例：tests_glob_target_missing；
    failures reason 与 plan 门信封同构——`{code}: {evidence}`）。"""
    from .mutation.plancheck import static_plan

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
    evidence_json = json.dumps({"reason": reason}, ensure_ascii=False)
    return {"tool": "mutation", "ok": False,
            "summary": {"error": "plan_blocked", "plan": plan},
            "failures": [{"reason": f"{code}: {evidence_json}"}]}


def _add_godot_bin_arg(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--godot-bin", default=None,
                        help="per-command Godot binary override; priority: this flag > "
                             "GQT_GODOT_BIN env > PATH")


def _gherkin_compile(args: argparse.Namespace) -> int:
    from pathlib import Path as _P

    from .gherkin.addon import AddonError, compile_preflight, resolve_feature
    from .gherkin.compile import compile_feature
    from .gherkin.suite import (SuiteError, compile_keys_auto_suite,
                               compile_keys_to_suite)

    keys = getattr(args, "keys", None)
    out_dir = getattr(args, "out_dir", None)
    if args.feature and keys is not None:
        # SEE-1769 §SPEC-005：两个互斥选择器同时给出 → 任何写入前具名失败，
        # 不静默丢弃显式参数（与「needs <feature> or --keys」同形）。
        error = ("gherkin compile accepts either <feature> or --keys, "
                 "not both — pass exactly one selector")
        return _emit({
            "tool": "gherkin", "ok": False,
            "summary": {"error": error},
            "failures": [{"reason": error}],
        })
    if not args.feature and keys:
        # §SPEC-035 keys 模式：目录即选择集。§SPEC-016 / C1-R2 纪律：
        # 自动创建的私有目录在任一失败路径回收（零残留）；显式 out-dir
        # 由调用方持有——校验（schema 握手 + key 解析）先于任何写入，
        # 不建也不删调用方目录。AddonError 收口进统一 JSON 契约。
        key_list = [k.strip() for k in keys.split(",") if k.strip()]
        try:
            if out_dir:
                compile_preflight(args.project_root)
                for k in key_list:
                    resolve_feature(args.project_root, k)
                rec = compile_keys_to_suite(args.project_root, key_list,
                                            _P(out_dir).resolve())
            else:
                rec = compile_keys_auto_suite(args.project_root, key_list)
        except SuiteError as e:
            return _emit({
                "tool": "gherkin", "ok": False,
                "summary": {"error": str(e), "suite_error": True},
                "failures": [{"reason": f"suite_error: {e}"}],
            })
        except AddonError as e:
            return _emit({
                "tool": "gherkin", "ok": False,
                "summary": {"error": str(e), "addon_error": True},
                "failures": [{"reason": f"addon_error: {e}"}],
            })
        return _emit({
            "tool": "gherkin", "ok": True,
            "summary": {
                "mode": "private-suite",
                "keys": rec["keys"],
                "suite_dir": rec["suite_dir"],
                "wrote": [f"generated/test_{k}.gd" for k in rec["keys"]],
            },
            "failures": [],
        })
    if not args.feature:
        return _emit({
            "tool": "gherkin", "ok": False,
            "summary": {"error": "gherkin compile needs <feature> or --keys"},
            "failures": [{"reason": "gherkin compile needs <feature> or "
                                    "--keys"}],
        })
    clean_report: dict = {}
    suite, error = compile_feature(
        args.feature, args.project_root,
        write=args.write, clean=not args.no_clean, out_dir=out_dir,
        clean_report=clean_report)
    if error is not None:
        return _emit({
            "tool": "gherkin", "ok": False,
            "summary": {"error": error["reason"]},
            "failures": [error],
        })
    wrote = []
    summary = {
        "feature": suite.ir["feature"],
        "feature_key": suite.feature_key,
        "cases": len(suite.ir["cases"]),
        "ir_hash": suite.manifest["ir_hash"],
    }
    if args.write:
        if out_dir:
            base = _P(out_dir).resolve().relative_to(
                _P(args.project_root).resolve()).as_posix()
            wrote = [
                f"{base}/ir/{suite.feature_key}.json",
                f"{base}/generated/test_{suite.feature_key}.gd",
                f"{base}/generated/gherkin_worker.gd",
                f"{base}/generated/{suite.feature_key}.manifest.json",
            ]
        else:
            wrote = [
                f"gherkin/ir/{suite.feature_key}.json",
                f"gherkin/generated/test_{suite.feature_key}.gd",
                "gherkin/generated/gherkin_worker.gd",
                f"gherkin/generated/{suite.feature_key}.manifest.json",
            ]
            # SEE-1665 §SPEC-001：clean 披露——被清理/被保留的对象具名
            # 可查（待运行自有套件保留不静默，A-041）。
            summary["clean"] = {
                "removed": clean_report.get("removed", []),
                "kept_unowned": clean_report.get("kept_unowned", []),
                "kept_owned_suites": clean_report.get(
                    "kept_owned_suites", []),
            }
    summary["wrote"] = wrote
    return _emit({
        "tool": "gherkin", "ok": True,
        "summary": summary,
        "failures": [],
    })


def _gherkin_domain_precheck(args: argparse.Namespace) -> int | None:
    """§SPEC-016（Final Review #6）：域检查（重放/键解析/schema）先于二进制
    配置校验——篡改产物 + 非法 --godot-bin 时必须先报域错误，不得被环境
    错误抢占。纯本地检查，零 Godot 进程。返回 int 表示已完成的错误响应。"""
    from pathlib import Path as _P

    from .gherkin.addon import AddonError, compile_preflight, resolve_feature
    from .gherkin.run import GherkinRunError, replay_check
    from .gherkin.suite import SuiteError, ensure_suite_dir_in_project
    root = getattr(args, "directory", None) or args.project_root
    root_p = _P(root)
    if getattr(args, "suite_dir", None):
        # §SPEC-019 DEF-2：containment 必须先于一切读取（含重放）——项目外
        # suite-dir 具名失败，不 glob、不 replay。
        try:
            ensure_suite_dir_in_project(root_p, args.suite_dir)
        except SuiteError as e:
            return _emit({
                "tool": "gherkin", "ok": False,
                "summary": {"error": str(e), "suite_error": True},
                "failures": [{"reason": f"suite_error: {e}"}],
            })
    schema_exists = (root_p / "addons" / "gqt_gherkin" /
                      "schema.json").is_file()
    manifests = []
    if getattr(args, "suite_dir", None):
        manifests = sorted((_P(args.suite_dir) / "generated").glob(
            "*.manifest.json"))
    elif getattr(args, "key", None):
        manifests = [root_p / "gherkin" / "generated" /
                     f"{args.key}.manifest.json"]
        manifests = [m for m in manifests if m.is_file()]
    if not schema_exists and not manifests:
        # 无产物可比对域状态——不抢占既有二进制配置错误契约（§SPEC-1525）。
        return None
    try:
        if args.gherkin_command == "mutate":
            replay_check(root, args.key)
        elif getattr(args, "suite_dir", None):
            gen = _P(args.suite_dir) / "generated"
            for man in sorted(gen.glob("*.manifest.json")):
                replay_check(root, man.name.removesuffix(".manifest.json"),
                            suite_dir=args.suite_dir)
        elif getattr(args, "gherkin_probe_keys", None):
            keys = [k.strip() for k in str(args.gherkin_probe_keys).split(",")
                    if k.strip()]
            compile_preflight(root)
            for k in keys:
                resolve_feature(root, k)
        elif getattr(args, "key", None):
            replay_check(root, args.key)
    except (GherkinRunError, SuiteError, AddonError) as e:
        return _emit({
            "tool": "gherkin", "ok": False,
            "summary": {"error": str(e), "run_error": True},
            "failures": [{"reason": f"run_error: {e}"}],
        })
    return None


def cmd_gherkin(args: argparse.Namespace) -> int:
    from .gherkin.run import GherkinRunError, run_suite
    from .gherkin.suite import SuiteError, run_gherkin_probe, run_suite_dir

    if args.gherkin_command == "compile":
        return _gherkin_compile(args)
    # run / mutate：域检查先行（§SPEC-016），再解析二进制配置。
    domain = _gherkin_domain_precheck(args)
    if domain is not None:
        return domain
    early = _apply_godot_bin_or_contract("gherkin", args)
    if early is not None:
        return early
    # A-BUG-06（SEE-1668 §SPEC-001）：run / mutate 接上既有导入引导
    # （与 mutation / coverage / measure run 同一处实现）——全新克隆缺
    # `.godot` 时先自动导入一次，失败 fail-loud；compile 不引入引擎
    # 调用，故只接这两叶。逃生门（GQT_AUTO_IMPORT=0）语义不变。
    # CR-2（SEE-1668）：`directory` 位置参数是「alternative project
    # root」，引擎在它里面跑——引导与门必须作用同一根，不能恒用
    # `--project-root`（该形态下全新克隆此前拿不到导入引导）。
    # CR-10（SEE-1668）：compile 已在入口早退，此处 gherkin_command 恒为
    # run / mutate，恒真条件删除。
    root_for_gate = (getattr(args, "directory", None) or args.project_root)
    rc = _bootstrap_import_or_contract("gherkin", args, root=root_for_gate)
    if rc is not None:
        return rc
    rc = _gherkin_import_cache_gate(args, root=root_for_gate)
    if rc is not None:
        return rc
    # §SPEC-079 B：启动校验不在入口静态拦截（无 godot CI 形态的 mocked
    # 用例不得在 mock 生效前被打回），真实拉起点的 spawn_godot 统一把
    # 内核级启动失败转 BinaryConfigError，由下方领域 JSON 出口收口。
    from .gutexec.engine import BinaryConfigError
    probe_keys = getattr(args, "gherkin_probe_keys", None)
    suite_dir_arg = getattr(args, "suite_dir", None)
    if args.gherkin_command == "run" and (probe_keys or suite_dir_arg):
        if probe_keys and suite_dir_arg:
            return _emit({
                "tool": "gherkin", "ok": False,
                "summary": {"error": "--gherkin-probe-keys compiles its "
                                     "own private suite dir; --suite-dir "
                                     "is mutually exclusive"},
                "failures": [{"reason": "mutually exclusive flags"}],
            })
        try:
            if probe_keys:
                keys = [k.strip() for k in probe_keys.split(",")
                        if k.strip()]
                if not keys:
                    return _emit({
                        "tool": "gherkin", "ok": False,
                        "summary": {"error": "no keys parsed"},
                        "failures": [{"reason": "no keys parsed"}],
                    })
                probe = run_gherkin_probe(args.project_root, keys,
                                          timeout_s=args.timeout)
                # §SPEC-009/010（QA DEF-3 第四轮）：诊断键与默认 `--key`
                # 形态同位——输出顶层，summary 里不重复。
                from .gherkin.run import _with_gut_diagnostics
                summary = {k: v for k, v in probe.items()
                           if k != "gut_diagnostics"}
                return _emit(_with_gut_diagnostics(
                    {"tool": "gherkin", "ok": probe["suite_ok"],
                     "summary": summary, "failures": []},
                    probe.get("gut_diagnostics")))
            record = run_suite_dir(args.project_root, suite_dir_arg,
                                   timeout_s=args.timeout)
            from .gherkin.run import _with_gut_diagnostics
            summary = {k: v for k, v in record.items()
                       if k != "gut_diagnostics"}
            return _emit(_with_gut_diagnostics(
                {"tool": "gherkin", "ok": record["ok"],
                 "summary": summary, "failures": []},
                record.get("gut_diagnostics")))
        except BinaryConfigError as e:
            return _emit({
                "tool": "gherkin", "ok": False,
                "summary": {"error": str(e)},
                "failures": [{"reason": str(e)}],
            })
        except GherkinRunError as e:
            return _emit({
                "tool": "gherkin", "ok": False,
                "summary": {"error": str(e), "run_error": True},
                "failures": [{"reason": f"run_error: {e}"}],
            })
        except SuiteError as e:
            return _emit({
                "tool": "gherkin", "ok": False,
                "summary": {"error": str(e), "suite_error": True},
                "failures": [{"reason": f"suite_error: {e}"}],
            })
    if not args.key:
        return _emit({
            "tool": "gherkin", "ok": False,
            "summary": {"error": "--key is required without "
                                 "--suite-dir/--gherkin-probe-keys"},
            "failures": [{"reason": "--key is required"}],
        })
    try:
        if args.gherkin_command == "mutate":
            from .gherkin.mutate_runner import run_mutate
            return _emit(run_mutate(
                args.directory if args.directory else args.project_root,
                args.key, timeout_s=args.timeout, use_worker=args.worker))
        return _emit(run_suite(args.directory if args.directory
                               else args.project_root, args.key,
                               timeout_s=args.timeout))
    except BinaryConfigError as e:
        return _emit({
            "tool": "gherkin", "ok": False,
            "summary": {"error": str(e)},
            "failures": [{"reason": str(e)}],
        })
    except GherkinRunError as e:
        return _emit({
            "tool": "gherkin", "ok": False,
            "summary": {"error": str(e), "run_error": True},
            "failures": [{"reason": f"run_error: {e}"}],
        })


def cmd_measure_arch(args: argparse.Namespace) -> int:
    # gdtoolkit 依赖延迟导入（同 complexity/mutation——§SPEC-114 最小 CI 面）。
    from .arch.gate import run_arch_gate

    return _emit(run_arch_gate(args.paths))


def cmd_measure_complexity(args: argparse.Namespace) -> int:
    from .complexity.gate import GateConfig, run_gate

    # When --max is lowered below --warn, warn collapses with it: an explicit
    # strict max means "everything above max fails", nothing merely warns.
    warn = min(args.warn, args.max)
    config = GateConfig(warn_complexity=warn, max_complexity=args.max)
    return _emit(run_gate(args.paths, config))


def _mutation_target_hint(args: argparse.Namespace) -> "str | None":
    raw_files = list(getattr(args, "files", []) or [])
    if not raw_files:
        return None
    m = _FILE_LINES_RE.match(raw_files[0])
    return m.group("file") if m else raw_files[0]


def _p1_map_source_auto(args: argparse.Namespace,
                        map_blockers: list) -> bool:
    """SEE-1631 §SPEC-021：map 源判定基线（默认）下，map 缺失/过期是
    prepare 可自动补齐的阻断项——不再要求显式 --auto-prepare，由
    prepare 阶段自动续新（成功后进入 run；失败才具名 fail-loud）。"""
    from .mutation.verdict_source import baseline_source

    return bool(
        map_blockers
        and getattr(args, "select_mode", "line") != "full"
        and baseline_source() == "map")


def _p1_gate_continues(args: argparse.Namespace, p1: list) -> bool:
    """P1 门放行梯：dry-run/--auto-prepare、--select full、显式 --tests、
    无剩余 P1、目标文件不在盘上（交下游原错误契约）——任一命中即放行。"""
    from .source_io import anchor_to_project_root as _anchor

    if getattr(args, "dry_run", False) or getattr(args, "auto_prepare",
                                                  False):
        return False
    if getattr(args, "select_mode", "line") == "full":
        return False
    if getattr(args, "tests", None):
        return False
    if not p1:
        return False
    files = list(getattr(args, "files", []) or [])
    if not all(Path(_anchor(f, args.project_root)).is_file() for f in files):
        return False
    return True


def _p1_gate_notice(args: argparse.Namespace, p1: list) -> str:
    """P1 阻断的修复提示（定案 20 后无显式 map 只读形态）。

    C3-R28（L-C/B11）：`--auto-prepare` 只出现在它真能补的问题上——
    剩余 P1 里有 `auto_prepare_covered` 的问题才提示该旗标；补不了的
    （如 `gutconfig_missing`）只提示修复列表本身。"""
    if any(p.get("auto_prepare_covered") for p in p1):
        return ("preconditions missing — fix the listed items or rerun "
                "with --auto-prepare to build them automatically")
    return "preconditions missing — fix the listed items first"


def _p1_prepare_gate(args: argparse.Namespace, plan: dict) -> "int | None":
    """§SPEC-PREREQ-MATRIX：P1 prepare-blockers 默认停（一次列全 +
    修复命令/成本）；--auto-prepare 续跑；--select full 不需要 map；
    目标不存在时交由下游原错误契约。SEE-1623 M1：显式 `--tests` 用户
    接管测试面——映射前置对显式面不适用（此前 prepare_required 阻断，
    显式面接管语义名存实亡）。"""
    p1 = [p for p in plan["problems"]
          if p.get("level") == "P1" and p.get("severity") == "warning"]
    if not p1:
        return None
    map_blockers = [p for p in p1
                    if p.get("code") == "attribution_map_missing_or_stale"]
    if _p1_map_source_auto(args, map_blockers):
        # §SPEC-021：map 阻断项由 prepare 自动续新接管；其余 P1 照旧。
        p1 = [p for p in p1 if p not in map_blockers]
    if not _p1_gate_continues(args, p1):
        return None
    _notice = _p1_gate_notice(args, p1)
    # SEE-1623 M7：信封归一——plan 只在 summary（顶层 error/plan 键撤销），
    # failures 恒在场（§SPEC-1312 flat 契约：{tool, ok, summary, failures}）。
    return _emit({"tool": "mutation", "ok": False,
                  "summary": {"error": "prepare_required", "plan": plan,
                              "problems": p1,
                              "notice": _notice},
                  "failures": [{"reason": f"{p['code']}: prepare blocker "
                                f"({p.get('level')})"} for p in p1]})


def _plan_gate_mutation(args: argparse.Namespace) -> "dict | None":
    """§SPEC-PLANFIRST：默认 run 的 plan 段（静态穷查 ≤10s）。

    返回早退 payload（plan_blocked / dry-run plan-only）；None = 继续
    （§SPEC-032/D1：plan 落 `args._mutation_plan` 供 dispatch 复用——
    CLI 与 executor 的重复 static_plan 收敛一处）。"""
    from .mutation.plancheck import static_plan

    plan = static_plan(args.project_root,
                       args.files[0] if args.files else None, args.tests)
    args._mutation_plan = plan
    errors = [p for p in plan["problems"] if p["severity"] == "error"]
    print(f"mutation: plan {len(plan['problems'])} problem(s) "
          f"({len(errors)} error) in {plan['elapsed_s']}s",
          file=sys.stderr)
    if errors:
        # SEE-1623 M7：信封归一（plan 只在 summary，顶层键撤销）。
        failures = []
        for p in errors:
            evidence_json = json.dumps(p["evidence"], ensure_ascii=False)
            failures.append({"reason": f"{p['code']}: {evidence_json}"})
        return _emit({"tool": "mutation", "ok": False,
                      "summary": {"error": "plan_blocked", "plan": plan},
                      "failures": failures})
    # §SPEC-PREREQ-MATRIX：P1 prepare-blockers（map 缺失/stale、import
    # 缓存缺失）默认停并一次列全问题 + 修复命令与成本；--auto-prepare
    # 时自动补齐续跑；--select full 不需要 map 直接继续
    p1_early = _p1_prepare_gate(args, plan)
    if p1_early is not None:
        return p1_early
    if getattr(args, "dry_run", False) \
            and getattr(args, "select_mode", "line") != "full" and any(
                p["code"] == "attribution_map_missing_or_stale"
                for p in plan["problems"]):
        # SEE-1623 M7：信封归一（plan 只在 summary，failures 恒在场）。
        summary = {"plan": plan,
                   "selection_mode": "plan_only",
                   "static_preconditions": {
                       "baseline_health":
                           _plan_only_baseline_health(args)},
                   "notice": "no usable attribution map — "
                             "dry-run returned the static "
                             "plan only; run without "
                             "--dry-run to prepare the map, "
                             "or pass --select full to "
                             "preview sites now"}
        # SEE-1667 §SPEC-016(3)（复核第三批目标2）：dry-run 同样具名披露
        # 声明数/生效数/原因——修前披露只写在 cmd_mutation 尾部（plan 门
        # 早退之后，死代码），带旗标的 dry-run 与不带逐字相同。
        if getattr(args, "intolerant_tests", None):
            declared = getattr(args, "_intolerant_declared", 0)
            summary["intolerant_tests"] = {
                "declared": declared, "effective": False,
                "reason": "dry-run does not build the attribution map — "
                          "declaration not consumed this run"}
            print(f"mutation: --intolerant-tests declared={declared} "
                  "effective=False (dry-run does not build the attribution "
                  "map — declaration not consumed this run)", file=sys.stderr)
        # SEE-1754 §SPEC-019①（QA D-006）：plan-only 形态同样披露 ETA——
        # 缺位点数（无映射不枚举位点）→ unavailable（null 时长 + 具名
        # reasons）+ stderr 恰一行；诚实性边界对全部 dry-run 形态一致，
        # 只读常数级、零引擎/GUT 调用。
        from .mutation.eta import compute_eta, stderr_line as _eta_stderr
        plan["eta"] = compute_eta(executed=None, jobs_effective=None,
                                  project_root=str(args.project_root))
        print(_eta_stderr(plan["eta"]), file=sys.stderr)
        return _emit({"tool": "mutation", "ok": True,
                      "summary": summary,
                      "failures": []})
    return None


def _plan_only_baseline_health(args: argparse.Namespace) -> dict:
    """SEE-1623 M3：--check-baseline 在 plan-only 早退形态同样执行
    （一次未插桩基线 GUT；未请求 → not_checked，与 _core_dry_run 同源）。"""
    from .mutation.runner import _baseline_health_precondition
    return _baseline_health_precondition(
        str(args.project_root), int(getattr(args, "timeout", 600) or 600))


def _mutation_numeric_arg_error(args: argparse.Namespace) -> str | None:
    """SEE-1623 M4：数值参数下限前置校验（§5 用法错误 exit 2）。

    budget/jobs/timeout 下限 1（此前 0/负数静默假绿或瞬间超时）；
    `--lines` 形态在解析层校验（此前非法形态泄露 Python int() 转换
    异常）。返回 None = 合法。"""
    if getattr(args, "budget", None) is not None and args.budget < 1:
        return f"--budget must be >= 1 (got {args.budget})"
    if getattr(args, "jobs", None) is not None and args.jobs < 1:
        return f"--jobs must be >= 1 (got {args.jobs})"
    if getattr(args, "timeout", None) is not None and args.timeout < 1:
        return f"--timeout must be >= 1 (got {args.timeout})"
    spec = getattr(args, "lines", None)
    if spec:
        from .mutation.truth_lines import parse_lines_spec
        try:
            parse_lines_spec(spec)
        except ValueError as e:
            return f"--lines {spec!r}: {e}"
    return None


def _measure_timeout_arg_error(args: argparse.Namespace) -> str | None:
    """SEE-1623 M4：measure 面 --timeout 下限（Refacty L9：负值被接受，
    两臂瞬间超时）。"""
    if getattr(args, "timeout", None) is not None and args.timeout < 1:
        return f"--timeout must be >= 1 (got {args.timeout})"
    return None


def _usage_exit(message: str) -> int:
    """§5 用法/装载错误档：stderr 可读提示，stdout 无 JSON，exit 2。"""
    print(f"gqt: usage error — {message}", file=sys.stderr)
    return 2


def _append_to_sink(sink, item) -> None:
    """SEE-1753 §SPEC-008：仅当调用方传入列表 sink 时追加一项（无 sink
    或非 list 沿用既有无返回语义，默认行为不变）。"""
    if isinstance(sink, list):
        sink.append(item)


def _prepare_map_fresh(project_root: str, files: list[str],
                       timeout_s: int,
                       outcome_sink: "dict | list | None" = None) -> None:
    """map 续新单点（§SPEC-021）：先引擎导入（prewarm，重生成
    内容指纹内的侧车）、后续新。显式 off（单元面既定形态）不做任何
    map 维护（不 prewarm 不续新）。prewarm 失败不阻断（LOW-5：预热失败
    不打破统一契约——续新链自会具名失败）。"""
    from .mutation.truth_select import mode as _map_mode

    if _map_mode() == "off":
        return
    from .mutation.map_contract import refresh
    from .mutation.executor import prewarm_import

    try:
        prewarm_import(project_root)
    except Exception as e:  # noqa: BLE001 — LOW-5 预热失败不打破
        print(f"prewarm flow error (before refresh): {e}", file=sys.stderr)
    outcome_refresh = refresh(project_root, files, timeout_s=timeout_s)
    # SEE-1753 §SPEC-008：mutation prepare 的续新并行度披露通道——outcome
    # 追加进调用方传入的列表（无列表沿用既有无返回语义，默认行为不变）。
    _append_to_sink(outcome_sink, outcome_refresh)


def _measure_risk_map_warmup(project_root: str, files: list[str]) -> None:
    """measure risk 首触预温（§SPEC-035/S1：map 维护只经契约 refresh——
    建图宇宙 = 范围规则生产全集；off 模式不触碰 map，既有 off 语义不变）。
    失败以具名异常原样上抛，由调用方转具名 JSON（台账留痕在续新链内）。"""
    from .mutation.truth_select import mode as _map_mode

    if _map_mode() == "off":
        return
    from .mutation.map_contract import refresh

    refresh(project_root, files)


# SEE-1753 §SPEC-008：当次 mutation 的 prepare 续新 outcome 累积——
# prepare 段填充、cmd_mutation 尾投影进 success summary（env 设串行时
# mutation 输出可直接核对来源）。run-local：cmd_mutation 入口从零。
_MUTATION_PREPARE_OUTCOMES: list = []


def _map_source_prepare_early(args: argparse.Namespace,
                              files_all: list) -> "int | None":
    """SEE-1631 §SPEC-021：map 源判定基线（默认）下，full-face / 显式
    --tests 入口同样要求 map 新鲜——prepare 阶段自动续新（此前这三类
    入口提前 None 直接进 run，map 源在 loop 层具名拒绝）。"""
    from .mutation.map_contract import MapContractError
    from .mutation.truth_select import MutationSelectionError, SelectionError
    from .mutation.verdict_source import BaselineSourceError
    # C3-R13 退回1：续新失败四类（建图 / 全量重建 / 增量 / map 不可读）
    # 在 early 这一层就转具名 JSON，零 traceback——本函数经
    # _mapping_face_gate 调用，位于 _prepare_mapping_face 的既有 try 之外。
    try:
        _prepare_map_fresh(
            str(Path(args.project_root)), files_all,
            timeout_s=int(getattr(args, "timeout", 600) or 600),
            outcome_sink=_MUTATION_PREPARE_OUTCOMES)
    except (MutationSelectionError, SelectionError) as e:
        return _selection_error_payload(args, e)
    except (MapContractError, BaselineSourceError) as e:
        # §SPEC-032/C3-R3 项1：MapView 断言/refresh/续新失败 → 具名 JSON。
        # §SPEC-010（工作项 G-R10）：建图/续新失败时腿可能已跑——失败出口
        # 带诊断（回退重建抛错正是脚本坏掉最需要点名的形态）。
        from .measurement.shadowio import GUT_DIAGNOSTICS_LEDGER
        summary = {"error": str(e)}
        if GUT_DIAGNOSTICS_LEDGER:
            summary["gut_diagnostics"] = list(GUT_DIAGNOSTICS_LEDGER)
            GUT_DIAGNOSTICS_LEDGER.clear()
        return _emit({"tool": "mutation", "ok": False,
                      "summary": summary,
                      "failures": [{"reason": str(e)}]})
    return None


def _mutation_single_target_check(args: argparse.Namespace) -> "int | None":
    """SEE-1623 M2：单文件目标存在性校验前于映射构建/prepare 链
    （BUG-6：不存在的目标此前先报无关 acceptance/.gutconfig 错误）。
    多文件收集失败契约（SEE-1321 LOW-6：缺失文件以 per-file error 进
    results）不在此拦——处理仍在 dispatch 层。"""
    from .source_io import anchor_to_project_root as _anchor_t

    _files = getattr(args, "files", None) or []
    _t = _files[0] if len(_files) == 1 else None
    if _t is not None:
        _anchored = Path(_anchor_t(_t, args.project_root))
        if not _anchored.is_file():
            _msg = (f"mutation target not found: {_t} (anchored: "
                    f"{_anchored})")
            return _emit({"tool": "mutation", "ok": False,
                          "summary": {"files": args.files,
                                      "error": _msg},
                          "failures": [{"reason": _msg}]})
    return None


def _mapping_face_gate(args: argparse.Namespace, full_face: bool,
                       files_all: list) -> "tuple[bool, int | None]":
    """入口早退梯（§SPEC-021 + legacy A20/M1 契约）。返回 (terminate,
    rc)：map 源 prepare 失败终止（rc=emit 值）；map 源 prepare 后
    full-face/显式 --tests 终止（None, None）；cold 源 full-face/显式
    --tests 按 A20/M1 终止；其余继续准备链 (False, None)。
    §SPEC-059c（FR-3）：早续新只属于 full-face / 显式 --tests 入口——
    默认入口的续新在准备链内、排在单文件目标存在性校验之后（此前
    gate 无条件先续新：写错的目标在无图/过期图项目上先烧一次建图才报
    target not found，SEE-1623 M2 形态回归）。"""
    from .mutation.verdict_source import baseline_source

    if full_face or getattr(args, "tests", None):
        if baseline_source() == "map" and files_all:
            rc = _map_source_prepare_early(args, files_all)
            if rc is not None:
                return True, rc
        return True, None
    return False, None


def _prepare_mapping_face(args: argparse.Namespace, _truth) -> "int | None":
    """默认映射面的运行前准备链（非 dry-run 且 full-face / 显式 --tests
    接管面以外）：自动导入 → 映射续新（契约 `refresh`，§SPEC-035/S1）。
    单文件目标存在性校验已上提到 `cmd_mutation`（plan 门之前——SEE-1667
    SCAN-18：dry-run 的 plan_only 早退不得绕过存在性校验）。

    默认（map 源，§SPEC-021）下 full-face / 显式 `--tests` 入口同样先
    经 `_mapping_face_gate` 自动续新映射，再终止准备链（显式面不被
    prepare_required/映射构建失败拦下）。
    A20（SEE-1594 S5）：仅 cold 源（legacy A20 / off）下显式 `--select
    full` 是全脸审计——不需要映射，不触发映射构建/续新，不得被无关
    映射的生成/校验失败阻断。SEE-1623 M1 的显式 `--tests` 同理只在
    cold 源语义下成立。

    返回 rc 非 None 即终止（调用方原样返回）。"""
    if getattr(args, "dry_run", False):
        return None
    full_face = getattr(args, "select_mode", "line") == "full"
    from .mutation.truth_select import MutationSelectionError, \
        SelectionError
    from .mutation.map_contract import MapContractError
    from .mutation.verdict_source import BaselineSourceError
    _files_all = [str(f) for f in (getattr(args, "files", None) or [])]
    # C3-R13 退回1：gate 也纳入 try——默认与 fn 入口的续新失败与
    # full/--tests 入口同一条具名链（此前 gate 在 try 外，early 抛出的
    # BaselineSourceError 会裸逸出 cmd_mutation 变成 traceback）。
    try:
        # cold 源（legacy A20/显式 --tests 契约）不预建/校验映射，同梯早退。
        terminate, rc = _mapping_face_gate(args, full_face, _files_all)
        if terminate:
            return rc
        # 零配置：新鲜检出缺 `.godot` 时先自动导入一次，再建映射（fail-loud）。
        rc = _bootstrap_import_or_contract("mutation", args)
        if rc is not None:
            return rc
        # 单点收口：先引擎导入、后续新（与 full-face / --tests 入口共用）。
        _prepare_map_fresh(
            str(Path(args.project_root)),
            [str(f) for f in (getattr(args, "files", None) or [])],
            timeout_s=int(getattr(args, "timeout", 600) or 600),
            outcome_sink=_MUTATION_PREPARE_OUTCOMES)
    except MutationSelectionError as e:
        return _selection_error_payload(args, e)
    except MapContractError as e:
        # §SPEC-032/C3-R3 项1：MapView 断言/refresh 失败 → 具名 JSON
        return _emit({"tool": "mutation", "ok": False,
                      "summary": {"error": str(e)},
                      "failures": [{"reason": str(e)}]})
    except BaselineSourceError as e:
        return _emit({"tool": "mutation", "ok": False,
                      "summary": {"error": str(e)},
                      "failures": [{"reason": str(e)}]})
    return None


def _mutation_entry_gates(args: argparse.Namespace) -> "int | None":
    """cmd_mutation 入口即拒段：数值参数校验、--check-baseline 单点
    env、--intolerant-tests 入口接线与校验（原头段整体搬移）。"""
    # SEE-1623 M4：数值参数校验前置（budget 0/负数此前静默假绿、负
    # timeout 瞬间超时、--lines 非法形态泄露 Python 异常）——dry-run 与
    # 真实运行同样即拒（§SPEC-002 非法参数 dry-run 即拒同源达成）。
    _num_err = _mutation_numeric_arg_error(args)
    if _num_err is not None:
        return _usage_exit(_num_err)
    # SEE-1623 M3：--check-baseline 单点 env 提前到 plan 门之前——此前
    # 只在 serial 路径设置，dry-run plan-only 早退形态从未执行检查
    # （Harti BUG-6：承诺的基线检查零发生）。
    if getattr(args, "check_baseline", False):
        os.environ["GQT_MUTATION_CHECK_BASELINE"] = "1"
    # SEE-1667 §SPEC-016(1)/(5)：--intolerant-tests 的 env 开关在入口
    # （plan 门之前）设置，所有会建图的形态都能到达消费点（truth_select
    # auto-build 腿 env 单点）；进程级恢复由 main() 的 _CLI_PROC_ENV_KEYS
    # finally 承担。入口即校验（(2)）：损坏/形态不符 dry-run 同样即拒。
    if getattr(args, "intolerant_tests", None):
        os.environ["GQT_MEASUREMENT_INTOLERANT_TESTS"] = \
            str(args.intolerant_tests)
        it_err, it_cfg = _load_intolerant_config(args.intolerant_tests,
                                                 tool="mutation")
        if it_err is not None:
            return _emit(it_err)
        # 复核第四批顺手项：declared 数全部声明行（tests + gherkin_
        # scenarios + coverage_limitations）——只声明场景/局限时不再显示 0
        args._intolerant_declared = sum(
            len(it_cfg.get(k) or [])
            for k in ("tests", "gherkin_scenarios", "coverage_limitations"))
    return None


def _mutation_failure_envelope(args: argparse.Namespace, e) -> dict:
    """FileNotFoundError / ValueError 共用信封——多文件场景报全部输入
    （仅报 files[0] 会误导为只缺第一个——LOW-6）。"""
    return {
        "tool": "mutation",
        "ok": False,
        "summary": {"files": args.files, "error": str(e)},
        "failures": [{"reason": str(e)}],
    }


def _mutation_intolerant_disclosure(result: dict, led: dict,
                                    args: argparse.Namespace) -> None:
    """SEE-1667 §SPEC-016(3)：具名披露声明数/生效数/原因——全量建图腿
    消费声明（effective=true）；增量/续新腿明写未生效及原因（dry-run
    的披露在 _plan_gate_mutation 的 plan_only 早退内，此处非 dry-run）。"""
    it_flag = getattr(args, "intolerant_tests", None)
    if it_flag:
        declared = getattr(args, "_intolerant_declared", 0)
        built = any(e.get("action") in ("generate", "rebuild")
                    for e in led["events"])
        if getattr(args, "dry_run", False):
            effective, reason = False, (
                "declaration is not consumed by the --select full site "
                "preview (no map build in dry-run)")
        elif built:
            effective, reason = True, (
                "consumed by the attribution map full-build leg "
                "(auto map-build)")
        else:
            effective, reason = False, (
                "this run reused/renewed the map via increment legs — "
                "only the full map-build leg consumes the declaration")
        result.setdefault("summary", {})["intolerant_tests"] = {
            "declared": declared, "effective": effective, "reason": reason}
        print(f"mutation: --intolerant-tests declared={declared} "
              f"effective={effective} ({reason})", file=sys.stderr)


def _project_last_outcome(result: dict, outcomes: list) -> None:
    """SEE-1753 §SPEC-008：当次 outcomes 非空时投影末条（空表零键
    增量，dry-run/cold 形态）。"""
    if outcomes:
        _project_mutation_parallelism(result, outcomes)


def _project_mutation_parallelism(result: dict, outcomes: list) -> None:
    """SEE-1753 §SPEC-008：取当次 prepare 末条续新 outcome 的 parallelism
    四键与全局槽两键，并入 mutation success summary（零键增量当无
    parallelism——dry-run/cold 形态）；来源解析走 ``resolve_global_
    godot_slots``（与引擎闸同值同口径，只披露不改闸语义）。"""
    _last = outcomes[-1]
    _par = ((_last.get("parallelism") or {})
            if isinstance(_last, dict) else {})
    if not _par:
        return
    _sum = result.setdefault("summary", {})
    _sum["shard_width"] = _par.get("shard_width")
    _sum["shard_width_source"] = _par.get("shard_width_source")
    _sum["gherkin_shards"] = _par.get("gherkin_shards")
    _sum["gherkin_shards_source"] = _par.get(
        "gherkin_shards_source")
    from .mutation.map_contract import resolve_global_godot_slots
    _slots, _slots_source = resolve_global_godot_slots()
    _sum["global_godot_slots"] = _slots
    _sum["global_godot_slots_source"] = _slots_source


def cmd_mutation(args: argparse.Namespace) -> int:
    # §SPEC-029/D：命令起点在包导入前已取点（包 __init__ 单一单调读），
    # 此处直接引用——解释器/导入时间计入 CLI 相位，不漏 0.19s。
    from . import COMMAND_STARTED_MONOTONIC
    command_started = COMMAND_STARTED_MONOTONIC
    from .gutexec.engine import detect_binary_kind
    from .mutation.map_contract import MapContractError

    rc = _mutation_entry_gates(args)
    if rc is not None:
        return rc
    # §SPEC-1525-002 + 修复轮 F-1/F-2：覆盖注入与二进制早验证/重判统一在
    # _apply_godot_bin_or_contract（三子命令同源同形态）——此处取已重钉的
    # 判定结果即可（平台分支与 key 二进制成分共用判定）。
    # 错误优先级保持既有：显式 godot-bin 非法先于项目根校验报出。
    early = _apply_godot_bin_or_contract("mutation", args)
    if early is not None:
        return early

    # §SPEC-019：再把显式/自动发现的项目根落定；目标锚定与 git diff 发现
    # 都以它为准（target 供发现时向上找 project.godot）。
    rc = _resolve_project_root_or_contract(
        "mutation", args, target=_mutation_target_hint(args))
    if rc is not None:
        return rc
    rc = _normalize_mutation_targets(args)
    if rc is not None:
        return rc
    # SEE-1667 SCAN-18：单文件目标存在性校验前于 plan 门（dry-run 的
    # plan_only 早退同样过校验，与实跑同构——具名 mutation target not
    # found、exit 1；此前 prepare 链内的校验被 dry-run 早退绕过）。
    rc = _mutation_single_target_check(args)
    if rc is not None:
        return rc
    # §SPEC-079 B：入口不做静态启动拦截（mocked 用例/--dry-run 离线路径
    # 均不受影响）；真实拉起点 spawn_godot 的 BinaryConfigError 由下方
    # 领域 JSON 出口收口。
    from .gutexec.engine import BinaryConfigError
    from .mutation.truth_select import MutationSelectionError, \
        SelectionError
    from .mutation.verdict_source import BaselineSourceError
    from .mutation import truth_select as _truth
    _truth.reset_ledger()
    # SEE-1726 §SPEC-002：变更测试优先信号是当次 run 的 run-local 证据——
    # 入口从零，只由本次 prepare（map refresh）登记，绝不跨 run 沿用。
    from .mutation import face_events as _face_events
    _face_events.reset_prepare_events()
    _MUTATION_PREPARE_OUTCOMES.clear()
    # §SPEC-PLANFIRST：默认 run 的第一步 = plan（静态穷查 ≤10s，先于
    # import/映射构建等任何贵操作）——error 级问题即停并列问题；dry-run
    # 永不要求 map：无/旧映射时成功返回 plan 全量（problems[] 含 warning）
    # 与成本预估，不进入需要映射的选面解析。
    _plan_early = _plan_gate_mutation(args)
    if _plan_early is not None:
        return _plan_early
    rc = _prepare_mapping_face(args, _truth)
    if rc is not None:
        return rc
    binary_kind = detect_binary_kind()
    try:
        result = _dispatch_mutation(args, binary_kind,
                                    command_started_monotonic=command_started)
    except (MutationSelectionError, SelectionError) as e:
        return _selection_error_payload(args, e)
    except (BaselineSourceError, MapContractError, BinaryConfigError) as e:
        # §SPEC-020/032/C3-R2 项1：map 判定基线不可用/MapView 构造期
        # 断言/refresh 失败不装半成品/二进制契约——具名 JSON 零 traceback
        return _emit({"tool": "mutation", "ok": False,
                      "summary": {"error": str(e)},
                      "failures": [{"reason": str(e)}]})
    except FileNotFoundError as e:
        result = _mutation_failure_envelope(args, e)
    except ValueError as e:
        # §SPEC-1420-11：单点寻址无命中（源码漂移/越界行）= 显式错误契约
        result = _mutation_failure_envelope(args, e)
    led = _truth.ledger()
    if led["events"]:
        result.setdefault("summary", {})["attribution"] = led
    # SEE-1753 §SPEC-008：prepare 续新并行度投影进 mutation summary——
    # env 串行（GQT_MAP_SHARD_WIDTH=1 等）时输出可直接核对来源；无
    # prepare 的形态（dry-run/cold）零键增量。全局槽同面投影（更正面：
    # prepare 的实际并行受分片宽与跨进程槽双重钳制）。
    _project_last_outcome(result, _MUTATION_PREPARE_OUTCOMES)
    _mutation_intolerant_disclosure(result, led, args)
    return _emit(result)


def _selection_error_payload(args: argparse.Namespace, e) -> int:
    """选面不可用 → 领域 JSON；呈现根因优先（启动/预导入守卫与 master 同源）。"""
    reason = str(e)
    # 顺序与 master 一致：预导入守卫先于启动校验（缺 godot 时用户最先该
    # 看到的也是"先 --import"这一 master O-1 口径）
    try:
        from .mutation.shadow import require_import_cache
        require_import_cache(args.project_root)
    except Exception as ge:  # noqa: BLE001 — 预导入守卫原因优先
        reason = str(ge)
    else:
        _cmd, _ok, _launch = _godot_bin_ready(Path(args.project_root))
        if not _ok and _launch:
            reason = f"godot binary unusable: {_launch}"
    # §SPEC-010（工作项 G-R12）：回退全量重建失败抛 MutationSelectionError
    # 走本出口——腿已跑时诊断在两个累积面之一（建图函数内抛错在
    # measurement 面；吸收点之后在 mutation 面），两处都带上。
    from .measurement.shadowio import GUT_DIAGNOSTICS_LEDGER
    summary = {"error": reason,
               "selection_error": True,
               "selection_reason": getattr(e, "reason", None)}
    if GUT_DIAGNOSTICS_LEDGER:
        summary["gut_diagnostics"] = list(GUT_DIAGNOSTICS_LEDGER)
        GUT_DIAGNOSTICS_LEDGER.clear()
    from .mutation.runner import _LAST_GUT_DIAGNOSTICS
    if _LAST_GUT_DIAGNOSTICS:
        summary.setdefault("gut_diagnostics", [])
        for _d in _LAST_GUT_DIAGNOSTICS:
            if _d not in summary["gut_diagnostics"]:
                summary["gut_diagnostics"].append(_d)
        _LAST_GUT_DIAGNOSTICS.clear()
    return _emit({"tool": "mutation", "ok": False,
                  "summary": summary,
                  "failures": [{"reason": reason}]})


def _kill_bail_flag(args: argparse.Namespace) -> bool | None:
    """SEE-1606 P3（§SPEC-P3-T1 零行为拆分）：无 `--no-kill-bail` 时交由
    env `GQT_MUTATION_KILL_BAIL` 决定（None）；显式关断为 False（env 逃生
    门仍可叠加）。取值语义与拆分前逐位一致。"""
    return None if not getattr(args, "no_kill_bail", False) else False


def _baseline_break_config(args: argparse.Namespace) -> "tuple[bool, str]":
    """SEE-1623 M3：`--fail-on-red-baseline` 与 break-on-baseline-failure
    通道合流（红基线快速失败）——编排与串行两条路径的单一出处。
    C3-R29（D7）：返回 (开关, 实际触发旗标名)；SEE-1668 SEE-1660 原 #8
    改显式返回（不再写 runner 模块级全局），中止文案由调用链显式穿线
    指向真实触发者。"""
    break_flag = getattr(args, "break_on_baseline_failure", False)
    fail_red = getattr(args, "fail_on_red_baseline", False)
    flag = break_flag or fail_red
    trigger = ("--fail-on-red-baseline"
               if (flag and fail_red and not break_flag)
               else "--break-on-baseline-failure")
    return flag, trigger


def _warn_mutation_timeout(args: argparse.Namespace) -> None:
    """SEE-1717 §SPEC-017：低超时一行提示（每次 mutation 调用恰一次）。"""
    from .mutation.runner import (warn_timeout_below_default,
                                  DEFAULT_TIMEOUT_S)
    warn_timeout_below_default(
        getattr(args, "timeout", None) or DEFAULT_TIMEOUT_S)


def _dispatch_mutation(args: argparse.Namespace, binary_kind: str,
                       command_started_monotonic: "float | None" = None
                       ) -> dict:
    """mutation 子命令派发（串行 / 并发编排两径，<800/复杂度纪律拆分）。"""
    from .timing import TimingStore

    files = args.files
    # §SPEC-1420-11：单点寻址（--mutation/--lines）= 卡尺语义，仅单文件；
    # 走串行路径（1 baseline + N selected，秒级确认）。
    selecting = getattr(args, "mutation", None) or getattr(args, "lines", None)
    if selecting and len(files) > 1:
        return {
            "tool": "mutation",
            "ok": False,
            "summary": {"files": files,
                        "error": "--mutation/--lines target a single file"},
            "failures": [{"reason": "--mutation/--lines require exactly one "
                                    "target file"}],
        }
    # SEE-1587：--lines 规格在此早解析（非法规格 = 参数错误契约，先于任何
    # GUT/预热）；解析结果随串行/编排路径下发。
    _ = _parsed_select_lines(args)
    # SEE-1413：--jobs 缺省时单文件同样走并发切片路径（默认并行）；显式
    # --jobs 1 在 executor 内强制串行。串行快路径仅留给显式串行请求。
    _warn_mutation_timeout(args)
    multi_concurrency = (len(files) > 1 or args.jobs is None or args.jobs > 1)
    if selecting:
        multi_concurrency = False
    # SEE-1587：行级（默认）/fn 分组需要每文件多 chunk（per-group glob）——
    # 除非显式 --tests/--jobs 1 的卡尺语义，一律走编排路径。
    if getattr(args, "select_mode", "line") in ("line", "fn") and not selecting \
            and not args.tests:
        multi_concurrency = True
    if not multi_concurrency:
        return _run_mutation_serial(args, binary_kind,
                                    command_started_monotonic=command_started_monotonic)
    from .mutation.executor import run_mutation_files
    # SEE-1413：timing store 只喂退串行路径的 run_mutation（与原串行
    # 快路径同接线）；并发分片路径不接线（worker 分片跳过 store 读写
    # 是既有 SPEC-005/L1 契约，adaptive timeout 语义不静默丢失）。
    timing_store = None
    if not args.dry_run and len(files) == 1:
        timing_store = TimingStore(args.project_root, files[0],
                                   "mutation", args.tests,
                                   binary_kind=binary_kind)
    _break_flag, _break_trigger = _baseline_break_config(args)
    result = run_mutation_files(
        files, args.project_root,
        command_started_monotonic=command_started_monotonic,
        precomputed_plan=getattr(args, "_mutation_plan", None),
        budget=args.budget,
        timeout_s=args.timeout, dry_run=args.dry_run,
        tests_glob=args.tests, jobs=args.jobs,
        binary_kind=binary_kind, timing_store=timing_store,
        mutation_warning=args.mutation_warning,
        timeout_factor=args.timeout_factor,
        mutate_all=args.mutate_all,
        reuse_coverage=_reuse_coverage_flag(args),
        worker_channel=True if getattr(args, "worker_channel", False) else None,
        select_mode=getattr(args, "select_mode", "line"),
        break_on_baseline_failure=_break_flag,
        baseline_break_trigger=_break_trigger,
        kill_bail=_kill_bail_flag(args))
    if len(files) == 1:
        # SEE-1589 A-M3：单文件对外恒为 flat CLI 契约（--jobs 1 不得套用
        # 多文件 results[] 信封）；信封仅限多文件编排层。
        envelope = result
        result = envelope["results"][0]
        result["summary"].setdefault("jobs", envelope["jobs"])
    return result


def _parsed_select_lines(args: argparse.Namespace) -> list[int] | None:
    """`--lines` 规格 → 去重升序行号列表（None = 未指定）。

    非法规格抛 ValueError（cmd_mutation 转参数错误契约 ok=false）。"""
    raw = getattr(args, "lines", None)
    if raw is None:
        return None
    from .mutation.truth_select import parse_lines_spec
    return parse_lines_spec(raw)


def _run_mutation_serial(args: argparse.Namespace, binary_kind: str,
                         command_started_monotonic: "float | None" = None
                         ) -> dict:
    from .timing import TimingStore

    # SEE-1356 L1：SPEC-009 dry-run 跳过 timing store 读写。
    timing_store = None
    # C3-R9 退回4（§SPEC-034）：CLI 旗标 → 环境开关只在本次 mutation
    # 期间生效，结束恢复进程环境到操作前（此前永久写入使同进程后续
    # 操作带上前一个命令的开关——批内顺序依赖的根因）。
    _switches: dict = {}

    def _set_switch(key: str, value: str) -> None:
        _switches[key] = os.environ.get(key)
        os.environ[key] = value

    if getattr(args, "check_baseline", False):
        _set_switch("GQT_MUTATION_CHECK_BASELINE", "1")
    if getattr(args, "fail_on_red_baseline", False):
        _set_switch("GQT_MEASUREMENT_FAIL_ON_RED_BASELINE", "1")
    if getattr(args, "intolerant_tests", None):
        _set_switch("GQT_MEASUREMENT_INTOLERANT_TESTS",
                    str(args.intolerant_tests))
    try:
        return _run_mutation_serial_body(args, binary_kind,
                                         command_started_monotonic=command_started_monotonic)
    finally:
        for _key, _old in _switches.items():
            if _old is None:
                os.environ.pop(_key, None)
            else:
                os.environ[_key] = _old


def _run_mutation_serial_body(args: argparse.Namespace,
                              binary_kind: str,
                              command_started_monotonic: "float | None" = None
                              ) -> dict:
    from .mutation.runner import run_mutation
    from .timing import TimingStore

    # SEE-1769 ①g（§SPEC-010）：plan 门的 static_plan 结果下发复用
    # （--jobs 1 dry-run 链路与编排路径同源，整 run 恰一次计算）。
    precomputed_plan = getattr(args, "_mutation_plan", None)

    # SEE-1356 L1：SPEC-009 dry-run 跳过 timing store 读写。
    timing_store = None
    if not args.dry_run:
        timing_store = TimingStore(args.project_root, args.files[0],
                                   "mutation", args.tests,
                                   binary_kind=binary_kind)
    _break_flag, _break_trigger = _baseline_break_config(args)
    # SEE-1738 CR-L：串行入口与并行入口同口径的当次 run 从零——诊断累积
    # 面 / 基线报错集 / 差集披露旗标 / timing history 都不得跨 run 沿用
    # （并行入口在 executor.run_mutation_files 里清；此前串行入口只清
    # 前三者之外的都不清，同进程多次 run 会互相污染）。
    from .mutation.runner import _LAST_GUT_DIAGNOSTICS as _ld_serial
    _ld_serial.clear()
    # §SPEC-023(c)：卡住登记表（落盘带锁、跨次运行保留）绑定本轮项目根与
    # 运行号——与并行入口同口径。
    import uuid as _uuid_hang_serial
    from godot_qa_toolkit.mutation import hang_registry as _hang_registry_serial
    _hang_registry_serial.configure(args.project_root, _uuid_hang_serial.uuid4().hex)
    from .mutation.host_wait import configure as _configure_hw_serial
    from .mutation.host_wait import reset_history as _reset_hw_serial
    _reset_hw_serial()
    # §SPEC-024：样本表落盘、跨进程与跨次运行共享。
    _configure_hw_serial(args.project_root)
    result = run_mutation(
        file_path=args.files[0],
        project_root=args.project_root,
        command_started_monotonic=command_started_monotonic,
        budget=args.budget,
        timeout_s=args.timeout,
        dry_run=args.dry_run,
        tests_glob=args.tests,
        precomputed_plan=precomputed_plan,
        timing_store=timing_store,
        binary_kind=binary_kind,
        mutation_warning=args.mutation_warning,
        timeout_factor=args.timeout_factor,
        mutate_all=args.mutate_all,
        select_ids=([args.mutation] if getattr(args, "mutation", None)
                    else None),
        select_lines=_parsed_select_lines(args),
        reuse_coverage=_reuse_coverage_flag(args),
        worker_channel=True if getattr(args, "worker_channel", False) else None,
        # §SPEC-012：串行/卡尺与编排路径同源遵守 --select（SEE-1587 默认
        # line），不可静默退化全脸（HIGH-1 修复点）。
        select_mode=getattr(args, "select_mode", "line"),
        break_on_baseline_failure=_break_flag,
        baseline_break_trigger=_break_trigger,
        kill_bail=_kill_bail_flag(args),
        # SEE-1726 §SPEC-004：多位点 `--lines` 的 `--jobs` 并行在 runner 内
        # 编排（显式 >1 才并行；`--jobs 1`/单点 `--mutation` 保持串行面）。
        jobs=getattr(args, "jobs", None),
    )
    result["summary"].setdefault("jobs", 1)
    # SEE-1738 CR-M1：串行入口的命令输出与并行入口同面——诊断累积面与
    # 等待上限解析投影进单文件 summary（此前只在 executor 的并行投影落，
    # `--jobs 1` / `--mutation` / `--lines` 走的串行入口收进累积面却从不
    # 投影）。无诊断 / 无解析零键增量（与并行投影同口径）。
    if _ld_serial:
        result["summary"]["gut_diagnostics"] = list(_ld_serial)
    # §SPEC-023(c)：本轮卡住登记表投影（串行入口与并行入口同面）。
    _hang_serial = _hang_registry_serial.rows_this_run()
    if _hang_serial:
        result["summary"]["hang_events"] = _hang_serial
    from .mutation.host_wait import last_resolution as _last_hw_serial
    _hw_serial = _last_hw_serial()
    if _hw_serial:
        result["summary"]["host_wait"] = dict(_hw_serial)
    return result


def _reuse_coverage_flag(args: argparse.Namespace) -> bool:
    """SEE-1550 L1：coverage prefilter 默认自动启用；--no-reuse-coverage
    显式关断。旧 --reuse-coverage 旗标已随 A13（SEE-1594 S5）物理退役
    （不再注册，传参即 argparse exit 2）——prefilter 无旗标即默认开。"""
    return not getattr(args, "no_reuse_coverage", False)


def _risk_targets_outside_map_universe(project_root: str,
                                       paths: list) -> "tuple[list[str], list[str]]":
    """SEE-1667 B-BUG-013：risk 目标里落在地图宇宙之外的 rel 路径，
    返回 (outside, non_production)——non_production ⊆ outside，按
    classify.gd_universe 分类（重建不可能纳入的目标，指引必须直说）。

    地图读取走契约只读视图（定案 22：map 模块之外不裸读/自行查路径；
    SEE-1654 S6 结构钉）；无图 / 不新鲜 → 宇宙 = classify.gd_universe
    （即建图/续新将纳入的生产面），不抢在既有 warm-up 具名链之前下判。
    范围规则不可读时返回空（同上）。"""
    from .measurement.classify import ScopeError, gd_universe
    from .mutation.map_contract import MapContractError
    from .mutation.map_contract import view as _map_view
    from .mutation.truth_select import _outside_production_universe

    root = Path(project_root).resolve()
    rels: list[str] = []
    for p in paths:
        ap = Path(p).resolve()
        try:
            rels.append(ap.relative_to(root).as_posix())
        except ValueError:
            rels.append(ap.as_posix())
    try:
        mv = _map_view(str(root))
        universe = set(mv.doc.get("file_sha256") or {})
    except MapContractError:
        try:
            universe = {u.removeprefix("res://")
                        for u in gd_universe(root)}
        except ScopeError:
            return [], []
    outside = [rel for rel in rels if rel not in universe]
    if not outside:
        return [], []
    # 预检复用 truth_select 的生产宇宙判定（R-BUG-7 通道同一出处）：
    # 同为 classify.gd_universe；ScopeError 保守按宇宙内（non_production
    # 不含该目标），与原双段式 scope 计算逐点等价。
    non_production = [rel for rel in outside
                      if _outside_production_universe(str(root), rel)]
    return outside, non_production


def _load_performance_input(args: argparse.Namespace) -> tuple:
    """SEE-1623 H6：坏 JSON / 不可读 performance 文件转结构化信封——原始
    JSONDecodeError/OSError traceback 即工具崩溃形态（§5 exit 1 判定失败；
    stdout 恒有 JSON）。

    返回 (error_payload, performance_input)：error_payload 非 None 即调用方
    `_emit` 后终止；未请求 performance 文件时两者皆 None。"""
    if not args.performance_file:
        return None, None
    try:
        return None, json.loads(
            Path(args.performance_file).read_text(encoding="utf-8")
        )
    except (json.JSONDecodeError, OSError) as e:
        return ({
            "tool": "measure.risk",
            "ok": False,
            "summary": {
                "error": (f"performance file not usable: "
                          f"{args.performance_file}"),
                "reason": "performance_file_unparseable",
                "reason_detail": f"{type(e).__name__}: {e}",
                "suggested_action": (
                    "pass a JSON file written by a prior measure risk "
                    "report (performance block); check the path is readable"),
            },
            "failures": [{"reason": "performance_file_unparseable: "
                                    f"{type(e).__name__}: {e}"}],
        }), None


def _risk_core_tests_error(args: argparse.Namespace) -> str | None:
    """SEE-1769 §SPEC-011：生效的 `--core-tests` 路径必须存在且为目录
    （显式值或默认 `res://tests/unit/`）；`--skip-measure` 不测量故不校验。"""
    if getattr(args, "skip_measure", False):
        return None
    core = getattr(args, "core_tests", None)
    if core is None:
        core = "res://tests/unit/"
    text = str(core)
    if not text.strip():
        return ("measure risk: --core-tests path is empty — pass an existing "
                "GUT test directory via --core-tests")
    if text.startswith("res://"):
        rel = text[len("res://"):].lstrip("/")
        resolved = Path(args.project_root) / rel
    else:
        p = Path(text)
        resolved = p if p.is_absolute() else Path(args.project_root) / p
    if not resolved.is_dir():
        return (
            f"measure risk: --core-tests path does not exist: {text} "
            f"(resolved to {resolved}) — pass an existing GUT test "
            "directory via --core-tests (e.g. --core-tests "
            "res://tests/unit/)"
        )
    return None


def _risk_target_paths(args: argparse.Namespace) -> "tuple[list, dict | None]":
    """§SPEC-019/021：与 mutation/coverage 同口径——相对路径锚定项目根，
    不再按调用方 CWD 解析（同一写法在不同 CWD 下结果一致）。
    返回 (paths, missing_error)：missing_error 非 None 即调用方 `_emit`
    后终止。"""
    root = Path(args.project_root)
    paths = [(Path(p) if Path(p).is_absolute() else root / p)
             for p in args.files]
    missing = [str(p) for p in paths if not p.is_file()]
    if missing:
        return None, (
            {
                "tool": "measure.risk",
                "ok": False,
                "summary": {"error": f"target files not found: {missing}"},
                "failures": [{"reason": f"target files not found: {missing}"}],
            }
        )
    return paths, None


def _risk_universe_precheck(args: argparse.Namespace,
                            paths: list) -> "int | None":
    """SEE-1667 B-BUG-013：地图宇宙外目标在任何车道与 warm-up 之前具名
    失败（crap.md 的 target_not_in_map_universe 语义 + 重建指引；修前
    经 CoverageMappingError → tool_chain_gap 静默 ok=true，且越界文件
    还进 warm-up 烧 GUT 腿）。--skip-measure 与 mode=off 不走本预检。"""
    if args.skip_measure:
        return None
    from .mutation.truth_select import mode as _map_mode

    if _map_mode() == "off":
        return None
    outside, non_production = _risk_targets_outside_map_universe(
        args.project_root, paths)
    if not outside:
        return None
    # 复核第二批顺手项：全部越界目标都属非生产时，重建按构造无用——
    # suggested_action 不再以 rebuild 开头；action 与 head 单点合成，
    # 不再做前缀切片。
    if non_production and set(non_production) == set(outside):
        action = ("these are non-production files "
                  "(tests/non-production per scope rules); pass "
                  "production .gd targets")
    else:
        action = ("pass production .gd targets or "
                  "rebuild the map (`gqt measure map-update`)")
    head = f"{outside} — {action}"
    msg = "measure risk target_not_in_map_universe: " + head
    print(msg, file=sys.stderr)
    return _emit({
        "tool": "measure.risk", "ok": False,
        "summary": {
            "error": msg,
            "reason": "target_not_in_map_universe",
            "reason_detail": (
                "the attribution map does not bind these "
                "files (universe = production .gd per "
                ".gqt-scope.json rules / gutconfig face); "
                "measurement lanes would misroute them to "
                "tool_chain_gap"),
            "suggested_action": head + (
                " — rebuilding cannot include the "
                "non-production files "
                f"{non_production}: pass production .gd "
                "targets instead"
                if non_production and
                set(non_production) != set(outside) else ""),
            "targets_outside_universe": outside,
            **({"targets_non_production": non_production}
               if non_production else {}),
        },
        "failures": [{"reason":
                      "target_not_in_map_universe: "
                      + ", ".join(outside)}],
    })


def _risk_map_warmup(args: argparse.Namespace, paths: list) -> "int | None":
    """SEE-1605 §SPEC-001：首触 auto 生成须一次覆盖全部请求文件的首层目录——
    逐车道各自续新只绑定当前文件目录，跨目录文件会退化为逐车道增量
    （virgin 上即 QA 实测的静默落空）。预温（契约 refresh）生成失败 =
    本轮测量面不可用，具名中止（台账已留痕），不带病进入车道循环。"""
    if args.skip_measure:
        return None
    from .mutation.map_contract import MapContractError
    from .mutation.truth_select import (MutationSelectionError,
                                        SelectionError)
    from .mutation.verdict_source import BaselineSourceError
    try:
        _measure_risk_map_warmup(args.project_root,
                                 [str(p) for p in paths])
    except (MutationSelectionError, SelectionError, MapContractError,
            BaselineSourceError) as e:
        # §SPEC-009：具名原因同步走 stderr 披露，不得以空 stderr 仅留
        # 机器信封（stdout JSON 契约不变）。
        msg = (f"attribution map auto-generation failed: {e}; "
               "aborting before measurement lanes")
        print(msg, file=sys.stderr)
        return _emit({"tool": "measure.risk", "ok": False,
                      "summary": {"error": msg},
                      "failures": [{"reason": msg}]})
    return None


def _risk_report_persist(report: dict, report_path) -> "int | None":
    """§SPEC-021：可选 JSON 文件报告写入失败必须非零披露（不静默/不裸
    traceback）；stdout 契约不变，仅把失败转成统一信封。"""
    try:
        report_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8")
    except OSError as e:
        msg = f"report write failed: {report_path}: {e}"
        return _emit({"tool": "measure.risk", "ok": False,
                      "summary": {"error": msg},
                      "failures": [{"reason": msg}]})
    return None


def _risk_gen_error_gate(args: argparse.Namespace,
                         report_path) -> "int | None":
    """SEE-1605 §SPEC-002：auto 生成/重建失败时禁止假 `ok:true`——报告仍
    落盘供诊断，但 CLI 信封具名失败并退出非零。台账是生成是否成功的唯一
    出处（显式 map/mode=off/warmed 复用不产生 generate/rebuild 事件，
    skip-measure 不消费映射，均不受影响）。"""
    if args.skip_measure:
        return None
    from .mutation.truth_select import ledger
    gen_error = next(
        (e.get("error") or "attribution map auto-generation failed"
         for e in ledger()["events"]
         if e.get("action") in ("generate", "rebuild")
         and not e.get("ok", False)),
        None)
    if gen_error is None:
        return None
    # §SPEC-009：同上——运行后台账翻转出口的 stderr 同步披露。
    msg = (f"attribution map auto-generation failed: {gen_error}; "
           f"coverage lanes are run_error — see {report_path}")
    print(msg, file=sys.stderr)
    return _emit({"tool": "measure.risk", "ok": False,
                  "summary": {"error": msg,
                              "report": str(report_path)},
                  "failures": [{"reason": msg}]})


def cmd_measure_risk(args: argparse.Namespace) -> int:
    from .risk.shadow import run_shadow_from_paths

    early = _apply_godot_bin_or_contract("measure.risk", args)
    if early is not None:
        return early
    rc = _resolve_project_root_or_contract(
        "measure.risk", args, target=(args.files[0] if args.files else None))
    if rc is not None:
        return rc
    paths, missing_err = _risk_target_paths(args)
    if missing_err is not None:
        return _emit(missing_err)
    _perf_err, performance_input = _load_performance_input(args)
    if _perf_err is not None:
        return _emit(_perf_err)
    from .risk.shadow import PerformanceInputError, validate_performance_input
    try:
        validate_performance_input(performance_input)
    except PerformanceInputError as e:
        # §SPEC-003（B-BUG-011）：退役键 / 非对象与同参数的非 JSON 失败
        # 同位具名拒绝（早于 map 预温与任何测量车道），fail-loud 保留。
        return _emit(_error_envelope("measure.risk", str(e)))
    rc = _risk_universe_precheck(args, paths)
    if rc is not None:
        return rc
    core_err = _risk_core_tests_error(args)
    if core_err is not None:
        print(core_err, file=sys.stderr)
        return _emit({"tool": "measure.risk", "ok": False,
                      "summary": {"error": core_err},
                      "failures": [{"reason": core_err}]})
    rc = _risk_map_warmup(args, paths)
    if rc is not None:
        return rc
    report = run_shadow_from_paths(
        paths=paths,
        project_root=args.project_root,
        core_tests=args.core_tests,
        full_tests=args.full_tests,
        skip_measure=args.skip_measure,
        performance_input=performance_input,
    )
    report_path = Path(args.report)
    rc = _risk_report_persist(report, report_path)
    if rc is not None:
        return rc
    rc = _risk_gen_error_gate(args, report_path)
    if rc is not None:
        return rc
    scored = report["ranking"]["top"]
    eligible_files = report["confidence"]["sample_files"]
    negative_files = report["confidence"]["negative_files"]
    # SEE-1667 D-002（Owner 2026-12-02 默认裁决）：测量模式下没有任何
    # 合格文件（eligible==0 且 negative>0）不得静默 ok=true——报告仍
    # 落盘供诊断，信封具名失败 exit 1、stderr 同步；--skip-measure
    # 静态干跑只披露、不改退出码（该形态不走此分支上方 warm-up，且
    # eligible 语义为静态资格，直接按本判据在 skip 分支前放行）。"""
    if not args.skip_measure and eligible_files == 0 and negative_files > 0:
        msg = ("measure risk: no eligible files in measurement mode "
               f"({negative_files} negative file(s) routed to gap lanes — "
               f"see report {report_path})")
        print(msg, file=sys.stderr)
        return _emit({
            "tool": "measure.risk",
            "ok": False,
            "summary": {
                "report": str(report_path),
                "error": msg,
                "reason": "no_eligible_files",
                "evidence_level": "exploratory",
                "diagnostic_only": True,
                "dynamic_cache": False,
                "records": len(report["records"]),
                "scored": len(scored),
                "unknown_share": report["unknown"]["share"],
                "eligible_files": eligible_files,
                "negative_files": negative_files,
            },
            "failures": [{"reason": msg}],
        })
    return _emit(
        {
            "tool": "measure.risk",
            "ok": True,
            "summary": {
                "report": str(report_path),
                "evidence_level": "exploratory",
                "diagnostic_only": True,
                "dynamic_cache": False,
                "records": len(report["records"]),
                "scored": len(scored),
                "unknown_share": report["unknown"]["share"],
                "eligible_files": eligible_files,
                "negative_files": negative_files,
            },
            "failures": [],
        }
    )


def cmd_measure_parity(args: argparse.Namespace) -> int:
    from .complexity.parity import parity_paths
    from .registry.snapshot import (SNAPSHOT_VERSION, SnapshotWriteError,
                                    save_snapshot)

    rc = _resolve_project_root_or_contract(
        "measure.parity", args, target=(args.paths[0] if args.paths else None))
    if rc is not None:
        return rc
    paths = [Path(p) for p in args.paths]
    missing = [str(p) for p in paths if not p.exists()]
    if missing:
        return _emit(
            {
                "tool": "measure.parity",
                "ok": False,
                "summary": {"error": f"paths not found: {missing}"},
                "failures": [{"reason": f"paths not found: {missing}"}],
            }
        )
    report = parity_paths(paths, args.project_root)
    snapshot_files = report.pop("_snapshot_files", {})
    if args.registry_out:
        try:
            save_snapshot(
                {
                    "snapshot_version": SNAPSHOT_VERSION,
                    "project_root": args.project_root,
                    # census fields the §SPEC-017 jq gate reads from the snapshot
                    "summary": {
                        "func_entries": report["summary"]["func_entries"],
                        "lambda_entries": report["summary"]["lambda_entries"],
                        "unparseable": report["summary"]["unparseable"],
                        "inner_class_files":
                            report["summary"]["inner_class_files"],
                    },
                    "files": snapshot_files,
                },
                args.registry_out,
            )
        except SnapshotWriteError as e:
            # §SPEC-002（A-BUG-03）：写盘失败具名信封——先落盘的产物不翻
            # 转出口，不假 ok=true；错误文本带目标路径与原因。
            return _emit(_error_envelope("measure.parity", str(e)))
    report["summary"]["registry_out"] = args.registry_out
    try:
        Path(args.report).write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8"
        )
    except OSError as e:
        # §SPEC-021 同款：可选 JSON 报告写失败非零披露，stdout 契约不变。
        return _emit(_error_envelope(
            "measure.parity",
            f"parity report write failed: {args.report}: {e}"))
    report["summary"]["report"] = args.report
    return _emit(report)


def cmd_measure_registry_diff(args: argparse.Namespace) -> int:
    from .registry.snapshot import (SnapshotFormatError, SnapshotWriteError,
                                    diff_registries, load_snapshot,
                                    save_snapshot)

    try:
        old = load_snapshot(args.old)
        new = load_snapshot(args.new)
    except SnapshotFormatError as e:
        # §SPEC-004（A-BUG-04/21）：形态不符具名拒绝——parity 报告、
        # `{}` 等不再进入 diff，也不再有裸 AttributeError。
        return _emit(
            {
                "tool": "measure.registry-diff",
                "ok": False,
                "summary": {"error": str(e)},
                "failures": [{"reason": f"snapshot format invalid: {e}"}],
            }
        )
    except (OSError, ValueError) as e:
        # json.JSONDecodeError is a ValueError subclass: unparseable or
        # missing snapshots fail loud with the unified contract (ok=false)
        return _emit(
            {
                "tool": "measure.registry-diff",
                "ok": False,
                "summary": {"error": str(e)},
                "failures": [{"reason": f"snapshot load failed: {e}"}],
            }
        )
    diff = diff_registries(old, new)
    if args.out:
        try:
            save_snapshot(diff, args.out)
        except SnapshotWriteError as e:
            # §SPEC-002（A-176）：差分落盘失败具名信封，带目标路径与原因。
            return _emit(_error_envelope("measure.registry-diff", str(e)))
        diff["summary"]["out"] = args.out
    return _emit(diff)


def cmd_measure_scope(args: argparse.Namespace) -> int:
    """§SPEC-031（R4）只读命令：范围解析结果打印（逐目录计数 + 带理由
    排除清单 + 引用警告）——QA 在真副本上逐目录对账用（零写入零 GUT）。

    SEE-1667 R-BUG-6：无旗标时沿家族契约从 CWD 向上发现 `project.godot`
    （projectroot 单一解析源）；整条路径都没有才具名失败（与
    `measure suite` 同族文案），不再静默把 CWD 当项目根输出全生产分析。"""
    from .measurement.classify import ScopeError, discover_scope

    if args.project_root:
        root = Path(args.project_root).resolve()
        # §SPEC-031/C3-R21（LOW ①）：不存在的项目根具名失败——缺目录不是
        # 「未配置走默认」，不得 ok=true + defaults_used。
        # SEE-1769 §SPEC-012：三条失败路径与成功路径同一序列化口径
        # （ensure_ascii=False、indent=2）——经统一 `_emit` 出口。
        if not root.is_dir():
            return _emit({"tool": "measure.scope", "ok": False,
                          "summary": {"project_root": str(root),
                                      "error": f"project root not found: "
                                               f"{root}"},
                          "failures": [{"reason":
                                        f"project root not found: {root}"}]})
    else:
        from .projectroot import ProjectRootError, resolve_project_root
        try:
            root = resolve_project_root(None)
        except ProjectRootError as e:
            return _emit({"tool": "measure.scope", "ok": False,
                          "summary": {"error": str(e)},
                          "failures": [{"reason": str(e)}]})
    try:
        u = discover_scope(root)
    except ScopeError as e:
        return _emit({"tool": "measure.scope", "ok": False,
                      "summary": {"error": str(e)},
                      "failures": [{"reason": str(e)}]})
    d = u["disclosure"]
    payload = {"tool": "measure.scope", "ok": True,
               "failures": [],
               "summary": {
                   "project_root": str(root),
                   "rules_file_present": d["rules_file_present"],
                   "rules_sha256": d["rules_sha256"],
                   "defaults_used": d["defaults_used"],
                   "unconfigured_hint": d["unconfigured_hint"],
                   "counts": d["counts"],
                   "universe_count": d["universe_count"],
                   "gd_count": len(u["gd"]),
                   "production": u["production"],
                   "non_production": u["non_production"],
                   "test": u["test"],
                   "non_test": u["non_test"],
                   "per_dir_counts": d["per_dir_counts"],
                   "gut_dirs_effective": d["gut_dirs_effective"],
                   "gut_dirs_excluded": d["gut_dirs_excluded"],
                   "features_excluded": d["features_excluded"],
                   "excluded_production": d["excluded_production"],
                   "excluded_production_stats":
                       d["excluded_production_stats"],
                   "excluded_reference_warnings":
                       d["excluded_reference_warnings"],
               }}
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


def cmd_measure_suite(args: argparse.Namespace) -> int:
    from .measurement.recipe import build_recipe

    rc = _resolve_project_root_or_contract("measure.suite", args)
    if rc is not None:
        return rc
    exclusions = []
    for raw in args.exclude:
        # D-W3A-1: entry may contain `://` (res://… schemes) — take scope at
        # the FIRST colon and reason at the LAST; everything between is the
        # entry. Missing any of the three segments stays fail-loud.
        scope, _, remainder = raw.partition(":")
        entry, sep, reason = remainder.rpartition(":")
        if not scope or not sep or not entry or not reason:
            error = (f"--exclude expects scope:entry:reason (entry may contain "
                     f"':' as in res://…), got {raw!r}")
            return _emit({
                "tool": "measure.suite",
                "ok": False,
                "summary": {"error": error},
                "failures": [{"reason": error}],
            })
        exclusions.append({"scope": scope, "entry": entry, "reason": reason})
    recipe, error = build_recipe(
        args.project_root, exclusions=exclusions,
    )
    if error is not None:
        return _emit({
            "tool": "measure.suite",
            "ok": False,
            "summary": {"error": error},
            "failures": [{"reason": error}],
        })
    out_path = Path(args.out)
    try:
        out_path.write_text(
            json.dumps(recipe, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8"
        )
    except OSError as e:
        # §SPEC-001（B-BUG-001）：--out 写失败具名信封（带目标路径与原因），
        # 不再裸 FileNotFoundError；不自动建目录。
        return _emit(_error_envelope(
            "measure.suite", f"recipe write failed: {out_path}: {e}"))
    from .measurement.exclusion_face import unmatched_exclusions

    unmatched = unmatched_exclusions(args.project_root, recipe)
    if unmatched:
        print(f"measure suite: unmatched gut_dir exclusion(s): "
              f"{unmatched}", file=sys.stderr)
    return _emit({
        "tool": "measure.suite",
        "ok": True,
        "summary": {
            "recipe_version": recipe["recipe_version"],
            "recipe_hash": recipe["recipe_hash"],
            "out": str(out_path),
            "gut_dirs": len(recipe["gut_face"]["dirs"]),
            "gherkin_features": recipe["gherkin_face"]["count"],
            "exclusions": len(recipe["exclusions"]),
            "unmatched_exclusions": unmatched,
        },
        "failures": [],
    })


def cmd_measure_coverage(args: argparse.Namespace) -> int:
    from .coverage.runner import run_coverage

    # §SPEC-1525-001/002：godot-bin 覆盖先行——映射构建/增量仍需要 Godot
    # （新鲜投影不启动进程时可无执行成本，但构建阶段必须能解析二进制）。
    early = _apply_godot_bin_or_contract("measure.coverage", args)
    if early is not None:
        return early
    rc = _resolve_project_root_or_contract("measure.coverage", args,
                                           target=getattr(args, "file", None))
    if rc is not None:
        return rc
    from .coverage.evidence import prune_sinks as _prune
    from pathlib import Path as _P

    if not getattr(args, "prune_sinks", None) and not args.file:
        return _emit({
            "tool": "measure.coverage",
            "ok": False,
            "summary": {"error": "measure mode requires a target file "
                               "(or --prune-sinks)"},
            "failures": [{"reason": "measure mode requires a target file"}],
        })
    if getattr(args, "prune_sinks", None):
        # --prune-sinks 仅清理旧文件，绝不产生覆盖答案（§SPEC-027 A16）。
        result = _prune(args.project_root,
                        retention_days=getattr(args, "retain_days", 7))
        result.update({"tool": "measure.coverage", "ok": True})
        return _emit(result)
    from .gutexec.engine import BinaryConfigError
    # 缺 godot 时不预导入（新鲜投影不需要）；映射缺失/失效时构建阶段会
    # fail-loud（BinaryConfigError 由下方领域 JSON 出口收口）。
    _gcmd, _gok, _greason = _godot_bin_ready(_P(args.project_root))
    if _gok:
        rc = _bootstrap_import_or_contract("measure.coverage", args)
        if rc is not None:
            return rc
    try:
        result = run_coverage(
            file_path=args.file,
            project_root=args.project_root,
            min_percent=args.min_percent,
            timeout_s=getattr(args, "timeout", None),
            tests_glob=args.tests,
            evidence_out=getattr(args, "evidence_out", None),
        )
    except BinaryConfigError as e:
        return _emit({"tool": "measure.coverage", "ok": False,
                      "summary": {"error": str(e)},
                      "failures": [{"reason": str(e)}]})
    except FileNotFoundError as e:
        result = {
            "tool": "measure.coverage",
            "ok": False,
            "summary": {"file": args.file, "error": str(e)},
            "failures": [{"reason": str(e)}],
        }
    except _lark_unexpected_input() as e:
        # SEE-1623 H6：非 .gd 目标 / 畸形 .gd 的解析异常转结构化信封——
        # stdout 恒有 JSON、零 traceback 泄漏（§5：判定侧输入畸形 =
        # 判定失败 exit 1，不是用法错误 exit 2）。
        return _emit({
            "tool": "measure.coverage",
            "ok": False,
            "summary": {
                "file": str(args.file),
                "error": "coverage target is not parseable GDScript",
                "reason": "target_not_parseable_gdscript",
                "reason_detail": str(e),
                "suggested_action": (
                    "pass a .gd GDScript file as the coverage target; "
                    "if the target is a .gd file, fix the syntax error "
                    "at the cited line/column (parse detail in "
                    "reason_detail)"),
            },
            "failures": [{"reason":
                          f"target_not_parseable_gdscript: {str(e)[:200]}"}],
        })
    return _emit(result)


def _measure_causal_arg_error(args: argparse.Namespace) -> str | None:
    """SEE-1769 §SPEC-006：`--attribution-causal` 依赖 `--test-attribution`。

    入口具名前置失败（不静默降级继续完整测量），文案给可执行修正做法。"""
    if getattr(args, "attribution_causal", False) \
            and not getattr(args, "test_attribution", False):
        return ("--attribution-causal requires --test-attribution — pass "
                "both flags together (e.g. --test-attribution "
                "--attribution-causal) or drop --attribution-causal")
    return None


def _attribution_args(args: argparse.Namespace
                      ) -> tuple[bool, str | None, bool]:
    """§SPEC-083：`--test-attribution` 开关与其产物路径的默认推导。

    仅在开关开启时落到 `<--out>.attribution.json`（产物随报告落盘；
    定案 20：路径参数退役）。`--attribution-causal`（R2）依附归属
    开关：开关未开时忽略。"""
    enabled = bool(getattr(args, "test_attribution", False))
    out = f"{args.out}.attribution.json" if enabled else None
    causal = bool(getattr(args, "attribution_causal", False)) and enabled
    return enabled, out, causal


def cmd_measure_map_update(args: argparse.Namespace) -> int:
    """§SPEC-036（定案 20）：契约 `refresh` 的薄适配——不带任何路径
    参数，一次创建 / 增量 / 全量（或报告已新鲜并说明本次是哪一种）。"""
    # SEE-1753 §SPEC-003：并行度非法值在入口具名失败（exit 1、单条 JSON、
    # 零 traceback）——校验走解析单源（refresh 内同函数再查一遍），错误
    # 含字段名与非法原值。
    from .mutation.map_contract import (MapContractError,
                                       resolve_map_gherkin_shards,
                                       resolve_map_shard_width)
    try:
        resolve_map_shard_width(getattr(args, "shard_width", None))
        resolve_map_gherkin_shards(getattr(args, "gherkin_shards", None))
    except MapContractError as e:
        return _emit({"tool": "measure.map-update", "ok": False,
                      "summary": {"error": str(e)},
                      "failures": [{"reason": str(e)}]})
    rc = _resolve_project_root_or_contract("measure.map-update", args)
    if rc is not None:
        return rc
    rc = _apply_godot_bin_or_contract("measure.map-update", args)
    if rc is not None:
        return rc
    # C3-R19（P2/要点④）：模块从 `.mutation.*` 导入（旧处理函数两处
    # import 的模块路径都错、BaselineSourceError 未导入 → 入口整体
    # 崩）；`mode` 取刷新前 status 的 would_refresh（空 = fresh）；续新
    # 抛出的任何具名失败都转具名 JSON（零 traceback；旧图字节不变由
    # 契约 refresh 的原子装填承担）。C3-R32：`reason` 取计划对象的原因
    # （status 输出的 `reason` 键）——不再从因素前缀字符串反推。
    from .mutation.map_contract import MapContractError, refresh, status
    from .mutation.truth_select import (
        MutationSelectionError, SelectionError,
    )
    from .mutation.verdict_source import BaselineSourceError
    from .measurement.shadowio import GUT_DIAGNOSTICS_LEDGER
    GUT_DIAGNOSTICS_LEDGER.clear()  # §SPEC-010（G-R1）：当次 run 从零累积
    root = str(Path(args.project_root).resolve())
    mode = "unknown"
    reason = None
    try:
        st = status(root, [])
        mode = st.get("would_refresh") or "fresh"
        reason = st.get("reason")
        outcome = refresh(root, [], timeout_s=int(args.timeout),
                          renew_budget_s=getattr(args, "renew_budget", None),
                          shard_width=getattr(args, "shard_width", None),
                          gherkin_shards=getattr(args, "gherkin_shards",
                                                 None))
    except (MapContractError, BaselineSourceError, SelectionError,
            MutationSelectionError) as e:
        # §SPEC-010（工作项 G-R10）：续新/回退重建抛异常时腿可能已经跑了
        # （恰恰是脚本坏掉最需要点名的形态）——失败出口带诊断。
        from .measurement.shadowio import GUT_DIAGNOSTICS_LEDGER
        summary = {"mode": mode, "error": str(e)}
        if GUT_DIAGNOSTICS_LEDGER:
            summary["gut_diagnostics"] = list(GUT_DIAGNOSTICS_LEDGER)
            GUT_DIAGNOSTICS_LEDGER.clear()
        return _emit({"tool": "measure.map-update", "ok": False,
                      "summary": summary,
                      "failures": [{"reason": str(e)}]})
    view = outcome.get("view")
    doc = getattr(view, "doc", None) or {}
    # O-6（决策 27/§SPEC-049）：本次 run 产出的地图 feature 臂 invalid
    # → ok=false、exit 1——summary 写明臂（gherkin）、步骤（取
    # invalid_reason）、原因，并写明地图已更新、GUT 臂结果保留（决策 25：
    # 两臂解耦，地图照常装填）。「本次产物」= 本次 run 执行了续新/创建
    # （already_fresh = 本次什么都没做，输出保持既有契约逐字节相同）。
    gh_state = (doc.get("arms_state") or {}).get("gherkin") or {}
    if gh_state.get("state") == "invalid" and \
            not outcome.get("already_fresh", False):
        return _emit(_map_update_invalid_payload(mode, reason, view,
                                                 outcome, gh_state))
    summary = _map_update_success_summary(mode, reason, view, outcome, doc)
    # §SPEC-010（工作项 G-R1）：本次 run 真跑了腿时诊断落到命令输出；
    # already_fresh（本次什么都没做）保持既有契约逐字节相同（不落键）。
    if not outcome.get("already_fresh", False):
        from .measurement.shadowio import GUT_DIAGNOSTICS_LEDGER
        if GUT_DIAGNOSTICS_LEDGER:
            summary["gut_diagnostics"] = list(GUT_DIAGNOSTICS_LEDGER)
            GUT_DIAGNOSTICS_LEDGER.clear()
    return _emit({"tool": "measure.map-update", "ok": True,
                  "summary": summary,
                  "failures": []})


def _map_update_invalid_payload(mode, reason, view, outcome,
                                gh_state: dict) -> dict:
    """O-6 失败响应体：invalid 臂（gherkin）、步骤（取 invalid_reason）、
    地图已更新、GUT 臂结果保留。"""
    inv_reason = str(gh_state.get("invalid_reason")
                     or "feature arm invalid")
    # §SPEC-010（工作项 G-R10）：invalid 臂出口（本次 run 真跑了腿——
    # 地图已更新）同样带诊断；already_fresh 不进本分支（上层条件排除）。
    from .measurement.shadowio import GUT_DIAGNOSTICS_LEDGER
    summary = {"mode": mode,
               "map_path": getattr(view, "map_path", None),
               "already_fresh": outcome.get("already_fresh", False),
               "fresh": outcome.get("fresh"),
               "map_updated": True,
               "invalid_arm": "gherkin",
               "invalid_step": inv_reason,
               "detail": ("feature arm invalid — map updated with the "
                          "arm marked invalid; GUT arm results kept "
                          "(decision 25 arms decoupled, O-6)")}
    if GUT_DIAGNOSTICS_LEDGER:
        summary["gut_diagnostics"] = list(GUT_DIAGNOSTICS_LEDGER)
        GUT_DIAGNOSTICS_LEDGER.clear()
    if reason:
        summary["reason"] = reason
    return {"tool": "measure.map-update", "ok": False,
            "summary": summary,
            "failures": [{"reason": f"gherkin arm invalid: "
                                    f"{inv_reason}"}]}


def _project_map_parallelism(summary: dict, outcome: dict) -> None:
    """SEE-1753 §SPEC-007/更正：写入并行度四键（有且仅有 parallelism
    时）与全局槽两键（恒写，与引擎闸同源只披露不改语义）——键集合与
    写入顺序与内嵌版逐字相同。"""
    parallelism = outcome.get("parallelism") or {}
    if parallelism:
        summary["shard_width"] = parallelism.get("shard_width")
        summary["shard_width_source"] = parallelism.get(
            "shard_width_source")
        summary["gherkin_shards"] = parallelism.get("gherkin_shards")
        summary["gherkin_shards_source"] = parallelism.get(
            "gherkin_shards_source")
    from .mutation.map_contract import resolve_global_godot_slots
    _slots, _slots_source = resolve_global_godot_slots()
    summary["global_godot_slots"] = _slots
    summary["global_godot_slots_source"] = _slots_source


def _map_update_success_summary(mode, reason, view, outcome, doc) -> dict:
    """成功响应的 summary + 台账 reason 回填。C3-R28（L-A/B7）：reason
    只在本次涉及重建时在场——台账里的 `increment.reason` 是上一次重建
    的原因，`fresh` 响应（本次什么都没做）不得回显。"""
    summary = {"mode": mode,
               "map_path": getattr(view, "map_path", None),
               "already_fresh": outcome.get("already_fresh", False),
               "fresh": outcome.get("fresh")}
    # SEE-1720 §SPEC-003：续新总时限与来源随本次实际续新披露（already_
    # fresh 响应保持既有契约逐字节相同，不加键）。
    renewal = outcome.get("renewal") or {}
    if renewal and not outcome.get("already_fresh", False):
        summary["renewal_budget_s"] = renewal.get("budget_s")
        summary["renewal_budget_source"] = renewal.get("source")
    _project_map_parallelism(summary, outcome)
    if not reason and not outcome.get("already_fresh", False):
        reason = (doc.get("increment") or {}).get("reason")
    if reason:
        summary["reason"] = reason
    return summary


def _attribution_usable(attribution_out, run_started: float,
                        project_root: str | None = None) -> bool:
    """行映射可用性（A22 中央校验）：schema/臂执行证据/目标文件绑定/
    recipe 全部一致才算可用（定案 21：增量不可用的拒绝门作废）。

    union 不可认证 ≠ 产物不可用——陈旧产物不得冒充本轮可用证据。
    """
    if not attribution_out:
        return False
    import json as _json
    from pathlib import Path as _P

    try:
        from .measurement.recipe import build_recipe, recipe_hash as _raw_hash
        from .mutation.truth_select import arms_valid
        map_file = _P(attribution_out)
        doc = _json.loads(map_file.read_text(encoding="utf-8"))
        # 中央校验 1：臂执行完整性（probes/bundles/pairs）
        if not arms_valid(doc.get("arms_state") or {}):
            return False
        # project_root 由调用侧显式传入（--attribution-out/--out 可指到
        # 仓库外，路径算术猜根会把校验错归因为 recipe 漂移）。
        root = _P(project_root) if project_root \
            else _P(attribution_out).parent.parent
        # 中央校验 3：recipe 一致（当前树可复算同一 pristine 哈希）。
        if doc.get("recipe_hash_pristine"):
            recipe, error = build_recipe(root)
            if error is not None:
                return False
            # C3-R22（D3）：pristine 复算与 `_fresh_recipe_hash`/orchestrator
            # 同口径——剥离 toolchain（环境无关的磁盘树面）。
            if _raw_hash({k: v for k, v in recipe.items()
                          if k not in ("recipe_hash", "toolchain")}) != \
                    doc.get("recipe_hash_pristine"):
                return False
        # C3-R23（R1）：中央校验 3b——工具链面（存储注入域哈希 vs 现算）
        # 与新鲜度入口同一现算口径；漂移 = Godot/GUT/gqt 版本或 bin 指向
        # 变化，陈旧产物不得冒充本轮可用证据。
        stored_report = doc.get("report_recipe_hash")
        if isinstance(stored_report, str) and stored_report:
            from .mutation.truth_select import _current_report_recipe_hash
            if _current_report_recipe_hash(str(root)) != stored_report:
                return False
        # 中央校验 4：本轮时间锚（映射文件不早于本轮开始——替代原 mtime
        # 单点判新，仍保留防止上轮产物冒充）
        return map_file.stat().st_mtime >= run_started - 1.0
    except (OSError, ValueError):
        return False


def _acceptance_paused_single_arm(report: dict) -> bool:
    """SEE-1623 H4-A（Owner 2026-11-23 裁决 A）：暂停期间单臂可用判定。

    gherkin_arm 暂停披露在场 且 gut_full 臂 state=valid（臂门控已覆盖
    new_failures/超时/run_error/空测试面等 invalid 原因）→ 单臂可用。
    恢复双臂运行时无该披露 → 恒 False（回到 union 认证语义）。"""
    if not isinstance(report.get("gherkin_arm"), str):
        return False
    arms = report.get("arms") or []
    gut = next((a for a in arms
                if isinstance(a, dict) and a.get("arm") == "gut_full"), None)
    return bool(gut and gut.get("state") == "valid")


def _all_arms_valid(report: dict) -> bool:
    """每个在场臂 state=valid（arm 门控已覆盖 new_failures/超时/
    run_error/空测试面等 invalid 原因）；无 arms 块 = 无正面证据 → False。"""
    arms = report.get("arms") or []
    entries = [a for a in arms if isinstance(a, dict) and a.get("state")]
    return bool(entries) and all(a.get("state") == "valid" for a in entries)


def _dual_arm_uncertified(report: dict, attribution_out,
                          attribution_usable: bool) -> bool:
    """SEE-1667 D-001（Owner 2026-12-02 默认裁决）：默认双臂普通 run 的
    「产物可用但 union 未认证」档——两臂 valid、可测子集非空且全有效、
    union 因 vacuous / no_probe_fired 文件未认证、无归属请求。单臂暂停
    路径（single_arm_usable_gherkin_paused）与归属路径
    （artifacts_usable_union_uncertified）优先，零变化。"""
    if attribution_out is not None or attribution_usable:
        return False
    union = report.get("union") or {}
    measurable = union.get("measurable") or {}
    unmeasurable = union.get("unmeasurable") or []
    return (not union_certified(report)
            and _all_arms_valid(report)
            and bool(measurable.get("files"))
            and bool(measurable.get("all_valid"))
            and bool(unmeasurable))


def union_certified(report: dict) -> bool:
    return bool(report.get("ok"))


def _measure_run_summary(report: dict, attribution_out,
                         attribution_usable: bool) -> tuple[dict, bool]:
    """measure run 摘要 + 退出判定：区分映射可用与 union 未认证。

    SEE-1623 H4-A（Owner 裁决 A）：acceptance 暂停期间普通 run（无
    --test-attribution，即 attribution_out 缺省）按单臂可用语义——
    gut_full 有效且通过 → ok=true / exit 0、certification=uncertified、
    exit_semantics=single_arm_usable_gherkin_paused（保留
    gherkin_arm 暂停披露）；gut_full 无效/失败仍 failed / exit 1。
    归属路径（--test-attribution）与恢复双臂路径语义零变化。
    SEE-1667 D-001（Owner 2026-12-02 默认裁决）：普通 run 两臂 valid、
    可测子集全有效、只是合并结果因不可测文件未认证 → exit 0、
    exit_semantics=artifacts_usable_union_uncertified_dual_arm、
    certification=uncertified，stderr 由 cmd_measure_run 列不可测文件
    与原因；臂 invalid 等真失败仍 failed / exit 1。"""
    certified = union_certified(report)
    single_arm_usable = (attribution_out is None and not certified
                         and not attribution_usable
                         and _acceptance_paused_single_arm(report))
    dual_arm_uncertified = (not certified and not single_arm_usable
                            and _dual_arm_uncertified(report, attribution_out,
                                                      attribution_usable))
    if certified:
        certification, exit_semantics, ok = (
            "certified", "certified", True)
    elif single_arm_usable:
        certification, exit_semantics, ok = (
            "uncertified", "single_arm_usable_gherkin_paused", True)
    elif dual_arm_uncertified:
        certification, exit_semantics, ok = (
            "uncertified", "artifacts_usable_union_uncertified_dual_arm",
            True)
    elif attribution_usable:
        certification, exit_semantics, ok = (
            "uncertified", "artifacts_usable_union_uncertified", True)
    else:
        certification, exit_semantics, ok = ("unusable", "failed", False)
    summary = dict(report)
    summary.update({
        "certification": certification,
        "union_certified": certified,
        "attribution_usable": attribution_usable,
        "exit_semantics": exit_semantics,
    })
    if attribution_out:
        summary["attribution_map"] = str(attribution_out)
    return summary, ok


def _load_baseline_failures(bf_path) -> tuple:
    """§SPEC-064b：`--baseline-failures` 装载与形态校验（自 cmd_measure_run
    原样搬移）。返回 (error_payload, pairs)：error_payload 非 None 即调用方
    `_emit` 后终止；未请求时两者皆 None。"""
    if not bf_path:
        return None, None
    try:
        doc = json.loads(Path(bf_path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return ({"tool": "measure.run", "ok": False,
                 "summary": {"error": f"baseline-failures load failed: {e}"},
                 "failures": [{"reason":
                               f"baseline-failures load failed: {e}"}]},
                None)
    pairs = doc.get("pairs") if isinstance(doc, dict) else doc
    if not isinstance(pairs, list) \
            or not all(isinstance(x, list) and len(x) == 2
                       and all(isinstance(y, str) for y in x)
                       for x in pairs):
        return ({"tool": "measure.run", "ok": False,
                 "summary": {"error":
                             "baseline-failures must be a JSON "
                             "array of [script, test] pairs (or "
                             "{\"pairs\": [...]}) — bare names are "
                             "identity-ambiguous (§SPEC-064b)"},
                 "failures": [{"reason": "baseline-failures "
                                         "malformed"}]},
                None)
    return None, {(x[0], x[1]) for x in pairs}


def _load_intolerant_config(it_path, tool: str = "measure.run") -> tuple:
    """`--intolerant-tests` 装载与形态校验。返回 (error_payload, config)：
    error_payload 非 None 即调用方 `_emit` 后终止；未请求时两者皆 None。
    tool 参数定信封的 tool 名（measure.run 与 mutation 同名校旗标共用
    同一校验——SEE-1667 §SPEC-016(2)）。"""
    if not it_path:
        return None, None
    try:
        it_doc = json.loads(Path(it_path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return ({"tool": tool, "ok": False,
                 "summary": {"error":
                             f"intolerant-tests load failed: {e}"},
                 "failures": [{"reason":
                               f"intolerant-tests load failed: "
                               f"{e}"}]},
                None)
    if not isinstance(it_doc, dict):
        return ({"tool": tool, "ok": False,
                 "summary": {"error":
                             "intolerant-tests must be an object "
                             "with optional tests/coverage_"
                             "limitations arrays"},
                 "failures": [{"reason": "intolerant-tests "
                                         "malformed"}]},
                None)
    # SEE-1667 §SPEC-016(2) + 复核第四批顺手项：入口复用建图腿的唯一
    # 解析器（orchestrator._parse_intolerant_config，§SPEC-065 全量校验
    # 含 gherkin_scenarios/退役键拒绝）——形态不符在入口即拒，不等建图
    # 腿；单一校验出处，不再手写第二份。
    from .measurement.orchestrator import MeasurementError
    from .measurement.orchestrator import _parse_intolerant_config
    try:
        _parse_intolerant_config(it_doc)
    except MeasurementError as e:
        return ({"tool": tool, "ok": False,
                 "summary": {"error": f"intolerant-tests malformed: {e}"},
                 "failures": [{"reason": f"intolerant-tests malformed: "
                                         f"{e}"}]},
                None)
    return None, it_doc


def _load_run_recipe(args: argparse.Namespace) -> "tuple[dict | None, dict | None]":
    """recipe 装载与校验（原 cmd_measure_run 头段搬移）。§SPEC-019：
    recipe 校验（输入契约）先于项目根解析，保持既有错误优先级。
    返回 (recipe, error)：error 非 None 即调用方 `_emit` 后终止。"""
    from .measurement.recipe import verify_recipe

    recipe_path = Path(args.recipe)
    try:
        recipe = json.loads(recipe_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return None, {"tool": "measure.run", "ok": False,
                      "summary": {"error": f"recipe load failed: {e}"},
                      "failures": [{"reason": f"recipe load failed: {e}"}]}
    ok, reason = verify_recipe(recipe)
    if not ok:
        return None, {"tool": "measure.run", "ok": False,
                      "summary": {"error": f"recipe invalid: {reason}"},
                      "failures": [{"reason": f"recipe invalid: {reason}"}]}
    return recipe, None


def _run_measurement_or_emit(args: argparse.Namespace, roots, targets,
                             recipe, probe_keys, baseline_failures,
                             intolerant_config
                             ) -> "tuple[dict | None, str | None, dict | None]":
    """run_measurement 调用 + MeasurementError 信封（原主体 try 块搬移）。
    返回 (report, attribution_out, error)：error 非 None 即调用方 `_emit`
    后终止。"""
    from .measurement.orchestrator import MeasurementError, run_measurement

    test_attribution, attribution_out, attribution_causal = (
        _attribution_args(args))
    try:
        report = run_measurement(
            args.project_root, targets, recipe,
            probe_keys=probe_keys, timeout_s=args.timeout,
            evidence_out=getattr(args, "evidence_dir", None),
            scope_roots=[str(r) for r in roots],
            stability_baseline=getattr(args, "stability_baseline", None),
            shard_width=getattr(args, "shard_width", 6),
            gherkin_shards=getattr(args, "gherkin_shards", 4),
            shard_log_dir=getattr(args, "shard_log_dir", None),
            baseline_failures=baseline_failures,
            intolerant_config=intolerant_config,
            gherkin_repeats=getattr(args, "gherkin_repeats", 3),
            test_attribution=test_attribution,
            attribution_out=attribution_out,
            attribution_causal=attribution_causal,
            arms_parallel=bool(getattr(args, "arms_parallel", False)),
            gherkin_adaptive=bool(
                getattr(args, "gherkin_adaptive", False)))
    except MeasurementError as e:
        return None, None, (
            {"tool": "measure.run", "ok": False,
             "summary": {"error": str(e), "measurement_error": True},
             "failures": [{"reason": f"measurement_error: {e}"}]})
    return report, attribution_out, None


def _write_measurement_report(report: dict, out_path) -> "dict | None":
    """§SPEC-007 同类收口：测量报告写失败具名信封（带目标路径与原因）；
    自动建父目录的既有行为不变，建目录与写两步的 OSError 都收口
    （Atlas 复核 R1：父目录建不出来时不再裸抛）。"""
    try:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2),
                            encoding="utf-8")
    except OSError as e:
        return _error_envelope(
            "measure.run",
            f"measurement report write failed: {out_path}: {e}")
    return None


def _disclose_dual_arm_unmeasurable(report: dict) -> None:
    """SEE-1667 D-001：union 未认证但产物可用——stderr 列不可测文件与
    原因（机器信封 stdout 契约不变）。"""
    for u in (report.get("union") or {}).get("unmeasurable") or []:
        print(f"measure: unmeasurable file {u.get('file')}: "
              f"{u.get('reason')}", file=sys.stderr)


def _measure_run_targets(args: argparse.Namespace) -> "tuple[list, list, dict | None]":
    """roots/targets 解析（原 cmd_measure_run 中段搬移）。返回
    (roots, targets, error)：error 非 None 即调用方 `_emit` 后终止。"""
    roots = [Path(r) for r in args.roots]
    targets = _gd_targets_under_roots(roots)
    if not targets:
        return None, None, (
            {"tool": "measure.run", "ok": False,
             "summary": {"error": "no .gd targets under roots"},
             "failures": [{"reason": "no .gd targets"}]})
    return roots, targets, None


def _measure_run_inputs(args: argparse.Namespace) -> "tuple[list | None, object, object, dict | None]":
    """probe_keys 归一 + `--baseline-failures` / `--intolerant-tests`
    装载（原中段搬移）。返回 (probe_keys, baseline_failures,
    intolerant_config, error)：error 非 None 即调用方 `_emit` 后终止。"""
    probe_keys = (args.gherkin_probe_keys or None)
    if probe_keys:
        probe_keys = [k.strip() for k in probe_keys.split(",") if k.strip()]
    _bf_err, baseline_failures = _load_baseline_failures(
        getattr(args, "baseline_failures", None))
    if _bf_err is not None:
        return None, None, None, _bf_err
    _it_err, intolerant_config = _load_intolerant_config(
        getattr(args, "intolerant_tests", None))
    if _it_err is not None:
        return None, None, None, _it_err
    return probe_keys, baseline_failures, intolerant_config, None


def _measure_run_launch_ready(args: argparse.Namespace) -> "int | None":
    """§SPEC-075/076：拉起任何 Godot 子进程前校验解析结果——不可用即
    领域错误；随后 bootstrap 导入桩。"""
    godot_cmd, godot_ok, godot_reason = _godot_bin_ready(
        Path(args.project_root))
    if not godot_ok:
        return _emit_godot_unavailable("measure.run", godot_cmd, godot_reason)
    return _bootstrap_import_or_contract("measure.run", args)


def cmd_measure_run(args: argparse.Namespace) -> int:
    import time as _time

    from pathlib import Path as _P

    run_started = _time.time()
    # SEE-1623 M4：负 timeout 此前被接受（两臂瞬间超时）——用法层即拒。
    _num_err = _measure_timeout_arg_error(args)
    if _num_err is not None:
        return _usage_exit(_num_err)
    _causal_err = _measure_causal_arg_error(args)
    if _causal_err is not None:
        return _emit({"tool": "measure.run", "ok": False,
                      "summary": {"error": _causal_err},
                      "failures": [{"reason": _causal_err}]})
    rc = _apply_godot_bin_or_contract("measure.run", args)
    if rc is not None:
        return rc

    recipe, recipe_err = _load_run_recipe(args)
    if recipe_err is not None:
        return _emit(recipe_err)
    # §SPEC-019：recipe 校验（输入契约）先于项目根解析，保持既有错误优先级。
    rc = _resolve_project_root_or_contract(
        "measure.run", args, target=(args.roots[0] if args.roots else None))
    if rc is not None:
        return rc
    roots, targets, targets_err = _measure_run_targets(args)
    if targets_err is not None:
        return _emit(targets_err)
    probe_keys, baseline_failures, intolerant_config, inputs_err = (
        _measure_run_inputs(args))
    if inputs_err is not None:
        return _emit(inputs_err)
    rc = _measure_run_launch_ready(args)
    if rc is not None:
        return rc
    report, attribution_out, meas_err = _run_measurement_or_emit(
        args, roots, targets, recipe, probe_keys, baseline_failures,
        intolerant_config)
    if meas_err is not None:
        return _emit(meas_err)
    out_path = _P(args.out)
    write_err = _write_measurement_report(report, out_path)
    if write_err is not None:
        return _emit(write_err)
    attribution_usable = _attribution_usable(
        attribution_out, run_started, project_root=args.project_root)
    summary, ok = _measure_run_summary(report, attribution_out,
                                       attribution_usable)
    from .measurement.exclusion_face import unmatched_exclusions

    unmatched = unmatched_exclusions(args.project_root, recipe)
    summary["unmatched_exclusions"] = unmatched
    if unmatched:
        print(f"measure run: unmatched gut_dir exclusion(s): {unmatched}",
              file=sys.stderr)
    if ok and summary.get("exit_semantics") == \
            "artifacts_usable_union_uncertified_dual_arm":
        _disclose_dual_arm_unmeasurable(report)
    return _emit({"tool": "measure.run", "ok": ok, "summary": summary,
                  "failures": ([] if ok else
                               [{"reason": "union invalid or arms invalid"}])})


def _gd_targets_under_roots(roots: list[Path]) -> list[str]:
    targets = sorted({str(p) for root in roots
                      for p in root.rglob("*.gd") if p.is_file()})
    return targets


def _diagnose_summary(report: dict) -> dict:
    return {
        "report_version": report["report_version"],
        "instrumentation": report["instrumentation"],
        "features": [
            {"key": f["key"],
             "baseline_wall_s": f["baseline"].get("wall_s"),
             "instrumented_wall_s": f["instrumented"].get("wall_s"),
             "instrumented_timed_out": f["instrumented"].get("timed_out"),
             "wait_commands": f["wait_commands"],
             "attribution": f["attribution"]}
            for f in report["features"]],
    }


def _diagnose_gate(report: dict) -> tuple[bool, list[dict]]:
    """§SPEC-070 FR-5：diagnose 不再恒 ok=true——任一 feature 插桩腿
    超时即为失败并具名披露。"""
    timed_out = [f["key"] for f in report.get("features", [])
                 if (f.get("instrumented") or {}).get("timed_out")]
    failures = [{"reason": f"feature instrumented leg timed out: {k}"}
                for k in timed_out]
    return (not timed_out), failures


def cmd_measure_diagnose(args: argparse.Namespace) -> int:
    """§SPEC-048 diagnostic-only gherkin 计时模式。"""
    import json as _json

    from pathlib import Path as _P

    from .measurement.diagnose import (
        MeasurementError,
        run_measurement_diagnose,
    )
    from .measurement.recipe import verify_recipe

    rc = _resolve_project_root_or_contract(
        "measure.diagnose", args,
        target=(args.roots[0] if getattr(args, "roots", None) else None))
    if rc is not None:
        return rc

    rc = _apply_godot_bin_or_contract("measure.diagnose", args)
    if rc is not None:
        return rc

    # §SPEC-075/076：拉起任何 Godot 子进程前校验解析结果——不可用即领域错误
    godot_cmd, godot_ok, godot_reason = _godot_bin_ready(_P(args.project_root))
    if not godot_ok:
        return _emit_godot_unavailable("measure.diagnose", godot_cmd,
                                       godot_reason)

    recipe_path = _P(args.recipe)
    try:
        recipe = _json.loads(recipe_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return _emit({"tool": "measure.diagnose", "ok": False,
                      "summary": {"error": f"recipe load failed: {e}"},
                      "failures": [{"reason": f"recipe load failed: {e}"}]})
    ok, reason = verify_recipe(recipe)
    if not ok:
        return _emit({"tool": "measure.diagnose", "ok": False,
                      "summary": {"error": f"recipe invalid: {reason}"},
                      "failures": [{"reason": f"recipe invalid: {reason}"}]})
    targets = _gd_targets_under_roots([_P(r) for r in args.roots])
    if not targets:
        return _emit({"tool": "measure.diagnose", "ok": False,
                      "summary": {"error": "no .gd targets under roots"},
                      "failures": [{"reason": "no .gd targets"}]})
    keys = [k.strip() for k in args.features.split(",") if k.strip()]
    try:
        report = run_measurement_diagnose(
            args.project_root, targets, recipe, keys,
            timeout_s=args.timeout, progress_out=args.out)
    except MeasurementError as e:
        return _emit({"tool": "measure.diagnose", "ok": False,
                      "summary": {"error": str(e)},
                      "failures": [{"reason": str(e)}]})
    try:
        _P(args.out).write_text(
            _json.dumps(report, ensure_ascii=False, indent=1) + "\n",
            encoding="utf-8")
    except OSError as e:
        # §SPEC-007 同类收口：诊断报告写失败具名信封（带目标路径与原因）。
        return _emit(_error_envelope(
            "measure.diagnose",
            f"diagnostic report write failed: {args.out}: {e}"))
    ok, failures = _diagnose_gate(report)
    return _emit({"tool": "measure.diagnose", "ok": ok,
                  "summary": _diagnose_summary(report), "failures": failures})


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="gqt", description="QA toolchain for Godot / GDScript — Gherkin acceptance, mutation "
                                                             "testing, coverage and CRAP risk scoring in one independent CLI "
                                                             "that prints one machine-readable JSON verdict per command.")
    sub = parser.add_subparsers(dest="command", required=True)

    # --- gherkin（原 accept；SEE-1583 名称回归领域标准，管线不变）---
    gh = sub.add_parser("gherkin", help="acceptance pipeline: compile .feature files to a versioned IR + "
                                        "generated GUT tests, run them, contract-mutate the IR")
    ghsub = gh.add_subparsers(dest="gherkin_command", required=True)

    acc = ghsub.add_parser("compile", help=".feature -> versioned IR + generated GUT tests")
    acc.add_argument("feature", nargs="?", default=None,
                     help="path to the .feature file (omit when --keys selects the "
                          "private-suite set)")
    acc.add_argument("--project-root", required=True,
                     help="target Godot project root (writes gherkin/ir + gherkin/generated)")
    acc.add_argument("--write", action="store_true",
                     help="opt-in: write ir/generated into the project (contract §6 "
                          "whitelist dirs; omitted = dry compile, summary only)")
    acc.add_argument("--no-clean", action="store_true",
                     help="keep existing generated artifacts (skip the "
                          "default cleanup, which removes only tool-owned "
                          "top-level gherkin artifacts — gherkin/ir + "
                          "gherkin/generated items gqt can attribute to "
                          "itself)")
    acc.add_argument("--keys", default=None,
                     help="comma-separated feature keys — compile the selected set into a "
                          "private suite dir (dir = selection set); pairs with --out-dir, or "
                          "creates a fresh .gqt-run-<uuid> dir")
    acc.add_argument("--out-dir", default=None,
                     help="private suite dir to write into instead of "
                          "gherkin/ir + gherkin/generated")
    acc.set_defaults(func=cmd_gherkin)

    acr = ghsub.add_parser("run", help="replay-check + headless-run the generated suite; error-level engine diagnostics from GUT legs are disclosed in the output's gut_diagnostics key (disclosure only; ok/exit/verdict never consume it)")
    acr.add_argument("directory", nargs="?", default=None,
                     help="alternative project root (default: --project-root)")
    acr.add_argument("--project-root", required=True,
                     help="target Godot project root containing addons/gut/")
    acr.add_argument("--key", default=None,
                     help="feature key the suite was compiled under "
                          "(required without --suite-dir/--gherkin-probe-keys)")
    acr.add_argument("--suite-dir", default=None,
                     help="private suite dir — run the whole dir (dir = selection set) with "
                          "gherkin-suite/1 reconciliation")
    acr.add_argument("--gherkin-probe-keys", nargs="?",
                     const="aidomain_integration", default=None,
                     help="gherkin cost probe: compile+run these comma-separated keys via the "
                          "private-dir pipeline and emit a performance.gherkin_probe record "
                          "(default: aidomain_integration)")
    acr.add_argument("--timeout", type=int, default=120,
                     help="GUT timeout seconds (default 120)")
    _add_godot_bin_arg(acr)
    acr.set_defaults(func=cmd_gherkin)

    acm = ghsub.add_parser("mutate", help="full-matrix contract mutation over the compiled IR; error-level engine diagnostics from GUT legs are disclosed in the output's gut_diagnostics key (disclosure only; ok/exit/verdict never consume it)")
    acm.add_argument("directory", nargs="?", default=None,
                     help="alternative project root (default: --project-root)")
    acm.add_argument("--project-root", required=True,
                     help="target Godot project root containing addons/gut/")
    acm.add_argument("--key", required=True,
                     help="feature key the suite was compiled under")
    acm.add_argument("--timeout", type=int, default=120,
                     help="GUT timeout seconds per mutant round (default 120)")
    acm.add_argument("--worker", action="store_true",
                     help="opt-in resident-worker channel: the generated gherkin_worker.gd "
                          "artifact serves one godot process for the whole matrix via stdin "
                          "NDJSON + ir_file transfer, with per-mutant hard discipline "
                          "(release+rebuild+smoke probe, failure = run_error) and a per-round "
                          "verdict timeout")
    _add_godot_bin_arg(acm)
    acm.set_defaults(func=cmd_gherkin)

    # --- mutation（名称与语义准确，保持一级）---
    m = sub.add_parser("mutation", help="mutation test one or more .gd files; error-level engine diagnostics from GUT legs are disclosed in the output's gut_diagnostics key (disclosure only; ok/exit/verdict never consume it) "
                                        "(diagnostics land in the single-file output only)")
    m.add_argument("files", nargs="*",
                   help="the .gd file(s) to mutate, or '<file>.gd#<lines>' "
                        "line-level address; omitted = derive targets from "
                        "git diff HEAD (tracked changes + untracked .gd)")
    m.add_argument("--project-root", default=None,
                   help="project root containing addons/gut/; omitted = "
                        "discover the nearest project.godot walking up from "
                        "the target (or CWD)")
    m.add_argument("--budget", type=int, default=50, help="max mutants (default 50); exceeding sites are disclosed as summary.budget_truncated with total_sites")
    # SEE-1606 P1（Owner 2026-11-19 已决）：默认值 = BUDGET_CAP_S。旧 60s
    # 短于 autoload 项目的文件级并集面（KOL 159 脚本实测 ~77s），必然触发
    # baseline 快照超时→串行降级；600s 给全量面 4-8 倍余量。
    m.add_argument("--timeout", type=int, default=600,
                   help="GUT timeout seconds (default 600); values below the default are disclosed (stderr line + summary.timeout_below_default)")
    m.add_argument("--dry-run", action="store_true",
                   help="plan only — list mutation sites and the static plan's problems "
                        "without running GUT; a missing or stale attribution map is a "
                        "warning, not an error")
    m.add_argument("--check-baseline", action="store_true",
                   help="with --dry-run, run one uninstrumented baseline GUT (no map write) "
                        "and name failing tests under static_preconditions.baseline_health; "
                        "default not_checked")
    m.add_argument("--auto-prepare", action="store_true",
                   help="automatically prepare the prepare-blockers the tool can build "
                        "itself (the import cache); the attribution map is renewed by "
                        "preparation regardless of this flag, and without this flag a "
                        "remaining blocker stops the run as prepare_required")
    m.add_argument("--intolerant-tests", default=None,
                   help="JSON declaration for structurally instrumentation-intolerant tests "
                        "and coverage limitations; the attribution-map build interruption "
                        "report provides a ready-to-save draft. Also readable from "
                        "GQT_MEASUREMENT_INTOLERANT_TESTS")
    m.add_argument("--fail-on-red-baseline", action="store_true",
                   help="fail fast when the verdict baseline has failing tests (default "
                        "OFF: red tests are excluded by name, the mapping is marked partial "
                        "and the run continues; under the default map source the red set "
                        "comes from the map and no baseline run is spent)")
    m.add_argument("--tests", default=None,
                   help="scoped GUT dir override, e.g. res://tests/save/; a face narrower than the target's attribution face is disclosed (test_selection.explicit_tests_narrower); omitted = "
                        "line-level attribution-map selection (a fresh map picks the "
                        "touching test set; zero-ref is a terminal short-circuit, no "
                        "fallback; an unusable map fails the run). Under the default map "
                        "source the verdict baseline still comes from the map")
    m.add_argument("--jobs", type=int, default=None,
                   help="worker pool size for per-file AND per-mutant slicing (a single "
                        "file is sliced per-mutant too); default = max(2, cpu//2); --jobs 1 "
                        "forces serial; values above the effective concurrency are disclosed "
                        "(requested_jobs + jobs_limit_reason)")
    m.add_argument("--select", dest="select_mode", default="line",
                   choices=["line", "fn", "file", "full"],
                   help="test-selection granularity: line (default — mutants grouped by "
                        "their line's test-set signature; line facts are the primary "
                        "truth), fn (explicit calibration/fallback view, grouped by "
                        "enclosing function), file (explicit calibration/fallback view, "
                        "per-file set), full (the only explicit full-face audit; bypasses "
                        "the attribution map)")
    m.add_argument("--mutation-warning", type=int, default=50,
                   help="warn on stderr + summary.attention when the pre-truncation "
                        "mutation site count exceeds N (default 50, aligned with the "
                        "default budget)")
    m.add_argument("--timeout-factor", type=float, default=2.0,
                   help="adaptive per-mutant timeout = max(timeout, baseline*F+1); default "
                        "2.0 (overrides the built-in scale only, never tightens)")
    m.add_argument("--mutate-all", action="store_true",
                   help="disable differential skipping for this run: diff is ON by default "
                        "when a v2 resume manifest exists (unchanged killed sites are "
                        "reused, survived/timeout always re-run); this flag forces full "
                        "execution (only turns off differential reuse; the equivalence "
                        "ledger is unaffected)")
    # SEE-1606 P2（对齐 Stryker break-on-initial-test-failure，默认 false）。
    m.add_argument("--break-on-baseline-failure", action="store_true",
                   help="abort when the baseline run has failing tests, "
                        "instead of continuing (default: continue; failing "
                        "baseline tests are excluded from kill determination "
                        "and disclosed in summary.baseline_failures/names)")
    # SEE-1606 P3（对齐 Stryker disableBail，默认 false = kill 即退默认开启）。
    m.add_argument("--no-kill-bail", action="store_true",
                   help="disable script-granularity kill bail: with bail on "
                        "(default) each mutant's selection face runs script "
                        "by script in one engine process and stops at the "
                        "first script whose failures are NEW vs baseline; "
                        "env GQT_MUTATION_KILL_BAIL=0 also disables")
    m.add_argument("--mutation", default=None, metavar="ID",
                   help="single-site rerun: '<file>#<scope_id>#<n>' — forces fresh "
                        "execution of that one site (1 baseline + 1 mutant), bypassing diff "
                        "reuse; single-file only")
    m.add_argument("--lines", type=str, default=None, metavar="SPEC",
                   help="caliper rerun of all mutation sites on the requested source lines: "
                        "single line '42', range '10-20', or multi-segment "
                        "'10-20,30,35-40'; intersected with actual mutation sites "
                        "(requested/hit/skipped_no_site disclosed; no site at all fails "
                        "loud); the selected sites run under the union of their lines' test "
                        "sets (discloses no_mapped_tests); single-file only")
    m.add_argument("--no-reuse-coverage", action="store_true",
                   help="disable the coverage prefilter: the prefilter is ON by default and "
                        "consumes the line-level attribution map (its /2 derived cache "
                        "bound to the map content and execution evidence, then live "
                        "projection); uncovered sites never enter the ok gate")
    m.add_argument("--worker-channel", action="store_true",
                   help="force the resident worker channel (worker-reset/1): eligible "
                        "targets run in a persistent GUT-direct-drive worker under "
                        "equivalence gates (parity/state-drift/canary disqualification with "
                        "automatic cold degrade); worker is DEFAULT-ON — static routing "
                        "sends autoload/GUT-domain/scene-held targets to the cold channel; "
                        "env GQT_MUTATION_WORKER=0 opts out (cold) and is honored on every "
                        "execution path (serial, auto-serial, parallel sharding)")
    _add_godot_bin_arg(m)
    m.set_defaults(func=cmd_mutation)

    # --- measure（SEE-1583：测量/评分/诊断功能面收敛）---
    ms = sub.add_parser("measure", help="measurement, scoring and diagnostics")
    mssub = ms.add_subparsers(dest="measure_command", required=True)

    cr = mssub.add_parser(
        "suite",
        help="build the measurement suite definition (measurement-suite/3, "
             "read-only)",
    )
    cr.add_argument("--project-root", default=None,
                    help="target Godot project root; omitted = discover from CWD")
    cr.add_argument("--out", default="recipe.json",
                    help="where to write the recipe JSON (default ./recipe.json)")
    cr.add_argument("--exclude", action="append", default=[],
                    help="exclusion as scope:entry:reason (repeatable; reason required)")
    cr.set_defaults(func=cmd_measure_suite)

    scp = mssub.add_parser("scope", help="print the project's scope resolution: per-dir counts and excluded "
                                         "entries with reasons (read-only, zero write)")
    scp.add_argument("--project-root", default=None,
                     help="Godot project root; omitted = discover from CWD "
                          "upward (nearest project.godot); discovery "
                          "failure fails loudly")
    scp.set_defaults(func=cmd_measure_scope)

    can = mssub.add_parser("run", help="dual-arm batch coverage orchestration: full GUT face + gherkin "
                                       "suite over the roots, line sets unioned; error-level engine diagnostics from GUT legs are disclosed in the output's gut_diagnostics key (disclosure only; ok/exit/verdict never consume it)")
    can.add_argument("roots", nargs="+",
                     help="target .gd roots (recursive glob); arms run the "
                          "full gutconfig face + gherkin suite over them")
    can.add_argument("--project-root", default=None,
                     help="Godot project root (addons/gut + .gutconfig.json); "
                          "omitted = discover from roots/CWD")
    can.add_argument("--recipe", required=True,
                     help="measurement-suite/3 JSON (from `gqt measure suite --out`)")
    can.add_argument("--out", required=True,
                     help="measurement-report/3 output JSON path")
    can.add_argument("--baseline-failures", default=None,
                     help="JSON file with pre-existing (un-instrumented) failing (script, "
                          "test) pairs ([[..],..] or {\"pairs\": [[..],..]}) — new failing "
                          "pairs gate the arm; bare names are identity-ambiguous and rejected")
    can.add_argument("--intolerant-tests", default=None,
                     help="JSON file declaring instrumentation-intolerant tests ({\"tests\": "
                          "[{\"name\", \"reason\"}]}) and coverage_limitations ([{\"file\", "
                          "\"reason\"}]) — declared tests bypass failure gating by name and "
                          "are disclosed as coverage blind spots; limitation files name why "
                          "unstable lanes cannot be deterministic")
    can.add_argument("--gherkin-probe-keys", nargs="?",
                     const="aidomain_integration", default=None,
                     help="gherkin cost-probe keys (default: aidomain_integration)")
    can.add_argument("--timeout", type=int, default=180,
                     help="GUT timeout seconds per arm (default 180)")
    can.add_argument("--stability-baseline", default=None,
                     help="prior measurement report path: fids whose covered lines differ are "
                          "routed to the unstable lane (no score)")
    can.add_argument("--shard-width", type=int, default=6,
                     help="gut_full parallel shard count (1 = sequential)")
    can.add_argument("--gherkin-repeats", type=int, default=3,
                     help="gherkin arm repetition cap, used only with --gherkin-adaptive "
                          "(default 3, floor 1); without it the arm runs one round per shard "
                          "group")
    can.add_argument("--gherkin-shards", type=int, default=4,
                     help="gherkin parallel shard count")
    can.add_argument("--shard-log-dir", default=None,
                     help="retain per-shard full logs and raw sink copies")
    can.add_argument("--evidence-dir", default=None,
                     help="optional coverage-evidence/2 output dir for "
                          "per-arm bundles")
    can.add_argument("--test-attribution", action="store_true",
                     help="attribute probe hits to the GUT test that was running and emit a "
                          "line-level test-attribution/7 artifact (per-test/per-script "
                          "covered lines, a test_verdicts table, identity_collisions "
                          "disclosure and execution evidence); default off, the default path "
                          "is byte-identical")
    can.add_argument("--attribution-causal", action="store_true",
                     help="also wrap call_deferred/create_timer creation sites in "
                          "instrumented files so their callbacks are attributed to the test "
                          "that created them; requires --test-attribution")
    can.add_argument("--gherkin-adaptive", action="store_true",
                     help="repeat gherkin rounds until two consecutive rounds add no new "
                          "lines to the line-set union, capped at --gherkin-repeats; default "
                          "off = one round per shard group")
    can.add_argument("--arms-parallel", action="store_true",
                     help="run gut_full and gherkin arms concurrently (gherkin is "
                          "instrumented inside its shard shadows); default off — the timing "
                          "baseline must be redefined when enabled")
    _add_godot_bin_arg(can)
    can.set_defaults(func=cmd_measure_run)

    cd = mssub.add_parser(
        "diagnose",
        help="diagnostic-only per-feature gherkin timing under flag "
             "instrumentation",
    )
    cd.add_argument("roots", nargs="+",
                    help="directories whose .gd files are instrumented")
    cd.add_argument("--project-root", default=None,
                    help="target Godot project root; omitted = discover from roots/CWD")
    cd.add_argument("--recipe", required=True,
                    help="measurement suite json (verify + feature lookup)")
    cd.add_argument("--features", required=True,
                    help="comma-separated gherkin feature keys")
    cd.add_argument("--out", required=True,
                    help="diagnostic report json path (progress written "
                         "after each feature)")
    cd.add_argument("--timeout", type=int, default=480,
                    help="per-leg GUT timeout seconds (default 480)")
    _add_godot_bin_arg(cd)
    cd.set_defaults(func=cmd_measure_diagnose)

    inc = mssub.add_parser(
        "map-update",
        help="refresh the project's unique test-attribution map (create / "
             "increment / full, or report already-fresh; the map location is "
             "decided by code); error-level engine diagnostics from GUT legs are disclosed in the output's gut_diagnostics key (disclosure only; ok/exit/verdict never consume it) "
             "when this run actually ran legs (already-fresh output unchanged)")
    inc.add_argument("--project-root", default=None,
                     help="project root (defaults to CWD discovery)")
    inc.add_argument("--timeout", type=int, default=600,
                     help="refresh timeout in seconds")
    inc.add_argument("--renew-budget", type=int, default=None,
                     help="total renewal wall-clock budget in seconds "
                          "(default: derived max(60, 4×--timeout); env "
                          "GQT_MAP_RENEW_BUDGET_S overrides the derivation; "
                          "checked at stage boundaries)")
    inc.add_argument("--shard-width", type=str, default=None,
                     help="gut_full parallel shard count for map renewal "
                          "(1 = sequential; default 6; env "
                          "GQT_MAP_SHARD_WIDTH overrides the default)")
    inc.add_argument("--gherkin-shards", type=str, default=None,
                     help="gherkin parallel shard count for map renewal "
                          "(1 = sequential; default 4; env "
                          "GQT_MAP_GHERKIN_SHARDS overrides the default)")
    inc.add_argument("--godot-bin", default=None,
                     help="explicit godot binary for the toolchain probe")
    inc.set_defaults(func=cmd_measure_map_update)

    v = mssub.add_parser(
        "coverage",
        help="line coverage of a single .gd file, projected from the project's "
             "test-attribution map")
    v.add_argument("file", nargs="?", default=None,
                   help="the .gd file to measure (required unless --prune-sinks)")
    v.add_argument("--project-root", default=None,
                   help="project root containing addons/gut/; omitted = "
                        "discover from the target file or CWD")
    v.add_argument("--min-percent", type=float, default=80.0,
                   help="min coverage percent (default 80)")
    v.add_argument("--timeout", type=int, default=120,
                   help="GUT timeout seconds for the map build / incremental refresh phases "
                        "(default 120); a fresh projection runs no process")
    v.add_argument("--tests", default=None,
                   help="restrict the mapped selection to test scripts under this "
                        "res:// dir/file (e.g. res://tests/unit/); omitted = the "
                        "full mapped test face")
    v.add_argument("--evidence-out", default=None,
                   help="write a coverage-evidence/2 bundle generated from the "
                        "line map (hits_lines from projection; probes_fired from "
                        "the map arms_state — no second GUT run)")
    v.add_argument("--prune-sinks", action="store_true",
                   help="delete leftover legacy qa-coverage-hits-* sink files "
                        "older than --retain-days (cleanup only; never a coverage "
                        "source)")
    v.add_argument("--retain-days", type=int, default=7,
                   help="retention period for --prune-sinks (default 7)")
    _add_godot_bin_arg(v)
    v.set_defaults(func=cmd_measure_coverage)

    c = mssub.add_parser("complexity", help="cyclomatic complexity of .gd files with warn / fail thresholds")
    c.add_argument("paths", nargs="+",
                   help=".gd/.py files or directories to scan; under a "
                        "directory, hidden and dependency directories "
                        "(.venv, node_modules, .git, .godot, .qa-cache) "
                        "are pruned")
    c.add_argument("--warn", type=int, default=10, help="warn threshold (default 10)")
    c.add_argument("--max", type=int, default=15, help="fail threshold (default 15)")
    c.set_defaults(func=cmd_measure_complexity)

    a = mssub.add_parser("arch", help="Pure Core architecture guard over .gd files")
    a.add_argument("paths", nargs="+",
                   help=".gd files or directories to scan; under a "
                        "directory, hidden and dependency directories "
                        "(.venv, node_modules, .git, .godot, .qa-cache) "
                        "are pruned")
    a.set_defaults(func=cmd_measure_arch)

    p = mssub.add_parser(
        "parity",
        help="full per-function CC parity between the neutral registry and radon "
             "(diagnostic-only)",
    )
    p.add_argument(
        "paths",
        nargs="+",
        help="directories or .gd files to scan (same roots as the complexity gate)",
    )
    p.add_argument("--project-root", default=None,
                   help="project root for relative fids; omitted = discover from paths/CWD")
    p.add_argument(
        "--report",
        default="parity.json",
        help="where to write the parity report JSON (default ./parity.json)",
    )
    p.add_argument(
        "--registry-out",
        default=None,
        help="optionally write the multi-file registry snapshot JSON",
    )
    p.set_defaults(func=cmd_measure_parity)

    rd = mssub.add_parser("registry-diff", help="diff two registry snapshots (func-registry-diff/1)")
    rd.add_argument("old", help="old snapshot JSON path")
    rd.add_argument("new", help="new snapshot JSON path")
    rd.add_argument("--out", default=None, help="optionally write the diff JSON")
    rd.set_defaults(func=cmd_measure_registry_diff)

    r = mssub.add_parser(
        "risk",
        help="CRAP-Line shadow risk ranking over the selected files "
             "(diagnostic-only)",
    )
    r.add_argument(
        "files",
        nargs="+",
        help="candidate .gd files (eligible ones are measured; lambda/inner-class/"
        "var-def files route to the measurement-gap lanes)",
    )
    r.add_argument("--project-root", default=None,
                   help="target Godot project root; omitted = discover from "
                        "the candidate files or CWD")
    r.add_argument(
        "--core-tests",
        default="res://tests/unit/",
        help="unit-face GUT dir feeding the coverage_diagnostic block only "
             "(diagnostic, not scored; default res://tests/unit/)",
    )
    r.add_argument(
        "--full-tests",
        default=None,
        help="GUT dir the score lane's GUT arm is filtered to (default: "
             "whole gut_full arm); the score is the two-arm union "
             "(gut_full + gherkin, union_file verdict) either way",
    )
    r.add_argument(
        "--report",
        default="shadow-report.json",
        help="where to write the shadow report JSON (default ./shadow-report.json)",
    )
    r.add_argument(
        "--performance-file",
        default=None,
        help="optional JSON carrying the `performance` block of a prior "
             "`measure risk` report (complexity / coverage medians, "
             "gherkin_cost)",
    )
    r.add_argument(
        "--skip-measure",
        action="store_true",
        help="static-only dry run: no GUT rounds executed",
    )
    _add_godot_bin_arg(r)
    r.set_defaults(func=cmd_measure_risk)

    # --- doctor（保持一级，契约不变）---
    d = sub.add_parser("doctor", help="self-check that the editable gqt install points at the checkout "
                                      "you expect; reports that checkout and its HEAD")
    d.set_defaults(func=cmd_doctor)

    # --- gut（SEE-1706 M8：第五个一级入口，下面只有 run；tool 值 gut.run）---
    g = sub.add_parser("gut", help="run GUT tests on a Godot project via the unified execution entry")
    gsub = g.add_subparsers(dest="gut_command", required=True)
    gr = gsub.add_parser("run", help="run a GUT test selection — full audit face by default, "
                                     "default sharded parallel over the enumerated scripts; "
                                     "error-level diagnostics are passed through verbatim "
                                     "on every channel: GUT's own [ERROR]: lines with "
                                     "source=GUT, Godot engine error lines with "
                                     "source=godot; [WARNING]/[INFO] are not passed; "
                                     "gqt neither re-levels nor interrupts — ok and exit "
                                     "follow GUT; load-failed test scripts are dropped "
                                     "from the run and named in gut_diagnostics while the "
                                     "remaining tests still run and count")
    gr.add_argument("--project-root", required=True,
                    help="target Godot project root containing addons/gut/")
    gr.add_argument("--tests", action="append", default=None,
                    metavar="DIR_OR_GD",
                    help="selection entries: res:// path or in-project filesystem path, "
                         "a directory or a .gd script; repeatable and comma-separated; "
                         "omitted = the full audit face (res://tests/ recursive); "
                         "paths outside the project root are named-rejected")
    gr.add_argument("--jobs", type=gutrun_jobs_type, default=None,
                    help="shard count upper bound; default = max(2, cpu//2) (same formula "
                         "as the engine concurrency gate); --jobs 1 is a single serial "
                         "shard; values below 1 are a usage error")
    gr.add_argument("--timeout", type=int, default=600,
                    help="per-shard GUT timeout seconds (default 600, same as gqt mutation)")
    _add_godot_bin_arg(gr)
    gr.set_defaults(func=cmd_gut_run)

    return parser


_CLI_PROC_ENV_KEYS = (
    "GQT_MUTATION_CHECK_BASELINE",
    "GQT_ATTRIBUTION_MAP_MODE",
    "GQT_GODOT_BIN",
    "GQT_MEASUREMENT_INTOLERANT_TESTS",
)


def _drift_tool_name(args: argparse.Namespace) -> str:
    """漂移信封的 tool 命名：组合现有子命令 dest（measure.complexity 等），
    取不到时回退 `gqt`。"""
    parts = [str(v) for v in (getattr(args, "command", None),
                              getattr(args, "measure_command", None),
                              getattr(args, "gherkin_command", None))
             if v]
    return ".".join(parts) or "gqt"


def main(argv: list[str] | None = None) -> int:
    """C3-R9 退回4（§SPEC-034）CLI 入口层收口：一次 CLI 调用写入的进程
    环境开关（--check-baseline / --godot-bin 的落点）
    在调用结束（含异常）后恢复到调用前——同一进程里默认调用与显式调用
    交错时，各自行为与在新进程里一致。"""
    # C3-R16：gdtoolkit 语法缓存目录并发预热——进程级唯一入口（任何
    # 子命令的第一次 parse() 之前），消除库内裸 makedirs 的并发竞争。
    try:
        from .measurement.gdtoolkit_compat import ensure_parser_cache_dir
        ensure_parser_cache_dir()
    except Exception:  # noqa: BLE001 — 预热失败不阻断命令分发
        pass
    parser = build_parser()
    args = parser.parse_args(argv)
    saved = {k: os.environ.get(k) for k in _CLI_PROC_ENV_KEYS}
    try:
        return args.func(args)
    except GrammarDriftError as e:
        # SEE-1769 §SPEC-003：语法覆盖层锚点漂移在 CLI 边界转单 JSON 信封
        # （库直调保持具名上抛）——不裸 traceback、不静默放行。
        return _emit({
            "tool": _drift_tool_name(args), "ok": False,
            "summary": {"error": str(e)},
            "failures": [{"reason": str(e)}],
        })
    finally:
        for key, old in saved.items():
            if old is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = old


if __name__ == "__main__":
    sys.exit(main())
