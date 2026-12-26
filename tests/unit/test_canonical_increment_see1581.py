"""SEE-1581 方向① — attribution 映射增量重建（探索轮，默认关闭路径零变化）。

覆盖：变更分类、失效面（fn 边反查 + 静态候选）、按脚本合并、provenance、
fallback 触发（new_prod / hash 失配）、逐边差分；端到端用 FakeGodot。
"""


from __future__ import annotations

import json
import shutil
import re
import subprocess as sp
from pathlib import Path

import pytest

from godot_qa_toolkit.measurement.increment import (
    classify_changes,
    compute_invalidation,
    diff_artifacts,
    load_baseline,
    run_attribution_increment,
)
from godot_qa_toolkit.measurement.orchestrator import run_measurement

TARGET_SRC = """extends RefCounted


func work(n: int) -> int:
\tvar acc = 0
\tfor i in range(n):
\t\tacc += i
\treturn acc
"""

TARGET2 = """extends Node


func ready_hook() -> void:
\tset_process(false)
"""


@pytest.fixture(autouse=True)
def _restore_subprocess():
    orig_run = sp.run
    yield
    sp.run = orig_run


def _baseline_arm() -> dict:
    # SEE-1587 line-primary：行事实是主真值；file/function 视图为派生投影。
    # 行→fid 映射：cell 5 → work；node 4 → ready_hook。
    return {
        "tests": 2, "scripts": 1, "files": 2, "pairs": 3,
        "function_pairs": 2, "line_pairs": 3,
        "test_to_files": {
            "test_a.gd::test_one": ["src_game/cell.gd"],
            "test_b.gd::test_two": ["src_game/cell.gd", "src_game/node.gd"],
        },
        "test_to_functions": {
            "test_a.gd::test_one": ["src_game/cell.gd::work"],
            "test_b.gd::test_two": ["src_game/cell.gd::work",
                                    "src_game/node.gd::ready_hook"],
        },
        "script_to_files": {"test_a.gd": ["src_game/cell.gd"]},
        "script_to_functions": {"test_a.gd": ["src_game/cell.gd::work"]},
        "file_to_tests": {
            "src_game/cell.gd": ["test_a.gd::test_one", "test_b.gd::test_two"],
            "src_game/node.gd": ["test_b.gd::test_two"],
        },
        "file_to_scripts": {"src_game/cell.gd": ["test_a.gd"]},
        "test_to_lines": {
            "test_a.gd::test_one": {"src_game/cell.gd": [5]},
            "test_b.gd::test_two": {"src_game/cell.gd": [5],
                                    "src_game/node.gd": [4]},
        },
        "script_to_lines": {"test_a.gd": {"src_game/cell.gd": [5]}},
        "line_to_tests": {
            "src_game/cell.gd": {"5": ["test_a.gd::test_one",
                                       "test_b.gd::test_two"]},
            "src_game/node.gd": {"4": ["test_b.gd::test_two"]},
        },
    }


_BASELINE_FID_BY_LINE = {
    "src_game/cell.gd": {5: "src_game/cell.gd::work"},
    "src_game/node.gd": {4: "src_game/node.gd::ready_hook"},
}


def _baseline_doc() -> dict:
    return {
        "schema_version": "test-attribution/6",
        "report_recipe_hash": "h1",
        "arms": {"gut_full": _baseline_arm()},
        "identity": "res://script::test_name",
        "instrumentable_lines": {"src_game/cell.gd": [4, 5, 6],
                                 "src_game/node.gd": [4]},
    }


def test_classify_changes_maps_all_buckets(tmp_path: Path):
    root = tmp_path / "proj"
    (root / "tests" / "unit").mkdir(parents=True)
    (root / "src_game").mkdir()
    (root / "tests" / "unit" / "test_a.gd").write_text("# t\n")
    (root / "tests" / "unit" / "test_new.gd").write_text("# t\n")
    (root / "src_game" / "cell.gd").write_text("# p\n")
    (root / "src_game" / "brand_new.gd").write_text("# p\n")
    baseline = _baseline_doc()
    classes = classify_changes(root, [
        "tests/unit/test_a.gd",          # 在基线 → changed
        "tests/unit/test_new.gd",        # 不在基线 → new
        "tests/unit/test_b.gd",          # 基线有、盘上无 → removed
        "src_game/cell.gd",              # 有基线边 → changed
        "src_game/brand_new.gd",         # 无基线边 → new（回退全脸）
    ], baseline)
    assert classes["test_changed"] == ["tests/unit/test_a.gd"]
    assert classes["test_new"] == ["tests/unit/test_new.gd"]
    assert classes["test_removed"] == ["tests/unit/test_b.gd"]
    assert classes["prod_changed"] == ["src_game/cell.gd"]
    assert classes["prod_new"] == ["src_game/brand_new.gd"]


def test_invalidation_combines_fn_edges_and_static_candidates(tmp_path: Path):
    baseline = _baseline_doc()
    classes = {"test_changed": ["tests/unit/test_a.gd"], "test_new": [],
               "test_removed": ["tests/unit/test_b.gd"],
               "prod_changed": ["src_game/node.gd"], "prod_new": [],
               "unknown": []}
    inv = compute_invalidation(tmp_path, baseline, classes, index=None)
    # fn 边反查：node.gd 的函数边 → test_b；再加 test_changed 的 test_a
    assert "test_b.gd" in inv["rerun"]
    assert "test_a.gd" in inv["rerun"]
    # C3-R24（N1）：删除面是完整 rel 路径（重跑面仍按 basename 选脚本）
    assert inv["dropped"] == {"tests/unit/test_b.gd"}


def test_merge_arm_replaces_by_script_and_drops():
    from godot_qa_toolkit.measurement.increment import _merge_arm
    fresh = {
        # 行事实：test_a 重跑后覆盖 cell 与 node 两个文件
        "test_to_lines": {"test_a.gd::test_one": {
            "src_game/cell.gd": [5], "src_game/node.gd": [4]}},
        "script_to_lines": {"test_a.gd": {
            "src_game/cell.gd": [5], "src_game/node.gd": [4]}},
    }
    # C3-R24（N1）：dropped 完整 rel 路径；旧 basename 形态键（升级过渡）
    # 整族已删经 legacy_families 显式给出
    merged = _merge_arm(_baseline_arm(), fresh,
                        dropped={"tests/unit/test_b.gd"},
                        fid_by_line_by_rel=_BASELINE_FID_BY_LINE,
                        legacy_families={"test_b.gd": (True, [])})
    # file 视图从合并后行事实派生：test_a 新增 node.gd 边，被删脚本边消失
    assert merged["test_to_files"]["test_a.gd::test_one"] == [
        "src_game/cell.gd", "src_game/node.gd"]
    assert "test_b.gd::test_two" not in merged["test_to_files"]
    assert merged["file_to_tests"]["src_game/node.gd"] == [
        "test_a.gd::test_one"]
    assert merged["pairs"] == 2 and merged["files"] == 2
    assert merged["file_to_tests"]["src_game/cell.gd"] == [
        "test_a.gd::test_one"]
    assert merged["tests"] == 1 and merged["scripts"] == 1
    # 行事实合并：重跑身份整体替换、删除身份消失、反查一致
    assert merged["test_to_lines"]["test_a.gd::test_one"] == {
        "src_game/cell.gd": [5], "src_game/node.gd": [4]}
    assert "test_b.gd::test_two" not in merged["test_to_lines"]
    assert merged["line_to_tests"]["src_game/cell.gd"] == {
        "5": ["test_a.gd::test_one"]}
    assert merged["line_pairs"] == 2
    # function 视图从行事实 + fid 行映射派生（覆盖新触及的 node.gd）
    assert sorted(merged["test_to_functions"]["test_a.gd::test_one"]) == [
        "src_game/cell.gd::work", "src_game/node.gd::ready_hook"]


def test_diff_artifacts_counts_edges():
    a = _baseline_doc()
    b = _baseline_doc()
    b["arms"]["gut_full"]["test_to_files"]["test_a.gd::test_one"].append(
        "src_game/node.gd")
    d = diff_artifacts(a, b)
    assert d["test_to_files"]["added_count"] == 1
    assert d["test_to_files"]["removed_count"] == 0
    assert d["test_to_files"]["added_edges"] == [
        "test_a.gd::test_one -> src_game/node.gd"]
    assert d["test_to_functions"]["added_count"] == 0


def test_load_baseline_rejects_wrong_schema(tmp_path: Path):
    p = tmp_path / "b.json"
    p.write_text(json.dumps({"schema_version": "x"}), encoding="utf-8")
    with pytest.raises(Exception):
        load_baseline(p)


def test_execute_rerun_scripts_writes_attr_flusher(tmp_path: Path):
    """回归守卫（实测踩过）：增量重跑必须注入 ATTR finalizer/pre-hook——
    错配默认 flusher 时 hits 正常、归属静默全空。"""
    import godot_qa_toolkit.measurement.increment_runner as runner
    project = _project(tmp_path)
    recipe, targets = _recipe_and_targets(project, tmp_path)
    templates = runner.prepare_attr_templates(
        project, targets, recipe, False)
    captured: list[str] = []

    def fake_run(project_root, gut_args, timeout_s, env=None, gate_root=None):
        hook = (Path(project_root) / "addons" / "gqt_cov_pre_hook.gd")
        flusher = (Path(project_root) / "addons" / "gqt_cov_flusher.gd")
        captured.append(hook.read_text(encoding="utf-8")
                        + flusher.read_text(encoding="utf-8"))

        class R:
            returncode = 0
            stdout = ""
            stderr = ""

        return R(), 0.0

    orig = runner._run_one_gut
    runner._run_one_gut = fake_run
    try:
        results, xdg = runner.execute_rerun_scripts(
            project, ["res://tests/"], ["test_game.gd"], 60, templates,
            False, "uuid-test")
    finally:
        runner._run_one_gut = orig
    assert captured and "gqt_cov_attr" in captured[0]
    assert "gqt_cov_slot" in captured[0]
    assert not (project / "addons" / "gqt_cov_pre_hook.gd").exists()
    for x in xdg:
        shutil.rmtree(x, ignore_errors=True)


# ---------------------------------------------------------------- 端到端


def _project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    (root / "addons" / "gut").mkdir(parents=True)
    (root / "addons" / "gut" / "gut_cmdln.gd").write_text("# gut\n")
    (root / "project.godot").write_text(
        'config_version=5\n[application]\nconfig/name="incr-fixture"\n')
    (root / ".gutconfig.json").write_text(json.dumps(
        {"dirs": ["res://tests/"], "include_subdirs": True,
         "prefix": "test_"}))
    (root / "tests" / "unit").mkdir(parents=True)
    (root / "tests" / "unit" / "test_game.gd").write_text(
        "extends GutTest\nfunc test_ok() -> void:\n\tassert_true(true)\n")
    feats = root / "addons" / "gqt_gherkin" / "features"
    feats.mkdir(parents=True)
    (feats / "demo.feature").write_text(
        "Feature: F\n  Scenario Outline: s\n    Then hp is <left>\n"
        "    # types: <hp>:int, <left>:numeric\n    Examples:\n"
        "      | hp | left |\n      | 10 | 7    |\n")
    game = root / "src_game"
    game.mkdir()
    (game / "cell.gd").write_text(TARGET_SRC)
    (game / "node.gd").write_text(TARGET2)
    return root


class BareNameFakeGodot:
    """与真实 GUT `get_filename_and_inner()` 同形：身份用裸脚本名。
    每次运行写一份可区分的归属证据（cnt 按 seed 递增）。"""

    def __init__(self, project_root: Path):
        self.real_run = sp.run
        self.root = project_root
        self.returncode = 0
        self.seed = 0

    def __call__(self, *a, **k):
        argv = a[0]
        cmd = " ".join(argv)
        if "gut_cmdln.gd" not in cmd:
            return self.real_run(*a, **k)
        self.seed += 1
        # SEE-1805 H-5 夹具保真（决策 19 同类）：真实引擎按 `--path <dir>`
        # 解析项目目录——假引擎同形解析，缺省回落构造根。
        m_path = re.search(r"--path (\S+)", cmd)
        proj_dir = (Path(m_path.group(1)) if m_path else self.root)
        env = k.get("env") or {}
        xdg = env.get("XDG_DATA_HOME")
        if xdg:
            pg = (proj_dir / "project.godot").read_text(encoding="utf-8")
            proj = re.search(r'config/name\s*=\s*"([^"]+)"', pg).group(1)
            dest = Path(xdg) / "godot" / "app_userdata" / proj
            dest.mkdir(parents=True, exist_ok=True)
        else:
            dest = proj_dir
        m = re.search(r"-gselect=(\S+)", cmd)
        stem = (m.group(1).replace(".gd", "") if m else "test_game")
        identity = f"{stem}.gd::test_ok"
        for gd in proj_dir.glob("src_game/*.gd"):
            src = gd.read_text(encoding="utf-8")
            for m2 in re.finditer(
                    r'qa-coverage-attr-([0-9a-f-]{8,36})-" \+ '
                    r'str\(OS\.get_process_id\(\)\) \+ "-([0-9a-f]{8})\.txt',
                    src):
                uuid, key8 = m2.group(1), m2.group(2)
                (dest / f"qa-coverage-attr-{uuid}-99999-{key8}.txt").write_text(
                    f"test 0\ncnt 0 {10 + self.seed}\nfn 0 0\n",
                    encoding="utf-8")
            for m2 in re.finditer(
                    r'qa-coverage-hits-([0-9a-f-]{8,36})-" \+ '
                    r'str\(OS\.get_process_id\(\)\) \+ "-([0-9a-f]{8})\.txt',
                    src):
                uuid, key8 = m2.group(1), m2.group(2)
                probe_ids = set(re.findall(
                    r"__qa_cov_probe_m_[0-9a-f]{8}\[(\d+)\] = 1", src))
                (dest / f"qa-coverage-hits-{uuid}-99999-{key8}.txt").write_text(
                    "".join(f"{i}\n" for i in sorted(probe_ids)),
                    encoding="utf-8")
        hook = proj_dir / "addons" / "gqt_cov_pre_hook.gd"
        if hook.is_file():
            for m2 in re.finditer(
                    r'qa-cov-attr-tests-([0-9a-f-]{8,36})-',
                    hook.read_text(encoding="utf-8")):
                uuid = m2.group(1)
                (dest / f"qa-cov-attr-tests-{uuid}-99999.txt").write_text(
                    f"slot 0\ttest\t{identity}\n", encoding="utf-8")

        class R:
            def __init__(self, rc, out):
                self.returncode = rc
                self.stdout = out
                self.stderr = ""

        # 决策 19（SEE-1656 F-22 夹具修复）：真实 GUT 运行流带 `res://`
        # 脚本头——空 stdout 的假引擎产物是 no_execution_evidence 的
        # invalid gut 臂，修 F-22（invalid 臂边不出场）后必须以有效臂
        # 形态驱动增量基线。
        out = ("Godot Engine v4.6.2.stable.official.\n"
               f"res://tests/unit/{stem}.gd\n"
               "* test_ok\n"
               "[Finished] in 0.001 secs\n"
               "Run Summary\n")
        return R(self.returncode, out)


def _recipe_and_targets(project: Path, tmp_path: Path):
    from tests.unit.gherkin_fixtures import ensure_addon_metadata
    ensure_addon_metadata(project)
    from godot_qa_toolkit.measurement.recipe import build_recipe

    recipe, error = build_recipe(project)
    assert error is None, error
    path = tmp_path / "recipe.json"
    path.write_text(json.dumps(recipe), encoding="utf-8")
    return recipe, sorted(str(p) for p in (project / "src_game").glob("*.gd"))


def test_increment_end_to_end_refreshes_changed_prod_edges(
        tmp_path: Path):
    project = _project(tmp_path)
    recipe, targets = _recipe_and_targets(project, tmp_path)
    sp.run = BareNameFakeGodot(project)
    base_artifact = tmp_path / "base.attribution.json"
    run_measurement(project, targets, recipe, test_attribution=True,
                  attribution_out=str(base_artifact))
    assert base_artifact.is_file()
    # 生产代码变更：work() 增加一条语句
    cell = project / "src_game" / "cell.gd"
    cell.write_text(cell.read_text(encoding="utf-8").replace(
        "\treturn acc", "\tacc += 1\n\treturn acc"))
    inc_artifact = tmp_path / "inc.attribution.json"
    report = run_attribution_increment(
        project, targets, recipe, base_artifact, ["src_game/cell.gd"],
        inc_artifact,
        # fixture 只有一个测试脚本：rerun 占比恒 1.0，放宽比例帽以走增量路径
        rerun_full_face_ratio=1.0)
    assert report["mode"] == "incremental"
    # 失效面重跑的是「触达 cell.gd 的测试脚本」，不是生产文件本身
    assert report["rerun_scripts"] == ["test_game.gd"]
    assert report["event_counts_stale"] is True
    doc = json.loads(inc_artifact.read_text(encoding="utf-8"))
    inc = doc["increment"]
    assert inc["mode"] == "incremental"
    assert inc["base_recipe_hash"]  # provenance 携带基线身份
    assert inc["changed_files"]["prod_changed"] == ["src_game/cell.gd"]
    assert inc["event_counts_stale"] is True
    arm = doc["arms"]["gut_full"]
    # 重跑脚本的新鲜边：fake 身份 = 被选中脚本名（-gselect=test_game.gd）
    assert "test_game.gd::test_ok" in arm["test_to_files"]
    assert sorted(arm["test_to_files"]["test_game.gd::test_ok"]) == [
        "src_game/cell.gd", "src_game/node.gd"]
    d = diff_artifacts(json.loads(base_artifact.read_text(encoding="utf-8")),
                       doc)
    # 单脚本重跑 vs 全脸：边差分应很小（同树同 fake），允许少量漂移
    assert d["test_to_files"]["added_count"] <= 4
    assert d["test_to_files"]["removed_count"] <= 4


def test_increment_falls_back_on_new_prod_file(tmp_path: Path):
    project = _project(tmp_path)
    recipe, targets = _recipe_and_targets(project, tmp_path)
    sp.run = BareNameFakeGodot(project)
    base_artifact = tmp_path / "base.attribution.json"
    run_measurement(project, targets, recipe, test_attribution=True,
                  attribution_out=str(base_artifact))
    new_prod = project / "src_game" / "brand_new.gd"
    new_prod.write_text("extends RefCounted\nfunc x() -> void:\n\tpass\n")
    inc_artifact = tmp_path / "inc.attribution.json"
    report = run_attribution_increment(
        project, targets, recipe, base_artifact, ["src_game/brand_new.gd"],
        inc_artifact)
    # SEE-1666 §SPEC-006：mode 只装形态值，原因码在 reason（披露不变少）。
    assert report["mode"] == "full"
    assert report["reason"] == "new_prod_file_fallback"
    doc = json.loads(inc_artifact.read_text(encoding="utf-8"))
    assert doc["increment"]["mode"] == "full"
    assert doc["increment"]["reason"] == "new_prod_file_fallback"
    assert doc["increment"]["increments_since_full"] == 0


def test_increment_fallback_keeps_raw_pristine_and_includes_prod_new(
        tmp_path: Path):
    """SEE-1604 D1：全脸回退必须传 **raw recipe**（不自锁 pristine），
    且把 classes.prod_new 并入重建 targets（否则新文件永不入图）。"""
    from godot_qa_toolkit.measurement.recipe import recipe_hash

    project = _project(tmp_path)
    recipe, targets = _recipe_and_targets(project, tmp_path)
    sp.run = BareNameFakeGodot(project)
    # C3-R22（D3）：pristine 面 = raw hash 剥离 toolchain（环境无关）。
    raw_pristine = recipe_hash({k: v for k, v in recipe.items()
                                if k not in ("recipe_hash", "toolchain")})
    base_artifact = tmp_path / "base.attribution.json"
    run_measurement(project, targets, recipe, test_attribution=True,
                  attribution_out=str(base_artifact))
    base_doc = json.loads(base_artifact.read_text(encoding="utf-8"))
    # 健康基线：pristine 绑定 raw recipe（注入前）
    assert base_doc["recipe_hash_pristine"] == raw_pristine

    new_prod = project / "src_game" / "brand_new.gd"
    new_prod.write_text("extends RefCounted\nfunc x() -> void:\n\tpass\n")
    inc_artifact = tmp_path / "inc.attribution.json"
    report = run_attribution_increment(
        project, targets, recipe, base_artifact, ["src_game/brand_new.gd"],
        inc_artifact)
    # SEE-1666 §SPEC-006：mode 只装形态值，原因码在 reason（披露不变少）。
    assert report["mode"] == "full"
    assert report["reason"] == "new_prod_file_fallback"
    doc = json.loads(inc_artifact.read_text(encoding="utf-8"))
    # D1-a：回退传 raw recipe → pristine 保持 raw，不再永久"不新鲜"自锁
    assert doc["recipe_hash_pristine"] == raw_pristine
    # D1-b：新生产文件并入重建 target 面 → 新文件真实入图
    assert "src_game/brand_new.gd" in doc["target_files"]
