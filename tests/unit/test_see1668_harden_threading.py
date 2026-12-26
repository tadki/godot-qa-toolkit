"""SEE-1668 §SPEC-009 hardener：新增/改动 Python 代码的判别力补充钉。

硬化范围 = `a857f28..c8a283e -- src/` 的全部改动。既有 7 个 SEE-1668
判据文件已钉住的主路径之外，本文件补齐变异判别力盲区：

1. 续新预算三元组（renew_deadline / renew_budget_s / renew_budget_source）
   在每一层转发的逐点钉——refresh→阶梯、refresh→阶梯第一级（缺失与
   不可装载两处）、阶梯→全量重建 / 增量、三个 prepare 的内转发、
   orchestrator 内部两级转发、_ensure_generate→run_measurement；
   插桩段边界的**精确等值钉**（deadline == now 时 `>=` 必须触发，
   杀死边界比较从 `>=` 退化成 `>` 的变异）。
2. baseline_break_trigger 显式传参在 CLI→executor→chunks→worker→
   runner 全链每一层的逐点钉（含红基线中止端到端的真实路径）。
3. CR-4 窄收口的负向钉：`require_import_cache` 的意外异常不得被
   gherkin 导入门吞掉。
4. A-BUG-10 空 env 值形态（GQT_TOOLKIT_ROOT="" 视同未设置）。
5. §SPEC-012 的 suggested_action 文案钉（measure risk，非 measure run）。

自包含：替身打桩，零引擎；无第二套预算、无上下文或模块级全局。
"""
from godot_qa_toolkit.attrmap import (map_build as amb, map_fresh as mf_mod,
                                      map_source as ams)

import argparse
import sys
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

import pytest

from godot_qa_toolkit import cli
from godot_qa_toolkit import doctor
from godot_qa_toolkit.cli import build_parser
from godot_qa_toolkit.doctor import check_install
from godot_qa_toolkit.measurement import orchestrator as orch_mod
from godot_qa_toolkit.mutation import executor as exec_mod
from godot_qa_toolkit.attrmap import map_contract as mc_mod
from godot_qa_toolkit.mutation import merging as merging_mod
from godot_qa_toolkit.mutation import runner as runner_mod
from godot_qa_toolkit.mutation import truth_select as ts_mod
from godot_qa_toolkit.attrmap import map_build as amb_mod
from godot_qa_toolkit.attrmap import verdict_source as vs_mod
from godot_qa_toolkit.map_errors import MapContractError
from godot_qa_toolkit.stagetiming import StageClock

EXPLICIT_TRIGGER = "--fail-on-red-baseline"
DEFAULT_TRIGGER = "--break-on-baseline-failure"

class _FrozenClock:
    """冻结基线的受控墙钟——deadline 与检查时刻可精确相等（边界钉）。"""

    def __init__(self):
        self._base = time.monotonic()
        self._extra = 0.0

    def monotonic(self) -> float:
        return self._base + self._extra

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

def _gd_project(tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "addons" / "gut").mkdir(parents=True)
    (proj / "addons" / "gut" / "gut_cmdln.gd").write_text("# stub")
    target = proj / "calc.gd"
    target.write_text("func add(a, b):\n\treturn a + b\n")
    (proj / "addons" / "gut" / "gut.gd").write_text("extends Node\n")
    return proj, target

def _gqt_checkout(path: Path) -> Path:
    path.mkdir(parents=True)
    (path / "pyproject.toml").write_text("[project]\n")
    (path / "src" / "godot_qa_toolkit").mkdir(parents=True)
    (path / "src" / "godot_qa_toolkit" / "__init__.py").write_text("")
    return path

def _spy_kwargs_stop(captured):
    def spy(*args, **kwargs):
        captured.update(kwargs)
        raise SystemExit("stop")

    return spy

# ---------------------------------------------------------------------------
# 1. 插桩段边界：精确等值钉（杀 `>=` → `>` 的边界退化）
# ---------------------------------------------------------------------------

class TestInstrumentPrepareExactBoundary:
    def test_deadline_exactly_reached_still_aborts(self, tmp_path,
                                                   monkeypatch):
        """墙钟恰好在 deadline 等值点：`>=` 必须触发具名失败——第二个
        目标文件不得开始制备（边界比较退化成 `>` 时本钉变红）。"""
        root, files = _two_files(tmp_path)
        clock = _FrozenClock()
        monkeypatch.setattr(orch_mod.time, "monotonic", clock.monotonic)
        prepared = []

        def fake_prepare_target_file(*a, **k):
            prepared.append(k.get("path_str") or a[4])
            clock.advance(10.0)  # 恰好推进到 deadline 等值点
            return {"prepared": {"x": 1}, "unmeasured": None,
                    "cache_hits": 0, "cache_misses": 1, "causal_site": None}

        monkeypatch.setattr(orch_mod, "_prepare_target_file",
                            fake_prepare_target_file)
        deadline = clock.monotonic() + 10.0
        with pytest.raises(MapContractError) as exc:
            orch_mod._prepare_targets(
                root, files, renew_deadline=deadline, renew_budget_s=60,
                renew_budget_source="derived", **_prepare_kwargs())
        assert prepared == [files[0]], "等值点必须触发，不得开始下一文件"
        assert "renewal budget exceeded" in str(exc.value)

# ---------------------------------------------------------------------------
# 2. 续新预算三元组：每一层转发的逐点钉
# ---------------------------------------------------------------------------

class TestRenewTripleThreading:
    def test_measure_stage_forwards_triple_to_prepare_targets(
            self, tmp_path, monkeypatch):
        """`_measure_stage` → `_prepare_targets`：三元组透传。"""
        root, files = _two_files(tmp_path)
        captured = {}
        monkeypatch.setattr(orch_mod, "_recover_stale_backups",
                            lambda root_: [])
        monkeypatch.setattr(
            "godot_qa_toolkit.measurement.backup.require_clean_stage_face",
            lambda *a, **k: None)
        monkeypatch.setattr(orch_mod, "_prepare_targets",
                            _spy_kwargs_stop(captured))
        with pytest.raises(SystemExit):
            orch_mod._measure_stage(
                str(root), files, "rhash", True, True, False, None, [],
                renew_deadline=123.5, renew_budget_s=60,
                renew_budget_source="derived")
        assert captured["renew_deadline"] == pytest.approx(123.5)
        assert captured["renew_budget_s"] == 60
        assert captured["renew_budget_source"] == "derived"

    def test_run_measurement_locked_forwards_triple_to_measure_stage(
            self, tmp_path, monkeypatch):
        """`_run_measurement_locked` → `_measure_stage`：三元组透传。"""
        root = tmp_path / "proj"
        root.mkdir()
        captured = {}
        monkeypatch.setattr(
            orch_mod, "_measure_inputs",
            lambda *a, **k: {"root": str(root), "recipe_hash": "rh",
                             "recipe": {}})
        monkeypatch.setattr(orch_mod, "_measure_stage",
                            _spy_kwargs_stop(captured))
        with pytest.raises(SystemExit):
            orch_mod._run_measurement_locked(
                str(root), [str(root / "a.gd")], {},
                renew_deadline=123.5, renew_budget_s=60,
                renew_budget_source="derived")
        assert captured["renew_deadline"] == pytest.approx(123.5)
        assert captured["renew_budget_s"] == 60
        assert captured["renew_budget_source"] == "derived"

    def test_refresh_locked_forwards_triple_to_ladder(self, tmp_path,
                                                      monkeypatch):
        """`_refresh_locked` → `_renewal_ladder`：deadline 由预算推导并
        透传（deadline 推导退化为 None 时本钉变红）。"""
        root = tmp_path / "proj"
        root.mkdir()
        (root / "project.godot").write_text("config_version=5\n")
        target = root / "a.gd"
        target.write_text("func a():\n\tpass\n")
        files = [str(target)]
        captured = {}
        monkeypatch.setenv(ams.ENV_MODE, "auto")
        monkeypatch.setattr(mc_mod, "status",
                            lambda r, f=None: {"fresh": False})
        map_file = Path(ams.default_map_path(Path(root)))
        map_file.parent.mkdir(parents=True, exist_ok=True)
        map_file.write_text("{}")
        load_map_stub = lambda p: {"target_files": []}
        monkeypatch.setattr(ams, "load_map", load_map_stub)
        monkeypatch.setattr(mf_mod, "_prepare_drift_state",
                            lambda doc, r, f: ([], [], True))
        monkeypatch.setattr(mc_mod, "_renewal_ladder",
                            _spy_kwargs_stop(captured))
        with pytest.raises(SystemExit):
            mc_mod._refresh_locked(str(root), files, 10, renew_budget_s=60,
                                   renew_budget_source="derived")
        assert captured["renew_deadline"] is not None, \
            "deadline 必须由预算推导，不得丢成 None"
        assert captured["renew_budget_s"] == 60
        assert captured["renew_budget_source"] == "derived"

    def test_refresh_locked_forwards_triple_to_build_missing(
            self, tmp_path, monkeypatch):
        """`_refresh_locked` → `_prepare_build_missing`（map 缺失级）。"""
        root = tmp_path / "proj"
        root.mkdir()
        (root / "project.godot").write_text("config_version=5\n")
        target = root / "a.gd"
        target.write_text("func a():\n\tpass\n")
        files = [str(target)]
        captured = {}
        monkeypatch.setattr(mc_mod, "status",
                            lambda r, f=None: {"fresh": False})
        monkeypatch.setattr(vs_mod, "_prepare_build_missing",
                            _spy_kwargs_stop(captured))
        with pytest.raises(SystemExit):
            mc_mod._refresh_locked(str(root), files, 10, renew_budget_s=60,
                                   renew_budget_source="derived")
        assert captured["renew_deadline"] is not None
        assert captured["renew_budget_s"] == 60
        assert captured["renew_budget_source"] == "derived"

    def test_refresh_locked_forwards_triple_on_unreadable_map(
            self, tmp_path, monkeypatch):
        """`_refresh_locked` → `_prepare_build_missing`（map 不可装载级）。"""
        from godot_qa_toolkit.attrmap.map_source import SelectionError

        root = tmp_path / "proj"
        root.mkdir()
        (root / "project.godot").write_text("config_version=5\n")
        target = root / "a.gd"
        target.write_text("func a():\n\tpass\n")
        files = [str(target)]
        captured = {}
        monkeypatch.setenv(ams.ENV_MODE, "auto")
        monkeypatch.setattr(mc_mod, "status",
                            lambda r, f=None: {"fresh": False})
        map_file = Path(ams.default_map_path(Path(root)))
        map_file.parent.mkdir(parents=True, exist_ok=True)
        map_file.write_text("not json")
        monkeypatch.setattr(ams, "load_map",
                            lambda p: (_ for _ in ()).throw(
                                SelectionError("unreadable")))
        monkeypatch.setattr(vs_mod, "_prepare_build_missing",
                            _spy_kwargs_stop(captured))
        with pytest.raises(SystemExit):
            mc_mod._refresh_locked(str(root), files, 10, renew_budget_s=60,
                                   renew_budget_source="derived")
        assert captured["renew_deadline"] is not None
        assert captured["renew_budget_s"] == 60
        assert captured["renew_budget_source"] == "derived"

    def test_ladder_forwards_triple_to_full_rebuild(self, tmp_path,
                                                    monkeypatch):
        """`_renewal_ladder` → `_prepare_full_rebuild`（universe 面）。"""
        root = tmp_path / "proj"
        root.mkdir()
        captured = {}
        monkeypatch.setattr(
            mc_mod, "_build_plan",
            lambda root_, doc, files: SimpleNamespace(
                present=True, would_refresh="ok", face="universe"))
        monkeypatch.setattr(vs_mod, "_prepare_full_rebuild",
                            _spy_kwargs_stop(captured))
        with pytest.raises(SystemExit):
            mc_mod._renewal_ladder(
                {"target_files": []}, str(root), None, [], [], [], 10,
                renew_deadline=123.5, renew_budget_s=60,
                renew_budget_source="derived")
        assert captured["renew_deadline"] == pytest.approx(123.5)
        assert captured["renew_budget_s"] == 60
        assert captured["renew_budget_source"] == "derived"

    def test_ladder_forwards_triple_to_increment_renewal(self, tmp_path,
                                                         monkeypatch):
        """`_renewal_ladder` → `_prepare_increment_renewal`（增量级）。"""
        root = tmp_path / "proj"
        root.mkdir()
        captured = {}
        monkeypatch.setattr(
            mc_mod, "_build_plan",
            lambda root_, doc, files: SimpleNamespace(
                present=True, would_refresh="ok", face="content"))
        monkeypatch.setattr(vs_mod, "_prepare_increment_renewal",
                            _spy_kwargs_stop(captured))
        with pytest.raises(SystemExit):
            mc_mod._renewal_ladder(
                {"target_files": []}, str(root), None, [], ["a.gd"], [], 10,
                renew_deadline=123.5, renew_budget_s=60,
                renew_budget_source="derived")
        assert captured["renew_deadline"] == pytest.approx(123.5)
        assert captured["renew_budget_s"] == 60
        assert captured["renew_budget_source"] == "derived"

    def test_prepare_build_missing_forwards_triple_to_ensure_map(
            self, tmp_path, monkeypatch):
        """`_prepare_build_missing` → `ensure_map`：三元组透传。"""
        root = tmp_path / "proj"
        root.mkdir()
        target = root / "a.gd"
        target.write_text("func a():\n\tpass\n")
        files = [str(target)]
        captured = {}
        monkeypatch.setattr(vs_mod, "_production_universe",
                            lambda project_root, files_: list(files_))
        monkeypatch.setattr(vs_mod, "_verify_prepared",
                            lambda project_root, files_: str(root))
        monkeypatch.setattr(amb_mod, "ensure_map", _spy_kwargs_stop(captured))
        with pytest.raises(SystemExit):
            vs_mod._prepare_build_missing(
                str(root), files, 10, renew_deadline=123.5,
                renew_budget_s=60, renew_budget_source="derived")
        assert captured["renew_deadline"] == pytest.approx(123.5)
        assert captured["renew_budget_s"] == 60
        assert captured["renew_budget_source"] == "derived"

    def test_prepare_full_rebuild_forwards_triple_to_ensure_map(
            self, tmp_path, monkeypatch):
        """`_prepare_full_rebuild` → `ensure_map(force=True)`：三元组透传。"""
        root = tmp_path / "proj"
        root.mkdir()
        target = root / "a.gd"
        target.write_text("func a():\n\tpass\n")
        files = [str(target)]
        captured = {}
        monkeypatch.setattr(vs_mod, "_production_universe",
                            lambda project_root, files_: list(files_))
        monkeypatch.setattr(amb_mod, "ensure_map", _spy_kwargs_stop(captured))
        with pytest.raises(SystemExit):
            vs_mod._prepare_full_rebuild(
                str(root), files, "map.json", 10, renew_deadline=123.5,
                renew_budget_s=60, renew_budget_source="derived")
        assert captured["renew_deadline"] == pytest.approx(123.5)
        assert captured["renew_budget_s"] == 60
        assert captured["renew_budget_source"] == "derived"
        assert captured["force"] is True

    def test_prepare_increment_forwards_triple_to_fallback_full_face(
            self, tmp_path, monkeypatch):
        """`_prepare_increment_renewal` → `fallback_full_face`（回退全量）。"""
        from godot_qa_toolkit.measurement import increment as inc_mod
        from godot_qa_toolkit.measurement import recipe as recipe_mod

        root = tmp_path / "proj"
        root.mkdir()
        (root / "a.gd").write_text("func a():\n\tpass\n")
        doc = {"test_verdicts": {}, "target_files": ["a.gd"]}
        captured = {}
        monkeypatch.setattr(recipe_mod, "build_recipe",
                            lambda root_: ({}, None))
        monkeypatch.setattr(inc_mod, "fallback_full_face",
                            _spy_kwargs_stop(captured))
        plan = SimpleNamespace(
            gut=SimpleNamespace(action="full", reason="reason-x"),
            inputs=SimpleNamespace(classes={}))
        with pytest.raises(SystemExit):
            vs_mod._prepare_increment_renewal(
                doc, str(root), "map.json", [], 10, plan=plan,
                renew_deadline=123.5, renew_budget_s=60,
                renew_budget_source="derived")
        assert captured["renew_deadline"] == pytest.approx(123.5)
        assert captured["renew_budget_s"] == 60
        assert captured["renew_budget_source"] == "derived"

    def test_ensure_generate_forwards_triple_to_run_measurement(
            self, tmp_path, monkeypatch):
        """`_ensure_generate` → `run_measurement`：三元组透传。"""
        from godot_qa_toolkit.measurement import recipe as recipe_mod

        root = tmp_path / "proj"
        root.mkdir()
        target = root / "a.gd"
        target.write_text("func a():\n\tpass\n")
        captured = {}
        monkeypatch.setattr(
            "godot_qa_toolkit.projectroot.ensure_import_cache",
            lambda root_, **k: None)
        monkeypatch.setattr(recipe_mod, "build_recipe",
                            lambda root_: ({}, None))
        monkeypatch.setattr(
            "godot_qa_toolkit.measurement.orchestrator.run_measurement",
            _spy_kwargs_stop(captured))
        with pytest.raises(SystemExit):
            amb._ensure_generate(
                str(root), str(tmp_path / "out.map.json"), [str(target)],
                10, "generate", None, 0.0,
                renew_deadline=123.5, renew_budget_s=60,
                renew_budget_source="derived")
        assert captured["renew_deadline"] == pytest.approx(123.5)
        assert captured["renew_budget_s"] == 60
        assert captured["renew_budget_source"] == "derived"

# ---------------------------------------------------------------------------
# 3. baseline_break_trigger：全链逐层钉
# ---------------------------------------------------------------------------

def _mutation_args(extra):
    return build_parser().parse_args(
        ["mutation", "a.gd", "--project-root", "/p", *extra])

class TestBaselineBreakTriggerThreading:
    def test_cli_dispatch_forwards_trigger(self, monkeypatch):
        """CLI 编排派发：触发旗标名随 `--fail-on-red-baseline` 显式下发。"""
        captured = {}

        def spy(*args, **kwargs):
            captured.update(kwargs)
            raise SystemExit("stop")

        monkeypatch.setattr(exec_mod, "run_mutation_files", spy)
        with pytest.raises(SystemExit):
            cli._dispatch_mutation(
                _mutation_args(["--fail-on-red-baseline"]), "linux")
        assert captured["baseline_break_trigger"] == EXPLICIT_TRIGGER
        assert captured["break_on_baseline_failure"] is True

    def test_cli_serial_body_forwards_trigger(self, monkeypatch, tmp_path):
        """CLI 串行路径：触发旗标名同样显式下发。"""
        captured = {}

        def spy(*args, **kwargs):
            captured.update(kwargs)
            return {"ok": True, "summary": {}}

        monkeypatch.setattr(exec_mod, "run_mutation", spy)
        # SEE-1814：串行入口在 executor；--select full + --jobs 1 保证
        # 派发落串行分支（非 dry 下 --select full 免映射准备）。
        proj, target = _gd_project(tmp_path)
        args = build_parser().parse_args(
            ["mutation", str(target), "--project-root", str(proj),
             "--jobs", "1", "--select", "full",
             "--fail-on-red-baseline"])
        cli.cmd_mutation(args)
        assert captured["baseline_break_trigger"] == EXPLICIT_TRIGGER
        assert captured["break_on_baseline_failure"] is True

    def test_serial_fast_path_forwards_trigger(self, monkeypatch):
        """executor `_serial_fast_path` → run_mutation：触发名透传。"""
        captured = {}

        def spy(*args, **kwargs):
            captured.update(kwargs)
            return {"ok": True, "summary": {}}

        monkeypatch.setattr(exec_mod, "run_mutation", spy)
        exec_mod._serial_fast_path(
            "/p/calc.gd", "/p", 1, 60, False, None, "linux", None, None,
            None, False, None, None, "full",
            baseline_break_trigger=EXPLICIT_TRIGGER)
        assert captured["baseline_break_trigger"] == EXPLICIT_TRIGGER

    def test_impl_fast_path_forwards_trigger(self, monkeypatch):
        """executor `_impl_fast_path` → `_serial_fast_path`：触发名透传。"""
        captured = {}

        def spy(*args, **kwargs):
            captured.update(kwargs)
            raise SystemExit("stop")

        monkeypatch.setattr(exec_mod, "_serial_fast_path", spy)
        with pytest.raises(SystemExit):
            exec_mod._impl_fast_path(
                ["/p/calc.gd"], "/p", 1, 60, False, None, "linux", None,
                None, None, False, None, None, "full", 1,
                baseline_break_trigger=EXPLICIT_TRIGGER)
        assert captured["baseline_break_trigger"] == EXPLICIT_TRIGGER

    def test_impl_serial_gate_forwards_trigger(self, monkeypatch):
        """executor `_impl_serial_gate` → `_single_file_serial_gate`。"""
        captured = {}

        def spy(*args, **kwargs):
            captured.update(kwargs)
            raise SystemExit("stop")

        monkeypatch.setattr(exec_mod, "_single_file_serial_gate", spy)
        with pytest.raises(SystemExit):
            exec_mod._impl_serial_gate(
                ["/p/calc.gd"], "/p", budget=1, timeout_s=60,
                tests_glob=None, jobs=1, dry_run=False, binary_kind=None,
                timing_store=None, mutation_warning=None,
                timeout_factor=None, mutate_all=False, worker_channel=None,
                select_mode="full", clock=StageClock(),
                baseline_break_trigger=EXPLICIT_TRIGGER)
        assert captured["baseline_break_trigger"] == EXPLICIT_TRIGGER

    def test_single_file_gate_forwards_trigger(self, monkeypatch):
        """executor `_single_file_serial_gate` → `_gate_serial_dispatch`。"""
        captured = {}

        def spy(*args, **kwargs):
            captured.update(kwargs)
            raise SystemExit("stop")

        monkeypatch.setattr(exec_mod, "_gate_collect_total",
                            lambda files, budget: 0)
        monkeypatch.setattr(exec_mod, "_gate_zero_ref",
                            lambda *a, **k: (None, {}, None))
        monkeypatch.setattr(exec_mod, "_gate_serial_dispatch", spy)
        with pytest.raises(SystemExit):
            exec_mod._single_file_serial_gate(
                ["/p/calc.gd"], "/p", budget=1, timeout_s=60,
                tests_glob=None, jobs=2, dry_run=False, binary_kind=None,
                timing_store=None, mutation_warning=None,
                timeout_factor=None, mutate_all=False, worker_channel=None,
                select_mode="full",
                baseline_break_trigger=EXPLICIT_TRIGGER)
        assert captured["baseline_break_trigger"] == EXPLICIT_TRIGGER

    def test_gate_serial_dispatch_forwards_trigger(self, monkeypatch):
        """executor `_gate_serial_dispatch` → run_mutation：触发名透传。"""
        captured = {}

        def spy(*args, **kwargs):
            captured.update(kwargs)
            return {"ok": True, "summary": {}}

        monkeypatch.setattr(exec_mod, "run_mutation", spy)
        env = exec_mod._gate_serial_dispatch(
            ["/p/calc.gd"], "/p", budget=1, timeout_s=60, tests_glob=None,
            jobs=1, total=0, binary_kind=None, timing_store=None,
            mutation_warning=None, timeout_factor=None, mutate_all=False,
            worker_channel=None, select_mode="full", selection_meta={},
            baseline_break_trigger=EXPLICIT_TRIGGER)
        assert env["ok"] is True
        assert captured["baseline_break_trigger"] == EXPLICIT_TRIGGER

    def test_impl_prep_forwards_trigger_via_fast_path(self, monkeypatch):
        """executor `_run_mutation_files_impl` → `_impl_fast_path`（位置
        传参形态，触发名在第 17 位）。"""
        captured = {}

        def spy(*args, **kwargs):
            captured["args"] = args
            captured.update(kwargs)
            raise SystemExit("stop")

        monkeypatch.setattr(
            exec_mod, "_impl_prep",
            lambda files, root, kind, clock, knob:
            (files, None, {}, StageClock(), {}))
        monkeypatch.setattr(exec_mod, "_impl_fast_path", spy)
        with pytest.raises(SystemExit):
            exec_mod._run_mutation_files_impl(
                ["/p/calc.gd"], "/p", dry_run=True,
                baseline_break_trigger=EXPLICIT_TRIGGER)
        got = captured.get("baseline_break_trigger",
                           captured["args"][16]
                           if len(captured["args"]) > 16 else None)
        assert got == EXPLICIT_TRIGGER

    def test_run_mutation_files_forwards_trigger(self, tmp_path,
                                                 monkeypatch):
        """executor `run_mutation_files` → `_run_mutation_files_impl`。"""
        import godot_qa_toolkit.mutation.plancheck as plancheck_mod

        captured = {}

        def spy(*args, **kwargs):
            captured.update(kwargs)
            raise SystemExit("stop")

        monkeypatch.setattr(
            plancheck_mod, "static_plan",
            lambda root, f, glob: {"problems": [], "elapsed_s": 0.0})
        monkeypatch.setattr(exec_mod, "_run_mutation_files_impl", spy)
        with pytest.raises(SystemExit):
            exec_mod.run_mutation_files(
                ["calc.gd"], str(tmp_path),
                baseline_break_trigger=EXPLICIT_TRIGGER)
        assert captured["baseline_break_trigger"] == EXPLICIT_TRIGGER

    def test_run_mutation_files_dry_run_forwards_trigger(self, tmp_path,
                                                         monkeypatch):
        """executor `run_mutation_files`（dry-run 支路）→ impl：触发名透传。"""
        import godot_qa_toolkit.mutation.plancheck as plancheck_mod

        captured = {}

        def spy(*args, **kwargs):
            captured.update(kwargs)
            raise SystemExit("stop")

        monkeypatch.setattr(
            plancheck_mod, "static_plan",
            lambda root, f, glob: {"problems": [], "elapsed_s": 0.0})
        monkeypatch.setattr(exec_mod, "_run_mutation_files_impl", spy)
        with pytest.raises(SystemExit):
            exec_mod.run_mutation_files(
                ["calc.gd"], str(tmp_path), dry_run=True,
                baseline_break_trigger=EXPLICIT_TRIGGER)
        assert captured["baseline_break_trigger"] == EXPLICIT_TRIGGER

    def test_impl_files_forwards_trigger_via_serial_gate(self, monkeypatch):
        """executor `_run_mutation_files_impl` → `_impl_serial_gate`
        （jobs>1 无 dry-run 快路径的支路）。"""
        captured = {}

        def spy(*args, **kwargs):
            captured.update(kwargs)
            raise SystemExit("stop")

        monkeypatch.setattr(
            exec_mod, "_impl_prep",
            lambda files, root, kind, clock, knob:
            (files, None, {}, StageClock(), {}))
        monkeypatch.setattr(exec_mod, "_impl_fast_path",
                            lambda *a, **k: None)
        monkeypatch.setattr(exec_mod, "_impl_serial_gate", spy)
        with pytest.raises(SystemExit):
            exec_mod._run_mutation_files_impl(
                ["/p/calc.gd"], "/p", jobs=2,
                baseline_break_trigger=EXPLICIT_TRIGGER)
        assert captured["baseline_break_trigger"] == EXPLICIT_TRIGGER

    def test_impl_files_forwards_trigger_via_parallel_envelope(
            self, monkeypatch):
        """executor `_run_mutation_files_impl` → `_impl_parallel_envelope`
        （串行门放行后的支路）。"""
        captured = {}

        def spy(*args, **kwargs):
            captured.update(kwargs)
            raise SystemExit("stop")

        monkeypatch.setattr(
            exec_mod, "_impl_prep",
            lambda files, root, kind, clock, knob:
            (files, None, {}, StageClock(), {}))
        monkeypatch.setattr(exec_mod, "_impl_fast_path",
                            lambda *a, **k: None)

        def fake_serial_gate(*args, **kwargs):
            return None, None, {}

        monkeypatch.setattr(exec_mod, "_impl_serial_gate", fake_serial_gate)
        monkeypatch.setattr(exec_mod, "prewarm_import",
                            lambda root: {"skipped": True})
        monkeypatch.setattr(exec_mod, "_impl_parallel_envelope", spy)
        with pytest.raises(SystemExit):
            exec_mod._run_mutation_files_impl(
                ["/p/calc.gd"], "/p", jobs=2,
                baseline_break_trigger=EXPLICIT_TRIGGER)
        assert captured["baseline_break_trigger"] == EXPLICIT_TRIGGER

    def test_impl_parallel_envelope_forwards_trigger_to_build_chunks(
            self, monkeypatch):
        """executor `_impl_parallel_envelope` → `_build_chunks`：触发名透传。"""
        captured = {}

        def spy(*args, **kwargs):
            captured.update(kwargs)
            raise SystemExit("stop")

        class _FakePool:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def map(self, fn, chunks):
                return []

        monkeypatch.setattr(exec_mod, "_build_chunks", spy)
        with pytest.raises(SystemExit):
            exec_mod._impl_parallel_envelope(
                ["/p/calc.gd"], "/p", 1, 60, None, 1, None, None, False,
                True, None, None, None, StageClock(), {}, {}, "full", {},
                pool_factory=lambda max_workers: _FakePool(),
                baseline_break_trigger=EXPLICIT_TRIGGER)
        assert captured["baseline_break_trigger"] == EXPLICIT_TRIGGER

    def test_build_chunks_stamps_trigger(self, monkeypatch):
        """executor `_build_chunks`：触发名随分片盖章穿透到 worker。"""
        chunk = {"file": "/p/calc.gd", "total_sites": 1}

        def fake_plan(*a, **k):
            return [chunk], None, None

        monkeypatch.setattr(exec_mod, "_plan_file_chunks", fake_plan)
        chunks, _settled, _ctx = exec_mod._build_chunks(
            ["/p/calc.gd"], "/p", 1, 60, None, 1,
            baseline_break_trigger=EXPLICIT_TRIGGER)
        assert chunks
        assert chunks[0]["baseline_break_trigger"] == EXPLICIT_TRIGGER

    def test_chunk_worker_forwards_explicit_trigger_serial(self,
                                                           monkeypatch):
        """worker（serial 分片）：payload 的显式触发名不得被默认吞掉。"""
        captured = {}

        def spy(*args, **kwargs):
            captured.update(kwargs)
            return {"ok": True, "summary": {}}

        monkeypatch.setattr(exec_mod, "run_mutation", spy)
        payload = {"serial": True, "file": "/p/calc.gd",
                   "project_root": "/p", "budget": 0, "timeout_s": 60,
                   "tests_glob": None, "dry_run": False,
                   "binary_kind": "linux", "timing_store": None,
                   "mutation_warning": None, "timeout_factor": None,
                   "mutate_all": False, "reuse_coverage": False,
                   "identity": None, "worker_channel": None,
                   "selection_mode": "full", "selection_meta": None,
                   "break_on_baseline_failure": True, "kill_bail": False,
                   "baseline_break_trigger": EXPLICIT_TRIGGER}
        merging_mod._chunk_worker(payload)
        assert captured["baseline_break_trigger"] == EXPLICIT_TRIGGER

    def test_chunk_worker_forwards_explicit_trigger_parallel(self,
                                                             monkeypatch):
        """worker（差分分片）：payload 的显式触发名透传到 run_mutation。"""
        captured = {}

        def spy(*args, **kwargs):
            captured.update(kwargs)
            return {"ok": True, "summary": {}}

        monkeypatch.setattr(exec_mod, "run_mutation", spy)
        payload = {"file": "/p/calc.gd", "project_root": "/p", "budget": 0,
                   "timeout_s": 60, "tests_glob": None, "dry_run": False,
                   "binary_kind": "linux", "timing_store": None,
                   "mutation_warning": None, "timeout_factor": None,
                   "mutate_all": False, "reuse_coverage": False,
                   "identity": None, "worker_channel": None,
                   "selection_mode": "full", "selection_meta": None,
                   "break_on_baseline_failure": True, "kill_bail": False,
                   "baseline_break_trigger": EXPLICIT_TRIGGER,
                   "baseline": {"rc": 0, "tail": "", "elapsed": 1.0},
                   "retry_ids": []}
        merging_mod._chunk_worker(payload)
        assert captured["baseline_break_trigger"] == EXPLICIT_TRIGGER

    def test_red_baseline_abort_names_explicit_trigger(self, tmp_path,
                                                       monkeypatch):
        """端到端（真实 run_mutation 路径）：红基线中止文案指向显式旗标；
        连跑第二遍（默认）不得泄漏前者的旗标名。"""
        from godot_qa_toolkit.mutation.identity import COLD_SCHEME
        from godot_qa_toolkit.mutation import worker_channel as wc

        proj, target = _gd_project(tmp_path)
        monkeypatch.setattr(wc, "resolve_exec_scheme",
                            lambda *a, **k: (COLD_SCHEME, None))
        monkeypatch.setattr(runner_mod, "resolve_exec_scheme",
                            lambda *a, **k: (COLD_SCHEME, None))

        def fake_gut(root, timeout_s=60, tests_glob=None):
            return (1, "* test_red\n    [Failed]: caught\n")

        monkeypatch.setattr(runner_mod, "_run_gut_on_project", fake_gut)
        r = runner_mod.run_mutation(
            str(target), str(proj), budget=5,
            break_on_baseline_failure=True,
            baseline_break_trigger=EXPLICIT_TRIGGER)
        assert r["summary"]["break_on_baseline_failure"] is True
        assert EXPLICIT_TRIGGER in r["summary"]["error"]
        assert DEFAULT_TRIGGER not in r["summary"]["error"]
        r2 = runner_mod.run_mutation(
            str(target), str(proj), budget=5,
            break_on_baseline_failure=True)
        assert DEFAULT_TRIGGER in r2["summary"]["error"]
        assert EXPLICIT_TRIGGER not in r2["summary"]["error"]

# ---------------------------------------------------------------------------
# 4. CR-4 负向钉：gherkin 导入门不吞意外异常
# ---------------------------------------------------------------------------

class TestGherkinGateNarrowExcept:
    def test_unexpected_exception_from_require_import_cache_propagates(
            self, tmp_path, monkeypatch):
        """`require_import_cache` 的非 SlotProvisionError 异常必须原样
        上抛——不得被导入门吞成「导入缓存失败」信封（CR-4 回退变异）。"""
        import godot_qa_toolkit.gutexec as shadow_mod

        proj = tmp_path / "proj"
        proj.mkdir()
        (proj / "project.godot").write_text("config_version=5\n")
        godot_dir = proj / ".godot"
        godot_dir.mkdir()
        for name in ("uid_cache.bin", "imported",
                     "global_script_class_cache.cfg"):
            (godot_dir / name).write_text("")
        monkeypatch.setattr(
            "godot_qa_toolkit.projectroot.ensure_import_cache",
            lambda root_, **k: None)

        def boom(root_):
            raise RuntimeError("unexpected boom")

        monkeypatch.setattr(shadow_mod, "require_import_cache", boom)
        argv = ["gherkin", "run", "--project-root", str(proj),
                "--key", "hotkey_h_toggle"]
        with pytest.raises(RuntimeError, match="unexpected boom"):
            cli.cmd_gherkin(build_parser().parse_args(argv))

# ---------------------------------------------------------------------------
# 5. A-BUG-10 补充形态：空 env 值视同未设置
# ---------------------------------------------------------------------------

class TestDoctorEmptyEnvValue:
    def test_empty_env_value_treated_as_unset(self, tmp_path, monkeypatch):
        """`GQT_TOOLKIT_ROOT=""`：视同未设置——在非 gqt 目录里不得被误判
        成「环境变量指向非 gqt 检出」的具名形态。"""
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("GQT_TOOLKIT_ROOT", "")
        monkeypatch.setattr(doctor, "resolve_editable_location",
                            lambda: None)
        ok, detail = check_install()
        assert ok is True
        assert detail["status"] == "skipped"
        assert "toolkit_root_not_gqt_checkout" != detail["status"]

# ---------------------------------------------------------------------------
# 6. §SPEC-012 补充钉：suggested_action 指向 measure risk 报告
# ---------------------------------------------------------------------------

class TestPerformanceInputSuggestedAction:
    def test_unparseable_file_suggested_action_names_risk(self, tmp_path):
        """坏 JSON performance 文件的具名信封：修复指引指向 measure risk
        报告，不得回退成 measure run（§SPEC-012 回退变异）。"""
        bad = tmp_path / "perf.json"
        bad.write_text("{not json")
        payload, perf = cli._load_performance_input(
            argparse.Namespace(performance_file=str(bad)))
        assert payload is not None and perf is None
        action = payload["summary"]["suggested_action"]
        assert "measure risk" in action, action
        assert "measure run" not in action, action

# ---------------------------------------------------------------------------
# 7. A-BUG-10 补充钉：缺失路径形态的 fix_hint 也具名环境变量
# ---------------------------------------------------------------------------

class TestEnvMissingPathFixHint:
    def test_missing_path_fix_hint_names_env_var(self, tmp_path,
                                                 monkeypatch):
        """形态②（指向不存在的路径）的修复指引同样指向环境变量本身。"""
        missing = tmp_path / "no-such-checkout-xyz"
        monkeypatch.setenv("GQT_TOOLKIT_ROOT", str(missing))
        monkeypatch.setattr(doctor, "resolve_editable_location",
                            lambda: str(tmp_path))
        ok, detail = check_install(cwd=tmp_path)
        assert ok is True
        assert detail["status"] == "skipped"
        assert "GQT_TOOLKIT_ROOT" in detail["fix_hint"]
