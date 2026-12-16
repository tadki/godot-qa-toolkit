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
from godot_qa_toolkit.mutation.resume2 import (
    SCHEMA_V2,
    ResumeStoreV2,
    file_key,
)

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
        monkeypatch.setattr(resume2_mod, "OPS_VERSION", "see1756/7")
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
