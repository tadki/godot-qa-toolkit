"""SEE-1825 §SPEC-073：测量与校准脚本加固纯函数判别单测（≤18 条，零 skip）。

钉住（05 判定逻辑为纯函数，正反例齐全）：
- ①本体保护：--project-root 等于种子/新基底本体、位于其内部、或本体
  位于其内部（根过宽，如 /tmp）→ 具名拒绝；无关路径放行；
- ①复制件完整性：含硬链文件、含逃逸出复制件的符号链接 → 具名拒绝；
  干净普通复制件放行；
- ②小夹具不冒充 KOL：自动建夹具时通知行含「小夹具、非 KOL」；
  existing-copy 无通知；
- ②③067 来源闸：root_mode 非 existing-copy（小夹具来源）、ok 非 true、
  failures 非空 → 具名拒绝；合格来源放行；
- ④预检失配摘要：失配字段直方图计数与样本身份、引擎面期望/实际
  （路径+sha256）齐备；空失配直方图为空。
"""
from tests.support import budget_script_guards as bsg

SEED = "/tmp/see1807-kol-ledger-seed"
BASE = "/tmp/see1807-d013-new-baseline"


def _prot_reason(root):
    return bsg.protected_root_reason(root, [SEED, BASE])


def test_body_path_rejected():
    r = _prot_reason(SEED)
    assert r and "seed" in r and "equals" in r


def test_inside_body_rejected():
    r = _prot_reason(SEED + "/.qa-cache/ledger-v1/heads.json")
    assert r and "inside" in r


def test_baseline_inside_root_rejected():
    r = _prot_reason("/tmp")
    assert r and "broad" in r


def test_unrelated_path_passes():
    assert _prot_reason("/tmp/b06e1_kol067b_copy") is None
    assert _prot_reason("/tmp/see1807-kol-ledger-seeds-neighbor") is None


def test_hardlink_copy_rejected():
    r = bsg.copy_integrity_reason(3, [])
    assert r and "3 hardlinked" in r


def test_escaping_symlink_rejected():
    r = bsg.copy_integrity_reason(0, ["../../etc/passwd"])
    assert r and "escaping" in r


def test_clean_copy_passes():
    assert bsg.copy_integrity_reason(0, []) is None


def test_fixture_notice_when_auto_built():
    lines = bsg.fixture_notice_lines(True)
    assert lines and any("小夹具" in ln and "非 KOL" in ln for ln in lines)


def test_no_fixture_notice_for_existing_copy():
    assert bsg.fixture_notice_lines(False) == []


def test_source_report_wrong_root_mode_rejected():
    r = bsg.source_report_admission_reason(
        {"root_mode": "auto-small-fixture", "ok": True, "failures": []})
    assert r and "existing-copy" in r and "root_mode" in r


def test_source_report_not_ok_rejected():
    r = bsg.source_report_admission_reason(
        {"root_mode": "existing-copy", "ok": False, "failures": []})
    assert r and "ok" in r


def test_source_report_with_failures_rejected():
    r = bsg.source_report_admission_reason(
        {"root_mode": "existing-copy", "ok": False, "failures": ["boom"]})
    assert r and "boom" in r


def test_good_source_report_passes():
    assert bsg.source_report_admission_reason(
        {"root_mode": "existing-copy", "ok": True, "failures": []}) is None


def test_mismatch_histogram_counts_and_samples():
    mms = [{"kind": "sha256", "identity": "res://a.gd::t1"},
           {"kind": "sha256", "identity": "res://a.gd::t2"},
           {"kind": "missing", "identity": "res://b.gd::t3"}]
    s = bsg.preflight_mismatch_summary(
        mms, {"path": "/bin/godot-expected", "sha256": "aa"},
        {"path": "/usr/bin/godot", "sha256": "bb"})
    h = s["mismatch_field_histogram"]
    assert h["sha256"]["count"] == 2
    assert h["missing"]["count"] == 1
    assert "res://a.gd::t1" in h["sha256"]["samples"]
    assert s["engine_face"]["expected"]["sha256"] == "aa"
    assert s["engine_face"]["actual"]["path"] == "/usr/bin/godot"


def test_empty_mismatch_summary():
    s = bsg.preflight_mismatch_summary([], {"path": "p", "sha256": "x"},
                                       {"path": "p", "sha256": "x"})
    assert s["mismatch_field_histogram"] == {}
    assert s["engine_face"]["expected"] == s["engine_face"]["actual"]


def test_missing_engine_face_reported():
    s = bsg.preflight_mismatch_summary(
        [{"kind": "sha256", "identity": "i"}], None,
        {"path": "/usr/bin/godot", "sha256": "bb"})
    assert s["engine_face"]["expected"] is None
    assert s["engine_face"]["actual"]["sha256"] == "bb"
