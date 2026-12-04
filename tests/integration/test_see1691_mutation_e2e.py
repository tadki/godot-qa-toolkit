"""SEE-1691 §SPEC-002/§SPEC-003 — 真机 e2e：默认路径执行续行位点 +
`--lines` 卡尺一致性 + A-EQUIV 对拍。

真机组（pytest -m real_godot）：真实 Godot + 真实 GUT 建图后——
- §SPEC-002：不传 `--lines` 的默认路径（行级选面 + coverage 预筛 + 行级
  签名分组）执行多行语句续行位点并给出 killed / survived 判定（不再恒判
  uncovered）；`--lines` 卡尺与 resume v2 stable id、dry-run 语义一致；
- §SPEC-003：冷通道同一编排路径下不同并发度（jobs=2 vs jobs=8）verdict
  逐 id 一致（A-EQUIV），续行位点在两种调度下都执行，分片披露在场。

原子化（SEE-1684）：模块级只读模板经 `build_real_project_template` 工厂
建好并导入一次（含建好的归属映射），每条用例以真拷贝克隆（禁硬链接）；
用例内可变态（resume store / 选择目录）只落在克隆内。夹具目标含三类续行
形态：多行字典（bonus/gate 值参与行为 → 可杀）、跨行布尔条件（`>` 比较
续行）、单行语句对照。真机组无引擎时具名失败（不静默跳过，A1）。
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from tests.support.real_godot import (
    build_real_project_template,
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


# G5 基线（模块夹具 cli 前捕获）：see1691_template 的建图 cli 在首个
# 用例的协议窗内运行并写脏登记全局——逐用例还原必须落到窗外干净基线
# （SEE-1695 §SPEC-017 第十三轮 CI 实证：还原到夹具内快照仍报 g5=8）。
_G5_BASELINE: dict = {}


@pytest.fixture(autouse=True)
def _restore_registered_globals():
    """SEE-1695 §SPEC-017（CI order 门 G5 探针实证）：本文件的用例经
    进程内 run_mutation 会改写两条探针通道——登记的产品模块全局
    （runner._BASELINE_RED_MAP / _FACE_SCRIPT_BY_BASENAME）与 GQT_*
    环境键。逐用例双通道快照/还原（GQT_* 经 tests/support 单源出口，
    shard 进程自身的 GQT_GODOT_BIN/GQT_FORMS_GUT_DIR/GQT_ISOLATION_REPORT
    按进入时值还原；模块 cli 前基线由 see1691_template 捕获，缺席时
    退化进入快照）。"""
    import importlib

    from tests.support.real_godot import restore_gqt_env, snapshot_gqt_env
    from tests.ci.isolation_probe import GLOBALS_REGISTRY

    globals_snapshot = {}
    for mod_name, attr in GLOBALS_REGISTRY:
        mod = importlib.import_module(mod_name)
        try:
            globals_snapshot[(mod_name, attr)] = getattr(mod, attr)
        except AttributeError:
            globals_snapshot[(mod_name, attr)] = None
    env_snapshot = snapshot_gqt_env()
    yield
    baseline = _G5_BASELINE or globals_snapshot
    for (mod_name, attr), value in baseline.items():
        setattr(importlib.import_module(mod_name), attr, value)
    restore_gqt_env(env_snapshot)


@pytest.fixture(scope="module")
def see1691_template(tmp_path_factory, request):
    """模块级只读模板：组装 → 真实建图（expensive 腿，一次）→ 工厂冻结。

    X1（SEE-1695 §SPEC-017 G5 裁决 B）：建图所需的 GQT_* 开关在本夹具
    内**临时设置、yield 之前还原**——模块夹具不得跨用例持有 GQT_* 键；
    用例体的开关由 function 级 autouse 夹具（_see1691_case_gqt_env）逐
    条设、逐条撤。登记的产品模块全局基线在 cli 前捕获，随模板下发供逐
    用例还原。"""
    global _G5_BASELINE
    from tests.support.r6_replay_flow import _registered_globals_raw
    from tests.support.real_godot import restore_gqt_env, snapshot_gqt_env, \
        set_gqt_env

    if not _G5_BASELINE:
        _G5_BASELINE.update(_registered_globals_raw())
    gut_src = require_gut_addon_src()
    real_godot = require_real_godot()
    import sys
    sys.path.insert(0, str(Path(__file__).parent.parent / "unit"))
    from attribution_fixtures import install_recipe
    from gherkin_fixtures import ensure_addon_metadata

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
    # 建图开关：临时设置（cli 前 snapshot，yield 前 restore——X1 裁决 B）
    env_snapshot = snapshot_gqt_env()
    set_gqt_env({
        "GQT_ATTRIBUTION_MAP_MODE": "auto",
        "GQT_MUTATION_BASELINE_SOURCE": "map",
        "GQT_GODOT_BIN": real_godot,
        "GQT_AUTO_IMPORT": "1",
        # 返修（HIGH-1）后组内分片只授权冷通道（D-003② 边界）——本 e2e
        # 锚定 §SPEC-003 的冷通道判据：显式关 worker（既有逃生门旋钮，
        # 冷路由在 worker 披露块如实具名 cold_worker_disabled）
        "GQT_MUTATION_WORKER": "0",
    })
    try:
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
        template = build_real_project_template(
            root, godot_bin=real_godot,
            env=engine_subprocess_env(godot_bin=real_godot, home_root=root))
        # X1：用例体开关契约随模板下发（autouse 逐条设/撤）
        template.gqt_case_keys = {
            "GQT_ATTRIBUTION_MAP_MODE": "auto",
            "GQT_MUTATION_BASELINE_SOURCE": "map",
            "GQT_GODOT_BIN": real_godot,
            "GQT_AUTO_IMPORT": "1",
            "GQT_MUTATION_WORKER": "0",
        }
        template.g5_globals_baseline = dict(_G5_BASELINE)
        # X1 裁决 B：yield 之前还原——模块夹具不跨用例持有 GQT_* 键
        restore_gqt_env(env_snapshot)
        request.addfinalizer(template.release)
        return template
    except Exception:
        restore_gqt_env(env_snapshot)
        raise


@pytest.fixture()
def _see1691_case_gqt_env(see1691_template):
    """function 级 autouse（X1 裁决 B）：逐用例设置本模块契约开关，
    用例结束撤除（GQT_* 按进入时值还原）——协议窗 before/after 闭合。"""
    from tests.support.real_godot import restore_gqt_env, snapshot_gqt_env, \
        set_gqt_env

    keys = see1691_template.gqt_case_keys
    pre = snapshot_gqt_env()
    set_gqt_env(keys)
    yield
    restore_gqt_env(pre)


@pytest.fixture(autouse=True)
def _restore_registered_globals(_see1691_case_gqt_env, see1691_template):
    """G5（登记全局通道）：逐用例还原到模块 cli 前基线（随模板下发）。"""
    import importlib

    baseline = see1691_template.g5_globals_baseline
    for (mod_name, attr), value in baseline.items():
        setattr(importlib.import_module(mod_name), attr, value)
    yield
    for (mod_name, attr), value in baseline.items():
        setattr(importlib.import_module(mod_name), attr, value)


@pytest.fixture()
def real_proj(see1691_template, tmp_path):
    """每用例真拷贝克隆（A3：禁硬链接）；模板含建好的归属映射。"""
    clone = see1691_template.clone(tmp_path / "proj")
    return {"root": clone, "target": clone / "calc.gd",
            "godot": see1691_template.godot_bin}


def _run_mutation(proj, jobs, **run_kwargs):
    """默认行级编排路径真跑（真实 GUT 腿；map 基线源）。env 开关已由模块
    夹具收口在 auto + map 源。"""
    from godot_qa_toolkit.mutation.executor import run_mutation_files

    return run_mutation_files(
        [str(proj["target"])], str(proj["root"]), budget=50,
        timeout_s=300, jobs=jobs, reuse_coverage=True,
        select_mode="line", **run_kwargs)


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


def _continuation_site_ids(by_line: dict[int, list[str]]) -> set[str]:
    """5/6/9 三类续行形态位点的 stable id（§SPEC-002 判据对象）。"""
    return {sid for ln in (5, 6, 9) for sid in by_line.get(ln, [])}


def _assert_no_uncovered(res: dict) -> None:
    """断言原样搬移（SEE-1691 harden cc 整改，语义不变）：默认路径零
    uncovered。"""
    uncovered = [f for f in res.get("failures", [])
                 if f["verdict"] == "uncovered"]
    assert uncovered == [], \
        f"continuation sites must not be judged uncovered: {uncovered}"


def _assert_verdict_face_complete(verdicts: dict, by_line, continuation_ids):
    """断言原样搬移（SEE-1691 harden cc 整改，语义不变）：全位点有判定、
    判定词汇合法、续行位点在执行面且至少一个 killed。"""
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


def _assert_site_fold_disclosed(fold: dict) -> None:
    """断言原样搬移（SEE-1691 harden cc 整改，语义不变）：折叠映射披露
    在场且零不可归属位点。"""
    assert fold.get("folded_lines"), \
        f"folded-line mapping must be disclosed: {fold}"
    assert set(fold.get("unattributable_lines") or []) <= set()


@pytest.mark.real_godot
def test_default_path_executes_continuation_sites(real_proj):
    """§SPEC-002：默认路径（不传 --lines）执行续行位点并出 killed /
    survived 判定；site_fold 披露在场。"""
    proj = real_proj
    by_line = _continuation_ids(proj["target"])
    continuation_ids = _continuation_site_ids(by_line)
    assert continuation_ids, "fixture must produce continuation sites"
    r = _run_mutation(proj, jobs=2)
    res = r["results"][0]
    _assert_no_uncovered(res)
    verdicts = _store_verdicts(proj)
    _assert_verdict_face_complete(verdicts, by_line, continuation_ids)
    fold = res["summary"].get("site_fold") or {}
    _assert_site_fold_disclosed(fold)


@pytest.mark.real_godot
def test_lines_caliper_matches_default_and_reuses(real_proj):
    """§SPEC-002/§SPEC-004：--lines 卡尺实跑续行位点（零 uncovered）；
    同寻址第二次运行 diff_skipped > 0（v2 条目复用）且复用 verdict 与
    首跑一致。

    SEE-1695 §SPEC-017（CI order 门 G5 探针实证）：进程内 run_mutation
    会写登记的产品模块全局（runner._FACE_SCRIPT_BY_BASENAME）——用例
    结束前按 GLOBALS_REGISTRY 登记面快照还原（协议窗 before/after 闭合）。"""
    import importlib

    from tests.ci.isolation_probe import GLOBALS_REGISTRY

    globals_baseline = {}
    for mod_name, attr in GLOBALS_REGISTRY:
        mod = importlib.import_module(mod_name)
        try:
            globals_baseline[(mod_name, attr)] = getattr(mod, attr)
        except AttributeError:
            globals_baseline[(mod_name, attr)] = None
    proj = real_proj
    by_line = _continuation_ids(proj["target"])
    continuation_ids = set(
        sid for ln in (5, 6, 9) for sid in by_line.get(ln, []))
    from godot_qa_toolkit.mutation.runner import run_mutation

    lines = sorted({ln for ln in (4, 5, 6, 8, 9, 10, 11)
                    if by_line.get(ln)})
    r1 = run_mutation(str(proj["target"]), str(proj["root"]),
                      budget=50, timeout_s=300,
                      select_lines=lines, reuse_coverage=True,
                      select_mode="line")
    caliper_verdicts = _store_verdicts(proj)
    assert continuation_ids <= set(caliper_verdicts), \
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
    verdicts2 = _store_verdicts(proj)
    assert set(verdicts2) == set(caliper_verdicts)
    for sid in (s2.get("diff_skipped") or []):
        assert verdicts2[sid] == caliper_verdicts[sid], \
            f"reused verdict must match: {sid}"
    # G5 闭合：登记全局回到用例前基线（快照还原，见函数头注）
    for (mod_name, attr), value in globals_baseline.items():
        setattr(importlib.import_module(mod_name), attr, value)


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
        # 分片确实生效：片数须超过签名组数（组内拆分发生；worker 披露
        # 决策为冷——见模块夹具 GQT_MUTATION_WORKER=0）
        assert slices[jobs] > len(res["summary"].get("selection_groups")
                                  or []), \
            f"jobs={jobs}: in-group splitting must engage on the cold " \
            f"channel (chunk_slices={slices[jobs]})"
    assert verdicts[2] == verdicts[8], \
        "A-EQUIV violated: verdicts differ between jobs=2 and jobs=8"
    assert "killed" in set(verdicts[2].values()), \
        "verdict face must be non-trivial (at least one killed)"
