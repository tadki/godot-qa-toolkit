"""SEE-1806 批 4 窄修：执行证据判定（行表 / 判定表 / rerun_executions）。

只把有执行证据的身份视为本轮「跑成」：完整通道产物看行表与判定表；
增量腿另认 ``rerun_executions`` 的已执行脚本头与失败对身份。没有证据的
旧身份不得被补成零行新记录（否则覆盖被抹掉、失败被掩盖）。"""

from __future__ import annotations


def _res(ident: str) -> str:
    s = str(ident or "")
    return s if s.startswith("res://") else "res://" + s


def gherkin_paused() -> bool:
    """Gherkin 臂当前运行时停用（记录冻结且豁免/写回跳过/投影 disabled）。"""
    from godot_qa_toolkit.gutexec.env_config import gherkin_arm_disabled_fact

    return gherkin_arm_disabled_fact()


def _pairs_of(ev: dict) -> set:
    out: set = set()
    for pair in ev.get("pairs") or ():
        if isinstance(pair, (list, tuple)) and len(pair) == 2:
            script, name = str(pair[0]), str(pair[1])
            if script and script != "*":
                out.add(f"{script}::{name}")
    return out


def _entry_evidence(rec: dict) -> "tuple[set, set]":
    ev = rec.get("evidence")
    if not isinstance(ev, dict):
        return set(), set()
    return {str(s) for s in ev.get("executed") or ()}, _pairs_of(ev)


def execution_evidence(inc) -> "tuple[set, set]":
    """``rerun_executions`` 证据：已执行脚本头集合、失败对身份集合。"""
    executed: set = set()
    pair_idents: set = set()
    for rec in (inc or {}).get("rerun_executions") or ():
        if isinstance(rec, dict):
            ex, pairs = _entry_evidence(rec)
            executed |= ex
            pair_idents |= pairs
    return executed, pair_idents


def _has_prefix(prefix: str, idents) -> bool:
    return any(str(x).startswith(prefix) for x in idents)


def has_identity_evidence(ident, *, table: str, row_idents,
                          verdict_idents, executed, pairs) -> bool:
    """该旧身份在产物/执行账中是否有执行证据。

    行表/判定表命中（含脚本窗口按其脚本下方法身份前缀命中）或失败对
    身份命中；脚本窗口另认已执行脚本头。方法身份不因脚本执行头而推定
    跑成（脚本内被删/未跑的旧身份不得补零行）。"""
    s = str(ident)
    if s in row_idents or s in verdict_idents or s in pairs:
        return True
    prefix = s + "::"
    if _has_prefix(prefix, row_idents) or _has_prefix(prefix, verdict_idents):
        return True
    return table == "script_heads" and _res(s) in executed


def _payload_row_idents(payload) -> set:
    if not isinstance(payload, dict):
        return set()
    out: set = set()
    for key in ("test_to_lines", "script_to_lines"):
        out.update(str(k) for k in (payload.get(key) or {}))
    return out


def product_arm_evidence(product: dict, arm: str) -> "tuple[set, set]":
    """完整通道产物单臂证据：(行表身份集, 判定表身份集)。"""
    payload = ((product or {}).get("arms") or {}).get(arm)
    verdicts = {
        str(k) for k in ((product or {}).get("test_verdicts") or {})}
    return _payload_row_idents(payload), verdicts
