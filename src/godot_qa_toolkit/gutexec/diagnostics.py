"""诊断透传的公用入口（SEE-1728 工作项 G，§SPEC-009）。

解析（``parse.extract_gut_diagnostics``，全库唯一解析定义）与「按通道
形态取输出」（分离的 stdout/stderr 两路 vs 合流腿日志——引擎块从 stdout
提取）在此合成**一个**稳定入口 ``gut_diagnostics()``。凡执行 GUT 测试并
拿到引擎输出的路径（``gut run`` 冷/常驻、建图与量测腿、变异冷腿/常驻腿/
冷直驱、Gherkin run/mutate）一律经本入口取条目；条目同形
``{source, level, text, script?}``，落到哪个输出键由各命令的契约定，
判定、退出码与 verdict 一律不消费本入口的结果（只披露）。

调用纪律：调用方经**模块属性**访问（``diagnostics.gut_diagnostics(...)``）
——不许 from-import 直绑函数名，否则「在公用入口上改一处、全部调用点同时
生效」的参数化验证（monkeypatch 本模块属性）会失效。
"""

from __future__ import annotations

from .parse import extract_gut_diagnostics

__all__ = ["gut_diagnostics"]


def gut_diagnostics(stdout: str, stderr: str = "", *,
                    merged_output: bool = False) -> "list[dict]":
    """引擎输出的 error 级诊断条目（公用入口，G-1 单点）。

    - ``merged_output=False``（缺省）：分离两路输出——引擎错误块只从
      ``stderr`` 取（冷通道 / 建图腿 / 变异冷腿 / Gherkin 的
      capture_output 形态）；
    - ``merged_output=True``：合流腿日志（常驻 worker 的 stdout+stderr
      合流面，``stderr`` 恒空）——引擎块从 ``stdout`` 提取，条目集合与
      分离形态一致。
    """
    return extract_gut_diagnostics(stdout, stderr,
                                   engine_blocks_from_stdout=merged_output)
