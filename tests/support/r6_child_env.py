"""C3-R6 子进程 env 适配器（纯移动自 test_c3r6_fakekill_see1631）。"""

from __future__ import annotations

from pathlib import Path


_MODULE_ENV_KEYS = {
    "GQT_MEASUREMENT_GHERKIN_DISABLED": "1",
    "GQT_MUTATION_BASELINE_SOURCE": "map",
    "GQT_ATTRIBUTION_MAP_MODE": "auto",
    # 本模块契约 = 项目默认路径 auto map；子进程只带显式声明的键、
    # 不继承进程内 GQT_*（C3-R9 退回4：产品侧写点已改为操作结束恢复，
    # 此置空保留为默认路径语义的显式哨兵，不再针对产品泄漏）。
    "GQT_ATTRIBUTION_MAP": "",
}


def _child_env(base: "dict[str, str]", home: Path,
               godot_bin: "str | None" = None) -> dict:
    """C3-R8 退回3：子进程 env 只带本模块需要的 GQT_* 键。进程内产品
    调用会把 GQT_* 开关写进 os.environ 不恢复（同批先跑的测试泄漏
    FAIL_ON_RED 等开关），继承会让本模块结果依赖
    批内顺序。godot 二进制由调用方以已解析路径显式注入（标准隔离环境
    PATH 无 godot，需 GQT_GODOT_BIN 指向真引擎）。
    SEE-1705 §SPEC-004：G6 门开关（GQT_G6_LEDGER）在场时显式放行——
    子进程 CLI 的统一层拉起也要落账；开关不在时 env 零变化。"""
    env = {k: v for k, v in base.items() if not k.startswith("GQT_")}
    if base.get("GQT_G6_LEDGER"):
        env["GQT_G6_LEDGER"] = base["GQT_G6_LEDGER"]
    if base.get("GQT_PERF_BUDGET_DIR"):
        env["GQT_PERF_BUDGET_DIR"] = base["GQT_PERF_BUDGET_DIR"]
    env.update({"HOME": str(home), "XDG_DATA_HOME": str(home / ".xdg"),
                "TMPDIR": str(home), "PYTHONPATH": "src"})
    env.update(_MODULE_ENV_KEYS)
    if godot_bin:
        env["GQT_GODOT_BIN"] = str(godot_bin)
    return env
