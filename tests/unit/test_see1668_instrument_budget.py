"""SEE-1668 §SPEC-003（Owner 2-b）：插桩制备段的续新预算收口。

R-027b 证据（master 机制）：续新预算是开工前约束 + 各腿钳制；插桩制备
段是纯 CPU/IO 段，无引擎腿无自身超时，KOL 规模下单段超过小额预算——
预算在段内被越过，机制不收口（120s 外杀、零 JSON）。2-b：deadline 三
元组以纯参数穿线到 `_prepare_targets` 的逐目标文件边界，耗尽即具名失败
（与 `_refresh_locked._check_budget` 同型文案：预算/来源/阶段），不再
开始下一个目标文件的制备；旧图字节不变由续新管线唯一 tmp + 原子装填
承担；未传预算或未耗尽时行为与改前一致。

自包含：替身打桩，零引擎；无第二套预算、无上下文或模块级全局。
"""

import sys
import time
from pathlib import Path


import pytest

from godot_qa_toolkit.attrmap import map_source as ams
from godot_qa_toolkit.attrmap import map_build as amb

from godot_qa_toolkit.measurement import orchestrator as orch_mod
from godot_qa_toolkit.attrmap import map_contract as mc_mod
from godot_qa_toolkit.mutation import truth_select as ts_mod
from godot_qa_toolkit.map_errors import MapContractError


class _FakeClock:
    """受控墙钟（monkeypatch 到 orchestrator.time.monotonic 上）。"""

    def __init__(self):
        self._real = time.monotonic  # 真墙钟先捕获（patch 后 time 模块的
        self._extra = 0.0            # monotonic 已被换走，不能再调）

    def monotonic(self) -> float:
        return self._real() + self._extra

    def advance(self, seconds: float) -> None:
        self._extra += seconds


def _two_files(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    f1 = root / "a.gd"
    f2 = root / "b.gd"
    f1.write_text("func a():\n\tpass\n")
    f2.write_text("func b():\n\tpass\n")
    return root, [str(f1), str(f2)]


def _prepare_kwargs():
    return dict(recipe_hash="h" * 8, base_algo="flags/4-pid",
                algo_used="flags/4-pid", block_compress=True,
                test_attribution=True, attribution_causal=False)


class TestPrepareTargetsBudgetBoundary:
    def test_budget_exhausted_stops_before_next_file(self, tmp_path,
                                                     monkeypatch):
        """预算耗尽：第一个文件制备完后墙钟越过 deadline——第二个目标
        文件的制备不开始，具名失败（预算/来源/阶段/旧图不变在场）。"""
        root, files = _two_files(tmp_path)
        clock = _FakeClock()
        monkeypatch.setattr(orch_mod.time, "monotonic", clock.monotonic)
        prepared = []

        def fake_prepare_target_file(*a, **k):
            prepared.append(k.get("path_str") or a[4])
            clock.advance(11.0)  # 单文件制备把墙钟推过 deadline
            return {"prepared": {"x": 1}, "unmeasured": None,
                    "cache_hits": 0, "cache_misses": 1, "causal_site": None}

        monkeypatch.setattr(orch_mod, "_prepare_target_file",
                            fake_prepare_target_file)
        deadline = time.monotonic() + 10.0
        with pytest.raises(MapContractError) as exc:
            orch_mod._prepare_targets(
                root, files, renew_deadline=deadline, renew_budget_s=60,
                renew_budget_source="derived: max(60, 4×timeout_s=1)",
                **_prepare_kwargs())
        assert prepared == [files[0]], "第二个目标文件不得开始制备"
        msg = str(exc.value)
        assert "renewal budget exceeded" in msg
        assert "instrument prepare" in msg  # 阶段在场
        assert "budget=60s" in msg          # 预算在场
        assert "derived: max(60, 4×timeout_s=1)" in msg  # 来源在场
        assert "old map bytes unchanged" in msg

    def test_budget_not_exhausted_prepares_all_files(self, tmp_path,
                                                     monkeypatch):
        """预算未耗尽：全部目标文件照常制备，零行为变化。"""
        root, files = _two_files(tmp_path)
        prepared = []

        def fake_prepare_target_file(*a, **k):
            prepared.append(k.get("path_str") or a[4])
            return {"prepared": {"x": 1}, "unmeasured": None,
                    "cache_hits": 0, "cache_misses": 1, "causal_site": None}

        monkeypatch.setattr(orch_mod, "_prepare_target_file",
                            fake_prepare_target_file)
        deadline = time.monotonic() + 100.0
        orch_mod._prepare_targets(
            root, files, renew_deadline=deadline, renew_budget_s=60,
            renew_budget_source="derived", **_prepare_kwargs())
        assert sorted(prepared) == sorted(files)

    def test_no_budget_behavior_unchanged(self, tmp_path, monkeypatch):
        """未传预算（默认 None）：与改前逐字一致（全部制备、无检查）。"""
        root, files = _two_files(tmp_path)
        prepared = []

        def fake_prepare_target_file(*a, **k):
            prepared.append(k.get("path_str") or a[4])
            return {"prepared": {"x": 1}, "unmeasured": None,
                    "cache_hits": 0, "cache_misses": 1, "causal_site": None}

        monkeypatch.setattr(orch_mod, "_prepare_target_file",
                            fake_prepare_target_file)
        orch_mod._prepare_targets(root, files, **_prepare_kwargs())
        assert sorted(prepared) == sorted(files)


class TestDeadlineThreading:
    def test_refresh_ladder_forwards_to_prepare_build_missing(
            self, tmp_path, monkeypatch):
        """B08-3a 原生穿线：refresh 将 timeout_s 与 renew_budget_s 传至账本续新边界且只调一次。"""
        from godot_qa_toolkit.attrmap import ledger_entry as le
        from types import SimpleNamespace

        proj = tmp_path / "proj"
        proj.mkdir()
        (proj / "project.godot").write_text("config_version=5\n")
        captured = {"n": 0}

        monkeypatch.setattr(
            le, "freshness_state",
            lambda r, *a, **k: {"present": True, "fresh": False, "factors": []})
        monkeypatch.setattr(mc_mod, "view",
                            lambda r: SimpleNamespace(project_root=r, map_path="ledger-v1"))

        def fake_refresh_ledger(root, files=None, timeout_s=None, renew_budget_s=None, **kw):
            captured["n"] += 1
            captured["timeout_s"] = timeout_s
            captured["renew_budget_s"] = renew_budget_s
            captured["files"] = files
            return {"fresh": True, "already_fresh": False, "parallelism": {}}

        monkeypatch.setattr(le, "refresh_ledger", fake_refresh_ledger)
        out = mc_mod.refresh(str(proj), None, timeout_s=10, renew_budget_s=60)
        assert out["fresh"] is True, out
        assert captured["timeout_s"] == 10 and captured["renew_budget_s"] == 60
        assert captured["n"] == 1 and captured["files"] is None, captured
    def test_fallback_full_face_forwards_to_run_measurement(
            self, tmp_path, monkeypatch):
        """回退全量（R-027b 实测路径）→ run_measurement：三元组透传。"""
        from godot_qa_toolkit.measurement import increment as inc_mod

        root = tmp_path / "proj"
        root.mkdir()
        target = root / "a.gd"
        target.write_text("func a():\n\tpass\n")
        captured = {}

        def fake_run_measurement(root_, targets, recipe, **kwargs):
            captured.update(kwargs)
            return {"arms": {"gut_full": {"ok": True}}}

        monkeypatch.setattr(inc_mod, "run_measurement", fake_run_measurement)
        monkeypatch.setattr(inc_mod, "_full_face_failure_cause",
                            lambda report: None)
        inc_mod.fallback_full_face(
            root, [str(target)], {}, tmp_path / "out.json", {}, "reason",
            False, 10, time.monotonic(),
            renew_deadline=123.5, renew_budget_s=60,
            renew_budget_source="derived")
        assert captured["renew_deadline"] == pytest.approx(123.5)
        assert captured["renew_budget_s"] == 60
        assert captured["renew_budget_source"] == "derived"

    def test_ensure_map_forwards_to_ensure_generate(self, tmp_path,
                                                    monkeypatch):
        """ensure_map → _ensure_map_locked → _ensure_generate：三元组
        穿线（create 阶梯）。"""
        proj = tmp_path / "proj"
        proj.mkdir()
        (proj / "project.godot").write_text("config_version=5\n")
        monkeypatch.setenv(ams.ENV_MODE, "auto")
        captured = {}

        def fake_generate(root, out, files, timeout_s, action,
                          rebuild_reason, t0, **kwargs):
            captured.update(kwargs)
            return out

        monkeypatch.setattr(amb, "_ensure_generate", fake_generate)
        amb.ensure_map(str(proj), [str(proj / "a.gd")], timeout_s=10,
                          renew_deadline=123.5, renew_budget_s=60,
                          renew_budget_source="derived")
        assert captured["renew_deadline"] == pytest.approx(123.5)
        assert captured["renew_budget_s"] == 60
        assert captured["renew_budget_source"] == "derived"

    def test_prepare_targets_error_passes_through_ensure_map(
            self, tmp_path, monkeypatch):
        """插桩段预算耗尽的具名失败经 ensure_map 直通（create 阶梯不裹成
        attribution_generate_failed）——CLI 层同型具名信封的前提。"""
        root = tmp_path / "proj"
        root.mkdir()
        (root / "project.godot").write_text("config_version=5\n")
        (root / "a.gd").write_text("func a():\n\tpass\n")
        monkeypatch.setenv(ams.ENV_MODE, "auto")

        def fake_generate(root, out, files, timeout_s, action,
                          rebuild_reason, t0, **kwargs):
            raise MapContractError(
                "renewal budget exceeded during stage 'instrument prepare' "
                f"(boundary: before next target file): budget="
                f"{kwargs['renew_budget_s']}s (source: "
                f"{kwargs['renew_budget_source']}) — refusing to start the "
                "next target file's preparation; old map bytes unchanged")

        monkeypatch.setattr(amb, "_ensure_generate", fake_generate)
        with pytest.raises(MapContractError) as exc:
            amb.ensure_map(str(root), [str(root / "a.gd")], timeout_s=10,
                              renew_deadline=time.monotonic() - 1.0,
                              renew_budget_s=60, renew_budget_source="derived")
        assert "instrument prepare" in str(exc.value)
        assert "budget=60s" in str(exc.value)
