"""SEE-1773 A5（§SPEC-001）：GUT 诊断累积面的单一持有者（按域分桶）。

历史形态是三域各持一套模块级 ``LEDGER``（gherkin/mutate_runner、
mutation/runner_support、measurement/shadowio），跨域靠手写吸收协议
（遍历对方条目、not-in 并入、清空对方，SEE-1768 A5）。本模块把累积面
上收为唯一持有者：真身 ``_LEDGERS`` 按**域分桶**（``mutation`` /
``measurement`` / ``gherkin``），三域经 :func:`record` / :func:`snapshot`
/ :func:`take` / :func:`clear`（显式 scope 参数）读写，吸收语义单源化
于 :func:`merge_scope`。

分桶原因（SEE-1773 返修2）：基线的清空语义是 per-面——mutation run
入口只清 mutation 面、measurement run 入口只清 measurement 面、gherkin
mutate 入口只清 gherkin 面；首版单账本把清空统一成全量，prepare 腿的
诊断在 mutation run 入口被抹掉（G-R10/G-R12 失败出口披露条目比基线
少）。分桶保持「一个持有者模块 + 显式接口」的结构化收益，同时各出口
披露与基线逐路径一致。

接口约定：

- :func:`record` — 条目级去重并入指定域桶（``{source, level, text,
  script?}`` 条目形，dict 等值去重单源）。
- :func:`snapshot` — 指定域桶的条目副本（投影/出口取走不清——G-R8 出口
  留存语义）。
- :func:`take` — 取走指定域桶全部条目并清空（落键后清/传输语义单源）。
- :func:`clear` — 指定域桶从零（run 入口，G-R6 当次从零）。
- :func:`merge_scope` — 把来源域桶并入目标域桶并清空来源（G-R9 吸收
  语义单源，防重复计入）。
- :func:`take_merged` — 按给定顺序取走多个域桶的**去重并集**并清空各桶
  （首桶条目在前、跨桶 not-in 去重保留首现）——G-R12 失败出口的基线
  语义单源；调用点不得自行拼接。

三域原模块级名字保留为**退役兼容别名**（绑定各自域桶的 list 对象，
只增不改真身重绑），承载既有测试的直接操作面（append/clear/等值断言）
与 L9 lint 的形态矩阵；新代码一律走本模块接口。

所有权与读写者（lint E3 的登记事实）：

- 持有者：本模块 ``_LEDGERS``（唯一真身，按域分桶）。
- ``mutation`` 桶：写者 runner_support 冷壳/常驻腿（note_shell/note_leg）、
  executor_impl 并行传输回灌；读者 run_lifecycle run 投影（不清）；清空
  run_lifecycle.reset_run_state（G-R6）；取 merging 传输（G-R2）与
  cli_mutation G-R12 出口（经 take_merged 去重并集）。
- ``measurement`` 桶：写者 shadowio 建图/量测腿；读者 orchestrator 出口
  （G-R8 不清）；清空 orchestrator/map-update 入口（G-R1）；取各命令
  落键点与 cli_mutation G-R10/G-R12 出口；被 note_shadowio 吸收点
  merge_scope 并入 mutation 桶（G-R9）。
- ``gherkin`` 桶：写者 mutate_runner drain/冷轮；落键后取
  （_land_mutate_diagnostics）；清空 run_mutate 入口。
"""

from __future__ import annotations

__all__ = ["record", "snapshot", "take", "clear", "merge_scope",
           "take_merged", "ledger_list", "LEDGERS"]

# 唯一真身（条目形 {source, level, text, script?}，见 gutexec/parse.py
# 的 _gut_diag 单源）。各桶只经本模块函数就地修改，永不重绑——退役
# 兼容别名依赖对象身份恒定。
SCOPES = ("mutation", "measurement", "gherkin")
_LEDGERS: "dict[str, list[dict]]" = {s: [] for s in SCOPES}

# 公开只读形态（退役兼容别名导入用；不要对它重新赋值）。
LEDGERS = _LEDGERS


def ledger_list(scope: str) -> "list[dict]":
    """指定域桶的 list 真身（退役兼容别名绑定用）。"""
    return _LEDGERS[scope]


def record(entries, scope: str) -> None:
    """条目级去重并入指定域桶（空/None 零操作）。"""
    bucket = _LEDGERS[scope]
    for d in entries or []:
        if d not in bucket:
            bucket.append(d)


def snapshot(scope: str) -> "list[dict]":
    """指定域桶的条目副本（投影/出口取走不清——G-R8 出口留存语义）。"""
    return list(_LEDGERS[scope])


def take(scope: str) -> "list[dict]":
    """取走指定域桶全部条目并清空（落键后清/传输语义单源）。"""
    bucket = _LEDGERS[scope]
    out = list(bucket)
    bucket.clear()
    return out


def clear(scope: str) -> None:
    """指定域桶从零（run 入口，G-R6 当次从零）。"""
    _LEDGERS[scope].clear()


def take_merged(*scopes: str) -> "list[dict]":
    """按给定顺序取走多个域桶的**去重并集**并清空各桶——跨桶条目级
    去重（保留首现），首桶条目在前。G-R12 失败出口的基线语义单源
    （基线先取 measurement 面、再把 mutation 面中尚未出现的条目追加）；
    调用点不得自行拼接（同条诊断同时落在两个桶时会重复，SEE-1773
    返修 R2-1）。"""
    out: "list[dict]" = []
    for scope in scopes:
        for d in _LEDGERS[scope]:
            if d not in out:
                out.append(d)
        _LEDGERS[scope].clear()
    return out


def merge_scope(src: str, dst: str) -> None:
    """把来源域桶并入目标域桶（条目级去重）并清空来源桶——G-R9 吸收
    语义单源（跨域手写吸收协议的持有者内化）。"""
    record(_LEDGERS[src], dst)
    _LEDGERS[src].clear()
