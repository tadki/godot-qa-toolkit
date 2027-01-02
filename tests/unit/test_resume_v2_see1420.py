"""§SPEC-1420-05：resume v2 store 单测（per-file manifest 索引层 + per-mutant
条目保留；原子写；毒条目拒收；信封/全签名校验失败告警拒复用；v1 不读不写
不删、显式披露）。
"""

from godot_qa_toolkit.mutation import runner_batch  # noqa: E402,F401 — SEE-1831② 补丁宿主随定义模块（E4a 可见）

import json
import sys
from pathlib import Path


from godot_qa_toolkit.mutation import runner as mrunner
from godot_qa_toolkit.mutation.ops import OPS_VERSION, _collect_mutations
from godot_qa_toolkit.mutation.resume2 import (
    RESUME_V1_DIRNAME,
    RESUME_V2_DIRNAME,
    SCHEMA_V2,
    ResumeStoreV2,
    file_key,
)
import godot_qa_toolkit.gutexec.cold as _gqt_cold
from tests.support.gut_leg_fake import wrap_gut_fake as _wrap_gut_fake

TARGET_SRC = ("func add(a, b):\n"
              "\treturn a + b\n")


def _write_project(tmp_path, src=TARGET_SRC):
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "addons" / "gut").mkdir(parents=True)
    (proj / "addons" / "gut" / "gut_cmdln.gd").write_text("# stub")
    target = proj / "calc.gd"
    target.write_text(src)
    return proj, target


def _entry(i=1, verdict="killed"):
    return {"id": f"calc.gd#add#{i}", "scope_id": "add", "scope_hash": "S",
            "line": 2, "column": 11, "kind": "AOR", "original": "+",
            "mutated": "-", "verdict": verdict, "reason": "r",
            "timeout_streak": 0}


class TestStoreLayout:
    def test_store_dir_shape(self, tmp_path):
        proj, target = _write_project(tmp_path)
        store = ResumeStoreV2(str(proj), str(target), "res://tests/")
        assert RESUME_V2_DIRNAME in str(store.store_dir)
        assert store.manifest_path.name == "manifest.json"
        assert store.entry_path("calc.gd#add#1").name.endswith(".json")

    def test_file_key_excludes_budget_and_test_face(self, tmp_path):
        """D6：budget 不进 v2 file-key（预算是执行上限不是身份）；D6 负面
        清单：--mutation-warning / --timeout-factor 无从进入 key 签名。
        SEE-1756 A1：tests_glob 也不再进键（测试面变化不作废账本）。"""
        proj, target = _write_project(tmp_path)
        k1 = file_key(str(proj), str(target), "res://tests/", "linux")
        k2 = file_key(str(proj), str(target), "res://tests/", "linux")
        assert k1 == k2
        # binary 是身份成分；glob / 预算无关
        assert k1 != file_key(str(proj), str(target), "res://tests/", "win64")
        assert k1 == file_key(str(proj), str(target), "res://tests/x/",
                              "linux")

    def test_manifest_roundtrip_and_schema_echo(self, tmp_path):
        proj, target = _write_project(tmp_path)
        store = ResumeStoreV2(str(proj), str(target), "res://tests/")
        assert store.write_manifest("H1", {"add": "S1"}, "SHA", "calc.gd")
        doc = json.loads(store.manifest_path.read_text(encoding="utf-8"))
        assert doc["schema"] == SCHEMA_V2
        assert doc["ops_version"] == OPS_VERSION
        assert doc["header_hash"] == "H1"
        assert doc["scopes"] == {"add": "S1"}
        assert store.load_manifest()["header_hash"] == "H1"

    def test_entry_roundtrip_and_load(self, tmp_path):
        proj, target = _write_project(tmp_path)
        store = ResumeStoreV2(str(proj), str(target), "res://tests/")
        assert store.record_entry(_entry()) is True
        entries = store.load_entries()
        assert list(entries) == ["calc.gd#add#1"]
        assert entries["calc.gd#add#1"]["verdict"] == "killed"

    def test_corrupt_manifest_degrades_to_none(self, tmp_path):
        proj, target = _write_project(tmp_path)
        store = ResumeStoreV2(str(proj), str(target), "res://tests/")
        store.ensure_store_dir()
        store.manifest_path.write_text("{broken", encoding="utf-8")
        assert store.load_manifest() is None

    def test_wrong_schema_manifest_degrades(self, tmp_path):
        proj, target = _write_project(tmp_path)
        store = ResumeStoreV2(str(proj), str(target), "res://tests/")
        store.ensure_store_dir()
        store.manifest_path.write_text(
            json.dumps({"schema": "see1400-resume/1", "file_key": store.key}),
            encoding="utf-8")
        assert store.load_manifest() is None


class TestPoisonEntries:
    def test_launch_failure_entry_rejected_on_record(self, tmp_path):
        proj, target = _write_project(tmp_path)
        store = ResumeStoreV2(str(proj), str(target), "res://tests/")
        poison = _entry(verdict="run_error")
        poison["reason"] = "disk injection failed for res://x.gd: slot lost"
        assert store.record_entry(poison) is False
        assert store.load_entries() == {}

    def test_launch_failure_entry_rejected_on_load(self, tmp_path):
        proj, target = _write_project(tmp_path)
        store = ResumeStoreV2(str(proj), str(target), "res://tests/")
        store.ensure_store_dir()
        # 模拟修复前断连期落盘的存量毒条目
        p = store.entry_path("calc.gd#add#1")
        p.write_text(json.dumps({"schema": SCHEMA_V2, "file_key": store.key,
                                 **_entry(verdict="run_error"),
                                 "reason": "godot launch failed (tests did "
                                           "not run): x"}),
                     encoding="utf-8")
        assert store.load_entries() == {}

    def test_tampered_envelope_rejected_on_load(self, tmp_path):
        """信封漂移（file_key 不符）= 条目被拷贝/换位——按无数据处理。"""
        proj, target = _write_project(tmp_path)
        store = ResumeStoreV2(str(proj), str(target), "res://tests/")
        store.ensure_store_dir()
        p = store.entry_path("calc.gd#add#1")
        p.write_text(json.dumps({"schema": SCHEMA_V2, "file_key": "forged",
                                 **_entry()}), encoding="utf-8")
        assert store.load_entries() == {}


class TestV1Supersession:
    def test_first_v2_run_reruns_all_with_v1_present(self, tmp_path,
                                                     monkeypatch, capsys):
        """一次性失效窗口端到端：v1 有历史 + v2 无 manifest → 全量重跑。"""
        proj, target = _write_project(tmp_path)
        v1 = proj / ".qa-cache" / RESUME_V1_DIRNAME / "k"
        v1.mkdir(parents=True)
        (v1 / "0.json").write_text("{}", encoding="utf-8")
        calls = {"n": 0}

        def fake(root, timeout_s=60, tests_glob=None):
            calls["n"] += 1
            if calls["n"] == 1:
                return (0, "baseline ok")
            return (1, "* test_x\n\t\ttest_x [Failed]")

        monkeypatch.setattr(_gqt_cold, "run_once", _wrap_gut_fake(fake))
        r = runner_batch.run_mutation(str(target), str(proj), budget=10,
                                 tests_glob="res://tests/")
        assert r["summary"]["killed"] == 3
        assert calls["n"] == 4  # baseline + 3（v1 历史不迁移不读取——A14 后
        # 不再披露，仅忽略）
