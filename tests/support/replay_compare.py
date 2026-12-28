"""SEE-1823 D-002：重录比对收敛与自动差异账单源。

compare_recordings 判定面（防洗绿底线）：引擎/GUT 栈版本、回放指纹
契约版本、判定不变量（verdict 投影 / base_counts / case_data /
template_fingerprint）任一漂移立即具名判红。仅内部条目序列/非语义
字段差异不判红，改为披露块（replay_differential / sequence_diff）。
diff_account 产出正式重录三段差异账（条目数变化、字段增删/签名差异、
判定数字差异）。
"""

from __future__ import annotations

import json

from tests.support import replay_seam as rs
from tests.support.replay_contract import (
    REPLAY_FINGERPRINT_CONTRACT,
    sequence_diff,
    verdict_projection,
)

_LAST_DISCLOSURE: dict = {"value": None}


def last_disclosure() -> "dict | None":
    """最近一次 compare_recordings 的差异披露（无差异为 None）。"""
    return _LAST_DISCLOSURE["value"]


def _entries_of(x) -> list:
    if isinstance(x, dict):
        return rs._digest_normalized_entries(x)
    return x


def _provenance_drifts(stored: dict, fresh: dict) -> list:
    out: list = []
    for key in ("godot_version", "gut_version"):
        if stored["provenance"].get(key) != fresh["provenance"].get(key):
            out.append(
                f"引擎/GUT 版本漂移 provenance.{key}: stored="
                f"{stored['provenance'].get(key)!r} fresh="
                f"{fresh['provenance'].get(key)!r}")
    mismatch = rs.contract_mismatch_message(stored, "stored")
    if mismatch is not None:
        out.append(mismatch)
    return out


def _invariant_drifts(stored: dict, fresh: dict) -> list:
    """受保护判定不变量差异（判定差异必须具名判红）。语义投影为顺序
    无关比对——纯条目重排/纯计时噪音字段不在此判红，转披露。"""
    out: list = []
    se, fe = _entries_of(stored), _entries_of(fresh)
    sv = verdict_projection(se)
    fv = verdict_projection(fe)
    if sv != fv:
        # 历史断言锚点：semantic_digest 漂移标签 + first differing
        # entry 明细（语义投影行序）。
        out.append(
            f"verdict_drift: verdict projection differs (判定差异) "
            f"(stored_rows={len(sv)} fresh_rows={len(fv)})")
        out.append("semantic_digest drift (comparison): 语义投影漂移"
                   "（判定差异）")
        out.extend(_projection_diff_detail(sv, fv))
    if stored.get("base_counts") != fresh.get("base_counts"):
        # 同时带 semantic_digest 漂移标签（base_counts 在摘要载荷内，
        # 9 条历史判红断言的英文锚点保持可命中）与「判定差异」锚点。
        out.append(
            f"semantic_digest drift (comparison): base_counts mismatch "
            f"(判定差异) stored={stored.get('base_counts')!r} "
            f"fresh={fresh.get('base_counts')!r}")
        out.append(f"base_counts drift (判定差异): stored="
                   f"{stored.get('base_counts')!r} "
                   f"fresh={fresh.get('base_counts')!r}")
    if stored.get("case_data") != fresh.get("case_data"):
        out.append(f"case_data drift (判定差异): stored="
                   f"{stored.get('case_data')!r} "
                   f"fresh={fresh.get('case_data')!r}")
    return out


def _projection_diff_detail(sv: list, fv: list) -> list:
    """顺序无关语义投影的逐行差明细（first differing entry 锚点）。"""
    if len(sv) != len(fv):
        return [f"entry count: stored={len(sv)} fresh={len(fv)}"]
    for i, (a, b) in enumerate(zip(sv, fv)):
        if a != b:
            return [f"first differing entry #{i}: site={a.get('site')} "
                    f"sig={a.get('sig')} vs site={b.get('site')} "
                    f"sig={b.get('sig')}"]
    return []


def _template_fp_drifts(stored: dict, fresh: dict) -> list:
    stored_fp, fresh_fp = (stored.get("template_fingerprint") or {},
                           fresh.get("template_fingerprint") or {})
    diff_rels = [r for r in sorted(set(stored_fp) | set(fresh_fp))
                 if stored_fp.get(r) != fresh_fp.get(r)]
    if not diff_rels:
        return []
    return [f"template_fingerprint drift in: {diff_rels[:8]}"
            f"（共 {len(diff_rels)} 个文件）"]


def compare_recordings(stored: dict, fresh: dict) -> None:
    """判定面漂移/篡改具名判红（verdict 投影 / base_counts / case_data /
    template_fingerprint / 引擎与 GUT 栈版本 / 契约版本，消息带「判定
    差异」「引擎/GUT 版本」「防篡改拒绝」中文锚点）；纯条目重排与
    非语义字段差异不判红，转披露块（replay_differential /
    sequence_diff）可核查——存储 semantic_digest 公式不变、golden 无需
    为此改摘要字节（HIGH-1 修复：判红面不再用 semantic_digest 字符串
    全等，改顺序无关语义投影）。"""
    problems = _provenance_drifts(stored, fresh)
    problems += _invariant_drifts(stored, fresh)
    problems += _template_fp_drifts(stored, fresh)
    if problems:
        raise AssertionError(
            f"re-record comparison failed for case={stored.get('case')}:\n"
            + "\n".join(f"- {p}" for p in problems))
    _disclose_sequence_if_diverged(stored, fresh)


def _disclose_sequence_if_diverged(stored: dict, fresh: dict) -> None:
    se, fe = _entries_of(stored), _entries_of(fresh)
    if se == fe:
        return
    diff = sequence_diff(se, fe)
    _LAST_DISCLOSURE["value"] = {
        "replay_differential": True,
        "sequence_diff": diff,
        "replay_contract": REPLAY_FINGERPRINT_CONTRACT,
        "note": "非语义序列差异披露（判定面一致，未重录 golden）"}
    print("[replay differential] " + json.dumps(
        _LAST_DISCLOSURE["value"], ensure_ascii=False))


def compare_or_disclose(stored: dict, fresh: dict) -> "dict | None":
    _LAST_DISCLOSURE["value"] = None
    compare_recordings(stored, fresh)
    return _LAST_DISCLOSURE["value"]


def _site_counts(sites: list) -> dict:
    out: dict = {}
    for s in sites:
        out[s] = out.get(s, 0) + 1
    return dict(sorted(out.items()))


def _entry_keys(e: dict) -> set:
    out = set(e.keys())
    res = e.get("result")
    if isinstance(res, dict):
        out |= {f"result.{k}" for k in res}
    return out


def _key_set_diff(se: list, fe: list) -> "tuple[list, list]":
    old_keys = {k for e in se for k in _entry_keys(e)}
    new_keys = {k for e in fe for k in _entry_keys(e)}
    return sorted(new_keys - old_keys), sorted(old_keys - new_keys)


def _canonical(x) -> str:
    return json.dumps(x, ensure_ascii=False, sort_keys=True, default=str)


def _sig_set_diff(se: list, fe: list) -> "tuple[int, int]":
    old_sigs = {(e.get("site"), _canonical(e.get("sig"))) for e in se}
    new_sigs = {(e.get("site"), _canonical(e.get("sig"))) for e in fe}
    return len(new_sigs - old_sigs), len(old_sigs - new_sigs)


def _field_diff_lines(se: list, fe: list) -> list:
    added, removed = _key_set_diff(se, fe)
    sig_added, sig_removed = _sig_set_diff(se, fe)
    return ["2) 字段增删/签名差异："
            f"新增字段={added or '无'} 删减字段={removed or '无'}；"
            f"新增签名={sig_added} 删减签名={sig_removed}", ""]


def _verdict_number_lines(old: dict, new: dict) -> list:
    lines = ["3) 判定数字差异："]
    for key in ("base_counts", "case_data", "semantic_digest"):
        a, b = old.get(key), new.get(key)
        if a != b:
            lines.append(f"- {key}: old={a!r} new={b!r}")
    if len(lines) == 1:
        lines.append("- 无差异")
    lines.append("")
    return lines


def diff_account(old: dict, new: dict, case: str) -> str:
    """正式重录三段差异账（条目数变化、字段增删/签名差异、判定数字
    差异）。"""
    se = _entries_of(old or {})
    fe = _entries_of(new or {})
    so = [e.get("site") for e in se]
    fo = [e.get("site") for e in fe]
    lines = [f"### 差异账 {case}（{REPLAY_FINGERPRINT_CONTRACT}）",
             "", "1) 条目数变化："
             f"old={len(se)} new={len(fe)} Δ={len(fe) - len(se)}；"
             f"站点计数 old={_site_counts(so)} new={_site_counts(fo)}", ""]
    lines += _field_diff_lines(se, fe)
    lines += _verdict_number_lines(old or {}, new or {})
    return "\n".join(lines)
