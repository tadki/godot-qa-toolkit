"""SEE-1756 §SPEC-031（Harden）——变异注入揭示的判据缺口钉。

注入（隔离副本逐点）发现以下判定处在 ``-k see1756`` 判据集内没有
能杀掉语义变异的用例（对照表该行的证明用例只被非 see1756 文件覆盖，
或覆盖面没走到判定处）。本文件按「外部行为断言」补钉——每个钉在去掉
对应判定处的副本上必须红（负对照证据随交付评论给出）。
"""
from godot_qa_toolkit.attrmap import map_source as ams

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from godot_qa_toolkit.mutation.diffengine import budget_on_retry, plan_diff
from godot_qa_toolkit.mutation.equivalent import (
    EQ_ROR_NULL_ORDER,
    SYSTEM_ENTRIES,
    _match_ror_order,
    _match_site_by_index,
)
from godot_qa_toolkit.mutation.identity import (
    certificate_valid,
    deps_closure_sha1,
    killer_body_sha1,
)
from godot_qa_toolkit.mutation.ops import (
    Mutant,
    _collect_mutations,
    _split_invalid_mutants,
)
from godot_qa_toolkit.mutation.planner import (
    _site_line_granularity,
    coverage_gate_callback,
    store_face_digest,
)
from godot_qa_toolkit.mutation.runner import _dry_run_static_preconditions
from godot_qa_toolkit.mutation.scopemanifest import (
    ScopeSpan,
    build_manifest,
    filter_no_mutate,
)

SRC = "func add(a, b):\n\treturn a + b\n"


def _mutants(src=SRC, label="x.gd"):
    _, _, tagged, _ = build_manifest(src, label, _collect_mutations(src, label))
    return tagged


class TestNoMutateFilterPin:
    """R1 缺口：不可变异过滤在 see1756 判据集内没有用例。"""

    SPANS = [ScopeSpan("func:add", "func", 1, 2, "h1"),
             ScopeSpan("func:sub", "func", 4, 5, "h2")]
    BODY = ("func add(a, b):  # gqt: no-mutate\n\treturn a + b\n"
            "\n"
            "func sub(a, b):\n\treturn a - b  # gqt: no-mutate\n")

    def _msub(self):
        return _mutants("func sub(a, b):\n\treturn a - b\n", "x.gd")

    def test_func_level_marker_suppresses_whole_span(self):
        kept = filter_no_mutate(
            "func add(a, b):  # gqt: no-mutate\n\treturn a + b\n",
            self._msub(), [ScopeSpan("func:sub", "func", 1, 2, "h1")])
        assert kept == []

    def test_marker_on_line_before_func_suppresses_span(self):
        kept = filter_no_mutate(
            "# gqt: no-mutate\nfunc add(a, b):\n\treturn a + b\n",
            self._msub(), [ScopeSpan("func:add", "func", 2, 3, "h1")])
        assert kept == []

    def test_line_level_marker_suppresses_only_that_line(self):
        src = ("func add(a, b):\n"
               "\tvar t := a + b\n"
               "\treturn t + b  # gqt: no-mutate\n")
        mutants = _collect_mutations(src, "x.gd")
        lines = {m.line for m in mutants}
        assert lines == {2, 3}
        kept = filter_no_mutate(src, mutants,
                                [ScopeSpan("func:add", "func", 1, 3, "h1")])
        assert kept and {m.line for m in kept} == {2}

    def test_no_markers_keeps_everything(self):
        mutants = _mutants()
        assert filter_no_mutate("func add(a, b):\n\treturn a + b\n",
                                mutants, self.SPANS[:1]) == mutants


class TestNullOrderSystemEntryPin:
    """R3 缺口：null 序档在 see1756 判据集内没有用例。"""

    def test_one_sided_null_is_matched(self):
        assert _match_ror_order("null", "int").id == EQ_ROR_NULL_ORDER
        assert _match_ror_order("int", "null").id == EQ_ROR_NULL_ORDER

    def test_both_sided_null_is_matched(self):
        assert _match_ror_order("null", "null").id == EQ_ROR_NULL_ORDER

    def test_null_order_entry_is_published(self):
        assert any(e.id == EQ_ROR_NULL_ORDER for e in SYSTEM_ENTRIES)


class TestSiteIndexMatchRefusesOriginalDrift:
    """R7 缺口：site_index 匹配的内容签名在 see1756 判据集内没有用例。"""
    def _cand(self, original, n):
        return Mutant(file="hero.gd", line=12, column=20, operator="ROR",
                      original=original, mutated=">", kind="ROR"
                      ).with_scope("hero.gd::hp", n, f"hero.gd#hp#{n}")

    def _mapping(self, scope_id="hero.gd::hp", site_index=1):
        return {"scope_id": scope_id, "site_index": site_index,
                "column": 20, "kind": "ROR", "operator": "ROR",
                "original": "==", "mutated": ">"}

    def test_original_drift_refuses_match(self):
        """同 scope 同 site_index 的两个候选（重扫描后 n 复用同位的形态）：
        original 漂移的候选不得凭其余四项命中。"""
        first = self._cand("!=", 1)   # 五项签名不符：original 漂移
        second = self._cand("==", 1)
        hit = _match_site_by_index(self._mapping(), [first, second])
        assert hit is second, \
            "site_index 匹配必须比对内容签名（original 漂移不得命中）"

    def test_no_signature_match_yields_none(self):
        assert _match_site_by_index(
            self._mapping(site_index=3), [self._cand("!=", 1)]) is None

    def test_scope_id_mismatch_refuses(self):
        assert _match_site_by_index(
            self._mapping(scope_id="hero.gd::mana"),
            [self._cand("==", 1)]) is None


class TestCoverageGateReasonNamingPin:
    """R13 缺口：覆盖段判定具名理由在 see1756 判据集内没有用例。"""

    @staticmethod
    def _m(sid, line):
        return Mutant(file="x.gd", line=line, column=11, operator="AOR",
                      original="+", mutated="-", kind="AOR"
                      ).with_scope("x.gd::f", 1, sid)

    def test_mapped_row_without_tests_is_no_mapped_tests(self):
        cov = coverage_gate_callback(
            mapped_by_line={5: set()}, fold_fn=None, reuse_coverage=None,
            prefilter=None)
        m = self._m("x.gd#f#1", 5)
        reasons, pool = cov([m])
        assert reasons[m.stable_id] == "uncovered:no_mapped_tests"
        assert pool == []

    def test_mapped_row_with_tests_stays_in_pool(self):
        cov = coverage_gate_callback(
            mapped_by_line={5: {"res://tests/test_a.gd"}}, fold_fn=None,
            reuse_coverage=None, prefilter=None)
        m = self._m("x.gd#f#1", 5)
        reasons, pool = cov([m])
        assert reasons == {} and pool == [m]

    def test_prefilter_uncovered_is_not_covered(self):
        m = self._m("x.gd#f#1", 5)

        def prefilter(pool):
            return [pool[0]], []

        cov = coverage_gate_callback(
            mapped_by_line=None, fold_fn=None, reuse_coverage=True,
            prefilter=prefilter)
        reasons, pool = cov([m])
        assert reasons[m.stable_id] == "uncovered:not_covered"
        assert pool == []


class TestLineGranularityConstructionPin:
    """R14 缺口：行级位点测试组构造在 see1756 判据集内没有用例。"""

    def test_folded_lines_share_group_scripts(self, tmp_path, monkeypatch):
        from godot_qa_toolkit.attrmap import map_contract
        from godot_qa_toolkit.mutation import truth_select

        class FakeView:
            def __init__(self, root):
                pass

            def projection_inputs(self, rel):
                return {4, 5}

        def fake_fold(root, rel, want, src=None):
            return {ln: 4 for ln in want}, []

        monkeypatch.setattr(map_contract, "view", FakeView)
        monkeypatch.setattr(ams, "_test_scripts_by_name",
                            lambda root: {"ta.gd": ["res://tests/ta.gd"]})
        monkeypatch.setattr(truth_select, "_line_script_sets",
                            lambda doc, rel, lookup: {4: {"ta"}})
        monkeypatch.setattr(truth_select, "_resolve_script_paths",
                            lambda by_name, names: (["res://tests/ta.gd"],
                                                    []))
        monkeypatch.setattr(
            "godot_qa_toolkit.mutation.sitefold.fold_for_file", fake_fold)
        mutants = [Mutant(file="calc.gd", line=4, column=11, operator="AOR",
                          original="+", mutated="-", kind="AOR"
                          ).with_scope("calc.gd::f", 1, "calc.gd#f#1"),
                   Mutant(file="calc.gd", line=5, column=11, operator="AOR",
                          original="+", mutated="-", kind="AOR"
                          ).with_scope("calc.gd::f", 2, "calc.gd#f#2")]
        faces, selections, mapped, _instrumentable = _site_line_granularity(
            map_contract.view, truth_select, str(tmp_path), "res://calc.gd",
            "src text", {}, mutants, {"ta.gd": ["res://tests/ta.gd"]})
        assert mapped == {4: ["res://tests/ta.gd"]}
        assert faces is not None
        assert faces["calc.gd#f#1"] == faces["calc.gd#f#2"]
        assert faces["calc.gd#f#1"] == store_face_digest(
            None, ["res://tests/ta.gd"])
        assert selections["calc.gd#f#1"] == ["res://tests/ta.gd"]
        assert selections["calc.gd#f#2"] == ["res://tests/ta.gd"]

    def test_uninstrumentable_line_gets_no_face(self, tmp_path,
                                                monkeypatch):
        from godot_qa_toolkit.attrmap import map_contract
        from godot_qa_toolkit.mutation import truth_select

        class FakeView:
            def __init__(self, root):
                pass

            def projection_inputs(self, rel):
                return {4}

        monkeypatch.setattr(map_contract, "view", FakeView)
        monkeypatch.setattr(ams, "_test_scripts_by_name",
                            lambda root: {})
        monkeypatch.setattr(truth_select, "_line_script_sets",
                            lambda doc, rel, lookup: {})
        monkeypatch.setattr(truth_select, "_resolve_script_paths",
                            lambda by_name, names: ([], []))
        monkeypatch.setattr(
            "godot_qa_toolkit.mutation.sitefold.fold_for_file",
            lambda root, rel, want, src=None: ({ln: ln for ln in want}, []))
        m = Mutant(file="calc.gd", line=9, column=11, operator="AOR",
                   original="+", mutated="-", kind="AOR"
                   ).with_scope("calc.gd::f", 1, "calc.gd#f#1")
        faces, selections, mapped, _instrumentable = _site_line_granularity(
            map_contract.view, truth_select, str(tmp_path), "res://calc.gd",
            "src", {}, [m], {})
        assert faces is None and selections is None
        assert mapped == {}


class TestSplitInvalidMutantsPin:
    """R16 缺口：invalid_mutant 语法预检在 see1756 判据集内没有用例。"""

    def test_invalid_product_is_split_out(self):
        src = "func add(a, b):\n\treturn a + b\n"
        ok = Mutant(file="x.gd", line=2, column=11, operator="AOR",
                    original="+", mutated="-", kind="AOR")
        bad = Mutant(file="x.gd", line=2, column=11, operator="AOR",
                     original="+", mutated="*/", kind="AOR")
        bad2 = Mutant(file="x.gd", line=2, column=11, operator="AOR",
                      original="+", mutated="+*", kind="AOR")
        valid, invalid = _split_invalid_mutants(src, [ok])
        assert invalid == []
        valid, invalid = _split_invalid_mutants(src, [ok, bad, bad2])
        assert valid == [ok]
        assert invalid == [bad, bad2]

    def test_all_valid_passes_through(self):
        src = "func add(a, b):\n\treturn a + b\n"
        ok = Mutant(file="x.gd", line=2, column=11, operator="AOR",
                    original="+", mutated="-", kind="AOR")
        valid, invalid = _split_invalid_mutants(src, [ok])
        assert valid == [ok] and invalid == []


class TestScopeTriggerNamingPin:
    """R19 缺口：scope_new / scope_changed 具名触发在 see1756 判据集内。"""

    def test_changed_scope_runs_whole_scope_named(self):
        mutants = _mutants()
        prior = {m.stable_id: {"verdict": "killed", "scope_hash": "OLD",
                               "line": m.line, "column": m.column,
                               "kind": m.kind, "original": m.original,
                               "mutated": m.mutated}
                 for m in mutants}
        plan = plan_diff("H", {"func:add": "S1"},
                         {"header_hash": "H", "scopes": {"func:add": "OLD"},
                          "scene_hash": "sc"}, mutants, prior,
                         scene_hash="sc")
        assert plan.triggers[mutants[0].stable_id] == "scope_changed"
        assert mutants[0] in plan.executed

    def test_new_scope_named_scope_new(self):
        mutants = _mutants()
        plan = plan_diff("H", {"func:add": "S1"},
                         {"header_hash": "H", "scopes": {},
                          "scene_hash": "sc"}, mutants, {},
                         scene_hash="sc")
        assert plan.triggers[mutants[0].stable_id] == "scope_new"

    def test_scene_drift_named_scene_changed(self):
        mutants = _mutants()
        prior = {m.stable_id: {"verdict": "killed", "scope_hash": "S1",
                               "line": m.line, "column": m.column,
                               "kind": m.kind, "original": m.original,
                               "mutated": m.mutated}
                 for m in mutants}
        plan = plan_diff("H", {"func:add": "S1"},
                         {"header_hash": "H", "scopes": {"func:add": "S1"},
                          "scene_hash": "sc"}, mutants, prior,
                         scene_hash="OTHER")
        assert plan.triggers[mutants[0].stable_id] == "scene_changed"
        assert plan.scene_changed is True


class TestSignatureDriftContentKeysPin:
    """R20 缺口：内容签名漂移（不含行号）在 see1756 判据集内没有用例。"""

    @staticmethod
    def _prior(m, **over):
        entry = {"verdict": "killed", "scope_hash": "S1",
                 "line": m.line, "column": m.column, "kind": m.kind,
                 "original": m.original, "mutated": m.mutated}
        entry.update(over)
        return entry

    def test_mutated_drift_refuses_reuse(self):
        mutants = _mutants()
        m = mutants[0]
        prior = {m.stable_id: self._prior(m, mutated="/")}
        plan = plan_diff("H", {"func:add": "S1"},
                         {"header_hash": "H", "scopes": {"func:add": "S1"},
                          "scene_hash": "sc"}, [m], prior,
                         scene_hash="sc", face_complete=True)
        assert plan.triggers[m.stable_id] == "signature_drift"
        assert m in plan.executed

    def test_line_shift_reuses_unchanged_site(self):
        mutants = _mutants()
        m = mutants[0]
        shifted = Mutant(file=m.file, line=m.line + 3, column=m.column,
                         operator=m.operator, original=m.original,
                         mutated=m.mutated, kind=m.kind
                         ).with_scope(m.scope_id, m.n, m.stable_id)
        prior = {m.stable_id: self._prior(
            m, killed_by=[{"test_name": "t", "script_path": "res://t.gd"}])}
        plan = plan_diff("H", {"func:add": "S1"},
                         {"header_hash": "H", "scopes": {"func:add": "S1"},
                          "scene_hash": "sc"}, [shifted], prior,
                         scene_hash="sc", face_complete=True)
        assert plan.triggers[shifted.stable_id] == "reused:killed"
        assert plan.executed == []


class TestCertValidReusePathPin:
    """R22 缺口：证书有效→沿用的正向路径在 see1756 判据集内没有用例。"""

    SCRIPT = "extends RefCounted\n\nfunc test_a() -> void:\n\tassert(1 == 2)\n"

    def _cert(self, tmp_path):
        script = tmp_path / "hero.gd"
        script.write_text(self.SCRIPT, encoding="utf-8")
        root = str(tmp_path)
        body = killer_body_sha1(root, "res://hero.gd", "test_a")
        deps = deps_closure_sha1(root, "res://hero.gd", test_name="test_a")
        assert body and deps, "干净脚本必须能签发证书指纹"
        return root, [{"test_name": "test_a", "script_path": "res://hero.gd",
                       "killer_sha1": body, "deps_sha1": deps}]

    def test_unchanged_cert_is_valid(self, tmp_path):
        root, cert = self._cert(tmp_path)
        assert certificate_valid(cert, root) is True

    def test_drifted_killer_sha_is_invalid(self, tmp_path):
        root, cert = self._cert(tmp_path)
        cert[0]["killer_sha1"] = "0" * 40
        assert certificate_valid(cert, root) is False

    def test_drifted_deps_sha_is_invalid(self, tmp_path):
        root, cert = self._cert(tmp_path)
        cert[0]["deps_sha1"] = "0" * 40
        assert certificate_valid(cert, root) is False


class TestBootWiringExcludesTestsTreePin:
    """R35 缺口：身份包不读 tests 树（真实 .tscn 文件进 tests 树也不得
    换哈希——既有用例只盖 preload 文本形态，没盖真实场景文件）。"""

    def test_new_tscn_file_in_tests_tree_does_not_change_hash(self,
                                                              tmp_path):
        from godot_qa_toolkit.mutation.identity import boot_wiring_hash
        (tmp_path / "project.godot").write_text(
            "config/name=\"p\"\n", encoding="utf-8")
        tests = tmp_path / "tests"
        tests.mkdir()
        h1 = boot_wiring_hash(str(tmp_path))
        (tests / "test_scene.tscn").write_text(
            "[gd_scene format=3]\n", encoding="utf-8")
        h2 = boot_wiring_hash(str(tmp_path))
        assert h1 == h2, "tests 树新增 .tscn 文件不得改变 boot_wiring_hash"

    def test_tscn_outside_tests_tree_is_ignored_too(self, tmp_path):
        from godot_qa_toolkit.mutation.identity import boot_wiring_hash
        (tmp_path / "project.godot").write_text(
            "config/name=\"p\"\n", encoding="utf-8")
        h1 = boot_wiring_hash(str(tmp_path))
        (tmp_path / "main.tscn").write_text(
            "[gd_scene format=3]\n", encoding="utf-8")
        h2 = boot_wiring_hash(str(tmp_path))
        assert h1 == h2, "装配面由场景挂载哈希承接，不入 boot_wiring_hash"


class TestMutateAllPin:
    """R36 缺口：--mutate-all 全量执行在 see1756 判据集内没有用例。"""

    def test_mutate_all_executes_everything_despite_prior(self):
        mutants = _mutants()
        prior = {m.stable_id: {"verdict": "killed", "scope_hash": "S1",
                               "line": m.line, "column": m.column,
                               "kind": m.kind, "original": m.original,
                               "mutated": m.mutated}
                 for m in mutants}
        plan = plan_diff("H", {"func:add": "S1"},
                         {"header_hash": "H", "scopes": {"func:add": "S1"},
                          "scene_hash": "sc"}, mutants, prior,
                         mutate_all=True, scene_hash="sc",
                         face_complete=True)
        assert plan.diff_active is False
        assert plan.mutate_all is True
        assert len(plan.executed) == len(mutants)
        assert plan.reused == {}


class TestBudgetTruncationOrderPin:
    """R37 缺口：预算截断保序（拒轮转）在 see1756 判据集内没有用例。"""

    def test_truncation_keeps_scan_order_head(self):
        seq = ["a", "b", "c", "d"]
        kept, untouched = budget_on_retry(seq, 2)
        assert kept == ["a", "b"]
        assert untouched == ["c", "d"]

    def test_within_budget_keeps_everything(self):
        assert budget_on_retry(["a", "b"], 5) == (["a", "b"], [])

    def test_non_positive_budget_executes_nothing(self):
        assert budget_on_retry(["a", "b"], 0) == ([], ["a", "b"])


class TestStaticPreconditionsDirectPin:
    """R32 缺口：dry-run 静态前置探测（_dry_run_static_preconditions）
    的证明用例只测 meta 整形，没走到探测本身——补直测。"""

    def test_probe_reports_missing_import_cache_and_present_cmdln(
            self, tmp_path):
        (tmp_path / "addons" / "gut").mkdir(parents=True)
        (tmp_path / "addons" / "gut" / "gut_cmdln.gd").write_text("# stub")
        pc = _dry_run_static_preconditions(str(tmp_path), 600)
        assert set(pc.keys()) == {"import_cache", "gut_cmdln",
                                  "godot_binary", "baseline_health"}
        assert pc["import_cache"]["ok"] is False
        assert "missing=[" in pc["import_cache"]["evidence"]
        assert pc["gut_cmdln"]["ok"] is True
        assert str(tmp_path / "addons" / "gut" / "gut_cmdln.gd") \
            == pc["gut_cmdln"]["evidence"]

    def test_complete_import_cache_is_ok(self, tmp_path):
        from godot_qa_toolkit.mutation.shadow import _IMPORT_ARTIFACTS
        godot_dir = tmp_path / ".godot"
        godot_dir.mkdir()
        for name in _IMPORT_ARTIFACTS:
            (godot_dir / name).write_text("")
        (tmp_path / "addons" / "gut").mkdir(parents=True)
        (tmp_path / "addons" / "gut" / "gut_cmdln.gd").write_text("# stub")
        pc = _dry_run_static_preconditions(str(tmp_path), 600)
        assert pc["import_cache"]["ok"] is True
