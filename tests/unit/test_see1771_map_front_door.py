"""SEE-1771 §SPEC-001 对照测试：建图/重建两条路径「走唯一正门后产物
一致」。

钉两条路径的可观察产物：地图文件字节、台账事件键形、stderr 提示、
run_measurement 透传 kwargs、调用顺序（run → 诊断吸收 → 装载）。
断言全部为行为断言（不打源码文本）。注意：map_build 在导入期绑定了
map_source 的若干名字，测试对这两层都打补丁（语义等价的缝迁移）。"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from godot_qa_toolkit.attrmap import map_build as amb
from godot_qa_toolkit.attrmap import map_source as ams


def _make_project(tmp_path: Path) -> Path:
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


def _patch_common(monkeypatch, rcp, orchestrator, calls, targets):
    """共用替身：run_measurement 落盘固定字节并登记调用序；诊断吸收
    原语（r5 后 = gutexec.diagnostics_ledger.merge_scope）打桩登记。"""
    from godot_qa_toolkit.gutexec import diagnostics_ledger as _dl
    monkeypatch.setattr(_dl, "merge_scope",
                        lambda src, dst: calls.append("note"))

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


def _patch_map_state(monkeypatch, calls):
    """地图状态读写补丁（ams/amb 双层：map_build 导入期绑定）。"""
    stub_doc = {"target_files": ["calc.gd"], "arms": {"gut_full": {}}}
    monkeypatch.setattr(ams, "load_map",
                        lambda p: calls.append("load") or dict(stub_doc))
    monkeypatch.setattr(amb, "_ensure_targets_exact",
                        lambda files: list(files))


class TestEnsureGenerateProductParity:
    """全量建图路径（auto create/rebuild）产物一致钉。"""

    def test_map_bytes_event_order_and_kwargs(self, monkeypatch, tmp_path,
                                              capfd):
        from godot_qa_toolkit.measurement import orchestrator, recipe as rcp

        root = _make_project(tmp_path)
        calls: list = []
        kwargs_seen: list = []
        _patch_common(monkeypatch, rcp, orchestrator, calls, kwargs_seen)
        _patch_map_state(monkeypatch, calls)
        monkeypatch.setattr(ams, "_build_gate_fail_reason",
                            lambda doc, annex=False: None)

        out = str(tmp_path / "map.json")
        got = amb._ensure_generate(str(root), out, [str(root / "calc.gd")],
                                   None, "create", None, 0.0,
                                   renew_deadline=123.5, renew_budget_s=60,
                                   renew_budget_source="derived",
                                   shard_width=6, gherkin_shards=4)
        assert got == out
        assert Path(out).read_bytes() == _MAP_BYTES
        assert not list(tmp_path.glob("*.attr-map.*")), "tmp 已清理"
        assert calls[:3] == ["run", "note", "load"]
        ev = calls and None
        # 台账事件经 _record 写入 map_source._LEDGER——读回验证键形。
        led = ams.ledger()["events"]
        assert len(led) == 1
        ev = led[0]
        assert ev["action"] == "create"
        assert ev["map"] == out
        assert ev["targets"] == 1
        assert ev["ok"] is True
        assert isinstance(ev["wall_s"], float)
        assert "reason" not in ev
        kw = kwargs_seen[0]
        assert kw["test_attribution"] is True
        assert kw["intolerant_config"] is None
        assert kw["renew_deadline"] == pytest.approx(123.5)
        assert kw["renew_budget_s"] == 60
        assert kw["renew_budget_source"] == "derived"
        assert kw["shard_width"] == 6
        assert kw["gherkin_shards"] == 4
        assert "timeout_s" not in kw
        err = capfd.readouterr().err
        assert "auto map build without uninstrumented baseline" in err

    def test_timeout_s_forwarded_as_int(self, monkeypatch, tmp_path):
        from godot_qa_toolkit.measurement import orchestrator, recipe as rcp

        root = _make_project(tmp_path)
        calls: list = []
        kwargs_seen: list = []
        _patch_common(monkeypatch, rcp, orchestrator, calls, kwargs_seen)
        _patch_map_state(monkeypatch, calls)
        monkeypatch.setattr(ams, "_build_gate_fail_reason",
                            lambda doc, annex=False: None)
        out = str(tmp_path / "map.json")
        amb._ensure_generate(str(root), out, [str(root / "calc.gd")], 30,
                             "rebuild", "forced_rebuild", 0.0)
        kw = kwargs_seen[0]
        assert kw["timeout_s"] == 30 and isinstance(kw["timeout_s"], int)


class TestRegenerateProductParity:
    """旧 schema 重建路径（auto 续新第一级）产物一致钉。"""

    def test_map_bytes_event_order(self, monkeypatch, tmp_path):
        from godot_qa_toolkit.measurement import orchestrator, recipe as rcp

        root = _make_project(tmp_path)
        calls: list = []
        kwargs_seen: list = []
        _patch_common(monkeypatch, rcp, orchestrator, calls, kwargs_seen)
        monkeypatch.setattr(ams, "_REGENERATED", set())
        monkeypatch.setattr(ams, "load_map",
                            lambda p: calls.append("load") or
                            {"target_files": ["calc.gd"],
                             "arms": {"gut_full": {}}})
        monkeypatch.setattr(ams, "validate_refresh",
                            lambda b, a: calls.append("validate"))
        path = tmp_path / "map.json"
        path.write_bytes(b'{"stale": true}')
        ok = amb._regenerate(str(root), str(path), "res://src/calc.gd")
        assert ok is True
        assert path.read_bytes() == _MAP_BYTES
        # 装载旧图（取 target_files）→ run → 吸收 → 装载×2（守恒入参）。
        assert calls[:4] == ["load", "run", "note", "load"]
        assert calls.count("load") == 3
        assert calls.count("validate") == 1
        led = ams.ledger()["events"]
        assert len(led) == 1
        ev = led[0]
        assert ev["action"] == "regenerate"
        assert ev["map"] == str(path)
        assert ev["trigger"] == "res://src/calc.gd"
        assert ev["ok"] is True
        kw = kwargs_seen[0]
        assert kw["test_attribution"] is True
        assert "timeout_s" not in kw

    def test_failure_records_and_returns_false(self, monkeypatch, tmp_path):
        from godot_qa_toolkit.measurement import orchestrator, recipe as rcp

        root = _make_project(tmp_path)
        calls: list = []
        kwargs_seen: list = []
        _patch_common(monkeypatch, rcp, orchestrator, calls, kwargs_seen)

        def boom(*a, **k):
            raise RuntimeError("leg down")

        monkeypatch.setattr(orchestrator, "run_measurement", boom)
        monkeypatch.setattr(ams, "_REGENERATED", set())
        monkeypatch.setattr(ams, "load_map",
                            lambda p: {"target_files": ["calc.gd"],
                                       "arms": {"gut_full": {}}})
        monkeypatch.setattr(ams, "validate_refresh", lambda b, a: None)
        path = tmp_path / "map.json"
        path.write_bytes(b'{"stale": true}')
        ok = amb._regenerate(str(root), str(path), "res://src/calc.gd")
        assert ok is False
        led = ams.ledger()["events"]
        assert len(led) == 1
        ev = led[0]
        assert ev["action"] == "regenerate"
        assert ev["ok"] is False
        assert "leg down" in ev["error"]
        assert path.read_bytes() == b'{"stale": true}'


class TestMapContractNamedEntry:
    """正门契约：建图测量腿只经 map_contract 具名入口（实现体
    attrmap/map_generate.measure_map_doc——run_measurement 单点）。"""

    def test_entry_forwards_to_implementation(self, monkeypatch, tmp_path):
        from godot_qa_toolkit.attrmap import map_contract as mc
        import godot_qa_toolkit.attrmap.map_generate as mg

        captured = {}

        def fake_impl(root, targets, recipe, **kw):
            captured.update(kw)
            captured["root"] = root
            captured["targets"] = targets
            captured["recipe"] = recipe
            return {"ok": True}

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
        assert captured["attribution_out"] == "/tmp/o"
        assert captured["timeout_s"] == 30
        assert captured["intolerant_config"] == {"a": 1}
        assert captured["renew_deadline"] == pytest.approx(1.5)
        assert captured["shard_width"] == 3
        assert captured["gherkin_shards"] == 2

    def test_generate_and_regenerate_reach_named_entry(self, monkeypatch,
                                                       tmp_path):
        """两条路径都只经具名入口触发测量腿（入口替身覆盖整条腿，
        包括其尾部的 G-R9 诊断吸收）。"""
        from godot_qa_toolkit.attrmap import map_contract as mc
        import godot_qa_toolkit.attrmap.map_generate as mg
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
        monkeypatch.setenv(ams.ENV_MODE, "auto")
        monkeypatch.setattr(rcp, "build_recipe",
                            lambda root: ({"recipe_version": "x"}, None))
        monkeypatch.setattr(ams, "load_map",
                            lambda p: {"target_files": ["calc.gd"],
                                       "arms": {"gut_full": {}}})
        monkeypatch.setattr(ams, "_build_gate_fail_reason",
                            lambda doc, annex=False: None)
        out = ams.default_map_path(str(root))
        got = amb.ensure_map(str(root), [str(root / "calc.gd")],
                             timeout_s=None)
        assert got == out and Path(out).is_file()
        assert hits == ["entry"], "建图路径必须经具名入口"
        hits.clear()
        monkeypatch.setattr(ams, "_REGENERATED", set())
        monkeypatch.setattr(ams, "validate_refresh", lambda b, a: None)
        monkeypatch.setattr(ams, "load_map",
                            lambda p: {"target_files": ["calc.gd"],
                                       "arms": {"gut_full": {}}})
        path = tmp_path / "m2.json"
        path.write_bytes(b'{"stale": true}')
        assert amb._regenerate(str(root), str(path),
                               "res://src/calc.gd") is True
        assert hits == ["entry"], "重建路径必须经具名入口"


def test_mode_off_short_circuits_before_any_trigger(monkeypatch, tmp_path):
    """mode=off 时 ensure_map 直接返回路径（零触发）。"""
    root = tmp_path / "proj"
    root.mkdir()
    got = amb.ensure_map(str(root), [], timeout_s=None)
    assert got == ams.map_path(str(Path(root).resolve()))
