"""SEE-1756 A1：续跑键去测试面——账本按「生产文件 + 算子版本 + 引擎二进制
+ 身份包」定位。

钉死的语义：
- file_key 不含 tests_glob：测试面一变（新增/删除测试脚本、换选面），
  账本目录不变，差分逐位点判定沿用（P1 修复：不再整面重跑）；
- OPS_VERSION / binary_kind / identity_sha 任一漂移 → 键变（旧账本不再命中）。
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

import godot_qa_toolkit.mutation.resume2 as resume2_mod
from godot_qa_toolkit.mutation.diffengine import plan_diff
from godot_qa_toolkit.mutation.ops import _collect_mutations
from godot_qa_toolkit.mutation.resume2 import (
    SCHEMA_V2,
    ResumeStoreV2,
    file_key,
)
from godot_qa_toolkit.mutation.scopemanifest import build_manifest

SRC = "func add(a, b):\n\treturn a + b\n"


def _proj(tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir(parents=True)
    (proj / "calc.gd").write_text(SRC)
    return proj


def _identity(**overrides):
    base = {"inject_scheme": "disk-farm/1", "ops_version": "v",
            "godot_version": "4.6.2", "boot_wiring_hash": "w",
            "gut_addon_hash": "g", "binary_kind": "linux"}
    return {**base, **overrides}


class TestFileKeyExcludesTestFace:
    def test_same_file_identity_different_glob_same_key(self, tmp_path):
        proj = _proj(tmp_path)
        k1 = file_key(str(proj), str(proj / "calc.gd"), "res://tests/a/")
        k2 = file_key(str(proj), str(proj / "calc.gd"), "res://tests/b/")
        k3 = file_key(str(proj), str(proj / "calc.gd"), None)
        assert k1 == k2 == k3, "键不含测试面：换选面目录/全脸不换键"

    def test_ops_version_change_changes_key(self, tmp_path, monkeypatch):
        proj = _proj(tmp_path)
        k1 = file_key(str(proj), str(proj / "calc.gd"), "res://tests/")
        monkeypatch.setattr(resume2_mod, "OPS_VERSION", "see9999/0")
        k2 = file_key(str(proj), str(proj / "calc.gd"), "res://tests/")
        assert k1 != k2

    def test_binary_kind_change_changes_key(self, tmp_path):
        proj = _proj(tmp_path)
        k1 = file_key(str(proj), str(proj / "calc.gd"), "res://tests/",
                      binary_kind="linux")
        k2 = file_key(str(proj), str(proj / "calc.gd"), "res://tests/",
                      binary_kind="win64")
        assert k1 != k2

    def test_identity_sha_change_changes_key(self, tmp_path):
        proj = _proj(tmp_path)
        k1 = file_key(str(proj), str(proj / "calc.gd"), "res://tests/",
                      identity_sha="id-1")
        k2 = file_key(str(proj), str(proj / "calc.gd"), "res://tests/",
                      identity_sha="id-2")
        k3 = file_key(str(proj), str(proj / "calc.gd"), "res://tests/",
                      identity_sha="id-1")
        assert k1 != k2
        assert k1 == k3


class TestStoreLocationFollowsIdentityOnly:
    def test_store_dir_stable_across_glob_change(self, tmp_path):
        proj = _proj(tmp_path)
        s1 = ResumeStoreV2(str(proj), str(proj / "calc.gd"), "res://tests/a/",
                           identity=_identity())
        s2 = ResumeStoreV2(str(proj), str(proj / "calc.gd"), "res://tests/b/",
                           identity=_identity())
        assert s1.store_dir == s2.store_dir

    def test_store_dir_moves_with_identity(self, tmp_path):
        proj = _proj(tmp_path)
        s1 = ResumeStoreV2(str(proj), str(proj / "calc.gd"), "res://tests/",
                           identity=_identity(boot_wiring_hash="w1"))
        s2 = ResumeStoreV2(str(proj), str(proj / "calc.gd"), "res://tests/",
                           identity=_identity(boot_wiring_hash="w2"))
        assert s1.store_dir != s2.store_dir

    def test_manifest_reuse_after_new_test_script(self, tmp_path):
        """首跑落库 → 新增一个测试脚本（tests_glob 变）→ 同一账本仍可读。"""
        proj = _proj(tmp_path)
        s1 = ResumeStoreV2(str(proj), str(proj / "calc.gd"),
                           "res://tests/old/",
                           identity=_identity())
        s1.ensure_store_dir()
        assert s1.write_manifest("H", {"func:add": "S"}, "sha", "calc.gd")
        s1.record_entry({"id": "x.gd#func:add#1", "verdict": "killed",
                         "schema": SCHEMA_V2, "file_key": s1.key})
        # 新测试脚本映射后 materialize 出新选择目录
        s2 = ResumeStoreV2(str(proj), str(proj / "calc.gd"),
                           "res://tests/new/",
                           identity=_identity())
        assert s2.load_manifest() is not None, "换测试面后账本仍按新键命中"
        assert "x.gd#func:add#1" in s2.load_entries()


CERT = [{"test_name": "test_a", "script_path": "res://tests/test_a.gd",
         "schema": "killer-cert/5", "killer_sha1": "k", "deps_sha1": "d"}]


def _mutants():
    _, _, tagged, _ = build_manifest(SRC, "x.gd",
                                     _collect_mutations(SRC, "x.gd"))
    return tagged


def _first_mutant():
    return _mutants()[0]


MANIFEST = {"header_hash": "H", "scopes": {}}
SCOPES = {"func:add": "S1"}


def _prior(m, verdict="killed", **extra):
    return {"verdict": verdict, "reason": "r",
            "scope_hash": "S1", "line": m.line, "column": m.column,
            "kind": m.kind, "original": m.original, "mutated": m.mutated,
            **extra}


class TestKillerSelectionGate:
    """A2：证书里的每个击杀测试必须在本次选面，否则重跑。"""

    def _plan(self, selection_scripts=None, face_complete=False, **extra):
        m = _first_mutant()
        prior = {m.stable_id: _prior(m, killed_by=CERT, **extra)}
        manifest = {**MANIFEST, "scopes": SCOPES}
        return plan_diff("H", SCOPES, manifest, _mutants(), prior,
                         selection_scripts=selection_scripts,
                         face_complete=face_complete)

    def test_killer_not_in_selection_reruns(self):
        plan = self._plan(selection_scripts=["res://tests/other.gd"])
        sid = _first_mutant().stable_id
        assert plan.triggers[sid] == "killer_not_selected"
        assert sid not in plan.reused

    def test_killer_in_selection_reuses(self):
        plan = self._plan(selection_scripts=["res://tests/test_a.gd"])
        sid = _first_mutant().stable_id
        assert plan.triggers[sid] == "reused:killed"

    def test_unknown_face_reruns_conservatively(self):
        plan = self._plan(selection_scripts=None)
        assert _first_mutant().stable_id not in plan.reused

    def test_full_face_passes_gate(self):
        plan = self._plan(face_complete=True)
        assert _first_mutant().stable_id in plan.reused


class TestFaceDigestReuse:
    """A3：无证书沿用逐位点比较测试面摘要。"""

    def _plan(self, current_face="face-1", verdict="killed", **extra):
        m = _first_mutant()
        prior = {m.stable_id: _prior(m, verdict,
                                     killed_by_nontermination=True,
                                     face_digest="face-1", **extra)}
        manifest = {**MANIFEST, "scopes": SCOPES}
        return plan_diff("H", SCOPES, manifest, _mutants(), prior,
                         face_digest=current_face)

    def test_matching_face_reuses_nontermination_kill(self):
        plan = self._plan()
        sid = _first_mutant().stable_id
        assert plan.triggers[sid] == "reused:nontermination_killed"

    def test_changed_face_reruns(self):
        plan = self._plan(current_face="face-2")
        sid = _first_mutant().stable_id
        assert plan.triggers[sid] == "face_changed"

    def test_unknown_current_face_reruns(self):
        plan = self._plan(current_face=None)
        assert _first_mutant().stable_id not in plan.reused

    def test_suspect_reuse_also_compares_face(self):
        plan = self._plan(verdict="suspect", current_face="face-2")
        assert plan.triggers[_first_mutant().stable_id] == "face_changed"

    def test_invalid_mutant_ignores_face(self):
        m = _first_mutant()
        prior = {m.stable_id: _prior(m, "invalid_mutant")}
        plan = plan_diff("H", SCOPES, {**MANIFEST, "scopes": SCOPES},
                         _mutants(), prior, face_digest="face-9")
        assert plan.triggers[m.stable_id] == "reused:invalid_mutant"


def _mutants_on(src, lines):
    """指定行集上的位点（行级测试组粒度钉用）。"""
    tagged = build_manifest(src, "x.gd", _collect_mutations(src, "x.gd"))[2]
    return [m for m in tagged if m.line in set(lines)]


class TestPerSiteGranularity:
    """契约 5 粒度补强：选面门与测试面摘要按「该位点真正会跑的测试组」
    算，不按文件并集算（2026-12-16 首轮复核补强）。"""

    SRC2 = ("func add(a, b):\n"
            "\treturn a + b\n"
            "\n"
            "func sub(a, b):\n"
            "\treturn a - b\n")

    def _tagged(self):
        return build_manifest(self.SRC2, "x.gd",
                              _collect_mutations(self.SRC2, "x.gd"))[2]

    def _plan(self, site_faces=None, site_selections=None):
        mutants = self._tagged()
        add = _mutants()[0]
        prior = {}
        for m in mutants:
            prior[m.stable_id] = _prior(
                m, killed_by=CERT_KNOWN, killed_by_nontermination=True,
                face_digest="face-add")
        return plan_diff("H", {"func:add": "S1", "func:sub": "S2"},
                         {"header_hash": "H", "scopes": {"func:add": "S1",
                                                         "func:sub": "S2"},
                          "scene_hash": "sc"},
                         mutants, prior, face_digest="face-add",
                         selection_scripts=UNION_SCRIPTS,
                         face_complete=False, scene_hash="sc",
                         site_faces=site_faces, site_selections=site_selections)


CERT_KNOWN = [{"test_name": "test_a",
               "script_path": "res://tests/test_a.gd",
               "schema": "killer-cert/5", "killer_sha1": "k",
               "deps_sha1": "d"}]
UNION_SCRIPTS = ["res://tests/test_a.gd", "res://tests/test_b.gd"]


class TestPerSiteSelectionGate:
    def test_killer_in_union_but_not_in_site_group_reruns(self):
        mutants = build_manifest(
            "func add(a, b):\n\treturn a + b\n\nfunc sub(a, b):\n"
            "\treturn a - b\n", "x.gd",
            _collect_mutations("func add(a, b):\n\treturn a + b\n\n"
                               "func sub(a, b):\n\treturn a - b\n",
                               "x.gd"))[2]
        prior = {m.stable_id: _prior(
                m, killed_by=CERT_KNOWN, killed_by_nontermination=True,
                face_digest="f-add",
                scope_hash=("S1" if m.scope_id == "func:add" else "S2"))
                 for m in mutants}
        site_faces = {m.stable_id: "f-add" for m in mutants}
        site_selections = {m.stable_id: ["res://tests/test_b.gd"]
                           if m.scope_id == "func:sub"
                           else ["res://tests/test_a.gd"] for m in mutants}
        plan = plan_diff("H", {"func:add": "S1", "func:sub": "S2"},
                         {"header_hash": "H",
                          "scopes": {"func:add": "S1", "func:sub": "S2"},
                          "scene_hash": "sc"},
                         mutants, prior,
                         selection_scripts=UNION_SCRIPTS,
                         face_digest="f-add", scene_hash="sc",
                         site_faces=site_faces,
                         site_selections=site_selections)
        sub_ids = [m.stable_id for m in mutants if m.scope_id == "func:sub"]
        assert all(plan.triggers[s] == "killer_not_selected" for s in sub_ids)
        add_ids = [m.stable_id for m in mutants if m.scope_id == "func:add"]
        assert all(plan.triggers[s] == "reused:killed" for s in add_ids)

    def test_face_change_only_when_site_group_changes(self):
        mutants = build_manifest(
            "func add(a, b):\n\treturn a + b\n\nfunc sub(a, b):\n"
            "\treturn a - b\n", "x.gd",
            _collect_mutations("func add(a, b):\n\treturn a + b\n\n"
                               "func sub(a, b):\n\treturn a - b\n",
                               "x.gd"))[2]
        prior = {m.stable_id: _prior(m, killed_by_nontermination=True,
                                     face_digest="face-add",
                                     scope_hash=("S1" if m.scope_id
                                                 == "func:add" else "S2"))
                 for m in mutants}
        site_faces = {m.stable_id: "face-add"
                      if m.scope_id == "func:add" else "face-sub"
                      for m in mutants}
        plan = plan_diff("H", {"func:add": "S1", "func:sub": "S2"},
                         {"header_hash": "H",
                          "scopes": {"func:add": "S1", "func:sub": "S2"},
                          "scene_hash": "sc"},
                         mutants, prior, face_digest="face-add",
                         scene_hash="sc", site_faces=site_faces)
        add_ids = [m.stable_id for m in mutants if m.scope_id == "func:add"]
        sub_ids = [m.stable_id for m in mutants if m.scope_id == "func:sub"]
        assert all(plan.triggers[s] == "reused:nontermination_killed"
                   for s in add_ids), "别的组加测试不影响本组沿用"
        assert all(plan.triggers[s] == "face_changed" for s in sub_ids), \
            "本组摘要变了才重跑"
