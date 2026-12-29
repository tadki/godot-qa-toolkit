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
from godot_qa_toolkit.attrmap.map_status import status
from godot_qa_toolkit.attrmap.map_view import MapView


def view_from_doc(project_root: str, doc: dict, map_path: str = "") -> MapView:
    """用已对齐文档构造薄只读视图（构造期三断言单源；写回收口用）。"""
    return MapView(str(Path(project_root).resolve()), doc,
                   map_path=map_path)


def view(project_root: str) -> MapView:
    """C3-R18（定案 22）：只读取视图的唯一入口（零续新、零写盘）——
    map 模块之外不得裸读/自行查路径。P3d 起唯一实现在本只读层
    （`map_contract.view` 为公共门面再导出）。

    fresh 且三断言通过 → MapView（含 map_path 披露）；不新鲜、缺键、
    视图构造失败 → 具名 `MapContractError`（消费方按不新鲜处理，由
    prepare 重建）；SEE-1805 起异常附 `mismatches`/`stale_records`。"""
    # map_path / _load_map_doc 为函数内延迟 import（读侧装载单源在
    # map_source；装载打桩点在 map_status / map_contract 模块属性）
    # ——不是冗余绑定。
    from godot_qa_toolkit.attrmap.map_source import map_path

    root = str(Path(project_root).resolve())
    st = status(root, [])
    from godot_qa_toolkit.attrmap.ledger_store import read_heads

    if st.get("fresh") and isinstance(st.get("view"), MapView):
        return st["view"]
    path = map_path(Path(root))
    if not path and read_heads(root) is None:
        raise MapContractError(
            "no attribution map at the default location — run any gqt "
            "command with preparation (e.g. measure coverage) to build it")
    if not st.get("fresh"):
        err = MapContractError(
            "attribution map is not fresh: "
            + "; ".join(st.get("factors") or []))
        err.mismatches = st.get("mismatches") or list(
            st.get("factors") or [])
        err.stale_records = st.get("stale_records")
        raise err
    try:
        from godot_qa_toolkit.attrmap.map_source import _load_map_doc
        doc = _load_map_doc(root)
        return MapView(root, doc, map_path=path)
    except MapContractError as e:
        # 契约自洽缺口（R15/定案 22）：判定新鲜但视图构造失败 → 视为
        # 不新鲜（由 prepare 重建），不要求用户手删地图。
        from godot_qa_toolkit.map_error_types import carry_failure_attrs

        raise carry_failure_attrs(MapContractError(
            "attribution map judged fresh but view construction failed "
            "— treating as stale; prepare will rebuild"), e) from e


def line_to_features(project_root: str, rel: str, line: int) -> dict:
    """D11 新增公开查询薄委托（唯一实现 ledger_query）：按行查覆盖它的
    测试与 feature，过期显式标出。"""
    from godot_qa_toolkit.attrmap.ledger_query import line_to_features as _impl

    return _impl(project_root, rel, line)


def select_tests(project_root: str, changed_files=None, *,
                 include_declared=True, include_static=True,
                 env_subkey_provider=None) -> dict:
    """选测接口薄委托（唯一实现 `ledger_select.select_tests`）：选中脚本、
    过期未补记录、每条选择来源。"""
    from godot_qa_toolkit.attrmap import ledger_select as _impl

    return _impl.select_tests(
        project_root, changed_files,
        include_declared=include_declared,
        include_static=include_static,
        env_subkey_provider=env_subkey_provider)
