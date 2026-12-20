"""SEE-1772 §SPEC-001：measure map-update 域 handler。

从 cli.py 抽出。共享契约经 ``cli_support.X`` 晚绑定。"""

from __future__ import annotations

from pathlib import Path

import argparse

from . import cli_support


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
        return cli_support._emit({"tool": "measure.map-update", "ok": False,
                      "summary": {"error": str(e)},
                      "failures": [{"reason": str(e)}]})
    rc = cli_support._resolve_project_root_or_contract("measure.map-update", args)
    if rc is not None:
        return rc
    rc = cli_support._apply_godot_bin_or_contract("measure.map-update", args)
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
        return cli_support._emit({"tool": "measure.map-update", "ok": False,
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
        return cli_support._emit(_map_update_invalid_payload(mode, reason, view,
                                                 outcome, gh_state))
    summary = _map_update_success_summary(mode, reason, view, outcome, doc)
    # §SPEC-010（工作项 G-R1）：本次 run 真跑了腿时诊断落到命令输出；
    # already_fresh（本次什么都没做）保持既有契约逐字节相同（不落键）。
    if not outcome.get("already_fresh", False):
        from .measurement.shadowio import GUT_DIAGNOSTICS_LEDGER
        if GUT_DIAGNOSTICS_LEDGER:
            summary["gut_diagnostics"] = list(GUT_DIAGNOSTICS_LEDGER)
            GUT_DIAGNOSTICS_LEDGER.clear()
    return cli_support._emit({"tool": "measure.map-update", "ok": True,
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
