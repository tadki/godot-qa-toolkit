"""SEE-1804 §SPEC-003：正向查询 ``query_targets``（源 → 目标及来源）。

实施计划 2.5：
- 与 ``query_consumers`` 第 1 跳互为转置：身份四轨（path/class_name/
  stem/autoload）+ 常量解析（``const``，与 ``path`` 并存）+ 动态目录
  兜底对称保留；
- 索引外目标（CSV、贴图等）``indexed`` 为假，来源是 ``path``/``const``；
- ``.tscn``/``.tres`` 返回全部 ``ext_resource``（挂载脚本 + 资源）；
- 源不在索引时 targets 空、reason ``unindexed_source``，与「什么都不
  引用」（reason None）区分；targets 按 res 排序、不含源自身、结果确定。
"""


from __future__ import annotations


from pathlib import Path

from godot_qa_toolkit.gdself import (
    build_index,
    query_consumers,
    query_targets,
)


def _write(root: Path, rel: str, text: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def _toy(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    (root / "autoload").mkdir(parents=True)
    (root / "systems").mkdir(parents=True)
    (root / "data").mkdir(parents=True)
    (root / "art").mkdir(parents=True)
    (root / "tests" / "unit").mkdir(parents=True)
    (root / "project.godot").write_text(
        "[application]\n[autoload]\n"
        'Bus="*res://autoload/bus.gd"\n', encoding="utf-8")
    _write(root, "autoload/bus.gd", "extends Node\n")
    _write(root, "systems/cargo.gd",
           "class_name CargoBox\nextends RefCounted\n")
    _write(root, "systems/heart.gd", "extends Node2D\n")
    (root / "data/potions.csv").write_text("key,value\n", encoding="utf-8")
    (root / "art/heart.png").write_bytes(b"png")
    _write(root, "tests/unit/test_path.gd",
           'var p = "res://systems/cargo.gd"\n')
    _write(root, "tests/unit/test_cn.gd", "var c: CargoBox\n")
    _write(root, "tests/unit/test_stem.gd", "var cargo = null\n")
    _write(root, "tests/unit/test_al.gd", 'var b = get_node("Bus")\n')
    _write(root, "systems/loader.gd",
           'const CARGO_SCRIPT := "res://systems/cargo.gd"\n'
           "func _mk():\n\treturn load(CARGO_SCRIPT).new()\n")
    _write(root, "tests/unit/test_dyn.gd",
           "func _mk(n):\n\treturn load(\"res://systems/%s.gd\" % n)\n")
    _write(root, "tests/unit/test_csv.gd",
           'const CSV := "res://data/potions.csv"\n'
           "func _row():\n\treturn load(CSV)\n")
    _write(root, "scenes/heart.tscn",
           '[gd_scene format=3]\n'
           '[ext_resource type="Script" '
           'path="res://systems/heart.gd" id="1"]\n'
           '[ext_resource type="Texture" path="res://art/heart.png" id="2"]\n')
    _write(root, "scenes/skin.tres",
           '[gd_resource type="Resource" format=3]\n'
           '[ext_resource type="Script" '
           'path="res://systems/cargo.gd" id="1"]\n'
           '[ext_resource type="Texture" path="res://art/heart.png" id="2"]\n')
    return root


# ---- 身份来源与常量来源 -------------------------------------------------------


class TestIdentityAndConstSources:
    def test_each_identity_source_reported(self, tmp_path):
        root = _toy(tmp_path)
        index = build_index(str(root))
        cases = {
            "res://tests/unit/test_path.gd": (["path"],
                                              "res://systems/cargo.gd"),
            "res://tests/unit/test_cn.gd": (["class_name"],
                                            "res://systems/cargo.gd"),
            # class_name 与 stem 分轨：CargoBox casefold 后是 cargobox，
            # 与文件名 stem cargo 不同词，二者才可各自单独命中
            "res://tests/unit/test_stem.gd": (["stem"],
                                              "res://systems/cargo.gd"),
            "res://tests/unit/test_al.gd": (["autoload"],
                                            "res://autoload/bus.gd"),
        }
        for src, (want, target) in cases.items():
            out = query_targets(str(root), src, index=index)
            entry = next(t for t in out["targets"] if t["res"] == target)
            assert entry["sources"] == want, (src, out["targets"])
            assert entry["indexed"] is True
            assert entry["kind"] == "gd"

    def test_const_load_reports_const_and_path(self, tmp_path):
        root = _toy(tmp_path)
        index = build_index(str(root))
        out = query_targets(str(root), "res://systems/loader.gd", index=index)
        entry = next(t for t in out["targets"]
                     if t["res"] == "res://systems/cargo.gd")
        assert entry["sources"] == ["const", "path"]

    def test_dynamic_dir_targets_listed_with_dynamic_source(self, tmp_path):
        root = _toy(tmp_path)
        index = build_index(str(root))
        out = query_targets(str(root), "res://tests/unit/test_dyn.gd",
                            index=index)
        entry = next(t for t in out["targets"]
                     if t["res"] == "res://systems/cargo.gd")
        assert entry["sources"] == ["dynamic"]


# ---- 索引外目标与场景资源 -----------------------------------------------------


class TestUnindexedAndSceneTargets:
    def test_csv_target_indexed_false_with_const_and_path(self, tmp_path):
        root = _toy(tmp_path)
        index = build_index(str(root))
        out = query_targets(str(root), "res://tests/unit/test_csv.gd",
                            index=index)
        entry = next(t for t in out["targets"]
                     if t["res"] == "res://data/potions.csv")
        assert entry["indexed"] is False
        assert entry["kind"] is None
        assert entry["sources"] == ["const", "path"]

    def test_tscn_returns_all_ext_resources(self, tmp_path):
        root = _toy(tmp_path)
        index = build_index(str(root))
        out = query_targets(str(root), "res://scenes/heart.tscn", index=index)
        got = {t["res"]: t for t in out["targets"]}
        assert set(got) == {"res://systems/heart.gd", "res://art/heart.png"}
        assert got["res://systems/heart.gd"]["indexed"] is True
        assert got["res://systems/heart.gd"]["kind"] == "gd"
        assert got["res://art/heart.png"]["indexed"] is False

    def test_tres_returns_all_ext_resources(self, tmp_path):
        root = _toy(tmp_path)
        index = build_index(str(root))
        out = query_targets(str(root), "res://scenes/skin.tres", index=index)
        got = {t["res"]: t for t in out["targets"]}
        assert set(got) == {"res://systems/cargo.gd", "res://art/heart.png"}
        assert got["res://systems/cargo.gd"]["kind"] == "gd"


# ---- 源侧纪律：自身排除、确定性、未索引源 ------------------------------------


class TestSourceSidedDiscipline:
    def test_unindexed_source_reports_unindexed_source(self, tmp_path):
        root = _toy(tmp_path)
        index = build_index(str(root))
        for src in ("res://data/potions.csv", "res://deleted.gd"):
            out = query_targets(str(root), src, index=index)
            assert out["targets"] == []
            assert out["unresolved"]["reason"] == "unindexed_source"

    def test_self_excluded_reason_none_and_results_stable(self, tmp_path):
        root = _toy(tmp_path)
        _write(root, "tests/unit/test_self.gd",
               'const ME := "res://tests/unit/test_self.gd"\n')
        index = build_index(str(root))
        out1 = query_targets(str(root), "res://tests/unit/test_self.gd",
                             index=index)
        out2 = query_targets(str(root), "res://tests/unit/test_self.gd",
                             index=index)
        assert out1 == out2
        assert out1["targets"] == []
        assert out1["unresolved"]["reason"] is None

    def test_targets_sorted_by_res(self, tmp_path):
        root = _toy(tmp_path)
        index = build_index(str(root))
        out = query_targets(str(root), "res://tests/unit/test_dyn.gd",
                            index=index)
        res_list = [t["res"] for t in out["targets"]]
        assert res_list == sorted(res_list)


# ---- 与 query_consumers 第 1 跳互为转置 ---------------------------------------


class TestTransposeOfFirstHop:
    def test_every_indexed_target_maps_back_to_source(self, tmp_path):
        root = _toy(tmp_path)
        index = build_index(str(root))
        tests_dir = root / "tests"
        for src in ("res://tests/unit/test_path.gd",
                    "res://tests/unit/test_al.gd",
                    "res://systems/loader.gd",
                    "res://tests/unit/test_dyn.gd"):
            tg = query_targets(str(root), src, index=index)
            assert tg["targets"], src
            for t in tg["targets"]:
                back = query_consumers(str(root), t["res"], tests_dir,
                                       index=index)
                hit = next(c for c in back["consumers"] if c["res"] == src)
                assert hit["sources"] == t["sources"], (src, t)
                assert hit["depth"] == 1
