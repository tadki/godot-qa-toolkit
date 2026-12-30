"""SEE-1726 §SPEC-002 — 调度顺序：新增/变更测试优先 → 逐测试历史击杀聚合 → 原序。

只测被测面行为（killbail 纯函数 + runner 的 _ordered_bail_scripts 接线 +
changed-tests 证据捕获面）；不触 Godot、不放大任何 verdict 语义。
"""


from __future__ import annotations

import json

import pytest

from godot_qa_toolkit.mutation import killbail
from godot_qa_toolkit.mutation import runner as mrunner


# --------------------------------------------------------------- 纯排序面


def test_changed_first_then_history_desc_then_original():
    scripts = ["res://a.gd", "res://b.gd", "res://c.gd", "res://d.gd",
               "res://e.gd"]
    # c 变更、e 新增（集合无序成员）；历史：b=9、d=9、a=3。期望：
    # 变更组按脚本原序（c 先于 e），其余历史降序（b、d 同分保原序；a 次之）。
    ordered = killbail.order_scripts_by_changed_and_history(
        scripts, changed_res={"res://e.gd", "res://c.gd"},
        history={"res://b.gd": 9, "res://d.gd": 9, "res://a.gd": 3})  # pin: implementation-behavior: 排序输入历史权重 b 与 d 同为 9 a 仅 3
    assert ordered == ["res://c.gd", "res://e.gd", "res://b.gd",
                       "res://d.gd", "res://a.gd"]


def test_changed_only_keeps_other_groups_original_order():
    scripts = ["res://a.gd", "res://b.gd", "res://c.gd"]
    ordered = killbail.order_scripts_by_changed_and_history(
        scripts, changed_res={"res://b.gd"}, history={})
    assert ordered == ["res://b.gd", "res://a.gd", "res://c.gd"]


def test_history_only_when_no_changed_evidence():
    scripts = ["res://a.gd", "res://b.gd", "res://c.gd"]
    ordered = killbail.order_scripts_by_changed_and_history(
        scripts, changed_res=None,
        history={"res://c.gd": 7, "res://a.gd": 2})
    assert ordered == ["res://c.gd", "res://a.gd", "res://b.gd"]


def test_empty_evidence_returns_original_and_copies():
    scripts = ["res://a.gd", "res://b.gd"]
    out = killbail.order_scripts_by_changed_and_history(
        scripts, changed_res=None, history={})
    assert out == scripts
    assert out is not scripts  # 不可变：返回新列表，从不原地改入参
    assert scripts == ["res://a.gd", "res://b.gd"]


def test_changed_entries_outside_face_are_ignored_not_invented():
    scripts = ["res://a.gd", "res://b.gd"]
    ordered = killbail.order_scripts_by_changed_and_history(
        scripts, changed_res={"res://zzz.gd"}, history={})
    assert ordered == scripts  # 面外信号不得凭空插入执行面


def test_committed_wrapper_paths_map_back_to_original_scripts():
    # kill-bail 清单是选择目录 wrapper 路径；changed 信号是原脚本 res 路径。
    scripts = ["res://.gqt-attr-select/ab/t_b.gd",
               "res://.gqt-attr-select/ab/t_a.gd"]
    ordered = killbail.order_scripts_by_changed_and_history(
        scripts, changed_res={"res://tests/t_a.gd"}, history={})
    assert ordered == [scripts[1], scripts[0]]


# --------------------------------------------------------------- 证书聚合


def _store(tmp_path, rel: str, entries: dict[str, dict]) -> None:
    import hashlib
    key = hashlib.sha1(f"{rel}|glob|ops|linux|id".encode()).hexdigest()
    d = tmp_path / ".qa-cache" / "gqt-mutation-resume-v2" / key
    d.mkdir(parents=True)
    (d / "manifest.json").write_text(json.dumps({
        "schema": "see1420-resume/2", "file_key": key, "rel": rel,
        "tests_glob": "glob"}), encoding="utf-8")
    for sid, entry in entries.items():
        (d / f"{sid}.json").write_text(json.dumps(entry), encoding="utf-8")


def _cert(path: str, name: str) -> dict:
    # SEE-1756 版本 bump：现行证书 schema killer-cert/5（与 identity 一致）
    from godot_qa_toolkit.mutation.identity import CERT_SCHEMA
    return {"test_name": name, "script_path": path,
            "schema": CERT_SCHEMA, "killer_sha1": "x", "deps_sha1": "y",
            "ownership_source": "runtime_mapping"}


def test_history_excludes_explicitly_old_cert_schema(tmp_path):
    rel = "src_game/calc.gd"
    target = tmp_path / rel
    target.parent.mkdir()
    target.write_text("extends RefCounted\n")
    _store(tmp_path, rel, {"m1": {"id": "m1", "verdict": "killed", "killed_by": [
        {**_cert("res://tests/t_old.gd", "test_a"), "schema": "killer-cert/4"},
        _cert("res://tests/t_new.gd", "test_a")]}})
    hist = killbail.kill_history(str(tmp_path), str(target))
    assert "res://tests/t_old.gd" not in hist
    assert hist == {"res://tests/t_new.gd": 1}


def test_history_counts_every_certificate_per_entry(tmp_path):
    rel = "src_game/calc.gd"
    target = tmp_path / rel
    target.parent.mkdir()
    target.write_text("extends RefCounted\n")
    _store(tmp_path, rel, {
        # 一个位点三个 killer 证书 → 逐测试计数 3（不是按脚本计 1）
        "m1": {"id": "m1", "verdict": "killed", "killed_by": [
            _cert("res://tests/t_hot.gd", "test_a"),
            _cert("res://tests/t_hot.gd", "test_b"),
            _cert("res://tests/t_other.gd", "test_c")]},
        "m2": {"id": "m2", "verdict": "killed", "killed_by": [
            _cert("res://tests/t_hot.gd", "test_a")]},
        # survived 条目无证书 → 零贡献
        "m3": {"id": "m3", "verdict": "survived"},
        # 坏条目 → 跳过不崩
        "m4": {"id": "m4", "verdict": "killed", "killed_by": "notalist"},
    })
    hist = killbail.kill_history(str(tmp_path), str(target))
    assert hist["res://tests/t_hot.gd"] == 3
    assert hist["res://tests/t_other.gd"] == 1


def test_history_survives_corrupt_and_missing_stores(tmp_path):
    rel = "src_game/calc.gd"
    target = tmp_path / rel
    target.parent.mkdir()
    target.write_text("extends RefCounted\n")
    # 无 store → {}
    assert killbail.kill_history(str(tmp_path), str(target)) == {}
    # manifest 损坏 → 该 store 跳过（不伪造历史、不上抛）
    _store(tmp_path, rel, {"m1": {"id": "m1", "killed_by": [
        _cert("res://tests/t_hot.gd", "test_a")]}})
    key_dir = next((tmp_path / ".qa-cache" / "gqt-mutation-resume-v2").iterdir())
    (key_dir / "manifest.json").write_text("{broken", encoding="utf-8")
    assert killbail.kill_history(str(tmp_path), str(target)) == {}


# --------------------------------------------------------------- 接线面


def test_ordered_bail_scripts_prefers_changed_even_with_order_off(tmp_path,
                                                                  monkeypatch):
    """§SPEC-002：新/变更优先是默认调度的一部分，与历史排序开关无关。"""
    rel = "src_game/calc.gd"
    target = tmp_path / rel
    target.parent.mkdir()
    target.write_text("extends RefCounted\n")
    monkeypatch.setenv("GQT_MUTATION_TEST_ORDER", "off")
    monkeypatch.setattr(mrunner.face_events, "current_changed_res",
                        lambda: {"res://tests/t_a.gd"})
    scripts = ["res://tests/t_b.gd", "res://tests/t_a.gd"]
    assert mrunner._ordered_bail_scripts(
        str(tmp_path), str(target), scripts) == \
        ["res://tests/t_a.gd", "res://tests/t_b.gd"]


def test_ordered_bail_scripts_history_still_opt_in(tmp_path, monkeypatch):
    rel = "src_game/calc.gd"
    target = tmp_path / rel
    target.parent.mkdir()
    target.write_text("extends RefCounted\n")
    _store(tmp_path, rel, {
        "m1": {"id": "m1", "killed_by": [_cert("res://tests/t_hot.gd", "t")]},
    })
    monkeypatch.setattr(mrunner.face_events, "current_changed_res", set)
    scripts = ["res://tests/t_x.gd", "res://tests/t_hot.gd"]
    monkeypatch.setenv("GQT_MUTATION_TEST_ORDER", "off")
    assert mrunner._ordered_bail_scripts(
        str(tmp_path), str(target), scripts) == scripts
    monkeypatch.setenv("GQT_MUTATION_TEST_ORDER", "history")
    assert mrunner._ordered_bail_scripts(
        str(tmp_path), str(target), scripts) == \
        ["res://tests/t_hot.gd", "res://tests/t_x.gd"]


def test_ordered_bail_scripts_none_and_empty_stay_put(tmp_path):
    assert mrunner._ordered_bail_scripts(str(tmp_path), "x", None) is None
    assert mrunner._ordered_bail_scripts(str(tmp_path), "x", []) == []


# --------------------------------------------------------------- 证据捕获面


def _map_doc(face: dict[str, str]) -> dict:
    return {"tests_face": face}


def test_capture_change_events_classifies_new_and_changed(tmp_path):
    from godot_qa_toolkit.attrmap.face_events import \
        capture_changed_test_events
    face_file = tmp_path / "tests" / "unit" / "test_a.gd"
    face_file.parent.mkdir(parents=True)
    face_file.write_text(
        "extends GutTest\nfunc test_a() -> void:\n\tpass\n", encoding="utf-8")
    map_path = tmp_path / ".qa-cache" / "attribution-map.json"
    map_path.parent.mkdir()
    # 旧面：test_a 内容已变（sha 不符）、test_gone 已删（不优先）、test_b 未变
    import hashlib
    b_file = tmp_path / "tests" / "unit" / "test_b.gd"
    b_file.write_text(
        "extends GutTest\nfunc test_b() -> void:\n\tpass\n", encoding="utf-8")
    doc = _map_doc({
        "tests/unit/test_a.gd": "0" * 64,
        "tests/unit/test_b.gd": hashlib.sha256(
            b_file.read_bytes()).hexdigest(),
        "tests/unit/test_gone.gd": "1" * 64,
    })
    map_path.write_text(json.dumps(doc), encoding="utf-8")
    new_file = tmp_path / "tests" / "unit" / "test_new.gd"
    new_file.write_text(
        "extends GutTest\nfunc test_new() -> void:\n\tpass\n",
        encoding="utf-8")
    events = capture_changed_test_events(str(tmp_path), doc, {})
    assert set(events["test_changed"]) == {"tests/unit/test_a.gd"}
    assert set(events["test_new"]) == {"tests/unit/test_new.gd"}


def test_capture_change_events_helper_files_not_prioritised(tmp_path):
    """helper/mock（非 GUT 收集面）漂移不进入优先组。"""
    from godot_qa_toolkit.attrmap.face_events import \
        capture_changed_test_events
    p = tmp_path / "tests" / "unit" / "test_a.gd"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(
        "extends GutTest\nfunc test_a() -> void:\n\tpass\n", encoding="utf-8")
    for name in ("helper.gd", "mock_x.gd"):
        q = tmp_path / "tests" / "unit" / name
        q.write_text("extends RefCounted\n", encoding="utf-8")
    doc = _map_doc({"tests/unit/test_a.gd": "0" * 64,
                    "tests/unit/helper.gd": "0" * 64,
                    "tests/unit/mock_x.gd": "0" * 64})
    events = capture_changed_test_events(str(tmp_path), doc, {})
    assert events.get("test_changed") == ["tests/unit/test_a.gd"]

    # GUT 收集前缀面以外的脚本不因 tests-face 漂移被优先，但仍会被捕获为
    # helper 漂移（披露面），只是不进 test_changed 优先组
    assert set(events.get("helper_changed", [])) == {
        "tests/unit/helper.gd", "tests/unit/mock_x.gd"}


def test_capture_change_events_missing_or_bad_map_is_empty(tmp_path):
    from godot_qa_toolkit.attrmap.face_events import \
        capture_changed_test_events
    assert capture_changed_test_events(str(tmp_path), {}, {}) == {}
    assert capture_changed_test_events(str(tmp_path), None, {}) == {}
    # tests_face 非 dict（损坏）→ 确定性回退（空证据）
    assert capture_changed_test_events(
        str(tmp_path), {"tests_face": "junk"}, {}) == {}


def test_capture_change_events_prefers_pre_capture_over_resnapshot(tmp_path):
    """增量已续新后 current face == map face：不得再用续新后快照猜测。

    调用方传入 prepare 前捕获的事件时，调度只认该快照（run-local，不落盘）。
    """
    from godot_qa_toolkit.attrmap.face_events import \
        changed_test_events_res
    events = {"test_changed": ["tests/unit/test_a.gd"],
              "test_new": ["tests/unit/test_new.gd"]}
    assert changed_test_events_res(events) == {
        "res://tests/unit/test_a.gd", "res://tests/unit/test_new.gd"}
    assert changed_test_events_res({}) == set()
    assert changed_test_events_res(None) == set()


def test_prepare_events_merge_keeps_earlier_evidence():
    """同一 run 两段 prepare：后段空结果不得抹掉先到的真实变更证据。"""
    from godot_qa_toolkit.attrmap import face_events
    face_events.reset_prepare_events()
    try:
        face_events.record_prepare_events(
            {"test_changed": ["tests/unit/test_a.gd"]})
        face_events.record_prepare_events({})
        face_events.record_prepare_events(
            {"test_new": ["tests/unit/test_b.gd"],
             "test_changed": ["tests/unit/test_a.gd"]})
        ev = face_events.current_events()
        assert ev["test_changed"] == ["tests/unit/test_a.gd"]
        assert ev["test_new"] == ["tests/unit/test_b.gd"]
    finally:
        face_events.reset_prepare_events()


def test_build_chunks_stamps_changed_events_snapshot(tmp_path, monkeypatch):
    """executor 并行分片同样显式携带 run-local 变更事件快照。"""
    from godot_qa_toolkit.attrmap import face_events
    from godot_qa_toolkit.mutation import executor

    face_events.reset_prepare_events()
    face_events.record_prepare_events(
        {"test_changed": ["tests/unit/test_a.gd"]})
    monkeypatch.setenv("GQT_MUTATION_BASELINE_SOURCE", "cold")
    monkeypatch.setattr(
        executor, "_plan_file_chunks",
        lambda *a, **k: ([{"file": "res://x.gd"}], None, None))
    monkeypatch.setattr(executor, "_precompute_baselines",
                        lambda *a, **k: ({}, {}))
    chunks, _settled, _ctx = executor._build_chunks(
        ["res://x.gd"], str(tmp_path), budget=10, timeout_s=60,
        tests_glob="res://tests/", jobs=2, select_mode="line")
    assert chunks[0]["changed_events"] == {
        "test_changed": ["tests/unit/test_a.gd"]}
    face_events.reset_prepare_events()


def test_build_chunks_empty_events_stamp_is_empty(tmp_path, monkeypatch):
    from godot_qa_toolkit.attrmap import face_events
    from godot_qa_toolkit.mutation import executor

    face_events.reset_prepare_events()
    monkeypatch.setenv("GQT_MUTATION_BASELINE_SOURCE", "cold")
    monkeypatch.setattr(
        executor, "_plan_file_chunks",
        lambda *a, **k: ([{"file": "res://x.gd"}], None, None))
    monkeypatch.setattr(executor, "_precompute_baselines",
                        lambda *a, **k: ({}, {}))
    chunks, _settled, _ctx = executor._build_chunks(
        ["res://x.gd"], str(tmp_path), budget=10, timeout_s=60,
        tests_glob="res://tests/", jobs=2, select_mode="line")
    assert chunks[0]["changed_events"] == {}
