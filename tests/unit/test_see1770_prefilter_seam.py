"""SEE-1770 §SPEC-003：coverage prefilter seam 二选一收口的防回归钉。

特征钉（收口前现状，收口前后都必须绿）：
- 串行 ``planner._plan_serial`` 与并行 ``planning._plan_diff_phase`` 的
  覆盖段最终都经 ``prefilter.apply_coverage_prefilter`` 单源；同一
  seeded map 上两条路径的 uncovered/pool 划分与披露 source 一致。

收口钉（随收口落地）：
- 两条路径统一经 executor 命名空间解析 ``_apply_coverage_prefilter``
  ——补丁 executor 缝对串行与并行同时生效（单一解析路径）；
- ``executor._apply_coverage_prefilter`` 与 planner 侧适配器同一对象。
"""

import hashlib
import json
import sys
from pathlib import Path


import tests.unit.attribution_fixtures as fx
from godot_qa_toolkit.measurement.recipe import build_recipe
from godot_qa_toolkit import coverlink
from godot_qa_toolkit.mutation import executor, planning, planner
from godot_qa_toolkit.mutation import prefilter

TARGET = "utils/t.gd"
SRC = "extends RefCounted\n\nfunc f(a):\n\tif a > 0:\n\t\treturn 1\n\treturn 0\n"
UNIT = "res://tests/unit/test_a.gd"
GLOB = "res://tests/unit/"


def _proj(tmp_path):
    proj = tmp_path / "proj"
    fx.install_recipe(proj)
    (proj / "utils").mkdir(parents=True)
    (proj / "utils" / "t.gd").write_text(SRC, encoding="utf-8")
    (proj / "tests" / "unit").mkdir(parents=True)
    (proj / "tests" / "unit" / "test_a.gd").write_text(
        "extends Node\n", encoding="utf-8")
    return proj


def _tests_face(proj) -> dict:
    root = Path(proj)
    return {str(p.relative_to(root)):
            hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted((root / "tests").rglob("*.gd"))}


def _write_map(proj, facts) -> None:
    """facts: 完整 res:// 身份 → {目标 rel: 行集}，写成默认路径的 map。"""
    recipe, error = build_recipe(proj)
    assert error is None, error
    raw = fx.report_recipe_hash(proj)
    pristine = fx.pristine_recipe_hash(proj)
    rel = TARGET
    arm = {"test_to_files": {}, "script_to_files": {}, "tests": 0,
           "scripts": 0, "files": 1, "pairs": 0, "function_pairs": 0,
           "test_to_functions": {}, "script_to_functions": {},
           "file_to_tests": {rel: []}, "file_to_scripts": {rel: []},
           "line_pairs": 0, "script_line_pairs": 0, "test_to_lines": {},
           "script_to_lines": {}, "line_to_tests": {}}
    for ident, by_rel in facts.items():
        lines = by_rel.get(rel) or []
        arm["test_to_files"].setdefault(ident, []).append(rel)
        arm["file_to_tests"][rel] = sorted(
            set(arm["file_to_tests"][rel]) | {ident})
        arm["test_to_lines"][ident] = {rel: list(lines)}
        arm["line_pairs"] += len(lines)
        for l in lines:
            key = str(l)
            arm["line_to_tests"].setdefault(rel, {}).setdefault(key, [])
            if ident not in arm["line_to_tests"][rel][key]:
                arm["line_to_tests"][rel][key].append(ident)
    arm["tests"] = len(arm["test_to_files"])
    arm["pairs"] = sum(len(v) for v in arm["test_to_files"].values())
    doc = {
        "schema_version": "test-attribution/7",
        "report_recipe_hash": raw, "recipe_hash_pristine": pristine,
        "project_root": str(proj),
        "identity": "res://script::test_name",
        "causal": {"enabled": False},
        "file_sha256": {rel: hashlib.sha256(
            (Path(proj) / rel).read_bytes()).hexdigest()},
        "target_files": [rel],
        "tests_face": _tests_face(proj),
        "instrumentable_lines": {rel: [2, 3, 4, 5, 6]},
        "test_verdicts": {},
        "feature_sha256": fx._feature_sha_of(proj),
        "arms": {"gut_full": arm},
        "arms_state": {"gut_full": {"state": "valid", "invalid_reason": None,
                                    "bundles": 1, "pairs": arm["pairs"],
                                    "probes_fired": 640, "vacuous": False}},
        "notes": [],
    }
    path = Path(proj) / ".qa-cache" / "attribution-map.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")


def _mutants(proj):
    """真实 collect 的位点（行 4/5/6），按绝对目标路径生成 stable_id。"""
    return executor._collect_mutations(SRC, Path(proj) / TARGET)


def _capture_prefilter_lambdas(monkeypatch):
    """捕获串行/并行两处调用点传给 coverage_gate_callback 的真实
    prefilter lambda（收口改动的确切层面）；gate 结果用罐头值短路。"""
    captured = []
    real_callback = planner.coverage_gate_callback

    def _capture(**kwargs):
        captured.append(kwargs)
        return lambda remaining: ([], [])

    monkeypatch.setattr(planner, "coverage_gate_callback", _capture)
    return captured, real_callback


def _spy_prefilter(monkeypatch):
    """spy 打在消费方命名空间（适配器/lambda 按各自模块全局名绑定），
    委托 coverlink 原实现。"""
    calls = []
    orig = prefilter.apply_coverage_prefilter

    def _spy(executed, file_path, project_root, tests_glob, *a, **k):
        calls.append({"file_path": str(file_path),
                      "project_root": str(project_root),
                      "tests_glob": tests_glob})
        return orig(executed, file_path, project_root, tests_glob, *a, **k)

    monkeypatch.setattr(planner, "apply_coverage_prefilter", _spy)
    return calls


def _lines(items):
    """行级多重集：prefilter 划分的判定语义在行上，形状无关。"""
    out = []
    for m in items:
        line = m.get("line") if isinstance(m, dict) else getattr(m, "line",
                                                                 None)
        out.append(line)
    return sorted(out)


def _run_serial(proj, mutants, monkeypatch):
    store2 = planner.ResumeStoreV2(
        str(proj), str(Path(proj) / TARGET), GLOB, binary_kind="linux",
        identity={"stub": True},
        face_digest=planner.store_face_digest(GLOB, [UNIT],
                                              project_root=str(proj)),
        scene_hash=planner.scene_hash_for(str(proj), Path(proj) / TARGET))
    disclosures: dict = {}
    out = planner._plan_serial(
        store2, Path(proj) / TARGET, str(proj), mutants, "h", {},
        budget=1000, tests_glob=GLOB, binary_kind="linux",
        mutate_all=False, reuse_coverage=True, mutant_slice=None,
        original_src=SRC, disclosures=disclosures,
        identity={"stub": True}, tests_scripts=[UNIT])
    return out, disclosures


def _run_parallel(proj, mutants, monkeypatch):
    target = Path(proj) / TARGET
    map_path = Path(proj) / ".qa-cache" / "attribution-map.json"
    res = planning._plan_diff_phase(
        SRC, mutants, str(target), str(proj), {"stub": True}, None,
        False, GLOB, "linux", tests_scripts=[UNIT], budget=1000,
        reuse_coverage=True,
        selection_meta={"mapping": {"path": str(map_path)}})
    _header, _mutants, _scopes, _identity, _store2, plan, _eq, _face, \
        _ledger, gate = res
    disc = dict(getattr(gate, "prefilter_disclosures", {}) or {})
    return list(plan.executed), list(gate.uncovered), disc


def test_serial_and_parallel_prefilter_lambdas_equivalent(
        tmp_path, monkeypatch):
    """特征钉：串行/并行两处调用点的 prefilter lambda 在同一输入池与同
    一 seeded map 上产出逐位一致，且都命中 coverlink 单源（spy 捕获）。"""
    monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
    proj = _proj(tmp_path)
    _write_map(proj, {UNIT: {TARGET: [4]}})
    # B07b 账本口径：行事实种账本（行 4 覆盖；5/6 可插桩未覆盖）。
    fx.line_facts_map(proj, {UNIT: {TARGET: [4]}},
                      instrumentable={TARGET: [4, 5, 6]})
    calls = _spy_prefilter(monkeypatch)
    captured, _real = _capture_prefilter_lambdas(monkeypatch)
    mutants = _mutants(proj)
    assert len(mutants) >= 9  # pin: implementation-behavior: mutants 预筛变异体列表数量不少于 9 个

    _run_serial(proj, mutants, monkeypatch)
    _run_parallel(proj, mutants, monkeypatch)
    assert len(captured) == 2, "both call sites must reach the gate callback"
    pre_s, pre_p = captured[0]["prefilter"], captured[1]["prefilter"]

    pool = list(mutants)
    unc_s, keep_s = pre_s(pool)
    unc_p, keep_p = pre_p(pool)
    assert _lines(unc_s) == _lines(unc_p)
    assert _lines(keep_s) == _lines(keep_p)
    assert set(_lines(keep_s)) == {4}
    assert set(_lines(unc_s)) == {5, 6}
    assert len(calls) >= 2, "both paths must route through prefilter"
    for call in calls:
        assert call["project_root"] == str(proj)
        assert call["tests_glob"] == GLOB


def test_executor_seam_patch_covers_serial_and_parallel(tmp_path,
                                                        monkeypatch):
    """收口钉：executor 命名空间是唯一解析路径——补丁该缝，两条调用点
    的 lambda 同时命中替身（收口前串行直调 coverlink、绕过缝，本钉红）。"""
    hits: list[str] = []

    def _stub(remaining, *a, **k):
        hits.append("hit")
        return [], list(remaining)

    monkeypatch.setattr(executor, "_apply_coverage_prefilter", _stub)
    captured, _real = _capture_prefilter_lambdas(monkeypatch)
    proj = _proj(tmp_path)
    mutants = _mutants(proj)
    _run_serial(proj, mutants, monkeypatch)
    _run_parallel(proj, mutants, monkeypatch)
    assert len(captured) == 2
    pool = list(mutants)
    captured[0]["prefilter"](pool)
    assert hits, "serial call site must resolve through the executor seam"
    captured[1]["prefilter"](pool)
    assert len(hits) >= 2, "parallel call site must hit the same seam"


def test_executor_binds_planner_adapter():
    """收口钉：executor 命名空间绑定 planner 侧适配器（唯一活适配器）。"""
    assert executor._apply_coverage_prefilter is \
        planner._apply_coverage_prefilter
