"""SEE-1806 批 1 §SPEC-010：三层环境子键求值去重。

单次默认求值同一源文件只哈希一次、``build_recipe`` 调用 0 次；负控为旧
两面 provider 调用 ``build_recipe`` 2 次。测试只用公开名打桩。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from godot_qa_toolkit import digest
from godot_qa_toolkit import toolchain_face
from godot_qa_toolkit.attrmap import ledger_key as lk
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
        assert out["common"]["instrumentation_sha256"]
        assert build_calls == []
        per = _per_path(calls)
        assert per and max(per.values()) == 1, per
        if arm == "gherkin":
            harness = str(proj / "addons" / "gqt_gherkin" / "harness.gd")
            assert per.get(harness) == 1

    def test_old_two_face_provider_calls_build_recipe_twice(
            self, tmp_path, monkeypatch):
        proj = _project(tmp_path)
        build_calls: list = []
        real_build = recipe.build_recipe

        def _counting_build(*args, **kwargs):
            build_calls.append(1)
            return real_build(*args, **kwargs)

        monkeypatch.setattr(recipe, "build_recipe", _counting_build)
        env = lk.env_subkey_provider(str(proj), "gut_full", "test")
        assert set(env) == {"recipe_hash_pristine", "report_recipe_hash"}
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
