"""§SPEC-046 只读核验脚本判别测试（6 条 ≤18）：全过样例通过；并发分片/并发实批被降为 1、
缺阶段耗时、启动次数/未收敛/not_run、种子指纹不符均判不通过（rc=1）；报告缺失/非法 JSON rc=2。
核验只读、不改报告文件、不拉起子进程（脚本内部零 subprocess/import ledger_entry）。"""

from __future__ import annotations  # gazelle:include_dep //:cat_tests_all_info

import copy
import hashlib
import json
from pathlib import Path
import subprocess
import sys

SCRIPT = Path(__file__).resolve().parents[2] / "tests" / "integration" / "check_see1825_base_report.py"
SEED_SHA = "10d8f5960a5412d29a9385c44f56027480c78502801978134d0a5a8c1dc68939"


def _good_report(tmp_path: Path) -> Path:
    base = tmp_path / "base"
    hdir = base / ".qa-cache" / "ledger-v1"
    hdir.mkdir(parents=True, exist_ok=True)
    heads = b'{"a":"b"}\n'
    (hdir / "heads.json").write_bytes(heads)
    hsha = hashlib.sha256(heads).hexdigest()
    doc = {
        "ok": True, "fresh": True, "env_changed_count": 0, "not_run_count": 0,
        "launch_count": 1, "base_dir": str(base), "heads_sha256": hsha,
        "seed_heads_sha256_after": SEED_SHA,
        "stages_s": {"selection": 0.2, "templates": 0.3,
                     "instrument_and_slot_prep": 1.1, "gut_arm": 2.0,
                     "gherkin_arm": 1.8, "harvest_writeback": 0.4},
        "parallelism": {"gut_parallelism": 4, "gherkin_parallelism": 4,
                        "shard_width": 4, "gherkin_shards": 4,
                        "shard_width_source": "measured_budget(optimal_renew_plan)",
                        "gherkin_shards_source": "measured_budget(optimal_renew_plan)"},
        "peak_rss_mib": 512.5,
        "before_after": {"before": {"gut_arm": 3.0}, "after_stages_s": {"gut_arm": 2.0},
                         "note": "fixed protocol"},
    }
    p = tmp_path / "d013-base-report.json"
    p.write_text(json.dumps(doc), encoding="utf-8")
    return p


def _run(report: Path, seed_root: Path):
    r = subprocess.run(
        [sys.executable, str(SCRIPT), "--report", str(report),
         "--seed-root", str(seed_root)],
        capture_output=True, text=True, timeout=30)
    return r.returncode, json.loads(r.stdout)


def test_good_report_passes_and_is_read_only(tmp_path):
    rp = _good_report(tmp_path)
    before = rp.read_bytes()
    rc, out = _run(rp, tmp_path / "no-seed-dir")
    assert rc == 0 and out["ok"] is True and out["failures"] == []
    assert all(out["checks"].values())
    assert rp.read_bytes() == before, "核验脚本不得改动报告文件"


def test_serial_or_single_shard_feature_fails(tmp_path):
    rp = _good_report(tmp_path)
    doc = json.loads(rp.read_text(encoding="utf-8"))
    for mut in (
        lambda d: d["parallelism"].update({"gherkin_parallelism": 1}),
        lambda d: d["parallelism"].update({"gut_parallelism": 1}),
        lambda d: d["parallelism"].update({"gherkin_shards": 1}),
    ):
        d2 = copy.deepcopy(doc)
        mut(d2)
        rp.write_text(json.dumps(d2), encoding="utf-8")
        rc, out = _run(rp, tmp_path)
        assert rc == 1 and out["ok"] is False, f"应为红但过了: {d2['parallelism']}"


def test_missing_stage_or_zero_peak_rss_fails(tmp_path):
    rp = _good_report(tmp_path)
    doc = json.loads(rp.read_text(encoding="utf-8"))
    doc["stages_s"].pop("gherkin_arm")
    rp.write_text(json.dumps(doc), encoding="utf-8")
    rc, out = _run(rp, tmp_path)
    assert rc == 1 and "stages_s_complete" in out["failures"]
    doc = json.loads(_good_report(tmp_path).read_text(encoding="utf-8"))
    doc["peak_rss_mib"] = 0
    rp.write_text(json.dumps(doc), encoding="utf-8")
    rc, out = _run(rp, tmp_path)
    assert rc == 1 and "peak_rss_present" in out["failures"]


def test_not_fresh_or_env_changed_or_not_run_or_launches_fail(tmp_path):
    doc = json.loads(_good_report(tmp_path).read_text(encoding="utf-8"))
    rp = tmp_path / "d013-base-report.json"
    for k, bad in (("fresh", False), ("env_changed_count", 1),
                   ("not_run_count", 3), ("launch_count", 2)):
        d2 = copy.deepcopy(doc)
        d2[k] = bad
        rp.write_text(json.dumps(d2), encoding="utf-8")
        rc, out = _run(rp, tmp_path)
        assert rc == 1 and out["ok"] is False, f"{k}={bad} 应判红"


def test_seed_fingerprint_change_fails(tmp_path):
    rp = _good_report(tmp_path)
    doc = json.loads(rp.read_text(encoding="utf-8"))
    doc["seed_heads_sha256_after"] = "0" * 64
    rp.write_text(json.dumps(doc), encoding="utf-8")
    rc, out = _run(rp, tmp_path)
    assert rc == 1 and "seed_heads_sha_unchanged" in out["failures"]


def test_missing_or_corrupt_report_rc2(tmp_path):
    r = subprocess.run([sys.executable, str(SCRIPT), "--report",
                        str(tmp_path / "absent.json")], capture_output=True, text=True)
    assert r.returncode == 2
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    r2 = subprocess.run([sys.executable, str(SCRIPT), "--report", str(bad)],
                        capture_output=True, text=True)
    assert r2.returncode == 2
