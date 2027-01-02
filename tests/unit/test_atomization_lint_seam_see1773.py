"""SEE-1773 §SPEC-002 lint E4a–E4c 用例（实现见 lint_rules_see1773_seam.py
模块说明）。固定骨架照 E1–E3：真实树正门（带扫描域在场断言）→ 合成负
对照（计数 + 文案子串）→ 登记/基线卫生自检。
"""

import ast

from tests.unit.lint_rules_see1773_seam import (
    _LANE_ISOLATION_ALLOW,
    lane_isolation_offenders,
    lane_syspath_offenders,
    load_baseline,
    seam_baseline_offenders,
    seam_reference_counts,
    tests_files as _see1773_tests_files,
)


def test_e4a_real_tree_matches_baseline():
    """真实树正门：tests 全树四通道私有引用与基线完全一致。"""
    files = _see1773_tests_files()
    counts = seam_reference_counts(files)
    assert counts, "扫描域失效：tests 树零引用事件"
    assert seam_baseline_offenders(files) == []


def test_e4a_new_private_reference_is_red():
    """负例：新测试文件对 src 私有符号的引用未登记基线即红。"""
    rel = "tests/unit/test_newmod_x.py"
    code = ("from godot_qa_toolkit.mutation.runner import _ACTIVE_ENV\n\n\n"
            "def probe():\n    return _ACTIVE_ENV\n")
    hits = seam_baseline_offenders(_see1773_tests_files() + [(rel, ast.parse(code))])
    assert len(hits) == 1, hits
    assert rel in hits[0] and "_ACTIVE_ENV" in hits[0]
    assert "E4a" in hits[0]


def test_e4a_count_rise_is_red_and_drop_prompts_shrink():
    """负例+卫生：同键引用计数上升即红；下降允许但提示摘基线值。"""
    key = "tests/unit/attribution_fixtures.py" \
        "|godot_qa_toolkit.attrmap.map_source|_current_report_recipe_hash"
    baseline = load_baseline()
    assert key in baseline, "在场断言：基线键形态"
    base = baseline[key]
    files = _see1773_tests_files()
    cur = seam_reference_counts(files).get(
        ("tests/unit/attribution_fixtures.py",
         "godot_qa_toolkit.attrmap.map_source", "_current_report_recipe_hash"), 0)
    assert cur >= 1, "在场断言：真实引用计数"
    risen = dict(baseline)
    risen[key] = max(cur - 1, 0)  # 基线低于真实计数 → 上升红
    hits = seam_baseline_offenders(files, baseline=risen)
    assert any("上升" in h for h in hits), hits
    shrunk = dict(baseline)
    shrunk[key] = cur + 1  # 基线高于真实计数 → 卫生提示摘值
    hits2 = seam_baseline_offenders(files, baseline=shrunk)
    assert any("下降" in h and "摘除" in h for h in hits2), hits2


def test_e4a_stale_baseline_key_is_red():
    """负例：基线条目在树上已无引用即红（陈旧条目）。"""
    baseline = load_baseline()
    ghost = dict(baseline)
    ghost["tests/unit/ghost_x.py|godot_qa_toolkit.mutation.runner|_gone"] = 1
    hits = seam_baseline_offenders(_see1773_tests_files(), baseline=ghost)
    assert any("ghost_x.py" in h and "陈旧" in h for h in hits), hits


def test_e4b_real_tree_matches_allowlist():
    """真实树正门：unit 车道跨车道引用与登记完全一致。"""
    files = _see1773_tests_files()
    assert lane_isolation_offenders(files) == []
    assert _LANE_ISOLATION_ALLOW, "在场断言：登记非空"


def test_e4b_new_cross_lane_import_is_red():
    """负例：unit 车道新 import integration 驱动即红。"""
    rel = "tests/unit/test_newmod_x.py"
    code = "from tests.integration.run_see1589_e2e import _summary\n\n\n" \
           "def probe():\n    return _summary\n"
    hits = lane_isolation_offenders(_see1773_tests_files() + [(rel, ast.parse(code))])
    assert len(hits) == 1, hits
    assert rel in hits[0] and "run_see1589_e2e" in hits[0]
    assert "E4b" in hits[0]


def test_e4c_new_redundant_syspath_is_red():
    """负例：integration pytest 收集面内新增 sys.path 插 tests/unit 即红
    （conftest 已全局插入，E4c 守未来新增冗余）。"""
    rel = "tests/integration/test_newmod_x.py"
    code = ("import sys\nfrom pathlib import Path\n\n\n"
            "def prep():\n"
            "    sys.path." "insert(0, str(Path(__file__).parent.parent\n"
            "                              / 'unit'))\n")
    hits = lane_syspath_offenders(_see1773_tests_files() + [(rel, ast.parse(code))])
    assert len(hits) == 1, hits
    assert rel in hits[0] and "E4c" in hits[0]


def test_e4b_stale_allowlist_entry_is_red(monkeypatch):
    """负例：E4b 登记条目在树上已无引用即红（陈旧条目）——「只减不增」
    的减侧判定方向（SEE-1773 harden M11 存活补强）。"""
    import tests.unit.lint_rules_see1773_seam as seam

    monkeypatch.setattr(
        seam, "_LANE_ISOLATION_ALLOW",
        set(seam._LANE_ISOLATION_ALLOW)
        | {("tests/unit/ghost_lane_x.py", "run_ghost_lane")})
    hits = lane_isolation_offenders(_see1773_tests_files())
    assert len(hits) == 1, hits
    assert "ghost_lane_x.py" in hits[0] and "run_ghost_lane" in hits[0]
    assert "陈旧" in hits[0]


def test_e4c_stale_allowlist_entry_is_red(monkeypatch):
    """负例：E4c 登记条目在树上已无对应 sys.path 插入即红（陈旧条目）
    ——「只减不增」的减侧判定方向（SEE-1773 harden M13 存活补强）。"""
    import tests.unit.lint_rules_see1773_seam as seam

    monkeypatch.setattr(
        seam, "_LANE_SYSPATH_ALLOW",
        set(seam._LANE_SYSPATH_ALLOW)
        | {("tests/integration/ghost_path_x.py", "tests/unit")})
    hits = lane_syspath_offenders(_see1773_tests_files())
    assert len(hits) == 1, hits
    assert "ghost_path_x.py" in hits[0]
    assert "陈旧" in hits[0]


# ------------------------------------------------------------------
# SEE-1831 §SPEC-007 补丁面门自检（交付口径第 13/14 条）。样本一律放在
# 字符串里（ast.parse 后作参数传入），不在本模块做任何真实补丁——门首
# 基线按 f6be5edd 生成，本文件零基线事件。

import textwrap  # noqa: E402
import gc as _gc_self  # noqa: E402
import pytest as _pytest_self  # noqa: E402

from tests.unit import lint_parse_cache as _SEE1831_CACHE  # noqa: E402
from tests.unit.lint_rules_see1831_src_side import (  # noqa: E402
    _src_files_no_gc as _see1831_src_files,
)
from tests.unit.lint_rules_see1831 import (  # noqa: E402
    _INITIAL_EVENT_CAP,
    baseline_problems,
    bearer_modules,
    clearance_scope,
    load_narrow_review,
    load_patch_baseline,
    load_src_seam_baseline,
    load_zero_scope_names,
    narrow_review_problems,
    patch_gate_events,
    patch_gate_offenders,
    src_seam_import_offenders,
)

_SEE1831_COLD = "godot_qa_toolkit.gutexec.cold"
_SEE1831_REL = "tests/unit/test_see1831_probe.py"


def _see1831_gate(code):
    """合成样本走与真实文件同一条判定路径（真实 src 命名空间）。"""
    return patch_gate_events([(_SEE1831_REL, ast.parse(code))],
                             _see1831_src_files())


@_pytest_self.fixture(scope="module")
def _see1831_src_cache():
    """门自检共享 src 解析缓存预热与冻结（首次解析与代际冻结属缓存准备，
    pytest 单列 setup；冻结后后续用例不再反复 gen2 扫描全部 src AST）。"""
    trees = _see1831_src_files()
    _gc_self.collect()
    _gc_self.freeze()
    return trees


_SEE1831_W_POS = [
    ("W1", "import godot_qa_toolkit.gutexec.cold as m\n"
           "monkeypatch.setattr(m, '_seam_chain', f)\n",
     f"private|{_SEE1831_COLD}|_seam_chain"),
    ("W2", "monkeypatch.setattr('godot_qa_toolkit.gutexec.cold._seam_chain'"
           ", f)\n",
     f"private|{_SEE1831_COLD}|_seam_chain"),
    ("W3", "monkeypatch.setattr('godot_qa_toolkit.gutexec.cold._seam_chain'"
           ", '/x')\n",
     f"private|{_SEE1831_COLD}|_seam_chain"),
    ("W4", "import godot_qa_toolkit.gutexec.cold as m\nm._seam_chain = f\n",
     f"private|{_SEE1831_COLD}|_seam_chain"),
    ("W5", "import godot_qa_toolkit.gutexec.cold as m\ndel m._seam_chain\n",
     f"private|{_SEE1831_COLD}|_seam_chain"),
    ("W6", "import godot_qa_toolkit.gutexec.cold\nmonkeypatch.setattr("
           "godot_qa_toolkit.gutexec.cold, '_seam_chain', f)\n",
     f"private|{_SEE1831_COLD}|_seam_chain"),
    ("W7", "import godot_qa_toolkit.gutexec.cold as m\n"
           "monkeypatch.delattr(m, '_seam_chain')\n",
     f"private|{_SEE1831_COLD}|_seam_chain"),
    ("W8", "from unittest.mock import patch\n"
           "import godot_qa_toolkit.gutexec.cold as m\n"
           "patch.object(m, '_seam_chain', f)\n",
     f"private|{_SEE1831_COLD}|_seam_chain"),
    ("W9", "from unittest.mock import patch\n\n"
           "@patch('godot_qa_toolkit.gutexec.cold._seam_chain')\n"
           "def t():\n    pass\n",
     f"private|{_SEE1831_COLD}|_seam_chain"),
    ("W10", "import unittest.mock\nunittest.mock.patch("
            "'godot_qa_toolkit.gutexec.cold._seam_chain')\n",
     f"private|{_SEE1831_COLD}|_seam_chain"),
    ("W11", "import godot_qa_toolkit.gutexec.cold as m\nmonkeypatch.setattr("
            "target=m, name='_seam_chain', value=f)\n",
     f"private|{_SEE1831_COLD}|_seam_chain"),
    ("W12", "import godot_qa_toolkit.gutexec.cold as m\nalias = m\n"
            "alias._seam_chain = f\n",
     f"private|{_SEE1831_COLD}|_seam_chain"),
    ("W13", "import godot_qa_toolkit.gutexec.cold as m\nfor x in (m,):\n"
            "    x._seam_chain = f\n",
     f"private|{_SEE1831_COLD}|_seam_chain"),
    ("W14", "import godot_qa_toolkit.gutexec.cold as m\ndef _p(mod):\n"
            "    mod._seam_chain = f\n\n\ndef probe():\n    _p(m)\n",
     f"private|{_SEE1831_COLD}|_seam_chain"),
    ("W16", "import godot_qa_toolkit.mutation.runner_batch as rb\n"
            "monkeypatch.setattr(rb, 'run_mutation', f)\n",
     "defined_public|godot_qa_toolkit.mutation.runner_batch|run_mutation"),
    ("W17", "import godot_qa_toolkit.mutation.runner_batch as rb\n"
            "rb.run_mutation = f\n",
     "defined_public|godot_qa_toolkit.mutation.runner_batch|run_mutation"),
    ("W18", "import godot_qa_toolkit.gherkin.addon as addon\n"
            "monkeypatch.setattr(addon, 'spawn_godot', f)\n",
     "reexported|godot_qa_toolkit.gherkin.addon|spawn_godot"),
    ("W19", "import godot_qa_toolkit.gutexec.cold as m\n"
            "def probe(name):\n    monkeypatch.setattr(m, name, f)\n",
     f"opaque|{_SEE1831_COLD}|(nonconst)"),
    ("W21", "from godot_qa_toolkit.complexity.gate import GateConfig\n"
            "c = GateConfig()\nc._opt = 1\n",
     "instance|godot_qa_toolkit.complexity.gate|_opt"),
    ("Wdecl", "SEAM_TARGETS = [\n"
              "    ('mutation_cold_gut', 'godot_qa_toolkit.gutexec.cold',"
              " '_seam_chain'),\n"
              "]\n",
     f"private|{_SEE1831_COLD}|_seam_chain"),
    ("Wdotchain", "import godot_qa_toolkit.gutexec.cold\n"
                  "godot_qa_toolkit.gutexec.cold._seam_chain = f\n",
     f"private|{_SEE1831_COLD}|_seam_chain"),
    ("W27", "import godot_qa_toolkit.gutexec.engine as eng\n"
            "monkeypatch.setattr(eng.GlobalGodotGate, '_acquire', f)\n",
     "private|godot_qa_toolkit.gutexec.engine|_acquire"),
    ("W28", "from importlib import import_module\n\n\ndef probe():\n"
            "    mod = import_module('godot_qa_toolkit.gutexec.cold')\n"
            "    mod._seam_chain = f\n",
     f"private|{_SEE1831_COLD}|_seam_chain"),
    ("W28b", "import importlib\n\n\ndef probe(monkeypatch):\n"
             "    mod = importlib.import_module("
             "'godot_qa_toolkit.mutation.runner_batch')\n"
             "    monkeypatch.setattr(mod, 'run_mutation', f)\n",
     "defined_public|godot_qa_toolkit.mutation.runner_batch|run_mutation"),
    ("W28c", "from importlib import import_module\n\n"
             "def probe(monkeypatch):\n"
             "    monkeypatch.setattr(import_module("
             "'godot_qa_toolkit.gutexec.cold'), '_seam_chain', f)\n",
     f"private|{_SEE1831_COLD}|_seam_chain"),
    ("W28d", "import sys\n\n\ndef probe(monkeypatch):\n"
             "    monkeypatch.setattr(sys.modules["
             "'godot_qa_toolkit.gutexec.cold'], '_seam_chain', f)\n",
     f"private|{_SEE1831_COLD}|_seam_chain"),
    ("W29", "import sys\n"
            "sys.modules['godot_qa_toolkit.gutexec.cold._seam_chain']"
            " = f\n",
     f"private|{_SEE1831_COLD}|_seam_chain"),
    ("W30", "import sys\n"
            "sys.modules['godot_qa_toolkit.gutexec.cold'] = f\n",
     f"module_replace|{_SEE1831_COLD}|(module)"),
    ("W31", "def probe():\n    mod = _get()\n    mod._seam_chain = f\n",
     "unattributed|(unresolved)|_seam_chain"),
    ("W32", "import godot_qa_toolkit.gutexec.cold as m\n"
            "def _p(*, mod):\n    mod._seam_chain = f\n\n\ndef probe():\n"
            "    _p(mod=m)\n",
     f"private|{_SEE1831_COLD}|_seam_chain"),
    ("W32b", "import godot_qa_toolkit.gutexec.cold as m\n"
             "def _p(mod):\n    mod._seam_chain = f\n\n\ndef probe():\n"
             "    _p(mod=m)\n",
     f"private|{_SEE1831_COLD}|_seam_chain"),
    ("W33", "from importlib import import_module as im\n\n\ndef probe():\n"
            "    mod = im('godot_qa_toolkit.gutexec.cold')\n"
            "    mod._seam_chain = f\n",
     f"private|{_SEE1831_COLD}|_seam_chain"),
    ("W34", "from importlib import import_module\n\n\ndef probe(\n"
            "        monkeypatch, mod_name):\n"
            "    mod = import_module(mod_name)\n"
            "    monkeypatch.setattr(mod, '_seam_chain', f)\n",
     "unattributed|(unresolved)|_seam_chain"),
    ("W35", "import sys\n\n\ndef probe(monkeypatch):\n"
            "    monkeypatch.setitem(sys.modules,\n"
            "                        'godot_qa_toolkit.gutexec.cold"
            "._seam_chain', f)\n",
     f"private|{_SEE1831_COLD}|_seam_chain"),
    ("W36", "import sys\n\n\ndef probe(monkeypatch):\n"
            "    monkeypatch.setitem(sys.modules,\n"
            "                        'godot_qa_toolkit.gutexec.cold', f)\n",
     f"module_replace|{_SEE1831_COLD}|(module)"),
    ("W37", "from unittest.mock import patch\nimport sys\n\n\n"
            "@patch.dict(sys.modules,\n"
            "            {'godot_qa_toolkit.gutexec.cold': f})\n"
            "def t():\n    pass\n",
     f"module_replace|{_SEE1831_COLD}|(module)"),
    ("W37b", "from unittest.mock import patch\nimport sys\n\n\n"
             "def t():\n    with patch.dict(sys.modules,\n"
             "            {'godot_qa_toolkit.gutexec.cold._seam_chain'"
             ": f}):\n        pass\n",
     f"private|{_SEE1831_COLD}|_seam_chain"),
    ("W38", "from unittest.mock import patch\n\n\n"
            "def t():\n    with patch.dict('sys.modules',\n"
            "            {'godot_qa_toolkit.gutexec.cold._seam_chain'"
            ": f}):\n        pass\n",
     f"private|{_SEE1831_COLD}|_seam_chain"),
    ("W39", "import sys\nsys.modules.update(\n"
            "    {'godot_qa_toolkit.gutexec.cold': f})\n",
     f"module_replace|{_SEE1831_COLD}|(module)"),
    ("W40", "import sys\ndel sys.modules["
            "'godot_qa_toolkit.gutexec.cold._seam_chain']\n",
     f"private|{_SEE1831_COLD}|_seam_chain"),
    ("W41", "import sys\n\n\ndef probe(k):\n    sys.modules[k] = f\n",
     "unattributed|(unresolved)|(nonconst)"),
    ("W42", "import sys as _sys\n"
            "_sys.modules['godot_qa_toolkit.gutexec.cold._seam_chain']"
            " = f\n",
     f"private|{_SEE1831_COLD}|_seam_chain"),
    ("W43", "from sys import modules\n"
            "modules['godot_qa_toolkit.gutexec.cold'] = f\n",
     f"module_replace|{_SEE1831_COLD}|(module)"),
    ("W44", "import sys\n\n\ndef probe():\n"
            "    m = sys.modules['godot_qa_toolkit.gutexec.cold']\n"
            "    m._seam_chain = f\n",
     f"private|{_SEE1831_COLD}|_seam_chain"),
    ("W45", "import sys as _sys\n\n\ndef probe(monkeypatch):\n"
            "    monkeypatch.setattr(\n"
            "        _sys.modules['godot_qa_toolkit.gutexec.cold'],\n"
            "        '_seam_chain', f)\n",
     f"private|{_SEE1831_COLD}|_seam_chain"),
    ("W46", "import godot_qa_toolkit.gutexec.cold as m\n"
            "import unittest.mock\n\n\ndef probe():\n"
            "    unittest.mock.patch.object(m, '_seam_chain').start()\n",
     f"private|{_SEE1831_COLD}|_seam_chain"),
    ("D7", "import godot_qa_toolkit.gutexec.cold as m\n\n\n"
           "class TestX:\n    def _p(self, *, mod):\n"
           "        mod._seam_chain = f\n\n"
           "    def test_x(self):\n        self._p(mod=m)\n",
     f"private|{_SEE1831_COLD}|_seam_chain"),
    ("D10", "import godot_qa_toolkit.gutexec.cold as m\n\n\n"
            "def _p(mod):\n    mod = m\n    mod._seam_chain = f\n\n\n"
            "def probe(x):\n    _p(x)\n",
     f"private|{_SEE1831_COLD}|_seam_chain"),
    ("C3", "class TC:\n    def _make(self):\n        return 1\n\n\n"
           "def probe(tc):\n    fake = tc._make()\n    fake._x = 1\n",
     "unattributed|(unresolved)|_x"),
    ("C9", "class FakeLeg:\n    @classmethod\n    def make(cls):\n"
           "        return cls()\n\n\ndef probe():\n"
           "    fake = FakeLeg.make()\n    fake._x = 1\n",
     "unattributed|(unresolved)|_x"),
    ("K10", "import godot_qa_toolkit.gutexec.cold as m\n\n\n"
            "def _p(mod):\n    mod._seam_chain = f\n\n\n"
            "def _q():\n    _p(m)\n\n\ndef probe():\n    _q()\n",
     f"private|{_SEE1831_COLD}|_seam_chain"),
    ("K11", "import godot_qa_toolkit.gutexec.cold as m\n\n\n"
            "def _p(monkeypatch, mod):\n"
            "    monkeypatch.setattr(mod, '_seam_chain', f)\n\n\n"
            "def probe(monkeypatch):\n    _p(monkeypatch, m)\n",
     f"private|{_SEE1831_COLD}|_seam_chain"),
    ("K12", "import godot_qa_toolkit.gherkin.addon as addon\n\n\n"
            "def probe():\n    other = addon\n    other.spawn_godot = f\n",
     "reexported|godot_qa_toolkit.gherkin.addon|spawn_godot"),
    ("P5", "import godot_qa_toolkit.gutexec.cold as m\n\n\n"
           "def probe():\n    _p(m)\n\n\ndef _p(mod):\n"
           "    mod._seam_chain = f\n",
     f"private|{_SEE1831_COLD}|_seam_chain"),
    ("P6", "import godot_qa_toolkit.gutexec.cold as m\n\n\n"
           "def _p(*, mod):\n    setattr(mod, '_seam_chain', f)\n\n\n"
           "def probe():\n    _p(mod=m)\n",
     f"private|{_SEE1831_COLD}|_seam_chain"),
    ("P7", "import godot_qa_toolkit.gutexec.cold as m\n\n\n"
           "def probe():\n    m._gut_extra_args: object = None\n",
     f"private|{_SEE1831_COLD}|_gut_extra_args"),
    ("P7b", "import godot_qa_toolkit.gutexec.cold as m\n\n\n"
            "def probe():\n    m._cold_face_argv += 1\n",
     f"private|{_SEE1831_COLD}|_cold_face_argv"),
    ("P9", "import godot_qa_toolkit.gutexec.cold as m\n"
           "import godot_qa_toolkit.gherkin.addon as addon\n\n\n"
           "def probe():\n    for mod in (m, addon):\n"
           "        mod._seam_chain = f\n",
     f"private|{_SEE1831_COLD}|_seam_chain"),
]

_SEE1831_W2832_WIDS = frozenset({
    "W28", "W28b", "W28c", "W28d", "W29", "W30", "W31", "W32", "W32b",
    "W33", "W34", "W35", "W36", "W37", "W37b", "W38", "W39", "W40",
    "W41", "W42", "W43", "W44", "W45", "W46",
    "D7", "D10", "C3", "C9", "K10", "K11", "K12",
    "P5", "P6", "P7", "P7b", "P9"})


def test_see1831_wtable_positive_hits(_see1831_src_cache):
    """W1–W19、W21：判定面必命中，档位/模块/符号逐行断言（交付口径
    第 13 条）。"""
    for wid, code, expect in _SEE1831_W_POS:
        tier, mod, sym = expect.split("|", 2)
        ev = _see1831_gate(textwrap.dedent(code))
        expect_key = f"{tier}|{_SEE1831_REL}|{mod}|{sym}"
        assert expect_key in ev, f"{wid}: 缺 {expect_key}，实得 {dict(ev)}"
        assert len(ev) == 1, f"{wid}: 多余事件 {dict(ev)}"


def test_see1831_wtable_zero_events(_see1831_src_cache):
    """W15/W20/W22/W23/W24：合法与边界写法零事件（含实例档的 self 与
    非经典型排除、不存在的私有名不判、标准库出口不判、只读不判）。"""
    zero_rows = [
        ("W15", "import godot_qa_toolkit.gutexec.cold as m\n"
                "def probe(m):\n    m._seam_chain = 1\n", None),
        ("W20", "import godot_qa_toolkit.gutexec.engine as eng\n"
                "monkeypatch.setattr(eng, 'spawn_godot', f)\n", None),
        ("W22a", "class TC:\n    def meth(self):\n        self._opt = 1\n",
         None),
        ("W22b", "from types import SimpleNamespace\nns = SimpleNamespace()\n"
                 "ns._opt = 1\n", None),
        ("W23", "import godot_qa_toolkit.gutexec.paths as paths\n"
                "monkeypatch.setattr(paths, 'subprocess', None)\n", None),
        ("W24a", "monkeypatch.setenv('FOO', '1')\n", None),
        ("W24b", "import godot_qa_toolkit.gutexec.cold as m\nd['_k'] = 1\n",
         None),
        ("W24c", "import godot_qa_toolkit.gutexec.cold as m\n"
                 "x = m._seam_chain\n", None),
        ("W24d", "import godot_qa_toolkit.gutexec.cold as m\n"
                 "monkeypatch.setattr(m, '_no_such_sym_zz999', 1)\n", None),
        ("Wdotchain-neg", "import godot_qa_toolkit.gutexec.cold\n"
                          "godot_qa_toolkit.gutexec.cold.run_once = f\n",
         None),
        ("W25", "import tests.unit.lint_rules_see1771 as lr\n"
                "monkeypatch.setattr(lr, '_CROSS_DOMAIN_BASELINE',"
                " injected)\n", None),
        ("W26a", "class FakeLeg:\n    pass\nfl = FakeLeg()\nfl._x = 1\n",
         None),
        ("W26b", "from unittest.mock import MagicMock\nmk = MagicMock()\n"
                 "mk._x = 1\n", None),
        ("W28-neg", "from importlib import import_module\n\n\ndef probe():\n"
                    "    mod = import_module('json')\n    mod._x = 1\n", None),
        ("W29-neg", "import sys\nsys.modules['json'] = f\n", None),
        ("W29-neg3", "import sys\nsys.modules["
                     "'godot_qa_toolkit.gutexec.cold._no_such_sym_zz999']"
                     " = f\n", None),
        ("W29-neg4", "import sys\nsys.modules["
                     "'godot_qa_toolkit.gutexec.cold.run_once'] = f\n", None),
        ("W47a", "from unittest.mock import patch\nimport sys\n\n\n"
                 "@patch.dict(sys.modules, {'json': f})\ndef t():\n"
                 "    pass\n", None),
        ("W47b", "import sys\nsys.modules.update({'json': f})\n", None),
        ("W47c", "import sys\ndel sys.modules['json']\n", None),
        ("W47d", "import sys\n\n\ndef probe(monkeypatch):\n"
                 "    monkeypatch.setitem(sys.modules, 'json', f)\n", None),
        ("W47e", "import sys\n\n\ndef probe(monkeypatch):\n"
                 "    monkeypatch.setitem(sys.modules,\n"
                 "                        'godot_qa_toolkit.gutexec.cold"
                 ".run_once', f)\n", None),
        ("W47f", "import sys as _sys\n_sys.modules['json'] = f\n", None),
        ("W47g", "import sys\n\n\ndef probe():\n"
                 "    m = sys.modules['json']\n    m._x = 1\n", None),
        ("W31-neg", "from unittest.mock import MagicMock\n\n\ndef probe():\n"
                    "    mk = MagicMock()\n    mk._x = 1\n", None),
        ("W31-neg2", "import godot_qa_toolkit.gutexec.cold as m\n\n\n"
                     "def _get():\n    return m\n\n\ndef probe():\n"
                     "    mod = _get()\n    mod.public_name = f\n", None),
        ("W32-neg", "import godot_qa_toolkit.gutexec.cold as m\n"
                    "def _p(*, mod):\n    mod._seam_chain = f\n", None),
    ]
    for wid, code, banned in zero_rows:
        ev = _see1831_gate(textwrap.dedent(code))
        if banned is None:
            assert not ev, f"{wid}: 应零事件，实得 {dict(ev)}"
        else:
            assert not any(k.startswith(banned + "|") for k in ev), \
                f"{wid}: 禁止档位被命中 {dict(ev)}"


def test_see1831_shared_cache_and_prefilter_equal(tmp_path, _see1831_src_cache):
    """每个必命中例经共享解析缓存与直接 ast.parse 逐项相等；预筛开与关
    结果相等（交付口径第 10 条）。"""
    fs = _see1831_src_files()
    for wid, code, _expect in _SEE1831_W_POS[:6]:
        code = textwrap.dedent(code)
        tmp = tmp_path / f"{wid.lower()}_probe.py"
        tmp.write_text(code, encoding="utf-8")
        via_cache = patch_gate_events(
            [(_SEE1831_REL, _SEE1831_CACHE.parse_file(tmp))], fs)
        via_direct = patch_gate_events(
            [(_SEE1831_REL, ast.parse(code))], fs)
        assert via_cache == via_direct, f"{wid}: 双路径不一致"
    tree = ast.parse(textwrap.dedent(_SEE1831_W_POS[0][1]))
    on = patch_gate_events([(_SEE1831_REL, tree)], fs)
    off = patch_gate_events([(_SEE1831_REL, tree)], fs, prefilter=False)
    assert on == off, "预筛开/关结果不一致"


def test_see1831_w2832_dual_path_and_prefilter(tmp_path, _see1831_src_cache):
    """W28–W32 及其同族变体逐行断言外的双路径覆盖：每个必命中例经共享
    解析缓存与直接 ast.parse 结果逐项相等；预筛开与关结果相等（交付口
    径第 10 条在新写法上的覆盖）。"""
    fs = _see1831_src_files()
    rows = [r for r in _SEE1831_W_POS if r[0] in _SEE1831_W2832_WIDS]
    assert len(rows) == len(_SEE1831_W2832_WIDS), "变体集合与表行一致"
    for wid, code, _expect in rows:
        code = textwrap.dedent(code)
        tmp = tmp_path / f"{wid.lower()}_probe.py"
        tmp.write_text(code, encoding="utf-8")
        via_cache = patch_gate_events(
            [(_SEE1831_REL, _SEE1831_CACHE.parse_file(tmp))], fs)
        via_direct = patch_gate_events(
            [(_SEE1831_REL, ast.parse(code))], fs)
        assert via_cache == via_direct, f"{wid}: 双路径不一致"
        tree = ast.parse(code)
        on = patch_gate_events([(_SEE1831_REL, tree)], fs)
        off = patch_gate_events([(_SEE1831_REL, tree)], fs, prefilter=False)
        assert on == off, f"{wid}: 预筛开/关结果不一致"


def test_see1831_baseline_state_machine_and_cap():
    """四向棘轮 + 总量硬顶 + 建议 base 值（交付口径第 3 条）；硬顶常量钉死
    2091 不改，基线总量不超过它且非空（随改写批收紧递减）。"""
    baseline = load_patch_baseline()
    assert baseline and _INITIAL_EVENT_CAP == 2091 and \
        0 < sum(baseline.values()) <= _INITIAL_EVENT_CAP, \
        "总量硬顶必须钉死 2091 且当前基线总量不超硬顶"
    key = f"private|{_SEE1831_REL}|{_SEE1831_COLD}|_seam_chain"
    ev = {key: 1}
    base = {key: 1, f"private|{_SEE1831_REL}|{_SEE1831_COLD}|_gone": 2}
    problems = baseline_problems(ev, base, 10)
    assert any("_gone" in p and "陈旧" in p for p in problems), problems
    problems = baseline_problems(ev, base, 10,
                                 narrow_entries=[{
                                     "file": _SEE1831_REL, "tier": "opaque",
                                     "cap": 2, "reason": "泛型 helper 复核"}])
    assert not any("_seam_chain" in p for p in problems), problems
    problems = baseline_problems({key: 2}, {key: 1}, 10)
    assert any("上升" in p and "收紧基线到 2" in p for p in problems)
    problems = baseline_problems(ev, {key: 3}, 10)
    assert any("下降未收紧" in p and "基线值改为 1" in p for p in problems)
    problems = baseline_problems(ev, {}, 10)
    assert any("已证明目标是 src，无登记通道" in p for p in problems), problems
    problems = baseline_problems(ev, {key: 1}, 0)
    assert any("总量硬顶" in p for p in problems)
    problems = baseline_problems(ev, {key: 9}, 5)
    assert any("超出总量硬顶" in p for p in problems)
    problems = baseline_problems({key: 9}, {key: 1}, 5)
    assert any("当前树总处数" in p and "超出总量硬顶" in p for p in problems)


def test_see1831_narrow_channel_validation():
    """窄复核通道两类原型用例（交付口径第 7 条）：泛型 helper 复核登记
    成功；已证明目标是 src 的逃逸尝试被拒。在库登记条目全部合法。"""
    assert narrow_review_problems(load_narrow_review()) == []
    ok = [{"file": _SEE1831_REL, "tier": "opaque", "cap": 3,
           "reason": "运行期拼名补丁器，调用点核查仍不可归属"}]
    assert narrow_review_problems(ok) == []
    escape = {"file": _SEE1831_REL, "tier": "private", "cap": 3,
              "reason": "试图把已证明 src 的私有档登记进来"}
    problems = narrow_review_problems([escape])
    assert any("没有登记通道" in p for p in problems), problems
    problems = narrow_review_problems([{"file": _SEE1831_REL,
                                        "tier": "opaque", "cap": 0,
                                        "reason": "上限必须正整数"}])
    assert any("正整数" in p for p in problems)
    # 按（文件, 档）合计处数判定（交付口径第 7 条补注）：同文件同档两键
    # 合计 ≤ 上限 → 放行；合计 > 上限 → 红（窄复核合计语义，杀 M16）。
    ev2 = {f"opaque|{_SEE1831_REL}|{_SEE1831_COLD}|_k1": 1,
           f"opaque|{_SEE1831_REL}|{_SEE1831_COLD}|_k2": 1}
    narrow2 = [{"file": _SEE1831_REL, "tier": "opaque", "cap": 2,
                "reason": "合计口径复核"}]
    problems = baseline_problems(ev2, {}, 10, narrow_entries=narrow2)
    assert problems == [], problems
    ev3 = dict(ev2)
    ev3[f"opaque|{_SEE1831_REL}|{_SEE1831_COLD}|_k3"] = 1
    problems = baseline_problems(ev3, {}, 10, narrow_entries=narrow2)
    assert any("超出窄复核登记上限 2" in p for p in problems), problems
    # 已证明是 src 的档：即使窄复核登记了该（文件, 档）也放不了行。
    ev = {f"private|{_SEE1831_REL}|{_SEE1831_COLD}|_seam_chain": 1}
    problems = baseline_problems(ev, {}, 10, narrow_entries=[escape])
    assert any("已证明目标是 src，无登记通道" in p for p in problems), \
        problems


def test_see1831_src_side_seam_rule():
    """src 侧小规则正反例（交付口径第 6 条）：登记接缝名被新模块按值导
    入未登记即红；基线内既有按值导入不红；陈旧条目红。"""
    engine = "src/godot_qa_toolkit/gutexec/engine.py"
    cold = "src/godot_qa_toolkit/gutexec/cold.py"
    newmod = "src/godot_qa_toolkit/gutexec/newmod_probe.py"
    files = [
        (engine, ast.parse("def spawn_godot():\n    pass\n\n\n"
                           "def run_godot():\n    pass\n")),
        (cold, ast.parse("def run_once():\n    pass\n")),
        (newmod, ast.parse("from godot_qa_toolkit.gutexec.engine import "
                           "spawn_godot\n")),
    ]
    base = {f"{cold}|{cold}|run_once": 1,
            f"godot_qa_toolkit.gutexec.runner_x|{engine}|spawn_godot": 1}
    problems = src_seam_import_offenders(files_s=files, baseline=base)
    assert any("newmod_probe" in p and "spawn_godot" in p
               and "未登记" in p for p in problems), problems
    assert any("runner_x" in p and "陈旧" in p for p in problems), problems
    assert any("run_once" in p and "陈旧" in p for p in problems), problems
    problems = src_seam_import_offenders(files_s=files, baseline={})
    assert any("newmod_probe" in p and "spawn_godot" in p for p in problems), \
        problems
    assert load_src_seam_baseline()


def test_see1831_conservation_and_clearance_scripts(_see1831_src_cache):
    """守恒与清零两脚本（判定函数由自检直接调用，交付口径第 5 条）：迁
    移对配上通过；未配对新键红；聚合上升红；补丁减少不算失败；清零谓词
    交集空/非空、键换宿主仍被计入。"""
    import importlib.util as _ilu
    from pathlib import Path as _RootPath

    root = _RootPath(__file__).parents[2]
    _spec = _ilu.spec_from_file_location(
        "see1831_conservation_check_script",
        root / "tools/lint/see1831_conservation_check.py")
    cons = _ilu.module_from_spec(_spec)
    _spec.loader.exec_module(cons)
    _spec2 = _ilu.spec_from_file_location(
        "see1831_clearance_check_script",
        root / "tools/lint/see1831_clearance_check.py")
    clr = _ilu.module_from_spec(_spec2)
    _spec2.loader.exec_module(clr)
    before_key = ("private|tests/unit/a.py"
                  "|godot_qa_toolkit.mutation.runner|_s")
    before = {before_key: 2}
    moved = [{"from": before_key,
              "to": "private|tests/unit/b.py|godot_qa_toolkit.mutation.runner|_s",
              "count": 2}]
    assert cons.conservation_problems(before, {moved[0]["to"]: 2}, moved) == []
    problems = cons.conservation_problems(
        before, {moved[0]["to"]: 2, "private|tests/unit/c.py|X|_t": 1}, moved)
    assert any("未配对的新键" in p for p in problems), problems
    problems = cons.conservation_problems(
        before, {before_key: 4}, [])
    assert any("聚合上升" in p for p in problems), problems
    assert cons.conservation_problems(before, {}, []) == [], \
        "补丁减少不算失败"
    names = set(load_zero_scope_names()["names"])
    assert names, "冻结原始定义名集合非空"
    bearers = bearer_modules(files_s=_see1831_src_files(),
                             origin_names=names)
    assert bearers, "当前树存在承接模块"
    hit_ev = {f"private|tests/unit/p.py|godot_qa_toolkit.mutation.runner_batch"
              f"|_run_single_mutant": 2}
    scope = clearance_scope(hit_ev, names, bearers)
    assert len(scope) == 1, scope
    miss_ev = {f"private|tests/unit/p.py|godot_qa_toolkit.mutation.runner_batch"
               f"|_not_an_origin_name": 2}
    assert clearance_scope(miss_ev, names, bearers) == {}
    # 键换宿主（承接模块之间）仍被计入清零范围（动态闭包，不绑模块名）。
    host_ev = {f"reexported|tests/unit/p.py|godot_qa_toolkit.mutation.runner"
               f"|run_mutation": 1}
    assert len(clearance_scope(host_ev, names, bearers)) == 1
    rep = clr.clearance_report()
    assert rep["remaining_keys"] == 0, "第④批清零完成后起点范围必须为空"
    for k in rep["remaining"]:
        assert k.split("|", 3)[3] in names, k


def test_see1831_real_tree_gate_green(_see1831_src_cache):
    """真实树正门 + 扫描域在场守卫 + 门输出为空（§SPEC-007 判据语义）。"""
    files = _see1773_tests_files()
    assert len(files) >= 600, "扫描域在场守卫"
    events = patch_gate_events(files)
    assert events, "扫描域失效：真实树零补丁事件"
    baseline = load_patch_baseline()
    missing = sorted(set(baseline) - set(events))[:8]
    extra = sorted(set(events) - set(baseline))[:8]
    assert set(events) == set(baseline), (
        f"真实树事件与门首基线不一致：基线缺于树 {missing}；树上多出 {extra}")
    assert patch_gate_offenders(files) == [], "真实树门必须为绿"
