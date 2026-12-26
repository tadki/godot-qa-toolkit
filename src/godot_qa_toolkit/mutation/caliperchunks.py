"""SEE-1726 §SPEC-004 — 多位点 `--lines` 卡尺的并行分片面（纯计算）。

父层在差分（`plan_diff` + killer-cert/5）之后把 **retry 位点** 均分成片：
保序、零重叠（每位点恰被一个 worker 执行），片数 = min(有效 jobs, 位点数)。
差分复用条目不经本模块（由父层收尾 `_inject_diff_results` 单点注入）。

调度披露口径（summary）：
- `jobs` = 真实有效并发 = min(生效 jobs, 片数)；
- `chunk_slices` = 片数（可超过 worker 数，多出的片排队）；
- 显式 `requested_jobs` 高于生效值时才落 `requested_jobs` 与
  `jobs_limit_reason`：cap 钳制 = `jobs_cap`，位点数钳制 = `mutation_sites`。
"""

from __future__ import annotations


def chunk_ids(ids: list[str], jobs: "int | None") -> list[list[str]]:
    """retry 位点 → 保序均分片；jobs 缺省/≤1/空清单 = 单片（串行面）。"""
    ids = list(ids or [])
    if not ids or not jobs or jobs <= 1:
        return [ids] if ids else []
    n = min(int(jobs), len(ids))
    base, rem = divmod(len(ids), n)
    out: list[list[str]] = []
    start = 0
    for i in range(n):
        take = base + (1 if i < rem else 0)
        out.append(ids[start:start + take])
        start += take
    return out


def effective_jobs(jobs: "int | None") -> int:
    """卡尺生效 jobs（与默认 mutation 编排同一钳制口径：caps 见 executor）。"""
    from godot_qa_toolkit.mutation.executor import effective_jobs as _exec_effective

    return _exec_effective(jobs)


def scheduling_disclosure(n_sites: int, requested_jobs: "int | None",
                          jobs: "int | None") -> dict:
    """并行卡尺的调度披露片（空片 = 未请求并发，零键增量）。

    单点/`--jobs 1`/未显式请求 → `jobs`=1 且不落 requested 键（`--jobs 1`
    即请求本身）；显式请求 > 生效值 → requested_jobs + 具名 reason。"""
    eff = effective_jobs(jobs)
    slices = 1 if n_sites <= 1 else max(1, min(eff, n_sites))
    out: dict = {}
    if requested_jobs is not None and requested_jobs > 1:
        out["jobs"] = 1 if n_sites <= 1 else min(eff, n_sites)
        out["requested_jobs"] = int(requested_jobs)
        if n_sites <= 1:
            out["jobs_limit_reason"] = "mutation_sites"
        elif eff < requested_jobs:
            out["jobs_limit_reason"] = "jobs_cap"
        elif slices < eff:
            out["jobs_limit_reason"] = "mutation_sites"
    if slices > 1:
        out["chunk_slices"] = slices
    return out


def parallel_eligible(*, select_lines, select_ids, retry_ids, jobs: "int | None",
                      n_retry: int) -> bool:
    """并行卡尺触发判据：多位点 `--lines` + 显式 `--jobs > 1`。

    单点 `--mutation` 恒单任务；`--jobs 1` / 未请求并发 = 既有串行面；
    顶层已分片（retry_ids 注入腿）不得再次切分。"""
    return (select_lines is not None and select_ids is None
            and retry_ids is None and jobs is not None and int(jobs) > 1
            and n_retry > 1)
