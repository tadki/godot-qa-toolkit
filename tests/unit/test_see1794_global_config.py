"""SEE-1806 §SPEC-003（本批只含全局子键部分）：公共层配置变化让全部
记录过期。

Godot 版本、同版本不同二进制路径、同路径不同二进制内容、GQT 版本、
插桩代码摘要、Autoload 映射变化均使全部记录过期；非 key 字段零过期作
对照。范围差集部分批 5 追加到本文件。"""

from __future__ import annotations

import importlib.metadata
import json
from pathlib import Path

import pytest

from godot_qa_toolkit import digest
from godot_qa_toolkit.attrmap import ledger_gate
from godot_qa_toolkit.attrmap import ledger_store as ls
from godot_qa_toolkit.gutexec import version_probe
from tests.unit.test_see1794_env_subkeys import _build, _keys, _proj

_VERSION_OUT = "4.6.2-stable.official.stub"


def _stub_bin(path: Path, extra: str = "") -> Path:
    body = ('#!/bin/sh\nif [ "$1" = "--version" ]; then '
            f'echo "{_VERSION_OUT}"; exit 0; fi\n'
            f"{extra}exit 0\n")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)
    return path


def _all_ids(proj: Path) -> set:
    return set(_keys(proj))


class TestSpec003GlobalConfig:

    @pytest.mark.parametrize("drift", [
        "godot_version", "godot_path", "godot_content", "gqt_version",
        "instrumentation", "autoloads"])
    def test_global_change_expires_all_records(self, tmp_path, monkeypatch,
                                              drift):
        proj = _proj(tmp_path)
        bin_a = bin_b = None
        if drift in ("godot_path", "godot_content"):
            bin_a = _stub_bin(tmp_path / "bin_a" / "godot")
            bin_b = _stub_bin(tmp_path / "bin_b" / "godot")
            monkeypatch.setenv("GQT_GODOT_BIN", str(bin_a))
        _build(proj)
        ids = _all_ids(proj)
        assert ledger_gate.records_state(str(proj))["fresh"] is True
        expect_field = {
            "godot_version": "common.godot.version",
            "godot_path": "common.godot.path",
            "godot_content": "common.godot.sha256",
            "gqt_version": "common.gqt_version",
            "instrumentation": "common.instrumentation_sha256",
            "autoloads": "common.autoloads.EventBus",
        }[drift]
        if drift == "godot_version":
            monkeypatch.setattr(
                version_probe, "godot_version_probe",
                lambda _bin, timeout_s=60: (0, "4.9.0-stable\n", ""))
        elif drift == "godot_path":
            monkeypatch.setenv("GQT_GODOT_BIN", str(bin_b))
        elif drift == "godot_content":
            bin_a.write_text(bin_a.read_text(encoding="utf-8")
                             + "# content v2\n", encoding="utf-8")
            bin_a.chmod(0o755)
        elif drift == "gqt_version":
            real = importlib.metadata.version
            monkeypatch.setattr(
                importlib.metadata, "version",
                lambda name: "9.9.9" if name == "godot-qa-toolkit"
                else real(name))
        elif drift == "instrumentation":
            real = digest.sha256_file

            def _drift_sha(path):
                if Path(path).name == "env_subkey.py" \
                        and "measurement" in Path(path).parts:
                    return "drifted-instrumentation-sha"
                return real(path)

            monkeypatch.setattr(digest, "sha256_file", _drift_sha)
        else:
            pg = (proj / "project.godot").read_text(encoding="utf-8")
            (proj / "project.godot").write_text(
                pg.replace("res://autoload/event_bus.gd",
                           "res://autoload/other_bus.gd"), encoding="utf-8")
        state = ledger_gate.records_state(str(proj))
        assert state["fresh"] is False
        assert {str(s["identity"]) for s in state["stale_records"]} == ids
        fields = {m.get("field") for m in state["mismatches"]
                  if m.get("kind") == "env_subkey"}
        assert expect_field in fields, fields
        if drift == "godot_path":
            assert "common.godot.sha256" not in fields
        if drift == "godot_content":
            assert "common.godot.path" not in fields

    def test_non_key_fields_zero_expiry_contrast(self, tmp_path):
        proj = _proj(tmp_path)
        _build(proj)
        before_heads = ls.read_heads(str(proj))
        before_keys = _keys(proj)
        pg = (proj / "project.godot").read_text(encoding="utf-8")
        pg = pg.replace("viewport_width=640", "viewport_width=1440")
        pg = pg.replace("[autoload]\n", "[autoload]\n; note\n")
        (proj / "project.godot").write_text(pg, encoding="utf-8")
        assert ledger_gate.records_state(str(proj))["fresh"] is True
        assert _keys(proj) == before_keys
        after_heads = ls.read_heads(str(proj))
        for table in ("method_heads", "script_heads"):
            assert after_heads[table] == before_heads[table]


class TestSpec003ScopeDiff:

    def _stub_measure(self, calls: dict, files_ext: list):
        def _stub(root, targets, recipe, *, attribution_out,
                  timeout_s=None, **kw):
            calls["measure"] = calls.get("measure", 0) + 1
            calls.setdefault("targets", []).append(
                [Path(str(t)).name for t in targets])
            doc = json.loads(json.dumps(
                __import__("godot_qa_toolkit.attrmap.ledger_projection",
                           fromlist=["project_legacy_doc"]
                           ).project_legacy_doc(str(root))))
            doc["target_files"] = list(files_ext)
            doc["file_sha256"] = {
                k: digest.sha256_file(Path(root) / k) for k in files_ext
                if (Path(root) / k).is_file()}
            doc["production_content_sha256"] = dict(doc["file_sha256"])
            doc["instrumentable_lines"] = {k: [2, 3] for k in files_ext}
            Path(attribution_out).write_text(
                json.dumps(doc, ensure_ascii=False), encoding="utf-8")
            return {"mode": "full"}
        return _stub

    def test_scope_removed_zero_engine_cleans_records(
            self, tmp_path, monkeypatch):
        from godot_qa_toolkit.attrmap import map_contract as mc
        from godot_qa_toolkit.attrmap import map_generate

        monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "1")
        proj = _proj(tmp_path)
        (proj / "prod2.gd").write_text(
            "extends Node\nfunc h() -> void:\n\tpass\n", encoding="utf-8")
        scope = json.loads((proj / ".gqt-scope.json").read_text())
        scope["production"]["include"].append(
            {"kind": "file", "value": "prod2.gd"})
        (proj / ".gqt-scope.json").write_text(json.dumps(scope),
                                              encoding="utf-8")
        _build(proj)
        # 再并入 prod2（新增测一次）
        calls: dict = {}
        monkeypatch.setattr(map_generate, "measure_map_doc",
                            self._stub_measure(calls,
                                               ["prod.gd", "prod2.gd"]))
        out = mc.refresh(str(proj), [], timeout_s=60)
        assert out["fresh"] is True
        assert calls["measure"] == 1
        keys_before = _keys(proj)
        # 移出 prod2：零引擎清记录
        scope["production"]["include"] = [
            e for e in scope["production"]["include"]
            if e.get("value") != "prod2.gd"]
        (proj / ".gqt-scope.json").write_text(json.dumps(scope),
                                              encoding="utf-8")
        keys_after_removed = set(keys_before)
        calls2 = {"measure": 0}

        def _no(*a, **k):
            calls2["measure"] += 1
            raise AssertionError("移出不得拉起测量/全量")

        monkeypatch.setattr(map_generate, "measure_map_doc", _no)
        from godot_qa_toolkit.measurement import increment as incr_mod

        def _no_incr(*a, **k):
            raise AssertionError("移出不得拉起增量")

        monkeypatch.setattr(incr_mod, "run_attribution_increment", _no_incr)
        from godot_qa_toolkit.attrmap import map_status

        st = map_status.status(str(proj), [])
        assert st["fresh"] is False
        assert any(m.get("kind") == "target_diff"
                   and m.get("file") == "prod2.gd"
                   for m in st["mismatches"]), st["mismatches"]
        out2 = mc.refresh(str(proj), [], timeout_s=60)
        assert out2["fresh"] is True
        assert calls2["measure"] == 0
        heads = ls.read_heads(str(proj))
        assert "prod2.gd" not in heads["target_files"]
        assert "prod2.gd" not in heads["instrumentable_lines"]
        assert "prod2.gd" not in heads["meta"]["file_sha256"]
        assert "prod2.gd" not in heads["meta"]["production_content_sha256"]
        # 记录与导出图不再含 prod2.gd；无关记录 key/指针不变
        unrelated = [i for i in keys_before
                     if not i.startswith("res://tests/unit/test_a.gd")]
        assert all(_keys(proj).get(i) == keys_before[i]
                   for i in unrelated), "无关记录 key 不变"
        exported = json.loads(
            (proj / ".qa-cache" / "attribution-map.json").read_text(
                encoding="utf-8"))
        assert "prod2.gd" not in exported["file_sha256"]
        assert "prod2.gd" not in exported["arms"]["gut_full"]["test_to_lines"].get(
            "res://tests/unit/test_a.gd::test_a", {})

    def test_scope_added_measures_only_new_file(
            self, tmp_path, monkeypatch):
        from godot_qa_toolkit.attrmap import map_contract as mc
        from godot_qa_toolkit.attrmap import map_generate

        monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "1")
        proj = _proj(tmp_path)
        _build(proj)
        keys_before = _keys(proj)
        (proj / "prod3.gd").write_text(
            "extends Node\nfunc k() -> void:\n\tpass\n", encoding="utf-8")
        scope = json.loads((proj / ".gqt-scope.json").read_text())
        scope["production"]["include"].append(
            {"kind": "file", "value": "prod3.gd"})
        (proj / ".gqt-scope.json").write_text(json.dumps(scope),
                                              encoding="utf-8")
        calls: dict = {}
        monkeypatch.setattr(map_generate, "measure_map_doc",
                            self._stub_measure(calls,
                                               ["prod.gd", "prod3.gd"]))
        from godot_qa_toolkit.measurement import increment as incr_mod

        def _no_incr(*a, **k):
            raise AssertionError("纯 T added 不得走增量腿")

        monkeypatch.setattr(incr_mod, "run_attribution_increment", _no_incr)
        out = mc.refresh(str(proj), [], timeout_s=60)
        assert out["fresh"] is True
        assert calls["measure"] == 1
        assert calls["targets"] == [["prod3.gd"]], calls["targets"]
        heads = ls.read_heads(str(proj))
        assert "prod3.gd" in heads["target_files"]
        assert "prod3.gd" in heads["instrumentable_lines"]
        # 无关记录 key 与指针不变（并入新文件行事实者仅 key 可能变）
        assert "res://tests/unit/test_a.gd" in keys_before
        assert _keys(proj).get("res://tests/unit/test_a.gd") is not None

    def test_scope_reason_change_zero_expiry_and_tests_exclude_arm_only(
            self, tmp_path, monkeypatch):
        from godot_qa_toolkit.attrmap import map_contract as mc

        monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "1")
        proj = _proj(tmp_path)
        _build(proj)
        before_heads = ls.read_heads(str(proj))
        before_keys = _keys(proj)
        scope = json.loads((proj / ".gqt-scope.json").read_text())
        scope["tests"]["exclude"][0]["reason"] = "changed reason text"
        (proj / ".gqt-scope.json").write_text(json.dumps(scope),
                                              encoding="utf-8")
        assert ledger_gate.records_state(str(proj))["fresh"] is True
        assert _keys(proj) == before_keys
        assert ls.read_heads(str(proj))["target_files"] == \
            before_heads["target_files"]
        # tests.exclude 值变化 → 对应臂记录过期，不产生生产差集
        scope["tests"]["exclude"].append(
            {"kind": "dir", "value": "tests/other", "reason": "x"})
        (proj / ".gqt-scope.json").write_text(json.dumps(scope),
                                              encoding="utf-8")
        st = ledger_gate.records_state(str(proj))
        assert any(m.get("kind") == "env_subkey"
                   for m in st["mismatches"]), st["mismatches"]
        assert not any(m.get("kind") == "target_diff"
                       for m in st["mismatches"])
        assert st["targets"] == {"added": [], "removed": [], "recheck": []}

    def test_scope_and_expiry_combo_records_processed_once(
            self, tmp_path, monkeypatch):
        from godot_qa_toolkit.attrmap import map_contract as mc
        from godot_qa_toolkit.attrmap import map_generate

        monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "1")
        proj = _proj(tmp_path)
        _build(proj)
        (proj / "prod4.gd").write_text(
            "extends Node\nfunc m() -> void:\n\tpass\n", encoding="utf-8")
        scope = json.loads((proj / ".gqt-scope.json").read_text())
        scope["production"]["include"].append(
            {"kind": "file", "value": "prod4.gd"})
        (proj / ".gqt-scope.json").write_text(json.dumps(scope),
                                              encoding="utf-8")
        tb = proj / "tests" / "unit" / "test_a.gd"
        tb.write_text(tb.read_text(encoding="utf-8") + "# drift\n",
                      encoding="utf-8")
        calls: dict = {}
        monkeypatch.setattr(map_generate, "measure_map_doc",
                            self._stub_measure(calls,
                                               ["prod.gd", "prod4.gd"]))

        def _stub_incr(project_root, targets, recipe, baseline_path,
                       changed_files, out_path, *, plan=None, **kw):
            calls["incr"] = calls.get("incr", 0) + 1
            base = json.loads(Path(baseline_path).read_text(
                encoding="utf-8"))
            base["increment"] = {
                "mode": "incremental", "reason": None, "changed_files": {},
                "rerun_scripts": ["test_a.gd"], "dropped_scripts": [],
                "rerun_sources": {}, "gherkin_rerun_features": [],
                "gherkin_dropped_features": [], "increments_since_full": 1,
                "event_counts_stale": True, "arm_exec_s": 0.0,
                "gherkin_leg_exec_s": 0.0, "rerun_executions": []}
            Path(out_path).write_text(json.dumps(base, ensure_ascii=False),
                                      encoding="utf-8")
            return {"mode": "incremental"}

        from godot_qa_toolkit.measurement import increment as incr_mod

        monkeypatch.setattr(incr_mod, "run_attribution_increment",
                            _stub_incr)
        writes: dict = {}
        real_ingest = __import__(
            "godot_qa_toolkit.attrmap.ledger_ingest",
            fromlist=["ingest_writeback"]).ingest_writeback

        def _counting(root, before, after, full_arms, **kw):
            writes["n"] = writes.get("n", 0) + 1
            return real_ingest(root, before, after, full_arms, **kw)

        from godot_qa_toolkit.attrmap import ledger_ingest as li

        monkeypatch.setattr(li, "ingest_writeback", _counting)
        out = mc.refresh(str(proj), [], timeout_s=60)
        assert out["fresh"] is True
        assert calls["measure"] == 1 and calls["incr"] == 1
        assert "scope_diff" in out
        assert out["scope_diff"]["added"] == ["prod4.gd"]
        assert writes["n"] >= 1
