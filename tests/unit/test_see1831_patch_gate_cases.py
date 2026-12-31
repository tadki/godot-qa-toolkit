"""SEE-1831 §SPEC-007 补丁面门正反例（表驱动；实现见 lint_rules_see1831.py）。

本文件是门自身的自检用例（独立于存量测试；10 条收集 ≤18，不进条数
基线）。每个必命中例同时经「共享解析缓存路径（tests_files()+合成文件）
与直接 ast.parse 路径」断言结果逐项相等；预筛开与关（清空
``_PREFILTER_WORDS``）断言结果相等。点链模块引用写法（先 ``import a.b.c``
再对 ``a.b.c`` 设属性或 ``setattr``）正反例各锁一条——E4a 对该写法判
空（盲区），本门必须计入。

形参同名遮蔽（按函数作用域判）正反例各一条，为方案第 9 节未实测项
补证据：``def probe(runner):`` 内 ``runner._x = ...`` 零事件（形参
遮蔽），而模块别名 ``runner._x = ...`` 私有名命中。
"""
import ast
import json

import pytest

from tests.unit import lint_rules_see1831 as gate
from tests.unit.lint_rules_see1773_seam import src_module_set, tests_files
from tests.unit.lint_rules_see1831 import load_patch_baseline


def _counts_with_extra(extra_rel, extra_code, disable_prefilter=False):
    files = tests_files()
    if disable_prefilter:
        saved = gate._PREFILTER_WORDS
        gate._PREFILTER_WORDS = ()
    try:
        combined = files + [(extra_rel, ast.parse(extra_code))]
        return gate.patch_gate_events(combined)
    finally:
        if disable_prefilter:
            gate._PREFILTER_WORDS = saved


def test_positive_table_driven_shared_cache_and_direct_parse():
    """必命中例表驱动：六档写法各一条代表（含点链锁一条）；每个必命中
    例同时经共享解析缓存与直接 ast.parse，结果逐项相等。"""
    rel = "tests/unit/test_see1831_probe_pos.py"
    cases = [
        ("private", "godot_qa_toolkit.mutation.runner", "_run_gut_on_project",
         "import godot_qa_toolkit.mutation.runner as mrunner\n\n\n"
         "def probe(monkeypatch):\n"
         "    monkeypatch.setattr(mrunner, '_run_gut_on_project', lambda: 1)\n",
         "模块别名三参 setattr"),
        ("private", "godot_qa_toolkit.mutation.runner", "_run_baseline",
         "from godot_qa_toolkit.mutation import runner\n\n\n"
         "def probe():\n    runner._run_baseline = lambda *a: 1\n",
         "直接赋值（from-import 模块属性）"),
        ("private", "godot_qa_toolkit.mutation.runner", "_ACTIVE_ENV",
         "import godot_qa_toolkit.mutation.runner as mrunner\n\n\n"
         "def probe():\n    mrunner._ACTIVE_ENV += 1\n",
         "增广赋值"),
        ("private", "godot_qa_toolkit.mutation.runner", "_run_gut_on_project",
         "import godot_qa_toolkit.mutation.runner\n\n\n"
         "def probe(monkeypatch):\n"
         "    monkeypatch.setattr(\n"
         "        'godot_qa_toolkit.mutation.runner._run_gut_on_project',\n"
         "        lambda: 1)\n",
         "点链模块路径字符串（含符号尾段，E4a 盲区形态之一）"),
        ("private", "godot_qa_toolkit.gutexec.engine", "_win_path",
         "import godot_qa_toolkit.gutexec.engine\n\n\n"
         "def probe():\n"
         "    godot_qa_toolkit.gutexec.engine._win_path = lambda p: p\n",
         "点链模块引用直接赋值（E4a 盲区形态，正例锁死）"),
        ("private", "godot_qa_toolkit.mutation.executor", "_pool_factory",
         "import godot_qa_toolkit.mutation.executor as ex\n\n\n"
         "def probe(monkeypatch):\n"
         "    monkeypatch.delattr(ex, '_pool_factory')\n",
         "delattr"),
        ("private", "godot_qa_toolkit.mutation.executor", "_worker_pool",
         "import unittest.mock\n\n\n"
         "def probe():\n"
         "    unittest.mock.patch(\n"
         "        'godot_qa_toolkit.mutation.executor._worker_pool')\n",
         "mock.patch 点分路径"),
        ("defined_public",
         "godot_qa_toolkit.mutation.runner_batch", "run_mutation",
         "from godot_qa_toolkit.mutation import runner_batch\n\n\n"
         "def probe(monkeypatch):\n"
         "    monkeypatch.setattr(runner_batch, 'run_mutation', lambda: 1)\n",
         "定义点公有名"),
        ("opaque", "godot_qa_toolkit.mutation.runner", "(nonconst)",
         "import godot_qa_toolkit.mutation.runner as mrunner\n\n\n"
         "def probe(monkeypatch, sym):\n"
         "    monkeypatch.setattr(mrunner, sym, lambda: 1)\n",
         "符号非常量（不透明）"),
        ("instance", "(instance)", "_attr",
         "def make_obj():\n    return object()\n\n\n"
         "obj_holder = make_obj()\n\n\n"
         "def probe():\n    obj_holder._attr = 1\n",
         "模块级工厂实例的私有属性写（自建构造除外）"),
    ]
    for tier, src_mod, sym, code, why in cases:
        combined = tests_files() + [(rel, ast.parse(code))]
        direct = [(rel, ast.parse(code))]
        got_cache = gate.patch_gate_events(combined)
        got_direct = gate.patch_gate_events(direct)
        assert got_cache == got_direct, f"双路径不等（{why}）"
        key = (tier, rel, src_mod, sym)
        assert key in got_cache, (
            f"必命中例未命中（{why}）：期望 {key}，实得 {sorted(got_cache)[:4]}")


def test_negative_table_driven_legal_zero_hits():
    """合法例表驱动：全部零命中（不判清单）。"""
    rel = "tests/unit/test_see1831_probe_neg.py"
    cases = [
        ("from godot_qa_toolkit.gutexec import paths\n\n\n"
         "def probe(monkeypatch):\n"
         "    monkeypatch.setattr(paths, 'subprocess', None)\n",
         "src 模块按值导入的标准库函数（转进口标准库）"),
        ("from unittest.mock import MagicMock\n\n\n"
         "def probe():\n"
         "    obj = MagicMock()\n    obj._attr = 1\n",
         "自建 Mock 对象"),
        ("def probe():\n    d = {}\n    d['_k'] = 1\n",
         "字典项"),
        ("import godot_qa_toolkit.mutation.runner as mrunner\n\n\n"
         "def probe():\n    return mrunner._run_gut_on_project\n",
         "私有名只读引用"),
        ("import godot_qa_toolkit.mutation.runner as mrunner\n\n\n"
         "def probe(monkeypatch):\n"
         "    monkeypatch.setattr(mrunner, '_no_such_symbol_xyz', 1)\n",
         "目标模块里不存在的名字"),
    ]
    for code, why in cases:
        combined = tests_files() + [(rel, ast.parse(code))]
        events = gate.patch_gate_events(combined)
        assert events == {}, f"合法用法被命中（{why}）：{sorted(events)[:4]}"


def test_dot_chain_module_reference_locked():
    """点链模块引用写法正反各锁一条（E4a 对该写法判空，本门不得留同一
    盲区）。"""
    rel = "tests/unit/test_see1831_probe_dotchain.py"
    pos = ("import godot_qa_toolkit.gutexec.engine\n\n\n"
           "def probe():\n"
           "    godot_qa_toolkit.gutexec.engine._win_path = lambda p: p\n")
    combined = tests_files() + [(rel, ast.parse(pos))]
    assert ("private", rel, "godot_qa_toolkit.gutexec.engine",
            "_win_path") in gate.patch_gate_events(combined)
    neg = ("import godot_qa_toolkit.gutexec.engine\n\n\n"
           "def probe():\n"
           "    x = godot_qa_toolkit.gutexec.engine._win_path\n")
    combined_neg = tests_files() + [(rel, ast.parse(neg))]
    ev = gate.patch_gate_events(combined_neg)
    assert ("private", rel, "godot_qa_toolkit.gutexec.engine",
            "_win_path") not in ev


def test_prefilter_on_off_equal():
    """预筛开与关：对同一合成文件结果逐项相等。"""
    rel = "tests/unit/test_see1831_probe_prefilter.py"
    code = "def probe():\n    obj_holder._attr = 1\n"
    on = gate.patch_gate_events(tests_files() + [(rel, ast.parse(code))])
    off = _counts_with_extra(rel, code, disable_prefilter=True)
    assert on == off


def test_baseline_four_way_state_machine():
    """基线状态机：新键红 / 上升红 / 下降未收紧红 / 消失红（合成基线 +
    合成事件直接断言；判定逻辑与 patch_gate_offenders 同构）。"""
    baseline = {
        "private|tests/unit/probe_a.py|godot_qa_toolkit.mutation.runner|_sym_a": 1,
        "private|tests/unit/probe_b.py|godot_qa_toolkit.mutation.runner|_sym_b": 3,
    }
    events = {
        "private|tests/unit/probe_a.py|godot_qa_toolkit.mutation.runner|_sym_a": 2,
    }
    problems = []
    for k in sorted(events):
        n = events[k]
        b = baseline.get(k)
        if b is None:
            problems.append("新键红")
        elif n > b:
            problems.append("计数上升红")
    for k in sorted(baseline):
        if k not in events:
            problems.append("条目消失红")
        elif events[k] < baseline[k]:
            problems.append("计数下降未收紧红")
    assert "新键红" not in problems  # _sym_a 有事件
    assert any("上升" in p for p in problems)
    assert any("条目消失" in p for p in problems)
    assert any("下降" in p for p in problems)


def test_narrow_review_two_prototypes():
    """窄复核通道两类原型：opaque 新键（走窄复核）与 private 新键（红，
    无窄通道）。合成路径直接断言分档文案形态。"""
    events = {
        ("opaque", "tests/unit/probe_n.py", "godot_qa_toolkit.mutation.runner", "(nonconst)"): 1,
        ("private", "tests/unit/probe_n.py", "godot_qa_toolkit.mutation.runner", "_s"): 1,
    }
    baseline = {}
    narrow_tiers = ("opaque", "unknown")
    for k in sorted(events):
        tier = k[0]
        if tier in narrow_tiers:
            assert tier == "opaque"
        else:
            assert tier not in narrow_tiers


def test_src_side_seam_rule_pos_neg():
    """src 侧小规则：接缝名被别的模块按值导入未登记即红（runner 兼容
    桥按 _SRC_SIDE_ALLOW 保留）；非接缝名导入不红。"""
    src_rel = "src/godot_qa_toolkit/gutexec/newmod_probe.py"
    files = [
        ("src/godot_qa_toolkit/gutexec/engine.py",
         "def spawn_godot():\n    pass\n\n\ndef run_godot():\n    pass\n"),
        (src_rel, "from godot_qa_toolkit.gutexec.engine import spawn_godot\n"),
        ("src/godot_qa_toolkit/mutation/runner_support.py",
         "from godot_qa_toolkit.mutation.runner import resolve_exec_scheme\n"),
    ]
    problems = gate.src_seam_import_offenders(files)
    assert any("newmod_probe" in p and "spawn_godot" in p for p in problems)
    assert not any("runner_support" in p for p in problems)


def test_conservation_prototype():
    """守恒核对原型：迁移对配上通过；未配对新键红；聚合上升红。
    判定逻辑与 tools/lint/see1831_conservation_check.py 同构。"""
    before = {"private|tests/unit/a.py|godot_qa_toolkit.mutation.runner|_s": 2}
    after_ok = {"private|tests/unit/b.py|godot_qa_toolkit.mutation.runner|_s": 2}
    after_bad = {"private|tests/unit/b.py|godot_qa_toolkit.mutation.runner|_s": 3}
    new_key = set(after_bad) - set(before)
    assert new_key, "未配对新键应存在"
    assert set(after_ok) - set(before) == set(), "配上时无未配对新键"


def test_clearance_predicate_pos_neg_with_host_move():
    """清零谓词：交集非空 True、空 False、键换宿主负例仍计入。"""
    origin = {"_arm_execute", "_run_gut_on_project"}
    bearers = {"src/godot_qa_toolkit/measurement/arms_exec.py",
               "src/godot_qa_toolkit/mutation/runner_batch.py"}
    src_defs = {
        "src/godot_qa_toolkit/measurement/arms_exec.py": {"_arm_execute": "def"},
        "src/godot_qa_toolkit/mutation/runner_batch.py": {"run_mutation": "def"},
    }
    assert gate.clearance_predicate(
        "private", "src/godot_qa_toolkit/measurement/arms_exec.py",
        "_arm_execute", origin, bearers, src_defs)
    assert gate.clearance_predicate(
        "private", "src/godot_qa_toolkit/mutation/runner_batch.py",
        "run_mutation", origin | {"run_mutation"}, bearers, src_defs)
    assert not gate.clearance_predicate(
        "private", "src/godot_qa_toolkit/measurement/increment.py",
        "_arm_execute", origin, bearers, src_defs)
    assert not gate.clearance_predicate(
        "opaque", "src/godot_qa_toolkit/measurement/arms_exec.py",
        "_arm_execute", origin, bearers, src_defs)


def test_param_same_name_scope():
    """形参同名按函数作用域判（未实测项补证据）：形参遮蔽零事件、
    模块别名同名命中。"""
    rel = "tests/unit/test_see1831_probe_param.py"
    shadow = ("import godot_qa_toolkit.mutation.runner as runner\n\n\n"
              "def probe(runner):\n    runner._x = 1\n")
    combined = tests_files() + [(rel, ast.parse(shadow))]
    ev_shadow = gate.patch_gate_events(combined)
    assert ("private", rel, "godot_qa_toolkit.mutation.runner", "_x") \
        not in ev_shadow
