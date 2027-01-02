"""SEE-1706 §SPEC-006 ① 常驻钉：旧位置的六个转发模块已删净。

M3 落的兼容面钉改写为**反向钉**——旧名字不再可导入，且六个转发模块的
路径不存在；同时 `src/` / `tests/` / `benchmarks/` 里按旧名字的导入与
补丁目标引用数为 0（清点脚本 `tests/integration/check_see1706_old_names.py`
单源）。
"""


from __future__ import annotations  # gazelle:include_dep //:cat_benchmarks_all_info,//:cat_src_all_info,//:cat_tests_all_info

import importlib
import importlib.util
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).parents[2]
SRC = REPO / "src"

OLD_MODULES = (
    "godot_qa_toolkit.mutation.inject",
    "godot_qa_toolkit.mutation.godot_gate",
    "godot_qa_toolkit.mutation.gutrun",
    "godot_qa_toolkit.mutation.prewarm_proof",
    "godot_qa_toolkit.mutation.worker_session",
    "godot_qa_toolkit.gherkin.isolation",
)


def _module_paths() -> list[Path]:
    return [SRC / Path(*name.split(".")).with_suffix(".py")
            for name in OLD_MODULES]


@pytest.mark.parametrize("name", OLD_MODULES)
def test_forwarding_module_path_absent(name: str):
    """六个纯转发模块的路径不存在（空壳兼容面不再保留）。"""
    path = SRC / Path(*name.split(".")).with_suffix(".py")
    assert not path.exists(), f"{name} must be deleted (facade module)"


@pytest.mark.parametrize("name", OLD_MODULES)
def test_old_name_not_importable(name: str):
    """旧名字不可导入（反向钉：兼容面不再存在）。"""
    with pytest.raises(ImportError):
        importlib.import_module(name)
    assert importlib.util.find_spec(name) is None


def test_old_name_reference_count_zero():
    """清点单源：`src/` / `tests/` / `benchmarks/` 里旧名引用为 0。"""
    script = REPO / "tests" / "integration" / "check_see1706_old_names.py"
    spec = importlib.util.spec_from_file_location("see1706_old_names", script)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
        report = module.collect()
    finally:
        sys.modules.pop(spec.name, None)
    assert report["old_name_reference_count"] == 0, report["hits"][:10]
    assert report["forwarding_module_count"] == 0, \
        report["forwarding_modules_present"]
