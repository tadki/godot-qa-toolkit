"""SEE-1794 runplan 真机 E2E 共用硬判据校验器与拉起账解析（纯 Python，非 test_ 模块）。

供 `tests/real/test_see1794_runplan_e2e_gut.py` 与 `_cap_matrix.py` 共同调用，
并由 `tests/unit/test_runplan_policy_guards.py` 对同一函数做四类坏输入负对照单测。
全部校验失败显式抛 ``AssertionError``（不返回软布尔被忽略）。
"""

from __future__ import annotations

import json
from pathlib import Path

BUSINESS_GUT_SCRIPT = "res://addons/gut/gut_cmdln.gd"


def verify_routes_covered(covered_routes, expected_routes) -> None:
    got = set(covered_routes)
    missing = sorted(set(expected_routes) - got)
    if missing or not got:
        raise AssertionError(f"route coverage missing categories: {missing}")


def verify_concurrency_cap(peak_inflight: int, cap: int, plan_parallelism: int,
                           min_peak: int | None = None) -> None:
    if int(peak_inflight) < 1 or int(peak_inflight) > int(cap):
        raise AssertionError(f"observed process peak {peak_inflight} violates cap={cap}")
    if int(plan_parallelism) < 1 or int(plan_parallelism) > int(cap):
        raise AssertionError(f"plan effective parallelism {plan_parallelism} exceeds cap={cap}")
    if min_peak is not None and int(peak_inflight) < int(min_peak):
        raise AssertionError(
            f"observed process peak {peak_inflight} < required actual concurrency {min_peak} "
            "(fully serial execution posing as parallel is forbidden)")


def verify_disjoint_batch_coverage(batch_script_lists, expected_units) -> None:
    """T1：真实每进程 ``-gtest`` 列表两两不重叠，并集精确等于目标集（长度亦等）。"""
    lists = [list(x) for x in batch_script_lists if x]
    if not lists:
        raise AssertionError("no per-process -gtest script lists captured")
    seen: set[str] = set()
    for lst in lists:
        dup_across = set(lst) & seen
        if dup_across:
            raise AssertionError(f"batches overlap on scripts: {sorted(dup_across)}")
        if len(set(lst)) != len(lst):
            raise AssertionError(f"duplicates inside one batch: {sorted(lst)}")
        seen.update(lst)
    expected = list(expected_units)
    if seen != set(expected) or sum(len(x) for x in lists) != len(expected):
        raise AssertionError(
            f"batch union != targets: extra={sorted(seen - set(expected))}, "
            f"missing={sorted(set(expected) - seen)}, total_len={sum(len(x) for x in lists)} != {len(expected)}")


def verify_process_count(gut_process_spawns: int, planned_batches: int,
                         expected_extra_spawns: int = 0) -> None:
    want = int(planned_batches) + int(expected_extra_spawns)
    if int(gut_process_spawns) != want:
        raise AssertionError(
            f"business GUT process spawns={gut_process_spawns} != planned batches ({planned_batches}) "
            f"+ expected repair ({expected_extra_spawns}) = {want} "
            "(one-process-per-script is forbidden when batch plan is smaller)")


def verify_oracle_entry(effective: dict, expected: dict) -> None:
    for key, want in expected.items():
        got = effective.get(key)
        if got != want:
            raise AssertionError(f"oracle mismatch on {key!r}: effective={got!r} expected={want!r}")


def verify_result_equivalence(actual: dict, reference: dict,
                              check_counts: bool = True) -> None:
    a_exec = sorted(set(actual.get("executed_scripts") or []))
    r_exec = sorted(set(reference.get("executed_scripts") or []))
    if a_exec != r_exec:
        raise AssertionError(f"executed_scripts mismatch: actual_only={sorted(set(a_exec)-set(r_exec))}, ref_only={sorted(set(r_exec)-set(a_exec))}")
    a_pairs = sorted(tuple(p) for p in (actual.get("failed_pairs") or []))
    r_pairs = sorted(tuple(p) for p in (reference.get("failed_pairs") or []))
    if a_pairs != r_pairs:
        raise AssertionError(f"failed_pairs mismatch: actual={a_pairs} ref={r_pairs}")
    if check_counts:
        for field in ("pass_count", "fail_count"):
            av = (actual.get("verdict_summary") or {}).get(field)
            rv = (reference.get("verdict_summary") or {}).get(field)
            if av != rv:
                raise AssertionError(f"verdict_summary.{field} mismatch: actual={av!r} reference={rv!r}")


def read_g6_launches(ledger_path) -> list[list[str]]:
    """读取 ``GQT_G6_LEDGER`` JSONL：返回 ``launched=True`` 的引擎 ``argv`` 列表。"""
    p = Path(ledger_path)
    if not p.is_file():
        return []
    attempts: dict[str, list[str]] = {}
    launched_ids: list[str] = []
    for line in p.read_text(encoding="utf-8").splitlines():
        text = line.strip()
        if not text:
            continue
        doc = json.loads(text)
        if doc.get("event") == "attempt":
            attempts[str(doc.get("id"))] = [str(a) for a in (doc.get("argv") or [])]
        elif doc.get("event") == "result" and doc.get("launched") is True:
            launched_ids.append(str(doc.get("id")))
    return [attempts[i] for i in launched_ids if i in attempts]


def g6_business_gut_argvs(ledger_path, script_res: str = BUSINESS_GUT_SCRIPT) -> list[list[str]]:
    """筛出 ``-s`` 指向指定入口脚本（默认业务 ``gut_cmdln.gd``）的真实引擎拉起 argv。"""
    out = []
    for argv in read_g6_launches(ledger_path):
        if "-s" in argv:
            idx = argv.index("-s")
            if idx + 1 < len(argv) and argv[idx + 1] == script_res:
                out.append(argv)
    return out


def g6_non_gut_entry_argvs(ledger_path, script_res: str = BUSINESS_GUT_SCRIPT) -> list[list[str]]:
    """非业务 GUT 入口的其他 ``-s`` 宿主拉起（如常驻 worker host），供分开计数对账。"""
    out = []
    for argv in read_g6_launches(ledger_path):
        if "-s" in argv and argv[argv.index("-s") + 1] != script_res:
            out.append(argv)
    return out


__all__ = [
    "BUSINESS_GUT_SCRIPT", "g6_business_gut_argvs", "g6_non_gut_entry_argvs",
    "read_g6_launches", "verify_concurrency_cap", "verify_disjoint_batch_coverage",
    "verify_oracle_entry", "verify_process_count", "verify_result_equivalence",
    "verify_routes_covered",
]
