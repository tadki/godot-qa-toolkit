"""SEE-1756 A7 —— 「执行还是跳过」的固定判定顺序（单源）。

顺序（判过即停，每个因素只由一处判）：
  1. 不可变异（扫描期，scopemanifest.filter_no_mutate——不进本函数）
  2. 等价（equivalent ledger 的查询结果——判定在本函数按序施加）
  3. 无测试覆盖（coverlink 的判定结果，经 coverage 回调注入）
  4. 上次结论可沿用（diffengine.plan_diff：header/scene/scope/签名/
     证书选面门/测试面摘要/verdict）
  5. 执行（budget 截断由 diffengine.budget_on_retry 承接 →
     budget_untouched / executed）

串行自规划、并发父层、卡尺寻址、dry-run 预估都调用 :func:`decide`，
各自不再单独判。差分复用只答「这次要不要重跑」；等价账本只答
「要不要一直跳过」；两者不重叠、互不读取。
"""

from __future__ import annotations

import sys

from dataclasses import dataclass, field

from godot_qa_toolkit.mutation.diffengine import budget_on_retry, plan_diff
from godot_qa_toolkit.mutation.equivalent import equivalent_label

# HIGH-2（R9）：steer-7 披露的一次性标志——R8 首版漏了模块级定义与
# sys import，披露路径必然 NameError（带证书已杀位点 + 显式目录面必触发）。
_killer_conservative_warned = False


class EquivalentAddressedError(ValueError):
    """`--mutation` 指向等价位点 → 具名失败 + 提示关总开关（契约 6）。"""


@dataclass
class GateOutcome:
    executed: list = field(default_factory=list)
    reused: dict = field(default_factory=dict)
    triggers: dict = field(default_factory=dict)   # sid → 最终判定（site_decisions）
    uncovered: list = field(default_factory=list)  # Mutant 对象（报告记录用）
    uncovered_reasons: dict = field(default_factory=dict)
    # SEE-1754 §SPEC-007：不可插桩且无测试身份的位点（module-scope/
    # declaration 行）——不计 uncovered、不进执行数、不卡 ok 门。
    load_time: list = field(default_factory=list)
    untouched: list = field(default_factory=list)
    budget_truncated: bool = False
    diff_plan: object = None                       # 底层 DiffPlan（披露复用）


def decide(*, mutants, header_hash, scopes, old_manifest, entries,
           equivalent=None, mutate_all=False, addressed=False,
           cert_validator=None, face_digest=None, selection_scripts=None,
           face_complete=False, scene_hash=None,
           coverage=None, budget=None, budget_fn=None,
           site_faces=None, site_selections=None) -> GateOutcome:
    """单位点固定顺序判定（A7 唯一出处）。

    equivalent: {stable_id: {"source": "system"|"project", "entry": ...}}
    （等价账本 query_file 的 matches；判定因子单源 = 账本）。
    coverage: callable([mutants]) -> (uncovered: {sid: reason}, covered:
    [mutant])——判定因子单源 = coverlink；None = 该入口不判覆盖
    （卡尺寻址既有契约：显式寻址绕过覆盖过滤；dry-run 零落盘同理）。
    """
    gate = GateOutcome()
    equivalent = equivalent or {}
    population = list(mutants)

    # ---- 2. 等价（账本判定，本函数只按序施加） --------------------------
    equivalent = _gate_equivalent_filter(equivalent, mutants)
    remaining = _apply_equivalent_triggers(gate, equivalent, population)

    # ---- 3. 无测试覆盖（coverlink 判定） -------------------------------
    diff_population = _apply_coverage_gate(gate, coverage, remaining)

    # ---- 4. 上次结论可沿用（差分复用） ---------------------------------
    plan = plan_diff(header_hash, scopes, old_manifest, diff_population,
                     entries, mutate_all=mutate_all,
                     cert_validator=cert_validator, addressed=addressed,
                     face_digest=face_digest,
                     selection_scripts=selection_scripts,
                     face_complete=face_complete, scene_hash=scene_hash,
                     site_faces=site_faces, site_selections=site_selections)
    gate.diff_plan = plan
    gate.reused = dict(plan.reused)
    for sid, trig in plan.triggers.items():
        gate.triggers[sid] = trig

    # steer-7（R9 措辞照实）：选面枚举不出来（显式 --tests 目录等 GUT
    # 收集语义不可静态复制的面——selection_scripts=None 且非全脸）时，
    # 击杀测试在不在本次选面里证明不了 → 已杀位点一律按
    # killer_not_selected 保守重跑（不是复用失效，是复用无法证明）。
    # 想让已杀位点沿用：不传 --tests，或传 .gd 文件 / 自动选面目录。
    _warn_killer_selection(gate, selection_scripts, face_complete)

    # ---- 5. 执行 / 预算截断 --------------------------------------------
    executed, untouched, truncated = _apply_budget_gate(
        plan, budget, budget_fn)
    gate.budget_truncated = truncated
    # R3：重跑位点保留其判定触发器（face_changed / killer_not_selected /
    # retry:* / new_site…——它们蕴含执行）；"executed" 只标没有更具体
    # 判定触发的位点（首次位点在无差分分支已有 new_site 等触发）。
    for m in executed:
        gate.triggers.setdefault(m.stable_id, "executed")
    for m in untouched:
        gate.triggers[m.stable_id] = "budget_untouched"
    gate.executed = executed
    gate.untouched = untouched
    return gate


def _gate_equivalent_filter(equivalent: dict, mutants: list) -> dict:
    """等价账本过滤（decide 机械抽取）：只保留本次 mutants 里存在的
    位点条目。"""
    if equivalent:
        return {sid: info for sid, info in equivalent.items()
                if any(m.stable_id == sid for m in mutants)}
    return {}


def _apply_equivalent_triggers(gate: GateOutcome, equivalent: dict,
                               population: list) -> list:
    """等价触发器施加（decide 机械抽取，触发器词表不变）：命中账本的
    位点具名单列且不进执行面；返回剩余位点。"""
    remaining = []
    for m in population:
        sid = m.stable_id
        info = equivalent.get(sid)
        if info is not None:
            gate.triggers[sid] = f"equivalent({equivalent_label(info)})"
            continue
        remaining.append(m)
    return remaining


def _apply_coverage_gate(gate: GateOutcome, coverage, remaining: list) -> list:
    """覆盖段判定（decide 机械抽取，判定序不变）：映射/投影判出的
    uncovered 位点具名并出执行面；load_time 标记（§SPEC-007）单独归档，
    不进 uncovered；返回进入差分复用的位点集（coverage=None 或无剩余
    → 原样返回）。"""
    diff_population = remaining
    if coverage is not None and remaining:
        uncovered_map, covered = coverage(remaining)
        # 注入缝宽容：list 形（无逐位点原因）按空表处理——既有测试面
        # 依赖该宽容（全 covered 时 .get 从不被调）。
        if not isinstance(uncovered_map, dict):
            uncovered_map = {}
        covered_ids = {m.stable_id for m in covered}
        load_ids = {sid for sid, reason in uncovered_map.items()
                    if reason == "load_time"}
        for m in remaining:
            if m.stable_id in covered_ids:
                continue
            if m.stable_id in load_ids:
                gate.triggers[m.stable_id] = "load_time"
                continue
            gate.triggers[m.stable_id] = uncovered_map.get(
                m.stable_id, "uncovered:not_covered")
        excluded_ids = covered_ids | load_ids
        uncovered_ids = {m.stable_id for m in remaining
                         if m.stable_id not in excluded_ids}
        gate.uncovered = [m for m in remaining
                          if m.stable_id in uncovered_ids]
        gate.uncovered_reasons = {sid: gate.triggers[sid]
                                  for sid in uncovered_ids}
        gate.load_time = [m for m in remaining
                          if m.stable_id in load_ids]
        diff_population = covered
    return diff_population


def _warn_killer_selection(gate: GateOutcome, selection_scripts,
                           face_complete: bool) -> None:
    """killer_not_selected 保守重跑的一次性 stderr 披露（decide 机械
    抽取，触发条件与措辞不变）：选面枚举不出来且账本里有已杀位点时
    具名说明沿用不可证明与沿用方法。"""
    if selection_scripts is None and not face_complete \
            and any(t == "killer_not_selected"
                    for t in gate.triggers.values()):
        global _killer_conservative_warned
        if not _killer_conservative_warned:
            _killer_conservative_warned = True
            print("mutation: killer selection face not enumerable "
                  "(explicit --tests dir face) — cannot prove killed "
                  "tests are in this run's selection, so previously-"
                  "killed sites rerun conservatively as "
                  "killer_not_selected; to let them be reused, omit "
                  "--tests or pass a .gd file / auto-selection dir",
                  file=sys.stderr)


def _apply_budget_gate(plan, budget, budget_fn) -> "tuple[list, list, bool]":
    """执行 / 预算截断（decide 机械抽取，截断语义不变）：返回
    (executed, untouched, 是否截断)。"""
    if budget is not None:
        apply_budget = budget_fn if budget_fn is not None else budget_on_retry
        executed, untouched = apply_budget(plan.executed, budget)
        return executed, untouched, len(plan.executed) > len(executed)
    return list(plan.executed), [], False


def decide_forced(mutants, equivalent) -> "tuple[list, dict]":
    """卡尺 `--mutation` 强制重跑：等价位点具名失败（契约 6 寻址条款）。"""
    hit = [m for m in mutants if m.stable_id in (equivalent or {})]
    if hit:
        info = equivalent[hit[0].stable_id]
        raise EquivalentAddressedError(
            f"--mutation targets an equivalent site "
            f"({equivalent_label(info)} at line "
            f"{getattr(hit[0], 'line', '?')}): the site is pruned by the "
            "equivalence ledger — rerun with GQT_MUTATION_EQUIVALENCE=0 "
            "to force execution")
    return list(mutants), {}
