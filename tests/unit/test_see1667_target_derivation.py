"""SEE-1667 §SPEC-011（R-BUG-7）：git diff 派生目标跳过测试类文件。

派生按项目自己的 scope 分类过滤（`classify.gd_universe`，Zero discovery
——不做路径推断）：改过任一测试 `.gd` 后裸 `mutation` 不再把测试文件当
目标；只剩非生产文件时具名失败并列出被跳过文件（dry-run 走 plan_blocked
同一具名原因）；显式传入的非生产目标，宇宙门的 fix 文案不再建议
「refresh the map」（按构造不可能成功）。
"""


from __future__ import annotations

import json  # gazelle:include_dep //:cli_subproc_py_info
import subprocess

import pytest

from godot_qa_toolkit.attrmap import map_source as ams

from godot_qa_toolkit.cli import main as cli_main
from godot_qa_toolkit.cli import _git_diff_targets


def _toy_repo(tmp_path):
    root = tmp_path / "toy"
    root.mkdir()
    (root / "project.godot").write_text(
        'config_version=5\n\n[application]\n\nconfig/name="toy"\n',
        encoding="utf-8")
    (root / "calc.gd").write_text(
        "extends RefCounted\n\n\nfunc add(a: int, b: int) -> int:\n"
        "\treturn a + b\n", encoding="utf-8")
    (root / "tests").mkdir()
    (root / "tests" / "test_calc.gd").write_text(
        "extends GutTest\n\n\nfunc test_add() -> void:\n"
        "\tassert_eq(1, 1)\n", encoding="utf-8")
    (root / ".gutconfig.json").write_text(
        json.dumps({"dirs": ["res://tests"], "include_subdirs": True,
                    "prefix": "test_"}), encoding="utf-8")
    for argv in (
        ["init", "-q"], ["add", "-A"], ["-c", "user.name=t", "-c",
         "user.email=t@l", "commit", "-qm", "i"]):
        subprocess.run(["git", "-C", str(root), *argv], check=True,
                       capture_output=True)
    return root


def _touch(root, rel: str, text: str):
    p = root / rel
    p.write_text(p.read_text(encoding="utf-8") + text, encoding="utf-8")


def test_derivation_skips_test_file_when_product_also_changed(
        tmp_path, capsys):
    root = _toy_repo(tmp_path)
    _touch(root, "calc.gd", "\n# changed\n")
    _touch(root, "tests/test_calc.gd", "\n# changed\n")
    files = _git_diff_targets(str(root))
    assert files == ["calc.gd"]
    err = capsys.readouterr().err
    assert "tests/test_calc.gd" in err, "skipped file must be disclosed"


def test_derivation_only_non_production_named_failure(tmp_path):
    root = _toy_repo(tmp_path)
    _touch(root, "tests/test_calc.gd", "\n# changed\n")
    with pytest.raises(ValueError) as ei:
        _git_diff_targets(str(root))
    msg = str(ei.value)
    assert "outside the production scope universe" in msg
    assert "tests/test_calc.gd" in msg


def test_dry_run_only_non_production_plan_blocked_same_reason(
        tmp_path, capsys):
    root = _toy_repo(tmp_path)
    _touch(root, "tests/test_calc.gd", "\n# changed\n")
    rc = cli_main(["mutation", "--dry-run", "--project-root", str(root)])
    doc = json.loads(capsys.readouterr().out)
    assert rc == 1
    assert doc["summary"]["error"] == "plan_blocked"
    hit = [p for p in doc["summary"]["plan"]["problems"]
           if p["code"] == "mutation_targets_missing"]
    assert hit
    assert "tests/test_calc.gd" in hit[0]["evidence"]["reason"]


def _map_fixture(tmp_path, monkeypatch):
    """预存映射只绑 src/other.gd；scope 规则的生产宇宙 = src/ 目录 +
    data/bulk.gd。src/a.gd：宇宙内未绑定（refresh 可救）；
    tests/test_x.gd：宇宙外非生产文件（refresh 按构造不可能救）。"""
    monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
    from godot_qa_toolkit.attrmap import ledger_store as ls
    from godot_qa_toolkit.digest import sha256_file

    root = tmp_path / "proj"
    (root / "src").mkdir(parents=True)
    (root / "src" / "a.gd").write_text("extends RefCounted\n",
                                       encoding="utf-8")
    (root / "src" / "other.gd").write_text("extends RefCounted\n",
                                           encoding="utf-8")
    (root / "data").mkdir()
    (root / "data" / "bulk.gd").write_text("extends RefCounted\n",
                                           encoding="utf-8")
    (root / "tests").mkdir()
    (root / "tests" / "test_x.gd").write_text("extends GutTest\n",
                                              encoding="utf-8")
    (root / ".gqt-scope.json").write_text(json.dumps(
        {"production": {"include": [
            {"kind": "dir", "value": "src"},
            {"kind": "file", "value": "data/bulk.gd"},
        ]}}), encoding="utf-8")
    # B08-1 等价适配：账本供面（target_files 仅注册 other.gd——与旧 doc
    # target_files 语义同构；tests_face 注册 test_x 但零记录，
    # _missing_gut 的「注册 sha==盘上 sha」分支豁免 → fresh 不破）。
    root_s = str(root)
    ls.put_records(root_s, [], meta_updates={
        "arms_state": {"gut_full": {"state": "valid",
                                    "invalid_reason": None,
                                    "bundles": 1, "pairs": 0,
                                    "probes_fired": 12, "vacuous": False}},
        "file_sha256": {"src/other.gd": sha256_file(root / "src/other.gd")},
        "tests_face": {"tests/test_x.gd": sha256_file(
            root / "tests/test_x.gd")},
        "feature_sha256": {}})
    ls.merge_heads(root_s, {"target_files": ["src/other.gd"],
                            "instrumentable_lines": {"src/other.gd": [2, 3]},
                            "file_identities": {}})
    from godot_qa_toolkit.mutation import truth_select as ts
    del ts
    ams._fresh_recipe_hash.cache_clear()
    return root


def test_gate_guidance_refresh_suggested_for_universe_target(tmp_path, monkeypatch):
    from godot_qa_toolkit.attrmap.map_source import MutationSelectionError
    from godot_qa_toolkit.mutation.truth_select import resolve_selection

    root = _map_fixture(tmp_path, monkeypatch)
    # src/a.gd 在生产宇宙（rules include）但映射未绑定 → refresh 指引保留
    with pytest.raises(MutationSelectionError) as ei:
        resolve_selection(str(root), str(root / "src" / "a.gd"))
    assert "target_not_in_map_universe" in str(ei.value)
    assert "refresh the map" in str(ei.value.detail or "")


def test_gate_guidance_names_non_production_instead_of_refresh(tmp_path, monkeypatch):
    from godot_qa_toolkit.attrmap.map_source import MutationSelectionError
    from godot_qa_toolkit.mutation.truth_select import resolve_selection

    root = _map_fixture(tmp_path, monkeypatch)
    # tests/test_x.gd 是宇宙外非生产文件：refresh 按构造不可能成功——
    # 文案必须指向「production scope universe」而非 refresh the map。
    with pytest.raises(MutationSelectionError) as ei:
        resolve_selection(str(root), str(root / "tests" / "test_x.gd"))
    assert "target_not_in_map_universe" in str(ei.value)
    detail = str(ei.value.detail or "")
    assert "outside the project's production scope universe" in detail
    assert "refresh the map so the target enters" not in detail
