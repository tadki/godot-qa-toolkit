"""SEE-1823 D-002：回放指纹契约与判定投影/序列披露单源。

`REPLAY_FINGERPRINT_CONTRACT` 为回放指纹契约唯一版本（录制件指纹与
模板件携带该字段；契约版本不一致时比对器具名提示需正式重录）。
判定投影（verdict_projection）从归一化条目提取受保护判定数字——内部
步骤重排不改变投影；序列差（sequence_diff）只进披露不判红。
本模块零外部依赖（不 import replay_seam，归一化条目由调用方传入）。
"""

from __future__ import annotations

import json

REPLAY_FINGERPRINT_CONTRACT = "replay-fingerprint/2"

# 受保护判定数字键（worker_leg result 载荷投影面）。
_VERDICT_KEYS = ("rc", "verdict", "verdicts", "pass_count", "fail_count",
                 "test_pass_count", "test_fail_count", "fatal",
                 "fatal_reason", "gut_ran", "tests_ran", "ok", "timeout",
                 "hash_ok", "state_drift", "scripts_dropped",
                 "target_compile_invalid", "bail_info")


def canonical_key(x) -> str:
    return json.dumps(x, ensure_ascii=False, sort_keys=True, default=str)


def verdict_projection(entries: list) -> list:
    """归一化条目集→判定投影（顺序无关，按 canonical(site,sig) 排序）：
    每条取受保护判定键 + 站点/签名内容。内部步骤重排不改变该投影。"""
    rows: list = []
    for e in entries:
        site = e.get("site")
        row: dict = {"site": site, "sig": e.get("sig")}
        if site == "worker_leg":
            res = e.get("result") or {}
            row["verdict"] = {k: res.get(k) for k in _VERDICT_KEYS
                              if k in res}
        elif site in ("mutation_cold_gut", "measurement_gut"):
            row["rc"] = e.get("rc")
        elif site in ("hits_merged", "probe_hits"):
            row["hits"] = e.get("hits")
            row["probes_fired"] = e.get("probes_fired")
        rows.append(row)
    rows.sort(key=canonical_key)
    return rows


def sequence_diff(stored_entries: list, fresh_entries: list) -> dict:
    """序列差（披露面，不判红）：条目数、首差条目、未消费/新增条目数。"""
    out = {"stored_count": len(stored_entries),
           "fresh_count": len(fresh_entries),
           "first_difference": None,
           "only_in_stored": [],
           "only_in_fresh": []}
    for i, (a, b) in enumerate(zip(stored_entries, fresh_entries)):
        if canonical_key(a) != canonical_key(b):
            out["first_difference"] = {
                "index": i,
                "stored_site": a.get("site"),
                "fresh_site": b.get("site")}
            break
    sa = {canonical_key(x) for x in stored_entries}
    fa = {canonical_key(x) for x in fresh_entries}
    out["only_in_stored"] = [
        {"site": x.get("site"), "sig": x.get("sig")}
        for x in stored_entries if canonical_key(x) not in fa][:8]
    out["only_in_fresh"] = [
        {"site": x.get("site"), "sig": x.get("sig")}
        for x in fresh_entries if canonical_key(x) not in sa][:8]
    return out


def recording_contract(manifest: dict) -> "str | None":
    prov = manifest.get("provenance") or {}
    return prov.get("replay_contract") or manifest.get("replay_contract")


def contract_mismatch_message(manifest: dict, name: str) -> "str | None":
    """录制件契约版本与当前契约不一致 → 具名提示需正式重录。"""
    got = recording_contract(manifest)
    if got == REPLAY_FINGERPRINT_CONTRACT:
        return None
    return (
        f"replay fingerprint contract mismatch ({name}): stored="
        f"{got!r} current={REPLAY_FINGERPRINT_CONTRACT!r} — 契约版本"
        f"不同、需正式重录（python3 tests/integration/"
        f"record_c3r6_replay.py --case all）")
