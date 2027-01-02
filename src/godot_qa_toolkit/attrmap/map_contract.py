"""SEE-1631 §SPEC-032（D1 定案）：map 模块的使用契约——对外只有两个
维护动作 `status`（只读）与 `refresh`（prepare 专用）；B08-3a 起两者
均薄委托账本统一接口（status → `ledger_entry.freshness_state`；
refresh → `ledger_entry.refresh_ledger` 原生闭环），`view` 薄委托
`map_read.view` 的账本后端 `MapView`。

- `status`：薄委托函数（见函数体）；`view`：再导出（唯一实现在 map_read）。
- `refresh`：prepare 专用——并行度/预算解析与 perf 登记披露在本门面，
  执行本体是原生闭环；异常契约见 `refresh` docstring。
- 纯解析函数（`resolve_global_godot_slots`/`resolve_map_shard_width`/
  `resolve_map_gherkin_shards`/`resolve_renew_budget_s`）与
  `prepare_map_for_baseline` 薄适配器原位保留（原生闭环与外部模块仍在
  消费；check_see1654 s7 结构钉要求其薄委托 `refresh`）。
- `line_to_features`/`select_tests` 薄委托统一选测/行查询单源。
"""

from __future__ import annotations

from pathlib import Path

from godot_qa_toolkit.map_error_types import MapContractError
from godot_qa_toolkit.map_error_types import BaselineSourceError  # noqa: F401 — prepare_map_for_baseline 兼容出口
# P3c（r2.5）：status 全文与计划构建迁 `map_status`（只读层）——本门面
# B08-3a：`status` 薄委托只读层 `map_status.status`（唯一实现）。
# P3d（r2.6）：只读视图入口迁 `map_read`（coverage/mutation/risk 等只读
# 消费方改走 map_read.view）；MapView 过渡子类撤销——map_source 已退出
# 跨域环，`map_view→map_source` 计划边落图、tests_for/gherkin_gate 并入
# 基类，本门面只再导出单一 MapView 类（`map_contract.MapView is
# map_view.MapView`）。
from godot_qa_toolkit.attrmap.map_read import view  # noqa: F401 — 公共门面再导出（唯一实现在 map_read，P3d r2.6）
from godot_qa_toolkit.map_facts import ATTRIBUTION_SCHEMA  # noqa: F401 — schema 词汇再导出（唯一定义 map_facts，SEE-1771 H2）
# SEE-1805 D11：`line_to_features` 再导出；`select_tests` 按 C1 改为薄委托函数
# 指向 `ledger_select` 统一选测单源（与其它门面同一实现）。
from godot_qa_toolkit.attrmap.ledger_query import line_to_features  # noqa: F401


def select_tests(project_root: str, changed_files=None, *,
                 include_declared=True, include_static=True,
                 env_subkey_provider=None) -> dict:
    """选测接口公共门面薄委托（唯一实现 `ledger_select.select_tests`）。"""
    from godot_qa_toolkit.attrmap import ledger_select as _impl

    return _impl.select_tests(
        project_root, changed_files,
        include_declared=include_declared,
        include_static=include_static,
        env_subkey_provider=env_subkey_provider)


# B08-3a：旧阶梯已删——`refresh` 薄委托原生闭环，旧注释链随之清理。


ENV_MAP_RENEW_BUDGET_S = "GQT_MAP_RENEW_BUDGET_S"
_RENEW_BUDGET_FLOOR_S = 60
_RENEW_BUDGET_SCALE = 4


ENV_MAP_SHARD_WIDTH = "GQT_MAP_SHARD_WIDTH"
ENV_MAP_GHERKIN_SHARDS = "GQT_MAP_GHERKIN_SHARDS"
# 缺省与 orchestrator 既有默认同值（measurement/orchestrator.py 的
# shard_width=6 / gherkin_shards=4）——不传任何开关时行为与旧版一致。
_DEFAULT_MAP_SHARD_WIDTH = 6
_DEFAULT_MAP_GHERKIN_SHARDS = 4


def _resolve_map_parallel(explicit: "int | str | None", env_name: str,
                          field: str, default: int) -> "tuple[int, str]":
    """并行度单源解析：显式参数 > 显式 env > 代码缺省，来源随值披露
    （口径与 ``resolve_renew_budget_s`` 一致）。非法显式参数具名失败
    （MapContractError，含字段名与原值）；非法 env 忽略并回退下一级、
    来源串披露非法原值与回退去向（不静默吞掉）。值 1 = 串行。"""
    if explicit is not None:
        try:
            value = int(explicit)
        except (TypeError, ValueError):
            value = -1
        if isinstance(explicit, bool) or value < 1:
            raise MapContractError(
                f"invalid {field}: {explicit!r} — must be an integer "
                f">= 1 (1 = sequential)")
        return value, f"parameter {field}={value}"
    import os as _os

    raw = _os.environ.get(env_name, "").strip()
    if raw:
        try:
            value = int(raw)
        except ValueError:
            value = -1
        if value >= 1:
            return value, f"explicit env {env_name}={raw}"
        return default, (f"explicit env {env_name}={raw} invalid, "
                         f"fallback to default: {default}")
    return default, f"default: {default}"


from godot_qa_toolkit.attrmap.map_status import status  # noqa: F401 — 公共门面再导出（唯一实现在 map_status；薄门面无分支）
from godot_qa_toolkit.attrmap.map_view import MapView  # noqa: F401 — 公共门面再导出（与 map_view.MapView 同一类对象）


def resolve_global_godot_slots() -> "tuple[int, str]":
    """全局 Godot 槽容量 (值, 来源)：env ``GQT_GLOBAL_GODOT_SLOTS`` 优先、
    缺省 ``max(2, cpu//2)``——与 ``gutexec.engine.slot_capacity`` 同值同
    口径（容量计算单源在引擎侧，此处只做来源披露，不改既有闸语义）。两
    道闸独立叠加：分片宽是「想开几路」，槽是「跨进程最多几路」，实际
    并行 = 两者钳制后的较小面（SEE-1753 更正：闸已先行存在，新开关不
    取代它、只在其上补正式参数与披露）。"""
    import os as _os

    from godot_qa_toolkit.gutexec.engine import ENV_GLOBAL_SLOTS, slot_capacity

    raw = _os.environ.get(ENV_GLOBAL_SLOTS, "").strip()
    value = slot_capacity()
    if raw:
        try:
            parsed = int(raw)
        except ValueError:
            parsed = -1
        if parsed > 0:
            return value, f"explicit env {ENV_GLOBAL_SLOTS}={raw}"
        return value, (f"explicit env {ENV_GLOBAL_SLOTS}={raw} invalid, "
                       f"fallback to default: max(2, cpu//2)={value}")
    return value, f"default: max(2, cpu//2)={value}"


def resolve_map_shard_width(explicit=None) -> "tuple[int, str]":
    """GUT 臂分片数 (值, 来源)：参数 > ``GQT_MAP_SHARD_WIDTH`` > 6。

    ``explicit`` 可为 ``int``、``str`` 或 ``None``（CLI 入口按 ``str`` 传入）。"""
    return _resolve_map_parallel(explicit, ENV_MAP_SHARD_WIDTH,
                                 "shard_width", _DEFAULT_MAP_SHARD_WIDTH)


def resolve_map_gherkin_shards(explicit=None) -> "tuple[int, str]":
    """gherkin 臂分片数 (值, 来源)：参数 > ``GQT_MAP_GHERKIN_SHARDS`` > 4。

    ``explicit`` 可为 ``int``、``str`` 或 ``None``（CLI 入口按 ``str`` 传入）。"""
    return _resolve_map_parallel(explicit, ENV_MAP_GHERKIN_SHARDS,
                                 "gherkin_shards",
                                 _DEFAULT_MAP_GHERKIN_SHARDS)


def resolve_renew_budget_s(timeout_s: "int | float",
                           explicit: "int | None" = None) -> "tuple[int, str]":
    """续新总时限 (秒, 来源)：显式参数 > 显式 env > 规模推导
    max(60, 4×腿超时)——D-002 动态值（项目间/同期前后差异大，不写死），
    口径与 ``resolve_arm_timeout`` 的「显式优先、来源披露」一致。"""
    if explicit is not None:
        return int(explicit), f"parameter renew_budget_s={int(explicit)}"
    import os as _os
    raw = _os.environ.get(ENV_MAP_RENEW_BUDGET_S, "").strip()
    if raw:
        try:
            v = int(raw)
            return max(1, v), f"explicit env {ENV_MAP_RENEW_BUDGET_S}={raw}"
        except ValueError:
            pass
    derived = max(_RENEW_BUDGET_FLOOR_S, _RENEW_BUDGET_SCALE * int(timeout_s))
    return derived, (f"derived: max({_RENEW_BUDGET_FLOOR_S}, "
                     f"{_RENEW_BUDGET_SCALE}×timeout_s={int(timeout_s)})")


def prepare_map_for_baseline(project_root: str, files: list[str],
                             timeout_s: int = 600) -> str:
    """§SPEC-021/032：map 源判定基线的 prepare（薄适配器）——阶梯本体
    已收口 `map_contract.refresh`（D1：create/increment/full 决策、锁内
    复检、装填后校验单源）；本适配器只返回可用 map 路径。P3d（r2.6）
    自 verdict_source 迁入本门面——verdict_source 不再回指 refresh
    （其 `_verify_prepared` 经延迟 import 消费，patch 缝不变）。"""
    from godot_qa_toolkit.attrmap.verdict_source import _verify_prepared
    from godot_qa_toolkit.attrmap.map_source import SelectionError as _SelErr

    try:
        refresh(project_root, files, timeout_s=timeout_s)
    except _SelErr as e:
        # F4：装/检阶段的 SelectionError（坏 JSON 等）→ 具名
        # BaselineSourceError（CLI 零 traceback）
        raise BaselineSourceError(str(e)) from e
    # 旧防线保留（与契约装填后校验同向——verify 具名口径沿用）
    return _verify_prepared(project_root, files)


def _capture_face_events(root: str, files: list, doc: "dict | None") -> None:
    """SEE-1726 §SPEC-002：prepare 段登记 tests-face 变更事件（run-local、
    仅进程内；不落盘、不写 resume verdict/cache）。

    同一 run 可能有两段 prepare（gate 早续新 + 主准备链）：第二次的空结果
    不覆盖第一次的真实事件（record_prepare_events 并集合并语义）。"""
    from godot_qa_toolkit.attrmap.face_events import capture_changed_test_events, \
        record_prepare_events
    try:
        record_prepare_events(capture_changed_test_events(root, doc, files))
    except Exception:  # noqa: BLE001 — 证据捕获失败不阻断 prepare（回退原序）
        return


def refresh(project_root: str, files: "list[str] | None" = None,
            timeout_s: int = 600,
            renew_budget_s: "int | None" = None, *,
            shard_width=None, gherkin_shards=None) -> dict:
    """prepare 专用维护动作（B08-3a 起薄委托账本原生闭环
    `ledger_entry.refresh_ledger`）：内部决定 create/increment/full。

    - 并行度解析保持入口 fail-loud（非法值零阶段启动），生效值随原生
      outcome 的 `parallelism` 披露。
    - perf：与旧契约同口径 ask/hold/clamp + §SPEC-023 登记披露
      （`out["perf"]`）；already_fresh 时零额度申请零新键（下方短路）。
    - 异常契约：`BudgetWaitTimeoutError`/`BudgetUnavailableError` 原样
      上抛；契约族原样上抛；原生续新腿抛出的其它异常在本门面边界转
      `MapContractError("renewal pipeline failed (...)")` ——四个入口
      具名 JSON、零 traceback。
    - 成功返回原生 outcome + 兼容键：`view` = `map_read.view` 的账本
      后端 MapView；`renewal` 兼容块由原生 `executor.limits` 投影。
    `prepare_map_for_baseline` 薄适配器与纯解析函数原位保留。"""
    root = str(Path(project_root).resolve())
    resolved_shard_width, shard_width_source = resolve_map_shard_width(
        shard_width)
    resolved_gherkin_shards, gherkin_shards_source = resolve_map_gherkin_shards(
        gherkin_shards)
    from godot_qa_toolkit.attrmap.ledger_entry import (
        refresh_ledger, tests_face_snapshot)
    from godot_qa_toolkit.attrmap.map_source import (
        MutationSelectionError, SelectionError)
    from godot_qa_toolkit.gutexec.perf import (
        BudgetUnavailableError, BudgetWaitTimeoutError)
    from godot_qa_toolkit.gutexec import perf as _perf

    from godot_qa_toolkit.attrmap.ledger_entry import freshness_state
    st_pre = freshness_state(root)
    if st_pre.get("present") and st_pre.get("fresh"):
        return {"fresh": True, "already_fresh": True,
                "parallelism": {"shard_width": resolved_shard_width,
                "shard_width_source": shard_width_source,
                "gherkin_shards": resolved_gherkin_shards,
                "gherkin_shards_source": gherkin_shards_source},
                "view": view(root)}
    _capture_face_events(root, files,
                         {"tests_face": tests_face_snapshot(root)})
    perf_request = {}
    perf_request["entry"] = "map_update"
    perf_request["units"] = {"gut_shard": max(1, int(resolved_shard_width)),
                             "gherkin_shard": max(1, int(resolved_gherkin_shards))}
    perf_request["requested_jobs"] = max(1, int(resolved_shard_width),
                                         int(resolved_gherkin_shards))
    perf_request["timeout_s"] = int(timeout_s)
    perf_request["project_root"] = root
    _outer_window = _perf.thread_window_plan()
    perf_plan = _outer_window or _perf.resolve_entry_plan(
        "map_update", perf_request)
    try:
        with _perf.hold(perf_plan) as h:
            eff_shard = _perf.clamp_shards(perf_plan, "gut_shard",
                                           int(resolved_shard_width),
                                           entry="map_update")
            eff_gherkin = _perf.clamp_shards(perf_plan, "gherkin_shard",
                                             int(resolved_gherkin_shards),
                                             entry="map_update")
            outcome = refresh_ledger(
                root, files if files else None,
                timeout_s=timeout_s, renew_budget_s=renew_budget_s,
                shard_width=eff_shard, gherkin_shards=eff_gherkin)
            out = dict(outcome)
            out["perf"] = h.disclosure()
            if _outer_window is None:
                _perf.note_command_perf_block(out["perf"])
    except (BudgetUnavailableError, BudgetWaitTimeoutError):
        raise
    except (MapContractError, BaselineSourceError, SelectionError,
            MutationSelectionError):
        raise
    except Exception as e:  # noqa: BLE001 — C3-R19 契约错误统一出口
        raise MapContractError(
            f"renewal pipeline failed ({type(e).__name__}): {e}") from e
    out.setdefault("parallelism", {
        "shard_width": resolved_shard_width,
        "shard_width_source": shard_width_source,
        "gherkin_shards": resolved_gherkin_shards,
        "gherkin_shards_source": gherkin_shards_source})
    limits = ((out.get("executor") or {}).get("limits") or {})
    if limits:
        out["renewal"] = {"budget_s": limits.get("renew_budget_s"),
                          "source": limits.get("budget_source"),
                          "effective_timeout_s": limits.get("timeout_s")}
    out["view"] = view(root)
    return out
