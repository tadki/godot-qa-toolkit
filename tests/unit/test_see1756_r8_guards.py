"""SEE-1756 R8 返修钉（HIGH-1 + steer 1–9）。

- HIGH-1 e2e：守护判定四结局经 `_fresh_verdict_table`（真实 /7 图形态，
  红集 = 快照 `red_pairs`）——在 test_see1756_project_entries.py。
- 本文件钉 steer 1/2/3/5：--lines 无 manifest 过闸、父层 operator_filter、
  resume 升版披露、dry-run --mutation 具名错误、site_index 匹配。
"""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).parent.parent))

from godot_qa_toolkit.mutation import equivalent as EQ
from godot_qa_toolkit.mutation import planner as P
from godot_qa_toolkit.mutation import resume2 as R2
from godot_qa_toolkit.mutation.equivalent import query_file
from godot_qa_toolkit.mutation.sitegate import EquivalentAddressedError
from godot_qa_toolkit.mutation.ops import _collect_mutations
from godot_qa_toolkit.mutation.scopemanifest import build_manifest

SRC = "func add(a, b):\n\treturn a + b\n"


def _mutants():
    _, _, tagged, scopes = build_manifest(SRC, "x.gd",
                                          _collect_mutations(SRC, "x.gd"))
    return tagged, scopes


def _stub_for(site, scopes=None) -> dict:
    """registration_stubs 同形（含 site_index）的登记 match。"""
    from godot_qa_toolkit.mutation.planner import registration_stubs
    return registration_stubs([site], scopes or {}, "/p", "x.gd")[0]


class TestSteer1LinesNoManifestThroughGate:
    def test_lines_no_manifest_still_lists_equivalents(self):
        """steer-1：升版首跑（无 manifest）的 `--lines` 也过判定函数——
        等价位点不执行（executed 不含）并在 site_decisions 单列。"""
        tagged, scopes = _mutants()
        target = tagged[0]
        eq = {target.stable_id: {"source": "system",
                                 "id": "EQ_PROBE"}}
        store = P.ResumeStoreV2("/p", "x.gd", None, binary_kind="linux",
                                identity={"k": "v"}, scene_hash="s")
        entries, reused, _untouched, disclosures, executed, _x = \
            P._plan_selection(
                store, tagged, None, [2], {}, header_hash="H",
                scope_hashes=scopes, mutate_all=False, project_root="/p",
                tests_glob=None, tests_scripts=None, scene_hash="s",
                equivalent=eq, site_faces=None, site_selections=None)
        sd = disclosures.get("site_decisions") or {}
        assert sd.get(target.stable_id, "").startswith("equivalent(")
        assert all(m.stable_id != target.stable_id for m in executed)


class TestSteer2ParentOperatorFilter:
    def test_parent_ctx_carries_operator_filter(self, tmp_path, monkeypatch):
        """steer-2：并发父层 ctx 的 operator_filter 与串行同口径（账本
        命中计数；键名与形态不变）。"""
        import godot_qa_toolkit.mutation.planning as planning
        captured = {}

        def fake_make_ctx(plan, executed_list, untouched, header_hash,
                          scope_hashes, store2, src, mutants,
                          uncovered_mutants, selection_meta, select_mode,
                          jobs, prefilter_disclosures, **kw):
            captured["operator_filter"] = kw.get("operator_filter")
            return {"plan": plan}

        monkeypatch.setattr(planning, "_plan_make_ctx", fake_make_ctx)
        monkeypatch.setattr(planning, "_plan_dispatch",
                            lambda *a, **k: ([], None, None))
        # baseline 在场（否则父层走串行回退，_plan_make_ctx 不出场）
        monkeypatch.setattr(planning, "_shared_baseline_phase",
                            lambda *a, **k: object())
        src = "func add(a, b):\n\treturn 5 + 0\n"
        root = tmp_path / "proj"
        root.mkdir()
        (root / "x.gd").write_text(src)
        monkeypatch.chdir(root)
        planning._plan_file_chunks(
            "x.gd", str(root), 50, 120, None, 1, "linux", None, None,
            mutate_all=False, reuse_coverage=False, baselines={},
            run_id="r", worker_channel=None, select_mode="full")
        assert captured["operator_filter"], \
            "父层 ctx 必须携带账本命中计数（None = 系统条目零命中才缺省）"


class TestSteer3StaleKeyDisclosure:
    def test_key_change_discloses_one_time(self, tmp_path, capsys):
        """steer-3：升版/身份变更 = 键变 = 新键目录无 manifest——发现同
        rel 的旧键账本时 stderr 点名一次（不静默整面重跑）。"""
        root = tmp_path / "proj"
        root.mkdir()
        (root / "calc.gd").write_text(SRC)
        ident_a = {"tests_glob": None, "ops": "v1", "boot": "x",
                   "binary": "linux"}
        old = R2.ResumeStoreV2(str(root), str(root / "calc.gd"), None,
                               binary_kind="linux", identity=ident_a)
        old.ensure_store_dir()
        old.write_manifest("H1", {"func:add": "S1"}, "sha1", "calc.gd")
        ident_b = {"tests_glob": None, "ops": "v2", "boot": "x",
                   "binary": "linux"}
        new = R2.ResumeStoreV2(str(root), str(root / "calc.gd"), None,
                               binary_kind="linux", identity=ident_b)
        assert new.load_manifest() is None
        err = capsys.readouterr().err
        assert "identity or key changed" in err, err
        assert "calc.gd" in err
        # 一次性：第二次 load 不再刷
        new.load_manifest()
        assert capsys.readouterr().err.count("identity or key changed") == 0


class TestSteer5DryRunMutationEquivalentNamed:
    def test_dry_run_mutation_on_equivalent_raises_named(self):
        """steer-5：`--mutation` 指向等价位点 → dry-run 与实跑同一个具名
        错误（EquivalentAddressedError），不得给出绿结论。"""
        tagged, scopes = _mutants()
        target = tagged[0]
        eq = {target.stable_id: {"source": "system", "id": "EQ_PROBE"}}
        with pytest.raises(EquivalentAddressedError) as ei:
            P.dry_run_estimate(
                "x.gd", tagged, 50, True, len(tagged), "/p", None, None,
                None, False, "H", scopes,
                select_ids=[target.stable_id], equivalent=eq)
        assert "GQT_MUTATION_EQUIVALENCE=0" in str(ei.value)

    def test_dry_run_mutation_non_equivalent_still_estimates(self):
        """非等价位点的 `--mutation` dry-run 照常估算（不误伤）。"""
        tagged, scopes = _mutants()
        est = P.dry_run_estimate(
            "x.gd", tagged, 50, True, len(tagged), "/p", None, None,
            None, False, "H", scopes,
            select_ids=[tagged[0].stable_id], equivalent=None)
        assert est["summary"]["retry_estimate"] >= 1


class TestSteerSiteIndexMatch:
    def test_registration_stub_carries_site_index(self):
        """steer（R8 第 2 条补充）①：登记桩带 site_index（scope 内序号）。"""
        tagged, scopes = _mutants()
        stub = _stub_for(tagged[0])
        assert stub["site_index"] == getattr(tagged[0], "n")
        assert stub["scope_id"] == "func:add"

    def test_site_index_match_ignores_line_shift(self, tmp_path,
                                                 monkeypatch):
        """steer ④：只在别的函数里插行（本函数 scope 哈希与 site_index
        不变）→ 已登记条目仍生效（位点不执行）。"""
        src1 = ("func a(x):\n"
                "\treturn x + 1\n"
                "\n"
                "func b(y):\n"
                "\treturn y + 2\n")
        _, _, tagged, scopes = build_manifest(
            src1, "x.gd", _collect_mutations(src1, "x.gd"))
        site_b = next(m for m in tagged if m.scope_id == "func:b")
        stub = _stub_for(site_b, scopes)
        root = tmp_path / "proj"
        root.mkdir()
        (root / "x.gd").write_text(src1)
        entry = {"schema": EQ.PROJECT_LEDGER_SCHEMA, "entries": [{
            "match": stub, "category": "static_undecidable",
            "reason": "r", "premise": "p", "guard_tests": [],
            "registered_by": "h", "date": "2026-12-16",
            "review_status": "accepted"}]}
        (root / EQ.PROJECT_LEDGER_NAME).write_text(
            json.dumps(entry, ensure_ascii=False), encoding="utf-8")
        # 只在 a 里插两行：b 的行号整体位移，scope 哈希与 site_index 不变
        src2 = src1.replace("func a(x):\n",
                            "func a(x):\n\tvar p1 := x\n\tvar p2 := p1\n")
        assert src2 != src1
        _, _, tagged2, scopes2 = build_manifest(
            src2, "x.gd", _collect_mutations(src2, "x.gd"))
        result = query_file(str(root), src2, tagged2, file_label="x.gd",
                            scopes=scopes2)
        assert result.registered, "插行后条目必须仍生效"
        assert not result.ineffective
        assert all(m.stable_id not in result.matches for m in tagged2
                   if m.scope_id == "func:a")

    def test_site_index_shift_is_conservative(self, tmp_path):
        """steer ②：scope 内序号后移（同 scope 新增位点）→ 不能证明是
        同一位点 → 保守 site_not_found（位点照跑）。"""
        src1 = ("func b(y):\n"
                "\treturn y + 2\n")
        _, _, tagged, scopes = build_manifest(
            src1, "x.gd", _collect_mutations(src1, "x.gd"))
        stub = _stub_for(tagged[0])
        root = tmp_path / "proj"
        root.mkdir()
        (root / "x.gd").write_text(src1)
        entry = {"schema": EQ.PROJECT_LEDGER_SCHEMA, "entries": [{
            "match": stub, "category": "static_undecidable",
            "reason": "r", "premise": "p", "guard_tests": [],
            "registered_by": "h", "date": "2026-12-16",
            "review_status": "accepted"}]}
        (root / EQ.PROJECT_LEDGER_NAME).write_text(
            json.dumps(entry, ensure_ascii=False), encoding="utf-8")
        # b 内 return 之前新增一个算术位点 → 原位点 site_index 后移
        src2 = src1.replace("func b(y):\n",
                            "func b(y):\n\tvar pad := y * 1\n")
        _, _, tagged2, scopes2 = build_manifest(
            src2, "x.gd", _collect_mutations(src2, "x.gd"))
        result = query_file(str(root), src2, tagged2, file_label="x.gd",
                            scopes=scopes2)
        assert result.matches == {}
        assert result.ineffective[0]["why"] == "site_not_found"

    def test_same_scope_identical_sites_distinguished_by_site_index(self):
        """steer ③：同 scope 两处内容相同的位点靠 site_index 区分——各自
        条目只对各自位点生效。"""
        src1 = ("func dup(a):\n"
                "\treturn a * 2\n"
                "\n"
                "func dup(a):\n"
                "\treturn a * 2\n")
        _, _, tagged, scopes = build_manifest(
            src1, "x.gd", _collect_mutations(src1, "x.gd"))
        s0 = tagged[0]
        s1_ = next(m for m in tagged if m.scope_id == "func:dup#2")
        assert s0.stable_id != s1_.stable_id
        root = tmp_path_simple()
        stubs = {m.stable_id: _stub_for(m, scopes)
                 for m in tagged}
        e = {"schema": EQ.PROJECT_LEDGER_SCHEMA, "entries": [
            {"match": stubs[s0.stable_id],
             "category": "static_undecidable",
             "reason": "r", "premise": "p", "guard_tests": [],
             "registered_by": "h", "date": "d",
             "review_status": "accepted"},
            {"match": stubs[s1_.stable_id],
             "category": "static_undecidable",
             "reason": "r", "premise": "p", "guard_tests": [],
             "registered_by": "h", "date": "d",
             "review_status": "accepted"}]}
        (root / EQ.PROJECT_LEDGER_NAME).write_text(
            json.dumps(e, ensure_ascii=False), encoding="utf-8")
        result = query_file(str(root), src1, tagged, file_label="x.gd",
                            scopes=scopes)
        assert len(result.registered) == 2, "两条各自生效"
        assert {r["match"]["site_index"] for r in result.registered} == {
            getattr(s0, "n"), getattr(s1_, "n")}


def tmp_path_simple() -> Path:
    import tempfile
    root = Path(tempfile.mkdtemp(prefix="see1756-siteidx-"))
    (root / "x.gd").write_text(
        "func dup(a):\n\treturn a * 2\n\nfunc dup(a):\n\treturn a * 2\n")
    return root


class TestSteer7DisclosureThroughGate:
    """HIGH-2 回归钉：steer-7 披露必须**真正走到**——经 `sitegate.decide`
    （selection_scripts=None、非全脸、带证书已杀位点）不抛 NameError、
    判定不变、stderr 恰好一次；措辞照实（选面枚举不出来 → 保守重跑，
    并给出沿用方法）。R8 首版漏了模块级标志与 sys import，披露路径
    NameError（现有选面门用例都直接调 plan_diff，没经过这段）。"""

    @staticmethod
    def _gate_with_killed_prior():
        from godot_qa_toolkit.mutation.sitegate import decide
        from godot_qa_toolkit.mutation.ops import _collect_mutations
        from godot_qa_toolkit.mutation.scopemanifest import build_manifest
        src = "func add(a, b):\n\treturn a + b\n"
        _, _, tagged, scopes = build_manifest(
            src, "x.gd", _collect_mutations(src, "x.gd"))
        prior = {m.stable_id: {
            "verdict": "killed", "reason": "r",
            "scope_hash": scopes[m.scope_id],
            "line": m.line, "column": m.column, "kind": m.kind,
            "original": m.original, "mutated": m.mutated,
            "killed_by": [{"test_name": "t", "script_path":
                           "res://tests/t.gd", "schema": "killer-cert/5",
                           "killer_sha1": "k", "deps_sha1": "d"}]}
            for m in tagged}
        return decide(
            mutants=tagged, header_hash="H", scopes=scopes,
            old_manifest={"header_hash": "H", "scopes": scopes,
                          "scene_hash": "s"},
            entries=prior, equivalent=None, mutate_all=False,
            addressed=False, cert_validator=lambda kb: True,
            face_digest="f", selection_scripts=None, face_complete=False,
            scene_hash="s", coverage=None, budget=None)

    def test_disclosure_fires_once_without_error(self, capsys):
        gate = self._gate_with_killed_prior()
        assert all(t == "killer_not_selected"
                   for t in gate.triggers.values()), gate.triggers
        err = capsys.readouterr().err
        assert "killer selection face not enumerable" in err, err
        # 措辞照实：不复用是复用无法证明，不是「复用没坏」
        assert "cannot prove killed tests are in this run's selection" \
            in err, err
        assert "reuse is NOT broken" not in err
        # 同进程第二次判定不再刷（一次性）
        self._gate_with_killed_prior()
        assert capsys.readouterr().err.count(
            "killer selection face not enumerable") == 0

    def test_face_complete_bypasses_disclosure(self, capsys):
        """全脸审计面（face_complete=True）不经该披露（击杀测试必在）。"""
        from godot_qa_toolkit.mutation.sitegate import decide
        from godot_qa_toolkit.mutation.ops import _collect_mutations
        from godot_qa_toolkit.mutation.scopemanifest import build_manifest
        src = "func add(a, b):\n\treturn a + b\n"
        _, _, tagged, scopes = build_manifest(
            src, "x.gd", _collect_mutations(src, "x.gd"))
        prior = {m.stable_id: {
            "verdict": "killed", "reason": "r",
            "scope_hash": scopes[m.scope_id],
            "line": m.line, "column": m.column, "kind": m.kind,
            "original": m.original, "mutated": m.mutated,
            "killed_by": [{"test_name": "t", "script_path":
                           "res://tests/t.gd", "schema": "killer-cert/5",
                           "killer_sha1": "k", "deps_sha1": "d"}]}
            for m in tagged}
        gate = decide(
            mutants=tagged, header_hash="H", scopes=scopes,
            old_manifest={"header_hash": "H", "scopes": scopes,
                          "scene_hash": "s"},
            entries=prior, equivalent=None, mutate_all=False,
            addressed=False, cert_validator=lambda kb: True,
            face_digest="f", selection_scripts=None, face_complete=True,
            scene_hash="s", coverage=None, budget=None)
        assert gate.triggers, gate.triggers
        assert all(not t.startswith("killer_not_selected")
                   for t in gate.triggers.values()), gate.triggers
        assert "killer selection face not enumerable" \
            not in capsys.readouterr().err


class TestR10AddressingFormInsensitive:
    def test_mutation_id_abs_rel_same_outcome(self, tmp_path):
        """R10 第 2 项：`--mutation` 的 id 文件标签段在绝对/相对两种形态
        下寻址同一位点、结局一致（同命令两跑不再分叉）。匹配层归一，
        产物侧 stable id 形态不变。"""
        from godot_qa_toolkit.mutation.ops import _collect_mutations
        from godot_qa_toolkit.mutation.scopemanifest import build_manifest
        from godot_qa_toolkit.mutation.planner import selection_preview
        src = "func add(a, b):\n\treturn a + b\n"
        d = tmp_path / "pkg"
        d.mkdir()
        f = d / "calc.gd"
        f.write_text(src)
        root = str(tmp_path)
        _, _, tagged_abs, _ = build_manifest(
            src, str(f), _collect_mutations(src, str(f)))
        sid_abs = tagged_abs[0].stable_id
        sid_rel = sid_abs.replace(root + "/", "")
        got, _ = selection_preview(tagged_abs, [sid_rel], None,
                                   project_root=root)
        assert [m.stable_id for m in got] == [sid_abs]
        rel_file = sid_rel.rsplit("#", 2)[0]
        _, _, tagged_rel, _ = build_manifest(
            src, rel_file, _collect_mutations(src, rel_file))
        got2, _ = selection_preview(tagged_rel, [sid_abs], None,
                                    project_root=root)
        assert [m.stable_id for m in got2] == [sid_rel]

    def test_stale_id_still_named(self, tmp_path):
        """真正 stale 的 id（两边归一都对不上）保持原具名失败文本。"""
        from godot_qa_toolkit.mutation.ops import _collect_mutations
        from godot_qa_toolkit.mutation.scopemanifest import build_manifest
        from godot_qa_toolkit.mutation.planner import selection_preview
        src = "func add(a, b):\n\treturn a + b\n"
        _, _, tagged, _ = build_manifest(
            src, "x.gd", _collect_mutations(src, "x.gd"))
        with pytest.raises(ValueError) as ei:
            selection_preview(tagged, ["nope#func:x#1"], None,
                              project_root=str(tmp_path))
        assert "stale id" in str(ei.value)

    def test_system_record_forced_named_without_keyerror(self):
        """HIGH-1（R10）：系统条目匹配记录只有 id——`--mutation` 指向
        系统等价位点经真实取号入口具名失败，不 KeyError。"""
        from godot_qa_toolkit.mutation.sitegate import decide_forced
        from godot_qa_toolkit.mutation.ops import _collect_mutations
        from godot_qa_toolkit.mutation.scopemanifest import build_manifest
        from godot_qa_toolkit.mutation import equivalent as EQ
        src = "func calc(a, b):\n\treturn 5 + 0\n"
        _, _, tagged, scopes = build_manifest(
            src, "x.gd", _collect_mutations(src, "x.gd"))
        result = EQ.query_file("/p", src, tagged, scopes=scopes)
        assert result.matches, "系统规则应命中 5 + 0 位点"
        sid = next(sid for sid, info in result.matches.items()
                   if info.get("source") == "system")
        target = next(m for m in tagged if m.stable_id == sid)
        with pytest.raises(EquivalentAddressedError) as ei:
            decide_forced([target], {sid: result.matches[sid]})
        msg = str(ei.value)
        assert "GQT_MUTATION_EQUIVALENCE=0" in msg
        assert "KeyError" not in msg

    def test_same_command_twice_same_outcome(self):
        """HIGH-1（R10）续：同一命令（同 id、同状态）连跑两次结局一致
        ——都具名失败（QA 第 5 轮 run1 崩溃/run2 no-match 的分叉消除）。"""
        from godot_qa_toolkit.mutation.sitegate import decide_forced
        from godot_qa_toolkit.mutation.ops import _collect_mutations
        from godot_qa_toolkit.mutation.scopemanifest import build_manifest
        from godot_qa_toolkit.mutation import equivalent as EQ
        src = "func calc(a, b):\n\treturn 5 + 0\n"
        _, _, tagged, scopes = build_manifest(
            src, "x.gd", _collect_mutations(src, "x.gd"))
        result = EQ.query_file("/p", src, tagged, scopes=scopes)
        sid = next(sid for sid, info in result.matches.items()
                   if info.get("source") == "system")
        target = next(m for m in tagged if m.stable_id == sid)
        outs = []
        for _ in range(2):
            try:
                decide_forced([target], {sid: result.matches[sid]})
                outs.append("no-raise")
            except EquivalentAddressedError as e:
                outs.append(("named", str(e)))
        assert outs[0] == outs[1]
        assert isinstance(outs[0], tuple)
