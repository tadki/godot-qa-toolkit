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
- 脚本枚举复用既有选面递归判据（不另写收集语义）：full 面恒递归
  （res://tests/ 单源契约，SEE-1623 H1）；显式目录面的递归随项目
  ``.gutconfig.json#include_subdirs``（``gutexec.resident`` 的单源
  ``_project_include_subdirs``——GUT 目录收集在引擎侧按同一配置执行）。
- 分片：脚本排序后均衡切 ``min(jobs, 脚本数)`` 片，计划确定并披露；
  ``--jobs`` 缺省 ``max(2, cpu//2)``（与并发闸容量同源公式）；
  ``--jobs 1`` 是单片串行。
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
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .gutexec import (BinaryConfigError, ColdSelectionUnsupportedError,
                      EquivalenceGate, LegSpec, RoutePolicy, Selection,
                      SlotProvisionError, Workspace, create_slot,
                      open_session, run_legs)
from .gutexec.engine import detect_binary_kind, slot_capacity
from .gutexec.resident import _project_include_subdirs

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
}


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
    # 与并发闸容量同源公式（engine.slot_capacity / mutation executor 同式）。
    return max(2, (os.cpu_count() or 2) // 2)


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


def _res_of(root: Path, path: Path) -> str:
    return "res://" + path.resolve().relative_to(
        root.resolve()).as_posix()


def _enumerate_scripts(root: Path, face: str,
                       entries: list[tuple[str, Path]]) -> list[str]:
    """选面 → 排序后的 res:// 脚本清单（分片与披露的唯一枚举源）。

    递归判据与既有选面单源一致：full 面恒递归（res://tests/）；显式
    目录面随项目 ``.gutconfig.json#include_subdirs``；``.gd`` 精确条目
    即其自身。引擎侧 GUT 收集按同一配置执行。"""
    found: set[str] = set()

    def _scan(base: Path, recurse: bool) -> None:
        it = base.rglob("*.gd") if recurse else base.glob("*.gd")
        for path in it:
            if path.is_file():
                found.add(_res_of(root, path))

    if face == "full":
        tests_dir = root / "tests"
        if tests_dir.is_dir():
            _scan(tests_dir, True)
    else:
        for _res, fs in entries:
            if fs.is_file():
                found.add(_res_of(root, fs))
            else:
                _scan(fs, _project_include_subdirs(str(root)))
    return sorted(found)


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
    """片内异常 → 具名原因码（信封零 traceback 的分类出口）。"""
    if isinstance(exc, FileNotFoundError):
        return "gut_missing"
    if isinstance(exc, BinaryConfigError):
        return "engine_unavailable"
    if isinstance(exc, SlotProvisionError):
        return "slot_provision_failed"
    if isinstance(exc, ColdSelectionUnsupportedError):
        return "cold_selection_unsupported"
    if isinstance(exc, RuntimeError):
        return "session_boot_failed"
    return "run_error"


def _run_cold_shard(index: int, root: Path, timeout: int, face: str,
                    entry_res: list[str]) -> tuple:
    """冷通道单片（对拍锚）：真实根工作区 + 一次性隔离环境；argv 由
    ``Selection`` 投影，与原生 ``gut_cmdln`` 直跑同形。"""
    tests_glob = None if face == "full" else entry_res[0]
    led = run_legs(
        Workspace.real(str(root)),
        Selection(tests_glob=tests_glob, recurse=None),
        [LegSpec(label=f"shard-{index}", isolation="fresh")],
        policy=RoutePolicy(),
        equivalence=EquivalenceGate(),
        timeout_s=timeout,
        session=None)
    return led.legs[0], "cold", {}


def _run_resident_shard(index: int, shard: dict, root: Path, kind: str,
                        timeout: int) -> tuple:
    """常驻通道片：每片独立影子槽 + ``open_session`` 注入
    ``run_legs(session=...)``；任何退出路径停引擎并回收槽。"""
    scripts = tuple(shard["scripts"])
    slot_dir, _stats = create_slot(str(root), kind)
    ws = Workspace.slot(project_root=str(root), slot_root=str(slot_dir),
                        kind=kind)
    session = open_session(ws, leg_timeout_s=timeout)
    extras: dict = {}
    try:
        try:
            led = run_legs(
                ws, Selection(scripts=scripts, recurse=None),
                [LegSpec(label=f"shard-{index}", scripts=scripts)],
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
        shutil.rmtree(slot_dir, ignore_errors=True)
    extras["boot_s"] = round(getattr(session, "boot_s", 0.0), 6)
    return result, "resident", extras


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
            "reason": _STATUS_REASONS.get(result.status, "run_error"),
            "tests_ran": result.tests_ran,
            "pass_count": result.pass_count,
            "fail_count": result.fail_count,
            "elapsed_s": result.elapsed_s,
        }
        record.update(extras)
        spawn = {"shard": index, "channel": ch,
                 "kind": "process" if ch == "cold" else "session",
                 "elapsed_s": result.elapsed_s}
        if ch == "resident":
            spawn["boot_s"] = extras.get("boot_s", 0.0)
        return record, spawn, _shard_failures(index, result)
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


def _shard_failures(index: int, result) -> list[dict]:
    """单片结果 → failures[] 条目：测试失败逐条带片号 + 脚本 + 用例名；
    其余失败形态带片号 + 原因码。

    D2 归属去重：运行流归属（具体脚本）与 Run Summary 通配归属（``*``）
    是同一失败的两条账——同一用例名两者并在场时保留具体脚本条目；通配
    仅在该名无具体归属时保留（fail-close 回退不丢）。"""
    if result.status == "passed":
        return []
    if result.status == "failed":
        pairs = [p for p in (result.failing_pairs or []) if p[1]]
        concrete = {name for script, name in pairs if script != "*"}
        out: list[dict] = []
        seen: set[str] = set()
        for script, name in pairs:
            if script == "*" and name in concrete:
                continue
            if name in seen:
                continue
            out.append({"shard": index, "script": script, "test": name})
            seen.add(name)
        for name in result.failing_tests or []:
            if name not in seen:
                out.append({"shard": index, "test": name})
                seen.add(name)
        if not out:
            out.append({"shard": index, "reason": "tests_failed"})
        return out
    detail = (result.tail or "").strip()[-400:]
    entry = {"shard": index,
             "reason": _STATUS_REASONS.get(result.status, "run_error")}
    if detail:
        entry["detail"] = detail
    return [entry]


def _sum_counts(records: list[dict], key: str) -> int | None:
    """总计：权威计数逐片求和；无任何权威源时如实缺席（None）。"""
    known = [r[key] for r in records if r[key] is not None]
    return sum(known) if known else None


def cmd_gut_run(args: argparse.Namespace) -> int:
    """`gqt gut run` 处理器：前置校验（全部零拉起出口）→ 选面归一 →
    枚举与分片 → 通道路由并行执行 → 统一信封。"""
    from .cli import (_apply_godot_bin_or_contract,
                      _bootstrap_import_or_contract, _emit,
                      _godot_bin_ready, _resolve_project_root_or_contract)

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
    rc = _bootstrap_import_or_contract(TOOL, args)
    if rc is not None:
        return rc
    gut_fs = root / "addons" / "gut" / "gut_cmdln.gd"
    if not gut_fs.is_file():
        return _emit(_named_failure(
            f"GUT runner not found: {gut_fs}", "gut_missing", str(gut_fs)))
    try:
        face, entries = _normalize_selection(args)
    except SelectionError as exc:
        return _emit(_named_failure(str(exc), "selection_invalid",
                                    str(exc)))
    scripts = _enumerate_scripts(root, face, entries)
    if not scripts:
        return _emit(_named_failure(
            "empty selection: no test scripts matched the requested face "
            "(the full audit face scans res://tests/ recursively)",
            "empty_selection", None,
            {"selection": {"face": face,
                           "tests": [res for res, _ in entries]}}))
    jobs = args.jobs if args.jobs is not None else _default_jobs()
    shards = _plan_shards(scripts, jobs)
    kind = detect_binary_kind()
    cold_single = len(shards) == 1 and face != "scripts"
    entry_res = [res for res, _ in entries]

    records: list[dict | None] = [None] * len(shards)
    spawns: list[dict | None] = [None] * len(shards)
    failures: list[dict] = []
    with ThreadPoolExecutor(max_workers=len(shards)) as pool:
        futures = [
            pool.submit(_run_shard, shard["shard"], shard, root=root,
                        kind=kind, timeout=args.timeout, face=face,
                        entry_res=entry_res, cold=cold_single)
            for shard in shards]
        for idx, fut in enumerate(futures):
            records[idx], spawns[idx], shard_failures = fut.result()
            failures.extend(shard_failures)

    ok = all(r["status"] == "passed" for r in records)
    summary = {
        "selection": {
            "face": face,
            "tests": [res for res, _ in entries],
            "recursion": (True if face == "full" else
                          _project_include_subdirs(str(root))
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
    return _emit({"tool": TOOL, "ok": ok, "summary": summary,
                  "failures": failures})
