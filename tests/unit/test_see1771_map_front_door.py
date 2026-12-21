"""SEE-1771 §SPEC-001 对照测试：mutation 侧两条建图/重建路径「走正门后
产物一致」。

本套件先于结构改动落地并在基点（`master` ``5de854fa``）通过，钉住两条
路径的可观察产物：地图文件字节、台账事件键形、stderr 提示、
run_measurement 透传 kwargs、调用顺序（run → 诊断吸收 → 装载）。
交付头同套件通过 = 收口未改变任何可观察产物。

断言全部为行为断言（不打源码文本）。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest


def _make_project(tmp_path: Path) -> Path:
    """最小被测项目：目标文件 + gutconfig + 一个测试文件。"""
    root = tmp_path / "proj"
    (root / "tests").mkdir(parents=True)
    (root / "calc.gd").write_text("extends RefCounted\n", encoding="utf-8")
    (root / ".gutconfig.json").write_text(json.dumps(
        {"dirs": ["res://tests/"], "include_subdirs": True,
         "prefix": "test_"}), encoding="utf-8")
    (root / "tests" / "test_calc.gd").write_text(
        "extends GutTest\nfunc test_ok() -> void:\n\tassert_true(true)\n",
        encoding="utf-8")
    return root


_MAP_BYTES = b'{"schema_version": "test-attribution/7", "marker": "see1771"}'


def _patch_common(monkeypatch, ts, rcp, orchestrator, runner, calls, targets):
    """两条路径共用的替身：run_measurement 落盘固定字节并登记调用序。"""
    monkeypatch.setattr(runner, "note_shadowio_leg_diagnostics",
                        lambda: calls.append("note"))

    def fake_run_measurement(root, tgt, recipe, **kw):
        calls.append("run")
        targets.append(dict(kw))
        Path(kw["attribution_out"]).write_bytes(_MAP_BYTES)
        return {"arms": [{"arm": "gut_full", "test_failures": {}}]}

    monkeypatch.setattr(orchestrator, "run_measurement",
                        fake_run_measurement)
    monkeypatch.setattr(orchestrator, "fail_on_red_baseline", lambda: False)
    monkeypatch.setattr(rcp, "build_recipe",
                        lambda root: ({"recipe_version": "x"}, None))


class TestEnsureGenerateProductParity:
    """全量建图路径（auto create/rebuild）产物一致钉。"""

    def test_map_bytes_event_order_and_kwargs(self, monkeypatch, tmp_path,
                                              capfd):
        from godot_qa_toolkit.measurement import orchestrator, recipe as rcp
        from godot_qa_toolkit.mutation import runner, truth_select as ts

        root = _make_project(tmp_path)
        calls: list = []
        kwargs_seen: list = []
        _patch_common(monkeypatch, ts, rcp, orchestrator, runner, calls,
                      kwargs_seen)
        monkeypatch.setattr(ts, "_ensure_targets_exact",
                            lambda files: list(files))
        monkeypatch.setattr(ts, "_intolerant_tests_config", lambda: None)
        monkeypatch.setattr(ts, "_build_gate_fail_reason",
                            lambda doc, annex=False: None)
        events: list = []
        monkeypatch.setattr(ts, "_record", lambda e: events.append(e))
        monkeypatch.setattr(ts, "load_map",
                            lambda p: calls.append("load") or
                            {"arms": {"gut_full": {}}})

        out = str(tmp_path / "map.json")
        got = ts._ensure_generate(str(root), out, [str(root / "calc.gd")],
                                  None, "create", None, 0.0,
                                  renew_deadline=123.5, renew_budget_s=60,
                                  renew_budget_source="derived",
                                  shard_width=6, gherkin_shards=4)
        assert got == out
        # 产物字节：os.replace 后的目标文件 = 测量腿落盘字节（逐字节）。
        assert Path(out).read_bytes() == _MAP_BYTES
        assert not list(tmp_path.glob("*.qa-tmp*")), "tmp 已清理"
        # 调用顺序：run → 诊断吸收 → 装载（G-R9 吸收点顺序不变）。
        assert calls[:3] == ["run", "note", "load"]
        # 台账事件键形与取值。
        assert len(events) == 1
        ev = events[0]
        assert ev["action"] == "create"
        assert ev["map"] == out
        assert ev["targets"] == 1
        assert ev["ok"] is True
        assert isinstance(ev["wall_s"], float)
        assert "reason" not in ev, "rebuild_reason=None 时无 reason 键"
        # run_measurement 透传 kwargs（与基点一致的调用形态）。
        kw = kwargs_seen[0]
        assert kw["test_attribution"] is True
        assert kw["intolerant_config"] is None
        assert kw["renew_deadline"] == pytest.approx(123.5)
        assert kw["renew_budget_s"] == 60
        assert kw["renew_budget_source"] == "derived"
        assert kw["shard_width"] == 6
        assert kw["gherkin_shards"] == 4
        assert "timeout_s" not in kw, "timeout_s=None 时缺席（不传 180）"
        # SEE-1631 stderr 提示仍在（对外可见输出逐字节不变）。
        err = capfd.readouterr().err
        assert "auto map build without uninstrumented baseline" in err

    def test_timeout_s_forwarded_as_int(self, monkeypatch, tmp_path):
        from godot_qa_toolkit.measurement import orchestrator, recipe as rcp
        from godot_qa_toolkit.mutation import runner, truth_select as ts

        root = _make_project(tmp_path)
        calls: list = []
        kwargs_seen: list = []
        _patch_common(monkeypatch, ts, rcp, orchestrator, runner, calls,
                      kwargs_seen)
        monkeypatch.setattr(ts, "_ensure_targets_exact",
                            lambda files: list(files))
        monkeypatch.setattr(ts, "_intolerant_tests_config", lambda: None)
        monkeypatch.setattr(ts, "_build_gate_fail_reason",
                            lambda doc, annex=False: None)
        monkeypatch.setattr(ts, "_record", lambda e: None)
        monkeypatch.setattr(ts, "load_map",
                            lambda p: {"arms": {"gut_full": {}}})
        out = str(tmp_path / "map.json")
        ts._ensure_generate(str(root), out, [str(root / "calc.gd")], 30,
                            "rebuild", "forced_rebuild", 0.0)
        kw = kwargs_seen[0]
        assert kw["timeout_s"] == 30 and isinstance(kw["timeout_s"], int)


class TestRegenerateProductParity:
    """旧 schema 重建路径（auto 续新第一级）产物一致钉。"""

    def test_map_bytes_event_order(self, monkeypatch, tmp_path):
        from godot_qa_toolkit.measurement import orchestrator, recipe as rcp
        from godot_qa_toolkit.mutation import runner, truth_select as ts

        root = _make_project(tmp_path)
        calls: list = []
        kwargs_seen: list = []
        _patch_common(monkeypatch, ts, rcp, orchestrator, runner, calls,
                      kwargs_seen)
        monkeypatch.setattr(ts, "_REGENERATED", set())
        events: list = []
        monkeypatch.setattr(ts, "_record", lambda e: events.append(e))
        monkeypatch.setattr(ts, "load_map",
                            lambda p: calls.append("load") or
                            {"target_files": ["calc.gd"],
                             "arms": {"gut_full": {}}})
        monkeypatch.setattr(ts, "validate_refresh",
                            lambda before, after: calls.append("validate"))
        path = tmp_path / "map.json"
        path.write_bytes(b'{"stale": true}')
        ok = ts._regenerate(str(root), str(path), "res://src/calc.gd")
        assert ok is True
        # 产物字节：重建落盘 = 测量腿字节（旧图被原子替换）。
        assert path.read_bytes() == _MAP_BYTES
        # 调用顺序：装载旧图（取 target_files）→ run → 诊断吸收 →
        # 装载旧图与新图（守恒校验入参）。
        assert calls[:3] == ["load", "run", "note"]
        assert calls.count("load") == 3
        assert calls.count("validate") == 1
        # 台账事件键形。
        assert len(events) == 1
        ev = events[0]
        assert ev["action"] == "regenerate"
        assert ev["map"] == str(path)
        assert ev["trigger"] == "res://src/calc.gd"
        assert ev["ok"] is True
        assert isinstance(ev["wall_s"], float)
        # 重建路径的 run_measurement 调用形态：不传续新三元组/分片。
        kw = kwargs_seen[0]
        assert kw["test_attribution"] is True
        assert "timeout_s" not in kw

    def test_failure_records_and_returns_false(self, monkeypatch, tmp_path):
        from godot_qa_toolkit.measurement import orchestrator, recipe as rcp
        from godot_qa_toolkit.mutation import runner, truth_select as ts

        root = _make_project(tmp_path)
        calls: list = []
        kwargs_seen: list = []
        _patch_common(monkeypatch, ts, rcp, orchestrator, runner, calls,
                      kwargs_seen)

        def boom(*a, **k):
            raise RuntimeError("leg down")

        monkeypatch.setattr(orchestrator, "run_measurement", boom)
        monkeypatch.setattr(ts, "_REGENERATED", set())
        events: list = []
        monkeypatch.setattr(ts, "_record", lambda e: events.append(e))
        monkeypatch.setattr(ts, "load_map",
                            lambda p: {"target_files": ["calc.gd"],
                                       "arms": {"gut_full": {}}})
        monkeypatch.setattr(ts, "validate_refresh", lambda b, a: None)
        path = tmp_path / "map.json"
        path.write_bytes(b'{"stale": true}')
        ok = ts._regenerate(str(root), str(path), "res://src/calc.gd")
        assert ok is False
        assert len(events) == 1
        ev = events[0]
        assert ev["action"] == "regenerate"
        assert ev["ok"] is False
        assert "leg down" in ev["error"]
        # 失败路径旧图字节不变。
        assert path.read_bytes() == b'{"stale": true}'


class TestMapContractNamedEntry:
    """正门契约（随收口落地）：建图测量腿只经 map_contract 具名入口。

    本类在基点会因入口不存在而失败——属预期：它是收口后新契约的
    守卫面，与上方产物一致套件（基点已绿）互补。"""

    def test_entry_forwards_to_implementation(self, monkeypatch, tmp_path):
        from godot_qa_toolkit.mutation import map_contract as mc

        captured = {}

        def fake_impl(root, targets, recipe, **kw):
            captured.update(kw)
            captured["root"] = root
            captured["targets"] = targets
            captured["recipe"] = recipe
            return {"ok": True}

        import godot_qa_toolkit.mutation.map_generate as mg
        monkeypatch.setattr(mg, "measure_map_doc", fake_impl)
        got = mc.measure_map_doc(
            "/r", ["a.gd"], {"recipe_version": "x"},
            attribution_out="/tmp/o", timeout_s=30,
            intolerant_config={"a": 1}, renew_deadline=1.5,
            renew_budget_s=9, renew_budget_source="s",
            shard_width=3, gherkin_shards=2)
        assert got == {"ok": True}
        assert captured["root"] == "/r"
        assert captured["targets"] == ["a.gd"]
        assert captured["recipe"] == {"recipe_version": "x"}
        assert captured["attribution_out"] == "/tmp/o"
        assert captured["timeout_s"] == 30
        assert captured["intolerant_config"] == {"a": 1}
        assert captured["renew_deadline"] == pytest.approx(1.5)
        assert captured["renew_budget_s"] == 9
        assert captured["renew_budget_source"] == "s"
        assert captured["shard_width"] == 3
        assert captured["gherkin_shards"] == 2

    def test_generate_and_regenerate_reach_named_entry(self, monkeypatch,
                                                       tmp_path):
        """两条路径都只经具名入口触发测量腿（入口替身即足以走通全程）。"""
        from godot_qa_toolkit.mutation import map_contract as mc
        import godot_qa_toolkit.mutation.map_generate as mg
        from godot_qa_toolkit.mutation import truth_select as ts
        from godot_qa_toolkit.measurement import recipe as rcp

        root = _make_project(tmp_path)
        hits: list = []

        def fake_impl(r, targets, recipe, **kw):
            hits.append("entry")
            Path(kw["attribution_out"]).write_bytes(_MAP_BYTES)
            return {"arms": [{"arm": "gut_full", "test_failures": {}}]}

        monkeypatch.setattr(mg, "measure_map_doc", fake_impl)
        monkeypatch.setattr(mc, "measure_map_doc", fake_impl,
                            raising=False)
        # —— ensure_map（create/rebuild）路径（conftest 默认 off，显式
        # 设回 auto；地图落在默认位置）：
        monkeypatch.setenv(ts.ENV_MODE, "auto")
        monkeypatch.setattr(rcp, "build_recipe",
                            lambda root: ({"recipe_version": "x"}, None))
        monkeypatch.setattr(ts, "_intolerant_tests_config", lambda: None)
        monkeypatch.setattr(ts, "_build_gate_fail_reason",
                            lambda doc, annex=False: None)
        events: list = []
        monkeypatch.setattr(ts, "_record", lambda e: events.append(e))
        monkeypatch.setattr(ts, "load_map",
                            lambda p: {"target_files": ["calc.gd"],
                                       "arms": {"gut_full": {}}})
        out = ts.default_map_path(str(root))
        got = ts.ensure_map(str(root), [str(root / "calc.gd")],
                            timeout_s=None)
        assert got == out and Path(out).is_file()
        assert hits == ["entry"], "建图路径必须经具名入口"
        # —— _regenerate 路径：
        hits.clear()
        monkeypatch.setattr(ts, "_REGENERATED", set())
        monkeypatch.setattr(ts, "validate_refresh", lambda b, a: None)
        path = tmp_path / "m2.json"
        path.write_bytes(b'{"stale": true}')
        assert ts._regenerate(str(root), str(path),
                              "res://src/calc.gd") is True
        assert hits == ["entry"], "重建路径必须经具名入口"


def test_mode_off_short_circuits_before_any_trigger(monkeypatch, tmp_path):
    """mode=off 时 ensure_map 直接返回路径（零触发）——正门收口不改变
    开关短路语义。"""
    from godot_qa_toolkit.mutation import truth_select as ts

    monkeypatch.setattr(ts, "mode", lambda: "off")
    root = tmp_path / "proj"
    root.mkdir()
    got = ts.ensure_map(str(root), [], timeout_s=None)
    assert got == ts.map_path(str(Path(root).resolve()))
