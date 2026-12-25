"""SEE-1806：账本路径逐记录新鲜度单源（records_state）与补跑计划（rerun_plan）。

- ``records_state``：R（记录输入/声明/环境/key 失配）+ M（无记录的测试：
  GUT 当前执行面内无记录且摘要不等于 ``meta.tests_face`` 的脚本；Gherkin
  臂有效时盘上无记录的 feature）。返回
  ``{fresh, mismatches, stale_records, missing, targets}``；T 目标差留批 4。
- ``rerun_plan``：过期记录集合与缺记录项 → ``PlanInputs`` → 现有
  ``map_plan.decide``（``map_plan.py`` 零改动）；缺失脚本/feature 进
  ``gut_dropped``/``feature_dropped``，不重跑。

依赖：ledger_store / ledger_key / map_plan / map_facts / toolchain_face /
digest（不 import ledger_projection 或导出函数，防递归）。"""

from __future__ import annotations

from pathlib import Path

from .. import digest
from .. import toolchain_face
from ..map_facts import features_disk_sha256, gherkin_feature_of
from ..map_plan import Factor, FactorReport, PlanInputs, RefreshPlan, decide
from . import ledger_key as lk
from . import ledger_store as ls

MISSING_RECORD = "missing_record"


def _empty_targets() -> dict:
    return {"added": [], "removed": [], "recheck": []}


def _record_script_rel(rec) -> str:
    raw = str(rec.get("identity") or rec.get("script") or "")
    return raw.partition("::")[0].removeprefix("res://")


def _feature_key_of_record(rec) -> "str | None":
    key = rec.get("feature_key")
    if key:
        return str(key)
    return gherkin_feature_of(str(rec.get("identity") or ""))


def _cached_sha(root: str, rel: str, sha_cache: dict) -> str:
    key = ("missing", rel)
    if key not in sha_cache:
        path = Path(root) / rel
        sha_cache[key] = digest.sha256_file(path) if path.is_file() else ""
    return sha_cache[key]


def _missing_gut(root: str, heads: dict, records: list,
                 sha_cache: dict) -> list:
    recorded = {_record_script_rel(r) for r in records
                if r.get("arm") == ls.ARM_GUT}
    face_map = (heads.get("meta") or {}).get("tests_face") or {}
    out: list = []
    for res in toolchain_face.gut_test_scripts(root):
        rel = str(res).removeprefix("res://")
        if rel in recorded:
            continue
        if face_map.get(rel) == _cached_sha(root, rel, sha_cache):
            continue
        out.append({
            "kind": MISSING_RECORD, "arm": ls.ARM_GUT,
            "lane": ls.LANE_TEST, "identity": str(res),
            "file": rel, "reason": MISSING_RECORD, "script": str(res)})
    return out


def _gherkin_active() -> bool:
    """Gherkin 臂是否要求记录：只看当前运行时开关（与
    orchestrator.gherkin_arm_disabled 同语义）；上次写回留下的
    valid/invalid/disabled/无状态一律不豁免。"""
    import os as _os

    if "GQT_MEASUREMENT_ACCEPTANCE_DISABLED" in _os.environ:
        raise ValueError(
            "GQT_MEASUREMENT_ACCEPTANCE_DISABLED is retired — use "
            "GQT_MEASUREMENT_GHERKIN_DISABLED=1 to pause the gherkin arm "
            "(fail-loud: the retired name is never ignored silently)")
    raw = _os.environ.get("GQT_MEASUREMENT_GHERKIN_DISABLED", "0")
    return raw.strip() in ("", "0", "false")


def _recorded_feature_keys(records: list) -> set:
    keys = {k for k in (_feature_key_of_record(r) for r in records
                        if r.get("arm") == ls.ARM_GHERKIN) if k}
    return keys | {k.replace("-", "_") for k in keys}


def _missing_feature_item(key: str, rel: str) -> dict:
    return {
        "kind": MISSING_RECORD, "arm": ls.ARM_GHERKIN,
        "lane": ls.LANE_TEST, "identity": f"gherkin://feature/{key}",
        "file": rel, "reason": MISSING_RECORD, "feature_key": key}


def _missing_gherkin(root: str, heads: dict, records: list) -> list:
    if not _gherkin_active():
        return []
    recorded = _recorded_feature_keys(records)
    excluded = set(toolchain_face.gherkin_excluded_feature_keys(root))
    disk = features_disk_sha256(Path(root))
    return [_missing_feature_item(key, rel)
            for key, (rel, _sha) in sorted(disk.items())
            if key not in recorded and key not in excluded]


def _missing_mismatch(item: dict) -> dict:
    return {"identity": item["identity"], "kind": MISSING_RECORD,
            "file": item.get("file"), "reason": MISSING_RECORD}


def _missing_stale(item: dict) -> dict:
    return {"identity": item["identity"], "lane": item.get("lane",
                                                         ls.LANE_TEST),
            "key": None, "reasons": [MISSING_RECORD]}


def records_state(project_root, *, provider=None, sha_cache=None) -> dict:
    """账本路径唯一判据：R（记录失配）+ M（缺记录测试）；T 留批 4。"""
    root = str(Path(project_root).resolve())
    heads = ls.read_heads(root)
    if heads is None:
        return {"fresh": True, "mismatches": [], "stale_records": [],
                "missing": [], "targets": _empty_targets()}
    rec = lk.collect_ledger_record_mismatches(
        root, env_subkey_provider=provider)
    cache = {} if sha_cache is None else sha_cache
    records = ls.current_records(root)
    missing = (_missing_gut(root, heads, records, cache)
               + _missing_gherkin(root, heads, records))
    mismatches = list(rec["mismatches"])
    stale = [dict(s) for s in rec["stale_records"]]
    for item in missing:
        mismatches.append(_missing_mismatch(item))
        stale.append(_missing_stale(item))
    return {"fresh": not mismatches, "mismatches": mismatches,
            "stale_records": stale, "missing": missing,
            "targets": _empty_targets()}


def _factor_text(m: dict) -> str:
    tail = m.get("file") if m.get("file") is not None \
        else (m.get("field") or m.get("kind"))
    return f"ledger_record:{m.get('identity')}:{m.get('reason')}:{tail}"


def _feature_exists(root: str, key: str, rel: "str | None") -> bool:
    if rel and (Path(root) / rel).is_file():
        return True
    return key in features_disk_sha256(Path(root))


def _absorb_expired_gut(root: str, rec: dict, acc: dict) -> None:
    rel = _record_script_rel(rec)
    if not rel:
        return
    if (Path(root) / rel).is_file():
        acc["gut_rerun"].add(Path(rel).name)
        acc["sources"].setdefault(Path(rel).name, set()).add(
            "ledger_record_expired")
        acc["classes"]["test_changed"].add(rel)
    else:
        acc["gut_dropped"].add(rel)
        acc["classes"]["test_removed"].add(rel)


def _absorb_expired_feature(root: str, rec: dict, acc: dict) -> None:
    key = _feature_key_of_record(rec)
    if not key:
        return
    rel = rec.get("feature_path")
    if _feature_exists(root, key, rel):
        acc["feature_rerun"].add(key)
        if rel:
            acc["classes"]["feature_changed"].add(str(rel))
    else:
        acc["feature_dropped"].add(key)
        if rel:
            acc["classes"]["feature_removed"].add(str(rel))


def _absorb_expired(root: str, rec: dict, acc: dict) -> None:
    ident = str(rec.get("identity") or "")
    arm = str(rec.get("arm") or ls.arm_of_identity(ident))
    if arm == ls.ARM_GUT:
        _absorb_expired_gut(root, rec, acc)
    elif arm == ls.ARM_GHERKIN:
        _absorb_expired_feature(root, rec, acc)


def _absorb_missing_gut(root: str, item: dict, acc: dict) -> None:
    rel = item.get("file") or ""
    if not rel or not (Path(root) / rel).is_file():
        acc["gut_dropped"].add(rel)
        return
    acc["gut_rerun"].add(Path(rel).name)
    acc["sources"].setdefault(Path(rel).name, set()).add(MISSING_RECORD)
    acc["classes"]["test_new"].add(rel)


def _absorb_missing_gherkin(root: str, item: dict, acc: dict) -> None:
    rel = item.get("file") or ""
    key = str(item.get("feature_key") or "")
    if key and _feature_exists(root, key, rel):
        acc["feature_rerun"].add(key)
        acc["classes"]["feature_new"].add(rel)


def _absorb_missing(root: str, item: dict, acc: dict) -> None:
    arm = item.get("arm")
    if arm == ls.ARM_GUT:
        _absorb_missing_gut(root, item, acc)
    elif arm == ls.ARM_GHERKIN:
        _absorb_missing_gherkin(root, item, acc)


def _new_accumulator() -> dict:
    return {
        "gut_rerun": set(), "gut_dropped": set(),
        "feature_rerun": set(), "feature_dropped": set(),
        "sources": {},
        "classes": {k: set() for k in (
            "test_changed", "test_new", "test_removed",
            "feature_changed", "feature_new", "feature_removed")},
    }


def _compact_classes(classes: dict) -> dict:
    return {k: sorted(v) for k, v in classes.items() if v}


def _since_full(heads: dict) -> int:
    cal = (heads.get("calibration") or {}).get("increments_since_full")
    if cal is not None:
        return int(cal or 0)
    meta = heads.get("meta") or {}
    return int(((meta.get("increment") or {})
                .get("increments_since_full")) or 0)


def _scan_expired(root: str, state: dict, records_by_ident: dict,
                  acc: dict) -> None:
    expired = {str(s.get("identity"))
               for s in state.get("stale_records") or ()
               if s.get("identity")}
    for ident in sorted(expired):
        rec = records_by_ident.get(ident)
        if rec is not None:
            _absorb_expired(root, rec, acc)


def _plan_inputs(root: str, heads: dict, records: list, state: dict
                 ) -> PlanInputs:
    acc = _new_accumulator()
    records_by_ident = {str(r.get("identity")): r for r in records}
    _scan_expired(root, state, records_by_ident, acc)
    for item in state.get("missing") or ():
        _absorb_missing(root, item, acc)
    states = (heads.get("meta") or {}).get("arms_state") or {}
    inheritable = (states.get(ls.ARM_GHERKIN) or {}).get("state") == "valid"
    sources = {k: sorted(v) for k, v in acc["sources"].items()}
    return PlanInputs(
        gut_rerun=tuple(sorted(acc["gut_rerun"])),
        gut_dropped=tuple(sorted(acc["gut_dropped"])),
        gut_sources=sources,
        classes=_compact_classes(acc["classes"]),
        since_full=_since_full(heads),
        feature_rerun=tuple(sorted(acc["feature_rerun"])),
        feature_dropped=tuple(sorted(acc["feature_dropped"])),
        feature_inheritable=inheritable)


def rerun_plan(project_root, *, state=None, provider=None,
               sha_cache=None) -> RefreshPlan:
    """由过期记录集合装配 ``PlanInputs`` → 现有 ``map_plan.decide``。"""
    root = str(Path(project_root).resolve())
    heads = ls.read_heads(root)
    if heads is None:
        return decide(FactorReport(True, ()), PlanInputs())
    if state is None:
        state = records_state(root, provider=provider, sha_cache=sha_cache)
    records = ls.current_records(root)
    inputs = _plan_inputs(root, heads, records, state)
    factors = tuple(Factor("ledger", "ledger", _factor_text(m))
                    for m in state.get("mismatches") or ())
    return decide(FactorReport(True, factors), inputs)
