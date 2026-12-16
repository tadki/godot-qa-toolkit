"""SEE-1756 C1/C2：击杀证书检查范围收窄 + 动态调用拒签细化。

C1：证书指纹 = 击杀测试函数体 + 它调到的本脚本辅助函数与钩子 + 它们的
外部依赖——同脚本其它测试函数体彻底退出指纹（P3 修复：KOL 79 个测试
脚本不再连坐）。
C2：只拒「目标是测试脚本自身」的动态调用；接收者静态可定为有类型产品
对象且目标名是字面量时放行；接收者无类型 / 目标名运行时拼的仍不签。
不确定就不签（fail-safe 只偏向重跑）。
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from godot_qa_toolkit.mutation.identity import (
    CERT_SCHEMA,
    killer_body_sha1,
)

SCRIPT = (
    "extends GutTest\n"
    "\n"
    "var svc: ScoreService\n"
    "\n"
    "func before_all():\n"
    "\tsvc = autofree(ScoreService.new())\n"
    "\n"
    "func _helper(x: int) -> int:\n"
    "\treturn svc.call(\"bump\", x)\n"
    "\n"
    "func test_kills():\n"
    "\tassert_eq(_helper(1), 2)\n"
    "\n"
    "func test_other_dynamic():\n"
    "\tvar c := Callable(self, \"nope\")\n"
    "\tself.call_deferred(\"whatever\")\n"
    "\tassert_true(true)\n"
)


def _sha(root, res="res://calc_test.gd", test="test_kills"):
    return killer_body_sha1(str(root), res, test)


def _proj(tmp_path, text=SCRIPT, name="calc_test.gd"):
    root = tmp_path / "proj"
    root.mkdir(parents=True, exist_ok=True)
    (root / name).write_text(text, encoding="utf-8")
    return root


class TestScopeNarrowing:
    def test_sibling_dynamic_calls_no_longer_block_cert(self, tmp_path):
        """别的测试里的 Callable/call_deferred 不再影响击杀测试签证书。"""
        root = _proj(tmp_path)
        sha = _sha(root)
        assert sha is not None, (
            "同脚本其它测试的动态调用不得连坐拒签")

    def test_sibling_multiline_string_no_longer_blocks(self, tmp_path):
        text = SCRIPT.replace(
            "\tassert_true(true)\n",
            "\tvar doc := \"\"\"\nline zero col\n\"\"\"\n\tassert_true(true)\n")
        root = _proj(tmp_path, text)
        assert _sha(root) is not None

    def test_helper_change_invalidates_cert(self, tmp_path):
        """击杀测试调到的辅助函数变了 → 指纹变（证书失效方向）。"""
        root = _proj(tmp_path)
        sha1 = _sha(root)
        root2 = _proj(tmp_path, SCRIPT.replace("return svc.call(\"bump\", x)",
                                               "return svc.call(\"add\", x)"))
        sha2 = _sha(root2)
        assert sha1 != sha2

    def test_uncalled_helper_change_does_not_invalidate(self, tmp_path):
        """击杀测试没调到的辅助函数变了 → 指纹不变（收窄的本质）。"""
        text = SCRIPT + (
            "\n"
            "func _unused_helper(y: int) -> int:\n"
            "\treturn y * 2\n")
        root1 = _proj(tmp_path, text)
        sha1 = killer_body_sha1(str(root1), "res://calc_test.gd", "test_kills")
        text2 = text.replace("return y * 2", "return y * 3")
        root2 = _proj(tmp_path, text2)
        sha2 = killer_body_sha1(str(root2), "res://calc_test.gd", "test_kills")
        assert sha1 is not None and sha1 == sha2

    def test_hook_change_invalidates_cert(self, tmp_path):
        """击杀测试依赖的钩子（before_all）变了 → 指纹变。"""
        root = _proj(tmp_path)
        sha1 = _sha(root)
        root2 = _proj(tmp_path, SCRIPT.replace(
            "svc = autofree(ScoreService.new())",
            "svc = ScoreService.new()"))
        assert sha1 != _sha(root2)

    def test_sibling_test_body_change_does_not_invalidate(self, tmp_path):
        """改同脚本其它测试函数体 → 击杀证书指纹不变。"""
        root1 = _proj(tmp_path)
        sha1 = _sha(root1)
        root2 = _proj(tmp_path, SCRIPT.replace("assert_true(true)",
                                               "assert_true(not false)"))
        assert sha1 == _sha(root2)

    def test_schema_marker_present(self):
        assert CERT_SCHEMA.startswith("killer-cert/")


class TestDynamicCallRefusal:
    def test_self_dynamic_calls_rejected(self, tmp_path):
        """目标是测试脚本自身的动态调用（self.call / 裸 call /
        Callable(self, …) / self.has_method）仍不签。"""
        for call in ("self.call(\"x\")",
                     "call(\"x\")",
                     "Callable(self, \"x\")",
                     "self.has_method(\"x\")",
                     "self.callv(\"x\", [])"):
            text = SCRIPT.replace("assert_eq(_helper(1), 2)",
                                  f"\t{call}")
            root = _proj(tmp_path, text)
            assert _sha(root) is None, call

    def test_typed_receiver_with_literal_target_allowed(self, tmp_path):
        """接收者静态可定为有类型产品对象、目标名是字面量 → 放行。"""
        root = _proj(tmp_path)  # _helper 里就是 svc.call("bump", x)
        assert _sha(root) is not None

    def test_untyped_receiver_rejected(self, tmp_path):
        text = SCRIPT.replace("var svc: ScoreService", "var svc")
        root = _proj(tmp_path, text)
        assert _sha(root) is None, "接收者无类型声明 → 不签"

    def test_runtime_built_target_rejected(self, tmp_path):
        text = SCRIPT.replace(
            "return svc.call(\"bump\", x)", "return svc.call(mname)")
        root = _proj(tmp_path, text)
        assert _sha(root) is None, "目标名运行时拼的 → 不签"

    def test_missing_killer_function_rejected(self, tmp_path):
        root = _proj(tmp_path)
        assert killer_body_sha1(str(root), "res://calc_test.gd",
                                "test_absent") is None
