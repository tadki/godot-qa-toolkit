"""SEE-1753 §SPEC-002/003/004/005/007 — 建图并行度开关（参数 > env > 缺省）。

覆盖：
- resolve_map_shard_width / resolve_map_gherkin_shards（参数/env/缺省/参数
  覆盖 env/非法 env 回退/值=1 串行/非法参数具名失败）；
- refresh() 将解析结果透传到 orchestrator 双臂（mock 入口断言），
  already_fresh 路径同样披露（锁内复检不串参数）；
- CLI 入口（measure map-update）非法值具名失败（exit 1、单条 JSON、
  零 traceback，消息含字段名与非法原值）。
"""

from __future__ import annotations

import json

import pytest

from godot_qa_toolkit.mutation import map_contract
from godot_qa_toolkit.mutation.map_contract import MapContractError


# ----------------------------------------------------------------------
# 解析纯函数（§SPEC-002/004）
# ----------------------------------------------------------------------

def test_resolve_map_shard_width(monkeypatch):
    resolve = map_contract.resolve_map_shard_width
    # 缺省（无参数、无 env）= orchestrator 既有默认 6，默认行为不变
    monkeypatch.delenv(map_contract.ENV_MAP_SHARD_WIDTH, raising=False)
    assert resolve(None) == (6, "default: 6")
    # env 生效
    monkeypatch.setenv(map_contract.ENV_MAP_SHARD_WIDTH, "3")
    assert resolve(None) == (3, "explicit env GQT_MAP_SHARD_WIDTH=3")
    # 参数覆盖 env
    assert resolve(2) == (2, "parameter shard_width=2")
    # 值 = 1 表示串行（参数与 env 两路）
    assert resolve(1) == (1, "parameter shard_width=1")
    monkeypatch.setenv(map_contract.ENV_MAP_SHARD_WIDTH, "1")
    assert resolve(None) == (1, "explicit env GQT_MAP_SHARD_WIDTH=1")


def test_resolve_map_gherkin_shards(monkeypatch):
    resolve = map_contract.resolve_map_gherkin_shards
    monkeypatch.delenv(map_contract.ENV_MAP_GHERKIN_SHARDS, raising=False)
    assert resolve(None) == (4, "default: 4")
    monkeypatch.setenv(map_contract.ENV_MAP_GHERKIN_SHARDS, "2")
    assert resolve(None) == (2, "explicit env GQT_MAP_GHERKIN_SHARDS=2")
    assert resolve(5) == (5, "parameter gherkin_shards=5")
    assert resolve(1) == (1, "parameter gherkin_shards=1")


def test_resolve_map_shard_width_invalid_env(monkeypatch):
    resolve = map_contract.resolve_map_shard_width
    # 非法 env（0/负数/非数字）忽略并回退缺省，来源串具名披露回退去向
    for raw in ("0", "-3", "abc"):
        monkeypatch.setenv(map_contract.ENV_MAP_SHARD_WIDTH, raw)
        value, source = resolve(None)
        assert value == 6, raw
        assert f"GQT_MAP_SHARD_WIDTH={raw}" in source
        assert "invalid" in source
        assert "fallback to default: 6" in source
    # 空串 env 等同未设 → 纯缺省（与 renew budget 口径一致）
    monkeypatch.setenv(map_contract.ENV_MAP_SHARD_WIDTH, "  ")
    assert resolve(None) == (6, "default: 6")


def test_resolve_map_gherkin_shards_invalid_env(monkeypatch):
    monkeypatch.setenv(map_contract.ENV_MAP_GHERKIN_SHARDS, "abc")
    value, source = map_contract.resolve_map_gherkin_shards(None)
    assert value == 4
    assert "GQT_MAP_GHERKIN_SHARDS=abc" in source
    assert "invalid" in source
    assert "fallback to default: 4" in source


def test_resolve_map_parallel_invalid_explicit_named(monkeypatch):
    """显式参数非法值（0/负数/非数字）具名失败——CLI 入口与所有 refresh
    调用方共用此校验（错误含字段名与非法原值）。"""
    for bad in (0, -1, "abc", "0"):
        with pytest.raises(MapContractError) as ei:
            map_contract.resolve_map_shard_width(bad)
        msg = str(ei.value)
        assert "shard_width" in msg
        assert str(bad) in msg
    with pytest.raises(MapContractError) as ei:
        map_contract.resolve_map_gherkin_shards(0)
    assert "gherkin_shards" in str(ei.value)


# ----------------------------------------------------------------------
# refresh 透传（§SPEC-005）与 already_fresh 披露（§SPEC-007 面）
# ----------------------------------------------------------------------

def _stubbed_refresh(tmp_path, monkeypatch, *, fresh):
    """复用 SEE-1720 桩法：status 可控 + 装填后校验放行 + 阶梯腿拦截。"""
    from godot_qa_toolkit.mutation import truth_select
    from godot_qa_toolkit.mutation import verdict_source

    root = tmp_path / "proj"
    root.mkdir()
    monkeypatch.setattr(map_contract, "status",
                        lambda root_, files: {"fresh": fresh})
    monkeypatch.setattr(truth_select, "map_path", lambda p: None)
    monkeypatch.setattr(map_contract, "_load_map_doc",
                        lambda root_: {"test_verdicts": {}})
    monkeypatch.setattr(map_contract, "assert_map_fresh",
                        lambda root_, doc, files: None)
    monkeypatch.setattr(map_contract, "MapView",
                        lambda root_, doc, map_path="": {"doc": doc})
    seen = {}

    def _fake_build_missing(root_, files, timeout_s, **kwargs):
        seen.update(kwargs)
        seen["timeout_s"] = timeout_s

    monkeypatch.setattr(verdict_source, "_prepare_build_missing",
                        _fake_build_missing)
    return root, seen


def test_refresh_passes_parallelism_to_build_legs(tmp_path, monkeypatch):
    """§SPEC-005：解析结果沿续新链透传到建图腿（mock 入口断言
    shard_width=1 / gherkin_shards=1 被透传），且 outcome 披露生效值与
    来源。"""
    root, seen = _stubbed_refresh(tmp_path, monkeypatch, fresh=False)
    outcome = map_contract.refresh(str(root), [], shard_width=1,
                                   gherkin_shards=1)
    assert seen["shard_width"] == 1
    assert seen["gherkin_shards"] == 1
    assert outcome["parallelism"]["shard_width"] == 1
    assert outcome["parallelism"]["gherkin_shards"] == 1
    assert "parameter" in outcome["parallelism"]["shard_width_source"]
    assert "parameter" in outcome["parallelism"]["gherkin_shards_source"]


def test_refresh_already_fresh_discloses_parallelism(tmp_path, monkeypatch):
    """§SPEC-007（面）：already_fresh 路径同样披露当前生效并行度——
    锁内复检 fresh 时只解析不续新，outcome 仍带 parallelism 块。"""
    root, seen = _stubbed_refresh(tmp_path, monkeypatch, fresh=True)
    monkeypatch.setenv(map_contract.ENV_MAP_SHARD_WIDTH, "1")
    outcome = map_contract.refresh(str(root), [])
    assert outcome["already_fresh"] is True
    assert seen == {}
    assert outcome["parallelism"]["shard_width"] == 1
    assert outcome["parallelism"]["shard_width_source"] == \
        "explicit env GQT_MAP_SHARD_WIDTH=1"
    assert outcome["parallelism"]["gherkin_shards"] == 4


def test_resolve_global_godot_slots_disclosure(monkeypatch):
    """SEE-1753 更正：既有全局闸容量与来源披露——值与
    ``gutexec.engine.slot_capacity`` 同源（本函数不重算），env 非法
    回落缺省并在来源串披露。"""
    from godot_qa_toolkit.gutexec import engine

    monkeypatch.delenv(engine.ENV_GLOBAL_SLOTS, raising=False)
    value, source = map_contract.resolve_global_godot_slots()
    assert value == engine.slot_capacity()
    assert source.startswith("default:")
    assert f"={value}" in source
    monkeypatch.setenv(engine.ENV_GLOBAL_SLOTS, "1")
    value, source = map_contract.resolve_global_godot_slots()
    assert value == 1
    assert source == "explicit env GQT_GLOBAL_GODOT_SLOTS=1"
    monkeypatch.setenv(engine.ENV_GLOBAL_SLOTS, "abc")
    value, source = map_contract.resolve_global_godot_slots()
    assert value == engine.slot_capacity()
    assert "GQT_GLOBAL_GODOT_SLOTS=abc" in source
    assert "invalid" in source and "fallback to default" in source


def test_map_update_summary_discloses_global_slots(capsys, tmp_path,
                                                   monkeypatch):
    """更正面：map-update 成功 summary 恒披露全局槽容量与来源（与分片
    宽四字段同面，already_fresh 亦然）。"""
    from godot_qa_toolkit.cli import main
    from godot_qa_toolkit.gutexec import engine
    from godot_qa_toolkit.mutation import map_contract as mc

    (tmp_path / "project.godot").write_text("config_version=5\n")
    monkeypatch.setattr(mc, "status",
                        lambda root, tests: {"would_refresh": None})
    monkeypatch.setattr(
        mc, "refresh",
        lambda *a, **k: {"fresh": True, "already_fresh": True,
                         "view": type("V", (), {"map_path": "x",
                                                 "doc": {}})(),
                         "parallelism": {
                             "shard_width": 6,
                             "shard_width_source": "default: 6",
                             "gherkin_shards": 4,
                             "gherkin_shards_source": "default: 4"}})
    monkeypatch.setenv(engine.ENV_GLOBAL_SLOTS, "2")
    rc = main(["measure", "map-update", "--project-root", str(tmp_path)])
    payload = json.loads(capsys.readouterr().out)
    assert rc == 0 and payload["ok"] is True
    s = payload["summary"]
    assert s["global_godot_slots"] == 2
    assert s["global_godot_slots_source"] == \
        "explicit env GQT_GLOBAL_GODOT_SLOTS=2"
    assert s["shard_width"] == 6 and s["gherkin_shards"] == 4


def test_refresh_default_parallelism_unchanged(tmp_path, monkeypatch):
    """缺省行为不变：不传开关、不设 env → 6/4（与 0.4.5 逐值一致），
    披露来源为 default。"""
    root, seen = _stubbed_refresh(tmp_path, monkeypatch, fresh=False)
    monkeypatch.delenv(map_contract.ENV_MAP_SHARD_WIDTH, raising=False)
    monkeypatch.delenv(map_contract.ENV_MAP_GHERKIN_SHARDS, raising=False)
    outcome = map_contract.refresh(str(root), [])
    assert seen["shard_width"] == 6
    assert seen["gherkin_shards"] == 4
    assert outcome["parallelism"]["shard_width_source"] == "default: 6"
    assert outcome["parallelism"]["gherkin_shards_source"] == "default: 4"


# ----------------------------------------------------------------------
# CLI 入口具名失败（§SPEC-003）
# ----------------------------------------------------------------------

def _run_map_update_cli(argv):
    from godot_qa_toolkit.cli import main

    return main(argv)


def _capture_main(capsys, argv):
    try:
        rc = _run_map_update_cli(argv)
    except SystemExit as e:  # argparse 拒绝形态兜底
        rc = int(e.code or 0)
    out = capsys.readouterr().out
    return rc, out


@pytest.mark.parametrize("field,flag,bad", [
    ("shard_width", "--shard-width", "0"),
    ("shard_width", "--shard-width", "-1"),
    ("gherkin_shards", "--gherkin-shards", "abc"),
])
def test_map_update_cli_invalid_parallel_value_named(capsys, tmp_path,
                                                    field, flag, bad):
    """非法 CLI 值：ok=false、exit 1、单条 JSON、零 traceback，消息含
    字段名与非法原值。"""
    rc, out = _capture_main(
        capsys, ["measure", "map-update", flag, bad,
                 "--project-root", str(tmp_path)])
    assert rc == 1
    assert "Traceback" not in out
    payload = json.loads(out)
    assert payload["ok"] is False
    assert field in json.dumps(payload, ensure_ascii=False)
    assert bad in json.dumps(payload, ensure_ascii=False)
