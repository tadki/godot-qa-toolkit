"""SEE-1691 §SPEC-003 — 冷通道同签名组内按 mutant 并行分片。

现状（修前）：冷通道按测试集签名分组后每组一个 chunk，有效 `jobs` 被签名
组数钳制——SEE-1683 实测 `--jobs 8` 下 17 个文件中 16 个有效并发为 1。
定案（D-003 ②）：同签名组内按 mutant 分片并行，判定语义零变化——

- 同一批位点串行与并行 verdict 逐 id 一致（A-EQUIV）；
- autoload / 场景链路由（channel_router / worker 资格）不因分片改变：
  每个分片继承组 chunk 的 tests_glob / tests_allow / store 键 / 身份包；
- 有效 jobs 不再仅由组数钳制；分片数、有效并发上限与通道随披露透出；
- 分片间 retry_ids 零重叠（per-id 条目写无竞态，与 `_slice_retry_ids`
  同一纪律）。
"""


from __future__ import annotations

import json
from pathlib import Path

import pytest

from godot_qa_toolkit.mutation import executor, runner, truth_select
from godot_qa_toolkit.mutation.ops import _collect_mutations
from godot_qa_toolkit.mutation.scopemanifest import build_manifest
from godot_qa_toolkit.mutation.testscan import concurrency_disclosure

from tests.unit.attribution_fixtures import install_recipe
import godot_qa_toolkit.gutexec.cold as _gqt_cold
from tests.support.gut_leg_fake import wrap_gut_fake as _wrap_gut_fake

SRC = (
    "extends RefCounted\n"            # 1
    "\n"
    "func pick(flag, a, b):\n"         # 3
    "\tvar d = {\n"                    # 4  语句起始（深度 0）
    '\t\t"alpha": 1,\n'                # 5  续行（boundary 1）
    '\t\t"mid": 1,\n'                  # 6  续行（boundary 1）
    '\t\t"beta": true,\n'              # 7  续行（boundary true）
    "\t}\n"                            # 8
    "\tif (flag and\n"                 # 9  if_branch 起始（深度 0）
    "\t\t\ta > b):\n"                  # 10 续行（comparison >）
    "\t\treturn 1\n"                   # 11 单行语句
    "\treturn 0\n"                     # 12 单行语句
)

KILL_TAIL = "* test_x\n\t\ttest_x [Failed]"


def _mutants_of(target: Path):
    src = target.read_text(encoding="utf-8")
    _, _, mutants, _ = build_manifest(
        src, str(target), _collect_mutations(src, str(target)))
    return mutants


def _project(tmp_path: Path) -> tuple[Path, Path]:
    proj = tmp_path / "proj"
    (proj / "tests" / "unit").mkdir(parents=True)
    (proj / "addons" / "gut").mkdir(parents=True)
    (proj / "addons" / "gut" / "gut_cmdln.gd").write_text("# stub\n")
    (proj / "tests" / "unit" / "test_a.gd").write_text(
        "extends GutTest\nfunc t1() -> void:\n\tpass\n")
    (proj / "tests" / "unit" / "test_b.gd").write_text(
        "extends GutTest\nfunc t2() -> void:\n\tpass\n")
    target = proj / "calc.gd"
    target.write_text(SRC)
    install_recipe(proj)
    return proj, target


def _map_doc(proj: Path, target: Path,
             line_to_tests: dict[int, list[str]]) -> dict:
    """磁盘绑定的 /7 映射夹具（同 see1587 形态；行事实含续行起始行）。"""
    import hashlib

    import tests.unit.attribution_fixtures as attribution_fixtures
    from godot_qa_toolkit.measurement.recipe import build_recipe
    recipe, error = build_recipe(proj)
    assert error is None, error
    raw = attribution_fixtures.report_recipe_hash(proj)
    pristine = attribution_fixtures.pristine_recipe_hash(proj)
    rel = str(target.resolve().relative_to(proj.resolve()))
    test_to_lines: dict[str, dict[str, list[int]]] = {}
    for ln, idents in line_to_tests.items():
        for ident in idents:
            test_to_lines.setdefault(ident, {}).setdefault(rel, []).append(ln)
    test_files = {ident: [rel] for ident in test_to_lines}
    face = {}
    for gd in sorted((proj / "tests").rglob("*.gd")):
        face[str(gd.relative_to(proj))] = hashlib.sha256(
            gd.read_bytes()).hexdigest()
    arm = {
        "test_to_files": test_files,
        "test_to_functions": {}, "script_to_files": {},
        "script_to_functions": {},
        "file_to_tests": {rel: sorted(test_files)},
        "file_to_scripts": {},
        "test_to_lines": {k: {r: sorted(v) for r, v in by_rel.items()}
                          for k, by_rel in test_to_lines.items()},
        "script_to_lines": {},
        "line_to_tests": {rel: {str(ln): sorted(ids)
                                for ln, ids in line_to_tests.items()}},
    }
    return {
        "schema_version": "test-attribution/7",
        "report_recipe_hash": raw, "recipe_hash_pristine": pristine,
        "project_root": str(proj), "identity": "res://script::test_name",
        "causal": {"enabled": False},
        "file_sha256": {rel: hashlib.sha256(
            target.read_bytes()).hexdigest()},
        "test_verdicts": {},
        "feature_sha256": attribution_fixtures._feature_sha_of(proj),
        "target_files": [rel], "tests_face": face,
        "instrumentable_lines": {rel: sorted(line_to_tests)},
        "arms": {"gut_full": arm},
        "arms_state": {"gut_full": {"state": "valid", "bundles": 1,
                                    "pairs": 1}},
        "notes": [],
    }


def _selection_meta(map_path: str) -> dict:
    return {"source": "runtime_mapping",
            "tests": ["res://tests/unit/test_a.gd",
                      "res://tests/unit/test_b.gd"],
            "mapping": {"path": map_path}}


def _chunks_for(proj, target, map_path, jobs):
    from godot_qa_toolkit.mutation.executor import _line_group_chunks
    return _line_group_chunks(
        str(target), str(proj), "res://tests/", "linux",
        _mutants_of(target), _selection_meta(map_path), None, 2.0, 60, 50,
        False, None, run_id="r1", identity=None, worker_channel=None,
        total_sites=12, jobs=jobs)


def _write_group_map(proj: Path, target: Path,
                     line_to_tests: dict[int, list[str]]) -> str:
    """物化磁盘归属映射（组内分片判据共用，形态同 _map_doc）。"""
    map_path = proj / ".qa-cache" / "attribution-map.json"
    map_path.parent.mkdir(parents=True, exist_ok=True)
    map_path.write_text(json.dumps(_map_doc(proj, target, line_to_tests)),
                        encoding="utf-8")
    return str(map_path)


def _assert_slices_cover_whole_group(chunks, target):
    """断言原样搬移（SEE-1691 harden cc 整改，语义不变）：片间 retry_ids
    零重叠，且并集覆盖整组位点。"""
    all_ids = [i for ch in chunks for i in ch["retry_ids"]]
    assert len(all_ids) == len(set(all_ids)), "slices must not overlap ids"
    assert set(all_ids) == {m.stable_id for m in _mutants_of(target)}, \
        "slice union must cover the whole group"


def _assert_slices_inherit_group_chunk(chunks):
    """断言原样搬移（SEE-1691 harden cc 整改，语义不变）：每片继承组
    glob / store 键 / allowlist / 基线形态；分片 worker 名可区分（进度行
    按片落盘，无共享写者）。"""
    for ch in chunks:
        assert ch["tests_glob"] == chunks[0]["tests_glob"]
        assert ch["store_tests_glob"] == chunks[0]["store_tests_glob"]
        assert ch["selection_meta"]["tests_allow"] == \
            chunks[0]["selection_meta"]["tests_allow"]
        assert ch["baseline"] is None and ch["mutate_all"] is False
    # 分片 worker 名可区分（进度行按片落盘，无共享写者）
    workers = {ch["progress"]["worker"] for ch in chunks}
    assert len(workers) == len(chunks)


# ------------------------------------------------------- 组内分片


def test_group_chunks_split_by_mutant_within_signature_group(tmp_path):
    """同签名组内按 mutant 分片：单组 + jobs=4 → min(4, 组内位点数) 片；
    片间 retry_ids 零重叠、并集完整；每片继承组 glob / allowlist / store
    键。"""
    proj, target = _project(tmp_path)
    map_path = _write_group_map(proj, target, {
        4: ["test_a.gd::t1"], 9: ["test_a.gd::t1"],
        11: ["test_a.gd::t1"], 12: ["test_a.gd::t1"],
    })
    chunks, groups, no_mapped = _chunks_for(proj, target, map_path, 4)
    assert no_mapped == []
    assert len(groups) == 1, "one test-set signature → one group"
    n_ids = len({m.stable_id for m in _mutants_of(target)})
    _assert_slices_cover_whole_group(chunks, target)
    assert len(chunks) == min(4, n_ids), \
        f"min(jobs=4, {n_ids} mutants) slices, got {len(chunks)}"
    _assert_slices_inherit_group_chunk(chunks)


def test_group_chunks_respect_jobs_budget(tmp_path):
    proj, target = _project(tmp_path)
    map_path = proj / ".qa-cache" / "attribution-map.json"
    map_path.parent.mkdir(parents=True, exist_ok=True)
    map_path.write_text(json.dumps(_map_doc(proj, target, {
        4: ["test_a.gd::t1"], 9: ["test_a.gd::t1"],
        11: ["test_a.gd::t1"], 12: ["test_a.gd::t1"],
    })), encoding="utf-8")
    n_ids = len({m.stable_id for m in _mutants_of(target)})
    chunks, _groups, _no_mapped = _chunks_for(proj, target, str(map_path), 2)
    assert len(chunks) == min(2, n_ids), \
        f"min(jobs=2, {n_ids} mutants) = 2 slices"


def test_multi_group_all_split_independently(tmp_path):
    """多签名组各自分片：组数 2、jobs=8 → 组内位点数即分片数；组签名
    不串组。"""
    proj, target = _project(tmp_path)
    map_path = proj / ".qa-cache" / "attribution-map.json"
    map_path.parent.mkdir(parents=True, exist_ok=True)
    map_path.write_text(json.dumps(_map_doc(proj, target, {
        4: ["test_a.gd::t1"], 9: ["test_a.gd::t1"],
        11: ["test_b.gd::t2"], 12: ["test_b.gd::t2"],
    })), encoding="utf-8")
    chunks, groups, no_mapped = _chunks_for(proj, target, str(map_path), 8)
    assert no_mapped == []
    assert len(groups) == 2
    n_ids = len({m.stable_id for m in _mutants_of(target)})
    by_sig: dict[tuple, set] = {}
    for ch in chunks:
        sig = tuple(sorted(Path(s).name
                           for s in ch["selection_meta"]["tests"]))
        by_sig.setdefault(sig, set()).update(ch["retry_ids"])
    assert sum(len(v) for v in by_sig.values()) == n_ids
    # 每组分片数 = min(jobs, 组内位点数)，jobs=8 不放大分片数
    assert len(chunks) == sum(min(8, g["mutants"]) for g in groups)


# ------------------------------------------------------- 并发披露


def test_concurrency_disclosure_not_clamped_by_groups_with_slices():
    """有效 jobs 不再仅由组数钳制：分片数 5 ≥ jobs=2 → 不判钳制（旧契约
    「仅当单元数小于请求并发时披露」按分片数延续）；分片数 < jobs 时按
    mutation_sites 具名（新钳制维度）。"""
    assert concurrency_disclosure("line", 1, 2, slices=5) == {}
    cap = concurrency_disclosure("line", 1, 8, slices=5)
    assert cap["jobs"] == 5
    assert cap["jobs_limit_reason"] == "mutation_sites"
    assert cap["selection_groups"] == 1
    assert cap["chunk_slices"] == 5
    # 分片数 == 组数（每组织位点，分片不生效）→ 钳制语义仍是组粒度
    cap = concurrency_disclosure("line", 1, 4, slices=1)
    assert cap["jobs"] == 1
    assert cap["jobs_limit_reason"] == "selection_groups"
    assert cap["chunk_slices"] == 1
    # 旧调用面（无 slices）保持既有契约形状——既有键不删不改
    legacy = concurrency_disclosure("line", 1, 4)
    assert legacy == {"jobs": 1, "selection_groups": 1,
                      "jobs_limit_reason": "selection_groups"}
    assert concurrency_disclosure("full", 1, 8, slices=5) == {}


@pytest.mark.parametrize("jobs_cap_env", [None, "2", "64"])
def test_summary_discloses_slice_count(tmp_path, monkeypatch, jobs_cap_env):
    """编排 summary 透出 chunk_slices 披露（组内分片数）。

    返修（CI 缺陷，Revy 01a23e01 §4）：期望值不得硬编码请求 jobs——编排
    层经 `default_jobs` 按 `jobs_cap()`（缺省 max(2, cpu//2)，
    GQT_MUTATION_JOBS_CAP 可覆写）钳制，标准 CI runner（低核）与本地高核
    机的有效 jobs 不同。期望与产品同源：按钳制后的 effective jobs 计算
    chunk_slices = min(有效 jobs, 组内位点数)、jobs = min(有效 jobs,
    片数)；低 cap（2）与高 cap（64）两臂显式钉环境，三臂在任意核数
    机器上结论一致。"""
    from godot_qa_toolkit.mutation.executor import default_jobs

    proj, target = _project(tmp_path)
    map_path = proj / ".qa-cache" / "attribution-map.json"
    map_path.parent.mkdir(parents=True, exist_ok=True)
    map_path.write_text(json.dumps(_map_doc(proj, target, {
        4: ["test_a.gd::t1"], 9: ["test_a.gd::t1"],
    })), encoding="utf-8")

    class _SerialPool:
        def __init__(self, max_workers=None):
            self.max_workers = max_workers

        def map(self, fn, iterable):
            return [fn(x) for x in iterable]

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False
        def submit(self, fn, item):
            import concurrent.futures as _cf
            f = _cf.Future()
            f.set_result(fn(item))
            return f


    monkeypatch.setattr(executor, "_worker_pool", _SerialPool)
    monkeypatch.setattr(
        executor, "_run_baseline_snapshot",
        lambda root, g, t: {"rc": 0, "tail": "", "elapsed": 5.0})
    monkeypatch.setattr(executor, "prewarm_import", lambda root: None)
    monkeypatch.setattr(_gqt_cold, "run_once",
                        _wrap_gut_fake(lambda root, timeout_s=60, tests_glob=None:
                        (0, "pass [passed]")))
    monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
    if jobs_cap_env is not None:
        monkeypatch.setenv("GQT_MUTATION_JOBS_CAP", jobs_cap_env)
    else:
        monkeypatch.delenv("GQT_MUTATION_JOBS_CAP", raising=False)
    # 与产品同源钳制（default_jobs 读同一 env）——不硬编码请求 jobs
    effective_jobs_expected = default_jobs(8)
    r = executor.run_mutation_files(
        [str(target)], str(proj), budget=50, timeout_s=60, jobs=8,
        reuse_coverage=False, select_mode="line")
    s = r["results"][0]["summary"]
    failures = r["results"][0].get("failures", [])
    executed = {f["id"] for f in failures if f["verdict"] != "uncovered"}
    # 组内分片数 = min(有效 jobs, 组内位点数)；分片数随 summary 披露
    expected_slices = min(effective_jobs_expected, len(executed))
    assert s.get("chunk_slices") == expected_slices, s
    # jobs 披露真实有效并发（min(有效 jobs, 片数)），与 chunk_slices 独立
    assert s.get("jobs") == min(effective_jobs_expected, expected_slices), s
    assert r.get("jobs") == min(effective_jobs_expected, expected_slices), s


# ------------------------------------------------------- A-EQUIV 对拍


def _gut_rec(proj: Path):
    """按选择目录签名定 verdict：test_a 面 → killed；否则 survived。
    同组各分片共享同面 → 串行/并行逐 id 判定可对拍。"""
    def rec(root, timeout_s=60, tests_glob=None):
        if tests_glob is None:
            return (0, "pass [passed]")
        sel_dir = proj / tests_glob.removeprefix("res://")
        names = {p.name for p in sel_dir.glob("*.gd")}
        if "test_a.gd" in names:
            return (1, KILL_TAIL)
        return (0, "pass [passed]")
    return rec


def test_serial_vs_parallel_verdicts_identical_per_id(tmp_path, monkeypatch):
    """A-EQUIV（§SPEC-003）：同一分组路径下不同分片调度（jobs=2 vs 4）
    verdict 逐 id 一致——分片只改调度、不改判定；零 uncovered（续行位点
    在两种调度下都执行）。

    注：单文件 jobs=1 走串行快速路径（文件级并集面，既有语义），与分组
    并行的组面判定本就不同源——对拍对象是同一编排路径的两种并发度。"""
    proj, target = _project(tmp_path)
    map_path = proj / ".qa-cache" / "attribution-map.json"
    map_path.parent.mkdir(parents=True, exist_ok=True)
    map_path.write_text(json.dumps(_map_doc(proj, target, {
        4: ["test_a.gd::t1"], 9: ["test_a.gd::t1"],
        11: ["test_b.gd::t2"], 12: ["test_b.gd::t2"],
    })), encoding="utf-8")

    class _SerialPool:
        def __init__(self, max_workers=None):
            self.max_workers = max_workers

        def map(self, fn, iterable):
            return [fn(x) for x in iterable]

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False
        def submit(self, fn, item):
            import concurrent.futures as _cf
            f = _cf.Future()
            f.set_result(fn(item))
            return f


    def _store_verdicts() -> dict:
        """逐 id 判定读 resume v2 store（报告只透出非 killed 明细）。"""
        from godot_qa_toolkit.mutation.resume2 import RESUME_V2_DIRNAME
        root = Path(proj) / ".qa-cache" / RESUME_V2_DIRNAME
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

    verdicts = {}
    for jobs in (2, 4):
        monkeypatch.setattr(executor, "_worker_pool", _SerialPool)
        monkeypatch.setattr(
            executor, "_run_baseline_snapshot",
            lambda root, g, t: {"rc": 0, "tail": "", "elapsed": 5.0})
        monkeypatch.setattr(executor, "prewarm_import", lambda root: None)
        monkeypatch.setattr(_gqt_cold, "run_once", _wrap_gut_fake(_gut_rec(proj)))
        monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
        # 清 store：A-EQUIV 只比本轮实跑判定，不吃上一轮差分复用
        import shutil
        from godot_qa_toolkit.mutation.resume2 import RESUME_V2_DIRNAME
        resume_dir = Path(proj) / ".qa-cache" / RESUME_V2_DIRNAME
        if resume_dir.is_dir():
            shutil.rmtree(resume_dir)
        r = executor.run_mutation_files(
            [str(target)], str(proj), budget=50, timeout_s=60, jobs=jobs,
            reuse_coverage=False, select_mode="line")
        res = r["results"][0]
        uncovered = [f for f in res.get("failures", [])
                     if f["verdict"] == "uncovered"]
        assert uncovered == [], \
            f"jobs={jobs}: continuation sites must execute, " \
            f"uncovered={uncovered}"
        by_id = _store_verdicts()
        all_ids = {m.stable_id for m in _mutants_of(target)}
        assert set(by_id) == all_ids, \
            f"jobs={jobs}: every site must have a verdict, " \
            f"missing={all_ids - set(by_id)}"
        verdicts[jobs] = by_id
    assert verdicts[2] == verdicts[4], \
        "A-EQUIV violated: slice schedules differ per-id verdicts"
    # 判定面非平凡（既有 killed 又有 survived——对拍有区分力）
    assert set(verdicts[2].values()) == {"killed", "survived"}


def test_chunk_worker_channel_and_identity_unchanged_by_splitting(tmp_path):
    """分片继承组 chunk 的通道与身份字段——路由安全门不因分片改变。"""
    proj, target = _project(tmp_path)
    map_path = proj / ".qa-cache" / "attribution-map.json"
    map_path.parent.mkdir(parents=True, exist_ok=True)
    map_path.write_text(json.dumps(_map_doc(proj, target, {
        4: ["test_a.gd::t1"], 9: ["test_a.gd::t1"],
    })), encoding="utf-8")
    chunks, _groups, _no_mapped = _chunks_for(proj, target, str(map_path), 4)
    for ch in chunks:
        assert ch["worker_channel"] is None
        assert ch["identity"] is None
        assert ch["selection_mode"] == "line"
        assert ch["binary_kind"] == "linux"


# ------------------------------------------------- 返修（Atlas 审查）


def _chunks_with_identity(proj, target, map_path, jobs, identity):
    from godot_qa_toolkit.mutation.executor import _line_group_chunks
    sel = {**_selection_meta(map_path)}
    return _line_group_chunks(
        str(target), str(proj), "res://tests/", "linux",
        _mutants_of(target), sel, None, 2.0, 60, 50, False, None,
        run_id="r1", identity=identity, worker_channel=None,
        total_sites=13, jobs=jobs)


def test_worker_scheme_group_chunk_not_split_cold_still_split(tmp_path):
    """返修 HIGH-1：组内分片严格限定冷通道（D-003② 边界）——权威身份包
    exec_scheme=worker-reset/1 的目标保持整组单 chunk（原有 chunk 形态）；
    cold-shadow/1 与未解析 None（默认冷）仍按 mutant 分片。"""
    from godot_qa_toolkit.mutation.identity import COLD_SCHEME, WORKER_SCHEME
    proj, target = _project(tmp_path)
    map_path = proj / ".qa-cache" / "attribution-map.json"
    map_path.parent.mkdir(parents=True, exist_ok=True)
    map_path.write_text(json.dumps(_map_doc(proj, target, {
        4: ["test_a.gd::t1"], 9: ["test_a.gd::t1"],
        11: ["test_b.gd::t2"], 12: ["test_b.gd::t2"],
    })), encoding="utf-8")
    n_ids = len({m.stable_id for m in _mutants_of(target)})
    # worker-reset 合格目标：不拆分（整组单 chunk，原有形态）
    worker_pack = {"exec_scheme": WORKER_SCHEME}
    chunks, _groups, no_mapped = _chunks_with_identity(
        proj, target, str(map_path), 4, worker_pack)
    assert no_mapped == []
    assert len(chunks) == 2, \
        "worker-eligible groups must keep one chunk per signature group " \
        f"(got {len(chunks)})"
    for ch in chunks:
        assert len(ch["retry_ids"]) == len(
            [m for m in _mutants_of(target)
             if m.stable_id in set(ch["retry_ids"])]), \
            "worker chunk must carry the whole group unsplit"
    # 冷通道：仍按 mutant 分片（每组 min(jobs, 组内位点数)，两组之和）
    cold_pack = {"exec_scheme": COLD_SCHEME}
    chunks, groups, _no_mapped = _chunks_with_identity(
        proj, target, str(map_path), 4, cold_pack)
    assert len(chunks) == sum(min(4, g["mutants"]) for g in groups)
    # 未解析身份（缺省冷语义，测试桩形态）：仍分片
    chunks, groups, _no_mapped = _chunks_with_identity(
        proj, target, str(map_path), 4, None)
    assert len(chunks) == sum(min(4, g["mutants"]) for g in groups)


def test_summary_jobs_reflects_requested_when_slices_exceed(
        tmp_path, monkeypatch):
    """返修 MEDIUM-1：多签名组、总片数 > 请求 jobs 时，summary.jobs 反映
    真实有效并发（= 请求 jobs），chunk_slices 独立保留总片数。"""
    proj, target = _project(tmp_path)
    map_path = proj / ".qa-cache" / "attribution-map.json"
    map_path.parent.mkdir(parents=True, exist_ok=True)
    map_path.write_text(json.dumps(_map_doc(proj, target, {
        4: ["test_a.gd::t1"], 9: ["test_a.gd::t1"],
        11: ["test_b.gd::t2"], 12: ["test_b.gd::t2"],
    })), encoding="utf-8")

    class _SerialPool:
        def __init__(self, max_workers=None):
            self.max_workers = max_workers

        def map(self, fn, iterable):
            return [fn(x) for x in iterable]

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False
        def submit(self, fn, item):
            import concurrent.futures as _cf
            f = _cf.Future()
            f.set_result(fn(item))
            return f


    monkeypatch.setattr(executor, "_worker_pool", _SerialPool)
    monkeypatch.setattr(
        executor, "_run_baseline_snapshot",
        lambda root, g, t: {"rc": 0, "tail": "", "elapsed": 5.0})
    monkeypatch.setattr(executor, "prewarm_import", lambda root: None)
    monkeypatch.setattr(_gqt_cold, "run_once",
                        _wrap_gut_fake(lambda root, timeout_s=60, tests_glob=None:
                        (0, "pass [passed]")))
    monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
    r = executor.run_mutation_files(
        [str(target)], str(proj), budget=50, timeout_s=60, jobs=2,
        reuse_coverage=False, select_mode="line")
    s = r["results"][0]["summary"]
    assert s.get("chunk_slices") == 4, s
    # 真实有效并发 = min(请求 jobs=2, 片数 4) = 2；不得报 chunk 总数
    assert s.get("jobs") == 2, \
        f"summary.jobs must be the effective concurrency, got {s.get('jobs')}"
    assert r.get("jobs") == 2, "envelope jobs must match effective concurrency"
