"""BDD-only pytest hooks (SEE-1821 CF1).

把 tests.bdd.plugin 的钩子从根 tests/conftest.py 下沉到本目录 conftest，
只让 BDD 目录子树的测试目标依赖 BDD 插件链；根 conftest 仅保留
``--bdd-step-report`` 选项注册（pytest_addoption 只能由初始 conftest 注册）。
"""

from __future__ import annotations

from tests.bdd.plugin import (
    pytest_bdd_step_error,
    pytest_collection_finish,
    pytest_collection_modifyitems,
    pytest_configure,
    pytest_runtest_makereport,
    pytest_sessionfinish,
)

__all__ = [
    "pytest_bdd_step_error",
    "pytest_collection_finish",
    "pytest_collection_modifyitems",
    "pytest_configure",
    "pytest_runtest_makereport",
    "pytest_sessionfinish",
]
