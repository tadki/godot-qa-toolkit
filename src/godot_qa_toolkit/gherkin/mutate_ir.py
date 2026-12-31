"""SEE-1831② 零行为拆分：IR 变异与 exempt/基线合同——`_mutated_ir`、kill 归因、verdict 规范化、exempt 计数/合同与测试流名统计（consts MUTATE_SCRATCH_PREFIX 随 `_sweep_stale_mutate_scratch` 迁入）。纯函数不触 patch 名与 E2/E3 登记 list。自 mutate_runner.py 物理迁出，逻辑逐语句不变。"""

from __future__ import annotations

from godot_qa_toolkit.gherkin import OPS_VERSION

from godot_qa_toolkit.gherkin.mutate import Mutant

from godot_qa_toolkit.gherkin.run import _strip_ansi

from godot_qa_toolkit.gutexec.engine import _sweep_pid_tagged_dirs

from godot_qa_toolkit.gutexec.parse import TEST_STREAM_LINE_RE_M as _TEST_STREAM_RE, _looks_like_godot_launch_failure, _parse_failing_tests

from pathlib import Path

import json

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


def _exempt_scenario_count(ir: dict) -> int:
    """豁免 scenario 数 == 源 .feature 内 `# mutation: exempt` 指令行数
    （V4 机器判据：每 scenario 恰好一行，重复行 parse 期已拒）。"""
    return len({c.get("scenario_line")
                for c in ir.get("cases", []) if c.get("mutation_exempt")})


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


def _sweep_stale_mutate_scratch(root: Path) -> None:
    """启动清扫（SEE-1665 §SPEC-005）：回收 pid 已死的陈旧 mutate scratch
    （`<root>/.qa-cache/gqt-gherkin-mutate-<pid>-<token>/`）；命名与不动
    语义见共用实现 isolation._sweep_pid_tagged_dirs。"""
    _sweep_pid_tagged_dirs(Path(root) / ".qa-cache", MUTATE_SCRATCH_PREFIX)


MUTATE_SCRATCH_PREFIX = "gqt-gherkin-mutate"
