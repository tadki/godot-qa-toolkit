"""地图状态只读查询层（B08-3a：薄委托账本统一状态单源，零旧六面）。

公开 `status` 薄委托 `ledger_entry.freshness_state`（fresh 附账本
后端 `MapView`）；`map_preview_state` 薄适配同一查询返回
`{"present", "fresh", "reason"}` 三键。旧六面私有函数与
`map_fresh`/`map_decision`/`map_source` 装载 import 已清除
（删 def 前 AST 核 `src/` 外部引用与自身调用均 0）。
`map_contract.status` 为本层薄门面。
"""
from __future__ import annotations

from pathlib import Path

from godot_qa_toolkit.attrmap.map_view import MapView


from godot_qa_toolkit.attrmap.map_view import MapView


def status(project_root: str, files: "list[str] | None" = None) -> dict:
    """只读维护动作（B08-3a 起薄委托统一状态单源
    `ledger_entry.freshness_state`）：零续新、零 GUT、零写盘。

    返回键集不变：{"present", "fresh", "factors", "would_refresh",
    "scope", "reason", "last_cost", "mismatches", "stale_records",
    "missing", "targets"}——`would_refresh` 含范围；`reason` 为账本计划
    摘要原因（`plan_brief` 单源）；fresh 时附 `view`（账本后端
    `MapView`，构造期账本校验同源）；无账本 → present=False /
    would_refresh="create"。`files` 为兼容保留参数（统一状态按整账本
    全集评估，不按 files 缩窄）。`map_contract.status` 为公共门面再
    导出。"""
    from godot_qa_toolkit.attrmap.ledger_entry import freshness_state
    from godot_qa_toolkit.attrmap.ledger_store import LEDGER_DIR_REL

    root = str(Path(project_root).resolve())
    out = dict(freshness_state(root, files))
    if out.get("fresh"):
        # fresh 附同一账本投影视图（视图构造期校验与状态同源，必通过）。
        # P3：`map_path` 仅作展示披露（账本标识），严禁当文件路径使用。
        out["view"] = MapView(root, map_path=f"{root}/{LEDGER_DIR_REL}")
    return out


def map_preview_state(project_root: str, target_file: str) -> dict:
    """SEE-1606 §SPEC-P2：dry-run 预览的映射状态只读探测（零续新零 GUT；
    B08-3a 起薄委托统一状态单源 `ledger_entry.freshness_state`）。

    返回 {"present", "fresh", "reason"}，reason ∈
    {map_missing, map_unusable, map_fresh, map_stale:<factor>}；
    §SPEC-ANCHOR-PREVIEW：相对目标先按 project_root 锚定（与 runner
    同源口径），CWD≠root 不得因相对解析误报 stale。"""
    from godot_qa_toolkit.source_io import anchor_to_project_root

    root = str(Path(project_root).resolve())
    try:
        anchored = anchor_to_project_root(target_file, root)
        st = status(root, [anchored])
    except Exception:  # noqa: BLE001 — 探测失败按未知保守披露（零副作用）
        return {"present": True, "fresh": None, "reason": "map_unusable"}
    if not st.get("present"):
        return {"present": False, "fresh": None, "reason": "map_missing"}
    if st.get("fresh"):
        return {"present": True, "fresh": True, "reason": "map_fresh"}
    # LOW-L2：stale 前缀命名保持稳定
    detail = ",".join(st.get("factors") or []) or "stale"
    return {"present": True, "fresh": False, "reason": f"map_stale:{detail}"}
