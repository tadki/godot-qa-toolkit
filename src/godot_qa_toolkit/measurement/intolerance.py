"""intolerant 声明解析与统一校验（SEE-1771 §SPEC-005 P1b）。

`_parse_intolerant_config` 原定义在 measurement/orchestrator.py（§SPEC-065
R19 的全量校验器，却被 recipe/attrmap.map_source 跨模块经编排器消费）。
归位本叶后：recipe 直取（recipe→orchestrator 回指边拆除，处置 #77）、
orchestrator 再导入自用（patch 缝 `orch._parse_intolerant_config` 保留）。

依赖：measurement.errors（MeasurementError）——同域叶。
"""
from __future__ import annotations

from godot_qa_toolkit.measurement.errors import MeasurementError


def _req_str(obj: dict, key: str, kind: str) -> str:
    """§SPEC-065：配置字段统一类型校验——非 str 或空白即 MeasurementError
    fail-fast（非 str 会在匹配/附着层失配静默失效，如 file=123）。"""
    v = obj.get(key)
    if not isinstance(v, str) or not v.strip():
        raise MeasurementError(
            f"{kind} field {key!r} must be a non-empty string, "
            f"got {v!r} (§SPEC-065)")
    return v


def _parse_intolerant_config(cfg: dict) -> tuple:
    """§SPEC-065（R19）：intolerant 声明解析与统一校验——顶层键显式
    null / 非 list 与声明字段类型错同治（"键缺省" 与 "键值为 null" 是
    两种语义，null 不得静默降级为缺省）。返回 (intolerant_tests,
    declared_scoped, declared_bare, coverage_limitations)。"""
    tests_decl = cfg.get("tests", [])
    if not isinstance(tests_decl, list):
        raise MeasurementError(
            "intolerant 'tests' must be a list, "
            f"got {tests_decl!r} (§SPEC-065)")
    limits_decl = cfg.get("coverage_limitations", [])
    if not isinstance(limits_decl, list):
        raise MeasurementError(
            "intolerant 'coverage_limitations' must be a list, "
            f"got {limits_decl!r} (§SPEC-065)")
    # §SPEC-063e/065：声明 name/reason 统一非空 str 校验——
    # 空论证旁路 = 静默排除的捷径，禁止
    intolerant_tests = []
    for t in tests_decl:
        if not isinstance(t, dict):
            raise MeasurementError(
                "intolerant declaration must be an object, "
                f"got {t!r} (§SPEC-065)")
        entry = {"name": _req_str(t, "name", "intolerant declaration"),
                 "reason": _req_str(t, "reason", "intolerant declaration")}
        # §SPEC-065（R19）：script 键存在性语义——键缺省 = 合法 bare-name
        # 声明；键一旦提供（含显式 null）必须通过非空 str 校验，不得静默
        # 降级改变豁免身份范围
        if "script" in t:
            entry["script"] = _req_str(t, "script",
                                       "intolerant declaration")
        intolerant_tests.append(entry)
    # §SPEC-063c：排除声明按 (script, test) 身份匹配——无 script 声明仅
    # 豁免未归因失败（Run Summary 截断形态），同名跨脚本不合并豁免
    declared_scoped = {(t["script"], t["name"]) for t in intolerant_tests
                       if t.get("script")}
    declared_bare = {t["name"] for t in intolerant_tests if not t.get("script")}
    # §SPEC-064c/065：coverage_limitations file/reason 统一非空 str 校验
    # （盲点披露不得无提示消失或静默失配）
    coverage_limitations = []
    for l in limits_decl:
        if not isinstance(l, dict):
            raise MeasurementError(
                "coverage limitation must be an object, "
                f"got {l!r} (§SPEC-065)")
        coverage_limitations.append(
            {"file": _req_str(l, "file", "coverage limitation"),
             "reason": _req_str(l, "reason", "coverage limitation")})
    # §SPEC-ACC-GOVERN：acceptance 不耐受身份（feature/scenario +
    # scenario_line/example_row_line）——同构校验后挂 acceptance 子集
    from godot_qa_toolkit.measurement.acc_govern import parse_gherkin_scenarios
    try:
        acc_scenarios = parse_gherkin_scenarios(cfg)
    except ValueError as e:
        raise MeasurementError(str(e)) from e
    if acc_scenarios:
        intolerant_tests = list(intolerant_tests) + [
            {"name": f"{a['feature']}::{a['scenario']}",
             "reason": a["reason"], "gherkin": a} for a in acc_scenarios]
    return intolerant_tests, declared_scoped, declared_bare, \
        coverage_limitations
