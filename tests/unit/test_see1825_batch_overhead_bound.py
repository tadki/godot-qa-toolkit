"""§SPEC-057 续新分批判别测试：总开销有界、可摊薄、拟合良态、辅助失败只告警。

纯函数覆盖（Spec 机器命令要求）：
- ①批大小没有与总量无关的上限：并发宽/冷启动/单位成本不变时总量放大十倍批大小严格变大；
- ②启动开销预算：`(波数−1)×冷启动 ≤ max(一次冷启动, 理想工作时间的一成)`；
- ③一次中断最多损失份额 `loss_share` 与预算是否夹紧 `bound_binding` 进推导结果；
- ④拟合只在「两组批大小相差 ≥2 倍、每组 ≥2 样本」时记录，只差 1 的批大小被拒收；
- ⑥提交成功后辅助落盘/清理失败只进告警字段，不把已提交续新报成失败、不静默。
「去掉上限即红」对照：`wave_budget=False` 时②在中等规模被打破（测试 4）。
政策取值（一成等）一律标注待 B06e 校准（⑦）。断点文件提交后只清一次。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from godot_qa_toolkit.attrmap import ledger_cycle as lcyc
from godot_qa_toolkit.measurement import renew_exec
from godot_qa_toolkit.runplan import budget

from tests.support import ledger_seed as seed

_C = 1.3229
_U = 0.004163
_W = 2
_UC = {"gut_unit_s": _U, "gut_startup_s": _C,
       "gut_cost_source": "measured OLS fit of persisted leg walls/sizes"}


def _b(n, wave_budget=True, uc=None):
    b, bs, src, der = budget.derive_renew_batches(n, _W, uc or _UC, "gut",
                                                  wave_budget=wave_budget)
    return b, bs, src, der


def _alpha() -> float:
    return float(_b(4800)[3]["policy_overhead_share"])


def test_batch_size_strictly_increases_at_10x():
    ladder = [48, 480, 4800, 48000, 480000]
    sizes = [_b(n)[1] for n in ladder]
    assert sizes == sorted(set(sizes)), sizes
    for lo, hi in zip(ladder, ladder[1:]):
        assert _b(hi)[1] > _b(lo)[1], (lo, hi)


def test_no_one_unit_per_batch_degeneration():
    b, bs, _s, der = _b(10000)
    assert 1 < b < 10000 and bs >= 2 and der["waves"] >= 1


def test_startup_budget_inequality_holds():
    alpha = _alpha()
    for n in (48, 630, 5000, 20000, 200000, 2000000):
        b, _bs, _s, der = _b(n)
        waves = der["waves"]
        ideal = _U * n / _W
        assert (waves - 1) * _C <= max(_C, alpha * ideal) + 1e-9, (n, der)


def test_removing_wave_budget_violates_budget_red():
    alpha = _alpha()
    n = 20000
    b_off, bs_off, _s, der_off = _b(n, wave_budget=False)
    waves = der_off["waves"]
    ideal = _U * n / _W
    assert (waves - 1) * _C > max(_C, alpha * ideal), "去掉上限后应当打破②才算有效对照"
    b_on, bs_on, _s2, der_on = _b(n, wave_budget=True)
    assert der_on["waves"] <= der_on["waves_max"]
    assert bs_on > bs_off


def test_loss_share_and_overhead_disclosed():
    # §SPEC-058④/§SPEC-068② 改钉：损失份额主键为最坏口径 min(w,b)*bs/n（封顶物理
    # 上界 1），单批份额另列；额外波次启动开销 (waves−1)*c 与②不等式同口径。
    b, bs, _s, der = _b(20000)
    assert der["loss_share"] == pytest.approx(round(min(20000, min(_W, b) * bs) / 20000, 6), abs=1e-6)
    assert der["loss_share_worst"] == der["loss_share"]
    assert der["loss_share_single_batch"] == pytest.approx(bs / 20000, abs=1e-6)
    assert der["loss_share_semantics"]
    assert der["waves"] == -(-b // _W)
    assert der["startup_overhead_s"] == pytest.approx(max(0, der["waves"] - 1) * _C, abs=1e-6)


def test_bound_binding_disclosed():
    assert _b(20000)[3]["bound_binding"] is True
    assert _b(48)[3]["bound_binding"] is False


def test_policy_values_calibrated_b06e():
    # §SPEC-057⑦ 原注明「待 B06e 校准的政策值」——B06e 按 §SPEC-058① 校准为 0.01
    der = _b(4800)[3]
    assert der["policy_overhead_share"] == 0.01
    assert "B06e" in der["policy_note"] and "calibrated" in der["policy_note"]


def test_deriv_sources_disclose_c_and_u():
    b, bs, src, der = _b(4800)
    assert f"gut_unit_s={_U}" in src and f"cold_start_s={_C}" in src
    assert der["cost_source"] == _UC["gut_cost_source"]


def test_first_run_estimate_source_disclosed():
    uc = {"gut_unit_s": _U, "gut_startup_s": _C,
          "gut_cost_source": "first-run estimate from measured bare-boot wall"}
    nb, nbs, src, der = _b(4800, uc=uc)
    assert der["cost_source"].startswith("first-run estimate")
    assert "first-run estimate" in src


def test_spec058_grid_four_properties():
    """§SPEC-058①～④ 更正判别（网格+反例）：①占比上限与 R≥1e4 ≤1%；②R≥1e6 最
    小批 ≥900c；③bs=1 仅在 n≤w 或 u≥c；④最坏份额与单批份额双披露。"""
    from godot_qa_toolkit.runplan.batch_policy import (
        batch_work_floor_ok, bs1_respects_boundary, overhead_bound_ok)

    for r in (0.5, 1.0, 2.0, 5.0, 10.0, 50.0, 200.0, 2000.0, 10000.0, 100000.0,
              1000000.0, 3000000.0):
        for w in (1, 2, 4, 8):
            u, c = 0.5, 2.0
            n = max(1, int(round(r * w * c / u)))
            uc = {"gut_unit_s": u, "gut_startup_s": c, "gut_cost_source": "measured OLS fit"}
            b, bs, _s, der = budget.derive_renew_batches(n, w, uc, "gut", wave_budget=True)
            ratio = der["ideal_work_s"] / c
            assert overhead_bound_ok(der, ratio_r=ratio), (r, w, der)
            assert batch_work_floor_ok(der, ratio_r=ratio, u=u, c=c), (r, w, der)
            assert bs1_respects_boundary(n, w, u, c, bs, der)
            assert der["loss_share_single_batch"] == round(bs / n, 6)


def test_fit_quality_rejects_single_group():
    ok, _reason = renew_exec.evaluate_fit_quality({12: [2.0, 2.1]})
    assert ok is False


def test_fit_quality_rejects_close_sizes():
    ok, reason = renew_exec.evaluate_fit_quality({12: [2.0, 2.1], 13: [2.2, 2.3]})
    assert ok is False and "too close" in reason


def test_fit_quality_accepts_2x_groups_with_two_samples_each():
    ok, reason = renew_exec.evaluate_fit_quality({12: [2.0, 2.1], 48: [3.0, 3.1]})
    assert ok is True and reason == "ok"


def test_update_measured_costs_rejects_close_sizes_and_keeps_prior(tmp_path):
    ledger_dir = tmp_path / ".qa-cache" / "ledger-v1"
    ledger_dir.mkdir(parents=True)
    prior = {"gut_unit_s": 0.004, "gut_startup_s": 1.3, "gut_fit_at": 111.0,
             "gut_size_sums": {"12": [5.0, 2], "13": [5.1, 2]}}
    (ledger_dir / "renew-unit-costs.json").write_text(
        json.dumps(prior), encoding="utf-8")
    fg = {"leg_walls": {"a": 2.62, "b": 2.64}, "leg_sizes": {"a": 12, "b": 13}}
    doc = renew_exec.update_measured_costs(ledger_dir, fg, {})
    assert doc["gut_unit_s"] == 0.004 and doc["gut_startup_s"] == 1.3
    assert doc["gut_fit_at"] == 111.0
    assert "too close" in doc.get("gut_fit_skipped_reason", "")


def test_update_measured_costs_fits_when_quality_ok(tmp_path):
    ledger_dir = tmp_path / ".qa-cache" / "ledger-v1"
    ledger_dir.mkdir(parents=True)
    fg = {"leg_walls": {"a": 1.5, "b": 1.6, "c": 3.5, "d": 3.6},
          "leg_sizes": {"a": 12, "b": 12, "c": 48, "d": 48}}  # pin: implementation-behavior: leg_sizes 分批腿规模分布小批 12 大批 48 条
    doc = renew_exec.update_measured_costs(ledger_dir, fg, {})
    assert doc["gut_unit_s"] > 0 and doc["gut_startup_s"] > 0
    assert doc.get("gut_fit_at") and "gut_fit_skipped_reason" not in doc


def test_post_commit_aux_failure_collected_as_warning(tmp_path, monkeypatch):
    root = _proj(tmp_path)
    sel = {"scripts": ["res://tests/unit/test_a.gd"],
           "instrument_targets": ["prod.gd"]}

    def _boom(_root):
        raise OSError("cleanup probe failure")

    monkeypatch.setattr(renew_exec, "cleanup_harvest_dirs", _boom)
    out = lcyc.refresh_cycle(root, files=["prod.gd"], selection=sel,
                             runner=_GreenRunner())
    warns = out["executor"]["post_commit_warnings"]
    assert any("cleanup_harvest_dirs" in w for w in warns), warns


def test_checkpoint_cleared_exactly_once(tmp_path, monkeypatch):
    from godot_qa_toolkit.measurement.renew_runtime import RenewCheckpoint
    root = _proj(tmp_path)
    sel = {"scripts": ["res://tests/unit/test_a.gd"],
           "instrument_targets": ["prod.gd"]}
    calls = {"n": 0}
    real = RenewCheckpoint.clear

    def _counting(self):
        calls["n"] += 1
        return real(self)

    monkeypatch.setattr(RenewCheckpoint, "clear", _counting)
    lcyc.refresh_cycle(root, files=["prod.gd"], selection=sel,
                       runner=_GreenRunner())
    assert calls["n"] == 1, calls


class _GreenRunner:
    def measure_gut_instrumented(self, project_root, instrument_rels,
                                 script_names, timeout_s, **kw):
        return {"probe_measured": True, "test_to_lines": {}, "verdicts": {},
                "executed_scripts": [str(s) for s in script_names],
                "not_run": [], "parallelism": kw.get("workers") or 4}

    def measure_gut_uninstrumented(self, *a, **kw):
        return {"test_to_lines": {}, "verdicts": {}, "executed_scripts": [],
                "not_run": [], "parallelism": 1}

    def measure_gherkin(self, project_root, feature_keys, instrument_rels,
                        timeout_s, **kw):
        return {"test_to_lines": {}, "feature_keys": list(feature_keys),
                "feature_rels": {}, "not_run": [], "parallelism": 2}


def _proj(tmp_path):
    proj = seed.make_project(tmp_path, features=(), files={
        "prod.gd": seed.node_src(),
        "tests/unit/test_a.gd": seed.gut_src(["test_a"], preloads=["prod.gd"])})
    root = str(proj)
    seed.seed_ledger(proj, [seed.make_rec(
        root, "res://tests/unit/test_a.gd::test_a", "res://tests/unit/test_a.gd",
        {"prod.gd": [2]})])
    return root
