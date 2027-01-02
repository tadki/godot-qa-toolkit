"""SEE-1806 §SPEC-010：三层环境子键求值去重与写回批内去重。

单次默认求值同一源文件只哈希一次、``build_recipe`` 调用 0 次；写回一批
默认 provider 共享求值上下文（跨车道/臂每文件只哈希一次），自定义/打桩
``lk.env_subkey_provider`` 仍按 H-1 每 ``(arm, lane)`` 恰调一次。测试只用
公开名打桩。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from godot_qa_toolkit import digest
from godot_qa_toolkit import toolchain_face
from godot_qa_toolkit.attrmap import ledger_ingest as li
from godot_qa_toolkit.attrmap import ledger_key as lk
from godot_qa_toolkit.attrmap import ledger_store as ls
from godot_qa_toolkit.measurement import recipe

from tests.unit.attribution_fixtures import install_recipe


def _project(tmp_path: Path) -> Path:
    proj = tmp_path / "proj"
    proj.mkdir()
    install_recipe(proj)
    gut = proj / "addons" / "gut"
    gut.mkdir(parents=True, exist_ok=True)
    (gut / "plugin.cfg").write_text(
        '[plugin]\nname="Gut"\nversion="9.6.0"\n', encoding="utf-8")
    (gut / "gut.gd").write_text("extends Node\n", encoding="utf-8")
    (proj / "prod.gd").write_text(
        "extends Node\nfunc f() -> void:\n\tpass\n", encoding="utf-8")
    unit = proj / "tests" / "unit"
    unit.mkdir(parents=True, exist_ok=True)
    (unit / "test_a.gd").write_text(
        "extends GutTest\nfunc test_x() -> void:\n\tpass\n",
        encoding="utf-8")
    return proj


def _count_sha(monkeypatch) -> list:
    calls: list = []
    real = digest.sha256_file

    def _counting(path):
        calls.append(str(path))
        return real(path)

    monkeypatch.setattr(digest, "sha256_file", _counting)
    return calls


def _per_path(calls: list) -> dict:
    out: dict = {}
    for path in calls:
        out[path] = out.get(path, 0) + 1
    return out


def _writeback_doc(proj: Path) -> dict:
    test_ident = "res://tests/unit/test_a.gd::test_x"
    script_ident = "res://tests/unit/test_a.gd"
    return {
        "schema_version": "test-attribution/7",
        "report_recipe_hash": "x", "recipe_hash_pristine": "y",
        "project_root": str(proj), "identity": "res://s::t",
        "causal": {"enabled": False},
        "file_sha256": {"prod.gd": digest.sha256_file(proj / "prod.gd")},
        "target_files": ["prod.gd"],
        "tests_face": {"tests/unit/test_a.gd": digest.sha256_file(
            proj / "tests" / "unit" / "test_a.gd")},
        "instrumentable_lines": {"prod.gd": [2, 3]},
        "feature_sha256": {}, "test_verdicts": {},
        "identity_collisions": [], "notes": [],
        "arms": {"gut_full": {
            "tests": 1, "scripts": 1, "files": 1, "pairs": 2,
            "script_pairs": 1, "function_pairs": 0, "line_pairs": 2,
            "script_line_pairs": 1,
            "test_to_files": {test_ident: ["prod.gd"]},
            "test_to_functions": {},
            "script_to_files": {script_ident: ["prod.gd"]},
            "script_to_functions": {},
            "file_to_tests": {"prod.gd": [test_ident]},
            "file_to_scripts": {"prod.gd": [script_ident]},
            "test_to_lines": {test_ident: {"prod.gd": [2]}},
            "script_to_lines": {script_ident: {"prod.gd": [3]}},
            "line_to_tests": {"prod.gd": {"2": [test_ident],
                                          "3": [script_ident]}}}},
        "arms_state": {"gut_full": {"state": "valid", "bundles": 1,
                                    "pairs": 2, "probes_fired": 6,
                                    "vacuous": False}},
    }


class TestSpec010RecipeDedup:

    @pytest.mark.parametrize("arm", ["gut_full", "gherkin"])
    def test_single_eval_hashes_each_source_once_without_build_recipe(
            self, tmp_path, monkeypatch, arm):
        proj = _project(tmp_path)
        calls = _count_sha(monkeypatch)
        build_calls: list = []
        real_build = recipe.build_recipe

        def _counting_build(*args, **kwargs):
            build_calls.append(1)
            return real_build(*args, **kwargs)

        monkeypatch.setattr(recipe, "build_recipe", _counting_build)
        out = toolchain_face.env_subkeys(str(proj), arm, "test")
        # D-013（Owner 裁决 D）：公共层键集恰为三项（键集收紧同批改钉）
        assert set(out["common"]) == {"godot", "gqt_version", "autoloads"}
        assert build_calls == []
        per = _per_path(calls)
        assert per and max(per.values()) == 1, per
        if arm == "gherkin":
            harness = str(proj / "addons" / "gqt_gherkin" / "harness.gd")
            assert per.get(harness) == 1

    def test_default_env_subkey_provider_uses_three_layer_wrapper(
            self, tmp_path, monkeypatch):
        proj = _project(tmp_path)
        build_calls: list = []
        real_build = recipe.build_recipe

        def _counting_build(*args, **kwargs):
            build_calls.append(1)
            return real_build(*args, **kwargs)

        monkeypatch.setattr(recipe, "build_recipe", _counting_build)
        env = lk.env_subkey_provider(str(proj), "gut_full", "test")
        assert env == toolchain_face.env_subkeys(
            str(proj), "gut_full", "test")
        assert set(env) == {"common", "gut_full"}
        assert build_calls == []

    def test_control_provider_calling_build_recipe_twice_is_counted(
            self, tmp_path, monkeypatch):
        proj = _project(tmp_path)
        build_calls: list = []
        real_build = recipe.build_recipe

        def _counting_build(*args, **kwargs):
            build_calls.append(1)
            return real_build(*args, **kwargs)

        def _two_build_control(root, arm, lane):
            first, err1 = recipe.build_recipe(Path(root))
            second, err2 = recipe.build_recipe(Path(root))
            return {"ok": first is not None and second is not None,
                    "errors": [err1, err2]}

        monkeypatch.setattr(recipe, "build_recipe", _counting_build)
        env = _two_build_control(str(proj), "gut_full", "test")
        assert env == {"ok": True, "errors": [None, None]}
        assert len(build_calls) == 2

    def test_no_module_cache_between_calls(self, tmp_path, monkeypatch):
        proj = _project(tmp_path)
        calls = _count_sha(monkeypatch)
        first = toolchain_face.env_subkeys(str(proj), "gut_full", "test")
        first_count = len(calls)
        second = toolchain_face.env_subkeys(str(proj), "gut_full", "test")
        assert second == first
        assert first_count > 0, "扫描域失效：单次求值零哈希调用"
        assert len(calls) == 2 * first_count
        assert len(set(calls)) == first_count
        per = _per_path(calls)
        assert max(per.values()) == 2, per

    def test_writeback_default_provider_dedups_hash_per_file(
            self, tmp_path, monkeypatch):
        proj = _project(tmp_path)
        doc = _writeback_doc(proj)
        calls = _count_sha(monkeypatch)
        build_calls: list = []
        real_build = recipe.build_recipe

        def _counting_build(*args, **kwargs):
            build_calls.append(1)
            return real_build(*args, **kwargs)

        monkeypatch.setattr(recipe, "build_recipe", _counting_build)
        li.ingest_writeback(str(proj), None, doc, frozenset({"gut_full"}))
        per = _per_path(calls)
        assert per and max(per.values()) == 1, per
        assert build_calls == []
        # D-013：公共层不再读工具代码，env_subkey.py 不在被哈希文件之列
        assert not any(p.endswith("/measurement/env_subkey.py") for p in per)
        heads = ls.read_heads(str(proj))
        assert len(heads["method_heads"]) == 1
        assert len(heads["script_heads"]) == 1

    def test_writeback_custom_provider_called_once_per_slot(
            self, tmp_path, monkeypatch):
        proj = _project(tmp_path)
        doc = _writeback_doc(proj)
        calls: list = []
        real_prov = lk.env_subkey_provider

        def _counting_prov(root, arm, lane):
            calls.append((str(arm), str(lane)))
            return real_prov(root, arm, lane)

        monkeypatch.setattr(lk, "env_subkey_provider", _counting_prov)
        li.ingest_writeback(str(proj), None, doc, frozenset({"gut_full"}))
        assert sorted(calls) == [("gut_full", "script"),
                                 ("gut_full", "test")]
