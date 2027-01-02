"""SEE-1420 — mutation 执行面规划器（P1 差分 / P3 寻址 / P2 覆盖过滤）。

三模式互斥落定（自 runner.py 迁出——<800 行 + 复杂度门纪律）：
- 卡尺寻址（§SPEC-1420-11 + SEE-1691 §SPEC-004）：`--mutation` 单 id
  强制新执行（公平重跑通道不变）；`--lines` / `file#lines` 行寻址在无
  失效因素时复用 v2 条目并披露 `diff_skipped`，两者都绕过覆盖过滤；
- worker 注入（retry_ids）：父层已规划，只执行注入面，不写 manifest；
- 串行自规划：D4 差分矩阵 → P2 覆盖前置过滤 → D6 budget-on-retry。
"""

from __future__ import annotations

from pathlib import Path


from godot_qa_toolkit.coverlink import (COVERAGE_PREFILTER_MISS_STATES,
                        MAP_PATH_UNRESOLVED, coverage_prefilter_summary)
from godot_qa_toolkit.mutation.prefilter import apply_coverage_prefilter
from godot_qa_toolkit.mutation.diffengine import budget_truncation_flag, untouched_ranges
from godot_qa_toolkit.mutation.host_wait import face_key as _face_key
from godot_qa_toolkit.mutation.identity import certificate_valid
from godot_qa_toolkit.mutation.sitegate import (decide as gate_decide,
                       decide_forced as gate_decide_forced)
from godot_qa_toolkit.mutation.reporting import (_dry_run_result, _mutant_record,
                        killed_by_certificate_rows,
                        reused_nontermination_killed_ids)
from godot_qa_toolkit.mutation.resume2 import ResumeStoreV2
from godot_qa_toolkit.stagetiming import StageClock

__all__ = ["dry_run_estimate", "plan_execution", "reuse_disclosure_from_plan"]


def store_face_digest(tests_glob: "str | None",
                      tests_scripts: "list | None",
                      project_root: "str | None" = None) -> "str | None":
    """SEE-1756 A3：测试面摘要的唯一出处（host_wait.face_key 同源键——
    显式脚本集优先，否则目录 glob）。选面未知 → None（沿用保守重跑）。
    SEE-1754 §SPEC-018：普通目录 glob 在给出 project_root 时枚举为排序
    稳定脚本清单——与包含同一批脚本的显式 ``.gd`` 清单同键（跨形态
    证书沿用前提）；枚举不出（空目录/不存在路径）回退 glob 键。"""
    if tests_glob is None and not tests_scripts:
        return None
    if not tests_scripts and project_root is not None:
        scripts = _enumerable_dir_scripts(project_root, tests_glob)
        if scripts:
            return _face_key(None, scripts)
    return _face_key(tests_glob, tests_scripts)


def _enumerable_dir_scripts(project_root: str,
                            tests_glob: "str | None") -> "list[str] | None":
    """§SPEC-018：普通 ``res://`` 目录 glob → GUT 同语义的排序稳定脚本
    清单（gutexec.face.collect_test_scripts 单源：test_ 前缀 +
    include_subdirs + tests.exclude）。非目录形（``.gd`` 文件 / 选择
    目录 / 不存在路径 / 非测试目录）→ None（沿用调用方既有路径）。"""
    if not tests_glob:
        return None
    g = str(tests_glob).replace("\\", "/")
    if not g.startswith("res://") or g.endswith(".gd"):
        return None
    rel = g[len("res://"):].rstrip("/")
    if not rel:
        return None
    from godot_qa_toolkit.mutation.truth_lines import SELECT_ROOT
    if f"/{SELECT_ROOT}/" in g:
        return None  # 选择目录走既有 wrapper 名反查，不在此枚举
    base = Path(project_root).resolve() / rel
    if not base.is_dir():
        return None
    from godot_qa_toolkit.gutexec.face import collect_test_scripts, gutconfig_face
    from godot_qa_toolkit.measurement.classify import tests_exclude_entries
    excluded, _features = tests_exclude_entries(str(project_root))
    # §SPEC-030 H1：`.gutconfig.json` 从**项目根**读取（GUT 同语义）——
    # 旧实现传了 `--tests` 目录，根配置 include_subdirs/自定义 prefix/
    # tests.exclude 全部落空（KOL 实证漏 217 个脚本）。
    scripts = collect_test_scripts(str(Path(project_root).resolve()), [g],
                                   gutconfig_face(Path(project_root).resolve()),
                                   excluded)
    return list(scripts)


def scene_hash_for(project_root: str, path) -> str:
    """SEE-1756 C3：目标脚本挂载场景的内容哈希（identity.scene_mount_hash
    单源；manifest 与差分判定同源同值）。"""
    from godot_qa_toolkit.timing import project_relative
    from godot_qa_toolkit.mutation.identity import scene_mount_hash

    rel = project_relative(project_root, str(path))
    return scene_mount_hash(project_root, "res://" + rel)


def coverage_gate_callback(*, mapped_by_line=None, fold_fn=None,
                           reuse_coverage, prefilter, clock=None,
                           instrumentable=None):
    """steer-8：覆盖段判定（映射层无映射行 + 覆盖投影）的**共用实现**——
    串行自规划与并发父层同一出处；负对照（去掉判定处即失效）只需删这一处。

    mapped_by_line：行级运行时映射（None = 该入口无映射层判定）；
    fold_fn：callable([lines]) → {line: folded_line}（sitefold 折行，
    父层行组口径；None = 原行直查）；prefilter：可注入缝（planning 走
    _x seam，串行走直连）；instrumentable：折叠行的可插桩集（SEE-1754
    §SPEC-007：不可插桩的 module-scope/declaration 位点在此标记
    load_time——没有测试身份也测不到，不进执行数不计 uncovered）。"""
    def _coverage(remaining):
        reasons: dict = {}
        pool = remaining
        # 映射层：可插桩行但无映射测试 → uncovered；不可插桩行（声明/
        # module 级）→ load_time（§SPEC-007，与串行/并行同一判别点）。
        if mapped_by_line is not None:
            if fold_fn is not None:
                folded, _unattributed = fold_fn(
                    [getattr(m, "line", -1) for m in remaining])
            else:
                folded = {}
            with_map: list = []
            for m in remaining:
                line = getattr(m, "line", -1)
                fl = folded.get(line, line)
                if instrumentable and fl not in instrumentable:
                    reasons[m.stable_id] = "load_time"
                    continue
                if fl in mapped_by_line and not mapped_by_line.get(fl):
                    reasons[m.stable_id] = "uncovered:no_mapped_tests"
                    continue
                with_map.append(m)
            pool = with_map
        if reuse_coverage and pool:
            if clock is not None:
                with clock.stage("prefilter"):
                    uncovered, pool2 = prefilter(pool)
            else:
                uncovered, pool2 = prefilter(pool)
            reasons.update({m.stable_id: "uncovered:not_covered"
                            for m in uncovered})
            pool = pool2
        return reasons, pool
    return _coverage


def load_time_disclosure(load_time_sites: list) -> "dict | None":
    """load_time 位点的 summary 披露形（§SPEC-007 具名可追踪）：无位点
    返回 None（零键增量）。"""
    if not load_time_sites:
        return None
    return {"count": len(load_time_sites),
            "sites": {m.stable_id: getattr(m, "line", -1)
                      for m in load_time_sites}}


def selection_scripts_for_gate(project_root: str, tests_glob: "str | None",
                               tests_scripts: "list | None",
                               ) -> "list | None":
    """SEE-1756 A2：证书选面门的「本次选面脚本集」解析单源。

    - 全脸审计面（glob None）：返回 None——门按 face_complete 直通；
    - 运行时映射给了脚本集：原样用（原始 res:// 路径）；
    - 选择目录 glob：wrapper 名 → 原始脚本路径反查（与 materialize 同源）；
    - 单脚本 glob：清单即它本身；
    - 普通 res:// 目录：GUT 同语义枚举（§SPEC-018，排序稳定）；
    - 其余（枚举不出来的面）：None = 选面未知 → 门按不在处理（fail-safe
      只偏向重跑，不扩大复用）。"""
    if tests_glob is None:
        return None
    if tests_scripts:
        return list(tests_scripts)
    g = str(tests_glob).replace("\\", "/")
    if g.endswith(".gd"):
        return [g]
    from godot_qa_toolkit.mutation.truth_lines import SELECT_ROOT
    if f"/{SELECT_ROOT}/" in g:
        from pathlib import Path as _P
        root = str(_P(str(project_root)).resolve())
        sel_fs = _P(root) / g.removeprefix("res://")
        if sel_fs.is_dir():
            from godot_qa_toolkit.mutation import truth_select as _ts
            by_name = _ts._test_scripts_by_name(root)
            out: list = []
            for w in sorted(sel_fs.glob("*.gd")):
                paths = by_name.get(w.name)
                if paths and len(paths) == 1:
                    out.append(paths[0])
            return out or None
        return None
    # SEE-1754 §SPEC-018：普通目录面可枚举（GUT 收集语义单源）——证书
    # 选面门拿得到本次选面脚本集，已杀位点不再因目录形态保守重跑。
    return _enumerable_dir_scripts(project_root, tests_glob)


def reuse_disclosure_from_plan(plan) -> dict:
    """SEE-1717 §SPEC-014：差分复用被评估时的恒在场披露键——
    resumed / diff_skipped / killed_by_certificates（含缺证书计数）。
    证书取自 plan.reused 条目自身（与实时通道同口径）；证书行与缺证书
    计数由 reporting.killed_by_certificate_rows 单源拼装（T-3 合一，
    与 runhelp._reuse_presence_disclosure 同出处）。"""
    certs, omitted = killed_by_certificate_rows(plan.reused)
    out = {
        "resumed": len(plan.reused or {}),
        "diff_skipped": sorted(plan.reused or {}),
        "killed_by_certificates": certs,
        "retry_total": len(plan.executed or []),
    }
    if omitted:
        out["killed_cert_omitted"] = omitted
    # §SPEC-023(f)：无证书的复用击杀条目里「变异体导致不终止」的来源同样可分辨。
    nt_ids = reused_nontermination_killed_ids(plan.reused)
    if nt_ids:
        out["reused_nontermination_killed"] = nt_ids
    return out

def dry_run_estimate(file_label, mutants, budget, scoped, total_sites,
                      project_root, tests_glob, binary_kind, resume2_store,
                      mutate_all, header_hash, scope_hashes,
                      attention: str | None = None,
                      identity: dict | None = None,
                      select_ids: "list[str] | None" = None,
                      select_lines: "list[int] | None" = None,
                      tests_scripts: "list | None" = None,
                      equivalent: "dict | None" = None,
                      site_faces: "dict | None" = None,
                      site_selections: "dict | None" = None,
                      scene_hash_override: "str | None" = None):
    """SPEC-009 清点模式（零 GUT/零落盘）+ §SPEC-1420-18 差分计数预估
    （manifest 在场时按 D4 矩阵估 retry 面，只读）。

    Doc 复核（§SPEC-004）：寻址口径与实跑 `_plan_selection` 同门——
    `--mutation`（select_ids，含与 `--lines` 同传）强制重跑，估算不查差
    分复用；`--lines` 行寻址在无失效因素时按 D4 矩阵复用。"""
    # steer-5：`--mutation` 指向等价位点 → dry-run 与实跑同一个具名错误
    # （实跑在 _plan_selection 经 gate_decide_forced 具名失败；dry-run
    # 不得给出「没事可做」的绿结论）。
    if select_ids is not None:
        addressed = [m for m in mutants if m.stable_id in set(select_ids)]
        gate_decide_forced(addressed, equivalent or {})
    est_store = resume2_store if resume2_store is not None else \
        ResumeStoreV2(project_root, file_label, tests_glob,
                      binary_kind=binary_kind, identity=identity,
                      scene_hash=scene_hash_for(project_root, file_label))
    old = est_store.load_manifest()
    if old is not None and not mutate_all and select_ids is None:
        # 返修（Atlas Code Review MEDIUM-2）：dry-run 与实跑共用同一 killer
        # 证书校验口径——证书失效的重跑面必须进 retry_estimate，不得按
        # "零执行"误报（§SPEC-004 dry-run 与实跑一致）。
        # SEE-1756 A2/A3：dry-run 与实跑同一判定面——选面门与测试面摘要
        # 用同一参数；选面未知时按保守重跑估（fail-safe 方向，不夸大复用）。
        gate = gate_decide(
            mutants=mutants, header_hash=header_hash, scopes=scope_hashes,
            old_manifest=old, entries=est_store.load_entries(),
            equivalent=equivalent, mutate_all=mutate_all, addressed=False,
            cert_validator=lambda kb: certificate_valid(kb, project_root),
            face_digest=store_face_digest(tests_glob, tests_scripts,
                                          project_root=project_root),
            selection_scripts=selection_scripts_for_gate(
                project_root, tests_glob, tests_scripts),
            face_complete=tests_glob is None,
            scene_hash=(scene_hash_override
                        if scene_hash_override is not None
                        else scene_hash_for(project_root, file_label)),
            coverage=None, budget=None,
            site_faces=site_faces, site_selections=site_selections)
        # retry_estimate 保持「差分后 retry 面」口径（预算前）；截断标记
        # 由 budget_truncation_flag 另行披露（既有契约不变）。
        retry = len(gate.executed)
        estimate = {"diff_available": True, "retry_estimate": retry,
                    "executed_estimate": min(retry, budget),
                    "site_decisions": gate.triggers}
        if budget_truncation_flag(retry, budget):
            # SEE-1717 §SPEC-011：截断具名披露（budget/total_sites 同场；
            # 未截断零键增量，stdout 相对基点逐字节不变）。
            estimate["budget_truncated"] = True
            estimate["budget"] = budget
    else:
        # SEE-1756 M8（契约 12）：dry-run 与四条入口同一判定面——无差分
        # 分支同样过等价账本：等价位点带着判定单列（site_decisions），
        # 不计入 retry_estimate。
        gate = gate_decide(
            mutants=mutants, header_hash=header_hash, scopes=scope_hashes,
            old_manifest=None, entries={}, equivalent=equivalent,
            mutate_all=mutate_all, addressed=select_ids is not None,
            cert_validator=None, coverage=None, budget=None,
            site_faces=site_faces, site_selections=site_selections,
            scene_hash=scene_hash_override)
        retry = len(gate.executed)
        estimate = {"diff_available": False, "retry_estimate": retry,
                    "executed_estimate": min(retry, budget),
                    "site_decisions": gate.triggers}
        if budget_truncation_flag(retry, budget):
            estimate["budget_truncated"] = True
            estimate["budget"] = budget
            estimate.setdefault("total_sites", total_sites)
    if attention is not None:
        estimate = {**estimate, "attention": attention}
    return _dry_run_result(file_label, mutants, budget, scoped,
                           total_sites=total_sites, estimate=estimate)


def plan_execution(path, project_root, mutants, header_hash, scope_hashes,
                    budget, tests_glob, binary_kind, resume2_store,
                    mutate_all, retry_ids, select_ids, select_lines,
                    reuse_coverage, attention, mutant_slice, original_src,
                    identity: dict | None = None, clock=None,
                    tests_scripts: "list[str] | None" = None,
                    map_path: "str | None | object" = MAP_PATH_UNRESOLVED,
                    equivalent: "dict | None" = None,
                    site_faces: "dict | None" = None,
                    site_selections: "dict | None" = None,
                    mapped_lines: "dict | None" = None,
                    instrumentable_lines: "set | None" = None):
    """执行面规划（P1 差分 / P3 寻址 / P2 覆盖过滤三模式互斥落定）。

    返回 (prior_entries, reused, untouched, disclosures, executed_list,
    uncovered_records)。worker 注入路径（retry_ids）不自建 plan、不写
    manifest（父层单点写）；`--mutation` 单 id 强制新执行绕过差分，
    `--lines` / `file#lines` 行寻址走差分复用（SEE-1691 §SPEC-004）。
    tests_scripts = 本次 tests_glob 承载的测试脚本集（投影层需要）；
    map_path = selection 已解析映射路径（A06；None = 不可得则投影层下沉
    不过滤）。
    """
    store2 = resume2_store if resume2_store is not None else ResumeStoreV2(
        project_root, str(path), tests_glob, binary_kind=binary_kind,
        identity=identity,
        face_digest=store_face_digest(tests_glob, tests_scripts,
                                      project_root=project_root),
        scene_hash=scene_hash_for(project_root, path))
    disclosures: dict = {}
    if attention is not None:
        disclosures["attention"] = attention
    if select_ids is not None or select_lines is not None:
        return _plan_selection(store2, mutants, select_ids, select_lines,
                               disclosures, header_hash=header_hash,
                               scope_hashes=scope_hashes,
                               mutate_all=mutate_all,
                               project_root=project_root,
                               tests_glob=tests_glob,
                               tests_scripts=tests_scripts,
                               scene_hash=scene_hash_for(project_root,
                                                         path),
                               equivalent=equivalent,
                               site_faces=site_faces,
                               site_selections=site_selections)
    if retry_ids is not None:
        return _plan_worker(mutants, retry_ids, disclosures)
    return _plan_serial(store2, path, project_root, mutants, header_hash,
                        scope_hashes, budget, tests_glob, binary_kind,
                        mutate_all, reuse_coverage, mutant_slice,
                        original_src, disclosures, identity=identity,
                        clock=clock, tests_scripts=tests_scripts,
                        map_path=map_path, equivalent=equivalent,
                        site_faces=site_faces,
                        site_selections=site_selections,
                        mapped_lines=mapped_lines,
                        instrumentable_lines=instrumentable_lines)


def _norm_sid(sid: str, project_root: str) -> str:
    """R10 第 2 项：把 stable id 的文件标签段归一为项目内相对路径。

    文件标签随规划路径在原始参数形（单文件）与锚定绝对形（编排）之间
    漂移——QA 第 5 轮「同一命令两跑结局不同」的根因。归一只发生在寻址
    匹配层（本函数），不改产物侧 stable id 形态（零报告钉迁移）。"""
    from godot_qa_toolkit.source_io import anchor_to_project_root
    from godot_qa_toolkit.timing import project_relative
    parts = sid.rsplit("#", 2)
    if len(parts) != 3:
        return sid
    file_part, scope_id, n = parts
    norm = project_relative(project_root,
                            anchor_to_project_root(file_part, project_root))
    return f"{norm}#{scope_id}#{n}"


def selection_preview(mutants, select_ids, select_lines, project_root=None):
    """SEE-1623 M5：卡尺选择的纯判定面（真实执行与 dry-run 预览共用）。

    与 _plan_selection 同一谓词与同一错误文本（单一失败出处）：返回
    (executed_list, disclosures)；零命中/stale id 抛同文 ValueError。
    R10：project_root 给出时，精确未命中先按文件标签归一再匹配——
    同一位点的绝对/相对两种 id 形态寻址到同一结局（同命令两跑不再分叉）。
    """
    disclosures: dict = {}
    if select_ids is not None:
        wanted = set(select_ids)
        executed_list = [m for m in mutants if m.stable_id in wanted]
        missing = wanted - {m.stable_id for m in executed_list}
        if missing and project_root is not None:
            by_norm = {}
            for m in mutants:
                by_norm.setdefault(_norm_sid(m.stable_id, project_root), m)
            remapped = [by_norm[_norm_sid(sid, project_root)]
                        for sid in sorted(missing)
                        if _norm_sid(sid, project_root) in by_norm]
            if remapped and len(remapped) == len(missing):
                executed_list = executed_list + remapped
                missing = set()
        if missing:
            raise ValueError(
                "selection matched no mutation sites (stale id after source "
                f"change, or out-of-range line?): {sorted(missing)[:5]}")
        return executed_list, disclosures
    lines = {int(l) for l in (select_lines or [])}
    executed_list = [m for m in mutants if m.line in lines]
    hit = sorted({m.line for m in executed_list})
    disclosures["lines_selection"] = {
        "requested": sorted(lines),
        "requested_count": len(lines),
        "hit": hit,
        "hit_count": len(hit),
        "skipped_no_site": sorted(lines - set(hit)),
    }
    if not executed_list:
        raise ValueError(
            "selection matched no mutation sites on the requested lines "
            f"(no-site lines: {sorted(lines)[:10]}"
            f"{'…' if len(lines) > 10 else ''})")
    return executed_list, disclosures


def _plan_selection(store2, mutants, select_ids, select_lines, disclosures,
                    header_hash=None, scope_hashes=None, mutate_all=False,
                    project_root=None, tests_glob=None,
                    tests_scripts=None, scene_hash=None,
                    equivalent=None, site_faces=None,
                    site_selections=None):
    """§SPEC-1420-11（D7 卡尺）+ SEE-1691 §SPEC-004：显式寻址 = 公平的
    重跑通道。

    SEE-1587：`--lines` 与请求行求交并披露 `requested / hit /
    skipped_no_site`（请求行中无变异位点的显式列出）；全部无位点才显式
    失败。`--mutation` 单 id 契约不变（无命中 = 显式错误，强制重跑）。
    SEE-1691：`--lines` / `file#lines` 行寻址在无失效因素时复用 v2 条目
    （`diff_skipped` 披露）——判定面与串行路径同一 `plan_diff`（D4 矩阵
    单源）：header / scope / 完整签名 / killer 证书任一失效即重跑；
    `--mutate-all` 保留强制全量出口（零复用）。SEE-1756 A2/A3：复用门
    同串行（证书选面门 + 测试面摘要比较）。"""
    executed_list, sel_disc = selection_preview(mutants, select_ids,
                                                select_lines,
                                                project_root=project_root)
    disclosures.update(sel_disc)
    prior_entries = store2.load_entries()  # streak 连续性（仅读）
    disclosures["executed"] = len(executed_list)
    disclosures["selected"] = True
    # SEE-1756 A7：卡尺走同一 sitegate；`--mutation` 指向等价位点具名失败
    # （契约 6 寻址条款——提示关总开关），`--lines` 的等价位点照常不执行
    # 并在 site_decisions 单列；显式寻址绕过覆盖过滤（既有契约不变）。
    equivalent = equivalent or {}
    if select_ids is not None:
        gate_decide_forced(executed_list, equivalent)
        return (prior_entries, {}, [], disclosures, executed_list, [])
    old_manifest = store2.load_manifest()
    # steer-1：--lines 一律过判定函数（无 manifest / --mutate-all 也不例外
    # ——升版首跑的等价位点必须不执行并在 site_decisions 单列；账本与
    # mutate_all 无关）。plan_diff 对 None manifest / mutate_all 走 fresh
    # 面，sitegate 的等价闸在 fresh 面同样生效。
    gate = gate_decide(
        mutants=executed_list, header_hash=header_hash, scopes=scope_hashes,
        old_manifest=old_manifest, entries=prior_entries,
        equivalent=equivalent, mutate_all=mutate_all, addressed=False,
        cert_validator=lambda kb: certificate_valid(kb, project_root),
        face_digest=store_face_digest(tests_glob, tests_scripts,
                                      project_root=project_root),
        selection_scripts=selection_scripts_for_gate(
            project_root, tests_glob, tests_scripts),
        face_complete=tests_glob is None, scene_hash=scene_hash,
        coverage=None, budget=None,
        site_faces=site_faces, site_selections=site_selections)
    plan = gate.diff_plan
    disclosures["diff_skipped"] = sorted(plan.reused)
    disclosures["site_decisions"] = gate.triggers
    disclosures["executed"] = len(plan.executed)
    return (prior_entries, plan.reused, [], disclosures, plan.executed, [])


def _plan_worker(mutants, retry_ids, disclosures):
    by_id = {m.stable_id: m for m in mutants}
    missing = [i for i in retry_ids if i not in by_id]
    if missing:
        raise ValueError(
            f"retry_ids not found in current scan (source drift?): "
            f"{missing[:5]}")
    executed_list = [by_id[i] for i in retry_ids]
    disclosures["executed"] = len(executed_list)
    return ({}, {}, [], disclosures, executed_list, [])


def _plan_serial(store2, path, project_root, mutants, header_hash,
                 scope_hashes, budget, tests_glob, binary_kind, mutate_all,
                 reuse_coverage, mutant_slice, original_src, disclosures,
                 identity: dict | None = None, clock=None,
                 tests_scripts: "list[str] | None" = None,
                 map_path: "str | None | object" = MAP_PATH_UNRESOLVED,
                 equivalent: "dict | None" = None,
                 site_faces: "dict | None" = None,
                 site_selections: "dict | None" = None,
                 mapped_lines: "dict | None" = None,
                 instrumentable_lines: "set | None" = None):
    """串行自规划：sitegate 固定顺序（A7）——等价 → 覆盖 → 差分复用 →
    预算。各因素判定单源：等价账本 / coverlink / diffengine。
    R3：映射层无映射行在本入口的覆盖段同判（M6 四入口口径）；位点级
    选面/摘要由调用方算好传入（契约 5 粒度，单源 site_granularity）。"""
    old_manifest = store2.load_manifest()
    prior_entries = store2.load_entries()
    clock = clock or StageClock()

    # steer-8：覆盖段判定收敛到共用实现（与并发父层同一出处）。
    # SEE-1770 §SPEC-003：串行/并行对 prefilter seam 的解析收口为一种——
    # 同经 executor 命名空间取模块适配器（与 planning._x 同一解析），
    # 补丁缝单点：executor._apply_coverage_prefilter 对两条路径同时生效。
    from godot_qa_toolkit.mutation.planning import _x as _seam
    _coverage = coverage_gate_callback(
        mapped_by_line=mapped_lines, fold_fn=None,
        reuse_coverage=reuse_coverage,
        prefilter=lambda pool: _seam("_apply_coverage_prefilter")(
            pool, str(path), project_root, tests_glob, binary_kind,
            reuse_coverage, disclosures,
            identity=identity, tests_scripts=tests_scripts,
            map_path=map_path),
        clock=clock, instrumentable=instrumentable_lines)

    gate = gate_decide(
        mutants=mutants, header_hash=header_hash, scopes=scope_hashes,
        old_manifest=old_manifest, entries=prior_entries,
        equivalent=equivalent, mutate_all=mutate_all, addressed=False,
        cert_validator=lambda kb: certificate_valid(kb, project_root),
        face_digest=store_face_digest(tests_glob, tests_scripts,
                                      project_root=project_root),
        selection_scripts=selection_scripts_for_gate(
            project_root, tests_glob, tests_scripts),
        face_complete=tests_glob is None,
        scene_hash=scene_hash_for(project_root, path),
        coverage=_coverage, budget=budget,
        site_faces=site_faces, site_selections=site_selections)
    plan = gate.diff_plan
    uncovered_mutants = gate.uncovered
    executed_list, untouched = gate.executed, gate.untouched
    if budget_truncation_flag(len(plan.executed), budget):
        # SEE-1717 §SPEC-011：实跑侧截断具名披露（total_sites/executed
        # 同场；未截断零键增量）。
        disclosures["budget_truncated"] = True
        disclosures.setdefault("total_sites", len(mutants))
        disclosures.setdefault("executed", len(executed_list))
    reused = plan.reused
    disclosures["site_decisions"] = gate.triggers
    # SEE-1754 §SPEC-007：load_time 位点随 summary 具名单列（零位点零键）
    lt_disc = load_time_disclosure(getattr(gate, "load_time", None) or [])
    if lt_disc:
        disclosures["load_time"] = lt_disc
    # 契约 13：执行过的位点给出项目条目登记桩（加法键）
    disclosures["registration_stubs"] = registration_stubs(
        executed_list, scope_hashes, project_root, path)
    if disclosures.get("coverage_prefilter") not in COVERAGE_PREFILTER_MISS_STATES \
            and reuse_coverage:
        src = disclosures.get("coverage_prefilter")
        # A08：summary.coverage_prefilter 唯一 writer（coverlink）
        disclosures["coverage_prefilter"] = coverage_prefilter_summary(
            src if isinstance(src, str) else None,
            len(uncovered_mutants), len(executed_list))
    if plan.diff_active or mutate_all:
        # O3 对齐：差分在场与 --mutate-all 两径披露同一键集（retry_total /
        # executed / untouched_ranges / diff_skipped）——mutate_all 全量面
        # （executed == retry_total，diff_skipped 空）也必须可见。
        disclosures.update({
            "retry_total": len(plan.executed),
            "executed": len(executed_list),
            "untouched_ranges": untouched_ranges(untouched),
            "diff_skipped": sorted(reused),
        })
        # §SPEC-023(e)：无证书复用条目的原因随披露面走——加法键，
        # diff_skipped 的 id 列表形态不变。
        reasons = {sid: trig for sid, trig in (plan.triggers or {}).items()
                   if trig == "reused:nontermination_killed"}
        if reasons:
            disclosures["diff_skipped_reasons"] = reasons
    if mutant_slice is not None:
        executed_list = list(executed_list[slice(*mutant_slice)])
    uncovered_records = [
        _mutant_record(m, "uncovered",
                       f"line {m.line} not covered by tests (reused coverage "
                       f"prefilter; site never executed)", src=original_src)
        for m in uncovered_mutants]
    return (prior_entries, reused, untouched, disclosures, executed_list,
            uncovered_records)


def _apply_coverage_prefilter(remaining, path, project_root, tests_glob,
                              binary_kind, reuse_coverage, disclosures,
                              identity: dict | None = None,
                              tests_scripts: "list[str] | None" = None,
                              map_path: "str | None | object" = MAP_PATH_UNRESOLVED):
    """§SPEC-1420-12（L3/D7 P2）+ SEE-1550 L1 + SEE-1587 + SEE-1594 S2：
    coverage 前置过滤（budget 之前）——预算只花在 covered 位点上；
    uncovered 显式标记。

    数据源统一经 mutation.prefilter.resolve_coverage_for_prefilter：/2 投影 store
    （绑定映射内容与执行证据）→ 行级主真值现场投影（scripts = 本次
    tests_glob 承载的测试脚本集；map_path = selection 已解析映射路径，
    A06）——两层全失才回退不过滤，绝不假过滤。source 进
    disclosures["coverage_prefilter"] 披露。
    D3 锚：不可插桩行（成员初始化器/参数默认值/内部类体等探针面外）上的
    位点**留在执行面**；可插桩集读不到 = 不过滤（宁多跑不假阴性）。
    """
    # A07（SEE-1594 S3）：应用逻辑单一 helper 在 coverlink，本函数只保留
    # 形参适配；D3 锚/miss 披露口径与 executor 路径同源。
    return apply_coverage_prefilter(
        remaining, str(path), project_root, tests_glob, tests_scripts,
        binary_kind, identity, reuse_coverage, disclosures, map_path)


def site_granularity(project_root: str, path, src: str, mutants: list,
                     selection_meta: dict,
                     select_mode: str = "line"):
    """契约 5 粒度（行级选面）：每位点的测试组。

    返回 (site_faces, site_selections, mapped_by_line, instrumentable)
    ——faces[sid] = store_face_digest(None, 组脚本)（与 worker 分片落盘
    的组摘要同源）；selections[sid] = 组脚本 res:// 路径（证书选面门按
    组判）；mapped 按折叠行键的组脚本集（覆盖段的映射层判定复用）；
    instrumentable = 折叠行可插桩集（§SPEC-007 load_time 判定输入）。
    非 line/fn 运行时映射或映射不可得 → (None, None, None, None)
    （回退调用方标量/整面）。"""
    mode = (select_mode or "line").lower()
    if mode not in ("line", "fn"):
        return None, None, None, None
    if (selection_meta or {}).get("source") not in ("runtime_mapping",
                                                   "line_mapping",
                                                   "caliper_line_mapping"):
        return None, None, None, None
    mapping_path = ((selection_meta or {}).get("mapping") or {}).get("path")
    if not mapping_path:
        return None, None, None, None
    from pathlib import Path as _P
    root = str(_P(str(project_root)).resolve())
    rel = _P(str(path)).resolve().as_posix()
    if rel.startswith(root):
        rel = rel[len(root):].lstrip("/")
    else:
        return None, None, None, None
    from godot_qa_toolkit.map_error_types import MapContractError

    def _le():
        return __import__('importlib').import_module(
            'godot_qa_toolkit.attrmap.ledger_entry')  # see1819-bazel-adaptation

    try:
        pack = _le().file_probe_coverage(root, rel)
    except MapContractError:
        return None, None, None, None
    from godot_qa_toolkit.mutation import truth_select as _ts
    by_name = _ts._test_scripts_by_name(root)

    if mode == "fn":
        faces, selections, _fn_mapped = _site_fn_granularity(
            project_root, path, src, rel, selection_meta, mutants)
        return faces, selections, None, None
    return _site_line_granularity(_ts, root, rel, src, pack,
                                  mutants, by_name)


def _site_fn_granularity(project_root: str, path, src: str, rel: str,
                         selection_meta: dict,
                         mutants: list) -> "tuple":
    """函数组粒度（site_granularity 机械抽取，判定顺序与缓存键不变）：
    每个位点所在函数的选面（与 _fn_group_chunks 同源）。B08-1（窄修 F1）：
    事实包本目标内恰一次装载、逐 fid 调 `truth_select.resolve_function_selection`
    （结果组装单源：function_mapping/file_fallback/ambiguous 语义单点；
    文件级回退 tests=文件级选面、歧义抛错按无测试处理——位点消失），
    `fn_cache` 按 fid 缓存（同函数多位点只解析一次）。"""
    from godot_qa_toolkit.registry.functions import build_file_registry
    from godot_qa_toolkit.mutation import truth_select as _tself
    registry = build_file_registry(src, file_label=rel)
    facts = _tself.selection_facts(str(project_root), rel)
    file_selection = {
        "source": "runtime_mapping",
        "tests": (selection_meta or {}).get("tests") or [],
        "tests_glob": (selection_meta or {}).get("tests_glob"),
        "mapping": (selection_meta or {}).get("mapping"),
    }
    faces: "dict[str, str]" = {}
    selections: "dict[str, list]" = {}
    fn_cache: "dict[str, tuple]" = {}
    for m in mutants:
        key = _fn_group_of(registry, m)
        if key not in fn_cache:
            try:
                sel = _tself.resolve_function_selection(
                    project_root, path, key,
                    file_selection=file_selection, facts=facts)
                tests = sel.get("tests") or []
            except _tself.MutationSelectionError:
                tests = []
            fn_cache[key] = (store_face_digest(None, tests)
                             if tests else None, tests)
        face, tests = fn_cache[key]
        if face is None:
            continue
        faces[m.stable_id] = face
        selections[m.stable_id] = tests
    return (faces or None), (selections or None), None


def _fn_group_of(registry: dict, m) -> str:
    """位点所在函数的 fid（_site_fn_granularity 机械抽取，定位条件不变）：
    取覆盖位点行的可插桩 entry；无 → 空串（调用方按文件级键回退）。"""
    fid = None
    for entry in (registry.get("entries") or []):
        if not entry.get("instrumentable"):
            continue
        if entry.get("start_line", -1) <= getattr(m, "line", -1) \
                <= entry.get("end_line", -1):
            fid = entry["fid"]
            break
    return fid or ""


def _site_line_granularity(_ts, root: str, rel: str, src: str,
                           pack, mutants: list,
                           by_name: dict) -> "tuple":
    """行组粒度（site_granularity 机械抽取，判定顺序不变）：
    折叠行 → 组脚本；instrumentable 集随覆盖包返回（§SPEC-007 load_time
    判定输入——不可插桩位点在覆盖段标记 load_time，不计 uncovered）。
    B08-1：数据源 = 账本覆盖包（零二次装载）。"""
    instrumentable = set(pack.get("instrumentable_lines") or ())
    from godot_qa_toolkit.mutation.sitefold import fold_for_file
    want = {getattr(m, "line", -1) for m in mutants}
    folded, _unattributed = fold_for_file(root, rel, want, src=src)
    lookup = {folded.get(ln, ln) for ln in want}
    by_line = _ts._line_script_sets(pack, lookup)
    mapped: "dict[int, list]" = {}
    for fl in lookup:
        # 只有可插桩行才进映射层判定集；无映射测试的可插桩行记空表 →
        # uncovered:no_mapped_tests。不可插桩行由覆盖段按 instrumentable
        # 集标记 load_time（§SPEC-007）。
        if instrumentable and fl not in instrumentable:
            continue
        names = by_line.get(fl) or set()
        scripts, _ambiguous = _ts._resolve_script_paths(by_name, names)
        mapped[fl] = scripts
    faces: "dict[str, str]" = {}
    selections: "dict[str, list]" = {}
    for m in mutants:
        ln = getattr(m, "line", -1)
        fl = folded.get(ln, ln)
        scripts = mapped.get(fl) or []
        if not scripts:
            continue  # 无映射测试 → 覆盖段判 uncovered:no_mapped_tests
        faces[m.stable_id] = store_face_digest(None, scripts)
        selections[m.stable_id] = scripts
    return (faces or None), (selections or None), mapped, instrumentable


def registration_stubs(mutants: list, scopes: dict, project_root: str,
                       path) -> "list[dict]":
    """契约 13：为位点给出可直接粘贴的项目条目登记桩（位点签名 +
    scope_id + scope_hash；file 为项目内相对路径，与项目账本 match.file
    同形）。"""
    from godot_qa_toolkit.timing import project_relative
    rel = project_relative(project_root, str(path))
    out = []
    for m in mutants:
        out.append({
            "file": rel, "scope_id": getattr(m, "scope_id", ""),
            "scope_hash": (scopes or {}).get(getattr(m, "scope_id", "")),
            # steer（R8 第 2 条补充）：scope 内序号进桩——行号位移后位点
            # 仍可按 (scope_id, scope_hash, site_index, 内容) 匹配，登记
            # 不因插行/删行失效。
            "site_index": getattr(m, "n", None),
            "line": getattr(m, "line", None),
            "column": getattr(m, "column", None),
            "kind": getattr(m, "kind", None),
            "operator": getattr(m, "operator", None),
            "original": getattr(m, "original", None),
            "mutated": getattr(m, "mutated", None),
        })
    return out
