#!/usr/bin/env python3
"""SEE-1695 §SPEC-017 运行态门（2026-12-05 Owner 裁决后仅 standalone）：
逐条独立进程、一遍、分片加聚合；代码拷贝只读检查与 selftest 已随裁决
移除（§SPEC-030/032 obsolete，不留死代码）。order 模式此前已删。

结构沿 `KingOfLikes-Godot/tests/ci/see1613_isolation_runner.py`（只读
参考），红集身份为 pytest nodeid；进 CI 真机门（§SPEC-033）。

- standalone（唯一模式，SEE-1695 §SPEC-017 2026-12-05 裁决）：每条
  标记用例（`-m real_godot` 收集面）独进程冷跑——全新 HOME/XDG/TMPDIR
  + 记账 shim 引擎（每进程一份引擎账）。每条用例引擎账 > 0（只有
  `--version` 探测的具名披露）；模板冻结后快照一致；克隆与模板无同
  inode 文件；用例前后 GQT_* 键与登记全局零差异（探针
  `-p tests.ci.isolation_probe`）。
- rc>0 而 junit 无红 = run_error（退出码与红集矛盾，不得静默绿）。
- 分片（§SPEC-031）：`--plan-file`（nodeid→耗时秒表）+ `--shards N` +
  `--shard-id i`（i 从 0 起）按耗时 LPT 均衡，每条用例恰好一片；
  `--aggregate` 校验并集恰好一次；run-root 强制 /tmp 下且不与 project
  root 重叠。代码拷贝只读检查与 selftest 已随 2026-12-05 裁决移除
  （§SPEC-030/032 obsolete，不留死代码）；order 模式此前已删。

纯函数合同面（junit 红集 / 分片汇总 / 引擎账分类 / shim 文本）
在 `tests/ci/isolation_contracts.py`（tidy 拆分，判定语义零变化）；
本模块再导出其全部名字，导入面不变。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from tests.ci.isolation_contracts import (
    aggregate_standalone,
    classify_run_error,
    duration_balanced_plan,
    engine_account_classify,
    parse_junit_red_set,
    reconcile_g6,
    select_shard_from_plan,
    shim_script_text,
)
# junit_nodeid 仅作再导出（isolation_runner 单测的导入面；运行器自身经
# parse_junit_red_set 间接使用、不直接调用）——`as` 同名形式是显式
# 再导出约定，标注意图、避免被静态扫描当成未使用 import。
from tests.ci.isolation_contracts import junit_nodeid as junit_nodeid

IGNORE_COPY = {".git", ".pytest_cache", "task-ctx", ".githooks", ".github",
               ".claude", ".grepai", ".vscode", "__pycache__", "bazel-*"}
_GATE_DIR_PREFIX = "see1684-gate-"


# ───────────────────────────── 运行时辅助 ─────────────────────────────


def _user_site_dir() -> str:
    import site

    try:
        return site.getusersitepackages()
    except Exception:
        return ""


def _git_head(project_root: Path) -> str:
    try:
        return subprocess.run(
            ["git", "-C", str(project_root), "rev-parse", "HEAD"],
            capture_output=True, text=True, timeout=30).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return "none"


def provision_run_root(project_root: Path, run_root: Path) -> str:
    """/tmp 真副本（无 .git、无硬链接——copytree 按内容复制），每次重建
    （幂等，无 stale 复用面）；返回交付头 sha 供披露。"""
    head = _git_head(project_root)
    if run_root.exists():
        shutil.rmtree(run_root)
    run_root.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix=".see1684-prov-", dir=str(
        run_root.parent)))
    target = tmp / run_root.name
    shutil.copytree(project_root, target, symlinks=True,
                    ignore=shutil.ignore_patterns(*IGNORE_COPY))
    os.rename(target, run_root)
    tmp.rmdir()
    (run_root / ".see1684-run-root.json").write_text(json.dumps(
        {"head_sha": head}, ensure_ascii=False), encoding="utf-8")
    return head


def collect_marked_nodeids(run_root: Path, env: dict, timeout: int) -> list:
    """`pytest tests/ -m real_godot --collect-only` 的 nodeid 收集面
    （非 -q 模式输出 nodeid 行）。SEE-1695 §SPEC-017（CI 真机门）：
    收集进程 rc≠0 时具名失败并携带 stderr 尾迹——静默短收集会让位置
    分片切片为空、覆盖缺口被吞（第七轮 CI 实证）。"""
    argv = [sys.executable, "-m", "pytest", "tests/", "-m", "real_godot",
            "--collect-only", "-p", "no:cacheprovider"]
    proc = subprocess.run(argv, capture_output=True, text=True,
                          cwd=str(run_root), env=env, timeout=timeout)
    nodeids = [ln.strip() for ln in proc.stdout.splitlines()
               if ln.strip().startswith("tests/") and "::" in ln]
    if proc.returncode != 0:
        raise SystemExit(
            f"collection rc={proc.returncode} (nodeids={len(nodeids)}) "
            f"— stderr tail: {proc.stderr[-400:]}")
    if not nodeids:
        raise SystemExit(f"collection produced no marked nodeids: "
                         f"rc={proc.returncode} {proc.stderr[-300:]}")
    return nodeids


def _base_gate_env() -> dict:
    """进程 env 之上：剥继承的 GQT_*（防测试/产品开关漏进被测进程）。"""
    return {k: v for k, v in os.environ.items() if not k.startswith("GQT_")}


def _gate_tmp_root() -> str:
    """门目录根（§SPEC-037 可注入）：缺省 /tmp——固定落 /tmp 是有意的
    （宿主会清自己的 warm TMPDIR，中途被删会让 shim 探测与账本写入
    失败）；快车道单测经 GQT_GATE_TMP_ROOT 注入 pytest tmp_path，不再
    往 /tmp 留 see1684-gate-* 目录；真机 CLI（不设该键）行为不变。"""
    return os.environ.get("GQT_GATE_TMP_ROOT") or "/tmp"


def _iso_home(env: dict, tag: str) -> None:
    home = tempfile.mkdtemp(prefix=f"{_GATE_DIR_PREFIX}{tag}-",
                            dir=_gate_tmp_root())
    env["HOME"] = home
    env["XDG_DATA_HOME"] = os.path.join(home, ".xdg", "data")
    env["XDG_CONFIG_HOME"] = os.path.join(home, ".xdg", "config")
    env["XDG_CACHE_HOME"] = os.path.join(home, ".xdg", "cache")
    env["TMPDIR"] = os.path.join(home, ".tmp")
    os.makedirs(env["XDG_DATA_HOME"], exist_ok=True)
    os.makedirs(env["XDG_CONFIG_HOME"], exist_ok=True)
    os.makedirs(env["TMPDIR"], exist_ok=True)


def _collect_env(run_root: Path) -> dict:
    env = _base_gate_env()
    env["PYTHONPATH"] = os.pathsep.join(
        [str(run_root / "src")] + ([_user_site_dir()] if _user_site_dir()
                                   else []))
    if os.environ.get("GQT_FORMS_GUT_DIR"):
        env["GQT_FORMS_GUT_DIR"] = os.environ["GQT_FORMS_GUT_DIR"]
    if os.environ.get("GQT_GODOT_BIN"):
        env["GQT_GODOT_BIN"] = os.environ["GQT_GODOT_BIN"]
    return env


class GateDirs:
    """单条 (子)命令的账本/账面/shim 工件目录。固定落 `/tmp` 根——宿主
    会清自己的 warm TMPDIR，中途被删会让 shim 探测/账本写入失败。"""

    def __init__(self, tag: str, real_godot: str = ""):
        self.tag = tag
        self.real_godot = real_godot
        self.root = Path(tempfile.mkdtemp(prefix=_GATE_DIR_PREFIX + tag,
                                          dir=_gate_tmp_root()))

    def shim(self, name: str, ledger: Path) -> Path:
        shim = self.root / f"godot-accounting-{name}"
        shim.write_text(shim_script_text(self.real_godot, str(ledger)),
                        encoding="utf-8")
        shim.chmod(0o755)
        return shim

    def ledger(self, name: str) -> Path:
        return self.root / f"engine-ledger-{name}.jsonl"

    def g6_ledger(self, name: str) -> Path:
        """统一层拉起账（§SPEC-004）：本条用例进程内 engine 原语的
        attempt/result JSON 行。开关（GQT_G6_LEDGER）只在本门环境注入，
        常规运行零写入。"""
        return self.root / f"g6-unified-{name}.jsonl"

    def probe_report(self, name: str) -> Path:
        return self.root / f"probe-{name}.jsonl"

    def junit(self, name: str) -> Path:
        return self.root / f"junit-{name}.xml"


def _pytest_env(run_root: Path, dirs: GateDirs, name: str, real_godot: str,
                probe: bool = True) -> dict:
    env = _base_gate_env()
    _iso_home(env, name.replace("/", "_")[:60])
    usersite = _user_site_dir()
    pythonpath = [str(run_root / "src")]
    if usersite:
        pythonpath.append(usersite)
    env["PYTHONPATH"] = os.pathsep.join(pythonpath)
    env["GQT_GODOT_BIN"] = str(dirs.shim(name, dirs.ledger(name)))
    env["GQT_G6_LEDGER"] = str(dirs.g6_ledger(name))
    if os.environ.get("GQT_FORMS_GUT_DIR"):
        env["GQT_FORMS_GUT_DIR"] = os.environ["GQT_FORMS_GUT_DIR"]
    if probe:
        env["GQT_ISOLATION_REPORT"] = str(dirs.probe_report(name))
    return env


def _run_pytest(run_root: Path, env: dict, targets: list, junit: Path,
                timeout: int, extra: list) -> subprocess.CompletedProcess:
    argv = [sys.executable, "-m", "pytest", "-m", "real_godot", "-q",
            "-p", "no:cacheprovider", "-p", "tests.ci.isolation_probe",
            "--junitxml", str(junit), "-o", "junit_family=xunit1"]
    argv += list(extra) + list(targets)
    return subprocess.run(argv, capture_output=True, text=True,
                          cwd=str(run_root), env=env, timeout=timeout)


def read_probe_report(report_path: Path) -> dict:
    """探针账本 → G4/G5 判定面（违规逐条具名 + 用例观察数）。"""
    out = {"g5_violations": [], "g4_violations": [], "cases_observed": 0,
           "template_wrapped": False}
    if not report_path.is_file():
        out["g4_violations"].append("probe report missing")
        return out
    for line in report_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        rec = json.loads(line)
        kind = rec.get("kind")
        if kind == "case":
            out["cases_observed"] += 1
            if rec.get("env_diff") or rec.get("globals_diff"):
                out["g5_violations"].append(
                    {"nodeid": rec.get("nodeid"), "env": rec.get("env_diff"),
                     "globals": rec.get("globals_diff")})
        elif kind == "template" and not rec.get("ok"):
            out["g4_violations"].append(
                {"template": rec.get("root"), "changed": rec.get("changed")})
        elif kind == "clone-inode" and not rec.get("ok"):
            out["g4_violations"].append(
                {"clone": rec.get("clone"), "shared_inodes":
                    rec.get("shared")})
        elif kind == "session-start":
            out["template_wrapped"] = True
    return out


def _probe_missing_err(report: dict, executed: set) -> "str | None":
    if not report["template_wrapped"]:
        return "probe not active (template wrap missing)"
    if report["cases_observed"] != len(executed):
        return (f"probe/junit case mismatch: probe={report['cases_observed']} "
                f"junit={len(executed)}")
    return None


def _engine_ledger(path: Path) -> list:
    if not path.is_file():
        return []
    return [ln for ln in path.read_text(encoding="utf-8").splitlines()
            if ln.strip()]


# ──────────────────────────────── standalone ────────────────────────────────


def _standalone_record(nodeid, proc, junit, ledger, report, wall, timed_out,
                       g6_unified=None):
    red, executed, junit_err = parse_junit_red_set(junit)
    err = classify_run_error(proc.returncode, timed_out, red, junit_err)
    probe = read_probe_report(report)
    probe_err = _probe_missing_err(probe, executed)
    if probe_err and not err:
        err = probe_err
    engine_lines = _engine_ledger(ledger)
    account = engine_account_classify(engine_lines)
    g6_violations = reconcile_g6(
        engine_lines, _engine_ledger(g6_unified) if g6_unified else [])
    tail = ""
    if (red or err) and proc is not None:
        tail = ((proc.stderr or "") + (proc.stdout or ""))[-600:]
    rec = {"nodeid": nodeid, "red": red, "rc": proc.returncode,
           "wall_s": wall, "timeout": timed_out, "run_error": err,
           "collected": nodeid in executed, "engine": account,
           "g5_violations": probe["g5_violations"],
           "g4_violations": probe["g4_violations"],
           "g6_violations": g6_violations, "output_tail": tail}
    return rec


def _run_standalone_slice(args, run_root: Path, nodeids: list, head: str,
                          shard_path: Path, prefix: str = ""):
    if not nodeids:
        # SEE-1695 §SPEC-017：空切片 = 收集面与分片计划错位（覆盖缺口），
        # 静默 rc=0 会让覆盖缺口被吞（第七轮 CI 实证）——fail-loud。
        print(f"EMPTY-SLICE: shard {args.shard_id} got no cases to run "
              f"(collection/plan mismatch)", file=sys.stderr)
        return 2
    dirs = GateDirs(f"sa{args.shard_id}", real_godot=args.godot)
    records = []
    for i, nodeid in enumerate(nodeids, 1):
        name = f"sa-{i:02d}"
        junit, ledger = dirs.junit(name), dirs.ledger(name)
        report = dirs.probe_report(name)
        env = _pytest_env(run_root, dirs, name, args.godot)
        t0 = time.monotonic()
        timed_out = False
        proc = None
        try:
            proc = _run_pytest(run_root, env, [nodeid], junit,
                               args.timeout, [])
        except subprocess.TimeoutExpired:
            timed_out = True
        wall = round(time.monotonic() - t0, 1)
        rec = _standalone_record(nodeid, proc, junit, ledger, report, wall,
                                 timed_out,
                                 g6_unified=dirs.g6_ledger(name))
        flag = ""
        if rec["run_error"]:
            flag = f" run_error={rec['run_error']}"
        elif rec["red"]:
            flag = f" red={rec['red'][:2]}"
        elif rec["engine"]["total"] == 0:
            flag = " engine_ledger_zero"
        elif rec["engine"]["version_only"]:
            flag = " engine_version_only"
        elif rec["g6_violations"]:
            flag = f" g6={len(rec['g6_violations'])}"
        print(f"{prefix}[{i}/{len(nodeids)}] {nodeid} rc={rec['rc']} "
              f"wall={wall} engine={rec['engine']['total']}{flag}",
              flush=True)
        records.append(rec)
    # SEE-1702 返修①：输出文件父目录（含多层）不存在时先建——否则全部
    # 用例跑完才在写分片文件时 FileNotFoundError 白跑（CI 的 mkdir 只保
    # 障 CI 用法，本机一条命令用法没有这一步）。
    shard_path.parent.mkdir(parents=True, exist_ok=True)
    shard_path.write_text(json.dumps(
        {"doc": "see1695-standalone-shard/1", "shard_id": args.shard_id,
         "head_sha": head, "records": records}, ensure_ascii=False,
        indent=1), encoding="utf-8")
    print(f"{prefix}shard written: {shard_path.name}")
    bad = [r for r in records if r["red"] or r["timeout"] or r["run_error"]
           or not r["collected"] or r["engine"]["total"] == 0
           or r["g6_violations"]]
    for r in bad:
        why = f" reds={len(r['red'])}" if r["red"] else ""
        if r["run_error"]:
            why += f" err={r['run_error']}"
        if r["g6_violations"]:
            why += f" g6={r['g6_violations']}"
        print(f"{prefix}BATCH_FAIL: {r['nodeid']}{why}", file=sys.stderr)
    return 1 if bad else 0


def _standalone_shard_path(args) -> Path:
    return Path(f"{args.out}.sa-{args.shard_id}.json")


def _plan_shards(plan_file: str, nodeids: list, shards: int) -> \
        tuple[list, dict]:
    """均衡分片计划（§SPEC-031）：plan-file 显式给出时**必须存在且为
    合法 JSON 的 nodeid→耗时表对象**——缺文件、坏 JSON 或非对象（如
    数组）均具名拒绝（rc=2，与运行器 REFUSAL 同形态，不得静默退缺省
    权重）；耗时表缺项具名列出（非致命，缺项走 30s 缺省权重）。
    分片数 < 1 具名拒绝（不裸 traceback）。plan-file 缺省（None/空）
    时全部用缺省权重。返回（全量分片计划, 耗时表）。"""
    durations: dict = {}
    if plan_file:
        pf = Path(plan_file)
        if not pf.is_file():
            print(f"REFUSAL: plan file missing: {plan_file}",
                  file=sys.stderr)
            raise SystemExit(2)
        try:
            durations = json.loads(pf.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            print(f"REFUSAL: plan file is not valid JSON: {plan_file} "
                  f"({exc})", file=sys.stderr)
            raise SystemExit(2) from exc
        if not isinstance(durations, dict):
            print(f"REFUSAL: plan file is not a JSON object "
                  f"(nodeid→duration table): {plan_file}",
                  file=sys.stderr)
            raise SystemExit(2)
        missing_weights = [n for n in nodeids if n not in durations]
        if missing_weights:
            print(f"PLAN: missing durations for {len(missing_weights)} "
                  f"nodeid(s), using default 30s: "
                  f"{missing_weights[:5]}", file=sys.stderr)
    try:
        return duration_balanced_plan(nodeids, durations, shards), durations
    except ValueError as exc:
        print(f"REFUSAL: shard plan invalid: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc


def _load_shard_plan(plan_file: str, nodeids: list, shards: int,
                     shard_id: int) -> tuple[list, dict]:
    """取一片（§SPEC-031/034）：按 _plan_shards 计划后选 shard_id；
    片号越界具名拒绝（rc=2，不裸 traceback）。"""
    plan, durations = _plan_shards(plan_file, nodeids, shards)
    try:
        return select_shard_from_plan(plan, shard_id), durations
    except ValueError as exc:
        print(f"REFUSAL: shard plan invalid: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc


def _finish_aggregate(args, nodeids: list) -> int:
    """聚合既有分片文件（§SPEC-031/034 同一退出门）：缺分片/重复/缺口
    具名拒绝；输出行与 CI 完全一致。"""
    out_path = Path(args.out)
    shards = sorted(out_path.parent.glob(out_path.name + ".sa-*.json"))
    if not shards:
        print("AGG_FAIL: no standalone shard files found", file=sys.stderr)
        return 2
    doc, err = aggregate_standalone(nodeids, shards)
    if err:
        print(f"AGG_FAIL: {err}", file=sys.stderr)
        return 2
    doc["shards"] = [sp.name for sp in shards]
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(doc, ensure_ascii=False, indent=1),
                        encoding="utf-8")
    s = doc["summary"]
    print(f"nodeids={s['nodeids']}, failed={s['failed']}, "
          f"timeout={s['timeout']}, run_error={s['run_error']}, "
          f"engine_ledger_zero={s['engine_ledger_zero']}, "
          f"not_collected={s['not_collected']}, "
          f"version_only={s['version_only_named']}, "
          f"g5={s['g5_violations']}, g4={s['g4_violations']}, "
          f"g6={s['g6_violations']}")
    for v in doc["version_only_named_list"][:10]:
        print("VERSION_ONLY:", v, file=sys.stderr)
    for v in doc["g6_violation_list"][:10]:
        print("G6_VIOLATION:", v, file=sys.stderr)
    return 0 if (s["failed"] == 0 and s["timeout"] == 0
                 and s["run_error"] == 0
                 and s["engine_ledger_zero"] == 0
                 and s["not_collected"] == 0
                 and s["g5_violations"] == 0
                 and s["g4_violations"] == 0
                 and s["g6_violations"] == 0) else 1


def _run_all_parallel(args, source_run_root: Path, nodeids: list,
                      head: str) -> int:
    """§SPEC-034 本机并行跑：不带片号参数时按耗时表分片，线程池并行
    起独立进程各跑一片（每片独立 run-root 冷拷贝），跑完自动聚合——
    分片文件、聚合与退出门和 CI 完全一致。并发数缺省
    min(shards, CPU 核数)，可由 --jobs 指定。"""
    import types
    from concurrent.futures import ThreadPoolExecutor

    plan, _durations = _plan_shards(getattr(args, "plan_file", None),
                                    nodeids, args.shards)
    jobs = getattr(args, "jobs", None) or min(args.shards,
                                              os.cpu_count() or 4)
    print(f"parallel: {args.shards} shards, jobs={jobs}")
    base = Path(args.run_root).resolve()
    project_root = Path(args.project_root).resolve()

    def run_shard(i: int, cases: list) -> int:
        rr = base / f"shard-{i:02d}"
        provision_run_root(project_root, rr)
        ns = types.SimpleNamespace(**{**vars(args), "shard_id": i})
        return _run_standalone_slice(ns, rr, cases, head,
                                     _standalone_shard_path(ns),
                                     prefix=f"[sa{i}] ")

    with ThreadPoolExecutor(max_workers=jobs) as ex:
        futures = [ex.submit(run_shard, i, cases)
                   for i, cases in enumerate(plan)]
        shard_rcs = [f.result() for f in futures]
    bad = [i for i, rc in enumerate(shard_rcs) if rc != 0]
    if bad:
        print(f"shard rc != 0: {bad}", file=sys.stderr)
    return _finish_aggregate(args, nodeids)


def cmd_standalone(args) -> int:
    run_root = Path(args.run_root).resolve()
    head = provision_run_root(Path(args.project_root).resolve(), run_root)
    nodeids = collect_marked_nodeids(run_root, _collect_env(run_root),
                                     max(args.timeout, 300))
    if args.aggregate:
        return _finish_aggregate(args, nodeids)
    if getattr(args, "shard_id", None) is None:
        # §SPEC-034：不带片号 = 本机一条命令并行跑完整遍
        return _run_all_parallel(args, run_root, nodeids, head)
    shard_path = _standalone_shard_path(args)
    shard_cases, durations = _load_shard_plan(
        getattr(args, "plan_file", None), nodeids,
        args.shards, args.shard_id)
    return _run_standalone_slice(args, run_root, shard_cases, head,
                                 shard_path)


def run_root_refusal(run_root: Path, project_root: Path) -> "str | None":
    """run_root 与 project_root 的重叠守卫（双向）：相等、任一方是另一
    方的祖先都拒绝——project 在 run_root 之内时，provision 的 rmtree 会
    连项目副本一起删掉（复核 F1）；`/tmp` 前置由调用方另行把关。"""
    if run_root == project_root or project_root in run_root.parents \
            or run_root in project_root.parents:
        return (f"run root {run_root} overlaps project root "
                f"{project_root}")
    return None


# ──────────────────────────────────── main ────────────────────────────────────


def _add_common(ap):
    ap.add_argument("--project-root", default=".")
    ap.add_argument("--godot", default=os.environ.get("GQT_GODOT_BIN", ""),
                    help="真引擎路径（缺省取 GQT_GODOT_BIN）")
    ap.add_argument("--run-root", default=os.environ.get(
        "SEE1684_RUN_ROOT", "/tmp/see1684-gate"))
    ap.add_argument("--out", required=True)
    ap.add_argument("--timeout", type=int, default=600)


def _build_parser() -> "argparse.ArgumentParser":
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    ps = sub.add_parser("standalone")
    _add_common(ps)
    ps.add_argument("--plan-file", default=None,
                    help="nodeid→耗时秒 JSON（缺省全按 30s 缺省权重）")
    ps.add_argument("--shards", type=int, default=8,
                    help="分片总数（与 --shard-id 配合取本片）")
    ps.add_argument("--shard-id", type=int, default=None,
                    help="本作业分片序号（从 0 起；缺省 = 不带片号，"
                         "§SPEC-034 本机并行跑完整遍）")
    ps.add_argument("--jobs", type=int, default=None,
                    help="并行跑的并发数（缺省 min(shards, CPU 核数)）")
    ps.add_argument("--aggregate", action="store_true")
    return ap


def main(argv=None) -> int:
    args = _build_parser().parse_args(argv)
    if not args.godot:
        print("REFUSAL: engine path required (--godot or GQT_GODOT_BIN)",
              file=sys.stderr)
        return 2
    project_root = Path(args.project_root).resolve()
    run_root = Path(args.run_root).resolve()
    if Path("/tmp").resolve() not in run_root.parents:
        print(f"REFUSAL: run root {run_root} not under /tmp", file=sys.stderr)
        return 2
    overlap = run_root_refusal(run_root, project_root)
    if overlap:
        print(f"REFUSAL: {overlap}", file=sys.stderr)
        return 2
    return cmd_standalone(args)


if __name__ == "__main__":
    sys.exit(main())
