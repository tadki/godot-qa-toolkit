"""SEE-1796 性能模块：唯一公开入口。

其它模块只 import 本模块，只用以下能力：
- `ask(request) -> plan`：问一次怎么跑，返回 `gqt-perf-plan/1` 计划；
  额度不够时有上限排队，超时 `decision="fail"`；
- `hold(plan)` / `Hold`：持有额度（同线程嵌套不重复申请），`pool` /
  `dispatch` / `fanout` / `engine` / `current` / `disclosure`；
- 探针与纯函数的公开再导出（测试注入面，SPEC-007/018/019）。

计划 schema 校验：`validate_plan`；缺键/错型/非法枚举值 →
`PlanSchemaError`。回退：`GQT_PERF_SCHEDULER=legacy_cpu_only`。
"""

from __future__ import annotations

import os
import sys
import threading
import time

from ._perf_ledger import (LedgerUnavailableError, LedgerWaitTimeout,
                           acquire as _ledger_acquire_impl, budget_root,
                           peek_root, release, scan_committed, worker_init)
from ._perf_model import (POLICY, PROFILES, build_fail_plan, build_legacy_plan,
                          build_plan, cpu_cap_weight_for, external_load_weight,
                          prior_merge, replan_room_units, replan_step,
                          reserve_mib_for, unit_fit_count)
from ._perf_probe import (cgroup_chain_memory, effective_cores,
                          parse_meminfo_mib, sample_snapshot)
from ._perf_run import budgeted_pool_factory, thread_fanout

PERF_SCHEMA = "gqt-perf-plan/1"

ENGINE_KINDS = ("resident", "cold", "extra", "import")
DECISIONS = ("run", "fail")
MODES = ("dynamic", "legacy_cpu_only")
FAIL_REASONS = ("budget_wait_timeout", "budget_unavailable")
BUDGET_REASONS = ("memory_budget", "load_budget")
EFFECTIVE_REASONS = BUDGET_REASONS + ("jobs_cap",) + FAIL_REASONS
PLAN_TOP_KEYS = ("schema", "decision", "entry", "mode", "run", "effective",
                 "limits", "replan", "quota", "telemetry")
INTERNAL_PLAN_KEYS = ("_perf_lease", "_perf_fail_detail", "_perf_request")


class PerfError(RuntimeError):
    """perf 域错误基类。"""


class PlanSchemaError(PerfError):
    """计划 JSON 不符合 `gqt-perf-plan/1`。"""


class PlanRequestError(PerfError):
    """ask 请求不合法（未知 entry/unit、负数等）。"""


class BudgetWaitTimeoutError(PerfError):
    """预算/引擎额度等待超限（携带 cap_s 与 source）。"""

    def __init__(self, message: str, cap_s: float, source: str) -> None:
        super().__init__(message)
        self.cap_s = cap_s
        self.source = source


class BudgetUnavailableError(PerfError):
    """机器账本目录不可用（fail-closed）。"""


class EngineSlotDenied(PerfError):
    """第 2 并发引擎补额短等后让路（D-002：非 fatal，调用方应跳过）。"""


def validate_plan(plan: dict) -> None:
    """校验 `gqt-perf-plan/1`；失败抛 `PlanSchemaError`。"""
    if not isinstance(plan, dict):
        raise PlanSchemaError("plan must be a dict")
    for key in PLAN_TOP_KEYS:
        if key not in plan:
            raise PlanSchemaError(f"missing key: {key}")
    for key in plan:
        if key not in PLAN_TOP_KEYS and key not in INTERNAL_PLAN_KEYS:
            raise PlanSchemaError(f"unknown key: {key}")
    if plan["schema"] != PERF_SCHEMA:
        raise PlanSchemaError(f"bad schema: {plan['schema']!r}")
    if plan["decision"] not in DECISIONS:
        raise PlanSchemaError(f"bad decision: {plan['decision']!r}")
    if plan["mode"] not in MODES:
        raise PlanSchemaError(f"bad mode: {plan['mode']!r}")
    entry = plan.get("entry")
    if not isinstance(entry, str) or not entry:
        raise PlanSchemaError("bad entry")
    run = plan["run"]
    if not isinstance(run, dict):
        raise PlanSchemaError("run must be a dict")
    pool = run.get("pool")
    if not isinstance(pool, dict):
        raise PlanSchemaError("run.pool must be a dict")
    for name in ("max_workers", "ceiling"):
        value = pool.get(name)
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            raise PlanSchemaError(f"run.pool.{name} must be int >= 0")
    if plan["decision"] == "run" and pool["max_workers"] < 1:
        raise PlanSchemaError("decision=run requires max_workers >= 1")
    if plan["decision"] == "fail" and pool["max_workers"] != 0:
        raise PlanSchemaError("decision=fail requires max_workers == 0")
    shards = run.get("shards")
    if shards is not None:
        if not isinstance(shards, dict):
            raise PlanSchemaError("run.shards must be dict or null")
        for key, value in shards.items():
            if not isinstance(key, str) or not isinstance(value, int) \
                    or isinstance(value, bool) or value < 0:
                raise PlanSchemaError("run.shards values must be int >= 0")
    engine_slots = run.get("engine_slots")
    if not isinstance(engine_slots, int) or isinstance(engine_slots, bool) \
            or engine_slots < 0:
        raise PlanSchemaError("run.engine_slots must be int >= 0")
    process = run.get("process")
    if not isinstance(process, dict) or \
            not isinstance(process.get("oom_score_adj"), int):
        raise PlanSchemaError("run.process.oom_score_adj must be int")
    eff = plan["effective"]
    if not isinstance(eff, dict):
        raise PlanSchemaError("effective must be a dict")
    for key in ("now", "granted", "requested"):
        value = eff.get(key)
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            raise PlanSchemaError(f"effective.{key} must be int >= 0")
    if not isinstance(eff.get("clamped"), bool):
        raise PlanSchemaError("effective.clamped must be bool")
    reason = eff.get("reason")
    if reason is not None and reason not in EFFECTIVE_REASONS:
        raise PlanSchemaError(f"bad effective.reason: {reason!r}")
    if plan["decision"] == "fail" and (
            reason not in FAIL_REASONS and reason not in BUDGET_REASONS):
        raise PlanSchemaError(
            f"fail decision requires a named reason, got {reason!r}")
    limits = plan["limits"]
    if not isinstance(limits, dict):
        raise PlanSchemaError("limits must be a dict")
    for key in ("wait_s", "gate_wait_s"):
        value = limits.get(key)
        if not isinstance(value, (int, float)) or isinstance(value, bool) \
                or value < 0:
            raise PlanSchemaError(f"limits.{key} must be number >= 0")
    if not isinstance(limits.get("wait_source"), str):
        raise PlanSchemaError("limits.wait_source must be str")
    replan = plan["replan"]
    if not isinstance(replan, dict) or \
            not isinstance(replan.get("interval_s"), int) or \
            not isinstance(replan.get("grow_dwell_s"), int):
        raise PlanSchemaError("replan must have int interval_s/grow_dwell_s")
    quota = plan["quota"]
    if not isinstance(quota, dict):
        raise PlanSchemaError("quota must be a dict")
    for key in ("mem_mib", "cpu_weight", "reserve_mib", "cpu_cap_weight"):
        value = quota.get(key)
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            raise PlanSchemaError(f"quota.{key} must be int >= 0")
    telemetry = plan["telemetry"]
    if not isinstance(telemetry, dict):
        raise PlanSchemaError("telemetry must be a dict")
    for key in ("sampled_at", "ttl_s", "load1", "load5"):
        value = telemetry.get(key)
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            raise PlanSchemaError(f"telemetry.{key} must be number")
    for key in ("mem_total_mib", "mem_available_mib", "reserve_mib",
                "cores", "cpu_cap_weight"):
        value = telemetry.get(key)
        if not isinstance(value, int) or isinstance(value, bool):
            raise PlanSchemaError(f"telemetry.{key} must be int")
    for key in ("cgroup_mem_max_mib", "cgroup_headroom_mib"):
        value = telemetry.get(key)
        if value is not None and not isinstance(value, int):
            raise PlanSchemaError(f"telemetry.{key} must be int or null")


def _validate_request(request: dict) -> dict:
    if not isinstance(request, dict):
        raise PlanRequestError("request must be a dict")
    entry = request.get("entry")
    if entry not in PROFILES:
        raise PlanRequestError(f"unknown entry: {entry!r}")
    profile = PROFILES[entry]
    units = request.get("units")
    if not isinstance(units, dict):
        raise PlanRequestError("units must be a dict")
    total = 0
    for name, count in units.items():
        if name not in profile["units"]:
            raise PlanRequestError(f"unknown unit for {entry}: {name!r}")
        if not isinstance(count, int) or isinstance(count, bool) or count < 0:
            raise PlanRequestError(f"unit count must be int >= 0: {name}")
        total += count
    if total == 0:
        raise PlanRequestError("units must request at least 1 unit")
    requested_jobs = request.get("requested_jobs")
    if requested_jobs is not None and (
            not isinstance(requested_jobs, int)
            or isinstance(requested_jobs, bool) or requested_jobs < 1):
        raise PlanRequestError("requested_jobs must be int >= 1 or None")
    timeout_s = request.get("timeout_s", 600)
    if not isinstance(timeout_s, int) or isinstance(timeout_s, bool) \
            or timeout_s < 1:
        raise PlanRequestError("timeout_s must be int >= 1")
    return request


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


def ask(request: dict) -> dict:
    """问一次怎么跑（唯一公开决策入口）。"""
    request = _validate_request(request)
    request = dict(request)
    request["_mode"] = _scheduler_mode()
    mode = request["_mode"]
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

    def build_with_committed(req, snap, committed):
        return build_plan(req, snap, committed)

    # 复核 H6：排队期间每轮经 snapshot_sampler() 刷新机器读数；
    # 请求注入了固定快照时（测试/确定性），快照恒定。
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
                             "wait_cap_s": wait_cap}
    validate_plan(plan)
    return plan


_HOLDS: dict = {}
_HOLDS_LOCK = threading.Lock()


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
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        release_lease = False
        with self._lock:
            self._depth -= 1
            if self._depth <= 0:
                release_lease = True
        if release_lease:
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

    def pool(self, factory):
        """按计划建池（复核 H9/N2：容量 = ceiling，在飞上限 = effective）。
        真 `ProcessPoolExecutor` 注入 initializer，替身只收 `max_workers`。"""
        workers = int(self._plan["run"]["pool"]["ceiling"])
        make = budgeted_pool_factory(factory)
        return make(max_workers=workers)

    def dispatch(self, pool, fn, items) -> list:
        """限流派发：在飞 ≤ `current()`，按 `replan.interval_s` 节拍重看
        （降档立即；升档需连续稳定）；结果顺序与输入一致。"""
        from ._perf_run import limited_dispatch

        request = self._plan.get("_perf_request") or {}
        entry = request.get("entry") or self._plan["entry"]
        units = request.get("units") or {}
        unit_name = next(iter(units), "shard")
        requested = int((self._plan.get("effective") or {})
                        .get("requested", 0)) or int(self._effective)
        lease = self._plan.get("_perf_lease") or {}

        def scan():
            if self._lease_id is None:
                return {"mem_mib": 0, "cpu_weight": 0, "u_mib": 0,
                        "scan_complete": True}
            return scan_committed(budget_root())

        own_mem = int((self._plan.get("_perf_lease") or {})
                      .get("mem_mib", 0))
        own_cpu = int((self._plan.get("_perf_lease") or {})
                      .get("cpu_weight", 0))

        def upgrade_fn(new_effective: int) -> bool:
            """复核 H9：升档先在账本里原子追加承诺，批不到就不升。"""
            if self._lease_id is None:
                return True  # 预览/回退无租约 → 只改本地值
            unit = _model_unit()
            old_units = int((self._plan.get("effective") or {})
                            .get("now", 1))
            add = max(0, new_effective - old_units)
            if add <= 0:
                return True
            add_mem = add * int(unit["mib"])
            add_cpu = add * int(unit["weight"])
            from ._perf_ledger import extend
            request = dict(self._plan.get("_perf_request") or {})
            request["entry"] = entry
            request["units"] = {unit_name: new_effective}
            return extend(self._lease_id, add_mem, add_cpu,
                          build_with_committed, request,
                          self._sampler or sample_snapshot)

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
            own_mem_mib=own_mem, own_cpu_weight=own_cpu,
            upgrade_fn=upgrade_fn)
        self._actual["replans"] += stats["replans"]
        self._actual["downgrades"] += stats["downgrades"]
        self._actual["upgrades"] += stats["upgrades"]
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
        from ._perf_ledger import acquire as _acquire
        from ._perf_ledger import LedgerWaitTimeout as _LWT
        wait_s = float(self._hold._plan.get("limits", {}).get(
            "gate_wait_s", 60))
        wait_s = min(wait_s, 15.0)  # D-002: 短等上限 15s
        req = {"entry": "extra_engine",
               "units": {"extra_engine": 1},
               "timeout_s": 600}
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

    def __exit__(self, exc_type, exc, tb):
        if self._extra_lease_id is not None:
            release(self._extra_lease_id)
            self._extra_lease_id = None
        return False


def perf_build(request, snapshot, committed):
    """`extra_engine` 补额租约的 build_plan 委托（模块内用）。"""
    return build_plan(request, snapshot, committed)


__all__ = [
    "PERF_SCHEMA", "POLICY", "PROFILES", "PerfError", "PlanSchemaError",
    "PlanRequestError", "BudgetWaitTimeoutError", "BudgetUnavailableError", "EngineSlotDenied",
    "validate_plan", "ask", "hold", "Hold", "sample_snapshot",
    "parse_meminfo_mib", "cgroup_chain_memory", "effective_cores",
    "cpu_cap_weight_for", "external_load_weight", "reserve_mib_for",
    "unit_fit_count", "replan_step", "build_plan", "worker_init",
    "prior_merge",
]
