"""`gqt gut run` —— 一级命令处理器（SEE-1706 M8 code-a；cli.py 只保留
注册行，本模块承载全部处理器逻辑，<800 行纪律）。

把统一执行入口（``gutexec.run_once`` / ``open_session`` / ``run_legs`` /
``Workspace``）包出一级命令——``gqt gut run`` 是 ``run_legs`` 与
``open_session`` 在 ``src/`` 里的第一个消费者（总计划 §三 落点 A /
§七 期 4）。执行形态（issue 定案）：

- 选面：``--tests`` 省略 = full 审计面（``res://tests/`` 递归）；显式
  条目接受 ``res://`` 路径或项目内文件系统路径（目录或 ``.gd``），可
  重复、可逗号分隔；项目根之外的路径具名拒绝。选面定义单源
  ``gutexec.Selection``，不另造一套按 ``.gutconfig.json`` 目录的选面。
- 脚本枚举复用既有 GUT 选面判据单源（``gutexec.face``，自
  ``measurement.classify`` 零行为搬移）：前缀（``.gutconfig.json`` 的
  ``prefix``，缺省 ``test_``）+ 递归规则（full 面恒递归/显式目录随
  ``include_subdirs``）+ ``tests.exclude`` 排除目录——mock/helper 之类
  非测试脚本不进面（§SPEC-002 ①）。
- 分片：脚本排序后均衡切 ``min(jobs, 脚本数)`` 片，计划确定并披露；
  ``--jobs`` 缺省请求 ``max(2, cpu//2)``（与并发闸容量同源公式），生效片数
  由性能预算计划给出；``--jobs 1`` 是单片串行。
- 通道：只有一片且冷通道可表达选面（full / 显式目录 / 单脚本）→ 冷通道
  （``Workspace.real`` + ``isolation="fresh"``——argv 与原生 ``gut_cmdln``
  直跑同形，对拍锚）；其余每片各建一个影子槽（``create_slot``）+ 常驻
  会话（``open_session``，注入 ``run_legs(session=...)``）。通道与原因
  逐片披露，不静默换道。
- 隔离：冷腿一次性 HOME/XDG/TMPDIR（``isolation="fresh"``）；常驻会话
  自带 per-process ``user://`` 隔离。引擎并发峰值由跨进程闸（锚真实仓
  根）钳制；槽在片结束后回收。
- 信封：``tool`` 恒 ``"gut.run"``，恰好四个基础键；退出码同契约——全部
  通过 0；测试失败 / 超时 / 拉起失败 / 零测试 / 引擎或 GUT 或项目根不可
  用 / 空选面 → 1（具名 JSON，零 traceback）；用法错（``--jobs`` < 1、
  ``gqt gut`` 不带子命令、未知旗标）→ 2（stdout 无 JSON）。引擎原始
  输出不进 stdout。
"""

from __future__ import annotations

import argparse
import os
import shutil
from pathlib import Path

from godot_qa_toolkit.gutexec import (BinaryConfigError, ColdSelectionUnsupportedError,
                      EquivalenceGate, InstrumentedLegColdOnlyError, LegSpec,
                      ResidentSlotRequiredError,
                      ResidentUnsupportedRequestError, RoutePolicy,
                      Selection, SlotProvisionError, Workspace,
                      WorkspaceMismatchError, create_slot, open_session,
                      run_legs)
from godot_qa_toolkit.gutexec import diagnostics as _diag
from godot_qa_toolkit.gutexec.engine import detect_binary_kind, slot_capacity
from godot_qa_toolkit.gutexec.face import collect_test_scripts, gutconfig_face

TOOL = "gut.run"
DEFAULT_TIMEOUT_S = 600

# 逐片原因码（shards[].reason 与 failures[].reason 同源）
_STATUS_REASONS = {
    "passed": "ok",
    "failed": "tests_failed",
    "timeout": "timeout",
    "launch_error": "launch_error",
    "not_run": "no_tests_ran",
    "run_error": "run_error",
    # SEE-1720 M-2：等槽上限具名状态透传（缺项会落 run_error）；
    # 内存上限已按 Owner 2026-12-09 09:05 裁决撤除
    "gate_wait_timeout": "gate_wait_timeout",
}

# SEE-1728 R-4（§SPEC-004）：run_error 形态下从腿 evidence 的 fatal_reason
# 提升到输出面（shards[].reason 与 failures[].reason）的具名词表——命中即
# 取代泛化 run_error，其余形态保持泛化词。
_RUN_ERROR_NAMED_TOKENS = ("host_exit_no_response",)


def _named_fatal_reason(result) -> "str | None":
    """§SPEC-004（R-4）：run_error 片的具名原因提升——evidence 的
    fatal_reason 命中具名词表时返回该词（输出里读得到），否则 None。"""
    if getattr(result, "status", None) != "run_error":
        return None
    fatal_reason = ((getattr(result, "evidence", None) or {})
                    .get("fatal_reason") or "")
    for token in _RUN_ERROR_NAMED_TOKENS:
        if token in fatal_reason:
            return token
    return None


# 中断收尾（SIGINT / SIGTERM，§SPEC-004 ⑤）：登记在跑的常驻会话——信号
# 处理器先停引擎，主线程展开后各片的 finally 回收槽与一次性目录。默认
# 的 SIGTERM 会立刻杀进程、把引擎留成孤儿，故在此接管。
_LIVE_SESSIONS: set = set()


def _abort_running_sessions() -> None:
    """信号收尾：关闭全部在跑的常驻会话（停引擎）。幂等、吞异常。"""
    for session in list(_LIVE_SESSIONS):
        try:
            session.close()
        except Exception:  # noqa: BLE001 — 中断路径不掩盖原始信号
            pass
        finally:
            _LIVE_SESSIONS.discard(session)


def _install_interrupt_handlers() -> dict:
    """安装 SIGINT / SIGTERM 处理器；返回原处理器供 finally 还原。"""
    import signal

    def _on_signal(signum, frame):
        _abort_running_sessions()
        if signum == signal.SIGTERM:
            raise SystemExit(128 + int(signum))
        raise KeyboardInterrupt()

    previous: dict = {}
    for signum in (signal.SIGINT, signal.SIGTERM):
        try:
            previous[signum] = signal.signal(signum, _on_signal)
        except (ValueError, OSError):
            pass  # 非主线程等不可安装环境：保留默认行为
    return previous


def _restore_interrupt_handlers(previous: dict) -> None:
    import signal

    for signum, handler in previous.items():
        try:
            signal.signal(signum, handler)
        except (ValueError, OSError):
            pass


class SelectionError(ValueError):
    """``--tests`` 选面条目不可用（越界 / 不存在 / 非目录或 .gd 形态）。

    具名拒绝出口：exit 1 域失败（不是 argparse 用法错）。"""


def gutrun_jobs_type(value: str) -> int:
    """``--jobs`` argparse 类型：整数且 >= 1；否则用法错（exit 2）。"""
    try:
        n = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"--jobs expects an integer, got {value!r}") from None
    if n < 1:
        raise argparse.ArgumentTypeError(
            f"--jobs must be >= 1 (got {n}; --jobs 1 is a single serial "
            f"shard)")
    return n


def _default_jobs() -> int:
    # §4.6 收敛（SEE-1803 第 3 轮）：默认宽度公式单源 perf（与并发闸容量
    # 同式）；env 不参与 gut 默认宽（显式 --jobs 经 perf 计划钳制）。
    from godot_qa_toolkit.gutexec import perf
    return perf.slot_capacity_decision("", os.cpu_count())


def _named_failure(msg: str, reason: str, detail: str | None = None,
                   extra_summary: dict | None = None) -> dict:
    summary = {"error": msg}
    if extra_summary:
        summary.update(extra_summary)
    entry = {"reason": reason}
    if detail:
        entry["detail"] = detail
    return {"tool": TOOL, "ok": False, "summary": summary,
            "failures": [entry]}


def _entry_res_and_fs(root: Path, raw: str) -> tuple[str, Path]:
    """``--tests`` 条目归一：res:// 路径或项目内文件系统路径 →
    (res:// 形态, 文件系统路径)。越界 / 不存在 / 形态不符具名拒绝。"""
    text = raw.strip()
    if text.startswith("res://"):
        fs = root / text[len("res://"):].lstrip("/")
    else:
        fs = Path(text).expanduser()
    if not fs.exists():
        raise SelectionError(f"selection path does not exist: {raw}")
    resolved = fs.resolve()
    root_resolved = root.resolve()
    if resolved != root_resolved and root_resolved not in resolved.parents:
        raise SelectionError(
            f"selection path outside the project root: {raw} "
            f"(project root: {root_resolved})")
    rel = resolved.relative_to(root_resolved).as_posix()
    prefix = "" if rel == "." else rel
    if resolved.is_dir():
        return f"res://{prefix}/" if prefix else "res://", resolved
    if resolved.suffix == ".gd":
        return f"res://{prefix}", resolved
    raise SelectionError(
        f"selection path must be a directory or a .gd script: {raw}")


def _normalize_selection(args: argparse.Namespace) -> tuple[
        str, list[tuple[str, Path]]]:
    """``--tests``（可重复、可逗号分隔）→ (面形态, 归一条目)。

    面：full（省略）/ dir（单目录）/ script（单脚本）/ scripts（其余）。
    冷通道可表达面 = full / dir / script。"""
    raws: list[str] = []
    for chunk in (args.tests or []):
        raws.extend(part for part in
                    (piece.strip() for piece in chunk.split(","))
                    if part)
    root = Path(args.project_root)
    entries = [_entry_res_and_fs(root, raw) for raw in raws]
    if not entries:
        return "full", []
    if len(entries) == 1:
        return ("dir" if entries[0][1].is_dir() else "script"), entries
    return "scripts", entries


def _enumerate_scripts(root: Path, face: str,
                       entries: list[tuple[str, Path]],
                       face_cfg: dict, excluded_dirs: list) -> list[str]:
    """选面 → 排序后的 res:// 脚本清单（分片与披露的唯一枚举源）。

    判据复用既有 GUT 选面单源（``gutexec.face``，自 ``measurement.classify``
    零行为搬移）：前缀匹配（``.gutconfig.json`` 的 ``prefix``，缺省
    ``test_``）+ 递归规则 + ``tests.exclude`` 排除目录——mock/helper 之类
    非测试脚本不进面。full 面恒递归（``res://tests/`` 单源契约，与冷通道
    ``-ginclude_subdirs`` 同形）；显式目录面随项目 ``include_subdirs``；
    ``.gd`` 精确条目按名收（用户显式点名）。"""
    if face == "full":
        forced = {**face_cfg, "include_subdirs": True}
        return collect_test_scripts(root, ["tests"], forced, excluded_dirs)
    if face == "script":
        return [entries[0][0]]
    if face == "dir":
        return collect_test_scripts(root, [entries[0][0]], face_cfg,
                                    excluded_dirs)
    dirs = [res for res, fs in entries if not fs.is_file()]
    named = [res for res, fs in entries if fs.is_file()]
    return sorted(set(named) | set(
        collect_test_scripts(root, dirs, face_cfg, excluded_dirs)))


def _cold_expressible(face: str, entries: list[tuple[str, Path]],
                      face_cfg: dict) -> bool:
    """单片冷通道是否可表达该选面（对拍锚）。

    full / 显式目录面可表达；单脚本面只有 ``res://tests/`` 内且前缀
    匹配的脚本可表达——冷通道按 ``-gdir=res://tests/`` + ``-gselect``
    词干选取（GUT 收集先按 ``-gprefix`` 过滤，见 gut_config/gut.gd），
    其余位置的脚本会误报零测试 → 改走常驻 ``add_script`` 精确面。"""
    if face in ("full", "dir"):
        return True
    if face != "script":
        return False
    res = entries[0][0]
    return (res.startswith("res://tests/")
            and Path(res).name.startswith(face_cfg["prefix"]))


def _plan_shards(scripts: list[str], jobs: int) -> list[dict]:
    """排序后均衡切 ``min(jobs, 脚本数)`` 片：每脚本恰好一片、并集等于
    选面；片数 <= 1 时不切（空清单由调用方先行具名拒绝）。"""
    n = len(scripts)
    k = max(1, min(jobs, n))
    base, extra = divmod(n, k)
    shards: list[dict] = []
    idx = 0
    for i in range(k):
        size = base + (1 if i < extra else 0)
        shards.append({"shard": i, "scripts": scripts[idx:idx + size]})
        idx += size
    return shards


def _classify_failure(exc: Exception) -> str:
    """片内异常 → 具名原因码（信封零 traceback 的分类出口）。

    按精确类型分类，不张冠李戴：具名 RuntimeError 子类逐个落位；
    ``FileNotFoundError`` 按语义分（GUT 入口脚本缺失 = ``gut_missing``，
    拉起期二进制消失 = ``engine_unavailable``）；一般 ``RuntimeError``
    只有 boot 语义才记 ``session_boot_failed``，其余如实 ``run_error``。
    """
    if isinstance(exc, InstrumentedLegColdOnlyError):
        return "instrumented_leg_cold_only"
    if isinstance(exc, ResidentSlotRequiredError):
        return "resident_slot_required"
    if isinstance(exc, ResidentUnsupportedRequestError):
        return "resident_request_unsupported"
    if isinstance(exc, WorkspaceMismatchError):
        return "workspace_mismatch"
    if isinstance(exc, BinaryConfigError):
        return "engine_unavailable"
    if isinstance(exc, SlotProvisionError):
        return "slot_provision_failed"
    if isinstance(exc, ColdSelectionUnsupportedError):
        return "cold_selection_unsupported"
    if isinstance(exc, FileNotFoundError):
        if "GUT runner not found" in str(exc):
            return "gut_missing"
        return "engine_unavailable"
    if isinstance(exc, PermissionError):
        return "engine_unavailable"
    if isinstance(exc, RuntimeError):
        return ("session_boot_failed" if "boot" in str(exc)
                else "run_error")
    return "run_error"


def _run_cold_shard(index: int, root: Path, timeout: int, face: str,
                    entry_res: list[str]) -> tuple:
    """冷通道单片（对拍锚）：真实根工作区 + 一次性隔离环境；argv 由
    ``Selection`` 投影，与原生 ``gut_cmdln`` 直跑同形。"""
    tests_glob = None if face == "full" else entry_res[0]
    led = run_legs(
        Workspace.real(str(root)),
        Selection(tests_glob=tests_glob, recurse=None),
        [LegSpec(label=f"shard-{index}", isolation="fresh",
                 mark_current_test=True)],
        policy=RoutePolicy(),
        equivalence=EquivalenceGate(),
        timeout_s=timeout,
        session=None)
    return led.legs[0], "cold", {}


def _run_resident_shard(index: int, shard: dict, root: Path, kind: str,
                        timeout: int) -> tuple:
    """常驻通道片：每片独立影子槽 + ``open_session`` 注入
    ``run_legs(session=...)``；**任何退出路径**（含建槽之后开会话失败）
    停引擎并回收槽。"""
    scripts = tuple(shard["scripts"])
    extras: dict = {}
    slot_dir = None
    session = None
    try:
        slot_dir, _stats = create_slot(str(root), kind)
        ws = Workspace.slot(project_root=str(root), slot_root=str(slot_dir),
                            kind=kind)
        session = open_session(ws, leg_timeout_s=timeout)
        _LIVE_SESSIONS.add(session)
        try:
            led = run_legs(
                ws, Selection(scripts=scripts, recurse=None),
                [LegSpec(label=f"shard-{index}", scripts=scripts,
                 mark_current_test=True)],
                policy=RoutePolicy(allow_resident=lambda spec: True),
                equivalence=EquivalenceGate(),
                timeout_s=timeout,
                session=session)
            result = led.legs[0]
        finally:
            try:
                session.close()
            except Exception as e:  # noqa: BLE001 — 收尾失败不吞腿结果
                extras["cleanup_error"] = f"session close failed: {e}"
            finally:
                _LIVE_SESSIONS.discard(session)
    finally:
        if slot_dir is not None:
            shutil.rmtree(slot_dir, ignore_errors=True)
    extras["boot_s"] = round(getattr(session, "boot_s", 0.0), 6)
    return result, "resident", extras


def _shard_record_fully_dropped(record: dict) -> bool:
    """§SPEC-003「等价情形」：预检把该片全部脚本剔除 = 这些脚本从不在选面
    里——本片不参与 ``ok`` 与 ``failures``（整次运行零测试才 fail-close）。
    只认稳健形态：剔除清单非空且覆盖该片全部脚本。"""
    dropped = record.get("scripts_dropped") or []
    return bool(dropped) and len(dropped) == len(record.get("scripts") or [])


def _run_shard(index: int, shard: dict, *, root: Path, kind: str,
               timeout: int, face: str, entry_res: list[str],
               cold: bool) -> tuple:
    """单片执行：路由 → 统一入口 →（记录, 拉起账, 具名失败条目）。
    片内任何异常转具名原因码，不外溢 traceback。"""
    channel = "cold" if cold else "resident"
    try:
        if cold:
            result, ch, extras = _run_cold_shard(index, root, timeout,
                                                 face, entry_res)
        else:
            result, ch, extras = _run_resident_shard(index, shard, root,
                                                     kind, timeout)
        record = {
            "shard": index,
            "scripts": list(shard["scripts"]),
            "channel": ch,
            "status": result.status,
            "reason": (_named_fatal_reason(result)
                       or _STATUS_REASONS.get(result.status, "run_error")),
            "tests_ran": result.tests_ran,
            "pass_count": result.pass_count,
            "fail_count": result.fail_count,
            "elapsed_s": result.elapsed_s,
            # 引擎实际执行的脚本（执行账权威源）——§SPEC-003 的「执行脚本
            # 并集」对拍用；缺权威源时为空列表（如实缺席，不猜）。
            "executed_scripts": sorted(result.executed_scripts or []),
            # pending/risky 档（GUT 汇总口径：tests_ran 可能比 pass+fail
            # 大一个 pending 档）——常驻片有测试级字段时披露，冷腿缺席。
            "pending_count": (
                ((result.evidence or {}).get("test_counts") or {})
                .get("pending")),
        }
        # SEE-1728 工作项 A：预检剔除清单只在有剔除时披露（全绿零键增量）。
        dropped = list((result.evidence or {}).get("scripts_dropped") or [])
        if dropped:
            record["scripts_dropped"] = dropped
        _land_shard_diagnostics(record, result, ch)
        record.update(extras)
        spawn = {"shard": index, "channel": ch,
                 "kind": "process" if ch == "cold" else "session",
                 "elapsed_s": result.elapsed_s}
        if ch == "resident":
            spawn["boot_s"] = extras.get("boot_s", 0.0)
        failures = ([] if _shard_record_fully_dropped(record)
                    else _shard_failures(index, result))
        return record, spawn, failures
    except Exception as exc:  # noqa: BLE001 — 具名分类出口（零 traceback）
        code = _classify_failure(exc)
        record = {"shard": index, "scripts": list(shard["scripts"]),
                  "channel": channel, "status": "run_error",
                  "reason": code, "tests_ran": None, "pass_count": None,
                  "fail_count": None, "elapsed_s": 0.0}
        spawn = {"shard": index, "channel": channel,
                 "kind": "process" if cold else "session", "error": code}
        return record, spawn, [{"shard": index, "reason": code,
                                "detail": str(exc)}]


def _land_shard_diagnostics(record: dict, result, channel: str) -> None:
    """§SPEC-009（工作项 G）：片记录的诊断落点（gutrun 适配器已并入——
    本 helper 只做落点与零键增量，解析与通道形态全在 gutexec 公用入口）。
    通道形态 = 冷通道分离两路 / 常驻合流腿日志。"""
    diags = _diag.gut_diagnostics(
        getattr(result, "stdout", "") or "",
        getattr(result, "stderr", "") or "",
        merged_output=(channel == "resident"))
    if diags:
        record["gut_diagnostics"] = diags


def _failed_pairs(result) -> tuple[list[tuple], set[str]]:
    """failed 片的 (脚本, 用例名) 对（丢弃无用例名者）与具体脚本用例名集
    （通配 ``*`` 不计入具体集）。"""
    pairs = [p for p in (result.failing_pairs or []) if p[1]]
    concrete = {name for script, name in pairs if script != "*"}
    return pairs, concrete


def _pair_entries(index: int, pairs: list[tuple],
                  concrete: set[str]) -> tuple[list[dict], set[str]]:
    """运行流归属条目：通配归属在具体归属在场时让位，同名去重。"""
    out: list[dict] = []
    seen: set[str] = set()
    for script, name in pairs:
        if script == "*" and name in concrete:
            continue
        if name in seen:
            continue
        out.append({"shard": index, "script": script, "test": name})
        seen.add(name)
    return out, seen


def _failed_shard_entries(index: int, result) -> list[dict]:
    """failed 片 → failures[] 条目：具体脚本归属 + Run Summary 通配归属
    （D2 去重）；无任何归属时回退为具名 ``tests_failed`` 条目。
    SEE-1717 §SPEC-015（GQT-001）：逐条附有界 detail（断言消息 + 引擎
    错误片段）——detail 按测试名归属，无明细的条目零键增量。"""
    pairs, concrete = _failed_pairs(result)
    out, seen = _pair_entries(index, pairs, concrete)
    for name in result.failing_tests or []:
        if name not in seen:
            out.append({"shard": index, "test": name})
            seen.add(name)
    if not out:
        out.append({"shard": index, "reason": "tests_failed"})
    from godot_qa_toolkit.gutexec.parse import extract_failure_details
    details = extract_failure_details(getattr(result, "stdout", "") or "",
                                      getattr(result, "stderr", "") or "")
    for entry in out:
        name = entry.get("test")
        d = details.get(name) if name else None
        if d:
            entry["detail"] = d
    return out


def _failure_detail_entry(index: int, result) -> list[dict]:
    """非 passed / failed 片（timeout / launch_error / not_run / run_error）
    → 带片号 + 原因码的条目；尾部 detail 截 400 字。run_error 片的具名
    原因（§SPEC-004 / R-4）与 shards[].reason 同源提升。"""
    detail = (result.tail or "").strip()[-400:]
    entry = {"shard": index,
             "reason": (_named_fatal_reason(result)
                        or _STATUS_REASONS.get(result.status, "run_error"))}
    if detail:
        entry["detail"] = detail
    return [entry]


def _shard_failures(index: int, result) -> list[dict]:
    """单片结果 → failures[] 条目：passed 无条目；failed 逐条带片号 + 脚本
    + 用例名；其余失败形态带片号 + 原因码。

    D2 归属去重：运行流归属（具体脚本）与 Run Summary 通配归属（``*``）
    是同一失败的两条账——同一用例名两者并在场时保留具体脚本条目；通配
    仅在该名无具体归属时保留（fail-close 回退不丢）。"""
    if result.status == "passed":
        return []
    if result.status == "failed":
        return _failed_shard_entries(index, result)
    return _failure_detail_entry(index, result)


def _sum_counts(records: list[dict], key: str) -> int | None:
    """总计：权威计数逐片求和；无任何权威源时如实缺席（None）。"""
    known = [r[key] for r in records if r[key] is not None]
    return sum(known) if known else None


def _gut_run_preflight(args: argparse.Namespace) -> tuple[
        Path, str, list[tuple[str, Path]]] | int:
    """前置校验（项目根 / 引擎二进制 / 选面归一 / 导入引导）——全部零拉起
    出口。失败直接 emit 具名信封并返回退出码；成功返回 (root, face,
    entries)。选面校验排在导入引导之前：选面不合法时不得先跑一次导入。"""
    from godot_qa_toolkit.cli_envelope import _emit
    from godot_qa_toolkit.cli_preflight import (_apply_godot_bin_or_contract,
                                _bootstrap_import_or_contract,
                                _godot_bin_ready,
                                _resolve_project_root_or_contract)

    rc = _resolve_project_root_or_contract(TOOL, args)
    if rc is not None:
        return rc
    rc = _apply_godot_bin_or_contract(TOOL, args)
    if rc is not None:
        return rc
    root = Path(args.project_root)
    _cmd, ready, issue = _godot_bin_ready(root)
    if not ready:
        return _emit(_named_failure(
            f"godot binary not found or not executable: {issue or _cmd}",
            "engine_unavailable", issue))
    try:
        face, entries = _normalize_selection(args)
    except SelectionError as exc:
        return _emit(_named_failure(str(exc), "selection_invalid",
                                    str(exc)))
    rc = _bootstrap_import_or_contract(TOOL, args)
    if rc is not None:
        return rc
    return root, face, entries


def _gut_run_plan(args: argparse.Namespace, root: Path, face: str,
                  entries: list[tuple[str, Path]]) -> tuple[
                      list[dict], str, bool, list[str], dict] | int:
    """GUT 入口检查 → 选面枚举 → 分片计划 → 通道路由判据。空选面 / GUT
    缺失具名拒绝并返回退出码；成功返回 (shards, kind, cold_single,
    entry_res, face_cfg)。"""
    from godot_qa_toolkit.cli_envelope import _emit

    gut_fs = root / "addons" / "gut" / "gut_cmdln.gd"
    if not gut_fs.is_file():
        return _emit(_named_failure(
            f"GUT runner not found: {gut_fs}", "gut_missing", str(gut_fs)))
    from godot_qa_toolkit.measurement.classify import tests_exclude_entries
    face_cfg = gutconfig_face(root)
    excluded_dirs, _excluded_features = tests_exclude_entries(str(root))
    scripts = _enumerate_scripts(root, face, entries, face_cfg,
                                 excluded_dirs)
    if not scripts:
        return _emit(_named_failure(
            "empty selection: no test scripts matched the requested face "
            "(the full audit face scans res://tests/ recursively; "
            "mock/helper files without the configured test prefix and "
            "tests.exclude dirs do not enter the face)",
            "empty_selection", None,
            {"selection": {"face": face,
                           "tests": [res for res, _ in entries]}}))
    jobs = args.jobs if args.jobs is not None else _default_jobs()
    # SEE-1802 2B（§2.5 gut run 行）：分片数由 perf 计划给（显式/默认
    # `--jobs` 都受动态上限封顶，原始请求进 effective.requested 披露）；
    # `plan.jobs_requested` 既有键含义不动（summary 侧仍取 args.jobs）。
    from godot_qa_toolkit.gutexec import perf as _perf
    perf_plan = _perf.resolve_entry_plan("gut_run", {
        "entry": "gut_run", "units": {"shard": max(1, int(jobs))},
        "requested_jobs": max(1, int(jobs)),
        "timeout_s": gutrun_timeout(args),
        "project_root": str(root)})
    planned = max(1, int((perf_plan.get("run", {}).get("shards") or {})
                         .get("shard") or jobs))
    shards = _plan_shards(scripts, planned)
    kind = detect_binary_kind()
    cold_single = (len(shards) == 1
                   and _cold_expressible(face, entries, face_cfg))
    entry_res = [res for res, _ in entries]
    return shards, kind, cold_single, entry_res, face_cfg, perf_plan


def gutrun_timeout(args: argparse.Namespace) -> int:
    """gut run 超时（默认 600）——perf 请求与腿超时同源。"""
    return int(getattr(args, "timeout", 0) or 600)


def _execute_shards(shards: list[dict], *, root: Path, kind: str,
                    timeout: int, face: str, entry_res: list[str],
                    cold: bool,
                    perf_plan: "dict | None" = None) -> tuple:
    """一次 `runplan.execute_run` 编排全部分片腿，按真实生效并发扇出并投影。

    路线甲：保留 `_plan_shards`/`cold_single` 路由与对外 summary、退出码、
    失败语义；真实预算由外层 `_perf.hold`（或 runplan 原生 `_lease_scope`）
    持有，runplan 按 `explicit_batch_sizes` 切腿并按生效宽并发调度。
    SIGINT：收尾（停引擎 + 回收槽）后给具名 JSON 出口。"""
    import contextlib
    import threading

    from godot_qa_toolkit import runplan
    from godot_qa_toolkit.cli_envelope import _emit
    from godot_qa_toolkit.gutexec import RunResult, perf as _perf

    records: list[dict | None] = [None] * len(shards)
    spawns: list[dict | None] = [None] * len(shards)
    failures: list[dict] = []
    units = tuple(f"gut_shard_unit_{i}" for i in range(len(shards)))
    unit_to_idx = {u: i for i, u in enumerate(units)}
    projected: dict[int, tuple] = {}
    lock = threading.Lock()

    def _cold_runner(request, scripts, pre_run_hook_res=None, **kw):
        idx = unit_to_idx.get(str(scripts[0])) if scripts else None
        if idx is None:
            raise RuntimeError(f"unknown shard unit token: {scripts}")
        shard = shards[idx]
        rec, spawn, shard_failures = _run_shard(
            shard["shard"], shard, root=root, kind=kind,
            timeout=int(request.timeout_s), face=face,
            entry_res=entry_res, cold=cold)
        with lock:
            projected[idx] = (rec, spawn, shard_failures)
        # runplan 只对 timeout 切半、对 gate_wait_timeout/engine_slot_denied 软重试；
        # 对外「每片一次、原具名原因投影」契约要求回传非重试状态、原始 rec 走 projected。
        st = rec.get("status")
        rp_status = ("passed" if st == "passed"
                     else ("failed" if st == "failed" else "run_error"))
        rc_raw = rec.get("rc")
        return RunResult(
            status=rp_status,
            rc=(0 if st == "passed"
                else (1 if rc_raw is None else int(rc_raw))),
            stdout="", stderr="", tail="",
            tests_ran=rec.get("tests_ran"),
            pass_count=rec.get("pass_count"),
            fail_count=rec.get("fail_count"),
            elapsed_s=rec.get("elapsed_s", 0.0))

    granted = int(((perf_plan or {}).get("effective") or {}).get("granted")
                  or ((perf_plan or {}).get("run", {}).get("shards", {})
                      .get("shard") or len(shards)))
    eff_parallel = max(1, min(len(shards), granted))
    waves = -(-len(shards) // max(1, eff_parallel))
    renew_budget = max(60, int(timeout) * waves + 60 * max(1, len(shards)))
    spec = runplan.RunSpec(
        kind=runplan.RunKind.GUT_ASSERT, units=units,
        data_needs=runplan.DataNeeds(probe_mode="none"),
        project_root=str(root),
        context={"shards": len(shards), "cold": cold, "face": face})
    opts = runplan.RunOptions(
        channel="cold", parallelism=eff_parallel, bail=False,
        explicit_batch_sizes=tuple(1 for _ in units))
    scope = _perf.hold(perf_plan) if perf_plan is not None \
        else contextlib.nullcontext()
    previous_handlers = _install_interrupt_handlers()
    try:
        with scope as h:
            runplan.execute_run(
                spec, opts, timeout_s=timeout, renew_budget_s=renew_budget,
                project_root=str(root),
                adapters=runplan.RunAdapters(
                    cold_batch_runner=_cold_runner))
            if perf_plan is not None:
                _perf.note_command_perf_block(h.disclosure())
        for idx, shard in enumerate(shards):
            if idx in projected:
                rec, spawn, shard_failures = projected[idx]
            else:
                rec = {"shard": idx, "scripts": list(shard["scripts"]),
                       "channel": "cold" if cold else "resident",
                       "status": "run_error", "reason": "no_shard_execution",
                       "tests_ran": None, "pass_count": None,
                       "fail_count": None, "elapsed_s": 0.0}
                spawn = {"shard": idx, "channel": rec["channel"],
                         "kind": "process" if cold else "session",
                         "error": "no_shard_execution"}
                shard_failures = [{"shard": idx,
                                   "reason": "no_shard_execution"}]
            records[idx], spawns[idx] = rec, spawn
            failures.extend(shard_failures)
    except KeyboardInterrupt:
        _abort_running_sessions()
        return _emit(_named_failure(
            "run interrupted by SIGINT (engines stopped, slots reclaimed)",
            "interrupted"))
    finally:
        _restore_interrupt_handlers(previous_handlers)
    return records, spawns, failures


def _run_summary(args: argparse.Namespace, face: str,
                 entries: list[tuple[str, Path]], face_cfg: dict,
                 shards: list[dict], records: list[dict],
                 spawns: list[dict]) -> dict:
    """统一信封的 summary：selection / plan / concurrency / totals /
    shards / spawns（+ §SPEC-027：GUT 诊断拍平透传，无诊断零键增量；
    perf 披露块由核心执行层经 perf 登记单点投影，§SPEC-023）。"""
    summary = {
        "selection": {
            "face": face,
            "tests": [res for res, _ in entries],
            "recursion": (True if face == "full" else
                          face_cfg["include_subdirs"]
                          if face == "dir" else None),
        },
        "plan": {"jobs_requested": args.jobs,
                 "shards": [{"shard": s["shard"],
                             "scripts": list(s["scripts"])}
                            for s in shards]},
        "concurrency": {"shard_count": len(shards),
                        "gate_capacity": slot_capacity()},
        "totals": {"tests_ran": _sum_counts(records, "tests_ran"),
                   "pass_count": _sum_counts(records, "pass_count"),
                   "fail_count": _sum_counts(records, "fail_count")},
        "shards": records,
        "spawns": spawns,
    }
    gut_diags = []
    for record in records:
        for diag in record.get("gut_diagnostics") or []:
            gut_diags.append({"shard": record["shard"], **diag})
    if gut_diags:
        summary["gut_diagnostics"] = gut_diags
    return summary


def cmd_gut_run(args: argparse.Namespace) -> int:
    """`gqt gut run` 处理器：前置校验（全部零拉起出口）→ 选面归一 →
    枚举与分片 → 通道路由并行执行 → 统一信封。SEE-1802 2B：分片按
    perf 计划切、在飞 ≤ 生效宽；预算失败具名信封（exit 1、单 JSON、
    `failures[0].reason` 短码）。"""
    from godot_qa_toolkit.cli_envelope import _emit
    from godot_qa_toolkit.gutexec import perf as _perf

    pre = _gut_run_preflight(args)
    if isinstance(pre, int):
        return pre
    root, face, entries = pre
    try:
        plan = _gut_run_plan(args, root, face, entries)
        if isinstance(plan, int):
            return plan
        shards, kind, cold_single, entry_res, face_cfg, perf_plan = plan
        executed = _execute_shards(
            shards, root=root, kind=kind, timeout=args.timeout, face=face,
            entry_res=entry_res, cold=cold_single, perf_plan=perf_plan)
    except (_perf.BudgetWaitTimeoutError, _perf.BudgetUnavailableError) as e:
        code = ("budget_wait_timeout"
                if isinstance(e, _perf.BudgetWaitTimeoutError)
                else "budget_unavailable")
        return _emit(_named_failure(f"gut run budget refused: {e}", code,
                                    str(e)))
    if isinstance(executed, int):
        return executed
    records, spawns, failures = executed
    # SEE-1728 工作项 A「等价情形」：全剔片（预检把该片脚本全部剔出）不参与
    # ok 判定；整次运行一个测试都没跑（无有效片）才是 not_run fail-close。
    active = [r for r in records if not _shard_record_fully_dropped(r)]
    ok = bool(active) and all(r["status"] == "passed" for r in active)
    if not active:
        # SEE-1728 R-3：整次运行零测试（所有片被剔空）→ ok=false 时
        # failures[] 逐片给 not_run 条目，读输出的人看得到原因（与冷通道
        # 同形态 no_tests_ran）；部分片被剔、其余通过时仍为 []。
        failures = [{"shard": r["shard"], "reason": "no_tests_ran"}
                    for r in records]
    summary = _run_summary(args, face, entries, face_cfg, shards, records,
                           spawns)
    return _emit({"tool": TOOL, "ok": ok, "summary": summary,
                  "failures": failures})
