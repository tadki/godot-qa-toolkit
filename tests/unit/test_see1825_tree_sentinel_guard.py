"""SEE-1825 扫描树哨兵自守单测：扫描器看不到真树时必须显式失败（Owner 2026-12-30 评论 01a2c57d-ccf4-7e93-8aa5-f2bbc4e58c2d 原话「原则一定要守住，就是必要且等价」；哨兵文件机制为 Leader 裁决）。"""

from __future__ import annotations  # gazelle:include_dep //:cat_src_all_info,//:cat_tests_all_info

from pathlib import Path

import pytest

from tests.support.lint_tree_guard import (
    require_tree_dir_has_sentinels,
    require_tree_sentinels,
)
from tests.unit import (
    lint_rules_see1658_s8,
    lint_rules_see1771,
    lint_rules_see1772,
    lint_rules_see1773,
    lint_rules_see1773_seam,
    lint_rules_see1796,
)

REPO = Path(__file__).parents[2]
DIGEST_REL = "src/godot_qa_toolkit/digest.py"
ENGINE_REL = "src/godot_qa_toolkit/gutexec/engine.py"


def test_require_tree_sentinels_accepts_str_path_tuple_and_backslash_items():
    items = [
        (DIGEST_REL, object()),
        Path("/runfiles/_main") / ENGINE_REL,
        "src\\godot_qa_toolkit\\cli.py",
    ]
    out = require_tree_sentinels(items, [DIGEST_REL, ENGINE_REL])
    assert out is items


def test_require_tree_sentinels_rejects_empty_with_count_and_missing():
    with pytest.raises(AssertionError) as ei:
        require_tree_sentinels([], [DIGEST_REL])
    msg = str(ei.value)
    assert "0" in msg and DIGEST_REL in msg


def test_require_tree_sentinels_rejects_missing_sentinel_only_names_missing():
    items = [DIGEST_REL, "src/godot_qa_toolkit/other.py"]
    with pytest.raises(AssertionError) as ei:
        require_tree_sentinels(items, [DIGEST_REL, ENGINE_REL])
    msg = str(ei.value)
    assert ENGINE_REL in msg and DIGEST_REL not in msg and "2" in msg


def test_require_tree_sentinels_requires_path_segment_boundary():
    with pytest.raises(AssertionError):
        require_tree_sentinels(["other_" + DIGEST_REL], [DIGEST_REL])


def test_require_tree_dir_has_sentinels_passes_on_real_repo_src_and_tools():
    require_tree_dir_has_sentinels(REPO / "src", ["godot_qa_toolkit/digest.py"])
    require_tree_dir_has_sentinels(REPO / "tools", ["lint/see1819_cap_rule.py"])


def test_require_tree_dir_has_sentinels_raises_on_empty_tmp_dir(tmp_path):
    with pytest.raises(AssertionError) as ei:
        require_tree_dir_has_sentinels(tmp_path, ["digest.py"])
    assert str(tmp_path) in str(ei.value) and "digest.py" in str(ei.value)


def test_require_tree_dir_has_sentinels_raises_on_missing_dir(tmp_path):
    absent = tmp_path / "absent_src"
    with pytest.raises(AssertionError):
        require_tree_dir_has_sentinels(absent, ["digest.py"])


def test_require_tree_dir_has_sentinels_raises_on_fake_src_wrong_files(tmp_path):
    fake_src = tmp_path / "src"
    fake_src.mkdir()
    (fake_src / "unrelated.py").write_text("x = 1\n", encoding="utf-8")
    with pytest.raises(AssertionError) as ei:
        require_tree_dir_has_sentinels(
            fake_src, ["godot_qa_toolkit/digest.py"])
    assert "godot_qa_toolkit/digest.py" in str(ei.value)


def test_real_lint_src_files_are_nonempty_with_sentinels():
    modules = (
        lint_rules_see1658_s8,
        lint_rules_see1771,
        lint_rules_see1772,
        lint_rules_see1773,
        lint_rules_see1796,
    )
    for mod in modules:
        files = mod.src_files()
        rels = {rel for rel, _tree in files}
        assert files and DIGEST_REL in rels and ENGINE_REL in rels, mod


def test_real_tree_line_counts_and_tests_files_contain_sentinels():
    counts = lint_rules_see1772.py_line_counts()
    count_rels = {rel for rel, _n in counts}
    assert counts and DIGEST_REL in count_rels and "tests/conftest.py" in count_rels
    test_rels = {rel for rel, _tree in lint_rules_see1773_seam.tests_files()}
    assert "tests/conftest.py" in test_rels
