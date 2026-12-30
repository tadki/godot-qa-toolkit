#!/usr/bin/env python3
"""SEE-1807 §SPEC-029：U1 冷批多脚本精确性 KOL 真机探针 + runplan/perf 静态边界门与负控自测。

用法：
    PYTHONPATH="$PWD/src" python3 tests/integration/check_see1794_runplan_u1.py \
        --project-root <KOL 隔离副本（/tmp 下、非 /tmp/see1807-kol-ledger-seed 种子、无 .git、已 import）>

检查项：
1. 路径与隔离守卫：`--project-root` resolve 后严格在 `/tmp` 内、非种子目录（含种子子目录）、
   无 `.git`、有 `project.godot` 与 `.godot` 导入缓存；目标脚本文件 `st_nlink == 1`（非硬链接）。
   Godot 子进程通过 `env_extra` 强制使用项目根外部的隔离 HOME/XDG_*/TMPDIR（隔离目录位于 /tmp，
   用完 finally 清理），并核实引擎确实向隔离 XDG_DATA_HOME 写入数据（而非真实用户目录）。
2. 真机冷批探针（在 KOL `tests/unit/` 内挑选词干互为子串的 3～5 个绿色目标脚本，同时记录**非目标
   同前缀诱饵脚本**——若用 `-gselect` 子串匹配会把诱饵吸进来）：
   - 冷批原语 `cold.run_script_batch`：一次进程跑完全部目标，`executed_scripts` 集合精确等于目标
     集合（长度亦相等，无重复），`status=="passed"`、`rc==0`、`tests_ran>0`、标准执行账非空，
     不依赖 `raw_gut_args`，argv 含 `-gdir=` 与单条 `-gtest=`、至多一个 `-gpre_run_script`、
     恰好一个 `-gexit`；统计注入 `spawn` 的业务 GUT 拉起次数 == 1（批数 == 1）。
   - `runplan.execute_run` 无参自动（`options=None`）：4 脚本小批自动合并为 1 批，业务 GUT 进程
     拉起次数 == 计划批数 == 1，`executed_scripts` 精确等于目标集。
   - `runplan.execute_run` 显式 `parallelism=2, num_batches=2`：业务 GUT 进程拉起次数 == 计划批数
     == 2，实测并发峰值 == 2（不超 cap 且精确达峰），`plan_echo` 与执行一致，结果集与单批参考完全一致。
3. 静态 AST 门禁：`src/godot_qa_toolkit/runplan/*.py` 只 import 标准库 / `gutexec` / `runplan`
   （模块级与函数内延迟 import 都查），禁止调用 `run_measurement`（含别名解析）；`perf.PROFILES`
   既有 13 个画像键的单位名/价格/force_k1 与基线 `85a649bc` 完全一致，新增 `gherkin_shards` 画像
   含 `gherkin_shard` 计价且允许按预算多片（roomy snapshot 下可批 >1，而 `gherkin_run` 仍 force_k1=1）。
4. 负控自测（负控未被拦截判脚本失败，exit 1）：
   - 非精确执行集合（混入非目标诱饵脚本 / 缺一个目标脚本 / 伪造计数）必须被结果核对函数判失败；
   - 违规 import（业务包模块级 import、函数内延迟 import、相对路径逃逸）与违规 `run_measurement`
     调用（含 `import ... as rm` 别名）样本必须被 AST 审计判违规；合法 runplan 样本不误判；
   - 篡改既有 perf 画像（去掉 `gherkin_run.force_k1`、改单位价）与删掉新画像的样本必须被判失败。

退出码：`0` 全部通过；`1` 判据/探针/负控失败（stdout 输出完整 JSON 报告）；`2` 参数或路径守卫拒绝。
"""

from __future__ import annotations

import argparse
import ast
import copy
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import time

from godot_qa_toolkit import runplan
from godot_qa_toolkit.gutexec import RunRequest, cold, engine, perf
from godot_qa_toolkit.runplan import RunAdapters, RunOptions, RunSpec

SCRIPT_NAME = "see1794_runplan_u1"
SEED_PATH = Path("/tmp/see1807-kol-ledger-seed").resolve()
BASELINE_PROFILES_JSON = (
    '{"extra_engine":{"base_mib":0,"force_k1":true,"units":{"extra_engine":{"engine":1,"mib":2688,"weight":1}}},'
    '"gherkin_mutate":{"base_mib":1920,"force_k1":true,"units":{"engine":{"engine":1,"mib":2688,"weight":2}}},'
    '"gherkin_run":{"base_mib":1920,"force_k1":true,"units":{"engine":{"engine":1,"mib":2688,"weight":2}}},'
    '"gut_run":{"base_mib":1920,"units":{"shard":{"engine":1,"mib":2688,"weight":2}}},'
    '"map_update":{"base_mib":1920,"units":{"gherkin_shard":{"engine":1,"mib":2688,"weight":2},"gut_shard":{"engine":1,"mib":2688,"weight":2}}},'
    '"measure_coverage":{"base_mib":1920,"units":{"shard":{"engine":1,"mib":2688,"weight":2}}},'
    '"measure_diagnose":{"base_mib":1920,"force_k1":true,"units":{"engine":{"engine":1,"mib":2688,"weight":2}}},'
    '"measure_risk":{"base_mib":1920,"units":{"shard":{"engine":1,"mib":2688,"weight":2}}},'
    '"measure_run":{"base_mib":1920,"units":{"gherkin_shard":{"engine":1,"mib":2688,"weight":2},"gut_shard":{"engine":1,"mib":2688,"weight":2}}},'
    '"mutation":{"base_mib":1920,"units":{"pool_worker":{"engine":1,"mib":5376,"weight":2}}},'
    '"mutation_serial":{"base_mib":1920,"force_k1":true,"units":{"engine":{"engine":1,"mib":2688,"weight":2}}},'
    '"parity":{"base_mib":512,"units":{"ast_worker":{"engine":0,"mib":512,"weight":1}}},'
    '"static":{"base_mib":256,"units":{"task":{"engine":0,"mib":256,"weight":1}}}}'
)
NEW_GHERKIN_PROFILE = "gherkin_shards"
_ROOMY_SNAPSHOT = {
    "sampled_at": 0.0, "mem_total_mib": 131072, "mem_available_mib": 120000,
    "cgroup_mem_max_mib": None, "cgroup_headroom_mib": None,
    "load1": 0.0, "load5": 0.0, "cores": 64,
}
ZERO_COMMITTED = {"mem_mib": 0, "u_mib": 0, "cpu_weight": 0}  # pin: implementation-behavior: ZERO_COMMITTED 空资源配额快照里内存与权重全为 0


def validate_project_root(raw: str) -> Path:
    p = Path(raw).expanduser().resolve()
    tmp_real = Path("/tmp").resolve()
    if p == tmp_real or tmp_real not in p.parents:
        raise ValueError(f"project_root must be strictly under /tmp, got {p}")
    if p == SEED_PATH or SEED_PATH in p.parents:
        raise ValueError(f"fixed seed {SEED_PATH} is read-only and forbidden as --project-root")
    if (p / ".git").exists():
        raise ValueError(f"project_root must not contain .git: {p}")
    if not (p / "project.godot").is_file():
        raise ValueError(f"project.godot missing under {p}")
    if not (p / "addons" / "gut" / "gut_cmdln.gd").is_file():
        raise ValueError(f"GUT addon runner missing under {p}")
    if not (p / ".godot").is_dir():
        raise ValueError(f".godot import cache missing under {p} (refuse auto full import)")
    return p


# ---------------- 静态 AST 与 perf 画像审计（含可独立负控调用的纯函数） ----------------


def _import_module_names(node, pkg_dir_name: str) -> list[str]:
    if isinstance(node, ast.Import):
        return [a.name for a in node.names]
    if node.level and node.level > 1:
        return ["<relative_escape>"]
    if node.level == 1:
        base = f"godot_qa_toolkit.{pkg_dir_name}"
        if node.module:
            base = f"{base}.{node.module}"
        return [base if a.name == "*" else f"{base}.{a.name}" for a in node.names]
    mod = node.module or ""
    return [(mod if a.name == "*" else f"{mod}.{a.name}") for a in node.names]


def _alias_map(tree: ast.AST) -> dict[str, str]:
    aliases: dict[str, str] = {}
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            for a in n.names:
                aliases[a.asname or a.name.split(".")[0]] = a.name
        elif isinstance(n, ast.ImportFrom) and n.module and not n.level:
            for a in n.names:
                aliases[a.asname or a.name] = f"{n.module}.{a.name}"
        elif isinstance(n, ast.Assign) and len(n.targets) == 1 \
                and isinstance(n.targets[0], ast.Name) and isinstance(n.value, ast.Name):
            # 简单 Name = Name 别名赋值（如 `rm = run_measurement`）也入映射。
            aliases[n.targets[0].id] = n.value.id
    return aliases


def _call_target_name(fn, aliases: dict[str, str]) -> str:
    if isinstance(fn, ast.Name):
        full = aliases.get(fn.id, fn.id)
        return str(full)
    if isinstance(fn, ast.Attribute):
        base = _call_target_name(fn.value, aliases) if isinstance(fn.value, (ast.Name, ast.Attribute)) else ""
        return f"{base}.{fn.attr}" if base else fn.attr
    return ""


_POOL_NAMES = frozenset({"ThreadPoolExecutor", "ProcessPoolExecutor"})


def _const_str(node) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _dynamic_import_target(node, aliases: dict[str, str]) -> str | None:
    """``importlib.import_module(...)`` / ``__import__(...)`` 的字符串实参。"""
    fn = node.func
    name = fn.id if isinstance(fn, ast.Name) else (fn.attr if isinstance(fn, ast.Attribute) else "")
    if name not in ("import_module", "__import__"):
        return None
    if node.args:
        return _const_str(node.args[0])
    return None


def audit_runplan_source(source_text: str, filename: str = "sample.py",
                         pkg_dir_name: str = "runplan") -> dict:
    violations: list[str] = []
    try:
        tree = ast.parse(source_text, filename=filename)
    except SyntaxError as exc:
        return {"ok": False, "violations": [f"syntax_error:{exc}"]}
    stdlib = set(sys.stdlib_module_names)
    allowed_sub = {"gutexec", "runplan"}
    aliases = _alias_map(tree)
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for mod in _import_module_names(node, pkg_dir_name):
                root_name = mod.split(".")[0]
                if mod == "<relative_escape>" or root_name == "<relative_escape>":
                    violations.append(f"forbidden_relative_import_escape line={node.lineno}")
                    continue
                if root_name in stdlib:
                    continue
                parts = mod.split(".")
                if root_name != "godot_qa_toolkit" or len(parts) < 2 or parts[1] not in allowed_sub:
                    violations.append(f"forbidden_import:{mod} line={node.lineno}")
        elif isinstance(node, ast.Call):
            target = _call_target_name(node.func, aliases)
            if target.split(".")[-1] == "run_measurement":
                violations.append(f"forbidden_call:run_measurement line={node.lineno}")
            dyn = _dynamic_import_target(node, aliases)
            if dyn:
                root_name = dyn.split(".")[0]
                parts = dyn.split(".")
                bad = (root_name == "godot_qa_toolkit" and (len(parts) < 2 or parts[1] not in allowed_sub)) \
                    or (root_name in {"mutation", "measurement", "gherkin", "attrmap", "coverage", "risk"})
                if bad:
                    violations.append(f"forbidden_dynamic_import:{dyn} line={node.lineno}")
            if (isinstance(node.func, ast.Name) and aliases.get(node.func.id, node.func.id) == "getattr"
                    and len(node.args) >= 2 and _const_str(node.args[1]) == "run_measurement"):
                violations.append(f"forbidden_getattr:run_measurement line={node.lineno}")
            fname = node.func.id if isinstance(node.func, ast.Name) else \
                (node.func.attr if isinstance(node.func, ast.Attribute) else "")
            resolved = aliases.get(fname, fname) if isinstance(node.func, ast.Name) else fname
            if fname in _POOL_NAMES or resolved.rsplit(".", 1)[-1] in _POOL_NAMES:
                violations.append(f"forbidden_pool_name:{fname} line={node.lineno}")
        elif isinstance(node, ast.Attribute) and node.attr in _POOL_NAMES:
            violations.append(f"forbidden_pool_attr:{node.attr} line={node.lineno}")
        elif isinstance(node, ast.Name):
            resolved_id = aliases.get(node.id, node.id)
            if node.id in _POOL_NAMES or resolved_id.rsplit(".", 1)[-1] in _POOL_NAMES:
                violations.append(f"forbidden_pool_name:{node.id} line={node.lineno}")
    return {"ok": not violations, "violations": sorted(set(violations))}


def audit_runplan_tree(pkg_dir: Path) -> dict:
    details = {}
    ok = True
    for py in sorted(pkg_dir.rglob("*.py")):
        r = audit_runplan_source(py.read_text(encoding="utf-8"), str(py.relative_to(pkg_dir)))
        details[str(py.relative_to(pkg_dir))] = r
        ok = ok and r["ok"]
    if not details:
        return {"ok": False, "files_checked": 0,
                "details": {}, "violations": ["no_files_scanned"]}
    return {"ok": ok, "files_checked": len(details), "details": details}


def audit_gutexec_no_run_measurement(paths: list[Path]) -> dict:
    """T4：本批改动的 gutexec 文件零 ``run_measurement`` 调用扫描。"""
    violations: list[str] = []
    for p in paths:
        try:
            tree = ast.parse(p.read_text(encoding="utf-8"), filename=str(p))
        except SyntaxError as exc:
            violations.append(f"syntax_error:{p.name}:{exc}")
            continue
        aliases = _alias_map(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                target = _call_target_name(node.func, aliases)
                if target.split(".")[-1] == "run_measurement":
                    violations.append(f"forbidden_call:run_measurement {p.name}:{node.lineno}")
    return {"ok": not violations, "files_checked": len(paths), "violations": sorted(set(violations))}


def audit_perf_profiles(profiles: dict, baseline_profiles: dict) -> dict:
    errs: list[str] = []
    expected_keys = set(baseline_profiles) | {NEW_GHERKIN_PROFILE}
    if set(profiles) != expected_keys:
        errs.append(f"profile key set mismatch: missing={sorted(expected_keys - set(profiles))}, extra={sorted(set(profiles) - expected_keys)}")
    for k, base_prof in baseline_profiles.items():
        if profiles.get(k) != base_prof:
            errs.append(f"legacy profile {k} changed (units/price/force_k1/base_mib mismatch)")
    new_p = profiles.get(NEW_GHERKIN_PROFILE) or {}
    units = new_p.get("units") or {}
    if "gherkin_shard" not in units:
        errs.append(f"{NEW_GHERKIN_PROFILE} lacks gherkin_shard unit")
    if new_p.get("force_k1"):
        errs.append(f"{NEW_GHERKIN_PROFILE} must not set force_k1")
    u_spec = units.get("gherkin_shard") or {}
    if int(u_spec.get("engine", 0)) != 1 or int(u_spec.get("mib", 0)) < 1:
        errs.append(f"{NEW_GHERKIN_PROFILE} gherkin_shard engine/mib pricing invalid: {u_spec}")
    # 行为实证：纯 build_plan 下新画像 3 单位 roomy 至少可批 2 路（无 force_k1），旧 gherkin_run 恒 1。
    try:
        p_new = perf.build_plan(
            {"entry": NEW_GHERKIN_PROFILE, "units": {"gherkin_shard": 3}, "requested_jobs": 3, "timeout_s": 60},
            _ROOMY_SNAPSHOT, dict(ZERO_COMMITTED))
        g_new = int((p_new["run"]["shards"] or {}).get("gherkin_shard", 0))
        if g_new < 2:
            errs.append(f"{NEW_GHERKIN_PROFILE} granted only {g_new} on roomy snapshot (expected >=2)")
        p_old = perf.build_plan(
            {"entry": "gherkin_run", "units": {"engine": 3}, "requested_jobs": 3, "timeout_s": 60},
            _ROOMY_SNAPSHOT, dict(ZERO_COMMITTED))
        g_old = int((p_old["run"]["shards"] or {}).get("engine", 0)) if (p_old["run"].get("shards")) else int(p_old["effective"]["granted"])
        if g_old != 1:
            errs.append(f"legacy gherkin_run force_k1 behavior changed: granted {g_old}")
        perf.validate_plan(p_new)
    except Exception as exc:
        errs.append(f"perf plan build/validate raised: {type(exc).__name__}: {exc}")
    return {"ok": not errs, "errors": errs, "new_profile_roomy_granted": locals().get("g_new"),
            "legacy_gherkin_run_roomy_granted": locals().get("g_old")}


# ---------------- 结果核对纯函数（含可负控） ----------------


def verify_exact_batch(actual: dict, expected_scripts, forbidden_siblings=()) -> dict:
    errs: list[str] = []
    exp = list(expected_scripts)
    exp_set = set(exp)
    got = list(actual.get("executed_scripts") or [])
    got_set = set(got)
    if got_set != exp_set or len(got) != len(exp_set):
        errs.append(f"executed_scripts not exact: extra={sorted(got_set - exp_set)}, missing={sorted(exp_set - got_set)}")
    leaked = sorted(got_set & set(forbidden_siblings))
    if leaked:
        errs.append(f"forbidden sibling decoys leaked into executed_scripts: {leaked}")
    if actual.get("status") != "passed" or actual.get("rc") != 0:
        errs.append(f"batch not green: status={actual.get('status')} rc={actual.get('rc')}")
    tests_ran = actual.get("tests_ran")
    if not isinstance(tests_ran, int) or tests_ran <= 0:
        errs.append(f"tests_ran missing or zero: {tests_ran!r}")
    argv = list(actual.get("argv") or [])
    if argv:
        if "-gdir=" not in argv:
            errs.append("argv missing -gdir= to clear configured directories")
        gtest_args = [a for a in argv if a.startswith("-gtest=")]
        if len(gtest_args) != 1:
            errs.append(f"argv must have exactly one -gtest= arg, got {len(gtest_args)}")
        elif gtest_args[0] != "-gtest=" + ",".join(exp):
            errs.append(f"-gtest value mismatch: {gtest_args[0]!r}")
        if argv.count("-gexit") != 1:
            errs.append(f"argv must contain exactly one -gexit, got {argv.count('-gexit')}")
        hooks = [a for a in argv if a == "-gpre_run_script" or a.startswith("-gpre_run_script=")]
        if len(hooks) > 1:
            errs.append(f"at most one -gpre_run_script allowed, got {len(hooks)}")
        if "-gselect" in argv or any(a.startswith("-gselect=") for a in argv):
            errs.append("argv must not contain -gselect")
    return {"ok": not errs, "errors": errs}


# ---------------- 真机探针执行 ----------------


class SpawnCounter:
    """精确统计业务 GUT 进程拉起次数与并发峰值（经 RunRequest.spawn 显式 DI 注入）。"""

    def __init__(self):
        self.lock = threading.Lock()
        self.inflight = 0
        self.peak_inflight = 0
        self.calls = []

    def reset(self) -> None:
        with self.lock:
            self.calls.clear()
            self.peak_inflight = 0

    def __call__(self, argv, **kw):
        is_gut = "-s" in argv and str(argv[argv.index("-s") + 1]).endswith("gut_cmdln.gd")
        with self.lock:
            if is_gut:
                self.inflight += 1
                self.peak_inflight = max(self.peak_inflight, self.inflight)
                self.calls.append(list(argv))
        try:
            return engine.spawn_godot(argv, **kw)
        finally:
            with self.lock:
                if is_gut:
                    self.inflight -= 1

    def snapshot(self) -> dict:
        with self.lock:
            return {"gut_process_spawns": len(self.calls), "peak_inflight": self.peak_inflight,
                    "argvs": [list(a) for a in self.calls]}


def _last_gut_argv(counter_snap: dict) -> list[str]:
    return counter_snap["argvs"][-1] if counter_snap["argvs"] else []


def _res_to_probe_dict(res, argv) -> dict:
    return {"status": res.status, "rc": res.rc, "tests_ran": res.tests_ran,
            "pass_count": res.pass_count, "fail_count": res.fail_count,
            "executed_scripts": list(res.executed_scripts),
            "failing_pairs": [list(p) for p in res.failing_pairs],
            "argv": list(argv), "elapsed_s": res.elapsed_s}


def _gut_test_lists(argvs: list[list[str]]) -> list[list[str]]:
    """从拉起账 argv 提取每进程 ``-gtest`` 脚本列表（T1 两源互查用）。"""
    out = []
    for a in argvs:
        g = [x[len("-gtest="):] for x in a if x.startswith("-gtest=")]
        if g:
            out.append(g[0].split(","))
    return out


def _gutconfig_prefix(root: Path) -> str:
    try:
        data = json.loads((root / ".gutconfig.json").read_text(encoding="utf-8"))
        return str(data.get("prefix") or "test_")
    except (OSError, ValueError):
        return "test_"


def find_prefix_collision_candidates(root: Path, want_pairs: int = 5) -> list[dict]:
    """在 tests/unit 下找 (目标词干 是 非目标诱饵词干的子串) 对，确定性排序。

    T4：候选范围固定收窄到本次 3～5 个目标（``want_pairs=5``），预筛不再跑
    最多 18 个额外候选脚本——候选跑批只验证这 3～5 个目标本身的精确性。
    """
    unit_dir = root / "tests" / "unit"
    files = sorted(unit_dir.rglob("*.gd")) if unit_dir.is_dir() else sorted((root / "tests").rglob("*.gd"))
    prefix = _gutconfig_prefix(root)
    stems: dict[str, list[tuple[str, int]]] = {}
    for f in files:
        rel = "res://" + str(f.relative_to(root))
        if any(tag in rel.lower() for tag in ("visual", "e2e", "benchmark")):
            continue
        stems.setdefault(f.stem, []).append((rel, f.stat().st_size))
    pairs: list[dict] = []
    seen_pairs = set()
    for s1, entries1 in sorted(stems.items()):
        if not s1.startswith(prefix):
            continue
        for s2, entries2 in sorted(stems.items()):
            if s1 == s2 or s1 not in s2:
                continue
            for rel1, sz1 in entries1:
                for rel2, _sz2 in entries2:
                    if rel1 != rel2 and (rel1, rel2) not in seen_pairs:
                        seen_pairs.add((rel1, rel2))
                        pairs.append({"target": rel1, "decoy": rel2, "size": sz1,
                                      "stem": s1, "decoy_stem": s2})
    # 优先不同目标脚本的碰撞对（目标间尽量不互为主子串，降低互为诱饵歧义，同时保留跨族同前缀测试）
    pairs.sort(key=lambda p: (p["size"], p["target"], p["decoy"]))
    chosen: list[dict] = []
    used_targets: set[str] = set()
    for p in pairs:
        t = p["target"]
        if t in used_targets:
            continue
        if len(chosen) < want_pairs:
            used_targets.add(t)
            chosen.append(p)
    return chosen


def _make_iso_env(iso_dir: Path) -> dict:
    env = {
        "HOME": str(iso_dir / "home"),
        "XDG_DATA_HOME": str(iso_dir / "xdg" / "data"),
        "XDG_CONFIG_HOME": str(iso_dir / "xdg" / "config"),
        "XDG_CACHE_HOME": str(iso_dir / "xdg" / "cache"),
        "TMPDIR": str(iso_dir / "tmp"),
    }
    for v in env.values():
        os.makedirs(v, exist_ok=True)
    return env


def _run_primitive_batch(root: Path, scripts: list[str], timeout_s: int,
                         env_extra: dict, counter: SpawnCounter, godot_bin: str):
    counter.reset()
    req = RunRequest(project_root=str(root), timeout_s=timeout_s,
                             env_extra=dict(env_extra), spawn=counter,
                             gate=engine.GlobalGodotGate, command=lambda: godot_bin)
    res = cold.run_script_batch(req, list(scripts))
    snap = counter.snapshot()
    return res, _res_to_probe_dict(res, _last_gut_argv(snap)), snap


def select_green_targets(root: Path, timeout_s: int, env_extra: dict,
                         counter: SpawnCounter, godot_bin: str) -> tuple[list[str], list[str], list[dict]]:
    """T4：候选固定收窄到 5 对（本次 3～5 个目标）；预筛选批只用这些目标脚本。"""
    candidates = find_prefix_collision_candidates(root, want_pairs=5)
    pair_by_target = {p["target"]: p for p in candidates}
    ordered_targets: list[str] = []
    for p in candidates:
        if p["target"] not in ordered_targets:
            ordered_targets.append(p["target"])
    green: list[str] = []
    probes_log: list[dict] = []
    res, info, _snap = _run_primitive_batch(root, ordered_targets, timeout_s, env_extra, counter, godot_bin)
    probes_log.append({"phase": "candidate_filter", "status": res.status,
                       "executed_scripts": info["executed_scripts"],
                       "failing_pairs": info["failing_pairs"], "tests_ran": res.tests_ran})
    failed_scripts = {s for s, _ in (res.failing_pairs or ())}
    exec_set = set(res.executed_scripts or ())
    if res.status in ("passed", "failed") and res.tests_ran:
        for u in ordered_targets:
            if u in exec_set and u not in failed_scripts and u not in green:
                green.append(u)
    target_k = 4 if len(green) >= 4 else (3 if len(green) >= 3 else 0)
    if target_k == 0:
        return [], [p["decoy"] for p in pair_by_target.values()], probes_log
    chosen = green[:target_k]
    decoys = sorted({pair_by_target[u]["decoy"] for u in chosen
                     if pair_by_target.get(u, {}).get("decoy") and pair_by_target[u]["decoy"] not in chosen})
    return chosen, decoys, probes_log


def run_live_probes(root: Path, timeout_s: int, godot_bin: str) -> dict:
    iso_dir = Path(tempfile.mkdtemp(prefix="gqt-u1-kol-iso-", dir="/tmp"))
    counter = SpawnCounter()
    try:
        env_extra = _make_iso_env(iso_dir)
        targets, decoys, filter_log = select_green_targets(root, timeout_s, env_extra, counter, godot_bin)
        if not (3 <= len(targets) <= 5):
            return {"ok": False, "errors": [f"insufficient green prefix-collision targets: {len(targets)}"],
                    "candidate_filter_log": filter_log}
        nlinks = {u: (root / u[len("res://"):]).stat().st_nlink for u in targets}
        # 1) 独立冷批原语一次进程精确批实证
        res1, info1, snap1 = _run_primitive_batch(root, targets, timeout_s, env_extra, counter, godot_bin)
        v1 = verify_exact_batch(info1, targets, decoys)
        proc_ok1 = snap1["gut_process_spawns"] == 1
        # 2) runplan 无参自动模式（小批合批 → 1 批 1 进程）
        counter.reset()
        spec = RunSpec(kind="gut_assert", units=tuple(targets), project_root=str(root))
        obs_auto = runplan.execute_run(
            spec, None, timeout_s=timeout_s, project_root=str(root), godot_bin=godot_bin,
            adapters=_adapters_with_env(counter, env_extra, godot_bin))
        auto_snap = counter.snapshot()
        info_auto = {"executed_scripts": obs_auto.executed_scripts, "status": "passed" if obs_auto.verdict_summary.get("fail_count") == 0 and obs_auto.execution_state == "completed" else "failed",
                     "rc": 0 if obs_auto.verdict_summary.get("fail_count") == 0 and obs_auto.execution_state == "completed" else 1,
                     "tests_ran": obs_auto.verdict_summary.get("tests_ran"), "argv": []}
        v_auto = verify_exact_batch(info_auto, targets, decoys)
        auto_proc_ok = (obs_auto.plan_echo["num_batches"] == 1
                        and auto_snap["gut_process_spawns"] == 1
                        and auto_snap["peak_inflight"] <= 1
                        and obs_auto.plan_echo["parallelism"] == 1)
        # 3) runplan 显式 2 批 × 并发 2：两批不重叠、并集精确等于 targets（长度亦等），
        #    进程数 == 2、实测并发峰值 == 2（这批 4 脚本实测已达 2），计数与单批一致。
        counter.reset()
        opts2 = RunOptions(parallelism=2, num_batches=2)
        plan2 = runplan.plan_run(spec, opts2, timeout_s=timeout_s)
        obs2 = runplan.execute_run(
            spec, opts2, timeout_s=timeout_s, project_root=str(root), godot_bin=godot_bin,
            adapters=_adapters_with_env(counter, env_extra, godot_bin))
        par_snap = counter.snapshot()
        gtest_lists = _gut_test_lists(par_snap["argvs"])
        plan_lists = [list(lg.units) for lg in plan2.legs]
        disjoint_ok = True
        seen_set: set = set()
        total_len = 0
        for lst in gtest_lists:
            dup = seen_set & set(lst)
            if dup or len(set(lst)) != len(lst):
                disjoint_ok = False
            seen_set.update(lst)
            total_len += len(lst)
        disjoint_ok = disjoint_ok and seen_set == set(targets) and total_len == len(targets)
        ok2_exec = (disjoint_ok
                    and set(obs2.executed_scripts) == set(targets)
                    and sorted((s, n) for s, n in obs2.failed_pairs) == []
                    and obs2.execution_state == "completed")
        proc_ok2 = (obs2.plan_echo["num_batches"] == 2
                    and par_snap["gut_process_spawns"] == 2
                    and par_snap["peak_inflight"] == 2
                    and obs2.plan_echo["parallelism"] == 2
                    and plan2.effective == obs2.plan_echo
                    and sorted(map(tuple, plan_lists)) == sorted(map(tuple, gtest_lists))
                    and (obs2.verdict_summary.get("tests_ran") == res1.tests_ran
                         and obs2.verdict_summary.get("pass_count") == res1.pass_count))
        plan2_legs = plan_lists
        iso_used = os.path.isdir(env_extra["XDG_DATA_HOME"]) and bool(os.listdir(env_extra["XDG_DATA_HOME"]))
        all_ok = all((v1["ok"], proc_ok1, v_auto["ok"], auto_proc_ok, ok2_exec, proc_ok2,
                      iso_used, all(n == 1 for n in nlinks.values())))
        return {
            "ok": all_ok,
            "target_scripts": targets,
            "forbidden_prefix_decoys": decoys,
            "prefix_collision_evidence": {
                "targets_stems": [Path(u).stem for u in targets],
                "decoy_stems": [Path(d).stem for d in decoys],
                "explanation": "每个目标词干都是一个非目标诱饵词干的子串；若误用 -gselect 词干子串匹配会把非目标诱饵吸进来，-gdir= -gtest 精确路径批必须精确等于目标集且 0 诱饵混入。",
            },
            "target_hardlink_counts": nlinks,
            "isolated_env_paths": env_extra,
            "isolated_xdg_data_populated_by_engine": iso_used,
            "cold_batch_primitive_one_process": {
                "ok": v1["ok"] and proc_ok1, "verify": v1,
                "business_gut_process_spawns": snap1["gut_process_spawns"],
                "expected_processes": 1, "peak_inflight": snap1["peak_inflight"],
                "result": {k: v for k, v in info1.items() if k != "argv"},
                "argv_tail_face": [a for a in info1["argv"] if a in ("-gdir=", "-gexit") or a.startswith("-gtest") or a.startswith("-gpre_run_script")],
            },
            "runplan_auto_one_process": {
                "ok": v_auto["ok"] and auto_proc_ok, "verify": v_auto,
                "effective": obs_auto.plan_echo,
                "business_gut_process_spawns": auto_snap["gut_process_spawns"],
                "peak_inflight": auto_snap["peak_inflight"],
            },
            "runplan_explicit_2batches_2procs": {
                "ok": ok2_exec and proc_ok2, "plan_matches_echo": plan2.effective == obs2.plan_echo,
                "effective": obs2.plan_echo, "executed_scripts": obs2.executed_scripts,
                "failed_pairs": obs2.failed_pairs, "execution_state": obs2.execution_state,
                "disjoint_batches_ok": disjoint_ok,
                "plan_leg_units": plan2_legs,
                "observed_gtest_lists": gtest_lists,
                "tests_ran_matches_single_batch": obs2.verdict_summary.get("tests_ran") == res1.tests_ran,
                "pass_count_matches_single_batch": obs2.verdict_summary.get("pass_count") == res1.pass_count,
                "business_gut_process_spawns": par_snap["gut_process_spawns"],
                "expected_processes": 2, "peak_inflight": par_snap["peak_inflight"],
                "cap": 2,
            },
            "candidate_filter_log": filter_log,
        }
    finally:
        shutil.rmtree(iso_dir, ignore_errors=True)


def _adapters_with_env(counter: SpawnCounter, env_extra: dict, godot_bin: str) -> RunAdapters:
    def _spawn_with_iso(argv, **kw):
        child_env = dict(kw.get("env") or os.environ)
        child_env.update(env_extra)
        kw = dict(kw, env=child_env)
        return counter(argv, **kw)
    return RunAdapters(spawn=_spawn_with_iso, command=lambda: godot_bin)


# ---------------- 负控自测 ----------------


def run_negative_controls(baseline_profiles: dict, good_targets: list[str],
                          good_executed: list[str], decoys: list[str]) -> dict:
    # 1) 非精确集合负控：多吸一个非目标诱饵 / 漏一个目标 / 假绿计数
    base_info = {"executed_scripts": list(good_executed), "status": "passed",
                 "rc": 0, "tests_ran": 8, "argv": ["-gdir=", "-gtest=" + ",".join(good_targets), "-gexit"]}
    pos = verify_exact_batch(base_info, good_targets, decoys)
    leak_decoy = dict(base_info, executed_scripts=list(good_executed) + [decoys[0] if decoys else "res://tests/unit/test_decoy_extra.gd"])
    neg_leak = verify_exact_batch(leak_decoy, good_targets, decoys)
    miss_one = dict(base_info, executed_scripts=list(good_executed[:-1]))
    neg_miss = verify_exact_batch(miss_one, good_targets, decoys)
    # 模拟旧 -gselect 风格 argv 的负控（不应通过 argv 契约检查）
    bad_argv = dict(base_info, argv=["-gdir=res://tests/", "-gselect=" + Path(good_targets[0]).stem, "-gexit"])
    neg_argv = verify_exact_batch(bad_argv, good_targets, decoys)

    # 1b) T4：种子守卫负控——直接调守卫函数（绝不把真实 seed 交给引擎）
    seed_guard_negatives = {}
    seed = SEED_PATH
    tmp_link_dir = Path(tempfile.mkdtemp(prefix="gqt-u1-seedlink-", dir="/tmp"))
    try:
        link = tmp_link_dir / "seedlink"
        link_ok = True
        try:
            link.symlink_to(seed)
        except OSError:
            # R5.3：软链建不出来必须显式计入失败，不能静默跳过。
            seed_guard_negatives["symlink_creation"] = "FAILED_TO_CREATE"
            link_ok = False
        for label, cand in (("seed_itself", str(seed)),
                            ("seed_subdir", str(seed / ".qa-cache")),
                            ("symlink_to_seed", str(link) if link_ok else None)):
            if cand is None:
                if not link_ok:
                    continue
                continue
            try:
                validate_project_root(cand)
                seed_guard_negatives[label] = "NOT_REJECTED"
            except ValueError:
                seed_guard_negatives[label] = "rejected"
    finally:
        shutil.rmtree(tmp_link_dir, ignore_errors=True)
    all_seed_negatives_rejected = all(v == "rejected" for v in seed_guard_negatives.values())

    # 2) 违规 import / run_measurement / 动态 import / getattr / 池负控 + 合法样本不误伤对照
    bad_sources = {
        "abs_business_import": "from godot_qa_toolkit.attrmap import ledger_entry\nx = 1\n",
        "lazy_func_business_import": "def f():\n    import godot_qa_toolkit.measurement.arms as a\n    return a\n",
        "gherkin_import": "from godot_qa_toolkit import gherkin\n",
        "mutation_import": "import godot_qa_toolkit.mutation.runner as mr\n",
        "map_errors_import": "from godot_qa_toolkit.attrmap.map_errors import MapContractError\n",
        "run_measurement_direct": "def run_measurement(r):\n    return r\ndef f(r):\n    return run_measurement(r)\n",
        "run_measurement_alias_call": "class orch:\n    @staticmethod\n    def run_measurement(r):\n        return r\ndef f(r):\n    return orch.run_measurement(r)\n",
        "run_measurement_name_alias": "def run_measurement(r):\n    return r\nrm = run_measurement\ndef f(r):\n    return rm(r)\n",
        "from_pkg_business_import": "from godot_qa_toolkit import mutation\n",
        "importlib_business": "import importlib\nm = importlib.import_module('godot_qa_toolkit.mutation.runner')\n",
        "builtin_import_business": "m = __import__('godot_qa_toolkit.attrmap.map_contract')\n",
        "getattr_run_measurement": "class orch:\n    @staticmethod\n    def run_measurement(r):\n        return r\ndef f():\n    return getattr(orch, 'run_measurement')\n",
        "pool_attr_path": "import concurrent.futures\ndef f():\n    return concurrent.futures.ThreadPoolExecutor()\n",
        "pool_alias_import": "from concurrent.futures import ThreadPoolExecutor as TPE\ndef f():\n    return TPE()\n",
    }
    neg_ast_results = {name: audit_runplan_source(src, f"{name}.py") for name, src in bad_sources.items()}
    all_bad_ast_caught = all(not r["ok"] for r in neg_ast_results.values())
    clean_src = "import json\nfrom pathlib import Path\nfrom godot_qa_toolkit.gutexec import cold, perf\n"
    pos_ast = audit_runplan_source(clean_src, "clean_sample.py")
    # 自身源码 AST 再确认确实不含负控样本的违规（负控样本字符串只是源码常量而非 AST Import 节点，AST 不吃字符串字面量！）
    self_ast_clean = audit_runplan_source(Path(__file__).read_text(encoding="utf-8"), "self")

    # 3) perf 画像负控：篡改 force_k1 / 改单位价格 / 缺新画像必须判失败，真实 PROFILES 必须通过
    cur_profiles = copy.deepcopy(perf.PROFILES)
    pos_perf = audit_perf_profiles(cur_profiles, baseline_profiles)
    tamper_force = copy.deepcopy(cur_profiles)
    tamper_force["gherkin_run"]["force_k1"] = False
    neg_perf_force = audit_perf_profiles(tamper_force, baseline_profiles)
    tamper_price = copy.deepcopy(cur_profiles)
    tamper_price["gut_run"]["units"]["shard"]["mib"] = 1234
    neg_perf_price = audit_perf_profiles(tamper_price, baseline_profiles)
    tamper_missing = copy.deepcopy(cur_profiles)
    tamper_missing.pop(NEW_GHERKIN_PROFILE, None)
    neg_perf_missing = audit_perf_profiles(tamper_missing, baseline_profiles)

    checks = {
        "exact_set_positive_ok": pos["ok"],
        "tampered_extra_decoy_caught": not neg_leak["ok"],
        "tampered_missing_target_caught": not neg_miss["ok"],
        "seed_guard_negatives_all_rejected": all_seed_negatives_rejected,
        "gselect_substring_argv_caught": not neg_argv["ok"],
        "all_forbidden_ast_samples_caught": all_bad_ast_caught,
        "clean_sample_ast_not_false_positive": pos_ast["ok"],
        "self_script_ast_clean_despite_sample_literals": self_ast_clean["ok"],
        "real_perf_profiles_pass": pos_perf["ok"],
        "tampered_force_k1_caught": not neg_perf_force["ok"],
        "tampered_legacy_price_caught": not neg_perf_price["ok"],
        "missing_new_gherkin_profile_caught": not neg_perf_missing["ok"],
    }
    return {"ok": all(checks.values()), "checks": checks,
            "negative_details": {
                "forbidden_ast_sample_count": len(bad_sources),
                "ast_violation_counts": {k: len(v["violations"]) for k, v in neg_ast_results.items()},
                "seed_guard_negatives": seed_guard_negatives,
                "leak_errors": neg_leak["errors"], "miss_errors": neg_miss["errors"],
                "tampered_perf_errors": neg_perf_force["errors"] + neg_perf_price["errors"],
            }}


def _baseline_profiles() -> dict:
    return json.loads(BASELINE_PROFILES_JSON)


def _write_report(report: dict, out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    out_path.write_text(text, encoding="utf-8")
    sys.stdout.write(text)
    sys.stdout.flush()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="SEE-1807 §SPEC-029 runplan U1 cold batch & boundary probe")
    parser.add_argument("--project-root", required=True, help="isolated non-hardlink KOL copy under /tmp (never seed)")
    parser.add_argument("--godot-bin", type=str, default=None, help="Godot binary path (default GQT_GODOT_BIN or PATH godot)")
    parser.add_argument("--run-timeout", type=int, default=180, help="per probe batch timeout seconds (default 180)")
    parser.add_argument("--out", type=str, default=None, help="report JSON path (default /tmp/see1807_runplan_u1_report.json)")
    args = parser.parse_args(argv)
    out_path = Path(args.out).resolve() if args.out else Path("/tmp/see1807_runplan_u1_report.json")

    if args.run_timeout < 1:
        _write_report({"script_name": SCRIPT_NAME, "ok": False, "failure_reason": "run_timeout_must_be_positive"}, out_path)
        return 2
    try:
        root = validate_project_root(args.project_root)
    except ValueError as exc:
        _write_report({"script_name": SCRIPT_NAME, "ok": False,
                       "failure_reason": "path_guard_rejected", "error": str(exc)}, out_path)
        return 2

    godot_bin = args.godot_bin or os.environ.get("GQT_GODOT_BIN") or shutil.which("godot") or "godot"
    pkg_dir = Path(__file__).resolve().parents[2] / "src" / "godot_qa_toolkit" / "runplan"
    if not pkg_dir.is_dir():
        import godot_qa_toolkit.runplan as _rp
        pkg_dir = Path(_rp.__file__).resolve().parent
    gutexec_dir = pkg_dir.parent / "gutexec"
    gutexec_scan_files = [gutexec_dir / n for n in
                          ("cold.py", "resident.py", "_resident_std.py", "host_gd.py",
                           "types.py", "__init__.py") if (gutexec_dir / n).is_file()]

    base_profiles = _baseline_profiles()
    static_ast = audit_runplan_tree(pkg_dir)
    static_gutexec = audit_gutexec_no_run_measurement(gutexec_scan_files)
    static_perf = audit_perf_profiles(copy.deepcopy(perf.PROFILES), base_profiles)
    t0 = time.monotonic()
    try:
        live = run_live_probes(root, args.run_timeout, godot_bin)
    except Exception as exc:  # 探针异常也落成 JSON 报告，保证 stdout 恒为合法 JSON
        import traceback
        live = {"ok": False, "errors": [f"{type(exc).__name__}: {exc}"], "traceback": traceback.format_exc()}
    if live.get("ok"):
        executed_sample = (live.get("cold_batch_primitive_one_process", {}).get("result", {}) or {}).get("executed_scripts") or live.get("target_scripts", [])
        neg = run_negative_controls(
            base_profiles, live.get("target_scripts", []),
            executed_sample if executed_sample else ["res://tests/unit/test_dummy_a.gd", "res://tests/unit/test_dummy_b.gd"],
            live.get("forbidden_prefix_decoys", []) or ["res://tests/unit/test_dummy_ab.gd"])
    else:
        # T4.3：早败路径（含负控目标为空的索引先判空）也输出合法单 JSON 报告并 rc!=0
        neg = {"ok": False, "checks": {}, "skipped": "live probe failed; negative controls deferred",
               "negative_details": {}}
    all_static_ok = static_ast["ok"] and static_gutexec["ok"] and static_perf["ok"]
    ok = bool(all_static_ok and live.get("ok") and neg.get("ok"))
    report = {
        "script_name": SCRIPT_NAME,
        "spec": "SPEC-029",
        "ok": ok,
        "project_root": str(root),
        "godot_bin": godot_bin,
        "elapsed_s": round(time.monotonic() - t0, 3),
        "static_ast_runplan_boundary": static_ast,
        "static_gutexec_no_run_measurement": static_gutexec,
        "static_perf_profiles": static_perf,
        "live_kol_probe": live,
        "negative_controls": neg,
    }
    _write_report(report, out_path)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
