"""§SPEC-031 / D-011：Gherkin 默认编译不再互删（孤儿判定单一出处
`compile_clean`）。多 feature 产物并存；只清源 .feature 已不在盘的真孤儿
与无源溯源残片；安全护栏原样保留。零 Godot、tmp_path 自包含。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.unit.gherkin_fixtures import (
    FEATURE,
    SECOND_FEATURE,
    make_addon_project,
    write_feature,
)

from godot_qa_toolkit.gherkin.compile import compile_feature

THIRD_FEATURE = """Feature: 第三条共存
  Scenario: 走通
    Given a
    Then b
"""


def _compile(project: Path, stem: str, clean_report: dict | None = None,
             clean: bool = True):
    src = project / "addons" / "gqt_gherkin" / "features" / f"{stem}.feature"
    return compile_feature(src, project, write=True, clean=clean,
                           clean_report=clean_report)


def _artifacts(project: Path, stem: str) -> tuple[Path, Path, Path]:
    return (project / "gherkin" / "ir" / f"{stem}.json",
            project / "gherkin" / "generated" / f"test_{stem}.gd",
            project / "gherkin" / "generated" / f"{stem}.manifest.json")


def test_three_features_coexist_after_sequential_compiles(tmp_path):
    project = make_addon_project(tmp_path, features={
        "demo": FEATURE, "second": SECOND_FEATURE, "third": THIRD_FEATURE})
    for stem in ("demo", "second", "third"):
        suite, error = _compile(project, stem)
        assert error is None and suite is not None
    for stem in ("demo", "second", "third"):
        ir, gd, man = _artifacts(project, stem)
        assert ir.is_file() and gd.is_file() and man.is_file(), stem


def test_source_deleted_feature_artifacts_cleaned_as_orphans(tmp_path):
    project = make_addon_project(tmp_path, features={
        "demo": FEATURE, "second": SECOND_FEATURE, "third": THIRD_FEATURE})
    for stem in ("demo", "second", "third"):
        _compile(project, stem)
    # 删除 second 的源 .feature → second 三件产物成真孤儿
    (project / "addons" / "gqt_gherkin" / "features"
     / "second.feature").unlink()
    report: dict = {}
    suite, error = _compile(project, "demo", clean_report=report)
    assert error is None and suite is not None
    sec_ir, sec_gd, sec_man = _artifacts(project, "second")
    assert not sec_ir.exists() and not sec_gd.exists() and not sec_man.exists()
    assert any("second" in p for p in report["removed"])
    # 存活的 demo / third 产物保留并存
    for stem in ("demo", "third"):
        ir, gd, man = _artifacts(project, stem)
        assert ir.is_file() and gd.is_file() and man.is_file(), stem


def test_untraceable_generated_gd_cleaned_as_residue(tmp_path):
    project = make_addon_project(tmp_path, features={
        "demo": FEATURE, "second": SECOND_FEATURE})
    for stem in ("demo", "second"):
        _compile(project, stem)
    # second 的 manifest 与 IR 均被删（无 manifest / IR 可溯源），
    # 仅剩带生成头的 test_second.gd → 无源溯源残片
    (project / "gherkin" / "generated" / "second.manifest.json").unlink()
    (project / "gherkin" / "ir" / "second.json").unlink()
    report: dict = {}
    suite, error = _compile(project, "demo", clean_report=report)
    assert error is None
    assert not (project / "gherkin" / "generated" / "test_second.gd").exists()
    # demo 自身产物重写后在位
    assert (project / "gherkin" / "ir" / "demo.json").is_file()


def test_traceable_via_ir_kept_even_without_manifest(tmp_path):
    project = make_addon_project(tmp_path, features={
        "demo": FEATURE, "second": SECOND_FEATURE})
    for stem in ("demo", "second"):
        _compile(project, stem)
    # 只删 manifest：IR 仍可溯源到在盘的 second.feature → 保留并存
    (project / "gherkin" / "generated" / "second.manifest.json").unlink()
    _compile(project, "demo")
    assert (project / "gherkin" / "generated" / "test_second.gd").is_file()
    assert (project / "gherkin" / "ir" / "second.json").is_file()


def test_orphan_cleanup_failure_disclosed(tmp_path):
    project = make_addon_project(tmp_path, features={
        "demo": FEATURE, "second": SECOND_FEATURE})
    for stem in ("demo", "second"):
        _compile(project, stem)
    (project / "addons" / "gqt_gherkin" / "features" / "second.feature").unlink()
    real_unlink = Path.unlink

    def selective_unlink(self, *a, **k):
        if self.name == "test_second.gd" and "generated" in self.parts:
            raise PermissionError(1, "pin: unlink refused")
        return real_unlink(self, *a, **k)

    import pathlib

    import pytest as _pytest

    _mp = _pytest.MonkeyPatch()
    _mp.setattr(pathlib.Path, "unlink", selective_unlink)
    try:
        report: dict = {}
        suite, error = _compile(project, "demo", clean_report=report)
        assert error is None
    finally:
        _mp.undo()
    gd_second = project / "gherkin" / "generated" / "test_second.gd"
    assert gd_second.is_file()
    assert any("test_second.gd (cleanup failed:" in p
               for p in report["kept_unowned"]), report["kept_unowned"]


def test_worker_artifact_regenerated_regardless(tmp_path):
    project = make_addon_project(tmp_path)
    worker = project / "gherkin" / "generated" / "gherkin_worker.gd"
    _compile(project, "demo")
    assert worker.is_file()
    worker.unlink()
    _compile(project, "demo")
    assert worker.is_file(), "worker 常驻产物每次 compile 重写在位"


def test_multi_key_compile_gut_run_args_precise_selection(tmp_path):
    """R12：多 key 连续编译（不互删）后，`gut_run_args` 自然走多 key 精确
    选跑——demo 与 second 的生成脚本并存，选跑 demo 走 -gtest 精确形态。"""
    project = make_addon_project(tmp_path, features={
        "demo": FEATURE, "second": SECOND_FEATURE})
    for stem in ("demo", "second"):
        suite, error = _compile(project, stem)
        assert error is None
    from godot_qa_toolkit.gherkin.run import gut_run_args

    sel_args, precise = gut_run_args(project, "demo")
    joined = " ".join(sel_args)
    assert precise, "多 key 并存应走精确选跑"
    assert "-gtest=" in joined and "test_demo.gd" in joined
    assert "-gdir=" not in joined


def test_source_path_outside_project_kept_named_disclosure(tmp_path):
    """R12：manifest source_path 指向项目外、且该源文件在盘 → 溯源成立
    → 产物保留、零报错（孤儿判定按溯源，不管项目边界）。"""
    import json as _json
    project = make_addon_project(tmp_path, features={
        "demo": FEATURE, "second": SECOND_FEATURE})
    for stem in ("demo", "second"):
        _compile(project, stem)
    outside = tmp_path / "outside.feature"
    outside.write_text("Feature: outside\n", encoding="utf-8")
    man = project / "gherkin" / "generated" / "second.manifest.json"
    doc = _json.loads(man.read_text(encoding="utf-8"))
    doc["source_path"] = str(outside)
    man.write_text(_json.dumps(doc), encoding="utf-8")
    report: dict = {}
    suite, error = _compile(project, "demo", clean_report=report)
    assert error is None, "外部 source_path 不得引发报错"
    assert (project / "gherkin" / "generated" / "test_second.gd").is_file(), (
        "source_path 溯源到在盘文件 → 产物保留")
    assert outside.is_file(), "项目外的源文件零触碰"


def test_plain_same_name_file_without_header_not_deleted(tmp_path):
    """R12：手工放的同名无生成头 .gd 不是本工具产物 → 保留（不误删）。"""
    project = make_addon_project(tmp_path, features={
        "demo": FEATURE, "second": SECOND_FEATURE})
    for stem in ("demo", "second"):
        _compile(project, stem)
    hand = project / "gherkin" / "generated" / "test_second.gd"
    (project / "addons" / "gqt_gherkin" / "features" / "second.feature").unlink()
    (project / "gherkin" / "ir" / "second.json").unlink()
    hand.write_text("# hand-written script, no generated header\n",
                    encoding="utf-8")
    report: dict = {}
    suite, error = _compile(project, "demo", clean_report=report)
    assert error is None
    assert hand.is_file(), "无生成头的同名文件必须保留"
    assert any("test_second.gd" in p
               for p in (report.get("kept_unowned") or [])), report


def test_different_project_roots_no_mutual_deletion(tmp_path):
    """R12：两个独立 project root 各自编译互不清理（孤儿判定不越根）。"""
    p1 = make_addon_project(tmp_path / "p1", features={"demo": FEATURE})
    p2 = make_addon_project(tmp_path / "p2", features={"demo": FEATURE})
    _compile(p1, "demo")
    _compile(p2, "demo")
    # p2 删源重编译，不得波及 p1 的产物
    (p2 / "addons" / "gqt_gherkin" / "features" / "demo.feature").unlink()
    _compile(p2, "demo")
    assert (p1 / "gherkin" / "ir" / "demo.json").is_file()
    assert (p1 / "gherkin" / "generated" / "test_demo.gd").is_file()
    assert (p1 / "gherkin" / "generated" / "demo.manifest.json").is_file()


def test_no_clean_still_skips_orphan_plan(tmp_path):
    project = make_addon_project(tmp_path, features={
        "demo": FEATURE, "second": SECOND_FEATURE})
    for stem in ("demo", "second"):
        _compile(project, stem)
    (project / "addons" / "gqt_gherkin" / "features" / "second.feature").unlink()
    report: dict = {}
    suite, error = _compile(project, "demo", clean=False, clean_report=report)
    assert error is None and suite is not None
    _, sec_gd, _ = _artifacts(project, "second")
    assert sec_gd.is_file(), "clean=False 孤儿也零触碰"
    assert report == {"removed": [], "kept_unowned": [],
                      "kept_owned_suites": []}
