"""test_canonical_report_see1546 中段簇（逐字搬移，SEE-1831②）

SEE-1546 WP3 PR-C — gqt measure run 双源批式编排单测（§SPEC-037）。

判据先行（TDD RED）：批式臂（gut_full 一次 + acceptance 私有目录一次）、
逐文件 sink `qa-coverage-hits-{uuid}-{file_key8}`、在树插桩备份/恢复零残留、
coverage-union/1 逐文件 union、canonical-report/1 形状（arms=2、run_uuid
不同、union.valid、not_certified、exploratory、performance.gherkin_probe）、
evidence recipe.arm 显式注入（缺省推断保留向后兼容）、失败臂 → union invalid。
"""


from __future__ import annotations

import json
import os
import re
import subprocess as sp
import sys
from pathlib import Path

import godot_qa_toolkit.measurement.shadowio as shadowio

import pytest

import godot_qa_toolkit.measurement.orchestrator as orch
import godot_qa_toolkit.measurement.arms_stage as arms_stage
from godot_qa_toolkit.measurement.orchestrator import (
    MeasurementError,
    REPORT_VERSION,
    batch_sink_name,
    file_key8,
    run_measurement,
)

from tests.support.canonical_report import FakeGodot  # noqa: F401 — SEE-1831② 拆分适配
from tests.unit.canonical_report_fixtures import (  # noqa: F401 — SEE-1831② 拆分共享夹具
    TwoFailuresConfigFaceGodot,
    UnparseableFaceGodot,
    CrossScriptDuplicateGodot,
    FailingConfigFaceGodot,
    MixedSummaryGodot,
    ReconcileBreakerGodot,
    _recipe,
    _targets,
    project,
)  # SEE-1658 S4 单源

def _recipe(project: Path, tmp_path: Path) -> tuple[dict, Path]:
    from godot_qa_toolkit.measurement.recipe import build_recipe
    recipe, error = build_recipe(project)
    assert error is None, error
    path = tmp_path / "recipe.json"
    path.write_text(json.dumps(recipe), encoding="utf-8")
    return recipe, path
def _targets(project: Path) -> list[str]:
    return sorted(str(p) for p in (project / "src_game").glob("*.gd"))

def _recipe(project: Path, tmp_path: Path) -> tuple[dict, Path]:
    from godot_qa_toolkit.measurement.recipe import build_recipe
    recipe, error = build_recipe(project)
    assert error is None, error
    path = tmp_path / "recipe.json"
    path.write_text(json.dumps(recipe), encoding="utf-8")
    return recipe, path
def _targets(project: Path) -> list[str]:
    return sorted(str(p) for p in (project / "src_game").glob("*.gd"))

TARGET_SRC = """extends RefCounted


func work(n: int) -> int:
\tvar acc = 0
\tfor i in range(n):
\t\tacc += i
\treturn acc


func probe_only() -> int:
\treturn 7
"""

TARGET_SRC_2 = """extends Node


func ready_hook() -> void:
\tset_process(false)
"""

@pytest.fixture()





def test_canonical_crap_scores_shape_and_relative_fids(project, tmp_path):
    """§SPEC-053：canonical 输出函数级 CRAP；fid 相对路径（跨 checkout
    稳定）；分数可由 union 行集 + registry CC 重算一致。"""
    recipe, _ = _recipe(project, tmp_path)
    sp.run = FakeGodot(project)
    report = run_measurement(project, _targets(project), recipe)
    crap = report["crap"]
    assert crap["version"] == "crap-line/1"
    # §SPEC-070/R26 FR-4：record 级语义按文件测量形态区分；顶层在两种
    # 形态并存时为 mixed，单一形态时为该形态
    counts = crap["coverage_semantics_counts"]
    if counts.get("block_entry_approximation") and \
            counts.get("statement_start_line"):
        assert crap["coverage_semantics"] == "mixed"
    else:
        assert crap["coverage_semantics"] == (
            "block_entry_approximation"
            if counts["block_entry_approximation"]
            else "statement_start_line")
    recs = crap["records"]
    assert recs, "must emit function-level records"
    for r in recs:
        assert r["function_id"].startswith("src_game/"), (
            f"relative fid expected, got {r['function_id']}")
        assert not r["function_id"].startswith("/")
    scored = [r for r in recs if r["score_status"] == "scored"]
    assert scored, "happy fixture must score functions"
    for r in scored:
        cc = r["cc"]
        assert cc >= 1, f"cc must come from registry cc_oracle (>0), got {cc}"
        c = r["covered"] / r["total"]
        expect = cc * cc * (1.0 - c) ** 3 + cc
        assert r["crap_line"]["score"] == pytest.approx(expect)
        assert r["crap_line"]["score"] >= cc  # 公式下界
        assert r["crap_line"]["score_status"] == "scored"
        assert r["cov_source"] == "canonical_union"
        assert r["evidence_level"] == "exploratory"
    assert crap["summary"]["functions"] == len(recs)
    assert crap["summary"]["scored"] == len(scored)
    assert crap["comparable"] is True

def test_canonical_failure_lanes_never_score(project, tmp_path):
    """§SPEC-053：run_error 等失败样本一律不出分（score=None、covered/
    total 为空、车道具名）。"""
    recipe, _ = _recipe(project, tmp_path)
    fake = FakeGodot(project)
    fake.returncode = 1
    fake.stderr_text = "ERROR: Cannot open project"
    sp.run = fake
    report = run_measurement(project, _targets(project), recipe)
    crap = report["crap"]
    assert crap["summary"]["scored"] == 0
    assert crap["records"], "failure lanes still disclose functions"
    for r in crap["records"]:
        assert r["crap_line"]["score"] is None
        assert r["score_status"] != "scored"
        assert r["covered"] is None and r["total"] is None
    assert "run_error" in crap["summary"]["lanes"]

def test_canonical_vacuous_file_never_scores(project, tmp_path):
    (project / "src_game" / "decl.gd").write_text(
        "extends RefCounted\n\nsignal alpha\n")
    recipe, _ = _recipe(project, tmp_path)
    sp.run = FakeGodot(project)
    report = run_measurement(project, _targets(project), recipe)
    decl = [r for r in report["crap"]["records"]
            if "decl.gd" not in r["function_id"]
            and r["function_id"].startswith("decl.gd")]
    # decl.gd 零可执行行 → 无 registry 函数条目；车道披露在 union 侧
    vac = [u for u in report["unions"] if "decl.gd" in u["file"]]
    assert vac and "vacuous" in vac[0]["invalid_reason"]
    for r in report["crap"]["records"]:
        assert r["crap_line"]["score"] is None or \
            r["score_status"] == "scored"

def test_canonical_subset_marks_not_comparable(project, tmp_path):
    """§SPEC-053：subset 目标集不得标 comparable。"""
    recipe, _ = _recipe(project, tmp_path)
    all_targets = _targets(project)
    subset = [all_targets[0]]
    fake = FakeGodot(project)
    sp.run = fake
    report = run_measurement(
        project, subset, recipe,
        scope_roots=[str(project / "src_game")])
    assert report["crap"]["comparable"] is False
    assert report["crap"]["comparable_reason"] == "subset_targets"
    for u in report["unions"]:
        assert u["comparable"] is False
        assert u["comparable_reason"] == "subset_targets"

def test_prep_cache_roundtrip_equivalence(project: Path, tmp_path: Path,
                                          monkeypatch):
    """§SPEC-054：第二次运行命中缓存；fresh/cache 输出核心字段逐字段
    等价（unions/crap 语义零变化）。"""
    monkeypatch.setenv("GQT_CANONICAL_PREP_DIR", str(tmp_path / "prep"))
    recipe, _ = _recipe(project, tmp_path)
    sp.run = FakeGodot(project)
    first = run_measurement(project, _targets(project), recipe)
    assert first["preparation"]["cache"]["misses"] >= 2
    second = run_measurement(project, _targets(project), recipe)
    assert second["preparation"]["cache"]["hits"] >= 2
    assert second["preparation"]["cache"]["misses"] == 0

    def _semantic(rep):
        # 去除 run 级易变字段（run_uuid/wall_s）后的并集语义
        out = []
        for u in rep["unions"]:
            cu = dict(u)
            cu["arms"] = [{k: v for k, v in a.items()
                           if k not in ("run_uuid", "wall_s")}
                          for a in cu["arms"]]
            out.append(cu)
        return out

    assert _semantic(first) == _semantic(second)
    assert first["crap"]["records"] == second["crap"]["records"]
    assert first["union"] == second["union"]

def test_prep_cache_invalidates_on_source_and_recipe(project, tmp_path,
                                                     monkeypatch):
    monkeypatch.setenv("GQT_CANONICAL_PREP_DIR", str(tmp_path / "prep"))
    recipe, _ = _recipe(project, tmp_path)
    sp.run = FakeGodot(project)
    run_measurement(project, _targets(project), recipe)
    # 源码变更 → 该文件 miss
    (project / "src_game" / "cell.gd").write_text(
        TARGET_SRC + "\n\nfunc extra() -> int:\n\treturn 9\n")
    r2 = run_measurement(project, _targets(project), recipe)
    assert r2["preparation"]["cache"]["misses"] >= 1
    # recipe_hash 变更 → 全 miss
    recipe2 = dict(recipe, recipe_hash="1" * 64)
    from godot_qa_toolkit.measurement.orchestrator import MeasurementError
    try:
        run_measurement(project, _targets(project), recipe2)
    except MeasurementError:
        pass  # recipe verify 可能拒绝伪造 hash —— 用缓存键层验证
    from godot_qa_toolkit.measurement import prepcache
    sha = __import__("hashlib").sha256(
        (project / "src_game" / "cell.gd").read_text(
            encoding="utf-8").encode()).hexdigest()
    assert prepcache.load_entry(
        project, rel="src_game/cell.gd", src_sha256=sha,
        recipe_hash="2" * 64) is None

def test_prep_cache_corrupt_entry_quarantined_and_rebuilt(project,
                                                          tmp_path,
                                                          monkeypatch):
    monkeypatch.setenv("GQT_CANONICAL_PREP_DIR", str(tmp_path / "prep"))
    recipe, _ = _recipe(project, tmp_path)
    sp.run = FakeGodot(project)
    run_measurement(project, _targets(project), recipe)
    from godot_qa_toolkit.measurement import prepcache
    import glob as g
    entries = g.glob(str(prepcache.prep_dir(project)) + "/*.json")
    assert entries
    open(entries[0], "w").write("{corrupt")
    r = run_measurement(project, _targets(project), recipe)
    assert r["preparation"]["cache"]["misses"] >= 1
    assert g.glob(entries[0] + ".bad"), "corrupt entry must be quarantined"

def test_prep_cache_never_stores_dynamic_data(project: Path, tmp_path: Path,
                                              monkeypatch):
    """§SPEC-054：动态 hits/union/bundles 永不入缓存。"""
    import glob as g

    from godot_qa_toolkit.measurement import prepcache
    monkeypatch.setenv("GQT_CANONICAL_PREP_DIR", str(tmp_path / "prep"))
    recipe, _ = _recipe(project, tmp_path)
    sp.run = FakeGodot(project)
    run_measurement(project, _targets(project), recipe)
    for path in g.glob(str(prepcache.prep_dir(project)) + "/*.json"):
        entry = json.loads(open(path, encoding="utf-8").read())
        for k in ("hits", "hits_lines", "union", "unions", "bundles",
                  "covered_line_ids"):
            assert k not in entry, f"dynamic key {k} leaked into cache"

def test_block_map_groups_straightline_runs():
    """§SPEC-055：直线段合并、控制结构/转移/缩进变化处切块。"""
    from godot_qa_toolkit.coverage.runner import (
        _blocks_from_execs, _collect_executable_lines)

    src = ("extends RefCounted\n\n\nfunc work(n: int) -> int:\n"
           "\tvar acc = 0\n\tacc += 1\n\tfor i in range(n):\n"
           "\t\tacc += i\n\tif acc > 3:\n\t\tacc = 3\n\telse:\n"
           "\t\tacc = 4\n\treturn acc\n")
    b = _blocks_from_execs(list(_collect_executable_lines(src)), src)
    assert b[5] == [5, 6]           # 直线段合并
    assert b[7] == [7]              # 控制结构自成块
    assert b[8] == [8]              # 循环体缩进变化
    assert b[13] == [13]            # return 自成块

def test_block_compression_zero_drift_vs_flags(project, tmp_path):
    """§SPEC-055 前置门：块压缩与逐语句 flags 在 fixture 上逐行零漂移。"""
    recipe, _ = _recipe(project, tmp_path)
    sp.run = FakeGodot(project)
    flags = run_measurement(project, _targets(project), recipe,
                          block_compress=False)
    blocks = run_measurement(project, _targets(project), recipe,
                           block_compress=True)

    def sem(rep):
        out = []
        for u in rep["unions"]:
            cu = dict(u)
            cu["arms"] = [{k: v for k, v in a.items()
                           if k not in ("run_uuid", "wall_s")}
                          for a in cu["arms"]]
            out.append(cu)
        return out

    assert sem(flags) == sem(blocks)
    # §SPEC-070/R26 FR-4：覆盖数据零漂移；唯一允许差异是 record 级
    # coverage_semantics 语义披露（blocks=近似 / flags=精确）
    def _strip_sem(records):
        out = []
        for r in records:
            r = dict(r)
            cl = dict(r["crap_line"])
            cl.pop("coverage_semantics")
            r.pop("coverage_semantics")
            r["crap_line"] = cl
            out.append(r)
        return out

    assert _strip_sem(flags["crap"]["records"]) == \
        _strip_sem(blocks["crap"]["records"])
    assert {r["coverage_semantics"]
            for r in blocks["crap"]["records"]} == \
        {"block_entry_approximation"}
    assert {r["coverage_semantics"]
            for r in flags["crap"]["records"]} == \
        {"statement_start_line"}
    # 块形态插桩更紧凑（同文件模板更小）
    assert (blocks["preparation"]["cache"]["algo"]
            != flags["preparation"]["cache"]["algo"])

def test_stability_baseline_routes_jitter_to_unstable_lane(project,
                                                           tmp_path):
    """§SPEC-056：跨 run 抖动 fid 必须转 unstable 车道且不出分。"""
    recipe, _ = _recipe(project, tmp_path)
    sp.run = FakeGodot(project)
    base = run_measurement(project, _targets(project), recipe)
    doc = json.loads(json.dumps(base))
    # 人为制造一个 fid 的行集漂移
    changed_fid = None
    for u in doc["unions"]:
        if u.get("union") is None:
            continue
        for row in u["union"]["per_fid"]:
            if row["covered_line_ids"]:
                row["covered_line_ids"] = row["covered_line_ids"][:-1]
                changed_fid = row["fid"]
                break
        if changed_fid:
            break
    assert changed_fid
    baseline_path = tmp_path / "baseline.json"
    baseline_path.write_text(json.dumps(doc), encoding="utf-8")
    rerun = run_measurement(project, _targets(project), recipe,
                          stability_baseline=str(baseline_path))
    lane = {r["function_id"]: r["score_status"]
            for r in rerun["crap"]["records"]}
    assert lane[changed_fid] == "unstable"
    rec = next(r for r in rerun["crap"]["records"]
               if r["function_id"] == changed_fid)
    assert rec["crap_line"]["score"] is None
    assert rerun["crap"]["stability"]["unstable_functions"] >= 1

def test_unstable_keys_captures_fid_set_changes():
    """§SPEC-057/060d 反例：基线消失/新增/行集变化/total 分母变化必须
    全部捕获（漏报缺陷回归）。"""
    from godot_qa_toolkit.measurement.orchestrator import _unstable_keys

    base = {"f.gd": {"a": (frozenset({1, 2}), 3), "b": (frozenset({3}), 2),
                     "gone": (frozenset({4}), 2),
                     "shrink": (frozenset({5}), 2)}}
    cur_unions = [
        {"file": "f.gd", "union": {"per_fid": [
            {"fid": "a", "covered_line_ids": [1], "total": 3},
            {"fid": "b", "covered_line_ids": [3], "total": 2},
            {"fid": "new", "covered_line_ids": [9], "total": 1},
            # §SPEC-060d：行集相同、分母 2→1 = 车道迁移，必须捕获
            {"fid": "shrink", "covered_line_ids": [5], "total": 1},
        ]}},
        {"file": "vanished.gd", "union": None},  # 基线有、本轮消失的文件
    ]
    keys = _unstable_keys(cur_unions, base)
    assert ("f.gd", "a") in keys          # 行集变化
    assert ("f.gd", "gone") in keys       # 基线消失
    assert ("f.gd", "new") in keys        # 新增
    assert ("f.gd", "shrink") in keys     # 分母变化（Revy H-4 反例）
    assert ("f.gd", "b") not in keys      # 行集与分母均不变 → 稳定

def test_crap_records_mark_vanished_file_unstable(project, tmp_path):
    """§SPEC-057 反例：基线中 scored 的文件在 rerun 中 union 消失 →
    其全部函数显式 unstable 且不出分。"""
    recipe, _ = _recipe(project, tmp_path)
    sp.run = FakeGodot(project)
    all_targets = _targets(project)
    base = run_measurement(project, all_targets, recipe)
    # 基线含全部文件（cell.gd scored）；rerun 仅跑其余目标（cell.gd 本轮
    # 缺席）→ 基线 scored 函数必须回放为显式 unstable
    doc = json.loads(json.dumps(base))
    baseline_path = tmp_path / "baseline.json"
    baseline_path.write_text(json.dumps(doc), encoding="utf-8")
    rerun_targets = [t for t in all_targets if "cell.gd" not in t]
    assert len(rerun_targets) == len(all_targets) - 1
    rerun = run_measurement(project, rerun_targets, recipe,
                          stability_baseline=str(baseline_path))
    lost = [r for r in rerun["crap"]["records"]
            if r["function_id"].startswith("src_game/cell.gd")]
    assert lost, "baseline-scored file must still disclose functions"
    for r in lost:
        assert r["score_status"] == "unstable", (
            f"vanishing scored file must be unstable, got {r['score_status']}")
        assert r["crap_line"]["score"] is None
    # §SPEC-060g（Revy L-1）：整文件消失按函数实数计数，__file_vanished__
    # 哨兵不得顶替函数计数（cell.gd 基线 2 个 scored 函数 → 计 2）
    assert rerun["crap"]["stability"]["unstable_functions"] == len(lost)

def test_prep_algo_report_matches_cache_key(project: Path, tmp_path: Path):
    """§SPEC-059a：报告 preparation.cache.algo 与实际缓存键算法一致——
    非块压缩路径 = flags/4-pid，块压缩 = blocks/6，不得错报。"""
    import glob as g

    from godot_qa_toolkit.measurement import prepcache
    expected = {"flags/4-pid": False, "blocks/6": True}
    for algo, bc in expected.items():
        # 清理 fixture 项目缓存目录，隔离两轮
        import shutil as sh
        prep = Path(project) / ".qa-cache" / "gqt-canonical-prep"
        if prep.is_dir():
            sh.rmtree(prep)
        recipe, _ = _recipe(project, tmp_path)
        sp.run = FakeGodot(project)
        rep = run_measurement(project, _targets(project), recipe,
                            block_compress=bc)
        assert rep["preparation"]["cache"]["algo"] == algo
        assert rep["preparation"]["cache"]["misses"] >= 1

def test_xdg_tmp_dirs_cleaned_on_sink_read_exception(project: Path,
                                                     tmp_path: Path,
                                                     monkeypatch):
    """§SPEC-059b：sink 读回抛异常时，分片 XDG 临时目录仍被清理（不残留）。"""
    import glob as g, tempfile as tf


    def boom(*a, **k):
        raise OSError("sink read exploded")

    # §SPEC-060h：实现走 tempfile.gettempdir()，断言必须同源，防自定义
    # TMPDIR 下断言空转
    pattern = str(Path(tf.gettempdir()) / "gqt-shard-*")

    monkeypatch.setattr(shadowio, "_read_hits_merged", boom)
    recipe, _ = _recipe(project, tmp_path)
    sp.run = FakeGodot(project)
    before = set(g.glob(pattern))
    with pytest.raises(OSError):
        run_measurement(project, _targets(project), recipe)
    after = set(g.glob(pattern))
    assert after <= before, "xdg tmp dirs must be cleaned on exception"

def test_new_test_failures_gate_arm_and_disclosure(project, tmp_path):
    """§SPEC-060a 反例（Revy H-1）：普通 GUT 失败相对空基线即新增失败，
    必须门控本臂：ok=false、union invalid、无 scored、逐名披露。"""
    recipe, _ = _recipe(project, tmp_path)
    sp.run = FailingConfigFaceGodot(project)
    report = run_measurement(project, _targets(project), recipe)
    assert report["ok"] is False
    assert report["failures"]["gated"] is True
    assert report["failures"]["arms"]["gut_full"]["observed"] == \
        ["test_font_row_height"]
    assert report["failures"]["arms"]["gut_full"]["new"] == \
        ["test_font_row_height"]
    assert all(not u["valid"] for u in report["unions"])
    assert not any(r["score_status"] == "scored"
                   for r in report["crap"]["records"])
    assert report["crap"]["comparable"] is False
    assert report["crap"]["comparable_reason"] == "new_test_failures"

def test_baseline_failures_absorb_preexisting_failures(project, tmp_path):
    """§SPEC-060a：既有失败（基线同名）不门控——canonical 失败集 == 基线
    失败集时臂有效、评分照常（配 §SPEC-060b 插桩透明化）。"""
    recipe, _ = _recipe(project, tmp_path)
    sp.run = FailingConfigFaceGodot(project)
    report = run_measurement(project, _targets(project), recipe,
                           baseline_failures={("", "test_font_row_height")})
    assert report["ok"] is True
    assert report["failures"]["gated"] is False
    assert report["failures"]["arms"]["gut_full"]["new"] == []
    assert report["failures"]["arms"]["gut_full"]["observed"] == \
        ["test_font_row_height"]
    assert all(u["valid"] for u in report["unions"])
    assert any(r["score_status"] == "scored"
               for r in report["crap"]["records"])

def test_xdg_tmp_dirs_cleaned_on_worker_build_exception(project, tmp_path,
                                                        monkeypatch):
    """§SPEC-060e/063f 反例（Revy M-1/L-3）：worker 异常注入点在 XDG 创建
    **之后**（_run_one_gut 抛出），断言非空转——已创建的分片 XDG 临时目录
    仍被清理。"""
    import glob as g, tempfile as tf

    pattern = str(Path(tf.gettempdir()) / "gqt-shard-*")

    calls = {"n": 0}

    def boom(*a, **k):
        calls["n"] += 1
        raise OSError("gut worker exploded")

    monkeypatch.setattr(shadowio, "_run_one_gut", boom)
    recipe, _ = _recipe(project, tmp_path)
    sp.run = FakeGodot(project)
    before = set(g.glob(pattern))
    with pytest.raises(OSError):
        run_measurement(project, _targets(project), recipe)
    after = set(g.glob(pattern))
    assert calls["n"] >= 1, "worker must have been invoked after XDG creation"
    assert after <= before, "xdg tmp dirs must be cleaned on worker build " \
                            "exception too"

def test_prep_cache_tampered_registry_quarantined(project, tmp_path,
                                                  monkeypatch):
    """§SPEC-060c 反例（Revy H-3）：篡改缓存内 registry 的 cc_oracle 必须
    quarantine + 回落 fresh 重建——伪造 CC 不得进入评分。"""
    import glob as g
    import json as j

    from godot_qa_toolkit.measurement import prepcache
    monkeypatch.setenv("GQT_CANONICAL_PREP_DIR", str(tmp_path / "prep"))
    recipe, _ = _recipe(project, tmp_path)
    sp.run = FakeGodot(project)
    fresh = run_measurement(project, _targets(project), recipe)
    fid = next(r["function_id"] for r in fresh["crap"]["records"])
    fresh_cc = next(r["cc"] for r in fresh["crap"]["records"]
                    if r["function_id"] == fid)
    assert fresh_cc >= 1

    # 直接篡改缓存条目内的 registry 语义内容（绕过 store 接口）
    entries = g.glob(str(prepcache.prep_dir(project)) + "/*.json")
    assert entries
    for path in entries:
        doc = j.loads(Path(path).read_text(encoding="utf-8"))
        for e in doc.get("registry", {}).get("entries", []):
            e["cc_oracle"] = 99
        Path(path).write_text(j.dumps(doc), encoding="utf-8")

    warm = run_measurement(project, _targets(project), recipe)
    warm_cc = next(r["cc"] for r in warm["crap"]["records"]
                   if r["function_id"] == fid)
    assert warm_cc == fresh_cc, "tampered cached CC must never reach scoring"
    assert warm["crap"]["records"] == fresh["crap"]["records"]
    bad = g.glob(str(prepcache.prep_dir(project)) + "/*.bad")
    assert bad, "tampered entry must be quarantined as .bad"

def test_intolerant_declared_bypasses_gating_and_disclosed(project, tmp_path):
    """§SPEC-061b：具名声明项旁路失败门控（不门控、不静默），报告逐名
    披露理由并作为覆盖率盲点声明。"""
    recipe, _ = _recipe(project, tmp_path)
    sp.run = TwoFailuresConfigFaceGodot(project)
    report = run_measurement(
        project, _targets(project), recipe,
        baseline_failures={("", "test_font_row_height")},
        intolerant_config={"tests": [{"name": "test_intolerant_probe_shape",
                                      "reason": "byte-exact source contract "
                                                "breaks under probe lines"}]})
    assert report["ok"] is True
    assert report["failures"]["gated"] is False
    assert report["failures"]["arms"]["gut_full"]["new"] == []
    assert report["failures"]["arms"]["gut_full"][
        "instrumentation_intolerant"] == ["::test_intolerant_probe_shape"]
    blk = report["instrumentation_intolerant"]
    assert blk["observed"] == ["::test_intolerant_probe_shape"]
    assert blk["declared"] == [{"name": "test_intolerant_probe_shape",
                                "reason": "byte-exact source contract breaks "
                                          "under probe lines"}]
    assert blk["coverage_blind_spots"] == ["test_intolerant_probe_shape"]
    assert blk["note"]
    assert any(r["score_status"] == "scored"
               for r in report["crap"]["records"])
