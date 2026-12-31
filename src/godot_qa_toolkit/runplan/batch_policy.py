"""§SPEC-058 / §SPEC-068：分批政策共用纯谓词与首轮样本组设计。

集中放置供单测与核验夹具脚本共用的判定谓词，保证「同一公式口径、单测与夹具
报告不漂移」。
"""

from __future__ import annotations


def uniform_sizes_plan(n: int, b: int) -> list[int]:
    """长度为 `b` 的均分批大小列表（前 `n%b` 批各多 1），总和严格为 `n`。"""
    n, b = max(0, int(n)), max(1, int(b))
    q, r = divmod(n, b)
    return [q + 1 if i < r else q for i in range(b)]


def _resume_loss_fields(n: int, w: int, b_count: int, bs: int) -> dict:
    if not n:
        return {"loss_share": 0.0, "loss_share_worst": 0.0, "loss_share_single_batch": 0.0}
    worst = round(min(n, min(w, b_count) * bs) / n, 6)
    return {"loss_share": worst, "loss_share_worst": worst,
            "loss_share_single_batch": round(bs / n, 6)}


def resume_der_from_sizes(sizes: list, width: int, der_prev: dict) -> dict:
    """按断点所属轮的原批大小列表构造恢复轮 `der`（保持成本出处与估计标记）。"""
    sizes = [int(s) for s in sizes if int(s) > 0]
    n = sum(sizes)
    b_count = len(sizes)
    w = max(1, int(width))
    bs = max(sizes) if sizes else 0
    waves = -(-b_count // w) if b_count else 0
    c = float(der_prev.get("cold_start_s") or 0.0)
    u = float(der_prev.get("unit_s") or 0.0)
    out = dict(der_prev)
    out.update({
        "n": n, "workers": w, "batches": b_count, "batch_size": bs,
        "waves": waves, "ideal_work_s": round(u * n / w, 4),
        "startup_overhead_s": round(max(0, waves - 1) * c, 4),
        "min_batch_work_over_c": round((n // max(1, b_count)) * u / max(c, 1e-9), 4) if c else 0.0,
        "batch_sizes_plan": sizes,
        "resumed_checkpoint_plan": True,
        "fit_status_note": "resumed checkpoint: reuse prior round's batch partition so completed legs skip by exact unit set",
    })
    out.update(_resume_loss_fields(n, w, b_count, bs))
    return out


def bs1_respects_boundary(n: int, width: int, u: float, c: float, bs: int, der: dict) -> bool:
    """§SPEC-058③：批大小为 1 只出现在 `n <= width` 或 `u >= c`。"""
    if int(bs) != 1:
        return True
    return int(n) <= int(width) or float(u) >= float(c)


def overhead_bound_ok(der: dict, *, ratio_r: float) -> bool:
    """§SPEC-057② + §SPEC-058①：`startup_overhead_s` ≤ 上限且 R≥1e4 时占比 ≤1%。"""
    ov = float(der.get("startup_overhead_s") or 0.0)
    budget = float(der.get("startup_budget_s") or 0.0)
    if ov > budget + 1e-6:
        return False
    ideal = float(der.get("ideal_work_s") or 0.0)
    if ratio_r >= 10000.0 and ideal > 0 and ov / ideal > 0.01 + 1e-9:
        return False
    return True


def batch_work_floor_ok(der: dict, *, ratio_r: float, u: float, c: float) -> bool:
    """§SPEC-058②：比值 R = ideal/c ≥ 1e6 时，最小批有效工作时间 ≥ 900 倍冷启动。"""
    min_units = int(der.get("n") or 0) // max(1, int(der.get("batches") or 1))
    disclosed = der.get("min_batch_work_over_c")
    computed = round((min_units * float(u)) / max(float(c), 1e-9), 4)
    if disclosed is None or abs(float(disclosed) - computed) > 1e-3:
        return False
    if ratio_r >= 1000000.0 and min_units * float(u) < 900.0 * float(c) * (1 - 1e-9):
        return False
    return True


def first_run_sample_groups(n: int, width: int) -> list[tuple[int, int]]:
    """首轮拟合样本组：``[(m1, 2), (m2, 2)]`` 两组批大小 ``m2 = 2*m1``（差 ≥2 倍）、
    每组恰 2 批（满足 evaluate_fit_quality 每组 ≥2 样本）。

    总量不足以容纳两组各 2 批（``n < 6``）时返回空列表，由调用方走小总量回退并
    如实标注原因。
    """
    n = int(n)
    if n < 6:
        return []
    m1 = max(1, n // 8)
    m2 = 2 * m1
    if 2 * m1 + 2 * m2 > n:
        m1 = max(1, n // 6)
        m2 = 2 * m1
    return [(m1, 2), (m2, 2)]


def first_run_batch_sizes(n: int, width: int) -> list[int]:
    """按首轮两组样本组给出具体各批批大小列表（前组批大小 m1、后组批大小 m2，
    尾差作为单独补齐批附后；全部批大小之和恰为 ``n``，无遗漏无重复）。"""
    groups = first_run_sample_groups(n, width)
    if not groups:
        return []
    sizes = []
    used = 0
    for m, cnt in groups:
        take = int(cnt)
        sizes.extend([int(m)] * take)
        used += int(m) * take
    rem = int(n) - used
    if rem > 0:
        sizes.append(rem)
    return sizes
