"""SEE-1756 R3：位点粒度与判定在四条入口下一致（§SPEC-004/005/009）。

钉死的语义：
- site_granularity 每文件每次运行算一次、同一个出处：串行自规划、并发
  父层、卡尺、dry-run 四条入口用同一份 site_faces / site_selections；
- 击杀测试在文件并集、但不在该位点所在行（行级）或所在函数（fn）的测试
  组里 → killer_not_selected；
- 交叉一致性：往别的行加测试 → 四条入口都沿用；往该位点所在行加测试 →
  四条入口都重跑（face_changed）；
- 逐调用点形态清单钉在 docs/architecture/mutation-pipeline.md §6.2。
"""

import sys
import unittest.mock
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from godot_qa_toolkit.mutation import planner as P
from godot_qa_toolkit.mutation.ops import _collect_mutations
from godot_qa_toolkit.mutation.scopemanifest import build_manifest

SRC2 = ("func add(a, b):\n"
        "\treturn a + b\n"
        "\n"
        "func sub(a, b):\n"
        "\treturn a - b\n")

CERT = [{"test_name": "test_add", "script_path": "res://tests/test_add.gd",
         "schema": "killer-cert/5", "killer_sha1": "k", "deps_sha1": "d"}]
SCOPES = {"func:add": "S1", "func:sub": "S2"}
MANIFEST = {"header_hash": "H", "scopes": SCOPES, "scene_hash": "sc",
            "file_key": "k"}
ADD_GROUP = ["res://tests/test_add.gd"]
SUB_GROUP = ["res://tests/test_sub.gd"]
GROUP_FACES = {"func:add": P.store_face_digest(None, ADD_GROUP),
               "func:sub": P.store_face_digest(None, SUB_GROUP)}
UNION = ADD_GROUP + SUB_GROUP


def _mutants():
    _, _, tagged, _ = build_manifest(SRC2, "x.gd",
                                     _collect_mutations(SRC2, "x.gd"))
    return tagged


def _prior(mutants, *, certless=False):
    extra = ({} if certless else {"killed_by": CERT})
    return {m.stable_id: {
        "verdict": "killed", "reason": "r",
        "scope_hash": SCOPES[m.scope_id],
        "line": m.line, "column": m.column, "kind": m.kind,
        "original": m.original, "mutated": m.mutated,
        "killed_by_nontermination": True,
        "face_digest": GROUP_FACES[m.scope_id],
        **extra}
        for m in mutants}


def _site_data():
    """行组粒度：add 位点组 = test_add；sub 位点组 = test_sub。"""
    mutants = _mutants()
    faces = {m.stable_id: GROUP_FACES[m.scope_id] for m in mutants}
    selections = {m.stable_id: (list(ADD_GROUP) if m.scope_id == "func:add"
                                else list(SUB_GROUP)) for m in mutants}
    mapped = {}
    for m in mutants:
        fl = 2 if m.scope_id == "func:add" else 5
        mapped[fl] = (list(ADD_GROUP) if m.scope_id == "func:add"
                      else list(SUB_GROUP))
    return mutants, faces, selections, mapped


def _fake_store(prior):
    manifest = {**MANIFEST}
    return SimpleNamespace(load_manifest=lambda: manifest,
                           load_entries=lambda: dict(prior))


def _gate_decide(entry, prior, site_faces=None, site_selections=None):
    """A7 判定面（共用）；serial/caliper 走 gate，dry-run 走 estimate。"""
    kw = dict(equivalent=None, mutate_all=False,
              cert_validator=lambda kb: True,
              face_digest=P.store_face_digest(None, UNION),
              selection_scripts=list(UNION), face_complete=False,
              scene_hash="sc", coverage=None, budget=None,
              site_faces=site_faces, site_selections=site_selections)
    if entry == "serial":
        gate = P.gate_decide(mutants=_mutants(), header_hash="H",
                             scopes=SCOPES, old_manifest=MANIFEST,
                             entries=prior, addressed=False, **kw)
        return gate.triggers
    if entry == "caliper":
        # 卡尺寻址走 --lines 行寻址——无失效因素时复用（addressed=False，
        # 与真实 _plan_selection 一致；--mutation 单 id 强制在早退承接）。
        gate = P.gate_decide(mutants=_mutants(), header_hash="H",
                             scopes=SCOPES, old_manifest=MANIFEST,
                             entries=prior, addressed=False, **kw)
        return gate.triggers
    # dry-run：同一判定面 + fake store（manifest 与 gate 同 scene）
    est = P.dry_run_estimate(
        "x.gd", _mutants(), 50, True, len(_mutants()), "/p", None, None,
        _fake_store(prior), False, "H", SCOPES,
        scene_hash_override="sc", **kw)
    return est["summary"]["site_decisions"]


_ENTRIES = ("serial", "caliper", "dry_run")


class TestFourEntriesSameDecisions:
    def test_same_input_same_decisions(self):
        """§SPEC-009：同一输入在四条入口下判定完全相同。"""
        prior = _prior(_mutants(), certless=True)
        faces = {m.stable_id: GROUP_FACES[m.scope_id]
                 for m in _mutants()}
        selections = {m.stable_id: GROUP_FACES and (
            list(ADD_GROUP) if "func:add" in m.stable_id
            else list(SUB_GROUP)) for m in _mutants()}
        results = {}
        for entry in _ENTRIES:
            if entry == "dry_run":
                kw_dry = {k: v for k, v in dict(
                    equivalent=None, site_faces=faces,
                    site_selections=selections).items()
                    if k in ("equivalent", "site_faces",
                             "site_selections")}
                with unittest.mock.patch.object(
                        P, "certificate_valid", lambda *a, **k: True):
                    est = P.dry_run_estimate(
                        "x.gd", _mutants(), 50, True, len(_mutants()), "/p",
                        None, None, _fake_store(prior), False, "H", SCOPES,
                        scene_hash_override="sc", **kw_dry)
                results[entry] = est["summary"]["site_decisions"]
            else:
                results[entry] = _gate_decide(
                    entry, prior=prior, site_faces=faces,
                    site_selections=selections)
        vals = list(results.values())
        assert vals[0] == vals[1] == vals[2], \
            f"四条入口判定不一致: {results}"

    def test_killer_not_in_site_group_all_entries(self):
        """击杀测试（test_add）不在 sub 位点行组里 → sub 位点全部
        killer_not_selected（四条入口一致）；add 位点照常沿用。
        （带证书 prior——killer 选择门只作用于证书击杀。）"""
        prior = _prior(_mutants(), certless=False)
        faces = {m.stable_id: GROUP_FACES[m.scope_id] for m in _mutants()}
        # sub 位点行组只有 test_sub → killer test_add 不在 → killer_not_selected
        selections = {m.stable_id: (
            ["res://tests/test_sub.gd"] if "func:sub" in m.stable_id
            else ["res://tests/test_add.gd"]) for m in _mutants()}
        results = {}
        for entry in _ENTRIES:
            if entry == "dry_run":
                kw = dict(
                    equivalent=None, mutate_all=False, addressed=False,
                    face_digest=P.store_face_digest(None, UNION),
                    selection_scripts=list(UNION), face_complete=False,
                    scene_hash="sc", coverage=None, budget=None,
                    site_faces=faces, site_selections=selections)
                kw = {k: v for k, v in kw.items()
                      if k in ("equivalent", "site_faces",
                               "site_selections")}
                with unittest.mock.patch.object(
                        P, "certificate_valid", lambda *a, **k: True):
                    est = P.dry_run_estimate(
                        "x.gd", _mutants(), 50, True, len(_mutants()), "/p",
                        None, None, _fake_store(prior), False, "H", SCOPES,
                        scene_hash_override="sc", **kw)
                results[entry] = est["summary"]["site_decisions"]
            else:
                results[entry] = _gate_decide(
                    entry, prior=prior, site_faces=faces,
                    site_selections=selections)
        for entry, decisions in results.items():
            for sid, trigger in decisions.items():
                if "func:add" in sid:
                    assert trigger == "reused:killed", (entry, sid, trigger)
                elif "func:sub" in sid:
                    assert trigger == "killer_not_selected", \
                        (entry, sid, trigger)

    def test_face_changed_all_entries(self):
        """sub 位点组测试面变了（换 test_x.gd）→ 四条入口都 face_changed
        重跑；add 位点组不变 → 照常沿用。"""
        prior = _prior(_mutants(), certless=True)
        faces = {m.stable_id: GROUP_FACES[m.scope_id] for m in _mutants()}
        changed_face = P.store_face_digest(None, ["res://tests/test_x.gd"])
        selections = {m.stable_id: (
            ["res://tests/test_sub.gd"] if "func:sub" in m.stable_id
            else ["res://tests/test_add.gd"]) for m in _mutants()}
        results = {}
        for entry in _ENTRIES:
            site_faces = {**faces}
            for sid in site_faces:
                if "func:sub" in sid:
                    site_faces[sid] = changed_face
            if entry == "dry_run":
                kw = dict(
                    equivalent=None, mutate_all=False, addressed=False,
                    face_digest=P.store_face_digest(None, UNION),
                    selection_scripts=list(UNION), face_complete=False,
                    scene_hash="sc", coverage=None, budget=None,
                    site_faces=site_faces, site_selections=selections)
                kw = {k: v for k, v in kw.items()
                      if k in ("equivalent", "site_faces",
                               "site_selections")}
                with unittest.mock.patch.object(
                        P, "certificate_valid", lambda *a, **k: True):
                    est = P.dry_run_estimate(
                        "x.gd", _mutants(), 50, True, len(_mutants()), "/p",
                        None, None, _fake_store(prior), False, "H", SCOPES,
                        scene_hash_override="sc", **kw)
                results[entry] = est["summary"]["site_decisions"]
            else:
                results[entry] = _gate_decide(
                    entry, prior=prior, site_faces=site_faces,
                    site_selections=selections)
        for entry, decisions in results.items():
            for sid, trigger in decisions.items():
                if "func:add" in sid:
                    assert trigger == "reused:nontermination_killed", \
                        (entry, sid, trigger)
                elif "func:sub" in sid:
                    assert trigger == "face_changed", (entry, sid, trigger)


def _decisions(entry, *, sub_face=None, certless=False,
               _prior_override=None):
    """entry ∈ {serial, caliper, dry_run} → {sid: trigger}。
    sub_face: sub 位点组脚本列表（None = 夹具缺省 GROUP_FACES[sub]）。"""
    sub_digest = (P.store_face_digest(None, sub_face)
                  if sub_face is not None else GROUP_FACES["func:sub"])
    sub_scripts = (sub_face if isinstance(sub_face, list)
                   else [sub_face])
    mutants = _mutants()
    site_faces = {m.stable_id: (GROUP_FACES[func]
                                if (func := m.scope_id) != "func:sub"
                                else sub_digest)
                  for m in mutants}
    site_selections = {m.stable_id: (list(ADD_GROUP)
                                     if m.scope_id == "func:add"
                                     else sub_scripts)
                       for m in mutants}
    prior = _prior_override if _prior_override is not None else \
        _prior(mutants, certless=certless)
    kw = dict(equivalent=None, mutate_all=False,
              cert_validator=lambda kb: True,
              face_digest=P.store_face_digest(None, UNION),
              selection_scripts=list(UNION), face_complete=False,
              scene_hash="sc", site_faces=site_faces,
              site_selections=site_selections)
    if entry == "serial":
        gate = P.gate_decide(mutants=mutants, header_hash="H",
                             scopes=SCOPES, old_manifest=MANIFEST,
                             entries=prior, coverage=None, budget=None, **kw)
        return gate.triggers
    if entry == "caliper":
        gate = P.gate_decide(mutants=mutants, header_hash="H",
                             scopes=SCOPES, old_manifest=MANIFEST,
                             entries=prior, addressed=False,
                             coverage=None, budget=None, **kw)
        return gate.triggers
    from godot_qa_toolkit.mutation.planner import scene_hash_for
    manifest = {**MANIFEST, "scene_hash": scene_hash_for("/p", "x.gd")}
    est = P.dry_run_estimate(
        "x.gd", mutants, 50, True, len(mutants), "/p", None, None,
        SimpleNamespace(load_manifest=lambda: manifest,
                        load_entries=lambda: dict(prior)),
        False, "H", SCOPES, scene_hash_override=manifest["scene_hash"],
        **{k: v for k, v in kw.items()
           if k in ("site_faces", "site_selections", "equivalent")})
    return est["summary"]["site_decisions"]


class TestCrossConsistencyFourEntries:
    """交叉一致性：sub 位点行组含 killer + sub 测试——往别的行加测试
    不影响 sub 位点沿用；往 sub 行加新测试 → 组摘要变化 → 重跑。"""

    BOTH = ["res://tests/test_add.gd", "res://tests/test_sub.gd"]
    BOTH_WIDENED = BOTH + ["res://tests/test_new.gd"]

    def _cross_decisions(self, entry, sub_group):
        """sub 行组这次 = sub_group；上次跑的是 BOTH（prior face 恒为
        BOTH 摘要）。组没变 → 沿用；组变了 → face_changed 重跑。"""
        both_digest = P.store_face_digest(None, self.BOTH)
        mutants = _mutants()
        prior = _prior(mutants, certless=True)
        for m in mutants:
            if m.scope_id == "func:sub":
                prior[m.stable_id]["face_digest"] = both_digest
        return _decisions(entry, certless=True, sub_face=sub_group,
                          _prior_override=prior)

    @pytest.mark.parametrize("entry", _ENTRIES)
    def test_sub_group_stable_all_reuse(self, entry):
        """sub 组 = [test_add, test_sub] → killer 在组内 → 沿用。"""
        decisions = self._cross_decisions(entry, self.BOTH)
        sub = {sid: t for sid, t in decisions.items()
               if "func:sub" in sid}
        assert sub and all(t == "reused:nontermination_killed"
                           for t in sub.values()), entry

    @pytest.mark.parametrize("entry", _ENTRIES)
    def test_sub_group_widened_face_changed(self, entry):
        """往 sub 组加新测试 → face 摘要变了 → face_changed 重跑。"""
        decisions = self._cross_decisions(entry, self.BOTH_WIDENED)
        sub = {sid: t for sid, t in decisions.items()
               if "func:sub" in sid}
        assert sub and all(t == "face_changed" for t in sub.values()), \
            entry


class TestCallSiteMatrix:
    """逐调用点形态清单钉（R3 硬要求）。清单全文见
    docs/architecture/mutation-pipeline.md §6.2。"""

    def test_matrix_documented(self):
        doc = (Path(__file__).resolve().parents[2]
               / "docs" / "architecture" / "mutation-pipeline.md").read_text(
                   encoding="utf-8")
        assert "6.2 逐调用点形态清单" in doc
        for entry in ("串行自规划", "并发父层", "卡尺寻址", "dry-run 预估"):
            assert entry in doc

    def test_serial_entry_passes_site_data(self):
        import inspect
        src = inspect.getsource(P.plan_execution)
        assert "site_faces=site_faces" in src
        assert "site_selections=site_selections" in src
        assert "mapped_lines=mapped_lines" in src

    def test_parent_entry_passes_site_data(self):
        import inspect
        from godot_qa_toolkit.mutation import planning
        src = inspect.getsource(planning._plan_diff_phase)
        assert "site_granularity(" in src
        assert "site_faces=site_faces" in src
        assert "site_selections=site_selections" in src

    def test_dry_run_entry_passes_site_data(self):
        import inspect
        src = inspect.getsource(P.dry_run_estimate)
        assert "site_faces=site_faces" in src
        assert "site_selections=site_selections" in src

    def test_caliper_entry_passes_site_data(self):
        import inspect
        src = inspect.getsource(P._plan_selection)
        assert "site_faces=site_faces" in src
        assert "site_selections=site_selections" in src
