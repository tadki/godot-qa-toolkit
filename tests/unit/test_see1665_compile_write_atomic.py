"""SEE-1665 §SPEC-002：`gherkin compile --write` 写失败具名且原子
（A-BUG-05 修复）。

契约：
- 目标目录不可写时**不得抛裸异常**（无 traceback）——返回具名错误
  dict（CLI 据此 stdout 恰好一个 ok=false JSON、exit 1）；
- 失败时上一次的产物逐字节不变：先清空后生成的旧形态（ir 已被清空、
  generated 留下、manifest 绑定断裂）不得再出现；
- 清理（陈旧产物删除）在写入成功之后才发生——写失败零删除。

测试自包含：`make_addon_project` 现场构造，零 Godot。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from gherkin_fixtures import FEATURE, make_addon_project

from godot_qa_toolkit.gherkin.compile import compile_feature


def _compile(project: Path, stem: str = "demo"):
    src = project / "addons" / "gqt_gherkin" / "features" / f"{stem}.feature"
    return compile_feature(src, project, write=True, clean=True)


def _sha_tree(project: Path) -> dict[str, str]:
    base = project / "gherkin"
    out: dict[str, str] = {}
    if not base.exists():
        return out
    for p in sorted(base.rglob("*")):
        if p.is_file():
            out[str(p.relative_to(project))] = hashlib.sha256(
                p.read_bytes()).hexdigest()
    return out


def test_unwritable_generated_dir_named_failure_no_exception(tmp_path):
    """A-211：generated 不可写 → 具名错误返回（不抛异常）；ir 与
    generated 全树 sha256 前后逐字节一致（ir 不被先行清空）。"""
    project = make_addon_project(tmp_path)
    suite, error = _compile(project)
    assert error is None and suite is not None
    before = _sha_tree(project)
    assert before, "first compile must produce artifacts"
    gen_dir = project / "gherkin" / "generated"
    gen_dir.chmod(0o555)
    try:
        suite2, error2 = _compile(project)
    finally:
        gen_dir.chmod(0o755)
    assert suite2 is None
    assert isinstance(error2, dict) and error2.get("reason")
    reason = str(error2["reason"])
    assert "generated" in reason or "write" in reason.lower()
    assert _sha_tree(project) == before


def test_unwritable_ir_dir_named_failure_no_exception(tmp_path):
    """ir 目录不可写 → 同样具名失败、零改动（含 generated 侧产物）。"""
    project = make_addon_project(tmp_path)
    suite, error = _compile(project)
    assert error is None
    before = _sha_tree(project)
    ir_dir = project / "gherkin" / "ir"
    ir_dir.chmod(0o555)
    try:
        suite2, error2 = _compile(project)
    finally:
        ir_dir.chmod(0o755)
    assert suite2 is None
    assert isinstance(error2, dict) and error2.get("reason")
    assert _sha_tree(project) == before


def test_successful_rerun_overwrites_all_products(tmp_path):
    """正常重编译（可写路径）不受影响：四件产物全部刷新，manifest
    ir_hash 与磁盘 ir 一致——原子化不得破坏成功路径。"""
    project = make_addon_project(tmp_path)
    suite, error = _compile(project)
    assert error is None
    ir_before = (project / "gherkin" / "ir" / "demo.json").read_text(
        encoding="utf-8")
    (project / "gherkin" / "generated" /
     "test_demo.gd").write_text("# tampered\n", encoding="utf-8")
    suite2, error2 = _compile(project)
    assert error2 is None and suite2 is not None
    manifest = json.loads(
        (project / "gherkin" / "generated" /
         "demo.manifest.json").read_text(encoding="utf-8"))
    ir_now = (project / "gherkin" / "ir" / "demo.json").read_text(
        encoding="utf-8")
    assert ir_now == ir_before
    assert manifest["ir_hash"] == hashlib.sha256(
        ir_now.encode("utf-8")).hexdigest()
    assert (project / "gherkin" / "generated" /
            "test_demo.gd").read_text(encoding="utf-8") != "# tampered\n"
