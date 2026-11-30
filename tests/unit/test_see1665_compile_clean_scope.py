"""SEE-1665 §SPEC-001：`gherkin compile --write` 默认 clean 的清理范围。

契约（A-BUG-01 / A-041 修复）：
- 只清理本工具自己生成且能确认归属的产物（manifest 哈希绑定 / 生成物
  内容标识）；其它内容一律不动；
- 调用方文件与目录零删除、零写入（A-038：my-suite/notes.txt 原样保留）；
- 工具自有待运行套件（`.gqt-run-*` 归属标记）保留并在 clean 报告具名
  披露（A-041：不得静默清掉）；
- 无法确认归属的文件保留并具名披露（不删）。

测试自包含：每个用例经 `make_addon_project` 现场构造合法布局，零
Godot、零执行顺序依赖。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from gherkin_fixtures import FEATURE, SECOND_FEATURE, make_addon_project

from godot_qa_toolkit.gherkin.compile import compile_feature
from godot_qa_toolkit.gherkin.suite import create_suite_dir


def _compile(project: Path, stem: str, clean_report: dict | None = None):
    src = project / "addons" / "gqt_gherkin" / "features" / f"{stem}.feature"
    return compile_feature(src, project, write=True, clean=True,
                           clean_report=clean_report)


def _sha_tree(project: Path) -> dict[str, str]:
    import hashlib

    base = project / "gherkin"
    out: dict[str, str] = {}
    if not base.exists():
        return out
    for p in sorted(base.rglob("*")):
        if p.is_file():
            out[str(p.relative_to(project))] = hashlib.sha256(
                p.read_bytes()).hexdigest()
    return out


def test_caller_files_in_default_dirs_survive_clean(tmp_path):
    """A-038：调用方放在 gherkin/ir 与 gherkin/generated 下的文件（含
    嵌套目录）在默认 clean 的重编译后原样保留、内容零改动。"""
    project = make_addon_project(tmp_path)
    suite, error = _compile(project, "demo")
    assert error is None and suite is not None
    caller_ir = project / "gherkin" / "ir" / "caller-notes.txt"
    caller_ir.write_text("caller ir data\n", encoding="utf-8")
    caller_suite = project / "gherkin" / "generated" / "my-suite"
    caller_suite.mkdir(parents=True)
    notes = caller_suite / "notes.txt"
    notes.write_text("caller data\n", encoding="utf-8")
    suite2, error2 = _compile(project, "demo")
    assert error2 is None
    assert notes.read_text(encoding="utf-8") == "caller data\n"
    assert caller_ir.read_text(encoding="utf-8") == "caller ir data\n"
    assert (caller_suite / "notes.txt").is_file()


def test_pending_owned_suite_survives_clean_and_is_disclosed(tmp_path):
    """A-041：工具自有待运行套件（`.gqt-run-*` + 归属标记）不被下一次
    compile --write 静默清掉——目录与其内容保留，clean 报告具名披露
    保留对象。"""
    project = make_addon_project(tmp_path)
    suite, error = _compile(project, "demo")
    assert error is None
    pending = create_suite_dir(project)
    marker = pending / ".gqt-owner"
    assert marker.is_file()
    report: dict = {}
    suite2, error2 = _compile(project, "demo", clean_report=report)
    assert error2 is None
    assert pending.is_dir()
    assert (pending / ".gqt-owner").is_file()
    kept = [str(p) for p in report.get("kept_owned_suites", [])]
    assert any(pending.name in p for p in kept)


def test_stale_tool_products_with_matching_manifest_are_removed(tmp_path):
    """上一个 key 的产物（受有效 manifest 哈希绑定、哈希仍匹配）在重编译
    其它 key 时被清理——防陈旧生成物残留的既有语义，但只删能确认归属的。"""
    project = make_addon_project(tmp_path, features={
        "demo": FEATURE, "second": SECOND_FEATURE})
    for stem in ("demo", "second"):
        s, e = _compile(project, stem)
        assert e is None
    second_ir = project / "gherkin" / "ir" / "second.json"
    second_gd = project / "gherkin" / "generated" / "test_second.gd"
    second_man = project / "gherkin" / "generated" / "second.manifest.json"
    assert second_ir.is_file() and second_gd.is_file()
    suite3, error3 = _compile(project, "demo", clean_report={})
    assert error3 is None
    assert not second_ir.exists()
    assert not second_gd.exists()
    assert not second_man.exists()
    # demo 自己的新产物在位
    assert (project / "gherkin" / "ir" / "demo.json").is_file()


def test_unconfirmable_files_kept_and_disclosed(tmp_path):
    """无法确认归属（无 manifest 绑定 / 哈希失配）的文件一律保留并在
    clean 报告具名披露——具名拒绝而不是删。"""
    project = make_addon_project(tmp_path, features={
        "demo": FEATURE, "second": SECOND_FEATURE})
    for stem in ("demo", "second"):
        s, e = _compile(project, stem)
        assert e is None
    # second 的 ir 被调用方改写 → 哈希与 manifest 绑定失配 → 不可确认
    second_ir = project / "gherkin" / "ir" / "second.json"
    second_ir.write_text('{"caller": true}\n', encoding="utf-8")
    # 无 manifest 绑定的陌生文件
    stray = project / "gherkin" / "generated" / "stray.txt"
    stray.write_text("mystery\n", encoding="utf-8")
    report: dict = {}
    suite3, error3 = _compile(project, "demo", clean_report=report)
    assert error3 is None
    assert second_ir.read_text(encoding="utf-8") == '{"caller": true}\n'
    assert stray.read_text(encoding="utf-8") == "mystery\n"
    kept = [str(p) for p in report.get("kept_unowned", [])]
    assert any("second.json" in p for p in kept)
    assert any("stray.txt" in p for p in kept)


def test_tool_generated_products_identified_by_generator_header(tmp_path):
    """无 manifest 但带本工具生成标识（生成头）的陈旧生成物也被清理——
    归属可由内容确认（例如 manifest 被手动删除后的孤儿 test_*.gd）。"""
    project = make_addon_project(tmp_path)
    suite, error = _compile(project, "demo")
    assert error is None
    orphan_gd = project / "gherkin" / "generated" / "test_demo.gd"
    assert orphan_gd.is_file()
    (project / "gherkin" / "generated" /
     "demo.manifest.json").unlink()
    suite2, error2 = _compile(project, "demo")
    assert error2 is None
    # 重编译后仍在（当前 key 的产物被重写）——孤儿清理语义由 second key
    # 的孤儿验证：
    project2 = make_addon_project(tmp_path / "p2", features={
        "demo": FEATURE, "second": SECOND_FEATURE})
    for stem in ("demo", "second"):
        s, e = _compile(project2, stem)
        assert e is None
    orphan2 = project2 / "gherkin" / "generated" / "test_second.gd"
    assert orphan2.is_file()
    (project2 / "gherkin" / "generated" /
     "second.manifest.json").unlink()
    s3, e3 = _compile(project2, "demo")
    assert e3 is None
    assert not orphan2.exists()


def test_write_failure_leaves_previous_artifacts_byte_identical(tmp_path):
    """§SPEC-002 前置：写失败路径不影响本文件的归属判定——不可写目录
    下重编译返回具名错误且上一次产物逐字节不变（详见
    test_see1665_compile_write_atomic.py）。"""
    project = make_addon_project(tmp_path)
    s, e = _compile(project, "demo")
    assert e is None
    before = _sha_tree(project)
    gen_dir = project / "gherkin" / "generated"
    gen_dir.chmod(0o555)
    try:
        suite2, error2 = _compile(project, "demo")
    finally:
        gen_dir.chmod(0o755)
    assert error2 is not None
    assert _sha_tree(project) == before
