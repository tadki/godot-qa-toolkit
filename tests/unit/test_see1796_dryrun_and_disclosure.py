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
        preview = perf.ask({"entry": "mutation",
                            "units": {"pool_worker": perf_gate_jobs(d, 4)},
                            "timeout_s": 60, "preview": True,
                            "project_root": proj})
        assert preview["effective"]["granted"] == granted_dry


def perf_gate_jobs(d, jobs):
    """dry-run 用的目标值（同 effective_jobs 口径）。"""
    return executor.effective_jobs(jobs)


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
