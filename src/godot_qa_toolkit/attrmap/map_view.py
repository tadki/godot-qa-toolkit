"""地图只读视图值对象（SEE-1782 §SPEC-005 P3b，预期图 r2.4）。

承载：MapView 值对象本体、构造期三断言（`check_view_contract` 纯函数
单源，自 map_plan 迁入——status 探测、增量管线装填序前移与视图构造
共用同一实现）与可执行红集读取逻辑（`_red_entries`，自 verdict_source
迁入——值对象不再回指维护侧）。

依赖允许集：map_errors（具名错误叶）/ test_identity（身份底座，
`_red_entries` 延迟消费）/ map_source（`tests_for`/`gherkin_gate` 视图
查询延迟消费——P3d（r2.6）起 map_source 已退出跨域环，r2.3 计划边
落图，P3b 过渡子类撤销、两方法并入本类单一 MapView）。不 import
map_contract / verdict_source / map_build / map_generate 或
measurement 执行模块。
"""
from __future__ import annotations

from dataclasses import dataclass

from godot_qa_toolkit.map_error_types import BaselineSourceError, MapContractError


def _assert_table_present(doc: dict) -> None:
    """§SPEC-025：verdict 表在场（缺表 = 表不守恒，拒装）。"""
    if "test_verdicts" not in (doc or {}):
        raise MapContractError(
            "MapView contract violation (§SPEC-025): attribution map "
            "is missing `test_verdicts` — rebuild the map")


def _assert_no_dropped_residue(doc: dict) -> None:
    """§SPEC-028：dropped 无残留——increment 披露的已删 feature 身份
    不得残留在 verdict 表。"""
    dropped = ((doc.get("increment") or {})
               .get("gherkin_dropped_features")) or []
    table = doc.get("test_verdicts") or {}
    residue = [k for k in sorted(table)
               if any(k.startswith(f"gherkin://feature/{dk}::")
                      for dk in dropped)]
    if residue:
        raise MapContractError(
            "MapView contract violation (§SPEC-028): dropped feature "
            f"identities still in verdict table: {residue[:6]}")


def _assert_no_invalid_edges(doc: dict) -> None:
    """§SPEC-015：invalid 臂边不出场——invalid 臂的归属映射不得对外
    暴露（arms 块与 arms_state 一致性门）。"""
    states = doc.get("arms_state") or {}
    arms = doc.get("arms") or {}
    invalid_exposed = [name for name, st in states.items()
                       if st.get("state") == "invalid" and name in arms]
    if invalid_exposed:
        raise MapContractError(
            "MapView contract violation (§SPEC-015): invalid arm "
            f"edges exposed in map: {invalid_exposed}")


def check_view_contract(doc: dict) -> None:
    """MapView 构造期三断言的纯函数单源（C3-R32：status 探测、增量管线
    装填序前移与视图构造共用同一实现；§SPEC-025 / §SPEC-028 / §SPEC-015，
    文案不变）。P3b 起唯一实现点在本模块（自 map_plan 迁入）。"""
    _assert_table_present(doc)
    _assert_no_dropped_residue(doc)
    _assert_no_invalid_edges(doc)


def _red_entries(doc: dict) -> "dict[str, tuple[str, str]]":
    """mutation 判定只消费可执行测试面（gut_full：`res://` 全路径与测试
    脚本 basename 两种形态；gherkin 身份不可执行、只披露不参与）。

    §SPEC-025：/7 产物缺 `test_verdicts` 键 = 表不守恒——具名 fail-loud，
    不得当空红集静默放行（旧 /6 产物已被 schema 门拒绝）。
    SEE-1754 §SPEC-010：键形归一/脚本恢复/身份拆分与 equivalent 宽松侧
    共用 test_identity 底座；守恒门与 gherkin 跳过只留在本侧。"""
    if "test_verdicts" not in doc:
        raise BaselineSourceError(
            "baseline_source=map: /7 attribution map is missing "
            "`test_verdicts` (verdict table not conserved; §SPEC-025) — "
            "rebuild the map")
    from godot_qa_toolkit.test_identity import (basename_registry, resolve_script,
                                 split_script_test)
    out: dict[str, tuple[str, str, str]] = {}
    # C3-R10：测试面清单 basename → 完整路径反查（verdict 表绿测条目本
    # 无 script 键；毒化/增量补表的红测回退裸 basename 时经测试面恢复
    # 目录信息，否则 --tests 目录前缀过滤把红对误滤空）
    registry = basename_registry(doc.get("tests_face"))
    for ident, entry in (doc.get("test_verdicts") or {}).items():
        if str(ident).startswith("gherkin://"):
            continue
        if entry.get("verdict") == "red":
            # §SPEC-030/D10：script 分量优先取表内完整路径（同名碰撞按
            # 完整路径消歧——基线合成不得按 basename 把另一目录绿杀手
            # 误跳过）；表内无 script 回退归属注册表（裸 basename 宇宙）
            # 再回退身份段规范为 `res://` 形态。
            script = resolve_script(entry.get("script"), ident, registry)
            _head, test_name = split_script_test(ident)
            out[ident] = (entry.get("classification") or "new",
                          script, test_name)
    return out


@dataclass
class MapView:
    """薄只读视图（只作为 `refresh`/`status` fresh 的返回值）。

    构造期三断言（QA 反例转常驻测试）：§SPEC-025 verdict 表在场、
    §SPEC-028 dropped 无残留、§SPEC-015 invalid 臂边不出场。
    `map_path` 供披露使用（定案 22：消费方不得自行从裸路径构造视图）。
    P3d（r2.6）起为单一本体类：`map_source` 背书的视图查询
    （tests_for / gherkin_gate）已并入本类，`map_contract` 只再导出
    同一类对象。"""

    project_root: str
    doc: dict
    map_path: str = ""

    def __post_init__(self) -> None:
        # 三断言单源在本模块 `check_view_contract`（C3-R32：status 探测
        # / 装填序前移共用同一实现；本视图构造是其中之一的出场点）。
        check_view_contract(self.doc)

    # ---- 选面查询（委托既有单一实现，视图只做薄封装；P3d 自
    # map_contract 过渡子类并入基类——map_view→map_source 计划边已落图）
    def tests_for(self, rel: str) -> "tuple[list[str], list[str]]":
        """目标 → (test scripts, ambiguous)（gut_full 臂）。"""
        from godot_qa_toolkit.attrmap.map_source import tests_for_target as _tests_for_target

        return _tests_for_target(self.project_root,
                                 (self.doc.get("arms") or {})
                                 .get("gut_full") or {}, rel)

    # ---- 仅可执行 GUT 红集（mutation 判定消费；gherkin 身份不可执行）----
    def executable_reds(self) -> "dict[str, tuple[str, str, str]]":
        out: dict[str, tuple[str, str, str]] = {}
        for ident, (cls, script, name) in _red_entries(self.doc).items():
            out[ident] = (cls, script, name)
        return out

    # ---- gherkin §SPEC-015 门控披露（invalid 臂不出场由构造期断言守住）
    def gherkin_gate(self, rel: str) -> dict:
        from godot_qa_toolkit.attrmap.map_source import gherkin_disclosure as _gherkin_disclosure

        return _gherkin_disclosure(self.doc, rel)

    # ---- 投影输入（每文件可插桩行全集）
    def projection_inputs(self, rel: str) -> "list[int]":
        return list((self.doc.get("instrumentable_lines") or {}).get(rel)
                    or [])

    # ---- SEE-1805 D11：新增公开查询（薄委托，旧 4 方法签名零变）
    def line_to_features(self, rel: str, line: int) -> dict:
        """按行查覆盖它的测试与 feature（过期显式标出、保留数据不拒查；
        夹具窗口 script_windows 单列）。"""
        from godot_qa_toolkit.attrmap.ledger_query import line_to_features as _impl

        return _impl(self.project_root, rel, line)
