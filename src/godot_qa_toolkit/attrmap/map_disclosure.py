"""SEE-1772 §SPEC-006：地图维护预热与并行度披露投影的公开单源。

warm_map_if_enabled：mutation prepare 与 measure risk 共用的地图维护
预热（off 模式跳过；prewarm/timeout_s/outcome_sink 参数表达差异）。
project_parallelism_keys：mutation success summary 与 measure map-update
summary 共用的并行度披露投影（emit_slots_always 表达差异）。
"""
from __future__ import annotations

import sys as _sys

from godot_qa_toolkit.attrmap import map_contract as _mc


def warm_map_if_enabled(project_root: str, files: list[str],
                        timeout_s: "int | None" = None,
                        outcome_sink: "dict | list | None" = None,
                        do_prewarm: bool = False,
                        prewarm_fn=None,
                        swallow_prewarm_errors: bool = False) -> None:
    """off 模式跳过（既有语义不变）。刷新走账本原生闭环 `ledger_entry.refresh_ledger`。"""
    from godot_qa_toolkit.attrmap.map_source import mode as _map_mode
    from godot_qa_toolkit.attrmap.ledger_entry import refresh_ledger
    from godot_qa_toolkit.gutexec.workspace import SlotProvisionError
    from godot_qa_toolkit.map_errors import MapContractError

    if _map_mode() == "off":
        return
    if do_prewarm:
        # SEE-1771 r5：prewarm 是调用方（mutation 执行层）的钩子——地图域
        # 不直接依赖 mutation.executor；未注入回调时跳过预热。
        if prewarm_fn is not None:
            if swallow_prewarm_errors:
                try:
                    prewarm_fn(project_root)
                except Exception as e:  # noqa: BLE001 — LOW-5 预热失败不打破
                    print(f"prewarm flow error (before refresh): {e}",
                          file=_sys.stderr)
            else:
                prewarm_fn(project_root)
    try:
        outcome_refresh = (
            refresh_ledger(project_root, files)
            if timeout_s is None
            else refresh_ledger(project_root, files, timeout_s=timeout_s))
    except SlotProvisionError as e:
        # 原生续新前置导入缓存缺失非 MapContractError 族，定点转具名契约错
        # 保住 CLI 具名 JSON 出口与原 .godot 导入指引文案（不宽泛兜底）。
        raise MapContractError(str(e)) from e
    if outcome_sink is not None:
        if isinstance(outcome_sink, list):
            outcome_sink.append(outcome_refresh)


def project_parallelism_keys(summary: dict, outcome: dict,
                             emit_slots_always: bool = False) -> None:
    """并行度四键与全局槽两键写入 summary（emit_slots_always 表达差异）。"""
    parallelism = outcome.get("parallelism") or {}
    if not parallelism and not emit_slots_always:
        return
    if parallelism:
        summary["shard_width"] = parallelism.get("shard_width")
        summary["shard_width_source"] = parallelism.get("shard_width_source")
        summary["gherkin_shards"] = parallelism.get("gherkin_shards")
        summary["gherkin_shards_source"] = parallelism.get(
            "gherkin_shards_source")
    _slots, _slots_source = _mc.resolve_global_godot_slots()
    summary["global_godot_slots"] = _slots
    summary["global_godot_slots_source"] = _slots_source

# SEE-1772 §SPEC-007 I16（落点 map_disclosure）：建图事件词表公开判定（入口不再手写）。
_MAP_BUILD_ACTIONS = ("generate", "rebuild")


def is_map_built_from_events(events: list) -> bool:
    """events 中是否有 action ∈ ("generate", "rebuild") 的建图事件。"""
    return any(e.get("action") in _MAP_BUILD_ACTIONS for e in events)
