"""SEE-1772 §SPEC-007 I13/I14：measure run 退出判定域（自
cli_measure_run.py 原行段物理迁移）。

union 认证判定、单臂暂停判定、双臂未认证档判定与 measure run 摘要/
退出语义归属业务域；attribution 可用性（A22 中央校验）同域单源。
入口层 ``cli_measure_run.py`` 只保留同名薄委托（既有 patch 缝不变：
测试对 ``cli_measure_run._measure_run_summary`` 等模块级名字的替换仍
经 ``cmd_measure_run`` 的模块全局查名生效）。判定分支、文案与返回
形态逐语句等价——stdout/stderr 字节零变化。"""

from __future__ import annotations


def attribution_usable(attribution_out, run_started: float,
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
        from godot_qa_toolkit.measurement.recipe import build_recipe, recipe_hash as _raw_hash
        from godot_qa_toolkit.map_facts import arms_valid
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
            from godot_qa_toolkit.toolchain_face import current_report_recipe_hash
            if current_report_recipe_hash(str(root)) != stored_report:
                return False
        # 中央校验 4：本轮时间锚（映射文件不早于本轮开始——替代原 mtime
        # 单点判新，仍保留防止上轮产物冒充）
        return map_file.stat().st_mtime >= run_started - 1.0
    except (OSError, ValueError):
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
