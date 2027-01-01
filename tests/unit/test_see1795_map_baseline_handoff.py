"""SEE-1795 回归：map 基线快照字典 key 不匹配 → 默认形态全文件误报退串行。

基点 ``057bcdd4`` 上先红：父层 map 分支合成的 ``baselines`` 只以
None/tests_glob 为键（``map_baseline_snapshots`` 键约定「scoped glob /
None=全量面」），单文件规划 ``_ensure_shared_baseline`` 以 per-file 行级
选面 glob 取键恒取不到 → 每个目标文件误报 ``baseline snapshot failed
... no baseline snapshot returned`` 并整文件退单 worker 串行，并行分片
与覆盖预筛连锁失效。

判据经公开入口 ``executor.run_mutation_files``（tests_glob=None、
``select_mode="line"``、jobs>1）驱动；worker 执行经公开 seam
``executor.run_mutation`` 替身捕获——真实进程池 fork 继承替身，分片
是否携带父层合成基线以替身回传记录断言，零私有引用。
"""


from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

import godot_qa_toolkit.mutation.executor as executor_mod
import godot_qa_toolkit.mutation.planning as planning_mod
import godot_qa_toolkit.mutation.runner as runner_mod
from tests.unit.map_contract_fixtures import (
    _fresh_doc,
    _make_project,
    _write_map,
)


@pytest.fixture(autouse=True, scope="module")
def _restore_baseline_red_map():
    """§SPEC-010：map 源 run_mutation_files 经 executor_impl 对登记全局
    runner._BASELINE_RED_MAP 做原地并集写——模块用例结束后还原快照内容，
    零跨文件残留（用后清场先例同 test_c3_integration_see1631）。"""
    saved = set(runner_mod._BASELINE_RED_MAP)
    yield
    runner_mod._BASELINE_RED_MAP = saved


PROD_SRC = "func f(a):\n\tif a:\n\t\treturn a\n\treturn 0\n"
# 身份脚本段用 res:// 全路径（真建图形态；裸名段会让覆盖投影归属失败）
IDENTITIES = {
    "prod.gd": "res://tests/unit/test_a.gd::test_a",
    "prod2.gd": "res://tests/unit/test_b.gd::test_b",
}


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _map_line_project(tmp_path: Path) -> tuple[Path, list[str]]:
    """两生产文件 + 行级映射证据的最小新鲜地图项目（真实产物形态派生）。"""
    proj = _make_project(tmp_path)
    (proj / "tests" / "unit" / "test_b.gd").write_text(
        "extends GutTest\n", encoding="utf-8")
    (proj / "prod.gd").write_text(PROD_SRC, encoding="utf-8")
    (proj / "prod2.gd").write_text(PROD_SRC, encoding="utf-8")
    doc = _fresh_doc(proj)
    doc["target_files"] = ["prod.gd", "prod2.gd"]
    doc["file_sha256"] = {
        "prod.gd": _sha256(proj / "prod.gd"),
        "prod2.gd": _sha256(proj / "prod2.gd"),
    }
    doc["tests_face"]["tests/unit/test_b.gd"] = _sha256(
        proj / "tests" / "unit" / "test_b.gd")
    doc["instrumentable_lines"] = {
        "prod.gd": [2, 3, 4], "prod2.gd": [2, 3, 4]}
    arm = doc["arms"]["gut_full"]
    arm["test_to_files"] = {
        ident: [rel] for rel, ident in IDENTITIES.items()}
    arm["test_to_lines"] = {
        ident: {rel: [2, 3, 4]} for rel, ident in IDENTITIES.items()}
    arm["line_to_tests"] = {
        rel: {str(ln): [ident] for ln in (2, 3, 4)}
        for rel, ident in IDENTITIES.items()}
    doc["test_verdicts"] = {
        IDENTITIES["prod.gd"]: {"verdict": "red"}}
    _write_map(proj, doc)
    # B08-1 等价适配：选面改账本供面（行事实账本种子；旧图仍在默认位置
    # 供 map 源基线合成——runner 基线切源归 B08-2）。
    from tests.unit.attribution_fixtures import line_facts_map
    line_facts_map(proj, {
        IDENTITIES["prod.gd"]: {"prod.gd": [2, 3, 4]},
        IDENTITIES["prod2.gd"]: {"prod2.gd": [2, 3, 4]}},
        instrumentable={"prod.gd": [2, 3, 4], "prod2.gd": [2, 3, 4]})
    return proj, [str(proj / "prod.gd"), str(proj / "prod2.gd")]


def _install_worker_seam(monkeypatch, records_path: Path) -> None:
    """公开 seam 替身：捕获 worker 实际收到的基线与分片面（fork 继承）。"""
    def fake_run_mutation(file, project_root, **kw):
        baseline = kw.get("precomputed_baseline")
        record = {
            "file": Path(file).name,
            "tests_glob": kw.get("tests_glob"),
            "has_baseline": baseline is not None,
            "retry_ids": list(kw.get("retry_ids") or []),
            "rc": (baseline or {}).get("rc"),
            "red_names": (baseline or {}).get("red_names"),
        }
        with open(records_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record) + "\n")
        n = max(len(record["retry_ids"]), 1)
        return {"ok": True,
                "summary": {"mutants": n, "killed": n, "budget": 50,
                            "scoped": True, "baseline_reused": True},
                "failures": []}
    monkeypatch.setattr(executor_mod, "run_mutation", fake_run_mutation)


def _run_default_shape(tmp_path: Path, monkeypatch) -> tuple[Path, list[dict],
                                                             dict]:
    proj, files = _map_line_project(tmp_path)
    monkeypatch.setenv("GQT_MUTATION_BASELINE_SOURCE", "map")
    monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
    records_path = tmp_path / "worker_seam_records.jsonl"
    _install_worker_seam(monkeypatch, records_path)
    d = executor_mod.run_mutation_files(
        files, str(proj), budget=50, timeout_s=30,
        tests_glob=None, jobs=2, select_mode="line")
    records = [json.loads(line) for line in
               records_path.read_text(encoding="utf-8").splitlines()]
    return proj, records, d


def test_map_line_select_multifile_gets_parent_synthesized_baseline(
        tmp_path, monkeypatch, capsys):
    """§SPEC-001：默认形态（map 源 + 行级选面 + 未传 --tests）多文件规划
    必须取得父层合成的地图基线——worker 分片携带 precomputed_baseline 与
    retry_ids（并行差分面），stderr 无退串行误报，chunk_slices 在场。"""
    _, records, d = _run_default_shape(tmp_path, monkeypatch)
    err = capsys.readouterr().err
    assert "falls back to serial single-worker execution" not in err, err
    assert "verdict baseline sourced from attribution map" in err, err
    by_file: dict[str, list[dict]] = {}
    for r in records:
        by_file.setdefault(r["file"], []).append(r)
    assert set(by_file) == {"prod.gd", "prod2.gd"}, records
    for fname, recs in by_file.items():
        assert all(r["has_baseline"] for r in recs), (fname, records)
        assert all(r["retry_ids"] for r in recs), (fname, records)
        covered = [i for r in recs for i in r["retry_ids"]]
        assert len(covered) == 3, (fname, records)
    for r in d["results"]:
        assert r["summary"].get("chunk_slices", 0) >= 1, r["summary"]
    assert d["ok"] is True


def test_worker_baseline_content_is_map_synthesized(tmp_path, monkeypatch):
    """§SPEC-001（判定语义面）：分片收到的基线就是地图合成快照——红表
    行随地图进入 worker（rc=1、red_names 含地图红测），不是空快照误喂。"""
    _, records, _ = _run_default_shape(tmp_path, monkeypatch)
    assert records, "worker 替身必须被真实进程池执行到"
    for r in records:
        assert r["has_baseline"], r
        assert r["rc"] == 1, r
        if r["file"] == "prod.gd":
            assert r["red_names"] == ["test_a"], r


def test_ensure_shared_baseline_lane_contract_pins(monkeypatch):
    """§SPEC-007 判别力钉（hardener）：`_ensure_shared_baseline` 的车道
    契约行为断言——①双键并存 glob 键优先（键序/短路）；②缺 None 键 +
    jobs>1 → 恰一次冷跑、project_root/None/timeout_s 参数透传、落键缓存；
    ③已有快照零冷跑；④jobs=1 零冷跑；⑤⑥失败快照（None / rc!=0）
    返回 None 且不落键。替身经 executor patch seam（与 SEE-1659 四格钉
    同源），判定面为本文件（§SPEC-007 判据命令）。"""
    calls: list = []

    def fake_snapshot(project_root, tests_glob, timeout_s):
        calls.append((project_root, tests_glob, timeout_s))
        return {"rc": 0, "failures": []}

    monkeypatch.setattr(executor_mod, "_run_baseline_snapshot", fake_snapshot)
    glob_key = "res://tests/unit/.gqt-attr-select/prod/"
    snap_glob = {"rc": 0, "face": "glob"}
    snap_full = {"rc": 0, "face": "full"}
    baselines = {glob_key: snap_glob, None: snap_full}
    got = planning_mod._ensure_shared_baseline("/p", glob_key, 2, 60,
                                               baselines)
    assert got is snap_glob and calls == [], (got, calls)
    calls.clear()
    baselines = {}
    got = planning_mod._ensure_shared_baseline("/p", None, 2, 60, baselines)
    assert calls == [("/p", None, 60)], calls
    assert got == {"rc": 0, "failures": []}, got
    assert baselines.get(None) is got, baselines
    baselines = {None: snap_full}
    got = planning_mod._ensure_shared_baseline("/p", None, 2, 60, baselines)
    assert got is snap_full and calls == [("/p", None, 60)], (got, calls)
    got = planning_mod._ensure_shared_baseline("/p", None, 1, 60, {})
    assert got is None and calls == [("/p", None, 60)], (got, calls)

    def fake_none(project_root, tests_glob, timeout_s):
        calls.append((project_root, tests_glob, timeout_s))
        return None

    monkeypatch.setattr(executor_mod, "_run_baseline_snapshot", fake_none)
    calls.clear()
    baselines = {}
    got = planning_mod._ensure_shared_baseline("/p", None, 2, 60, baselines)
    assert got is None and baselines.get(None) is None, (got, baselines)
    assert calls == [("/p", None, 60)], calls

    def fake_rc1(project_root, tests_glob, timeout_s):
        return {"rc": 1, "tail": "x", "elapsed": 1.0}

    monkeypatch.setattr(executor_mod, "_run_baseline_snapshot", fake_rc1)
    baselines = {}
    got = planning_mod._ensure_shared_baseline("/p", None, 2, 60, baselines)
    assert got is None and baselines.get(None) is None, (got, baselines)
