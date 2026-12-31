"""SEE-1796 perf 执行器（私有模块）：按计划建池（只给真 `ProcessPoolExecutor`
传 initializer，替身池只收 `max_workers`）、限流派发、线程分片扇出。
"""

from __future__ import annotations

import concurrent.futures
import os
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor

from . import _perf_ledger as ledger
from . import _perf_model as model


def _is_real_pool(factory) -> bool:
    if factory is ProcessPoolExecutor:
        return True
    try:
        return isinstance(factory, type) and issubclass(factory,
                                                        ProcessPoolExecutor)
    except TypeError:
        return False


def make_thread_pool(max_workers: int) -> "ThreadPoolExecutor":
    """线程池构造单源（§4.6 P2 允许面，SEE-1803 第 3 轮）：宽度=传入值；
    线程池无 initializer（本文件是池构造唯一允许落点）。"""
    return ThreadPoolExecutor(max_workers=int(max_workers))


def attr_template_process_pool(max_workers: int) -> "ProcessPoolExecutor":
    """attr 模板并行的进程池构造（SEE-1825 实现批 B 生产注入点；本文件
    是进程池构造白名单落点）。逐文件任务与返回值均可 pickle；任务体
    只读源码与缓存，无跨进程共享可变状态。"""
    return ProcessPoolExecutor(max_workers=int(max_workers))


def budgeted_pool_factory(factory, *, oom_score_adj: "int | None" = None):
    """包装池工厂：真 `ProcessPoolExecutor` 注入 worker initializer
    （关继承账本 fd + pdeathsig + oom_score_adj），替身工厂只传
    `max_workers`。SEE-1811 CR1 MEDIUM-4：`oom_score_adj` 由调用方传
    计划自带 `run.process` 值（None 时按策略解析兜底——动态默认 500 /
    legacy 缺省 0 / env 旋钮），0=关闭不写。快照以 `(st_dev, st_ino)`
    普通元组身份随 initargs 传入（fork/spawn/forkserver 三态均可
    pickle，复核 R4/R5 高 1）：全程不为快照打开任何 fd、父进程零 fd
    泄漏、不依赖「建池即 fork」的时序。预算根走只读视角（低 1：回退/
    无租约 Hold 不产生写副作用）。"""

    def make(max_workers: int):
        if _is_real_pool(factory):
            identities = []
            try:
                root = ledger.peek_root()
                if root is not None:
                    leases_dir = os.path.join(root, "leases")
                    for name in sorted(os.listdir(leases_dir)):
                        try:
                            st = os.stat(os.path.join(leases_dir, name))
                        except OSError:
                            continue
                        identities.append((st.st_dev, st.st_ino))
            except OSError:
                identities = []
            adj = (int(model.POLICY["oom_score_adj"])
                   if oom_score_adj is None else int(oom_score_adj))
            return factory(
                max_workers=max_workers,
                initializer=ledger.worker_init,
                initargs=(identities, os.getpid(), adj))
        return factory(max_workers=max_workers)

    return make


def _replan_once(now, last_replan, last_effective, low_streak, *,
                 sampler, ledger_scan, entry, unit_name, requested,
                 own_mem_getter, own_cpu_getter, prior_prices, interval_s,
                 state, stats, effective_setter, upgrade_fn):
    if sampler is None or now - last_replan < interval_s:
        return last_replan, last_effective, low_streak, False
    try:
        stats["replans"] += 1
        snap = sampler()
        committed = ledger_scan() if ledger_scan is not None else \
            {"mem_mib": 0, "cpu_weight": 0, "u_mib": 0,
             "scan_complete": False}
        room_now = model.replan_room_units(
            entry, unit_name, snap, committed,
            own_mem_mib=int(own_mem_getter()) if own_mem_getter else 0,
            own_cpu_weight=int(own_cpu_getter())
            if own_cpu_getter else 0,
            requested=requested, prior_prices=prior_prices)
    except Exception:  # noqa: BLE001 — 复核 M9：不打断在跑任务
        room_now = last_effective
    action, value, low_streak, _ = model.replan_step(
        now=now, last_replan=last_replan,
        last_effective=last_effective, low_streak=low_streak,
        room_now=room_now, requested=requested)
    state["last_replan"] = now
    # 节拍在 dispatch 内逐迭代同样生效（§SPEC-019：最早每
    # interval_s 重看一次）——否则被拒升级的 continue 回路会在
    # 同一时刻再次触发 replan
    last_replan = now
    if action == "down":
        last_effective = max(1, value)
        effective_setter(last_effective)
        stats["downgrades"] += 1
        state["low_streak"] = low_streak
    elif action == "up":
        if upgrade_fn is not None and not upgrade_fn(value):
            # 复核 H9：扩容账本追加失败 → 不升（保持当前值）
            stats["upgrades_denied"] = stats.get(
                "upgrades_denied", 0) + 1
            state["low_streak"] = low_streak
            return last_replan, last_effective, low_streak, True
        last_effective = max(1, value)
        effective_setter(last_effective)
        stats["upgrades"] += 1
        state["low_streak"] = 0
    return last_replan, last_effective, low_streak, False


def limited_dispatch(pool, fn, items, *, entry: str, unit_name: str,
                     requested: int, effective_getter, effective_setter,
                     state: dict, clock=time.monotonic, sampler=None,
                     ledger_scan=None, interval_s: float = 30.0,
                     own_mem_getter=None, own_cpu_getter=None,
                     upgrade_fn=None, prior_prices=None) \
        -> "tuple[list, dict]":
    """限流派发：在飞 ≤ effective；每 `interval_s` 用 sampler+ledger_scan
    重看（降档立即、升档需连续稳定且 ≥ grow_dwell_s）；结果顺序与输入
    一致。own_mem/own_cpu 经 getter 每次重看现读（复核 N2：与
    `_perf_lease` 同源，升档回写后立即生效）。返回 `(results, stats)`，
    stats 含 replans/downgrades/upgrades/peak_inflight。"""
    items = list(items)
    results: list = [None] * len(items)
    pending = list(enumerate(items))
    inflight: dict = {}
    stats = {"replans": 0, "downgrades": 0, "upgrades": 0,
             "peak_inflight": 0}
    # 节拍状态跨 dispatch 保持（Hold 持有 state dict）
    last_replan = float(state.get("last_replan", clock()))
    low_streak = int(state.get("low_streak", 0))
    last_effective = max(1, int(effective_getter()))
    while pending or inflight:
        now = clock()
        last_replan, last_effective, low_streak, replan_continue = \
            _replan_once(
                now, last_replan, last_effective, low_streak,
                sampler=sampler, ledger_scan=ledger_scan, entry=entry,
                unit_name=unit_name, requested=requested,
                own_mem_getter=own_mem_getter,
                own_cpu_getter=own_cpu_getter, prior_prices=prior_prices,
                interval_s=interval_s, state=state, stats=stats,
                effective_setter=effective_setter, upgrade_fn=upgrade_fn)
        if replan_continue:
            continue
        limit = max(1, int(last_effective))
        while pending and len(inflight) < limit:
            idx, item = pending.pop(0)
            future = pool.submit(fn, item)
            inflight[future] = idx
        stats["peak_inflight"] = max(stats["peak_inflight"],
                                     len(inflight))
        if not inflight:
            if pending:
                continue
            break
        done, _ = concurrent.futures.wait(
            list(inflight.keys()), timeout=0.05,
            return_when=concurrent.futures.FIRST_COMPLETED)
        for future in done:
            idx = inflight.pop(future)
            results[idx] = future.result()
    state["low_streak"] = low_streak
    return results, stats


def thread_fanout(fn, items, max_workers: int) -> list:
    """线程分片扇出（gut run / measure 分片）；结果顺序与输入一致。"""
    workers = max(1, int(max_workers))
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(fn, items))
