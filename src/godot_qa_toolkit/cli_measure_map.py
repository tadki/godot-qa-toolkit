"""SEE-1772 §SPEC-001：measure map-update 域 handler。

从 cli.py 抽出。共享契约经 ``cli_preflight.X`` 晚绑定。"""

from __future__ import annotations

from pathlib import Path

import argparse

from godot_qa_toolkit import cli_envelope, cli_preflight


def cmd_measure_map_update(args: argparse.Namespace) -> int:
    """§SPEC-036（定案 20）：契约 `refresh` 的薄适配——不带任何路径
    参数，一次创建 / 增量 / 全量（或报告已新鲜并说明本次是哪一种）。"""
    # SEE-1753 §SPEC-003：并行度非法值在入口具名失败（exit 1、单条 JSON、
    # 零 traceback）——校验走解析单源（refresh 内同函数再查一遍），错误
    # 含字段名与非法原值。
    from godot_qa_toolkit.map_error_types import MapContractError
    from godot_qa_toolkit.attrmap.map_contract import (resolve_map_gherkin_shards,
                                       resolve_map_shard_width)
    try:
        resolve_map_shard_width(getattr(args, "shard_width", None))
        resolve_map_gherkin_shards(getattr(args, "gherkin_shards", None))
    except MapContractError as e:
        return cli_envelope.emit_error('measure.map-update', str(e))
    rc = cli_preflight._resolve_project_root_or_contract("measure.map-update", args)
    if rc is not None:
        return rc
    rc = cli_preflight._apply_godot_bin_or_contract("measure.map-update", args)
    if rc is not None:
        return rc
    # C3-R19（P2/要点④）：模块从 `.mutation.*` 导入（旧处理函数两处
    # import 的模块路径都错、BaselineSourceError 未导入 → 入口整体
    # 崩）；`mode` 取刷新前 status 的 would_refresh（空 = fresh）；续新
    # 抛出的任何具名失败都转具名 JSON（零 traceback；旧图字节不变由
    # 契约 refresh 的原子装填承担）。C3-R32：`reason` 取计划对象的原因
    # （status 输出的 `reason` 键）——不再从因素前缀字符串反推。
    from godot_qa_toolkit.map_error_types import MapContractError
    from godot_qa_toolkit.attrmap.map_contract import refresh, status
    from godot_qa_toolkit.attrmap.map_source import (
        MutationSelectionError, SelectionError,
    )
    from godot_qa_toolkit.attrmap.verdict_source import BaselineSourceError
    from godot_qa_toolkit.gutexec.diagnostics_ledger import clear as _ledger_clear
    from godot_qa_toolkit.gutexec.perf import BudgetUnavailableError, BudgetWaitTimeoutError
    _ledger_clear("measurement")  # §SPEC-010（G-R1）：当次 run 从零累积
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
    except (BudgetWaitTimeoutError, BudgetUnavailableError) as e:
        # SEE-1802 2B：预算异常 except 放最前（先于宽泛异常捕获）——
        # 具名信封 exit 1、stdout 单 JSON、`failures[0].reason` 短码；
        # 旧地图字节不变由「perf 失败时续新未开工」构造性成立。
        code = ("budget_wait_timeout"
                if isinstance(e, BudgetWaitTimeoutError)
                else "budget_unavailable")
        return cli_envelope._emit({"tool": "measure.map-update",
                                   "ok": False,
                                   "summary": {"mode": mode,
                                               "error": str(e)},
                                   "failures": [{"reason": code}]})
    except (MapContractError, BaselineSourceError, SelectionError,
            MutationSelectionError) as e:
        # §SPEC-010（工作项 G-R10）：续新/回退重建抛异常时腿可能已经跑了
        # （恰恰是脚本坏掉最需要点名的形态）——失败出口带诊断。
        from godot_qa_toolkit.gutexec.diagnostics_ledger import take as _ledger_take
        summary = {"mode": mode, "error": str(e)}
        taken = _ledger_take("measurement")
        if taken:
            summary["gut_diagnostics"] = taken
        return cli_envelope._emit({"tool": "measure.map-update", "ok": False,
                      "summary": summary,
                      "failures": [{"reason": str(e)}]})
    view = outcome.get("view")
    doc = getattr(view, "doc", None) or {}
    # O-6（决策 27/§SPEC-049）：本次 run 产出的地图 feature 臂 invalid
    # → ok=false、exit 1——summary 写明臂（gherkin）、步骤（取
    # invalid_reason）、原因，并写明地图已更新、GUT 臂结果保留（决策 25：
    # 两臂解耦，地图照常装填）。「本次产物」= 本次 run 执行了续新/创建
    # （already_fresh = 本次什么都没做，输出保持既有契约逐字节相同）。
    gh_state = _gherkin_arm_state(doc)
    if gh_state.get("state") == "invalid" and \
            not outcome.get("already_fresh", False):
        return cli_envelope._emit(_map_update_invalid_payload(mode, reason, view,
                                                 outcome, gh_state))
    summary = _map_update_success_summary(mode, reason, view, outcome, doc)
    # §SPEC-010（工作项 G-R1）：本次 run 真跑了腿时诊断落到命令输出；
    # already_fresh（本次什么都没做）保持既有契约逐字节相同（不落键）。
    if not outcome.get("already_fresh", False):
        from godot_qa_toolkit.gutexec.diagnostics_ledger import take as _ledger_take
        taken = _ledger_take("measurement")
        if taken:
            summary["gut_diagnostics"] = taken
    return cli_envelope._emit({"tool": "measure.map-update", "ok": True,
                  "summary": summary,
                  "failures": []})

def _gherkin_arm_state(doc) -> dict:
    return (doc.get("arms_state") or {}).get("gherkin") or {}

def _map_update_invalid_payload(mode, reason, view, outcome,
                                gh_state: dict) -> dict:
    """O-6 失败响应体：invalid 臂（gherkin）、步骤（取 invalid_reason）、
    地图已更新、GUT 臂结果保留。"""
    inv_reason = str(gh_state.get("invalid_reason")
                     or "feature arm invalid")
    # §SPEC-010（工作项 G-R10）：invalid 臂出口（本次 run 真跑了腿——
    # 地图已更新）同样带诊断；already_fresh 不进本分支（上层条件排除）。
    from godot_qa_toolkit.gutexec.diagnostics_ledger import take as _ledger_take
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
    taken = _ledger_take("measurement")
    if taken:
        summary["gut_diagnostics"] = taken
    if reason:
        summary["reason"] = reason
    return {"tool": "measure.map-update", "ok": False,
            "summary": summary,
            "failures": [{"reason": f"gherkin arm invalid: "
                                    f"{inv_reason}"}]}

def _project_map_parallelism(summary: dict, outcome: dict) -> None:
    """SEE-1753 §SPEC-007/更正：并行度四键与全局槽两键写入 summary。
    SEE-1772 §SPEC-007 I4：投影收口 map_disclosure.project_parallelism_keys
    公开单源（emit_slots_always=True 保持 map-update 恒写两键差异）。"""
    from godot_qa_toolkit.attrmap.map_disclosure import project_parallelism_keys
    project_parallelism_keys(summary, outcome, emit_slots_always=True)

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
    # perf 披露块（仅本次实际续新在场；already_fresh 零新键）由 refresh
    # 核心经 perf 登记单点投影（§SPEC-023），处理器不再手工拼 summary。
    _project_map_parallelism(summary, outcome)
    if not reason and not outcome.get("already_fresh", False):
        reason = (doc.get("increment") or {}).get("reason")
    if reason:
        summary["reason"] = reason
    return summary
