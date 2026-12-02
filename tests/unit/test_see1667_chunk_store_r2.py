"""SEE-1667 复核返工 R2（§SPEC-008 成因二）：分片条目与父层 manifest
同 store key。

- 组分片 payload 携带 `store_tests_glob`（文件级选择目录 glob）；组
  glob 与文件级不同时，worker 注入 `resume2_store`（文件级 key）——
  条目落与父层 manifest 相同的 store 目录，下一轮差分读得到（修前
  条目落组目录、manifest 落文件级目录，多分组目标差分复用静默失效：
  kol-mini 二跑/三跑 `executed=5, resumed=3` 同一批位点反复重跑）。
- 组面（选测集合）变化 = 文件级选择目录内容变化 = store key 变化——
  旧 verdict 按构造不可复用（key 派生钉）。
"""

from __future__ import annotations

import godot_qa_toolkit.mutation.merging as merging


def _payload(group_glob, file_glob):
    return {"file": "calc.gd", "project_root": "/tmp/nonexistent-proj",
            "budget": 30, "timeout_s": 120, "tests_glob": group_glob,
            "store_tests_glob": file_glob, "binary_kind": "linux",
            "identity": {"inject_scheme": "disk-farm/1"}}


def test_group_chunk_carries_file_level_store_glob():
    from godot_qa_toolkit.mutation import planning

    # 组分片构造面带 store_tests_glob（行为断言：payload 键在场且等于
    # 文件级 glob）——经 _worker_store 的注入条件间接钉。
    injected = merging._worker_store(
        _payload("res://.gqt-attr-select/aaa/", "res://.gqt-attr-select/bbb/"),
        "linux", None)
    assert injected is not None
    assert injected.tests_glob == "res://.gqt-attr-select/bbb/"
    # 同 key 时零注入（worker 自建 store 即同 key，行为不变）
    assert merging._worker_store(
        _payload("res://.gqt-attr-select/aaa/", "res://.gqt-attr-select/aaa/"),
        "linux", None) is None


def test_injected_store_shares_key_with_parent_store(tmp_path):
    from godot_qa_toolkit.mutation.resume2 import ResumeStoreV2

    parent = ResumeStoreV2(str(tmp_path), "calc.gd",
                           "res://.gqt-attr-select/bbb/",
                           binary_kind="linux",
                           identity={"inject_scheme": "disk-farm/1"})
    injected = merging._worker_store(
        {"file": "calc.gd", "project_root": str(tmp_path),
         "tests_glob": "res://.gqt-attr-select/aaa/",
         "store_tests_glob": "res://.gqt-attr-select/bbb/",
         "binary_kind": "linux",
         "identity": {"inject_scheme": "disk-farm/1"}},
        "linux", {"inject_scheme": "disk-farm/1"})
    assert injected.key == parent.key


def test_store_key_tracks_selection_face_change(tmp_path):
    """组面/选测集合变化 → 文件级 glob 变化 → store key 变化：旧 verdict
    按构造不可复用（新 store 为空 = 全量重跑，保守方向）。"""
    from godot_qa_toolkit.mutation.resume2 import ResumeStoreV2

    s1 = ResumeStoreV2(str(tmp_path), "calc.gd", "res://.gqt-attr-select/aaa/")
    s2 = ResumeStoreV2(str(tmp_path), "calc.gd", "res://.gqt-attr-select/ccc/")
    assert s1.key != s2.key
    assert s1.store_dir != s2.store_dir
    assert s1.load_entries() == {}
    assert s2.load_entries() == {}


def test_merge_results_sums_killed_cert_omitted_and_resumed():
    """复核返工目标4：killed_cert_omitted 进分片聚合求和——复用条数与
    未签发证书条数都在文件级 summary 可见（并行路径同样）。"""
    from godot_qa_toolkit.mutation.merging import _merge_results

    chunks = [{"file": "a.gd"}, {"file": "a.gd"}]
    chunk_results = [
        {"summary": {"mutants": 4, "killed": 3, "survived": 1,
                     "budget": 30, "scoped": True, "baseline_reused": True,
                     "resumed": 3, "killed_cert_omitted": 2},
         "failures": []},
        {"summary": {"mutants": 2, "killed": 2, "budget": 30,
                     "scoped": True, "baseline_reused": True,
                     "resumed": 1},
         "failures": []},
    ]
    merged = _merge_results(chunks, chunk_results, jobs=2)
    s = merged["results"][0]["summary"]
    assert s["resumed"] == 4
    assert s["killed_cert_omitted"] == 2


def test_gut_face_fully_excluded_guard_raises_measurement_error():
    """复核返工目标7：全排除检查前置到 execute_arms 顶部，且异常类型
    收窄为 MeasurementError（不再裸 Exception）。"""
    import pytest

    from godot_qa_toolkit.measurement.arms import \
        guard_gut_face_not_fully_excluded
    from godot_qa_toolkit.measurement.backup import MeasurementError

    recipe = {"gut_face": {"dirs": ["res://tests/performance"]},
              "exclusions": [{"scope": "gut_dir",
                              "entry": "res://tests/performance",
                              "reason": "r"}]}
    with pytest.raises(MeasurementError) as ei:
        guard_gut_face_not_fully_excluded(recipe)
    assert "tests/performance" in str(ei.value)
    # 非全排除不拦
    guard_gut_face_not_fully_excluded(
        {"gut_face": {"dirs": ["res://tests", "res://tests/performance"]},
         "exclusions": [{"scope": "gut_dir",
                         "entry": "res://tests/performance", "reason": "r"}]})


def test_execute_arms_guard_fires_before_any_arm(monkeypatch):
    """复核返工目标7：serial 与 --arms-parallel 两种形态下，全排除的
    具名失败都发生在任何臂启动之前（臂 runner 未被调用）。"""
    import pytest

    from godot_qa_toolkit.measurement import arms as arms_mod
    from godot_qa_toolkit.measurement.backup import MeasurementError

    started: list[str] = []
    monkeypatch.setattr(arms_mod, "run_arm",
                        lambda *a, **k: started.append("gut") or {})
    monkeypatch.setattr(arms_mod, "run_gherkin_flow",
                        lambda *a, **k: started.append("gherkin") or {})
    recipe = {"gut_face": {"dirs": ["res://tests/performance"]},
              "exclusions": [{"scope": "gut_dir",
                              "entry": "res://tests/performance",
                              "reason": "r"}]}
    for parallel in (False, True):
        started.clear()
        with pytest.raises(MeasurementError):
            arms_mod.execute_arms(
                root=None, recipe=recipe, arms_parallel=parallel,
                gherkin_keys=None, gherkin_shards=1, gherkin_adaptive=False,
                arm_kwargs={})
        assert started == [], \
            f"arms must not start (parallel={parallel}): {started}"
