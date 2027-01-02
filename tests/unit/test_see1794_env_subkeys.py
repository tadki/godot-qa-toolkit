"""SEE-1806 §SPEC-001：不进 key 的字段改了零过期。

说明文案、输出路径、窗口尺寸/注释、规则文件重排均不改账本记录 key 与
新鲜度；负控改 prefix / Autoload 路径必须过期；非 key 改动后 refresh 零
引擎且导出对齐现值。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from godot_qa_toolkit import toolchain_face
from godot_qa_toolkit.attrmap import ledger_gate
from godot_qa_toolkit.attrmap import ledger_ingest as li
from godot_qa_toolkit.attrmap import ledger_store as ls
from godot_qa_toolkit.attrmap import map_contract as mc
from tests.unit.attribution_fixtures import install_recipe
from tests.unit.test_see1794_ledger_projection import _doc

_SCOPE = {
    "production": {"include": [{"kind": "file", "value": "prod.gd"}]},
    "tests": {"exclude": [
        {"kind": "dir", "value": "tests/skipme", "reason": "slow tests"},
        {"kind": "feature", "value": "wip", "reason": "unfinished"},
    ]},
}

_PROJECT_GODOT = """config_version=5

[application]
config/name="Demo"

[display]
window/size/viewport_width=640

[autoload]
EventBus="*res://autoload/event_bus.gd"
"""


def _proj(tmp_path: Path) -> Path:
    proj = tmp_path / "proj"
    proj.mkdir()
    install_recipe(proj)
    (proj / "prod.gd").write_text(
        "extends Node\nfunc f() -> void:\n\tpass\n", encoding="utf-8")
    unit = proj / "tests" / "unit"
    unit.mkdir(parents=True, exist_ok=True)
    (unit / "test_a.gd").write_text(
        "extends GutTest\nfunc test_a() -> void:\n\tpass\n",
        encoding="utf-8")
    (proj / "project.godot").write_text(_PROJECT_GODOT, encoding="utf-8")
    (proj / ".gqt-scope.json").write_text(
        json.dumps(_SCOPE), encoding="utf-8")
    return proj


def _build(proj: Path) -> None:
    doc = _doc(
        proj,
        gut_idents=["res://tests/unit/test_a.gd::test_a"],
        script_idents=["res://tests/unit/test_a.gd"],
        gh_idents=["gherkin://feature/demo::s0"])
    li.ingest_writeback(str(proj), None, doc,
                        frozenset({"gut_full", "gherkin"}))


def _keys(proj: Path) -> dict:
    return {r["identity"]: r["key"] for r in ls.current_records(str(proj))}


def _env_fields(state: dict) -> set:
    return {m.get("field") for m in state["mismatches"]
            if m.get("kind") == "env_subkey"}


class TestSpec001EnvSubkeys:

    @pytest.mark.parametrize("arm", ["gut_full", "gherkin"])
    def test_non_key_fields_zero_expiry(self, tmp_path, arm):
        proj = _proj(tmp_path)
        _build(proj)
        base_env = toolchain_face.env_subkeys(str(proj), arm, "test")
        base_keys = _keys(proj)
        assert ledger_gate.records_state(str(proj))["fresh"] is True
        cfg = json.loads((proj / ".gutconfig.json").read_text())
        cfg.update({"output_dir": "res://.qa-cache/out",
                    "note": "reason text changed", "verbosity": 3})
        (proj / ".gutconfig.json").write_text(
            json.dumps(cfg), encoding="utf-8")
        scope = {
            "tests": {"exclude": [
                {"reason": "changed slow", "kind": "dir",
                 "value": "tests/skipme"},
                {"reason": "changed wip", "kind": "feature",
                 "value": "wip"}]},
            "production": {"include": [
                {"value": "prod.gd", "kind": "file"}]},
        }
        (proj / ".gqt-scope.json").write_text(
            json.dumps(scope), encoding="utf-8")
        pg = (proj / "project.godot").read_text(encoding="utf-8")
        pg = pg.replace("viewport_width=640", "viewport_width=1920")
        pg = pg.replace("[autoload]\n", "[autoload]\n; comment\n")
        (proj / "project.godot").write_text(pg, encoding="utf-8")
        assert ledger_gate.records_state(str(proj))["fresh"] is True
        assert toolchain_face.env_subkeys(
            str(proj), arm, "test") == base_env
        assert _keys(proj) == base_keys

    def test_key_fields_expire_negative_control(self, tmp_path):
        proj = _proj(tmp_path)
        _build(proj)
        cfg = json.loads((proj / ".gutconfig.json").read_text())
        cfg["prefix"] = "check_"
        (proj / ".gutconfig.json").write_text(
            json.dumps(cfg), encoding="utf-8")
        state = ledger_gate.records_state(str(proj))
        assert state["fresh"] is False
        assert "gut_full.gutconfig.prefix" in _env_fields(state)
        cfg["prefix"] = "test_"
        (proj / ".gutconfig.json").write_text(
            json.dumps(cfg), encoding="utf-8")
        pg = (proj / "project.godot").read_text(encoding="utf-8")
        (proj / "project.godot").write_text(
            pg.replace("res://autoload/event_bus.gd",
                       "res://autoload/other_bus.gd"),
            encoding="utf-8")
        state = ledger_gate.records_state(str(proj))
        assert state["fresh"] is False
        assert "common.autoloads.EventBus" in _env_fields(state)

    def test_non_key_change_refresh_zero_engine_and_export_aligned(
            self, tmp_path, monkeypatch):
        from godot_qa_toolkit.attrmap import map_generate

        proj = _proj(tmp_path)
        _build(proj)
        pg = (proj / "project.godot").read_text(encoding="utf-8")
        (proj / "project.godot").write_text(
            pg.replace("viewport_width=640", "viewport_width=1280"),
            encoding="utf-8")
        calls: list = []

        def _no_engine(*args, **kwargs):
            calls.append(args)
            raise AssertionError("零引擎路径不得拉起引擎")

        monkeypatch.setattr(map_generate, "measure_map_doc", _no_engine)
        out = mc.refresh(str(proj), [], timeout_s=60)
        assert out["fresh"] is True and out.get("already_fresh") is True
        assert calls == []
        map_file = proj / ".qa-cache" / "attribution-map.json"
        assert not map_file.is_file(), "B08-3a 原生闭环不再导出旧 attribution-map.json"
        st_after = mc.status(str(proj), [])
        assert st_after["fresh"] is True and st_after["present"] is True, st_after
        v_after = mc.view(str(proj))
        assert hasattr(v_after, "project_root") and "doc" not in vars(v_after)
