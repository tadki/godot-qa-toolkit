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
