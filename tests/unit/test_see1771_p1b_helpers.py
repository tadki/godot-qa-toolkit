"""SEE-1771 §SPEC-005 P1b：measurement helpers 归位的身份钉（逐主题累积）。

- errors 主题：MeasurementError/GutTimeoutError 唯一定义
  measurement/errors.py；backup 只 re-export（历史测试缝兼容），
  类型对象全局唯一；backup 源码无本地 class 残留。
"""
from __future__ import annotations

import ast
import inspect
import sys
from pathlib import Path


import godot_qa_toolkit.measurement.backup as backup_mod
from godot_qa_toolkit.measurement import errors as errors_mod


def test_measurement_error_single_definition_in_errors():
    assert backup_mod.MeasurementError is errors_mod.MeasurementError
    assert backup_mod.GutTimeoutError is errors_mod.GutTimeoutError
    src = inspect.getsource(backup_mod)
    assert "class MeasurementError" not in src, "backup 残留第二实现"
    assert "class GutTimeoutError" not in src, "backup 残留第二实现"
    assert issubclass(errors_mod.GutTimeoutError, errors_mod.MeasurementError)


def test_intolerant_config_single_definition():
    """intolerance 主题：解析器唯一定义 measurement/intolerance.py；
    orchestrator 再导入自用（patch 缝保留）；recipe 直取本叶。"""
    import godot_qa_toolkit.measurement.intolerance as intolerance_mod
    import godot_qa_toolkit.measurement.orchestrator as orchestrator_mod
    import godot_qa_toolkit.measurement.recipe as recipe_mod

    assert orchestrator_mod._parse_intolerant_config \
        is intolerance_mod._parse_intolerant_config
    osrc = inspect.getsource(orchestrator_mod)
    assert "def _parse_intolerant_config" not in osrc, "编排器残留第二实现"
    rsrc = inspect.getsource(recipe_mod)
    assert "from .orchestrator import" not in rsrc, "recipe 残留回指"


def test_baseline_helpers_single_definition():
    """baseline 主题：失败对解析/身份规范化/基线升级/同面参数唯一定义
    measurement/baseline.py；orchestrator 再导入自用（patch 缝保留）；
    arms 与 mutation/runner 直取本叶。P4b（r2.7）：acquire_lazy_baseline
    唯一实现亦迁本叶——orchestrator 仅再消费 `_parse_baseline_failures`
    与 `gutconfig_face_args`（`_parse_failing_pairs`/`canonical_failure_
    pairs` 的消费随 acquire 迁走，orchestrator 不再导入）。"""
    import godot_qa_toolkit.measurement.baseline as baseline_mod
    import godot_qa_toolkit.measurement.orchestrator as orchestrator_mod

    for name in ("_parse_baseline_failures", "gutconfig_face_args"):
        orch = getattr(orchestrator_mod, name)
        base = getattr(baseline_mod, name)
        assert orch is base, f"{name} 分叉"
    osrc = inspect.getsource(orchestrator_mod)
    for name in ("_parse_failing_pairs", "canonical_failure_pairs",
                 "_parse_baseline_failures", "gutconfig_face_args",
                 "acquire_lazy_baseline"):
        assert f"def {name}(" not in osrc, f"编排器残留 {name} 第二实现"


def test_toolchain_injection_single_definition():
    """P1c 主题：inject_toolchain 唯一定义 measurement/toolchain.py
    （只依赖 recipe 层）；instrument 只保留公开别名（身份同对象、
    不成环）；toolchain_face/map_contract/increment/orchestrator 直取
    toolchain 命名空间。"""
    import godot_qa_toolkit.measurement.instrument as instrument_mod
    import godot_qa_toolkit.measurement.toolchain as toolchain_mod

    # 补遗后别名撤除：instrument 不再有 inject_toolchain（单一公开入口
    # 在 toolchain），也不再有 instrument→toolchain 的模块边。
    assert not hasattr(instrument_mod, "inject_toolchain"), \
        "instrument 公开别名未撤除"
    assert "inject_toolchain" not in inspect.getsource(instrument_mod), \
        "instrument 源码残留别名导入"
    ttree = ast.parse(inspect.getsource(toolchain_mod))
    imported = set()
    for n in ast.walk(ttree):
        if isinstance(n, ast.Import):
            imported.update(a.name for a in n.names)
        elif isinstance(n, ast.ImportFrom) and n.level > 0:
            imported.add(f"rel{'+.' * (n.level - 1)}{n.module or ''}")
        elif isinstance(n, ast.ImportFrom):
            imported.add(n.module or "")
    bad = [m for m in imported if "coverage" in m]
    assert not bad, f"toolchain 注入面不得 import coverage（只依赖 recipe 层）: {bad}"
    # 消费方命名空间直取（P3c r2.5：status 家族迁 map_status，注入
    # 消费随迁——map_contract 门面不再直接消费 inject_toolchain）
    # B08-3a 起 map_status 薄委托 ledger_entry.freshness_state，不再直接消费
    # 工具链注入；现存消费方的 inject_toolchain 导入仍唯一指向
    # measurement/toolchain 且对象身份同一（不另起第二实现/包装副本）。
    import godot_qa_toolkit.attrmap.map_status as ms
    import godot_qa_toolkit.attrmap.map_contract as mc
    import godot_qa_toolkit.measurement.orchestrator as orch_mod
    import godot_qa_toolkit.measurement.increment as inc_mod
    import godot_qa_toolkit.toolchain_face as tf_mod

    _ms_src = inspect.getsource(ms)
    assert "inject_toolchain" not in _ms_src
    consumers = (mc, orch_mod, inc_mod, tf_mod)
    seen_origins = set()
    for mod_obj in consumers:
        src = inspect.getsource(mod_obj)
        for node in ast.walk(ast.parse(src)):
            if isinstance(node, ast.ImportFrom):
                for a in node.names:
                    if a.name == "inject_toolchain":
                        seen_origins.add(node.module)
                        assert node.module == "godot_qa_toolkit.measurement.toolchain"
            assert mod_obj is not instrument_mod
    assert seen_origins == {"godot_qa_toolkit.measurement.toolchain"}, seen_origins


def _assert_decision_import_boundaries(ttree, _ast=None):
    _ast = _ast or __import__("ast")
    """P2a AST 禁边：决策面不 import attrmap / measurement 执行模块。"""
    for n in _ast.walk(ttree):
        if isinstance(n, _ast.ImportFrom):
            mod = ("." * n.level) + (n.module or "")
            assert "attrmap" not in mod, f"决策面回接 attrmap: {mod}"
            assert not any(x in mod for x in (
                "measurement.increment", "measurement.orchestrator",
                "measurement.attribution")), f"决策面回接执行模块: {mod}"
        elif isinstance(n, _ast.Import):
            for a in n.names:
                assert "attrmap" not in a.name


def _assert_scan_no_instrument_toolchain_alias():
    from tests.arch.see1771_scc.graph_scan import build_graph
    g = build_graph()
    for e in g["edges"]:
        assert not (e["source"].endswith("measurement/instrument.py")
                    and e["target"].endswith("measurement/toolchain.py")), \
            "真树存在 instrument→toolchain 别名边"


def _assert_increment_delegates_publicly(_ast, inspect, inc_mod, md):
    assert inc_mod.classify_changes is md.classify_changes
    assert inc_mod.compute_invalidation is md.compute_invalidation
    assert inc_mod.baseline_gherkin_feature_keys is md.baseline_gherkin_feature_keys
    assert inc_mod.fid_file_of is md.fid_file_of
    assert inc_mod.script_name_of is md.script_name_of
    for n in _ast.walk(_ast.parse(inspect.getsource(inc_mod))):
        if isinstance(n, _ast.ImportFrom) and "map_decision" in (n.module or ""):
            for a in n.names:
                assert not a.name.startswith("_"), \
                    f"跨域私有名 import: {a.name}"
    isrc = inspect.getsource(inc_mod)
    assert "def classify_changes(" not in isrc, "increment 残留第二实现"
    assert "def compute_invalidation(" not in isrc, "increment 残留第二实现"


def test_p2a_map_decision_single_source_and_boundaries():
    """P2a 主题：classify_changes/compute_invalidation 唯一实现
    map_decision.py；increment 公开委托（同对象）；禁边——决策面不
    import attrmap/measurement 执行模块（AST 级）；feature 身份与
    FEATURES_REL_PREFIX 直取 map_facts 单源。"""
    import ast as _ast
    import godot_qa_toolkit.map_decision as md
    import godot_qa_toolkit.measurement.increment as inc_mod
    from godot_qa_toolkit import map_facts as mf

    _assert_increment_delegates_publicly(_ast, inspect, inc_mod, md)
    assert not hasattr(md, "_FEATURES_REL_PREFIX"), \
        "决策面私有常量别名残留"
    assert not hasattr(mf, "_FEATURES_REL_PREFIX"), \
        "map_facts 私有别名残留（与公共常量重复）"
    _assert_scan_no_instrument_toolchain_alias()
    _assert_decision_import_boundaries(_ast.parse(inspect.getsource(md)))
    # 常量与 feature 身份单源
    assert md.FEATURES_REL_PREFIX is mf.FEATURES_REL_PREFIX
    assert md.gherkin_feature_of is mf.gherkin_feature_of
    assert mf.FEATURES_REL_PREFIX == "addons/gqt_gherkin/features/"
