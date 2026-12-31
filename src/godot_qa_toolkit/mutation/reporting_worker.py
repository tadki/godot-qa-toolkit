"""SEE-1831② 零行为拆分：worker 腿分类——腿级 killed 记录、脚本感知新判定、前置条件、skip 摘除与 `classify_worker_leg`/`_classify_worker_leg_impl`。自 reporting.py 物理迁出，逻辑逐语句不变。"""

from __future__ import annotations

from godot_qa_toolkit.mutation.ops import Mutant  # noqa: F401 — 类型注解引用（字符串注解，不运行求值）

def _leg_killed_record(m, new_failures, ownership_fn, project_root,
                       original_src) -> dict:
    """killed 记录 + killer 证书签发（与冷通道相同签发面）。"""
    from godot_qa_toolkit.mutation.identity import killer_certificate

    record = _mutant_record(
        m, "killed",
        f"new failures after {m.kind} {m.original}→{m.mutated}: "
        f"{sorted(new_failures)[:3]}", src=original_src)
    if ownership_fn is not None:
        owner = ownership_fn()
        if owner is not None:
            cert = killer_certificate(
                new_failures, owner, project_root,
                ownership_source=getattr(owner, "source",
                                         "runtime_mapping"))
            if cert is not None:
                record["killed_by"] = cert
    return record


def _script_aware_new(failing_names, failing_scripts, baseline_names,
                      baseline_red_map) -> set:
    """§SPEC-P2-R1-D2：裸名差集的脚本限定精化。

    - baseline_red_map 非 None：逐 (script, name) 精确豁免；同名脚本不在
      基线红集合 → 该失败是真新失败（绿脚本同名 killer 照杀）。
    - map 为 None（旧路径/无脚本标题）或腿无脚本标题 → 回退裸名差集。"""
    if baseline_red_map is None or not failing_scripts:
        return failing_names - baseline_names
    try:
        from godot_qa_toolkit.mutation import runner as _rm
        face_map = getattr(_rm, "_FACE_SCRIPT_BY_BASENAME", {}) or {}
    except Exception:
        face_map = {}
    new = set()
    for name in failing_names:
        # D2-R1：通配 ("*", name) 条目是 Run Summary 的重复回显，不授予
        # 豁免——只有「脚本归属 + 名」精确命中基线红的失败才是既有失败；
        # 其它（含同名绿脚本 killer 的失败）都是真新失败 → killed。
        # §SPEC-032/D13（Leader 修正）：观测 wrapper→original 映射后按
        # 完整路径精确豁免（D10：同名绿测不得被 basename 豁免误伤）。
        covered = any(
            (_face_resolve(scr, face_map), name) in
            {(s2, n2) for s2, n2 in (baseline_red_map or set())}
            for scr, n in failing_scripts
            if n == name and scr != "*")
        if not covered:
            new.add(name)
    return new


def classify_worker_leg(m, leg, baseline_failures, baseline_dirty,
                        ownership_fn, project_root, original_src,
                        baseline_red_map=None) -> dict:
    verdict = _classify_worker_leg_impl(m, leg, baseline_failures,
                                        baseline_dirty, ownership_fn,
                                        project_root, original_src,
                                        baseline_red_map=baseline_red_map)
    # SEE-1606 §SPEC-P3：worker 腿早停信息随 verdict 披露（marker 契约与
    # 冷通道一致——宿主在首个新增失败处中断后续脚本）。
    if getattr(leg, "bail_info", None):
        verdict = {**verdict, "kill_bail_info": dict(leg.bail_info)}
    # SEE-1610 §SPEC-JSON：worker 腿 test_face 披露（与冷通道同键）。
    info = getattr(leg, "allow_info", None)
    if info:
        verdict = {**verdict, "test_face": {
            "requested": int(info.get("requested") or 0),
            "kept": int(info.get("kept") or 0),
            "removed": int(info.get("removed") or 0),
            "whole_script_fallback": int(info.get("whole") or 0),
            "overlap_red": int(info.get("overlap_red") or 0)}}
    else:
        from godot_qa_toolkit.mutation import runner as _r
        if getattr(_r, "_ACTIVE_ALLOW_TESTS", None):
            verdict = {**verdict, "test_face": {
                "requested": None, "kept": None, "removed": None,
                "whole_script_fallback": None, "marker_missing": True}}
    return verdict


def _worker_leg_preconditions(m, leg, tag: str, src: str) -> "dict | None":
    """worker 腿的前置失守分类（``_classify_worker_leg_impl`` 的早退面
    拆分，radon 棘轮面；SEE-1738 tidy）——命中即返回具名记录（判定与
    文案与拆分前逐位一致），未命中返回 None，调用方继续正常判定。

    D-DVP：目标编译失败 → invalid_mutant（与冷通道 beacon-invalid 同档
    同语义）；L1/L4 beacon 失败 → run_error（数据不可信，绝不 killed/
    survived）。"""
    if getattr(leg, "target_compile_invalid", False):
        return _mutant_record(
            m, "invalid_mutant",
            "mutant fails to compile in the resident worker "
            "(target reload non-zero, can_instantiate=false) — "
            "cold-beacon-equivalent invalid", src=src)
    if not leg.hash_ok:
        return _mutant_record(
            m, "run_error", f"worker beacon: disk hash mismatch for {tag}",
            src=src)
    if getattr(leg, "timeout", False):
        # §SPEC-020（K-3）：常驻腿的宿主不终止/腿级响应超时归 timeout 档
        # （与冷通道 host_hung 同口径，不再落 run_error）。
        return _mutant_record(
            m, "timeout",
            f"worker leg timed out after {m.kind} {m.original}→{m.mutated} "
            f"— host wait exceeded (same tier as cold host_hung)",
            src=src)
    if not leg.gut_ran:
        # §SPEC-021：宿主目录面上限到点的具名证据在场 → 与冷通道腿超时
        # 同档的 timeout verdict（原因含配置上限值）；卡住计数见 hang_registry
        # / executor ok 口径随冷通道 timeout 语义走。无超时证据的
        # gut_ran=false 仍是笼统 run_error（既有默认路径不动）。
        if getattr(leg, "dir_capped", False):
            return _mutant_record(
                m, "timeout",
                f"worker leg directory-face wait exceeded the configured "
                f"host cap ({getattr(leg, 'dir_wait_ms', None)} ms, derived "
                f"from the session leg timeout) for {tag} — named host "
                f"timeout, same tier as cold-channel leg timeout", src=src)
        return _mutant_record(
            m, "run_error", f"worker leg: no GUT run stream for {tag}",
            src=src)
    # SEE-1623 H1：0 测试执行（选面收集为空）= 无运行流证据——与冷通道
    # L4 门同语义 fail-close，不得落 fail_count==0 的假 survived；
    # canary 只是兜底，通道自身判定必须可信。
    if getattr(leg, "tests_ran", None) == 0:
        return _mutant_record(
            m, "run_error",
            f"no GUT run stream evidence for {tag} — worker leg "
            f"ran 0 tests (face glob matched no test scripts)", src=src)
    return None


def _worker_leg_skip_removed(leg) -> int:
    """SEE-1631 §SPEC-027：worker 腿结构化物理跳过证据（skip_red/allow
    的 removed/marked 上限）→ 被移除红测数（解析失败按 0）。"""
    skip_info = getattr(leg, "skip_red_info", None) or {}
    face_info = getattr(leg, "allow_info", None) or {}
    try:
        return max(int(skip_info.get("marked") or 0),
                   int(skip_info.get("removed") or 0),
                   int(face_info.get("removed") or 0))
    except (TypeError, ValueError):
        return 0


def _classify_worker_leg_impl(m, leg, baseline_failures, baseline_dirty,
                              ownership_fn, project_root, original_src,
                              baseline_red_map=None) -> dict:
    """worker 腿 → verdict（与冷通道同一 kill 语义：失败名差集 + 同档分类）。

    worker 腿的 L1/L4 beacon 失败 → run_error（数据不可信，绝不 killed/
    survived）；killed 走与冷通道相同的 killer 证书签发面。D-DVP：目标
    编译失败 → invalid_mutant（与冷通道 beacon-invalid 同档同语义）。"""
    src = original_src
    tag = f"{m.kind} {m.original}→{m.mutated}"
    early = _worker_leg_preconditions(m, leg, tag, src)
    if early is not None:
        return early
    # SEE-1631 §SPEC-027：baseline_skip 物理跳过生效（结构化证据
    # removed/marked>=1）且 fail_count==0（红测已被物理移除）→ survived
    # 具名跳过原因；无跳过证据时维持既有 fail_count==0 早退语义。
    if baseline_dirty:
        removed = _worker_leg_skip_removed(leg)
        if removed >= 1 and leg.fail_count == 0:
            return _mutant_record(
                m, "survived",
                f"baseline_skip applied (physically skipped {removed} red "
                f"test(s)) after {tag} (worker leg) — real survival",
                src=src)
    if leg.fail_count == 0:
        return _mutant_record(
            m, "survived", f"tests passed after {tag} (worker leg)", src=src)
    new_failures = _script_aware_new(leg.failing_tests,
                                     leg.failing_scripts,
                                     baseline_failures,
                                     baseline_red_map)
    if new_failures:
        return _leg_killed_record(m, new_failures, ownership_fn,
                                  project_root, src)
    if baseline_dirty:
        # SEE-1631 §SPEC-027：baseline_skip 物理跳过生效（结构化
        # skip_red/test_face 证据在场且 removed/marked>=1）→ 空差集 =
        # 真实存活（不落 suspect），worker 车道与冷车道同语义。
        removed = _worker_leg_skip_removed(leg)
        if removed >= 1:
            return _mutant_record(
                m, "survived",
                f"baseline_skip applied (physically skipped {removed} red "
                f"test(s)) with empty diff after {tag} (worker leg) — "
                f"real survival", src=src)
        # §SPEC-027/D7（Leader 复核修正）：worker 腿拿不到整面执行完的
        # 结构化证据（无 tail/无选面规模）→ 失败 ⊆ 基线红保持 suspect
        # （Harti 语义：无法区分"没抓住"与"没跑到"）；跳过生效的升级走
        # 上方 skip_red_info 具名通道。
        return _mutant_record(
            m, "suspect",
            f"dirty baseline ∧ empty diff after {tag} (worker leg)", src=src)
    return _mutant_record(
        m, "survived",
        f"only pre-existing failures after {tag} (worker leg)", src=src)


def _mutant_record(m: "Mutant", verdict: str, reason: str,
                   src: str | None = None) -> dict:
    """统一 mutant 明细记录形态（契约 §4.3 failures 项）。

    SEE-1416：扩列 column/operator/line_text——Mutant 的定位面全量透出，
    agent 不必打开源文件对照。所有 verdict（含 killed / 静态预检 invalid）
    同构升级；resume 复用重建走同一函数，保证新旧记录形态逐字段一致。
    §SPEC-1420-04：增 id 列（D3 寻址提示；未标定 scope 的 mutant 为空串）。
    """
    record = {"file": m.file, "line": m.line, "column": m.column,
              "kind": m.kind, "operator": m.operator,
              "original": m.original, "mutated": m.mutated,
              "verdict": verdict, "reason": reason,
              "id": getattr(m, "stable_id", "") or ""}
    if src is None:
        return record
    return {**record, "line_text": line_text_of(src, m.line)}


def _face_resolve(observed: str, face_map: "dict[str, str]") -> str:
    """观测脚本 → 原脚本完整路径（wrapper basename 映射；无命中原样）。"""
    from pathlib import Path as _P
    if not face_map:
        return observed
    return face_map.get(_P(observed).name, observed)


def line_text_of(src: str, line: int) -> str:
    """变异行原文；行号越界返回空串（不吞错误——记录仍可判读）。"""
    lines = src.splitlines()
    return lines[line - 1] if 0 < line <= len(lines) else ""
