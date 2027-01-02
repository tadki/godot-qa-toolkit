"""gherkin run：headless 执行生成套件 + 三件哈希绑定重放校验 + 契约回译。

执行前重放校验（§SPEC-1426-07，失配 = run_error，无告警放行档）：
manifest 里的 ir_hash / generated_hash 必须与磁盘上 IR、生成 .gd 的实际
sha256 一致——手改任一生成物即拒绝执行（防手改作弊样本放行）。

执行形态同构 mutation：一次性 godot --headless 子进程跑 GUT（-gdir 指向
gherkin/generated），跑完即弃；输出经归因 manifest 回译为统一契约
{tool, ok, summary, failures}。
"""

from __future__ import annotations

import functools
import json
import re
import subprocess
import sys
from pathlib import Path

from godot_qa_toolkit.gutexec import test_mark
from godot_qa_toolkit.gherkin import OPS_VERSION
from godot_qa_toolkit.gherkin.compile import GENERATED_DIR, WORKER_FILENAME, sha256_of
from godot_qa_toolkit.gherkin.addon import (AddonError, compile_preflight, features_root,
                    normalize_feature_key, run_validator_preflight)
from godot_qa_toolkit.gutexec.engine import isolated_godot_env
from godot_qa_toolkit.gutexec.parse import (
    _looks_like_godot_launch_failure,
    _parse_failing_tests,
)
from godot_qa_toolkit.gutexec import perf as _perf
from godot_qa_toolkit.gutexec.engine import godot_command, spawn_godot
from godot_qa_toolkit.gutexec.engine import (GateWaitTimeoutError, GlobalGodotGate,
                              resolve_gate_wait_s)


class GherkinRunError(Exception):
    """重放校验失败 / godot 启动失败——run_error，不产出 verdict。"""


def _contained_path(project_root: Path, value: str, what: str) -> Path:
    """manifest 内路径必须留在项目根内（Final Review #2：路径逃逸）。

    绝对路径、`..` 逃逸、symlink 指向项目外一律具名拒绝——replay 不得
    信任 manifest 自述的 ir_path/source_path。"""
    raw = str(value or "")
    rel = raw.removeprefix("res://")
    try:
        root = project_root.resolve()
        candidate = Path(rel)
        resolved = (candidate if candidate.is_absolute()
                    else (root / rel)).resolve()
    except (OSError, RuntimeError) as e:
        raise GherkinRunError(
            f"{what} cannot be resolved ({type(e).__name__}: {e}) — "
            f"symlink loops are rejected") from e
    try:
        resolved.relative_to(root)
    except ValueError:
        raise GherkinRunError(
            f"{what} outside the project root: {raw} — paths outside the "
            f"project root are rejected (absolute and '..' escapes both "
            f"refused)") from None
    return resolved


def replay_check(project_root: str | Path, feature_key: str,
                 *, suite_dir: str | Path | None = None) -> dict:
    """三件哈希绑定重放校验。失配 raise GherkinRunError。返回 manifest。

    suite_dir 给定时读私有目录（§SPEC-035）：manifest/生成 .gd/worker 都取
    `<suite_dir>/generated/`，IR 仍按 manifest.ir_path（项目相对 res://
    路径）解析——私有目录在 gherkin/generated/.gqt-run-<uuid>/ 内，
    res:// 语义不变。

    §SPEC-1426-24 重锚防线：manifest 可被整体替换为攻击者自造的三件一致
    组合（重锚），故 run 侧额外把 manifest.source_path 指向的源 .feature
    现场重编译，核对产出 IR 与磁盘 IR 哈希一致——锚定回源文件。源文件
    缺失 = run_error（防删源保伪造产物）。重锚核对无旁路参数（原
    source_check 形参为参数化旁路面，已移除）。

    SEE-1624 §SPEC-016：重放校验是纯域检查（零 Godot）——先过
    `compile_preflight` 纯解析握手（单根/schema 契约），再核产物哈希；
    validator 拉起属独立阶段（run_validator_preflight），由调用方排在
    本函数之后、业务执行之前。缺 Godot 二进制不得抢占下文域错误。
    """
    root = Path(project_root)
    try:
        compile_preflight(root)
    except AddonError as e:
        raise GherkinRunError(f"gherkin preflight failed: {e}") from e
    # 键规范化全链一致（Final Review #11）：请求键与产物键同源。
    feature_key = normalize_feature_key(feature_key)
    gen_dir = (Path(suite_dir) / "generated") if suite_dir is not None \
        else root / GENERATED_DIR
    man_path = gen_dir / f"{feature_key}.manifest.json"
    if not man_path.is_file():
        raise GherkinRunError(f"manifest missing: {man_path}")
    try:
        manifest = json.loads(man_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as e:
        raise GherkinRunError(
            f"manifest unreadable or corrupt: {man_path} "
            f"({type(e).__name__}: {e}) — recompile with "
            f"gqt gherkin compile --write") from e
    if not isinstance(manifest, dict):
        raise GherkinRunError(
            f"manifest unreadable or corrupt: {man_path} (not a JSON "
            f"object) — recompile with gqt gherkin compile --write")
    if manifest.get("ops_version") != OPS_VERSION:
        raise GherkinRunError(
            f"manifest ops_version {manifest.get('ops_version')!r} != {OPS_VERSION!r}")
    # 键绑定（Final Review #2）：manifest 自述的 feature_key 必须与请求键
    # 一致——伪造 manifest 不得换绑到别的产物。
    bound_key = manifest.get("feature_key")
    if bound_key != feature_key:
        raise GherkinRunError(
            f"manifest feature_key {bound_key!r} does not match requested "
            f"key {feature_key!r} — artifact key binding mismatch")
    ir_path = _contained_path(root, manifest.get("ir_path", ""),
                              "manifest ir_path")
    if not ir_path.is_file():
        raise GherkinRunError(f"IR file missing: {ir_path}")
    gd_path = gen_dir / f"test_{feature_key}.gd"
    if not gd_path.is_file():
        raise GherkinRunError(f"generated test missing: {gd_path}")
    ir_hash = sha256_of(ir_path.read_text(encoding="utf-8"))
    gd_hash = sha256_of(gd_path.read_text(encoding="utf-8"))
    if ir_hash != manifest["ir_hash"]:
        raise GherkinRunError(
            f"IR hash mismatch — gherkin/ir was modified after compile "
            f"(expected {manifest['ir_hash'][:12]}, got {ir_hash[:12]})")
    if gd_hash != manifest["generated_hash"]:
        raise GherkinRunError(
            f"generated test hash mismatch — gherkin/generated was modified "
            f"after compile (expected {manifest['generated_hash'][:12]}, "
            f"got {gd_hash[:12]})")
    # SEE-1624 §SPEC-004：worker 生成物与 worker_hash 在 replay 中必需，
    # 旧产物不得按兼容路径放行（缺文件/缺声明均具名拒绝）。
    worker_path = gen_dir / WORKER_FILENAME
    if not worker_path.is_file():
        raise GherkinRunError(
            f"worker artifact missing: {worker_path} — recompile with "
            f"gqt gherkin compile --write (pre-migration artifacts are "
            f"not accepted)")
    declared_worker_hash = manifest.get("worker_hash")
    if not isinstance(declared_worker_hash, str) or not declared_worker_hash:
        raise GherkinRunError(
            f"manifest is missing the required worker_hash binding for "
            f"{WORKER_FILENAME} — recompile with gqt gherkin compile "
            f"--write (pre-migration artifacts are not accepted)")
    worker_hash = sha256_of(worker_path.read_text(encoding="utf-8"))
    if worker_hash != declared_worker_hash:
        raise GherkinRunError(
            f"worker hash mismatch — gherkin/generated/{WORKER_FILENAME} "
            f"was modified after compile (expected "
            f"{declared_worker_hash[:12]}, got {worker_hash[:12]})")
    _reanchor_check(root, manifest, ir_hash)
    return manifest


def _reanchor_check(root: Path, manifest: dict, ir_hash: str) -> None:
    """重锚对抗：源 .feature 重编译哈希必须与磁盘 IR 一致。"""
    from godot_qa_toolkit.gherkin.compile import build_ir
    try:
        src = _contained_path(root, manifest.get("source_path", ""),
                              "manifest source_path")
    except GherkinRunError as e:
        raise GherkinRunError(
            f"manifest source outside the strict single root: {e}") from e
    allowed = features_root(root).resolve()
    if src.parent != allowed:
        raise GherkinRunError(
            f"manifest source outside the strict single root: {src} — "
            f"re-anchoring is only allowed for sources under "
            f"addons/gqt_gherkin/features/")
    if not src.is_file():
        raise GherkinRunError(
            f"source feature missing: {src} — manifest cannot be re-anchored "
            f"to its source; generated artifacts are untrusted")
    try:
        ir = build_ir(src.read_text(encoding="utf-8"), str(src))
    except Exception as e:  # noqa: BLE001 — 解析失败也是重锚失败
        raise GherkinRunError(
            f"source feature {src} no longer compiles ({e}) — "
            f"generated artifacts are untrusted") from e
    recompiled = sha256_of(json.dumps(ir, ensure_ascii=False, indent=2,
                                      sort_keys=True))
    if recompiled != ir_hash:
        raise GherkinRunError(
            f"source-feature recompile hash mismatch — gherkin/ir does not "
            f"correspond to {src} (manifest may have been re-anchored; "
            f"expected {ir_hash[:12]}, recomputed {recompiled[:12]})")


def _generated_suite_scripts(root: Path) -> set[str]:
    """生成目录里的套件脚本名集合（test_*.gd）。"""
    gen = root / GENERATED_DIR
    if not gen.is_dir():
        return set()
    return {p.name for p in gen.glob("test_*.gd")}


def gut_run_args(root: Path, feature_key: str) -> "tuple[list[str], bool]":
    """`--key` 的 GUT 选跑参数（SEE-1667 A-BUG-07）。

    键归一与 replay 同源（连字 key 的生成脚本是归一名 test_my_demo.gd）。
    生成目录只有本 key 一个套件 → 沿用 `-gdir` 整目录（行为与修前一致，
    项目 .gutconfig.json 其余选项全部生效）；多 key 并存 → `-gtest`
    精确选跑本 key 脚本并配 `-gconfig=` 抑制项目 gutconfig dirs 合并
    （GUT 优先级 default < gutconfig < 命令行，单用 -gtest 会被项目
    dirs 放大成整面）。返回 (追加分片参数, 是否精确选跑)。"""
    ours = f"test_{normalize_feature_key(feature_key)}.gd"
    others = _generated_suite_scripts(root) - {ours}
    if not others:
        return (["-gdir=res://" + GENERATED_DIR, "-gexit"], False)
    return (["-gtest=res://" + GENERATED_DIR + "/" + ours, "-gconfig=",
             "-gexit"], True)


def assert_key_selection_honored(output: str, feature_key: str,
                                 precise: bool) -> None:
    """fail-closed 对账（仅精确选跑形态）：GUT 运行流的执行脚本集必须
    等于本 key 的脚本（归一键同源）——其它 key 的结果并入（A-082：
    tests_executed=4、红并绕、scenario:null）或本 key 漏跑都具名拒绝，
    不产 verdict。"""
    if not precise:
        return
    from godot_qa_toolkit.gherkin.suite import _executed_scripts

    ours = f"res://{GENERATED_DIR}/test_{normalize_feature_key(feature_key)}.gd"
    executed = set(_executed_scripts(output))
    if executed != {ours}:
        raise GherkinRunError(
            "key selection not honored: executed scripts "
            f"{sorted(executed) or ['<none>']} != [{ours}] — refusing to "
            "attribute this run to the requested key alone")


def plan_key_selection(root: Path,
                       feature_key: str) -> "tuple[list[str], bool, dict]":
    """`--key` 选跑决策 + 具名披露面（SEE-1667 复核返工目标6）。

    精确选跑形态必须显式披露：走了 -gtest 选跑、项目 .gutconfig.json
    整体未生效（-gconfig= 抑制合并）。返回 (追加分片参数, 是否精确,
    披露 dict)——披露只进 summary（whole_dir 旧形态零新键）。"""
    sel_args, precise = gut_run_args(root, feature_key)
    if not precise:
        return sel_args, False, {"mode": "whole_dir"}
    key = normalize_feature_key(feature_key)
    return sel_args, True, {
        "mode": "precise",
        "script": f"res://{GENERATED_DIR}/test_{key}.gd",
        "project_gutconfig_bypassed": True,
    }


def print_key_selection_notice(disc: dict) -> None:
    """精确选跑的 stderr 具名披露——run 与 mutate 两通道同一文案出处
    （复核返工目标6）。"""
    print(f"gherkin: precise key selection — running only "
          f"{disc['script']} (-gtest); the project's "
          f".gutconfig.json is bypassed (-gconfig=)", file=sys.stderr)


def _with_gut_diagnostics(out: dict, diags: "list[dict]") -> dict:
    """§SPEC-010 落点：有诊断才落键（零键增量），判定不消费。"""
    if diags:
        out["gut_diagnostics"] = diags
    return out


# SEE-1772 §SPEC-007 I1：公开入口（同一对象）。
with_gut_diagnostics = _with_gut_diagnostics


# SEE-1772 §SPEC-007 I10：gherkin 命令信封组装公开单源（诊断键与默认
# --key 形态同位——输出顶层，summary 里不重复）。入口只剩参数解析与输出。
# SEE-1772 §SPEC-007 I8：gherkin 错误信封公开单源（7 份手写收敛）。
def gherkin_error_envelope(error_msg: str, flag: str) -> dict:
    """flag ∈ {"run_error", "suite_error", "addon_error"}：summary.error 带
    flag:True，failures[].reason 形如 "{flag}: {msg}"。"""
    return {"tool": "gherkin", "ok": False,
            "summary": {"error": error_msg, flag: True},
            "failures": [{"reason": f"{flag}: {error_msg}"}]}


def gherkin_result_envelope(record: dict,
                            ok_field: str = "ok") -> dict:
    summary = {k: v for k, v in record.items() if k != "gut_diagnostics"}
    failures = list(record.get("failures") or [])
    if not failures and ok_field == "ok" and not record.get("reconcile_ok", True):
        for rule, passed in (record.get("rules") or {}).items():
            if not passed:
                failures.append({
                    "test": None, "scenario": None, "line": 0,
                    "reason": f"suite reconciliation rule failed: {rule}"})
    return with_gut_diagnostics(
        {"tool": "gherkin", "ok": record[ok_field],
         "summary": summary, "failures": failures},
        record.get("gut_diagnostics"))


def _land_gherkin_diagnostics(r) -> "list[dict]":
    """§SPEC-009（工作项 G）：gherkin 落点取诊断（分离两路，公用入口单源；
    本 helper 只做落点）。"""
    from godot_qa_toolkit.gutexec import diagnostics as _diag
    return _diag.gut_diagnostics(getattr(r, "stdout", "") or "",
                                 getattr(r, "stderr", "") or "")


def attach_perf_block(record: dict, block: "dict | None") -> dict:
    """SEE-1811 §SPEC-023：核心入口返回值自挂 perf 披露（信封形态 →
    summary.perf setdefault；record 形态 → 顶层 perf，经
    gherkin_result_envelope 流入 summary；None 不挂）。返回 record。"""
    if block is not None:
        if isinstance(record.get("summary"), dict) and "failures" in record:
            record["summary"].setdefault("perf", block)
        else:
            record["perf"] = block
    return record


def gherkin_perf_entry(entry: str):
    """§SPEC-023：gherkin 核心入口租约装饰器——被包装入口（project_root
    首参、timeout_s kwarg）在执行前申请/持有 1 份引擎包络租约（CLI 经
    入口门窗口复用；库直调自 ask 受预算约束），返回值自挂 perf 披露。
    预算失败经 `Hold` 具名上抛（由 CLI 出口翻译短码信封）。"""
    import inspect

    def deco(fn):
        @functools.wraps(fn)
        def wrapped(*a, **k):
            from godot_qa_toolkit.gutexec import perf as _perf
            bound = inspect.signature(fn).bind(*a, **k)
            bound.apply_defaults()
            timeout_s = int(bound.arguments.get("timeout_s") or 120)
            with _perf.hold(_perf.resolve_entry_plan(entry, {
                    "entry": entry, "units": {"engine": 1},
                    "requested_jobs": 1, "timeout_s": timeout_s,
                    "project_root": str(bound.arguments["project_root"])
                    })) as _h:
                return attach_perf_block(fn(*a, **k), _h.disclosure())
        return wrapped
    return deco


@gherkin_perf_entry("gherkin_run")
def run_suite(project_root: str | Path, feature_key: str,
              timeout_s: int = 120) -> dict:
    """重放校验 → validator 预检 → headless GUT 执行 + 统一契约回译。

    SEE-1624 §SPEC-003/016 次序：replay_check 先做纯解析握手 + 纯域
    哈希校验（零 Godot，域错误不被环境错误抢占）；随后拉起 addon
    validator 一次（仍先于业务执行）；最后才是业务 GUT 进程。CLI 与
    measure 核心路径共用同一预检实现，不在 cmd_gherkin 单点守门。
    复核返工目标6：启动失败判定先于对账（不得把 Godot 起不来报成
    key selection not honored）；精确选跑形态输出具名披露。"""
    root = Path(project_root)
    gut = root / "addons" / "gut" / "gut_cmdln.gd"
    if not gut.is_file():
        raise GherkinRunError(f"GUT runner not found: {gut}")
    manifest = replay_check(project_root, feature_key)
    try:
        run_validator_preflight(root)
    except AddonError as e:
        raise GherkinRunError(f"gherkin preflight failed: {e}") from e
    _, precise, selection_disc = plan_key_selection(root, feature_key)
    if precise:
        print_key_selection_notice(selection_disc)
    try:
        # 一次性隔离环境（§SPEC-019 HIGH-3）：GUT 执行零写真实用户目录。
        # SEE-1806 批 6：用户发起的 gherkin run 带当前测试标记（唯一钩子
        # 文件 stage 挂载，finally 只删自己；mutate/validator 不带键）。
        from godot_qa_toolkit import runplan
        from godot_qa_toolkit.gherkin.runplan_adapter import (
            GherkinHeadlessAdapter, leg_infos_from_obs)

        key = normalize_feature_key(feature_key)
        key_scripts = {
            key: f"res://{GENERATED_DIR}/test_{key}.gd"}
        with isolated_godot_env() as iso_env:
            adapter = GherkinHeadlessAdapter(
                root, key_scripts, env_extra=dict(iso_env))
            spec = runplan.RunSpec(
                kind=runplan.RunKind.GHERKIN_ASSERT,
                units=(key,), project_root=str(root))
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
            f"GUT timed out after {timeout_s}s on generated suite") from e
    except GateWaitTimeoutError as e:
        raise GherkinRunError(
            f"gate_wait_timeout: godot gate wait exceeded ({e.cap_s}s, "
            f"{e.source}) on generated suite — engine never started "
            f"(named, not a pass)") from e
    raw_output = (r.stdout or "") + "\n" + (r.stderr or "")
    output = _strip_ansi(raw_output)
    if _looks_like_godot_launch_failure(output):
        tail = "\n".join(output.splitlines()[-10:])
        raise GherkinRunError(f"godot launch failed on generated suite: {tail}")
    # F3' 同一净化视图：对账消费面也走剥除后的输出（_executed_scripts
    # 内部同样剥除——原传 raw_output 与本写法逐字等价）。
    assert_key_selection_honored(output, feature_key, precise)
    tests_executed = _count_executed_tests(output)
    # §SPEC-1426-24 tests_executed 守卫：0 测试执行（如 GUT 目录扫描静默
    # 忽略生成文件、被测项目 .gutconfig 覆盖 dirs）= 判定失败，不是绿。
    # §SPEC-010（工作项 G）：诊断从公用入口取（分离两路输出）；判定与
    # 退出码不消费它（只披露，零诊断零键增量）。
    leg_diags = _land_gherkin_diagnostics(r)
    if r.returncode == 0 and tests_executed == 0:
        zero = {
            "tool": "gherkin", "ok": False,
            "summary": _run_summary(manifest, feature_key, r.returncode,
                                    tests_executed, selection_disc),
            "failures": [{"test": None, "scenario": None, "line": 0,
                          "reason": "tests_executed=0 — generated suite ran no "
                                    "tests (scan/config swallowed it); not a pass"}],
        }
        return _with_gut_diagnostics(zero, leg_diags)
    result: dict = {
        "tool": "gherkin",
        "ok": r.returncode == 0,
        "summary": _run_summary(manifest, feature_key, r.returncode,
                                tests_executed, selection_disc),
        "failures": [],
    }
    result = _with_gut_diagnostics(result, leg_diags)
    if r.returncode != 0:
        # SEE-1717 §SPEC-015：引擎 stderr 并入明细面（backtrace 归属测试名）。
        r_err = getattr(r, "stderr", "") or ""
        if isinstance(r_err, bytes):
            r_err = r_err.decode("utf-8", errors="replace")
        result["failures"] = _attribute_failures(output, manifest,
                                                 r.returncode, r_err)
    return result


def _run_summary(manifest: dict, feature_key: str, exit_code: int,
                 tests_executed: int,
                 selection_disc: "dict | None" = None) -> dict:
    summary = {
        "feature": manifest["feature"],
        "feature_key": feature_key,
        "ops_version": OPS_VERSION,
        "exit_code": exit_code,
        "ir_hash": manifest["ir_hash"],
        "replay_checked": True,
        "tests_executed": tests_executed,
        "wrote": [],
    }
    # SEE-1667 复核返工目标6：精确选跑形态的具名披露（whole_dir 零新键）。
    if selection_disc is not None and selection_disc.get("mode") == "precise":
        summary["key_selection"] = selection_disc
    return summary


# GUT 运行流证据：运行流 `* test_x` 行 / Run Summary 段 `- test_x` 行
# （与 mutation gutrun 的运行流证据同族 token；只为计数，不做 kill 判定）。
# SEE-1770 §SPEC-003 B2：模式文本单源 gutexec.parse（本档 = (?mi) 大小写
# 不敏感）；复核裁决（2026-12-20）本批保留双档，判定不变。
from godot_qa_toolkit.gutexec.parse import TEST_STREAM_LINE_RE_MI as _EXECUTED_TEST_RE

# F3'（QA 复验轮）：真机 GUT 输出（含 KOL 本体）的 [Failed] 明细行、裸项目
# 运行流行均带 ANSI 色码前缀——^ 锚定正则永不命中，detail 提取形同虚设、
# tests_executed 计数假红。GUT 输出解析入口统一剥除转义序列，两消费面共用
# 同一净化视图（正则不放宽，裁定修法）；启动失败 marker 为子串匹配，剥除
# 对其无影响。SEE-1770 §SPEC-003 B2：全 CSI 编译式单源 gutexec.parse。
from godot_qa_toolkit.gutexec.parse import ANSI_CSI_RE as _ANSI_ESCAPE_RE


def _strip_ansi(text: str) -> str:
    return _ANSI_ESCAPE_RE.sub("", text)


def _spawn_headless_once(root: Path, timeout_s: int, script_args: list,
                         env_extra: "dict[str, str] | None" = None, *,
                         iso, gate, spawn, cmd, gate_wait):
    """单腿 headless 拉起原语（§SPEC-019 HIGH-3 隔离 + 全局闸 + spawn）——
    包内共享实现（SEE-1770 §SPEC-003 B3）：一次性隔离环境 → 以项目根为
    锚的并发闸（等待上限取 ``gate_wait(timeout_s)[0]``）→ 跑
    ``--headless`` 的一个脚本。**除性能预算引擎门拒绝外不翻译异常**——
    超时 / 等槽超限 / 二进制配置错误原样上抛，翻译归各消费方：
    run/suite/mutate 三处 ``GherkinRunError`` 文案主体逐字不变；addon 的
    catch-all 形态含原异常类名，不可经翻译。唯一例外：perf 引擎门的
    ``EngineSlotDenied`` 在此转成与等槽超限同形的 ``GateWaitTimeoutError``
    （source=perf engine gate: credit/slot），由消费方既有的等槽翻译接管。

    五个引擎原语由调用方显式传入：测试按消费方模块属性打补丁（run_mod /
    addon_mod / mutate_runner 各自的 spawn/cmd/gate），经本模块闭包会让
    补丁失效。``env_extra`` 在隔离环境之后并入（与提取前 mutate_runner
    逐位一致）。"""
    from godot_qa_toolkit.gutexec import perf as _perf
    with iso() as iso_env:
        if env_extra:
            iso_env = {**iso_env, **env_extra}
        # SEE-1811 §SPEC-023（Owner 指示①）：perf 引擎门接在共享拉起
        # 原语上——四个消费方统一覆盖；调用方传入的内闸作为内层。
        perf_gate = _perf.engine_gate("cold", gate)
        try:
            with perf_gate(str(root), wait_timeout_s=gate_wait(timeout_s)[0]):
                return spawn(
                    [cmd(), "--headless", "--path", str(root), "-s",
                     *script_args],
                    capture_output=True, text=True, timeout=timeout_s,
                    cwd=str(root), env=iso_env)
        except _perf.EngineSlotDenied as e:
            # §SPEC-023 R2 L-a：额度让路在原语处转内闸等槽超限同形
            # （消费方既有 GateWaitTimeoutError 翻译直接接管，无裸抛）。
            raise GateWaitTimeoutError(
                f"perf engine gate denied ({e})", cap_s=None,
                source="perf engine gate: credit/slot") from e


def _count_executed_tests(gut_output: str) -> int:
    """从 GUT 输出统计执行过的测试数（运行流 + Run Summary 去重计数）。"""
    seen: set[str] = set()
    for m in _EXECUTED_TEST_RE.finditer(gut_output):
        seen.add(m.group(0).split()[1])
    return len(seen)


def _attribute_failures(output: str, manifest: dict, returncode: int,
                        engine_stderr: str = "") -> list[dict]:
    """归因回译：失败测试名经 manifest 对回 scenario；无归因显式披露。

    §SPEC-1426-25（F3 修正）：GUT 输出里 unchanged slot / harness 冒烟
    失败自带明细文本（fail_test 的 message），**原样接进 reason**
    （reason = 'generated gherkin test failed: <fail_test message>'），
    detail 字段并行保留——docstring 声称与行为自此一致，不再出现通用
    reason + 明细只在 detail 的分裂形态。
    """
    failures: list[dict] = []
    failing = _parse_failing_tests(output)
    by_test = {a["test_name"]: a for a in manifest["attribution"]}
    detail_by_test = _failure_details(output, engine_stderr)
    for t in sorted(failing):
        attr = by_test.get(t)
        detail = detail_by_test.get(t)
        if attr is not None:
            reason = "generated gherkin test failed"
            if detail:
                reason = f"{reason}: {detail}"
            failures.append({
                "test": t, "scenario": attr["scenario"],
                "line": attr["scenario_line"],
                "reason": reason,
                **({"detail": detail} if detail else {}),
            })
        else:
            failures.append({
                "test": t, "scenario": None, "line": 0,
                "reason": "failing test not attributable via manifest",
                **({"detail": detail} if detail else {}),
            })
    if not failing:
        failures.append({
            "test": None, "scenario": None, "line": 0,
            "reason": f"GUT exited {returncode} with no parseable failing tests "
                      f"(tail: {' / '.join(output.splitlines()[-3:])})",
        })
    return failures


# fail_test 明细行形态：GUT 在 '* test_x' 之后以缩进块输出断言消息
# （'    [Failed]:  <message>'）。逐失败测试收集其 message 文本。
_FAILED_MSG_RE = re.compile(r"(?m)^\s*\[Failed\]:\s+(.+)$")


def _failure_details(gut_output: str, engine_stderr: str = "") -> dict[str, str]:
    """失败测试名 → 首条 [Failed] 断言消息（归因回译的明细面）。

    SEE-1717 §SPEC-015（GQT-001）：Refacty 上报的「detail 只有
    Unexpected Errors:」形态在此补全——`Unexpected Errors` 的引擎续行
    （`[N] <engine…>`）与 backtrace 归属的引擎 `ERROR:` 首行并入 detail
    （有界）；reason 仍取首条断言消息（语义不变）。"""
    details: dict[str, str] = {}
    current: str | None = None
    from godot_qa_toolkit.gutexec.parse import _DETAIL_CAP, extract_failure_details
    for raw in gut_output.splitlines():
        line = raw.replace("\r", "")
        m = re.match(r"^[*-]\s+(test_\S+)", line)
        if m:
            current = m.group(1)
            continue
        fm = _FAILED_MSG_RE.match(line)
        if fm and current and current not in details:
            # SEE-1738 CR-M3：单独一条超长断言消息（引擎 stderr 为空的
            # 常态）同样受 400 字上限约束——此前只在拼接形态截断。
            msg = fm.group(1).strip()
            details[current] = (msg if len(msg) <= _DETAIL_CAP
                                else msg[:_DETAIL_CAP - 1] + "…")
    if engine_stderr:
        full = extract_failure_details(gut_output, engine_stderr)
        for name, d in full.items():
            if name in details:
                joined = f"{details[name]} || engine: {d}"
                # SEE-1728 CR-L2：拼接后整体有界（契约 §4.3 的 400 字上限），
                # 断言消息在前、引擎片段在后。
                details[name] = (joined if len(joined) <= _DETAIL_CAP
                                 else joined[:_DETAIL_CAP - 1] + "…")
    return details
