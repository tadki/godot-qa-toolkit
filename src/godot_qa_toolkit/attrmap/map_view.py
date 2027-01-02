"""地图只读视图值对象（SEE-1782 §SPEC-005 P3b；B08-3a 起账本后端）。

承载：MapView 值对象本体（B08-3a 去整图 `doc`：实例字段仅
`project_root` + 展示披露串 `map_path`，查询方法全部薄委托
`ledger_entry` 公开接口）与旧契约遗留的整图纯函数（`check_view_contract`
三断言单源与 `_red_entries`，仍被 `verdict_source`/`ledger_renew`/
`ledger_projection` 消费——def 保留至 B08-3b/B10 清理，不删）。

依赖允许集：map_errors（具名错误叶）/ test_identity（身份底座，
`_red_entries` 延迟消费）/ ledger_entry（查询薄委托，惰性 import）。
不 import map_contract / map_source / verdict_source / map_build /
map_generate 或 measurement 执行模块。
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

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
    """薄只读视图（B08-3a 账本后端；只作为 `refresh`/`status` fresh 的返回值）。

    实例零整图 `doc`（终态 `vars(v)` 不含 `"doc"` 键）；`map_path` 仅为
    展示披露串（P3：账本标识，消费方严禁当文件路径 open/stat）。构造
    统一经 `map_read.view` 入口产出（不保留可传 `doc` 的公开双路径）。
    构造期校验为账本在场/一致性查询（原三断言的账本对应物）：无账本或
    不新鲜按原契约抛 `MapContractError`，异常携带
    `.mismatches`/`.stale_records`（账本级失配明细单源）。查询方法全部
    薄委托 `ledger_entry` 公开接口，返回键形与旧契约一致。"""

    project_root: str
    map_path: str = ""

    def __post_init__(self) -> None:
        from godot_qa_toolkit.attrmap.ledger_entry import freshness_state

        st = freshness_state(str(self.project_root))
        if not st.get("present"):
            err = MapContractError(
                "no ledger at the default location — run any gqt command "
                "with preparation (e.g. measure coverage) to build it")
            err.mismatches = list(st.get("mismatches") or [])
            err.stale_records = list(st.get("stale_records") or [])
            raise err
        if not st.get("fresh"):
            err = MapContractError(
                "ledger is not fresh: "
                + "; ".join(st.get("factors") or []))
            err.mismatches = list(st.get("mismatches") or [])
            err.stale_records = list(st.get("stale_records") or [])
            raise err

    # ---- 选面查询（薄委托 ledger_entry 公开接口：target_selection_facts
    # 行事实候选 basename 经 verdict_facts.scripts_by_name 盘上注册表展开，
    # 缺失跳过、多路径歧义——与旧图 tests_for_target 同一中介语义）
    def tests_for(self, rel: str) -> "tuple[list[str], list[str]]":
        """目标 → (test scripts, ambiguous)（gut_full 臂）。"""
        from godot_qa_toolkit.attrmap import ledger_entry as le

        pack = (le.target_selection_facts(self.project_root, rel)
                .get("pack") or {})
        candidates = ({s for ss in (pack.get("line_scripts") or {}).values()
                       for s in ss}
                      | set(pack.get("script_rows") or {}))
        names = {Path(s.partition("::")[0]).name for s in candidates}
        by_name = le.verdict_facts(self.project_root).get("scripts_by_name") or {}
        scripts: "list[str]" = []
        ambiguous: "list[str]" = []
        for name in sorted(names):
            paths = by_name.get(name) or []
            if len(paths) > 1:
                ambiguous.append(name)
            scripts.extend(paths)
        return scripts, ambiguous

    # ---- 仅可执行 GUT 红集（mutation 判定消费；gherkin 身份不可执行；
    # 薄委托 verdict_facts.red_entries，classification None→"new" 已在
    # 单源归一，返回键形 (cls, script_res, test_name) 与旧契约一致）
    def executable_reds(self) -> "dict[str, tuple[str, str, str]]":
        from godot_qa_toolkit.attrmap.ledger_entry import verdict_facts

        return {ident: (e[0], e[1], e[2])
                for ident, e in (verdict_facts(self.project_root)
                                 .get("red_entries") or {}).items()}

    # ---- gherkin §SPEC-015 门控披露（invalid 臂不出场：`gherkin_face_for`
    # 对 invalid 臂返回 unavailable 消费披露，与旧 `gherkin_disclosure`
    # 同形同文案）
    def gherkin_gate(self, rel: str) -> dict:
        from godot_qa_toolkit.attrmap.ledger_entry import gherkin_face_for

        return gherkin_face_for(self.project_root, rel)

    # ---- 投影输入（每文件可插桩行全集）
    def projection_inputs(self, rel: str) -> "list[int]":
        from godot_qa_toolkit.attrmap.ledger_entry import instrumentable_lines_of

        return list(instrumentable_lines_of(self.project_root, rel))

    # ---- SEE-1805 D11：新增公开查询（薄委托，旧 4 方法签名零变）
    def line_to_features(self, rel: str, line: int) -> dict:
        """按行查覆盖它的测试与 feature（过期显式标出、保留数据不拒查；
        夹具窗口 script_windows 单列）。"""
        from godot_qa_toolkit.attrmap.ledger_entry import line_to_features as _impl

        return _impl(self.project_root, rel, line)
