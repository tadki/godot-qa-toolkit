"""SEE-1658 静态 lint 门：§SPEC-028 rev15 加强用例（S3 实际生效定义 /
autouse 生效面 / 白名单 shadow、S5 别名不动点）。

从 `tests/unit/test_atomization_lint_see1658.py` 拆出（tidy：原文件超
800 行上限），测试函数为原文件的逐字搬移——判定语义与断言零变化；
本文件与原文件合计承载全部 23 条 lint 门用例。规则实现在
`lint_rules_see1658.py` 与 `lint_rules_see1658_s5_s7.py`。
"""


from __future__ import annotations

import ast
from pathlib import Path

from tests.unit.lint_rules_see1658 import _fixture_registry, _s3_offenders
from tests.unit.lint_rules_see1658_s5_s7 import _s5_offenders


# ───────────── §SPEC-028 rev15：S3 实际生效定义 / autouse 生效面 ─────────────

_S3_MARK = "import pytest\n\npytestmark = pytest.mark.real_godot\n\n\n"


def _s3_scan(files: dict) -> list:
    trees = {rel: ast.parse(src, filename=rel) for rel, src in files.items()}
    return _s3_offenders(trees, _fixture_registry(trees))


def test_s3_effective_definition_shadowing_named():
    """S3 实际生效定义（§SPEC-028 rev15）：同名夹具按 pytest 语义解析
    ——同文件后定义覆盖、测试模块定义优先于 conftest、最近 conftest
    优先、无关文件的定义不参与（当同文件/conftest 有效时）。"""
    # #1：conftest function + 标记模块 module（模块定义生效）→ 点名
    offenders = _s3_scan({
        "tests/conftest.py": (
            "import pytest\n\n\n"
            "@pytest.fixture\ndef shared():\n    return 1\n"),
        "tests/unit/test_user.py": (
            _S3_MARK + "@pytest.fixture(scope='module')\n"
            "def shared():\n    return 2\n\n\n"
            "def test_uses(shared):\n    assert shared is not None\n"),
    })
    assert len(offenders) == 1 and "shared" in offenders[0], offenders
    assert "scope=module" in offenders[0], offenders
    # #2 反向：conftest module + 标记模块 function（模块定义生效）→ 不点名
    offenders = _s3_scan({
        "tests/conftest.py": (
            "import pytest\n\n\n"
            "@pytest.fixture(scope='module')\ndef shared():\n"
            "    return 1\n"),
        "tests/unit/test_user.py": (
            _S3_MARK + "@pytest.fixture\ndef shared():\n    return 2\n\n\n"
            "def test_uses(shared):\n    assert shared is not None\n"),
    })
    assert offenders == [], offenders
    # 同文件 function 在前、module 在后（后定义生效）→ 点名
    offenders = _s3_scan({
        "tests/unit/test_user.py": (
            _S3_MARK + "@pytest.fixture\ndef shared():\n    return 1\n\n\n"
            "@pytest.fixture(scope='module')\n"
            "def shared():\n    return 2\n\n\n"
            "def test_uses(shared):\n    assert shared is not None\n"),
    })
    assert len(offenders) == 1 and "scope=module" in offenders[0], offenders
    # 同文件 module 在前、function 在后（后定义生效）→ 不点名
    offenders = _s3_scan({
        "tests/unit/test_user.py": (
            _S3_MARK + "@pytest.fixture(scope='module')\n"
            "def shared():\n    return 1\n\n\n"
            "@pytest.fixture\ndef shared():\n    return 2\n\n\n"
            "def test_uses(shared):\n    assert shared is not None\n"),
    })
    assert offenders == [], offenders
    # 最近 conftest（unit 层 function）优先于上层 conftest（module）→ 不点名
    offenders = _s3_scan({
        "tests/conftest.py": (
            "import pytest\n\n\n"
            "@pytest.fixture(scope='module')\ndef shared():\n"
            "    return 1\n"),
        "tests/unit/conftest.py": (
            "import pytest\n\n\n"
            "@pytest.fixture\ndef shared():\n    return 2\n"),
        "tests/unit/test_user.py": (
            _S3_MARK + "def test_uses(shared):\n"
            "    assert shared is not None\n"),
    })
    assert offenders == [], offenders
    # 无关目录的 module 定义不压过消费者目录链上的 conftest function
    offenders = _s3_scan({
        "tests/other/ndef.py": (
            "import pytest\n\n\n"
            "@pytest.fixture(scope='module')\ndef shared():\n"
            "    return 1\n"),
        "tests/conftest.py": (
            "import pytest\n\n\n"
            "@pytest.fixture\ndef shared():\n    return 2\n"),
        "tests/unit/test_user.py": (
            _S3_MARK + "def test_uses(shared):\n"
            "    assert shared is not None\n"),
    })
    assert offenders == [], offenders


def test_s3_autouse_effective_scope_named():
    """S3 autouse 生效面（§SPEC-028 rev15）：只对存在标记消费者的文件
    判定；同一 conftest 夹具对多文件按定义去重；同名时模块内定义覆盖
    conftest（生效定义非 function 才点名）。"""
    auto_def = (
        "import pytest\n\n\n"
        "@pytest.fixture(autouse=True, scope='module')\n"
        "def shared_auto():\n    return {}\n")
    # 未标记文件自身的 autouse 非 function 夹具 → 不点名
    offenders = _s3_scan({
        "tests/unit/test_plain.py": (
            "import pytest\n\n\n"
            "@pytest.fixture(autouse=True, scope='module')\n"
            "def rogue_auto():\n    return {}\n\n\n"
            "def test_plain():\n    assert True\n"),
    })
    assert offenders == [], offenders
    # conftest autouse 但目录内无标记消费者 → 不点名
    offenders = _s3_scan({
        "tests/unit/conftest.py": auto_def,
        "tests/unit/test_plain.py": "def test_plain():\n    assert True\n",
    })
    assert offenders == [], offenders
    # conftest autouse + 两个标记文件 → 只点名一次（按定义去重）
    offenders = _s3_scan({
        "tests/unit/conftest.py": auto_def,
        "tests/unit/test_a.py": _S3_MARK + "def test_a():\n    assert True\n",
        "tests/unit/test_b.py": _S3_MARK + "def test_b():\n    assert True\n",
    })
    assert len(offenders) == 1 and "shared_auto" in offenders[0], offenders
    # 标记文件自身的 autouse 非 function 夹具 → 点名（既有面不回退）
    offenders = _s3_scan({
        "tests/unit/test_user.py": (
            _S3_MARK + "@pytest.fixture(autouse=True, scope='module')\n"
            "def rogue_auto():\n    return {}\n\n\n"
            "def test_uses():\n    assert True\n"),
    })
    assert len(offenders) == 1 and "rogue_auto" in offenders[0], offenders
    # function scope 的 autouse → 不点名（既有面不回退）
    offenders = _s3_scan({
        "tests/unit/conftest.py": (
            "import pytest\n\n\n"
            "@pytest.fixture(autouse=True)\ndef shared_auto():\n"
            "    return {}\n"),
        "tests/unit/test_a.py": _S3_MARK + "def test_a():\n    assert True\n",
    })
    assert offenders == [], offenders
    # 同名 autouse：conftest module 被模块内 function 定义覆盖 → 不点名
    offenders = _s3_scan({
        "tests/unit/conftest.py": (
            "import pytest\n\n\n"
            "@pytest.fixture(autouse=True, scope='module')\n"
            "def auto_x():\n    return 'conftest'\n"),
        "tests/unit/test_user.py": (
            _S3_MARK + "@pytest.fixture(autouse=True)\ndef auto_x():\n"
            "    return 'module'\n\n\n"
            "def test_uses():\n    assert True\n"),
    })
    assert offenders == [], offenders


def test_s3_whitelist_shadow_effective_named():
    """S3 白名单 shadow（§SPEC-028 rev15）：白名单核验按实际生效定义
    与节点身份判定——同名真定义在前、假定义在后（后者生效）必须点名；
    假定义在前、真定义在后反而不点名；conftest 假定义被模块真定义
    覆盖时不点名。"""
    tpl_import = ("from tests.support.real_godot import "
                  "build_real_project_template\n")
    real_def = (
        "@pytest.fixture(scope=\"module\")\n"
        "def forms_template(tmp_path_factory):\n"
        "    return build_real_project_template(\n"
        "        tmp_path_factory.mktemp('t') / 'p', godot_bin='g')\n")
    fake_def = (
        "@pytest.fixture(scope=\"module\")\n"
        "def forms_template():\n    return {'fake': True}\n")
    user = ("def test_uses(forms_template):\n"
            "    assert forms_template is not None\n")
    prelude = _S3_MARK + "import pytest\n" + tpl_import + "\n\n"

    offenders = _s3_scan({"tests/unit/test_user.py":
                          prelude + real_def + "\n\n" + fake_def
                          + "\n\n" + user})
    assert len(offenders) == 1 and "forms_template" in offenders[0], offenders
    assert "未引用只读模板工厂" in offenders[0], offenders
    offenders = _s3_scan({"tests/unit/test_user.py":
                          prelude + fake_def + "\n\n" + real_def
                          + "\n\n" + user})
    assert offenders == [], offenders
    offenders = _s3_scan({
        "tests/unit/conftest.py": "import pytest\n\n\n" + fake_def,
        "tests/unit/test_user.py": prelude + real_def + "\n\n" + user,
    })
    assert offenders == [], offenders


def test_s5_alias_fixpoint_multi_round_named():
    """S5 别名不动点（§SPEC-028 rev15 #4）：源序逆置的运行时合法两步
    绑定（依赖赋值先于其来源出现在 AST 遍历序）需要多轮回溯——单轮
    退化（range(1)）必须被本用例判红；单轮链作为对照。"""
    multi = (
        "import subprocess\n\n"
        "import pytest\n\n"
        "from tests.support.real_godot import require_real_godot\n\n"
        "pytestmark = pytest.mark.real_godot\n\n\n"
        "def test_v_chain():\n"
        "    sp3.run([require_real_godot(), '--headless', '--path', '.'])\n"
        "\n\n"
        "def _bind_member():\n"
        "    global sp3\n"
        "    sp3 = sp2\n\n\n"
        "def _bind_module():\n"
        "    global sp2\n"
        "    sp2 = subprocess\n")
    tree = ast.parse(multi)
    offenders = _s5_offenders([("probe", Path("/tmp/probe.py"), tree)])
    assert len(offenders) == 1, offenders
    assert "直接 subprocess 拉引擎" in offenders[0], offenders
    single = (
        "import subprocess as sp\n\n"
        "import pytest\n\n"
        "from tests.support.real_godot import require_real_godot\n\n"
        "pytestmark = pytest.mark.real_godot\n\n\n"
        "def test_v_two_step():\n"
        "    real_godot = require_real_godot()\n"
        "    m2 = sp\n"
        "    sp2 = m2\n"
        "    sp2.run([real_godot, '--headless', '--path', '.'])\n")
    tree = ast.parse(single)
    offenders = _s5_offenders([("probe", Path("/tmp/probe.py"), tree)])
    assert len(offenders) == 1, offenders


def test_s3_same_conftest_redefinition_effective_named():
    """S3 同一 conftest 内同名夹具重复定义（§SPEC-028 rev15 第 2 轮）：
    pytest 以**后定义覆盖**——先 function 后 module 时 module 生效（点名）；
    先 module 后 function 时 function 生效（不点名）；同文件模块级定义
    优先于类级；同一 conftest 的白名单真/假 shadow 也按生效定义判定。"""
    # #1：同一 conftest 先 function、后 module → 点名 module
    offenders = _s3_scan({
        "tests/conftest.py": (
            "import pytest\n\n\n"
            "@pytest.fixture\ndef shared():\n    return 1\n\n\n"
            "@pytest.fixture(scope='module')\n"
            "def shared():\n    return 2\n"),
        "tests/unit/test_user.py": (
            _S3_MARK + "def test_uses(shared):\n"
            "    assert shared is not None\n"),
    })
    assert len(offenders) == 1 and "scope=module" in offenders[0], offenders
    # #2：同一 conftest 先 module、后 function → 不点名
    offenders = _s3_scan({
        "tests/conftest.py": (
            "import pytest\n\n\n"
            "@pytest.fixture(scope='module')\ndef shared():\n"
            "    return 1\n\n\n"
            "@pytest.fixture\ndef shared():\n    return 2\n"),
        "tests/unit/test_user.py": (
            _S3_MARK + "def test_uses(shared):\n"
            "    assert shared is not None\n"),
    })
    assert offenders == [], offenders
    # 同文件同名：模块级（module）优先于类级（function）→ 点名
    offenders = _s3_scan({
        "tests/unit/test_user.py": (
            _S3_MARK + "@pytest.fixture(scope='module')\ndef shared():\n"
            "    return 1\n\n\n"
            "class TestGroup:\n"
            "    @pytest.fixture\n"
            "    def shared(self):\n        return 2\n\n\n"
            "def test_uses(shared):\n    assert shared is not None\n"),
    })
    assert len(offenders) == 1 and "scope=module" in offenders[0], offenders
    # 同一 conftest 白名单：真定义在前、假定义在后（假生效）→ 点名
    prelude = ("import pytest\n\n"
               "from tests.support.real_godot import "
               "build_real_project_template\n\n\n")
    real_def = ("@pytest.fixture(scope=\"module\")\n"
                "def forms_template(tmp_path_factory):\n"
                "    return build_real_project_template(\n"
                "        tmp_path_factory.mktemp('t') / 'p', godot_bin='g')\n")
    fake_def = ("@pytest.fixture(scope=\"module\")\n"
                "def forms_template():\n    return {'fake': True}\n")
    user = ("def test_uses(forms_template):\n"
            "    assert forms_template is not None\n")
    offenders = _s3_scan({
        "tests/conftest.py": prelude + real_def + "\n\n" + fake_def,
        "tests/unit/test_user.py": _S3_MARK + user,
    })
    assert len(offenders) == 1 and "forms_template" in offenders[0], offenders
    # 同一 conftest 白名单：假定义在前、真定义在后（真生效）→ 不点名
    offenders = _s3_scan({
        "tests/conftest.py": prelude + fake_def + "\n\n" + real_def,
        "tests/unit/test_user.py": _S3_MARK + user,
    })
    assert offenders == [], offenders


def test_s3_same_conftest_autouse_redefinition_named():
    """S3 同一 conftest 内 autouse 同名夹具重复定义：后定义覆盖的生效
    定义非 function 才点名——先 function 后 module（module 生效）点名；
    先 module 后 function（function 生效）不点名。"""
    offenders = _s3_scan({
        "tests/conftest.py": (
            "import pytest\n\n\n"
            "@pytest.fixture(autouse=True)\ndef auto_x():\n    return 1\n\n\n"
            "@pytest.fixture(autouse=True, scope='module')\n"
            "def auto_x():\n    return 2\n"),
        "tests/unit/test_user.py": _S3_MARK + "def test_uses():\n"
        "    assert True\n",
    })
    assert len(offenders) == 1 and "auto_x" in offenders[0], offenders
    assert "scope=module" in offenders[0], offenders
    offenders = _s3_scan({
        "tests/conftest.py": (
            "import pytest\n\n\n"
            "@pytest.fixture(autouse=True, scope='module')\n"
            "def auto_x():\n    return 1\n\n\n"
            "@pytest.fixture(autouse=True)\ndef auto_x():\n    return 2\n"),
        "tests/unit/test_user.py": _S3_MARK + "def test_uses():\n"
        "    assert True\n",
    })
    assert offenders == [], offenders
