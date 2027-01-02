"""SEE-1825 D-013 返工 §SPEC-045：无默认时限、进展挂死守卫与断点续跑。

覆盖：公开入口默认无腿超时/总预算上限（显式传入才生效且如实汇报 limits）；
进展感知 `progress_spawn` 不误伤长时输出任务、静默挂死具名抛错不重试；
中断重启续跑跳过已完成批次、环境/选测指纹变化不沿用旧进度、含 `not_run`
的失败批次不算完成；多臂命名空间隔离与「只认启动前进度快照」。零真机零私引。
"""

from __future__ import annotations

import inspect
import json
from pathlib import Path
import sys
import time

import pytest

from godot_qa_toolkit.attrmap import ledger_cycle as lcyc
from godot_qa_toolkit.attrmap import ledger_entry as le
from godot_qa_toolkit.attrmap import ledger_writeback as lwb
from godot_qa_toolkit.gutexec.types import RunResult
from godot_qa_toolkit.map_errors import MapContractError
from godot_qa_toolkit.measurement.renew_runtime import (
    HangStallError, RenewCheckpoint, progress_spawn)
from godot_qa_toolkit.runplan import (
    DataNeeds, RunAdapters, RunKind, RunOptions, RunSpec, execute_run)

from tests.support import ledger_seed as seed


def _proj(tmp_path):
    proj = seed.make_project(tmp_path, features=(), files={
        "prod.gd": seed.node_src(),
        "tests/unit/test_a.gd": seed.gut_src(["test_a"], preloads=["prod.gd"])})
    root = str(proj)
    seed.seed_ledger(proj, [seed.make_rec(
        root, "res://tests/unit/test_a.gd::test_a", "res://tests/unit/test_a.gd",
        {"prod.gd": [2]})])
    return root


class _GreenRunner:
    def __init__(self):
        self.timeout_seen = []
        self.gh_timeout_seen = []

    def measure_gut_instrumented(self, project_root, instrument_rels,
                                 script_names, timeout_s, **kw):
        self.timeout_seen.append(timeout_s)
        return {"probe_measured": True, "test_to_lines": {}, "verdicts": {},
                "executed_scripts": [str(s) for s in script_names],
                "not_run": [], "parallelism": kw.get("workers") or 4}

    def measure_gut_uninstrumented(self, *a, **kw):
        return {"test_to_lines": {}, "verdicts": {}, "executed_scripts": [],
                "not_run": [], "parallelism": 1}

    def measure_gherkin(self, project_root, feature_keys, instrument_rels,
                        timeout_s, **kw):
        self.gh_timeout_seen.append(timeout_s)
        return {"test_to_lines": {}, "feature_keys": list(feature_keys),
                "feature_rels": {}, "not_run": [], "parallelism": 2}


def test_public_defaults_no_timeout_or_budget(tmp_path, monkeypatch):
    params = inspect.signature(le.refresh_ledger).parameters
    assert params["timeout_s"].default is None, "refresh_ledger 默认 timeout_s 必须为 None（无默认上限）"
    assert params["renew_budget_s"].default is None
    seen = {}
    sentinel = {"fresh": True}
    monkeypatch.setattr(lcyc, "refresh_cycle",
                        lambda *a, **kw: seen.update({"args": a}, **kw) or sentinel)
    assert le.refresh_ledger("/tmp/nonexistent") is sentinel
    assert seen["args"][2] is None, "timeout_s 位置参数默认转发 None"
    seen.clear()
    le.refresh_ledger("/tmp/nonexistent", timeout_s=45, renew_budget_s=90)
    assert seen["args"][2] == 45 and seen["renew_budget_s"] == 90


def test_limits_reported_disabled_by_default_and_enabled_explicit(tmp_path):
    root = _proj(tmp_path)
    sel = {"scripts": ["res://tests/unit/test_a.gd"], "instrument_targets": ["prod.gd"]}
    r1 = _GreenRunner()
    out1 = lcyc.refresh_cycle(root, files=["prod.gd"], selection=sel, runner=r1)
    lim1 = out1["executor"]["limits"]
    assert lim1["timeout_enabled"] is False and lim1["budget_enabled"] is False
    assert r1.timeout_seen == [None], "未显式传 timeout_s 时不得给腿传默认墙钟超时"

    r2 = _GreenRunner()
    out2 = lcyc.refresh_cycle(root, files=["prod.gd"], timeout_s=60,
                              renew_budget_s=120, selection=sel, runner=r2)
    lim2 = out2["executor"]["limits"]
    assert lim2["timeout_enabled"] is True and lim2["timeout_s"] == 60
    assert lim2["budget_enabled"] is True and lim2["renew_budget_s"] == 120
    assert r2.timeout_seen == [60], "显式 timeout_s 必须真实传给腿"


def test_progress_spawn_progressing_long_child_not_killed():
    code = ("import sys, time\n"
            "for _ in range(8):\n"
            "    sys.stdout.write('.'); sys.stdout.flush(); time.sleep(0.08)\n")
    # 总耗时 ~0.64s 远超 stall_s=0.2，但每次输出间隔 0.08s < 0.2 → 不误杀；
    # 故意在 kwargs 里传 timeout=0.05 以证明墙钟 timeout kwarg 被忽略。
    spawn = progress_spawn(0.2)
    r = spawn([sys.executable, "-c", code], capture_output=True, text=True,
              timeout=0.05)
    assert r.returncode == 0 and r.stdout == "." * 8


def test_progress_spawn_silent_hang_raises_named_fast():
    t0 = time.monotonic()
    with pytest.raises(HangStallError) as ei:
        progress_spawn(0.25)([sys.executable, "-c", "import time; time.sleep(10)"],
                             capture_output=True, text=True, timeout=5)
    elapsed = time.monotonic() - t0
    assert elapsed < 3.0, f"静默挂死必须在 stall 窗口内具名退出（实测 {elapsed:.2f}s）"
    assert ei.value.silent_s >= 0.2


def test_hang_stall_propagates_named_without_writeback(tmp_path, monkeypatch):
    root = _proj(tmp_path)
    called = {"wb": 0}
    monkeypatch.setattr(lwb, "ingest_probe_facts",
                        lambda *a, **kw: called.__setitem__("wb", called["wb"] + 1))

    class _StallRunner(_GreenRunner):
        def measure_gut_instrumented(self, *a, **kw):
            raise HangStallError("stall in test", silent_s=1.0, argv=["godot"])

    sel = {"scripts": ["res://tests/unit/test_a.gd"], "instrument_targets": ["prod.gd"]}
    with pytest.raises(HangStallError):
        lcyc.refresh_cycle(root, files=["prod.gd"], selection=sel,
                           runner=_StallRunner())
    assert called["wb"] == 0, "挂死具名退出不得写回账本"


class _FakeDomainAdapter:
    """runplan probe_sink 域适配器（内存态模拟每腿产出；用于断点确定性单测）。"""

    def __init__(self, fail_on=()):
        self.ran_units: list = []
        self.store: dict = {}
        self.fail_on = set(fail_on)

    def prepare_wave(self, request, plan):
        return {}

    def run_leg(self, request, leg, wave, timeout_s):
        units = [str(u) for u in leg.units]
        self.ran_units.extend(units)
        if any(u in self.fail_on for u in units):
            raise RuntimeError("injected fault for unit: " + ",".join(self.fail_on))
        for u in units:
            self.store[u] = f"result-of-{u}"
        return RunResult(status="passed", rc=0, tail="", stdout="ok",
                         executed_scripts=units)

    def collect_wave(self, request, wave, results):
        return {"domain_evidence": {"store": dict(self.store)}, "verdicts": {}}

    def dump_leg_state(self, leg):
        return {"store": {u: self.store[u] for u in leg.units if u in self.store}}

    def load_leg_state(self, leg, state):
        self.store.update(dict(state.get("store") or {}))


def _exec_with_ckpt(units, ckpt, adapter):
    spec = RunSpec(kind=RunKind.GUT_PROBE, units=tuple(units),
                   data_needs=DataNeeds(probe_mode="attr"),
                   project_root="/tmp")
    opts = RunOptions(channel="cold", num_batches=len(units), parallelism=2)
    return execute_run(spec, opts, timeout_s=30, project_root="/tmp",
                       adapters=RunAdapters(probe_sink=adapter),
                       leg_checkpoint=ckpt)


def test_resume_skips_completed_batches_when_fingerprint_unchanged(tmp_path):
    ckpt_path = tmp_path / "progress.json"
    ck1 = RenewCheckpoint(ckpt_path, fingerprint="fpA", run_uuid="r1")
    a1 = _FakeDomainAdapter()
    _exec_with_ckpt(["u1", "u2"], ck1, a1)
    assert set(a1.ran_units) == {"u1", "u2"}

    # 第二轮：前两个批次（unit 集 {u1}、{u2}）已在上轮断点里；只应补 u3、u4
    ck2 = RenewCheckpoint(ckpt_path, fingerprint="fpA", run_uuid="r2")
    assert ck2.reused is True
    a2 = _FakeDomainAdapter()
    obs = _exec_with_ckpt(["u1", "u2", "u3", "u4"], ck2, a2)
    assert set(a2.ran_units) == {"u3", "u4"}, \
        f"已完成批次被重跑了（重跑了 {sorted(a2.ran_units)}，应只跑 u3/u4）"
    assert obs.domain_evidence["store"]["u1"] == "result-of-u1"
    assert obs.domain_evidence["store"]["u4"] == "result-of-u4"


def test_resume_discards_old_progress_when_fingerprint_changes(tmp_path):
    ckpt_path = tmp_path / "progress.json"
    ck1 = RenewCheckpoint(ckpt_path, fingerprint="fpA", run_uuid="r1")
    _exec_with_ckpt(["u1", "u2"], ck1, _FakeDomainAdapter())
    # 环境/选测指纹变了 → 不得沿用 u1/u2 旧进度
    ck2 = RenewCheckpoint(ckpt_path, fingerprint="fpB", run_uuid="r2")
    assert ck2.reused is False and ck2.prior_done == {}
    a2 = _FakeDomainAdapter()
    _exec_with_ckpt(["u1", "u2", "u3", "u4"], ck2, a2)
    assert set(a2.ran_units) == {"u1", "u2", "u3", "u4"}


def test_resume_does_not_restore_batches_with_not_run(tmp_path):
    ckpt_path = tmp_path / "progress.json"
    ck1 = RenewCheckpoint(ckpt_path, fingerprint="fpA", run_uuid="r1")
    _exec_with_ckpt(["u1", "u2"], ck1, _FakeDomainAdapter())
    # 篡改断点文件：把一个已完成批次的 not_run 置为非空（模拟损坏/失败记录混入）
    doc = json.loads(ckpt_path.read_text(encoding="utf-8"))
    first_key = sorted(doc["done"])[0]
    doc["done"][first_key]["repaired"]["not_run"] = [{"unit": "u1", "reason": "timeout"}]
    ckpt_path.write_text(json.dumps(doc), encoding="utf-8")
    ck2 = RenewCheckpoint(ckpt_path, fingerprint="fpA", run_uuid="r2")
    a2 = _FakeDomainAdapter()
    _exec_with_ckpt(["u1", "u2"], ck2, a2)
    # 含 not_run 的那一批必须重跑；另一批仍从断点恢复不重跑
    assert len(a2.ran_units) == 1 and a2.ran_units[0] in ("u1", "u2")


def test_checkpoint_namespaced_and_prior_snapshot_semantics(tmp_path):
    p = tmp_path / "c.json"
    ck = RenewCheckpoint(p, fingerprint="fp", run_uuid="r1")
    g, h = ck.namespaced("gut"), ck.namespaced("gh")
    g.mark_done("leg-0001", {"v": 1})
    # 本轮刚写入的不得被 get_done 当「上轮已完成」返回
    assert g.get_done("leg-0001") is None
    ck_next = RenewCheckpoint(p, fingerprint="fp", run_uuid="r2")
    assert ck_next.namespaced("gut").get_done("leg-0001") == {"v": 1}
    assert ck_next.namespaced("gh").get_done("leg-0001") is None


def test_measure_child_peak_rss_and_machine_snapshot_real_child():
    from godot_qa_toolkit.measurement import renew_runtime as rr

    m = rr.measure_child_peak_rss_mib(
        [sys.executable, "-c",
         "import time\nx = bytearray(8 * 1024 * 1024)\ntime.sleep(0.3)\n"],
        timeout_s=10)
    assert m["rc"] == 0 and m["rss_mib"] > 0 and m["wall_s"] >= 0
    snap = rr.measure_machine_snapshot()
    assert snap["cpu_count"] >= 1 and snap["load1"] >= 0.0
    assert snap["sources"]["load1"] and snap["sources"]["cpu_count"]


def test_checkpoint_clear_keeps_resume_snapshot_for_outcome_report(tmp_path):
    """断点清理（clear 删持久文件）后，本轮汇报用的 prior_done/reused 快照保留——
    闭环 clear() 在 outcome 组装前调用，清掉快照会把 completed_legs_restored 误报成 0。"""
    from godot_qa_toolkit.measurement.renew_runtime import RenewCheckpoint

    p = tmp_path / "renew-progress.json"
    first = RenewCheckpoint(p, fingerprint="fp-x", run_uuid="u1", enabled=True)
    first.mark_done("gut:leg1", {"ok": True})
    second = RenewCheckpoint(p, fingerprint="fp-x", run_uuid="u2", enabled=True)
    assert second.reused is True and len(second.prior_done) == 1
    second.clear()
    assert not p.exists(), "clear 必须删除断点文件"
    assert second.prior_done.get("gut:leg1") == {"ok": True} and second.reused is True


def test_harvest_dirs_and_checkpoint_cleaned_after_successful_commit(tmp_path):
    """§SPEC-049：成功提交后 .qa-cache/runplan-harvest 历次收割目录清空、断点文件删除。"""
    root = _proj(tmp_path)
    base = Path(root) / ".qa-cache" / "runplan-harvest"
    for tag in ("run_old1", "run_old2"):
        d = base / tag
        d.mkdir(parents=True)
        (d / "leg.csv_reads.jsonl").write_text("{}\n", encoding="utf-8")
    sel = {"scripts": ["res://tests/unit/test_a.gd"], "instrument_targets": ["prod.gd"]}
    out = lcyc.refresh_cycle(root, files=["prod.gd"], timeout_s=60,
                             selection=sel, runner=_GreenRunner())
    assert "executor" in out
    leftovers = sorted(p.name for p in base.iterdir()) if base.is_dir() else []
    assert leftovers == [], f"成功提交后历次收割目录应清空，仍有: {leftovers}"
    ckpt_p = Path(root) / ".qa-cache" / "ledger-v1" / "renew-progress.json"
    assert not ckpt_p.exists(), "成功提交后断点文件应删除"
