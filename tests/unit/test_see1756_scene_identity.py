"""SEE-1756 C3：挂着该脚本的场景文件的内容哈希并入位点身份。

钉死的语义：
- scene_mount_hash = 项目内 ext_resource 指向该脚本的 .tscn/.tres 内容
  sha1 排序集的联合哈希；场景内容一改 → 哈希变 → 该脚本全部位点重跑
  一次，触发器 scene_changed；无关场景变化不触发（P7 修复）。
- manifest 记录 scene_hash；旧 manifest 无该键 = 一次性 scene_changed
  重跑（与版本 bump 的既有一次性窗口同向）。
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from godot_qa_toolkit.mutation.diffengine import plan_diff
from godot_qa_toolkit.mutation.identity import scene_mount_hash
from godot_qa_toolkit.mutation.ops import _collect_mutations
from godot_qa_toolkit.mutation.resume2 import ResumeStoreV2
from godot_qa_toolkit.mutation.scopemanifest import build_manifest

SRC = "func add(a, b):\n\treturn a + b\n"
SCENE_V1 = (
    "[gd_scene load_steps=2 format=3]\n\n"
    "[ext_resource type=\"Script\" path=\"res://calc.gd\" id=\"1\"]\n\n"
    "[node name=\"Root\" type=\"Node\"]\nscript = ExtResource(\"1\")\n")
SCENE_V2 = SCENE_V1.replace("name=\"Root\"", "name=\"Renamed\"")
OTHER_SCENE = (
    "[gd_scene load_steps=2 format=3]\n\n"
    "[ext_resource type=\"Script\" path=\"res://other.gd\" id=\"1\"]\n")


def _proj(tmp_path):
    root = tmp_path / "proj"
    (root / "scenes").mkdir(parents=True)
    (root / "calc.gd").write_text(SRC)
    (root / "scenes" / "main.tscn").write_text(SCENE_V1)
    (root / "scenes" / "other.tscn").write_text(OTHER_SCENE)
    return root


def _mutants():
    _, _, tagged, _ = build_manifest(SRC, "x.gd",
                                     _collect_mutations(SRC, "x.gd"))
    return tagged


MANIFEST = {"header_hash": "H", "scopes": {"func:add": "S1"}}


class TestSceneMountHash:
    def test_mounted_scene_content_changes_hash(self, tmp_path):
        root = _proj(tmp_path)
        h1 = scene_mount_hash(str(root), "res://calc.gd")
        (root / "scenes" / "main.tscn").write_text(SCENE_V2)
        h2 = scene_mount_hash(str(root), "res://calc.gd")
        assert h1 != h2, "挂载场景内容变化必须改变场景哈希"

    def test_unrelated_scene_change_does_not_affect(self, tmp_path):
        root = _proj(tmp_path)
        h1 = scene_mount_hash(str(root), "res://calc.gd")
        (root / "scenes" / "other.tscn").write_text(
            OTHER_SCENE + "# touched\n")
        assert scene_mount_hash(str(root), "res://calc.gd") == h1

    def test_unmount_changes_hash(self, tmp_path):
        root = _proj(tmp_path)
        h1 = scene_mount_hash(str(root), "res://calc.gd")
        (root / "scenes" / "main.tscn").unlink()
        assert scene_mount_hash(str(root), "res://calc.gd") != h1

    def test_unmounted_script_has_stable_hash(self, tmp_path):
        root = _proj(tmp_path)
        h1 = scene_mount_hash(str(root), "res://other.gd")
        assert scene_mount_hash(str(root), "res://other.gd") == h1

    def test_scene_res_identified(self, tmp_path):
        """ext_resource 指向目标脚本的场景才算挂载场景。"""
        root = _proj(tmp_path)
        (root / "scenes" / "main.tscn").write_text(SCENE_V2)
        h_calc = scene_mount_hash(str(root), "res://calc.gd")
        h_other = scene_mount_hash(str(root), "res://other.gd")
        assert h_calc != h_other


class TestSceneChangedTrigger:
    def _plan(self, old_scene, current_scene):
        mutants = _mutants()
        old = {**MANIFEST, "scene_hash": old_scene}
        prior = {m.stable_id: {
            "verdict": "killed", "reason": "r", "scope_hash": "S1",
            "line": m.line, "column": m.column, "kind": m.kind,
            "original": m.original, "mutated": m.mutated,
            "killed_by": [{"test_name": "t",
                           "script_path": "res://tests/t.gd"}],
            "face_digest": "f"} for m in mutants}
        return plan_diff("H", {"func:add": "S1"}, old, mutants, prior,
                         scene_hash=current_scene, face_digest="f",
                         face_complete=True)

    def test_scene_change_reruns_all_sites(self):
        plan = self._plan("scene-sha-1", "scene-sha-2")
        assert plan.triggers and \
            set(plan.triggers.values()) == {"scene_changed"}
        assert plan.reused == {}

    def test_same_scene_keeps_reuse(self):
        plan = self._plan("scene-sha-1", "scene-sha-1")
        assert plan.reused and set(plan.triggers.values()) == \
            {"reused:killed"}

    def test_old_manifest_without_scene_key_reruns_once(self):
        mutants = _mutants()
        prior = {m.stable_id: {
            "verdict": "killed", "reason": "r", "scope_hash": "S1",
            "line": m.line, "column": m.column, "kind": m.kind,
            "original": m.original, "mutated": m.mutated,
            "killed_by": [{"test_name": "t",
                           "script_path": "res://tests/t.gd"}],
            "face_digest": "f"} for m in mutants}
        plan = plan_diff("H", {"func:add": "S1"}, dict(MANIFEST), mutants,
                         prior, scene_hash="scene-sha", face_digest="f",
                         face_complete=True)
        assert set(plan.triggers.values()) == {"scene_changed"}


class TestManifestCarriesSceneHash:
    def test_manifest_echoes_scene_hash(self, tmp_path):
        proj = _proj(tmp_path)
        store = ResumeStoreV2(str(proj), str(proj / "calc.gd"), None,
                              scene_hash="scene-sha-9")
        store.ensure_store_dir()
        assert store.write_manifest("H", {"func:add": "S"}, "sha", "calc.gd")
        doc = store.load_manifest()
        assert doc["scene_hash"] == "scene-sha-9"
