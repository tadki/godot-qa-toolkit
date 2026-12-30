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
