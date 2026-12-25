"""SEE-1413：单文件默认并行 + 自动退串行单测。

钉死行为：
- 单文件 --jobs 缺省走并发切片路径（不再默认串行）；
- 变异点总数 ≤ jobs 自动退串行（判定在 prewarm/baseline 之前）；
- 显式 --jobs 1 仍强制串行；
- 单文件并发契约顶层形态 flat，summary.jobs 新增；
- --jobs 帮助文本 / README 示例断言。
"""

import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from godot_qa_toolkit import cli as cli_mod
from godot_qa_toolkit.cli import build_parser
from godot_qa_toolkit.mutation import executor
import godot_qa_toolkit.mutation.runner as runner_mod
from tests.support.summary_keys import summary_keys_verdict

REPO = Path(__file__).parent.parent.parent
GD_TARGET = "func add(a, b):\n\treturn a + b\n"
GD_PARALLEL_TARGET = (
    "func f(a, b):\n"
    "\tif a > 0:\n"
    "\t\treturn a + b\n"
    "\treturn a - b and a * b\n"
)


class _SerialPool:
    def __init__(self, max_workers=None):
        self.max_workers = max_workers

    def map(self, fn, iterable):
        return [fn(x) for x in iterable]

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False
    def submit(self, fn, item):
        import concurrent.futures as _cf
        f = _cf.Future()
        f.set_result(fn(item))
        return f




def _write_project(tmp_path: Path, source: str = GD_TARGET) -> tuple[str, str]:
    proj = tmp_path / "proj"
    (proj / "addons" / "gut").mkdir(parents=True, exist_ok=True)
    (proj / "addons" / "gut" / "gut_cmdln.gd").write_text("# stub")
    save = proj / "tests" / "unit" / "save"
    save.mkdir(parents=True, exist_ok=True)
    (save / "test_save.gd").write_text('preload("res://calc.gd")\n')
    target = proj / "calc.gd"
    target.write_text(source)
    return str(proj), str(target)


@pytest.fixture()
def sealed(monkeypatch):
    monkeypatch.setattr(executor, "_worker_pool", _SerialPool)
    monkeypatch.setattr(
        executor, "_run_baseline_snapshot",
        lambda root, g, t: {"rc": 0, "tail": "", "elapsed": 5.0})
    monkeypatch.setattr(executor, "prewarm_import", lambda root: None)
    monkeypatch.setattr(
        runner_mod, "_run_gut_on_project",
        lambda root, timeout_s=60, tests_glob=None: (0, "pass [passed]"))


class TestDefaultParallelRouting:
    @staticmethod
    def _pin_cores(monkeypatch: pytest.MonkeyPatch, cores: int) -> None:
        """§SPEC-024：夹具快照核数钉 16（宿主无关）——钉其他核数改在
        用例内显式替换 `perf.sample_snapshot`（语义不变）。"""
        from godot_qa_toolkit.gutexec import perf

        def _snapshot():
            import time as _time
            return {"sampled_at": _time.time(), "mem_total_mib": 262144,
                    "mem_available_mib": 240000,
                    "mem_available_source": "memavailable",
                    "cgroup_mem_max_mib": None,
                    "cgroup_headroom_mib": None,
                    "load1": 0.0, "load5": 0.0, "cores": cores}

        monkeypatch.setattr(perf, "sample_snapshot", _snapshot)
        perf.reset_snapshot_cache()

    def test_single_file_default_jobs_goes_parallel(
            self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
            sealed: None) -> None:
        """单文件 --jobs 缺省：必须真实进入 per-mutant 分片路径。"""
        proj, target = _write_project(tmp_path, GD_PARALLEL_TARGET)
        self._pin_cores(monkeypatch, 8)
        calls = []
        orig = executor.run_mutation

        def spy(*a, **k):
            calls.append(k)
            return orig(*a, **k)

        monkeypatch.setattr(executor, "run_mutation", spy)
        d = executor.run_mutation_files([target], proj, budget=50,
                                        tests_glob="res://tests/unit/save/",
                                        jobs=None)
        collected = len(executor._collect_mutations(GD_PARALLEL_TARGET, target))
        expected_jobs = min(3, collected)  # §SPEC-018：8 核 D=3
        assert expected_jobs > 1
        assert d["jobs"] == expected_jobs
        assert len(calls) == expected_jobs
        # SEE-1420：分片面从 mutant_slice 迁移为父层差分规划的 retry_ids
        assert all("retry_ids" in call for call in calls)
        assert d["results"][0]["summary"]["jobs"] == expected_jobs

    def test_default_jobs_is_cpu_cap(self, monkeypatch):
        # §SPEC-018（批准新契约）：25% CPU 余量 → 16 核 12 权重 → 6 包
        # （设计 §8.3 表的「D = J_static = 8」前提早于六点修订，作废）
        monkeypatch.setattr(executor.os, "cpu_count", lambda: 16)
        assert executor.default_jobs(None) == 6

    def test_single_file_parallel_contract_flat_shape(
            self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
            sealed: None, capsys: pytest.CaptureFixture[str]) -> None:
        """CLI 默认单文件保持 flat 契约，summary.jobs 记录实际分片数。"""
        proj, target = _write_project(tmp_path, GD_PARALLEL_TARGET)
        self._pin_cores(monkeypatch, 8)
        args = build_parser().parse_args(
            ["mutation", target, "--project-root", proj, "--select", "full"])
        cli_mod.cmd_mutation(args)
        out = cli_mod.json.loads(capsys.readouterr().out)
        assert set(out) == {"tool", "ok", "summary", "failures"}
        summary = out["summary"]
        # SEE-1550 只加不改：机制标签/槽位披露键并入既有键集（inject_scheme
        # 恒在场；slot_mode/freshness 在影子槽执行轮在场）。
        # SEE-1564 §SPEC-202 只加不改：分段计时/RSS/磁盘增量三字段并入
        # 单文件 flat 契约（旋钮键仅 env 置位时在场，缺省形态不含 knobs）。
        # SEE-1756 落地契约第 7 条 + 契约 13：加法键感知——既有的键一个
        # 不能少、不能改名；多出来的键必须落在契约列的加法键集合内。
        # （不把新加法键名直接补进 required 集，否则既钉不住加法键边界、
        # 又混同「既有键」与「允许追加」两类。）
        required = {
            "file", "mutants", "killed", "survived", "suspect", "timeout",
            "run_errors", "invalid_mutants", "kill_rate", "budget",
            "adaptive_timeout_s", "scoped", "baseline_reused",
            "timing_source", "samples_n", "baseline_p90", "jobs",
            "inject_scheme", "slot_mode", "freshness",
            "exec_scheme",
            "stage_timings", "rss_peak_mb", "disk_delta_bytes",
            # SEE-1576 §SPEC-613：自动选测披露（只加不改；显式 --tests 缺席）
            "test_selection",
            # SEE-1581 第六批：选面模式披露（fn 默认 / file / full 审计）
            "selection_mode",
            # SEE-1589 B：三项机制具名 reason + 阶段对账（只加不改）
            "worker_channel", "farm", "stage_reconciliation",
            # SEE-1606 P2：基线失败登记披露（只加不改）
            "baseline_dirty", "baseline_failures", "baseline_failure_names",
            "break_on_baseline_failure",
            # SEE-1606 P3：kill 即退披露（只加不改）
            "kill_bail", "kill_bail_face", "kill_bail_disabled_by",
            "kill_bail_scripts",
        }
        missing, unknown = summary_keys_verdict(summary, required)
        assert not missing, f"summary missing keys: {sorted(missing)}"
        assert not unknown, f"summary has unexpected keys: {sorted(unknown)}"
        collected = len(executor._collect_mutations(GD_PARALLEL_TARGET, target))
        assert summary["file"].endswith("calc.gd")
        assert summary["jobs"] == min(3, collected)  # §SPEC-018：8 核 D=3
        assert summary["mutants"] == collected

    def test_merge_results_reports_per_file_chunk_counts(self) -> None:
        """合并层按文件记录实际 chunk 数，而非误用池上限或全局 chunk 数。

        SEE-1691 返修（Atlas Code Review MEDIUM-1）：jobs 披露语义更新为
        真实有效并发 min(请求 jobs, chunk 数)——组内分片后 chunk 总数可
        超过 worker 数（排队），旧「chunk 数即并发」前提不再成立；逐文件
        语义保留（各文件独立钳制，不误用全局 chunk 数）。"""
        chunks = [{"file": "a.gd"}, {"file": "a.gd"}, {"file": "b.gd"}]
        chunk_results = [
            {"summary": {"mutants": 1, "killed": 1, "budget": 50,
                         "scoped": True, "baseline_reused": True},
             "failures": []}
            for _ in chunks
        ]
        merged = executor._merge_results(chunks, chunk_results, jobs=2)
        by_file = {r["summary"]["file"]: r for r in merged["results"]}
        assert merged["jobs"] == 2
        assert by_file["a.gd"]["summary"]["jobs"] == 2
        assert by_file["b.gd"]["summary"]["jobs"] == 1

    def test_merge_results_aggregates_nontermination_face(self) -> None:
        """§SPEC-032：并行路由的父层合并把 §SPEC-023(a) 的三键带到单文件
        summary——位点取并集（同一文件跨分片重复出现的位点不双计）、计数
        由并集大小求得、理由取首个非空（与串行面 `_mutation_report` 同
        键同口径）。"""
        chunks = [{"file": "a.gd"}, {"file": "a.gd"}]
        chunk_results = [
            {"summary": {
                "mutants": 2, "killed": 1,
                "nontermination_killed": 1,
                "nontermination_sites": ["x.gd#f#2"],
                "nontermination_reason": (
                    "mutation-induced non-termination: hung twice — a"),
            }, "failures": []},
            {"summary": {
                "mutants": 2, "killed": 1,
                "nontermination_killed": 1,
                "nontermination_sites": ["x.gd#f#1", "x.gd#f#2"],
                "nontermination_reason": (
                    "mutation-induced non-termination: hung twice — b"),
            }, "failures": []},
        ]
        merged = executor._merge_results(chunks, chunk_results, jobs=2)
        summary = merged["results"][0]["summary"]
        assert summary["nontermination_killed"] == 2, (
            "位点并集大小 = 2（x.gd#f#2 跨两片出现只计一次）")
        assert summary["nontermination_sites"] == [
            "x.gd#f#1", "x.gd#f#2"], summary["nontermination_sites"]
        assert summary["nontermination_reason"] == (
            "mutation-induced non-termination: hung twice — a"), (
            "理由取首个非空")

    def test_merge_results_no_nontermination_keys_when_zero(self) -> None:
        """§SPEC-032：零条时三键零键增量（与串行面一致）。"""
        chunks = [{"file": "a.gd"}]
        chunk_results = [
            {"summary": {"mutants": 2, "killed": 2}, "failures": []},
        ]
        merged = executor._merge_results(chunks, chunk_results, jobs=1)
        summary = merged["results"][0]["summary"]
        for k in ("nontermination_killed", "nontermination_sites",
                  "nontermination_reason"):
            assert k not in summary, (k, summary)

    def test_merge_results_preserves_abort_and_timing_metadata(self) -> None:
        """baseline 中止不得被零计数合并成 ok，已有 timing 字段不得丢失。"""
        chunks = [{"file": "a.gd"}]
        chunk_results = [{
            "ok": False,
            "summary": {
                "run_error": True, "error": "baseline aborted",
                "adaptive_timeout_s": 0, "timing_source": "explicit",
                "samples_n": 0, "baseline_p90": None,
            },
            "failures": [{"reason": "baseline aborted"}],
        }]
        merged = executor._merge_results(chunks, chunk_results, jobs=1)
        result = merged["results"][0]
        summary = result["summary"]
        assert merged["ok"] is False
        assert result["ok"] is False
        assert summary["run_error"] is True
        assert summary["error"] == "baseline aborted"
        assert summary["adaptive_timeout_s"] == 0
        assert summary["timing_source"] == "explicit"
        assert summary["samples_n"] == 0
        assert summary["baseline_p90"] is None
        assert "resumed" not in summary

    def test_dry_run_and_settled_results_include_jobs(
            self, tmp_path: Path, sealed: None) -> None:
        """dry-run 与零 chunk 的 settled 结果也要遵守 summary.jobs 形态。"""
        proj, target = _write_project(tmp_path)
        dry = executor.run_mutation_files(
            [target], proj, dry_run=True, tests_glob="res://tests/unit/save/",
            jobs=4)
        assert dry["results"][0]["summary"]["jobs"] == 1
        no_sites = executor._settled_no_sites("noop.gd", True)
        error = executor._settled_error("broken.gd", ValueError("broken"))
        assert no_sites["summary"]["jobs"] == 0
        assert error["summary"]["jobs"] == 0


class TestAutoSerialFallback:
    def test_few_mutants_falls_back_serial_zero_prewarm(self, tmp_path, monkeypatch):
        """变异点 ≤ jobs：退串行，且零 prewarm（判定在预热之前）。"""
        proj, target = _write_project(tmp_path)
        warm = {"n": 0}
        monkeypatch.setattr(
            executor, "prewarm_import",
            lambda root: warm.__setitem__("n", warm["n"] + 1))
        monkeypatch.setattr(
            runner_mod, "_run_gut_on_project",
            lambda root, timeout_s=60, tests_glob=None: (0, "pass [passed]"))
        d = executor.run_mutation_files(
            [target], proj, budget=1, timeout_s=60, dry_run=False,
            tests_glob="res://tests/unit/save/",
            jobs=executor.default_jobs(99) + 1)
        assert warm["n"] == 0, "退串行路径不得 prewarm"
        assert d["jobs"] == 1
        assert d["results"][0]["summary"]["jobs"] == 1

    def test_mutation_count_equal_jobs_falls_back_before_prewarm(
            self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sealed: None) -> None:
        """等值边界 total == jobs 必须退串行，防止 <= 退化为 <。"""
        proj, target = _write_project(tmp_path)
        monkeypatch.setattr(executor.os, "cpu_count", lambda: 16)
        warm = {"n": 0}
        monkeypatch.setattr(
            executor, "prewarm_import",
            lambda root: warm.__setitem__("n", warm["n"] + 1))
        collected = len(executor._collect_mutations(GD_TARGET, target))
        assert collected == 3
        d = executor.run_mutation_files(
            [target], proj, budget=collected, timeout_s=60, dry_run=False,
            tests_glob="res://tests/unit/save/", jobs=collected)
        assert warm["n"] == 0
        assert d["jobs"] == 1
        assert d["results"][0]["summary"]["jobs"] == 1

    def test_jobs_one_still_forces_serial(
            self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
            sealed: None) -> None:
        """显式 --jobs 1 强制串行，不经过 prewarm 或分片合并。"""
        proj, target = _write_project(tmp_path)
        warm = {"n": 0}
        monkeypatch.setattr(
            executor, "prewarm_import",
            lambda root: warm.__setitem__("n", warm["n"] + 1))
        d = executor.run_mutation_files(
            [target], proj, budget=50, timeout_s=60, dry_run=False,
            tests_glob="res://tests/unit/save/", jobs=1)
        assert warm["n"] == 0
        assert d["jobs"] == 1
        assert len(d["results"]) == 1
        assert d["results"][0]["summary"]["jobs"] == 1

    def test_fallback_timing_store_wired(self, tmp_path, monkeypatch):
        """退串行路径接线 timing store（adaptive timeout 语义不静默丢失）。"""
        from godot_qa_toolkit.timing import TimingStore
        proj, target = _write_project(tmp_path)
        store = TimingStore(proj, target, "mutation", "res://tests/unit/save/")
        monkeypatch.setattr(
            runner_mod, "_run_gut_on_project",
            lambda root, timeout_s=60, tests_glob=None: (0, "pass [passed]"))
        monkeypatch.setattr(executor, "prewarm_import", lambda root: None)
        executor.run_mutation_files(
            [target], proj, budget=1, timeout_s=60, dry_run=False,
            tests_glob="res://tests/unit/save/",
            jobs=executor.default_jobs(99) + 1,
            timing_store=store)
        assert store.read(), "退串行 baseline 采样必须回写 timing store"

    def test_collect_crash_falls_to_settled_error_contract(
            self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """§SPEC-009 LOW①：退串行块 _collect_mutations 异常 → total=-1 →
        必须委托 _build_chunks 的 settled-error 契约落终态（error 进
        results、顶层 ok=false、failures 含 mutation setup failed），而不是
        静默消失或裸抛。翻转注入证明守护非恒真（见汇报 RED/GREEN）。"""
        proj, target = _write_project(tmp_path)
        monkeypatch.setattr(
            executor, "_collect_mutations",
            lambda src, path, **kw: (_ for _ in ()).throw(
            ValueError("ops boom")))
        monkeypatch.setattr(executor, "prewarm_import", lambda root: None)
        # total=-1 落到 _build_chunks 后会先 _precompute_baselines——不 fake
        # 会拉起真实 GUT 吃满 timeout（rev7 运行注记：单用例 ~2×60s 假挂起）。
        monkeypatch.setattr(
            executor, "_run_baseline_snapshot",
            lambda root, g, t: {"rc": 0, "tail": "", "elapsed": 5.0})
        d = executor.run_mutation_files(
            [target], proj, budget=3, timeout_s=60, dry_run=False,
            tests_glob="res://tests/unit/save/", jobs=None)
        assert d["ok"] is False
        assert len(d["results"]) == 1
        s = d["results"][0]["summary"]
        assert s["file"].endswith("calc.gd")
        assert "ops boom" in s["error"]
        assert any("mutation setup failed" in f["reason"]
                   for f in d["results"][0]["failures"])


class TestDocsSurface:
    def test_jobs_help_mentions_both_slicing_levels(self):
        parser = build_parser()
        action = next(a for a in parser._subparsers._group_actions[0].choices["mutation"]._actions
                      if a.dest == "jobs")
        assert "per-file AND per-mutant" in action.help
        assert "single file" in action.help

    def test_readme_has_single_file_parallel_example(self):
        readme = (REPO / "README.md").read_text(encoding="utf-8")
        assert "gqt mutation <file> --project-root . --jobs 8" in readme


class TestCliRouting:
    def test_cli_single_file_default_routes_to_executor(
            self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
            sealed: None) -> None:
        """CLI 层：单文件 --jobs 缺省 → run_mutation_files（并发路径）。"""
        from godot_qa_toolkit.mutation import executor as exec_mod
        proj, target = _write_project(tmp_path)
        called = {"executor": False}
        orig = exec_mod.run_mutation_files

        def spy(*a, **k):
            called["executor"] = True
            return orig(*a, **k)

        monkeypatch.setattr(exec_mod, "run_mutation_files", spy)
        args = build_parser().parse_args(
            ["mutation", target, "--project-root", proj, "--select", "full"])
        cli_mod.cmd_mutation(args)
        assert called["executor"] is True

    def test_cli_default_fallback_receives_timing_store(
            self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
            sealed: None, capsys: pytest.CaptureFixture[str]) -> None:
        """CLI 默认退串行必须把 TimingStore 接到 executor，而非恒传 None。"""
        from godot_qa_toolkit.mutation import executor as exec_mod
        proj, target = _write_project(tmp_path)
        monkeypatch.setattr(exec_mod.os, "cpu_count", lambda: 16)
        spy = Mock(wraps=exec_mod.run_mutation_files)
        monkeypatch.setattr(exec_mod, "run_mutation_files", spy)
        args = build_parser().parse_args(
            ["mutation", target, "--project-root", proj, "--select", "full"])
        cli_mod.cmd_mutation(args)
        assert spy.call_args.kwargs["timing_store"] is not None
        out = cli_mod.json.loads(capsys.readouterr().out)
        assert out["summary"]["jobs"] == 1

    def test_cli_negative_budget_returns_flat_empty_result(
            self, tmp_path: Path, sealed: None,
            capsys: pytest.CaptureFixture[str]) -> None:
        """SEE-1623 M4 改约：负 budget 不得让默认单文件解包空 results 并
        抛出 IndexError——也不得假绿（旧约 exit 0 / mutants=0 已判缺陷）。
        用法层即拒：exit 2、stdout 无 JSON、stderr 可读提示。"""
        proj, target = _write_project(tmp_path)
        args = build_parser().parse_args(
            ["mutation", target, "--project-root", proj, "--budget", "-1",
             "--select", "full"])
        rc = cli_mod.cmd_mutation(args)
        captured = capsys.readouterr()
        assert rc == 2
        assert captured.out == ""
        assert "budget" in captured.err

    def test_cli_jobs_one_keeps_flat_contract_and_summary_jobs(
            self, tmp_path: Path, sealed: None,
            capsys: pytest.CaptureFixture[str]) -> None:
        """CLI 显式 jobs=1 的串行结果同样携带 summary.jobs=1。"""
        proj, target = _write_project(tmp_path)
        args = build_parser().parse_args(
            ["mutation", target, "--project-root", proj, "--jobs", "1", "--select", "full"])
        cli_mod.cmd_mutation(args)
        out = cli_mod.json.loads(capsys.readouterr().out)
        assert set(out) == {"tool", "ok", "summary", "failures"}
        assert out["summary"]["jobs"] == 1

    def test_cli_missing_file_error_reason_has_not_found(self, capsys,
                                                         tmp_path):
        args = build_parser().parse_args(
            ["mutation", "/nonexistent/x.gd", "--project-root",
             str(tmp_path)])
        rc = cli_mod.cmd_mutation(args)
        out = cli_mod.json.loads(capsys.readouterr().out)
        assert rc == 1
        assert "not found" in out["failures"][0]["reason"]


class TestAttentionEnvelopeSEE1416:
    """§SPEC-1416-3：多文件信封顶层 summary.attention；单文件 flat 契径不加。"""

    def test_multifile_envelope_has_top_level_attention(
            self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        proj, paths = _write_project_multi(tmp_path)
        monkeypatch.setattr(executor, "_worker_pool", _SerialPool)
        monkeypatch.setattr(executor, "prewarm_import", lambda root: None)
        monkeypatch.setattr(
            executor, "_run_baseline_snapshot",
            lambda root, g, t: {"rc": 0, "tail": "", "elapsed": 5.0})
        monkeypatch.setattr(
            runner_mod, "_run_gut_on_project",
            lambda root, timeout_s=60, tests_glob=None: (0, "pass [passed]"))
        d = executor.run_mutation_files(
            paths, proj, budget=3, timeout_s=60, dry_run=False,
            tests_glob="res://tests/unit/save/", jobs=2)
        assert "summary" in d
        attention = d["summary"]["attention"]
        assert isinstance(attention, list) and attention
        for item in attention:
            assert item["verdict"] == "survived"
            assert item["file"].endswith(".gd")

    def test_single_file_flat_contract_has_no_attention(
            self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        proj, paths = _write_project_multi(tmp_path)
        monkeypatch.setattr(executor, "_worker_pool", _SerialPool)
        monkeypatch.setattr(executor, "prewarm_import", lambda root: None)
        monkeypatch.setattr(
            executor, "_run_baseline_snapshot",
            lambda root, g, t: {"rc": 0, "tail": "", "elapsed": 5.0})
        monkeypatch.setattr(
            runner_mod, "_run_gut_on_project",
            lambda root, timeout_s=60, tests_glob=None: (0, "pass [passed]"))
        d = executor.run_mutation_files(
            paths[:1], proj, budget=3, timeout_s=60, dry_run=False,
            tests_glob="res://tests/unit/save/", jobs=1)
        assert "summary" not in d


def _write_project_multi(tmp_path: Path) -> tuple[str, list[str]]:
    proj = tmp_path / "proj"
    (proj / "addons" / "gut").mkdir(parents=True, exist_ok=True)
    (proj / "addons" / "gut" / "gut_cmdln.gd").write_text("# stub")
    save = proj / "tests" / "unit" / "save"
    save.mkdir(parents=True, exist_ok=True)
    (save / "test_save.gd").write_text('preload("res://calc.gd")\n')
    paths = []
    for name in ("calc.gd", "other.gd"):
        p = proj / name
        p.write_text(GD_TARGET)
        paths.append(str(p))
    return str(proj), paths
