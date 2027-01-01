"""SEE-1594 BTIDY（零行为拆分）：mutation 父层分片执行与按文件合并——
chunk worker、聚合累加、单文件 summary 组装、attention 投影与输入序重排。
自 executor.py 原行段物理迁移；`_accumulate_chunk`、`_merge_results` 分解
为 ≤50 行函数。

**patch seam 纪律**：`run_mutation` 被测试钉在 `executor.*`，chunk worker
经 `_x()` 运行时解析——调用链与拆分前逐点等价。"""

from __future__ import annotations

import json

from godot_qa_toolkit.mutation.reporting import SURVIVOR_DETAIL_KEYS, SURVIVORS_CAP
from godot_qa_toolkit.coverlink import coverage_prefilter_summary
from godot_qa_toolkit.mutation.runner import DEFAULT_BASELINE_DIRTY_TRIGGER
# SEE-1717 T-2：默认超时常量改从中性模块 mutation/constants.py 取（原为
# 模块尾部自 runner 惰性导入规避环——环已由中性模块解除，尾部导入退役）。
from godot_qa_toolkit.mutation.constants import DEFAULT_TIMEOUT_S


def _x(name: str):
    """运行时经 executor 模块命名空间解析共享 helper（patch seam 保持）。"""
    import godot_qa_toolkit.mutation.executor as _e

    return getattr(_e, name)


def _worker_store(payload: dict, binary_kind, identity):
    """worker 注入路径的条目落盘 store（SEE-1667 R-BUG-3 成因二）。

    组分片携带的组 glob 只承载 GUT 测试面；条目必须与父层 manifest 同
    key（文件级 store_tests_glob）——修前 worker 按组 glob 自建 store，
    条目落组目录、manifest 落文件级目录，下一轮差分读不到条目，多分组
    目标差分复用静默失效。同 key 条目文件按 stable_id 分片零重叠，多
    worker 并发写无竞态（manifest 仍由父层收尾单点写）。只有文件级
    选测集合变化（文件级选择目录内容变化）才换 store key，旧 verdict
    按构造不可复用；组内面变化不换键。"""
    store_glob = payload.get("store_tests_glob", payload["tests_glob"])
    if store_glob == payload["tests_glob"]:
        return None
    from godot_qa_toolkit.mutation.resume2 import ResumeStoreV2

    # SEE-1756 A3：分片条目落盘带文件级测试面摘要（父层 payload 携带，
    # 与父层 manifest 判定同值——组 glob 不参与摘要）。
    return ResumeStoreV2(payload["project_root"], payload["file"],
                         store_glob, binary_kind=binary_kind,
                         identity=identity,
                         face_digest=payload.get("store_face_digest"))


def _with_diag_transfer(result: dict) -> dict:
    """§SPEC-010（工作项 G-R2）：分片在子进程跑，进程内存的累积面回不到
    父进程——诊断随分片结果传输（父层合并去重后剥离该键，不进输出契约）。
    §SPEC-023：卡住登记走落盘表（`hang_registry`），跨进程同一张，不随
    分片结果传输。"""
    from godot_qa_toolkit.gutexec.diagnostics_ledger import take as _ledger_take
    taken = _ledger_take("mutation")
    if taken:
        result["_gut_diag_transfer"] = taken
    return result


def stamp_godot_bin(payloads: "list[dict]") -> "list[dict]":
    """父层盖章单源（SEE-1836-s3 §SPEC-010）：把当前会话槽快照写进每个
    payload 的 ``godot_bin`` 键——executor 的 ``_build_chunks`` 与 caliper
    的 ``_chunk_payloads`` 两个构造方各自调用本函数，避免再出现只改一个
    调用方的漏盖。工作进程侧装载单源是 :func:`use_godot_bin`（在
    ``_chunk_worker`` 入口的 with 块，与 changed_events / run_switches
    同语义）。"""
    from godot_qa_toolkit.gutexec import godot_bin_slot
    bin_ = godot_bin_slot.get_godot_bin()
    for p in payloads:
        p["godot_bin"] = bin_
    return payloads


def _chunk_worker(payload: dict) -> dict:
    """worker 进程入口：消费共享 baseline 与父层差分规划的 retry_ids 分片。

    baseline 快照缺失（冷启动失败 / 脏 baseline）时退回串行单任务
    （serial=True，无 retry_ids、worker 自跑 baseline 并自建差分）。
    v2 条目由 run_mutation 内增量落盘——各 worker 只写各自 retry_ids 的
    条目文件（分片零重叠），manifest 索引层由父层收尾单点写。
    timeout_factor（§SPEC-1420-02）随 payload 穿线。
    identity（SEE-1550）：父层身份包随 payload 注入——多 worker 同 key。
    """
    binary_kind = payload.get("binary_kind")
    timeout_factor = payload.get("timeout_factor")
    identity = payload.get("identity")
    # §SPEC-023(c)：卡住登记表在分片进程里绑定同一项目根与父层运行号——
    # 热的进程、冷的进程、并行分片读写同一张落盘表。
    from godot_qa_toolkit.mutation import hang_registry as _hang_registry
    _hang_registry.configure(payload.get("project_root"),
                             payload.get("hang_run_id"))
    # §SPEC-024：分片进程的等待上限样本也落同一张盘表（跨进程共享）。
    from godot_qa_toolkit.mutation.host_wait import configure as _configure_hw
    _configure_hw(payload.get("project_root"))
    # §SPEC-012：worker 与父层同源遵守 select_mode（payload 携带父层
    # 派发值；tests_glob=None 的显式全脸 chunk 不得被 worker 侧重扫降级）。
    select_mode = payload.get("selection_mode") or "full"
    break_on_baseline_failure = bool(
        payload.get("break_on_baseline_failure", False))
    baseline_break_trigger = payload.get(
        "baseline_break_trigger") or DEFAULT_BASELINE_DIRTY_TRIGGER
    kill_bail = payload.get("kill_bail")
    # §SPEC-019（K-R4）：子进程的等待上限解析结果回传父进程
    from godot_qa_toolkit.mutation.host_wait import transfer_resolution
    # SEE-1726 返修 MEDIUM-1：changed-first 事件快照显式从 payload 装载，
    # 任务结束恢复调用前态——spawn/forkserver 子进程也能拿到父层 prepare
    # 事件，且不跨任务/运行泄漏（仅内存，不落盘）。
    from godot_qa_toolkit.attrmap.face_events import use_prepare_events
    # SEE-1773 A3 返修1：旗标开关会话槽从 payload 显式装载（spawn/
    # forkserver 子进程不靠 fork 继承；父层盖章见 executor_impl/
    # caliper_parallel），任务结束恢复调用前态——池复用不跨任务泄漏。
    from godot_qa_toolkit.run_switches import use_active_switches
    # SEE-1836-s3 §SPEC-010：godot_bin 会话槽从 payload 显式装载（与相邻
    # changed_events / run_switches 同语义：进入装载、任务结束恢复调用
    # 前态；父层盖章单源在下方 stamp_godot_bin，executor/caliper 两个
    # 构造方各自调用）。
    from godot_qa_toolkit.gutexec import godot_bin_slot
    worker_ctx = {
        "binary_kind": binary_kind, "timeout_factor": timeout_factor,
        "identity": identity, "progress": payload.get("progress"),
        "worker_channel": payload.get("worker_channel"),
        "select_mode": select_mode,
        "selection_meta": payload.get("selection_meta"),
        "break_on_baseline_failure": break_on_baseline_failure,
        "baseline_break_trigger": baseline_break_trigger,
        "kill_bail": kill_bail,
    }
    with (use_prepare_events(payload.get("changed_events")),
          use_active_switches(payload.get("run_switches")),
          godot_bin_slot.use_godot_bin(payload.get("godot_bin"))):
        if payload.get("serial"):
            out = _run_worker_mutation(
                payload, serial=True, worker_ctx=worker_ctx)
        else:
            out = _run_worker_mutation(
                payload, serial=False, worker_ctx=worker_ctx,
                resume2_store=_worker_store(payload, binary_kind, identity))
        out["_hw_transfer"] = transfer_resolution()
        return out


def _run_worker_mutation(payload: dict, *, serial: bool, worker_ctx: dict,
                         resume2_store=None) -> dict:
    """worker 单臂调用：serial=True 走串行单任务（自跑 baseline）；
    否则走父层差分规划的 retry_ids 分片。"""
    if serial:
        return _with_diag_transfer(_x("run_mutation")(
            payload["file"], payload["project_root"],
            budget=payload["budget"], timeout_s=payload["timeout_s"],
            tests_glob=payload["tests_glob"],
            mutate_all=bool(payload.get("mutate_all")), **worker_ctx))
    return _with_diag_transfer(_x("run_mutation")(
        payload["file"], payload["project_root"], budget=payload["budget"],
        timeout_s=payload["timeout_s"], tests_glob=payload["tests_glob"],
        precomputed_baseline=payload["baseline"],
        retry_ids=payload["retry_ids"], resume2_store=resume2_store,
        **worker_ctx))


def _merge_prefilter_disclosure(cur, pf) -> object:
    """SEE-1587：prefilter 披露跨分片合并——dict 计数求和、source 取首个
    非空；字符串态（store_miss 等）最后写入者为准。"""
    if pf is None:
        return cur
    if isinstance(pf, dict):
        if isinstance(cur, dict):
            # A08：聚合同样走唯一 writer（计数求和、source 取首个非空）
            return coverage_prefilter_summary(
                cur.get("source") or pf.get("source"),
                (cur.get("uncovered") or 0) + (pf.get("uncovered") or 0),
                (cur.get("covered_executed") or 0)
                + (pf.get("covered_executed") or 0))
        return pf
    if not isinstance(cur, dict):
        return pf
    return cur


def _accumulate_chunk(agg: dict, cr: dict,
                      passthrough_keys: tuple[str, ...]) -> None:
    """把单个 chunk 累加进文件级聚合。"""
    s = cr["summary"]
    agg["jobs"] += 1
    agg["ok"] = agg["ok"] and bool(cr.get("ok", True))
    for k in passthrough_keys:
        if k in s and k != "coverage_prefilter":
            agg[k] = s[k]
    # SEE-1754 §SPEC-023：eta_dynamic 候选收集（不 last-wins）——挂到
    # agg 的临时合键，_merge_results 尾部重建 run 级 checkpoint。
    if s.get("eta_dynamic"):
        agg.setdefault("_eta_dynamic_candidates", []).append(
            s["eta_dynamic"])
    merged_pf = _merge_prefilter_disclosure(
        agg.get("coverage_prefilter"), s.get("coverage_prefilter"))
    if merged_pf is not None:
        agg["coverage_prefilter"] = merged_pf
    for k in ("mutants", "killed", "survived", "suspect",
              "timeout", "run_errors", "invalid_mutants", "resumed",
              # SEE-1667 R-BUG-3：未签发证书的 killed 条数随分片求和——
              # 复用条数（resumed）与未签发条数在文件级 summary 均可见。
              "killed_cert_omitted"):
        agg[k] = agg.get(k, 0) + s.get(k, 0)
    # O2（SEE-1420 qa 复验）：executed = 实际执行语义——worker 层已按
    # invalid 预检覆写，逐分片求和（父层不得回填计划面值）。
    if s.get("executed") is not None:
        agg["executed"] = (agg["executed"] or 0) + s["executed"]
    # SEE-1550 只加不改披露面：机制标签（passthrough）+ 槽位/新鲜度/killed
    # 证书/疑似孤儿（跨分片拼接——各分片槽位结论与证书并集）。
    agg["freshness"] += list(s.get("freshness") or [])
    agg["killed_by_certificates"] += list(s.get("killed_by_certificates") or [])
    agg["suspected_orphans"] += list(s.get("suspected_orphans") or [])
    # §SPEC-032：§SPEC-023(a) 的三键与串行面同口径——位点并集（同一文件
    # 跨分片时不双计），计数由并集大小在 `_file_summary` 求得；理由取首个
    # 非空（各分片的具名文案一致）。
    agg["nontermination_sites"].update(
        s.get("nontermination_sites") or [])
    if s.get("nontermination_reason") and not agg["nontermination_reason"]:
        agg["nontermination_reason"] = s["nontermination_reason"]
    # §SPEC-202（只加不改）：跨分片阶段耗时求和 + RSS 峰值取最大（分片级
    # VmHWM 是各 worker 进程自己的高水位——文件级取 max 为其诚实上界）。
    for k, v in (s.get("stage_timings") or {}).items():
        if isinstance(v, (int, float)):
            agg["stage_timings"][k] = agg["stage_timings"].get(k, 0.0) + v
    rss = s.get("rss_peak_mb")
    if isinstance(rss, (int, float)):
        agg["rss_peak_mb"] = max(agg["rss_peak_mb"], float(rss))
    # C3-R29（D7）：同一中止原因经两处装载（settled + chunk abort）时
    # failures 逐字重复——按整条 failure 去重（逐字相同 = 同一原因，
    # 重复条目零信息量）。
    known = {json.dumps(f, sort_keys=True, ensure_ascii=False)
             for f in agg["failures"]}
    for f in cr.get("failures", []):
        key = json.dumps(f, sort_keys=True, ensure_ascii=False)
        if key not in known:
            known.add(key)
            agg["failures"].append(f)
    agg["scoped"] = bool(s.get("scoped"))
    agg["budget"] = s.get("budget")
    agg["baseline_reused"] = bool(s.get("baseline_reused"))
    total = agg["mutants"]
    agg["kill_rate"] = round(agg["killed"] / total, 4) if total else 0.0


# §SPEC-010/§SPEC-006/§SPEC-002/008/SEE-1589：随分片透出的 passthrough 键
_PASSTHROUGH_KEYS = (
    # §SPEC-034：eta_actual 必须活过分片合并——键面 schema 单源见
    # ``eta.ETA_ACTUAL_KEYS``（base 七键 + 可选 dynamic）；父层投影后
    # 同键覆盖为 run 级值，键面不丢。
    "eta_actual",
    "adaptive_timeout_s", "timing_source", "samples_n", "baseline_p90",
    "run_error", "error",
    # SEE-1604 D3：baseline 超时中止的机器可执行补救键必须活过分片合并——
    # 串行回退 chunk 的 run_error 经父层聚合，缺此两项 summary 少键。
    "suggested_action", "suggested_action_kind",
    # SEE-1606 P2：基线失败登记与开关回显随分片透出（基线跨分片共享，
    # 各分片值一致，最后写入者为准）。
    "baseline_dirty", "baseline_failures", "baseline_failure_names",
    "break_on_baseline_failure",
    # SEE-1606 P3：kill 即退披露随分片透出（面判定跨分片一致）
    "kill_bail", "kill_bail_face", "kill_bail_disabled_by",
    "kill_bail_scripts",
    # SEE-1606 P2-R1：基线跳过披露随分片透出
    "baseline_skip",
    # SEE-1754 §SPEC-023：分片在线动态 ETA 判据面（含逐完成点历史）随
    # 分片透出；run 级首跨 checkpoint 在 _merge_results 尾部从全部候选
    # 重建（单点精确，不受外部采样粒度影响）。
    "eta_dynamic",
    "inject_scheme", "slot_mode", "exec_scheme",
    # SEE-1581：真值选面披露随分片结果透出（只增不改）
    "test_selection",
    # SEE-1587 §SPEC-006：prefilter 来源披露随分片透出（计数经
    # _accumulate_chunk 专用合并求和，source 取首个非空）
    "coverage_prefilter",
    # SEE-1589 B §SPEC-002/008：三项机制具名 reason 与阶段对账随分片透出
    "worker_channel", "farm", "stage_reconciliation",
    # SEE-1589 A：选面/并发披露随分片透出（_inject_one 再按组数修正）
    "selection_mode", "selection_groups", "jobs_limit_reason",
)


def _new_file_agg(file: str) -> dict:
    """单文件聚合初值。"""
    return {
        "file": file, "mutants": 0, "killed": 0, "survived": 0,
        "suspect": 0, "timeout": 0, "run_errors": 0,
        "invalid_mutants": 0, "resumed": 0,
        "killed_cert_omitted": 0,
        "executed": None,
        "jobs": 0, "ok": True, "failures": [], "scoped": None,
        "budget": None, "baseline_reused": None,
        "total_sites": None, "attention": None,
        "freshness": [], "killed_by_certificates": [],
        "suspected_orphans": [],
        # §SPEC-032：不终止击杀的三键跨分片聚合——位点集合（并集，跨分片
        # 同文件不双计）与具名理由（各分片同文案，取首个非空）。
        "nontermination_sites": set(), "nontermination_reason": None,
        "stage_timings": {}, "rss_peak_mb": 0.0,
    }


_INTERNAL_RESULT_KEYS = ("_prior_py_hwm_mib",)


def strip_internal_result_keys(envelope: dict) -> dict:
    """SEE-1802 2B 返修（高 5）：信封出统一剥离 worker 内部临时键
    （原 payload 临时键残留任何出口形态即剥）——覆盖并行合并、单文件
    fast-path、串行分派、卡尺 run_parallel 全出口（executor 信封收口
    单点调用）。就地剥离并原样返回信封。"""
    for r in envelope.get("results") or []:
        s = r.get("summary")
        if isinstance(s, dict):
            for k in _INTERNAL_RESULT_KEYS:
                s.pop(k, None)
    return envelope


def _merge_results(chunks: list[dict], chunk_results: list[dict],
                   jobs: int) -> dict:
    """按文件合并分片契约：计数求和、failures 拼接、kill_rate 重算。

    常量来源：`DEFAULT_TIMEOUT_S`（中性模块 `mutation/constants.py`，T-2）。

    resumed（§SPEC-010）：各 chunk 的 resumed 求和进聚合 summary——resume
    语义下同文件多 chunk 各 skip 各的（分片不重叠），求和即该文件总跳过
    数，与单文件扁平路径口径一致。
    """
    passthrough_keys = _PASSTHROUGH_KEYS
    per_file: dict[str, dict] = {}
    resumed_present = any("resumed" in cr["summary"] for cr in chunk_results)
    timeout_lowered = any(
        isinstance(c.get("timeout_s"), int)
        and c["timeout_s"] < DEFAULT_TIMEOUT_S
        for c in chunks)
    # SEE-1802 2B 返修（高 5）：先验采样单点化到 `run_mutation` 收尾
    # （perf.record_py_worker_sample 就地记录、不挂任何内部键）——本函数
    # 不再做临时键 pop，任何出口的 summary 均无内部键。
    for chunk, cr in zip(chunks, chunk_results):
        agg = per_file.setdefault(chunk["file"], _new_file_agg(chunk["file"]))
        _accumulate_chunk(agg, cr, passthrough_keys)
        # §SPEC-1420-01：截断面 N/M 披露的父层聚合锚（截断前全量位点数）
        if agg["total_sites"] is None:
            agg["total_sites"] = chunk.get("total_sites")
        if agg.get("attention") is None:
            agg["attention"] = chunk.get("attention")
    results = [_file_summary(agg, passthrough_keys, resumed_present, jobs,
                             timeout_lowered=timeout_lowered)
               for agg in per_file.values()]
    # C3-R29（D7）：顶层 failures 跨文件同因去重（基线为跨文件共享面，
    # 多文件同批中止的 reason 逐字相同——重复条目零信息量）。
    seen: set = set()
    failures: list = []
    for r in results:
        for f in r.get("failures", []):
            key = json.dumps(f, sort_keys=True, ensure_ascii=False)
            if key not in seen:
                seen.add(key)
                failures.append(f)
    return {
        "tool": "mutation",
        "ok": all(r["ok"] for r in results),
        # 返修（MEDIUM-1）：真实有效并发 = min(请求 jobs, 片数)——片数可
        # 超过 worker 数（排队），chunk_slices 承载片数披露
        "jobs": min(jobs, len(chunks)),
        "failures": failures,
        "results": results,
    }


def _truncation_disclosure(agg: dict) -> dict:
    """§SPEC-1420-01 截断面披露（total_sites > budget 时在场）。"""
    if agg["total_sites"] is None or agg["budget"] is None \
            or agg["total_sites"] <= agg["budget"]:
        return {}
    executed = (agg["executed"] if agg["executed"] is not None
                else min(agg["total_sites"], agg["budget"]))
    return {"total_sites": agg["total_sites"], "executed": executed}


def _see1550_disclosures(agg: dict) -> dict:
    """SEE-1550 只加不改披露面（跨分片拼接的槽位/新鲜度/证书/孤儿）。"""
    out: dict = {}
    if agg.get("freshness"):
        out["freshness"] = agg["freshness"]
    if agg.get("killed_by_certificates"):
        out["killed_by_certificates"] = agg["killed_by_certificates"]
    if agg.get("suspected_orphans"):
        out["suspected_orphans"] = agg["suspected_orphans"]
    return out


def _file_summary(agg: dict, passthrough_keys: tuple[str, ...],
                  resumed_present: bool, jobs: int,
                  timeout_lowered: bool = False) -> dict:
    """聚合态 → 单文件 result（summary 形态唯一出处，<800/复杂度纪律拆分）。

    返修（Atlas Code Review MEDIUM-1）：jobs 反映真实有效并发
    （min(请求 jobs, chunk 数)）——组内分片后 chunk 总数可超过进程池
    worker 数，chunk_slices 才是片数披露键。"""
    ok = (agg["ok"] and agg["survived"] == 0 and agg["timeout"] == 0
          and agg["run_errors"] == 0 and agg["suspect"] == 0)
    total = agg["mutants"]
    kill_rate = round(agg["killed"] / total, 4) if total else 0.0
    summary = {
        "file": agg["file"],
        "jobs": min(jobs, agg["jobs"]),
        "mutants": agg["mutants"],
        "killed": agg["killed"],
        "survived": agg["survived"],
        "suspect": agg["suspect"],
        "timeout": agg["timeout"],
        "run_errors": agg["run_errors"],
        "invalid_mutants": agg["invalid_mutants"],
        "kill_rate": kill_rate,
        "budget": agg["budget"],
        "scoped": agg["scoped"],
        "baseline_reused": agg["baseline_reused"],
        **(_truncation_disclosure(agg)),
        **({"attention": agg["attention"]}
           if agg.get("attention") else {}),
        **{k: agg[k] for k in passthrough_keys if k in agg},
        **_see1550_disclosures(agg),
        **({"resumed": agg["resumed"]} if resumed_present else {}),
        **({"killed_cert_omitted": agg["killed_cert_omitted"]}
           if agg["killed_cert_omitted"] else {}),
        # §SPEC-032：不终止击杀的单列计数/位点清单/具名理由（与串行面
        # `_mutation_report` 同键同值；零条零键增量）。
        **({"nontermination_killed": len(agg["nontermination_sites"])}
           if agg["nontermination_sites"] else {}),
        **({"nontermination_sites": sorted(agg["nontermination_sites"])}
           if agg["nontermination_sites"] else {}),
        **({"nontermination_reason": agg["nontermination_reason"]}
           if agg["nontermination_reason"] else {}),
        # SEE-1717 §SPEC-017：显式低超时标记（分片超时参数 <600 默认）。
        **({"timeout_below_default": True} if timeout_lowered else {}),
        "stage_timings": {k: round(v, 3)
                          for k, v in sorted(agg["stage_timings"].items())},
        "rss_peak_mb": round(agg["rss_peak_mb"], 1),
    }
    # SEE-1754 §SPEC-023②：从全部分片候选重建 run 级首跨 checkpoint
    # （n12/p50/p75，单调 elapsed 精确快照），替代 last-wins 的分片级值。
    _cands = agg.get("_eta_dynamic_candidates")
    if _cands:
        from godot_qa_toolkit.mutation.eta_online import run_level_checkpoints_from_histories
        run_cps = run_level_checkpoints_from_histories(_cands)
        if run_cps:
            from godot_qa_toolkit.mutation.eta_online import strip_run_level_markers
            run_cps = strip_run_level_markers(run_cps)
            summary["eta_dynamic"] = {
                "checkpoints": run_cps,
                "final": _cands[-1].get("final") or {},
                "history": [e for c in _cands
                            for e in (c.get("history") or [])],
            }
    return {
        "tool": "mutation",
        "ok": ok,
        "summary": summary,
        "failures": agg["failures"],
    }


def _attention_details(results: list[dict]) -> list[dict]:
    """跨文件非 killed 明细合并（≤5 条）：只取带完整 mutant 字段的记录，
    error/no_sites 契约的 reason-only 失败项不进投影。"""
    details: list[dict] = []
    for r in results:
        for f in r.get("failures", []):
            if "verdict" in f:
                details.append({k: f[k] for k in SURVIVOR_DETAIL_KEYS
                                if k in f})
            if len(details) >= SURVIVORS_CAP:
                return details
    return details


def _order_results(files: list[str], merged: list[dict],
                   settled: list[dict]) -> list[dict]:
    """按输入文件顺序重排（merged 已按 chunk 序，settled 按收集序）。"""
    by_file: dict[str, dict] = {}
    for r in merged + settled:
        by_file[r["summary"]["file"]] = r
    return [by_file[f] for f in files if f in by_file]
