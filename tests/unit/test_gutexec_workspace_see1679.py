"""SEE-1679 M3 hardener——``gutexec.workspace`` 建槽原语与 ``host_gd``
宿主旋钮行为钉（快车道，tmp 夹具）。

钉住 fail-loud 契约：`.qa-cache` 自忽略写失败、槽目录建不出、影子树填充
失败（半成品清理）、分域影子根（win64 → 项目内同盘 / linux → ext4 农场）、
`.godot` 哨兵、内容指纹缺席诚实归 None、宿主旋钮非法 env 诚实回落缺省
——错误实现会让本文件变红。
"""

import os
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from godot_qa_toolkit.gutexec import (
    SlotProvisionError,
    Workspace,
    create_slot,
)
from godot_qa_toolkit.gutexec.host_gd import (
    DEFAULT_BAIL_CHUNK,
    DEFAULT_HOST_WAIT_MS,
    ENV_BAIL_CHUNK,
    ENV_HOST_WAIT,
    resolve_bail_chunk,
    resolve_host_wait_ms,
)
from godot_qa_toolkit.gutexec.workspace import (
    FARM_DIRNAME,
    POOL_DIRNAME,
    binary_domain_root,
    godot_sentinel,
    sha1_file,
    stat_record,
)


@pytest.fixture
def project(tmp_path):
    p = tmp_path / "proj"
    (p / "sub").mkdir(parents=True)
    (p / "sub" / "a.gd").write_text("extends RefCounted\n", encoding="utf-8")
    return p


class TestShadowPrimitives:
    def test_sha1_file_missing_is_none(self, tmp_path):
        assert sha1_file(tmp_path / "nope.gd") is None

    def test_stat_record_missing_is_none(self, tmp_path):
        assert stat_record(tmp_path / "nope.gd") is None

    def test_stat_record_carries_size_mtime_inode(self, tmp_path):
        f = tmp_path / "f.gd"
        f.write_text("x", encoding="utf-8")
        rec = stat_record(f)
        assert rec["size"] == 1
        assert {"size", "mtime_ns", "inode"} <= set(rec)

    def test_binary_domain_root_linux_is_ext4_farm(self, project):
        root = binary_domain_root(str(project), "linux")
        assert root.parent.name == FARM_DIRNAME
        assert len(root.name) == 12

    def test_binary_domain_root_win64_stays_on_project_disk(self, project):
        root = binary_domain_root(str(project), "win64")
        assert POOL_DIRNAME in str(root)
        assert str(project) in str(root)

    def test_create_slot_populates_tree_and_reports_stats(self, project,
                                                          tmp_path):
        slot_dir = tmp_path / "slot-a"
        root, stats = create_slot(str(project), "linux", slot_dir=slot_dir)
        assert root == slot_dir
        assert (slot_dir / "sub" / "a.gd").is_file()
        assert stats["slot_id"] == "slot-a"
        assert stats["linked"] + stats["copied"] >= 1
        assert (project / ".qa-cache" / ".gitignore").read_text(
            encoding="utf-8").strip() == "*"

    def test_create_slot_without_dir_goes_to_domain_root(self, project):
        root, stats = create_slot(str(project), "linux", slot_dir=None)
        try:
            assert FARM_DIRNAME in str(root)
            assert stats["root"] == str(root)
        finally:
            # 共享农场根卫生：连 slug 目录一起清走，不给其它用例/机器留空目录
            shutil.rmtree(binary_domain_root(str(project), "linux"),
                          ignore_errors=True)

    @pytest.mark.skipif(os.geteuid() == 0,
                        reason="root ignores permission bits; the "
                               "chmod-restriction cannot be constructed")
    def test_unwritable_slot_base_is_slot_provision_error(self, project,
                                                          monkeypatch,
                                                          tmp_path):
        import tempfile as tempfile_mod
        readonly = tmp_path / "readonly"
        readonly.mkdir()
        readonly.chmod(0o500)
        monkeypatch.setattr(tempfile_mod, "gettempdir",
                            lambda: str(readonly))
        try:
            with pytest.raises(SlotProvisionError, match="shadow slot dir"):
                create_slot(str(project), "linux", slot_dir=None)
        finally:
            readonly.chmod(0o700)

    @pytest.mark.skipif(os.geteuid() == 0,
                        reason="root ignores permission bits; the "
                               "chmod-restriction cannot be constructed")
    def test_populate_failure_cleans_half_baked_slot(self, project, tmp_path):
        (project / "locked").mkdir()
        (project / "locked" / "x.gd").write_text("x", encoding="utf-8")
        (project / "locked").chmod(0o000)
        slot_dir = tmp_path / "slot-b"
        try:
            with pytest.raises(SlotProvisionError, match="populate failed"):
                create_slot(str(project), "linux", slot_dir=slot_dir)
            assert not slot_dir.exists(), "半成品槽必须清理"
        finally:
            (project / "locked").chmod(0o700)

    @pytest.mark.skipif(os.geteuid() == 0,
                        reason="root ignores permission bits; the "
                               "chmod-restriction cannot be constructed")
    def test_qa_cache_self_ignore_failure_is_fail_loud(self, tmp_path):
        readonly = tmp_path / "ro-proj"
        readonly.mkdir()
        readonly.chmod(0o500)
        try:
            with pytest.raises(SlotProvisionError, match="self-ignore"):
                create_slot(str(readonly), "linux",
                            slot_dir=tmp_path / "slot-c")
        finally:
            readonly.chmod(0o700)


class TestGodotSentinel:
    def test_missing_godot_tree_reports_absent(self, project):
        assert godot_sentinel(str(project)) == {"present": False}

    def test_present_godot_tree_reports_signatures(self, project):
        g = project / ".godot"
        g.mkdir()
        (g / "uid_cache.bin").write_text("u", encoding="utf-8")
        (g / "global_script_class_cache.cfg").write_text("c",
                                                         encoding="utf-8")
        (g / "imported").mkdir()
        sig = godot_sentinel(str(project))
        assert sig["present"] is True
        assert sig["uid_cache"] is not None
        assert sig["class_cache"] is not None
        assert sig["imported"] is not None


class TestWorkspaceContract:
    def test_slot_gate_anchor_is_real_root_m2_contract(self, tmp_path):
        w = Workspace.slot(project_root="/real/root", slot_root="/slot/x")
        assert w.gate_anchor == "/real/root", \
            "M2 §SPEC-018：槽工作区冷腿闸锚必须回落真实仓根"
        assert w.exec_root == "/slot/x"

    def test_explicit_gate_root_beats_default(self, tmp_path):
        w = Workspace(project_root="/real/root", slot_root="/slot/x",
                      gate_root="/qa/gate")
        assert w.gate_anchor == "/qa/gate"


class TestHostKnobs:
    def test_non_positive_env_falls_back_to_default(self, monkeypatch):
        """env 解析成功但非正整数（0/负数）必须诚实回落缺省——不得直接
        透传解析值。"""
        monkeypatch.setenv(ENV_HOST_WAIT, "0")
        monkeypatch.setenv(ENV_BAIL_CHUNK, "-3")
        assert resolve_host_wait_ms() == DEFAULT_HOST_WAIT_MS
        assert resolve_bail_chunk() == DEFAULT_BAIL_CHUNK

    def test_non_numeric_env_falls_back_to_default(self, monkeypatch):
        monkeypatch.setenv(ENV_HOST_WAIT, "not-a-number")
        monkeypatch.setenv(ENV_BAIL_CHUNK, "")
        assert resolve_host_wait_ms() == DEFAULT_HOST_WAIT_MS
        assert resolve_bail_chunk() == DEFAULT_BAIL_CHUNK

    def test_valid_env_wins_over_default(self, monkeypatch):
        monkeypatch.setenv(ENV_HOST_WAIT, "250")
        monkeypatch.setenv(ENV_BAIL_CHUNK, "7")
        assert resolve_host_wait_ms() == 250
        assert resolve_bail_chunk() == 7

    def test_explicit_flag_wins_over_env(self, monkeypatch):
        monkeypatch.setenv(ENV_HOST_WAIT, "250")
        monkeypatch.setenv(ENV_BAIL_CHUNK, "7")
        assert resolve_host_wait_ms(99) == 99
        assert resolve_bail_chunk(3) == 3
