"""SEE-1831② 零行为拆分：等价台账的加载与校验——项目台账 JSON 读取、条目校验、项目有效性判定与 site 匹配。自 equivalent.py 物理迁出，逻辑逐语句不变。"""

from __future__ import annotations

from godot_qa_toolkit.mutation.ops import site_fields_equal

from pathlib import Path

import json

def load_project_ledger(project_root: str) -> "list[dict]":
    """读项目账本；文件缺失 = 空账本；schema 不合法 → 具名 fail-loud。"""
    path = Path(project_root) / PROJECT_LEDGER_NAME
    if not path.is_file():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except OSError as e:
        raise EquivalenceLedgerError(
            f"{PROJECT_LEDGER_NAME} unreadable: {e}") from e
    except ValueError as e:
        raise EquivalenceLedgerError(
            f"{PROJECT_LEDGER_NAME} is not valid JSON: {e}") from e
    if not isinstance(raw, dict) or \
            raw.get("schema") != PROJECT_LEDGER_SCHEMA or \
            not isinstance(raw.get("entries"), list):
        raise EquivalenceLedgerError(
            f"{PROJECT_LEDGER_NAME} schema mismatch: expected object with "
            f"schema={PROJECT_LEDGER_SCHEMA!r} and an 'entries' list")
    entries = raw["entries"]
    for i, e in enumerate(entries):
        _validate_project_entry(e, i)
    return entries


def _validate_project_entry(e, index: int) -> None:
    where = f"{PROJECT_LEDGER_NAME}#entries[{index}]"
    if not isinstance(e, dict):
        raise EquivalenceLedgerError(f"{where}: entry is not an object")
    for field_name in _PROJECT_REQUIRED:
        if field_name not in e:
            raise EquivalenceLedgerError(
                f"{where}: missing required field {field_name!r}")
    if e["category"] not in CATEGORIES:
        raise EquivalenceLedgerError(
            f"{where}: category {e['category']!r} not in {CATEGORIES}")
    if e["review_status"] not in REVIEW_STATUSES:
        raise EquivalenceLedgerError(
            f"{where}: review_status {e['review_status']!r} not in "
            f"{REVIEW_STATUSES}")
    _validate_entry_payload(e, where)
    guards = e["guard_tests"]
    if e["category"] == "data_convention" and not guards:
        raise EquivalenceLedgerError(
            f"{where}: data_convention entries require non-empty "
            "guard_tests (B6)")


def _validate_entry_payload(e: dict, where: str) -> None:
    """条目载荷校验（_validate_project_entry 机械抽取，错误文本与校验
    顺序不变）：match 对象形状、reason/premise/registered_by/date 非空
    字符串、guard_tests 非空字符串列表。"""
    match = e["match"]
    if not isinstance(match, dict):
        raise EquivalenceLedgerError(f"{where}: match is not an object")
    for field_name in _MATCH_FIELDS:
        if field_name not in match:
            raise EquivalenceLedgerError(
                f"{where}: match missing {field_name!r}")
    for field_name in ("reason", "premise", "registered_by", "date"):
        if not isinstance(e[field_name], str) or not e[field_name]:
            raise EquivalenceLedgerError(
                f"{where}: {field_name!r} must be a non-empty string")
    guards = e["guard_tests"]
    if not isinstance(guards, list) or \
            any(not isinstance(g, str) or not g for g in guards):
        raise EquivalenceLedgerError(
            f"{where}: guard_tests must be a list of non-empty strings")


def _file_forms(project_root: str, file_label: str) -> "set[str]":
    """本文件的匹配形态集（绝对标签 / 项目内相对路径 / res:// 形态，
    全部 casefold）。项目条目 match.file 必须命中其一才参与本文件评估
    （契约 13：别的文件的条目不出现在本文件的报告里）。"""
    from godot_qa_toolkit.timing import project_relative
    rel = project_relative(project_root, file_label) if file_label \
        else ""
    return {file_label.strip().casefold(), rel.strip().casefold(),
            f"res://{rel}".strip().casefold()}


def _project_effectiveness(entry: dict, project_root: str, mutants: list,
                           scopes: dict,
                           verdicts: "object | None") -> tuple:
    """项目条目 → (生效位点 stable_id 或 None, 失效原因或 None, 位点)。"""
    # review_status 参与生效判定（steer-4）：rejected 一律不生效并具名；
    # pending / accepted 生效。
    if str(entry.get("review_status", "")) == "rejected":
        return None, "review_status_rejected", None
    match = entry["match"]
    site = _match_project_site(match, mutants)
    if site is None:
        return None, "site_not_found", None
    if match.get("scope_id") != getattr(site, "scope_id", None):
        return None, "site_not_found", None
    if match.get("scope_hash") != scopes.get(getattr(site, "scope_id", None)):
        return None, "function_changed", None
    guard_fail = _data_convention_guard_fail(entry, verdicts)
    if guard_fail is not None:
        return None, guard_fail, None
    return site.stable_id, None, site


def _match_project_site(match: dict, mutants: list):
    """匹配键定位位点（steer R8 第 2 条补充，机械抽取）：match 带
    site_index 时按 (scope_id, scope_hash, site_index, column, kind,
    operator, original, mutated) 匹配，line 只用于展示；无 site_index
    的旧条目退回六项全等（含 line），schema 不升。"""
    if match.get("site_index") is not None:
        return _match_site_by_index(match, mutants)
    return _match_site_by_six(match, mutants)


def _match_site_by_index(match: dict, mutants: list):
    """site_index 键匹配（_project_effectiveness 机械抽取；位点身份的
    五项签名比较与差分复用共用 ops.site_fields_equal——tidy2 DRY）。"""
    return next((m for m in mutants
                 if getattr(m, "scope_id", None) == match.get("scope_id")
                 and getattr(m, "n", None) == match.get("site_index")
                 and site_fields_equal(match, m, _SITE_MATCH_KEYS)),
                None)


def _match_site_by_six(match: dict, mutants: list):
    """六项全等匹配（含 line；无 site_index 的旧条目，机械抽取；五项
    签名比较与差分复用共用 ops.site_fields_equal——tidy2 DRY）。"""
    return next((m for m in mutants
                 if getattr(m, "line", None) == match.get("line")
                 and site_fields_equal(match, m, _SITE_MATCH_KEYS)),
                None)


def _data_convention_guard_fail(entry: dict,
                                verdicts: "object | None") -> "str | None":
    """data_convention 守护判定（HIGH-1 修复路径，机械抽取）：红集来自
    map 基线快照 `red_pairs`，身份集来自归属图 `arms.gut_full`（R6 首版
    读 passing/failing 键——快照根本没有这两个键，判定表恒空）。判定序：
    红 → 缺失 → 绿；红权威（快照知道它的真实结局），身份缺失次之。
    非 data_convention 条目不设防（None）。"""
    if entry["category"] != "data_convention":
        return None
    if verdicts is None:
        return "guard_test_unverified"
    for guard in entry["guard_tests"]:
        variants = _guard_variants(guard)
        if any(k in verdicts.reds for k in variants):
            return "guard_test_red"
        if not any(k in verdicts.identities for k in variants):
            return "guard_test_missing"
    return None


def _guard_variants(guard: str) -> "list[str]":
    """守护身份的写法归一：`res://` 全路径与项目内相对路径都归一到两种
    键形（登记人两种写法都必须能命中归属图身份，不因写法失配）。
    SEE-1754 §SPEC-010：与 verdict_source 红集恢复共用 test_identity
    归一底座（宽松侧只做键形，判定表守恒语义不在此）。"""
    from godot_qa_toolkit.test_identity import identity_variants
    return identity_variants(guard)


class EquivalenceLedgerError(Exception):
    """项目账本 schema 不合法 → 具名 fail-loud（零位点执行）。"""


PROJECT_LEDGER_NAME = ".gqt-equivalents.json"


PROJECT_LEDGER_SCHEMA = "gqt-equivalents/1"


CATEGORIES = ("language_semantics", "value_range", "data_convention",
              "static_undecidable")


REVIEW_STATUSES = ("pending", "accepted", "rejected")


_PROJECT_REQUIRED = ("match", "category", "reason", "premise", "guard_tests",
                     "registered_by", "date", "review_status")


_MATCH_FIELDS = ("file", "scope_id", "scope_hash", "line", "column", "kind",
                 "operator", "original", "mutated")


# 位点身份签名五项（与差分复用 FULL_SIGNATURE_KEYS 四项的差别在
# operator：账本匹配含 operator；比较实现共用 ops.site_fields_equal）。
_SITE_MATCH_KEYS = ("column", "kind", "operator", "original", "mutated")
