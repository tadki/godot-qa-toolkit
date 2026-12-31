"""SEE-1831② 零行为拆分：变异计划的基线准备——核心接缝 `_x`、共享基线确保、farm 槽位预备、基线 glob 解析与预跑（`_precompute_baselines`）。自 planning.py 物理迁出，逻辑逐语句不变；`_x` 经 planning.py 再导出保持 executor_impl/planner 的接缝导入路径。"""

from __future__ import annotations

from godot_qa_toolkit.stagetiming import StageClock

import shutil

import sys

def _x(name: str):
    """运行时经 executor 模块命名空间解析共享 helper（patch seam 保持）。"""
    import godot_qa_toolkit.mutation.executor as _e

    return getattr(_e, name)


def _ensure_shared_baseline(project_root: str, glob: str | None, jobs: int,
                            timeout_s: int, baselines: dict) -> dict | None:
    """SEE-1581：显式全脸审计面（`--select full`、无 scoped glob）也需要父层共享 baseline 快照，
    否则每文件退单 worker 串行、per-mutant 分片并行丢失（一次全脸 baseline 换取 N 路分片）。
    SEE-1795：map 源父层（无 --tests）按 None 键合成共享快照（键约定「scoped glob / None=全量面」），
    行级/fn 选面 per-file glob 取不到 → 补查 None 键（对齐 _synthesized_map_baseline 键回退；只读不冷跑）。"""
    baseline = baselines.get(glob) or baselines.get(None)
    if baseline is None and glob is None and jobs > 1:
        baseline = _x("_run_baseline_snapshot")(project_root, None,
                                                timeout_s)
        if baseline and baseline.get("rc") == 0:
            baselines[None] = baseline
        else:
            baseline = None
    return baseline


def _prepare_baseline_root(project_root: str, knob_state: dict | None,
                           clock: StageClock,
                           globs: dict) -> tuple[str, object, tuple | None]:
    """baseline 执行根制备（§SPEC-210 farm 槽 opt-in / §SPEC-507 §4 双绑定）。

    制备段整体计入 clock 的 "baseline" stage。返回 (farm_root, farm_slot,
    veto)：veto 非 None 时为 (baselines, failures) 终态——真实仓重签证后
    仍漂移，baselines 收缴为 0（MUST_REBUILD 纪律），调用方直接返回。
    """
    farm_root, farm_slot = project_root, None
    with clock.stage("baseline"):
        if knob_state is not None and _x(
                "baseline_in_farm_requested")():
            farm_root, farm_slot = _provision_farm_slot(
                project_root, knob_state)
        else:
            # §SPEC-507 §4：真实仓 baseline 前双绑定（缺证 = 守卫不激活，
            # 如实披露；失配 → MUST_REBUILD 重签证一次）。
            ok, reason = _x("_guard_baseline")(farm_root, project_root)
            if not ok:
                print(f"mutation: real-repo baseline drift ({reason}) — "
                      f"reissuing prewarm proof before baseline",
                      file=sys.stderr)
                from godot_qa_toolkit.gutexec import _prewarm as prewarm_proof
                prewarm_proof.reissue_after_drift(project_root)
                ok, reason = _x("_guard_baseline")(farm_root, project_root)
                if not ok:
                    print(f"mutation: real-repo proof still drifted "
                          f"({reason}) — baselines withheld (count=0)",
                          file=sys.stderr)
                    return farm_root, farm_slot, ({},
                                                  {g: f"prewarm proof drift "
                                                      f"persists: {reason}"
                                                   for g in set(globs.values())
                                                   if g is not None})
    return farm_root, farm_slot, None


def _provision_farm_slot(project_root: str,
                         knob_state: dict) -> tuple[str, object]:
    """§SPEC-210 opt-in farm 槽制备 + §SPEC-507 §4 执行根双绑定。

    复制后、任何 baseline 启动前重算 input+output 双摘要；失配废弃重建
    一次（MUST_REBUILD），仍失配退回真实仓；制备失败同样退回真实仓
    （D5 权威不动，降级 stderr 告警）。返回 (farm_root, farm_slot)。
    """
    from godot_qa_toolkit.mutation.shadow import SlotProvisionError, create_slot

    try:
        root, _prov = create_slot(project_root, "linux")
        farm_root, farm_slot = str(root), root
        ok, reason = _x("_guard_baseline")(farm_root, project_root)
        if not ok:
            print(f"mutation: baseline-in-farm root drift "
                  f"({reason}) — rebuilding slot once",
                  file=sys.stderr)
            shutil.rmtree(farm_slot, ignore_errors=True)
            root, _prov = create_slot(project_root, "linux")
            farm_root, farm_slot = str(root), root
            ok, reason = _x("_guard_baseline")(farm_root, project_root)
        if not ok:
            print(f"mutation: baseline-in-farm root still "
                  f"drifted ({reason}) — baseline falls back to "
                  f"the real repo", file=sys.stderr)
            return project_root, None
        knob_state["baseline_in_farm"] = True
        return farm_root, farm_slot
    except SlotProvisionError as e:
        knob_state["baseline_in_farm"] = False
        print(f"mutation: baseline-in-farm requested but slot "
              f"provisioning failed ({e}) — baseline runs on the "
              f"real repo (D5 authority unchanged)",
              file=sys.stderr)
        return project_root, None


def _auto_scan_tests_glob(file_path: str, project_root: str,
                          select_mode: str = "full") -> str | None:
    """父层推导 scoped glob（与 worker 侧 run_mutation 内推导同口径）。"""
    from godot_qa_toolkit.mutation.runner import _auto_scan_tests_glob as _runner_scan
    return _runner_scan(file_path, project_root)


def _baseline_globs(files, project_root, tests_glob, clock: StageClock,
                    select_mode: str) -> dict:
    """每文件 baseline 共享 glob 判定（显式相同 / 全量 / 自动扫描推导）；
    单文件选面不可用 → glob=None 跳过预跑——逐文件的 fail-loud/settled
    归属后续 _plan_file_chunks。"""
    from godot_qa_toolkit.mutation.runner import _auto_scan_tests_glob

    globs = {}
    for f in files:
        with clock.stage("test_scan"):
            if tests_glob:
                g = tests_glob
            else:
                # A19：baseline 共享判定使用实际生效 select_mode。
                from godot_qa_toolkit.mutation.truth_select import MutationSelectionError
                try:
                    g = _auto_scan_tests_glob(f, project_root,
                                              select_mode=select_mode,
                                              )
                except MutationSelectionError as e:
                    print(f"baseline pre-run: selection unavailable for "
                          f"{f} ({e}) — skipping shared baseline for this "
                          f"file", file=sys.stderr)
                    g = None
        globs[f] = g
    return globs


def _precompute_baselines(files, project_root, timeout_s, tests_glob,
                          clock: StageClock | None = None,
                          knob_state: dict | None = None,
                          select_mode: str = "full"):
    """并发分派【之前】单进程冷启动 baseline（SPEC-005 锚点）。

    复用条件（SPEC-008）：同一 tests_glob 跨文件共享一份；代码状态 =
    目标文件此刻都是仓库原始态，快照不落盘，禁止跨 mtime 复用。

    §SPEC-203（opt-in）：GQT_MUTATION_BASELINE_IN_FARM 置位时 baseline 在
    ext4 影子槽副本内实测——缺省与制备失败都落在真实仓（D5 权威不动）。
    返回 (baselines, failures)：failures 只含**尝试过且失败**的 glob →
    原因摘要；glob=None（全量面未预跑）不在其中。
    """
    clock = clock or StageClock()
    globs = _baseline_globs(files, project_root, tests_glob, clock,
                            select_mode)
    baselines: dict = {}
    failures: dict[str, str] = {}
    farm_slot = None
    try:
        # §SPEC-210 MED-1：stage 粒度单计——制备段与逐 glob 快照段各自成
        # 一段；制备开销（opt-in 时）仍计入 baseline 阶段总额，占比归因
        # 口径不变。
        farm_root, farm_slot, veto = _x("_prepare_baseline_root")(
            project_root, knob_state, clock, globs)
        if veto is not None:
            return veto
        for g in set(globs.values()):
            if g is None:
                continue
            with clock.stage("baseline"):
                baseline = _x("_run_baseline_snapshot")(farm_root, g,
                                                        timeout_s)
            if baseline and baseline.get("rc") == 0:
                baselines[g] = baseline
            else:
                failures[g] = _x("_BASELINE_FAILURE_REASONS").pop(
                    _x("_baseline_key")(farm_root, g),
                    "no baseline snapshot returned")
    finally:
        if farm_slot is not None:
            shutil.rmtree(farm_slot, ignore_errors=True)
    return baselines, failures
