"""§SPEC-064 / B06d-4：账本身份随事实更新——确认跑完脚本旧身份剔除（单出处纯逻辑）。

只处理「已确认跑完」的 GUT 脚本（本轮有执行身份事实、脚本不在 `not_run`/
`timed_out` 也不在 `skipped_scripts`）：其旧 method 身份若在本轮结果身份集
里不存在（改名、删测试方法），写回时剔除记录指针并回报剔除列表供披露。
未重跑脚本、未确认跑完的脚本、整脚本跳过（`facts["skipped_scripts"]`，由
`assemble_gut_facts` 按「段含 `[Script skipped]` 且腿正常收尾且零测试行」
如实组装）一律不参与剔除、旧记录原样保留；零命中（`test_to_lines` 空值）
与有测试行产出的显式跳过都算「存在」，不剔除。
"""

from __future__ import annotations


def _s(v) -> str:
    return "" if v is None else str(v)


def _d(v) -> dict:
    return v if isinstance(v, dict) else {}


def _l(v) -> list:
    return list(v) if isinstance(v, (list, tuple, set)) else []


def _norm_rel(v) -> str:
    return _s(v).removeprefix("res://")


def _script_of(entry) -> str:
    return _s(_d(entry).get("script")) if isinstance(entry, dict) else _s(entry)


def confirmed_gut_scripts(fg: dict) -> set[str]:
    """本轮确认跑完的 GUT 脚本 rel 集：`executed_scripts` 扣除 `not_run`、
    `timed_out` 与整脚本跳过 `skipped_scripts` 点名的脚本（防洗白口径不变——
    只用于身份存在性）。"""
    fg = _d(fg)
    done = {_norm_rel(s) for s in _l(fg.get("executed_scripts"))}
    bad = {_norm_rel(_script_of(x)) for x in _l(fg.get("not_run"))}
    bad |= {_norm_rel(s) for s in _l(fg.get("timed_out"))}
    bad |= {_norm_rel(_script_of(x)) for x in _l(fg.get("skipped_scripts"))}
    return {s for s in done - bad if s}


def present_method_idents(fg: dict) -> set[str]:
    """本轮结果里「存在」的方法身份集（执行过零命中、显式跳过均在内）。"""
    fg = _d(fg)
    keys = (set(_d(fg.get("test_to_lines"))) | set(_d(fg.get("verdicts")))
            | {_s(x) for x in _l(fg.get("ran_idents"))})
    return {k for k in keys if "::" in k and not k.startswith("gherkin://")}


def _in_confirmed(ident: str, confirmed: set) -> bool:
    if "::" not in ident or ident.startswith("gherkin://"):
        return False
    return _norm_rel(ident.partition("::")[0]) in confirmed


def stale_method_identities(*, base: dict, fg: dict) -> list[str]:
    """在册旧身份中属于确认跑完脚本但本轮已不存在者（排序去重）。"""
    if not isinstance(fg, dict):
        return []
    confirmed = confirmed_gut_scripts(fg)
    if not confirmed:
        return []
    present = present_method_idents(fg)
    out = [s for s in base if _in_confirmed(s, confirmed) and s not in present]
    return sorted(set(out))


def prune_stale_gut_identities(fg: dict, base: dict, ptr: dict,
                               rm_m: list, rm_s: list) -> list[str]:
    """写回时执行旧身份剔除（从 base/ptr 摘除并进 `remove_methods` 指针
    移除集——`merge_heads` 的移除步骤在并入之后执行，保证指针真正删除），
    返回被剔除的身份列表供续新结果披露。"""
    stale = stale_method_identities(base=base, fg=fg)
    for ident in stale:
        ptr["method_heads"].pop(ident, None)
        if ident not in rm_m:
            rm_m.append(ident)
        base.pop(ident, None)
    return stale
