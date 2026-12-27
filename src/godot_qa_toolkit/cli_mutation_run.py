"""SEE-1772 §SPEC-006：mutation 执行（串行与并行的分派、旗标归一）。

从 cli.py 抽出：dispatch 判定与旗标归一；`mutation` 域与 `timing` 的依赖
按需在函数内延迟导入。SEE-1814：串行编排（TimingStore 构造、run 从零、
串行档租约、诊断尾投影）归 executor 核心入口 `run_mutation_serial`，本
模块只做路由判定与实参组装。"""

from __future__ import annotations

import argparse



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
    from godot_qa_toolkit.mutation.runner import (warn_timeout_below_default,
                                  DEFAULT_TIMEOUT_S)
    warn_timeout_below_default(
        getattr(args, "timeout", None) or DEFAULT_TIMEOUT_S)

def _parsed_select_lines(args: argparse.Namespace) -> list[int] | None:
    """`--lines` 规格 → 去重升序行号列表（None = 未指定）。

    非法规格抛 ValueError（cli_mutation.cmd_mutation 转参数错误契约 ok=false）。"""
    raw = getattr(args, "lines", None)
    if raw is None:
        return None
    from godot_qa_toolkit.mutation.truth_lines import parse_lines_spec
    return parse_lines_spec(raw)

def _reuse_coverage_flag(args: argparse.Namespace) -> bool:
    """SEE-1550 L1：coverage prefilter 默认自动启用；--no-reuse-coverage
    显式关断。旧 --reuse-coverage 旗标已随 A13（SEE-1594 S5）物理退役
    （不再注册，传参即 argparse exit 2）——prefilter 无旗标即默认开。"""
    return not getattr(args, "no_reuse_coverage", False)

def _dispatch_mutation_serial(args: argparse.Namespace, files: "list[str]",
                              binary_kind: str,
                              command_started_monotonic: "float | None",
                              break_flag: bool, break_trigger: str,
                              select_lines: "list[int] | None") -> dict:
    """串行分支的实参组装与调用，自 `_dispatch_mutation` 原位抽出
    （SEE-1814 §SPEC-005 可选治理 b，零行为：传出的实参集合、求值顺序
    与调用目标——调用时导入的 `executor.run_mutation_serial` 桩点——
    逐项不变）。

    卡尺面判定与原串行体同式：按旗标是否出现判，不随 select_ids 的
    真值折叠（`--mutation ""` 与 `--lines` 并存时仍持串行租约）。单文件
    串行面恒为 flat CLI 契约、jobs 恒 1（SEE-1589 A-M3 同源）；多位点
    `--lines` 的显式 `--jobs > 1` 并行在 runner 内编排。"""
    from godot_qa_toolkit.mutation.executor import run_mutation_serial
    _caliper = ((getattr(args, "mutation", None) is not None
                 or getattr(args, "lines", None) is not None)
                and getattr(args, "mutation", None) is None
                and int(getattr(args, "jobs", 0) or 0) > 1)
    return run_mutation_serial(
        files[0], args.project_root,
        command_started_monotonic=command_started_monotonic,
        precomputed_plan=getattr(args, "_mutation_plan", None),
        budget=args.budget, timeout_s=args.timeout, dry_run=args.dry_run,
        tests_glob=args.tests,
        binary_kind=binary_kind, mutation_warning=args.mutation_warning,
        timeout_factor=args.timeout_factor, mutate_all=args.mutate_all,
        select_ids=([args.mutation] if getattr(args, "mutation", None)
                    else None),
        select_lines=select_lines,
        reuse_coverage=_reuse_coverage_flag(args),
        worker_channel=True if getattr(args, "worker_channel", False) else None,
        select_mode=getattr(args, "select_mode", "line"),
        break_on_baseline_failure=break_flag,
        baseline_break_trigger=break_trigger,
        kill_bail=_kill_bail_flag(args), jobs=getattr(args, "jobs", None),
        caliper=_caliper)

def _dispatch_mutation(args: argparse.Namespace, binary_kind: str,
                       command_started_monotonic: "float | None" = None
                       ) -> dict:
    """mutation 子命令派发（串行 / 并发编排两径，<800/复杂度纪律拆分）。

    SEE-1814：串行编排本体（TimingStore 构造、run 从零、串行档租约、诊断
    尾投影）在 executor 公开入口 `run_mutation_serial`；本函数只判定路由
    并组装实参。

    SEE-1773 A3：旗标开关的会话槽注入在 cmd_mutation 全程包裹（plan 门
    与 prepare 阶段先于本函数消费开关），本函数只读不写槽。"""
    from godot_qa_toolkit.timing import TimingStore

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
    # GUT/预热）；解析结果随串行/编排路径下发。§SPEC-005 可选治理 (a)：
    # 此处恰一次求值，串行分支复用同一结果（原 :118 二次解析已删）。
    select_lines = _parsed_select_lines(args)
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
    _break_flag, _break_trigger = _baseline_break_config(args)
    if not multi_concurrency:
        # §SPEC-005 可选治理 (b)：实参组装与调用抽至模块级
        # `_dispatch_mutation_serial`，传出的实参与调用先后逐项不变。
        return _dispatch_mutation_serial(
            args, files, binary_kind, command_started_monotonic,
            _break_flag, _break_trigger, select_lines)
    from godot_qa_toolkit.mutation.executor import run_mutation_files
    # SEE-1413：timing store 只喂退串行路径的 run_mutation（与原串行
    # 快路径同接线）；并发分片路径不接线（worker 分片跳过 store
    # 读写是既有 SPEC-005/L1 契约，adaptive timeout 语义不静默丢失）。
    timing_store = None
    if not args.dry_run and len(files) == 1:
        timing_store = TimingStore(args.project_root, files[0],
                                   "mutation", args.tests,
                                   binary_kind=binary_kind)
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
