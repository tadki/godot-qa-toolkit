"""归属地图域：建图与续新执行链（SEE-1771 r5 自 truth_select 地图半区
拆出）。唯一执行链：`map_contract.refresh` 阶梯 → 本模块执行器
（ensure_map 全脸 / run_attribution_increment 增量 / measure_map_doc 测量
腿）；G-R9 建图腿诊断吸收经 gutexec 中立层直调。"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

from ..map_errors import MapContractError

from . import map_source


def _intolerant_tests_config() -> "dict | list | None":
    """§SPEC-PLANFIRST 任务 1：源码契约用例的 --intolerant-tests 声明
    豁免接线（SEE-1773 A3：CLI 旗标经 run_switches 会话槽显式注入，优先
    于 env；env 回退保留用户 shell 与测试注入面。中断报告草稿可直接
    保存后经此生效）。"""
    from ..run_switches import session_intolerant_tests
    explicit = session_intolerant_tests()
    if explicit:
        return json.loads(Path(explicit).read_text(encoding="utf-8"))
    it_path = os.environ.get("GQT_MEASUREMENT_INTOLERANT_TESTS", "")
    if it_path.strip():
        return json.loads(Path(it_path.strip()).read_text(
            encoding="utf-8"))
    return None


def _fail_on_red_bits(doc: dict) -> list:
    """§SPEC-019 fail-on-red 的红证据清单：非 valid/disabled 臂（带
    invalid_reason）、partial 臂（排除数）、基线 partial。"""
    red_bits = []
    for arm_name, st in (doc.get("arms_state") or {}).items():
        if st.get("state") not in ("valid", "disabled"):
            red_bits.append(f"{arm_name}:"
                            f"{st.get('invalid_reason')}")
        elif st.get("excluded_tests"):
            red_bits.append(f"{arm_name}:partial("
                            f"{len(st['excluded_tests'])} excluded)")
    bfm = doc.get("baseline_failures_meta") or {}
    if bfm.get("status") == "partial":
        red_bits.append(f"baseline_partial:"
                        f"{len(bfm.get('excluded_tests') or [])}")
    return red_bits


def _ensure_targets_exact(files: "list[str]") -> "list[str]":
    """§SPEC-031/032（C3-R1 F1）：建图面 = 范围规则 production 宇宙——
    直接使用绝对路径目标清单，不经 _roots_of 首层目录推导，也不落
    targets_root_fallback 的"放大到工程根"回退（黑名单失效/根级白名单
    漏建/单文件白名单放大三类偏差的根因）。"""
    return sorted({str(Path(f).resolve()) if not str(f).startswith("/")
                   else str(Path(f)) for f in files})


def _ensure_generate(root: str, out: str, files: list[str],
                     timeout_s: int | None, action: str,
                     rebuild_reason: str | None, t0: float,
                     renew_deadline: "float | None" = None,
                     renew_budget_s: "int | float | None" = None,
                     renew_budget_source: str = "",
                     shard_width: int = 6, gherkin_shards: int = 4) -> str:
    """`measure run --test-attribution` 一次（原子写）；台账披露。
    SEE-1668 §SPEC-003：renew_deadline 三元组透传到插桩制备段的逐文件
    边界（Owner 2-b）；未传时行为与改前一致。"""
    from ..measurement.recipe import build_recipe
    from ..projectroot import ensure_import_cache
    # SEE-1771 §SPEC-001：建图测量腿只经 map_contract 具名正门
    # （run_measurement 单点在 map_generate，G-R9 诊断吸收随入口执行）。
    from .map_contract import measure_map_doc
    # SEE-1605：缺 `.godot` 缓存的插桩 GUT 零命中致生成落空——首个插桩 GUT
    # 前强制导入引导；warmed 时缓存校验廉价通过，失败由 ensure_map 具名外抛。
    ensure_import_cache(root)
    recipe, error = build_recipe(Path(root))
    if error is not None:
        raise map_source.SelectionError(f"recipe unavailable: {error}")
    targets = _ensure_targets_exact(files)
    missing = [t for t in targets if not Path(t).is_file()]
    if missing:
        raise map_source.SelectionError(
            f"attribution_generate_failed: target files do not exist: "
            f"{sorted(missing)[:6]}")
    tmp = map_source._unique_tmp(out)
    try:
        it_cfg = _intolerant_tests_config()
        # SEE-1631 §SPEC-019：auto map 构建与 measure run --test-attribution
        # 同形态——不再前置未插桩全脸基线 GUT（全绿零额外运行）；红了按
        # gut_full 既有懒基线语义在臂门控内分类（既有失败具名吸收标
        # partial / 疑似插桩不耐受车道），gherkin 臂按 §SPEC-017 只对照
        # 红 feature。臂超时沿用参数/env 来源（不做事前校准）。
        print("mutation: auto map build without uninstrumented baseline "
              "preflight (SEE-1631 §SPEC-019) — arm timeout from "
              "parameter/env; red handling runs post-build via arm gates",
              file=sys.stderr)
        measurement = measure_map_doc(
            root, targets, recipe, attribution_out=tmp,
            timeout_s=timeout_s, intolerant_config=it_cfg,
            renew_deadline=renew_deadline, renew_budget_s=renew_budget_s,
            renew_budget_source=renew_budget_source,
            shard_width=shard_width, gherkin_shards=gherkin_shards)
        doc = map_source.load_map(tmp)
        # §SPEC-019：显式 fail-on-red = 拒绝安装该 map 的 fail-loud
        # （默认路径：红在臂门控内被既有失败吸收/车道化并标 partial，
        # map 照常安装、partial 披露在场）。tmp 产物经 finally 清理。
        from ..measurement.orchestrator import fail_on_red_baseline
        if fail_on_red_baseline():
            red_bits = _fail_on_red_bits(doc)
            if red_bits:
                raise map_source.MutationSelectionError(
                    "fail_on_red_baseline: refusing to install auto-built "
                    f"attribution map — red evidence: {sorted(red_bits)}")
        gate = map_source._build_gate_fail_reason(doc, annex=False)
        if gate is not None:
            # §SPEC-PREFLIGHT×PLANFIRST steer：新增失败的中断报告从
            # measurement 返回的原始臂结果提取（映射 doc 的 arms 投影
            # 不含 test_failures）——annex 单点附加分类/选项。SEE-1717
            # M-1/R-2：草稿落证据文件（可保存），消息不再内联 JSON。
            gate = map_source._intolerance_annex(
                gate, measurement if isinstance(measurement, dict) else {})
            dp = (map_source._persist_intolerance_draft(root, measurement)
                  if isinstance(measurement, dict) else None)
            if dp:
                gate += f" | declaration draft: {dp}"
            raise map_source.MutationSelectionError(
                "generated mapping has invalid arms "
                f"({gate})")
        os.replace(tmp, out)
    finally:
        Path(tmp).unlink(missing_ok=True)
    event = {"action": action, "map": out,
             "targets": len(targets),
             "wall_s": round(time.monotonic() - t0, 3), "ok": True}
    if rebuild_reason:
        event["reason"] = rebuild_reason
    map_source._record(event)
    return out


def ensure_map(project_root: str | Path, files: list[str],
               timeout_s: int | None = None, *,
               force: bool = False,
               renew_deadline: "float | None" = None,
               renew_budget_s: "int | float | None" = None,
               renew_budget_source: str = "",
               shard_width: int = 6, gherkin_shards: int = 4) -> str | None:
    """map 建图/重建阶梯的内部入口（§SPEC-029：每个项目唯一一份 map，
    不设显式只读例外——过期同样原地重建，原子写 + `<map>.lock` 串行化）。
    新鲜度判定与"要不要刷"的决策已单点收口 map 契约 `status`/`refresh`
    （§SPEC-035/S2，续新只在 prepare）；不可用（旧 schema/解析失败）→
    原子重建；失败台账记录后 fail-loud（全脸仅显式 `--select full` 审计
    开关）。

    force=True = 续新全量重建——**不删旧 map**，直接原子替换目标路径
    （失败路径旧 map 字节不变）。
    SEE-1668 §SPEC-003（Owner 2-b）：renew_deadline 三元组透传到插桩
    制备段的逐文件预算边界；未传（mutation 等其它调用方）时行为与改前
    一致。"""
    root = str(Path(project_root).resolve())
    if map_source.mode() == "off":
        return map_source.map_path(root)
    return _ensure_map_locked(root, files, timeout_s, force,
                              renew_deadline=renew_deadline,
                              renew_budget_s=renew_budget_s,
                              renew_budget_source=renew_budget_source,
                              shard_width=shard_width,
                              gherkin_shards=gherkin_shards)


def _ensure_map_locked(root, files, timeout_s, force,
                       renew_deadline=None, renew_budget_s=None,
                       renew_budget_source="", shard_width=6,
                       gherkin_shards=4):
    """ensure_map 主体（定案 20：项目唯一一份 map 在默认位置）。"""
    from ..map_errors import MapContractError

    existing, rebuild_reason = (None, "forced_rebuild") if force else \
        map_source._default_map_reuse(map_source.map_path(root))
    if existing and not force:
        # §SPEC-035/S2：新鲜度统一经 map 契约 status。
        from ..attrmap.map_contract import status as _map_contract_status

        if not _map_contract_status(root, files).get("fresh"):
            existing = None
        else:
            return existing
    # §SPEC-012 HIGH-2：默认位置旧 schema/无效状态 → 原子重建。
    out = map_source.default_map_path(root)
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    map_source._ensure_map_dir_self_ignored(out)
    t0 = time.monotonic()
    _lock_wait, _lock_src = map_source.resolve_map_lock_wait_s(
        timeout_s if timeout_s else 600)
    with map_source._refresh_lock(out, wait_timeout_s=_lock_wait,
                       wait_source=_lock_src):
        existing, reason = (None, "forced_rebuild") if force else \
            map_source._default_map_reuse(map_source.map_path(root))
        if existing and not force:
            return existing                # 双检：等锁期间可能已被生成/重建
        rebuild_reason = rebuild_reason or reason
        action = "rebuild" if rebuild_reason else "generate"
        try:
            out = _ensure_generate(root, out, files, timeout_s, action,
                                   rebuild_reason, t0,
                                   renew_deadline=renew_deadline,
                                   renew_budget_s=renew_budget_s,
                                   renew_budget_source=renew_budget_source,
                                   shard_width=shard_width,
                                   gherkin_shards=gherkin_shards)
            return out
        except map_source.MutationSelectionError as e:
            map_source._record({"action": action, "ok": False, "error": str(e),
                     "wall_s": round(time.monotonic() - t0, 3)})
            raise
        except MapContractError as e:
            # SEE-1668 §SPEC-003（Owner 2-b）：插桩制备段预算耗尽的具名
            # 失败直通——CLI 层出同型具名超时信封；生成台账保留，旧图
            # 字节不变（未装填构造性成立）。
            map_source._record({"action": action, "ok": False, "error": str(e),
                     "wall_s": round(time.monotonic() - t0, 3)})
            raise
        except Exception as e:  # noqa: BLE001 — 生成失败 fail-loud
            map_source._record({"action": action, "ok": False, "error": str(e),
                     "wall_s": round(time.monotonic() - t0, 3)})
            raise map_source.MutationSelectionError("attribution_generate_failed",
                                         str(e)) from e


def _increment_apply(root: str, path: str, changed: list[str],
                     timeout_s: int | None, t0: float) -> None:
    """锁内增量执行：唯一 tmp 落盘 + 守恒校验 + os.replace。"""
    from ..measurement.increment import run_attribution_increment
    from ..measurement.recipe import build_recipe

    recipe, error = build_recipe(Path(root))
    if error is not None:
        raise map_source.SelectionError(f"recipe unavailable: {error}")
    current = map_source.load_map(path)
    targets = [str(Path(root) / f)
               for f in (current.get("target_files") or [])]
    if not targets:
        raise map_source.SelectionError("baseline missing target_files")
    tmp = map_source._unique_tmp(path)
    try:
        report = run_attribution_increment(
            root, targets, recipe, path, changed, tmp,
            timeout_s=int(timeout_s) if timeout_s is not None else 180)
        try:
            map_source.validate_refresh(map_source.load_map(path), map_source.load_map(tmp))
        except map_source.MutationSelectionError as e:
            if "suspected_instrumentation_intolerance" in str(e):
                dp = map_source._persist_intolerance_draft(root, map_source.load_map(tmp))
                if dp:
                    raise map_source.MutationSelectionError(
                        f"{e} | declaration draft: {dp}") from e
            raise
        os.replace(tmp, path)
        map_source._ensure_map_dir_self_ignored(path)
    finally:
        Path(tmp).unlink(missing_ok=True)
    event = {"action": "increment", "changed": changed, "map": path,
             "mode": report.get("mode"),
             "rerun_scripts": report.get("rerun_scripts") or [],
             "wall_s": round(time.monotonic() - t0, 3), "ok": True}
    # SEE-1666 §SPEC-006：map_source.mode 只装形态值后，原因码经 reason 披露（GUT
    # 侧全量回退为 full + 回退原因码）；普通增量无原因码，键不得在场
    # （Atlas 复核 R1：默认路径事件与基点逐键一致，无 reason: null）。
    if report.get("reason") is not None:
        event["reason"] = report["reason"]
    map_source._record(event)


def _auto_increment(project_root: str, path: str, doc: dict,
                    rel: str,
                    changed_extra: list[str] | None = None,
                    timeout_s: int | None = None
                    ) -> tuple[bool, str | None]:
    """过期映射默认增量更新（串行化 + 守恒校验 + fail-loud）。

    锁内**重读基线**再合并（并发写者读到旧基线是 HIGH-2 丢边的根因），
    唯一 tmp 落盘后校验「非重跑身份零丢失」，失真直接抛
    map_source.MutationSelectionError（不静默交付，fail-loud 拒跑）。"""
    root = str(Path(project_root).resolve())
    t0 = time.monotonic()
    _lock_wait, _lock_src = map_source.resolve_map_lock_wait_s(
        timeout_s if timeout_s else 600)
    with map_source._refresh_lock(path, wait_timeout_s=_lock_wait,
                       wait_source=_lock_src):
        current = map_source.load_map(path)            # 锁内重读（并发写者可能已更新）
        # §SPEC-032/D1 锁内新鲜度复检：并发对端已把 map 刷到新鲜 → 直接
        # 合并返回（后到者不重复增量腿——多余增量腿消除）
        from ..attrmap.verdict_source import assert_map_fresh
        try:
            assert_map_fresh(root, current, [rel])
            return True, None
        except Exception:  # noqa: BLE001 — 仍 stale → 继续本方增量
            pass
        changed = sorted({rel, *(changed_extra or [])})
        drift = map_source._tests_face_drift(root, current)
        changed = sorted(set(changed) | set(drift["changed"])
                         | set(drift["removed"]))
        key = (root, tuple(changed))
        if key in map_source._INCREMENTED:
            return True, None
        try:
            _increment_apply(root, path, changed, timeout_s, t0)
            map_source._INCREMENTED.add(key)
            return True, None
        except map_source.MutationSelectionError as e:
            map_source._record({"action": "increment", "changed": changed, "ok": False,
                     "error": str(e),
                     "wall_s": round(time.monotonic() - t0, 3)})
            raise
        except Exception as e:  # noqa: BLE001 — 增量失败不静默交付
            map_source._record({"action": "increment", "changed": changed, "ok": False,
                     "error": str(e),
                     "wall_s": round(time.monotonic() - t0, 3)})
            raise map_source.MutationSelectionError("attribution_increment_failed",
                                         str(e)) from e


def _regenerate(project_root: str, path: str, rel: str,
                timeout_s: int | None = None) -> bool:
    """旧 schema/无 file_sha256 的产物 → 整份重建到同一路径（auto 模式）。"""
    key = f"{Path(project_root).resolve()}::{path}"
    if key in map_source._REGENERATED:
        return True
    t0 = time.monotonic()
    try:
        from ..measurement.recipe import build_recipe
        # SEE-1771 §SPEC-001：重建测量腿同样只经 map_contract 具名正门。
        from .map_contract import measure_map_doc
        root = str(Path(project_root).resolve())
        recipe, error = build_recipe(Path(root))
        if error is not None:
            raise map_source.SelectionError(f"recipe unavailable: {error}")
        doc = map_source.load_map(path)
        targets = [str(Path(root) / f)
                   for f in (doc.get("target_files") or [])]
        if not targets:
            raise map_source.SelectionError("baseline missing target_files")
        tmp = map_source._unique_tmp(path)
        try:
            measure_map_doc(root, targets, recipe, attribution_out=tmp,
                            timeout_s=timeout_s)
            try:
                map_source.validate_refresh(map_source.load_map(path), map_source.load_map(tmp))
            except map_source.MutationSelectionError as e:
                if "suspected_instrumentation_intolerance" in str(e):
                    dp = map_source._persist_intolerance_draft(root, map_source.load_map(tmp))
                    if dp:
                        raise map_source.MutationSelectionError(
                            f"{e} | declaration draft: {dp}") from e
                raise
            os.replace(tmp, path)
        finally:
            Path(tmp).unlink(missing_ok=True)
        map_source._REGENERATED.add(key)
        map_source._record({"action": "regenerate", "map": path, "trigger": rel,
                 "wall_s": round(time.monotonic() - t0, 3), "ok": True})
        return True
    except Exception as e:  # noqa: BLE001
        map_source._record({"action": "regenerate", "map": path, "trigger": rel,
                 "ok": False, "error": str(e),
                 "wall_s": round(time.monotonic() - t0, 3)})
        return False
