"""SEE-1804 §SPEC-002：索引外目标按路径可查 + 零消费者原因区分。

实施计划 2.3/2.4：
- 目标不在索引（CSV 等未收录后缀、已删文件、点开头目录）时不再返回
  空：身份只剩路径，按路径精确匹配照常出消费者，且可继续向下展开；
- 未索引目标只按路径匹配（stem/class_name/autoload 三轨不参与）；
- 零消费者时「目标查不了」（``unindexed_target``）与「确实无人引用」
  （``no_tests`` / ``uid_literal``）分成不同原因值；
- 经公开 ``compute_invalidation`` 验证：已删 .gd 与改 CSV 的静态候选
  不再恒空。
"""


from __future__ import annotations


from pathlib import Path

from godot_qa_toolkit.gdself import build_index, query_consumers
from godot_qa_toolkit.map_decision import compute_invalidation


def _write(root: Path, rel: str, text: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def _toy(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    (root / "systems").mkdir(parents=True)
    (root / "tests" / "unit").mkdir(parents=True)
    (root / "project.godot").write_text("[application]\n", encoding="utf-8")
    (root / "data.csv").write_text("key,value\na,1\n", encoding="utf-8")
    _write(root, "systems/reader.gd",
           'const TABLE := "res://data.csv"\n'
           "func _row():\n\treturn load(TABLE)\n")
    _write(root, "tests/unit/test_reader.gd",
           'const R = preload("res://systems/reader.gd")\n')
    _write(root, "tests/unit/test_table.gd",
           'const T := "res://data.csv"\nfunc _load():\n\treturn load(T)\n')
    _write(root, "systems/orphan.gd", "extends RefCounted\n")
    _write(root, "scenes/heart.tscn",
           '[gd_scene format=3]\n'
           '[ext_resource type="Texture" path="res://art/heart.png" id="1"]\n')
    _write(root, "systems/dyn_csv.gd",
           "func _mk(n):\n\treturn load(\"res://tables/%s.csv\" % n)\n")
    return root


def _hits(out: dict) -> set[str]:
    return {c["res"] for c in out["consumers"]}


def _classes() -> dict:
    keys = ("test_changed", "test_new", "test_removed", "test_face_changed",
            "prod_changed", "prod_new", "prod_removed", "content_changed",
            "content_new", "content_removed", "feature_changed",
            "feature_new", "feature_removed", "untracked_removed", "unknown")
    return {k: [] for k in keys}


# ---- 未索引目标的路径匹配与闭包展开 ------------------------------------------


class TestUnindexedTargetByPath:
    def test_csv_target_finds_prod_and_test_two_hops(self, tmp_path):
        root = _toy(tmp_path)
        out = query_consumers(str(root), "res://data.csv", root / "tests")
        by = {c["res"]: c for c in out["consumers"]}
        assert set(by) == {"res://systems/reader.gd",
                           "res://tests/unit/test_reader.gd",
                           "res://tests/unit/test_table.gd"}
        assert by["res://systems/reader.gd"]["depth"] == 1
        assert by["res://systems/reader.gd"]["sources"] == ["const", "path"]
        assert by["res://tests/unit/test_table.gd"]["depth"] == 1
        assert by["res://tests/unit/test_reader.gd"]["depth"] == 2

    def test_unindexed_target_matches_by_path_only(self, tmp_path):
        root = _toy(tmp_path)
        _write(root, "systems/homonym.gd", "var data = 1\nvar csv = 2\n")
        out = query_consumers(str(root), "res://data.csv", root / "tests")
        assert "res://systems/homonym.gd" not in _hits(out)

    def test_scene_texture_referrer_found(self, tmp_path):
        root = _toy(tmp_path)
        out = query_consumers(str(root), "res://art/heart.png",
                              root / "tests")
        assert [c["res"] for c in out["consumers"]] == \
            ["res://scenes/heart.tscn"]
        assert out["consumers"][0]["sources"] == ["path"]

    def test_dynamic_fallback_applies_to_unindexed_target(self, tmp_path):
        root = _toy(tmp_path)
        out = query_consumers(str(root), "res://tables/potions.csv",
                              root / "tests")
        assert [c["res"] for c in out["consumers"]] == \
            ["res://systems/dyn_csv.gd"]
        assert out["consumers"][0]["sources"] == ["dynamic"]


# ---- 模拟删除（摘除内存索引节点，不删盘上文件） --------------------------------


class TestRemovedSimulatedByIndexRemoval:
    def test_node_removed_from_index_still_finds_referrers(self, tmp_path):
        root = _toy(tmp_path)
        _write(root, "systems/gone.gd", "extends RefCounted\n")
        _write(root, "tests/unit/test_gone.gd",
               'const G = preload("res://systems/gone.gd")\n')
        index = build_index(str(root))
        del index["files"]["res://systems/gone.gd"]
        out = query_consumers(str(root), "res://systems/gone.gd",
                              root / "tests", index=index)
        assert [c["res"] for c in out["consumers"]] == \
            ["res://tests/unit/test_gone.gd"]


# ---- 零消费者原因阶梯（公开 API 可达的两档） ----------------------------------


class TestZeroConsumerReasons:
    def test_unreferenced_unindexed_target_reports_unindexed(self, tmp_path):
        root = _toy(tmp_path)
        out = query_consumers(str(root), "res://nobody.csv", root / "tests")
        assert out["consumers"] == []
        assert out["unresolved"]["reason"] == "unindexed_target"

    def test_in_index_orphan_still_reports_no_tests(self, tmp_path):
        root = _toy(tmp_path)
        out = query_consumers(str(root), "res://systems/orphan.gd",
                              root / "tests")
        assert out["consumers"] == []
        assert out["unresolved"]["reason"] == "no_tests"


# ---- 经公开 compute_invalidation 的端到端验证 --------------------------------


class TestComputeInvalidationStaticCandidates:
    def test_removed_gd_and_csv_change_have_nonempty_candidates(
            self, tmp_path):
        root = _toy(tmp_path)
        _write(root, "systems/gone.gd", "extends RefCounted\n")
        _write(root, "tests/unit/test_gone.gd",
               'const G = preload("res://systems/gone.gd")\n')
        (root / "systems/gone.gd").unlink()
        index = build_index(str(root))
        classes = _classes()
        classes["prod_removed"] = ["systems/gone.gd"]
        classes["content_changed"] = ["data.csv"]
        inv = compute_invalidation(root, {"arms": {"gut_full": {}}},
                                   classes, index)
        # rerun 面的既有口径是脚本 basename（含 .gd 后缀）
        assert "test_gone.gd" in inv["rerun"]
        assert "test_table.gd" in inv["rerun"]
