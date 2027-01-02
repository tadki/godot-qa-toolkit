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
from godot_qa_toolkit.attrmap import map_build as amb
from godot_qa_toolkit.attrmap import map_source as ams

import json

import pytest

from godot_qa_toolkit.attrmap import map_contract
from godot_qa_toolkit.map_errors import MapContractError
from godot_qa_toolkit import cli_mutation
from godot_qa_toolkit import cli_mutation_run
from godot_qa_toolkit import cli_preflight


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
    from godot_qa_toolkit.attrmap import verdict_source

    root = tmp_path / "proj"
    root.mkdir()
    monkeypatch.setattr(map_contract, "status",
                        lambda root_, files: {"fresh": fresh})
    monkeypatch.setattr(ams, "map_path", lambda p: None)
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
    from godot_qa_toolkit.attrmap import map_contract as mc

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


def test_resolve_map_parallel_rejects_bool_explicit():
    """bool 是 int 子类，但真/假不是合法分片数：不得被 int() 截成 1/0
    绕过校验。"""
    for resolve in (map_contract.resolve_map_shard_width,
                    map_contract.resolve_map_gherkin_shards):
        for bad in (True, False):
            with pytest.raises(MapContractError):
                resolve(bad)


# ----------------------------------------------------------------------
# CLI 透传与来源披露、mutation summary 投影（§SPEC-007/008）
# ----------------------------------------------------------------------

def test_map_update_cli_forwards_parallel_flags_and_discloses_sources(
        capsys, tmp_path, monkeypatch):
    """CLI 两个开关传到 refresh，成功 summary 披露四键（值 + 来源）与
    全局槽两键。"""
    from godot_qa_toolkit.cli import main
    from godot_qa_toolkit.attrmap import map_contract as mc

    (tmp_path / "project.godot").write_text("config_version=5\n")
    monkeypatch.setattr(mc, "status",
                        lambda root, tests: {"would_refresh": None})
    seen = {}

    def _fake_refresh(root, files, timeout_s=600, renew_budget_s=None,
                      shard_width=None, gherkin_shards=None):
        seen["shard_width"] = shard_width
        seen["gherkin_shards"] = gherkin_shards
        sw, sw_src = mc.resolve_map_shard_width(shard_width)
        gs, gs_src = mc.resolve_map_gherkin_shards(gherkin_shards)
        return {"fresh": True, "already_fresh": True,
                "view": type("V", (), {"map_path": "x", "doc": {}})(),
                "parallelism": {
                    "shard_width": sw,
                    "shard_width_source": sw_src,
                    "gherkin_shards": gs,
                    "gherkin_shards_source": gs_src}}

    monkeypatch.setattr(mc, "refresh", _fake_refresh)
    monkeypatch.delenv(mc.ENV_MAP_SHARD_WIDTH, raising=False)
    monkeypatch.delenv(mc.ENV_MAP_GHERKIN_SHARDS, raising=False)
    rc = main(["measure", "map-update", "--project-root", str(tmp_path),
               "--shard-width", "1", "--gherkin-shards", "2"])
    payload = json.loads(capsys.readouterr().out)
    assert rc == 0 and payload["ok"] is True
    assert seen == {"shard_width": "1", "gherkin_shards": "2"}
    s = payload["summary"]
    assert s["shard_width"] == 1 and s["gherkin_shards"] == 2
    assert s["shard_width_source"] == "parameter shard_width=1"
    assert s["gherkin_shards_source"] == "parameter gherkin_shards=2"
    assert "global_godot_slots" in s
    assert "global_godot_slots_source" in s


def test_map_update_summary_without_parallelism_keeps_global_slots_only(
        capsys, tmp_path, monkeypatch):
    """无 parallelism 块的 outcome（旧形态）零四键增量，全局槽两键
    仍披露。"""
    from godot_qa_toolkit.cli import main
    from godot_qa_toolkit.gutexec import engine
    from godot_qa_toolkit.attrmap import map_contract as mc

    (tmp_path / "project.godot").write_text("config_version=5\n")
    monkeypatch.setattr(mc, "status",
                        lambda root, tests: {"would_refresh": None})
    monkeypatch.setattr(
        mc, "refresh",
        lambda *a, **k: {"fresh": True, "already_fresh": True,
                         "view": type("V", (), {"map_path": "x",
                                                 "doc": {}})()})
    monkeypatch.setenv(engine.ENV_GLOBAL_SLOTS, "2")
    rc = main(["measure", "map-update", "--project-root", str(tmp_path)])
    payload = json.loads(capsys.readouterr().out)
    assert rc == 0 and payload["ok"] is True
    s = payload["summary"]
    for key in ("shard_width", "shard_width_source",
                "gherkin_shards", "gherkin_shards_source"):
        assert key not in s
    assert s["global_godot_slots"] == 2
    assert s["global_godot_slots_source"] == \
        "explicit env GQT_GLOBAL_GODOT_SLOTS=2"


def test_prepare_map_fresh_appends_refresh_outcome_to_sink(
        tmp_path, monkeypatch):
    """_prepare_map_fresh 把 refresh outcome 追加进调用方 sink；不传
    sink 时默认行为不变。"""
    import godot_qa_toolkit.cli as cli
    from godot_qa_toolkit.mutation import executor as mx
    from godot_qa_toolkit.attrmap import ledger_entry as le
    from godot_qa_toolkit.mutation import truth_select as ts

    monkeypatch.setattr(ams, "mode", lambda: "auto")
    monkeypatch.setattr(mx, "prewarm_import", lambda *a, **k: None)
    sentinel = {"fresh": True, "parallelism": {"shard_width": 1}}
    calls = []

    def _fake_refresh(root, files, timeout_s=600, **kw):
        calls.append((root, files, timeout_s))
        return sentinel

    monkeypatch.setattr(le, "refresh_ledger", _fake_refresh)
    root = str(tmp_path / "proj")
    sink = []
    cli._prepare_map_fresh(root, [], 17, outcome_sink=sink)
    assert sink == [sentinel]
    assert calls == [(root, [], 17)]
    assert cli._prepare_map_fresh(root, [], 17) is None
    assert sink == [sentinel]


def test_project_last_outcome_uses_tail_parallelism_and_global_slots(
        monkeypatch):
    """mutation summary 投影取 outcomes 尾条（不是首条），四键值/来源与
    全局槽两键并入 summary。"""
    import godot_qa_toolkit.cli as cli
    from godot_qa_toolkit.gutexec import engine

    monkeypatch.setenv(engine.ENV_GLOBAL_SLOTS, "2")
    first = {"parallelism": {
        "shard_width": 1,
        "shard_width_source": "parameter shard_width=1",
        "gherkin_shards": 1,
        "gherkin_shards_source": "parameter gherkin_shards=1"}}
    last = {"parallelism": {
        "shard_width": 3,
        "shard_width_source": "explicit env GQT_MAP_SHARD_WIDTH=3",
        "gherkin_shards": 2,
        "gherkin_shards_source": "explicit env GQT_MAP_GHERKIN_SHARDS=2"}}
    result = {"summary": {}}
    cli._project_last_outcome(result, [first, last])
    s = result["summary"]
    assert s["shard_width"] == 3 and s["gherkin_shards"] == 2
    assert s["shard_width_source"] == \
        "explicit env GQT_MAP_SHARD_WIDTH=3"
    assert s["gherkin_shards_source"] == \
        "explicit env GQT_MAP_GHERKIN_SHARDS=2"
    assert s["global_godot_slots"] == 2
    assert s["global_godot_slots_source"] == \
        "explicit env GQT_GLOBAL_GODOT_SLOTS=2"


def test_project_last_outcome_empty_or_parallelismless_is_zero_key():
    """outcomes 为空 / 尾条无 parallelism / 尾条非 dict → 零键增量。"""
    import godot_qa_toolkit.cli as cli

    result = {"summary": {}}
    cli._project_last_outcome(result, [])
    assert result == {"summary": {}}
    cli._project_last_outcome(result, [{"fresh": True}, "not-a-dict"])
    assert result == {"summary": {}}


def _write_mutation_project(tmp_path):
    root = tmp_path / "proj"
    (root / "src").mkdir(parents=True)
    (root / "tests" / "gut").mkdir(parents=True)
    (root / "project.godot").write_text(
        'config_version=5\n[application]\nconfig/name="see1753"\n')
    (root / "src" / "calc.gd").write_text(
        "extends RefCounted\n\nfunc add(a, b):\n\treturn a + b\n")
    (root / "tests" / "gut" / "test_calc.gd").write_text(
        "extends GutTest\nfunc test_a() -> void:\n\tassert_true(true)\n")
    (root / "addons" / "gut").mkdir(parents=True)
    (root / "addons" / "gut" / "gut_cmdln.gd").write_text("# stub\n")
    return root


def _run_cmd_mutation(monkeypatch, capsys, root, extra, *, outcome=None,
                      calls=None):
    import godot_qa_toolkit.cli as cli
    from godot_qa_toolkit.gutexec import engine
    from godot_qa_toolkit.mutation import executor as mx
    from godot_qa_toolkit.attrmap import ledger_entry as le
    from godot_qa_toolkit.mutation import truth_select as ts

    monkeypatch.setattr(ams, "mode", lambda: "auto")
    monkeypatch.setattr(mx, "prewarm_import", lambda *a, **k: None)
    monkeypatch.setattr(cli_preflight, "_bootstrap_import_or_contract",
                        lambda *a, **k: None)
    monkeypatch.setattr(cli_mutation, "_plan_gate_mutation", lambda args: None)
    monkeypatch.setattr(engine, "detect_binary_kind",
                        lambda *a, **k: "linux")

    def _fake_refresh(*a, **k):
        if calls is not None:
            calls.append(1)
        return outcome if outcome is not None else {"fresh": True}

    monkeypatch.setattr(le, "refresh_ledger", _fake_refresh)
    monkeypatch.setattr(
        cli_mutation_run, "_dispatch_mutation",
        lambda *a, **k: {"tool": "mutation", "ok": True,
                         "summary": {}, "failures": []})
    args = cli.build_parser().parse_args(
        ["mutation", str(root / "src" / "calc.gd"),
         "--project-root", str(root), "--budget", "1", *extra])
    rc = cli.cmd_mutation(args)
    return rc, json.loads(capsys.readouterr().out)


@pytest.mark.parametrize("extra", [
    ["--tests", "res://tests/gut"],
    [],
])
def test_cmd_mutation_projects_prepare_parallelism(monkeypatch, capsys,
                                                   tmp_path, extra):
    """env 串行经 mutation prepare 的自动续新透传进 success summary——
    显式 --tests 与默认两条入口都走同一 sink。"""
    from godot_qa_toolkit.gutexec import engine

    root = _write_mutation_project(tmp_path)
    monkeypatch.setenv("GQT_MUTATION_BASELINE_SOURCE", "map")
    monkeypatch.setenv(engine.ENV_GLOBAL_SLOTS, "2")
    outcome = {"fresh": True, "parallelism": {
        "shard_width": 1,
        "shard_width_source": "explicit env GQT_MAP_SHARD_WIDTH=1",
        "gherkin_shards": 2,
        "gherkin_shards_source": "explicit env GQT_MAP_GHERKIN_SHARDS=2"}}
    rc, payload = _run_cmd_mutation(monkeypatch, capsys, root, extra,
                                    outcome=outcome)
    assert rc == 0 and payload["ok"] is True
    s = payload["summary"]
    assert s["shard_width"] == 1 and s["gherkin_shards"] == 2
    assert s["shard_width_source"] == \
        "explicit env GQT_MAP_SHARD_WIDTH=1"
    assert s["gherkin_shards_source"] == \
        "explicit env GQT_MAP_GHERKIN_SHARDS=2"
    assert s["global_godot_slots"] == 2
    assert s["global_godot_slots_source"] == \
        "explicit env GQT_GLOBAL_GODOT_SLOTS=2"


def test_cmd_mutation_clears_previous_prepare_outcomes(monkeypatch, capsys,
                                                       tmp_path):
    """cmd_mutation 入口清空当次 outcomes——第二次 run 不跑 prepare 时
    不得把上一次 run 的并行度投影进本次 summary。"""
    root = _write_mutation_project(tmp_path)
    monkeypatch.setenv("GQT_MUTATION_BASELINE_SOURCE", "map")
    outcome = {"fresh": True, "parallelism": {
        "shard_width": 1,
        "shard_width_source": "explicit env GQT_MAP_SHARD_WIDTH=1",
        "gherkin_shards": 1,
        "gherkin_shards_source": "explicit env GQT_MAP_GHERKIN_SHARDS=1"}}
    calls = []
    rc, payload = _run_cmd_mutation(
        monkeypatch, capsys, root, ["--tests", "res://tests/gut"],
        outcome=outcome, calls=calls)
    assert rc == 0 and payload["summary"]["shard_width"] == 1
    assert len(calls) == 1
    monkeypatch.setenv("GQT_MUTATION_BASELINE_SOURCE", "cold")
    rc2, payload2 = _run_cmd_mutation(
        monkeypatch, capsys, root, ["--select", "full"], calls=calls)
    assert rc2 == 0 and payload2["ok"] is True
    assert len(calls) == 1
    assert "shard_width" not in payload2["summary"]
    assert "global_godot_slots" not in payload2["summary"]


# ----------------------------------------------------------------------
# 并发调用同一 root 各自解析、锁内复检不串参数（Revy QA LOW-2）
# ----------------------------------------------------------------------

def test_refresh_concurrent_same_root_each_keeps_own_parallelism(
        tmp_path, monkeypatch):
    """两个线程并发 refresh 同一 root：先到者（stale）用自身参数跑建图
    腿并写回地图；后到者持锁复检为 fresh，只返回自身参数的 parallelism，
    不复用先到者的解析值，也不重跑建图腿。"""
    import threading
    import time

    from godot_qa_toolkit.mutation import truth_select
    from godot_qa_toolkit.attrmap import verdict_source

    root = tmp_path / "proj"
    root.mkdir()
    built = {"done": False}
    leg_calls = []
    in_leg = threading.Event()
    allow_finish = threading.Event()
    lock = threading.Lock()

    monkeypatch.setattr(
        map_contract, "status",
        lambda root_, files: {"fresh": built["done"]})
    monkeypatch.setattr(ams, "map_path", lambda p: None)
    monkeypatch.setattr(map_contract, "_load_map_doc",
                        lambda root_: {"test_verdicts": {}})
    monkeypatch.setattr(map_contract, "assert_map_fresh",
                        lambda root_, doc, files: None)
    monkeypatch.setattr(map_contract, "MapView",
                        lambda root_, doc, map_path="": {"doc": doc})

    def _fake_build_missing(root_, files, timeout_s, **kwargs):
        with lock:
            leg_calls.append((threading.current_thread().name, kwargs))
        in_leg.set()
        allow_finish.wait(timeout=5)
        built["done"] = True

    monkeypatch.setattr(verdict_source, "_prepare_build_missing",
                        _fake_build_missing)

    outcomes = {}
    errors = []

    def _worker(name, shard_width, gherkin_shards):
        try:
            outcomes[name] = map_contract.refresh(
                str(root), [], shard_width=shard_width,
                gherkin_shards=gherkin_shards)
        except Exception as e:  # pragma: no cover - failure diagnostics
            errors.append((name, e))

    t1 = threading.Thread(
        target=_worker, args=("t1", 1, 1), name="t1")
    t2 = threading.Thread(
        target=_worker, args=("t2", 3, 2), name="t2")
    t1.start()
    assert in_leg.wait(timeout=5), "first worker never entered build leg"
    t2.start()
    # 给后到者时间抵达文件锁并阻塞等待（即使还未抵达，断言仍成立）。
    time.sleep(0.2)
    allow_finish.set()
    t1.join(timeout=10)
    t2.join(timeout=10)
    assert not t1.is_alive() and not t2.is_alive()
    assert errors == []
    assert len(leg_calls) == 1
    assert leg_calls[0][1]["shard_width"] == 1
    assert leg_calls[0][1]["gherkin_shards"] == 1
    assert outcomes["t1"]["already_fresh"] is False
    assert outcomes["t1"]["parallelism"]["shard_width"] == 1
    assert outcomes["t1"]["parallelism"]["gherkin_shards"] == 1
    assert outcomes["t2"]["already_fresh"] is True
    assert outcomes["t2"]["parallelism"]["shard_width"] == 3
    assert outcomes["t2"]["parallelism"]["gherkin_shards"] == 2
    assert outcomes["t2"]["parallelism"]["shard_width_source"] == \
        "parameter shard_width=3"
    assert outcomes["t2"]["parallelism"]["gherkin_shards_source"] == \
        "parameter gherkin_shards=2"
