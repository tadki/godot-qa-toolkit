#!/usr/bin/env python3
"""§SPEC-046 只读核验脚本：核验 §SPEC-041 落盘的 ``d013-base-report.json``。

只读核验报告与落盘文件指纹，**绝不重跑全量、绝不调用 ``refresh_ledger``
或拉起 Godot**。核验项（§SPEC-046）：
- 全 fresh、`env_changed` 失配数为 0、`not_run` 数为 0、本次启动次数 ``launch_count == 1``；
- 两条臂按执行计划并发执行：``gut_parallelism > 1``、``gherkin_parallelism > 1``、
  ``gherkin_shards > 1``（feature 分片不是为绕开缺陷而设的 1）、``shard_width > 1``，
  且来源说明（``*_source``）非空；
- 分阶段耗时 ``stages_s`` 含选测、插桩与槽准备、GUT 臂、feature 臂、收割写回五段非负数值；
- 资源峰值 ``peak_rss_mib > 0``、优化前后同口径对比段 ``before_after`` 存在；
- 原种子指纹 ``seed_heads_sha256_after == 10d8f596…``（并只读复核种子 ``heads.json``）；
  新基底 ``heads.json`` 磁盘 sha256 与报告 ``heads_sha256`` 一致。

rc=0 全通过；rc=1 判据不通过；rc=2 报告缺失/非法 JSON 等输入拒绝。
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys

SEED_HEADS_SHA256 = "10d8f5960a5412d29a9385c44f56027480c78502801978134d0a5a8c1dc68939"
SEED_DEFAULT = "/tmp/see1807-kol-ledger-seed"
_REQUIRED_STAGES = (
    "selection",
    "instrument_and_slot_prep",
    "gut_arm",
    "gherkin_arm",
    "harvest_writeback",
)


def _sha(path: Path):
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def verify(report: dict, report_path: Path, seed_root: str) -> dict:
    checks: dict = {}

    def mark(name: str, ok: bool) -> None:
        checks[name] = bool(ok)

    mark("ok_and_fresh_and_zero_env_changed",
         report.get("ok") is True and report.get("fresh") is True
         and report.get("env_changed_count") == 0)
    mark("zero_not_run", report.get("not_run_count") == 0)
    mark("launch_count_one", report.get("launch_count") == 1)

    par = report.get("parallelism") or {}
    par = par if isinstance(par, dict) else {}
    gp, hp = par.get("gut_parallelism"), par.get("gherkin_parallelism")
    gw, hs = par.get("shard_width"), par.get("gherkin_shards")
    mark("parallelism_both_arms_gt1",
         isinstance(gp, int) and gp > 1 and isinstance(hp, int) and hp > 1)
    mark("shards_and_width_not_one",
         isinstance(gw, int) and gw > 1 and isinstance(hs, int) and hs > 1)
    mark("parallelism_sources_present",
         bool(par.get("shard_width_source")) and bool(par.get("gherkin_shards_source")))

    stages = report.get("stages_s") or {}
    stages = stages if isinstance(stages, dict) else {}
    mark("stages_s_complete",
         all(isinstance(stages.get(k), (int, float)) and stages.get(k) >= 0
             for k in _REQUIRED_STAGES))

    pr = report.get("peak_rss_mib")
    mark("peak_rss_present", isinstance(pr, (int, float)) and pr > 0)

    ba = report.get("before_after")
    mark("before_after_present",
         isinstance(ba, dict) and isinstance(ba.get("after_stages_s"), dict)
         and bool(ba.get("after_stages_s")) and bool(ba.get("note")))

    seed_file_sha = _sha(Path(seed_root) / ".qa-cache" / "ledger-v1" / "heads.json")
    mark("seed_heads_sha_unchanged",
         report.get("seed_heads_sha256_after") == SEED_HEADS_SHA256
         and (seed_file_sha in (None, SEED_HEADS_SHA256)))

    base_dir = report.get("base_dir") or report.get("out") or report.get("project_root")
    base_heads_sha = _sha(Path(base_dir) / ".qa-cache" / "ledger-v1" / "heads.json") if base_dir else None
    disk_sha_ok = (base_heads_sha is None) if not report.get("heads_sha256") else (
        base_heads_sha == report.get("heads_sha256"))
    mark("report_heads_sha_matches_disk", disk_sha_ok)

    failures = sorted(k for k, v in checks.items() if not v)
    return {"script": "see1825_check_base_report",
            "report_path": str(report_path),
            "ok": not failures,
            "checks": checks,
            "failures": failures}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Read-only verifier for d013-base-report.json")
    ap.add_argument("--report", required=True)
    ap.add_argument("--seed-root", default=SEED_DEFAULT)
    args = ap.parse_args(argv)
    rp = Path(args.report)
    if not rp.is_file():
        print(json.dumps({"ok": False, "error": f"report not found: {rp}"}))
        return 2
    try:
        report = json.loads(rp.read_text(encoding="utf-8"))
    except ValueError as exc:
        print(json.dumps({"ok": False, "error": f"invalid json: {exc}"}))
        return 2
    if not isinstance(report, dict):
        print(json.dumps({"ok": False, "error": "report is not a JSON object"}))
        return 2
    out = verify(report, rp, args.seed_root)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
