"""attrmap —— 归属地图共享功能域（SEE-1771 r5：独立于 mutation 与
measurement 的地图域）。

对外公开核心接口：`map_contract.status`（只读）、`map_contract.view`、
`map_contract.refresh`（准备阶段维护动作）与 map_source 的查询面
（load_map / arms_valid / current_report_recipe_hash 等）。map_plan 等
内部子模块不对其他域暴露。续新编排经 measurement 的测量执行公开接口
（run_measurement / run_attribution_increment）驱动测量腿。
"""
try:
    import grammar_override  # noqa: F401 — 包导入即安装运行时语法覆盖层
except ImportError:  # pragma: no cover — gdtoolkit 缺席时 CLI 照常启动
    pass
