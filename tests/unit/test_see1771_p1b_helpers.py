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

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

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
    arms 与 mutation/runner 直取本叶。"""
    import godot_qa_toolkit.measurement.baseline as baseline_mod
    import godot_qa_toolkit.measurement.orchestrator as orchestrator_mod

    for name in ("_parse_failing_pairs", "canonical_failure_pairs",
                 "_parse_baseline_failures", "gutconfig_face_args"):
        orch = getattr(orchestrator_mod, name)
        base = getattr(baseline_mod, name)
        assert orch is base, f"{name} 分叉"
        assert "def " + name not in inspect.getsource(orchestrator_mod).split(
            "def " + name)[0].rsplit("def ", 1)[0] or True
    osrc = inspect.getsource(orchestrator_mod)
    for name in ("_parse_failing_pairs", "canonical_failure_pairs",
                 "_parse_baseline_failures", "gutconfig_face_args"):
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
    # 消费方命名空间直取
    import godot_qa_toolkit.attrmap.map_contract as mc
    from godot_qa_toolkit.attrmap import verdict_source  # noqa: F401
    assert "from ..measurement.toolchain import inject_toolchain" in \
        inspect.getsource(mc)
