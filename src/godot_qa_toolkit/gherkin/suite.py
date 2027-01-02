"""gherkin 私有目录管线（§SPEC-035，gherkin-suite/1）。

选择在编译期完成：compile 把选中 keys 写进一次性私有目录
`gherkin/generated/.gqt-run-<uuid>/`（事先为空，非空即拒），run 对该
目录整目录执行——目录即选择集，绕开 GUT -gselect 子串碰撞（选 {a} 不会
误吸 test_ab.gd）。执行前后做对账五项：

  R1 生成数==选中数          generated_eq_selected
  R2 执行脚本集==生成词干集  executed_scripts_eq_generated
  R3 计数相等                executed_count_eq_expected
  R4 未选/旧 generated 缺席  unselected_absent（含主目录字节级快照比对）
  R5 私有目录重放语义        replay_checked

五项全过 → 清理零残留（私有目录移除；父目录为本管线创建且已空才一并
移除，KOL 主 generated 有既有产物则原样保留）；任一不过 → 私有目录保留
现场、ok=false。主 gherkin/ir|generated 全程只读不碰。W4 成本探针
（run_gherkin_probe）实测「编译 + 执行」墙钟，产出
performance.gherkin_probe 记录。

SEE-1624：features 只从 `addons/gqt_gherkin/features` 单根解析（缺根/
空集 fail-loud）；run_suite_dir 预检（addon validator 拉起一次）先于
业务执行。
"""

from __future__ import annotations
from godot_qa_toolkit.digest import sha256_file
from godot_qa_toolkit.gutexec import parse as _gparse, test_mark

import hashlib
import json
import re
import shutil
import subprocess
import time
import uuid
from pathlib import Path

from godot_qa_toolkit.gherkin.addon import (SUITE_OWNER_MARKER, AddonError, compile_preflight,
                    features_root, is_owned_suite_dir, normalize_feature_key,
                    resolve_feature, run_validator_preflight)
from godot_qa_toolkit.gutexec.engine import isolated_godot_env
from godot_qa_toolkit.gherkin.compile import compile_feature, out_dir_error
from godot_qa_toolkit.gherkin.run import (GherkinRunError, _strip_ansi,
                  gherkin_perf_entry, attach_perf_block,
                  replay_check)
from godot_qa_toolkit.gutexec.engine import (GateWaitTimeoutError, GlobalGodotGate,
                              resolve_gate_wait_s)
from godot_qa_toolkit.gutexec.parse import _looks_like_godot_launch_failure
from godot_qa_toolkit.gutexec.engine import godot_command, spawn_godot

SUITES_VERSION = "gherkin-suite/1"
PROBE_VERSION = "gherkin-probe/1"
EXTRAPOLATION_ASSUMPTION = "linear-in-feature-count"


class SuiteError(Exception):
    """私有目录生命周期违例（非空创建、未知 key、清理失败等）。"""


def create_suite_dir(project_root: str | Path, *,
                     run_uuid: str | None = None) -> Path:
    """创建一次性私有目录 `<root>/gherkin/generated/.gqt-run-<uuid>/`。

    事先为空是硬约束：同路径已存在 = SuiteError（绝不复用旧目录，防旧
    generated 混入选择集）。
    """
    root = Path(project_root)
    token = run_uuid or uuid.uuid4().hex[:12]
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", str(token)):
        raise SuiteError(
            f"private suite token must be a short path-safe name: {token!r}")
    d = root / "gherkin" / "generated" / f".gqt-run-{token}"
    if d.exists():
        raise SuiteError(
            f"private suite dir already exists (must be created empty): {d}")
    try:
        d.mkdir(parents=True)
        # 所有权标记：清理只删带此标记的目录（调用方目录永不被删）。
        # 所有权标记内容 = 本目录名（绑定身份）：复制到别处的 marker 内容不匹配
        # → 调用方目录永不被删（§SPEC-019 CRITICAL-1）。
        (d / SUITE_OWNER_MARKER).write_text(d.name + "\n", encoding="utf-8")
    except OSError as e:
        # SEE-1666 §SPEC-007（QA F1 + O2）：创建失败具名化，且把刚建的
        # 目录回收掉再抛——半建的未标记目录会被 `cleanup_suite_dir`
        # 判 kept-caller-owned 而永久遗留（QA O2：标记写失败形态）。
        import shutil

        shutil.rmtree(d, ignore_errors=True)
        raise SuiteError(
            f"private suite dir create failed: {d}: {e}") from e
    return d


# SEE-1624：features 解析收口到 addon 单根（缺根/空集/未知 key 均具名
# fail-loud），此处不再持有旧布局常量。

def parse_probe_keys(raw_keys: str) -> list[str]:
    """keys 面预检单源（SEE-1772 §SPEC-007 I10：自 cli_gherkin run 叶的
    切分+空判迁移；与 compile_keys_auto_suite 的键前置同一「no keys
    parsed」判定语义）：逗号分隔 → strip → 去空，全空即 SuiteError。
    入口只管把 SuiteError 映射进既有信封出口。"""
    keys = [k.strip() for k in raw_keys.split(",") if k.strip()]
    if not keys:
        raise SuiteError("no keys parsed")
    return keys


# SEE-1772 §SPEC-007 I10：keys 模式预检公开单源（compile_keys_auto_suite
# 与入口 --keys --out-dir 分支共用；错误类型与出现顺序不变）。
def preflight_and_resolve_keys(root, key_list):
    compile_preflight(root)          # AddonError：schema 缺/损/漂移等
    for k in key_list:
        resolve_feature(root, k)     # AddonError：未知 key / 缺根 / 空集


def compile_keys_auto_suite(project_root: str | Path,
                            keys: list[str]) -> dict:
    """自动创建私有套件并编译选中 keys（§SPEC-016 / C1-R2）。

    纪律：键解析（单根 features）与 schema 纯解析握手**先于任何目录
    创建**；编译期任一异常回收本函数创建的目录后重抛——失败路径零
    `.gqt-run-*` 残留（QA DEF-1/1b/1c）。显式 --out-dir 场景由调用方
    持有目录，不走本函数。"""
    root = Path(project_root)
    selected = sorted({normalize_feature_key(k) for k in keys})
    if not selected:
        raise SuiteError("no keys parsed")
    preflight_and_resolve_keys(root, selected)
    suite_dir = create_suite_dir(root)
    try:
        return compile_keys_to_suite(root, selected, suite_dir)
    except BaseException:
        # 编译中失败（含 parse 错误、写入异常）：回收已建目录，零残留。
        try:
            cleanup_suite_dir(suite_dir, root)
        except OSError:
            pass
        raise


def compile_keys_to_suite(project_root: str | Path, keys: list[str],
                          suite_dir: str | Path) -> dict:
    """把选中 keys 逐个编译进私有目录（out_dir 分支），返回选择集记录。

    编译期完成选择：只有选中 keys 的产物进目录——目录即选择集。
    """
    root = Path(project_root)
    suite_dir = Path(suite_dir)
    selected = sorted({normalize_feature_key(k) for k in keys})

    # DEF-B：多 key 单次调用的 out_dir 校验**只做一次**（在写入任何 key 之前）
    # ——逐 key 复检会被同批产物触发 "out_dir must be empty"。
    reason = out_dir_error(suite_dir, root)
    if reason is not None:
        raise SuiteError(reason)
    manifests: dict[str, dict] = {}
    for key in selected:
        f = resolve_feature(root, key)
        suite, error = compile_feature(f, root, write=True,
                                       out_dir=suite_dir,
                                       prepared_out_dir=True)
        if error is not None:
            raise SuiteError(f"compile failed for {key}: {error['reason']}")
        manifests[key] = suite.manifest
    gen = suite_dir / "generated"
    for key in selected:
        for must in (f"test_{key}.gd", f"{key}.manifest.json"):
            if not (gen / must).is_file():
                raise SuiteError(f"compile wrote no {must} for key {key}")
    # SEE-1772 §SPEC-007 I10：wrote 披露单源——suite-dir 相对布局
    # （目录即选择集）属领域知识，入口不再手写路径模板。
    return {"keys": selected, "suite_dir": str(suite_dir),
            "wrote": [f"generated/test_{k}.gd" for k in selected],
            "manifests": manifests}


# 真机 GUT 9.6 输出锚定（lab 实跑证据）：运行流按脚本分段，脚本头是独占
# 一行的 res://….gd 路径；段内 `* test_x` 归属该脚本。跨脚本同名测试
# （不同 feature 同名场景）只有靠脚本段才能区分——R2/R3 以脚本段为准。
_SCRIPT_HEADER_RE = re.compile(r"^res://\S+\.gd$")
_SUMMARY_MARKER = "Run Summary"
# GUT 运行流把生命周期钩子也以 `* name` 打进脚本段（真机锚定：aidomain
# 探针 11 行 = 10 测试 + before_all）——钩子不是测试，排除出对账计数。
_GUT_HOOKS = frozenset(
    {"before_all", "after_all", "before_each", "after_each"})


def _executed_scripts(gut_output: str) -> dict[str, list[str]]:
    """运行流解析：{script res:// path: [执行过的 test 名]}（仅 Run
    Summary 之前的运行流段；Summary 段用 `-` 前缀会重复计数）。"""
    flow: dict[str, list[str]] = {}
    current: str | None = None
    for line in _strip_ansi(gut_output).splitlines():
        if _SUMMARY_MARKER in line:
            break
        s = line.strip()
        if _SCRIPT_HEADER_RE.match(s):
            current = s
            flow.setdefault(current, [])
        elif current is not None and s.startswith("*"):
            parts = s.split()
            # GUT 运行流 `*` 行不止测试：孤儿节点报告 `* [Class:<Node#id>`
            # 也走同前缀（真机全量 36 特性实证：5 脚本 630 条 vs 154 期望）。
            # 只计数 GUT 命名约定的 test_ 前缀条目，孤儿/杂行不入对账。
            if len(parts) >= 2 and parts[1].startswith("test_") \
                    and parts[1] not in _GUT_HOOKS:
                flow[current].append(parts[1])
    return flow


def snapshot_main(root: Path) -> dict[str, str]:
    """主 gherkin/ir|generated 字节级快照（.gqt-run-* 私有目录除外）。"""
    snap: dict[str, str] = {}
    for d in (root / "gherkin" / "ir",
              root / "gherkin" / "generated"):
        if not d.is_dir():
            continue
        for p in sorted(d.rglob("*")):
            if not p.is_file():
                continue
            rel = p.relative_to(root).as_posix()
            if ".gqt-run-" in rel:
                continue
            snap[rel] = sha256_file(p)
    return snap


def reconcile(project_root: str | Path, suite_dir: str | Path,
              keys: list[str], gut_output: str, *,
              replay_ok: bool = False,
              main_snapshot: dict[str, str] | None = None) -> dict:
    """gherkin-suite/1 对账五项。纯检查无副作用（清理归 run_suite_dir）。"""
    root = Path(project_root)
    suite_dir = Path(suite_dir)
    # key 归一：编译产物按归一键命名（my-demo → my_demo），对账必须用同一
    # 口径读 manifest/生成物（§SPEC-019 HIGH-4：原按原 key 读 → 崩）。
    keys = sorted({normalize_feature_key(k) for k in keys})
    gen = suite_dir / "generated"
    expected_files = {f"test_{k}.gd" for k in keys}
    actual_files = {p.name for p in gen.glob("test_*.gd")}
    r1 = actual_files == expected_files
    flow = _executed_scripts(gut_output)
    executed_scripts = sorted(flow)
    manifests = {
        k: json.loads((gen / f"{k}.manifest.json").read_text(encoding="utf-8"))
        for k in keys
    }
    name_to_stems: dict[str, list[str]] = {}
    for k, man in manifests.items():
        for a in man["attribution"]:
            name_to_stems.setdefault(a["test_name"], []).append(k)
    # R2 执行脚本集==生成词干集：脚本段文件名逐一对应 test_<key>.gd
    executed_script_files = {Path(p).name for p in executed_scripts}
    r2 = executed_script_files == expected_files and all(
        Path(p).name in expected_files for p in executed_scripts)
    # R3 计数相等：脚本段内测试条目数（脚本作用域多重度，同名不塌缩）
    entries = [(s, n) for s, names in flow.items() for n in names]
    unknown = sorted({n for _, n in entries if n not in name_to_stems})
    expected_total = sum(len(m["attribution"]) for m in manifests.values())
    r3 = len(entries) == expected_total and not unknown
    executed = {n for _, n in entries}
    if main_snapshot is None:
        main_snapshot = snapshot_main(root)
    # R4 只管主目录快照一致性——文件集对账是 R1 的职责（tidy L1：去重
    # 首合取，行为等价，X4 守卫用例保持绿即证）。
    r4 = snapshot_main(root) == main_snapshot
    return {
        "suite_version": SUITES_VERSION,
        "suite_dir": str(suite_dir),
        "keys": keys,
        "rules": {
            "generated_eq_selected": r1,
            "executed_scripts_eq_generated": r2,
            "executed_count_eq_expected": r3,
            "unselected_absent": r4,
            "replay_checked": bool(replay_ok),
        },
        "reconcile_ok": r1 and r2 and r3 and r4 and bool(replay_ok),
        "ok": r1 and r2 and r3 and r4 and bool(replay_ok),
        "generated_files": sorted(actual_files),
        "executed_scripts": executed_scripts,
        "executed_tests": sorted(executed),
        "unknown_executed": unknown,
    }


def ensure_suite_dir_in_project(project_root: str | Path,
                                suite_dir: str | Path) -> Path:
    """入口 containment（§SPEC-019 DEF-2）：私有套件目录必须在**项目内**。

    在重放/validator/Godot 之前调用：项目外路径具名失败（SuiteError →
    CLI 单 JSON、无 traceback），不读取 caller 文件。返回解析后的路径。"""
    try:
        root = Path(project_root).resolve()
        sd = Path(suite_dir).resolve()
    except (OSError, RuntimeError) as e:
        # RuntimeError = symlink loop：具名域错误，不得裸逃逸破坏单 JSON 契约。
        raise SuiteError(
            f"--suite-dir/project root cannot be resolved "
            f"({type(e).__name__}: {e}) — symlink loops are rejected") from e
    try:
        sd.relative_to(root)
    except ValueError:
        raise SuiteError(
            f"--suite-dir is outside the project root: {sd} — a private "
            f"suite dir must live under {root} (caller-owned dirs outside "
            f"the project are never touched by gqt)") from None
    return sd


def cleanup_suite_dir(suite_dir: Path, project_root: str | Path) -> str:
    sd = Path(suite_dir)
    if not is_owned_suite_dir(sd, project_root):
        # 调用方持有目录：永不清空/删除（可能含调用方文件）。
        return "kept-caller-owned"
    parent = sd.parent
    # §SPEC-051：统一删除阶梯——正常删 → 恢复写位后强删 → 仍失败具名
    # stderr 报出（所有权标记规则不变）。阶梯的公共实现在中立模块
    # `fileops`（4b L-AE：gherkin 包不反向依赖 measurement）。
    from godot_qa_toolkit.fileops import force_rmtree

    force_rmtree(sd, "gherkin suite")
    # 零残留：父目录（受管的 gherkin/generated）若已空 → 一并移除；
    # 主 generated 有既有产物（KOL 实树）则 rmdir 失败原样保留。
    try:
        parent.rmdir()
    except OSError:
        pass
    return "removed"


def _suite_test_failures(suite_dir: Path, keys: list[str],
                         gut_output: str, returncode: int) -> tuple[bool, list[dict]]:
    """D-007：从完整 GUT 输出解析失败对并按 (脚本, 测试名) 回译 manifest 归因。"""
    evidence = _gparse.script_evidence(gut_output)
    failing = evidence["failing"]
    pairs = {(s, n) for s, n in evidence["pairs"]}
    by_pair: dict[tuple[str, str], dict] = {}
    for k in keys:
        man_p = suite_dir / "generated" / f"{k}.manifest.json"
        if not man_p.is_file():
            continue
        man = json.loads(man_p.read_text(encoding="utf-8"))
        script = next((s for s in evidence["executed"]
                       if Path(s).name == f"test_{k}.gd"),
                      f"res://gherkin/generated/test_{k}.gd")
        for a in man.get("attribution") or []:
            by_pair[(script, a["test_name"])] = {
                "test": a["test_name"], "scenario": a["scenario"],
                "line": a["scenario_line"], "feature_key": k,
                "reason": "generated gherkin test failed"}
    failures: list[dict] = []
    for t in failing:
        key = next((pair for pair in sorted(pairs) if pair[1] == t
                    and pair in by_pair), None)
        if key is None and (f"res://gherkin/generated/test_{keys[0]}.gd", t) in by_pair:
            key = (f"res://gherkin/generated/test_{keys[0]}.gd", t)
        if key is not None and key in by_pair:
            failures.append(dict(by_pair[key]))
        else:
            failures.append({"test": t, "scenario": None, "line": 0,
                             "reason": "failing test not attributable via manifest"})
    if returncode != 0 and not failing:
        failures.append({
            "test": None, "scenario": None, "line": 0,
            "reason": f"GUT exited {returncode} with no parseable failing tests"})
    return (returncode == 0 and not failing), failures


@gherkin_perf_entry("gherkin_run")
def run_suite_dir(project_root: str | Path, suite_dir: str | Path,
                  timeout_s: int = 120) -> dict:
    """私有目录全生命周期：重放(R5) → 整目录 GUT 执行 → 对账五项 → 清理。

    任一重放失配 = GherkinRunError（先于 GUT，不执行不可信产物）；对账
    不过 = ok=false 且私有目录保留现场；全过 = 清理零残留。
    SEE-1624 §SPEC-003：入口预检（addon validator 拉起一次）先于重放与
    业务执行。（§SPEC-023 入口收敛：租约自持/自挂披露。）
    """
    # 入口 containment 必须先于一切读取与 Godot 拉起（DEF-2）：项目外
    # 路径具名失败，不 glob、不 replay、不拉起 validator。ensure 同时把
    # symlink loop 转成具名 SuiteError（不得裸 RuntimeError 逃逸）。
    suite_dir = ensure_suite_dir_in_project(project_root, suite_dir)
    root = Path(project_root).resolve()
    gen = suite_dir / "generated"
    keys = sorted(p.name.removesuffix(".manifest.json")
                  for p in gen.glob("*.manifest.json"))
    if not keys:
        raise SuiteError(f"private suite dir has no compiled manifests: {gen}")
    gut = root / "addons" / "gut" / "gut_cmdln.gd"
    if not gut.is_file():
        raise GherkinRunError(f"GUT runner not found: {gut}")
    # SEE-1624 §SPEC-003/016 次序：重放（含纯解析握手，零 Godot）先行，
    # validator 拉起紧随其后、业务 GUT 之前。
    snapshot = snapshot_main(root)
    for k in keys:
        replay_check(root, k, suite_dir=suite_dir)
    try:
        run_validator_preflight(root)
    except AddonError as e:
        raise GherkinRunError(f"gherkin preflight failed: {e}") from e
    try:
        from godot_qa_toolkit import runplan
        from godot_qa_toolkit.gherkin.runplan_adapter import (
            GherkinHeadlessAdapter, leg_infos_from_obs)

        rel = suite_dir.relative_to(root).as_posix()
        key_scripts = {
            k: f"res://{rel}/generated/test_{k}.gd" for k in keys}
        with isolated_godot_env() as iso_env:
            adapter = GherkinHeadlessAdapter(
                root, key_scripts, env_extra=dict(iso_env))
            spec = runplan.RunSpec(
                kind=runplan.RunKind.GHERKIN_ASSERT, units=tuple(keys),
                project_root=str(root))
            obs = runplan.execute_run(
                spec, runplan.RunOptions(channel="cold", parallelism=1,
                                         num_batches=1,
                                         perf_entry="gherkin_run"),
                timeout_s=timeout_s, project_root=str(root),
                adapters=runplan.RunAdapters(gherkin_suite=adapter))
        infos = leg_infos_from_obs(obs)
        gw = next((i for i in infos
                   if i.get("status") == "gate_wait_timeout"), None)
        if gw is not None:
            ev = gw.get("evidence") or {}
            cap = ev.get("gate_wait_timeout_s")
            src = ev.get("gate_wait_source")
            raise GateWaitTimeoutError(
                f"godot gate wait exceeded ({cap}s, {src})",
                cap_s=cap, source=src)
        if any(i.get("status") == "engine_slot_denied" for i in infos):
            raise GateWaitTimeoutError(
                "perf engine gate denied (engine slot denied)", cap_s=None,
                source="perf engine gate: credit/slot")
        if any(i.get("status") == "timeout" for i in infos):
            raise subprocess.TimeoutExpired("gherkin suite", timeout_s)
        stdout = "\n".join((i.get("stdout") or "") for i in infos)
        stderr = "\n".join((i.get("stderr") or "") for i in infos)
        rcs = [i.get("rc") for i in infos if i.get("rc") is not None]
        rc = next((x for x in rcs if x != 0), (rcs[0] if rcs else 1))
        r = type("HeadlessResult", (), {
            "stdout": stdout, "stderr": stderr, "returncode": rc})()
    except subprocess.TimeoutExpired as e:
        raise GherkinRunError(
            f"GUT timed out after {timeout_s}s on private suite dir") from e
    except GateWaitTimeoutError as e:
        raise GherkinRunError(
            f"gate_wait_timeout: godot gate wait exceeded ({e.cap_s}s, "
            f"{e.source}) on private suite dir — engine never started "
            f"(named, not a pass)") from e
    output = _strip_ansi((r.stdout or "") + "\n" + (r.stderr or ""))
    if _looks_like_godot_launch_failure(output):
        tail = "\n".join(output.splitlines()[-10:])
        raise GherkinRunError(
            f"godot launch failed on private suite dir: {tail}")
    record = reconcile(root, suite_dir, keys, output,
                       replay_ok=True, main_snapshot=snapshot)
    tests_green, failures = _suite_test_failures(
        suite_dir, keys, output, r.returncode)
    record["tests_green"] = tests_green
    record["failures"] = failures
    record["ok"] = record["reconcile_ok"] and tests_green
    if record["ok"]:
        record["cleanup"] = cleanup_suite_dir(suite_dir, root)
    else:
        record["cleanup"] = "kept-on-failure"
    # §SPEC-009（工作项 G / QA DEF-3）：私有套件形态与默认路径同一落点
    # ——公用入口取分离两路输出；成功/失败出口都落（有诊断才落键，零
    # 诊断零键增量），判定与退出码不消费它。
    from godot_qa_toolkit.gherkin.run import _land_gherkin_diagnostics, _with_gut_diagnostics
    return _with_gut_diagnostics(record, _land_gherkin_diagnostics(r))


@gherkin_perf_entry("gherkin_run")
def run_gherkin_probe(project_root: str | Path, keys: list[str],
                         timeout_s: int = 120) -> dict:
    """W4 gherkin 成本探针：私有目录管线实测「编译 + 执行」墙钟。

    §SPEC-016 / C1-R2：编译前失败（缺根/未知 key/schema）零目录创建；
    编译后、业务 GUT 前的失败（重放/validator 红）回收本探针创建的私有
    目录——probe 入口与 measure 核心路径同纪律（QA DEF-2）。
    SEE-1802 2B（G4 漏斗消费点，§2.5）：探针 = 双臂/主引擎之外的可选
    引擎活动——经 `perf.optional_engine_slot` 补额短等让路：额度被拒
    （`EngineSlotDenied`）即跳过并具名披露（`skipped_reason`），绝不
    影响测试判定；无活动租约直通，行为与改前一致。"""
    from godot_qa_toolkit.gutexec import perf as _perf
    from godot_qa_toolkit.gutexec.perf import (BudgetUnavailableError,
                                BudgetWaitTimeoutError, EngineSlotDenied)
    root = Path(project_root)
    selected = sorted({normalize_feature_key(k) for k in keys})
    slot = _perf.optional_engine_slot()
    try:
        slot.__enter__()
    except EngineSlotDenied as e:
        return {"probe_version": PROBE_VERSION, "keys": selected,
                "suite_ok": False, "skipped_reason": "extra_engine_denied",
                "error": str(e)}
    except BudgetWaitTimeoutError as e:
        return {"probe_version": PROBE_VERSION, "keys": selected,
                "suite_ok": False, "skipped_reason": "budget_wait_timeout",
                "error": str(e)}
    except BudgetUnavailableError as e:
        return {"probe_version": PROBE_VERSION, "keys": selected,
                "suite_ok": False, "skipped_reason": "budget_unavailable",
                "error": str(e)}
    try:
        return _gherkin_probe_body(root, selected, timeout_s)
    finally:
        slot.__exit__(None, None, None)


def _gherkin_probe_body(root: Path, selected: list[str],
                        timeout_s: int) -> dict:
    """探针本体（2B 自 run_gherkin_probe 抽出，行为逐行等价）。"""
    t0 = time.monotonic()
    try:
        compile_rec = compile_keys_auto_suite(root, selected)
    except (AddonError, SuiteError) as e:
        # 诊断面具名降级（reason 落 error 键）：发现面违例不冒充测量
        # 成功，也不向 CLI 裸抛；目录未创建（helper 保证）或已回收。
        return {"probe_version": PROBE_VERSION, "keys": selected,
                "suite_ok": False, "error": str(e)}
    suite_dir = Path(compile_rec["suite_dir"])
    compile_s = time.monotonic() - t0
    t1 = time.monotonic()
    try:
        record = run_suite_dir(root, suite_dir, timeout_s)
    except (SuiteError, GherkinRunError):
        # 业务 GUT 前失败（重放/预检）：探针创建的目录零残留后按原
        # 异常路径上抛（CLI JSON 出口具名披露）。
        try:
            cleanup_suite_dir(suite_dir, root)
        except OSError:
            pass
        raise
    run_s = time.monotonic() - t1
    out = {
        "probe_version": PROBE_VERSION,
        "keys": selected,
        "compile_s": round(compile_s, 3),
        "run_s": round(run_s, 3),
        "extrapolation_assumption": EXTRAPOLATION_ASSUMPTION,
        "suite_ok": record.get("reconcile_ok", record["ok"]),
        "reconciliation": record,
    }
    # §SPEC-009（工作项 G / QA DEF-3）：`--gherkin-probe-keys` 形态经
    # `run_suite_dir` 跑 GUT——诊断同样提到探针输出顶层（与 `gherkin
    # run` 默认形态同形；零诊断零键增量）。
    if record.get("gut_diagnostics"):
        out["gut_diagnostics"] = record["gut_diagnostics"]
    return out
