"""SEE-1796 性能模块：唯一公开入口。

其它模块只 import 本模块，只用以下能力：
- `ask(request) -> plan`：问一次怎么跑，返回 `gqt-perf-plan/1` 计划；
  额度不够时有上限排队，超时 `decision="fail"`；动态模式下按
  分桶实测先验（`priors/`，设计 v1 §4.5）注入 `prior_prices` 计价；
- `hold(plan)` / `Hold`：持有额度（同线程嵌套不重复申请），`pool` /
  `dispatch` / `fanout` / `engine` / `current` / `disclosure`；
- 探针与纯函数的公开再导出（测试注入面，SPEC-007/018/019）；
- 实测内存先验读/写口 `load_prior_mib` / `record_prior_sample`
  （高 2：最近 8 样本、只升不降、14 天过期、按项目/机器分桶隔离）。

计划 schema 校验：`validate_plan`；缺键/错型/非法枚举值 →
`PlanSchemaError`。回退：`GQT_PERF_SCHEDULER=legacy_cpu_only`。
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import sys
import threading
import time

from contextlib import contextmanager

from ._perf_ledger import (_Coordinator, CoordinatorBusyError,
                           LedgerUnavailableError, LedgerWaitTimeout,
                           acquire as _ledger_acquire_impl, budget_root,
                           peek_root, release, scan_committed, worker_init,
                           add_engine_credit, sub_engine_credit)
from . import _perf_model as _model
# SEE-1802 低 1：schema/词表常量单源 `_perf_model`，此处导入消重（公开
# 名空间不变——`perf.PERF_SCHEMA` 等仍可经本模块访问）。
from ._perf_model import (BUDGET_REASONS, DECISIONS, EFFECTIVE_REASONS,
                          ENGINE_KINDS, FAIL_REASONS, INTERNAL_PLAN_KEYS,
                          MODES, PERF_SCHEMA, PLAN_TOP_KEYS, POLICY,
                          PROFILES, BudgetUnavailableError,
                          BudgetWaitTimeoutError, EngineSlotDenied,
                          PerfError, PlanRequestError, PlanSchemaError,
                          build_fail_plan, build_legacy_plan, build_plan,
                          cpu_cap_weight_for,
                          entry_cap_fits as _entry_cap_fits_impl,
                          external_load_weight, plan_job_width, prior_merge,
                          refine_limit_reason as _refine_limit_reason_impl,
                          replan_room_units, replan_step, reserve_mib_for,
                          unit_fit_count,
                          validate_plan as _validate_plan_impl,
                          validate_request as _validate_request_impl)
from ._perf_probe import (cgroup_chain_memory, effective_cores,
                          parse_meminfo_mib, sample_snapshot)
from ._perf_run import budgeted_pool_factory, thread_fanout


def _scheduler_mode() -> str:
    raw = os.environ.get("GQT_PERF_SCHEDULER", "").strip()
    if raw == "legacy_cpu_only":
        return raw
    return "dynamic"


_SNAP_CACHE: dict = {"mono": 0.0, "data": None}


def snapshot_cached() -> dict:
    """1 秒缓存采样（复核 H10）：TTL 内复用同一读数。"""
    now = time.monotonic()
    if _SNAP_CACHE["data"] is not None \
            and now - _SNAP_CACHE["mono"] < POLICY["sample_ttl_s"]:
        return _SNAP_CACHE["data"]
    data = sample_snapshot()
    _SNAP_CACHE["mono"] = now
    _SNAP_CACHE["data"] = data
    return data


def reset_snapshot_cache() -> None:
    """清空 1 秒采样缓存（公开名；测试在替换 `sample_snapshot` 后调用，
    避免读到替换前 ≤1 秒的旧缓存）。"""
    _SNAP_CACHE["mono"] = 0.0
    _SNAP_CACHE["data"] = None


def peek_committed_or_zeros() -> dict:
    """只读预检账本占用（复核 M7：不创建文件）；不可用返回全零。"""
    try:
        root = peek_root()
    except Exception:
        return {"mem_mib": 0, "cpu_weight": 0, "u_mib": 0,
                "scan_complete": True}
    if root is None:
        return {"mem_mib": 0, "cpu_weight": 0, "u_mib": 0,
                "scan_complete": True}
    try:
        from ._perf_ledger import peek_committed
        return peek_committed(root)
    except Exception:
        return {"mem_mib": 0, "cpu_weight": 0, "u_mib": 0,
                "scan_complete": True}


_PRIORS_SCHEMA = "gqt-mem-priors/1"
_PRIORS_DIRNAME = "priors"
_PRIORS_EXPIRY_S = 14 * 86400


def _prior_bucket_key(component: str, *, binary_kind: str, channel: str,
                      project_root, scale_tier: str) -> dict:
    """设计 v1 §4.5 分桶键（字段与 `POLICY["priors"]["key_fields"]`
    一致；`project_hash` = sha1(项目仓根)[:12]，按项目/机器隔离）。"""
    root_path = str(project_root or "").strip()
    project_hash = hashlib.sha1(
        root_path.encode("utf-8")).hexdigest()[:12] \
        if root_path else "unknown"
    return {"schema": _PRIORS_SCHEMA,
            "component": str(component),
            "binary_kind": str(binary_kind),
            "channel": str(channel),
            "project_hash": project_hash,
            "scale_tier": str(scale_tier)}


def _prior_path(root: str, bucket: dict) -> str:
    name = hashlib.sha1(json.dumps(
        bucket, sort_keys=True).encode("utf-8")).hexdigest()[:16]
    return os.path.join(root, _PRIORS_DIRNAME, f"p_{name}.json")


def _load_prior_doc(root: str, bucket: dict) -> "dict | None":
    """读桶文件；缺失/损坏/schema 不符 → None（损坏 stderr 告警一次，
    设计 v1 §4.5）。只读，不创建任何目录或文件。"""
    path = _prior_path(root, bucket)
    try:
        with open(path, "r", encoding="utf-8") as fh:
            text = fh.read()
    except OSError:
        return None
    try:
        doc = json.loads(text)
    except ValueError:
        print(f"perf: corrupt prior bucket ignored: {path}",
              file=sys.stderr)
        return None
    if not isinstance(doc, dict) \
            or doc.get("schema") != _PRIORS_SCHEMA \
            or not isinstance(doc.get("samples"), list):
        print(f"perf: unusable prior bucket ignored: {path}",
              file=sys.stderr)
        return None
    return doc


def load_prior_mib(component: str, *, binary_kind: str, channel: str,
                   project_root=None, scale_tier: str = "unknown",
                   static_mib: int, hard_cap_mib: "int | None" = None) -> int:
    """实测内存先验读口（高 2/§SPEC-007）：最近 8 样本、<4 回静态、
    只升不降、14 天过期回静态、按项目/机器分桶隔离（设计 v1 §4.5）；
    抬价封顶按单位档传 `hard_cap_mib`（复核 R4 中 1）。只读，绝不
    创建目录或文件。"""
    root = peek_root()
    if root is None:
        return int(static_mib)
    doc = _load_prior_doc(root, _prior_bucket_key(
        component, binary_kind=binary_kind, channel=channel,
        project_root=project_root, scale_tier=scale_tier))
    if doc is None:
        return int(static_mib)
    if time.time() - float(doc.get("updated_at", 0.0)) \
            > float(POLICY["priors"].get("expiry_s", _PRIORS_EXPIRY_S)):
        return int(static_mib)
    return prior_merge(int(static_mib), doc["samples"],
                       hard_cap_mib=hard_cap_mib)


def record_prior_sample(component: str, sample_mib: int, *,
                        binary_kind: str, channel: str, project_root=None,
                        scale_tier: str = "unknown") -> None:
    """实测内存先验写口（设计 v1 §4.5）：读-改-写在协调锁内完成，
    保留最近 8 样本，`os.replace` 原子替换；失败仅 stderr 告警，
    绝不把先验问题升级为预算不可用。"""
    sample = int(sample_mib)
    if sample <= 0:
        return
    try:
        root = budget_root()
        bucket = _prior_bucket_key(
            component, binary_kind=binary_kind, channel=channel,
            project_root=project_root, scale_tier=scale_tier)
        path = _prior_path(root, bucket)
        with _Coordinator(root):
            os.makedirs(os.path.join(root, _PRIORS_DIRNAME), exist_ok=True)
            doc = _load_prior_doc(root, bucket) or {
                "schema": _PRIORS_SCHEMA, "key": bucket, "samples": []}
            samples = [int(s) for s in doc["samples"] if int(s) > 0]
            samples.append(sample)
            doc["samples"] = samples[-int(POLICY["priors"]["max_samples"]):]
            doc["updated_at"] = time.time()
            blob = json.dumps(doc, sort_keys=True).encode("utf-8")
            tmp = f"{path}.{os.getpid()}.tmp"
            with open(tmp, "wb") as fh:
                fh.write(blob)
            os.replace(tmp, path)
    except (OSError, LedgerUnavailableError, CoordinatorBusyError) as e:
        print(f"perf: prior record failed (ignored): {e}", file=sys.stderr)


def _with_prior_prices(request: dict) -> dict:
    """高 2：按分桶先验读取抬价后的单位价并注入 `prior_prices`
    （无样本/过期时保持静态价；只影响计价，不影响互斥安全）。抬价
    封顶按设计 v1 §4.5 分量口径（复核 R4 中 1）：变异包 10240、纯
    引擎档 4096、纯 Python 档 6144。"""
    prices = {}
    profile = PROFILES[request["entry"]]
    binary_kind = str(request.get("binary_kind") or "unknown")
    channel = str(request.get("channel") or "unknown")
    scale_tier = str(request.get("scale_tier") or "unknown")
    unit_caps = POLICY["priors"]["unit_hard_cap_mib"]
    comp_caps = POLICY["priors"]["component_hard_cap_mib"]
    for unit_name in request.get("units") or {}:
        unit = profile["units"][unit_name]
        cap = unit_caps.get(unit_name) or comp_caps[
            "engine" if int(unit.get("engine", 0)) else "py_worker"]
        prices[unit_name] = load_prior_mib(
            unit_name, binary_kind=binary_kind, channel=channel,
            project_root=request.get("project_root"),
            scale_tier=scale_tier, static_mib=int(unit["mib"]),
            hard_cap_mib=cap)
    if prices:
        request["prior_prices"] = prices
    return request


# --- §SPEC-017 公开面：schema/请求校验纯实现在 `_perf_model.py`，此处
# --- 1–3 行薄包装（公开 API 不变；错误类自 `_perf_model` 再导出）。"""
def validate_plan(plan: dict) -> None:
    """校验 `gqt-perf-plan/1`（失败抛 `PlanSchemaError`）。"""
    return _validate_plan_impl(plan)


def entry_cap_fits(snapshot, entry):
    """(mem_fit, cpu_fit)：入口首单位档二维可批包数（§SPEC-018 余量）。"""
    return _entry_cap_fits_impl(snapshot, entry)


def entry_dynamic_cap(snapshot, entry):
    """D = min(mem_fit, cpu_fit)：动态可批包数（0 = 需排队）。"""
    return min(_entry_cap_fits_impl(snapshot, entry))


@contextmanager
def lease_scope(request, preview=False):
    """dry-run 预览 / 真跑持租约的统一薄入口：yield `(hold, dry_block)`，
    恰有一个非 None（preview 零租约零账本；真跑退出时释放租约）。
    SEE-1802 2B：CLI 入口门已登记同入口计划时复用其 Hold（一次命令
    恰一份租约），不再重复 ask。"""
    if preview:
        yield None, disclosure_block(ask({**request, "preview": True}))
        return
    with hold(resolve_entry_plan(str(request.get("entry")), request)) as h:
        yield h, None


def refine_reason(reason, snapshot, entry, env_cap):
    """限制原因码统一细化入口（§5.3）：内部取二维拟合与旧键同源，业务侧
    只传快照/入口/env 封顶，不拼 fits。"""
    if reason in ("serial_fallback", "cost_prior", "caliper_serial",
                  "selection_groups", "mutation_sites") or reason != "jobs_cap":
        return reason
    mem_fit, cpu_fit = _model.entry_cap_fits(snapshot, entry)
    return _refine_limit_reason_impl(reason, mem_fit, cpu_fit, env_cap)


def disclosure_block(plan):
    """`h.disclosure()` 同形块（`_` 键不外泄）；preview/fail 计划无租约，
    actual 以零持有/零等待如实填（§SPEC-011 dry-run 形状）。"""
    if plan.get("decision") == "run":
        with hold(plan) as h:
            return h.disclosure()
    clean = {k: v for k, v in plan.items() if not k.startswith("_")}
    return {"schema": PERF_SCHEMA, "plan": copy.deepcopy(clean),
            "actual": {"granted": int((plan.get("effective") or {})
                                      .get("granted", 0)),
                       "peak_inflight": 0, "waited_ms": 0, "replans": 0,
                       "downgrades": 0, "upgrades": 0, "engine_peak": 0}}


def ask(request: dict) -> dict:
    """问一次怎么跑（唯一公开决策入口）。"""
    request = _validate_request_impl(request)
    request = dict(request)
    request["_mode"] = _scheduler_mode()
    mode = request["_mode"]
    if mode == "dynamic":
        request = _with_prior_prices(request)
    snapshot = request.get("snapshot") or sample_snapshot()
    if mode == "legacy_cpu_only":
        print("perf: GQT_PERF_SCHEDULER=legacy_cpu_only — dynamic budget "
              "and machine ledger disabled (disclosed)", file=sys.stderr)
        plan = build_legacy_plan(request, snapshot)
        validate_plan(plan)
        return plan
    preview = bool(request.get("preview", False))
    if preview:
        committed = peek_committed_or_zeros()
        plan = build_plan(request, snapshot, committed)
        if int(plan["effective"]["granted"]) == 0:
            plan = build_fail_plan(request, snapshot,
                                   plan["effective"]["reason"]
                                   or "memory_budget")
        validate_plan(plan)
        return plan
    try:
        budget_root()
    except LedgerUnavailableError as e:
        plan = build_fail_plan(request, snapshot, "budget_unavailable")
        plan["_perf_fail_detail"] = str(e)
        validate_plan(plan)
        return plan
    timeout_s = int(request.get("timeout_s", 600))
    gate_wait_s = max(POLICY["gate_wait_floor_s"],
                      POLICY["gate_wait_scale"] * timeout_s)
    wait_cap = int(request.get("wait_cap_s", 0)) or \
        POLICY["budget_wait_cap_s"]
    wait_s = min(gate_wait_s, wait_cap)
    if request.get("no_wait"):
        # 零等待单次尝试（§SPEC-020 静态命令「登记权重 1 且不等待」）：
        # 不入队——拿得到就登记，拿不到由下方超时分支转绕行 run 计划。
        wait_s = 0.05

    def build_with_committed(req, snap, committed):
        return build_plan(req, snap, committed)

    # 排队期间每轮经 snapshot_sampler() 刷新读数（注入快照恒定）。
    if request.get("snapshot") is not None:
        injected = request["snapshot"]
        snapshot_sampler = lambda: dict(injected)  # noqa: E731
    else:
        snapshot_sampler = snapshot_cached
    try:
        result = _ledger_acquire_impl(request, snapshot_sampler, wait_s,
                                now_fn=time.monotonic,
                                build_plan_fn=build_with_committed)
    except LedgerWaitTimeout as e:
        if request.get("no_wait"):
            # 零等待单次尝试未获额度（资源满）：按 §SPEC-020「静态命令
            # 不等待直接跑」绕行——如实落 granted=0 + 预算原因的 run 形
            # 计划（无租约，账本零写入；池形状按 schema 下限 1，静态命令
            # 不建池）；budget_unavailable 不在此列（账本坏仍走下方
            # fail-closed）。
            plan = build_plan(request, snapshot, peek_committed_or_zeros())
            plan["run"]["pool"]["max_workers"] = 1
            plan["run"]["pool"]["ceiling"] = 1
            validate_plan(plan)
            return plan
        plan = build_fail_plan(request, snapshot, "budget_wait_timeout")
        plan["_perf_fail_detail"] = str(e)
        validate_plan(plan)
        return plan
    except (OSError, LedgerUnavailableError) as e:
        plan = build_fail_plan(request, snapshot, "budget_unavailable")
        plan["_perf_fail_detail"] = str(e)
        validate_plan(plan)
        return plan
    plan = result["plan"]
    plan["_perf_lease"] = {"id": result["lease_id"],
                           "mem_mib": result["mem_mib"],
                           "cpu_weight": result["cpu_weight"],
                           "waited_s": round(result["waited_s"], 3)}
    plan["_perf_request"] = {"entry": request["entry"],
                             "units": dict(request["units"]),
                             "requested_jobs": request.get("requested_jobs"),
                             "timeout_s": timeout_s,
                             "wait_cap_s": wait_cap,
                             "prior_prices": dict(
                                 request.get("prior_prices") or {}),
                             "measured_budget_params": dict(
                                 request.get("measured_budget_params") or {})}
    validate_plan(plan)
    return plan


_HOLDS: dict = {}
_HOLDS_LOCK = threading.Lock()

# SEE-1802 2B：入口门复用/引擎门/可选引擎/采样的实现体在 `_perf_entry`
# （本模块薄再导出，公开面见 `__all__`；活动计划栈由下方 Hold 进出
# 维护——引擎门经 `top_plan()` 找当前命令租约，业务深处闸缝无需穿线）。
from ._perf_entry import (clamp_shards, cleanup_worker_session_state,
                          cli_entry_gate, close_command_scope,
                          command_perf_block, command_scope_open,
                          clear_command_perf_block, engine_gate, entry_plan,
                          import_engine_slot, measure_entry_gate,
                          measure_run_request, note_command_perf_block,
                          open_command_scope, optional_engine_slot,
                          plan_stack_pop as _plan_stack_pop,
                          plan_stack_push as _plan_stack_push,
                          read_engine_vmhwm_mib, record_engine_sample,
                          release_entry_plan, resolve_entry_plan,
                          resident_slot_acquire, resident_slot_release,
                          session_resident_slot_acquire,
                          session_resident_slot_release, set_entry_plan,
                          thread_window_plan, top_plan)
from ._perf_entry import _tl_push as _tl_window_push
from ._perf_entry import _tl_pop as _tl_window_pop
from ._perf_ledger import register_worker_cleanup as _register_worker_cleanup

_register_worker_cleanup(cleanup_worker_session_state)


def record_py_worker_sample(project_root=None, dry_run: bool = False) -> int:
    """worker 自身 VmHWM 采样（先验采样点 1 统一入口，设计 §309；2B
    返修高 5：所有 run_mutation 出口经 `run_mutation` 单点就地记录，
    不再经 payload 临时键）：读自身 /proc VmHWM（MiB），非 dry-run 记入
    `pool_worker` 先验桶（桶键与读侧 `_with_prior_prices` 缺省对齐：
    binary_kind/channel="unknown"、project_root 同源）；dry-run 只读
    不写账本。返回 MiB（`summary.rss_peak_mb` 既有披露语义沿用）。"""
    mib = read_engine_vmhwm_mib(os.getpid()) or 0
    if not dry_run and mib > 0:
        try:
            record_prior_sample("pool_worker", mib, binary_kind="unknown",
                                channel="unknown", project_root=project_root)
        except Exception:
            pass
    return mib


def hold(plan: dict, *, clock=None, sampler=None) -> "Hold":
    """持有额度：`with perf.hold(plan) as h:`。同进程嵌套同一计划复用
    同一 Hold（深度计数，最深一层退出才释放租约；复核 M4：跨线程也
    复用同一 Hold，避免他线程退出时释放整个租约）；`clock`/`sampler`
    为测试注入面（默认单调钟/真实探针）。"""
    with _HOLDS_LOCK:
        key = (id(plan), plan.get("_perf_lease", {}).get("id"))
        existing = _HOLDS.get(key)
        if existing is not None and existing._depth > 0:
            return existing
        h = Hold(plan, clock=clock, sampler=sampler)
        _HOLDS[key] = h
        return h


class Hold:
    """计划执行上下文。`decision=fail` 的计划在进入时抛具名错误。"""

    def __init__(self, plan: dict, *, clock=None, sampler=None) -> None:
        if plan.get("decision") != "run":
            reason = (plan.get("effective") or {}).get("reason")
            detail = plan.get("_perf_fail_detail", "")
            if reason == "budget_unavailable":
                raise BudgetUnavailableError(
                    f"perf budget unavailable: {detail}")
            raise BudgetWaitTimeoutError(
                f"perf budget wait timeout: {detail}",
                cap_s=float((plan.get("limits") or {}).get("wait_s", 0)),
                source="perf budget wait: machine ledger")
        self._plan = plan
        self._effective = max(1, int((plan.get("effective") or {})
                                     .get("now", 1)))
        self._clock = clock or time.monotonic
        self._sampler = sampler
        self._lock = threading.Lock()
        self._depth = 0
        self._engine_slots = int(plan["run"]["engine_slots"])
        self._engine_inflight = 0
        lease = plan.get("_perf_lease") or {}
        self._lease_id = lease.get("id")
        self._actual = {"granted": int((plan.get("effective") or {})
                                       .get("granted", 0)),
                        "peak_inflight": 0,
                        "waited_ms": int(round(
                            1000 * float(lease.get("waited_s", 0.0)))),
                        "replans": 0, "downgrades": 0, "upgrades": 0,
                        "engine_peak": 0}
        self._replan_state = {"last_replan": self._clock(),
                              "low_streak": 0}

    def __enter__(self) -> "Hold":
        with self._lock:
            self._depth += 1
            first = self._depth == 1
        if first:
            _plan_stack_push(self._plan)
            _tl_window_push(self._plan)
            # SEE-1803 2B（设计 §87）：进程本地引擎 credit 按计划
            # engine_slots 严格累加注入（与退出扣回互逆，零账本 IO）。
            add_engine_credit(self._engine_slots)
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        release_lease = False
        with self._lock:
            self._depth -= 1
            if self._depth <= 0:
                release_lease = True
        if release_lease:
            _plan_stack_pop(self._plan)
            _tl_window_pop(self._plan)
            sub_engine_credit(self._engine_slots)
            with _HOLDS_LOCK:
                key = (id(self._plan),
                       self._plan.get("_perf_lease", {}).get("id"))
                if _HOLDS.get(key) is self:
                    _HOLDS.pop(key, None)
            if self._lease_id is not None:
                release(self._lease_id)
                self._lease_id = None
        return False

    def current(self) -> int:
        return self._effective

    def pool(self, factory, *, max_workers: "int | None" = None):
        """按计划建池（复核 H9/N2：容量 = ceiling，在飞上限 = effective）。
        可选 `max_workers` 只能收紧（SEE-1802 中 1）：内部以
        `min(计划 ceiling, 传入值)` 夹紧（下限 1），调用方不能借它放大
        池超计划容量。真 `ProcessPoolExecutor` 注入 initializer，替身
        只收 `max_workers`。SEE-1811 CR1 MEDIUM-4：worker
        `oom_score_adj` 消费计划自带 `run.process` 值（0=关闭不写）。"""
        workers = int(self._plan["run"]["pool"]["ceiling"])
        if max_workers is not None:
            workers = min(workers, max(1, int(max_workers)))
        make = budgeted_pool_factory(
            factory,
            oom_score_adj=int(self._plan["run"]["process"]["oom_score_adj"]))
        return make(max_workers=workers)

    def dispatch(self, pool, fn, items) -> list:
        """限流派发：在飞 ≤ `current()`，按 `replan.interval_s` 节拍重看
        （降档立即；升档需连续稳定）；结果顺序与输入一致。own_mem/
        own_cpu 经 getter 与 `_perf_lease` 同源现读（复核 N2：升档
        回写后重看立即看到新承诺，读数不变不降回）。"""
        from ._perf_run import limited_dispatch

        request = self._plan.get("_perf_request") or {}
        entry = request.get("entry") or self._plan["entry"]
        units = request.get("units") or {}
        unit_name = next(iter(units), "shard")
        requested = int((self._plan.get("effective") or {})
                        .get("requested", 0)) or int(self._effective)
        prior_prices = request.get("prior_prices") or None

        def scan():
            if self._lease_id is None:
                return {"mem_mib": 0, "cpu_weight": 0, "u_mib": 0,
                        "scan_complete": True}
            return scan_committed(budget_root())

        def own_mem_now():
            return int((self._plan.get("_perf_lease") or {})
                       .get("mem_mib", 0))

        def own_cpu_now():
            return int((self._plan.get("_perf_lease") or {})
                       .get("cpu_weight", 0))

        def upgrade_fn(new_effective: int) -> bool:
            """复核 H9/N2：升档先在账本里原子追加承诺，批不到就不升；
            成功后同源回写自身承诺记录（`_perf_lease`）。"""
            if self._lease_id is None:
                return True  # 预览/回退无租约 → 只改本地值
            unit = _model_unit()
            old_units = int((self._plan.get("effective") or {})
                            .get("now", 1))
            add = max(0, new_effective - old_units)
            if add <= 0:
                return True
            price = int(unit["mib"])
            if prior_prices and unit_name in prior_prices:
                price = int(prior_prices[unit_name])
            add_mem = add * price
            add_cpu = add * int(unit["weight"])
            from ._perf_ledger import extend
            req = dict(self._plan.get("_perf_request") or {})
            req["entry"] = entry
            req["units"] = {unit_name: new_effective}
            ok = extend(self._lease_id, add_mem, add_cpu,
                        build_with_committed, req,
                        self._sampler or sample_snapshot)
            if ok:
                lease = self._plan.get("_perf_lease")
                if lease is not None:
                    lease["mem_mib"] = int(lease.get("mem_mib", 0)) \
                        + add_mem
                    lease["cpu_weight"] = \
                        int(lease.get("cpu_weight", 0)) + add_cpu
            return ok

        def _model_unit():
            from ._perf_model import PROFILES
            return PROFILES[entry]["units"][unit_name]

        def build_with_committed(req, snap, committed):
            return build_plan(req, snap, committed)

        results, stats = limited_dispatch(
            pool, fn, items, entry=entry, unit_name=unit_name,
            requested=requested,
            effective_getter=lambda: self._effective,
            effective_setter=self._set_effective,
            state=self._replan_state,
            clock=self._clock,
            sampler=self._sampler or sample_snapshot,
            ledger_scan=scan,
            interval_s=float(self._plan["replan"]["interval_s"]),
            own_mem_getter=own_mem_now, own_cpu_getter=own_cpu_now,
            upgrade_fn=upgrade_fn, prior_prices=prior_prices)
        self._actual["replans"] += stats["replans"]
        self._actual["downgrades"] += stats["downgrades"]
        self._actual["upgrades"] += stats["upgrades"]
        self._actual["upgrades_denied"] = \
            self._actual.get("upgrades_denied", 0) \
            + stats.get("upgrades_denied", 0)
        self._actual["peak_inflight"] = max(self._actual["peak_inflight"],
                                            stats["peak_inflight"])
        return results

    def _set_effective(self, value: int) -> None:
        self._effective = max(1, int(value))
        self._plan["effective"]["now"] = self._effective

    def fanout(self, fn, items, key: str):
        """线程分片扇出：宽度 = `plan.run.shards[key]`。"""
        shards = self._plan["run"].get("shards") or {}
        if key not in shards:
            raise PlanRequestError(f"plan has no shard key: {key!r}")
        return thread_fanout(fn, items, int(shards[key]))

    def engine(self, kind: str):
        """引擎门（复核 N3/H4）：按 kind 分流。
        - `resident`/`cold`：消耗已批单位自带的引擎槽；
        - `extra`：走 `extra_engine` 补额租约（短等后让路，D-002）；
        - `import`：有会话额度时复用，否则走 `extra` 路径。"""
        if kind not in ENGINE_KINDS:
            raise PlanRequestError(f"unknown engine kind: {kind!r}")
        if kind == "extra":
            return _ExtraEngineSlot(self)
        if kind == "import" and self._engine_slots <= 0:
            return _ExtraEngineSlot(self)
        return _EngineSlot(self)

    def _engine_acquire(self) -> None:
        gate_wait_s = float(self._plan["limits"]["gate_wait_s"])
        deadline = self._clock() + gate_wait_s
        while True:
            with self._lock:
                if self._engine_inflight < self._engine_slots:
                    self._engine_inflight += 1
                    self._actual["engine_peak"] = max(
                        self._actual["engine_peak"], self._engine_inflight)
                    return
            if self._clock() >= deadline:
                raise BudgetWaitTimeoutError(
                    "perf engine slots exhausted "
                    f"({self._engine_inflight}/{self._engine_slots})",
                    cap_s=gate_wait_s,
                    source="perf engine gate: lease slots")
            time.sleep(0.01)

    def _engine_release(self) -> None:
        with self._lock:
            self._engine_inflight = max(0, self._engine_inflight - 1)

    def disclosure(self) -> dict:
        import copy
        clean = {k: v for k, v in self._plan.items()
                 if not k.startswith("_")}
        return {"schema": PERF_SCHEMA, "plan": copy.deepcopy(clean),
                "actual": dict(self._actual)}


class _EngineSlot:
    def __init__(self, hold_ref: "Hold") -> None:
        self._hold = hold_ref

    def __enter__(self):
        self._hold._engine_acquire()
        return self

    def __exit__(self, exc_type, exc, tb):
        self._hold._engine_release()
        return False


class _ExtraEngineSlot:
    """第 2 引擎补额（复核 N3/H4/D-002）：非阻塞申请 `extra_engine`
    租约；短等后让路（抛 `EngineSlotDenied`，调用方跳过 canary），
    不打断在跑任务。"""

    def __init__(self, hold_ref: "Hold") -> None:
        self._hold = hold_ref
        self._extra_lease_id = None

    def __enter__(self):
        from ._perf_ledger import (LedgerUnavailableError,
                                   acquire as _acquire)
        from ._perf_ledger import LedgerWaitTimeout as _LWT
        wait_s = float(self._hold._plan.get("limits", {}).get(
            "gate_wait_s", 60))
        wait_s = min(wait_s, float(POLICY["extra_engine_wait_s"]))
        req = {"entry": "extra_engine",
               "units": {"extra_engine": 1},
               "timeout_s": 600}
        # B06e-1（ADR-0034）：补额显式沿用宿主 Hold 计划里的实测参数（跨线程有效，
        # 不读线程本地 token/env/文件），使补额与宿主租约同一把尺。
        outer_params = (self._hold._plan.get("measured_budget_params")
                        or (self._hold._plan.get("_perf_request") or {}).get("measured_budget_params"))
        if outer_params:
            req["measured_budget_params"] = dict(outer_params)
        snap_sampler = self._hold._sampler or sample_snapshot
        try:
            result = _acquire(req, snap_sampler, wait_s,
                              now_fn=time.monotonic,
                              build_plan_fn=lambda r, s, c: perf_build(r, s, c))
            self._extra_lease_id = result["lease_id"]
            return self
        except _LWT:
            raise EngineSlotDenied(
                f"extra_engine unavailable after {wait_s}s "
                "(D-002: short wait then skip)",
                cap_s=wait_s, source="perf extra_engine: short wait")
        except (LedgerUnavailableError, OSError) as e:
            # 复核 N3/中 2：账本不可用同样具名让路，不裸抛
            raise EngineSlotDenied(
                f"extra_engine unavailable: ledger unusable: {e} "
                "(D-002: short wait then skip)",
                cap_s=wait_s, source="perf extra_engine: ledger unusable") \
                from e

    def __exit__(self, exc_type, exc, tb):
        if self._extra_lease_id is not None:
            release(self._extra_lease_id)
            self._extra_lease_id = None
        return False


def perf_build(request, snapshot, committed):
    """`extra_engine` 补额租约的 build_plan 委托（模块内用）。"""
    return build_plan(request, snapshot, committed)


def slot_capacity_decision(raw_env: str = "",
                           cores: "int | None" = None) -> int:
    """引擎槽容量/默认宽度决策（§4.6 薄委托入口，SEE-1803 第 3 轮）：
    engine.slot_capacity 与 gutrun._default_jobs 的单源落点。"""
    return _model.slot_capacity_decision(raw_env, cores)


def gate_wait_decision(timeout_s: int, raw_env: str = "") -> "tuple[int, str]":
    """等槽等待上限决策（§4.6 薄委托入口）：engine.resolve_gate_wait_s
    的单源落点。"""
    return _model.gate_wait_decision(int(timeout_s), raw_env)


def plain_thread_pool(max_workers: int):
    """无计划上下文线程池（§4.6 P2 收敛：池构造单源 _perf_run）。"""
    from ._perf_run import make_thread_pool
    return make_thread_pool(int(max_workers))


__all__ = [
    "PERF_SCHEMA", "POLICY", "PROFILES", "PerfError", "PlanSchemaError",
    "PlanRequestError", "BudgetWaitTimeoutError", "BudgetUnavailableError",
    "EngineSlotDenied", "validate_plan", "ask", "hold", "Hold",
    "sample_snapshot", "parse_meminfo_mib", "cgroup_chain_memory",
    "effective_cores", "cpu_cap_weight_for", "external_load_weight",
    "reserve_mib_for", "unit_fit_count", "replan_step", "build_plan",
    "worker_init", "prior_merge", "load_prior_mib", "record_prior_sample",
    "entry_cap_fits", "entry_dynamic_cap", "plan_job_width",
    "refine_reason", "disclosure_block",
    "note_command_perf_block", "command_perf_block",
    "clear_command_perf_block", "open_command_scope",
    "close_command_scope", "command_scope_open",
    "lease_scope", "reset_snapshot_cache",
    "top_plan", "set_entry_plan", "entry_plan", "resolve_entry_plan",
    "engine_gate", "optional_engine_slot", "import_engine_slot",
    "read_engine_vmhwm_mib", "cli_entry_gate", "clamp_shards",
    "measure_run_request", "measure_entry_gate", "record_engine_sample",
    "release_entry_plan", "record_py_worker_sample",
    "thread_window_plan", "snapshot_cached", "slot_capacity_decision",
    "gate_wait_decision", "plain_thread_pool",
    "session_resident_slot_acquire", "session_resident_slot_release",
]
