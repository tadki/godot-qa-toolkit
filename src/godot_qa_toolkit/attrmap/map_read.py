"""地图只读视图入口（SEE-1782 §SPEC-005 P3d，预期图 r2.6）。

公开 `view()`：地图对外只读取视图的唯一入口（零续新、零写盘）——
单向调 `map_status.status` 判新鲜并经 `map_view.MapView` 下发薄只读
视图；coverage / mutation（truth_lines/planner/equivalent/planning/
prefilter）/ risk 等只读消费方改走本入口（`map_contract.view` 为公共
门面再导出）。

SEE-1805：不新鲜拒绝时异常携带账本级 ``mismatches``/``stale_records``
（消息含 factors 全部具体文件与原因）；fresh 且有账本时与 `status`
共用同一投影视图（`st["view"]`，同口径零二次构造）；另薄委托
`line_to_features`（ledger_query）与 `select_tests`（B03 起薄委托
`ledger_select` 统一选测单源，旧签名零变）。

依赖允许集（r2 §3-P3d）：map_status / map_view / map_source（map_path
与 `_load_map_doc` 打桩缝）/ map_errors（具名错误）/ ledger_query（薄
委托，单向）。不 import map_contract / verdict_source / map_build /
map_generate 或 measurement 执行模块——只读层无反向边（SCC ≤13/27
硬门禁）。
"""
from __future__ import annotations

from pathlib import Path

from godot_qa_toolkit.map_error_types import MapContractError
from godot_qa_toolkit.attrmap.map_view import MapView


def view_from_doc(project_root: str, doc: dict, map_path: str = "") -> MapView:
    """B08-3b 兼容壳：`ledger_renew._run_increment` 旧增量路径仍在调用。
    `doc` 形参保留签名兼容、B08-3a 起不再进入视图（视图零 `doc`），语义
    改经账本构造校验；旧路径退役时随调用点一并删除（B08-3b）。"""
    return MapView(str(Path(project_root).resolve()), map_path=map_path)


def view(project_root: str) -> MapView:
    """C3-R18（定案 22）：只读取视图的唯一入口（零续新、零写盘）——
    B08-3a 起薄委托 `ledger_entry.freshness_state` 判在场/新鲜，fresh 时
    产出账本后端 `MapView`（`map_path` 为账本标识展示串，P3：禁
    open/stat）；无账本或不新鲜抛具名 `MapContractError`，异常携带
    `mismatches`/`stale_records`（消费方按不新鲜处理，由 prepare 重建）。"""
    from godot_qa_toolkit.attrmap.ledger_entry import freshness_state
    from godot_qa_toolkit.attrmap.ledger_store import LEDGER_DIR_REL

    root = str(Path(project_root).resolve())
    st = freshness_state(root)
    if not st.get("present"):
        err = MapContractError(
            "no attribution map at the default location (ledger missing) — "
            "run any gqt command with preparation (e.g. measure coverage) "
            "to build it")
        err.mismatches = list(st.get("mismatches") or [])
        err.stale_records = list(st.get("stale_records") or [])
        raise err
    if not st.get("fresh"):
        err = MapContractError(
            "attribution map is not fresh: "
            + "; ".join(st.get("factors") or []))
        err.mismatches = list(st.get("mismatches") or [])
        err.stale_records = list(st.get("stale_records") or [])
        raise err
    # P3：`map_path` 仅作展示披露（账本标识），严禁当文件路径使用。
    return MapView(root, map_path=f"{root}/{LEDGER_DIR_REL}")


def line_to_features(project_root: str, rel: str, line: int) -> dict:
    """D11 新增公开查询薄委托（唯一实现 ledger_query，经 `ledger_entry`
    公开门面）：按行查覆盖它的测试与 feature，过期显式标出。"""
    from godot_qa_toolkit.attrmap import ledger_entry as le

    return le.line_to_features(project_root, rel, line)


def select_tests(project_root: str, changed_files=None, *,
                 include_declared=True, include_static=True,
                 env_subkey_provider=None) -> dict:
    """选测接口薄委托（`ledger_entry.select_tests` 统一选测单源）：选中脚本、
    过期未补记录、每条选择来源。"""
    from godot_qa_toolkit.attrmap import ledger_entry as le

    return le.select_tests(
        project_root, changed_files,
        include_declared=include_declared,
        include_static=include_static,
        env_subkey_provider=env_subkey_provider)
