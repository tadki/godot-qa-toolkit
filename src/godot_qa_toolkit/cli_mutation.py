"""SEE-1772 §SPEC-001：mutation 门控与命令入口。

从 cli.py 抽出：P1 准备门、plan 门、入口门控、mapping face、失败信封
与披露、cmd_mutation。目标推导经 ``cli_mutation_targets.X``、串行编排经
``cli_mutation_run.X``、共享契约经 ``cli_preflight.X`` 晚绑定。"""

from __future__ import annotations

import os
import sys

import argparse


from pathlib import Path

from godot_qa_toolkit import cli_preflight, cli_mutation_run, cli_mutation_targets, cli_envelope
from godot_qa_toolkit.gutexec.perf import BudgetUnavailableError, BudgetWaitTimeoutError

# SEE-1753 §SPEC-008：当次 mutation 的 prepare 续新 outcome 累积——
# prepare 段填充、cli_mutation.cmd_mutation 尾投影进 success summary（env 设串行时
# mutation 输出可直接核对来源）。run-local：cli_mutation.cmd_mutation 入口从零。
_MUTATION_PREPARE_OUTCOMES: list = []


def _p1_map_source_auto(args: argparse.Namespace,
                        map_blockers: list) -> bool:
    """SEE-1631 §SPEC-021：map 源判定基线（默认）下，map 缺失/过期是
    prepare 可自动补齐的阻断项——不再要求显式 --auto-prepare，由
    prepare 阶段自动续新（成功后进入 run；失败才具名 fail-loud）。"""
    from godot_qa_toolkit.attrmap.verdict_source import baseline_source

    return bool(
        map_blockers
        and getattr(args, "select_mode", "line") != "full"
        and baseline_source() == "map")

def _p1_gate_continues(args: argparse.Namespace, p1: list) -> bool:
    """P1 门放行梯：dry-run/--auto-prepare、--select full、显式 --tests、
    无剩余 P1、目标文件不在盘上（交下游原错误契约）——任一命中即放行。"""
    from godot_qa_toolkit.source_io import anchor_to_project_root as _anchor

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
    from godot_qa_toolkit.mutation.plancheck import filter_p1_warnings
    p1 = filter_p1_warnings(plan["problems"])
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
    return cli_envelope._emit({"tool": "mutation", "ok": False,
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
    from godot_qa_toolkit.mutation.plancheck import static_plan

    plan = static_plan(args.project_root,
                       args.files[0] if args.files else None, args.tests)
    args._mutation_plan = plan
    errors = [p for p in plan["problems"] if p["severity"] == "error"]
    print(f"mutation: plan {len(plan['problems'])} problem(s) "
          f"({len(errors)} error) in {plan['elapsed_s']}s",
          file=sys.stderr)
    if errors:
        # SEE-1623 M7：信封归一（plan 只在 summary，顶层键撤销）。
        # SEE-1772 §SPEC-007 I6：信封构造收口 plancheck 公开单源。
        from godot_qa_toolkit.mutation.plancheck import build_plan_blocked_payload
        return cli_envelope._emit(build_plan_blocked_payload(plan))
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
        from godot_qa_toolkit.mutation.eta import compute_eta, stderr_line as _eta_stderr
        plan["eta"] = compute_eta(executed=None, jobs_effective=None,
                                  project_root=str(args.project_root))
        print(_eta_stderr(plan["eta"]), file=sys.stderr)
        return cli_envelope._emit({"tool": "mutation", "ok": True,
                      "summary": summary,
                      "failures": []})
    return None

def _plan_only_baseline_health(args: argparse.Namespace) -> dict:
    """SEE-1623 M3：--check-baseline 在 plan-only 早退形态同样执行
    （一次未插桩基线 GUT；未请求 → not_checked，与 _core_dry_run 同源）。"""
    from godot_qa_toolkit.mutation.runner_entry import baseline_health_precondition
    return baseline_health_precondition(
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
        from godot_qa_toolkit.mutation.truth_lines import parse_lines_spec
        try:
            parse_lines_spec(spec)
        except ValueError as e:
            return f"--lines {spec!r}: {e}"
    return None


def _prepare_map_fresh(project_root: str, files: list[str],
                       timeout_s: int,
                       outcome_sink: "dict | list | None" = None,
                       intolerant_config=None) -> None:
    """map 续新单点（§SPEC-021）：先引擎导入（prewarm，重生成
    内容指纹内的侧车）、后续新。显式 off（单元面既定形态）不做任何
    map 维护（不 prewarm 不续新）。prewarm 失败不阻断（LOW-5：预热失败
    不打破统一契约——续新链自会具名失败）。
    SEE-1772 §SPEC-007 I5：实现收口 map_disclosure.warm_map_if_enabled
    公开单源（do_prewarm=True、swallow_prewarm_errors=True、timeout_s、
    outcome_sink 四参数表达 mutation 侧既有差异）。"""
    from godot_qa_toolkit.attrmap.map_disclosure import warm_map_if_enabled
    from godot_qa_toolkit.mutation.executor import prewarm_import
    warm_map_if_enabled(project_root, files, timeout_s=timeout_s,
                        outcome_sink=outcome_sink, do_prewarm=True,
                        prewarm_fn=prewarm_import,
                        swallow_prewarm_errors=True,
                        intolerant_config=intolerant_config)

def _map_source_prepare_early(args: argparse.Namespace,
                              files_all: list) -> "int | None":
    """SEE-1631 §SPEC-021：map 源判定基线（默认）下，full-face / 显式
    --tests 入口同样要求 map 新鲜——prepare 阶段自动续新（此前这三类
    入口提前 None 直接进 run，map 源在 loop 层具名拒绝）。"""
    from godot_qa_toolkit.map_error_types import MapContractError
    from godot_qa_toolkit.attrmap.map_source import MutationSelectionError, SelectionError
    from godot_qa_toolkit.attrmap.verdict_source import BaselineSourceError
    # C3-R13 退回1：续新失败四类（建图 / 全量重建 / 增量 / map 不可读）
    # 在 early 这一层就转具名 JSON，零 traceback——本函数经
    # _mapping_face_gate 调用，位于 _prepare_mapping_face 的既有 try 之外。
    try:
        _prepare_map_fresh(
            str(Path(args.project_root)), files_all,
            timeout_s=int(getattr(args, "timeout", 600) or 600),
            outcome_sink=_MUTATION_PREPARE_OUTCOMES,
            intolerant_config=getattr(args, "_intolerant_config", None))
    except (MutationSelectionError, SelectionError) as e:
        return _selection_error_payload(args, e)
    except (MapContractError, BaselineSourceError) as e:
        # §SPEC-032/C3-R3 项1：MapView 断言/refresh/续新失败 → 具名 JSON。
        # §SPEC-010（工作项 G-R10）：建图/续新失败时腿可能已跑——失败出口
        # 带诊断（回退重建抛错正是脚本坏掉最需要点名的形态）。
        from godot_qa_toolkit.gutexec.diagnostics_ledger import take as _ledger_take
        summary = {"error": str(e)}
        taken = _ledger_take("measurement")
        if taken:
            summary["gut_diagnostics"] = taken
        return cli_envelope._emit({"tool": "mutation", "ok": False,
                      "summary": summary,
                      "failures": [{"reason": str(e)}]})
    except (BudgetWaitTimeoutError, BudgetUnavailableError) as e:
        # SEE-1803 QA 退回缺陷 2②：early 续新段预算失败同样走具名短码
        # 出口（本函数被 cli.main 再导出面共享，一处收口全调用方覆盖），
        # 绝不裸逸成 traceback。
        code = ("budget_unavailable" if isinstance(e, BudgetUnavailableError)
                else "budget_wait_timeout")
        return cli_envelope._emit({"tool": "mutation", "ok": False,
                                   "summary": {"error": str(e), code: True},
                                   "failures": [{"reason": code}]})
    return None

def _mutation_single_target_check(args: argparse.Namespace) -> "int | None":
    """SEE-1623 M2：单文件目标存在性校验前于映射构建/prepare 链
    （BUG-6：不存在的目标此前先报无关 acceptance/.gutconfig 错误）。
    多文件收集失败契约（SEE-1321 LOW-6：缺失文件以 per-file error 进
    results）不在此拦——处理仍在 dispatch 层。"""
    from godot_qa_toolkit.source_io import anchor_to_project_root as _anchor_t

    _files = getattr(args, "files", None) or []
    _t = _files[0] if len(_files) == 1 else None
    if _t is not None:
        _anchored = Path(_anchor_t(_t, args.project_root))
        if not _anchored.is_file():
            _msg = (f"mutation target not found: {_t} (anchored: "
                    f"{_anchored})")
            return cli_envelope._emit({"tool": "mutation", "ok": False,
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
    from godot_qa_toolkit.attrmap.verdict_source import baseline_source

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
    from godot_qa_toolkit.attrmap.map_source import MutationSelectionError
    from godot_qa_toolkit.map_error_types import MapContractError
    from godot_qa_toolkit.attrmap.verdict_source import BaselineSourceError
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
        rc = cli_preflight._bootstrap_import_or_contract("mutation", args)
        if rc is not None:
            return rc
        # 单点收口：先引擎导入、后续新（与 full-face / --tests 入口共用）。
        _prepare_map_fresh(
            str(Path(args.project_root)),
            [str(f) for f in (getattr(args, "files", None) or [])],
            timeout_s=int(getattr(args, "timeout", 600) or 600),
            outcome_sink=_MUTATION_PREPARE_OUTCOMES,
            intolerant_config=getattr(args, "_intolerant_config", None))
    except MutationSelectionError as e:
        return _selection_error_payload(args, e)
    except MapContractError as e:
        # §SPEC-032/C3-R3 项1：MapView 断言/refresh 失败 → 具名 JSON
        return cli_envelope.emit_error('mutation', str(e))
    except BaselineSourceError as e:
        return cli_envelope.emit_error('mutation', str(e))
    except (BudgetWaitTimeoutError, BudgetUnavailableError) as e:
        # SEE-1803 QA 退回缺陷 2②：自动建图准备段的预算失败走具名短码
        # 出口（exit 1、stdout 单 JSON、stderr 无 traceback），绝不裸逸。
        code = ("budget_unavailable" if isinstance(e, BudgetUnavailableError)
                else "budget_wait_timeout")
        return cli_envelope._emit({"tool": "mutation", "ok": False,
                                   "summary": {"error": str(e), code: True},
                                   "failures": [{"reason": code}]})
    return None

def _mutation_entry_gates(args: argparse.Namespace) -> "int | None":
    """cmd_mutation 入口即拒段：数值参数校验、--check-baseline 单点
    env、--intolerant-tests 入口接线与校验（原头段整体搬移）。"""
    # SEE-1623 M4：数值参数校验前置（budget 0/负数此前静默假绿、负
    # timeout 瞬间超时、--lines 非法形态泄露 Python 异常）——dry-run 与
    # 真实运行同样即拒（§SPEC-002 非法参数 dry-run 即拒同源达成）。
    _num_err = _mutation_numeric_arg_error(args)
    if _num_err is not None:
        return cli_envelope._usage_exit(_num_err)
    # SEE-1773 A3：--check-baseline / --intolerant-tests 的开关经
    # run_switches 会话槽显式注入（cmd_mutation 入口门后 set、命令出口
    # finally reset），不再写 os.environ——消费点保持「槽优先、
    # env 回退」，所有会建图的形态都能到达消费点。入口即校验（(2)）：
    # 损坏/形态不符 dry-run 同样即拒。
    if getattr(args, "intolerant_tests", None):
        from godot_qa_toolkit.measurement.recipe import load_intolerant_config
        it_err, it_cfg = load_intolerant_config(args.intolerant_tests,
                                                 tool="mutation")
        if it_err is not None:
            return cli_envelope._emit(it_err)
        args._intolerant_config = it_cfg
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
        from godot_qa_toolkit.attrmap.map_disclosure import is_map_built_from_events
        built = is_map_built_from_events(led["events"])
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
    四键与全局槽两键并入 success summary（零键增量当无 parallelism）。
    SEE-1772 §SPEC-007 I4：投影收口 map_disclosure.project_parallelism_keys
    公开单源（emit_slots_always=False 保持 mutation 侧既有差异）。"""
    _last = outcomes[-1]
    outcome = _last if isinstance(_last, dict) else {}
    if not (outcome.get("parallelism") or {}):
        return
    from godot_qa_toolkit.attrmap.map_disclosure import project_parallelism_keys
    _sum = result.setdefault("summary", {})
    project_parallelism_keys(_sum, outcome)

def cmd_mutation(args: argparse.Namespace) -> int:
    # §SPEC-029/D：命令起点在包导入前已取点（包 __init__ 单一单调读），
    # 此处直接引用——解释器/导入时间计入 CLI 相位，不漏 0.19s。
    from godot_qa_toolkit import COMMAND_STARTED_MONOTONIC
    command_started = COMMAND_STARTED_MONOTONIC
    rc = _mutation_entry_gates(args)
    if rc is not None:
        return rc
    # SEE-1773 A3：CLI 旗标开关（--check-baseline / --intolerant-tests /
    # --fail-on-red-baseline）经 run_switches 会话槽显式注入——入口门后
    # set、命令出口 finally 复位（等价旧「入口门写 env + 串行局部恢复 +
    # main() 进程级枚举恢复」的防跨命令泄漏语义，且不再触碰 os.environ）。
    # 注入必须先于 plan 门与 prepare 阶段（二者先于 dispatch 消费开关）。
    from godot_qa_toolkit.run_switches import RunSwitches, set_active_switches
    set_active_switches(RunSwitches(
        check_baseline=True if getattr(args, "check_baseline", False)
        else None,
        intolerant_tests=(str(args.intolerant_tests)
                          if getattr(args, "intolerant_tests", None)
                          else None),
        fail_on_red_baseline=True
        if getattr(args, "fail_on_red_baseline", False) else None))
    try:
        return _cmd_mutation_body(args, command_started)
    finally:
        set_active_switches(None)

def _cmd_mutation_body(args: argparse.Namespace, command_started) -> int:
    from godot_qa_toolkit.gutexec.engine import detect_binary_kind
    from godot_qa_toolkit.map_error_types import MapContractError

    # §SPEC-1525-002 + 修复轮 F-1/F-2：覆盖注入与二进制早验证/重判统一在
    # cli_preflight._apply_godot_bin_or_contract（三子命令同源同形态）——此处取已重钉的
    # 判定结果即可（平台分支与 key 二进制成分共用判定）。
    # 错误优先级保持既有：显式 godot-bin 非法先于项目根校验报出。
    early = cli_preflight._apply_godot_bin_or_contract("mutation", args)
    if early is not None:
        return early

    # §SPEC-019：再把显式/自动发现的项目根落定；目标锚定与 git diff 发现
    # 都以它为准（target 供发现时向上找 project.godot）。
    rc = cli_preflight._resolve_project_root_or_contract(
        "mutation", args, target=cli_mutation_targets._mutation_target_hint(args))
    if rc is not None:
        return rc
    rc = cli_mutation_targets._normalize_mutation_targets(args)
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
    from godot_qa_toolkit.gutexec.engine import BinaryConfigError
    from godot_qa_toolkit.attrmap.map_source import MutationSelectionError, \
        SelectionError
    from godot_qa_toolkit.attrmap.verdict_source import BaselineSourceError
    from godot_qa_toolkit.attrmap.map_source import reset_ledger as _reset_map_ledger
    _reset_map_ledger()
    # SEE-1726 §SPEC-002：变更测试优先信号是当次 run 的 run-local 证据——
    # 入口从零，只由本次 prepare（map refresh）登记，绝不跨 run 沿用。
    from godot_qa_toolkit.attrmap import face_events as _face_events
    _face_events.reset_prepare_events()
    _MUTATION_PREPARE_OUTCOMES.clear()
    # §SPEC-PLANFIRST：默认 run 的第一步 = plan（静态穷查 ≤10s，先于
    # import/映射构建等任何贵操作）——error 级问题即停并列问题；dry-run
    # 永不要求 map：无/旧映射时成功返回 plan 全量（problems[] 含 warning）
    # 与成本预估，不进入需要映射的选面解析。
    _plan_early = _plan_gate_mutation(args)
    if _plan_early is not None:
        return _plan_early
    from godot_qa_toolkit.attrmap import map_source as _truth
    rc = _prepare_mapping_face(args, _truth)
    if rc is not None:
        return rc
    binary_kind = detect_binary_kind()
    try:
        result = cli_mutation_run._dispatch_mutation(args, binary_kind,
                                    command_started_monotonic=command_started)
    except (MutationSelectionError, SelectionError) as e:
        return _selection_error_payload(args, e)
    except (BaselineSourceError, MapContractError, BinaryConfigError) as e:
        # §SPEC-020/032/C3-R2 项1：map 判定基线不可用/MapView 构造期
        # 断言/refresh 失败不装半成品/二进制契约——具名 JSON 零 traceback
        return cli_envelope.emit_error('mutation', str(e))
    except (BudgetWaitTimeoutError, BudgetUnavailableError) as e:
        # SEE-1796 2A（§SPEC-011）：具名信封 exit 1 单 JSON（短码 reason）。
        code = ("budget_unavailable" if isinstance(e, BudgetUnavailableError)
                else "budget_wait_timeout")
        return cli_envelope._emit({"tool": "mutation", "ok": False,
                                   "summary": {"error": str(e), code: True},
                                   "failures": [{"reason": code}]})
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
    return cli_envelope._emit(result)

def _selection_error_payload(args: argparse.Namespace, e) -> int:
    """选面不可用 → 领域 JSON；呈现根因优先（启动/预导入守卫与 master 同源）。"""
    reason = str(e)
    # 顺序与 master 一致：预导入守卫先于启动校验（缺 godot 时用户最先该
    # 看到的也是"先 --import"这一 master O-1 口径）
    try:
        from godot_qa_toolkit.gutexec import require_import_cache
        require_import_cache(args.project_root)
    except Exception as ge:  # noqa: BLE001 — 预导入守卫原因优先
        reason = str(ge)
    else:
        _cmd, _ok, _launch = cli_preflight._godot_bin_ready(Path(args.project_root))
        if not _ok and _launch:
            reason = f"godot binary unusable: {_launch}"
    # §SPEC-010（工作项 G-R12）：回退全量重建失败抛 MutationSelectionError
    # 走本出口——腿已跑时诊断在两个累积面之一（建图函数内抛错在
    # measurement 面；吸收点之后在 mutation 面），两处都带上。
    # SEE-1773 返修 R2-1：取走 measurement 桶在前、mutation 桶在后的
    # **去重并集**（同条诊断同时落在两个桶时不重复——基线的 not-in 追加
    # 语义收进持有者 take_merged 单源，调用点不得自行拼接）。
    from godot_qa_toolkit.gutexec.diagnostics_ledger import take_merged as _ledger_take_merged
    summary = {"error": reason,
               "selection_error": True,
               "selection_reason": getattr(e, "reason", None)}
    taken = _ledger_take_merged("measurement", "mutation")
    if taken:
        summary["gut_diagnostics"] = taken
    return cli_envelope._emit({"tool": "mutation", "ok": False,
                  "summary": summary,
                  "failures": [{"reason": reason}]})
