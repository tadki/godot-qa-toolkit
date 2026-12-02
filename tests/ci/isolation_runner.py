#!/usr/bin/env python3
"""SEE-1684 M4 §SPEC-016 运行态门（G1–G5）：standalone / order / selftest。

结构照 `KingOfLikes-Godot/tests/ci/see1613_isolation_runner.py`（只读
参考），红集身份换成 pytest nodeid；只进 QA/交付头，不进现有 CI。

- standalone（G1/G4/G5）：每条标记用例（`-m real_godot` 收集面）独进程
  冷跑——全新 HOME/XDG/TMPDIR + 记账 shim 引擎（每进程一份引擎账）。
  每条用例引擎账 > 0（只有 `--version` 探测的具名披露）；模板冻结后
  快照一致；克隆与模板无同 inode 文件；用例前后 GQT_* 键与登记全局
  零差异（探针 `-p tests.ci.isolation_probe`）。
- order（G2/G4/G5）：标记面正/逆序各 2 轮；每轮按文件分片（--slice
  i:n），片内单 pytest 进程按轮方向执行——同进程顺序依赖由红集跨轮
  一致性（红集按 nodeid）与 G5 进程内泄漏观察兜住。
- selftest（G3）：负对照四向咬合——污染对（os.environ 直写 / 断言
  清洁）由运行器写进 run 副本（交付树零注入）：受害单跑绿 → 合跑红
  且具名受害 → 中性化回绿 → 污染单跑绿。
- rc>0 而 junit 无红 = run_error（退出码与红集矛盾，不得静默绿）。
- 长跑分片：--slice <i>:<n> + --aggregate（每条用例每轮恰好一次覆盖，
  重复/缺口 exit 2）；run-root 强制 /tmp 下且不与 project root 重叠。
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
import xml.etree.ElementTree as ET
from pathlib import Path

ROUNDS = ("forward1", "forward2", "reverse1", "reverse2")
IGNORE_COPY = {".git", ".pytest_cache", "task-ctx", ".githooks", ".github",
               ".claude", ".grepai", ".vscode", "__pycache__"}
_GATE_DIR_PREFIX = "see1684-gate-"


# ───────────────────────── 纯函数（devtools 合同面） ─────────────────────────


def junit_nodeid(tc) -> str:
    """junit testcase → nodeid：从 classname 点分路径推导（模块段 = 到
    首个 `test_*` 段为止，其后为类链）+ name（参数化括号 / bdd 场景名
    在 name 里保留）。不能用 file 属性——pytest-bdd 场景项的 file 指向
    pytest_bdd 包内 scenario.py，不是测试模块。"""
    name = tc.get("name") or ""
    cls = (tc.get("classname") or "").split(".")
    module_segs, class_segs = cls, []
    for i, seg in enumerate(cls):
        if seg.startswith("test_"):
            module_segs, class_segs = cls[:i + 1], cls[i + 1:]
            break
    file = "/".join(module_segs) + ".py"
    parts = [file] + class_segs + ([name] if name else [])
    return "::".join(parts)


def parse_junit_red_set(junit_path: Path) -> tuple[list, set, "str | None"]:
    """(排序红集, 执行面 nodeid 集, 具名错误|None)。红 = failure/error。"""
    if not junit_path.is_file():
        return [], set(), f"junit missing: {junit_path.name}"
    try:
        root = ET.parse(junit_path).getroot()
    except ET.ParseError as exc:
        return [], set(), f"junit parse error: {exc}"
    red, executed = [], set()
    for tc in root.iter("testcase"):
        nid = junit_nodeid(tc)
        executed.add(nid)
        if tc.find("failure") is not None or tc.find("error") is not None:
            red.append(nid)
    return sorted(red), executed, None


def classify_run_error(rc, timed_out, red, junit_err) -> "str | None":
    """非零退出码必须能被红集归因：rc>0 而 junit 无红 = run_error。"""
    if timed_out:
        return "timeout"
    if junit_err:
        return junit_err
    if isinstance(rc, int) and rc < 0:
        return f"signal {-rc}"
    if isinstance(rc, int) and rc > 0 and not red:
        return f"unattributed rc={rc}: junit reports no reds"
    return None


def order_diff_summary(rounds: dict) -> tuple[list, int]:
    """正逆序 diff = 前两轮红集并集与后两轮并集的对称差；
    A/A 不稳定 = 同向两轮红集不等的次数（纯函数）。"""
    def _pairs(r):
        return {tuple(p) for p in (r.get("red_pairs") or [])}
    fwd = _pairs(rounds["forward1"]) | _pairs(rounds["forward2"])
    rev = _pairs(rounds["reverse1"]) | _pairs(rounds["reverse2"])
    diff = sorted(fwd ^ rev)
    aa_unstable = (_pairs(rounds["forward1"]) != _pairs(rounds["forward2"])) \
        + (_pairs(rounds["reverse1"]) != _pairs(rounds["reverse2"]))
    return diff, aa_unstable


def _load_shard_records(shards: list, key: str):
    """跨分片按 key（nodeid 或 (round,nodeid)）恰好一次；违规返回 None。"""
    recs = []
    seen: dict = {}
    for sp in shards:
        doc = json.loads(Path(sp).read_text(encoding="utf-8"))
        for r in doc["records"]:
            k = (r["round"], r["nodeid"]) if key == "round-nodeid" \
                else r[key]
            if k in seen:
                print(f"AGG_FAIL: duplicate {k} across shards: "
                      f"{seen[k]} and {sp.name}", file=sys.stderr)
                return None
            seen[k] = sp.name
            recs.append(r)
    return recs, seen


def aggregate_standalone(all_nodeids: list, shard_paths: list):
    """standalone 分片汇总：nodeid 恰好出现一次（重复/缺口 → 具名错）；
    collected=false（未出现在 junit 执行面）计入 not_collected——理论
    假绿通道必须具名（复核 F2）。"""
    loaded = _load_shard_records(shard_paths, "nodeid")
    if loaded is None:
        return None, "duplicate nodeid across shards"
    recs, seen = loaded
    missing = [n for n in all_nodeids if n not in seen]
    if missing:
        return None, f"missing {len(missing)} (e.g. {missing[:3]})"
    by_nid = {r["nodeid"]: r for r in recs}
    results = [by_nid[n] for n in all_nodeids]
    failed = [r["nodeid"] for r in results if r["red"]]
    timeouts = [r["nodeid"] for r in results if r["timeout"]]
    run_errors = [f"{r['nodeid']}: {r['run_error']}" for r in results
                  if r["run_error"]]
    zero_engine = [r["nodeid"] for r in results
                   if r.get("engine", {}).get("total", 0) == 0]
    not_collected = [r["nodeid"] for r in results if not r["collected"]]
    version_only = [r["nodeid"] for r in results
                    if r.get("engine", {}).get("version_only")]
    g5 = [f"{r['nodeid']}: {v}" for r in results for v in
          r.get("g5_violations", [])]
    g4 = [f"{r['nodeid']}: {v}" for r in results for v in
          r.get("g4_violations", [])]
    doc = {"doc": "see1684-standalone/1",
           "summary": {"nodeids": len(all_nodeids),
                       "missing": 0, "failed": len(failed),
                       "timeout": len(timeouts),
                       "run_error": len(run_errors),
                       "engine_ledger_zero": len(zero_engine),
                       "not_collected": len(not_collected),
                       "version_only_named": len(version_only),
                       "g5_violations": len(g5), "g4_violations": len(g4)},
           "nodeids": results,
           "failed_list": failed[:40], "run_error_list": run_errors[:20],
           "engine_ledger_zero_list": zero_engine[:40],
           "not_collected_list": not_collected[:40],
           "version_only_named_list": version_only[:40],
           "g5_violation_list": g5[:20], "g4_violation_list": g4[:20]}
    return doc, None


def build_slice(items: list, spec: "str | None") -> list:
    """`<idx>:<count>` 切片；count<=0 = 全量；坏 spec 具名 ValueError。"""
    if not spec:
        return list(items)
    try:
        idx, batch = (int(x) for x in spec.split(":"))
    except ValueError as exc:
        raise ValueError(f"bad --slice spec: {spec!r}") from exc
    if batch <= 0:
        return list(items)
    return list(items[idx * batch:(idx + 1) * batch])


def engine_account_classify(entries: list) -> dict:
    """引擎账：total=账本条数；real=非 --version 拉起；version_only=
    有账但全为 --version 探测（具名披露面）。"""
    real = [e for e in entries if "--version" not in e]
    return {"total": len(entries), "real": len(real),
            "version_only": bool(entries) and not real}


def shim_script_text(real_godot: str, ledger_path: str) -> str:
    """记账 shim：`#exec` 行（防 inject._kind_of_executable 判 win64）、
    引擎账逐条落账本、末行 exec 真引擎。真引擎与账本路径**烘焙进脚本**——
    产品内部以净化 env 拉引擎（isolated_godot_env），靠环境变量传递会在
    子进程里丢路径（G1 引擎账会全空）。"""
    return ("#!/bin/sh\n"
            "#exec\n"
            'printf \'%s\\t%s\\t%s\\n\' "$(date +%s%N)" "$$" "$*" '
            f'>> {json.dumps(ledger_path)}\n'
            f'exec {json.dumps(real_godot)} "$@"\n')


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
    （-q 模式输出的是逐文件计数摘要，不是 nodeid 行）。"""
    argv = [sys.executable, "-m", "pytest", "tests/", "-m", "real_godot",
            "--collect-only", "-p", "no:cacheprovider"]
    proc = subprocess.run(argv, capture_output=True, text=True,
                          cwd=str(run_root), env=env, timeout=timeout)
    nodeids = [ln.strip() for ln in proc.stdout.splitlines()
               if ln.strip().startswith("tests/") and "::" in ln]
    if not nodeids:
        raise SystemExit(f"collection produced no marked nodeids: "
                         f"rc={proc.returncode} {proc.stderr[-300:]}")
    return nodeids


def _base_gate_env() -> dict:
    """进程 env 之上：剥继承的 GQT_*（防测试/产品开关漏进被测进程）。"""
    return {k: v for k, v in os.environ.items() if not k.startswith("GQT_")}


def _iso_home(env: dict, tag: str) -> None:
    home = tempfile.mkdtemp(prefix=f"{_GATE_DIR_PREFIX}{tag}-", dir="/tmp")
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
                                          dir="/tmp"))

    def shim(self, name: str, ledger: Path) -> Path:
        shim = self.root / f"godot-accounting-{name}"
        shim.write_text(shim_script_text(self.real_godot, str(ledger)),
                        encoding="utf-8")
        shim.chmod(0o755)
        return shim

    def ledger(self, name: str) -> Path:
        return self.root / f"engine-ledger-{name}.jsonl"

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


def _standalone_record(nodeid, proc, junit, ledger, report, wall, timed_out):
    red, executed, junit_err = parse_junit_red_set(junit)
    err = classify_run_error(proc.returncode, timed_out, red, junit_err)
    probe = read_probe_report(report)
    probe_err = _probe_missing_err(probe, executed)
    if probe_err and not err:
        err = probe_err
    account = engine_account_classify(_engine_ledger(ledger))
    tail = ""
    if (red or err) and proc is not None:
        tail = ((proc.stderr or "") + (proc.stdout or ""))[-600:]
    rec = {"nodeid": nodeid, "red": red, "rc": proc.returncode,
           "wall_s": wall, "timeout": timed_out, "run_error": err,
           "collected": nodeid in executed, "engine": account,
           "g5_violations": probe["g5_violations"],
           "g4_violations": probe["g4_violations"], "output_tail": tail}
    return rec


def _run_standalone_slice(args, run_root: Path, nodeids: list, head: str,
                          shard_path: Path):
    dirs = GateDirs(f"sa{(args.slice or 'all').replace(':', '-')}",
                    real_godot=args.godot)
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
                                 timed_out)
        flag = ""
        if rec["run_error"]:
            flag = f" run_error={rec['run_error']}"
        elif rec["red"]:
            flag = f" red={rec['red'][:2]}"
        elif rec["engine"]["total"] == 0:
            flag = " engine_ledger_zero"
        elif rec["engine"]["version_only"]:
            flag = " engine_version_only"
        print(f"[{i}/{len(nodeids)}] {nodeid} rc={rec['rc']} "
              f"wall={wall} engine={rec['engine']['total']}{flag}",
              flush=True)
        records.append(rec)
    shard_path.write_text(json.dumps(
        {"doc": "see1684-standalone-shard/1", "slice": args.slice,
         "head_sha": head, "records": records}, ensure_ascii=False,
        indent=1), encoding="utf-8")
    print(f"shard written: {shard_path.name}")
    bad = [r for r in records if r["red"] or r["timeout"] or r["run_error"]
           or not r["collected"] or r["engine"]["total"] == 0]
    for r in bad:
        print(f"BATCH_FAIL: {r['nodeid']} reds={len(r['red'])} "
              f"err={r['run_error']}", file=sys.stderr)
    return 1 if bad else 0


def _standalone_shard_path(args) -> Path:
    tag = (args.slice or "all").replace(":", "-")
    return Path(f"{args.out}.sa-{tag}.json")


def cmd_standalone(args) -> int:
    run_root = Path(args.run_root).resolve()
    head = provision_run_root(Path(args.project_root).resolve(), run_root)
    nodeids = collect_marked_nodeids(run_root, _collect_env(run_root),
                                     max(args.timeout, 300))
    shard_path = _standalone_shard_path(args)
    if args.aggregate:
        out_path = Path(args.out)
        shards = sorted(out_path.parent.glob(
            out_path.name + ".sa-*.json"))
        if not shards:
            print("AGG_FAIL: no standalone shard files found",
                  file=sys.stderr)
            return 2
        doc, err = aggregate_standalone(
            collect_marked_nodeids(run_root, _collect_env(run_root),
                                   max(args.timeout, 300)), shards)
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
              f"g5={s['g5_violations']}, g4={s['g4_violations']}")
        for v in doc["version_only_named_list"][:10]:
            print("VERSION_ONLY:", v, file=sys.stderr)
        return 0 if (s["failed"] == 0 and s["timeout"] == 0
                     and s["run_error"] == 0
                     and s["engine_ledger_zero"] == 0
                     and s["not_collected"] == 0
                     and s["g5_violations"] == 0
                     and s["g4_violations"] == 0) else 1
    sliced = build_slice(nodeids, args.slice)
    return _run_standalone_slice(args, run_root, sliced, head, shard_path)


# ────────────────────────────────── order ──────────────────────────────────


def _order_targets(nodeids: list, files: list, round_name: str) -> list:
    """片内轮序：正序 = 收集序，逆序 = 全链倒置（文件与用例一并倒序）。"""
    ordered = [nid for f in files for nid in nodeids
               if nid.split("::", 1)[0] == f]
    return list(reversed(ordered)) if round_name.startswith("reverse") \
        else ordered


def _run_order_unit(args, run_root: Path, round_name: str, targets: list,
                    head: str) -> int:
    slice_tag = (args.slice or "all").replace(":", "-")
    dirs = GateDirs(f"ord-{round_name}-{slice_tag}", real_godot=args.godot)
    name = f"ord-{round_name}"
    junit, report = dirs.junit(name), dirs.probe_report(name)
    env = _pytest_env(run_root, dirs, name, args.godot)
    t0 = time.monotonic()
    timed_out = False
    proc = None
    try:
        proc = _run_pytest(run_root, env, targets, junit, args.timeout, [])
    except subprocess.TimeoutExpired:
        timed_out = True
    wall = round(time.monotonic() - t0, 1)
    red, executed, junit_err = parse_junit_red_set(junit)
    err = classify_run_error(proc.returncode, timed_out, red, junit_err)
    probe = read_probe_report(report)
    probe_err = _probe_missing_err(probe, executed)
    errs = ([err] if err else []) + ([probe_err] if probe_err else [])
    records = [{"round": round_name, "nodeid": n, "red": (n in red),
                "collected": n in executed} for n in targets]
    shard = Path(f"{args.out}.ord-{round_name}-{slice_tag}.json")
    shard.write_text(json.dumps(
        {"doc": "see1684-order-shard/1", "round": round_name,
         "slice": args.slice, "head_sha": head, "records": records,
         "red": red, "red_pairs": [tuple(r) for r in red],
         "executed": sorted(executed), "run_errors": errs,
         "g5_violations": probe["g5_violations"],
         "g4_violations": probe["g4_violations"],
         "wall_s": wall}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[{round_name}/{slice_tag}] red={len(red)} "
          f"executed={len(executed)} errors={len(errs)} wall={wall} "
          f"shard={shard.name}", flush=True)
    return 1 if (errs or red or any(not r["collected"] for r in records)) \
        else 0


def cmd_order(args) -> int:
    run_root = Path(args.run_root).resolve()
    head = provision_run_root(Path(args.project_root).resolve(), run_root)
    env = _collect_env(run_root)
    nodeids = collect_marked_nodeids(run_root, env, max(args.timeout, 300))
    if args.aggregate:
        return _aggregate_order(args, run_root, nodeids)
    files = build_slice(sorted({n.split("::", 1)[0] for n in nodeids}),
                        args.slice)
    if args.round == "all":
        rc = 0
        for round_name in ROUNDS:
            targets = _order_targets(nodeids, files, round_name)
            rc = max(rc, _run_order_unit(args, run_root, round_name,
                                         targets, head))
        return rc
    targets = _order_targets(nodeids, files, args.round)
    return _run_order_unit(args, run_root, args.round, targets, head)


def aggregate_order_docs(shard_docs: list, nodeids: list):
    """order 分片汇总（纯函数）：每轮每 nodeid 恰好一次；collected=false
    计入 not_collected（复核 F2）。返回 (doc, err|None)。"""
    run_errors, g5, g4 = [], [], []
    by_round: dict = {r: {"red_pairs": [], "records": []} for r in ROUNDS}
    seen_pairs: dict = {}
    shard_names = []
    for doc in shard_docs:
        shard_names.append(doc.get("shard_name", "?"))
        rname = doc["round"]
        if rname not in by_round:
            return None, f"unknown round {rname}"
        run_errors += [f"{rname}: {e}" for e in doc["run_errors"]]
        g5 += [f"{rname}: {v['nodeid']}" for v in doc["g5_violations"]]
        g4 += [f"{rname}: {json.dumps(v, ensure_ascii=False)}"
               for v in doc["g4_violations"]]
        by_round[rname]["red_pairs"] += doc["red_pairs"]
        for rec in doc["records"]:
            k = (rec["round"], rec["nodeid"])
            if k in seen_pairs:
                return None, f"duplicate {k} across shards"
            seen_pairs[k] = True
            by_round[rname]["records"].append(rec)
    missing_rounds = [r for r in ROUNDS if not by_round[r]["records"]]
    if missing_rounds:
        return None, f"rounds missing: {missing_rounds}"
    by_round_nodeid: dict = {}
    for r in ROUNDS:
        for rec in by_round[r]["records"]:
            by_round_nodeid.setdefault(rec["nodeid"], {})[r] = rec
    missing = sorted(
        nid for nid in nodeids
        if len(by_round_nodeid.get(nid, {})) != len(ROUNDS))
    not_collected = sorted(
        f"{rec['round']}: {rec['nodeid']}"
        for r in ROUNDS for rec in by_round[r]["records"]
        if not rec["collected"])
    diff, aa_unstable = order_diff_summary(by_round)
    red_face = sorted({tuple(p) for r in ROUNDS
                       for p in by_round[r]["red_pairs"]})
    out = {"doc": "see1684-order/1", "rounds": list(ROUNDS),
           "shards": shard_names,
           "summary": {"nodeids": len(nodeids),
                       "missing": len(missing),
                       "forward_reverse_diff": len(diff),
                       "aa_unstable": aa_unstable,
                       "run_error": len(run_errors),
                       "red_face": len(red_face),
                       "not_collected": len(not_collected),
                       "g5_violations": len(g5), "g4_violations": len(g4)},
           "missing_list": missing[:40],
           "not_collected_list": not_collected[:40],
           "diff_list": [list(d) for d in diff[:60]],
           "red_face_list": [list(p) for p in red_face[:20]],
           "run_error_list": run_errors[:20], "g5_violation_list": g5[:20],
           "g4_violation_list": g4[:20]}
    return out, None


def _aggregate_order(args, run_root: Path, nodeids: list) -> int:
    out_path = Path(args.out)
    shards = sorted(out_path.parent.glob(out_path.name + ".ord-*.json"))
    if not shards:
        print("AGG_FAIL: no order shard files found", file=sys.stderr)
        return 2
    shard_docs = []
    for sp in shards:
        doc = json.loads(sp.read_text(encoding="utf-8"))
        doc["shard_name"] = sp.name
        shard_docs.append(doc)
    doc, err = aggregate_order_docs(shard_docs, nodeids)
    if err:
        print(f"AGG_FAIL: {err}", file=sys.stderr)
        return 2
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(doc, ensure_ascii=False, indent=1),
                        encoding="utf-8")
    s = doc["summary"]
    print(f"nodeids={s['nodeids']}, missing={s['missing']}, "
          f"forward_reverse_diff={s['forward_reverse_diff']}, "
          f"aa_unstable={s['aa_unstable']}, run_error={s['run_error']}, "
          f"red_face={s['red_face']}, not_collected={s['not_collected']}, "
          f"g5={s['g5_violations']}, g4={s['g4_violations']}")
    for d in doc["diff_list"][:10]:
        print("DIFF:", d, file=sys.stderr)
    for m in doc["missing_list"][:10]:
        print("MISSING:", m, file=sys.stderr)
    for nc in doc["not_collected_list"][:10]:
        print("NOT_COLLECTED:", nc, file=sys.stderr)
    return 0 if (s["missing"] == 0 and s["forward_reverse_diff"] == 0
                 and s["aa_unstable"] == 0 and s["run_error"] == 0
                 and s["red_face"] == 0 and s["not_collected"] == 0
                 and s["g5_violations"] == 0
                 and s["g4_violations"] == 0) else 1


# ────────────────────────────────── selftest ──────────────────────────────────

SELFTEST_POLLUTER = '''"""SEE-1684 G3 负对照污染侧（运行器写入 run 副本，不进交付树）。"""
import os

import pytest

pytestmark = pytest.mark.real_godot


def test_see1684_g3_pollute():
    os.environ["GQT_SEE1684_G3"] = "polluted"
'''

SELFTEST_POLLUTER_NEUTRAL = '''"""SEE-1684 G3 负对照污染侧（中性化：monkeypatch 自动还原）。"""
import pytest

pytestmark = pytest.mark.real_godot


def test_see1684_g3_pollute(monkeypatch):
    monkeypatch.setenv("GQT_SEE1684_G3", "polluted")
'''

SELFTEST_VICTIM = '''"""SEE-1684 G3 负对照受害侧（运行器写入 run 副本，不进交付树）。"""
import os

import pytest

pytestmark = pytest.mark.real_godot


def test_see1684_g3_victim():
    assert os.environ.get("GQT_SEE1684_G3") is None, (
        "顺序泄漏：GQT_SEE1684_G3 在受害用例中可见")
'''


def _selftest_pytest(run_root: Path, targets: list, junit: Path,
                     real_godot: str, timeout: int):
    env = _base_gate_env()
    _iso_home(env, "selftest")
    usersite = _user_site_dir()
    env["PYTHONPATH"] = os.pathsep.join([str(run_root / "src")]
                                        + ([usersite] if usersite else []))
    if os.environ.get("GQT_FORMS_GUT_DIR"):
        env["GQT_FORMS_GUT_DIR"] = os.environ["GQT_FORMS_GUT_DIR"]
    env["GQT_GODOT_BIN"] = real_godot
    argv = [sys.executable, "-m", "pytest", "-m", "real_godot", "-q",
            "-p", "no:cacheprovider", "--junitxml", str(junit),
            "-o", "junit_family=xunit1"] + targets
    return subprocess.run(argv, capture_output=True, text=True,
                          cwd=str(run_root), env=env, timeout=timeout)


def cmd_selftest(args) -> int:
    """G3 四向：受害单跑绿 → 合跑红且具名受害 → 中性化回绿 → 污染单跑绿。"""
    project_root = Path(args.project_root).resolve()
    run_root = Path(str(args.run_root).rstrip("/") + "-selftest").resolve()
    provision_run_root(project_root, run_root)
    pair_dir = run_root / "tests" / "unit"
    polluter = pair_dir / "test_see1684_g3_polluter_tmp.py"
    victim = pair_dir / "test_see1684_g3_victim_tmp.py"
    victim.write_text(SELFTEST_VICTIM, encoding="utf-8")
    polluter.write_text(SELFTEST_POLLUTER, encoding="utf-8")
    victim_nid = "tests/unit/test_see1684_g3_victim_tmp.py" \
        "::test_see1684_g3_victim"
    report = {"doc": "see1684-isolation-selftest/1"}
    try:
        dirs = GateDirs("selftest")
        r1 = _selftest_pytest(run_root, [str(victim.relative_to(run_root))],
                              dirs.junit("v1"), args.godot, args.timeout)
        report["victim_standalone_exit"] = r1.returncode
        r2 = _selftest_pytest(
            run_root, [str(polluter.relative_to(run_root)),
                       str(victim.relative_to(run_root))],
            dirs.junit("pair"), args.godot, args.timeout)
        red, _exec, perr = parse_junit_red_set(dirs.junit("pair"))
        report["order_polluted_exit"] = r2.returncode
        report["order_polluted_victim_named"] = victim_nid in red
        report["order_polluted_red"] = red
        polluter.write_text(SELFTEST_POLLUTER_NEUTRAL, encoding="utf-8")
        r3 = _selftest_pytest(
            run_root, [str(polluter.relative_to(run_root)),
                       str(victim.relative_to(run_root))],
            dirs.junit("pair-clean"), args.godot, args.timeout)
        report["order_clean_exit"] = r3.returncode
        r4 = _selftest_pytest(run_root, [str(polluter.relative_to(run_root))],
                              dirs.junit("p1"), args.godot, args.timeout)
        report["polluter_standalone_exit"] = r4.returncode
    finally:
        polluter.unlink(missing_ok=True)
        victim.unlink(missing_ok=True)
    report["ok"] = (report["victim_standalone_exit"] == 0
                    and report["order_polluted_exit"] != 0
                    and report["order_polluted_victim_named"]
                    and report["order_clean_exit"] == 0
                    and report["polluter_standalone_exit"] == 0)
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=1),
                        encoding="utf-8")
    print("selftest: victim_sa={victim_standalone_exit} "
          "order_polluted={order_polluted_exit} "
          "victim_named={order_polluted_victim_named} "
          "order_clean={order_clean_exit} "
          "polluter_sa={polluter_standalone_exit} ok={ok}".format(**report))
    return 0 if report["ok"] else 1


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


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    ps = sub.add_parser("standalone")
    _add_common(ps)
    ps.add_argument("--slice", default=None, help="<idx>:<count>")
    ps.add_argument("--aggregate", action="store_true")
    po = sub.add_parser("order")
    _add_common(po)
    po.add_argument("--round", default="all",
                    choices=list(ROUNDS) + ["all"])
    po.add_argument("--slice", default=None, help="<idx>:<count>")
    po.add_argument("--aggregate", action="store_true")
    pf = sub.add_parser("selftest")
    _add_common(pf)
    args = ap.parse_args(argv)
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
    if args.cmd == "standalone":
        return cmd_standalone(args)
    if args.cmd == "order":
        return cmd_order(args)
    return cmd_selftest(args)


if __name__ == "__main__":
    sys.exit(main())
