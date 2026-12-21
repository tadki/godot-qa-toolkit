"""建图测量腿单点（SEE-1771 §SPEC-001）：mutation 包内唯一允许触发
`measurement.orchestrator.run_measurement` 的模块。

对外入口在 `map_contract.measure_map_doc`（具名正门）；本模块只承载
实现体。truth_select 的全量建图（`_ensure_generate`）与旧 schema 重建
（`_regenerate`）两条路径都经正门触达本模块——mutation 侧不再有直调
run_measurement 的绕路（lint `map_trigger_offenders` 守卫）。
"""

from __future__ import annotations


def measure_map_doc(root: str, targets: "list[str]", recipe: dict, *,
                    attribution_out: str,
                    timeout_s: "int | None" = None,
                    intolerant_config: "dict | None" = None,
                    renew_deadline: "float | None" = None,
                    renew_budget_s: "int | float | None" = None,
                    renew_budget_source: str = "",
                    shard_width: int = 6, gherkin_shards: int = 4) -> dict:
    """跑一次 `measure run --test-attribution` 形态的测量腿（原子写由
    调用方的唯一 tmp + os.replace 承担，本函数只落 attribution_out）。

    §SPEC-010（工作项 G-R9）：建图腿诊断吸收随本入口同点执行——
    run_measurement 返回后立即并入 mutation 桶（truth_select 两处原
    调用点的顺序保持不变）。timeout_s=None 时不传 timeout_s 形参
    （与改前缺席逐值一致，编排侧默认不生效）。"""
    from ..measurement.orchestrator import run_measurement
    from ..gutexec.diagnostics_ledger import merge_scope
    from ..mutation.runner import note_shadowio_leg_diagnostics
    result = run_measurement(
        root, targets, recipe, test_attribution=True,
        attribution_out=attribution_out,
        intolerant_config=intolerant_config,
        renew_deadline=renew_deadline, renew_budget_s=renew_budget_s,
        renew_budget_source=renew_budget_source,
        shard_width=shard_width, gherkin_shards=gherkin_shards,
        **({"timeout_s": int(timeout_s)}
           if timeout_s is not None else {}))
    merge_scope("measurement", "mutation")
    return result
