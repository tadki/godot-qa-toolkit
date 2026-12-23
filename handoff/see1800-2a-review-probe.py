"""SEE-1800 Code 2A 复核取证探针（仓库外：python3 -I -B <脚本> <检出根>）。

只调公开入口与纯函数、临时预算目录；不起子进程、不分配大内存；退出码恒 0。
"""
import os
import shutil
import sys
import tempfile
from pathlib import Path

REPO = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(REPO / "src"))

from godot_qa_toolkit.gutexec import perf  # noqa: E402
from godot_qa_toolkit.mutation import executor, perf_gate  # noqa: E402


def main():
    tmp = tempfile.mkdtemp(prefix="perf-2a-review-")
    old_env = os.environ.get("GQT_PERF_BUDGET_DIR")
    old_snap = perf.sample_snapshot
    os.environ["GQT_PERF_BUDGET_DIR"] = tmp
    tight = {"sampled_at": 1.0, "mem_total_mib": 19611,
             "mem_available_mib": 13000, "cgroup_mem_max_mib": None,
             "cgroup_headroom_mib": None, "load1": 0.0, "load5": 0.0,
             "cores": 16}
    try:
        print("=== P1：jobs_cap / default_jobs 在受限快照（16 核）下 ===")
        perf.sample_snapshot = lambda: dict(tight)
        perf.reset_snapshot_cache()
        mem_fit, cpu_fit = perf.mutation_cap_fits(tight)
        print(f"  动态 D = min(mem_fit={mem_fit}, cpu_fit={cpu_fit}) = {min(mem_fit, cpu_fit)}")
        print(f"  executor.jobs_cap() = {executor.jobs_cap()}；"
              f"default_jobs(None) = {executor.default_jobs(None)}")
        os.environ["GQT_MUTATION_JOBS_CAP"] = "999"
        perf.reset_snapshot_cache()
        print(f"  env GQT_MUTATION_JOBS_CAP=999 时：jobs_cap() = {executor.jobs_cap()}，"
              f"default_jobs(99) = {executor.default_jobs(99)}")

        print("\n=== P2：显式 --jobs 999 被钳到 6（充足快照）时 plan.effective ===")
        os.environ.pop("GQT_MUTATION_JOBS_CAP", None)
        ample = dict(tight, mem_total_mib=262144, mem_available_mib=240000)
        perf.sample_snapshot = lambda: dict(ample)
        perf.reset_snapshot_cache()
        capped = executor.default_jobs(999)
        print(f"  default_jobs(999) = {capped}")
        plan = perf_gate.pool_plan(capped, timeout_s=60, project_root="/repo/p")
        eff_before = dict(plan["effective"])
        print(f"  pool_plan({capped}) 的 effective = {eff_before}")
        block = perf_gate.disclosure_block(plan)
        env = {"results": [{"summary": {"jobs_limit_reason": "jobs_cap"}}]}
        perf_gate.attach_gate_disclosure(env, block, env_cap=None,
                                         fits=(10, 6), dynamic_bound=False)
        print(f"  显式模式 summary.perf.plan.effective = "
              f"{block['plan']['effective']}")
        print(f"  显式模式 summary 旧键 = {env['results'][0]['summary']}")
        print("\n=== P3：默认模式（jobs=None）动态压小时 ===")
        perf.sample_snapshot = lambda: dict(tight)
        perf.reset_snapshot_cache()
        jobs_d = executor.default_jobs(None)
        p2 = perf_gate.pool_plan(jobs_d, timeout_s=60, project_root="/repo/p")
        b2 = perf_gate.disclosure_block(p2)
        env2 = {"results": [{"summary": {}}]}
        perf_gate.attach_gate_disclosure(env2, b2, env_cap=None,
                                         fits=perf.mutation_cap_fits(tight),
                                         dynamic_bound=True)
        print(f"  默认模式 summary.perf.plan.effective = "
              f"{b2['plan']['effective']}；jobs_limit_reason 在旧键吗 = "
              f"{'jobs_limit_reason' in env2['results'][0]['summary']}")
        print("\n=== P4：--jobs 1 使用的计价档（preview 只读）===")
        print(f"  P3 披露块退出后账本承诺 MiB = {perf.peek_committed_or_zeros()['mem_mib']}")
        print(f"  pool_plan(1) entry={perf_gate.pool_plan(1, timeout_s=60, project_root='/repo/p', dry_run=True)['entry']}"
              f"（池档单价 5376）；serial_plan() entry={perf_gate.serial_plan(timeout_s=60, project_root='/repo/p', dry_run=True)['entry']}"
              f"（串行档单价 2688）")
    finally:
        perf.sample_snapshot = old_snap
        perf.reset_snapshot_cache()
        os.environ.pop("GQT_MUTATION_JOBS_CAP", None)
        if old_env is None:
            os.environ.pop("GQT_PERF_BUDGET_DIR", None)
        else:
            os.environ["GQT_PERF_BUDGET_DIR"] = old_env
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
