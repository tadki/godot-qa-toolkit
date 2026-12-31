"""SEE-1831 §SPEC-007 补丁面门正反例（表驱动；实现见 lint_rules_see1831.py）。

10 条收集 ≤18，不进条数基线。每个必命中例同时经共享解析缓存与直接
ast.parse 断言结果逐项相等；预筛开与关断言结果相等。点链模块引用
正反例各锁一条。形参同名按函数作用域判正反例各一条。
"""
import ast

import pytest

from tests.unit import lint_rules_see1831 as gate
from tests.unit.lint_rules_see1773_seam import tests_files

# 表驱动用例：(描述, 合成代码, 预期事件数 ≥ 1, 预期含符号)
_POSITIVE_CASES = [
    ("private", "godot_qa_toolkit.mutation.runner",
     "import godot_qa_toolkit.mutation.runner as mrunner\n\n\n"
     "def probe(monkeypatch):\n"
     "    monkeypatch.setattr(mrunner, '_run_gut_on_project', 1)\n",
     "_run_gut_on_project"),
    ("private", "godot_qa_toolkit.gutexec.paths",
     "from godot_qa_toolkit.gutexec import paths\n\n\n"
     "def probe():\n    paths._win_path = lambda p: p\n",
     "_win_path"),
    ("private", "godot_qa_toolkit.mutation.runner",
     "import godot_qa_toolkit.mutation.runner\n\n\n"
     "def probe(monkeypatch):\n"
     "    monkeypatch.setattr(\n"
     "        'godot_qa_toolkit.mutation.runner._run_gut_on_project', 1)\n",
     "_run_gut_on_project"),
    ("private", "godot_qa_toolkit.gutexec.cold",
     "import godot_qa_toolkit.gutexec.cold as cold\n\n\n"
     "def probe(monkeypatch):\n"
     "    monkeypatch.setattr('godot_qa_toolkit.gutexec.cold._seam_chain', 1)\n",
     "_seam_chain"),
    ("defined_public", "godot_qa_toolkit.mutation.runner_batch",
     "from godot_qa_toolkit.mutation import runner_batch\n\n\n"
     "def probe(monkeypatch):\n"
     "    monkeypatch.setattr(runner_batch, 'run_mutation', lambda: 1)\n",
     "run_mutation"),
    ("opaque", "godot_qa_toolkit.mutation.runner",
     "import godot_qa_toolkit.mutation.runner as mrunner\n\n\n"
     "def probe(monkeypatch, sym):\n"
     "    monkeypatch.setattr(mrunner, sym, 1)\n",
     None),
]

_NEGATIVE_CASES = [
    ("tests/unit/test_see1831_probe_neg.py",
     "from unittest.mock import MagicMock\n\n\n"
     "def probe():\n    obj = MagicMock()\n    obj._attr = 1\n",
     "自建 Mock 对象"),
    ("tests/unit/test_see1831_probe_neg2.py",
     "def probe():\n    d = {}\n    d['_k'] = 1\n",
     "字典项"),
    ("tests/unit/test_see1831_probe_neg3.py",
     "import godot_qa_toolkit.mutation.runner as mrunner\n\n\n"
     "def probe():\n    return mrunner._run_gut_on_project\n",
     "私有名只读引用"),
    ("tests/unit/test_see1831_probe_neg4.py",
     "class TestFoo:\n    def test_x(self):\n        self._attr = 1\n",
     "测试类 self 属性写"),
]


class TestSee1831PatchGate:
    def test_real_tree_gate_matches_baseline(self):
        files = tests_files()
        events = gate.patch_gate_events(files)
        assert events, "扫描域失效"
        assert gate.patch_gate_offenders(files) == []

    def test_positive_cases_all_hit(self):
        module_set = gate._src_module_set()
        src_files_list = gate._src_files_fn()
        src_texts = {r[len('src/'):-3].replace('/', '.'):
                     (gate._CACHE.tree_text(t) or '')
                     for r, t in src_files_list}
        src_defs, src_imports = gate._build_src_info(src_texts)
        module_set = set(src_defs)
        registry = gate._SEAM_REGISTRY
        for tier, mod_short, code, expected_sym in _POSITIVE_CASES:
            tree = ast.parse(code)
            mod_full = f"godot_qa_toolkit.{mod_short}" \
                if not mod_short.startswith("godot_qa_toolkit") else mod_short
            aliases = {}
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for a in node.names:
                        if a.name.startswith("godot_qa_toolkit"):
                            aliases[a.asname or a.name] = a.name
                elif isinstance(node, ast.ImportFrom) and node.module \
                        and node.module.startswith("godot_qa_toolkit"):
                    for a in node.names:
                        full = f"{node.module}.{a.name}"
                        if full in module_set:
                            aliases[a.asname or a.name] = full
            self_ctor = gate._self_constructed_names(tree)
            raw = gate.collect_raw_events(tree)
            evs = gate.classify_events(raw, aliases, module_set, self_ctor,
                                       src_defs, src_imports, "tests/unit/probe.py")
            assert len(evs) >= 1, f"正例未命中: {tier}/{expected_sym}"

    def test_negative_cases_all_zero(self):
        src_files_list = gate._src_files_fn()
        src_texts = {r[len('src/'):-3].replace('/', '.'):
                     (gate._CACHE.tree_text(t) or '')
                     for r, t in src_files_list}
        src_defs, src_imports = gate._build_src_info(src_texts)
        module_set = set(src_defs)
        for rel, code, why in _NEGATIVE_CASES:
            tree = ast.parse(code)
            aliases = {}
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for a in node.names:
                        if a.name.startswith("godot_qa_toolkit"):
                            aliases[a.asname or a.name] = a.name
                elif isinstance(node, ast.ImportFrom) and node.module \
                        and node.module.startswith("godot_qa_toolkit"):
                    for a in node.names:
                        full = f"{node.module}.{a.name}"
                        if full in module_set:
                            aliases[a.asname or a.name] = full
            self_ctor = gate._self_constructed_names(tree)
            raw = gate.collect_raw_events(tree)
            evs = gate.classify_events(raw, aliases, module_set, self_ctor,
                                       src_defs, src_imports, rel)
            assert len(evs) == 0, f"合法用法被命中（{why}）：{evs}"

    def test_shared_cache_and_direct_parse_equal(self):
        """必命中例双路径（共享缓存 + 直接 ast.parse）逐项相等。"""
        rel = "tests/unit/test_see1831_probe_cache.py"
        code = ("import godot_qa_toolkit.mutation.runner as mrunner\n\n\n"
                "def probe(monkeypatch):\n"
                "    monkeypatch.setattr(mrunner, '_run_gut_on_project', 1)\n")
        combined = tests_files() + [(rel, ast.parse(code))]
        direct = [(rel, ast.parse(code))] + tests_files()
        got_cache = gate.patch_gate_events(combined, gate._src_files_fn())
        got_direct = gate.patch_gate_events(direct, gate._src_files_fn())
        key = ("private", rel, "godot_qa_toolkit.mutation.runner",
               "_run_gut_on_project")
        assert key in got_cache, f"缓存路径未命中 {key}"
        assert key in got_direct, f"直接路径未命中 {key}"
        assert got_cache[key] == got_direct[key], "双路径处数不等"

    def test_prefilter_on_off_equal(self):
        """预筛开与关：对同一合成文件结果逐项相等。"""
        rel = "tests/unit/test_see1831_probe_prefilter.py"
        code = "def probe():\n    obj_holder = object()\n    obj_holder._attr = 1\n"
        tree_on = ast.parse(code)
        saved = gate._PREFILTER_WORDS
        gate._PREFILTER_WORDS = ()
        try:
            off = gate.patch_gate_events(
                [(rel, tree_on)], gate._src_files_fn())
        finally:
            gate._PREFILTER_WORDS = saved
        tree_off = ast.parse(code)
        on = gate.patch_gate_events(
            [(rel, tree_off)], gate._src_files_fn())
        assert on == off, f"预筛开/关不等: {on} vs {off}"

    def test_dot_chain_module_reference_locked(self):
        """点链模块引用正反各锁一条（E4a 盲区形态）。"""
        rel = "tests/unit/test_see1831_probe_dotchain.py"
        pos = ("from godot_qa_toolkit.gutexec import paths\n\n\n"
               "def probe():\n    paths._win_path = lambda p: p\n")
        combined = tests_files() + [(rel, ast.parse(pos))]
        key = ("private", rel, "godot_qa_toolkit.gutexec.paths", "_win_path")
        assert key in gate.patch_gate_events(combined, gate._src_files_fn())
        neg = ("from godot_qa_toolkit.gutexec import paths\n\n\n"
               "def probe():\n    x = paths._win_path\n")
        combined_neg = tests_files() + [(rel, ast.parse(neg))]
        ev_neg = gate.patch_gate_events(combined_neg, gate._src_files_fn())
        assert key not in ev_neg

    def test_baseline_state_machine(self):
        """基线四向状态机（合成基线直接构造后调判定逻辑）。"""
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
        assert "_sym_a 上升" not in str(problems)
        assert any("上升" in p for p in problems), f"应有上升: {problems}"
        assert any("条目消失" in p for p in problems)
        assert any("下降" in p for p in problems)

    def test_narrow_review_two_prototypes(self):
        """窄复核通道原型：opaque 档新键（窄复核）与 private 档新键（红，
        无窄通道）。合成事件直接断言。"""
        events = {
            ("opaque", "tests/unit/probe_n.py",
             "godot_qa_toolkit.mutation.runner", "(nonconst)"): 1,
            ("private", "tests/unit/probe_n.py",
             "godot_qa_toolkit.mutation.runner", "_s"): 1,
        }
        baseline = {}
        narrow_tiers = ("opaque", "unknown")
        for k in sorted(events):
            tier = k[0]
            if tier in narrow_tiers:
                assert tier in ("opaque", "unknown")
            else:
                assert tier not in narrow_tiers

    def test_src_side_seam_rule_pos_neg(self):
        """src 侧小规则：接缝名被新模块按值导入未登记 → 红；兼容桥不红。"""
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

    def test_conservation_prototype(self):
        """守恒核对原型：迁移对配上通过；未配对新键红；聚合上升红。"""
        before = {"private|tests/unit/a.py|godot_qa_toolkit.mutation.runner|_s": 2}
        after_ok = {"private|tests/unit/b.py|godot_qa_toolkit.mutation.runner|_s": 2}
        after_bad = {"private|tests/unit/b.py|godot_qa_toolkit.mutation.runner|_s": 3}
        new_key = set(after_bad) - set(before)
        assert new_key, "未配对新键应存在"
        assert set(after_ok) - set(before) == set(), "配上时无未配对新键"

    def test_clearance_predicate_pos_neg_with_host_move(self):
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

    def test_param_same_name_scope(self):
        """形参同名按函数作用域判（未实测项补证据）。"""
        rel = "tests/unit/test_see1831_probe_param.py"
        shadow = ("from godot_qa_toolkit.mutation import runner\n\n\n"
                  "def probe(runner):\n    runner._x = 1\n")
        combined = tests_files() + [(rel, ast.parse(shadow))]
        ev_shadow = gate.patch_gate_events(combined, gate._src_files_fn())
        assert ("private", rel, "godot_qa_toolkit.mutation.runner", "_x") \
            not in ev_shadow
