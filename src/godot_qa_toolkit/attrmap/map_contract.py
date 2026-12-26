"""SEE-1631 §SPEC-032（D1 定案）：map 模块的使用契约——对外只有两个
维护动作 `status`（只读）与 `refresh`（prepare 专用），fresh 时返回薄
只读视图 `MapView`（只作为返回值，消费方不得从裸路径自行构造绕过判定）。

- `status`：零续新、零 GUT、零 import、零写盘；按 map 自身输入全集判
  新鲜（§SPEC-029 全集对账），逐因素具名漂移与不可定位原因；
  `would_refresh` 含范围与最近一次实测成本或 "unknown"。
- `refresh`：prepare 专用——内部决定 create/increment/full；锁内先
  status 复检 fresh 即合并返回；失败或复检仍 stale 时具名失败且旧图
  字节不变（原子装填由既有 ensure_map/increment 原子写承担）。
- `MapView` 构造期三断言（QA 反例转常驻测试）：§SPEC-025 verdict 表
  在场、§SPEC-028 dropped 无残留、§SPEC-015 invalid 臂边不出场。

运行期唯一门仍是既有 `_assert_fresh` 五查；消费方自行解析裸 map JSON
属于违反契约（评审面）。"""

from __future__ import annotations

from pathlib import Path

from godot_qa_toolkit.map_errors import MapContractError
from godot_qa_toolkit.map_plan import RefreshPlan
from godot_qa_toolkit.attrmap.map_fresh import BaselineSourceError, assert_map_fresh
# P3c（r2.5）：status 全文与计划构建迁 `map_status`（只读层）——本门面
# 只再导出公共 `status` 并消费其 `_build_plan`（refresh 与 status 的
# 唯一决策来源）；P3d（r2.6）起 `view` 同为再导出（唯一实现在
# map_read）——公共入口中仅 `refresh` 经本模块全局消费 `status`。
from godot_qa_toolkit.attrmap.map_status import _build_plan, status
from godot_qa_toolkit.attrmap.map_source import _load_map_doc
# P3d（r2.6）：只读视图入口迁 `map_read`（coverage/mutation/risk 等只读
# 消费方改走 map_read.view）；MapView 过渡子类撤销——map_source 已退出
# 跨域环，`map_view→map_source` 计划边落图、tests_for/gherkin_gate 并入
# 基类，本门面只再导出单一 MapView 类（`map_contract.MapView is
# map_view.MapView`）。
from godot_qa_toolkit.attrmap.map_read import view  # noqa: F401 — 公共门面再导出（唯一实现在 map_read，P3d r2.6）
from godot_qa_toolkit.attrmap.map_view import MapView
from godot_qa_toolkit.map_facts import features_disk_sha256
from godot_qa_toolkit.map_facts import ATTRIBUTION_SCHEMA  # noqa: F401 — schema 词汇再导出（唯一定义 map_facts，SEE-1771 H2）
from godot_qa_toolkit.attrmap.map_source import map_path
# SEE-1805 D11：新增公开查询薄委托再导出（唯一实现在 ledger_query；
# map_read 侧同名薄委托指向同一实现——公共入口单点再导出）。
from godot_qa_toolkit.attrmap.ledger_query import line_to_features, select_tests  # noqa: F401


# ─── P3c/P3d（r2.5/r2.6）迁出说明 ───
# status 全文与随迁 helpers 迁 `attrmap/map_status.py`（P3c）；
# `view` 迁 `attrmap/map_read.py`（P3d）；`map_preview_state` 同步自
# map_source 迁入只读层——map_source→map_contract 回接边断开
# （map_source 出环）。本门面对外入口 `status`/`view`/`refresh` 不变：
# status/view 为再导出，refresh 保留阶梯本体、只正向调用
# verdict_source 的 `_prepare_*` 执行函数。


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


def _load_map_doc_quiet(root: str) -> "dict | None":
    """续新前 map 文档只读装载；缺失/损坏 → None（事件面按无证据）。"""
    try:
        return _load_map_doc(root)
    except Exception:  # noqa: BLE001 — 证据缺席即不推断变更
        return None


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


def _verify_loaded_doc(root: str, files: "list[str]") -> dict:
    """装填后校验单源（SEE-1805 R3：refresh 尾部与全量回退复检共用同一
    私有校验器）：``assert_map_fresh`` + ``test_verdicts`` 在场；文案与
    ``BaselineSourceError`` 包装结构不变（复检仍 stale → 具名失败）。"""
    try:
        doc = _load_map_doc(root)
        assert_map_fresh(root, doc, files)
        if "test_verdicts" not in doc:
            raise MapContractError(
                "refresh produced a map without `test_verdicts` "
                "(§SPEC-025 table conservation violated)")
    except BaselineSourceError as e:
        raise MapContractError(
            f"refresh still stale after renewal (old map bytes "
            f"unchanged on failure paths): {e}") from e
    return doc


def _get(doc, key):
    """缺安全读取（不设默认）：``(doc or {}).get(key)``。"""
    return (doc or {}).get(key)


def _of(doc, key) -> dict:
    """缺安全字典读取：``(doc or {}).get(key) or {}``。"""
    return _get(doc, key) or {}


def _arm_shape_real(doc) -> bool:
    """``arms.gut_full`` 携带两行事实键（残缺桩不触发收口）。"""
    arm = (doc or {}).get("arms", {}).get("gut_full")
    if not isinstance(arm, dict) or "test_to_lines" not in arm \
            or "script_to_lines" not in arm:
        return False
    return True


def _faces_are_sha(doc) -> bool:
    """快照面摘要全部为 sha256 十六进制摘要。"""
    import re as _re

    hex64 = _re.compile(r"^[0-9a-f]{64}$")
    for key in ("file_sha256", "tests_face"):
        face = _get(doc, key)
        if not isinstance(face, dict) or not face:
            return False
        if any(not hex64.match(str(v)) for v in face.values()):
            return False
    return True


def _is_real_arm_product(doc: dict) -> bool:
    """settle 的「真实产物」判定（§6 收紧预案）：arms.gut_full 含行事实
    键且快照面摘要为 sha256 十六进制摘要——既有路由测试的桩/伪造形态
    （残缺键、占位摘要）不触发账本收口（真实建图/增量写侧一律
    hexdigest，该口径不可能漏掉真产物）。"""
    if not _arm_shape_real(doc):
        return False
    return _faces_are_sha(doc)


def _arms_baseline_absent(before_doc) -> bool:
    """before_doc 无 ``arms.gut_full`` dict（首轮建图/不可读重建）。"""
    return not isinstance(_get(before_doc, "arms"), dict) or \
        not isinstance(_get(_get(before_doc, "arms"),
                            "gut_full"), dict)


def _full_arms_for(root: str, before_doc: "dict | None",
                   files: "list[str]") -> "set[str]":
    """settle 的全量臂集合：首轮建图/不可读重建 → 两臂全量；否则按
    before_doc（续新前基线）取 ``_build_plan`` 预言——``face=universe``
    或对应臂 ``action=full`` 才算整臂全量（与阶梯实际动作同源）。"""
    if _arms_baseline_absent(before_doc):
        return {"gut_full", "gherkin"}
    plan0 = _build_plan(root, before_doc, files)
    full: set = set()
    if plan0.face == "universe" or plan0.gut.action == "full":
        full.add("gut_full")
    if plan0.face == "universe" or plan0.feature.action == "full":
        full.add("gherkin")
    return full


def _settle_ledger_for_refresh(root: str, files: "list[str]",
                               before_doc: "dict | None", doc: dict,
                               *, t_start: "float | None", timeout_s: int,
                               renew_deadline: "float | None",
                               renew_budget_s, renew_budget_source: str,
                               shard_width: int,
                               gherkin_shards: int) -> "tuple[dict, dict]":
    """refresh 尾部账本收口（SEE-1805 R3）：首轮写回 → 与读门同一
    ``_evaluate_fresh`` 组合复检 → 组合 fresh 才导出兼容图；补不齐时调
    现成 ``_prepare_full_rebuild`` 一次全量兜底（原因码
    ``ledger_records_unfilled_full_fallback`` 进 outcome/``heads.meta``/
    台账）；回退后仍不 fresh 具名失败（绝不返回 fresh=True 而让
    ``view()`` 仍拒绝，I2）。非真实产物 doc（桩/伪造形态，见
    ``_is_real_arm_product``）原样返回不建账本（既有桩测试零触碰）；
    ``GQT_ATTRIBUTION_MAP_MODE=off``（显式 opt-out，与 ensure_map 同
    语义）同样不启用账本收口。"""
    from godot_qa_toolkit.attrmap.map_source import mode as _map_mode

    if _map_mode() == "off" or not _is_real_arm_product(doc):
        return doc, {}
    from godot_qa_toolkit.attrmap.ledger_ingest import ingest_writeback
    from godot_qa_toolkit.attrmap.ledger_projection import export_legacy_map, project_legacy_doc
    from godot_qa_toolkit.attrmap.ledger_store import LEDGER_FALLBACK_REASON, merge_heads
    from godot_qa_toolkit.attrmap.map_status import _evaluate_fresh

    full_arms = _full_arms_for(root, before_doc, files)
    ingest_writeback(root, before_doc, doc, frozenset(full_arms),
                     t_start=t_start)
    st1 = _evaluate_fresh(root, [])
    if st1["fresh"]:
        export_legacy_map(root)
        # LOW-1：非回退写回清除旧回退披露（meta None 值 = merge_heads
        # 删除该键），原因码不滞留
        from godot_qa_toolkit.attrmap.ledger_store import merge_heads as _mh

        _mh(root, {"meta": {"ledger_fallback": None}})
        final = project_legacy_doc(root)
        return (final if isinstance(final, dict) else doc), {}
    if full_arms >= {"gut_full", "gherkin"}:
        return _settle_fail(root, st1, full_fallback_done=False)
    extra = _run_full_fallback(
        root, files, doc, before_doc, st1, timeout_s=timeout_s,
        renew_deadline=renew_deadline, renew_budget_s=renew_budget_s,
        renew_budget_source=renew_budget_source, shard_width=shard_width,
        gherkin_shards=gherkin_shards)
    from godot_qa_toolkit.attrmap.ledger_projection import project_legacy_doc as _pld

    final = _pld(root)
    return (final if isinstance(final, dict) else doc), extra


def _settle_msg(st_fail, full_fallback_done, reason) -> str:
    """仍 stale 的具名文案（区分已兜底/未兜底）。"""
    if full_fallback_done:
        return ("refresh still stale after ledger full fallback ("
                + reason + "): "
                + "; ".join(st_fail.get("factors") or []))
    return ("refresh still stale after full rebuild "
            "(ledger_records_stale): "
            + "; ".join(st_fail.get("factors") or []))


def _settle_fail(root: str, st_fail: dict, *,
                 full_fallback_done: bool) -> "tuple[dict, dict]":
    """最终具名失败：记台账事件（不导出非 fresh 投影）→ 具名
    ``MapContractError``（附 mismatches/stale_records）。"""
    from godot_qa_toolkit.attrmap.ledger_store import LEDGER_FALLBACK_REASON
    from godot_qa_toolkit.attrmap.map_source import _record

    _record({"action": "ledger_full_fallback", "mode": "full",
             "reason": LEDGER_FALLBACK_REASON, "ok": False,
             "unfilled_count": len(st_fail.get("stale_records") or []),
             "phase": "post_fallback" if full_fallback_done else
             "first_round"})
    err = MapContractError(_settle_msg(st_fail, full_fallback_done,
                                       LEDGER_FALLBACK_REASON))
    err.mismatches = st_fail.get("mismatches") or []
    err.stale_records = st_fail.get("stale_records") or []
    raise err


def _fallback_budget_gate(_time, timeout_s, renew_budget_s,
                          renew_deadline, renew_budget_source) -> int:
    """预算前置检查 → 有效超时（入口已耗尽具名拒绝，零阶段启动）。"""
    if renew_budget_s is not None and renew_deadline is not None \
            and _time.monotonic() >= renew_deadline:
        raise MapContractError(
            f"renewal budget exceeded before ledger full fallback: "
            f"budget={renew_budget_s}s (source: {renew_budget_source}) "
            f"— refusing to start; old map bytes unchanged")
    effective_timeout = timeout_s
    if renew_budget_s is not None and renew_deadline is not None:
        remaining = renew_deadline - _time.monotonic()
        effective_timeout = min(timeout_s, max(remaining, 1e-6))
    return effective_timeout


def _run_full_fallback(root: str, files: "list[str]", doc: dict,
                       before_doc: "dict | None", st1: dict, *,
                       timeout_s: int, renew_deadline: "float | None",
                       renew_budget_s, renew_budget_source: str,
                       shard_width: int, gherkin_shards: int) -> dict:
    """一次全量兜底（R3）：预算前置检查 → 现成 ``_prepare_full_rebuild``
    （ensure_map force=True）→ 复检 → 写回 → 组合复检。fresh 返回披露
    块；仍不 fresh 走 ``_settle_fail``。"""
    import time as _time

    from godot_qa_toolkit.attrmap.ledger_ingest import ingest_writeback
    from godot_qa_toolkit.attrmap.ledger_projection import export_legacy_map
    from godot_qa_toolkit.attrmap.ledger_store import LEDGER_FALLBACK_REASON, merge_heads
    from godot_qa_toolkit.attrmap.map_source import _record, map_path as _map_path
    from godot_qa_toolkit.attrmap.map_status import _evaluate_fresh
    from godot_qa_toolkit.attrmap.verdict_source import _prepare_full_rebuild

    effective_timeout = _fallback_budget_gate(
        _time, timeout_s, renew_budget_s, renew_deadline,
        renew_budget_source)
    t_fb_start = _time.monotonic()
    # LOW-5：耗时窗口 t_start 与 wall_s 的时钟源分取——t_start 必须
    # 墙钟（persist wall_ts 同源），wall_s 用单调钟量时长
    t_fb_wall = _time.time()
    unfilled = sorted({str(s.get("identity"))
                       for s in (st1.get("stale_records") or [])})
    _prepare_full_rebuild(
        root, files, _map_path(Path(root)) or
        str(Path(root) / ".qa-cache" / "attribution-map.json"),
        effective_timeout, renew_deadline=renew_deadline,
        renew_budget_s=renew_budget_s,
        renew_budget_source=renew_budget_source, shard_width=shard_width,
        gherkin_shards=gherkin_shards)
    doc2 = _verify_loaded_doc(root, files)
    ingest_writeback(root, doc, doc2, frozenset({"gut_full", "gherkin"}),
                     t_start=t_fb_wall)
    st2 = _evaluate_fresh(root, [])
    if not st2["fresh"]:
        _settle_fail(root, st2, full_fallback_done=True)
    export_legacy_map(root)
    merge_heads(root, {"meta": {"ledger_fallback": {
        "reason": LEDGER_FALLBACK_REASON, "unfilled_records": unfilled}}})
    _record({"action": "ledger_full_fallback", "mode": "full",
             "reason": LEDGER_FALLBACK_REASON, "ok": True,
             "unfilled_count": len(unfilled),
             "wall_s": round(_time.monotonic() - t_fb_start, 3)})
    return {"ledger_fallback": {"applied": True,
                                "reason": LEDGER_FALLBACK_REASON,
                                "unfilled_records": unfilled}}


def refresh(project_root: str, files: "list[str] | None" = None,
            timeout_s: int = 600,
            renew_budget_s: "int | None" = None, *,
            shard_width=None, gherkin_shards=None) -> dict:
    """prepare 专用维护动作：内部决定 create/increment/full。

    C3-R14（§SPEC-032③）全程持 `<map>.lock`：锁内 status 复检 fresh 即
    合并返回（并发对端已刷完——零多余增量腿，双方 rc=0、增量台账恰 1
    条）；否则走既有续新管线（唯一 tmp 原子装填），装填后
    `assert_map_fresh` 校验——失败或复检仍 stale → 具名
    `MapContractError`，旧图字节不变。成功返回 {"fresh": True, "view":
    MapView}。锁可重入（进程内续新腿复用同一把）。

    SEE-1720 §SPEC-003：等锁与续新各有动态总时限——等锁超限抛
    ``MapLockWaitTimeoutError``（MapContractError 子类）；续新总时限是
    开工前的约束：入口已耗尽 → 具名 ``MapContractError``（预算与来源
    随消息披露，零阶段启动）；否则各阶段执行器的 per-leg timeout 钳到
    剩余预算，超预算由阶段自身的超时语义兜住（成功 outcome 带
    ``renewal.budget_s/renewal.source/renewal.effective_timeout_s``），
    已完成的续新不再检查预算。"""
    files = files or []
    root = str(Path(project_root).resolve())
    from godot_qa_toolkit.attrmap.map_source import (_refresh_lock, map_path,
                               resolve_map_lock_wait_s)

    budget_s, budget_source = resolve_renew_budget_s(
        timeout_s, explicit=renew_budget_s)
    # SEE-1753：并行度在锁内解析（与预算同口径由调用方取值、orchestrator
    # 只收数值入参）——并发调用同一 root 时各自用各自的解析结果，锁内
    # 复检不串参数。解析在取锁前 fail-loud（非法值零阶段启动）。
    resolved_shard_width, shard_width_source = resolve_map_shard_width(
        shard_width)
    resolved_gherkin_shards, gherkin_shards_source = \
        resolve_map_gherkin_shards(gherkin_shards)
    lock_wait_s, lock_wait_source = resolve_map_lock_wait_s(timeout_s)
    lock_path = map_path(Path(root)) or str(
        Path(root) / ".qa-cache" / "attribution-map.json")
    # SEE-1802 2B（§2.5 map-update 行）：地图锁外只读新鲜度预检——
    # already_fresh 时零额度申请、零新键写入（不 ask perf、不进锁、
    # 返回形状与锁内 fresh 复检分支逐键一致）；未新鲜才问 perf 钳生效
    # 两臂分片宽再进锁（宽度解析来源字符串不变，钳制只改生效值）。
    from godot_qa_toolkit.gutexec import perf as _perf
    st_pre = status(root, files)
    if st_pre["fresh"]:
        if map_path(Path(root)) is None:
            # DEF-7（SEE-1810 I2）：读门经账本投影判新鲜而导出文件缺席
            # （如用户删除导出物）——零引擎补导出落盘（账本是事实来源，
            # 文件只是投影视图），不是引擎重建；与锁内 fresh 复检分支
            # 同口径，读门语义不动。
            from godot_qa_toolkit.attrmap.ledger_projection import export_legacy_map

            export_legacy_map(root)
        doc = _load_map_doc(root)
        _capture_face_events(root, files, doc)
        return {"fresh": True, "already_fresh": True,
                "parallelism": {
                    "shard_width": resolved_shard_width,
                    "shard_width_source": shard_width_source,
                    "gherkin_shards": resolved_gherkin_shards,
                    "gherkin_shards_source": gherkin_shards_source},
                "view": MapView(root, doc,
                                map_path=map_path(Path(root)))}
    perf_request = {"entry": "map_update",
                    "units": {"gut_shard": max(1, int(resolved_shard_width)),
                              "gherkin_shard":
                                  max(1, int(resolved_gherkin_shards))},
                    "requested_jobs": max(1, int(resolved_shard_width),
                                          int(resolved_gherkin_shards)),
                    "timeout_s": int(timeout_s), "project_root": root}
    # SEE-1802 2B 返修（中 3，设计 v1 可重入）：同进程已持外层租约窗口
    # （measure run / mutation 等）→ 复用该计划不重复扣账本（外层包价
    # 已含本窗口分片/引擎资源）；无外层窗口才自己 ask。
    # SEE-1811 §SPEC-023：登记判定用**进入 hold 之前**的窗口状态——
    # hold 自身会压入线程窗口，块内查恒非 None（R2 修 H1）。coverage/
    # risk/map-update 不在入口门预扣 → 无外层窗口 → 续新计划登记给统一
    # 出口投影；mutation/measure run 等窗口内复用外层计划不登记（外层
    # 自己的披露已由入口计划兜底）。
    _outer_window = _perf.thread_window_plan()
    perf_plan = _outer_window or _perf.resolve_entry_plan(
        "map_update", perf_request)
    with _perf.hold(perf_plan) as h:
        # SEE-1803 W：复用外层计划缺少 map_update 分片键时按外层可供给
        # 引擎数与同水位独立入口上限钳宽，不回退原始请求宽。
        eff_shard = _perf.clamp_shards(perf_plan, "gut_shard",
                                       int(resolved_shard_width),
                                       entry="map_update")
        eff_gherkin = _perf.clamp_shards(perf_plan, "gherkin_shard",
                                         int(resolved_gherkin_shards),
                                         entry="map_update")
        with _refresh_lock(lock_path, wait_timeout_s=lock_wait_s,
                           wait_source=lock_wait_source):
            out = _refresh_locked(root, files, timeout_s,
                                  renew_budget_s=budget_s,
                                  renew_budget_source=budget_source,
                                  shard_width=eff_shard,
                                  shard_width_source=shard_width_source,
                                  gherkin_shards=eff_gherkin,
                                  gherkin_shards_source=gherkin_shards_source)
        out["perf"] = h.disclosure()
        if _outer_window is None:
            _perf.note_command_perf_block(out["perf"])
        return out


def _renewal_ladder(doc: dict, root: str, path: str, files: "list[str]",
                    changed: "list[str]", drift: "list[str]",
                    timeout_s: int, *,
                    renew_deadline: "float | None" = None,
                    renew_budget_s: "int | float | None" = None,
                    renew_budget_source: str = "",
                    shard_width: int = _DEFAULT_MAP_SHARD_WIDTH,
                    gherkin_shards: int = _DEFAULT_MAP_GHERKIN_SHARDS) -> None:
    """续新阶梯（C3-R32/决策表定稿）：预言 = 计划（`_build_plan`——与
    status 同一来源），动作 = 按二维计划分派执行器（腿不再决策）：

    - 地图缺失 → `_prepare_build_missing`（计划 ① create）
    - face=universe（结构 / recipe 级 / recipe 不可构建）→
      `_prepare_full_rebuild`（③④；不可构建在 build_recipe 具名失败）
    - 其余（GUT 侧回退 face=content、增量、继承、feature 臂级）→
      `_prepare_increment_renewal(..., plan=plan)`——增量管线按计划
      执行 GUT 臂与 feature 臂各自的动作
    （规则表末条为新鲜——阶梯只在 stale 时进入，表是全函数，无兜底。）
    SEE-1668 §SPEC-003（Owner 2-b）：renew_deadline 三元组透传到插桩
    制备段的逐文件预算边界；未传时行为与改前一致。"""
    from godot_qa_toolkit.attrmap.verdict_source import (
        _prepare_build_missing,
        _prepare_full_rebuild,
        _prepare_increment_renewal,
    )

    plan = _build_plan(root, doc, files)
    if not plan.present:
        _prepare_build_missing(root, files, timeout_s,
                               renew_deadline=renew_deadline,
                               renew_budget_s=renew_budget_s,
                               renew_budget_source=renew_budget_source,
                               shard_width=shard_width,
                               gherkin_shards=gherkin_shards)
        return
    if plan.would_refresh == "error":
        # §SPEC-046d：真·归不了类的变更 → 具名失败（零 Godot 进程、
        # 地图字节不变由「未执行任何续新」构造性成立）
        raise MapContractError(
            f"refresh refused (unclassifiable changed paths, "
            f"§SPEC-046d): {plan.reason}")
    if plan.face == "universe":
        _prepare_full_rebuild(root, files, path, timeout_s,
                              renew_deadline=renew_deadline,
                              renew_budget_s=renew_budget_s,
                              renew_budget_source=renew_budget_source,
                              shard_width=shard_width,
                              gherkin_shards=gherkin_shards)
        return
    _prepare_increment_renewal(doc, root, path, sorted(changed), timeout_s,
                               plan=plan,
                               renew_deadline=renew_deadline,
                               renew_budget_s=renew_budget_s,
                               renew_budget_source=renew_budget_source,
                               shard_width=shard_width,
                               gherkin_shards=gherkin_shards)


def _refresh_locked(root: str, files: "list[str]",
                    timeout_s: int,
                    renew_budget_s: "int | float | None" = None,
                    renew_budget_source: str = "",
                    shard_width: int = _DEFAULT_MAP_SHARD_WIDTH,
                    shard_width_source: str = "",
                    gherkin_shards: int = _DEFAULT_MAP_GHERKIN_SHARDS,
                    gherkin_shards_source: str = "") -> dict:
    """锁内段：复检 + 续新阶梯 + 装填后校验（调用方持 `<map>.lock`）。

    SEE-1720 §SPEC-003/H-2：``renew_budget_s`` 是**开工前**的约束——
    入口已耗尽 → 具名 ``MapContractError``（preflight，零阶段启动）；
    否则阶段执行器的 per-leg timeout 钳到剩余预算（超预算由阶段自身
    超时语义兜住，披露 ``renewal.effective_timeout_s``）。续新一旦完成
    不再检查预算——完成后翻脸会把成功续新翻成 exit 1 + 虚假的
    「old map bytes unchanged」（H-2 复核实证）。"""
    # C3-R19（P1）：import 收敛到函数头——旧写法在分支之后再 import
    # `map_path`，使它在整个函数域成为局部名，锁内复检 fresh 的早退
    # 分支触发 UnboundLocalError（已有新鲜地图时四个入口全坏）。
    import time as _time
    from godot_qa_toolkit.attrmap.map_source import (
        MutationSelectionError, SelectionError, load_map, map_path,
    )
    from godot_qa_toolkit.attrmap.verdict_source import _prepare_build_missing
    # P3c（r2.5）：漂移面归类迁 map_fresh（status 只读层与 refresh 阶梯
    # 的共同来源，pristine 复算直取 toolchain_face 纯实现）。
    from godot_qa_toolkit.attrmap.map_fresh import _prepare_drift_state

    def _budget_deadline() -> "float | None":
        return (_time.monotonic() + renew_budget_s
                if renew_budget_s is not None else None)

    def _check_budget(stage: str) -> None:
        if renew_budget_s is not None and _time.monotonic() >= deadline:
            raise MapContractError(
                f"renewal budget exceeded after stage '{stage}': "
                f"budget={renew_budget_s}s (source: {renew_budget_source}) "
                f"— refusing to continue; old map bytes unchanged")

    deadline = _budget_deadline()

    # 锁内复检（D1 并发修复：后到者不重复增量）——status 只读探测；
    # fresh 时 status 已按要点①验证视图可构造（构造失败按不新鲜处理），
    # 此处按同一 doc 重建视图（含 map_path 披露）。
    # SEE-1753：生效并行度（含来源）成功 outcome 必披露——already_fresh
    # 路径同样披露当前生效值（零阶段启动时这也是唯一可核对面）。
    parallelism = {"shard_width": shard_width,
                   "shard_width_source": shard_width_source,
                   "gherkin_shards": gherkin_shards,
                   "gherkin_shards_source": gherkin_shards_source}
    st = status(root, files)
    if st["fresh"]:
        from godot_qa_toolkit.attrmap.ledger_projection import export_legacy_map

        if map_path(Path(root)) is None:
            # DEF-7（SEE-1810 I2）：读门经账本投影判新鲜而导出文件缺席
            # （如用户删除导出物）——零引擎补导出落盘（账本是事实来源，
            # 文件只是投影视图），不是引擎重建；读门语义不动。
            export_legacy_map(root)
        doc = _load_map_doc(root)
        _capture_face_events(root, files, doc)
        return {"fresh": True, "already_fresh": True,
                "parallelism": parallelism,
                "view": MapView(root, doc,
                                map_path=map_path(Path(root)))}
    # SEE-1726 §SPEC-002：events 唯一来源 = prepare 续新前的 map 足迹
    # （prepare 后 tests_face 已被续新覆写，届时再快照必为空）。
    # SEE-1805 R3：同一快照落局部 ``before_doc``——settle 的 full_arms
    # 推导与增量迁移初始化共用（续新前基线，只读零写盘）。
    t_start_wall = _time.time()
    before_doc = _load_map_doc_quiet(root)
    _capture_face_events(root, files, before_doc)
    # C3-R19（要点②）+ C3-R20（F1）：status 的预言即本函数的实际动作。
    # 直接全量重建只留给结构性缺失（无可续新内容：缺判定表 / 视图构造
    # 失败 / schema/arms 失配 / 缺 feature_sha256 键）与 pristine 失配；
    # 内容面有可续新改动时一律经增量腿——腿的具名全量回退把原因写进
    # 地图台账（`increment.reason`；不可定位变更另有具名 stderr 说明），
    # 预言 full 不再绕过它直接重建（C3-R19 曾使具名回退在生产路径不可
    # 达——Leader 复核退回项）。腿的决策与 status 预言同源
    # （`_increment_decision`），预言与实际动作保持一致。
    path = map_path(Path(root))
    try:
        _check_budget("preflight")
        # SEE-1720 H-2：预算是开工前的约束——阶段执行器的 per-leg timeout
        # 钳到剩余预算（超预算由阶段自身的超时语义兜住）；续新一旦完成
        # 不再翻脸（完成后检查会把成功续新翻成 exit 1 + 虚假的
        # 「old map bytes unchanged」，复核 H-2 实证）。
        effective_timeout = timeout_s
        if renew_budget_s is not None:
            remaining = deadline - _time.monotonic()
            effective_timeout = min(timeout_s, max(remaining, 1e-6))
            effective_timeout_s = round(effective_timeout, 6)
        if not path or not Path(path).is_file():
            _prepare_build_missing(root, files, effective_timeout,
                                   renew_deadline=deadline,
                                   renew_budget_s=renew_budget_s,
                                   renew_budget_source=renew_budget_source,
                                   shard_width=shard_width,
                                   gherkin_shards=gherkin_shards)
        else:
            try:
                doc = load_map(path)
            except SelectionError as e:
                # O-1（决策 27/§SPEC-049）：不可装载的地图（坏 JSON / 旧
                # schema / 解析失败）→ 按创建原子重建，不留底——ensure_map
                # 的原子写保证失败路径旧文件字节不变（此前在此具名拒绝，
                # 与 create 阶梯的语义重复且把坏图留给下一次继续撞）。
                # L-Q：stderr 写明实际原因（不可装载），不误报缺失。
                _prepare_build_missing(
                    root, files, effective_timeout,
                    reason=f"attribution map unreadable ({e}) — rebuilding",
                    renew_deadline=deadline,
                    renew_budget_s=renew_budget_s,
                    renew_budget_source=renew_budget_source,
                    shard_width=shard_width,
                    gherkin_shards=gherkin_shards)
            else:
                changed, drift, _pristine_ok = _prepare_drift_state(
                    doc, root, files)
                _renewal_ladder(doc, root, path, files, changed, drift,
                                effective_timeout,
                                renew_deadline=deadline,
                                renew_budget_s=renew_budget_s,
                                renew_budget_source=renew_budget_source,
                                shard_width=shard_width,
                                gherkin_shards=gherkin_shards)
        renewal_meta = ({"budget_s": renew_budget_s,
                         "source": renew_budget_source,
                         "effective_timeout_s":
                             effective_timeout_s}
                        if renew_budget_s is not None else None)
    except (MapContractError, BaselineSourceError, SelectionError,
            MutationSelectionError):
        raise
    except Exception as e:  # noqa: BLE001 — C3-R19（P7/要点⑤）：续新管线
        # 的任何失败（gherkin 增量腿的 GherkinRunError/SuiteError/
        # AddonError 一族）都以契约错误类型出 refresh——四个入口才是
        # 具名 JSON、零 traceback、旧图字节不变。
        raise MapContractError(
            f"renewal pipeline failed ({type(e).__name__}): {e}") from e
    # 装填后校验（复检仍 stale → 具名失败，不装半成品）；§SPEC-025 表
    # 守恒：缺 `test_verdicts` 键的产物不许出装填口（增量把缺表基线
    # 补成空表冒充守恒的通路在入口已断，这里是纵深防御）。
    # SEE-1805 R3：校验单源抽 ``_verify_loaded_doc``（尾部与全量回退
    # 复检共用），随后账本收口一次（首轮写回 → 组合复检 → fresh 才
    # 导出；补不齐一次全量兜底，见 ``_settle_ledger_for_refresh``）。
    doc = _verify_loaded_doc(root, files)
    final_doc, extra_outcome = _settle_ledger_for_refresh(
        root, files, before_doc, doc, t_start=t_start_wall,
        timeout_s=timeout_s, renew_deadline=deadline,
        renew_budget_s=renew_budget_s,
        renew_budget_source=renew_budget_source, shard_width=shard_width,
        gherkin_shards=gherkin_shards)
    # C3-R19：create 分支的 path 在建图前解析为 None——装填后按默认位置
    # 重解析，视图披露不再带 null 路径。
    path = map_path(Path(root)) or path
    outcome = {"fresh": True, "already_fresh": False,
               "parallelism": parallelism,
               "view": MapView(root, final_doc, map_path=path)}
    if extra_outcome:
        outcome.update(extra_outcome)
    if renewal_meta is not None:
        outcome["renewal"] = renewal_meta
    return outcome
