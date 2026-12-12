"""SEE-1420 Phase 1 — 差分引擎：跳过规则矩阵（D4）+ timeout_pinned（D5）
+ budget-on-retry（D6）。

跳过规则（D4，照抄 clj sites-to-retry，契约化于 contract.md §4.3）：
- 未改 scope 且上次 killed → 跳过（复用）
- 未改 scope 且上次 survived → **永远重跑**（survived 永不缓存信任——红线）
- 未改 scope 且上次 timeout / timeout_pinned / run_error → 重跑
  （timeout 重跑是 streak 递增的唯一通道；pinned 重跑防解除路径失效变永久
  毒条目；run_error 属基础设施存疑，宁跑不脏）
- 未改 scope 且上次 suspect / invalid_mutant → 复用（重跑无信息增益；
  suspect 复用沿 v1 --resume 既有语义）
- scope hash 变更（或新 scope）→ 该 scope 全跑；header hash 变更 → 全文件全跑
- module 速断：全部 hash 同且无 retry 档位点 → 零 mutant 执行（baseline 仍
  实测——判定语义锚，§四.6 B 场景 GUT=1 baseline）

id 语义（D3）：id 仅寻址提示。复用前必须过两道校验，任一失败 = 告警 +
拒绝复用 + 降级重跑，绝不静默按 id 取条目：
1. 全签名五元组 (line, column, kind, original, mutated) 与当前 mutant 一致；
2. 条目 scope_hash 与当前 scope hash 一致（防"同签名异语义"的域内漂移）。
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field

# 复用档 / 重跑档——矩阵的唯一出处（tests/unit/test_diff_matrix_see1420.py 逐格断言）。
SKIP_VERDICTS = frozenset({"killed", "suspect", "invalid_mutant"})
RETRY_VERDICTS = frozenset({"survived", "timeout", "timeout_pinned", "run_error"})

# D5：streak ≥ N 转 timeout_pinned；毒 run 守卫阈值（单 run timeout 占比
# ≥50% 且 ≥5 条 → 本 run 不落 streak）。
D5_TIMEOUT_PINNED_N = 2
D5_POISON_MIN_COUNT = 5
D5_POISON_RATIO = 0.5


def is_poison_window(hung_count: int, total: int) -> bool:
    """§SPEC-019(c)：毒 run / D5 毒窗口的**同一判据**——挂起不少于 5 个
    且占比不少于一半（含恰好一半，如 10 条挂 5 条）。冷腿循环的毒 run
    判定（`runner._is_poison_trend`）与这里 `apply_timeout_streaks` 的
    挂起结论共用本函数，保证同一读数两边一致（HR-1）。"""
    return (hung_count >= D5_POISON_MIN_COUNT and total > 0
            and hung_count / total >= D5_POISON_RATIO)


FULL_SIGNATURE_KEYS = ("line", "column", "kind", "original", "mutated")


@dataclass
class DiffPlan:
    executed: list = field(default_factory=list)   # 待执行 mutants（扫描序）
    reused: dict = field(default_factory=dict)     # stable_id → prior entry
    triggers: dict = field(default_factory=dict)   # stable_id → 判定理由
    header_changed: bool = False
    diff_active: bool = False                      # 旧 manifest 在场 ∧ 未 --mutate-all
    mutate_all: bool = False                       # --mutate-all 退路标记（披露口径 O3 对齐）
    # §SPEC-020（K-3）：单点寻址（--mutation/--lines）强制重跑——确认后的
    # 不终止条目也不在此面复用。
    forced_addressing: bool = False


def signature_matches(entry: dict, mutant) -> bool:
    return all(entry.get(k) == getattr(mutant, k) for k in FULL_SIGNATURE_KEYS)


def plan_diff(header_hash: str, scopes: dict, old_manifest: dict | None,
              mutants: list, entries: dict, mutate_all: bool = False,
              cert_validator=None, addressed: bool = False) -> DiffPlan:
    """D4 矩阵：逐位点判 skip/retry。mutants 须已标 stable_id/scope_id。

    cert_validator（SEE-1550 §SPEC-007）：killed 条目的 killed_by 证书校验
    回调（None = 跳过校验直接复用——无身份上下文的既有调用面）。killer 改/
    删/依赖变 → 仅该 entry 重跑；证书缺失 → 保守重跑（fail-safe 只偏向
    重跑）；新增测试不影响旧 killed（证书只看 killer 自身，非整树指纹）。
    """
    if mutate_all or old_manifest is None:
        return _fresh_plan(mutants, mutate_all)
    plan = DiffPlan(diff_active=True)
    plan.forced_addressing = bool(addressed)
    plan.header_changed = old_manifest.get("header_hash") != header_hash
    old_scopes = old_manifest.get("scopes") or {}
    for m in mutants:
        _classify_site(plan, m, scopes, old_scopes, entries, cert_validator)
    return plan


def _fresh_plan(mutants: list, mutate_all: bool) -> DiffPlan:
    plan = DiffPlan(executed=list(mutants), diff_active=False,
                    mutate_all=mutate_all)
    reason = "mutate_all" if mutate_all else "no_prior_manifest"
    for m in mutants:
        plan.triggers[m.stable_id] = reason
    return plan


def _classify_site(plan: DiffPlan, m, scopes: dict, old_scopes: dict,
                   entries: dict, cert_validator) -> None:
    """单位点判定（判定序：header → scope → 签名 → scope_hash → verdict）。"""
    sid = m.stable_id
    if plan.header_changed:
        plan.executed.append(m)
        plan.triggers[sid] = "header_changed"
        return
    if old_scopes.get(m.scope_id) != scopes.get(m.scope_id):
        plan.executed.append(m)
        plan.triggers[sid] = ("scope_new" if m.scope_id not in old_scopes
                              else "scope_changed")
        return
    prior = entries.get(sid)
    if prior is None:
        plan.executed.append(m)
        plan.triggers[sid] = "new_site"
        return
    if not signature_matches(prior, m):
        print(f"diff: id {sid} full-signature drift "
              f"(stored {prior.get('line')}:{prior.get('column')} "
              f"{prior.get('kind')} vs current {m.line}:{m.column} "
              f"{m.kind}) — refusing to reuse by id, degrading to rerun",
              file=sys.stderr)
        plan.executed.append(m)
        plan.triggers[sid] = "signature_drift"
        return
    if prior.get("scope_hash") != scopes.get(m.scope_id):
        plan.executed.append(m)
        plan.triggers[sid] = "scope_hash_drift"
        return
    _classify_by_verdict(plan, m, prior, cert_validator)


def _classify_by_verdict(plan: DiffPlan, m, prior: dict,
                         cert_validator) -> None:
    sid = m.stable_id
    verdict = prior.get("verdict")
    # §SPEC-023(f)：判为「变异体导致不终止」的击杀条目直接进复用集合——
    # 下一轮不重跑（重跑只会再卡一次、白付等待；该位点的重跑无增益）。
    # 无证书不再阻复用（它没有断言击杀证书可言）；选面/被测范围变化的
    # 漂移在上面的 scope/signature 门已先行重跑。
    if verdict == "killed" and prior.get("killed_by_nontermination") \
            and not plan.forced_addressing:
        plan.reused[sid] = prior
        plan.triggers[sid] = "reused:nontermination_killed"
        return
    # §SPEC-027/D7（R4）：无跳过原语车道升级的 survived（失败 ⊆ 基线红，
    # pre_existing_only 标记）与旧 suspect 同信息量——差分复用（重跑无
    # 增益）；普通 survived 仍重跑（RETRY 语义不变）。
    if verdict in SKIP_VERDICTS or (verdict == "survived"
                                    and prior.get("pre_existing_only")):
        if verdict == "killed":
            cert_check = _cert_check(prior, cert_validator)
            if cert_check is not None:
                plan.executed.append(m)
                plan.triggers[sid] = cert_check
                return
        plan.reused[sid] = prior
        plan.triggers[sid] = f"reused:{verdict}"
        return
    # §SPEC-020（K-3）：**确认后的**不终止条目（timeout_pinned 且带
    # pinned_confirmed）进复用集合——不再每轮重跑、不白付等待；选面/被测
    # 范围变化的漂移在上面的 scope/signature 门已先行重跑。未确认的
    # timeout_pinned（D5 跨轮 streak 口径）与 timeout 仍每轮重跑。
    if verdict == "timeout_pinned" and prior.get("pinned_confirmed") \
            and not plan.forced_addressing:
        plan.reused[sid] = prior
        plan.triggers[sid] = "reused:timeout_pinned_confirmed"
        return
    if verdict in RETRY_VERDICTS:
        plan.executed.append(m)
        plan.triggers[sid] = f"retry:{verdict}"
        return
    # 未知 verdict（旧 schema 残留）——按重跑处理，绝不复用
    plan.executed.append(m)
    plan.triggers[sid] = f"retry:unknown_verdict:{verdict}"


def _cert_check(prior: dict, cert_validator) -> str | None:
    """killed 条目证书门：None = 通过（复用）；字符串 = 重跑触发器。"""
    killed_by = prior.get("killed_by")
    if killed_by is None:
        # 证书缺失（解析失败轮 / 旧条目）——保守重跑，绝不静默复用
        return "cert_missing"
    if cert_validator is not None and not cert_validator(killed_by):
        return "killer_changed"
    return None


def budget_on_retry(executed: list, budget: int) -> tuple[list, list]:
    """D6：budget 按差分后 retry 数计；截断保序（拒轮转——seq 寻址与差分
    对照的固定基准不可破坏）。返回 (final_executed, untouched)。"""
    if budget <= 0:
        # 负/零预算 = 零执行面（与 v1 mutants[:budget<=0] 的 no_sites 守卫同向）
        return [], list(executed)
    if len(executed) <= budget:
        return executed, []
    return executed[:budget], executed[budget:]


def budget_truncation_flag(retry_total: int, budget: int) -> bool:
    """SEE-1717 §SPEC-011：budget 截断是否发生（截断前 retry 面数 >
    budget）。披露键由调用方按旗标条件落 summary——未截断零键增量。"""
    return retry_total > budget


def untouched_ranges(untouched: list) -> list[list[int]]:
    """未触达位点的行号区间（连续行合并）——D6 强制披露的 untouched 面。"""
    if not untouched:
        return []
    lines = sorted(m.line for m in untouched)
    ranges: list[list[int]] = [[lines[0], lines[0]]]
    for ln in lines[1:]:
        if ln <= ranges[-1][1] + 1:
            ranges[-1][1] = ln
        else:
            ranges.append([ln, ln])
    return ranges


def prior_timeout_streak(prior: dict | None) -> int:
    """D5：只有 timeout/timeout_pinned 链条上的 streak 延续；其余归零。"""
    if prior and prior.get("verdict") in ("timeout", "timeout_pinned"):
        return int(prior.get("timeout_streak") or 0)
    return 0


def streak_for(prior: dict | None, verdict: str,
               poison: bool = False) -> tuple[int, str]:
    """单位点 streak 判定（循环内乐观落盘与窗口收尾修正共用一套公式）。

    返回 (streak, verdict_out)：timeout 非毒窗口 streak+1，≥N 转
    timeout_pinned；非超时一律解除清零；毒窗口 timeout 保留原 streak。
    """
    base = prior_timeout_streak(prior)
    if verdict != "timeout":
        return 0, verdict
    streak = base if poison else base + 1
    return streak, ("timeout_pinned" if streak >= D5_TIMEOUT_PINNED_N
                    else "timeout")


def make_entry(m, record: dict, verdict: str, streak: int,
               scopes: dict, now: float) -> dict:
    """v2 per-mutant 条目（全签名五元组 + scope 锚 + streak + killed 证书）。"""
    entry = {
        "id": m.stable_id,
        "scope_id": m.scope_id,
        "scope_hash": scopes.get(m.scope_id),
        "line": m.line,
        "column": m.column,
        "kind": m.kind,
        "original": m.original,
        "mutated": m.mutated,
        "verdict": verdict,
        "reason": record.get("reason", ""),
        "timeout_streak": streak,
        "executed_at": now,
    }
    # §SPEC-020（K-3）：同轮复核确认的不终止标记随条目存取（差分复用门
    # 只对**确认后的**不终止生效）。
    if record.get("pinned_confirmed"):
        entry["pinned_confirmed"] = True
    if record.get("killed_by") is not None:
        entry["killed_by"] = record["killed_by"]
    # SEE-1738 R-11：报错差集击杀来源随条目存取——落 v2 库后不再丢失；
    # 复用条目在报告里可分辨击杀来源。`summary.error_diff_killed` 仍只计
    # 本轮新判（复用条目不进本轮 results），契约文字归 Doc 轮。
    if record.get("killed_by_error_diff"):
        entry["killed_by_error_diff"] = True
    # §SPEC-023(f)：判为「变异体导致不终止」的击杀来源随条目存取——复用
    # 轮的报告分得出来源（与 R-11 同款）。
    if record.get("killed_by_nontermination"):
        entry["killed_by_nontermination"] = True
    # SEE-1610 D2：test_face 随条目落盘（killed 场景机器面）。
    if record.get("test_face") is not None:
        entry["test_face"] = record["test_face"]
    # §SPEC-027/D7（R4）：无跳过原语车道升级 survived 的复用标记
    # （失败 ⊆ 基线红——与旧 suspect 同信息量，差分按 SKIP 语义复用）。
    if record.get("pre_existing_only"):
        entry["pre_existing_only"] = True
    return entry


@dataclass
class StreakOutcome:
    records: list = field(default_factory=list)   # 终态 verdict 记录（含 pinned 转化）
    entries: list = field(default_factory=list)   # 待落盘 v2 条目
    pinned_ids: list = field(default_factory=list)
    suspended: bool = False


def apply_timeout_streaks(raw_pairs: list, prior_entries: dict,
                          scopes: dict, now: float) -> StreakOutcome:
    """D5 落定：streak 计数 + pinned 转化 + 毒 run 守卫。

    raw_pairs: [(mutant, record)]——record 为 _mutant_record 同构形态，verdict
    为本轮原始判定。毒 run 守卫按本调用窗口（串行=整 run；并发=worker 分片，
    契约披露此口径）计算：timeout ≥5 且占比 ≥50% → 本窗口 timeout 不落
    streak（保留原 streak），报告披露 timeout streak suspended。
    """
    timeout_count = sum(1 for _, r in raw_pairs if r["verdict"] == "timeout")
    executed_n = len(raw_pairs)
    poison = is_poison_window(timeout_count, executed_n)
    outcome = StreakOutcome(suspended=poison)
    for m, record in raw_pairs:
        prior = prior_entries.get(m.stable_id)
        streak, verdict = streak_for(prior, record["verdict"], poison=poison)
        if verdict == "timeout_pinned":
            record = {**record, "reason": (
                f"{record.get('reason', '')}; timeout_pinned after "
                f"{streak} consecutive timeouts (streak >= "
                f"{D5_TIMEOUT_PINNED_N}) — degraded from timeout")}
            outcome.pinned_ids.append(m.stable_id)
        final = {**record, "verdict": verdict}
        outcome.records.append(final)
        outcome.entries.append(make_entry(m, final, verdict, streak, scopes, now))
    return outcome
