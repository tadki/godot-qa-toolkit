"""SEE-1831② 零行为拆分：增量重建的重跑判定与 verdict 合并——重跑执行分桶、逐脚本/gherkin verdict 重算、计划 verdict 归并（`_merge_plan_verdicts`）与合并 verdict 主入口（`_merged_test_verdicts`）。自 increment.py 物理迁出，逻辑逐语句不变。"""

from __future__ import annotations

from godot_qa_toolkit.digest import sha256_file

from godot_qa_toolkit.measurement.attribution import gherkin_feature_of

from pathlib import Path

from godot_qa_toolkit.measurement.increment_baseline import (

    _legacy_family_state,

)

def _canonicalize_one_family_entry(merged: dict, ident: str, nm: str,
                                   fam: tuple, collisions:
                                   "list[dict] | None") -> None:
    """单个旧 basename 条目的删除家族处置（原样搬动的三分支）——唯一
    幸存者改写规范形态（幸存者判定保留、产物单一形态）；多幸存者无法
    消歧原样保留 + 具名披露；整族已删兜底剔除。"""
    _dead, survivors = fam
    full_survivors = [f"res://{r}" for r in survivors]
    if len(full_survivors) == 1:
        canon = f"{full_survivors[0]}::{nm}"
        if canon not in merged and ident in merged:
            merged[canon] = merged.pop(ident)
            if collisions is not None:
                collisions.append({
                    "basename_key": ident,
                    "candidates": sorted({ident, canon}),
                    "resolved": canon,
                    "reason": "legacy_basename_identity_"
                              "canonicalized_after_delete",
                })
    elif len(full_survivors) > 1:
        if collisions is not None:
            collisions.append({
                "basename_key": ident,
                "candidates": sorted(full_survivors),
                "resolved": "",
                "reason": "legacy_basename_identity_ambiguous_after_delete",
            })
    elif ident in merged:
        merged.pop(ident, None)
        if collisions is not None:
            collisions.append({
                "basename_key": ident,
                "candidates": sorted({ident}),
                "resolved": "",
                "reason": "legacy_basename_identity_dropped_with_family",
            })


def _canonicalize_deleted_families(merged: dict, families: dict,
                                   collisions: "list[dict] | None") -> None:
    """C3-R24（N1/§SPEC-038⑤）：删除家族的旧 basename 条目处置——唯一
    幸存者改写规范形态（幸存者判定保留、产物单一形态）；多幸存者无法
    消歧原样保留 + 具名披露；整族已删兜底剔除（_verdict_drop_removed
    已删时此处为空转）。"""
    for ident in list(merged):
        sc, _, nm = str(ident).partition("::")
        if not nm or sc.startswith("res://") \
                or sc.startswith("gherkin://"):
            continue
        fam = families.get(Path(sc).name)
        if fam is None:
            continue
        _canonicalize_one_family_entry(merged, ident, nm, fam, collisions)


def _disclose_unresolvable_legacy(merged: dict, tests_by_base: dict,
                                  collisions: "list[dict] | None") -> None:
    """tests_face/宇宙都恢复不出规范路径的旧 basename 条目原样保留并具名
    披露（不静默丢证据，C3-R22 D4/QA-R2）。C3-R25（N8）：gherkin://
    身份不属于旧 basename 形态，不得进披露。"""
    for ident in list(merged):
        sc, _, nm = str(ident).partition("::")
        if not nm or sc.startswith("res://") \
                or sc.startswith("gherkin://"):
            continue
        if not (tests_by_base.get(Path(sc).name) or []):
            if collisions is not None:
                collisions.append({
                    "basename_key": ident,
                    "candidates": [],
                    "resolved": "",
                    "reason": "legacy_basename_identity_kept_no_canonical_path",
                })


def _canonical_verdict_dedup(merged: dict, tests_face: "dict[str, str] | None",
                             arm_identities: "list[str] | None",
                             collisions: "list[dict] | None",
                             legacy_families: "dict | None" = None) -> None:
    """C3-R22（D4/QA-R2）：按规范身份（完整 res:// 路径）去重——升级
    过渡（旧 basename 形态基线 × 新 res:// 形态钩子）的增量合并会把同
    一物理测试的两种身份键并存。同 basename::name 的旧 basename 条目
    在规范条目在场时剔除（守恒：重跑重算应替换）；tests_face/宇宙都
    恢复不出规范路径的旧条目原样保留并具名披露（不静默丢证据）。
    两目录同名测试的规范身份互异，不受影响（D2 不回退）。
    C3-R24（N1/§SPEC-038⑤）：删除家族——唯一幸存者的旧 basename 条目
    改写规范形态（幸存者判定保留、产物单一形态）；多幸存者无法消歧
    原样保留 + 具名披露；整族已删兜底剔除。"""
    tests_by_base, _idents_by_base = _verdict_identity_index(tests_face,
                                                             arm_identities)
    replaced: list[tuple[str, str]] = []
    for ident in list(merged):
        sc, _, nm = str(ident).partition("::")
        if not nm or sc.startswith("res://") \
                or sc.startswith("gherkin://"):
            continue  # 已是规范形态 / gherkin 身份
        base = Path(sc).name
        twin = next((f"{full}::{nm}" for full in tests_by_base.get(base, [])
                     if f"{full}::{nm}" in merged and full != sc), None)
        if twin is not None:
            merged.pop(ident, None)
            replaced.append((ident, twin))
    if collisions is not None:
        for legacy, twin in replaced:
            collisions.append({
                "basename_key": legacy,
                "candidates": sorted({legacy, twin}),
                "resolved": twin,
                "reason": "legacy_basename_identity_replaced_by_canonical",
            })
        _disclose_unresolvable_legacy(merged, tests_by_base, collisions)
    _canonicalize_deleted_families(merged,
                                   legacy_families
                                   if legacy_families is not None else {},
                                   collisions)


def _verdict_identity_index(
        tests_face: "dict[str, str] | None",
        arm_identities: "list[str] | None") -> "tuple[dict, dict]":
    """脚本 basename → res:// 完整路径表 与 basename → 宇宙身份表。"""
    tests_by_base: dict[str, list[str]] = {}
    for rel in (tests_face or {}):
        base = Path(rel).name
        tests_by_base.setdefault(base, []).append("res://" + rel)
    idents_by_base: dict[str, list[str]] = {}
    for ident in arm_identities or []:
        sc, _, nm = str(ident).partition("::")
        if nm:
            idents_by_base.setdefault(Path(sc).name,
                                      []).append(str(ident))
    return tests_by_base, idents_by_base


def _drop_removed_test_identities(merged: dict, dropped_rels: set,
                                  dead_bases: "set[str] | None") -> None:
    """C3-R24（N1）：删除测试脚本按完整路径身份剔除；升级过渡旧 basename
    键仅整族已删才剔除（幸存在场保留，改写/披露归
    _canonical_verdict_dedup）。"""
    for ident in list(merged):
        sc = str(ident).partition("::")[0]
        if sc.startswith("gherkin://"):
            continue
        if sc.startswith("res://"):
            if sc[len("res://"):] in dropped_rels:
                del merged[ident]
        elif dead_bases and Path(sc).name in dead_bases:
            del merged[ident]


def _verdict_drop_removed(merged: dict, dropped_scripts: set,
                          removed_rels: set,
                          legacy_families: "dict | None" = None) -> None:
    """§SPEC-025：删除剔除——删除测试脚本按**完整路径身份**精确生效
    （C3-R24/N1：同名幸存者不受牵连）；删除生产文件（res:// rel）触达
    的身份从表中删除。"""
    dropped_rels = set(dropped_scripts or set())
    dead_bases = {base for base, (dead, _surv)
                  in (legacy_families or {}).items() if dead} or None
    _drop_removed_test_identities(merged, dropped_rels, dead_bases)
    for rel in removed_rels or set():
        for ident in list(merged):
            sc = str(ident).split("::", 1)[0]
            if sc.startswith("res://") and sc[len("res://"):] == rel:
                del merged[ident]


def _is_rerun_timeout(r: dict) -> bool:
    """§SPEC-047：超时是另一种语义（按名排除、旧行判定继承），与「没
    跑成」分流。L-P：只看结构化 `error_kind`（产品内唯一生产者
    `_rerun_one`）；「error 文本含 timed out」的旧分支无产品生产者，
    已清理。"""
    return r.get("error_kind") == "timeout"


def _rerun_launch_failure(r: dict) -> "dict | None":
    """「没跑成」形态 (i)：引擎拉起失败 / rc 缺失 / 执行异常（超时除外
    ——已在调用方按名排除）。None = 不是拉起失败。"""
    err = r.get("error")
    if err or r.get("rc") is None:
        return {"shape": "launch_or_rc_missing",
                "detail": str(err or "rc missing")}
    return None


def _rerun_evidence(r: dict) -> "tuple[set, set, set]":
    """执行证据三元组 (failing, pairs, executed)：新形态账读 `evidence`
    键；旧形态账（无 evidence 键）与 `_verdict_per_script` 同源，从完
    整输出尾部解析。"""
    ev = r.get("evidence")
    if isinstance(ev, dict):
        return ({str(x) for x in ev.get("failing") or []},
                {(str(s), str(n)) for s, n in (ev.get("pairs") or [])},
                {str(x) for x in ev.get("executed") or []})
    from godot_qa_toolkit.gutexec.parse import (
        _parse_failing_tests,
        executed_script_headers,
        parse_failures_with_scripts,
    )

    text = r.get("out") or ""
    return (_parse_failing_tests(text), parse_failures_with_scripts(text),
            executed_script_headers(text))


def _rerun_not_run_shape(rc: int, failing: set, pairs: set,
                         executed: set) -> "str | None":
    """「没跑成」形态 (ii)/(iii) 判定：rc≠0 且解析不出任何失败名、rc=0
    且零执行证据（无脚本头、无失败对、无失败名）。None = 跑成了（rc=0
    有证据，或 rc≠0 且有失败名——照旧逐名记红、分类沿基线）。"""
    if rc != 0 and not failing:
        return "rc_nonzero_no_failing_names"
    if rc == 0 and not executed and not pairs and not failing:
        return "zero_execution_evidence"
    return None


def _partition_rerun_executions(
        executions: "list[dict] | None") -> "tuple[list[dict], list[str], list[dict]]":
    """§SPEC-047：重跑脚本执行账三分离类——(ran, 超时脚本名, 没跑成账)。

    「没跑成」（续新作废）三种形态：
    - (i) launch_or_rc_missing：引擎拉起失败 / rc 缺失 / 执行异常（超时
      除外——超时是另一种语义，按名排除）；
    - (ii) rc_nonzero_no_failing_names：rc≠0 且解析不出任何失败名（含
      `Failed to load script … Parse error`）；
    - (iii) zero_execution_evidence：rc=0 且零执行证据（无脚本头、无
      失败对、无失败名）。
    「跑成了」（ran）= 其余：rc=0 有证据，或 rc≠0 且有失败名（照旧逐名
    记红、分类沿基线）。超时 → 按名排除（旧行事实与判定原样继承、
    `partial` + `excluded_tests` 披露、命令成功）。
    「没跑成」不出判定行——调用方在合并前把整轮续新作废（具名失败、
    地图字节不变）。"""
    ran: list[dict] = []
    timed_out: list[str] = []
    not_run: list[dict] = []
    for r in executions or []:
        script = str(r.get("script") or "")
        if not script:
            continue
        if _is_rerun_timeout(r):
            timed_out.append(Path(script).name)
            continue
        launch = _rerun_launch_failure(r)
        if launch is not None:
            not_run.append({"script": script, **launch})
            continue
        rc = int(r.get("rc"))
        failing, pairs, executed = _rerun_evidence(r)
        shape = _rerun_not_run_shape(rc, failing, pairs, executed)
        if shape is not None:
            not_run.append({"script": script, "shape": shape,
                            "detail": _RERUN_NOT_RUN_DETAIL[shape]})
            continue
        ran.append(r)
    return ran, timed_out, not_run


def _strip_fresh_for_excluded(fresh: dict,
                              excluded_bases: "set[str]") -> dict:
    """超时脚本（按 basename）的 fresh 身份不参与合并——旧行事实与判定
    原样继承（§SPEC-047）。`-gselect` 按名可能选中多个物理脚本：超时账
    覆盖该名的全部物理脚本，同名身份一并剥离。"""
    if not excluded_bases:
        return fresh
    out: dict = {}
    for key, view in (fresh or {}).items():
        if isinstance(view, dict):
            out[key] = {i: v for i, v in view.items()
                        if Path(str(i).split("::", 1)[0]).name
                        not in excluded_bases}
        else:
            out[key] = view
    return out


def _verdict_per_script(executions: list[dict]) -> dict:
    """重跑脚本执行账：脚本 basename → (rc, 解析失败名集, 脚本限定失败对,
    实际执行脚本头集)。C3-R23（V1）：同名碰撞下 `-gselect` 按 basename
    可能选中多个物理脚本——账必须携带脚本级证据（失败对 + 执行头）才能
    逐脚本归因，不能只按名字并集。C3-R24（N2/§SPEC-038⑥）：证据在
    截断之前从完整输出提取并随执行账保存（evidence 键），此处优先消费；
    out 允许截断只作披露，不再从尾部重解析——部分截断不得把本轮转红
    的同名前脚本记成绿。旧形态账（无 evidence 键）回退解析 out。
    §SPEC-047 前置条件：入参只含「跑成了」的账（没跑成/超时已在
    `_partition_rerun_executions` 分离——超时按名排除继承、没跑成整轮
    作废；不再把 rc 缺失/异常折成 1 保守记红）。"""
    from godot_qa_toolkit.gutexec.parse import (
        _parse_failing_tests,
        executed_script_headers,
        parse_failures_with_scripts,
    )

    per_script: dict[str, tuple] = {}
    for r in executions or []:
        script = str(r.get("script") or "")
        if not script:
            continue
        b = Path(script).name
        ev = r.get("evidence")
        if isinstance(ev, dict):
            failing = {str(x) for x in ev.get("failing") or []}
            pairs = {(str(s), str(n)) for s, n in (ev.get("pairs") or [])}
            executed = {str(x) for x in ev.get("executed") or []}
        else:
            out = r.get("out") or ""
            failing = _parse_failing_tests(out)
            pairs = parse_failures_with_scripts(out)
            executed = executed_script_headers(out)
        rc_raw = r.get("rc")
        rc = int(rc_raw) if rc_raw is not None else 1
        per_script[b] = (rc, failing, pairs, executed)
    return per_script


def _script_scoped_failed(script: str, name: str, rc: int,
                          failing: "set[str]", pairs: set,
                          executed: set) -> bool:
    """C3-R23（V1）：单身份失败判定按脚本级证据归因。

    §SPEC-047 前置条件：只消费「跑成了」的账（没跑成三形态与超时已在
    `_partition_rerun_executions` 分离——没跑成整轮续新作废、不出判定
    行；超时按名排除继承原判定）。原 N6 保守判红落点（第五形态 rc=0
    零执行证据、rc≠0 无失败名的 `(rc != 0)` 兜底）随该语义退役。

    - script 是完整 `res://` 路径且运行流带脚本头：只有它自己的失败对
      判红；Run Summary 通配仅在无任何具体脚本证据时按失败名集判红
      （摘要段是运行流的复制，具体证据在场时不得外溢到同名脚本）；有
      失败对但该名字无任何失败对时取保守方向——失败名集在场即红
      （C3-R24/N4：两套解析器不一致不得记绿）；其余 → 绿；
    - 无脚本头（旧形态/输出截断只剩摘要）或裸 basename 身份（升级过渡
      无法定向）：按失败名集判定（跑成了的账必有失败名或 rc=0）。"""
    if script.startswith("res://") and executed:
        if (script, name) in pairs:
            return True
        if ("*", name) in pairs:
            concrete = {n for (s, n) in pairs if s != "*"}
            return name not in concrete
        if pairs:
            return name in failing
        return name in failing
    return name in failing


def _verdict_recompute_rerun(merged: dict, per_script: dict) -> None:
    """重跑身份按脚本执行账**逐测试**重算（§SPEC-025/D8，R4）：
    失败名可解析时按名判定——通过的测试不得随脚本级 rc 整体标红；
    失败名空且 rc!=0 = 不可归因（输出不可解析/崩溃）保守整脚本红
    （不得无证据放绿）；red 分类沿基线（pre_existing 不被无依据改写
    为 new）；基线绿而本轮失败 = new。
    C3-R23（V1）：同名碰撞下按脚本头证据逐脚本归因——重跑腿未执行的
    物理脚本基线判定原样继承，不被同名脚本的执行账改写。"""
    for ident in list(merged):
        sc = str(ident).split("::", 1)[0]
        b = Path(sc).name
        acct = per_script.get(b)
        if acct is None:
            continue
        rc, failing, pairs, executed = acct
        if executed and sc.startswith("res://") and sc not in executed:
            continue
        name = str(ident).split("::", 1)[1]
        failed = _script_scoped_failed(sc, name, rc, failing, pairs,
                                       executed)
        if not failed:
            merged[ident] = {"verdict": "green"}
            continue
        prior = merged.get(ident) or {}
        cls = (prior.get("classification")
               if prior.get("verdict") == "red" else None) \
            or "new"
        merged[ident] = {"verdict": "red", "classification": cls,
                         "script": prior.get("script") or sc}


def _drop_gherkin_dropped(merged: dict, gherkin_dropped: set) -> None:
    """§SPEC-028：gherkin_dropped 的 feature 身份从表剔除（零行为拆分）。"""
    if not gherkin_dropped:
        return
    from godot_qa_toolkit.map_facts import gherkin_feature_of

    for ident in list(merged):
        if gherkin_feature_of(str(ident)) in gherkin_dropped:
            del merged[ident]


def _gherkin_rerun_all_passed(fresh_gherkin: dict) -> bool:
    """§SPEC-028：重跑腿**全部**执行账判定——任一 rc!=0 都算失败
    （多分片/多 rep 各算一账）；零执行账 = 失败（不落 green）。
    C3-R26（D2）第五形态：rc=0 且零 scenario 执行证据（执行脚本头
    空集——GUT 空收集/解析失败零测试执行）= 不可归因，不得按 rc==0
    放绿；缺 `executed_scripts` 键的旧形态账按既有 rc 口径（不回溯）。"""
    execs = fresh_gherkin.get("executions") or []
    # rc=0 是合法成功值——falsy 陷阱（`0 or 1`）会把成功当失败
    return bool(execs) and all(
        int(r.get("rc") if r.get("rc") is not None else 1) == 0
        for r in execs) and all(
        r.get("executed_scripts") is None or r.get("executed_scripts")
        for r in execs)


def _gherkin_failing_tests(fresh_gherkin: dict) -> "set[str] | None":
    """§SPEC-025/D8（R4）·C3-R27（D3）：重跑腿逐名失败名集合——与规范
    身份第二段**同一命名空间**（编译测试名；全部执行账并集——多分片/
    多 rep 任一失败都算）。执行账带 `failing_tests`（截断前
    `_parse_failing_tests` 提取）时返回该集合；缺席（旧形态账）返回
    None = 无法归因，调用方保守整键处理。执行账的 `failing_scenarios`
    是 scenario 名（`scenario_of_test` 桥回写），与身份段不同命名空间
    ——不得在此比对（D3 根因：两空间永不相等，失败场景被强制 green
    且增量路径无法恢复）。"""
    failing: set[str] = set()
    seen = False
    for r in (fresh_gherkin.get("executions") or []):
        ft = r.get("failing_tests")
        if ft is None:
            continue
        seen = True
        failing |= {str(x) for x in ft}
    return failing if seen else None


def _gherkin_leg_exec_source(fresh_gherkin: "dict | None",
                             gh_executions: "list[dict] | None"
                             ) -> "dict | None":
    """§SPEC-028/D14（R5）：gherkin 腿执行账来源（failing_scenarios 所在
    ——fresh_gherkin 臂字典无 executions 键，真实 map-update 路径此前整
    腿保守红）。"""
    gh_leg_execs = list(gh_executions or [])
    if fresh_gherkin is not None and not gh_leg_execs:
        gh_leg_execs = list(fresh_gherkin.get("executions") or [])
    if gh_leg_execs or fresh_gherkin is not None:
        return {"executions": gh_leg_execs}
    return None


def _verdict_gherkin_rerun(merged: dict, fresh_gherkin: dict,
                           gherkin_rerun: set,
                           identities: "list[str] | None" = None,
                           comparison: "dict | None" = None
                           ) -> "dict | None":
    """gherkin 重跑键（feature_changed/new）：**逐名**按重跑腿**全部**
    执行账判定（多分片/多 rep 任一失败都算失败）——失败名与身份第二段
    **同一命名空间**（编译测试名 `failing_tests`，C3-R27/D3；执行账的
    `failing_scenarios` 是 scenario 名命名空间，不在此比对）：通过身份
    green（不得随 feature 级 rc 整体标红）；失败或不一致 → red，分类沿
    基线（pre_existing/suspected_intolerant 保持 §SPEC-017 车道，基线绿
    而失败 = new）。失败名缺失（旧形态账）**或空集**（腿失败但零可归因
    名——不可归因）保守整键红（N6）。`gherkin_dropped` 的剔除由
    `_merged_test_verdicts` 无条件消费（D9）。`identities`（C3-R28/D5）：
    重跑臂的规范身份清单——新 feature 的身份不在基线表，按腿账补表
    （§SPEC-025 语义完备性：新增 feature 的判定必须进表）。"""
    from godot_qa_toolkit.map_facts import gherkin_feature_of

    gh_ok = _gherkin_rerun_all_passed(fresh_gherkin)
    failing_tests = _gherkin_failing_tests(fresh_gherkin)
    # §SPEC-050：对照结果三路路由——green → suspected_intolerant +
    # 声明草稿；red → 保持红、分类沿基线；no_evidence → 保持红 + 具名披露
    cmp_green, cmp_no_ev = _gherkin_comparison_sets(comparison)
    disclosure: dict = {"draft": [], "no_evidence": sorted(cmp_no_ev)}
    idents = [i for i in (identities or []) if i not in merged] \
        + list(merged)
    for ident in idents:
        key = gherkin_feature_of(str(ident))
        if key is None or key not in gherkin_rerun:
            continue
        if gh_ok:
            merged[ident] = {"verdict": "green"}
            continue
        # 失败腿：编译测试名（身份第二段，`failing_tests` 同命名空间）
        # 逐名判定（通过的测试名不标红）；失败名缺失（旧形态账）**或
        # 空集**（腿失败但零可归因名——不可归因）都保守整键红（C3-R25/N6：
        # 不得按空集逐名放绿，与 gut 腿「rc!=0 无失败名 = 保守红」对齐）。
        test_name = str(ident).split("::", 1)[1] \
            if "::" in str(ident) else ""
        failed = (not failing_tests) or test_name in failing_tests
        if not failed:
            merged[ident] = {"verdict": "green"}
            continue
        prior = merged.get(ident) or {}
        merged[ident] = _gherkin_rerun_red_record(
            str(ident), test_name, prior, key, cmp_green, disclosure)
    return disclosure


def _gherkin_comparison_sets(comparison: "dict | None") -> "tuple[set, set]":
    """§SPEC-050 对照结果集——green（疑似不耐受）与 no_evidence（具名
    披露）；对照账缺席/键缺席按空集。"""
    return (set((comparison or {}).get("green") or ()),
            set((comparison or {}).get("no_evidence") or ()))


def _gherkin_rerun_red_record(ident: str, test_name: str, prior: dict,
                              key: str, cmp_green: set,
                              disclosure: dict) -> dict:
    """失败身份的判定行构造（`_verdict_gherkin_rerun` 的红档单源）：
    对照绿 → `suspected_intolerant` + 声明草稿（§SPEC-050：不插桩对照
    绿 = 疑似插桩不耐受，具名车道）；其余分类沿基线（pre_existing /
    suspected_intolerant 保持既有车道，基线绿而失败 = new）。"""
    script = prior.get("script") or str(ident).split("::", 1)[0]
    if key in cmp_green:
        disclosure["draft"].append({
            "script": str(ident).split("::", 1)[0], "name": test_name,
            "reason": "uninstrumented comparison green while "
                      "attribution-instrumented red (feature "
                      "increment leg)"})
        return {"verdict": "red",
                "classification": "suspected_intolerant",
                "script": script}
    cls = (prior.get("classification")
           if prior.get("verdict") == "red" else None) or "new"
    return {"verdict": "red", "classification": cls, "script": script}


def _verdict_case_a_concrete(merged: dict, full_paths: "list[str]",
                             pairs: set) -> "set[str]":
    """Case A 具体归因腿：脚本头证据在场时按 (script, name) 建规范形态
    red；摘要通配（无具体证据的失败名）保守全路径红。返回已归因名集。"""
    concrete = sorted({(s, n) for (s, n) in pairs if s != "*"})
    concrete_names = {n for _s, n in concrete}
    wild = sorted({n for (s, n) in pairs if s == "*"} - concrete_names)
    for (s, n) in concrete:
        ident = f"{s}::{n}"
        if ident not in merged:
            merged[ident] = {"verdict": "red", "classification": "new",
                             "script": s}
    for n in wild:
        for fp in full_paths:
            ident = f"{Path(fp).name}::{n}"
            if ident not in merged:
                merged[ident] = {"verdict": "red", "classification": "new",
                                 "script": fp}
    return concrete_names | set(wild)


def _verdict_case_a_failures(merged: dict, full_paths: "list[str]",
                             failing: "set[str]", pairs: set,
                             executed: set) -> None:
    """Case A：执行账失败名（宇宙外身份）→ red 进表。C3-R23（V1）：有
    脚本头证据按 (script, name) 具体归因——同名碰撞下不再给未失败的
    另一目录同名脚本凭空建红；Run Summary 通配（无具体证据）与无头
    （旧输出形态）失败名保守全路径红。"""
    if executed and pairs:
        attributed = _verdict_case_a_concrete(merged, full_paths, pairs)
        residual = [n for n in sorted(failing) if n not in attributed]
    else:
        residual = sorted(failing)
    for fp in full_paths:
        base = Path(fp).name
        for name in residual:
            ident = f"{base}::{name}"
            if ident not in merged:
                merged[ident] = {"verdict": "red",
                                 "classification": "new",
                                 "script": fp}


def _verdict_add_new_identities(merged: dict, per_script: dict,
                                rerun_scripts: "set[str]",
                                tests_face: "dict[str, str] | None",
                                arm_identities: "list[str] | None") -> None:
    """重跑脚本里的新身份进判定表（§SPEC-025 宇宙覆盖 + C3-R6 Case A/B）。

    绿：行事实宇宙（merged.test_to_lines）里基线表没有的新身份 →
    `{"verdict": "green"}`（C3-R7：判定表必须覆盖行事实宇宙——通过测试
    不得从产物消失；51de7e3 行为恢复）。红：执行账（per_script 解析的
    失败名）→ red——不触达产品代码的测试没有归属事实（Case A）也要进表；
    `script` 字段 = `res://` 完整路径（`tests_face` 按 basename 反查——
    与全量建图条目同形态，物理跳过按完整路径命中；C3-R6 Case B）。"""
    tests_by_base, idents_by_base = _verdict_identity_index(
        tests_face, arm_identities)

    for script_base, (rc, failing, pairs, executed) in per_script.items():
        if script_base not in rerun_scripts:
            continue
        full_paths = tests_by_base.get(script_base, [])
        full = full_paths[0] if full_paths else None
        # 宇宙新身份：逐测试判定（与 _verdict_recompute_rerun 同口径——
        # 失败名可解析时只看 name in failing，脚本内其余通过测试记 green；
        # 全部不可解析（无失败名且 rc!=0）才整脚本保守红。C3-R8 退回2：
        # 此前 rc!=0 把同脚本其余新身份全记红 → mutation 把可杀的 mutant
        # 报成存活。C3-R23（V1）：同名碰撞按脚本级证据归因；重跑腿未
        # 执行的物理脚本不凭空补表（基线继承面负责）
        for ident in idents_by_base.get(script_base, []):
            if ident in merged:
                continue
            sc = str(ident).partition("::")[0]
            name = str(ident).partition("::")[2]
            if executed and sc.startswith("res://") and sc not in executed:
                continue
            failed = _script_scoped_failed(sc, name, rc, failing, pairs,
                                           executed)
            if not failed:
                merged[ident] = {"verdict": "green"}
            else:
                # script 字段 = 身份自己的完整路径（V1：同名碰撞下
                # full_paths[0] 是另一个目录的脚本，不得张冠李戴）
                merged[ident] = {"verdict": "red",
                                 "classification": "new",
                                 "script": (sc if sc.startswith("res://")
                                            else (full or sc))}
        # 执行账失败名（宇宙外身份，Case A）→ red（归因见
        # _verdict_case_a_failures）
        _verdict_case_a_failures(merged, full_paths, failing, pairs,
                                 executed)


def _merged_test_verdicts(baseline: dict, executions: list[dict],
                          rerun_scripts: set[str],
                          dropped_scripts: set[str],
                          removed_rels: set[str],
                          fresh_gherkin: "dict | None",
                          gherkin_rerun: set[str],
                          gherkin_dropped: set[str],
                          tests_face: "dict[str, str] | None" = None,
                          arm_identities: "list[str] | None" = None,
                          collisions: "list[dict] | None" = None,
                          legacy_families: "dict | None" = None,
                          gherkin_identities: "list[str] | None" = None,
                          gh_comparison: "dict | None" = None,
                          gh_disclosure_out: "dict | None" = None
                          ) -> "dict | None":
    """§SPEC-025：增量 verdict 表合并（重跑重算 / 未重跑继承 / 删除剔除）。

    - 基线表原样继承（未重跑身份逐位不变）；
    - 重跑脚本的身份按脚本执行账重算：rc==0 且无解析失败名 → green；
      有失败名 → red/new（增量形态新树的失败如实记 new）；
    - gherkin 重跑键（feature_changed/new）随重跑腿执行账逐名重算
      （C3-R27/D3：按与身份段同命名空间的编译测试名 `failing_tests`——
      通过 green，失败 red 分类沿基线，失败名缺失或空集保守整键红 N6）；
    - 删除测试脚本（完整路径身份，C3-R24/N1）与删除生产文件触达的
      身份剔除。
    C3-R22（D4）：规范身份去重——升级过渡（旧 basename 形态基线 × 新
    res:// 形态身份）的同物理测试双键并存剔除（删旧留新 + 具名披露）。
    `legacy_families`（C3-R24/§SPEC-038⑤）＝删除面升级过渡家族态；
    缺省时按 (dropped_scripts, tests_face) 现算。
    基线无表（旧产物）→ None（消费方按缺表具名 fail-loud）。"""
    base = baseline.get("test_verdicts")
    if not isinstance(base, dict):
        return None
    families = legacy_families
    if families is None:
        families = _legacy_family_state(dropped_scripts, tests_face)
    merged = dict(base)
    _verdict_drop_removed(merged, dropped_scripts, removed_rels, families)
    # §SPEC-028/D9（R4）：gherkin_dropped 剔除无条件消费——只删不重跑的
    # 轮次（fresh_gherkin=None）同样必须剔除（C2-R3 曾把它锁在
    # fresh_gherkin 门内，真实 map-update 端到端未生效）。
    _drop_gherkin_dropped(merged, gherkin_dropped)
    per_script = _verdict_per_script(executions)
    _verdict_recompute_rerun(merged, per_script)
    _verdict_add_new_identities(merged, per_script, rerun_scripts,
                               tests_face, arm_identities)
    if fresh_gherkin is not None:
        gh_disclosure = _verdict_gherkin_rerun(
            merged, fresh_gherkin, gherkin_rerun,
            identities=gherkin_identities, comparison=gh_comparison)
        if gh_disclosure_out is not None:
            # §SPEC-057：对照绿 feature 的红场景声明草稿经此接上产物
            # （此前调用点丢弃返回值 → suspected_intolerance_draft 缺席）
            gh_disclosure_out.update(gh_disclosure)
    _canonical_verdict_dedup(merged, tests_face, arm_identities, collisions,
                             legacy_families=families)
    return merged


def _merged_tests_face(root: Path, baseline: dict,
                       classes: dict) -> dict:
    """测试面内容绑定继承 + 变更/新增测试脚本按当前内容重算、删除剔除。
    §SPEC-052：面内非 GUT 执行脚本（辅助 / mock）的修改 / 新增走
    `test_face_changed`——只刷新绑定（零重跑），删除走 `test_removed`。"""
    face = dict(baseline.get("tests_face") or {})
    for rel in (classes.get("test_changed", []) + classes.get("test_new", [])
                + classes.get("test_face_changed", [])):
        p = Path(root) / rel
        if p.is_file():
            face[rel] = sha256_file(p)
    for rel in classes.get("test_removed", []):
        face.pop(rel, None)
    return face


def _merge_plan_verdicts(baseline: dict, root: Path, classes: dict,
                         executions: "list[dict] | None", rerun: set,
                         dropped: set, removed: set,
                         fresh_gherkin: "dict | None",
                         gh_executions: "list[dict] | None",
                         gherkin_rerun: set, gherkin_dropped: set,
                         merged: dict, merged_gherkin: "dict | None",
                         legacy_families: dict,
                         arm_invalid_reason: "str | None",
                         gh_comparison: "dict | None" = None
                         ) -> "tuple[dict | None, list, dict]":
    """§SPEC-025 verdict 合并（零行为搬动）：重跑身份按新执行结果重算
    （脚本级执行账 out 解析失败名），未重跑身份原样继承，删除剔除。
    C3-R6：新测试身份补表需要**合并后**的 tests_face（新文件的完整
    路径只在合并面里——基线面没有新文件）。返回 (merged_verdicts,
    merge_collisions)。"""
    face_after = _merged_tests_face(root, baseline, classes)
    merge_collisions: list = []
    gh_disclosure: dict = {}
    merged_verdicts = _merged_test_verdicts(
        baseline, executions or [], rerun, dropped, removed,
        _gherkin_leg_exec_source(fresh_gherkin, gh_executions),
        gherkin_rerun, gherkin_dropped,
        tests_face=face_after,
        arm_identities=sorted((merged.get("test_to_lines") or {}).keys()),
        collisions=merge_collisions,
        legacy_families=legacy_families,
        gherkin_identities=sorted(
            k for k in ((merged_gherkin or {}).get("test_to_lines") or {})
            if gherkin_feature_of(str(k)) in gherkin_rerun),
        gh_comparison=gh_comparison, gh_disclosure_out=gh_disclosure)
    if arm_invalid_reason:
        # C3-R31（决策 25/§SPEC-039）：feature 臂 invalid——其判定行
        # 不出场（GUT 臂判定与 arms_state 原样继承）。
        merged_verdicts = {
            k: v for k, v in (merged_verdicts or {}).items()
            if not str(k).startswith("gherkin://")}
    return merged_verdicts, merge_collisions, gh_disclosure


# 「没跑成」形态 (ii)/(iii) 的披露文案（键 = shape 值）
_RERUN_NOT_RUN_DETAIL = {
    "rc_nonzero_no_failing_names":
        "rc!=0 with no parsable failing names",
    "zero_execution_evidence":
        "rc=0 with no execution evidence",
}
