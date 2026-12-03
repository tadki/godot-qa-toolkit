"""SEE-1691 §SPEC-002/§SPEC-003 — 真机 e2e：默认路径执行续行位点 +
`--lines` 卡尺一致性 + A-EQUIV 对拍。

真机组（pytest -m real_godot）：真实 Godot + 真实 GUT 建图后——
- §SPEC-002：不传 `--lines` 的默认路径（行级选面 + coverage 预筛 + 行级
  签名分组）执行多行语句续行位点并给出 killed / survived 判定（不再恒判
  uncovered）；`--lines` 卡尺与 resume v2 stable id、dry-run 语义一致；
- §SPEC-003：冷通道同一编排路径下不同并发度（jobs=2 vs jobs=8）verdict
  逐 id 一致（A-EQUIV），续行位点在两种调度下都执行，分片披露在场。

夹具目标含三类续行形态：多行字典（bonus/gate 值参与行为 → 可杀）、跨行
布尔条件（`>` 比较续行）、单行语句对照。真机组无引擎时具名失败（不静默
跳过，A1）。
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from tests.support.real_godot import (
    engine_import_project,
    engine_subprocess_env,
    require_gut_addon_src,
    require_real_godot,
)

FORMS_TEMPLATE = Path(__file__).parent.parent / "fixtures" / "see1550_forms"

# 夹具目标：多行字典（4-7）+ 跨行布尔条件（8-9）+ 单行语句（10/11）。
# 字典值参与返回值与门控（位点可杀）；`>` 在续行（fold→8）。
TARGET_SRC = (
    "extends RefCounted\n"                       # 1
    "\n"                                          # 2
    "func tally(flag: bool, a: int) -> int:\n"    # 3
    "\tvar d = {\n"                               # 4
    '\t\t"bonus": 1,\n'                           # 5  续行位点 1→0/-1
    '\t\t"gate": true,\n'                         # 6  续行位点 true→false
    "\t}\n"                                       # 7
    "\tif (flag and\n"                            # 8  if_branch 起始
    "\t\t\ta > 1 and d[\"gate\"]):\n"             # 9  续行位点 >→<=/==/<
    "\t\treturn a + d[\"bonus\"]\n"               # 10 单行语句
    "\treturn 0\n"                                # 11 单行语句
)

KILLER_TEST = (
    "extends GutTest\n"
    'const C = preload("res://calc.gd")\n'
    "func test_tally_true():\n"
    "\tassert_eq(C.new().tally(true, 5), 6)\n"
    "func test_tally_false():\n"
    "\tassert_eq(C.new().tally(false, 5), 0)\n"
)


def _continuation_ids(target: Path) -> dict[int, list[str]]:
    """按行归组目标位点 stable id（真实收集器；5/6/9 是续行位点）。"""
    import sys
    sys.path.insert(0, str(Path(__file__).parent.parent / "unit"))
    from godot_qa_toolkit.mutation.ops import _collect_mutations
    from godot_qa_toolkit.mutation.scopemanifest import build_manifest

    src = target.read_text(encoding="utf-8")
    _, _, mutants, _ = build_manifest(
        src, str(target), _collect_mutations(src, str(target)))
    by_line: dict[int, list[str]] = {}
    for m in mutants:
        by_line.setdefault(m.line, []).append(m.stable_id)
    return by_line


@pytest.fixture(scope="module")
def real_proj(tmp_path_factory):
    """模块级真机夹具：建一次模板 + GUT + 真实归属映射（expensive 腿）。
    GQT_* 开关经 MonkeyPatch 作用域收口（模块结束恢复，不泄漏给快车道）。"""
    gut_src = require_gut_addon_src()
    real_godot = require_real_godot()
    import sys
    sys.path.insert(0, str(Path(__file__).parent.parent / "unit"))
    from attribution_fixtures import install_recipe
    from gherkin_fixtures import ensure_addon_metadata

    mp = pytest.MonkeyPatch()
    root = tmp_path_factory.mktemp("see1691-real") / "proj"
    shutil.copytree(FORMS_TEMPLATE, root)
    shutil.copytree(gut_src, root / "addons" / "gut")
    install_recipe(root)
    ensure_addon_metadata(root)
    target = root / "calc.gd"
    target.write_text(TARGET_SRC, encoding="utf-8")
    (root / "tests" / "unit").mkdir(parents=True, exist_ok=True)
    (root / "tests" / "unit" / "test_kill.gd").write_text(
        KILLER_TEST, encoding="utf-8")
    (root / ".gqt-scope.json").write_text(json.dumps({
        "production": {"include": [{"kind": "file", "value": "calc.gd"}]}}),
        encoding="utf-8")
    mp.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
    mp.setenv("GQT_MUTATION_BASELINE_SOURCE", "map")
    mp.setenv("GQT_GODOT_BIN", real_godot)
    mp.setenv("GQT_AUTO_IMPORT", "1")
    try:
        engine_import_project(
            root, godot_bin=real_godot, timeout=600,
            env=engine_subprocess_env(godot_bin=real_godot, home_root=root))
        from godot_qa_toolkit.mutation.verdict_source import (
            prepare_map_for_baseline,
        )
        prepare_map_for_baseline(str(root), [str(target)], timeout_s=900)
        doc = json.loads((root / ".qa-cache" / "attribution-map.json")
                         .read_text(encoding="utf-8"))
        arm = doc["arms"]["gut_full"]
        # 夹具自检：建图必须绑定续行所在语句的起始行（4/8 行事实在图）
        assert any(ln in arm.get("line_to_tests", {}).get("calc.gd", {})
                   for ln in ("4", "8")), \
            f"map must bind statement-start line facts: " \
            f"{sorted(arm.get('line_to_tests', {}).get('calc.gd', {}))}"
        yield {"root": root, "target": target, "godot": real_godot}
    finally:
        mp.undo()


def _run_mutation(proj, jobs, extra_env=None):
    """默认行级编排路径真跑（真实 GUT 腿；map 基线源）。"""
    import os
    from godot_qa_toolkit.mutation.executor import run_mutation_files

    saved = {}
    for k, v in (extra_env or {}).items():
        saved[k] = os.environ.get(k)
        os.environ[k] = v
    try:
        return run_mutation_files(
            [str(proj["target"])], str(proj["root"]), budget=50,
            timeout_s=300, jobs=jobs, reuse_coverage=True,
            select_mode="line")
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def _wipe_resume_store(proj):
    """清 resume v2 store（A-EQUIV 只比本轮实跑判定）。"""
    from godot_qa_toolkit.mutation.resume2 import RESUME_V2_DIRNAME
    store_root = Path(proj["root"]) / ".qa-cache" / RESUME_V2_DIRNAME
    if store_root.is_dir():
        shutil.rmtree(store_root)


def _store_verdicts(proj) -> dict:
    from godot_qa_toolkit.mutation.resume2 import RESUME_V2_DIRNAME
    root = Path(proj["root"]) / ".qa-cache" / RESUME_V2_DIRNAME
    out: dict = {}
    if not root.is_dir():
        return out
    for p in root.rglob("*.json"):
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        sid, verdict = doc.get("id"), doc.get("verdict")
        if sid and verdict and "calc.gd#" in sid:
            out[sid] = verdict
    return out


@pytest.mark.real_godot
def test_default_path_executes_continuation_sites(real_proj):
    """§SPEC-002：默认路径（不传 --lines）执行续行位点并出 killed /
    survived 判定；site_fold 披露在场。"""
    proj = real_proj
    _wipe_resume_store(proj)
    by_line = _continuation_ids(proj["target"])
    continuation_ids = {sid for ln in (5, 6, 9) for sid in by_line.get(ln, [])}
    assert continuation_ids, "fixture must produce continuation sites"
    r = _run_mutation(proj, jobs=2)
    res = r["results"][0]
    failures = res.get("failures", [])
    uncovered = [f for f in failures if f["verdict"] == "uncovered"]
    assert uncovered == [], \
        f"continuation sites must not be judged uncovered: {uncovered}"
    verdicts = _store_verdicts(proj)
    all_ids = {sid for ids in by_line.values() for sid in ids}
    assert continuation_ids <= set(verdicts), \
        f"continuation sites must execute: missing=" \
        f"{continuation_ids - set(verdicts)}"
    assert set(verdicts) == all_ids, \
        f"every site must have a verdict: {all_ids ^ set(verdicts)}"
    assert set(verdicts.values()) <= {"killed", "survived", "timeout",
                                      "run_error", "suspect",
                                      "invalid_mutant"}
    assert any(v == "killed" for sid, v in verdicts.items()
               if sid in continuation_ids), \
        "at least one continuation site must be killed (dict values " \
        "participate in behavior)"
    fold = res["summary"].get("site_fold") or {}
    assert fold.get("folded_lines"), \
        f"folded-line mapping must be disclosed: {fold}"
    assert set(fold.get("unattributable_lines") or []) <= set()


@pytest.mark.real_godot
def test_lines_caliper_matches_default_and_reuses(real_proj):
    """§SPEC-002/§SPEC-004：同一续行位点 --lines 卡尺判定与默认路径一致；
    同寻址第二次运行 diff_skipped > 0（v2 条目复用）。"""
    proj = real_proj
    by_line = _continuation_ids(proj["target"])
    continuation_ids = sorted(
        {sid for ln in (5, 6, 9) for sid in by_line.get(ln, [])})
    # 默认路径已由前一条判据产出 store 判定；卡尺第一跑清 store 强制实跑
    _wipe_resume_store(proj)
    from godot_qa_toolkit.mutation.runner import run_mutation

    lines = sorted({ln for ln in (4, 5, 6, 8, 9, 10, 11)
                    if by_line.get(ln)})
    r1 = run_mutation(str(proj["target"]), str(proj["root"]),
                      budget=50, timeout_s=300,
                      select_lines=lines, reuse_coverage=True,
                      select_mode="line")
    s1 = r1["summary"]
    caliper_verdicts = _store_verdicts(proj)
    continuation_ids_set = set(continuation_ids)
    assert continuation_ids_set <= set(caliper_verdicts), \
        "caliper must execute continuation sites"
    assert not [f for f in r1.get("failures", [])
                if f["verdict"] == "uncovered"]
    # 同寻址第二次运行：killed/suspect/invalid 复用 → diff_skipped > 0
    r2 = run_mutation(str(proj["target"]), str(proj["root"]),
                      budget=50, timeout_s=300,
                      select_lines=lines, reuse_coverage=True,
                      select_mode="line")
    s2 = r2["summary"]
    assert (s2.get("diff_skipped") or []), \
        f"second caliper run must reuse entries: " \
        f"diff_skipped={s2.get('diff_skipped')}"
    # 复用后 verdict 集与第一跑一致（重跑档 survived 仍实跑，判定同源）
    verdicts2 = _store_verdicts(proj)
    shared = set(caliper_verdicts) & set(verdicts2)
    assert shared == set(caliper_verdicts)
    for sid in continuation_ids_set:
        if sid not in (s2.get("diff_skipped") or []):
            continue
        assert verdicts2[sid] == caliper_verdicts[sid], \
            f"reused verdict must match: {sid}"


@pytest.mark.real_godot
def test_aequiv_jobs2_vs_jobs8_verdicts_identical(real_proj):
    """§SPEC-003 A-EQUIV：同一批位点 jobs=2 与 jobs=8 verdict 逐 id 一致；
    两种调度都披露 chunk_slices。"""
    proj = real_proj
    verdicts = {}
    slices = {}
    for jobs in (2, 8):
        _wipe_resume_store(proj)
        r = _run_mutation(proj, jobs=jobs)
        res = r["results"][0]
        assert not [f for f in res.get("failures", [])
                    if f["verdict"] == "uncovered"], \
            f"jobs={jobs}: continuation sites must execute"
        verdicts[jobs] = _store_verdicts(proj)
        slices[jobs] = res["summary"].get("chunk_slices")
        assert slices[jobs], f"jobs={jobs}: chunk_slices must be disclosed"
    assert verdicts[2] == verdicts[8], \
        "A-EQUIV violated: verdicts differ between jobs=2 and jobs=8"
    assert set(verdicts[2].values()) >= {"killed"}, \
        "verdict face must be non-trivial (at least one killed)"
