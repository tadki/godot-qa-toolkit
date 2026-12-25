"""SEE-1796 Code 2A（§SPEC-011）：`--dry-run` 严格只读与披露落点。

- dry-run 走 `ask(preview=True)`：零排队、零租约、零文件写入
  （账本根不存在则不建；已存在则文件列表与逐文件 sha256 完全不变）；
- `summary.perf`（h.disclosure() 形状）落到 summary、execution_plan、
  execution_plan_meta（后者 meta 顶层，不进 partitions/extra，不污染
  plan_id 与 unclassified_fields）；
- 同快照下 dry-run 预估与实跑预览口径一致。
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from godot_qa_toolkit import cli as cli_mod
from godot_qa_toolkit.cli import build_parser
from godot_qa_toolkit.gutexec import perf
from godot_qa_toolkit.mutation import executor
from godot_qa_toolkit.mutation import runner as runner_mod

GD_TARGET = "func add(a, b):\n\treturn a + b\n"


def _write_project(tmp_path: Path) -> tuple:
    proj = tmp_path / "proj"
    (proj / "addons" / "gut").mkdir(parents=True, exist_ok=True)
    (proj / "addons" / "gut" / "gut_cmdln.gd").write_text("# stub")
    save = proj / "tests" / "unit" / "save"
    save.mkdir(parents=True, exist_ok=True)
    (save / "test_save.gd").write_text('preload("res://calc.gd")\n')
    target = proj / "calc.gd"
    target.write_text(GD_TARGET)
    return str(proj), str(target)


def _files_with_hash(root: Path) -> "dict[str, str]":
    out = {}
    if not root.is_dir():
        return out
    for p in sorted(root.rglob("*")):
        if p.is_file():
            out[str(p.relative_to(root))] = hashlib.sha256(
                p.read_bytes()).hexdigest()
    return out


@pytest.fixture()
def dry_stub(monkeypatch):
    """stub run_mutation 的 dry-run estimate（真实 _core_dry_run 之外的
    编排链全部走真实代码）。"""
    def fake_dry(file_path, project_root, **kwargs):
        meta = {"plan_id": "stable-id", "partitions": {"derived": {}},
                "unclassified_fields": []}
        return {"file": str(file_path), "ok": True,
                "summary": {"file": str(file_path), "mutants": 3,
                            "jobs": kwargs.get("jobs") or 1,
                            "execution_plan": {"budget": {}},
                            "execution_plan_meta": meta}}
    monkeypatch.setattr(executor, "run_mutation", fake_dry)


class TestDryRunReadOnly:
    def test_dry_run_never_creates_budget_root(self, tmp_path, monkeypatch,
                                               dry_stub):
        """账本根不存在 → dry-run 后仍不存在（不建目录/锁/租约）。"""
        proj, files = _write_project(tmp_path)
        root = tmp_path / "budget-root"
        monkeypatch.setenv("GQT_PERF_BUDGET_DIR", str(root))
        d = executor.run_mutation_files(
            [files], proj, budget=50, timeout_s=60, dry_run=True, jobs=4)
        assert d["ok"] is True
        assert not root.exists()

    def test_dry_run_leaves_existing_ledger_byte_identical(
            self, tmp_path, monkeypatch, dry_stub):
        """预建含租约 .lock 与先验 .json 的账本目录 → dry-run 前后文件
        列表与逐文件 sha256 完全不变。"""
        proj, files = _write_project(tmp_path)
        root = tmp_path / "budget-root"
        (root / "leases").mkdir(parents=True)
        (root / "coordinator.lock").touch()
        lease = root / "leases" / "u_seed.lock"
        header = json.dumps({"k": "l", "seq": 1, "pid": 1, "mem": 4608,
                             "cpu": 2, "ts": 1.0, "dl": 0,
                             "id": "seed"}).encode()
        lease.write_bytes(header + b" " * (256 - len(header)))
        prior = root / "priors" / "p_seed.json"
        prior.parent.mkdir(exist_ok=True)
        prior.write_text(json.dumps(
            {"schema": "gqt-mem-priors/1", "key": {}, "samples": [5376] * 4,
             "updated_at": 1.0}))
        before = _files_with_hash(root)
        d = executor.run_mutation_files(
            [files], proj, budget=50, timeout_s=60, dry_run=True, jobs=4)
        after = _files_with_hash(root)
        assert d["ok"] is True
        assert before == after, (before, after)

    def test_dry_run_perf_block_shape(self, tmp_path, monkeypatch,
                                      dry_stub):
        """`summary.perf` = h.disclosure() 形状；execution_plan 与
        execution_plan_meta 的 perf 落 meta 顶层（不进 partitions/
        unclassified_fields，plan_id 不受影响）。"""
        proj, files = _write_project(tmp_path)
        d = executor.run_mutation_files(
            [files], proj, budget=50, timeout_s=60, dry_run=True, jobs=4)
        s = d["results"][0]["summary"]
        block = s["perf"]
        assert block["schema"] == "gqt-perf-plan/1"
        assert set(block) == {"schema", "plan", "actual"}
        assert all(not k.startswith("_") for k in block["plan"])
        assert s["execution_plan"]["perf"] is block
        meta = s["execution_plan_meta"]
        assert meta["perf"] is block
        assert "perf" not in (meta.get("partitions") or {})
        assert "perf" not in (meta.get("unclassified_fields") or [])
        assert meta["plan_id"] == "stable-id"  # plan_id 不被 perf 污染

    def test_dry_run_preview_matches_real_run_same_snapshot(
            self, tmp_path, monkeypatch, dry_stub):
        """同固定快照下 dry-run 预估与实跑预览口径一致
        （effective.granted 逐位相等）。"""
        proj, files = _write_project(tmp_path)
        d = executor.run_mutation_files(
            [files], proj, budget=50, timeout_s=60, dry_run=True, jobs=4)
        granted_dry = (d["results"][0]["summary"]["perf"]["plan"]
                       ["effective"]["granted"])
        # 高 2 修正：对照「同固定快照、同原始请求的实跑侧预估」
        # （effective_jobs 口径），而非同一 pool_plan 公式自比
        assert granted_dry == executor.effective_jobs(4)


class TestCliDryRunProbe:
    def test_cli_dry_run_single_json_zero_budget_files(
            self, tmp_path, monkeypatch, capsys):
        """§SPEC-011 判据：`gqt mutation <f> --project-root <root> --select
        full --dry-run --jobs 8` → exit 0、stdout 单 JSON、隔离预算根
        文件数为 0（subprocess 形态由 QA 探针复核；本用例同链路同断言）。"""
        proj, files = _write_project(tmp_path)
        root = tmp_path / "budget-root"
        monkeypatch.setenv("GQT_PERF_BUDGET_DIR", str(root))
        monkeypatch.setenv("GQT_AUTO_IMPORT", "0")
        args = build_parser().parse_args(
            ["mutation", files, "--project-root", proj, "--select", "full",
             "--dry-run", "--jobs", "8"])
        rc = cli_mod.cmd_mutation(args)
        out = capsys.readouterr()
        assert rc == 0
        doc = json.loads(out.out)
        assert doc["ok"] is True
        # 单文件 flat 契约：perf 块落在 summary
        assert doc["summary"]["perf"]["schema"] == "gqt-perf-plan/1"
        assert not root.exists() or len(list(root.rglob("*"))) == 0


# ------------------------------------------------------- SEE-1811 窄修判据
#
# D1（dry-run 红线）：`run_mutation(dry_run=True)` 多位点 `--lines` 且
# `jobs>1` 全路径零非预览 ask、零租约、零账本写入（进程内库调用与 CLI
# 两形态）。R5（`3c67e39d`）的尾部披露在 dry-run 也走非预览
# `lease_scope` → 真实 ask+hold 写账本（Leader 探针 drytight 实证
# nonpreview_ask_count=1 / coordinator.lock）；既有 §SPEC-011 判据 5 例
# 在 executor 层打桩，没有覆盖这条库包装层形状。
#
# D2（预算异常逃逸红线）：披露取块绝不新申请阻塞租约；预算根不可用 /
# D=0 时已跑完的 `run_mutation` 结果原样返回，绝不抛
# BudgetUnavailableError / BudgetWaitTimeoutError 把结果变成异常。
#
# 两类用例的产品路径都到达 `runner.run_mutation` 尾部披露判别点：
# 核心体用「脏基线快照 + break_on_baseline_failure」在零腿处具名中止
# （零 Godot、零 GUT、无桩），实跑与 dry-run 两形态分别取证。

def _spy_ask(monkeypatch):
    """统计 perf.ask 的 preview 与非 preview 调用（公开 seam 替换）。"""
    asks = []
    real_ask = perf.ask

    def _spy(req, **kw):
        asks.append(bool((req or {}).get("preview")))
        return real_ask(req, **kw)

    monkeypatch.setattr(perf, "ask", _spy)
    return asks


def _two_site_project(tmp_path: Path) -> tuple:
    proj = tmp_path / "proj"
    (proj / "addons" / "gut").mkdir(parents=True, exist_ok=True)
    (proj / "addons" / "gut" / "gut_cmdln.gd").write_text("# stub",
                                                          encoding="utf-8")
    (proj / "project.godot").write_text("config_version=5\n",
                                        encoding="utf-8")
    gd = proj / "calc.gd"
    gd.write_text("extends Node\nfunc add(a, b):\n\treturn a + b\n"
                  "func sub(a, b):\n\treturn a - b\n", encoding="utf-8")
    return str(proj), gd


def _dirty_abort_run(tmp_path: Path, monkeypatch):
    """真实 `run_mutation` 核心体在零腿处具名中止的最小形态：脏基线
    快照（GUT 失败流文本）+ break_on_baseline_failure → 串行面零 GUT
    中止契约；多位点 `--lines` + `--jobs 4` 使尾部披露判别点在场
    （select_mode 默认 full，与 Leader drytight 探针同形）。"""
    proj, gd = _two_site_project(tmp_path)
    monkeypatch.setenv("GQT_MAP_SOURCE", "off")
    monkeypatch.setenv("GQT_AUTO_IMPORT", "0")
    baseline = {"rc": 1, "tail": "- test_fa\n[Failed]\n", "elapsed": 0.5}
    return runner_mod.run_mutation(
        file_path=str(gd), project_root=proj, budget=10, timeout_s=60,
        select_lines=[3, 5], jobs=4,
        break_on_baseline_failure=True, precomputed_baseline=baseline)


class TestSee1811DisclosureBudget:
    def test_dry_run_lines_jobs4_library_zero_ledger(self, tmp_path,
                                                     monkeypatch):
        """D1（库直调形态，先 RED 后 GREEN）：进程内
        `run_mutation(dry_run=True, select_lines, jobs=4)` 零非预览
        ask、隔离预算根前后零写入。"""
        proj, gd = _two_site_project(tmp_path)
        monkeypatch.setenv("GQT_MAP_SOURCE", "off")
        monkeypatch.setenv("GQT_AUTO_IMPORT", "0")
        root = Path(os.environ["GQT_PERF_BUDGET_DIR"])
        asks = _spy_ask(monkeypatch)
        before = _files_with_hash(root)
        result = runner_mod.run_mutation(
            file_path=str(gd), project_root=proj, dry_run=True,
            select_lines=[3, 5], jobs=4, timeout_s=60)
        after = _files_with_hash(root)
        assert isinstance(result, dict) and result.get("ok") is True
        assert before == after, (before, after)
        assert [a for a in asks if not a] == [], asks

    def test_dry_run_lines_jobs4_cli_zero_ledger(self, tmp_path,
                                                 monkeypatch, capsys):
        """D1（CLI 形态，回归守卫）：`gqt mutation --dry-run --lines
        2,4,5 --jobs 4` rc=0、隔离预算根前后零写入、零非预览 ask
        （与 Leader `leader-r5-cli-dryrun-probe.py` 同链路同断言）。"""
        proj, gd = _two_site_project(tmp_path)
        gd.write_text("extends Node\nfunc add(a, b):\n\treturn a + b\n"
                      "func sub(a, b):\n\treturn a - b\n"
                      "func mul(a, b):\n\tif a > b:\n\t\treturn a * b\n"
                      "\treturn a\n", encoding="utf-8")
        gd = str(gd)
        monkeypatch.setenv("GQT_MAP_SOURCE", "off")
        monkeypatch.setenv("GQT_AUTO_IMPORT", "0")
        monkeypatch.setenv("GQT_MUTATION_BASELINE_SOURCE", "cold")
        root = Path(os.environ["GQT_PERF_BUDGET_DIR"])
        asks = _spy_ask(monkeypatch)
        before = _files_with_hash(root)
        args = build_parser().parse_args(
            ["mutation", gd, "--project-root", proj, "--dry-run",
             "--jobs", "4", "--lines", "2,4,5"])
        rc = cli_mod.cmd_mutation(args)
        after = _files_with_hash(root)
        out = capsys.readouterr()
        assert rc == 0
        doc = json.loads(out.out)
        assert doc.get("ok") is True
        assert before == after, (before, after)
        assert [a for a in asks if not a] == [], asks

    def test_budget_unavailable_result_preserved(self, tmp_path,
                                                 monkeypatch):
        """D2（先 RED 后 GREEN）：预算根指向普通文件子路径（不可用）时，
        已跑完的核心结果原样返回（ok 与核心 summary 键不变），绝不抛
        `BudgetUnavailableError`；披露取块不改变主结果成败。"""
        monkeypatch.setenv("GQT_MAP_SOURCE", "off")
        monkeypatch.setenv("GQT_AUTO_IMPORT", "0")
        blocker = tmp_path / "blocker"
        blocker.write_text("not a dir", encoding="utf-8")
        monkeypatch.setenv("GQT_PERF_BUDGET_DIR", str(blocker / "perf"))
        exc, result = None, None
        try:
            result = _dirty_abort_run(tmp_path, monkeypatch)
        except Exception as e:  # noqa: BLE001 — 逃逸的预算异常即被钉断言
            exc = e
        assert exc is None, f"预算异常逃逸（结果丢失）: {exc!r}"
        s = result["summary"]
        assert result["ok"] is False  # 核心中止契约原样保留
        assert s.get("run_error") is True and s.get("baseline_dirty"), s
        assert s.get("jobs") == 1, s
        assert s.get("requested_jobs") == 4, s
        assert s.get("jobs_limit_reason") == "caliper_serial", s

    def test_zero_dynamic_cap_result_preserved(self, tmp_path, monkeypatch):
        """D2（D=0，先 RED 后 GREEN）：可用内存归零 → 预览口径 granted=0
        具名预算原因；已跑完的核心结果原样返回，绝不排队阻塞、绝不抛
        `BudgetWaitTimeoutError`。"""
        import time as _time
        monkeypatch.setenv("GQT_MAP_SOURCE", "off")
        monkeypatch.setenv("GQT_AUTO_IMPORT", "0")
        monkeypatch.setitem(perf.POLICY, "budget_wait_cap_s", 2)

        def _empty_snapshot():
            return {"sampled_at": _time.time(), "mem_total_mib": 16384,
                    "mem_available_mib": 0,
                    "mem_available_source": "memavailable",
                    "cgroup_mem_max_mib": None, "cgroup_headroom_mib": None,
                    "load1": 0.0, "load5": 0.0, "cores": 16}

        monkeypatch.setattr(perf, "sample_snapshot", _empty_snapshot)
        perf.reset_snapshot_cache()
        exc, result = None, None
        try:
            result = _dirty_abort_run(tmp_path, monkeypatch)
        except Exception as e:  # noqa: BLE001 — 逃逸的预算异常即被钉断言
            exc = e
        assert exc is None, f"预算异常逃逸（结果丢失）: {exc!r}"
        s = result["summary"]
        assert result["ok"] is False  # 核心中止契约原样保留
        assert s.get("run_error") is True and s.get("baseline_dirty"), s
        assert s.get("jobs_limit_reason") == "caliper_serial", s
        perf_block = s.get("perf")
        assert isinstance(perf_block, dict) and perf_block.get("plan"), s
        eff = perf_block["plan"]["effective"]
        assert eff.get("granted") == 0, eff
        assert eff.get("reason") in ("memory_budget", "load_budget",
                                     "budget_wait_timeout",
                                     "budget_unavailable"), eff

    def test_caliper_serial_clamp_discloses_budget_plan_pin(self, tmp_path,
                                                            monkeypatch):
        """SEE-1811 次要点 b 迁钉（原 real_godot 例，断言逐条保留）：
        固定紧水位快照把显式 `--jobs 4` 钳到卡尺串行面时，`summary.perf`
        携带计划授予值与预算原因——granted==1、clamped 真、reason ∈
        预算词表，jobs==1、requested_jobs==4、caliper_serial 具名同面
        成立。零位点替代真机腿（同一 wrapper 判别点）；真机串行面由
        integration 既有 granted==1 分支继续覆盖。"""
        import time as _time
        monkeypatch.setenv("GQT_MAP_SOURCE", "off")
        monkeypatch.setenv("GQT_AUTO_IMPORT", "0")

        def _tight_snapshot():
            return {"sampled_at": _time.time(), "mem_total_mib": 16384,
                    "mem_available_mib": 12000,
                    "mem_available_source": "memavailable",
                    "cgroup_mem_max_mib": None, "cgroup_headroom_mib": None,
                    "load1": 0.0, "load5": 0.0, "cores": 16}

        monkeypatch.setattr(perf, "sample_snapshot", _tight_snapshot)
        perf.reset_snapshot_cache()
        exc, result = None, None
        try:
            result = _dirty_abort_run(tmp_path, monkeypatch)
        except Exception as e:  # noqa: BLE001 — 逃逸的预算异常即被钉断言
            exc = e
        assert exc is None, f"预算异常逃逸（结果丢失）: {exc!r}"
        s = result["summary"]
        assert s["jobs"] == 1, s
        assert s.get("requested_jobs") == 4, s
        assert s.get("jobs_limit_reason") == "caliper_serial", s
        perf_block = s.get("perf")
        assert isinstance(perf_block, dict) and perf_block.get("plan"), \
            "钳到卡尺串行时 summary.perf 必须携带计划披露"
        eff = perf_block["plan"]["effective"]
        assert eff.get("granted") == 1, eff
        assert eff.get("clamped") is True, eff
        assert eff.get("reason") in ("memory_budget", "load_budget"), eff


# ------------------------------------------- SEE-1811 CR1 MEDIUM-2/MEDIUM-3

class TestSee1811Cr1DryrunRequestWidth:
    """CR1 MEDIUM-2（§SPEC-011）：默认 `jobs=None` 时 dry-run `summary.perf`
    的请求/钳制口径必须与非 dry-run 入口计划同源同值——不虚增 requested、
    不虚报 clamped、不把 CPU 维误标 memory_budget；显式大 `--jobs` 仍如实
    clamped 并给对原因码。"""

    def _fixed_snapshot(self):
        import time as _time
        return {"sampled_at": _time.time(), "mem_total_mib": 262144,
                "mem_available_mib": 240000,
                "mem_available_source": "memavailable",
                "cgroup_mem_max_mib": None, "cgroup_headroom_mib": None,
                "load1": 0.0, "load5": 0.0, "cores": 16}

    def _entry_plan_effective(self, tmp_path, monkeypatch):
        monkeypatch.setattr(perf, "sample_snapshot", self._fixed_snapshot)
        perf.reset_snapshot_cache()
        proj, files = _two_site_project(tmp_path)
        gated = perf.cli_entry_gate(build_parser().parse_args(
            ["mutation", str(files), "--project-root", proj]))
        assert gated is None, gated
        try:
            plan = perf.entry_plan()
            assert plan is not None and plan["entry"] == "mutation", plan
            return dict(plan.get("effective") or {})
        finally:
            perf.release_entry_plan()

    def test_dryrun_default_jobs_none_matches_entry_plan(
            self, tmp_path, monkeypatch, dry_stub):
        eff_entry = self._entry_plan_effective(tmp_path, monkeypatch)
        assert eff_entry.get("clamped") is False, eff_entry
        proj, files = _two_site_project(tmp_path)
        d = executor.run_mutation_files(
            [files], proj, budget=50, timeout_s=60, dry_run=True)
        s = d["results"][0]["summary"]
        eff_dry = ((s.get("perf") or {}).get("plan") or {}).get("effective") \
            or {}
        for key in ("granted", "requested", "clamped", "reason"):
            assert eff_dry.get(key) == eff_entry.get(key), \
                (key, eff_dry, eff_entry)
        assert eff_dry.get("clamped") is False, eff_dry

    def test_dryrun_explicit_large_jobs_clamps_with_cpu_reason(
            self, tmp_path, monkeypatch, dry_stub):
        monkeypatch.setattr(perf, "sample_snapshot", self._fixed_snapshot)
        perf.reset_snapshot_cache()
        proj, files = _two_site_project(tmp_path)
        d = executor.run_mutation_files(
            [files], proj, budget=50, timeout_s=60, dry_run=True, jobs=64)
        s = d["results"][0]["summary"]
        eff = ((s.get("perf") or {}).get("plan") or {}).get("effective") or {}
        assert eff.get("granted") == 6, eff
        assert eff.get("requested") == 64, eff
        assert eff.get("clamped") is True, eff
        assert eff.get("reason") == "load_budget", eff


class TestSee1811Cr1SummaryPerf:
    """CR1 MEDIUM-3（§SPEC-020/实施计划 §4.8）：入口门已持计划的命令把
    `summary.perf`（gqt-perf-plan/1，含 plan 与 actual）投影进 stdout
    信封——cli_envelope._emit 统一投影，嵌套 hold 仅 _depth 计数，零新
    ask/租约。diagnose 全链需真引擎腿，此处以同 tool 信封形态钉投影机
    制，全链归 QA 真机复验。measure coverage / measure risk 不在入口门
    预扣（无 entry plan，_emit 投影不触发）；其地图续新的计划披露落在
    map_contract.refresh 的 outcome["perf"]，由两命令各自投影为顶层
    summary.perf——见本文件 TestSee1811Cr1bCoverageRiskPerf 用例。"""

    @staticmethod
    def _gate(argv):
        gated = perf.cli_entry_gate(build_parser().parse_args(argv))
        assert gated is None, gated
        plan = perf.entry_plan()
        assert plan is not None, "门未登记入口计划"
        return plan

    @staticmethod
    def _assert_perf_block(doc, entry):
        block = (doc.get("summary") or {}).get("perf")
        assert isinstance(block, dict), doc
        assert block.get("schema") == "gqt-perf-plan/1", block
        assert set(block) == {"schema", "plan", "actual"}, sorted(block)
        assert block["plan"].get("entry") == entry, block["plan"]
        return block

    def test_static_complexity_summary_perf(self, tmp_path, monkeypatch,
                                            capsys):
        proj, files = _two_site_project(tmp_path)
        argv = ["measure", "complexity", str(files)]
        self._gate(argv)
        try:
            args = build_parser().parse_args(argv)
            rc = cli_mod.cmd_measure_complexity(args)
            out = capsys.readouterr()
        finally:
            perf.release_entry_plan()
        assert rc == 0, out.err[-500:]
        doc = json.loads(out.out)
        assert doc.get("ok") is True, doc
        self._assert_perf_block(doc, "static")

    def test_parity_summary_perf(self, tmp_path, monkeypatch, capsys):
        gd = tmp_path / "a.gd"
        gd.write_text("extends Node\nfunc f(a):\n\tif a:\n\t\treturn 1\n"
                      "\treturn 2\n", encoding="utf-8")
        argv = ["measure", "parity", str(gd), "--project-root",
                str(tmp_path), "--registry-out",
                str(tmp_path / "parity-snap.json"), "--report",
                str(tmp_path / "parity-report.json")]
        self._gate(argv)
        try:
            args = build_parser().parse_args(argv)
            rc = cli_mod.cmd_measure_parity(args)
            out = capsys.readouterr()
        finally:
            perf.release_entry_plan()
        assert rc == 0, out.err[-500:]
        doc = json.loads(out.out)
        assert doc.get("ok") is True, doc
        self._assert_perf_block(doc, "parity")

    def test_gherkin_compile_summary_perf(self, tmp_path, monkeypatch,
                                          capsys):
        proj = tmp_path / "proj"
        (proj / "addons" / "gqt_gherkin" / "features").mkdir(parents=True)
        (proj / "project.godot").write_text("config_version=5\n",
                                            encoding="utf-8")
        (proj / ".gqt-scope.json").write_text(json.dumps(
            {"production": {"include": [
                {"kind": "file", "value": "calc.gd"}]}}), encoding="utf-8")
        feature = proj / "addons" / "gqt_gherkin" / "features" / "smoke.feature"
        feature.write_text("Feature: smoke\n\n  Scenario: s\n"
                           "    Given a project\n", encoding="utf-8")
        from gherkin_fixtures import ensure_addon_metadata
        ensure_addon_metadata(proj)
        argv = ["gherkin", "compile", str(feature), "--project-root",
                str(proj)]
        self._gate(argv)
        try:
            args = build_parser().parse_args(argv)
            rc = cli_mod.cmd_gherkin(args)
            out = capsys.readouterr()
        finally:
            perf.release_entry_plan()
        assert rc == 0, (out.err[-500:], out.out[-500:])
        doc = json.loads(out.out)
        assert doc.get("ok") is True, doc
        self._assert_perf_block(doc, "static")

    def test_diagnose_entry_summary_perf(self, tmp_path, monkeypatch,
                                         capsys):
        """diagnose 类（非真机）：真实 diagnose 入口门（measure_diagnose
        请求形状）登记后，ok 信封投影出该入口计划的 disclosure。cmd 全链
        需真引擎腿（归 QA 真机复验）；此处经公开入口（门 + 廉价处理函数
        + cli_envelope 唯一 stdout 出口）钉 diagnose 入口披露投影。"""
        proj, files = _two_site_project(tmp_path)
        self._gate(["measure", "diagnose", "/p", "--project-root", "/p",
                    "--recipe", "/p/recipe.json", "--features", "f1",
                    "--out", str(tmp_path / "diagnose-out.json")])
        try:
            args = build_parser().parse_args(
                ["measure", "complexity", str(files)])
            rc = cli_mod.cmd_measure_complexity(args)
            out = capsys.readouterr()
        finally:
            perf.release_entry_plan()
        assert rc == 0, out.err[-500:]
        doc = json.loads(out.out)
        assert doc.get("ok") is True, doc
        self._assert_perf_block(doc, "measure_diagnose")


class TestSee1811Cr1bCoverageRiskPerf:
    """CR1b R1（§SPEC-020/实施计划 §4.8）：`measure coverage` /
    `measure risk` 不在入口门预扣（`_cli_entry_request` 无分支 → 无
    entry plan，`cli_envelope._emit` 投影不触发）；其地图续新的计划披露
    （`map_contract.refresh` 的 `outcome["perf"] = h.disclosure()`）由
    两命令各自纯 dict 投影为顶层 `summary.perf`——发生续新 → 在场且
    合法；`already_fresh` / 无 perf outcome → 不加键；信封已有 perf 不
    覆盖；不为披露再 ask/持租约。"""

    @staticmethod
    def _block():
        return perf.disclosure_block(perf.ask({
            "entry": "map_update",
            "units": {"gut_shard": 2, "gherkin_shard": 2},
            "requested_jobs": 2, "timeout_s": 60, "preview": True,
            "project_root": "/p"}))

    @staticmethod
    def _assert_block(doc, block):
        got = (doc.get("summary") or {}).get("perf")
        assert isinstance(got, dict), doc
        assert got.get("schema") == "gqt-perf-plan/1", got
        assert set(got) == {"schema", "plan", "actual"}, sorted(got)
        assert got == block

    @staticmethod
    def _coverage_project(tmp_path):
        proj = tmp_path / "proj"
        (proj / "addons" / "gut").mkdir(parents=True)
        (proj / "addons" / "gut" / "gut_cmdln.gd").write_text("# stub",
                                                              encoding="utf-8")
        gd = proj / "calc.gd"
        gd.write_text("extends Node\nfunc add(a, b):\n\treturn a + b\n",
                      encoding="utf-8")
        return proj, gd

    def test_coverage_renewal_summary_perf(self, tmp_path, monkeypatch,
                                           capsys):
        from godot_qa_toolkit.attrmap import map_contract
        from godot_qa_toolkit.coverage import runner as coverage_runner
        proj, gd = self._coverage_project(tmp_path)
        block = self._block()
        seen = []

        def _fake_refresh(root, files, timeout_s=None):
            seen.append((str(root), list(files)))
            # §SPEC-023 新驱动：续新核心经 perf 登记单点投影（原驱动为
            # 处理器闭包捕获 outcome["perf"] 手工拼 summary——已删除）。
            perf.note_command_perf_block(block)
            return {"perf": block, "fresh": True}

        def _fake_coverage(file_path, project_root, min_percent=80.0,
                           timeout_s=None, tests_glob=None,
                           evidence_out=None, prepare_fn=None):
            prepare_fn(str(project_root), [str(file_path)],
                       timeout_s=timeout_s or 600)
            return {"tool": "measure.coverage", "ok": True,
                    "summary": {"file": str(file_path), "percent": 100.0},
                    "failures": []}

        monkeypatch.setattr(map_contract, "refresh", _fake_refresh)
        monkeypatch.setattr(coverage_runner, "run_coverage", _fake_coverage)
        monkeypatch.setenv("GQT_AUTO_IMPORT", "0")
        args = build_parser().parse_args(
            ["measure", "coverage", str(gd), "--project-root", str(proj)])
        rc = cli_mod.cmd_measure_coverage(args)
        out = capsys.readouterr()
        assert rc == 0, out.err[-500:]
        doc = json.loads(out.out)
        assert doc.get("ok") is True, doc
        assert seen, "fake run_coverage 应经 prepare_fn 触发续新"
        self._assert_block(doc, block)

    def test_coverage_already_fresh_no_perf(self, tmp_path, monkeypatch,
                                            capsys):
        from godot_qa_toolkit.coverage import runner as coverage_runner
        proj, gd = self._coverage_project(tmp_path)

        def _fake_coverage(file_path, project_root, min_percent=80.0,
                           timeout_s=None, tests_glob=None,
                           evidence_out=None, prepare_fn=None):
            return {"tool": "measure.coverage", "ok": True,
                    "summary": {"file": str(file_path), "percent": 100.0},
                    "failures": []}

        monkeypatch.setattr(coverage_runner, "run_coverage", _fake_coverage)
        monkeypatch.setenv("GQT_AUTO_IMPORT", "0")
        args = build_parser().parse_args(
            ["measure", "coverage", str(gd), "--project-root", str(proj)])
        rc = cli_mod.cmd_measure_coverage(args)
        out = capsys.readouterr()
        assert rc == 0, out.err[-500:]
        doc = json.loads(out.out)
        assert doc.get("ok") is True, doc
        assert "perf" not in (doc.get("summary") or {}), doc

    @staticmethod
    def _run_risk(tmp_path, monkeypatch, capsys, outcomes):
        from godot_qa_toolkit.attrmap import map_disclosure
        from godot_qa_toolkit.risk import shadow as shadow_mod
        monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
        root = tmp_path / "proj"
        (root / "src").mkdir(parents=True)
        (root / "tests" / "unit").mkdir(parents=True)
        (root / "src" / "a.gd").write_text("extends RefCounted\n",
                                           encoding="utf-8")
        (root / ".gqt-scope.json").write_text(json.dumps(
            {"production": {"include": [{"kind": "dir", "value": "src"}]}}),
            encoding="utf-8")

        def _fake_warm(project_root, files, timeout_s=None,
                       outcome_sink=None, **k):
            for _o in outcomes:
                # §SPEC-023 新驱动：续新核心经 perf 登记单点投影（原驱动
                # 为 outcome_sink 透传 + 处理器投影——已删除）。
                if isinstance(_o, dict) and _o.get("perf"):
                    perf.note_command_perf_block(_o["perf"])

        def _fake_shadow(**k):
            return {"ranking": {"top": []}, "records": [],
                    "unknown": {"share": 0.0},
                    "confidence": {"sample_files": 1, "negative_files": 0},
                    "negatives": [], "files": []}

        monkeypatch.setattr(map_disclosure, "warm_map_if_enabled",
                            _fake_warm)
        monkeypatch.setattr(shadow_mod, "run_shadow_from_paths",
                            _fake_shadow)
        rc = cli_mod.main(["measure", "risk", "src/a.gd",
                           "--project-root", str(root),
                           "--report", str(tmp_path / "risk-report.json")])
        out = capsys.readouterr()
        return rc, out

    def test_risk_renewal_summary_perf(self, tmp_path, monkeypatch,
                                       capsys):
        block = self._block()
        rc, out = self._run_risk(tmp_path, monkeypatch, capsys,
                                 [{"perf": block, "fresh": True}])
        assert rc == 0, out.err[-500:]
        doc = json.loads(out.out)
        assert doc.get("ok") is True, doc
        self._assert_block(doc, block)

    def test_risk_already_fresh_no_perf(self, tmp_path, monkeypatch,
                                        capsys):
        rc, out = self._run_risk(
            tmp_path, monkeypatch, capsys,
            [{"fresh": True, "already_fresh": True, "parallelism": {}}])
        assert rc == 0, out.err[-500:]
        doc = json.loads(out.out)
        assert doc.get("ok") is True, doc
        assert "perf" not in (doc.get("summary") or {}), doc


class TestSee1811Spec23GherkinCoreBudget:
    """§SPEC-023：gherkin 核心入口（run_suite / run_mutate /
    run_gherkin_probe）库直调受预算约束——预算不可用具名失败；外层窗口
    内复用入口计划、不新增租约（§SPEC-020「库调用时资源获取点同样生
    效」；命令处理器零 perf 代码的收敛前提）。"""

    def test_run_suite_budget_unavailable_named(self, tmp_path, monkeypatch):
        from godot_qa_toolkit.gutexec import perf
        from godot_qa_toolkit.gherkin.run import run_suite
        blocker = tmp_path / "blocker"
        blocker.write_text("not a dir", encoding="utf-8")
        monkeypatch.setenv("GQT_PERF_BUDGET_DIR", str(blocker / "perf"))
        monkeypatch.setenv("GQT_AUTO_IMPORT", "0")
        with pytest.raises(perf.BudgetUnavailableError):
            run_suite(str(tmp_path), "k", timeout_s=60)

    def test_run_mutate_budget_unavailable_named(self, tmp_path, monkeypatch):
        from godot_qa_toolkit.gutexec import perf
        from godot_qa_toolkit.gherkin.mutate_runner import run_mutate
        blocker = tmp_path / "blocker"
        blocker.write_text("not a dir", encoding="utf-8")
        monkeypatch.setenv("GQT_PERF_BUDGET_DIR", str(blocker / "perf"))
        monkeypatch.setenv("GQT_AUTO_IMPORT", "0")
        with pytest.raises(perf.BudgetUnavailableError):
            run_mutate(str(tmp_path), "k", timeout_s=60)

    def test_probe_budget_unavailable_named(self, tmp_path, monkeypatch):
        """probe：入口租约下沉后预算不可用 → 具名 BudgetUnavailableError
        （可选补额槽的软让路在入口租约之后，不再先于预算门）。"""
        from godot_qa_toolkit.gutexec import perf
        from godot_qa_toolkit.gherkin.suite import run_gherkin_probe
        blocker = tmp_path / "blocker"
        blocker.write_text("not a dir", encoding="utf-8")
        monkeypatch.setenv("GQT_PERF_BUDGET_DIR", str(blocker / "perf"))
        monkeypatch.setenv("GQT_AUTO_IMPORT", "0")
        with pytest.raises(perf.BudgetUnavailableError):
            run_gherkin_probe(str(tmp_path), ["k"], timeout_s=60)

    def test_window_reuse_no_new_lease(self, tmp_path, monkeypatch):
        """外层窗口内调用核心入口：复用窗口计划、零新增 ask（守卫钉）。"""
        from godot_qa_toolkit.gutexec import perf
        from godot_qa_toolkit.gherkin.run import (
            GherkinRunError, run_suite)
        monkeypatch.setenv("GQT_AUTO_IMPORT", "0")
        asks = []
        real_ask = perf.ask

        def _spy(req, **kw):
            asks.append(bool((req or {}).get("preview")))
            return real_ask(req, **kw)

        monkeypatch.setattr(perf, "ask", _spy)
        plan = perf.ask({"entry": "gherkin_run", "units": {"engine": 1},
                         "requested_jobs": 1, "timeout_s": 60,
                         "preview": True, "project_root": str(tmp_path)})
        with perf.hold(plan):
            with pytest.raises(GherkinRunError):
                run_suite(str(tmp_path), "k", timeout_s=60)
        assert [a for a in asks if not a] == [], asks
