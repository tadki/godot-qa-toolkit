"""SEE-1420 Phase 1 — 差分引擎：跳过规则矩阵（D4）+ budget-on-retry（D6）。
SEE-1756 A5：连续超时计数（streak / 超时钉死档 / 毒窗口）已并入卡住登记表
（hang_registry 两次未判成瞬时的卡住即击杀）——本模块不再有第二套卡住计数；
旧库带退役档标签的条目按未知 verdict 处理，执行一次。

跳过规则（D4，照抄 clj sites-to-retry，契约化于 contract.md §4.3）：
- 未改 scope 且上次 killed → 跳过（复用）
- 未改 scope 且上次 survived → **永远重跑**（survived 永不缓存信任——红线）
- 未改 scope 且上次 timeout / run_error → 重跑（run_error 属基础设施存疑，
  宁跑不脏；超时位点的击杀判定由卡住登记表承接，跨轮累计）
- 未改 scope 且上次 suspect / invalid_mutant → 复用（重跑无信息增益；
  suspect 复用沿 v1 --resume 既有语义）
- scope hash 变更（或新 scope）→ 该 scope 全跑；header hash 变更 → 全文件全跑
- module 速断：全部 hash 同且无 retry 档位点 → 零 mutant 执行（baseline 仍
  实测——判定语义锚，§四.6 B 场景 GUT=1 baseline）

id 语义（D3）：id 仅寻址提示。复用前必须过两道校验，任一失败 = 告警 +
拒绝复用 + 降级重跑，绝不静默按 id 取条目：
1. 内容签名 (column, kind, original, mutated) 与当前 mutant 一致——
   不含绝对行号（FULL_SIGNATURE_KEYS 同源），行号只用于展示；
2. 条目 scope_hash 与当前 scope hash 一致（防"同签名异语义"的域内漂移）。
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field

from godot_qa_toolkit.mutation.ops import site_fields_equal

# 复用档 / 重跑档——矩阵的唯一出处（tests/unit/test_diff_matrix_see1420.py 逐格断言）。
# SEE-1756 A5：超时钉死档退役——旧库条目按未知 verdict 走
# retry:unknown_verdict 分支执行一次，不再有第二套卡住计数。
SKIP_VERDICTS = frozenset({"killed", "suspect", "invalid_mutant"})
RETRY_VERDICTS = frozenset({"survived", "timeout", "run_error"})

# steer-9：内容签名**不含绝对行号**——插行/删行后，其后未改动函数的
# 位点行号整体平移，但 scope_hash（函数文本逐字节）与位点内容（column/
# kind/original/mutated）相同 = 同一个变异体，必须照常复用。scope 哈希
# 是唯一内容锚（_classify_site 在签名之后立即比 scope_hash）；scope 内
# 序号（stable id 的 #n）区分同 scope 内内容相同的两个位点。OPS_VERSION
# 不升：条目格式未变，旧条目按新口径只会多复用、不会少跑。
FULL_SIGNATURE_KEYS = ("column", "kind", "original", "mutated")


@dataclass
class DiffPlan:
    executed: list = field(default_factory=list)   # 待执行 mutants（扫描序）
    reused: dict = field(default_factory=dict)     # stable_id → prior entry
    triggers: dict = field(default_factory=dict)   # stable_id → 判定理由
    header_changed: bool = False
    # SEE-1756 C3：挂载场景内容漂移——该脚本全部位点重跑一次。
    scene_changed: bool = False
    diff_active: bool = False                      # 旧 manifest 在场 ∧ 未 --mutate-all
    mutate_all: bool = False                       # --mutate-all 退路标记（披露口径 O3 对齐）
    # §SPEC-020（K-3）：单点寻址（--mutation/--lines）强制重跑——确认后的
    # 不终止条目也不在此面复用。
    forced_addressing: bool = False


def signature_matches(entry: dict, mutant) -> bool:
    """完整签名（FULL_SIGNATURE_KEYS 四项）逐项全等；比较实现与项目
    账本共用 ops.site_fields_equal（tidy2 DRY）。"""
    return site_fields_equal(entry, mutant, FULL_SIGNATURE_KEYS)


def plan_diff(header_hash: str, scopes: dict, old_manifest: dict | None,
              mutants: list, entries: dict, mutate_all: bool = False,
              cert_validator=None, addressed: bool = False,
              face_digest: "str | None" = None,
              selection_scripts: "list | None" = None,
              face_complete: bool = False,
              scene_hash: "str | None" = None,
              site_faces: "dict | None" = None,
              site_selections: "dict | None" = None) -> DiffPlan:
    """D4 矩阵：逐位点判 skip/retry。mutants 须已标 stable_id/scope_id。

    cert_validator（SEE-1550 §SPEC-007）：killed 条目的 killed_by 证书校验
    回调（None = 跳过校验直接复用——无身份上下文的既有调用面）。killer 改/
    删/依赖变 → 仅该 entry 重跑；证书缺失 → 保守重跑（fail-safe 只偏向
    重跑）；新增测试不影响旧 killed（证书只看 killer 自身，非整树指纹）。

    SEE-1756 A2：证书里的每个击杀测试还必须在本次选面里
    （selection_scripts = 本次选中的测试脚本 res:// 路径集；face_complete
    = 全脸审计面，击杀测试必在），否则重跑，触发器 killer_not_selected。
    SEE-1756 A3：没有证书的沿用（两次卡住的击杀、suspect）逐位点比较
    记录里存的测试面摘要（face_digest），不同则重跑，触发器 face_changed；
    invalid_mutant 与测试无关，不比较。
    """
    if mutate_all or old_manifest is None:
        return _fresh_plan(mutants, mutate_all)
    plan = DiffPlan(diff_active=True)
    plan.forced_addressing = bool(addressed)
    plan.header_changed = old_manifest.get("header_hash") != header_hash
    # SEE-1756 C3：挂载场景内容哈希并入位点身份——旧 manifest 无该键
    # （旧 schema）也判漂移，一次性重跑（与版本 bump 同向的一次性窗口）。
    plan.scene_changed = old_manifest.get("scene_hash") != scene_hash
    old_scopes = old_manifest.get("scopes") or {}
    for m in mutants:
        _classify_site(plan, m, scopes, old_scopes, entries, cert_validator,
                       face_digest=face_digest,
                       selection_scripts=selection_scripts,
                       face_complete=face_complete,
                       site_faces=site_faces,
                       site_selections=site_selections)
    return plan


def _fresh_plan(mutants: list, mutate_all: bool) -> DiffPlan:
    plan = DiffPlan(executed=list(mutants), diff_active=False,
                    mutate_all=mutate_all)
    reason = "mutate_all" if mutate_all else "no_prior_manifest"
    for m in mutants:
        plan.triggers[m.stable_id] = reason
    return plan


def _classify_site(plan: DiffPlan, m, scopes: dict, old_scopes: dict,
                   entries: dict, cert_validator,
                   face_digest: "str | None" = None,
                   selection_scripts: "list | None" = None,
                   face_complete: bool = False,
                   site_faces: "dict | None" = None,
                   site_selections: "dict | None" = None) -> None:
    """单位点判定（判定序：header → scope → 签名 → scope_hash → verdict）。"""
    sid = m.stable_id
    if plan.header_changed:
        plan.executed.append(m)
        plan.triggers[sid] = "header_changed"
        return
    if plan.scene_changed:
        plan.executed.append(m)
        plan.triggers[sid] = "scene_changed"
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
    _classify_by_verdict(plan, m, prior, cert_validator,
                         face_digest=face_digest,
                         selection_scripts=selection_scripts,
                         face_complete=face_complete,
                         site_faces=site_faces,
                         site_selections=site_selections)


def _face_matches(prior: dict, face_digest: "str | None") -> bool:
    """A3：记录里存的测试面摘要与本次摘要一致才可沿用（任一侧未知 =
    不能证明相同 = 保守重跑）。"""
    stored = prior.get("face_digest")
    return bool(stored) and bool(face_digest) and stored == face_digest


def _killer_selected(prior: dict, selection_scripts: "list | None",
                     face_complete: bool) -> "str | None":
    """A2 证书选面门：None = 击杀测试都在本次选面（可复用）；字符串 =
    重跑触发器。全脸审计面（face_complete）直接通过；选面未知也按不在
    处理（fail-safe 只偏向重跑，不扩大复用）。"""
    if face_complete:
        return None
    if selection_scripts is None:
        return "killer_not_selected"
    known = {str(s) for s in selection_scripts}
    for k in prior.get("killed_by") or []:
        if not isinstance(k, dict):
            continue
        if k.get("script_path") not in known:
            return "killer_not_selected"
    return None


def _classify_by_verdict(plan: DiffPlan, m, prior: dict,
                         cert_validator,
                         face_digest: "str | None" = None,
                         selection_scripts: "list | None" = None,
                         face_complete: bool = False,
                         site_faces: "dict | None" = None,
                         site_selections: "dict | None" = None) -> None:
    sid = m.stable_id
    verdict = prior.get("verdict")
    # 契约 5 粒度：该位点的测试面按它真正会跑的测试组算（行级 = 所在行
    # 的测试组；文件级/全量 = 整个面）。位点级缺省回退到调用方的标量。
    site_face = (site_faces or {}).get(sid)
    if site_face is None:
        site_face = face_digest
    site_sel = (site_selections or {}).get(sid)
    if site_sel is None:
        site_sel = selection_scripts
        site_face_complete = face_complete
    else:
        site_face_complete = False
    # §SPEC-023(f) + SEE-1756 A3：判为「变异体导致不终止」的击杀条目在
    # 测试面摘要一致时进复用集合——下一轮不重跑（重跑只会再卡一次）；面
    # 变了（新增/删除测试脚本、换选面）逐位点重跑，触发器 face_changed。
    if verdict == "killed" and prior.get("killed_by_nontermination") \
            and prior.get("killed_by") is None \
            and not plan.forced_addressing:
        if _face_matches(prior, site_face):
            plan.reused[sid] = prior
            plan.triggers[sid] = "reused:nontermination_killed"
            return
        plan.executed.append(m)
        plan.triggers[sid] = "face_changed"
        return
    # §SPEC-027/D7：基线红未剔除的降级车道已随 SEE-1756 A6 删除（该状态
    # 现在具名中止整轮，不再产出位点判定）——幸存永远重跑（红线不变）。
    if verdict in SKIP_VERDICTS:
        _classify_skipped(plan, m, prior, verdict, cert_validator,
                          site_face, site_sel, site_face_complete)
        return
    if verdict in RETRY_VERDICTS:
        plan.executed.append(m)
        plan.triggers[sid] = f"retry:{verdict}"
        return
    # 未知 verdict（旧 schema 残留，含退役的超时钉死档）——按重跑
    # 处理，绝不复用
    plan.executed.append(m)
    plan.triggers[sid] = f"retry:unknown_verdict:{verdict}"


def _classify_skipped(plan: DiffPlan, m, prior: dict, verdict: str,
                      cert_validator, site_face,
                      site_sel: "list | None",
                      site_face_complete: bool) -> None:
    """SKIP_VERDICTS 档的复用判定（_classify_by_verdict 机械抽取，
    判定顺序与触发器词表不变）：killed 走证书门 + 击杀测试选面门，
    suspect 比对测试面；invalid_mutant 与测试无关不比较。终局必是
    复用或重跑之一，返回即该位点判定完成。"""
    if verdict == "killed":
        cert_check = _cert_check(prior, cert_validator)
        if cert_check is not None:
            plan.executed.append(m)
            plan.triggers[m.stable_id] = cert_check
            return
        # SEE-1756 A2：证书有效还不够——每个击杀测试必须在本次选面。
        sel_check = _killer_selected(prior, site_sel,
                                     site_face_complete)
        if sel_check is not None:
            plan.executed.append(m)
            plan.triggers[m.stable_id] = sel_check
            return
    elif verdict == "suspect" and not _face_matches(prior, site_face):
        # A3：suspect 的沿用依赖测试面（结论与哪次选面有关）——面变
        # 即重跑；invalid_mutant 与测试无关，不比较。
        plan.executed.append(m)
        plan.triggers[m.stable_id] = "face_changed"
        return
    plan.reused[m.stable_id] = prior
    plan.triggers[m.stable_id] = f"reused:{verdict}"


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


def make_entry(m, record: dict, verdict: str,
               scopes: dict, now: float,
               face_digest: "str | None" = None) -> dict:
    """v2 per-mutant 条目（内容签名四项 column/kind/original/mutated，
    行号只用于展示 + scope 锚 + killed 证书 + 测试面
    摘要）。SEE-1756 A5：streak 字段退役——卡住计数唯一活在卡住登记表；
    A3：face_digest 是无证书沿用（不终止击杀 / suspect）的逐位点比较键。"""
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
        "executed_at": now,
    }
    if face_digest:
        entry["face_digest"] = face_digest
    if record.get("killed_by") is not None:
        entry["killed_by"] = record["killed_by"]
    # §SPEC-023(f)：判为「变异体导致不终止」的击杀来源随条目存取——复用
    # 轮的报告分得出来源。
    if record.get("killed_by_nontermination"):
        entry["killed_by_nontermination"] = True
    # SEE-1610 D2：test_face 随条目落盘（killed 场景机器面）。
    if record.get("test_face") is not None:
        entry["test_face"] = record["test_face"]
    return entry
