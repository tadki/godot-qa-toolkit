"""SEE-1805 §SPEC-001：账本记录结构与存储（两车道完整路径身份、内容寻
址不可变、原子落盘、heads 四部件与独立 decl_deps、R4 整臂剔除）。

只测公开 API 行为（E4a：零私有引用打桩）；全部纯 Python 玩具用例，
零真 Godot 进程。"""


from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from godot_qa_toolkit.attrmap import ledger_store as ls
from godot_qa_toolkit.map_errors import MapLockWaitTimeoutError

from tests.unit.attribution_fixtures import install_recipe


PROJ_FILES = ("prod.gd",)


def _proj(tmp_path: Path) -> Path:
    proj = tmp_path / "proj"
    proj.mkdir()
    install_recipe(proj)
    (proj / "prod.gd").write_text("extends Node\n", encoding="utf-8")
    (proj / "tests" / "unit").mkdir(parents=True, exist_ok=True)
    (proj / "tests" / "unit" / "test_a.gd").write_text(
        "extends GutTest\n", encoding="utf-8")
    return proj


def _record(root: Path, *, lane="test", identity="res://tests/unit/"
            "test_a.gd::test_x", script="res://tests/unit/test_a.gd",
            lines=None, **over) -> dict:
    from godot_qa_toolkit.attrmap import ledger_key as lk

    kw = dict(
        lane=lane, arm="gut_full", identity=identity, script=script,
        lines=lines if lines is not None else {"prod.gd": [2]},
        production_rels=list(PROJ_FILES),
    )
    kw.update(over)
    return lk.make_record(str(root), **kw)


# ───────────────── 记录结构与边界校验 ─────────────────


def test_two_lanes_full_path_identity_record_fields(tmp_path):
    """两车道各一条记录：身份用完整路径，字段含行覆盖、函数覆盖、判定
    与耗时、输入文件摘要、key、来源=probe。"""
    root = _proj(tmp_path)
    method = _record(root)
    window = _record(root, lane="script",
                     identity="res://tests/unit/test_a.gd",
                     script="res://tests/unit/test_a.gd", lines={})
    for rec in (method, window):
        assert rec["source"] == ls.PROBE_SOURCE
        assert rec["schema_version"] == ls.LEDGER_RECORD_SCHEMA
        assert rec["arm"] == "gut_full"
        assert isinstance(rec["lines"], dict)
        assert rec["functions"] == []
        assert rec["verdict"] in ("green", "red")
        assert rec["duration_s"] is None
        assert isinstance(rec["input_files"], dict) and rec["input_files"]
        assert rec["key"] and isinstance(rec["key"], str)
    assert method["identity"] == "res://tests/unit/test_a.gd::test_x"
    assert "::" in method["identity"]
    assert window["identity"] == "res://tests/unit/test_a.gd"
    assert "prod.gd" in method["input_files"]
    assert method["env_subkey"] is not None
    assert method["command_shape"]


def test_source_not_probe_rejected(tmp_path):
    """来源固定为探针实测：非 probe 入参 ValueError。"""
    root = _proj(tmp_path)
    with pytest.raises(ValueError):
        _record(root, source="derived")


# ───────────────── 对象存储：create-if-absent 原子写 ─────────────────


def test_write_object_atomic_no_tmp_residue(tmp_path):
    """原子落盘：无 .tmp 残留。"""
    root = _proj(tmp_path)
    rec = _record(root)
    out = ls.write_object(str(root), rec)
    assert out.is_file()
    assert json.loads(out.read_text(encoding="utf-8"))["key"] == rec["key"]
    strays = [p.name for p in ls.objects_dir(str(root)).iterdir()
              if p.name.endswith(".tmp")]
    assert strays == [], strays


def test_write_object_same_key_first_write_wins(tmp_path):
    """S2/D8：同 key 只新建不改写——首写对象字节、inode、mtime 不变。"""
    root = _proj(tmp_path)
    first = _record(root, duration_s=1.25)
    p1 = ls.write_object(str(root), first)
    st1 = p1.stat()
    bytes1 = p1.read_bytes()
    second = _record(root, duration_s=9.5)
    assert second["key"] == first["key"], "同输入同 key（耗时不在 key 内）"
    p2 = ls.write_object(str(root), second)
    assert p2 == p1
    st2 = p2.stat()
    assert p1.read_bytes() == bytes1
    assert (st1.st_ino, st1.st_mtime_ns, st1.st_size) == (
        st2.st_ino, st2.st_mtime_ns, st2.st_size)


# ───────────────── heads 四部件与 decl_deps ─────────────────


def test_heads_components_and_meta_merge(tmp_path):
    """heads.json：method_heads/script_heads/file_identities/target_files/
    calibration/instrumentable_lines/meta 全部件在场且按键合并。"""
    root = _proj(tmp_path)
    method = _record(root)
    window = _record(root, lane="script",
                     identity="res://tests/unit/test_a.gd",
                     script="res://tests/unit/test_a.gd", lines={})
    heads = ls.put_records(str(root), [method, window], meta_updates={
        "arms_state": {"gut_full": {"state": "valid"}},
        "file_sha256": {"prod.gd": "aaa"},
    })
    assert heads["schema_version"] == ls.LEDGER_HEADS_SCHEMA
    assert set(heads["method_heads"]) == {method["identity"]}
    assert set(heads["script_heads"]) == {window["identity"]}
    assert heads["target_files"] == []
    assert heads["calibration"] == {}
    assert heads["meta"]["file_sha256"] == {"prod.gd": "aaa"}
    heads2 = ls.merge_heads(str(root), {
        "target_files": ["prod.gd"],
        "instrumentable_lines": {"prod.gd": [1, 2]},
        "calibration": {"increments_since_full": 2},
        "meta": {"arms_state": {"gut_full": {"state": "valid",
                                             "pairs": 3}},
                 "notes": ["n1"]},
    })
    assert heads2["target_files"] == ["prod.gd"]
    assert heads2["instrumentable_lines"] == {"prod.gd": [1, 2]}
    assert heads2["calibration"] == {"increments_since_full": 2}
    assert heads2["meta"]["file_sha256"] == {"prod.gd": "aaa"}
    assert heads2["meta"]["arms_state"]["gut_full"]["pairs"] == 3


def test_file_identities_map_roundtrip(tmp_path):
    """file_identities 独立键读写。"""
    root = _proj(tmp_path)
    ls.merge_heads(str(root), {"file_identities": {
        "prod.gd": {"path": "res://prod.gd", "class_name": None,
                    "stem": "prod", "autoload": None}}})
    assert ls.file_identities_map(str(root))["prod.gd"]["stem"] == "prod"


def test_read_heads_missing_none_and_current_records(tmp_path):
    """无账本 read_heads None；current_records 按车道/臂过滤。"""
    root = _proj(tmp_path)
    assert ls.read_heads(str(root)) is None
    assert ls.current_records(str(root)) == []
    method = _record(root)
    window = _record(root, lane="script",
                     identity="res://tests/unit/test_a.gd",
                     script="res://tests/unit/test_a.gd", lines={})
    ls.put_records(str(root), [method, window])
    assert ls.read_heads(str(root)) is not None
    only_test = ls.current_records(str(root), lane="test")
    assert [r["identity"] for r in only_test] == [method["identity"]]
    only_script = ls.current_records(str(root), lane="script")
    assert [r["identity"] for r in only_script] == [window["identity"]]
    assert ls.read_object(str(root), method["key"])["identity"] == \
        method["identity"]
    assert ls.read_object(str(root), "deadbeef") is None


def test_decl_deps_roundtrip(tmp_path):
    """独立依赖声明文件：缺文件返空 deps、写读回环。"""
    root = _proj(tmp_path)
    assert ls.load_decl_deps(str(root)) == {
        "schema_version": ls.DECL_DEPS_SCHEMA, "deps": {}}
    ls.save_decl_deps(str(root), {"res://tests/unit/test_a.gd":
                                  ["tests/fixtures/x.gd"]})
    assert ls.load_decl_deps(str(root))["deps"] == {
        "res://tests/unit/test_a.gd": ["tests/fixtures/x.gd"]}


# ───────────────── R4：prune_arms 整臂剔除 ─────────────────


def test_merge_heads_prune_arms_removes_vanished_identities_only(
        tmp_path):
    """R4：prune_arms+prune_keep_* 只剔指定臂下不在保留集的旧指针；
    其他臂与未点名键不受影响。"""
    root = _proj(tmp_path)
    gut_keep = _record(root)
    gut_vanish = _record(root, identity="res://tests/unit/test_a.gd::test_y")
    gherkin = _record(root, arm="gherkin",
                      identity="gherkin://feature/demo::s0",
                      script="res://addons/gqt_gherkin/features/demo.feature",
                      feature_key="demo",
                      feature_path="addons/gqt_gherkin/features/demo.feature",
                      lines={"prod.gd": [2]})
    ls.put_records(str(root), [gut_keep, gut_vanish, gherkin])
    heads = ls.merge_heads(str(root), {
        "prune_arms": ["gut_full"],
        "prune_keep_methods": [gut_keep["identity"]],
        "prune_keep_scripts": [],
    })
    assert gut_keep["identity"] in heads["method_heads"]
    assert gut_vanish["identity"] not in heads["method_heads"]
    assert gherkin["identity"] in heads["method_heads"], \
        "gherkin 臂不在 prune_arms，指针保留"
    assert heads["script_heads"] == {}, "gut 臂整臂剔除含夹具指针表（空保留集）"


def test_merge_heads_prune_empty_keeps_everything(tmp_path):
    """prune_arms 缺省/空列表时不做整臂剔除（增量只走显式 remove_*）。"""
    root = _proj(tmp_path)
    rec = _record(root)
    other = _record(root, identity="res://tests/unit/test_a.gd::test_z")
    ls.put_records(str(root), [rec, other])
    heads = ls.merge_heads(str(root), {"prune_arms": [],
                                       "prune_keep_methods": []})
    assert set(heads["method_heads"]) == {rec["identity"], other["identity"]}


def test_merge_heads_remove_explicit_and_lock_timeout(tmp_path):
    """显式 remove_methods/remove_scripts 剔除；锁被外部持有时
    merge_heads 具名超时（MapLockWaitTimeoutError）。"""
    import fcntl

    root = _proj(tmp_path)
    rec = _record(root)
    other = _record(root, identity="res://tests/unit/test_a.gd::test_z")
    ls.put_records(str(root), [rec, other])
    heads = ls.merge_heads(str(root), {"remove_methods": [other["identity"]]})
    assert set(heads["method_heads"]) == {rec["identity"]}

    lock_path = (Path(root) / ls.LEDGER_DIR_REL / "heads.json.lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lf = open(lock_path, "a+")
    try:
        fcntl.flock(lf.fileno(), fcntl.LOCK_EX)
        with pytest.raises(MapLockWaitTimeoutError):
            ls.merge_heads(str(root), {"remove_methods": [rec["identity"]]},
                           timeout_s=0.05)
    finally:
        fcntl.flock(lf.fileno(), fcntl.LOCK_UN)
        lf.close()
    # 超时失败后账本完好、可继续合并
    heads = ls.merge_heads(str(root), {"remove_methods": [rec["identity"]]})
    assert heads["method_heads"] == {}


def test_collect_record_inputs_excludes_empty_lines_keys(tmp_path):
    """定案 4.1「上次跑到的生产文件」= lines 非空命中键；lines 里值为 [] 的
    未命中键（插桩表给全部文件建键）不得写进记录输入。"""
    from godot_qa_toolkit.attrmap import ledger_key as lk

    root_p = _proj(tmp_path)
    (root_p / "prod_b.gd").write_text("extends Node\n\nfunc b() -> int:\n\treturn 1\n",
                                      encoding="utf-8")
    root = str(root_p)
    inputs = lk.collect_record_inputs(
        root, "res://tests/unit/test_a.gd::test_x", "test",
        {"prod.gd": [2], "prod_b.gd": []},
        production_rels=["prod.gd", "prod_b.gd"])
    assert "prod.gd" in inputs, "真实命中的生产文件必须进输入"
    assert "prod_b.gd" not in inputs, "空列表（未命中）lines 键不得进输入"


def test_selective_stale_set_matches_selected_scripts_after_change(tmp_path):
    """判别闭环：lines 表带全部文件空列表键时建记录——改 prod_b 后只有真跑过
    prod_b 的记录失配，与选测覆盖判据一致（旧不滤空键实现必红）。"""
    from godot_qa_toolkit.attrmap import ledger_key as lk

    root_p = _proj(tmp_path)
    (root_p / "prod_b.gd").write_text("extends Node\n\nfunc b() -> int:\n\treturn 1\n",
                                      encoding="utf-8")
    root = str(root_p)
    all_keys_lines = lambda hit: {
        "prod.gd": ([2] if "prod" in hit else []),
        "prod_b.gd": ([3] if "prodb" in hit else []),
    }
    rec_a = ls.make_record(root, lane="test", arm="gut_full",
                           identity="res://tests/unit/test_a.gd::test_x",
                           script="res://tests/unit/test_a.gd",
                           lines=all_keys_lines("proda"),
                           env_subkey={"common": {}, "gut_full": {}})
    rec_b = ls.make_record(root, lane="test", arm="gut_full",
                           identity="res://tests/unit/test_a.gd::test_y",
                           script="res://tests/unit/test_a.gd",
                           lines=all_keys_lines("prodb"),
                           env_subkey={"common": {}, "gut_full": {}})
    ls.put_records(root, [rec_a, rec_b])
    (root_p / "prod_b.gd").write_text("extends Node\n\nfunc b() -> int:\n\treturn 99\n",
                                      encoding="utf-8")
    env_same = lambda *_: {"common": {}, "gut_full": {}}
    mm_a = [m for m in lk.record_mismatches(root, rec_a, env_subkey_provider=env_same)
            if m.get("kind") == "input"]
    mm_b = [m for m in lk.record_mismatches(root, rec_b, env_subkey_provider=env_same)
            if m.get("kind") == "input"]
    assert mm_a == [], f"没跑过 prod_b 的记录不得因 prod_b 变化失配: {mm_a}"
    assert any(m.get("file") == "prod_b.gd" for m in mm_b), \
        f"跑过 prod_b 的记录必须报 input changed: {mm_b}"
