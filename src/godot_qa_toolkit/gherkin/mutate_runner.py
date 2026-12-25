"""gherkin mutate runner（SEE-1426 P3，§SPEC-1426-12/13/14；SEE-1468 /2 豁免轮）。

闭环：对 IR 全量产 mutants → 逐 mutant 变异 IR → 同一套生成测试判定
kill/survived。v1 无 stamp：每轮全量、exit 非 0 即打回。

豁免轮（/2，定案 §4——exempt ≠ skip）：`# mutation: exempt` 场景的
typed 矩阵不产 mutants，但其 case 在 mutate 侧仍执行一次**未变异基线轮**
（任何在场豁免 case 都触发，先于 mutant 轮）：绿 → 逐 case 记
`exempt_verified`；挂 → 逐 case 记 run_error 计入门禁；未变异基线任何
case 挂 = 特性先于变异就红了 → fail-fast 跳过 mutant 轮（verdict 无意义）。
纯豁免特性（零 mutants + 有豁免 case）不再触发 `no mutants generated`
run_error，改走豁免基线轮收口（结构面走 exempt_verified 基线执行）。
summary 机器导出：`exempt_cases` == 源 .feature 内 `# mutation: exempt`
指令行数（per-scenario 去重），`exempt_results` 逐 case 具名披露（V4）。

双通道（差分对照验收，§SPEC-1426-14）：
- batch（缺省）：逐 mutant 把变异 IR 写进 `.qa-cache` 下的临时副本，经
  GQT_GHERKIN_IR_OVERRIDE 投喂（磁盘 IR 全程零改写）→ 一次性 headless
  GUT 子进程，跑完即弃。
- --worker：真常驻通道——compile 产出的 worker 生成物
  （gherkin/generated/gherkin_worker.gd，每次 compile 与其余产物同批原子重写）以
  stdin NDJSON 循环消费变异 IR（IR 走文件通道传递，磁盘零改写），
  每 mutant 结束硬纪律：释放全部 testing_api 实例 + 重建（reload）+
  自检探针断言复位，不符即 run_error。
  /2：run_step await 化后 worker 循环协程化（_drive fire-and-forget），
  协议不变——读侧一请求一 verdict 串行，无异步消费竞争面（契约评审
  收口结论，见 worker 生成物头注）。

kill 判定（DEF-2，与 gqt mutation 的 kill=失败差集语义同构）：mutant 轮
rc≠0 时必须核对失败测试集合确含该 mutant 的 case 测试名——恒挂毒测试
（失败集合不含 case 测试）不得记 kill，归执行链失真 → run_error。

三层防伪栈：
① 变异器对抗性金测（70/71 fixture 断言产出恰好 ±1/边界/邻值）——单测面。
② 跨进程哨兵核对：mutant 轮 GUT 输出必须有测试流证据（batch）/ 有
   executed 计数（worker），零证据 = 执行链失真 = run_error。
③ unchanged 槽变异：mutated_unchanged 基线污染探针——比对块在位必挂；
   挂不掉 = survived 即打回。
"""

from __future__ import annotations

import json
import os
import select
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

from . import OPS_VERSION
from .addon import AddonError, run_validator_preflight
from ..gutexec.engine import _sweep_pid_tagged_dirs, isolated_godot_env
from ..gutexec.engine import IR_OVERRIDE_ENV  # 单一定义：隔离层默认剥离，batch 经 env_extra 加回
from .compile import GENERATED_DIR, WORKER_FILENAME
from .mutate import Mutant, mutate_ir
from .run import (GherkinRunError, _spawn_headless_once, _strip_ansi,
                  replay_check)
from ..gutexec.parse import (
    _looks_like_godot_launch_failure,
    _parse_failing_tests,
)
from ..gutexec.engine import (godot_command, register_temp, spawn_godot,
                              spawn_worker_engine)
from ..gutexec.engine import (GateWaitTimeoutError, GlobalGodotGate,
                              resolve_gate_wait_s)


def _mutated_ir(ir: dict, mutant: Mutant) -> dict:
    """深拷贝 IR 并应用单 mutant（原 IR 原地不动——变异落临时副本）。"""
    m = json.loads(json.dumps(ir, ensure_ascii=False))
    for case in m.get("cases", []):
        if case.get("test_name") != mutant.case_test_name:
            continue
        if mutant.kind == "unchanged":
            # DEF-1：unchanged mutant 把目标槽标进 mutated_unchanged——
            # 生成测试/worker 对该槽取污染基线，比对必失配（比对块在位
            # 则必挂；被剥离则 survived 打回）。
            mutated: list = case.setdefault("mutated_unchanged", [])
            if mutant.target not in mutated:
                mutated.append(mutant.target)
        elif mutant.kind == "not_contains_flip":
            # F1：语义翻转与 DEF-1 同构——载荷不动，翻转极性走 case 内
            # 侧通道，harness check_expectations 按契约反转该 cell 断言
            # （通道被剥离则 mutant survived 打回，fail-loud 不静默）。
            flipped: list = case.setdefault("mutated_not_contains", [])
            if mutant.target not in flipped:
                flipped.append(mutant.target)
        else:
            case.setdefault("values", {})[mutant.target] = mutant.mutated
    return m


# §SPEC-010（工作项 G）：当次 mutate 的工况诊断（逐轮累积、跨轮同文本
# 去重）；由 mutate() 投影进 summary 后清空，避免跨调用泄漏。
# SEE-1773 A5：累积面上收 gutexec.diagnostics_ledger 单一持有者，本名
# 保留为退役兼容别名（绑定同一 list 对象，承载既有测试直接操作面）。
from ..gutexec.diagnostics_ledger import clear as _ledger_clear
from ..gutexec.diagnostics_ledger import ledger_list as _ledger_list
from ..gutexec.diagnostics_ledger import record as _ledger_record
from ..gutexec.diagnostics_ledger import take as _ledger_take

_LAST_GUT_DIAGNOSTICS = _ledger_list("gherkin")
# §SPEC-010（工作项 G-R3）：worker 通道里被 verdict 读取跳过的 stdout 行
# ——引擎输出就在这些行里，缓冲后过公用入口（drain 时合流单流提取）。
_WORKER_DIAG_LINES: "list[str]" = []
# SEE-1738 CR-M4：worker 引擎自己的 stderr 行（泵线程收的）单独记账——
# 这些行在基点是继承终端直打的，改成 PIPE 后成功路径也要回声、失败出口
# 要随异常回显（不得只留在诊断缓冲里被丢掉）。
_WORKER_STDERR_LINES: "list[str]" = []
# G-R11：stderr 泵线程引用——worker 关停后收场（join），最后一轮的
# stderr 行在 drain 前一定已进缓冲，不丢尾巴。
_WORKER_DIAG_THREAD = None

_WORKER_STDERR_TAIL_LINES = 20
_WORKER_STDERR_TAIL_CHARS = 2000


def _worker_stderr_tail() -> str:
    """失败出口回显用的有界 stderr 尾部（CR-M4：worker 启动即死/通道
    失败时，引擎的 Parse Error 等原话随异常出去，不得被吞）。"""
    if not _WORKER_STDERR_LINES:
        return ""
    tail = "\n".join(_WORKER_STDERR_LINES[-_WORKER_STDERR_TAIL_LINES:])
    if len(tail) > _WORKER_STDERR_TAIL_CHARS:
        tail = "…" + tail[-_WORKER_STDERR_TAIL_CHARS:]
    return tail


def _drain_worker_diagnostics() -> None:
    """把 worker 通道缓冲的引擎行过公用入口并入当次累积面（跨轮同文本
    去重）；无缓冲行零操作。worker 引擎的 stderr 行原样回声到本进程
    stderr（基点是继承终端直打——PIPE 化后成功路径不得丢可见性）。"""
    if not _WORKER_DIAG_LINES:
        return
    from ..gutexec import diagnostics as _diag
    _ledger_record(_diag.gut_diagnostics("\n".join(_WORKER_DIAG_LINES), "",
                                         merged_output=True), "gherkin")
    _WORKER_DIAG_LINES.clear()
    for ln in _WORKER_STDERR_LINES:
        print(ln, file=sys.stderr)
    _WORKER_STDERR_LINES.clear()


def _run_gut(root: Path, timeout_s: int, feature_key: str,
             env_extra: "dict[str, str] | None" = None
             ) -> tuple[int, str]:
    """mutate 轮 GUT 执行：与 run --key 同一选跑机制（SEE-1667 A-BUG-07
    同型点——修前整目录执行，其它 key 的红并入 mutant 判定）；精确形态
    下 fail-closed 对账执行脚本集。"""
    from .run import assert_key_selection_honored, gut_run_args

    sel_args, precise = gut_run_args(root, feature_key)
    try:
        # 一次性隔离环境（§SPEC-019 HIGH-3）：GUT 执行零写真实用户目录。
        r = _spawn_headless_once(
            root, timeout_s, ["res://addons/gut/gut_cmdln.gd", *sel_args],
            env_extra=env_extra,
            iso=isolated_godot_env, gate=GlobalGodotGate, spawn=spawn_godot,
            cmd=godot_command, gate_wait=resolve_gate_wait_s)
    except subprocess.TimeoutExpired as e:
        raise GherkinRunError(
            f"GUT timed out after {timeout_s}s on mutant round") from e
    except GateWaitTimeoutError as e:
        raise GherkinRunError(
            f"gate_wait_timeout: godot gate wait exceeded ({e.cap_s}s, "
            f"{e.source}) on mutant round — engine never started "
            f"(named, not a pass)") from e
    # 复核返工目标6：精确形态下启动失败必然缺测试流（对账必失配）——
    # 真因先行，不得报成 key selection not honored。非精确形态保持既有
    # 管道：交 `_mutant_round_error` 落 per-mutant run_error 面（钉
    # test_mutant_round_launch_failure_sentinel 的会计语义）。
    # §SPEC-010（工作项 G）：引擎输出在手先取诊断（判定不消费；跨轮同文本
    # 去重由投影面完成）。
    from ..gutexec import diagnostics as _diag
    _ledger_record(_diag.gut_diagnostics(getattr(r, "stdout", "") or "",
                                         getattr(r, "stderr", "") or ""),
                   "gherkin")
    output = (r.stdout or "") + "\n" + (r.stderr or "")
    if precise and _looks_like_godot_launch_failure(output):
        raise GherkinRunError(
            "godot launch failed on mutant round: "
            f"{' / '.join(output.splitlines()[-3:])}")
    assert_key_selection_honored(output, feature_key, precise)
    return r.returncode, output


# GUT 运行流证据：运行流 `* test_x` / Run Summary `- test_x` 行。
# SEE-1770 §SPEC-003 B2：模式文本单源 gutexec.parse；本档 = (?m) 大小写
# 敏感（缺 i 是已登记漂移）；复核裁决（2026-12-20）本批保留双档，判定
# 不变。
from ..gutexec.parse import TEST_STREAM_LINE_RE_M as _TEST_STREAM_RE


def _test_stream_names(output: str) -> set[str]:
    """GUT 运行流的测试名集合（统一剥除 ANSI 转义——F3' 同款纪律：
    真机输出带颜色前缀时 `^` 锚定永不命中，会把"有测试流"误判为无）。"""
    return set(_TEST_STREAM_RE.findall(_strip_ansi(output)))


def _count_test_stream(output: str) -> int:
    # F3' 同款纪律：GUT 输出带 ANSI 颜色前缀时 `^` 锚定永不命中——统一
    # 剥除转义序列后再计数（run.py 的 _strip_ansi 为同一实现）。
    return len(_test_stream_names(output))


def _mutant_round_error(mutant: Mutant, output: str) -> str | None:
    """mutant 轮的执行链失真检查：返回 run_error reason 或 None（可判定）。

    哨兵核对②：GUT 输出必须证明测试真的在跑（有运行流证据）；零测试流 =
    执行链失真 → 整轮 run_error（不产 verdict）。
    """
    if _looks_like_godot_launch_failure(output):
        return (f"godot launch failed on mutant round: "
                f"{' / '.join(output.splitlines()[-3:])}")
    if _count_test_stream(output) == 0:
        return ("sentinel check failed — no test stream in GUT "
                "output; execution chain untrusted")
    return None


def _land_mutate_diagnostics(summary: dict) -> None:
    """§SPEC-010（G-R4）：mutate summary 的落键段——有诊断才落、落后清空
    累积面（无诊断零键增量）；本函数是 run_mutate 的落点。"""
    taken = _ledger_take("gherkin")
    if taken:
        summary["gut_diagnostics"] = taken


def run_mutate(project_root: str | Path, feature_key: str, *, timeout_s: int = 120,
               use_worker: bool = False) -> dict:
    """gherkin 核心入口（SEE-1811 §SPEC-023 入口收敛）：本命令租约在此
    申请/持有（CLI 经入口门窗口复用恰一份；库直调自 ask 受预算约束），
    退出时把 disclosure 挂到返回信封 summary。预算失败经 `Hold` 具名
    上抛（由 CLI 出口翻译短码信封）。"""
    from ..gutexec import perf as _perf
    with _perf.hold(_perf.resolve_entry_plan("gherkin_mutate", {
            "entry": "gherkin_mutate", "units": {"engine": 1},
            "requested_jobs": 1, "timeout_s": int(timeout_s),
            "project_root": str(project_root)})) as _perf_h:
        envelope = _run_mutate_unheld(project_root, feature_key,
                                      timeout_s=timeout_s,
                                      use_worker=use_worker)
        from .run import attach_perf_block
        attach_perf_block(envelope, _perf_h.disclosure())
        return envelope


def _run_mutate_unheld(project_root: str | Path, feature_key: str, *,
                       timeout_s: int = 120,
                       use_worker: bool = False) -> dict:
    """run_mutate 执行体（租约由 `run_mutate` 包装持有，§SPEC-023）。
    全量契约变异闭环。返回统一 JSON 契约（ok=false 即打回）。

    /2：先跑未变异基线轮（F-C 基线绿哨兵 + exempt ≠ skip）——基线挂 =
    fail-fast 以 run_error 合同跳过 mutant 轮（未变异就红/执行链失真的
    特性没有变异 verdict 可言；harness 缺失形态的 hollow all-killed 由
    此收口），基线绿才进 mutant 判定。
    """
    root = Path(project_root)
    gut = root / "addons" / "gut" / "gut_cmdln.gd"
    if not gut.is_file():
        raise GherkinRunError(f"GUT runner not found: {gut}")
    # SEE-1665 §SPEC-005：启动清扫——上次被杀进程的 mutate scratch
    # （pid 已死）回收后再进业务面。
    _sweep_stale_mutate_scratch(root)
    # §SPEC-010（工作项 G-R6）：当次 run 从零累积——异常中止的上一 run
    # 不得把工况诊断带进本次输出。
    _ledger_clear("gherkin")
    _WORKER_DIAG_LINES.clear()
    _WORKER_STDERR_LINES.clear()
    # SEE-1624 §SPEC-003/016 次序：重放（含纯解析握手）先行——域错误不
    # 被缺 Godot 的环境错误抢占；validator 拉起随后、业务变异轮之前。
    manifest = replay_check(project_root, feature_key)
    try:
        run_validator_preflight(root)
    except AddonError as e:
        raise GherkinRunError(f"gherkin preflight failed: {e}") from e
    # SEE-1667 复核返工目标6：精确选跑形态的具名披露（stderr 一行 +
    # summary 键）；whole_dir 旧形态零披露零新键——文案与 run.py 单点共用。
    from .run import plan_key_selection, print_key_selection_notice
    _sel_args, _precise, key_selection = plan_key_selection(
        root, feature_key)
    if _precise:
        print_key_selection_notice(key_selection)
    ir_path = root / manifest["ir_path"].removeprefix("res://")
    ir = json.loads(ir_path.read_text(encoding="utf-8"))
    mutants = mutate_ir(ir)
    exempt = [c for c in ir.get("cases", []) if c.get("mutation_exempt")]
    exempt_count = _exempt_scenario_count(ir)
    exempt_results: list[dict] = []
    baseline_failed: list[dict] = []
    if exempt or mutants:
        # F-C：基线绿哨兵对非豁免特性同样生效（harness 缺失 → 基线全红 →
        # run_error 合同，而非 kill 归因恒满足的 hollow all-killed）。
        exempt_results, baseline_failed = _run_baseline_round(
            root, ir, exempt, timeout_s, use_worker, feature_key)
    if not mutants:
        if exempt:
            # 纯豁免特性（结构面）：exempt_verified 基线执行收口，不再
            # 触发 no-mutants run_error（定案 §4 no-mutation-face 语义）。
            return _exempt_only_contract(manifest, exempt_count,
                                         exempt_results, baseline_failed,
                                         use_worker)
        raise GherkinRunError(
            "no mutants generated — IR has no typed Then bindings and no "
            "unchanged slots; mutation gate cannot run (nothing to verify)")
    if baseline_failed:
        # 未变异基线红 = 特性本身坏了：fail-fast，mutant 轮 skip。
        return _baseline_failed_contract(manifest, mutants, exempt_count,
                                         exempt_results, baseline_failed,
                                         use_worker)
    if use_worker:
        verdicts = _run_worker_channel(root, ir, mutants,
                                       timeout_s=timeout_s)
    else:
        verdicts = _run_batch_channel(root, ir, mutants, timeout_s,
                                      feature_key)
    return _aggregate_verdicts(manifest, mutants, verdicts, use_worker,
                               exempt_count, exempt_results,
                               key_selection=key_selection)


# ---------- /2 基线轮（exempt ≠ skip + F-C 基线绿哨兵） ----------

def _exempt_scenario_count(ir: dict) -> int:
    """豁免 scenario 数 == 源 .feature 内 `# mutation: exempt` 指令行数
    （V4 机器判据：每 scenario 恰好一行，重复行 parse 期已拒）。"""
    return len({c.get("scenario_line")
                for c in ir.get("cases", []) if c.get("mutation_exempt")})


def _run_baseline_round(root: Path, ir: dict, exempt: list[dict],
                        timeout_s: int,
                        use_worker: bool,
                        feature_key: str) -> tuple[list[dict], list[dict]]:
    """未变异基线轮双通道分流 + 逐 case 记账（exempt ≠ skip；F-C 哨兵）。"""
    if use_worker:
        failing, executed = _worker_exempt_baseline(root, ir, exempt,
                                                    timeout_s)
        return _exempt_accounting(ir, exempt, failing, executed,
                                  worker_count_guard=True)
    failing, executed = _batch_exempt_baseline(root, timeout_s, feature_key)
    return _exempt_accounting(ir, exempt, failing, executed)


def _batch_exempt_baseline(root: Path, timeout_s: int,
                           feature_key: str) -> tuple[set[str], set[str]]:
    """batch 通道未变异基线轮：直接跑一次 GUT。返回 (failing, executed)。"""
    rc, output = _run_gut(root, timeout_s, feature_key)
    if _looks_like_godot_launch_failure(output):
        raise GherkinRunError(
            "godot launch failed on baseline round: "
            f"{' / '.join(output.splitlines()[-3:])}")
    executed = _test_stream_names(output)
    if not executed:
        raise GherkinRunError(
            "sentinel check failed — no test stream in baseline "
            "round; execution chain untrusted")
    return set(_parse_failing_tests(output)), executed


def _spawn_worker(root: Path) -> tuple[subprocess.Popen, Path]:
    """常驻 worker 进程生成前奏（豁免基线轮与 mutant 轮共用）：生成物
    在位校验 + scratch 目录准备 + Popen（OSError = caller 错误面，
    不产 verdict 契约）。返回 (proc, scratch_dir)。"""
    worker_res = f"res://{GENERATED_DIR}/{WORKER_FILENAME}"
    if not (root / GENERATED_DIR / WORKER_FILENAME).is_file():
        raise GherkinRunError(
            f"worker artifact missing: {worker_res} — recompile with "
            f"gqt gherkin compile --write")
    # Final Review #6：并发 worker 互写/互删——scratch 必须每次运行独立。
    # §SPEC-019 HIGH-3/MEDIUM-5：worker 也走**一次性隔离环境**（HOME 在内），
    # 且**任意**配置/启动失败（含 godot_command() 的 BinaryConfigError）都
    # 回收 scratch 与隔离目录——零残留。
    scratch = (Path(root) / ".qa-cache" /
               f"gqt-gherkin-worker-{uuid.uuid4().hex[:12]}")
    scratch.mkdir(parents=True, exist_ok=True)
    iso = isolated_godot_env()
    try:
        env = iso.__enter__()
    except BaseException:
        shutil.rmtree(scratch, ignore_errors=True)
        raise
    try:
        # SEE-1720 H-5/H-6：经统一拉起原语——独立进程组（shutdown 的
        # killpg 只回收 worker 自己的组，不再误伤调用方 CLI）、
        # PR_SET_PDEATHSIG（gqt 死则引擎随亡）。
        proc = spawn_worker_engine(
            [godot_command(), "--headless", "--path", str(root),
             "-s", worker_res],
            cwd=str(root), env=env)
        # §SPEC-010（工作项 G-R7）：worker stderr 已接 PIPE（引擎 Parse
        # Error 走 stderr）——后台线程逐行并入诊断缓冲，随 verdict 读取
        # 的 drain 过公用入口；EOF（进程退出）即线程自然结束。
        import threading as _threading

        def _pump_stderr():
            # 真实通道 stderr 恒为 PIPE 文本流；fake 双形态（Popen/fake）
            # 的 stderr 可为 None/关闭流——读失败按「本进程无 stderr 可读」
            # 收场（诊断是披露面非判定面，不静默吞判定相关错误）。
            try:
                for raw in proc.stderr:
                    line = raw.rstrip("\n")
                    _WORKER_DIAG_LINES.append(line)
                    _WORKER_STDERR_LINES.append(line)
            except (OSError, ValueError, TypeError, AttributeError):
                return

        global _WORKER_DIAG_THREAD
        _WORKER_DIAG_THREAD = _threading.Thread(target=_pump_stderr,
                                                daemon=True)
        _WORKER_DIAG_THREAD.start()
    except BaseException as e:
        # 任意失败（OSError / BinaryConfigError 等）→ 零残留
        try:
            iso.__exit__(type(e), e, e.__traceback__)
        finally:
            shutil.rmtree(scratch, ignore_errors=True)
        if isinstance(e, OSError):
            raise GherkinRunError(f"worker process spawn failed: {e}") from e
        raise GherkinRunError(
            f"worker process spawn failed ({type(e).__name__}): {e}") from e
    return proc, scratch, (iso,)


def _exchange_verdict_line(proc, request: str,  # noqa: ANN001 — Popen/fake 双形态
                           timeout_s: float) -> str:
    """写一行请求并读回首个 "{" 开头的 verdict 行（Godot 启动横幅/引擎
    告警与 verdict 同走 stdout——噪声行跳过，EOF 返回空串）。IO 异常由
    调用方按各自通道语义转译（mutant 轮 → _WorkerDead，豁免基线轮 →
    GherkinRunError）。"""
    proc.stdin.write(request + "\n")
    proc.stdin.flush()
    line = _readline_with_timeout(proc, timeout_s)
    while line and not line.lstrip().startswith("{"):
        # §SPEC-010（工作项 G-R3）：跳过的非 verdict 行是引擎输出——缓冲
        # 后由 _drain_worker_diagnostics 过公用入口，不丢弃。
        _WORKER_DIAG_LINES.append(line.rstrip("\n"))
        line = _readline_with_timeout(proc, timeout_s)
    return line


def _worker_exempt_baseline(root: Path, ir: dict, exempt: list[dict],
                            timeout_s: int) -> tuple[set[str], set[str]]:
    """worker 通道未变异基线轮：短命常驻进程送一请求（mutant_id=
    exempt_baseline，IR 为未变异原文），判完即弃——与 mutant 轮长驻通道
    分离，保持差分对照路径互不干扰。返回 (failing, executed)。"""
    from ..gutexec import perf as _perf
    # SEE-1720 H-5：worker 引擎执行期间占槽位、等槽有上限（超限具名
    # gate_wait_timeout，不计通过）。SEE-1811 §SPEC-023：经 perf 引擎门
    # （credit 在 worker 存活期内持有、门退出即归还）。
    gate = _perf.engine_gate("cold", GlobalGodotGate)(
        str(root), wait_timeout_s=resolve_gate_wait_s(timeout_s)[0])
    try:
        proc, scratch, env_dirs = _spawn_worker(root)
    except BaseException:
        gate.__exit__(None, None, None)
        raise
    try:
        ir_file = scratch / "exempt_baseline.json"
        ir_file.write_text(json.dumps(ir, ensure_ascii=False),
                           encoding="utf-8")
        register_temp(ir_file)
        ir_file_res = "res://" + ir_file.relative_to(Path(root)).as_posix()
        request = json.dumps({"mutant_id": "exempt_baseline",
                              "ir_file": ir_file_res}, ensure_ascii=False)
        line = _exchange_verdict_line(proc, request, timeout_s)
        if not line:
            raise _WorkerDead("worker exited before exempt baseline verdict")
        verdict = json.loads(line)
    except (_WorkerDead, OSError, ValueError) as e:
        # 通道级失败 = 执行链不可信，与 batch 哨兵同档：raise（caller
        # 错误面，不产 verdict 契约）。CR-M4：引擎 stderr 尾部随出口回显
        # （worker 启动即死时用户能看到 Parse Error 原话，不只一句 exited）。
        tail = _worker_stderr_tail()
        raise GherkinRunError(
            f"exempt baseline worker channel failed: {e}"
            + (f"; worker stderr:\n{tail}" if tail else "")) from e
    finally:
        _shutdown_worker(proc)
        shutil.rmtree(scratch, ignore_errors=True)
        for iso in env_dirs:
            iso.__exit__(None, None, None)
        gate.__exit__(None, None, None)
    total = len(ir.get("cases", []))
    err = verdict.get("run_error")
    executed_n = int(verdict.get("executed", 0))
    failing = {str(x) for x in verdict.get("failing", [])}
    if err is not None:
        raise GherkinRunError(f"exempt baseline worker run_error: {err}")
    if verdict.get("ops_version") != OPS_VERSION:
        raise GherkinRunError(
            f"exempt baseline worker ops_version mismatch: "
            f"{verdict.get('ops_version')!r} != {OPS_VERSION!r}")
    if executed_n != total:
        # executed 计数与 case 总数失配 = 执行链失真（哨兵②同构）。
        raise GherkinRunError(
            f"exempt baseline executed {executed_n} of {total} cases; "
            "execution chain untrusted")
    # executed 集合形态仅 batch 需要（逐 case 在场校验）；worker 侧已由
    # executed 计数守卫兜底，空集传入 _exempt_accounting 的 worker 分支。
    return failing, set()


def _exempt_accounting(ir: dict, exempt: list[dict],
                       failing: set[str], executed: set[str],
                       worker_count_guard: bool = False,
                       ) -> tuple[list[dict], list[dict]]:
    """基线轮逐 case 记账（V4 具名披露）。batch 通道 executed 为实测
    测试名集合（逐 case 校验在场）；worker 通道以计数守卫代之（上游
    executed==total 校验已确保全量执行，worker_count_guard=True 跳过
    逐 case 在场检查）。返回 (exempt_results, baseline_failed)。"""
    results: list[dict] = []
    for c in exempt:
        name = c.get("test_name", "?")
        if name in failing:
            status = "run_error: exempt case failed the unmutated baseline"
        elif not worker_count_guard and name not in executed:
            status = "run_error: exempt case absent from executed test stream"
        else:
            status = "exempt_verified"
        results.append({"test_name": name, "scenario": c.get("scenario"),
                        "status": status})
    baseline_failed = [
        {"mutant_id": "exempt_baseline",
         "reason": f"unmutated baseline round failed on case {name!r} — "
                   f"mutant rounds skipped (feature red before mutation)"}
        for name in sorted(failing)
    ]
    return results, baseline_failed


def _exempt_only_contract(manifest: dict, exempt_count: int,
                          exempt_results: list[dict],
                          baseline_failed: list[dict],
                          use_worker: bool) -> dict:
    """纯豁免特性（零 mutants）：豁免基线执行收口。"""
    run_errors = [
        {"mutant_id": "exempt_baseline", "reason": r["status"]}
        for r in exempt_results if r["status"] != "exempt_verified"
    ] + baseline_failed
    ok = not run_errors
    return {
        "tool": "gherkin",
        "ok": ok,
        "summary": {
            "feature": manifest["feature"],
            "feature_key": manifest["feature_key"],
            "ops_version": OPS_VERSION,
            "mutants": 0, "killed": 0, "survived": 0,
            "run_errors": len(run_errors),
            "full_matrix": True, "worker": use_worker,
            "exempt_cases": exempt_count,
            "exempt_results": exempt_results,
        },
        "failures": run_errors,
    }


def _baseline_failed_contract(manifest: dict, mutants: list[Mutant],
                              exempt_count: int, exempt_results: list[dict],
                              baseline_failed: list[dict],
                              use_worker: bool) -> dict:
    """未变异基线红 → fail-fast：mutant 轮不跑，run_errors 计入门禁。"""
    return {
        "tool": "gherkin",
        "ok": False,
        "summary": {
            "feature": manifest["feature"],
            "feature_key": manifest["feature_key"],
            "ops_version": OPS_VERSION,
            "mutants": len(mutants), "killed": 0, "survived": 0,
            "run_errors": len(baseline_failed),
            "full_matrix": False, "worker": use_worker,
            "exempt_cases": exempt_count,
            "exempt_results": exempt_results,
            "exempt_baseline_failed": True,
        },
        "failures": baseline_failed,
    }


MUTATE_SCRATCH_PREFIX = "gqt-gherkin-mutate"


def _sweep_stale_mutate_scratch(root: Path) -> None:
    """启动清扫（SEE-1665 §SPEC-005）：回收 pid 已死的陈旧 mutate scratch
    （`<root>/.qa-cache/gqt-gherkin-mutate-<pid>-<token>/`）；命名与不动
    语义见共用实现 isolation._sweep_pid_tagged_dirs。"""
    _sweep_pid_tagged_dirs(Path(root) / ".qa-cache", MUTATE_SCRATCH_PREFIX)


def _run_batch_channel(root: Path, ir: dict,
                       mutants: list[Mutant],
                       timeout_s: int,
                       feature_key: str) -> list[tuple[Mutant, str, str]]:
    """batch 通道（SEE-1665 §SPEC-005，A-BUG-08 修复）：逐 mutant 把变异
    IR 写进 `<root>/.qa-cache/gqt-gherkin-mutate-<pid>-<token>/` 下的
    **临时副本**，经 IR 覆盖环境变量（`GQT_GHERKIN_IR_OVERRIDE`）投喂
    一次性 headless GUT——磁盘 IR 全程零改写，任意时刻被外部终止
    （SIGTERM/SIGKILL）都不留变异态 IR（manifest `ir_hash` 恒成立），
    消费侧 `IR hash mismatch` 安全门不再被本通道触发（门语义不变）。
    scratch 用后即删；pid 标记 + 启动清扫保证被杀进程的残留可回收、
    并发进程互不误删。"""
    root = Path(root)
    scratch = (root / ".qa-cache" /
               f"{MUTATE_SCRATCH_PREFIX}-{os.getpid()}-"
               f"{uuid.uuid4().hex[:12]}")
    scratch.mkdir(parents=True, exist_ok=True)
    verdicts: list[tuple[Mutant, str, str]] = []
    try:
        for idx, mutant in enumerate(mutants):
            ir_file = scratch / f"mutant_{idx:04d}.json"
            ir_file.write_text(
                json.dumps(_mutated_ir(ir, mutant), ensure_ascii=False),
                encoding="utf-8")
            override = "res://" + ir_file.relative_to(root).as_posix()
            rc, output = _run_gut(root, timeout_s, feature_key,
                                  env_extra={IR_OVERRIDE_ENV: override})
            err = _mutant_round_error(mutant, output)
            if err is None and rc != 0:
                err = _kill_attribution_error(mutant, output)
            verdicts.append((mutant, _verdict_of(err, rc), err or ""))
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    return verdicts


def _aggregate_verdicts(manifest: dict, mutants: list[Mutant],
                        verdicts: list[tuple[Mutant, str, str]],
                        use_worker: bool,
                        exempt_count: int = 0,
                        exempt_results: list[dict] | None = None,
                        key_selection: "dict | None" = None) -> dict:
    """verdict 归并统一契约：survived 明细 + run_errors + 计数汇总。
    key_selection（SEE-1667 复核返工目标6）：精确选跑形态的具名披露
    随契约透出（whole_dir 零新键）。"""
    killed = 0
    survived: list[dict] = []
    run_errors: list[dict] = []
    for mutant, verdict, reason in verdicts:
        if verdict == "killed":
            killed += 1
        elif verdict == "survived":
            survived.append({
                "mutant": mutant.mutant_id,
                "target": mutant.target, "kind": mutant.kind,
                "original": mutant.original, "mutated": mutant.mutated,
                "rationale": mutant.rationale,
                "reason": "mutant survived — mutated expectation still "
                          "passes; assertion surface incomplete",
            })
        else:
            run_errors.append({"mutant": mutant.mutant_id, "reason": reason})

    ok = not survived and not run_errors
    summary = {
        "feature": manifest["feature"],
        "feature_key": manifest["feature_key"],
        "ops_version": OPS_VERSION,
        "mutants": len(mutants),
        "killed": killed,
        "survived": len(survived),
        "run_errors": len(run_errors),
        "full_matrix": True,       # v1 无 stamp：每轮全量
        "worker": use_worker,
        "exempt_cases": exempt_count,
        "exempt_results": exempt_results or [],
    }
    if key_selection is not None and key_selection.get("mode") == "precise":
        summary["key_selection"] = key_selection
    # §SPEC-010：mutate 轮的引擎诊断（多轮同文本去重；无诊断零键增量）。
    _drain_worker_diagnostics()
    _land_mutate_diagnostics(summary)
    return {
        "tool": "gherkin",
        "ok": ok,
        "summary": summary,
        "failures": survived + run_errors,
    }


def _kill_attribution_error(mutant: Mutant, output: str) -> str | None:
    """DEF-2：rc≠0 时核对失败集合确含该 mutant 的 case 测试名。

    与 gqt mutation 的 kill=失败差集语义同构——恒挂毒测试（失败集合不
    含 case 测试）不能替 mutant 顶罪，归执行链失真 → run_error。
    """
    failing = _parse_failing_tests(output)
    if mutant.case_test_name in failing:
        return None
    return (f"kill attribution failed — failing set {sorted(failing)} does not "
            f"name the mutated case test {mutant.case_test_name!r}; execution "
            f"chain untrusted")


def _verdict_of(round_error: str | None, rc: int) -> str:
    if round_error is not None:
        return "run_error"
    return "killed" if rc != 0 else "survived"


# ---------- 真常驻 worker 通道（披露③，§SPEC-1426-14） ----------

class _WorkerDead(Exception):
    """worker 进程意外退出 / verdict 流中断——通道级 run_error。"""


def _run_worker_channel(root: Path, ir: dict, mutants: list[Mutant],
                        timeout_s: int = 120,
                        ) -> list[tuple[Mutant, str, str]]:
    """真常驻 worker：一次性 Popen，stdin NDJSON 逐 mutant 消费变异 IR。

    QA-1 传输协议：`OS.read_string_from_stdin()` 有 1024 字节行缓冲上限
    （Revy 实机二分实证：1024B OK / 1025B FAIL），真实 IR 带内传递必挂
    死——请求行只带 {mutant_id, ir_file} 小载荷，变异 IR 本体写
    `<root>/.qa-cache/gqt-gherkin-worker/` 下的轮转临时文件（contract §6
    白名单目录，注册进进程清理表，用后即删），worker 经 FileAccess 读
    （零行缓冲限制）。

    worker 侧硬纪律（实例释放 + 重建 + smoke 探针）由生成物内实现，
    探针失败以 run_error verdict 回传。

    MEDIUM-1（Final Review）：读侧带超时——`readline` 阻塞无时限会让
    "worker 已启动却永不回 verdict"（如被测项目 harness 在 mutant 轮内
    挂死）把 CLI 永久卡死；fail-loud 纪律下挂死比失败更糟。复用
    `--timeout` 语义：每轮 verdict 等待上限 = timeout_s，超时即
    _WorkerDead → 剩余 mutant 记 run_error。
    """
    # SEE-1720 H-5：worker 引擎执行期间占槽位、等槽有上限（超限具名
    # gate_wait_timeout，不计通过）。SEE-1811 §SPEC-023：经 perf 引擎门
    # （credit 在 worker 存活期内持有、门退出即归还）。
    from ..gutexec import perf as _perf
    gate = _perf.engine_gate("cold", GlobalGodotGate)(
        str(root), wait_timeout_s=resolve_gate_wait_s(timeout_s)[0])
    try:
        gate.__enter__()
    except GateWaitTimeoutError as e:
        raise GherkinRunError(
            f"gate_wait_timeout: godot gate wait exceeded ({e.cap_s}s, "
            f"{e.source}) for mutant-round worker — engine never started "
            f"(named, not a pass)") from e
    try:
        proc, scratch, env_dirs = _spawn_worker(root)
    except BaseException:
        gate.__exit__(None, None, None)
        raise
    verdicts: list[tuple[Mutant, str, str]] = []
    try:
        for idx, mutant in enumerate(mutants):
            ir_file = scratch / f"mutant_{idx:04d}.json"
            try:
                ir_file.write_text(
                    json.dumps(_mutated_ir(ir, mutant), ensure_ascii=False),
                    encoding="utf-8")
                register_temp(ir_file)
                verdicts.append(_worker_round(proc, ir_file, mutant,
                                              timeout_s=timeout_s, root=root))
            finally:
                # 用后即删（白名单目录内的轮转临时文件，防残留）。
                ir_file.unlink(missing_ok=True)
    except _WorkerDead as e:
        # 通道级失败：已判定轮保留，未判定轮全部记 run_error。
        # CR-M4：引擎 stderr 尾部随 run_error 原话出去（不吞）。
        tail = _worker_stderr_tail()
        msg = f"worker channel failed: {e}" + (
            f"\nworker stderr:\n{tail}" if tail else "")
        while len(verdicts) < len(mutants):
            m = mutants[len(verdicts)]
            verdicts.append((m, "run_error", msg))
    finally:
        _shutdown_worker(proc)
        shutil.rmtree(scratch, ignore_errors=True)
        for iso in env_dirs:
            iso.__exit__(None, None, None)
        gate.__exit__(None, None, None)
    return verdicts


def _readline_with_timeout(proc, timeout_s: float) -> str:  # noqa: ANN001
    """带超时的行读（MEDIUM-1）：select/poll 不可用的假 fd 直接走阻塞
    readline（测试 fake 恒即时回包，不受影响）；真进程超时抛
    _WorkerDead——挂死是通道级失败，不是可等待的慢。"""
    fd = proc.stdout
    raw = getattr(fd, "fileno", None)
    if raw is None:
        return fd.readline()  # 测试 fake：StringIO 无 fileno
    try:
        selectable = raw()
        ready, _, _ = select.select([selectable], [], [], timeout_s)
    except (OSError, ValueError, AttributeError):
        return fd.readline()  # fd 不可 select（重定向等）：诚实降级阻塞
    if not ready:
        raise _WorkerDead(
            f"worker verdict timeout after {timeout_s}s — hung mutant "
            f"round (harness deadlock?), execution chain untrusted")
    return fd.readline()


def _worker_round(proc, ir_file: Path,  # noqa: ANN001 — Popen/fake 双形态
                  mutant: Mutant, timeout_s: int = 120,
                  root: Path | None = None,
                  ) -> tuple[Mutant, str, str]:
    """单 mutant 的 worker 往返 + 判定（哨兵②/DEF-2 worker 侧同构核对）。

    QA-1：请求行 = {mutant_id, ir_file}（恒 <1024B，行缓冲安全）；verdict
    行本身仍是小 JSON，带内回传。MEDIUM-1：verdict 等待上限 = timeout_s。

    ir_file 的 res:// 解析锚 = 调用方显式传入的项目根（与 `_spawn_worker`
    的 cwd 同源）——**不嗅探 proc.cwd**：真实 `subprocess.Popen` 不记录
    cwd，嗅探必然落 `Path("/")`，使绝对 ir_file 误走 res:// 分支拼出
    `res://home/...`（worker 侧 FileAccess 不可读 → 全量 run_error，
    SEE-1468 M0a 缺陷 2 根因）。root=None 仅为旧调用形态兜底（绝对路径
    直传，不经 res://）。
    """
    if root is not None and root in ir_file.parents:
        ir_file_res = "res://" + ir_file.relative_to(root).as_posix()
    else:
        ir_file_res = str(ir_file)
    request = json.dumps({"mutant_id": mutant.mutant_id,
                          "ir_file": ir_file_res},
                         ensure_ascii=False)
    try:
        line = _exchange_verdict_line(proc, request, timeout_s)
    except (OSError, ValueError) as e:
        raise _WorkerDead(f"worker IO failed: {e}") from e
    if not line:
        raise _WorkerDead("worker exited before all mutants were judged")
    verdict = json.loads(line)
    rc = int(verdict.get("rc", 1))
    err = (_verdict_run_error(verdict)
           or _worker_kill_attribution_error(verdict, rc, mutant))
    return mutant, _verdict_of(err, rc), err or ""


def _verdict_run_error(verdict: dict) -> str | None:
    """worker verdict 的执行链失真检查：显式 run_error / 哨兵② / 版本。"""
    err = verdict.get("run_error")
    if err is not None:
        return str(err)
    if int(verdict.get("executed", 0)) == 0:
        return ("sentinel check failed — worker executed 0 cases; "
                "execution chain untrusted")
    if verdict.get("ops_version") != OPS_VERSION:
        return (f"worker ops_version mismatch: "
                f"{verdict.get('ops_version')!r} != {OPS_VERSION!r}")
    return None


def _worker_kill_attribution_error(verdict: dict, rc: int,
                                   mutant: Mutant) -> str | None:
    """DEF-2 worker 侧：failing 集合必须含该 mutant 的 case 测试名。"""
    if rc == 0:
        return None
    failing = [str(x) for x in verdict.get("failing", [])]
    if mutant.case_test_name in failing:
        return None
    return (f"kill attribution failed — worker failing set "
            f"{sorted(failing)} does not name the mutated case "
            f"test {mutant.case_test_name!r}; execution chain "
            f"untrusted")


def _shutdown_worker(proc) -> None:  # noqa: ANN001
    try:
        if proc.stdin and not getattr(proc.stdin, "closed", False):
            proc.stdin.close()
    except (OSError, AttributeError):
        pass
    try:
        proc.wait(timeout=30)
    except subprocess.TimeoutExpired:
        # SEE-1720 H-6：worker 经 spawn_worker_engine 在**自己的**进程组
        # 里（start_new_session），killpg 只回收 worker 组与它自拉的
        # 子进程；CLI 与调用方不在组内，不会被连带击杀（修前与 CLI 同组，
        # killpg 打的是 CLI 自己）。假进程经引擎层兜底退回单进程 kill。
        from ..gutexec.engine import _kill_process_group
        _kill_process_group(proc)
    except AttributeError:
        pass  # 测试假进程无 wait/kill 面
    # §SPEC-010（工作项 G-R11）：泵线程收场——进程已退（stdin 关闭 →
    # stderr EOF），join 后最后一轮的 stderr 行必然已进缓冲，drain 不丢
    # 尾巴；线程不可等（假形态）时按既有缓冲内容收场。
    thread = globals().get("_WORKER_DIAG_THREAD")
    if thread is not None and thread.is_alive():
        thread.join(timeout=5)
    globals()["_WORKER_DIAG_THREAD"] = None
