"""SEE-1420 QA 回归：并行差分收尾注入（executor._inject_one）报告装配。

实机验收（§14-C）复现的缺陷：diff_active ∧ plan.reused 非空时
`s["diff_skipped"] = sorted(reused)` 引用未定义名字 → NameError、
stdout 零 JSON（违反 exit-1-必有-JSON 契约）。串行路径
（planner disclosures）与并行路径（executor 注入）必须逐键同构。
"""

import json
import sys
from pathlib import Path

import pytest

from godot_qa_toolkit.attrmap import map_source as ams


from godot_qa_toolkit.mutation import executor
from godot_qa_toolkit.mutation.ops import _collect_mutations
from godot_qa_toolkit.mutation.resume2 import ResumeStoreV2
from godot_qa_toolkit.mutation.scopemanifest import build_manifest
from godot_qa_toolkit.timing import project_relative
import godot_qa_toolkit.mutation.runner as runner_mod
from godot_qa_toolkit.mutation.executor import run_mutation_files
import godot_qa_toolkit.gutexec.cold as _gqt_cold
from tests.support.gut_leg_fake import wrap_gut_fake as _wrap_gut_fake

GD_TARGET = ("func add(a, b):\n"
             "\tif a > b:\n"
             "\t\treturn a - b\n"
             "\treturn a + b\n")


def _sel_face(proj):
    """SEE-1756 A2 改钉：运行面用物化选择目录（killer 可判在选面）。"""
    from godot_qa_toolkit.mutation.truth_select import materialize_selection
    return materialize_selection(str(proj),
                                 ["res://tests/unit/save/test_save.gd"])


def _write_project(tmp_path):
    proj = tmp_path / "proj"
    (proj / "addons" / "gut").mkdir(parents=True, exist_ok=True)
    (proj / "addons" / "gut" / "gut_cmdln.gd").write_text("# stub")
    save = proj / "tests" / "unit" / "save"
    save.mkdir(parents=True, exist_ok=True)
    (save / "test_save.gd").write_text(
        'extends GutTest\nfunc test_x() -> void:\n\tpass\n'
        'preload("res://calc.gd")\n')
    target = proj / "calc.gd"
    target.write_text(GD_TARGET)
    return str(proj), str(target)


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



def _mutants_of(target):
    src = Path(target).read_text(encoding="utf-8")
    return build_manifest(src, target, _collect_mutations(src, target))


def _killer_name(proj):
    """种子证书的击杀测试名（deps 闭包按契约 10 保留文本起步，与签发同参）。"""
    import re as _re
    fs = Path(proj) / "tests/unit/save/test_save.gd"
    names = _re.findall(r"^func\s+(test_\w+)", fs.read_text(), flags=_re.M)
    return names[0] if names else "test_x"


def _real_cert(proj):
    """SEE-1550 killed 证书门：预置条目必须携带可通过 certificate_valid 的
    证书（killer=fixture 测试脚本，script/deps sha1 对真实文件计算）。"""
    import hashlib
    # SEE-1728 H 改钉：证书按击杀函数级哈希（不再是整脚本 sha）
    from godot_qa_toolkit.mutation.identity import (CERT_SCHEMA,
                                                    killer_body_sha1)
    script_res = "res://tests/unit/save/test_save.gd"
    import re as _re
    fs = Path(proj) / "tests/unit/save/test_save.gd"
    _names = _re.findall(r"^func\s+(test_\w+)", fs.read_text(),
                         flags=_re.M)
    return [{
        "test_name": _names[0] if _names else "test_x",
        "script_path": script_res, "schema": CERT_SCHEMA,
        "killer_sha1": killer_body_sha1(
            str(proj), script_res, _names[0] if _names else "test_x"),
        "deps_sha1": __import__(
            "godot_qa_toolkit.mutation.identity", fromlist=["x"]
        ).deps_closure_sha1(str(proj), script_res,
                                               test_name=_killer_name(proj)),
    }]


def _seed_scene_hash(proj):
    """SEE-1756 C3：种子 manifest 的场景哈希与运行面同值（无场景 = 空集）。"""
    from godot_qa_toolkit.mutation.identity import scene_mount_hash
    return scene_mount_hash(str(proj), "res://calc.gd")


def _seed_store(proj, target):
    """SEE-1550：store key 含身份包成分——预置侧必须用与 executor 同源的
    identity 创建（同进程内 godot --version 缓存稳定，key 确定性一致）。"""
    from godot_qa_toolkit.mutation.identity import identity_pack
    from godot_qa_toolkit.gutexec.engine import detect_binary_kind
    ident = identity_pack(str(proj), detect_binary_kind())
    return ResumeStoreV2(proj, target, "res://tests/unit/save/",
                         binary_kind=detect_binary_kind(), identity=ident,
                         scene_hash=_seed_scene_hash(proj))


def _seed_killed_prior(proj, target):
    """预置 v1→v2 store：add#1 killed（全签名/scope_hash 与当前源精确一致）。"""
    header_hash, _spans, mutants, scope_hashes = _mutants_of(target)
    m0 = mutants[0]
    store = _seed_store(proj, target)
    assert store.write_manifest(header_hash, scope_hashes,
                                store._sha1_text(
                                    Path(target).read_text(encoding="utf-8")),
                                project_relative(proj, target))
    assert store.record_entry({
        "id": m0.stable_id,
        "verdict": "killed",
        "reason": f"seed {m0.kind} killed",
        "line": m0.line, "column": m0.column, "kind": m0.kind,
        "original": m0.original, "mutated": m0.mutated,
        "scope_hash": scope_hashes[m0.scope_id],
        "timeout_streak": 0,
        "killed_by": _real_cert(proj),
    })
    return m0.stable_id


@pytest.fixture()
def killing_gut(monkeypatch):
    """到达此处调用必然是 mutant 轮（baseline 由 executor 层快照拦截）——
    返回新失败集 → executed 位点全 killed。"""
    monkeypatch.setattr(
        _gqt_cold, "run_once",
        _wrap_gut_fake(lambda root, timeout_s=60, tests_glob=None:
            (1, "* test_killed_by_probe\n\t[Failed]\n")))


def test_parallel_diff_with_reuse_builds_report(tmp_path, monkeypatch,
                                                killing_gut):
    """复用+执行并存的并行差分 run 必须产出完整 JSON 报告（回归 NameError）。"""
    proj, target = _write_project(tmp_path)
    reused_id = _seed_killed_prior(proj, target)
    monkeypatch.setattr(executor, "_worker_pool", _SerialPool)
    monkeypatch.setattr(executor, "_run_baseline_snapshot",
                        lambda *a, **k: {"rc": 0, "tail": "pass",
                                         "elapsed": 5.0})

    result = run_mutation_files([target], proj, budget=10, timeout_s=60,
                                tests_glob=_sel_face(proj), jobs=4)

    r = result["results"][0]
    s = r["summary"]
    assert r["ok"] is True
    assert s["mutants"] == 9
    assert s["killed"] == 9
    assert s["resumed"] == 1
    assert s["retry_total"] == 8
    assert s["executed"] == 8
    assert s["diff_skipped"] == [reused_id]
    assert s["untouched_ranges"] == []
    json.dumps(r)  # 报告可整体序列化（契约消费方面）


def test_parallel_first_run_has_no_diff_disclosures(tmp_path, monkeypatch,
                                                    killing_gut):
    """无 manifest 首跑：diff_active=False → 不携带差分披露（与串行同构）。"""
    proj, target = _write_project(tmp_path)
    monkeypatch.setattr(executor, "_worker_pool", _SerialPool)
    monkeypatch.setattr(executor, "_run_baseline_snapshot",
                        lambda *a, **k: {"rc": 0, "tail": "pass",
                                         "elapsed": 5.0})

    result = run_mutation_files([target], proj, budget=10, timeout_s=60,
                                tests_glob=_sel_face(proj), jobs=4)

    s = result["results"][0]["summary"]
    assert "diff_skipped" not in s
    assert "retry_total" not in s
    assert s["mutants"] == 9


def test_parallel_truncation_executed_excludes_static_invalid(
        tmp_path, monkeypatch):
    """O2 并行缝回归（SEE-1420 qa 复验实机 FAIL 实证）：截断披露的
    executed 不得回填计划面（min(total_sites, budget)）——worker 层已按
    invalid 预检覆写，父层逐分片求和。实机 20 vs mutants 19 漂移即此缝。"""
    src = ("func one(a):\n"
           "\treturn a + 1\n"
           "\n"
           "func two(a):\n"
           "\treturn a + 2\n")
    proj, target = _write_project(tmp_path)
    Path(target).write_text(src, encoding="utf-8")
    monkeypatch.setattr(_gqt_cold, "run_once",
                        _wrap_gut_fake(lambda root, timeout_s=60, tests_glob=None:
                            (1, "* test_killed_by_probe\n\t[Failed]\n")))

    from godot_qa_toolkit.mutation import reporting as _rep
    orig_split = _rep._split_invalid_mutants

    def split_with_one_invalid(src_text, mutants):
        # 按 stable_id 精确失效一个位点（one#1）——分片 worker 各自调用
        # split，按序号搬运会 每个 chunk 各产一个 invalid。
        valid, invalid = orig_split(src_text, mutants)
        target = next((m for m in valid
                       if m.stable_id.endswith("#func:one#1")), None)
        if target is not None:
            valid = [m for m in valid if m is not target]
            invalid = invalid + [target]
        return valid, invalid

    monkeypatch.setattr(_rep, "_split_invalid_mutants", split_with_one_invalid)
    monkeypatch.setattr(executor, "_worker_pool", _SerialPool)
    monkeypatch.setattr(executor, "_run_baseline_snapshot",
                        lambda *a, **k: {"rc": 0, "tail": "pass",
                                         "elapsed": 5.0})

    result = run_mutation_files([target], proj, budget=4, timeout_s=60,
                                tests_glob="res://tests/unit/save/", jobs=2)

    s = result["results"][0]["summary"]
    assert s["invalid_mutants"] == 1
    # 截断面 4 位点、1 个静态 invalid → 实际 GUT 执行 3
    assert s["executed"] == 3, (
        "truncation-disclosed executed must count real GUT runs only "
        f"(plan-face leak: {s['executed']})")


def test_parallel_reuse_coverage_keeps_non_instrumentable_sites(
        tmp_path, monkeypatch):
    """D3 并行缝回归（SEE-1420 qa 复验 FAIL 实证）：executor 侧预检的
    uncovered 行换新锚、pool 行仍 covered-only → 不可插桩行位点被静默
    丢弃（不执行也不标记）。修复后：执行面 = covered ∨ 不可插桩。"""
    proj, target = _write_project(tmp_path)
    monkeypatch.setattr(_gqt_cold, "run_once",
                        _wrap_gut_fake(lambda root, timeout_s=60, tests_glob=None:
                            (1, "* test_killed_by_probe\n\t[Failed]\n")))
    monkeypatch.setattr(executor, "_worker_pool", _SerialPool)
    monkeypatch.setattr(executor, "_run_baseline_snapshot",
                        lambda *a, **k: {"rc": 0, "tail": "pass",
                                         "elapsed": 5.0})

    from godot_qa_toolkit.mutation import truth_select as _truth
    import tests.unit.attribution_fixtures as _fx
    # 位点行 2/3/4；2、3 covered 且可插桩；行 4 不可插桩（探针面外）
    # SEE-1594 A04/A05：种子 = 绑定映射的 /2 派生缓存。
    # S2.1：显式 --tests 下 map 派生 prefilter 跳过 → 全量执行，
    # 本测试的字面断言（无 uncovered、9 位点全杀）由跳过语义保证；
    # D3 锚（不可插桩行留执行面）由 test_fix_d3_o1_o2_o3 行级选面路径钉住。
    _fx.install_recipe(proj)
    ams._fresh_recipe_hash.cache_clear()
    _fx.seed_projection(
        proj, target, {"test_save.gd::t1": {"calc.gd": [2, 3]}},
        scripts=["res://tests/unit/save/test_save.gd"],
        instrumentable={"calc.gd": [2, 3]},
        tests_glob="res://tests/unit/save/")

    result = run_mutation_files([target], proj, budget=10, timeout_s=60,
                                tests_glob="res://tests/unit/save/",
                                jobs=2, reuse_coverage=True)

    r = result["results"][0]
    s = r["summary"]
    unc = [f for f in r.get("failures", []) if f.get("verdict") == "uncovered"]
    assert unc == [], "no site may be marked uncovered in this fixture"
    assert s["mutants"] == 9, (
        "non-instrumentable-line sites must stay in the execution face "
        f"(covered-only pool leak: {s['mutants']} of 9)")
    assert s["killed"] == 9


def test_zero_executed_reuses_precomputed_baseline(tmp_path, monkeypatch):
    """§14-B 回归：全复用零执行时不得再实测第二轮 baseline（GUT 调用 1≠2）。

    实机缺陷：executor 零执行回退 run_mutation 未注入父层已预跑的共享
    baseline 快照 → run_mutation「永远实测」再跑全套 GUT 一次。
    """
    proj, target = _write_project(tmp_path)
    header_hash, _spans, mutants, scope_hashes = _mutants_of(target)
    store = _seed_store(proj, target)
    src = Path(target).read_text(encoding="utf-8")
    assert store.write_manifest(header_hash, scope_hashes,
                                store._sha1_text(src), "calc.gd")
    for m in mutants:
        assert store.record_entry({
            "id": m.stable_id, "verdict": "killed", "reason": "seed",
            "line": m.line, "column": m.column, "kind": m.kind,
            "original": m.original, "mutated": m.mutated,
            "scope_hash": scope_hashes[m.scope_id], "timeout_streak": 0,
            "killed_by": _real_cert(proj),
        })

    calls = {"gut": 0}

    def counting_gut(root, timeout_s=60, tests_glob=None):
        calls["gut"] += 1
        return (1, "* test_killed_by_probe\n\t[Failed]\n")

    monkeypatch.setattr(_gqt_cold, "run_once", _wrap_gut_fake(counting_gut))
    monkeypatch.setattr(executor, "_worker_pool", _SerialPool)
    monkeypatch.setattr(executor, "_run_baseline_snapshot",
                        lambda *a, **k: {"rc": 0, "tail": "pass",
                                         "elapsed": 5.0})

    result = run_mutation_files([target], proj, budget=10, timeout_s=60,
                                tests_glob=_sel_face(proj), jobs=4)

    r = result["results"][0]
    assert r["ok"] is True
    assert r["summary"]["executed"] == 0
    assert r["summary"]["resumed"] == 9
    assert calls["gut"] == 0, (
        "zero-executed fallback must reuse the precomputed baseline — "
        f"got {calls['gut']} extra baseline GUT runs (§14-B: GUT==1)")
