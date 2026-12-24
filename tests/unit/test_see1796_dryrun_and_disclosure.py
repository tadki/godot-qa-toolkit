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
