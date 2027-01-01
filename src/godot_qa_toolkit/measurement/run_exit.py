"""SEE-1772 §SPEC-007 I13/I14：measure run 退出判定域（自
cli_measure_run.py 原行段物理迁移）。

union 认证判定、单臂暂停判定、双臂未认证档判定与 measure run 摘要/
退出语义归属业务域；attribution 可用性（A22 中央校验）同域单源。
入口层 ``cli_measure_run.py`` 只保留同名薄委托（既有 patch 缝不变：
测试对 ``cli_measure_run._measure_run_summary`` 等模块级名字的替换仍
经 ``cmd_measure_run`` 的模块全局查名生效）。判定分支、文案与返回
形态逐语句等价——stdout/stderr 字节零变化。"""

from __future__ import annotations

from pathlib import Path

from godot_qa_toolkit.map_error_types import MapContractError


def attribution_usable(attribution_out, run_started: float,
                       project_root: str | None = None) -> bool:
    """行映射可用性（A22 中央校验；B07b 窄修按 P11 收敛）：可用性只看
    账本在场且新鲜（R+M+T 读门）与执行臂有效两项中央校验；
    `attribution_out`/`run_started` 形参仅为签名兼容保留，函数体不读
    （`--test-attribution` 的显式导出只是一次性导出产物，不作为判可用性
    的输入；旧「本轮时间锚」mtime 判定按 P11 退役——本轮证据的新鲜由
    账本 R+M+T 承担；不读 `recipe_hash_pristine`/`report_recipe_hash`）。

    union 不可认证 ≠ 产物不可用——陈旧产物不得冒充本轮可用证据。
    `project_root` 缺省 None 时无账本根可判 → 不可用（不再从导出路径
    反推工程根）。"""
    if not project_root:
        return False
    try:
        _le = __import__('importlib').import_module(
            'godot_qa_toolkit.attrmap.ledger_entry')  # see1819-bazel-adaptation
        root = str(Path(project_root))
        # 中央校验 1：账本在场且新鲜（R+M+T 单一读门）。
        st = _le.freshness_state(root)
        if not (st.get("present") and st.get("fresh")):
            return False
        # 中央校验 2：臂执行完整性（arms_valid = probes/bundles/pairs
        # 执行证据判定，账本 arms_state 同源）。
        return bool(_le.execution_evidence(root).get("arms_valid"))
    except (OSError, ValueError, MapContractError):
        return False

def acceptance_paused_single_arm(report: dict) -> bool:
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

def all_arms_valid(report: dict) -> bool:
    """每个在场臂 state=valid（arm 门控已覆盖 new_failures/超时/
    run_error/空测试面等 invalid 原因）；无 arms 块 = 无正面证据 → False。"""
    arms = report.get("arms") or []
    entries = [a for a in arms if isinstance(a, dict) and a.get("state")]
    return bool(entries) and all(a.get("state") == "valid" for a in entries)

def dual_arm_uncertified(report: dict, attribution_out,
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
            and all_arms_valid(report)
            and bool(measurable.get("files"))
            and bool(measurable.get("all_valid"))
            and bool(unmeasurable))

def union_certified(report: dict) -> bool:
    return bool(report.get("ok"))

def measure_run_summary(report: dict, attribution_out,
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
                         and acceptance_paused_single_arm(report))
    # 局部名不得遮蔽同包公开函数 dual_arm_uncertified——改名 _hit 承接
    # 判定结果（语义与原 cli 版本逐语句一致）。
    dual_arm_uncertified_hit = (
        not certified and not single_arm_usable
        and dual_arm_uncertified(report, attribution_out, attribution_usable))
    if certified:
        certification, exit_semantics, ok = (
            "certified", "certified", True)
    elif single_arm_usable:
        certification, exit_semantics, ok = (
            "uncertified", "single_arm_usable_gherkin_paused", True)
    elif dual_arm_uncertified_hit:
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
