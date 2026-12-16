"""SEE-1756 A4：.tscn 名字清单移出身份包——boot_wiring_hash 只含规范化
project.godot 与 autoload/**/*.gd 相对路径排序集。

钉死的语义：
- tests 树新增/删除 `.tscn` 字面量引用，boot_wiring_hash 不变（不再触发
  全量账本更换——P2 修复）；
- project.godot 规范化行或 autoload 清单变化，boot_wiring_hash 变。
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from godot_qa_toolkit.mutation.identity import boot_wiring_hash

PG = "[application]\nconfig/name=\"p\"\n\n[autoload]\nSvc=\"*res://autoload/svc.gd\"\n"


def _proj(tmp_path, *, pg=PG, autoload=("autoload/svc.gd",)):
    root = tmp_path / "proj"
    (root / "autoload").mkdir(parents=True, exist_ok=True)
    (root / "project.godot").write_text(pg, encoding="utf-8")
    for rel in autoload:
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("extends Node\n", encoding="utf-8")
    return root


class TestTscnListOutOfIdentityPack:
    def test_new_scene_reference_does_not_change_hash(self, tmp_path):
        root = _proj(tmp_path)
        h1 = boot_wiring_hash(str(root))
        tests = root / "tests"
        tests.mkdir()
        (tests / "test_a.gd").write_text(
            'extends GutTest\nvar s = preload("res://scenes/main.tscn")\n',
            encoding="utf-8")
        h2 = boot_wiring_hash(str(root))
        assert h1 == h2, "tests 树新增 .tscn 引用不得改变 boot_wiring_hash"

    def test_removed_scene_reference_does_not_change_hash(self, tmp_path):
        root = _proj(tmp_path)
        tests = root / "tests"
        tests.mkdir()
        (tests / "test_a.gd").write_text(
            'extends GutTest\nvar s = preload("res://scenes/main.tscn")\n',
            encoding="utf-8")
        h1 = boot_wiring_hash(str(root))
        (tests / "test_a.gd").unlink()
        h2 = boot_wiring_hash(str(root))
        assert h1 == h2, "tests 树删除 .tscn 引用不得改变 boot_wiring_hash"

    def test_project_godot_change_changes_hash(self, tmp_path):
        root = _proj(tmp_path)
        h1 = boot_wiring_hash(str(root))
        (root / "project.godot").write_text(
            PG.replace("config/name=\"p\"", "config/name=\"q\""),
            encoding="utf-8")
        h2 = boot_wiring_hash(str(root))
        assert h1 != h2

    def test_autoload_set_change_changes_hash(self, tmp_path):
        root = _proj(tmp_path)
        h1 = boot_wiring_hash(str(root))
        (root / "autoload" / "extra.gd").write_text("extends Node\n",
                                                    encoding="utf-8")
        h2 = boot_wiring_hash(str(root))
        assert h1 != h2

    def test_scene_content_change_does_not_change_hash(self, tmp_path):
        """场景内容不在身份包里——它由位点身份的场景哈希承接（C3）。"""
        root = _proj(tmp_path)
        (root / "tests").mkdir()
        (root / "tests" / "test_a.gd").write_text(
            'extends GutTest\nvar s = preload("res://scenes/main.tscn")\n',
            encoding="utf-8")
        h1 = boot_wiring_hash(str(root))
        (root / "tests" / "test_a.gd").write_text(
            'extends GutTest\nvar s = preload("res://scenes/other.tscn")\n',
            encoding="utf-8")
        h2 = boot_wiring_hash(str(root))
        assert h1 == h2
